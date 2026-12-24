"""Shared, text-free request contract for Ruby and its isolated action executor."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone

from . import authority

PROTOCOL = 2   # S17: v2 adds evidence_sources + taint; the executor ignores ``level`` (grants decide)
ALLOWLIST = ("todoist.reschedule", "todoist.set_priority")
# #37: day changes in another app, each behind its own Hands permission. Not offered to the judge as actions (they are
# not in ALLOWLIST); Ruby asks for them only from a verified reply (the day plan's ``tomorrow``).
CHANGERS = ("reminders.reschedule",)
UNDO = "hands.undo"
MAX_BATCH = 50
UNDO_WINDOW_S = 86400
REQUEST_TTL_S = 6 * 3600
MAX_REQUEST_TTL_S = 86400
LEVELS = ("ask", "act", "undo")
ORIGIN_LANES = ("personal", "business")
# Per-type rolling-24 h budgets. Hands enforces them (``hands.json`` may lower or raise them on its side); Ruby's brain
# checks the same defaults before it forms a proposal (``ruby.actions``).
DEFAULT_BUDGETS = {
    "todoist.reschedule": {"tasks_per_day": 60, "requests_per_day": 10},
    "todoist.set_priority": {"tasks_per_day": 30, "requests_per_day": 10},
    "reminders.reschedule": {"tasks_per_day": 20, "requests_per_day": 10},
}
REQUEST_KEYS = frozenset({
    "v", "request_id", "action_type", "params", "why_ref", "origin_lane", "level",
    "created_at", "expires_at", "evidence_sources", "taint",
})
TAINTS = ("none", "external")
STATUSES = ("executed", "undone", "rejected", "refused", "failed")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
WHY_REF_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}:[A-Za-z0-9_.:-]{1,64}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
FP_RE = re.compile(r"^[0-9a-f]{16}$")
UNDO_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Beta 5 mission namespace (reserved): a request whose id starts with ``msn_`` or whose ``why_ref`` starts with
# ``mission:`` is a mission request. Hands executes one only with its issuer-published binding
# (``ruby.hands.mission_guard``); it never falls back to the legacy path. ``build_request`` refuses the namespace.
MISSION_PREFIX = "msn_"
MISSION_WHY = "mission:"
MISSION_REQUEST_ID_RE = re.compile(r"^msn_[0-9a-f]{32}$")
# Beta 5 rollback fence: every mission-namespace request carries protocol version 3. A Beta 4 (or any pre-mission)
# executor accepts only ``v == 2`` and rejects it as ``schema:v`` before looking for a grant, so a rolled-back Hands
# can never run a mission request without its binding / revocation checks. A reserved request at ``v == 2`` is
# refused here too (``schema:v``): a mission request never downgrades to the legacy contract.
MISSION_PROTOCOL = 3


def is_mission_id(value) -> bool:
    return isinstance(value, str) and value.startswith(MISSION_PREFIX)


def is_reserved(doc) -> bool:
    """True when ``doc`` claims the mission namespace by either marker (a partial claim is still a mission request)."""
    if not isinstance(doc, dict):
        return False
    why = doc.get("why_ref")
    return is_mission_id(doc.get("request_id")) or (isinstance(why, str) and why.startswith(MISSION_WHY))


class ProtocolError(ValueError):
    """A request builder refusal carrying the contract's stable reason code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _require_aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware datetime required")
    return value


def _iso(value: datetime) -> str:
    return _require_aware(value).isoformat(timespec="seconds")


def _parse_aware(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _valid_date(value) -> bool:
    if not isinstance(value, str) or len(value) != 10 or _DATE_RE.fullmatch(value) is None:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _norm_due(due):
    if not isinstance(due, dict):
        return None
    return {key: due.get(key) for key in ("date", "datetime", "string", "is_recurring", "timezone")}


_DEADLINE_KEYS = frozenset({"date", "lang", "string"})


def deadline_of(task) -> tuple[str, str | None]:
    """``(state, date)`` for one API task: ``("date", "YYYY-MM-DD")``, ``("none", None)`` for an explicit null, else
    ``("unknown", None)`` (fail closed: an unreadable or missing deadline is never treated as no deadline). The one
    normalisation shared by Ruby's collector and the executor."""
    if not isinstance(task, dict) or "deadline" not in task:
        return "unknown", None
    value = task["deadline"]
    if value is None:
        return "none", None
    if (not isinstance(value, dict) or not set(value) <= _DEADLINE_KEYS or
            not all(v is None or isinstance(v, str) for v in value.values())):
        return "unknown", None
    raw = value.get("date")
    if not isinstance(raw, str) or not _valid_date(raw):
        return "unknown", None
    return "date", raw


def _norm_deadline(task) -> dict:
    state, value = deadline_of(task)
    return {"present": isinstance(task, dict) and "deadline" in task, "state": state, "date": value}


def fingerprint(task: dict) -> str:
    """Fingerprint the exact mutable task fields shared with Ruby's collector.

    S18 FR06 r1: the normalised deadline (key presence, state, date) is bound in, so a deadline edited after the user
    consented makes the executor's fresh read ``drift`` before any write. A request whose ``seen`` was computed by the
    older, deadline-free formula no longer matches and is refused (fail closed)."""
    value = {
        "content": task.get("content"),
        "description": task.get("description"),
        "priority": task.get("priority"),
        "updated_at": task.get("updated_at"),
        "due": _norm_due(task.get("due")),
        "deadline": _norm_deadline(task),
    }
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def never_reason(action_type: str) -> str | None:
    """Return the hard-coded refusal category before checking the allowlist."""
    if not isinstance(action_type, str):
        return None
    tokens = set(re.split(r"[._-]", action_type.lower()))
    blocked = (
        ("email_send", {"email", "mail", "gmail", "message", "messages", "sms", "imessage",
                         "telegram", "send", "reply", "forward"}),
        ("payment", {"pay", "payment", "payments", "transfer", "invoice", "bill_pay", "charge"}),
        ("booking", {"book", "booking", "reserve", "reservation", "rsvp"}),
        ("purchase", {"purchase", "buy", "order", "checkout", "cart"}),
        ("delete", {"delete", "remove", "erase", "destroy", "purge", "trash"}),
    )
    for reason, words in blocked:
        if tokens & words:
            return reason
    return None


def _contains_long_string(value) -> bool:
    if isinstance(value, str):
        return len(value) > 80
    if isinstance(value, dict):
        return any(_contains_long_string(key) or _contains_long_string(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_long_string(item) for item in value)
    return False


def validate_request(doc, now) -> tuple[bool, str]:
    """Validate an untrusted file-drop request in a stable, fail-closed order."""
    now = _require_aware(now)
    if not isinstance(doc, dict):
        return False, "schema:not_object"
    params = doc.get("params")
    task_docs = params.get("tasks", []) if isinstance(params, dict) else []
    if (doc.get("origin_lane") == "work" or bool(doc.get("work")) or
            (isinstance(task_docs, list) and any(
                isinstance(task, dict) and (task.get("lane") == "work" or bool(task.get("work")))
                for task in task_docs
            ))):
        return False, "never:work_lane"
    action_type = doc.get("action_type")
    if not isinstance(action_type, str):
        return False, "schema:action_type"
    reason = never_reason(action_type)
    if reason is not None:
        return False, f"never:{reason}"
    if action_type not in ALLOWLIST and action_type not in CHANGERS and action_type != UNDO:
        return False, "not_allowlisted"
    if action_type in CHANGERS and is_reserved(doc):
        return False, "not_allowlisted"     # missions never carry another app's day change
    if set(doc) != REQUEST_KEYS:
        return False, "schema:keys"
    version = doc.get("v")
    expected = MISSION_PROTOCOL if is_reserved(doc) else PROTOCOL
    if not isinstance(version, int) or isinstance(version, bool) or version != expected:
        return False, "schema:v"
    request_id = doc.get("request_id")
    if not isinstance(request_id, str) or REQUEST_ID_RE.fullmatch(request_id) is None:
        return False, "schema:request_id"
    why_ref = doc.get("why_ref")
    if not isinstance(why_ref, str) or WHY_REF_RE.fullmatch(why_ref) is None:
        return False, "schema:why_ref"
    if doc.get("origin_lane") not in ORIGIN_LANES:
        return False, "schema:origin_lane"
    level = doc.get("level")
    if (level not in LEVELS or (level == "undo") != (action_type == UNDO)):
        return False, "schema:level"
    created = _parse_aware(doc.get("created_at"))
    if created is None:
        return False, "schema:created_at"
    expires = _parse_aware(doc.get("expires_at"))
    if expires is None:
        return False, "schema:expires_at"
    if expires <= created or (expires - created).total_seconds() > MAX_REQUEST_TTL_S:
        return False, "schema:expires_at"
    if now >= expires:
        return False, "expired"
    if created > now + timedelta(seconds=300):
        return False, "schema:created_at"
    if _contains_long_string(doc):
        return False, "schema:string_too_long"
    sources = authority.clean_sources(doc.get("evidence_sources"))
    if sources is None or sources != doc.get("evidence_sources"):
        return False, "schema:evidence_sources"
    if doc.get("taint") not in TAINTS or doc.get("taint") != authority.taint_of(sources):
        return False, "schema:taint"    # provenance can be neither dropped nor rewritten at the boundary

    mission_undo = action_type == UNDO and is_mission_id(request_id)
    expected_params = {"undo_of"} if mission_undo else {"undo_token"} if action_type == UNDO else {"tasks"}
    if not isinstance(params, dict) or set(params) != expected_params:
        return False, "schema:params"
    if mission_undo:      # a mission undo names its original mission request; it never carries a token
        target = params.get("undo_of")
        if not isinstance(target, str) or MISSION_REQUEST_ID_RE.fullmatch(target) is None:
            return False, "schema:undo_of"
        return True, "ok"
    if action_type == UNDO:
        token = params.get("undo_token")
        if not isinstance(token, str) or UNDO_TOKEN_RE.fullmatch(token) is None:
            return False, "schema:undo_token"
        return True, "ok"

    tasks = params.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return False, "schema:tasks"
    if len(tasks) > MAX_BATCH:
        return False, "batch_too_large"
    task_keys = {"id", "seen", "due_date"} if action_type in ("todoist.reschedule", *CHANGERS) else {
        "id", "seen", "priority"
    }
    seen_ids = set()
    for item in tasks:
        if not isinstance(item, dict) or set(item) != task_keys:
            return False, "schema:task_keys"
        task_id = item.get("id")
        if not isinstance(task_id, str) or TASK_ID_RE.fullmatch(task_id) is None:
            return False, "schema:task_id"
        if task_id in seen_ids:
            return False, "schema:duplicate_task"
        seen_ids.add(task_id)
        seen = item.get("seen")
        if not isinstance(seen, str) or FP_RE.fullmatch(seen) is None:
            return False, "schema:seen"
        if action_type in ("todoist.reschedule", *CHANGERS):
            if not _valid_date(item.get("due_date")):
                return False, "schema:due_date"
        else:
            priority = item.get("priority")
            if not isinstance(priority, int) or isinstance(priority, bool) or priority not in (1, 2, 3, 4):
                return False, "schema:priority"
    return True, "ok"


def build_request(action_type, tasks, *, request_id, why_ref, origin_lane, level,
                  now, evidence_sources, ttl_s=REQUEST_TTL_S) -> dict:
    """Construct and validate the only request shape accepted by Hands (v2: provenance is mandatory). The mission
    namespace is reserved for :func:`build_mission_request` (``schema:reserved``)."""
    if is_reserved({"request_id": request_id, "why_ref": why_ref}):
        raise ProtocolError("schema:reserved")
    return _build(action_type, {"tasks": tasks}, request_id=request_id, why_ref=why_ref, origin_lane=origin_lane,
                  level=level, now=now, evidence_sources=evidence_sources, ttl_s=ttl_s)


def _build(action_type, params, *, request_id, why_ref, origin_lane, level, now, evidence_sources, ttl_s,
           version=PROTOCOL) -> dict:
    now = _require_aware(now)
    sources = authority.clean_sources(evidence_sources)
    doc = {
        "v": version,
        "request_id": request_id,
        "action_type": action_type,
        "params": params,
        "why_ref": why_ref,
        "origin_lane": origin_lane,
        "level": level,
        "created_at": _iso(now),
        "expires_at": _iso(now + timedelta(seconds=ttl_s)),
        "evidence_sources": sources if sources is not None else evidence_sources,
        "taint": authority.taint_of(sources),
    }
    valid, code = validate_request(doc, now)
    if not valid:
        raise ProtocolError(code)
    return doc


def build_mission_request(action_type, tasks, *, request_id, binding_id, origin_lane, now, evidence_sources,
                          ttl_s) -> dict:
    """A mission act request (issuer only): reserved id, ``why_ref = mission:<binding_id>``, level ``ask``."""
    if not isinstance(request_id, str) or MISSION_REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ProtocolError("schema:request_id")
    if action_type not in ALLOWLIST:
        raise ProtocolError("not_allowlisted")
    return _build(action_type, {"tasks": tasks}, request_id=request_id, why_ref=MISSION_WHY + str(binding_id),
                  origin_lane=origin_lane, level="ask", now=now, evidence_sources=evidence_sources, ttl_s=ttl_s,
                  version=MISSION_PROTOCOL)


def build_mission_undo(undo_of, *, request_id, binding_id, origin_lane, now, ttl_s) -> dict:
    """A separately authorized mission undo (issuer only): names the original mission request, never a token."""
    if not isinstance(request_id, str) or MISSION_REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ProtocolError("schema:request_id")
    return _build(UNDO, {"undo_of": undo_of}, request_id=request_id, why_ref=MISSION_WHY + str(binding_id),
                  origin_lane=origin_lane, level="undo", now=now, evidence_sources=["user"], ttl_s=ttl_s,
                  version=MISSION_PROTOCOL)


def build_undo(undo_token, *, request_id, why_ref, now, ttl_s=MAX_REQUEST_TTL_S) -> dict:
    """Construct and validate a personal-lane undo request (never in the reserved mission namespace)."""
    if is_reserved({"request_id": request_id, "why_ref": why_ref}):
        raise ProtocolError("schema:reserved")
    now = _require_aware(now)
    doc = {
        "v": PROTOCOL,
        "request_id": request_id,
        "action_type": UNDO,
        "params": {"undo_token": undo_token},
        "why_ref": why_ref,
        "origin_lane": "personal",
        "level": "undo",
        "created_at": _iso(now),
        "expires_at": _iso(now + timedelta(seconds=ttl_s)),
        "evidence_sources": ["user"],
        "taint": "none",
    }
    valid, code = validate_request(doc, now)
    if not valid:
        raise ProtocolError(code)
    return doc


def response(request_id, *, status, code, ok, result_ref=None, undo_token=None,
             undo_expires_at=None, counts=None, now) -> dict:
    """Build a small response containing only status, counts, and opaque references."""
    if status not in STATUSES:
        raise ValueError("invalid response status")
    return {
        "v": PROTOCOL,
        "request_id": request_id,
        "ok": bool(ok),
        "status": status,
        "code": code,
        "result_ref": result_ref,
        "undo_token": undo_token,
        "undo_expires_at": undo_expires_at,
        "counts": counts or {},
        "at": _iso(now),
    }
