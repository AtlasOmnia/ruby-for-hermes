"""Pure shadow policy: revalidation order, day-only safety and intervention scoring (FR2, FR4)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import importlib.util
import sys

import pytest

from ruby import shadow_policy as sp
from ruby.responsibilities import Key, Signal

UTC = timezone.utc
EST = timezone(timedelta(hours=-5))
SECRET = b"\x07" * 32
SCOPE = hashlib.sha256(b"scope").hexdigest()
KEY = Key(SCOPE, hashlib.sha256(b"item").hexdigest(), True)
H = 3600
# Frozen fixture policy (proof/fixtures/cases.json): floor 90, USD 5.00, leads 72/120/168h, 15 min.
POLICY = sp.Policy(90, 500, 72 * H, 24 * H, (("hotel", 72 * H), ("return", 120 * H), ("renewal", 168 * H)), 900)


@dataclass(frozen=True)
class Terms:  # stand-in with mail_watch.Terms' contract fields (peer module may be absent)
    kind: str
    deadline: int
    exact: bool
    value_minor: int | None


def check(t) -> str:
    msg = f"{SCOPE}|terms|{t.kind}|{t.deadline}|{int(t.exact)}|{t.value_minor}"
    return hmac.new(SECRET, msg.encode(), hashlib.sha256).hexdigest()


DEADLINE = int(datetime(2027, 1, 8, 23, 59, tzinfo=EST).timestamp())
EXACT = Terms("hotel", DEADLINE, True, None)
DAY = Terms("hotel", int(datetime(2027, 1, 8, tzinfo=EST).timestamp()), False, None)
FOUND = int(datetime(2026, 12, 16, 9, tzinfo=EST).timestamp())
NOW = datetime(2027, 1, 6, 9, tzinfo=EST)  # inside the 72h hotel lead


def signal(terms=EXACT, revision=1):
    return Signal(KEY, revision, check(terms), FOUND, FOUND, terms.deadline)


def proof(terms=EXACT, at=NOW, **kw):
    # Trusted record source stand-in: it explicitly vouches (Proof.authenticated defaults to False).
    base = dict(key=KEY, revision=1, evidence=kw.get("evidence") or check(terms), terms=terms, handled=False, permitted=True,
                corroborated=True, confidence=97, checked_at=at, valid_until=at + timedelta(hours=1), authenticated=True)
    base.update(kw)
    return sp.Proof(**base)


def run(s=None, p=..., now=NOW, policy=POLICY, **kw):
    return sp.assess(signal() if s is None else s, proof() if p is ... else p, policy, now, check=check, **kw)


def test_preview_scores_value_urgency_and_receipt_window():
    c = run()
    assert c.reason == "preview" and c.kind == "hotel" and c.urgency == "routine" and c.receipt is None
    assert c.notify_at == NOW.astimezone(UTC)
    assert c.decide_by == NOW.astimezone(UTC) + timedelta(hours=48)  # deadline is later than +48h
    assert c.why == ("exact_terms", "corroborated", "value_unknown", "within_lead")
    late = NOW + timedelta(days=2)
    c = run(p=proof(at=late), now=late)
    assert c.urgency == "urgent" and "urgent" in c.why
    assert c.decide_by == datetime.fromtimestamp(DEADLINE, UTC)  # min(deadline, surfaced + 48h)
    priced = Terms("renewal", DEADLINE, True, 4800)
    c = run(signal(priced), proof(priced))
    assert (c.reason, c.value_minor, "value_ok" in c.why) == ("preview", 4800, True)
    assert set(c.why) <= sp.WHY


def test_every_reason_in_stated_order():
    """Start with a proof that fails every gate, repair one gate at a time, and watch the reason advance."""
    steps = [
        ("unverified", dict(revision=2)),
        ("chronology", dict(checked_at=datetime.fromtimestamp(FOUND - 1, UTC))),  # older than the row
        ("stale", dict(checked_at=NOW - timedelta(minutes=15))),
        ("unknown", dict(handled=None)),
        ("handled", dict(handled=True)),
        ("permission", dict(permitted=False)),
        ("review_only", dict(corroborated=False)),
        ("confidence", dict(confidence=89)),
    ]
    s = signal()
    got = []
    for i in range(len(steps)):
        fields = {}
        for _, change in reversed(steps[i:]):  # every gate from i onward is broken; gate i fails first
            fields.update(change)
        got.append(run(s, proof(fields.pop("terms", EXACT), **fields)).reason)
    assert got == [r for r, _ in steps]
    assert run(s, proof()).reason == "preview"
    assert sp.REASONS.index("review_only") < sp.REASONS.index("early") < sp.REASONS.index("confidence")


def test_early_carries_lead_start_and_holds_only_inside_lead():
    before = datetime(2027, 1, 5, 9, tzinfo=EST)
    for p in (proof(at=before), proof(at=before, confidence=10)):  # value/confidence holds only in lead
        c = run(p=p, now=before)
        assert c.reason == "early" and c.notify_at == datetime.fromtimestamp(DEADLINE - 72 * H, UTC)
    ret = Terms("return", DEADLINE, True, None)
    c = run(signal(ret), proof(ret, at=before), now=before)
    assert c.reason == "preview"  # 120h return lead already open
    assert run(p=proof(confidence=89)).reason == "confidence"
    assert run(p=proof(confidence=101)).reason == "confidence"
    assert run(p=proof(confidence=True)).reason == "confidence"


def test_value_holds_only_a_known_amount_below_minimum():
    low = Terms("renewal", DEADLINE, True, 199)
    assert run(signal(low), proof(low)).reason == "value"
    edge = Terms("renewal", DEADLINE, True, 500)
    assert run(signal(edge), proof(edge)).reason == "preview"
    assert run().reason == "preview"  # unknown amount: record may omit price, never grants authority


def test_terms_hash_mismatch_is_unverified():
    assert run(p=proof(terms=Terms("hotel", DEADLINE, True, 999))).reason == "unverified"  # evidence unchanged
    assert sp.assess(signal(), proof(), POLICY, NOW, check=lambda t: "0" * 64).reason == "unverified"

    def boom(t):
        raise RuntimeError("secret unavailable")
    assert sp.assess(signal(), proof(), POLICY, NOW, check=boom).reason == "unverified"
    assert run(p=proof(key=Key(SCOPE, "f" * 64, True))).reason == "unverified"
    assert run(p=proof(revision=2)).reason == "unverified"
    assert run(p=None).reason == "unverified"
    assert run(p=proof(evidence="é" * 64)).reason == "unverified"


def test_deadline_mismatch_is_chronology_and_older_proof_too():
    moved = Terms("hotel", DEADLINE - 3600, True, None)
    s = Signal(KEY, 1, check(moved), FOUND, FOUND, DEADLINE)  # row deadline disagrees with bound terms
    assert run(s, proof(moved)).reason == "chronology"
    assert run(p=proof(at=datetime.fromtimestamp(FOUND - 60, UTC))).reason == "chronology"


def test_stale_on_age_validity_future_and_deadline_and_older_generation():
    assert run(p=proof(at=NOW - timedelta(minutes=30))).reason == "stale"
    assert run(p=proof(at=NOW + timedelta(seconds=1))).reason == "stale"
    assert run(p=proof(valid_until=NOW)).reason == "stale"
    assert run(p=proof(valid_until=NOW.replace(tzinfo=None))).reason == "stale"
    assert run(p=proof(), policy=replace(POLICY, fresh_s=60), now=NOW + timedelta(seconds=60)).reason == "stale"
    after = datetime.fromtimestamp(DEADLINE, UTC)
    assert run(p=proof(at=after), now=after).reason == "stale"
    gen2 = Terms("hotel", DEADLINE + 4 * 86400, True, None)
    c = run(signal(gen2, revision=2), proof(EXACT, revision=1))
    assert (c.reason, c.why) == ("stale", ("older_generation",))


def test_day_only_and_uncorroborated_never_preview():
    flags = [(e, c) for e in (False, True) for c in (False, True, None, 1) if not (e and c is True)]
    for exact, corroborated in flags:
        t = Terms("hotel", DEADLINE, exact, 10_000)
        for hours in range(-200, 1, 7):
            now = datetime.fromtimestamp(DEADLINE + hours * H - 1, UTC)
            for obs in (None, t):
                c = run(signal(t), proof(t, at=now, corroborated=corroborated), now=now, observed=obs)
                assert c.reason != "preview" and c.receipt is None and c.decide_by is None


def test_observed_day_only_is_review_or_disagreement():
    s = signal(DAY)
    for p in (None, proof(EXACT, corroborated=False)):
        c = run(s, p, observed=DAY)
        assert (c.reason, c.why) == ("review_only", ("day_only", "uncorroborated"))
    # agreeing record that intake has not upgraded: the policy never upgrades from a phrase
    assert run(s, proof(EXACT), observed=DAY).why == ("day_only",)
    assert run(s, proof(EXACT), observed=DAY).reason == "review_only"
    wrong_day = Terms("hotel", DEADLINE - 3 * 86400, True, None)
    assert run(s, proof(wrong_day), observed=DAY).reason == "disagreement"
    priced = Terms("hotel", DAY.deadline, False, 1000)
    other = Terms("hotel", DEADLINE, True, 2000)
    assert run(signal(priced), proof(other), observed=priced).reason == "disagreement"
    # a stale or older-generation record cannot create a disagreement either way: still silent
    assert run(s, proof(wrong_day, at=NOW - timedelta(hours=1)), observed=DAY).reason == "review_only"
    assert run(s, proof(EXACT, key=Key(SCOPE, "e" * 64, True)), observed=DAY).reason == "unverified"


def test_observed_terms_must_bind_to_the_row():
    assert run(signal(DAY), None, observed=EXACT).reason == "unverified"
    shifted = Terms("hotel", DEADLINE, False, None)
    s = Signal(KEY, 1, check(shifted), FOUND, FOUND, DAY.deadline)
    assert run(s, None, observed=shifted).reason == "chronology"
    assert run(observed=EXACT).reason == "preview"  # upgraded exact terms flow through normal gates
    assert run(observed=Terms("cruise", DEADLINE, True, None)).reason == "unverified"


def test_malformed_inputs_hold_closed():
    assert run(now=NOW.replace(tzinfo=None)).reason == "unverified"
    assert run(s=Signal(Key(SCOPE, KEY.item, False), 1, check(EXACT), FOUND, FOUND, DEADLINE)).reason == "unverified"
    assert run(s=Signal(KEY, True, check(EXACT), FOUND, FOUND, DEADLINE)).reason == "unverified"
    assert run(s=Signal(KEY, 1, "x", FOUND, FOUND, DEADLINE)).reason == "unverified"
    assert sp.assess(signal(), proof(), object(), NOW, check=check).reason == "unverified"

    @dataclass(frozen=True)
    class Lookalike:
        key: Key
    assert run(p=Lookalike(KEY)).reason == "unverified"
    for bad in (Terms("hotel", True, True, None), Terms("hotel", DEADLINE, 1, None),
                Terms("hotel", DEADLINE, True, -1), object()):
        assert run(p=proof(terms=bad, evidence=check(EXACT))).reason == "unverified"
    assert run(p=proof(handled="no")).reason == "unverified"
    assert run(p=proof(permitted=1)).reason == "permission"


@pytest.mark.parametrize("args", [
    (101, 0, 72 * H, H), (-1, 0, 72 * H, H), (True, 0, 72 * H, H), (90, -1, 72 * H, H),
    (90, 0, 59 * 60, 60), (90, 0, 15 * 86400, H), (90, 0, 72 * H, 0), (90, 0, 72 * H, 73 * H),
    (90, 0, 72 * H, H, (("hotel", 59 * 60),), 900), (90, 0, 72 * H, 2 * H, (("hotel", H),), 900),
    (90, 0, 72 * H, H, (("cruise", 72 * H),), 900), (90, 0, 72 * H, H, (("hotel", 72 * H),) * 2, 900),
    (90, 0, 72 * H, H, [("hotel", 72 * H)], 900), (90, 0, 72 * H, H, (), 901), (90, 0, 72 * H, H, (), 0),
    (90, 0.5, 72 * H, H),
])
def test_invalid_policy_refused(args):
    with pytest.raises(ValueError):
        sp.Policy(*args)


def test_policy_leads_per_kind():
    assert [POLICY.lead_for(k) for k in sp.KINDS] == [72 * H, 120 * H, 168 * H]
    assert sp.Policy(90, 0, 48 * H, H).lead_for("renewal") == 48 * H


def test_choice_and_proof_repr_hide_terms_and_receipt():
    assert "deadline" not in repr(proof()) and "receipt" not in repr(sp.Choice("preview", receipt="r" * 48))


def test_assess_is_pure(monkeypatch):
    events = []

    def hook(name, args):
        if name.split(".")[0] in ("open", "socket", "subprocess", "os", "sqlite3", "shutil"):
            events.append(name)
    calls = [(signal(), proof()), (signal(DAY), proof(EXACT)), (signal(), None)]
    active = [False]
    sys.addaudithook(lambda n, a: active[0] and hook(n, a))
    active[0] = True
    try:
        out = [sp.assess(s, p, POLICY, NOW, check=check) for s, p in calls]
        again = [sp.assess(s, p, POLICY, NOW, check=check) for s, p in calls]
    finally:
        active[0] = False
    assert events == [] and out == again


@pytest.mark.skipif(importlib.util.find_spec("ruby.mail_watch") is None, reason="pending peer: ruby.mail_watch")
def test_real_mail_watch_terms_and_evidence():
    from ruby import mail_watch
    t = mail_watch.Terms("hotel", DEADLINE, True, None)
    bound = lambda x: mail_watch.evidence_of(SECRET, SCOPE, x)  # noqa: E731
    s = Signal(KEY, 1, bound(t), FOUND, FOUND, DEADLINE)
    p = proof(t, evidence=bound(t))
    assert sp.assess(s, p, POLICY, NOW, check=bound).reason == "preview"
    day = mail_watch.Terms("hotel", DAY.deadline, False, None)
    sd = Signal(KEY, 1, bound(day), FOUND, FOUND, DAY.deadline)
    assert sp.assess(sd, p, POLICY, NOW, check=bound, observed=day).reason == "review_only"
