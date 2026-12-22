"""Ruby Beta 9 simulation contract (``ruby-sim/v1``).

Simulation only. Nothing in ``rubysim`` reaches a live profile, a provider, a Hermes host, the network or the Hands
executor. Every action named here is refused by the real Hands boundary (:func:`hands_fence`), so no Beta 9 action
has a route to a live executor; that refusal is also the rollback fence.

Shared definitions:

* Vocabulary: :data:`LEVELS`, :data:`ACTIONS` (exact parameter schemas, minimum level, target, tool name, state
  collection), :data:`SENSITIVE`, :data:`CODES`, :data:`ADMIT_ORDER`, :data:`COMMIT_ORDER`, time bounds.
* Strict, bounded, canonical serialization: :func:`loads_strict` (duplicate keys, NaN/inf, floats, depth and size
  refused), :func:`dumps` / :func:`digest` (the Hands ``authority.canonical_json`` form, never another one).
* Typed, validated, immutable documents: :class:`Actor`, :class:`Proposal`, :class:`Terms`, :class:`Approval`,
  :class:`Gate`, :class:`Decision`, :class:`Change`, :class:`Preview`, :class:`Outcome`; tool results
  (:func:`check_tool_result`). Every refusal is a :class:`SimRefusal` with a stable ``sim:<code>``.
* Action-specific state machines (:data:`TRANSITIONS`, :func:`transition_code`), the transaction journal states,
  and exact transaction identity (:func:`txn_key`, :func:`vendor_ref`): one transaction per action, target and
  exact terms digest, whatever proposal or approval carries it.
* Shared gate semantics: :func:`gate_code` (HOLD, STOP epoch, deny-only revocation latch, expiry, policy swap),
  re-read immediately before every simulated commit.
* Durable state: :class:`SimDir` (owner-only, marked, refuses Ruby/Hands/Hermes state, one cross-process lock,
  atomic JSON replace, fsynced sequence-checked JSONL, torn-tail detection) and the gate files, which reuse the
  Hands HOLD/STOP formats and readers (``ruby.hands.authority.hold_state`` / ``read_stop``).
* Component interfaces as structural protocols: :class:`ActionPort`, :data:`GateFn`, :data:`AdmitFn`.

Imports: the stdlib plus the reviewed, stdlib-only ``ruby.hands.authority``, ``ruby.hands.protocol``,
``ruby.missions.permissions`` (which brings ``ruby.win_io``); read-only reuse, none of them is changed.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import time as _time
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional, Protocol, runtime_checkable

from ruby import win_io as _win_io
from ruby.hands import authority as _authority
from ruby.hands import protocol as _protocol
from ruby.missions import permissions as _permissions

if os.name == "nt":       # pragma: no cover - the simulation is exercised on macOS/Linux; Windows locks one byte
    import msvcrt as _msvcrt
    _fcntl = None
else:
    import fcntl as _fcntl
    _msvcrt = None

UTC = timezone.utc

# ---------------------------------------------------------------- vocabulary

SCHEMA = "ruby-sim/v1"
LEVELS = ("observe", "prepare", "ask", "routine", "restricted")
LEVEL_RANK = MappingProxyType({name: i for i, name in enumerate(LEVELS)})
LANES = ("personal", "business")                   # "work" is refused as its own code (work_lane), never malformed
ROUTES = ("sim-memory", "sim-registry")            # SimPort / RegistryPort over a PRIVATE ToolRegistry instance
CHANNELS = ("cli", "fixture", "ui")                # consent arrives only through the simulation's own surfaces
TOOLSET = "ruby-sim"
HOST_REV = "759a620fb99002fd5254ee631734b229e0608e0f"   # Hermes revision for registry compatibility checks
HOST_WRITE_ALLOWLIST = ("SOUL.md",)                 # files a host import may create under the synthetic HERMES_HOME

MAX_EVIDENCE_AGE = timedelta(minutes=15)           # strictest bound (Beta 7 hotel_watch.MAX_AGE)
FRESH_WINDOW = timedelta(minutes=10)               # restricted actions: approval age at admit AND at commit
APPROVAL_TTL = _authority.GRANT_TTL                # 2 h, the Hands grant lifetime
MAX_PROPOSAL_TTL = timedelta(seconds=_protocol.MAX_REQUEST_TTL_S)   # 24 h, the Hands request lifetime
CLOCK_SKEW = _authority.CLOCK_SKEW                 # 300 s tolerance for "created/issued in the future"
MAX_TERMS_VALIDITY = timedelta(hours=24)
MAX_HOLD_SPAN = timedelta(hours=12)

MAX_DOC_BYTES = 16 * 1024                          # one proposal / approval / terms / tool result / config doc
MAX_RECORD_BYTES = 16 * 1024                       # one JSONL record, newline included
MAX_STORE_BYTES = 4 * 1024 * 1024                  # one store file (world.json, ledger.jsonl, journal.jsonl, ...)
MAX_DEPTH = 8
MAX_TEXT = 4000
MAX_LIST = 64
MAX_KEYS = 64
MAX_INT = 2 ** 53
MAX_LINE = 160                                     # one rendered preview / status line
SIM_FOOTER = "Simulation only: nothing was sent, booked, bought or changed outside this simulation."

CODES = frozenset({
    # input shape
    "malformed", "schema", "missing", "not_simulable", "not_approval", "config_invalid", "work_lane",
    # identity and scope
    "wrong_profile", "wrong_route", "wrong_actor", "wrong_target", "approval_scope",
    # gates (re-read before every commit)
    "held", "stopped", "revoked", "expired",
    # freshness and binding
    "stale", "changed", "stale_evidence", "terms_changed", "needs_fresh_approval", "past_deadline",
    # autonomy
    "level", "replayed", "ambiguous",
    # transactions and recommendation re-verification (Beta 8 REJECT names)
    "duplicate", "uncertain", "replacement_unconfirmed", "cancellation_worse", "withdrawn", "handled",
    "different_property", "dates_mismatch", "room_mismatch", "occupancy_mismatch", "currency_mismatch",
    "taxes_excluded", "no_savings",
    # execution and storage
    "port_failed", "unsafe_dir", "busy", "store_full",
})

# ``autonomy.admit`` returns the first failing check in this order.
ADMIT_ORDER = (
    "not_approval", "malformed", "missing", "work_lane", "wrong_profile", "wrong_route",
    "held", "stopped", "revoked", "expired", "stale",
    "approval_scope", "wrong_target", "changed", "terms_changed", "wrong_actor",
    "level", "needs_fresh_approval", "replayed", "ambiguous",
)
# ``flows.execute`` / ``transactions.book|cancel``: re-checked immediately before the one port call (the
# simulated commit), after the entry admit. Steps that do not apply to an action are skipped, never reordered.
COMMIT_ORDER = (
    "malformed", "wrong_route", "held", "stopped", "revoked", "expired", "changed", "stale",
    "needs_fresh_approval", "uncertain", "duplicate", "replacement_unconfirmed",
    "stale_evidence", "terms_changed", "past_deadline",
)

REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", re.ASCII)
PROFILE_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}", re.ASCII)
USER_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", re.ASCII)
PROPOSAL_ID_RE = re.compile(r"p[0-9a-f]{32}", re.ASCII)
APPROVAL_ID_RE = re.compile(r"a[0-9a-f]{32}", re.ASCII)
NONCE_RE = re.compile(r"[0-9a-f]{32}", re.ASCII)
SHA_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
FP_RE = re.compile(r"[0-9a-f]{16}", re.ASCII)            # same shape as ruby.hands.protocol.FP_RE
FOLDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}", re.ASCII)
CURRENCY_RE = re.compile(r"[A-Z]{3}", re.ASCII)
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})", re.ASCII)
EMAIL_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}@([a-z0-9-]{1,63}\.)*"
                      r"(example\.(com|org|net)|[a-z0-9-]{1,63}\.example)",
                      re.ASCII)                        # RFC 2606 reserved domains only: fictional recipients
REVOKE_RE = re.compile(r"all|action:[a-z]+\.[a-z]+|rule:[a-z]+\.[a-z]+|target:[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}|"
                       r"proposal:p[0-9a-f]{32}|approval:a[0-9a-f]{32}", re.ASCII)
STOP_ID_RE = _authority.STOP_ID_RE


class SimRefusal(ValueError):
    """A fail-closed refusal. ``code`` is a member of :data:`CODES`; ``str()`` is ``sim:<code>``; content-free."""

    def __init__(self, code: str):
        if code not in CODES:
            raise ValueError(f"unknown simulation refusal code: {code!r}")
        super().__init__("sim:" + code)
        self.code = code


def _bad(code: str = "malformed"):
    raise SimRefusal(code)


# ---------------------------------------------------------------- strict, bounded, canonical JSON

def _check_value(value, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        _bad()
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if not -MAX_INT <= value <= MAX_INT:
            _bad()
        return
    if isinstance(value, str):
        if len(value) > MAX_TEXT:
            _bad()
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            _bad()
        return
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_LIST:
            _bad()
        for item in value:
            _check_value(item, depth + 1)
        return
    if isinstance(value, Mapping):
        if len(value) > MAX_KEYS:
            _bad()
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 64:
                _bad()
            _check_value(item, depth + 1)
        return
    _bad()                          # floats (money is integer cents), bytes, sets, datetimes, objects


def _plain(value):
    """Deep copy into plain JSON types (Mapping -> dict, tuple -> list)."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dumps(value, *, limit: int = MAX_DOC_BYTES) -> bytes:
    """Canonical bytes (``ruby.hands.authority.canonical_json``) of a bounded JSON-native value."""
    _check_value(value)
    data = _authority.canonical_json(_plain(value))
    if len(data) > limit:
        _bad()
    return data


def digest(value) -> str:
    """sha256 hex of :func:`dumps` (store-size bound): the one digest form in the simulation."""
    return hashlib.sha256(dumps(value, limit=MAX_STORE_BYTES)).hexdigest()


def fingerprint(record) -> str:
    """16-hex ``seen`` fingerprint of one world record (the Hands ``fingerprint`` shape)."""
    return digest(record)[:16]


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            _bad()
        out[key] = value
    return out


def _no_float(_text):
    _bad()


def loads_strict(data, *, limit: int = MAX_DOC_BYTES) -> dict:
    """Parse one JSON object: size-capped, UTF-8, no duplicate keys, no NaN/Infinity, no floats, bounded depth and
    lengths. Anything else is ``sim:malformed``."""
    if isinstance(data, str):
        try:
            data = data.encode("utf-8")
        except UnicodeEncodeError:
            _bad()
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > limit:
        _bad()
    try:
        text = bytes(data).decode("utf-8")
        doc = json.loads(text, object_pairs_hook=_pairs, parse_constant=_no_float, parse_float=_no_float)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, SimRefusal):
            raise
        _bad()
    if not isinstance(doc, dict):
        _bad()
    _check_value(doc)
    return doc


# ---------------------------------------------------------------- time

def require_aware(value) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware datetime required")
    return value


def _stored_time(value) -> datetime:
    """A stored instant: aware, whole seconds, normalised to UTC. Anything else is ``sim:malformed``."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None or value.microsecond:
        _bad()
    return value.astimezone(UTC)


def parse_time(value) -> datetime:
    """``YYYY-MM-DDTHH:MM:SS`` plus ``Z`` or ``±HH:MM`` -> aware UTC datetime. No fractions, no naive times."""
    if not isinstance(value, str) or TIME_RE.fullmatch(value) is None:
        _bad()
    parsed = _authority.parse_ts(value)
    if parsed is None:
        _bad()
    return parsed.astimezone(UTC)


def time_text(value: datetime) -> str:
    """Canonical text of a stored instant: ``YYYY-MM-DDTHH:MM:SSZ`` (UTC)."""
    require_aware(value)
    if value.microsecond:
        raise ValueError("whole seconds required")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(now: datetime) -> str:
    """Record stamp for an arbitrary aware ``now`` (truncated to whole seconds)."""
    return time_text(require_aware(now).replace(microsecond=0))


def _date(value) -> str:
    if not isinstance(value, str) or DATE_RE.fullmatch(value) is None:
        _bad()
    try:
        if date.fromisoformat(value).isoformat() != value:
            _bad()
    except ValueError:
        _bad()
    return value


# ---------------------------------------------------------------- field validators

def _text(value, limit: int, *, multiline: bool = False) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or value != value.strip():
        _bad()
    if unicodedata.normalize("NFC", value) != value:
        _bad()
    for ch in value:
        if ch == "\n" and multiline:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            _bad()
    return value


def _ref(value) -> str:
    if not isinstance(value, str) or REF_RE.fullmatch(value) is None or ".." in value:
        _bad()
    return value


def _regex(rx):
    def check(value):
        if not isinstance(value, str) or rx.fullmatch(value) is None:
            _bad()
        return value
    return check


def _int(lo: int, hi: int):
    def check(value):
        if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
            _bad()
        return value
    return check


def _enum(*values):
    def check(value):
        if not isinstance(value, str) or value not in values:
            _bad()
        return value
    return check


def _unique_list(item, lo: int, hi: int):
    def check(value):
        if not isinstance(value, (list, tuple)) or not lo <= len(value) <= hi:
            _bad()
        out = [item(v) for v in value]
        if len(set(out)) != len(out):
            _bad()
        return tuple(out)
    return check


def _time_param(value) -> str:
    return time_text(parse_time(value))


def _folder(value) -> str:
    value = _regex(FOLDER_RE)(value)
    if value.lower() == "inbox":
        _bad()                                  # organizing moves out of the inbox only
    return value


def _moves(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= 20:
        _bad()
    out, seen = [], set()
    for move in value:
        if not isinstance(move, Mapping) or set(move) != {"doc_ref", "seen", "to_folder"}:
            _bad()
        doc_ref = _ref(move["doc_ref"])
        if doc_ref in seen:
            _bad()
        seen.add(doc_ref)
        out.append(MappingProxyType({"doc_ref": doc_ref, "seen": _regex(FP_RE)(move["seen"]),
                                     "to_folder": _folder(move["to_folder"])}))
    return tuple(out)


def _nullable(check):
    def inner(value):
        return None if value is None else check(value)
    return inner


@dataclass(frozen=True)
class Param:
    """One action parameter: ``kind`` names the JSON schema shape, ``check`` validates and normalises."""
    name: str
    kind: str
    check: Callable[[Any], Any] = field(repr=False, compare=False)
    nullable: bool = False


def _p(name, kind, check, nullable=False):
    return Param(name, kind, _nullable(check) if nullable else check, nullable)


DELIVERY_STATES = ("ordered", "shipped", "out_for_delivery", "delivered", "exception")
RETURN_STATES = ("initiated", "label_ready", "in_transit", "received", "refunded", "rejected")
ROOMS = ("two_queen", "one_king", "two_double", "suite", "other")

_REF = ("ref", _ref)
_SEEN = ("fp", _regex(FP_RE))
_SHA = ("sha256", _regex(SHA_RE))
_TITLE = ("text120", lambda v: _text(v, 120))


@dataclass(frozen=True)
class ActionSpec:
    """One simulated action. ``kind``: ``observe`` (status ingestion), ``local`` (sim-only artefact), ``write``
    (reversible provider-side change), ``transaction`` (money; restricted). ``state`` is the SimWorld collection the
    action changes; ``inverse`` the action that undoes it (``None``: recovery is documented, not automatic)."""
    name: str
    min_level: str
    kind: str
    state: str
    target_param: str
    params: tuple
    inverse: Optional[str] = None

    @property
    def tool(self) -> str:
        return "sim_" + self.name.replace(".", "_")

    @property
    def sensitive(self) -> bool:
        return self.min_level == "restricted"


def _spec(name, min_level, kind, state, target, params, inverse=None):
    return ActionSpec(name, min_level, kind, state, target, tuple(_p(*p) for p in params), inverse)


ACTIONS = MappingProxyType({s.name: s for s in (
    _spec("task.create", "ask", "write", "tasks", "task_ref",
          [("task_ref", *_REF), ("title", *_TITLE), ("due_date", "date", _date, True)]),
    _spec("task.reschedule", "ask", "write", "tasks", "task_ref",
          [("task_ref", *_REF), ("seen", *_SEEN), ("due_date", "date", _date)]),
    _spec("email.draft", "ask", "local", "drafts", "draft_ref",
          [("draft_ref", *_REF), ("to", "emails", _unique_list(_regex(EMAIL_RE), 1, 10)),
           ("subject", *_TITLE), ("body", "text4000", lambda v: _text(v, MAX_TEXT, multiline=True))]),
    _spec("document.organize", "ask", "write", "documents", "batch_ref",
          [("batch_ref", *_REF), ("moves", "moves", _moves)]),
    _spec("calendar.hold", "ask", "write", "calendar", "hold_ref",
          [("hold_ref", *_REF), ("start", "time", _time_param), ("end", "time", _time_param), ("title", *_TITLE)],
          inverse="calendar.release"),
    _spec("calendar.release", "ask", "write", "calendar", "hold_ref", [("hold_ref", *_REF), ("seen", *_SEEN)]),
    _spec("meeting.materials", "prepare", "local", "materials", "meeting_ref",
          [("meeting_ref", *_REF), ("sources", "refs", _unique_list(_ref, 1, 20)), ("title", *_TITLE)]),
    _spec("delivery.track", "observe", "observe", "shipments", "shipment_ref",
          [("shipment_ref", *_REF), ("status", "delivery_status", _enum(*DELIVERY_STATES)),
           ("observed_at", "time", _time_param)]),
    _spec("return.track", "observe", "observe", "returns", "return_ref",
          [("return_ref", *_REF), ("status", "return_status", _enum(*RETURN_STATES)),
           ("observed_at", "time", _time_param)]),
    _spec("reservation.book", "restricted", "transaction", "reservations", "itinerary_ref",
          [("itinerary_ref", *_REF), ("offer_ref", *_REF), ("terms_digest", *_SHA)]),
    _spec("reservation.cancel", "restricted", "transaction", "reservations", "booking_ref",
          [("itinerary_ref", *_REF), ("booking_ref", *_REF), ("replacement_ref", "ref", _ref, True),
           ("terms_digest", *_SHA)]),
    _spec("purchase.place", "restricted", "transaction", "orders", "order_ref",
          [("order_ref", *_REF), ("offer_ref", *_REF), ("terms_digest", *_SHA)]),
    _spec("purchase.cancel", "restricted", "transaction", "orders", "order_ref",
          [("order_ref", *_REF), ("terms_digest", *_SHA)]),
)})
SENSITIVE = frozenset(name for name, spec in ACTIONS.items() if spec.sensitive)
TOOLS = MappingProxyType({spec.tool: name for name, spec in ACTIONS.items()})


def spec_of(action) -> ActionSpec:
    if not isinstance(action, str) or action not in ACTIONS:
        _bad("not_simulable")
    return ACTIONS[action]


def validate_params(action, params) -> Mapping:
    """Exact-key, typed, normalised parameters for ``action`` (read-only mapping). Times become canonical UTC
    text; lists become tuples. Unknown action -> ``not_simulable``; anything else wrong -> ``malformed``."""
    spec = spec_of(action)
    if not isinstance(params, Mapping) or set(params) != {p.name for p in spec.params}:
        _bad()
    out = {p.name: p.check(params[p.name]) for p in spec.params}
    if action == "calendar.hold":
        start, end = parse_time(out["start"]), parse_time(out["end"])
        if not start < end <= start + MAX_HOLD_SPAN:
            _bad()
    if action == "reservation.cancel" and out["replacement_ref"] == out["booking_ref"]:
        _bad()
    _check_value(out)
    return MappingProxyType(out)


_SCHEMA_TYPES = {
    "ref": {"type": "string", "pattern": "^" + REF_RE.pattern + "$"},
    "fp": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
    "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    "text120": {"type": "string", "minLength": 1, "maxLength": 120},
    "text4000": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
    "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
    "time": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})$"},
    "emails": {"type": "array", "minItems": 1, "maxItems": 10, "items": {"type": "string"}},
    "refs": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "string"}},
    "moves": {"type": "array", "minItems": 1, "maxItems": 20, "items": {
        "type": "object", "additionalProperties": False, "required": ["doc_ref", "seen", "to_folder"],
        "properties": {"doc_ref": {"type": "string"}, "seen": {"type": "string"}, "to_folder": {"type": "string"}}}},
    "delivery_status": {"type": "string", "enum": list(DELIVERY_STATES)},
    "return_status": {"type": "string", "enum": list(RETURN_STATES)},
}


def tool_schema(action: str) -> dict:
    """Closed JSON schema of the synthetic tool for ``action`` (A registers exactly this in a PRIVATE registry).
    Every parameter is required (nullable ones accept ``null``); unknown properties are refused."""
    spec = ACTIONS[action]
    props = {}
    for p in spec.params:
        shape = dict(_SCHEMA_TYPES[p.kind])
        if p.nullable:
            shape = {"anyOf": [shape, {"type": "null"}]}
        props[p.name] = shape
    return {"name": spec.tool,
            "description": f"Simulated {action} for the Ruby Beta 9 simulation only; changes nothing real.",
            "parameters": {"type": "object", "properties": props, "required": [p.name for p in spec.params],
                           "additionalProperties": False}}


# ---------------------------------------------------------------- action-specific state and transaction identity

ABSENT = "absent"
_TRACK = {"shipments": DELIVERY_STATES, "returns": RETURN_STATES}
_TRACK_TERMINAL = {"shipments": ("delivered", "exception"), "returns": ("refunded", "rejected")}


def _tracking_pairs(collection: str) -> frozenset:
    order, terminal = _TRACK[collection], _TRACK_TERMINAL[collection]
    linear = [s for s in order if s not in terminal]
    pairs = {(ABSENT, s) for s in order}
    for i, before in enumerate(linear):
        pairs |= {(before, after) for after in linear[i + 1:]}       # forward only; skipping is allowed
        pairs |= {(before, after) for after in terminal}
    if collection == "shipments":
        pairs.discard((ABSENT, "exception"))
    return frozenset(pairs)


# collection -> allowed (state_before, state_after). Anything else is refused: a regression of a tracking status is
# ``stale``; any other unlisted move is ``malformed``. No collection has a "sent", "confirmed hold", "deleted" or
# "paid" state: email stays a draft, a calendar hold never becomes an invitation, documents are never deleted.
TRANSITIONS = MappingProxyType({
    "tasks": frozenset({(ABSENT, "open"), ("open", "open")}),
    "drafts": frozenset({(ABSENT, "draft")}),
    "documents": frozenset({("inbox", "filed")}),
    "calendar": frozenset({(ABSENT, "hold"), ("hold", "released")}),
    "materials": frozenset({(ABSENT, "prepared")}),
    "shipments": _tracking_pairs("shipments"),
    "returns": _tracking_pairs("returns"),
    "reservations": frozenset({(ABSENT, "confirmed"), ("confirmed", "cancelled")}),
    "orders": frozenset({(ABSENT, "placed"), ("placed", "cancelled")}),
})


def transition_code(collection: str, before: str, after: str) -> Optional[str]:
    """``None`` when ``before -> after`` is allowed in ``collection``; ``stale`` for a tracking regression or
    repeat; ``malformed`` otherwise."""
    allowed = TRANSITIONS.get(collection)
    if allowed is None:
        return "malformed"
    if (before, after) in allowed:
        return None
    if collection in _TRACK and before in _TRACK[collection] and after in _TRACK[collection]:
        return "stale"
    return "malformed"


JOURNAL_STATES = ("intent", "submitted", "confirmed", "failed", "unknown")
JOURNAL_TRANSITIONS = MappingProxyType({   # every txn key walks these; "unknown" resolves only by lookup
    "intent": ("submitted", "failed"), "submitted": ("confirmed", "failed", "unknown"),
    "unknown": ("confirmed", "failed"), "confirmed": (), "failed": (),
})
LEDGER_KINDS = ("consumed", "routine_use")          # ledger.jsonl record kinds
PENDING_KINDS = ("proposal", "approval", "refusal")  # pending.jsonl record kinds
RECOMMENDATION_SCHEMA = "ruby.b9.recommendation/1"  # recommendation input schema
RECOMMENDATION_ORIGINS = ("b7_shadow", "b8_autoprep", "synthetic")
MAX_RECOMMENDATION_BYTES = 16 * 1024
RECOMMENDATION_VERDICTS = ("ask_fresh_approval", "hold_no_cancel", "refused")
_VENDOR_PREFIX = {"reservation.book": "bk-", "purchase.place": "od-"}


def txn_key(action: str, target: str, terms_digest: str) -> str:
    """Idempotency key of one transaction: the same action on the same target with the same exact terms is ONE
    transaction, whichever proposal or approval carries it (duplicate booking refused)."""
    if action not in SENSITIVE:
        _bad("not_simulable")
    return digest({"schema": SCHEMA, "action": action, "target": _ref(target),
                   "terms_digest": _regex(SHA_RE)(terms_digest)})


def proposal_txn_key(proposal: "Proposal") -> str:
    return txn_key(proposal.action, proposal.target, proposal.params["terms_digest"])


def vendor_ref(action: str, key: str) -> str:
    """Deterministic simulated vendor reference for a placing action (``bk-``/``od-`` + 20 hex of the txn key), so
    recovery can look the vendor record up read-only without the port's response."""
    if action not in _VENDOR_PREFIX:
        _bad("not_simulable")
    return _VENDOR_PREFIX[action] + _regex(SHA_RE)(key)[:20]


def hands_fence(action: str, *, now: datetime, version: int = _protocol.PROTOCOL) -> str:
    """The real Hands boundary's verdict on a request for ``action``. Builds a complete
    well-formed request doc at ``version`` and runs ``ruby.hands.protocol.validate_request``; returns its code.
    Every :data:`ACTIONS` name must come back ``never:*`` or ``not_allowlisted``, never ``ok``."""
    require_aware(now)
    created = now.replace(microsecond=0) - timedelta(minutes=1)
    doc = {"v": version, "request_id": "b9fence" + "0" * 8, "action_type": action,
           "params": {"tasks": [{"id": "t1", "seen": "0" * 16, "due_date": "2027-01-01"}]},
           "why_ref": "sim:fence", "origin_lane": "personal", "level": "ask",
           "created_at": created.isoformat(timespec="seconds"),
           "expires_at": (created + timedelta(hours=1)).isoformat(timespec="seconds"),
           "evidence_sources": ["user"], "taint": "none"}
    _ok, code = _protocol.validate_request(doc, now)
    return code


# ---------------------------------------------------------------- typed documents

def _exact(doc, keys) -> Mapping:
    if not isinstance(doc, Mapping) or set(doc) != set(keys):
        _bad()
    return doc


def _schema_of(doc) -> None:
    if doc.get("schema") != SCHEMA:
        _bad("schema")


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


def _set(obj, name, value):
    object.__setattr__(obj, name, value)


@dataclass(frozen=True)
class Actor:
    """Who gives consent. ``profile`` is the simulated owner profile; ``channel`` one of :data:`CHANNELS`."""
    profile: str
    channel: str
    user_id: str

    def __post_init__(self):
        _regex(PROFILE_RE)(self.profile)
        _enum(*CHANNELS)(self.channel)
        _regex(USER_ID_RE)(self.user_id)

    def to_doc(self) -> dict:
        return {"profile": self.profile, "channel": self.channel, "user_id": self.user_id}

    @classmethod
    def from_doc(cls, doc) -> "Actor":
        doc = _exact(doc, ("profile", "channel", "user_id"))
        return cls(doc["profile"], doc["channel"], doc["user_id"])


@dataclass(frozen=True)
class Proposal:
    """A recommendation or user request for ONE action. It carries no authority and no approval field.

    ``params`` exact per :data:`ACTIONS`; ``target`` == ``params[spec.target_param]``; ``evidence`` = sorted
    unique Hands provenance tokens (``authority.clean_sources``), ``taint`` derived; ``world_digest`` = the
    SimWorld digest the proposal was built on (``stale`` when it moved)."""
    proposal_id: str
    action: str
    params: Mapping
    target: str
    profile: str
    route: str
    lane: str
    evidence: tuple
    created_at: datetime
    expires_at: datetime
    world_digest: str

    def __post_init__(self):
        _regex(PROPOSAL_ID_RE)(self.proposal_id)
        spec = spec_of(self.action)
        _set(self, "params", validate_params(self.action, self.params))
        if self.target != self.params[spec.target_param]:
            _bad()
        _regex(PROFILE_RE)(self.profile)
        _enum(*ROUTES)(self.route)
        if self.lane == "work":
            _bad("work_lane")
        _enum(*LANES)(self.lane)
        evidence = tuple(self.evidence) if isinstance(self.evidence, (list, tuple)) else None
        if evidence is None or _authority.clean_sources(list(evidence)) != list(evidence):
            _bad()
        _set(self, "evidence", evidence)
        _set(self, "created_at", _stored_time(self.created_at))
        _set(self, "expires_at", _stored_time(self.expires_at))
        if not self.created_at < self.expires_at <= self.created_at + MAX_PROPOSAL_TTL:
            _bad()
        _regex(SHA_RE)(self.world_digest)

    @property
    def spec(self) -> ActionSpec:
        return ACTIONS[self.action]

    @property
    def taint(self) -> str:
        return _authority.taint_of(list(self.evidence))

    def to_doc(self) -> dict:
        return {"schema": SCHEMA, "proposal_id": self.proposal_id, "action": self.action,
                "params": _plain(self.params), "target": self.target, "profile": self.profile, "route": self.route,
                "lane": self.lane, "evidence": list(self.evidence), "created_at": time_text(self.created_at),
                "expires_at": time_text(self.expires_at), "world_digest": self.world_digest}

    def digest(self) -> str:
        return digest(self.to_doc())

    @classmethod
    def from_doc(cls, doc) -> "Proposal":
        keys = ("schema", "proposal_id", "action", "params", "target", "profile", "route", "lane", "evidence",
                "created_at", "expires_at", "world_digest")
        doc = _exact(doc, keys)
        _schema_of(doc)
        spec_of(doc["action"])
        return cls(proposal_id=doc["proposal_id"], action=doc["action"], params=doc["params"], target=doc["target"],
                   profile=doc["profile"], route=doc["route"], lane=doc["lane"], evidence=doc["evidence"],
                   created_at=parse_time(doc["created_at"]), expires_at=parse_time(doc["expires_at"]),
                   world_digest=doc["world_digest"])


def _reservation_item(item) -> Mapping:
    item = _exact(item, ("property_ref", "check_in", "check_out", "room", "occupancy"))
    occ = _exact(item["occupancy"], ("adults", "children", "rooms"))
    out = {"property_ref": _ref(item["property_ref"]), "check_in": _date(item["check_in"]),
           "check_out": _date(item["check_out"]), "room": _enum(*ROOMS)(item["room"]),
           "occupancy": {"adults": _int(1, 9)(occ["adults"]), "children": _int(0, 9)(occ["children"]),
                         "rooms": _int(1, 9)(occ["rooms"])}}
    if not out["check_in"] < out["check_out"]:
        _bad()
    return out


def _purchase_item(item) -> Mapping:
    item = _exact(item, ("item_ref", "quantity"))
    return {"item_ref": _ref(item["item_ref"]), "quantity": _int(1, 99)(item["quantity"])}


TERMS_KINDS = MappingProxyType({"reservation": _reservation_item, "purchase": _purchase_item})


@dataclass(frozen=True)
class Terms:
    """Exact vendor terms for one transaction, as quoted by the simulated vendor at ``quoted_at``.

    ``cancel_deadline`` is an EXCLUSIVE end (free cancellation while ``now < cancel_deadline``); a refundable offer
    has one, a non-refundable offer has none. ``recovery`` = the exact steps shown to the user. Valid only while
    ``fresh(now)``: evidence not older than :data:`MAX_EVIDENCE_AGE` and ``now < valid_until``."""
    terms_id: str
    kind: str
    vendor: str
    item: Mapping
    amount_cents: int
    currency: str
    taxes_included: bool
    refundable: bool
    cancel_deadline: Optional[datetime]
    penalty_cents: int
    recovery: tuple
    quoted_at: datetime
    valid_until: datetime

    def __post_init__(self):
        _ref(self.terms_id)
        _enum(*TERMS_KINDS)(self.kind)
        _ref(self.vendor)
        _set(self, "item", _freeze(TERMS_KINDS[self.kind](self.item)))
        _int(0, 10 ** 9)(self.amount_cents)
        _regex(CURRENCY_RE)(self.currency)
        if not isinstance(self.taxes_included, bool) or not isinstance(self.refundable, bool):
            _bad()
        if self.refundable:
            _set(self, "cancel_deadline", _stored_time(self.cancel_deadline))
        elif self.cancel_deadline is not None:
            _bad()
        _int(0, self.amount_cents)(self.penalty_cents)
        recovery = tuple(self.recovery) if isinstance(self.recovery, (list, tuple)) else ()
        if not 1 <= len(recovery) <= 8:
            _bad()
        _set(self, "recovery", tuple(_text(step, 140) for step in recovery))
        _set(self, "quoted_at", _stored_time(self.quoted_at))
        _set(self, "valid_until", _stored_time(self.valid_until))
        if not self.quoted_at < self.valid_until <= self.quoted_at + MAX_TERMS_VALIDITY:
            _bad()

    def fresh(self, now: datetime) -> bool:
        require_aware(now)
        return self.quoted_at - CLOCK_SKEW <= now and now - self.quoted_at <= MAX_EVIDENCE_AGE \
            and now < self.valid_until

    def free_cancel_open(self, now: datetime) -> bool:
        require_aware(now)
        return self.refundable and now < self.cancel_deadline

    def to_doc(self) -> dict:
        return {"schema": SCHEMA, "terms_id": self.terms_id, "kind": self.kind, "vendor": self.vendor,
                "item": _plain(self.item), "amount_cents": self.amount_cents, "currency": self.currency,
                "taxes_included": self.taxes_included, "refundable": self.refundable,
                "cancel_deadline": None if self.cancel_deadline is None else time_text(self.cancel_deadline),
                "cancel_end": "exclusive", "penalty_cents": self.penalty_cents, "recovery": list(self.recovery),
                "quoted_at": time_text(self.quoted_at), "valid_until": time_text(self.valid_until)}

    def digest(self) -> str:
        return digest(self.to_doc())

    @classmethod
    def from_doc(cls, doc) -> "Terms":
        keys = ("schema", "terms_id", "kind", "vendor", "item", "amount_cents", "currency", "taxes_included",
                "refundable", "cancel_deadline", "cancel_end", "penalty_cents", "recovery", "quoted_at",
                "valid_until")
        doc = _exact(doc, keys)
        _schema_of(doc)
        if doc["cancel_end"] != "exclusive":
            _bad()
        deadline = None if doc["cancel_deadline"] is None else parse_time(doc["cancel_deadline"])
        return cls(terms_id=doc["terms_id"], kind=doc["kind"], vendor=doc["vendor"], item=doc["item"],
                   amount_cents=doc["amount_cents"], currency=doc["currency"],
                   taxes_included=doc["taxes_included"], refundable=doc["refundable"], cancel_deadline=deadline,
                   penalty_cents=doc["penalty_cents"], recovery=doc["recovery"],
                   quoted_at=parse_time(doc["quoted_at"]), valid_until=parse_time(doc["valid_until"]))


def new_id(prefix: str) -> str:
    """Fresh ``p``/``a`` + 32 hex id or a bare 32-hex nonce (``prefix=""``)."""
    if prefix not in ("p", "a", ""):
        raise ValueError("prefix must be 'p', 'a' or ''")
    return prefix + secrets.token_hex(16)


@dataclass(frozen=True)
class Approval:
    """Explicit user consent for ONE exact proposal: bound to its digest, action, target, (sensitive) terms digest
    and actor; single use (``approval_id`` and ``nonce`` are consumed by the replay ledger); at most
    :data:`APPROVAL_TTL`. Minted only by :meth:`issue` on the consent path (CLI ``grant`` verb, demo, tests) and loaded
    by :meth:`from_doc`; nothing derives one from recommendations, offers, receipts, model text or preview text."""
    approval_id: str
    proposal_digest: str
    action: str
    target: str
    terms_digest: Optional[str]
    actor: Actor
    issued_at: datetime
    expires_at: datetime
    nonce: str

    def __post_init__(self):
        _regex(APPROVAL_ID_RE)(self.approval_id)
        _regex(SHA_RE)(self.proposal_digest)
        spec_of(self.action)
        _ref(self.target)
        if self.action in SENSITIVE:
            _regex(SHA_RE)(self.terms_digest)
        elif self.terms_digest is not None:
            _bad()
        if type(self.actor) is not Actor:
            _bad()
        _set(self, "issued_at", _stored_time(self.issued_at))
        _set(self, "expires_at", _stored_time(self.expires_at))
        if not self.issued_at < self.expires_at <= self.issued_at + APPROVAL_TTL:
            _bad()
        _regex(NONCE_RE)(self.nonce)

    @classmethod
    def issue(cls, proposal: Proposal, *, actor: Actor, now: datetime, terms: Optional[Terms] = None,
              ttl: timedelta = APPROVAL_TTL, approval_id: Optional[str] = None,
              nonce: Optional[str] = None) -> "Approval":
        """Consent to exactly ``proposal`` (and, for :data:`SENSITIVE` actions, exactly ``terms``) now. Expires at
        the earlier of ``now + ttl`` and the proposal's expiry."""
        if type(proposal) is not Proposal or type(actor) is not Actor:
            _bad()
        issued = require_aware(now).replace(microsecond=0)
        if issued >= proposal.expires_at:
            _bad("expired")
        if proposal.action in SENSITIVE:
            if terms is None:
                _bad("missing")
            if type(terms) is not Terms or terms.digest() != proposal.params["terms_digest"]:
                _bad("terms_changed")
        elif terms is not None:
            _bad()
        if not isinstance(ttl, timedelta) or not timedelta(0) < ttl <= APPROVAL_TTL:
            _bad()
        return cls(approval_id=approval_id or new_id("a"), proposal_digest=proposal.digest(),
                   action=proposal.action, target=proposal.target,
                   terms_digest=terms.digest() if terms is not None else None, actor=actor, issued_at=issued,
                   expires_at=min(issued + ttl, proposal.expires_at), nonce=nonce or new_id(""))

    def to_doc(self) -> dict:
        return {"schema": SCHEMA, "approval_id": self.approval_id, "proposal_digest": self.proposal_digest,
                "action": self.action, "target": self.target, "terms_digest": self.terms_digest,
                "actor": self.actor.to_doc(), "issued_at": time_text(self.issued_at),
                "expires_at": time_text(self.expires_at), "nonce": self.nonce}

    def digest(self) -> str:
        return digest(self.to_doc())

    @classmethod
    def from_doc(cls, doc) -> "Approval":
        if not isinstance(doc, Mapping) or set(doc) != {"schema", "approval_id", "proposal_digest", "action",
                                                       "target", "terms_digest", "actor", "issued_at",
                                                       "expires_at", "nonce"}:
            _bad("not_approval")         # receipts, digests, verdicts, preview text: never consent
        _schema_of(doc)
        return cls(approval_id=doc["approval_id"], proposal_digest=doc["proposal_digest"], action=doc["action"],
                   target=doc["target"], terms_digest=doc["terms_digest"], actor=Actor.from_doc(doc["actor"]),
                   issued_at=parse_time(doc["issued_at"]), expires_at=parse_time(doc["expires_at"]),
                   nonce=doc["nonce"])


def require_approval(value) -> Optional[Approval]:
    """The approval slot accepts only ``None`` or a real :class:`Approval`; anything else is ``not_approval``."""
    if value is None or type(value) is Approval:
        return value
    _bad("not_approval")


# ---------------------------------------------------------------- gate

HOLD_REASONS = ("", "held", "control_unavailable", "stop_invalid", "config_missing", "store_unavailable")


@dataclass(frozen=True)
class Gate:
    """One read of the simulation's control state. ``revoked`` holds deny-only latch keys (:data:`REVOKE_RE`);
    ``config_digest`` = sha256 of ``config.json`` bytes (a different value at commit than at entry is a policy swap:
    ``changed``). A gate without a config is always held."""
    held: bool
    hold_reason: str
    stop_id: Optional[str]
    stop_at: Optional[datetime]
    revoked: frozenset
    config_digest: Optional[str]
    read_at: datetime

    def __post_init__(self):
        if not isinstance(self.held, bool) or self.hold_reason not in HOLD_REASONS or \
                self.held != bool(self.hold_reason):
            raise ValueError("gate hold state is inconsistent")
        if (self.stop_id is None) != (self.stop_at is None):
            raise ValueError("gate stop marker is inconsistent")
        if self.stop_id is not None:
            if not isinstance(self.stop_id, str) or STOP_ID_RE.fullmatch(self.stop_id) is None:
                raise ValueError("bad stop id")
            require_aware(self.stop_at)
        if not isinstance(self.revoked, frozenset) or any(
                not isinstance(k, str) or REVOKE_RE.fullmatch(k) is None for k in self.revoked):
            raise ValueError("bad revocation key")
        if self.config_digest is None:
            if not self.held:
                raise ValueError("a gate without a config must be held")
        elif not isinstance(self.config_digest, str) or SHA_RE.fullmatch(self.config_digest) is None:
            raise ValueError("bad config digest")
        require_aware(self.read_at)


GateFn = Callable[[], Gate]
"""Returns a FRESH :class:`Gate` on every call; callers invoke it at entry and again immediately before commit."""

AdmitFn = Callable[["Proposal", Optional["Approval"]], "Decision"]
"""The orchestrator binds ``autonomy.admit`` to the policy, actor, gate, ledger, world digest and clock,
then passes the bound function to the everyday and transaction flows."""


def revocation_keys(proposal: Proposal, approval: Optional[Approval] = None) -> frozenset:
    keys = {"all", "action:" + proposal.action, "target:" + proposal.target, "proposal:" + proposal.proposal_id}
    if approval is not None:
        keys.add("approval:" + approval.approval_id)
    return frozenset(keys)


def gate_code(gate: Gate, *, proposal: Proposal, approval: Optional[Approval] = None, now: datetime,
              entry: Optional[Gate] = None) -> Optional[str]:
    """The shared gate checks, in order: ``held``, ``stopped`` (STOP epoch: proposal created or approval issued at
    or before ``stop_at``), ``revoked`` (any latch key matching ``all`` / action / target / proposal / approval),
    ``expired`` (proposal or approval), ``changed`` (config digest differs from the ``entry`` gate). ``None`` =
    open. Admission checks it first; each flow checks a fresh gate immediately before the port call."""
    require_aware(now)
    if gate.held:
        return "held"
    if gate.stop_at is not None and (proposal.created_at <= gate.stop_at or
                                     (approval is not None and approval.issued_at <= gate.stop_at)):
        return "stopped"
    if gate.revoked & revocation_keys(proposal, approval):
        return "revoked"
    if now >= proposal.expires_at or (approval is not None and now >= approval.expires_at):
        return "expired"
    if entry is not None and entry.config_digest != gate.config_digest:
        return "changed"
    return None


# ---------------------------------------------------------------- decisions, previews, outcomes, tool results

VIAS = ("none", "approval", "routine", "refused")


@dataclass(frozen=True)
class Decision:
    """Admission verdict for one proposal. ``ok`` iff ``code == "ok"``; ``via`` says what authorised it (``none`` only at
    observe/prepare level, ``approval`` with the consumed ``approval_id``, ``routine`` under a RoutineRule).
    Bound to ``proposal_digest``: both flows refuse a decision for any other proposal (``changed``)."""
    ok: bool
    code: str
    level: str
    via: str
    proposal_digest: str
    approval_id: Optional[str]
    decided_at: datetime

    def __post_init__(self):
        if not isinstance(self.ok, bool) or self.level not in LEVELS or self.via not in VIAS:
            raise ValueError("bad decision")
        if self.ok != (self.code == "ok") or (not self.ok and self.code not in CODES):
            raise ValueError("decision ok/code mismatch")
        if self.ok == (self.via == "refused"):
            raise ValueError("decision via mismatch")
        if (self.via == "approval") != (self.approval_id is not None) and self.ok:
            raise ValueError("decision approval mismatch")
        if self.approval_id is not None and APPROVAL_ID_RE.fullmatch(self.approval_id) is None:
            raise ValueError("bad approval id")
        if SHA_RE.fullmatch(self.proposal_digest or "") is None:
            raise ValueError("bad proposal digest")
        require_aware(self.decided_at)

    @classmethod
    def allow(cls, proposal: Proposal, *, level: str, via: str, approval_id: Optional[str], now: datetime):
        return cls(True, "ok", level, via, proposal.digest(), approval_id, require_aware(now))

    @classmethod
    def refuse(cls, proposal: Proposal, code: str, *, level: str, now: datetime, approval_id: Optional[str] = None):
        return cls(False, code, level, "refused", proposal.digest(), approval_id, require_aware(now))


def _line(text: str) -> str:
    """One bounded display line: keeps the leading indent, collapses any other whitespace (incl. newlines)."""
    text = str(text)
    indent = text[:len(text) - len(text.lstrip(" "))]
    text = indent + " ".join(text.split())
    return text if len(text) <= MAX_LINE else text[:MAX_LINE - 3] + "..."


def money(cents: int, currency: str) -> str:
    """``USD 1,047.00``: integer minor units only, never floats."""
    _int(0, 10 ** 9)(cents)
    _regex(CURRENCY_RE)(currency)
    return f"{currency} {cents // 100:,}.{cents % 100:02d}"


@dataclass(frozen=True)
class Change:
    """One before/after line of a preview (already rendered, short, no private free text beyond the fixture)."""
    field: str
    before: str
    after: str

    def __post_init__(self):
        _text(self.field, 40)
        for value in (self.before, self.after):
            if not isinstance(value, str) or len(value) > 120:
                raise ValueError("bad change text")


NEEDS = ("none", "approval", "fresh_approval")
_NEEDS_TEXT = {"none": "Needs: nothing; observe/prepare only, no approval used.",
               "approval": "Needs: your approval for this exact change.",
               "fresh_approval": "Needs: a fresh approval for these exact terms (valid 10 minutes)."}


@dataclass(frozen=True)
class Preview:
    """What the user sees before consenting: summary, exact before/after changes, exact terms for sensitive actions,
    what consent is needed, and the fixed simulation footer. Pure: building one never mutates anything."""
    action: str
    proposal_digest: str
    summary: str
    changes: tuple
    terms: Optional[Terms]
    needs: str

    def __post_init__(self):
        spec_of(self.action)
        _regex(SHA_RE)(self.proposal_digest)
        _text(self.summary, 120)
        if not isinstance(self.changes, tuple) or len(self.changes) > 20 or \
                any(type(c) is not Change for c in self.changes):
            raise ValueError("bad preview changes")
        if (self.terms is not None) != (self.action in SENSITIVE) or \
                (self.terms is not None and type(self.terms) is not Terms):
            raise ValueError("terms belong exactly to sensitive actions")
        if self.needs not in NEEDS or (self.action in SENSITIVE and self.needs != "fresh_approval"):
            raise ValueError("bad preview needs")

    def lines(self) -> tuple:
        out = [f"Simulated {self.action}: {self.summary}"]
        out += [f"  {c.field}: {c.before} -> {c.after}" for c in self.changes]
        t = self.terms
        if t is not None:
            taxes = "taxes included" if t.taxes_included else "taxes NOT included"
            out.append(f"Terms: {t.vendor} {money(t.amount_cents, t.currency)}, {taxes}")
            if t.refundable:
                out.append(f"Cancellation: free cancellation until {time_text(t.cancel_deadline)} (exclusive); "
                           f"penalty after that {money(t.penalty_cents, t.currency)}")
            else:
                out.append(f"Cancellation: non-refundable; penalty {money(t.penalty_cents, t.currency)}")
            out.append(f"Quote checked {time_text(t.quoted_at)}; valid until {time_text(t.valid_until)}")
            out += [f"Recovery {i}: {step}" for i, step in enumerate(t.recovery, 1)]
        out.append(_NEEDS_TEXT[self.needs])
        out.append(SIM_FOOTER)
        return tuple(_line(x) for x in out)


STATUSES = ("simulated", "refused", "failed", "unknown")


@dataclass(frozen=True)
class Outcome:
    """Result of one execution attempt. ``simulated`` + ``ok``: the port call happened and was read back.
    ``refused``: nothing called (any refusal code). ``failed``: the port refused or errored and nothing changed
    (``port_failed`` or the port's code). ``unknown`` + ``uncertain``: the call may have happened; reconcile by
    read-only lookup, never re-submit. ``journal_seq`` is the transaction journal record (0 = none)."""
    status: str
    code: str
    action: str
    proposal_digest: str
    world_digest: str
    journal_seq: int
    ref: Optional[str]

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError("bad outcome status")
        if (self.status == "simulated") != (self.code == "ok"):
            raise ValueError("outcome status/code mismatch")
        if self.status != "simulated" and self.code not in CODES:
            raise ValueError("bad outcome code")
        if self.status == "unknown" and self.code != "uncertain":
            raise ValueError("unknown outcomes carry 'uncertain'")
        spec_of(self.action)
        if SHA_RE.fullmatch(self.proposal_digest or "") is None or SHA_RE.fullmatch(self.world_digest or "") is None:
            raise ValueError("bad outcome digest")
        if not isinstance(self.journal_seq, int) or isinstance(self.journal_seq, bool) or self.journal_seq < 0:
            raise ValueError("bad journal seq")
        if self.ref is not None:
            _ref(self.ref)

    def to_doc(self) -> dict:
        return {"schema": SCHEMA, "status": self.status, "code": self.code, "action": self.action,
                "proposal_digest": self.proposal_digest, "world_digest": self.world_digest,
                "journal_seq": self.journal_seq, "ref": self.ref}

    @classmethod
    def from_doc(cls, doc) -> "Outcome":
        doc = _exact(doc, ("schema", "status", "code", "action", "proposal_digest", "world_digest", "journal_seq",
                           "ref"))
        _schema_of(doc)
        try:
            return cls(doc["status"], doc["code"], doc["action"], doc["proposal_digest"], doc["world_digest"],
                       doc["journal_seq"], doc["ref"])
        except ValueError as exc:
            if isinstance(exc, SimRefusal):
                raise
            _bad()


TOOL_RESULT_KEYS = frozenset({"ok", "code", "action", "ref", "state"})


def check_tool_result(doc) -> dict:
    """Validate one :class:`ActionPort` result: exactly ``{ok, code, action, ref, state}``. ``ok`` true: ``code``
    ``"ok"``, ``action`` a simulated action, ``ref`` its target, ``state`` the record after the change (bounded
    JSON object). ``ok`` false: ``code`` in :data:`CODES`; ``action``/``ref``/``state`` may be null. Host errors
    (``{"error": ...}``), extra keys or floats are ``malformed``."""
    if not isinstance(doc, Mapping) or set(doc) != TOOL_RESULT_KEYS or not isinstance(doc["ok"], bool):
        _bad()
    _check_value(doc)
    if len(dumps(doc)) > MAX_DOC_BYTES:
        _bad()
    if doc["ok"]:
        if doc["code"] != "ok" or doc["action"] not in ACTIONS or not isinstance(doc["state"], Mapping):
            _bad()
        _ref(doc["ref"])
    else:
        if doc["code"] not in CODES or (doc["action"] is not None and doc["action"] not in ACTIONS):
            _bad()
        if doc["ref"] is not None:
            _ref(doc["ref"])
        if doc["state"] is not None and not isinstance(doc["state"], Mapping):
            _bad()
    return dict(doc)


@runtime_checkable
class ActionPort(Protocol):
    """Implemented by ``SimPort`` in memory and ``RegistryPort`` over a private host ToolRegistry.
    ``route`` is one of :data:`ROUTES`. ``call(tool, args)`` performs one simulated provider-side action against
    the simulated world (``SimWorld.apply``) and returns a :func:`check_tool_result` document; it never raises for a
    refusal. The port call IS the simulated commit: gates are re-read immediately before it."""
    route: str

    def call(self, tool: str, args: Mapping) -> Mapping:
        ...


# ---------------------------------------------------------------- durable sim directory

MARKER = ".rubysim"
LOCK_NAME = "lock"
CONTROL = "control"
JSON_FILES = MappingProxyType({        # filename -> writer ID
    "config.json": "E", "world.json": "C",
})
JSONL_FILES = MappingProxyType({
    "ledger.jsonl": "B", "journal.jsonl": "D", "pending.jsonl": "E", "control/revocations.jsonl": "INT",
})
ROOT_ENTRIES = frozenset({MARKER, LOCK_NAME, CONTROL, *JSON_FILES, *JSONL_FILES})
CONTROL_ENTRIES = frozenset({"HOLD", "STOP", "revocations.jsonl"})
FORBIDDEN_NAMES = frozenset({   # Ruby workspace, Hands profile or Hermes home state: never a sim dir
    "ruby.db", "hands.db", "queue", "grants", "HOLD", "STOP", ".env", "config.yaml", "auth.json", "hands.json",
    "collectors.json", "state.json", "missions", "profiles", "SOUL.md",
})
_TMP_PREFIX = ".tmp-"


def _unsafe(_exc=None):
    raise SimRefusal("unsafe_dir")


def _hermes_roots() -> list:
    roots = []
    home = os.environ.get("HOME")
    if home and os.path.isabs(home):
        roots.append(os.path.realpath(os.path.join(home, ".hermes")))
    hermes_home = os.environ.get("HERMES_HOME")
    if hermes_home and os.path.isabs(hermes_home):
        roots.append(os.path.realpath(hermes_home))
    return roots


def _within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _fsync_dir(path: str) -> None:
    if os.name == "nt":       # pragma: no cover
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class SimDir:
    """One owner-only simulation directory: the ONLY place rubysim state lives.

    Layout: ``.rubysim`` marker and ``lock``, ``config.json``, ``world.json``, ``ledger.jsonl``,
    ``journal.jsonl``, ``pending.jsonl``, ``control/HOLD``, ``control/STOP``, and
    ``control/revocations.jsonl``. Nothing else may exist (``.tmp-*`` leftovers of
    a crashed replace are ignored).

    Writes go only through :meth:`replace_json` / :meth:`append_record` / :meth:`seal_torn` and only while
    :meth:`locked` is held: one exclusive cross-process lock serialises every read-check-write critical section.
    Use one ``SimDir`` instance per process and path (the lock is re-entrant per instance)."""

    def __init__(self, path: Path, _token):
        if _token is not _OPEN:
            raise TypeError("use SimDir.open()")
        self.path = path
        self._depth = 0
        self._lock_fd = None

    # ---- opening
    @classmethod
    def open(cls, path, *, create: bool = False) -> "SimDir":
        """Open (``create``: or create) a sim dir. ``unsafe_dir`` unless the path is absolute, normalised, free of
        links, outside every Hermes home (``$HOME/.hermes``, ``$HERMES_HOME``), not inside a Ruby workspace, owner-
        only, and either empty (create) or carrying the exact marker with only known entries."""
        try:
            raw = os.fspath(path)
        except TypeError:
            _unsafe()
        if not isinstance(raw, str) or not os.path.isabs(raw) or os.path.normpath(raw) != raw or "\x00" in raw:
            _unsafe()
        if os.path.realpath(raw) != raw:
            if os.path.lexists(raw) or os.path.realpath(os.path.dirname(raw)) != os.path.dirname(raw):
                _unsafe()
        for root in _hermes_roots():
            if _within(os.path.realpath(raw), root):
                _unsafe()
        parent = os.path.dirname(raw)
        while True:
            for name in ("ruby.db", "hands.db"):
                if os.path.lexists(os.path.join(parent, name)):
                    _unsafe()
            if parent == os.path.dirname(parent):
                break
            parent = os.path.dirname(parent)
        p = Path(raw)
        if not os.path.lexists(raw):
            if not create:
                _unsafe()
            parent = os.path.dirname(raw)
            if not os.path.isdir(parent) or os.path.islink(parent):
                _unsafe()
            try:
                _permissions.make_private_dir(raw)
            except (OSError, _permissions.UnsafeStorage) as exc:
                _unsafe(exc)
        try:
            _permissions.check_dir(raw, private=True)
            entries = set(os.listdir(raw))
        except (OSError, _permissions.UnsafeStorage) as exc:
            _unsafe(exc)
        if entries & FORBIDDEN_NAMES:
            _unsafe()
        entries = {e for e in entries if not e.startswith(_TMP_PREFIX)}
        sim = cls(p, _OPEN)
        if MARKER not in entries:
            if entries or not create:
                _unsafe()
            sim._init_fresh()
        else:
            if not entries <= ROOT_ENTRIES:
                _unsafe()
            if sim._read_bytes(MARKER, 256) != dumps({"schema": SCHEMA}):
                _unsafe()
            if CONTROL in entries:
                try:
                    _permissions.check_dir(str(p / CONTROL), private=True)
                    if not set(os.listdir(p / CONTROL)) - {e for e in os.listdir(p / CONTROL)
                                                           if e.startswith(_TMP_PREFIX)} <= CONTROL_ENTRIES:
                        _unsafe()
                except (OSError, _permissions.UnsafeStorage) as exc:
                    _unsafe(exc)
        return sim

    def _init_fresh(self) -> None:
        try:
            fd = _authority.open_nofollow(self.path / MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, dumps({"schema": SCHEMA}))
                os.fsync(fd)
            finally:
                os.close(fd)
            _permissions.make_private_dir(str(self.path / CONTROL))
            _fsync_dir(str(self.path))
        except (OSError, _permissions.UnsafeStorage) as exc:
            _unsafe(exc)

    # ---- locking
    @contextlib.contextmanager
    def locked(self, timeout: float = 5.0):
        """Hold the exclusive cross-process lock (re-entrant per instance). ``busy`` after ``timeout`` seconds."""
        if self._depth:
            self._depth += 1
            try:
                yield self
            finally:
                self._depth -= 1
            return
        try:
            fd = _authority.open_nofollow(self.path / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            _unsafe(exc)
        try:
            try:
                _permissions.check_fd(fd, private=True)
            except (OSError, _permissions.UnsafeStorage) as exc:
                _unsafe(exc)
            deadline = _time.monotonic() + max(0.0, float(timeout))
            while True:
                try:
                    if _fcntl is not None:
                        _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                    else:      # pragma: no cover
                        _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EDEADLK):
                        raise
                    if _time.monotonic() >= deadline:
                        raise SimRefusal("busy") from None
                    _time.sleep(0.02)
            self._lock_fd, self._depth = fd, 1
            try:
                yield self
            finally:
                self._depth, self._lock_fd = 0, None
                if _fcntl is not None:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
                else:      # pragma: no cover
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)

    def _require_lock(self) -> None:
        if not self._depth:
            raise RuntimeError("rubysim: write outside SimDir.locked()")

    # ---- files
    def _file(self, name: str, allowed) -> Path:
        if not isinstance(name, str) or name not in allowed:
            _unsafe()
        return self.path / name

    def _read_bytes(self, name: str, limit: int) -> Optional[bytes]:
        try:
            return _permissions.read_private_file(str(self.path / name), limit=limit)
        except _permissions.UnsafeStorage as exc:
            if exc.code == "too_large":
                _bad("store_full")
            _unsafe(exc)
        except OSError as exc:
            _unsafe(exc)

    def read_json(self, name: str) -> Optional[dict]:
        """A JSON store (``config.json``/``world.json``) or ``None`` when absent. Unsafe file -> ``unsafe_dir``."""
        self._file(name, JSON_FILES)
        data = self._read_bytes(name, MAX_STORE_BYTES)
        return None if data is None else loads_strict(data, limit=MAX_STORE_BYTES)

    def raw_digest(self, name: str) -> Optional[str]:
        """sha256 of a JSON store's exact bytes, ``None`` when absent."""
        self._file(name, JSON_FILES)
        data = self._read_bytes(name, MAX_STORE_BYTES)
        return None if data is None else hashlib.sha256(data).hexdigest()

    def replace_json(self, name: str, doc) -> None:
        """Atomically replace a JSON store (temp file, fsync, rename, directory fsync). Lock required."""
        self._require_lock()
        target = self._file(name, JSON_FILES)
        self._write_atomic(target, dumps(doc, limit=MAX_STORE_BYTES))

    def _write_atomic(self, target: Path, data: bytes) -> None:
        tmp = target.parent / f"{_TMP_PREFIX}{target.name}-{secrets.token_hex(6)}"
        try:
            fd = _authority.open_nofollow(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as exc:
            _unsafe(exc)
        try:
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                os.fsync(fd)
            finally:
                os.close(fd)
            if os.path.lexists(target):
                try:
                    _permissions.check_file(str(target), private=True)
                except _permissions.UnsafeStorage as exc:
                    _unsafe(exc)
            _win_io.replace(tmp, target)
            _fsync_dir(str(target.parent))
        finally:
            if os.path.lexists(tmp):
                os.unlink(tmp)

    def read_records(self, name: str) -> tuple:
        """All records of a JSONL store in order (``()`` when absent). Each record is a strict JSON object whose
        ``seq`` runs 1..n; a gap or rewrite is ``malformed``. A final line without newline is a torn append (the
        record never took effect: writers fsync before acting) and reads as ``uncertain`` until
        :meth:`seal_torn` removes it."""
        self._file(name, JSONL_FILES)
        data = self._read_bytes(name, MAX_STORE_BYTES)
        if not data:
            return ()
        if not data.endswith(b"\n"):
            _bad("uncertain")
        out = []
        for i, line in enumerate(data[:-1].split(b"\n"), 1):
            if len(line) + 1 > MAX_RECORD_BYTES:
                _bad()
            record = loads_strict(line, limit=MAX_RECORD_BYTES)
            if record.get("seq") != i:
                _bad()
            out.append(record)
        return tuple(out)

    def append_record(self, name: str, record: Mapping) -> int:
        """Append one record (a JSON object without ``seq``); returns its ``seq``. The record is fsynced before this
        returns, so a caller may act on it. Lock required. Torn tail -> ``uncertain``; full -> ``store_full``."""
        self._require_lock()
        target = self._file(name, JSONL_FILES)
        if not isinstance(record, Mapping) or "seq" in record:
            _bad()
        existing = self.read_records(name)
        seq = len(existing) + 1
        line = dumps({**_plain(record), "seq": seq}, limit=MAX_RECORD_BYTES - 1) + b"\n"
        size = sum(len(dumps(r, limit=MAX_RECORD_BYTES)) + 1 for r in existing)
        if size + len(line) > MAX_STORE_BYTES:
            _bad("store_full")
        created = not os.path.lexists(target)
        flags = os.O_WRONLY | os.O_CREAT
        if os.name != "nt":
            flags |= os.O_APPEND
        try:
            fd = _authority.open_nofollow(target, flags, 0o600)
        except OSError as exc:
            _unsafe(exc)
        try:
            try:
                st = _permissions.check_fd(fd, private=True)
            except _permissions.UnsafeStorage as exc:
                _unsafe(exc)
            if st.st_size != size:
                _bad("uncertain")              # someone wrote without the lock, or non-canonical bytes
            # Windows no-follow handles lack O_APPEND. Seek on the checked descriptor while locked.
            if os.name == "nt" and os.lseek(fd, 0, os.SEEK_END) != size:
                _bad("uncertain")
            view = memoryview(line)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        if created:
            _fsync_dir(str(target.parent))
        return seq

    def seal_torn(self, name: str) -> bool:
        """Drop a torn final line (an append that never completed, so never acted on). Lock required. Called only
        by recovery (CLI ``recover`` / ``transactions.recover``); returns whether anything was removed."""
        self._require_lock()
        target = self._file(name, JSONL_FILES)
        data = self._read_bytes(name, MAX_STORE_BYTES)
        if not data or data.endswith(b"\n"):
            return False
        keep = data[:data.rfind(b"\n") + 1]
        try:
            fd = _authority.open_nofollow(target, os.O_WRONLY)
        except OSError as exc:
            _unsafe(exc)
        try:
            _permissions.check_fd(fd, private=True)
            os.ftruncate(fd, len(keep))
            os.fsync(fd)
        except _permissions.UnsafeStorage as exc:
            _unsafe(exc)
        finally:
            os.close(fd)
        return True


_OPEN = object()


# ---------------------------------------------------------------- gate files (Hands formats and readers reused)

def read_gate(sim: SimDir, *, now: datetime) -> Gate:
    """Fresh gate from ``<sim>/control`` (Hands ``hold_state`` / ``read_stop`` semantics: missing control dir,
    HOLD, or unreadable STOP = held), the revocation latch, and the config digest (no config = held). Bind this as
    the :data:`GateFn` with ``lambda: read_gate(sim, now=clock())``."""
    require_aware(now)
    control = sim.path / CONTROL
    held, reason = _authority.hold_state(control, now)
    stop = _authority.read_stop(control) if os.path.lexists(control / _authority.STOP) else None
    try:
        revoked = frozenset(r["key"] for r in sim.read_records("control/revocations.jsonl"))
        config = sim.raw_digest("config.json")
    except SimRefusal:
        held, reason, revoked, config = True, reason or "store_unavailable", frozenset(), None
    if any(not isinstance(k, str) or REVOKE_RE.fullmatch(k) is None for k in revoked):
        held, reason, revoked = True, reason or "store_unavailable", frozenset()
    if config is None and not held:
        held, reason = True, "config_missing"
    return Gate(held=held, hold_reason=reason if held else "", stop_id=stop["stop_id"] if stop else None,
                stop_at=stop["at"] if stop else None, revoked=revoked, config_digest=config, read_at=now)


def set_hold(sim: SimDir, *, now: datetime) -> None:
    """Write ``control/HOLD`` in the Hands user-HOLD format (no expiry: held until cleared). Lock required."""
    sim._require_lock()
    sim._write_atomic(sim.path / CONTROL / _authority.HOLD, dumps({"v": 1, "by": "ui", "at": stamp(now)}))


def clear_hold(sim: SimDir) -> bool:
    """Remove ``control/HOLD``. Lock required. Returns whether a HOLD was removed."""
    sim._require_lock()
    path = sim.path / CONTROL / _authority.HOLD
    if not os.path.lexists(path):
        return False
    os.unlink(path)
    _fsync_dir(str(path.parent))
    return True


def set_stop(sim: SimDir, *, now: datetime) -> str:
    """Write a new STOP epoch (Hands format ``{v, stop_id, at, by, command}``); returns its ``stop_id``. A STOP is
    never cleared: everything proposed or consented at or before it stays refused. Lock required."""
    sim._require_lock()
    stop_id = "s" + secrets.token_hex(8)
    sim._write_atomic(sim.path / CONTROL / _authority.STOP,
                      dumps({"v": 1, "stop_id": stop_id, "at": stamp(now), "by": "ui", "command": "stop"}))
    return stop_id


def latch_revocation(sim: SimDir, key: str, *, now: datetime) -> int:
    """Append a deny-only revocation latch (``all``, ``action:<a>``, ``rule:<a>``, ``target:<ref>``,
    ``proposal:<id>``, ``approval:<id>``). Never removed. Lock required. Returns the record ``seq``."""
    if not isinstance(key, str) or REVOKE_RE.fullmatch(key) is None:
        raise ValueError("bad revocation key")
    return sim.append_record("control/revocations.jsonl", {"kind": "revoke", "key": key, "at": stamp(now)})
