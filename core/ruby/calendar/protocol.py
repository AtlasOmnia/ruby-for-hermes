"""Optional Ruby calendar executor: protocol. Adapted from the MIT calendar executor."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

PROTOCOL = 1
CREATE = "calendar.block.create"
MOVE = "calendar.block.move"
REMOVE = "calendar.block.remove"
MARK_DONE = "calendar.block.mark_done"
ALLOWLIST = (CREATE, MOVE, REMOVE, MARK_DONE)
UNDO = "calendar.undo"  # undo request (same role as hands.undo in Ruby §15); also `run.py undo <token>`

MAX_BATCH = 8
MAX_STRING = 80
MAX_CALENDAR_ID = 160  # params.calendar_id only; real Google ids are c_<64 hex>@group.calendar.google.com (92)
MAX_REQUEST_TTL_S = 86400
REQUEST_TTL_S = 6 * 3600
UNDO_WINDOW_S = 86400
CLOCK_SKEW_S = 300
MIN_BLOCK_MIN = 5
MAX_BLOCK_MIN = 180
MAX_HORIZON_DAYS = 14

LEVELS = ("ask", "act", "undo")
ORIGIN_LANES = ("personal", "business", "work")
TITLE_POLICIES = ("task", "pointer_only")
WORK_TITLE = "WORK \u2014 focus block"
DONE_PREFIX = "\u2713 "

REQUEST_KEYS = frozenset({
    "v", "request_id", "action_type", "params", "origin_lane", "level", "created_at", "expires_at",
})
# v0.2.0 (Phase 2 taint field): optional, closed. ``level`` stays in the v1 shape but grants no authority.
OPTIONAL_KEYS = frozenset({"taint", "evidence_sources"})
TAINTS = ("none", "external")
EXTERNAL_SOURCES = frozenset({"mail", "web", "notes"})
MAX_EVIDENCE = 8
EVIDENCE_RE = re.compile(r"[a-z][a-z0-9_]{0,23}", re.ASCII)
BLOCK_KEYS = {
    CREATE: frozenset({"block_id", "start", "end", "title_ref", "title_policy"}),
    MOVE: frozenset({"block_id", "start", "end"}),
    REMOVE: frozenset({"block_id"}),
    MARK_DONE: frozenset({"block_id"}),
}
STATUSES = ("executed", "undone", "rejected", "refused", "failed")

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)
BLOCK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,39}", re.ASCII)
TITLE_REF_RE = re.compile(r"todoist:[A-Za-z0-9_-]{1,40}", re.ASCII)
TASK_REF_RE = re.compile(r"[a-z][a-z0-9_]{0,31}:[A-Za-z0-9_.:-]{1,160}", re.ASCII)
CALENDAR_ID_RE = re.compile(r"[a-z0-9._-]{1,128}@group\.calendar\.google\.com", re.ASCII)
UNDO_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,64}", re.ASCII)
RFC3339_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})", re.ASCII)

# Hard-coded never-list. Checked before the allowlist (except for the exact allowlisted names) and before the
# schema, so a forbidden capability gets a specific code even if the request is otherwise malformed.
_NEVER_ACTION_WORDS = (
    ("email_send", {"email", "mail", "gmail", "message", "messages", "sms", "imessage", "telegram",
                    "send", "reply", "forward"}),
    ("invite", {"invite", "invites", "invitation", "invitations", "attendee", "attendees", "guest",
                "guests", "rsvp", "accept", "decline", "share", "acl"}),
    ("notifications", {"notify", "notification", "notifications", "reminder", "reminders", "alert"}),
    ("recurrence", {"recur", "recurring", "recurrence", "rrule", "series", "repeat"}),
    ("payment", {"pay", "payment", "payments", "transfer", "invoice", "charge"}),
    ("booking", {"book", "booking", "reserve", "reservation"}),
    ("purchase", {"purchase", "buy", "order", "checkout", "cart"}),
    ("delete", {"delete", "remove", "erase", "destroy", "purge", "trash", "clear"}),
)
_NEVER_PARAM_KEYS = (
    ("attendees", {"attendees", "attendee", "guests", "invitees", "organizer", "creator",
                   "guestscaninviteothers", "guestscanmodify", "guestscanseeotherguests",
                   "conferencedata", "acl"}),
    ("recurrence", {"recurrence", "rrule", "recurringeventid", "originalstarttime"}),
    ("notifications", {"sendupdates", "sendnotifications", "reminders", "notifications"}),
)


class ProtocolError(ValueError):
    """Builder refusal carrying the contract's stable reason code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def require_aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware datetime required")
    return value


def iso(value: datetime) -> str:
    return require_aware(value).isoformat(timespec="seconds")


def parse_aware(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def parse_rfc3339(value) -> datetime | None:
    """Strict RFC3339 with an explicit offset (no bare local times, no fractions, ASCII only)."""
    if not isinstance(value, str) or RFC3339_RE.fullmatch(value) is None:
        return None
    return parse_aware(value)


def never_action(action_type) -> str | None:
    if not isinstance(action_type, str):
        return None
    tokens = {token for token in re.split(r"[^a-z0-9]+", action_type.lower()) if token}
    for reason, words in _NEVER_ACTION_WORDS:
        if tokens & words:
            return reason
    return None


def _walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_keys(item)


def never_param(params) -> str | None:
    for key in _walk_keys(params):
        if not isinstance(key, str):
            continue
        folded = re.sub(r"[^a-z]", "", key.lower())
        for reason, words in _NEVER_PARAM_KEYS:
            if folded in words:
                return reason
    return None


def _long_or_odd_string(value) -> bool:
    if isinstance(value, str):
        return len(value) > MAX_STRING
    if isinstance(value, dict):
        return any(not isinstance(key, str) or _long_or_odd_string(key) or _long_or_odd_string(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_long_or_odd_string(item) for item in value)
    return False


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_window(start_s, end_s, now: datetime) -> str | None:
    start = parse_rfc3339(start_s)
    end = parse_rfc3339(end_s)
    if start is None:
        return "schema:start"
    if end is None:
        return "schema:end"
    minutes = (end - start).total_seconds() / 60
    if minutes < MIN_BLOCK_MIN or minutes > MAX_BLOCK_MIN:
        return "schema:duration"
    if end <= now:
        return "schema:past_time"
    if start > now + timedelta(days=MAX_HORIZON_DAYS):
        return "schema:horizon"
    return None


def validate_request(doc, now: datetime, ruby_calendar_id: str) -> tuple[bool, str]:
    """Validate an untrusted file-drop request in a stable, fail-closed order."""
    now = require_aware(now)
    if not isinstance(doc, dict):
        return False, "schema:not_object"
    action_type = doc.get("action_type")
    if not isinstance(action_type, str):
        return False, "schema:action_type"
    if action_type not in ALLOWLIST and action_type != UNDO:
        reason = never_action(action_type)
        return False, (f"never:{reason}" if reason else "not_allowlisted")
    params = doc.get("params")
    reason = never_param(params) or never_param({k: v for k, v in doc.items() if k != "params"})
    if reason:
        return False, f"never:{reason}"
    if action_type != UNDO and isinstance(params, dict) and "calendar_id" in params:
        if params.get("calendar_id") != ruby_calendar_id:
            return False, "never:other_calendar"
    if not REQUEST_KEYS <= set(doc) or set(doc) - REQUEST_KEYS - OPTIONAL_KEYS:
        return False, "schema:keys"
    version = doc.get("v")
    if not _is_int(version) or version not in (PROTOCOL, 2):
        return False, "schema:v"
    request_id = doc.get("request_id")
    if not isinstance(request_id, str) or REQUEST_ID_RE.fullmatch(request_id) is None:
        return False, "schema:request_id"
    lane = doc.get("origin_lane")
    if lane not in ORIGIN_LANES:
        return False, "schema:origin_lane"
    level = doc.get("level")
    if level not in LEVELS or (level == "undo") != (action_type == UNDO):
        return False, "schema:level"
    created = parse_aware(doc.get("created_at"))
    if created is None:
        return False, "schema:created_at"
    expires = parse_aware(doc.get("expires_at"))
    if expires is None:
        return False, "schema:expires_at"
    if expires <= created or (expires - created).total_seconds() > MAX_REQUEST_TTL_S:
        return False, "schema:expires_at"
    if now >= expires:
        return False, "expired"
    if created > now + timedelta(seconds=CLOCK_SKEW_S):
        return False, "schema:created_at"
    checked = doc
    if isinstance(params, dict) and "calendar_id" in params:
        if isinstance(params["calendar_id"], str) and len(params["calendar_id"]) > MAX_CALENDAR_ID:
            return False, "schema:string_too_long"
        checked = {**doc, "params": {k: v for k, v in params.items() if k != "calendar_id"}}
    if version == 2 and action_type == CREATE and isinstance(params, dict) and isinstance(params.get("blocks"), list):
        # Only the opaque reference has a larger limit in the additive task-list version.
        checked = {**checked, "params": {k: v for k, v in checked["params"].items() if k != "blocks"}}
        checked["params"]["blocks"] = [{k: v for k, v in b.items() if k != "title_ref"} if isinstance(b, dict) else b
                                         for b in params["blocks"]]
    if _long_or_odd_string(checked):
        return False, "schema:string_too_long"
    if "taint" in doc and doc["taint"] not in TAINTS:
        return False, "schema:taint"
    if "evidence_sources" in doc:
        sources = doc["evidence_sources"]
        if (not isinstance(sources, list) or len(sources) > MAX_EVIDENCE
                or any(not isinstance(item, str) or EVIDENCE_RE.fullmatch(item) is None for item in sources)
                or len(set(sources)) != len(sources)):
            return False, "schema:evidence_sources"

    if action_type == UNDO:
        if not isinstance(params, dict) or set(params) != {"undo_token"}:
            return False, "schema:params"
        token = params.get("undo_token")
        if not isinstance(token, str) or UNDO_TOKEN_RE.fullmatch(token) is None:
            return False, "schema:undo_token"
        return True, "ok"

    if not isinstance(params, dict) or set(params) != {"calendar_id", "blocks"}:
        return False, "schema:params"
    calendar_id = params.get("calendar_id")
    if not isinstance(calendar_id, str) or CALENDAR_ID_RE.fullmatch(calendar_id) is None:
        return False, "never:other_calendar"
    blocks = params.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        return False, "schema:blocks"
    if len(blocks) > MAX_BATCH:
        return False, "batch_too_large"
    keys = BLOCK_KEYS[action_type]
    seen = set()
    for block in blocks:
        if not isinstance(block, dict) or set(block) != keys:
            return False, "schema:block_keys"
        block_id = block.get("block_id")
        if not isinstance(block_id, str) or BLOCK_ID_RE.fullmatch(block_id) is None:
            return False, "schema:block_id"
        if block_id in seen:
            return False, "schema:duplicate_block"
        seen.add(block_id)
        if action_type in (CREATE, MOVE):
            problem = _check_window(block.get("start"), block.get("end"), now)
            if problem:
                return False, problem
        if action_type == CREATE:
            title_ref = block.get("title_ref")
            ref_re = TASK_REF_RE if version == 2 else TITLE_REF_RE
            if not isinstance(title_ref, str) or ref_re.fullmatch(title_ref) is None:
                return False, "schema:title_ref"
            policy = block.get("title_policy")
            if policy not in TITLE_POLICIES:
                return False, "schema:title_policy"
            if lane == "work" and policy != "pointer_only":
                return False, "never:work_title"
            if lane != "work" and policy == "pointer_only":
                return False, "schema:title_policy"
    return True, "ok"


def is_untainted(doc) -> bool:
    """Taint ceiling: only an explicit ``taint: none`` with declared, non-external evidence is clean.
    Anything missing or external is tainted (standing policies never apply; an exact grant is required)."""
    if not isinstance(doc, dict) or doc.get("taint") != "none":
        return False
    sources = doc.get("evidence_sources")
    if not isinstance(sources, list):
        return False
    return not any(item in EXTERNAL_SOURCES for item in sources)


def build_request(action_type, blocks, *, calendar_id, request_id, origin_lane, level, now,
                  ttl_s=REQUEST_TTL_S, taint=None, evidence_sources=None) -> dict:
    """Construct and validate the only request shape the executor accepts (Ruby-side helper)."""
    now = require_aware(now)
    doc = {
        "v": PROTOCOL,
        "request_id": request_id,
        "action_type": action_type,
        "params": {"calendar_id": calendar_id, "blocks": blocks},
        "origin_lane": origin_lane,
        "level": level,
        "created_at": iso(now),
        "expires_at": iso(now + timedelta(seconds=ttl_s)),
    }
    if taint is not None:
        doc["taint"] = taint
    if evidence_sources is not None:
        doc["evidence_sources"] = list(evidence_sources)
    valid, code = validate_request(doc, now, calendar_id)
    if not valid:
        raise ProtocolError(code)
    return doc


def build_undo(undo_token, *, request_id, now, ttl_s=MAX_REQUEST_TTL_S) -> dict:
    now = require_aware(now)
    doc = {
        "v": PROTOCOL,
        "request_id": request_id,
        "action_type": UNDO,
        "params": {"undo_token": undo_token},
        "origin_lane": "personal",
        "level": "undo",
        "created_at": iso(now),
        "expires_at": iso(now + timedelta(seconds=ttl_s)),
    }
    valid, code = validate_request(doc, now, "")
    if not valid:
        raise ProtocolError(code)
    return doc


def response(request_id, *, status, code, ok, now, result_ref=None, undo_token=None,
             undo_expires_at=None, counts=None) -> dict:
    """Text-free response: status, fixed code, opaque refs and counts only."""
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
        "at": iso(now),
    }
