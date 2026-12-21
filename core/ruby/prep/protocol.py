"""PLAN-R3 T6 (``ruby-prep/v1``): the request / response protocol for ONE lookup kind, ``event_dates``.

Shared by Ruby (issue, collect) and the prep worker (T7). Stdlib only, plus the stdlib-only Hands authority helpers
(the canonical parameter hash); no other Ruby import, so the worker can carry this file without Ruby's sources.
The full shapes and limits are written down in the cycle's ``handoff/PREP-PROTOCOL.md``.

- Parameters: exactly ``{"name", "city"}``, each a short typed string: Unicode letters, ASCII digits, space and
  ``' ’ & . -``; NFC; no leading, trailing or double spaces; nothing shaped like a domain or URL (``: / @`` are
  outside the class). Lengths are derived from the 320-character message limit (N5, asserted at import).
- Origin (:func:`check_lookup`, P4 / J12 / RC11 / RC12): personal or business lane only, never local-only or
  pointer-only, never a ``health`` category or a frozen health term anywhere in the item or a parameter; each
  parameter is a substring of the item's own title after whitespace and case normalisation (the city may instead
  equal the one user-set prep city).
- Shown is sent: :func:`render_offer` puts the parameters word for word, in double quotes, in the message the user
  reads; the grant binds :func:`params_hash` of exactly those parameters.
- Response: exact keys, typed fields only (``date`` / ``venue`` / ``city``), each with a class and a limit; the venue
  refuses link-shaped text and digit runs long enough for a phone number (N6); the result city must equal the
  approved city. The source domain is never a response field: code derives it from the recorded ``fetched_url``
  (:func:`domain_of`). A response has no field that can name a new request or an action.
"""
from __future__ import annotations

import ipaddress
import json
import re
import unicodedata
from datetime import date
from urllib.parse import urlsplit

from ..hands import authority
from ..hands import protocol as hands_protocol
from . import health

PROTOCOL = "ruby-prep/v1"
KIND = "event_dates"
KINDS = (KIND,)
ACTION_TYPE = "prep.event_dates"          # the grant's action type (Hands grant format, own grants directory)
REQUEST_TTL = authority.GRANT_TTL         # 2 h: a request lives exactly as long as its single-use grant

MESSAGE_LIMIT = 320                       # ruby.prompt.MAX_TEXT (asserted equal in tests/test_prep_protocol.py)
MODEL_TEXT_RESERVE = 100                  # room left for a model-written lead-in beside the code-built sentence
NAME_MIN, NAME_MAX = 3, 48
CITY_MIN, CITY_MAX = 2, 32
VENUE_MIN, VENUE_MAX = 2, 60
DOMAIN_MAX = 80
URL_MAX = 2048
MAX_RESPONSE_BYTES = 4096

PARAM_KEYS = frozenset({"name", "city"})
REQUEST_KEYS = frozenset({"protocol", "request_id", "kind", "action_type", "params", "params_sha256", "grant_id",
                          "created_at", "expires_at"})
RESPONSE_KEYS = frozenset({"protocol", "request_id", "kind", "params_sha256", "status", "result", "fetched_url",
                           "code"})
RESULT_KEYS = frozenset({"date", "venue", "city"})
STATUSES = ("found", "not_found", "failed")
FAIL_CODES = ("health", "grant", "expired", "budget", "busy", "search", "fetch", "extract", "validation")

LABEL = "From the web, not verified"
ACCEPT_LINE = 'Reply "go" to this message to send them.'

_PARAM_PUNCT = frozenset(" '\u2019&.-")
_VENUE_PUNCT = frozenset(" '\u2019&.,-()")
_DIGITS = frozenset("0123456789")
_DOMAINISH = re.compile(r"[^\W_](?:[\w-]*[^\W_])?\.[^\W\d_]{2,}", re.UNICODE)
_WWW_HTTP = re.compile(r"(?<![^\W_])(?:www|https?)(?![^\W_])", re.IGNORECASE)
_PHONEISH = re.compile(r"\d(?:[ ().-]{0,2}\d){4,}")       # five or more digits, at most two separators apart
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?", re.ASCII)
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".onion")


# ---------------------------------------------------------------- shared character-class checks

def _in_class(value: str, punct: frozenset) -> bool:
    return all(c in punct or c in _DIGITS or unicodedata.category(c).startswith("L") for c in value)


def _text_code(value, *, lo: int, hi: int, punct: frozenset) -> str | None:
    if not isinstance(value, str):
        return "type"
    if not lo <= len(value) <= hi:
        return "length"
    if not _in_class(value, punct) or not unicodedata.is_normalized("NFC", value):
        return "class"
    if value != value.strip() or "  " in value:
        return "spacing"
    if not any(unicodedata.category(c).startswith("L") for c in value):
        return "letters"
    return None


def norm(text) -> str:
    """Whitespace- and case-normalised text for the substring rule (never for what is shown or sent)."""
    return " ".join(str(text).casefold().split())


# ---------------------------------------------------------------- 1. parameters

_LIMITS = {"name": (NAME_MIN, NAME_MAX), "city": (CITY_MIN, CITY_MAX)}


def check_param(key: str, value) -> str | None:
    lo, hi = _LIMITS[key]
    code = _text_code(value, lo=lo, hi=hi, punct=_PARAM_PUNCT)
    if code is None and (_DOMAINISH.search(value) or _WWW_HTTP.search(value)):
        code = "url"
    return None if code is None else f"params:{key}:{code}"


def check_params(params) -> str | None:
    """``None`` when ``params`` is exactly a valid ``{name, city}``; otherwise a short content-free code."""
    if not isinstance(params, dict):
        return "params:shape"
    if set(params) != PARAM_KEYS:
        return "params:keys"
    for key in ("name", "city"):
        code = check_param(key, params[key])
        if code:
            return code
    return None


def params_hash(params) -> str:
    """SHA-256 of the canonical JSON of the parameters (the Hands grant ``params_sha256`` rule)."""
    return authority.params_sha256(params)


def check_lookup(item, params, *, categories=(), prep_city=None) -> str | None:
    """May ``params`` be looked up for ``item`` (the suggestion's own record)? ``None`` = yes, else a refusal code.

    ``categories``: the categories of the learned fact / goal / question the suggestion gives as its reason.
    ``prep_city``: the one user-set city from the prep config (:func:`ruby.prep.collect.load_city`), or None."""
    code = check_params(params)
    if code:
        return code
    rec = item if isinstance(item, dict) else {}
    lane = rec.get("lane")
    if lane in ("work",) or lane not in hands_protocol.ORIGIN_LANES:      # == ruby.actions.lane_code
        return "lane:work"
    if rec.get("local_only") or rec.get("pointer_only"):
        return "lane:local_only"
    cats = [rec.get("category"), *(categories or ())]
    if any(isinstance(c, str) and c.strip().casefold() == "health" for c in cats):
        return "health:category"
    if health.any_hit(rec, params):
        return "health:term"
    title = rec.get("title")
    if not isinstance(title, str) and rec.get("source") == "mail":   # a mail record's own heading is its subject
        title = rec.get("subject")
    if not isinstance(title, str) or norm(params["name"]) not in norm(title):
        return "origin:name"
    city = norm(params["city"])
    if city not in norm(title) and not (isinstance(prep_city, str) and city == norm(prep_city)):
        return "origin:city"
    return None


# ---------------------------------------------------------------- requests

def request_doc(*, request_id: str, params: dict, grant_id: str, created_at: str, expires_at: str) -> dict:
    return {"protocol": PROTOCOL, "request_id": request_id, "kind": KIND, "action_type": ACTION_TYPE,
            "params": dict(params), "params_sha256": params_hash(params), "grant_id": grant_id,
            "created_at": created_at, "expires_at": expires_at}


def check_request(doc) -> str | None:
    """For the worker: the exact request shape (it must still verify the grant through the Hands authority)."""
    if not isinstance(doc, dict) or set(doc) != REQUEST_KEYS:
        return "request:keys"
    if doc["protocol"] != PROTOCOL or doc["kind"] != KIND or doc["action_type"] != ACTION_TYPE:
        return "request:kind"
    if not isinstance(doc["request_id"], str) or not hands_protocol.REQUEST_ID_RE.fullmatch(doc["request_id"]):
        return "request:id"
    code = check_params(doc["params"])
    if code:
        return code
    if doc["params_sha256"] != params_hash(doc["params"]):
        return "request:hash"
    if health.any_hit(doc["params"]):
        return "health:term"
    return None


# ---------------------------------------------------------------- responses

def domain_of(url) -> str | None:
    """The plain domain shown to the user, derived by code from the URL the worker fetched; None = unusable."""
    if not isinstance(url, str) or not 0 < len(url) <= URL_MAX or any(not 33 <= ord(c) <= 126 for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme not in ("https", "http") or parts.username is not None or parts.password is not None:
            return None
        parts.port                                    # noqa: B018 -- raises ValueError on a malformed port
    except ValueError:
        return None
    if not host or "@" in parts.netloc:
        return None
    host = host.rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
        return None                                   # IP literals never name a source
    except ValueError:
        pass
    if host.startswith("www."):
        host = host[4:]
    if (len(host) > DOMAIN_MAX or not _DOMAIN.fullmatch(host) or host == "localhost"
            or host.endswith(_LOCAL_SUFFIXES)):
        return None
    return host


def _venue_code(value) -> str | None:
    code = _text_code(value, lo=VENUE_MIN, hi=VENUE_MAX, punct=_VENUE_PUNCT)
    if code:
        return code
    if _DOMAINISH.search(value) or _WWW_HTTP.search(value):
        return "link"
    if _PHONEISH.search(value):
        return "digits"
    return None


def check_result(result, *, city: str) -> str | None:
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        return "result:keys"
    d = result["date"]
    try:
        if not isinstance(d, str) or not _DATE.fullmatch(d) or date.fromisoformat(d).isoformat() != d:
            return "result:date"
    except ValueError:
        return "result:date"
    code = _venue_code(result["venue"])
    if code:
        return f"result:venue:{code}"
    code = check_param("city", result["city"])
    if code:
        return "result:" + code.split(":", 1)[1]
    if norm(result["city"]) != norm(city):
        return "result:city:mismatch"
    return None


def check_response(doc, *, request_id: str, params_sha256: str, city: str):
    """-> ``(None, {"status", "result", "domain"})`` for an acceptable response to exactly this request, or
    ``(code, None)``. The request and its hash come from Ruby's own table, never from the response."""
    if not isinstance(doc, dict):
        return "response:shape", None
    if set(doc) != RESPONSE_KEYS:
        return "response:keys", None
    if doc["protocol"] != PROTOCOL:
        return "response:protocol", None
    if doc["request_id"] != request_id:
        return "response:request", None
    if doc["kind"] != KIND:
        return "response:kind", None
    if doc["params_sha256"] != params_sha256:
        return "response:hash", None
    status = doc["status"]
    if status not in STATUSES:
        return "response:status", None
    if status == "found":
        code = check_result(doc["result"], city=city)
        if code:
            return code, None
        domain = domain_of(doc["fetched_url"])
        if domain is None:
            return "response:url", None
        if doc["code"] is not None:
            return "response:code", None
        r = doc["result"]
        return None, {"status": status, "result": {k: r[k] for k in ("date", "venue", "city")}, "domain": domain}
    if doc["result"] is not None or doc["fetched_url"] is not None:
        return "response:shape", None
    if status == "not_found" and doc["code"] is not None:
        return "response:code", None
    if status == "failed" and doc["code"] not in FAIL_CODES:
        return "response:code", None
    return None, {"status": status, "result": None, "domain": None}


def _reject_constant(_name):
    raise ValueError("non-finite number")


def _unique_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")         # refused, never resolved to the first or the last value
    return dict(pairs)


def parse_response(raw: bytes, *, request_id: str, params_sha256: str, city: str):
    """Bytes of one response file -> :func:`check_response`; oversize, non-UTF-8, non-JSON, a non-finite number or a
    duplicate key in any object is refused (``response:json``)."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
        return "response:size", None
    try:
        doc = json.loads(bytes(raw).decode("utf-8"), parse_constant=_reject_constant, object_pairs_hook=_unique_keys)
    except (UnicodeDecodeError, ValueError):
        return "response:json", None
    return check_response(doc, request_id=request_id, params_sha256=params_sha256, city=city)


# ---------------------------------------------------------------- what the user reads (code-built, fixed label)

def render_offer(params: dict) -> str:
    """The shown-is-sent sentence: the parameters word for word, quoted, plus the fixed accept line."""
    return (f'Look up event dates on the web? Exactly these words go to a search service: "{params["name"]}" '
            f'"{params["city"]}". {ACCEPT_LINE}')


def render_result(params: dict, result: dict, domain: str) -> str:
    return (f'{LABEL}: "{params["name"]}" in {params["city"]}: {result["date"]}, {result["venue"]}. '
            f"Source: {domain}")


def render_not_found(params: dict) -> str:
    return f'{LABEL}: no event dates found for "{params["name"]}" in {params["city"]}.'


def render_notice(params: dict) -> str:
    return f'{LABEL}: the lookup for "{params["name"]}" in {params["city"]} did not complete.'


def _longest() -> tuple[dict, dict]:
    return ({"name": "N" * NAME_MAX, "city": "C" * CITY_MAX},
            {"date": "2026-12-31", "venue": "V" * VENUE_MAX, "city": "C" * CITY_MAX})


# N5: every code-built message fits the 320-character limit at the longest allowed fields
assert len(render_offer(_longest()[0])) + MODEL_TEXT_RESERVE <= MESSAGE_LIMIT
assert len(render_result(*_longest(), "d" * DOMAIN_MAX)) <= MESSAGE_LIMIT
assert max(len(render_notice(_longest()[0])), len(render_not_found(_longest()[0]))) <= MESSAGE_LIMIT
