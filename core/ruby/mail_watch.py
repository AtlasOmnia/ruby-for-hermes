"""Shadow discovery of hotel, return and renewal terms from one trusted mail item.

The trusted source supplies identity (occurrence, revision), provenance (lane,
protection, sender authentication) and the clock; message content never does.
Only normalized terms leave this module: no raw bytes, subject, body or date
string is returned, stored or logged. A Discovery is a request to watch and
recheck, never authority to notify, send or act. Day-only terms stay review-only
until an independent, exact record corroborates them on the same local day.
"""
from dataclasses import dataclass, field
from datetime import datetime, time, tzinfo
import hmac
import re

from . import responsibilities as ledger
from .hotel_watch import MAX_AGE
from .mail_intake import inspect_mail

KINDS = ("hotel", "return", "renewal")
_LIMIT = 5_000_000
_IGNORED = {"none", "no_marker", "blocked", "limit", "unsupported"}


@dataclass(frozen=True)
class MailItem:
    lane: str
    protected: bool
    occurrence: str = field(repr=False)
    revision: int
    received_at: int
    raw: bytes = field(repr=False)
    authenticated: bool = False


@dataclass(frozen=True)
class Terms:
    kind: str
    deadline: int
    exact: bool
    value_minor: int | None


@dataclass(frozen=True)
class Discovery:
    signal: ledger.Signal
    terms: Terms


@dataclass(frozen=True)
class Hold:
    occurrence_items: tuple[str, ...]     # item_of(kind) for every kind, in KINDS order
    revision: int
    state: str
    checked_at: int = 0                   # observation time (epoch) of the held mail
    claims: tuple = field(default=(), repr=False)   # ((kind, local date), ...) stated by the mail; see _claims


@dataclass(frozen=True)
class Ignore:
    state: str


def _hex(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("opaque reference required")
    return value


def _secret(secret):
    if type(secret) is not bytes or len(secret) != 32:
        raise ValueError("invalid secret")
    return secret


def _ref(secret, text):
    return hmac.digest(_secret(secret), text.encode(), "sha256").hex()


def _aware(now):
    if not isinstance(now, datetime) or now.utcoffset() is None or now.timestamp() < 0:
        raise ValueError("aware time required")
    return now


def _zone(zone):
    if not isinstance(zone, tzinfo):
        raise ValueError("time zone required")
    return zone


def _occurrence(value):
    if type(value) is not str or not 1 <= len(value) <= 128 or not value.isprintable():
        raise ValueError("invalid occurrence")
    return value


def scope_of(secret: bytes, account: str, generation: int) -> str:
    if (type(account) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", account)
            or type(generation) is not int or not 0 < generation < 2**63):
        raise ValueError("invalid practice identity")
    return _ref(secret, f"mail-shadow:{account}:{generation}")


def item_of(secret: bytes, scope: str, kind: str, occurrence: str) -> str:
    if kind not in KINDS:
        raise ValueError("unsupported kind")
    return _ref(secret, f"{_hex(scope)}|occurrence|{kind}|{_occurrence(occurrence)}")


def _terms(terms):
    if (type(terms) is not Terms or terms.kind not in KINDS or type(terms.deadline) is not int
            or not 0 < terms.deadline < 2**63 or type(terms.exact) is not bool
            or not (terms.value_minor is None or (type(terms.value_minor) is int and 0 <= terms.value_minor < 2**63))):
        raise ValueError("invalid terms")
    return terms


def evidence_of(secret: bytes, scope: str, terms: Terms) -> str:
    t = _terms(terms)
    return _ref(secret, f"{_hex(scope)}|terms|{t.kind}|{t.deadline}|{int(t.exact)}|{t.value_minor}")


def _metadata_ok(item, stamp):
    return (type(item) is MailItem and type(item.lane) is str and type(item.protected) is bool
            and type(item.occurrence) is str and 1 <= len(item.occurrence) <= 128 and item.occurrence.isprintable()
            and type(item.revision) is int and 0 < item.revision < 2**63
            and type(item.received_at) is int and 0 <= item.received_at <= stamp
            and type(item.raw) is bytes and len(item.raw) <= _LIMIT and type(item.authenticated) is bool)


def discover(item: MailItem, *, now: datetime, secret: bytes, scope: str, zone: tzinfo, lead_s: int,
             consent: bool) -> Discovery | Hold | Ignore:
    """Classify one item. Caller errors raise; untrusted input never does."""
    _aware(now)
    _secret(secret)
    _hex(scope)
    _zone(zone)
    if type(lead_s) is not int or not 0 < lead_s < 2**31:
        raise ValueError("invalid lead")
    stamp = int(now.timestamp())
    if not _metadata_ok(item, stamp):
        return Ignore("bad_metadata")
    if item.lane != "personal" or item.protected is not False or consent is not True:
        return Ignore("blocked")
    if item.authenticated is not True:
        # Never parse content the trusted source does not vouch for.
        return Ignore("unauthenticated")
    found = inspect_mail(item.raw, now=now, lane=item.lane, protected=item.protected, consent=consent,
                         cap=2000, mode="evidence", whole_body=True)
    state = found.state
    if state == "candidate":
        if found.kind not in KINDS:
            return Ignore("unsupported")
        if found.instant is not None:
            deadline, exact = int(found.instant.timestamp()), True
        elif found.day is not None:
            # Conservative: a day-only term ends at the start of that local day.
            deadline, exact = int(datetime.combine(found.day, time(0), tzinfo=zone).timestamp()), False
        else:
            return Ignore("unsupported")
        if deadline <= stamp:
            return Ignore("elapsed_or_today")
        value = found.usd_minor if type(found.usd_minor) is int and found.usd_minor >= 0 else None
        terms = Terms(found.kind, deadline, exact, value)
        key = ledger.Key(scope, item_of(secret, scope, found.kind, item.occurrence), True)
        next_check = min(max(stamp, deadline - lead_s), deadline - 1)
        signal = ledger.Signal(key, item.revision, evidence_of(secret, scope, terms), stamp, next_check, deadline)
        return Discovery(signal, terms)
    if state == "incomplete":
        return Ignore("bad_metadata")
    if state in _IGNORED:
        return Ignore(state)
    # Every other state (review states and anything unknown) vetoes the
    # occurrence for all kinds, so the veto never depends on what was parsed.
    items = tuple(item_of(secret, scope, kind, item.occurrence) for kind in KINDS)
    state = state if type(state) is str and re.fullmatch(r"[a-z_]{1,40}", state) else "review"
    claims = _claims(item.raw) if state in REVIEWABLE else ()
    return Hold(items, item.revision, state, stamp, claims)


# Ambiguity states only. Quarantine, unverified tails, layout and alternative disagreement
# never become corroborable: their content may be hiding or contradicting the term.
REVIEWABLE = ("uncertain", "multiple_dates")
_KIND_CUE = {"hotel": re.compile(r"\bcancel", re.I),
             "return": re.compile(r"\b(?:return|refund)", re.I),
             "renewal": re.compile(r"\b(?:renew|next (?:charge|billing))", re.I)}
_CONFLICT = re.compile(r"\b(?:final sale|non[- ]?refundable|non[- ]?returnable|cancelled|canceled|refunded|"
                       r"expired|terminated|closed|received your return)\b", re.I)


def _versions(raw):
    """(subject, visible lines of every text alternative), or (None, None). Strict markup only."""
    from .collectors import mailbody
    from .mail_intake import _Blocks
    msg = mailbody._message(raw)
    if msg is None:
        return None, None
    if msg.get_content_type() == "multipart/alternative":
        parts = list(msg.iter_parts())
    elif msg.get_content_type() in ("text/html", "text/plain"):
        parts = [msg]
    else:
        return None, None
    versions = []
    for part in parts:
        if (part.is_multipart() or part.defects or part.get_filename()
                or part.get_content_type() not in ("text/html", "text/plain")):
            return None, None
        body = part.get_content(errors="strict")
        if part.get_content_type() == "text/html":
            lines = _Blocks().lines(body)
        else:
            if re.search(r"[<>]|^On .*wrote:", body, re.M | re.I):
                return None, None
            lines = [" ".join(x.split()) for x in body.splitlines() if x.strip()]
        versions.append(lines)
    return " ".join(str(msg.get("Subject", "")).split()), versions


def _claims(raw):
    """(kind, local date) pairs that one hedge-free line of every alternative states.

    A claim is a single named calendar date on a line that also names the kind's own term
    (cancel / return or refund / renew). It is never evidence by itself: it only bounds which
    independent exact record may later corroborate this held occurrence. Any closure,
    sensitive, control or markup signal anywhere in the mail fails closed to ().
    """
    from .document_intake import _DATE, _STOP, _WHEN, _parse
    from .mail_intake import _CLOSED, _CONTROL, _EXCLUDE, _INACTIVE
    try:
        subject, versions = _versions(raw)
        if not versions:
            return ()
        found = None
        for lines in versions:
            text = " ".join([subject, *lines])
            if any(p.search(text) for p in (_EXCLUDE, _CONTROL, _INACTIVE, _CLOSED, _CONFLICT)):
                return ()
            mine = set()
            for line in lines:
                dates = re.findall(r"\b" + _DATE + r"\b", line, re.I | re.ASCII)
                if len(dates) != 1 or _STOP.search(line) or re.search(r"https?://", line, re.I):
                    continue
                day, _ = _parse(_WHEN.fullmatch(dates[0]))
                mine.update((kind, day) for kind, cue in _KIND_CUE.items() if cue.search(line))
            found = mine if found is None else found & mine
        return tuple(sorted(found or ()))
    except Exception:  # malformed MIME, encoding, markup or date: no claim
        return ()


def _local_day(epoch, zone):
    return datetime.fromtimestamp(epoch, zone).date()


def _vouched(record) -> bool:
    """True only when the trusted record source explicitly set ``authenticated=True``.

    A missing attribute, ``False`` or any non-bool truthy value fails closed. Authentication is
    never inferred from terms, text, corroboration or confidence.
    """
    return getattr(record, "authenticated", False) is True


def corroboration(discovery: Discovery, record, *, secret: bytes, zone: tzinfo,
                  now: datetime) -> tuple[str, Discovery | None]:
    """Return (reason, upgraded Discovery or None). Reasons are fixed tokens, never content.

    ``record`` is a ``shadow_policy.Proof`` (duck typed) from an independent trusted
    source. It may confirm exact terms on the mail's local day and supply a missing
    price; it never supplies identity, authority or a different day.

    The record must be explicitly ``authenticated=True`` (``unauthenticated`` otherwise, checked
    before anything else in it is compared). Clock contract (fail-closed, shared with
    ``shadow_policy``): the record must be observed within ``[mail observation, now]``. If it is
    earlier or later the reason is ``chronology``. It is ``stale`` from
    ``min(checked_at + MAX_AGE, valid_until)`` on.
    """
    _secret(secret)
    _zone(zone)
    stamp = int(_aware(now).timestamp())
    if type(discovery) is not Discovery or type(discovery.signal) is not ledger.Signal:
        return "malformed", None
    sig, mine = discovery.signal, discovery.terms
    try:
        _terms(mine)
        scope = _hex(sig.key.scope)
        if evidence_of(secret, scope, mine) != sig.evidence:
            return "malformed", None
        theirs = _terms(getattr(record, "terms", None))
        key, revision, evidence = record.key, record.revision, record.evidence
        checked, until = _aware(record.checked_at), _aware(record.valid_until)
        flags = record.handled, record.permitted, record.corroborated
        confidence = record.confidence
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return "malformed", None
    if (type(key) is not ledger.Key or type(revision) is not int or type(evidence) is not str
            or flags[0] not in (None, True, False) or type(confidence) is not int or not 0 <= confidence <= 100):
        return "malformed", None
    if not _vouched(record):
        return "unauthenticated", None
    if key != sig.key:
        return "key", None
    if revision > sig.revision:
        return "superseded", None  # an explicit correction outranks older mail terms
    if revision != sig.revision:
        return "stale_revision", None
    if not hmac.compare_digest(evidence, evidence_of(secret, scope, theirs)):
        return "digest", None
    if theirs.kind != mine.kind:
        return "kind", None
    if theirs.exact is not True:
        return "inexact", None
    if (theirs.deadline != mine.deadline if mine.exact
            else _local_day(theirs.deadline, zone) != _local_day(mine.deadline, zone)):
        return "day", None
    if mine.value_minor is not None and theirs.value_minor != mine.value_minor:
        return "price", None
    if flags[1] is not True:
        return "permission", None
    if flags[2] is not True:
        return "uncorroborated", None
    if int(checked.timestamp()) < sig.checked_at or checked > now:
        return "chronology", None
    if not now < min(checked + MAX_AGE, until):
        return "stale", None
    if theirs.deadline <= stamp or theirs.deadline <= sig.checked_at:
        return "elapsed", None
    terms = Terms(mine.kind, theirs.deadline, True, theirs.value_minor)
    upgraded = ledger.Signal(sig.key, sig.revision, evidence_of(secret, scope, terms), sig.checked_at,
                             min(sig.next_check, terms.deadline - 1), terms.deadline)
    return "ok", Discovery(upgraded, terms)


def corroborate(discovery: Discovery, record, *, secret: bytes, zone: tzinfo, now: datetime) -> Discovery | None:
    return corroboration(discovery, record, secret=secret, zone=zone, now=now)[1]


def hold_corroboration(hold: Hold, record, *, secret: bytes, zone: tzinfo,
                       now: datetime) -> tuple[str, Discovery | None]:
    """Return (reason, exact Discovery or None) for a held, ambiguous occurrence.

    Ambiguous mail (``REVIEWABLE`` states) is never actionable from its own text. It may
    become an exact watch only when an independent, trusted, exact, permitted, fresh record
    binds the same occurrence (key) and revision, and the mail itself states a term of the
    record's kind on the record's local day (``Hold.claims``). Terms come from the record;
    the mail never supplies a deadline, identity or authority.

    Authentication and the clock contract are the same as for ``corroboration``. The record
    must be explicitly ``authenticated=True`` and observed within ``[hold.checked_at, now]``.
    """
    _secret(secret)
    _zone(zone)
    stamp = int(_aware(now).timestamp())
    if (type(hold) is not Hold or type(hold.occurrence_items) is not tuple or len(hold.occurrence_items) != len(KINDS)
            or type(hold.revision) is not int or type(hold.checked_at) is not int or type(hold.claims) is not tuple):
        return "malformed", None
    if hold.state not in REVIEWABLE or not hold.claims:
        return "review_only", None
    try:
        theirs = _terms(getattr(record, "terms", None))
        key, revision, evidence = record.key, record.revision, record.evidence
        scope = _hex(key.scope)
        checked, until = _aware(record.checked_at), _aware(record.valid_until)
        flags = record.handled, record.permitted, record.corroborated
        confidence = record.confidence
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return "malformed", None
    if (type(key) is not ledger.Key or key.shadow is not True or type(revision) is not int or type(evidence) is not str
            or flags[0] not in (None, True, False) or type(confidence) is not int or not 0 <= confidence <= 100):
        return "malformed", None
    if not _vouched(record):
        return "unauthenticated", None
    if key.item not in hold.occurrence_items:
        return "key", None
    if KINDS[hold.occurrence_items.index(key.item)] != theirs.kind:
        return "kind", None
    if revision > hold.revision:
        return "superseded", None
    if revision != hold.revision:
        return "stale_revision", None
    if not hmac.compare_digest(evidence, evidence_of(secret, scope, theirs)):
        return "digest", None
    if theirs.exact is not True:
        return "inexact", None
    if (theirs.kind, _local_day(theirs.deadline, zone)) not in hold.claims:
        return "day", None
    if flags[1] is not True:
        return "permission", None
    if flags[2] is not True:
        return "uncorroborated", None
    if int(checked.timestamp()) < hold.checked_at or checked > now:
        return "chronology", None
    if not now < min(checked + MAX_AGE, until):
        return "stale", None
    if theirs.deadline <= stamp or theirs.deadline <= hold.checked_at:
        return "elapsed", None
    terms = Terms(theirs.kind, theirs.deadline, True, theirs.value_minor)
    signal = ledger.Signal(key, hold.revision, evidence_of(secret, scope, terms), hold.checked_at,
                           max(hold.checked_at, terms.deadline - 1), terms.deadline)
    return "ok", Discovery(signal, terms)
