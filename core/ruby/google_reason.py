"""Google reasoning for the proactive brief (Beta 4): fixed-template agenda, next actions, preparation checklists and
time-sensitive nudges from the bounded Google signals, with an opt-in no-training model ranking.

``compose(mail, agenda, *, slot, inference=False) -> str``

- ``mail``: ``google_mail.signals`` output (exact keys ``unread``, ``important``, ``reply``, ``urgent``; ints 0..500,
  each <= ``unread``), or ``None`` when Gmail is not configured.
- ``agenda``: ``google_agenda.signals`` output (exact keys ``busy`` 0..500, ``next_minutes`` -1..1440, ``conflicts``
  0..500, ``prep_minutes`` -1..1440, ``prep_kind`` one of :data:`PREP_KINDS`), or ``None`` when the calendar is not
  configured. ``prep_kind`` is ``none`` exactly when ``prep_minutes`` is -1, and with ``busy`` 0 there is no next
  event, overlap or prep event.
- Anything else (an invalid dict, a ``CollectorError``, a failure marker) means *configured but unavailable*. It is
  never read as "nothing there": an unavailable calendar is stated as "free time not confirmed" in the brief, and no
  calendar-derived suggestion (focus window, prep block, overlap, next event) is made without a valid agenda. A
  missing ``agenda`` (``None``) says nothing about the calendar at all.
- ``slot``: ``brief`` / ``preview`` (summary lines plus up to three next actions), ``midday`` (pending now / soon
  actions), ``wrap`` (what is still open, no focus suggestions), ``nudge`` (time-critical actions only). Any other
  value raises ``ValueError``.
- Output: fixed templates filled only with bounded integers and fixed words, ASCII from :data:`_SAFE`, at most
  :data:`MAX_CHARS` characters, ``""`` when nothing is relevant. No provider string can reach it: the inputs carry none,
  and a line outside the safe character set empties the whole result.

Everything here is restricted, ``no_training`` data. Nothing is stored, logged, printed, traced, exported, learned
from or fed back: the module keeps no record, imports no store / snapshot / learning / logging module and writes no
file. The only state is the explicit inference binding below.

Inference (opt-in, off by default)
----------------------------------
With ``inference=True``, a profile credential or explicit binding, and at least two relevant actions, one request
asks a model to order (and optionally thin out) the relevant action ids. The model never writes text Ruby shows:

- Route: exactly one, the Nous Portal chat-completions endpoint :data:`PORTAL_URL` (the installed Hermes Nous
  provider profile's ``base_url`` + ``/chat/completions``). No other endpoint, no custom ``base_url``, no Hermes
  auxiliary client (its recovery ladder retries and falls back to other providers and logs failure text), no Ruby
  router (local llama.cpp chain with fallbacks), no OpenRouter (see below).
- Policy, on every request: ``provider = {"data_collection": "deny", "zdr": True}`` (:data:`PROVIDER_POLICY`). In the
  installed Hermes this is the only code that turns a connector ``no_training`` / ``zero_retention`` requirement into
  a request field (``plugins/model-providers/nous``: ``build_extra_body(data_use=...)``); the Portal answers
  ``data_policy_denied`` when no model can serve under it (``agent/error_classifier.py``). The OpenRouter profile
  ignores ``data_use`` and only forwards ``provider_preferences`` from config, i.e. a label, not a per-request
  guarantee, so it is not a supported route. The Portal 400s on caller routing fields other than ``data_collection``
  and ``zdr``, so nothing else is sent in ``provider``. :func:`_check_request` re-verifies the exact body before every
  send. The test suite compares :data:`PROVIDER_POLICY` and :data:`PORTAL_URL` with the installed profile.
- Request body: exactly ``model``, ``messages`` (a fixed system prompt and one JSON message holding the slot and the
  candidate action ids with a coarse tier ``now`` / ``soon`` / ``today``), ``provider``, ``temperature`` 0,
  ``max_tokens`` 64, ``stream`` false. No counts, no session id, tags, user, metadata, tools or fallback ``models``.
- Answer: must name the bound model exactly (a different model is a silent fallback and is refused), one choice,
  ``finish_reason`` ``stop``, no tool calls, and content that is exactly ``{"order": [ids]}`` with unique ids from the
  current candidates. Ruby then revalidates: time-critical (``now``) actions are always kept and stay first; the
  model's order applies within them and to the rest, and non-critical ids it left out are dropped.
- Failure of any kind (unbound, blocked, policy-denied, HTTP error, timeout, malformed or invalid answer) gives the
  deterministic ranking, after one request: no retry, no other model, no other route, nothing logged.
- Transport: ``transport(url, body: bytes, timeout_s) -> bytes`` (the HTTP 200 body). :func:`portal_transport` is the
  real one: one ``POST`` through :mod:`ruby.outbound_http` (direct connection, verified TLS, no proxy, no redirect)
  with ``Authorization: Bearer <token()>``; the token callable is supplied by the binder, never stored here.

The optional profile binding uses an owner-only token file and an explicit model ID.
``ruby.google_brief`` never passes ``inference=True`` for the ``work`` lane.
"""
from __future__ import annotations

import json
import math
import re
import threading
from dataclasses import dataclass
from typing import Callable

from . import outbound_http

SLOTS = ("brief", "midday", "wrap", "nudge", "preview")
MAX_CHARS = 500
SIGNAL_MAX = 500
MINUTES_MAX = 1440
MAIL_KEYS = frozenset({"unread", "important", "reply", "urgent"})
AGENDA_KEYS = frozenset({"busy", "next_minutes", "conflicts", "prep_minutes", "prep_kind"})
PREP_KINDS = ("none", "meeting", "review", "interview", "travel", "presentation")

# Minutes of preparation each event type needs; "prep now" once the event is within lead + slack.
PREP_LEAD_MIN = {"meeting": 15, "review": 30, "interview": 30, "travel": 60, "presentation": 30}
PREP_SLACK_MIN = 15
PREP_PLAN_MIN = 240           # a prep event further out than this is a "today" item, not "soon"
CHECKLIST = {
    "meeting": "check the agenda, your open items and the one decision you need",
    "review": "re-read the document under review and note your top three comments",
    "interview": "review the background materials, prepare your questions, test audio and video",
    "travel": "check departure time and route, pack ID and chargers, leave buffer for delays",
    "presentation": "run through the slides once, check screen sharing, keep a backup copy",
}
IMMINENT_MIN = 10             # next event this close: "get ready"
CONFLICT_SOON_MIN = 60        # an overlap with the next event this close is time-critical
FOCUS_MIN = 120               # next event at least this far: a focus window
SWEEP_UNREAD = 25

# Supported action ids (the only ids a model may choose from), deterministic tie-break order, fixed meaning.
ACTIONS = {
    "cal_next": "the next calendar event is about to start",
    "cal_conflict": "calendar events overlap and need a decision",
    "prep_now": "an event needing preparation is close; prepare now",
    "mail_urgent": "unread mail flagged urgent",
    "mail_reply": "mail threads waiting on the user's reply",
    "prep_plan": "an event later needs preparation; plan a prep block",
    "mail_important": "unread mail marked important",
    "focus_window": "a long stretch before the next calendar event",
    "mail_sweep": "a large unread backlog",
}
TIERS = ("now", "soon", "today")
SLOT_TIERS = {"brief": TIERS, "preview": TIERS, "wrap": TIERS, "midday": ("now", "soon"), "nudge": ("now",)}
SLOT_LIMIT = {"brief": 3, "preview": 3, "wrap": 3, "midday": 2, "nudge": 2}

# ---------------------------------------------------------------- inference configuration

PORTAL_URL = "https://inference-api.nousresearch.com/v1/chat/completions"
PROVIDER_POLICY = {"data_collection": "deny", "zdr": True}
REQUEST_KEYS = frozenset({"model", "messages", "provider", "temperature", "max_tokens", "stream"})
MAX_TOKENS = 64
MAX_REQUEST_BYTES = 8 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
MAX_CONTENT_CHARS = 512
MAX_TIMEOUT_S = 60.0
SYSTEM_PROMPT = (
    "You order a person's pending assistant actions by how useful they are right now. Answer with only a JSON "
    'object {"order": [...]} listing action ids taken from the candidates, most useful first. You may leave out '
    "low-value ids. Never write anything else."
)
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}")
_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
_SAFE = re.compile(r"[A-Za-z0-9 ,.;:()'+/\-]*")

ABSENT, UNAVAILABLE, OK = "absent", "unavailable", "ok"


class InferenceBlocked(Exception):
    """A model request that was not made or not accepted; ``code`` is a short fixed string."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class _Binding:
    transport: Callable
    model: str
    timeout_s: float


@dataclass(frozen=True)
class _Action:
    id: str
    tier: str
    score: int
    text: str


_lock = threading.Lock()
_binding: _Binding | None = None


def bind_inference(transport, *, model, timeout_s=10.0) -> None:
    """Enable the opt-in model ranking for this process: ``transport(url, body, timeout_s) -> bytes`` and the exact
    model id the answer must name. Nothing is contacted here."""
    global _binding
    if not callable(transport):
        raise ValueError("transport_invalid")
    if not isinstance(model, str) or not _MODEL.fullmatch(model) or ".." in model:
        raise ValueError("model_invalid")
    if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s)
            or not 0 < timeout_s <= MAX_TIMEOUT_S):
        raise ValueError("timeout_invalid")
    with _lock:
        _binding = _Binding(transport, model, float(timeout_s))


def unbind_inference() -> None:
    global _binding
    with _lock:
        _binding = None


def compose(mail, agenda, *, slot, inference=False) -> str:
    """Fixed-template text for ``slot`` from the bounded signals, or ``""``. See the module docstring."""
    if not isinstance(slot, str) or slot not in SLOTS:
        raise ValueError("slot_invalid")
    m_state, m = _mail(mail)
    a_state, a = _agenda(agenda)
    if m_state == ABSENT and a_state == ABSENT:
        return ""
    actions = [x for x in _actions(m, a) if x.tier in SLOT_TIERS[slot] and not (slot == "wrap" and x.id == "focus_window")]
    if inference is True and len(actions) >= 2:
        actions = _ranked(actions, slot)
    actions = actions[:SLOT_LIMIT[slot]]
    if slot == "nudge":
        return _finish([x.text for x in actions])
    bullets = [f"- {x.text}" for x in actions]
    if slot in ("brief", "preview"):
        head = []
        if a_state != ABSENT:
            head.append(_calendar_line(a))
        if m_state != ABSENT:
            head.append(_mail_line(m))
        return _finish(head + (["Next actions:"] + bullets if bullets else []))
    if not bullets:
        return ""
    return _finish(["Midday check:" if slot == "midday" else "Before you wrap up:"] + bullets)


# ---------------------------------------------------------------- validation

def _count(value, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _mail(value):
    if value is None:
        return ABSENT, None
    if type(value) is not dict or set(value) != MAIL_KEYS:
        return UNAVAILABLE, None
    if not all(_count(value[k], 0, SIGNAL_MAX) for k in MAIL_KEYS):
        return UNAVAILABLE, None
    if any(value[k] > value["unread"] for k in ("important", "reply", "urgent")):
        return UNAVAILABLE, None
    return OK, dict(value)


def _agenda(value):
    if value is None:
        return ABSENT, None
    if type(value) is not dict or set(value) != AGENDA_KEYS:
        return UNAVAILABLE, None
    kind = value["prep_kind"]
    if not (_count(value["busy"], 0, SIGNAL_MAX) and _count(value["conflicts"], 0, SIGNAL_MAX)
            and _count(value["next_minutes"], -1, MINUTES_MAX) and _count(value["prep_minutes"], -1, MINUTES_MAX)
            and isinstance(kind, str) and kind in PREP_KINDS):
        return UNAVAILABLE, None
    if (kind == "none") != (value["prep_minutes"] == -1):
        return UNAVAILABLE, None
    if value["busy"] == 0 and (value["next_minutes"] != -1 or value["conflicts"] or value["prep_minutes"] != -1):
        return UNAVAILABLE, None
    return OK, dict(value)


# ---------------------------------------------------------------- templates

def _n(count: int, one: str, many: str) -> str:
    return f"{_c(count)} {one if count == 1 else many}"


def _c(count: int) -> str:
    """A count as shown: the readers' ceiling :data:`SIGNAL_MAX` means "that many or more", never an exact value."""
    return f"{count}+" if count >= SIGNAL_MAX else str(count)


def _dur(minutes: int) -> str:
    if minutes <= 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" + (f" {rest} min" if rest else "")


def _calendar_line(a) -> str:
    if a is None:
        return "Calendar: Google Calendar unavailable - free time not confirmed; no scheduling suggestions."
    if a["busy"] == 0:   # all-day events are read but never busy: this is "no timed events", not an empty day
        return ("Calendar: no timed events in the next 24 h on your primary Google Calendar "
                "(all-day events and other calendars not counted).")
    # ``busy`` also counts events already under way, so the count is "in the next 24 h", never "ahead"
    line = f"Calendar: {_n(a['busy'], 'timed event', 'timed events')} in the next 24 h on your primary Google Calendar"
    if a["next_minutes"] == 0:
        line += ", next starts now"
    elif a["next_minutes"] > 0:
        line += f", next in {_dur(a['next_minutes'])}"
    else:                # busy events but no start at or after now: every one of them started already
        line += ", all already under way"
    if a["conflicts"]:
        line += f", {_n(a['conflicts'], 'overlapping event', 'overlapping events')}"
    return line + "."


def _mail_line(m) -> str:
    if m is None:
        return "Gmail unavailable - inbox not checked."
    if m["unread"] == 0:
        return "Gmail: no unread mail."
    parts = []
    if m["urgent"]:
        parts.append(f"{_c(m['urgent'])} urgent")
    if m["reply"]:
        parts.append(f"{_c(m['reply'])} {'needs' if m['reply'] == 1 else 'need'} a reply")
    if m["important"]:
        parts.append(f"{_c(m['important'])} important")
    return f"Gmail: {_c(m['unread'])} unread" + (" - " + ", ".join(parts) if parts else "") + "."


def _actions(m, a) -> list[_Action]:
    """Relevant actions, deterministically ranked (score, then catalog order)."""
    out = []
    if a is not None:
        nxt, conflicts, kind, prep = a["next_minutes"], a["conflicts"], a["prep_kind"], a["prep_minutes"]
        if 0 <= nxt <= IMMINENT_MIN:
            text = "Next event starts now." if nxt == 0 else f"Next event starts in {nxt} min - wrap up and get ready."
            out.append(_Action("cal_next", "now", 100, text))
        if conflicts:
            soon = 0 <= nxt <= CONFLICT_SOON_MIN
            out.append(_Action("cal_conflict", "now" if soon else "soon", 95 if soon else 70,
                               f"Resolve {_n(conflicts, 'overlapping event', 'overlapping events')} on your primary Google Calendar: "
                               "pick which event to attend and tell the other organizer."))
        if kind != "none":
            lead, label = PREP_LEAD_MIN[kind], kind.capitalize()
            if prep <= lead + PREP_SLACK_MIN:
                text = (f"{label} starts now - quick check: {CHECKLIST[kind]}." if prep == 0
                        else f"{label} in {_dur(prep)} - prep now: {CHECKLIST[kind]}.")
                out.append(_Action("prep_now", "now", 92, text))
            else:
                later = prep > PREP_PLAN_MIN
                out.append(_Action("prep_plan", "today" if later else "soon", 30 if later else 50,
                                   f"{label} in {_dur(prep)}: block {lead} min to prep (other calendars not checked) "
                                   f"- {CHECKLIST[kind]}."))
        # A focus window only when nothing can be running now: ``busy`` counts in-progress events too, and with
        # exactly one busy event that event is the upcoming one (``next_minutes`` >= 0), so the stretch is real.
        if (a["busy"] == 1 and conflicts == 0 and FOCUS_MIN <= nxt <= MINUTES_MAX
                and not any(x.id == "prep_plan" and x.tier == "soon" for x in out)):
            out.append(_Action("focus_window", "today", 20,
                               f"Next primary-calendar event starts in {_dur(nxt)} - a workable focus window "
                               "(other calendars not checked)."))
    if m is not None:
        if m["urgent"]:
            out.append(_Action("mail_urgent", "now", 90,
                               f"Urgent mail: {_n(m['urgent'], 'unread message', 'unread messages')} flagged urgent "
                               "- read and answer these first."))
        if m["reply"]:
            minutes = min(60, max(5, -(-3 * m["reply"] // 5) * 5))
            out.append(_Action("mail_reply", "soon", 60,
                               f"Reply queue: {_n(m['reply'], 'thread', 'threads')} waiting on your answer "
                               f"(about {minutes} min)."))
        if m["important"]:
            out.append(_Action("mail_important", "today", 40,
                               f"Important: {_c(m['important'])} unread marked important - skim them today."))
        if m["unread"] >= SWEEP_UNREAD:
            out.append(_Action("mail_sweep", "today", 15,
                               f"Inbox: {_c(m['unread'])} unread - a 10 minute sweep keeps it manageable."))
    order = list(ACTIONS)
    return sorted(out, key=lambda x: (-x.score, order.index(x.id)))


def _finish(lines) -> str:
    """Join lines within :data:`MAX_CHARS` (later lines are dropped, never cut); any unsafe line empties it all."""
    if any(not isinstance(line, str) or not _SAFE.fullmatch(line) for line in lines):
        return ""
    kept: list[str] = []
    size = 0
    for line in lines:
        extra = len(line) + (1 if kept else 0)
        if size + extra > MAX_CHARS:
            break
        kept.append(line)
        size += extra
    while kept and kept[-1].endswith(":"):     # a heading whose items did not fit
        kept.pop()
    return "\n".join(kept)


# ---------------------------------------------------------------- inference

def _profile_token():
    from . import google_brief, paths
    from .collectors import hosted_read
    hosted_read._profile()
    source = paths.profile_home() / 'google-rank.token'
    value = google_brief._read_private(source, 4096, 'credential_unavailable')
    return value.decode('ascii').strip() if value else ''


def _ranked(actions: list[_Action], slot: str) -> list[_Action]:
    with _lock:
        binding = _binding
    if binding is None:
        # Explicit, purpose-specific opt-in. Never harvest credentials from another
        # provider, connection, profile file, or generic routing configuration.
        import os
        model = os.environ.get("RUBY_GOOGLE_RANK_MODEL", "")
        if not _MODEL.fullmatch(model) or ".." in model:
            return actions
        binding = _Binding(portal_transport(_profile_token), model, 10.0)
    try:
        body = _request([(x.id, x.tier) for x in actions], slot, binding.model)
        _check_request(body, binding.model)
        wire = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        if len(wire) > MAX_REQUEST_BYTES:
            raise InferenceBlocked("request_too_large")
        raw = binding.transport(PORTAL_URL, wire, binding.timeout_s)
        order = _answer(raw, binding.model, {x.id for x in actions})
    except Exception:  # noqa: BLE001 — any failure: the deterministic ranking, no retry, no other route
        return actions
    return _merge(actions, order)


def _request(pairs, slot: str, model: str) -> dict:
    candidates = [{"id": action, "tier": tier, "meaning": ACTIONS[action]} for action, tier in pairs]
    user = json.dumps({"slot": slot, "candidates": candidates}, separators=(",", ":"), sort_keys=True)
    return {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}],
        "provider": dict(PROVIDER_POLICY),
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "stream": False,
    }


def _check_request(body, model) -> None:
    """The exact request shape and policy, re-verified right before a send."""
    ok = (type(body) is dict and set(body) == REQUEST_KEYS and type(body["provider"]) is dict
          and body["provider"] == PROVIDER_POLICY and body["provider"]["zdr"] is True
          and body["model"] == model and body["stream"] is False
          and type(body["temperature"]) is int and body["temperature"] == 0
          and type(body["max_tokens"]) is int and 0 < body["max_tokens"] <= MAX_TOKENS
          and type(body["messages"]) is list and len(body["messages"]) == 2
          and all(type(msg) is dict and set(msg) == {"role", "content"} and isinstance(msg["content"], str)
                  for msg in body["messages"])
          and [msg["role"] for msg in body["messages"]] == ["system", "user"]
          and body["messages"][0]["content"] == SYSTEM_PROMPT)
    if not ok:
        raise InferenceBlocked("request_policy")


def _answer(raw, model: str, allowed: set) -> list[str]:
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise InferenceBlocked("answer_invalid")
    try:
        doc = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        doc = None
    if type(doc) is not dict or doc.get("model") != model:
        raise InferenceBlocked("answer_invalid")
    choices = doc.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise InferenceBlocked("answer_invalid")
    choice = choices[0]
    message = choice.get("message")
    if choice.get("finish_reason") != "stop" or type(message) is not dict or message.get("role") != "assistant":
        raise InferenceBlocked("answer_invalid")
    if message.get("tool_calls") or message.get("function_call"):
        raise InferenceBlocked("answer_invalid")
    content = message.get("content")
    if not isinstance(content, str) or len(content) > MAX_CONTENT_CHARS:
        raise InferenceBlocked("answer_invalid")
    try:
        picked = json.loads(content.strip())
    except (ValueError, RecursionError):
        picked = None
    order = picked.get("order") if type(picked) is dict and set(picked) == {"order"} else None
    if (type(order) is not list or not 1 <= len(order) <= len(allowed)
            or not all(isinstance(x, str) and x in allowed for x in order) or len(set(order)) != len(order)):
        raise InferenceBlocked("answer_invalid")
    return order


def _merge(actions: list[_Action], order: list[str]) -> list[_Action]:
    """Time-critical actions first and always kept (model order, then the deterministic one for any it left out);
    then the other actions the model chose, in its order."""
    rank = {action: i for i, action in enumerate(order)}
    critical = [x for x in actions if x.tier == "now"]
    critical.sort(key=lambda x: (rank.get(x.id, len(rank)), actions.index(x)))
    by_id = {x.id: x for x in actions}
    rest = [by_id[action] for action in order if by_id[action].tier != "now"]
    return critical + rest


def portal_transport(token: Callable[[], str]) -> Callable:
    """The real transport: one ``POST`` of the checked body to :data:`PORTAL_URL` with ``Authorization: Bearer
    <token()>``. Raises :class:`InferenceBlocked` (fixed code, no chained text) for another route, an unusable token,
    a network failure or any non-200 status; never logs, never retries, never follows a redirect."""
    if not callable(token):
        raise ValueError("token_invalid")

    def send(url, body, timeout_s):
        if url != PORTAL_URL:
            raise InferenceBlocked("route_refused")
        if not isinstance(body, bytes) or len(body) > MAX_REQUEST_BYTES:
            raise InferenceBlocked("request_invalid")
        try:
            key = token()
        except Exception:  # noqa: BLE001 — the credential source's text never travels
            raise InferenceBlocked("credential_unavailable") from None
        if not isinstance(key, str) or not _TOKEN.fullmatch(key):
            raise InferenceBlocked("credential_unavailable")
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}
        try:
            status, data = outbound_http.request("POST", url, body=body, headers=headers, timeout=timeout_s,
                                                 max_bytes=MAX_RESPONSE_BYTES + 1)
        except Exception:  # noqa: BLE001
            raise InferenceBlocked("transport_failed") from None
        if status != 200:
            raise InferenceBlocked(_http_code(data))
        return data

    return send


def _http_code(data) -> str:
    try:
        doc = json.loads(bytes(data).decode("utf-8")) if isinstance(data, (bytes, bytearray)) else None
    except (UnicodeDecodeError, ValueError, RecursionError, TypeError):
        doc = None
    error = doc.get("error") if type(doc) is dict else None
    code = error.get("code") if type(error) is dict else None
    return "policy_denied" if code == "data_policy_denied" else "http_error"
