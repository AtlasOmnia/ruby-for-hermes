"""Runtime firewall boundary: the :mod:`ruby.planning_firewall` policy applied where data really
enters, is kept and leaves Ruby.

Policy = the ``firewall`` block of ``collectors.json`` (``ruby-firewall/v1``). No block and an unbound store = legacy,
unchanged. Wiring (all content-free codes):

- **Store.** The tick binds ``ruby.db`` to the policy's environment (:func:`bind`, ``planning_firewall_binding``) and
  records ``held/firewall_<code>`` instead of running when the bound store sees no policy, another environment or a
  strict -> non-strict downgrade. Every other entry checks the same binding read-only (:func:`policy`).
- **Inputs.** Collectors (parse-time stamps + ``snapshot.build`` / places pass guards), intake drops
  (:func:`gate_intake`, declaration ``intake:<source>``), session-scan stores (:func:`gate_scan`, ``scan:<profile>``;
  the real ``~/.hermes`` stores are ``production``, any other path takes its declaration), and simulated learning
  (:func:`require_input`, e.g. synthetic harness outcomes are ``synthetic`` by construction). Strict mode refuses the whole
  config; otherwise a refused source is dropped unread.
- **Outputs.** :func:`require_live` (raises) / :func:`live_refusal` (code or None): ``sender.send_text`` (every
  surface and channel), ``deliver_offer`` before its claim, ``dayplan.driver.live_ok`` (day plans, follow-ups and
  outage notices fall back to shadow / not live) and dream external stages. Other callers use ``require_live(data)``.
- **Provisioning.** :func:`provision` writes a strict ``production`` block (declaring present operator paths as
  production, refusing harness seams) and binds the store, so a later removal is held, not silently legacy.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from . import planning_firewall as fw, win_io
from .planning_firewall import FirewallError

FILE_NAME = "collectors.json"


def binding(data) -> tuple | None:
    """Read-only ``(environment, strict)`` of ``<data>/ruby.db``'s binding; None when unbound or no store."""
    db = Path(data) / "ruby.db"
    if not db.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, timeout=5)
        try:
            return fw.read_binding(conn)
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise FirewallError("store_binding_unreadable") from exc


def policy(data) -> fw.Policy | None:
    """The effective policy for ``data`` (None = legacy), checked against the store binding. Raises FirewallError
    (``firewall_config_invalid`` covers an invalid block and strict refusals)."""
    from .collectors import config as ccfg
    bound = binding(data)
    try:
        doc = json.loads((Path(data) / FILE_NAME).read_text())
    except FileNotFoundError:
        doc = None
    except (OSError, ValueError):
        if bound is not None:
            raise FirewallError("firewall_config_unreadable") from None
        return None        # unbound legacy store: unchanged (the tick itself holds it as config_invalid)
    pol = None
    if isinstance(doc, dict) and "firewall" in doc:
        try:
            pol = fw.policy_of(ccfg.parse(doc))
        except ccfg.ConfigError:
            raise FirewallError("firewall_config_invalid") from None
    fw.verify_binding(bound, pol)
    return pol


def require_live(data: Path) -> str:
    """May Ruby produce live output (sends, external writes) from workspace ``data``?
    -> reason code; raises FirewallError on a denied output."""
    ok, reason = fw.check_output(policy(data), "live", set())
    if not ok:
        raise FirewallError(reason)
    return reason


def live_refusal(data) -> str | None:
    """``None`` = live output allowed; else ``firewall:<code>``. Never raises (an unexpected error refuses)."""
    try:
        require_live(Path(data))
        return None
    except FirewallError as exc:
        return f"firewall:{exc.code}"[:40]
    except Exception:  # noqa: BLE001 — fail closed
        return "firewall:error"


def require_input(data, prov: str) -> str:
    """Batch input of trusted provenance ``prov`` (fixed by the caller's structure, never by names)."""
    ok, reason = fw.admit(policy(data), prov)
    if not ok:
        raise FirewallError(reason)
    return reason


def bind(conn, pol, now: datetime) -> str:
    """Tick store binding: one write transaction when a policy exists; a legacy store is only read."""
    if pol is None or conn.in_transaction:
        return fw.bind_store(conn, pol, now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        out = fw.bind_store(conn, pol, now)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return out


def _gate(pol, items: dict, key) -> dict:
    kept, refused = {}, []
    for name, (prov, val) in items.items():
        ok, reason = fw.admit(pol, prov)
        if ok:
            kept[name] = val
        else:
            refused.append(f"{key(name)}={reason}")
    if refused and pol["strict"]:
        raise FirewallError("firewall_refused", ", ".join(sorted(refused)))
    return kept


def gate_intake(pol, icfg: dict | None) -> dict | None:
    """Intake file drops are operator paths: provenance = declaration ``intake:<source>``, else unknown."""
    if pol is None or icfg is None:
        return icfg
    items = {n: (pol["sources"].get(f"intake:{n}") or fw.UNKNOWN, sc) for n, sc in icfg["sources"].items()}
    return {**icfg, "sources": _gate(pol, items, lambda n: f"intake:{n}")}


def _scan_prov(pol, cfg: dict, st: dict) -> str:
    from . import scanner
    root = Path("~/.hermes").expanduser()
    db, mem = scanner._default_paths(root, st["profile"])
    live = (Path(cfg["hermes_root"]).resolve() == root.resolve() and Path(st["path"]) == db
            and Path(st["memories_dir"]) == mem and st["profile"] not in cfg["memory"]["mnemosyne"])
    declared = pol["sources"].get(f"scan:{st['profile']}")
    if live:
        if declared not in (None, fw.PRODUCTION):
            raise FirewallError("firewall_contradiction", f"scan:{st['profile']} reads a real session store")
        return fw.PRODUCTION
    return declared or fw.UNKNOWN


def gate_scan(data, cfg: dict | None) -> dict | None:
    """Session-scan stores (learning input) under the policy; refused stores (and their memory sources) dropped."""
    pol = policy(data)
    if pol is None or cfg is None:
        return cfg
    items = {st["profile"]: (_scan_prov(pol, cfg, st), st) for st in cfg["stores"]}
    kept = _gate(pol, items, lambda p: f"scan:{p}")
    cfg["stores"] = [st for st in cfg["stores"] if st["profile"] in kept]
    cfg["extra_stores"] = [p for p in cfg["extra_stores"] if p in kept]
    cfg["memory"]["mnemosyne"] = {p: v for p, v in cfg["memory"]["mnemosyne"].items() if p in kept}
    return cfg


# ---------- production provisioning ----------

def _path_declarations(data: Path, doc: dict) -> list[str]:
    """Operator-path sources present now (strict production refuses them undeclared)."""
    from . import intake, scanner
    keys = [s for s in ("bills",) if isinstance(doc.get(s), dict)]
    notes = doc.get("notes")
    for kind in ("obsidian", "keep"):   # issue #40: a Google Takeout export folder is an operator path too
        if isinstance(notes, dict) and isinstance(notes.get(kind), dict):
            keys.append(f"notes_{kind}")
    try:
        icfg = intake.load_config(data)
    except intake.ConfigError:
        icfg = None
    keys += [f"intake:{n}" for n in (icfg or {}).get("sources", {})]
    try:
        scan = scanner.parse_config(json.loads((data / scanner.FILE_NAME).read_text()))
    except (OSError, ValueError):
        scan = None
    if scan is not None:
        probe = fw.Policy(environment=fw.PRODUCTION, strict=True, sources={})
        keys += [f"scan:{st['profile']}" for st in scan["stores"] if _scan_prov(probe, scan, st) == fw.UNKNOWN]
    return keys


def provision(data, now: datetime, *, dry: bool = False) -> tuple[bool, list[str]]:
    """Strict production provisioning for a real install: write ``firewall`` = production / strict (keeping existing
    production declarations, declaring present operator paths production) and bind the store. Refuses harness seams,
    mixed sources, an existing non-production block and a store bound elsewhere; then nothing is written."""
    from . import store
    from .collectors import config as ccfg
    data = Path(data)
    path = data / FILE_NAME
    try:
        doc = json.loads(path.read_text()) if path.exists() else {"schema": ccfg.SCHEMA}
    except (OSError, ValueError):
        return False, ["REFUSED: collectors.json unreadable"]
    if not isinstance(doc, dict):
        return False, ["REFUSED: collectors.json is not an object"]
    sources = {}
    if "firewall" in doc:
        try:
            have = fw.parse_policy(doc["firewall"])
        except FirewallError as exc:
            return False, [f"REFUSED: existing firewall block invalid ({exc.code})"]
        if have["environment"] != fw.PRODUCTION:
            return False, [f"REFUSED: existing firewall environment is {have['environment']}; not rewritten"]
        sources = dict(have["sources"])
    added = [k for k in _path_declarations(data, doc) if k not in sources]
    sources.update(dict.fromkeys(added, fw.PRODUCTION))
    block = {"schema": fw.SCHEMA, "environment": fw.PRODUCTION, "strict": True, "sources": dict(sorted(sources.items()))}
    new = {**doc, "firewall": block}
    try:
        pol = fw.policy_of(ccfg.parse(json.loads(json.dumps(new))))
        fw.verify_binding(binding(data), pol)
    except ccfg.ConfigError as exc:
        return False, [f"REFUSED: {exc}"]
    except FirewallError as exc:
        return False, [f"REFUSED: {exc.code}"]
    lines = [f"firewall: production, strict ({path})"] + [f"  declare {k} = production" for k in added]
    if dry:
        return True, lines
    data.mkdir(parents=True, exist_ok=True)
    if doc.get("firewall") != block:
        fd, tmp = tempfile.mkstemp(dir=data, prefix=".collectors.", suffix=".tmp")
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(new, indent=1) + "\n")
        win_io.replace(tmp, path)
    conn = store.open_store(data)
    try:
        lines.append(f"store binding: {bind(conn, pol, now)}")
    finally:
        conn.close()
    return True, lines


def status(data) -> dict:
    """Content-free view for ``rubyctl firewall status``."""
    out = {"environment": None, "strict": None, "bound": None, "live": None}
    try:
        b = binding(data)
        out["bound"] = b[0] if b else None
        pol = policy(data)
        if pol is not None:
            out.update(environment=pol["environment"], strict=pol["strict"])
        out["live"] = require_live(Path(data))
    except FirewallError as exc:
        out["live"] = f"refused:{exc.code}"
    return out
