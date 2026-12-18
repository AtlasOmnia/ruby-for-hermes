"""Local mission CLI: enrollment, preview, inspection, the authorized artifact viewer and preparation-only approvals.

Run from a trusted core checkout (``scripts/ruby_mission_setup.py``) against an explicit workspace:

  ruby_mission_setup.py --data-dir ABS status | preview | inspect [MISSION] | approvals
  ruby_mission_setup.py --data-dir ABS run-once                             (interactive terminal only)
  ruby_mission_setup.py --data-dir ABS setup --revision N --input FILE        (interactive)
  ruby_mission_setup.py --data-dir ABS catalog add|update --revision N --input FILE
  ruby_mission_setup.py --data-dir ABS catalog remove --revision N --id CATALOG
  ruby_mission_setup.py --data-dir ABS event add|update --revision N --input FILE
  ruby_mission_setup.py --data-dir ABS event remove --revision N --id SERIES:OCCURRENCE
  ruby_mission_setup.py --data-dir ABS disclose --revision N                  (interactive)
  ruby_mission_setup.py --data-dir ABS enable --revision N [--preset suggested|keep]   (interactive)
  ruby_mission_setup.py --data-dir ABS disable --revision N
  ruby_mission_setup.py --data-dir ABS approve MISSION --revision N           (interactive)
  ruby_mission_setup.py --data-dir ABS read ARTIFACT                          (interactive terminal only)
  ruby_mission_setup.py --data-dir ABS cancel|undo MISSION --revision N
  ruby_mission_setup.py --data-dir ABS feedback MISSION LABEL --revision N
  ruby_mission_setup.py --data-dir ABS learning on|off --revision N
  ruby_mission_setup.py --data-dir ABS proposal accept|reject PROPOSAL --revision N
  ruby_mission_setup.py --data-dir ABS reset --revision N
  ruby_mission_setup.py --data-dir ABS proactive status | disable
  ruby_mission_setup.py --data-dir ABS proactive enable [--lanes L,..] [--kinds K,..] [--horizon H] [--calls N]
                        [--previews N] [--days D]                         (interactive)
  ruby_mission_setup.py --data-dir ABS proactive show                         (interactive terminal only)

"Interactive" means a local human challenge: stdin and stdout must both be a terminal, the exact change is shown
with a one-time code, and only typing that code back applies it. ``enable`` names a STOP that is on record (it
resumes Missions) and binds its exact marker: a STOP that changes before the code is typed refuses the enable.
``run-once`` runs one fire now, for offline (local-catalog) setups only, through exactly the scheduled worker's
gates (enabled, revocation fence, HOLD, STOP, firewall, hours, caps, lease); it prints counts, never text, and
exports nothing. It never runs proactive preparation (with a proactive consent it reports it as skipped). Approval here is preparation-only (the engine's
exact plan digest); nothing in this CLI sends, writes to a provider or mints a grant. Exit 0 = done, 1 = refused,
2 = usage.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from ruby import win_io
from ruby.missions import configuration as C, engine, feedback, permissions, policy, service

MAX_INPUT = 4 * 1024 * 1024
RETENTION_TEXT = ("Retention: each packet stays readable for at most {days} days (or until its decision deadline "
                  "passes and it is superseded); content-free history is kept {meta} days. Cleanup consent: {consent}"
                  " - with consent Ruby removes only exact, unedited packet files it created; edited or user-owned "
                  "files are never removed.")
DISCLOSURE_TEXT = ("Public research disclosure: when a mission for these catalogs runs, Ruby makes plain HTTPS GET "
                   "requests (no cookies, credentials, proxies or redirects) to exactly the URLs below. Event titles, "
                   "goals and local notes are never sent; responses are kept on this device only.\n"
                   "What others can still see: each listed host (and anyone on the network path, such as your Wi-Fi "
                   "or internet provider) sees your IP address and the time of each request; the hosts see the "
                   "exact URL; the network path sees the host name (TLS SNI) and your system's DNS resolver sees a "
                   "lookup for it. Every request identifies itself with the User-Agent \"{agent}\". Timing can hint "
                   "at your plans: reads happen only while a mission for that event is being prepared (within "
                   "{lead} hours before its decision deadline, inside your hours, at most {reads} reads per mission "
                   "and {per_day} missions per day).")


PENDING_NOTICE = ("Applied on this device: no mission work runs. Ruby could not confirm that Ruby Hands received the "
                  "matching revocation yet, so an earlier approved mission action is not confirmed cancelled. Ruby "
                  "retries automatically; work resumes only after that is confirmed.")


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def challenge(lines, *, stdin, stdout) -> bool:
    """Show ``lines`` and a one-time code on the terminal; True only when the human types the code back."""
    if not (_isatty(stdin) and _isatty(stdout)):
        raise Refused("not_interactive")
    code = secrets.token_hex(3).upper()
    for line in lines:
        stdout.write(_inert(line) + "\n")
    stdout.write(f"To apply exactly this, type {code} and press Enter (anything else cancels): ")
    stdout.flush()
    answer = stdin.readline()
    if not secrets.compare_digest(answer.strip(), code):
        raise Refused("not_confirmed")
    return True


def _inert(text: str) -> str:
    return "".join(ch if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf") else "\ufffd"
                   for ch in str(text))


def _read_input(path_text: str) -> dict:
    path = Path(path_text)
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
    except OSError:
        raise Refused("input_unreadable") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_INPUT or (os.name == "posix" and st.st_uid != os.getuid()):
            raise Refused("input_unsafe")
        if os.name == "nt":                  # owner and DACL: this user's file that nobody else can modify
            try:
                permissions.check_fd(fd, private=False)
            except permissions.UnsafeStorage:
                raise Refused("input_unsafe") from None
        raw = os.read(fd, MAX_INPUT + 1)
    finally:
        os.close(fd)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("input_invalid") from None
    if not isinstance(doc, dict):
        raise Refused("input_invalid")
    return doc


def _doc(data) -> dict:
    doc = C.load(data)
    if doc is None:
        raise Refused("not_set_up")
    return doc


def _print(stdout, obj) -> None:
    stdout.write(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- read-only views

def status_view(data, *, now: datetime) -> dict:
    doc = C.load(data)
    out = {"summary": service.summary(data), "set_up": doc is not None}
    if doc is not None:
        settings = C.engine_settings(doc)
        out.update({
            "gate": C.gate_state(data, revision=doc["revision"], now=now) or "open",
            "policy_revision": doc["policy_revision"], "lanes": doc["lanes"], "caps": policy.load_settings(
                settings).caps, "retention": doc["retention"], "disclosure_current": C.disclosure_current(doc),
            "consent_at": doc["consent_at"], "stop_on_record": C.stop_on_record(data, doc),
            "catalogs": {cid: {"kind": c["kind"], "public_hosts": sorted(c["allowed_hosts"]) if any(
                "url" in s for s in c["sources"]) else []} for cid, c in sorted(doc["catalogs"].items())},
            "events": [{"id": e["id"], "revision": e["revision"], "kind": e["kind"], "lane": e["lane"],
                        "deadline": e["deadline"], "catalog_id": e["catalog_id"]} for e in C.event_list(doc)],
            "permissions": policy.effective_permissions(settings, now=now)})
    return out


def preview_view(data, *, now: datetime) -> dict:
    """What the next fire would do for each enrolled event (local view: titles shown, no fetch, no writes)."""
    doc = _doc(data)
    cfg = policy.load_settings(C.engine_settings(doc))
    lead = cfg.caps["lead_hours"]
    rows = []
    for raw in C.event_list(doc):
        ev = policy.parse_event(raw)
        plan = policy.plan_for(cfg, ev, now=now)
        left = (ev.deadline - now).total_seconds() / 3600.0
        window = ("too_close" if ev.deadline - now < policy.LATEST_START else
                  "not_yet" if left > lead else "in_window")
        cat = doc["catalogs"][ev.catalog_id]
        rows.append({"id": ev.id, "revision": ev.revision, "title": ev.title, "kind": ev.kind, "lane": ev.lane,
                     "deadline": raw["deadline"], "latest_start": (ev.deadline - policy.LATEST_START).isoformat(),
                     "window": window, "mode": plan.mode, "reason": plan.reason,
                     "capabilities": list(plan.capabilities), "outputs": list(plan.outputs),
                     "sources": [{"id": s["id"], "role": s["role"], "where": s["url"] if "url" in s else "local"}
                                 for s in cat["sources"]]})
    return {"gate": C.gate_state(data, revision=doc["revision"], now=now) or "open", "events": rows}


# ---------------------------------------------------------------- interactive operations

def _approve(data, mission_id: str, revision: int, *, now, stdin, stdout) -> dict:
    doc = _doc(data)
    pending = {p["mission_id"]: p for p in engine.pending_approvals(data)}
    p = pending.get(mission_id)
    if p is None:
        raise Refused("not_waiting")
    ev = doc["events"].get(p["occurrence_id"])
    challenge([f"Approve PREPARATION ONLY for mission {p['mission_id']} (generation {p['generation']}).",
               f"Event: {ev['title'] if ev else p['occurrence_id']} ({p['recipe']}, lane {p['lane']}, revision "
               f"{p['revision']})",
               f"Capabilities: {', '.join(p['capabilities'])}",
               f"Outputs (local drafts, never sent): {', '.join(p['outputs'])}",
               f"Expires: {p['expires_at']}   Plan digest: {p['plan_digest']}",
               "Nothing is sent, written to any service or scheduled by this approval."], stdin=stdin, stdout=stdout)

    def act(cur):
        gate = lambda: C.gate_state(data, revision=revision, now=now, hours=False) is None  # noqa: E731
        return engine.approve_preparation(data, C.engine_settings(cur), mission_id, plan_digest=p["plan_digest"],
                                          now=now, gate=gate)
    res = C.consume(data, revision, act, now=now, invalidates=False)
    if res.get("ok") is not True:
        raise Refused(res.get("reason") or "refused")
    return {"ok": True, "mission_id": mission_id}


def _with_pending(data, out: dict) -> dict:
    if C.revocations_pending(data):
        out.update({"revocations_pending": True, "notice": PENDING_NOTICE})
    return out


def _enable(data, revision: int, preset: str, *, now, stdin, stdout) -> dict:
    doc = _doc(data)
    modes = C.suggested_modes(doc) if preset == "suggested" else {n: doc["capabilities"][n]["mode"]
                                                                   for n in policy.EXECUTABLE}
    proposed = dict(doc, enabled=True, capabilities={n: dict(doc["capabilities"][n], mode=modes[n])
                                                    for n in policy.EXECUTABLE})
    if not C._narrows(doc, proposed) and C.control_code(data, now) is not None:
        raise Refused("missions_held")                 # Ruby is paused: nothing to review, nothing changes
    marker = C.stop_fingerprint(data)
    if marker == "unreadable":
        raise Refused("missions_held")
    stop_at = C.stop_on_record(data, doc)
    stop_lines = [f"A STOP from {stop_at} is on record; enabling resumes Missions after it."] if stop_at else []
    caps = policy.load_settings(C.engine_settings(doc)).caps
    challenge(["Enable Ruby missions (local preparation only; nothing is sent or scheduled for you).", *stop_lines,
               f"Lanes: {', '.join(doc['lanes'])}",
               "Modes: " + ", ".join(f"{k}={v}" for k, v in sorted(modes.items())),
               f"Caps: {caps['missions_per_day']} missions/day, {caps['public_reads_per_mission']} public reads/"
               f"mission, {caps['invocation_seconds']} s per run, {caps['retries']} retries",
               RETENTION_TEXT.format(days=caps["artifact_days"], meta=caps["metadata_days"],
                                     consent="yes" if doc["retention"]["cleanup_consent"] else "no")],
              stdin=stdin, stdout=stdout)
    new = C.set_enabled(data, enabled=True, modes=modes, revision=revision, now=now, stop_marker=marker)
    return _with_pending(data, {"ok": True, "revision": new["revision"]})


def _disclose(data, revision: int, *, now, stdin, stdout) -> dict:
    doc = _doc(data)
    digest = C.disclosure_digest(doc)
    if digest is None:
        raise Refused("no_public_source")
    caps = policy.load_settings(C.engine_settings(doc)).caps
    from ruby.missions import transport
    lines = [DISCLOSURE_TEXT.format(agent=transport.USER_AGENT, lead=caps["lead_hours"],
                                    reads=caps["public_reads_per_mission"], per_day=caps["missions_per_day"])]
    for p in C.public_sources(doc):
        lines.append(f"Catalog {p['catalog_id']}: hosts {', '.join(p['hosts'])}")
        lines += [f"  GET {u}" for u in p["urls"]]
    lines.append(f"Disclosure digest: {digest}")
    challenge(lines, stdin=stdin, stdout=stdout)
    new = C.acknowledge_disclosure(data, digest=digest, revision=revision, now=now)
    return {"ok": True, "revision": new["revision"]}


def _setup(data, payload, revision: int, *, now, stdin, stdout) -> dict:
    caps = dict(policy.DEFAULT_CAPS, **(payload.get("caps") or {})) if isinstance(payload.get("caps", {}), dict) \
        else policy.DEFAULT_CAPS
    challenge(["Set up Ruby missions (stays disabled until you run `enable`).",
               f"Lanes: {', '.join(map(str, payload.get('lanes') or []))}",
               RETENTION_TEXT.format(days=caps.get("artifact_days"), meta=caps.get("metadata_days"),
                                     consent="yes" if payload.get("cleanup_consent") is True else "no")],
              stdin=stdin, stdout=stdout)
    new = C.setup(data, payload, revision=revision, now=now)
    return {"ok": True, "revision": new["revision"]}


def _read(data, artifact_id: str, *, now, stdout) -> dict:
    if not _isatty(stdout):
        raise Refused("not_interactive")
    doc = _doc(data)
    from ruby import controls
    if controls._held(data, now):
        raise Refused("held")
    res = engine.read_artifact(data, C.engine_settings(doc), artifact_id, now=now)
    if res.get("ok") is not True:
        raise Refused(res.get("reason") or "refused")
    if controls._held(data, now) or not _isatty(stdout):      # re-check immediately before display
        raise Refused("held")
    stdout.write(_inert(res["text"]).rstrip("\n") + "\n")
    return {"ok": True}


def _run_once(data, *, now, stdout) -> dict:
    """One fire now through the scheduled worker's own gates; offline (local-catalog) setups only."""
    if not _isatty(stdout):
        raise Refused("not_interactive")
    doc = _doc(data)
    if C.public_sources(doc):
        raise Refused("public_sources_enrolled")      # run-once never makes a network request
    from ruby.missions import worker

    def no_network(_hosts):
        raise Refused("public_sources_enrolled")
    out = worker.run(data, now=now, fetch_factory=no_network, prep=False)   # never runs proactive preparation
    keep = ("status", "reason", "admitted", "completed", "waiting_approval", "cancelled", "superseded", "expired",
            "failed", "retry", "needs_review", "blocked", "deferred")
    res = {k: out[k] for k in keep if k in out}
    res["ok"] = out.get("status") == "ran"             # disabled / gated / busy / refused: nothing ran (exit 1)
    res["ready"] = len(out.get("notify") or [])
    if "proactive" in out:                             # only with a proactive consent: {"state": "skipped", ...}
        res["proactive"] = out["proactive"]
    return _with_pending(data, res)


def _proactive(a, data: Path, *, now, stdin, stdout) -> dict:
    """Beta 8: ``proactive status|enable|disable|show``. ``enable`` shows the exact disclosure (lanes, kinds, the
    local model, request limits and expiry) and needs the human to type back
    the one-time code. ``show`` prints the ready local previews (re-checked against the current consent)."""
    from ruby.missions import proactive as P
    try:
        if a.action == "status":
            return P.status(data, now=now)
        if a.action == "disable":
            if P._dir(data) is None:
                raise Refused("not_set_up")
            with C.locked(data):
                return P.disable(data, now=now)
        if a.action == "show":
            if not (_isatty(stdin) and _isatty(stdout)):
                raise Refused("not_interactive")
            shown = P.previews(data, now=now)
            for p in shown:
                stdout.write(_inert(P.render(p)) + "\n\n")
            return {"ok": True, "previews": len(shown)}
        doc = _doc(data)
        if C.control_code(data, now) is not None:
            raise Refused("missions_held")
        stop = C.stop_fingerprint(data)
        prior = P.load(data)
        lanes = (a.lanes if a.lanes is not None else "personal").split(",")
        kinds = (a.kinds if a.kinds is not None else "meeting_brief").split(",")
        from ruby.missions import proactive_local
        route = proactive_local.configured(data)
        p = P.payload(lanes=lanes, kinds=kinds, horizon_hours=a.horizon if a.horizon is not None else 72,
                      calls=a.calls if a.calls is not None else 12,
                      previews=a.previews if a.previews is not None else 3, model=route,
                      days=a.days if a.days is not None else 7)
        lines, digest = P.disclosure(p)
        challenge(["Enable PROACTIVE preparation (local previews only; nothing is booked, bought, sent or approved).",
                   *lines, f"Disclosure digest: {digest}"], stdin=stdin, stdout=stdout)
        with C.locked(data) as d:
            if C._check_file(d / "proactive-controls-cleanup.json"):
                raise Refused("cleanup_pending")

            def unchanged(_candidate):
                if C.stop_fingerprint(data) != stop or P.load(data) != prior or _doc(data) != doc:
                    raise Refused("state_changed")
            return P.enable(data, p, digest=digest, now=now, before_write=unchanged)
    except OSError:
        raise Refused("storage_error") from None
    except P.ProactiveError as exc:
        raise Refused(exc.code) from None


# ---------------------------------------------------------------- argument parsing

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ruby_mission_setup.py", add_help=True)
    ap.add_argument("--data-dir", required=True)
    sub = ap.add_subparsers(dest="verb", required=True)
    for name in ("status", "preview", "approvals", "run-once"):
        sub.add_parser(name)
    p = sub.add_parser("inspect")
    p.add_argument("mission", nargs="?")
    p = sub.add_parser("setup")
    p.add_argument("--revision", type=int, required=True)
    p.add_argument("--input", required=True)
    for name in ("catalog", "event"):
        p = sub.add_parser(name)
        p.add_argument("action", choices=("add", "update", "remove"))
        p.add_argument("--revision", type=int, required=True)
        p.add_argument("--input")
        p.add_argument("--id")
    for name in ("disclose", "disable", "reset"):
        sub.add_parser(name).add_argument("--revision", type=int, required=True)
    p = sub.add_parser("enable")
    p.add_argument("--revision", type=int, required=True)
    p.add_argument("--preset", choices=("suggested", "keep"), default="suggested")
    for name in ("approve", "cancel", "undo"):
        p = sub.add_parser(name)
        p.add_argument("mission")
        p.add_argument("--revision", type=int, required=True)
    p = sub.add_parser("read")
    p.add_argument("artifact")
    p = sub.add_parser("feedback")
    p.add_argument("mission")
    p.add_argument("label", choices=feedback.LABELS)
    p.add_argument("--revision", type=int, required=True)
    p = sub.add_parser("learning")
    p.add_argument("state", choices=("on", "off"))
    p.add_argument("--revision", type=int, required=True)
    p = sub.add_parser("proposal")
    p.add_argument("decision", choices=("accept", "reject"))
    p.add_argument("proposal")
    p.add_argument("--revision", type=int, required=True)
    p = sub.add_parser("proactive")           # Beta 8: separate opt-in proactive preparation (local previews)
    p.add_argument("action", choices=("status", "enable", "disable", "show"))
    p.add_argument("--lanes")
    p.add_argument("--kinds")
    p.add_argument("--horizon", type=int)
    p.add_argument("--calls", type=int)
    p.add_argument("--previews", type=int)
    p.add_argument("--days", type=int)
    return ap


def _dispatch(a, data: Path, *, now, stdin, stdout) -> dict:
    v = a.verb
    if v == "status":
        return status_view(data, now=now)
    if v == "preview":
        return preview_view(data, now=now)
    if v == "approvals":
        return {"approvals": engine.pending_approvals(data)}
    if v == "run-once":
        return _run_once(data, now=now, stdout=stdout)
    if v == "inspect":
        return engine.inspect(data, a.mission) if a.mission else engine.status(data)
    if v == "setup":
        return _setup(data, _read_input(a.input), a.revision, now=now, stdin=stdin, stdout=stdout)
    if v in ("catalog", "event"):
        if a.action == "remove":
            if not a.id:
                raise Refused("usage")
            fn = C.remove_catalog if v == "catalog" else C.remove_event
            return _with_pending(data, {"ok": True, "revision": fn(data, a.id, revision=a.revision, now=now)[
                "revision"]})
        if not a.input:
            raise Refused("usage")
        fn = C.put_catalog if v == "catalog" else C.put_event
        new = fn(data, _read_input(a.input), revision=a.revision, now=now, replace=a.action == "update")
        return {"ok": True, "revision": new["revision"]}
    if v == "disclose":
        return _disclose(data, a.revision, now=now, stdin=stdin, stdout=stdout)
    if v == "enable":
        return _enable(data, a.revision, a.preset, now=now, stdin=stdin, stdout=stdout)
    if v == "disable":
        return _with_pending(data, {"ok": True, "revision": C.set_enabled(
            data, enabled=False, modes=None, revision=a.revision, now=now)["revision"]})
    if v == "approve":
        return _approve(data, a.mission, a.revision, now=now, stdin=stdin, stdout=stdout)
    if v == "read":
        return _read(data, a.artifact, now=now, stdout=stdout)
    if v == "proactive":
        return _proactive(a, data, now=now, stdin=stdin, stdout=stdout)
    if v == "learning":
        gate = lambda: C.gate_state(data, revision=a.revision, now=now, hours=False) is None  # noqa: E731
        res = C.consume(data, a.revision, lambda doc: feedback.set_learning(
            data, C.engine_settings(doc), a.state == "on", now=now, gate=gate), now=now, invalidates=False)
        if res.get("ok") is not True:
            raise Refused(res.get("reason") or "refused")
        return {"ok": True}
    op, payload = {
        "cancel": lambda: ("cancel", {"revision": a.revision, "id": a.mission}),
        "undo": lambda: ("undo", {"revision": a.revision, "id": a.mission}),
        "feedback": lambda: ("feedback", {"revision": a.revision, "id": a.mission, "label": a.label}),
        "proposal": lambda: ("decide", {"revision": a.revision, "id": a.proposal, "accept": a.decision == "accept"}),
        "reset": lambda: ("reset", {"revision": a.revision}),
    }[v]()
    res = service.command(data, op, payload, now=now)
    if res.get("ok") is not True:
        raise Refused(res.get("code") or "refused")
    if res.get("revocations_pending"):
        res["notice"] = PENDING_NOTICE
    return res


def main(argv=None, *, stdin=None, stdout=None, now: datetime | None = None) -> int:
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    try:
        a = _parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    now = now or datetime.now(timezone.utc)
    try:
        data = C.check_data(a.data_dir)
        out = _dispatch(a, data, now=now, stdin=stdin, stdout=stdout)
    except Refused as exc:
        _print(stdout, {"ok": False, "code": exc.code})
        return 1
    except C.ConfigError as exc:
        _print(stdout, {"ok": False, "code": exc.code})
        return 1
    if a.verb != "read":
        _print(stdout, out)
    return 0 if not (isinstance(out, dict) and out.get("ok") is False) else 1
