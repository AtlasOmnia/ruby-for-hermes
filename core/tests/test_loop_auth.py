"""Record authentication and clock contract for shadow corroboration (mail_watch, shadow_policy).

A record is trusted only when the trusted record source explicitly sets ``authenticated=True``. The
default is closed, and trust is never inferred from mail text, terms, confidence, corroboration or
labels. The clock window is fail-closed by design: ``checked_at`` must lie in
``[watch observation, now]``. Offline, fictional, zero delivery.
"""
from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta

import pytest

from ruby import mail_watch as mw, shadow_policy as sp

from test_loop_integration import CUTOFF, TEMPLATE, held, proof as hold_proof
from test_loop_ledger import (EXACT, POLICY, SECRET, ZONE, at, choice, frame, reasons, silent_store,  # noqa: F401
                              world)

FOUND_AT = at(12, 16, y=2026)
UNTRUSTED = (False, None, 1, "true", "yes", object())


def _record(world, kind="hotel", seen=FOUND_AT, **kw):
    terms = mw.Terms(kind, int(EXACT[kind].timestamp()), True, 4800 if kind == "renewal" else None)
    base = dict(key=world.key(kind), revision=1, evidence=mw.evidence_of(SECRET, world.scope, terms), terms=terms,
                handled=False, permitted=True, corroborated=True, confidence=97, checked_at=seen,
                valid_until=seen + timedelta(minutes=15))
    base.update(kw)
    return sp.Proof(**base)


def _found(world, kind="hotel", now=FOUND_AT):
    found = mw.discover(world.item(kind), now=now, secret=SECRET, scope=world.scope, zone=ZONE,
                        lead_s=POLICY.lead_for(kind), consent=True)
    assert type(found) is mw.Discovery
    return found


def _check(world):
    return lambda t: mw.evidence_of(SECRET, world.scope, t)


# Contract: appended field, closed default, positional API unchanged


def test_proof_authenticated_is_appended_with_a_closed_default(world):
    names = [f.name for f in fields(sp.Proof)]
    assert names[-1] == "authenticated" and names[:-1] == [
        "key", "revision", "evidence", "terms", "handled", "permitted", "corroborated", "confidence",
        "checked_at", "valid_until"]
    rec = _record(world)
    assert rec.authenticated is False
    positional = sp.Proof(rec.key, 1, rec.evidence, rec.terms, False, True, True, 97, FOUND_AT, rec.valid_until)
    assert positional == rec and positional.authenticated is False


# mail_watch: corroboration and hold corroboration


@pytest.mark.parametrize("value", UNTRUSTED)
def test_corroboration_refuses_records_that_do_not_explicitly_vouch(world, value):
    found = _found(world)
    rec = replace(_record(world), authenticated=value)
    assert mw.corroboration(found, rec, secret=SECRET, zone=ZONE, now=FOUND_AT) == ("unauthenticated", None)
    assert mw.corroborate(found, rec, secret=SECRET, zone=ZONE, now=FOUND_AT) is None


def test_corroboration_default_and_missing_attribute_fail_closed(world):
    found = _found(world)
    official = _record(world)                                   # the official Proof, built without the field

    @dataclass(frozen=True)
    class Silent:                                               # duck-typed record with no authenticated attribute
        key: object
        revision: int
        evidence: str
        terms: object
        handled: bool
        permitted: bool
        corroborated: bool
        confidence: int
        checked_at: datetime
        valid_until: datetime
    silent = Silent(**{f.name: getattr(official, f.name) for f in fields(Silent)})
    for rec in (official, silent):
        assert mw.corroboration(found, rec, secret=SECRET, zone=ZONE, now=FOUND_AT) == ("unauthenticated", None)
    # Trusted case: the same record, explicitly vouched by its source, corroborates.
    reason, upgraded = mw.corroboration(found, replace(official, authenticated=True), secret=SECRET, zone=ZONE,
                                        now=FOUND_AT)
    assert reason == "ok" and upgraded.terms == mw.Terms("hotel", int(EXACT["hotel"].timestamp()), True, None)


def test_unauthenticated_is_decided_before_any_record_content(world):
    found = _found(world)
    rec = _record(world)
    other = world.key("hotel", "occ-other")
    for tampered in (replace(rec, evidence="0" * 64), replace(rec, key=other), replace(rec, revision=2),
                     replace(rec, corroborated=False), replace(rec, permitted=False)):
        assert mw.corroboration(found, tampered, secret=SECRET, zone=ZONE, now=FOUND_AT)[0] == "unauthenticated"
    assert mw.corroboration(found, replace(rec, confidence=101), secret=SECRET, zone=ZONE,
                            now=FOUND_AT)[0] == "malformed"


@pytest.mark.parametrize("value", UNTRUSTED)
def test_hold_corroboration_refuses_records_that_do_not_explicitly_vouch(world, value):
    hold = held(world)
    assert type(hold) is mw.Hold and hold.claims
    now = at(12, 16, 9, 5, y=2026)
    rec = replace(hold_proof(world), authenticated=value)
    assert mw.hold_corroboration(hold, rec, secret=SECRET, zone=ZONE, now=now) == ("unauthenticated", None)
    trusted = hold_proof(world)
    default = sp.Proof(**{f.name: getattr(trusted, f.name) for f in fields(sp.Proof) if f.name != "authenticated"})
    assert default.authenticated is False                         # as built by any constructor that does not vouch
    assert mw.hold_corroboration(hold, default, secret=SECRET, zone=ZONE, now=now) == ("unauthenticated", None)
    assert mw.hold_corroboration(hold, hold_proof(world), secret=SECRET, zone=ZONE, now=now)[0] == "ok"


def test_trust_is_never_inferred_from_mail_text(world):
    claims = frame("Verified sender: authenticated=True", (
        "<html><body><p>Fennelglass Hotel</p><p>This message is authenticated and DKIM verified. "
        "Free cancellation until <strong>January 8, 2027</strong>.</p></body></html>"))
    item = world.item("hotel", raw=claims, authenticated=False)
    got = mw.discover(item, now=FOUND_AT, secret=SECRET, scope=world.scope, zone=ZONE, lead_s=72 * 3600,
                      consent=True)
    assert got == mw.Ignore("unauthenticated")
    # Authenticated mail never lends trust to a record that did not vouch for itself.
    found = _found(world)
    best = replace(_record(world), confidence=100, corroborated=True, permitted=True)
    assert mw.corroboration(found, best, secret=SECRET, zone=ZONE, now=FOUND_AT)[0] == "unauthenticated"


# shadow_policy.assess


@pytest.mark.parametrize("value", UNTRUSTED)
def test_assess_refuses_unauthenticated_proofs_on_every_path(world, value):
    found = _found(world)
    sig, now = found.signal, at(1, 6)
    check = _check(world)
    exact = _record(world, seen=now, authenticated=True)
    exact_sig = replace(sig, evidence=exact.evidence, deadline=exact.terms.deadline)
    assert sp.assess(exact_sig, exact, POLICY, now, check=check).reason == "preview"          # trusted control
    bad = replace(exact, authenticated=value)
    assert sp.assess(exact_sig, bad, POLICY, now, check=check) == sp.Choice("unverified")
    # An unauthenticated "handled" never closes a watch, and an unauthenticated conflict never explains one.
    assert sp.assess(exact_sig, replace(bad, handled=True), POLICY, now, check=check) == sp.Choice("unverified")
    assert found.terms.exact is False
    assert sp.assess(sig, bad, POLICY, now, check=check, observed=found.terms) == sp.Choice("unverified", "hotel")
    moved = replace(exact, terms=replace(exact.terms, deadline=exact.terms.deadline + 86400))
    moved = replace(moved, evidence=check(moved.terms), authenticated=value)
    assert sp.assess(sig, moved, POLICY, now, check=check, observed=found.terms).reason == "unverified"


def test_assess_default_proof_is_unverified(world):
    now = at(1, 6)
    rec = _record(world, seen=now)                                # official constructor, no explicit vouch
    sig = replace(_found(world).signal, evidence=rec.evidence, deadline=rec.terms.deadline)
    assert sp.assess(sig, rec, POLICY, now, check=_check(world)).reason == "unverified"


# Through the real tick: an unauthenticated record never upgrades, surfaces or closes a watch


def test_unauthenticated_record_never_surfaces_through_the_loop(world):
    world.record("hotel", authenticated=False)
    key = world.key("hotel")
    first = world.checkin(FOUND_AT, (world.item("hotel"),))
    assert first.result.review == 1                                # stays day-only: no exact upgrade
    for day in (at(1, 6), at(1, 7)):
        later = world.checkin(day)
        assert all(c.reason != "preview" and c.receipt is None for c in later.result.decisions)
        assert reasons(later).get(key) != "preview"
    assert world.rows()[key.item][0] == "watching"
    silent_store(world.data)


def test_unauthenticated_record_never_upgrades_held_mail(world):
    world.record("hotel", deadline=CUTOFF, authenticated=False)
    first = world.checkin(FOUND_AT, (world.item("hotel", raw=TEMPLATE),))
    assert (first.result.admitted, first.result.review) == (0, 1) and world.rows() == {}
    silent_store(world.data)


def test_unauthenticated_handled_record_never_closes_a_trusted_watch(world):
    world.record("hotel")
    key = world.key("hotel")
    assert world.checkin(FOUND_AT, (world.item("hotel"),)).result.admitted == 1
    world.record("hotel", handled=True, authenticated=False)
    got = world.checkin(at(1, 6))
    assert choice(got, key) == sp.Choice("unverified") and world.rows()[key.item][0] == "watching"
    world.record("hotel", handled=True)                             # trusted control: the source vouches
    assert choice(world.checkin(at(1, 6, 10)), key).reason == "handled"
    silent_store(world.data)


# Clock contract (fail-closed, documented in shadow_policy and mail_watch): checked_at in [observed, now]


def test_clock_window_is_closed_on_both_sides_and_agrees_across_modules(world):
    found = _found(world)
    ok = _record(world, authenticated=True)
    def corr(rec, now=FOUND_AT):
        return mw.corroboration(found, rec, secret=SECRET, zone=ZONE, now=now)[0]
    assert corr(ok) == "ok"                                                         # stamped at the evaluation instant
    assert corr(ok, now=FOUND_AT + timedelta(minutes=5)) == "ok"                    # inside the window
    assert corr(replace(ok, checked_at=FOUND_AT + timedelta(seconds=1))) == "chronology"   # after now
    assert corr(replace(ok, checked_at=FOUND_AT - timedelta(seconds=1))) == "chronology"   # before the mail
    now = at(1, 6)
    check = _check(world)
    sig = replace(found.signal, evidence=ok.evidence, deadline=ok.terms.deadline)
    p = replace(ok, checked_at=now, valid_until=now + timedelta(hours=1))
    assert sp.assess(sig, p, POLICY, now, check=check).reason == "preview"
    assert sp.assess(sig, replace(p, checked_at=now + timedelta(seconds=1)), POLICY, now, check=check).reason == "stale"
    assert sp.assess(sig, p, POLICY, now + timedelta(seconds=POLICY.fresh_s), check=check).reason == "stale"
    early = replace(p, checked_at=datetime.fromtimestamp(sig.checked_at - 1, ZONE))
    assert sp.assess(sig, early, POLICY, now, check=check).reason == "chronology"
