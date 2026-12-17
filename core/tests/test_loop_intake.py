"""FR1 intake: shadow mail discovery and exact-term corroboration (ruby.mail_watch). Offline, fictional."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

import pytest

from ruby import mail_watch as mw, responsibilities as ledger

ZONE = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 16, 9, 0, tzinfo=ZONE)
STAMP = int(NOW.timestamp())
SECRET = bytes(range(32))
SCOPE = mw.scope_of(SECRET, "acct-a", 1)
LEAD = 72 * 3600
CORE = Path(__file__).resolve().parents[1]


def frame(subject, html, plain=None, sender="Front Desk <desk@quillmoor.invalid>"):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "Sam Ortiz <sam@home.invalid>", subject
    msg["Date"] = "Tue, 15 Dec 2026 18:20:00 -0500"
    msg["Message-ID"] = "<intake-test@fixture.invalid>"
    if plain is None:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(plain)
        msg.add_alternative(html, subtype="html")
    raw = msg.as_bytes()
    return str(len(raw)).encode() + b"\n" + raw


HOTEL = frame(
    "Your garden room is booked",
    '<html><body><table role="presentation" width="100%"><tr><td bgcolor="#eef4fa"><b>Quillmoor Inn</b></td></tr>'
    "<tr><td>We confirmed your three-night stay. Free cancellation until <strong>January 9, 2027</strong>. "
    "After that, the first night is payable.</td></tr></table></body></html>",
    "Quillmoor Inn\nWe confirmed your three-night stay. Free cancellation until January 9, 2027. "
    "After that, the first night is payable.\n")
RETURN = frame("Your teapot order was delivered",
               "<html><body><p>Kettlewick Goods</p><p>Your teapot arrived. You can return it for a full refund "
               "by February 11, 2027.</p></body></html>", sender="Kettlewick <orders@kettlewick.invalid>")
RENEWAL = frame("Your sketchbook membership",
                "<html><body><p>Pinecrest Studio</p><p>Your annual membership will renew on February 21, 2027 "
                "for $48.</p></body></html>", sender="Pinecrest <billing@pinecrest.invalid>")
EXACT = frame("Your Larkspur reservation",
              "<html><body><p>Your hotel reservation is confirmed. Free cancellation until "
              "2027-01-15T18:00:00-05:00 for USD 212.40.</p></body></html>")
CORRECTION = frame("Correction to your return window",
                   "<html><body><p>Kettlewick Goods</p><p>Your teapot arrived. You can return it for a full refund "
                   "by February 9, 2027.</p></body></html>", sender="Kettlewick <orders@kettlewick.invalid>")
CANCELLED = frame("Your stay was cancelled", "<html><body><p>Quillmoor Inn</p><p>Your booking is cancelled.</p></body></html>")
FORWARDED = frame("Fwd: Your garden room is booked",
                  "<html><body><p>Quillmoor Inn</p><p>Your hotel reservation is confirmed. Free cancellation until "
                  "January 11, 2027.</p></body></html>")
NEWSLETTER = frame("Winter reading picks",
                   "<html><body><p>Our favorite books this season are here for you to browse at leisure.</p></body></html>")
ELAPSED = frame("Your Brightfold order", "<html><body><p>Order confirmed. Return by 2026-12-10.</p></body></html>")
SECRETS = ("Quillmoor", "Kettlewick", "Pinecrest", "Larkspur", "teapot", "garden room", "January", "February",
           "2027", "booked", "occ-")


def item(raw, occurrence="occ-hotel-1", revision=1, **kw):
    base = dict(lane="personal", protected=False, occurrence=occurrence, revision=revision,
                received_at=STAMP - 3600, raw=raw, authenticated=True)
    base.update(kw)
    return mw.MailItem(**base)


def discover(it, now=NOW, consent=True, scope=SCOPE):
    return mw.discover(it, now=now, secret=SECRET, scope=scope, zone=ZONE, lead_s=LEAD, consent=consent)


def midnight(y, m, d):
    return int(datetime(y, m, d, tzinfo=ZONE).timestamp())


@dataclass(frozen=True)
class Record:  # duck-typed stand-in for shadow_policy.Proof
    key: ledger.Key
    revision: int
    evidence: str
    terms: mw.Terms
    handled: bool | None
    permitted: bool
    corroborated: bool
    confidence: int
    checked_at: datetime
    valid_until: datetime
    authenticated: bool = False   # same closed default as shadow_policy.Proof


def record(found, deadline, value=None, kind=None, at=NOW, **kw):
    # Trusted record source stand-in: it explicitly vouches.
    terms = mw.Terms(kind or found.terms.kind, deadline, True, value)
    base = dict(key=found.signal.key, revision=found.signal.revision, evidence=mw.evidence_of(SECRET, SCOPE, terms),
                terms=terms, handled=False, permitted=True, corroborated=True, confidence=97,
                checked_at=at, valid_until=at + timedelta(minutes=15), authenticated=True)
    base.update(kw)
    return Record(**base)


def corroboration(found, rec, now=NOW):
    return mw.corroboration(found, rec, secret=SECRET, zone=ZONE, now=now)


# Discovery


@pytest.mark.parametrize("raw,kind,day,value", [
    (HOTEL, "hotel", (2027, 1, 9), None),
    (RETURN, "return", (2027, 2, 11), None),
    (RENEWAL, "renewal", (2027, 2, 21), None),
])
def test_realistic_mime_discovers_day_only_terms(raw, kind, day, value):
    found = discover(item(raw))
    assert type(found) is mw.Discovery
    deadline = midnight(*day)
    assert found.terms == mw.Terms(kind, deadline, False, value)
    sig = found.signal
    assert sig.key == ledger.Key(SCOPE, mw.item_of(SECRET, SCOPE, kind, "occ-hotel-1"), True)
    assert sig.revision == 1 and sig.checked_at == STAMP and sig.deadline == deadline
    assert sig.next_check == max(STAMP, deadline - LEAD) and sig.checked_at <= sig.next_check < sig.deadline
    assert sig.evidence == mw.evidence_of(SECRET, SCOPE, found.terms)


def test_exact_instant_and_known_amount_are_normalized():
    found = discover(item(EXACT))
    deadline = int(datetime(2027, 1, 15, 18, 0, tzinfo=ZONE).timestamp())
    assert found.terms == mw.Terms("hotel", deadline, True, 21240)


def test_lead_window_is_clamped_inside_the_deadline():
    late = datetime(2027, 1, 8, 9, 0, tzinfo=ZONE)
    found = discover(item(HOTEL, received_at=int(late.timestamp())), now=late)
    assert found.signal.next_check == int(late.timestamp())
    found = mw.discover(item(HOTEL), now=NOW, secret=SECRET, scope=SCOPE, zone=ZONE, lead_s=2**30, consent=True)
    assert found.signal.next_check == STAMP


def test_identity_comes_only_from_trusted_occurrence():
    a, b = discover(item(HOTEL, "occ-1")), discover(item(HOTEL, "occ-2"))
    assert a.terms == b.terms and a.signal.key != b.signal.key
    resent = discover(item(HOTEL, "occ-1", received_at=STAMP - 60))
    assert resent.signal == a.signal  # a resend is the same observation, not a second watch
    other = mw.discover(item(HOTEL, "occ-1"), now=NOW, secret=bytes(32), scope=SCOPE, zone=ZONE, lead_s=LEAD,
                        consent=True)
    assert other.signal.key.item != a.signal.key.item


def test_two_messages_in_one_occurrence_give_newer_revision():
    first = discover(item(RETURN, "occ-r", revision=1))
    second = discover(item(RETURN.replace(b"February 11", b"February 12"), "occ-r", revision=2))
    assert first.signal.key == second.signal.key
    assert second.signal.revision == 2 and second.signal.evidence != first.signal.evidence
    conn = sqlite3.connect(":memory:")
    assert ledger.observe(conn, first.signal, now=STAMP)
    assert ledger.observe(conn, second.signal, now=STAMP)
    assert not ledger.observe(conn, first.signal, now=STAMP)  # a stale replay cannot regress the watch


@pytest.mark.parametrize("raw", [CORRECTION, CANCELLED])
def test_correction_or_cancellation_holds_every_kind(raw):
    held = discover(item(raw, "occ-r", revision=3))
    assert type(held) is mw.Hold and held.revision == 3 and held.state == "uncertain"
    assert held.occurrence_items == tuple(mw.item_of(SECRET, SCOPE, k, "occ-r") for k in mw.KINDS)


@pytest.mark.parametrize("kw,consent", [
    (dict(lane="work"), True), (dict(protected=True), True), ({}, False), ({}, None),
])
def test_blocked_inputs_are_ignored(kw, consent):
    assert discover(item(HOTEL, **kw), consent=consent) == mw.Ignore("blocked")


def test_forwarded_newsletter_and_elapsed_mail():
    assert discover(item(FORWARDED)) == mw.Ignore("blocked")
    assert discover(item(NEWSLETTER)) == mw.Ignore("no_marker")
    held = discover(item(ELAPSED))
    assert type(held) is mw.Hold and held.state == "elapsed_or_today"
    today = datetime(2027, 1, 9, 0, 30, tzinfo=ZONE)  # both parts now read as elapsed: still a veto
    assert type(discover(item(HOTEL), now=today)) is mw.Hold
    # The caller clock is still on January 8 but the term's local day (in ZONE) has started.
    west = datetime(2027, 1, 8, 23, 30, tzinfo=timezone(timedelta(hours=-8)))
    assert discover(item(HOTEL), now=west) == mw.Ignore("elapsed_or_today")


def test_long_mail_never_uses_span_accounting():
    para = "<p>" + "The garden near the lake looks lovely this week and the birds sing at dawn. " * 3 + "</p>"
    long_mail = frame("Your teapot order was delivered",
                      "<html><body><p>Kettlewick Goods</p><p>Your teapot arrived. You can return it for a full refund "
                      "by February 11, 2027.</p>" + para * 12 + "</body></html>")
    kw = dict(now=NOW, lane="personal", protected=False, consent=True)
    assert mw.inspect_mail(long_mail, **kw).state == "candidate"  # span accounting would accept it
    assert discover(item(long_mail)) == mw.Ignore("limit")


def test_unauthenticated_mail_is_never_parsed(monkeypatch):
    calls = []
    monkeypatch.setattr(mw, "inspect_mail", lambda *a, **k: calls.append(1))
    assert discover(item(HOTEL, authenticated=False)) == mw.Ignore("unauthenticated")
    assert discover(mw.MailItem("personal", False, "occ", 1, STAMP, HOTEL)) == mw.Ignore("unauthenticated")
    assert discover(item(HOTEL, authenticated=1)) == mw.Ignore("bad_metadata")
    assert calls == []


@pytest.mark.parametrize("kw", [
    dict(revision=0), dict(revision=True), dict(revision=2**63), dict(occurrence=""), dict(occurrence="x" * 129),
    dict(occurrence="a\nb"), dict(received_at=STAMP + 1), dict(received_at=-1), dict(raw="text"),
    dict(raw=b"x" * 5_000_001), dict(lane=None), dict(protected=0),
])
def test_bad_metadata_is_ignored(kw):
    assert discover(replace(item(HOTEL), **kw)) == mw.Ignore("bad_metadata")


def test_unframed_mime_is_bad_metadata_and_not_an_item_is_refused():
    assert discover(item(b"999\n" + HOTEL.split(b"\n", 1)[1])) == mw.Ignore("bad_metadata")
    assert discover(object()) == mw.Ignore("bad_metadata")


@pytest.mark.parametrize("kw", [
    dict(now=datetime(2026, 12, 16, 9)), dict(secret=b"short"), dict(scope="ABC"), dict(zone="America/New_York"),
    dict(lead_s=0), dict(lead_s=True),
])
def test_caller_errors_raise(kw):
    args = dict(now=NOW, secret=SECRET, scope=SCOPE, zone=ZONE, lead_s=LEAD, consent=True)
    args.update(kw)
    with pytest.raises(ValueError):
        mw.discover(item(HOTEL), **args)


def test_scope_is_separated_by_account_and_generation():
    assert len({SCOPE, mw.scope_of(SECRET, "acct-a", 2), mw.scope_of(SECRET, "acct-b", 1)}) == 3
    for bad in [(b"x", "acct-a", 1), (SECRET, "acct a", 1), (SECRET, "acct-a", 0), (SECRET, "acct-a", True)]:
        with pytest.raises(ValueError):
            mw.scope_of(*bad)
    other = mw.scope_of(SECRET, "acct-a", 2)
    assert discover(item(HOTEL), scope=other).signal.key.item != discover(item(HOTEL)).signal.key.item


def test_evidence_binds_every_term():
    t = mw.Terms("hotel", midnight(2027, 1, 9), False, None)
    seen = {mw.evidence_of(SECRET, SCOPE, x) for x in (
        t, replace(t, kind="return"), replace(t, deadline=t.deadline + 1), replace(t, exact=True),
        replace(t, value_minor=0))}
    assert len(seen) == 5
    for bad in (replace(t, kind="commitment"), replace(t, deadline="1"), replace(t, exact=1),
                replace(t, value_minor=-1)):
        with pytest.raises(ValueError):
            mw.evidence_of(SECRET, SCOPE, bad)


def test_no_raw_text_in_any_repr():
    outputs = [item(HOTEL), discover(item(HOTEL)), discover(item(RENEWAL)), discover(item(CORRECTION)),
               discover(item(NEWSLETTER)), discover(item(EXACT))]
    text = " ".join(repr(o) for o in outputs)
    assert not [s for s in SECRETS if s in text], text
    assert "2027-01" not in text and "raw=" not in text and "occurrence=" not in text


# Corroboration


def test_independent_exact_record_upgrades_day_only_terms():
    found = discover(item(HOTEL))
    exact = int(datetime(2027, 1, 9, 23, 59, tzinfo=ZONE).timestamp())
    rec = record(found, exact)
    reason, up = corroboration(found, rec)
    assert reason == "ok" and mw.corroborate(found, rec, secret=SECRET, zone=ZONE, now=NOW) == up
    assert up.terms == mw.Terms("hotel", exact, True, None)
    sig = up.signal
    assert (sig.key, sig.revision, sig.checked_at) == (found.signal.key, 1, STAMP)  # observation time is kept
    assert sig.deadline == exact and sig.evidence == rec.evidence == mw.evidence_of(SECRET, SCOPE, up.terms)
    assert sig.checked_at <= sig.next_check < sig.deadline
    conn = sqlite3.connect(":memory:")
    assert ledger.observe(conn, sig, now=STAMP)


def test_record_may_supply_a_missing_price_but_must_match_a_known_one():
    found = discover(item(RENEWAL, "occ-renew"))
    assert found.terms.value_minor is None
    reason, up = corroboration(found, record(found, midnight(2027, 2, 21), value=4800))
    assert reason == "ok" and up.terms.value_minor == 4800 and up.terms.exact is True
    exact = discover(item(EXACT, "occ-exact"))
    assert corroboration(exact, record(exact, exact.terms.deadline, value=21240))[0] == "ok"
    assert corroboration(exact, record(exact, exact.terms.deadline, value=21000))[0] == "price"
    assert corroboration(exact, record(exact, exact.terms.deadline, value=None))[0] == "price"


def test_exact_mail_terms_need_the_same_instant():
    exact = discover(item(EXACT, "occ-exact"))
    assert corroboration(exact, record(exact, exact.terms.deadline + 60, value=21240))[0] == "day"


def _refusals(found):
    exact = int(datetime(2027, 1, 9, 23, 59, tzinfo=ZONE).timestamp())
    good = record(found, exact)
    other = discover(item(HOTEL, "occ-other"))
    later = NOW + timedelta(minutes=16)
    return {
        "key": replace(good, key=other.signal.key),
        "superseded": replace(good, revision=2),
        "digest": replace(good, evidence="0" * 64),
        "kind": record(found, exact, kind="return"),
        "inexact": replace(good, terms=replace(good.terms, exact=False),
                           evidence=mw.evidence_of(SECRET, SCOPE, replace(good.terms, exact=False))),
        "day": record(found, exact + 86400),
        "permission": replace(good, permitted=None),
        "uncorroborated": replace(good, corroborated=False),
        "chronology": record(found, exact, at=NOW - timedelta(seconds=1)),
        "stale": replace(good, valid_until=NOW),
        "future": record(found, exact, at=later),
        "malformed": replace(good, confidence=101),
    }


@pytest.mark.parametrize("name,reason", [
    ("key", "key"), ("superseded", "superseded"), ("digest", "digest"), ("kind", "kind"), ("inexact", "inexact"),
    ("day", "day"), ("permission", "permission"), ("uncorroborated", "uncorroborated"),
    ("chronology", "chronology"), ("stale", "stale"), ("future", "chronology"), ("malformed", "malformed"),
])
def test_corroboration_refusals(name, reason):
    found = discover(item(HOTEL))
    assert corroboration(found, _refusals(found)[name]) == (reason, None)


def test_stale_revision_and_old_record_are_refused():
    newer = discover(item(HOTEL, revision=3))
    exact = int(datetime(2027, 1, 9, 23, 59, tzinfo=ZONE).timestamp())
    assert corroboration(newer, record(newer, exact, revision=2)) == ("stale_revision", None)
    found = discover(item(HOTEL))
    old = NOW - timedelta(minutes=16)
    # A record checked before the mail was observed is out of order; once later it can still time out.
    assert corroboration(found, record(found, exact, at=old))[0] == "chronology"
    assert corroboration(found, record(found, exact), now=NOW + timedelta(minutes=15))[0] == "stale"


def test_record_must_explicitly_vouch():
    found = discover(item(HOTEL))
    rec = record(found, int(datetime(2027, 1, 9, 23, 59, tzinfo=ZONE).timestamp()))
    assert corroboration(found, replace(rec, authenticated=False)) == ("unauthenticated", None)
    assert corroboration(found, rec)[0] == "ok"


def test_holds_tampered_or_elapsed_inputs_are_never_upgraded():
    found = discover(item(HOTEL))
    exact = int(datetime(2027, 1, 9, 23, 59, tzinfo=ZONE).timestamp())
    rec = record(found, exact)
    held = discover(item(CORRECTION))
    assert corroboration(held, rec) == ("malformed", None)
    tampered = mw.Discovery(found.signal, replace(found.terms, exact=True))
    assert corroboration(tampered, rec) == ("malformed", None)
    assert corroboration(found, object()) == ("malformed", None)
    late = datetime(2027, 1, 10, 0, 1, tzinfo=ZONE)
    assert corroboration(found, record(found, exact, at=late), now=late) == ("elapsed", None)
    for handled in (None, True):  # unknown or handled status is the policy's decision, not intake's
        assert corroboration(found, replace(rec, handled=handled))[0] == "ok"
    with pytest.raises(ValueError):
        corroboration(found, rec, now=datetime(2026, 12, 16, 9))


def test_new_module_is_not_reachable_from_tick_or_pins():
    assert "mail_watch" not in (CORE / "ruby" / "tick.py").read_text(encoding="utf-8")
    source = (CORE / "ruby" / "mail_watch.py").read_text(encoding="utf-8")
    assert "write_grant(" not in source and "steering" not in source and "planning_learn" not in source
