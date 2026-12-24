"""Source firewall (planning logic ``firewall``): keep production, demo and synthetic data apart at the trusted boundary.

Policy is explicit and operator-owned: the ``firewall`` block of ``collectors.json`` (schema ``ruby-firewall/v1``)::

    "firewall": {"environment": "production" | "demo" | "synthetic", "strict": true,
                 "sources": {"<source>": "production" | "demo" | "synthetic", ...}}

No block = legacy behaviour, unchanged. With a block, every enabled section gets an :class:`Admission` stamp at
parse time (``collectors.config.parse``); each collector checks it (``collectors.base.admit``) before any I/O, so a
refused source is never read. Provenance never comes from names or record contents, only from config structure:

- ``live``: a fixed real endpoint / store (Almanac app, Todoist / Open-Meteo public API, ``~/Library/Mail``, Apple
  Notes). Provenance ``production``; declaring it anything else is a contradiction (ConfigError).
- ``seam``: a documented harness seam is set (``almanac.json_dir``, ``base_url``, both mail store paths). Provenance
  is the declaration (demo / synthetic); undeclared = ``unknown``; declaring it ``production`` is a contradiction.
- ``mixed``: part seam, part live (one mail path only; travel on ``json_dir`` with the live OSRM fallback on).
  Always refused.
- ``path``: an operator path (bills file, Obsidian vault, unknown sources). Provenance is the declaration, else
  ``unknown``.

Admission: ``production`` admits only production; ``demo`` admits demo + synthetic; ``synthetic`` admits synthetic.
``unknown`` is refused in strict mode (the default) and permitted otherwise; ``mixed`` is always refused. Strict mode
turns any refused enabled source into a ConfigError, so the whole config fails closed (tick: ``held/config_invalid``).

Reusable guards for other paths (parent wiring): :func:`admit`, :func:`admit_records`, :func:`check_output` /
:func:`require_output` (live vs simulated sinks), :func:`guard_collectors`, :func:`input_provenances`,
:func:`bind_store` (lazy ``planning_firewall_binding``) and :func:`log_refusals` (lazy ``planning_firewall_events``,
content-free codes only). Nothing here commits the caller's transaction.
"""
from __future__ import annotations

import re
from datetime import datetime

from .schedule import to_local

SCHEMA = "ruby-firewall/v1"
PRODUCTION, DEMO, SYNTHETIC = "production", "demo", "synthetic"
ENVIRONMENTS = (PRODUCTION, DEMO, SYNTHETIC)
UNKNOWN, MIXED = "unknown", "mixed"
SINKS = ("live", "simulated")
KEY = "_firewall"  # section stamp; ``config.parse`` drops ``_`` keys from JSON, so the file cannot write one
ADMITS = {PRODUCTION: {PRODUCTION}, DEMO: {DEMO, SYNTHETIC}, SYNTHETIC: {SYNTHETIC}}
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_PRIORITY = ("mixed_source", "production_input", "non_production_input", "non_synthetic_input", "unknown_provenance")


class FirewallError(ValueError):
    """A refusal or invalid policy with a fixed, content-free code."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class Policy(dict):
    """Parsed policy. A dict subclass so it stays JSON-serialisable, but JSON can never produce one."""


class Admission(dict):
    """Per-section verdict: source, provenance, admitted, reason, environment."""


def parse_policy(block) -> Policy:
    if not isinstance(block, dict):
        raise FirewallError("firewall_invalid", "block must be an object")
    keys = {k for k in block if not str(k).startswith("_")}
    if keys - {"schema", "environment", "strict", "sources"}:
        raise FirewallError("firewall_invalid", f"unknown keys {sorted(keys - {'schema', 'environment', 'strict', 'sources'})}")
    if block.get("schema", SCHEMA) != SCHEMA:
        raise FirewallError("firewall_invalid", f"schema must be {SCHEMA}")
    env, strict, sources = block.get("environment"), block.get("strict", True), block.get("sources", {})
    if env not in ENVIRONMENTS:
        raise FirewallError("firewall_invalid", f"environment must be one of {ENVIRONMENTS}")
    if not isinstance(strict, bool):
        raise FirewallError("firewall_invalid", "strict must be true or false")
    if not isinstance(sources, dict) or not all(isinstance(k, str) and v in ENVIRONMENTS for k, v in sources.items()):
        raise FirewallError("firewall_invalid", f"sources must map source -> one of {ENVIRONMENTS}")
    return Policy(environment=env, strict=strict, sources=dict(sources))


def structure(source: str, sec: dict, cfg: dict) -> str:
    """``live`` / ``seam`` / ``mixed`` / ``path`` from the config keys the collector will actually use."""
    json_dir = bool((cfg.get("almanac") or {}).get("json_dir"))
    if source in ("calendar", "reminders", "calendar_places"):
        return "seam" if json_dir else "live"
    if source == "travel":  # Almanac travel items, then the live Nominatim / OSRM fallback unless it is off
        if not json_dir:
            return "live"
        return MIXED if (sec.get("osrm") or {}).get("enabled", True) else "seam"
    if source in ("todoist", "weather"):
        return "seam" if sec.get("base_url") else "live"
    if source == "mail":
        n = sum(1 for k in ("mail_home", "accounts_db") if sec.get(k))
        return ("live", MIXED, "seam")[n]
    if source in ("notes_apple", "notes_notion", "notes_evernote",   # issue #40: the apps' own servers
                  "notes_keepworkspace"):                              # (Keep for Workspace: Google's fixed hosts)
        return "live"
    return "path"


def provenance(source: str, sec: dict, cfg: dict, policy: Policy) -> str:
    st, declared = structure(source, sec, cfg), policy["sources"].get(source)
    if st == MIXED:
        return MIXED
    if st == "live":
        if declared not in (None, PRODUCTION):
            raise FirewallError("firewall_contradiction", f"{source} reads a live source")
        return PRODUCTION
    if st == "seam" and declared == PRODUCTION:
        raise FirewallError("firewall_contradiction", f"{source} uses a harness seam")
    return declared or UNKNOWN


def admit(policy: Policy | None, prov: str) -> tuple[bool, str]:
    """The generic guard: may input of provenance ``prov`` enter this environment? -> (admitted, reason code)."""
    if policy is None:
        return True, "no_policy"
    if prov == MIXED:
        return False, "mixed_source"
    if prov not in ENVIRONMENTS:
        return (False, "unknown_provenance") if policy["strict"] else (True, "unknown_permitted")
    env = policy["environment"]
    if prov in ADMITS[env]:
        return True, "match"
    if env == PRODUCTION:
        return False, "non_production_input"
    return False, "production_input" if prov == PRODUCTION else "non_synthetic_input"


def admitted(sec) -> bool:
    gate = sec.get(KEY) if isinstance(sec, dict) else None
    return isinstance(gate, Admission) and bool(gate["admitted"])


def policy_of(cfg) -> Policy | None:
    pol = cfg.get("firewall") if isinstance(cfg, dict) else None
    return pol if isinstance(pol, Policy) else None


def apply(cfg: dict, block, sources) -> Policy:
    """Called by ``collectors.config.parse``: stamp every enabled section; strict = raise on any refusal."""
    policy = parse_policy(block)
    cfg["firewall"] = policy
    refused = []
    for source in sources:
        sec = cfg.get(source)
        if not isinstance(sec, dict) or sec.get("enabled", True) is False:
            continue
        prov = provenance(source, sec, cfg, policy)
        ok, reason = admit(policy, prov)
        sec[KEY] = Admission(source=source, provenance=prov, admitted=ok, reason=reason,
                             environment=policy["environment"])
        if not ok:
            refused.append(f"{source}={reason}")
    if policy["strict"] and refused:
        raise FirewallError("firewall_refused", ", ".join(sorted(refused)))
    return policy


def refusals(cfg: dict) -> list[Admission]:
    return sorted((v[KEY] for v in cfg.values() if isinstance(v, dict) and isinstance(v.get(KEY), Admission)
                   and not v[KEY]["admitted"]), key=lambda a: a["source"])


def guard_collectors(cfg: dict, fns: dict) -> dict:
    """Wrap ``snapshot`` collector callables so a refused (or unstamped) section is never called. No policy: ``fns``."""
    if policy_of(cfg) is None:
        return fns
    from .collectors import base

    def wrap(source, fn):
        def run(sec, now, *rest):
            return fn(sec, now, *rest) if admitted(sec) else base.failed(source, "firewall_refused")
        return run
    return {source: wrap(source, fn) for source, fn in fns.items()}


def input_provenances(cfg: dict, snap: dict) -> set:
    """Provenances of the sources that actually delivered records into ``snap`` (unstamped = ``unknown``)."""
    if policy_of(cfg) is None:
        return set()
    out = set()
    for c in snap.get("coverage") or []:
        if c.get("n"):
            gate = (cfg.get(c.get("source")) or {}).get(KEY)
            out.add(gate["provenance"] if isinstance(gate, Admission) else UNKNOWN)
    return out


def admit_records(policy: Policy | None, prov: str, records: list) -> tuple[list, str | None]:
    """Batch guard for other ingestion paths: all records or none, by the batch's trusted provenance."""
    ok, reason = admit(policy, prov)
    return (list(records), None) if ok else ([], reason)


def check_output(policy: Policy | None, sink: str, provenances) -> tuple[bool, str]:
    """May an output built from ``provenances`` go to ``sink``? ``live`` (sends, external writes) needs a production
    environment and admitted inputs; ``simulated`` (dry runs, shadow) needs admitted inputs only."""
    if policy is None:
        return True, "no_policy"
    if sink not in SINKS:
        return False, "unknown_sink"
    if sink == "live" and policy["environment"] != PRODUCTION:
        return False, "non_production_environment"
    verdicts = [admit(policy, p) for p in sorted(provenances)]
    failed = {r for ok, r in verdicts if not ok}
    for reason in _PRIORITY:
        if reason in failed:
            return False, reason
    if sink == "simulated":
        return True, "simulated"
    return True, "unknown_permitted" if any(r == "unknown_permitted" for _, r in verdicts) else "match"


def require_output(policy: Policy | None, sink: str, provenances) -> None:
    ok, reason = check_output(policy, sink, provenances)
    if not ok:
        raise FirewallError(reason)


def _local(now: datetime) -> str:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be an aware datetime")
    return to_local(now).isoformat(timespec="seconds")


BINDING = "planning_firewall_binding"


def verify_binding(bound: tuple | None, policy: Policy | None) -> str:
    """``bound`` = ``(environment, strict)`` of a store binding or None. A bound store needs a policy of the same
    environment and never accepts a strict -> non-strict downgrade. -> ``unbound`` / ``match``; raises otherwise."""
    if bound is None:
        return "unbound"
    if policy is None:
        raise FirewallError("store_policy_missing")
    if policy["environment"] != bound[0]:
        raise FirewallError("store_environment_mismatch")
    if bound[1] and not policy["strict"]:
        raise FirewallError("store_strict_downgrade")
    return "match"


def read_binding(conn) -> tuple | None:
    """``(environment, strict)`` or None; never creates anything (a legacy store stays untouched)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (BINDING,)).fetchone() is None:
        return None
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({BINDING})")}
    row = conn.execute(f"SELECT environment, {'strict' if 'strict' in cols else '1'} FROM {BINDING} "
                       "WHERE id = 1").fetchone()          # a pre-strict binding row counts as strict (fail closed)
    return None if row is None else (row[0], bool(row[1]))


def bind_store(conn, policy: Policy | None, now: datetime) -> str:
    """Pin the caller's store to one environment. -> ``unbound`` / ``bound`` / ``match``; mismatch raises
    ``store_environment_mismatch``; a bound store with no policy raises ``store_policy_missing``; a strict binding
    refuses a non-strict policy (``store_strict_downgrade``) and a non-strict one ratchets to strict. Without a
    policy nothing is created or written (legacy stores keep their schema)."""
    at = _local(now)
    bound = read_binding(conn)
    if policy is None:
        return verify_binding(bound, None)
    conn.execute(f"CREATE TABLE IF NOT EXISTS {BINDING} (id INTEGER PRIMARY KEY CHECK (id = 1), "
                 "environment TEXT NOT NULL, bound_at TEXT NOT NULL, strict INTEGER NOT NULL DEFAULT 1)")
    if "strict" not in {r[1] for r in conn.execute(f"PRAGMA table_info({BINDING})")}:
        conn.execute(f"ALTER TABLE {BINDING} ADD COLUMN strict INTEGER NOT NULL DEFAULT 1")
    if bound is None:
        conn.execute(f"INSERT INTO {BINDING} (id, environment, bound_at, strict) VALUES (1, ?, ?, ?)",
                     (policy["environment"], at, int(policy["strict"])))
        return "bound"
    verify_binding(bound, policy)
    if policy["strict"] and not bound[1]:
        conn.execute(f"UPDATE {BINDING} SET strict = 1 WHERE id = 1")
    return "match"


def log_refusals(conn, cfg: dict, now: datetime, *, where: str) -> int:
    """Append one content-free row per refused section (codes only). -> rows written."""
    at = _local(now)
    if not isinstance(where, str) or not _CODE.match(where):
        raise ValueError("where must be a short code")
    conn.execute("CREATE TABLE IF NOT EXISTS planning_firewall_events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, "
                 "where_ TEXT NOT NULL, source TEXT NOT NULL, provenance TEXT NOT NULL, reason TEXT NOT NULL)")
    rows = [(at, where, a["source"], a["provenance"], a["reason"]) for a in refusals(cfg)
            if all(_CODE.match(str(x)) for x in (a["source"], a["provenance"], a["reason"]))]
    conn.executemany("INSERT INTO planning_firewall_events (at, where_, source, provenance, reason) VALUES (?, ?, ?, ?, ?)",
                     rows)
    return len(rows)
