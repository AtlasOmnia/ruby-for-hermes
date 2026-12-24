"""Mission command service: the frozen W2 interface behind Controls and the trusted local CLI.

``command(data, op, payload, *, now) -> dict`` (``data`` = the Ruby workspace ``Path``, ``now`` aware).

* ``summary`` ``{}`` -> ``{ok: true, revision, enabled, capabilities: {local_brief, local_drafts, deadline_check,
  public_research: off|ask|auto}, missions: [{id, state, kind}], proposals: [{id, kind}]}``. Read-only. A mission
  whose state is ``failed`` also carries ``reason``, the engine's content-free code (issue #3).
* ``configure`` ``{revision, enabled, capabilities: <complete map>}``: modes and enablement only. Lanes, caps,
  expiry, catalogs, events, retention and the disclosure are untouched; ``public_research`` above ``off`` needs a
  current exact disclosure recorded by the local CLI (``disclosure_required`` otherwise).
* ``cancel`` / ``undo`` ``{revision, id}``; ``feedback`` ``{revision, id, label}`` (useful / not_useful / too_late /
  incorrect); ``decide`` ``{revision, id, accept}``; ``reset`` ``{revision}`` (learning).

Every mutation needs the current ``revision`` (compare-and-swap; a stale or replayed intent is refused) and returns
``{ok: true}`` or ``{ok: false, code}``. ``summary`` and the results of ``configure`` / ``cancel`` / ``undo`` carry
the OPTIONAL ``revocations_pending: true`` only while Ruby could not confirm that its mission revocations reached
Hands: the change is in force on this device (no mission work runs until reconciliation), nothing is claimed about
the external side. ``configure`` with ``enabled: true`` while Missions are already on is a mode save and never lifts
a STOP; turning Missions off and then on again (an explicit review in Controls) is the resume. Enabling or widening
is refused (``missions_held``) while Ruby's control gate is held. Accepting a learning proposal needs an open gate
(as feedback does); rejecting, reset and turning learning off are always available. Ids are immutable engine ids (``m-…`` mission generation, ``p-…``
proposal). Results never carry text, titles, paths or tokens, and there is no approve operation here: exact
preparation approval exists only in the interactive local CLI. Payload keys are exact; nothing in a payload can
name a path, a module, a command or a permission.

Beta 8 approval screen (:mod:`ruby.missions.proactive_controls`): ``proactive_state`` ``{}``, ``proactive_review``
``{action}`` and ``proactive_apply`` ``{action, stamp, ack_missions, ack_stop}`` record or withdraw the one fixed
personal ``meeting_brief`` consent (no web), with explicit separate acknowledgements for Missions setup / enable and
for resuming after a STOP. No revision is taken: the review's short-lived stamp binds the exact snapshot instead.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from ruby.missions import configuration as C, engine, feedback, policy

OPS = ("summary", "configure", "cancel", "undo", "feedback", "decide", "reset", "proactive_state", "proactive_review",
       "proactive_apply")
MAX_LISTED = 100
_MISSION_ID = re.compile(r"m-[0-9a-f]{24}")
_PROPOSAL_ID = re.compile(r"p-[0-9a-f]{16}")
_SHAPES = {"summary": set(), "configure": {"revision", "enabled", "capabilities"}, "cancel": {"revision", "id"},
           "undo": {"revision", "id"}, "feedback": {"revision", "id", "label"},
           "decide": {"revision", "id", "accept"}, "reset": {"revision"},
           "proactive_state": set(), "proactive_review": {"action"},
           "proactive_apply": {"action", "stamp", "ack_missions", "ack_stop"}}


def _deny(code: str) -> dict:
    return {"ok": False, "code": str(code)[:64]}


def _ok() -> dict:
    return {"ok": True}


def _revision(payload) -> int | None:
    r = payload.get("revision")
    return r if isinstance(r, int) and not isinstance(r, bool) and r >= 1 else None


def summary(data, now: datetime | None = None) -> dict:
    doc = C.load(data)
    caps = {n: (doc["capabilities"][n]["mode"] if doc else "off") for n in policy.EXECUTABLE}
    st = engine.status(Path(data))
    if st.get("ledger") == "refused":
        return _deny("ledger_" + str(st.get("reason")))
    missions = [{"id": m["mission_id"], "state": m["status"], "kind": m["recipe"],
                 **({"reason": m["reason"]} if m["status"] == "failed" else {})}
                for m in st.get("missions", [])][-MAX_LISTED:]
    proposals = [{"id": p["id"], "kind": p["kind"]} for p in feedback.proposals(Path(data))][:MAX_LISTED]
    out = {"ok": True, "revision": doc["revision"] if doc else 0, "enabled": bool(doc and doc["enabled"]),
           "capabilities": caps, "missions": missions, "proposals": proposals}
    if now is not None:   # Ruby's own content-free gate (None = open), so Controls can show "enabled but stopped"
        out["gate"] = C.gate_state(data, revision=None, now=now, hours=False)
    return _pending(data, out)


def _pending(data, out: dict) -> dict:
    if C.revocations_pending(data):
        out["revocations_pending"] = True
    return out


def _engine_receipt(res: dict) -> dict:
    if isinstance(res, dict) and res.get("ok") is True:
        return _ok()
    return _deny((res or {}).get("reason") or (res or {}).get("code") or "refused")


def command(data, op, payload, *, now: datetime) -> dict:
    """Dispatch one Controls / CLI operation; never raises for bad input (content-free denial instead)."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return _deny("bad_now")
    if op not in OPS:
        return _deny("unknown_op")
    if not isinstance(payload, dict) or set(payload) != _SHAPES[op]:
        return _deny("bad_payload")
    try:
        data = C.check_data(data)
        if op == "summary":
            return summary(data, now)
        if op.startswith("proactive_"):
            from ruby.missions import proactive_controls
            return proactive_controls.command(data, op, payload, now=now)
        revision = _revision(payload)
        if revision is None:
            return _deny("bad_revision")
        if op == "configure":
            if not isinstance(payload["enabled"], bool):
                return _deny("bad_payload")
            C.set_enabled(data, enabled=payload["enabled"], modes=payload["capabilities"], revision=revision,
                          now=now)
            return _pending(data, _ok())
        if op in ("cancel", "undo", "feedback"):
            mid = payload["id"]
            if not isinstance(mid, str) or not _MISSION_ID.fullmatch(mid):
                return _deny("bad_id")
            if op == "feedback":
                label = payload["label"]
                if label not in feedback.LABELS:
                    return _deny("bad_label")

                def act(doc):
                    gate = lambda: C.gate_state(data, revision=revision, now=now, hours=False) is None  # noqa: E731
                    return feedback.record_feedback(data, C.engine_settings(doc), mid, label, now=now, gate=gate)
                return _engine_receipt(C.consume(data, revision, act, now=now, invalidates=False))
            fn = engine.cancel if op == "cancel" else engine.undo
            res = _engine_receipt(C.consume(data, revision, lambda doc: fn(data, C.engine_settings(doc), mid,
                                                                           now=now),
                                            now=now, invalidates=True, restrictive=True))
            return _pending(data, res) if res.get("ok") is True else res
        if op == "decide":
            pid, accept = payload["id"], payload["accept"]
            if not isinstance(pid, str) or not _PROPOSAL_ID.fullmatch(pid) or not isinstance(accept, bool):
                return _deny("bad_payload")
            gate = lambda: C.gate_state(data, revision=revision, now=now, hours=False) is None  # noqa: E731
            return _engine_receipt(C.consume(
                data, revision, lambda doc: feedback.decide_proposal(data, C.engine_settings(doc), pid,
                                                                     accept=accept, now=now, gate=gate),
                now=now, invalidates=False))
        if op == "reset":
            return _engine_receipt(C.consume(data, revision,
                                             lambda doc: feedback.reset(data, C.engine_settings(doc), now=now),
                                             now=now, invalidates=False))
    except C.ConfigError as exc:
        return _deny(exc.code)
    except Exception as exc:  # noqa: BLE001 — never leak detail across the dashboard boundary
        return _deny("internal_" + type(exc).__name__)
    return _deny("unknown_op")
