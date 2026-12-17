from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

from conftest import et
from ruby import interruptions as i, paths, store, tick
from test_b7_detect import NOW, ITEM, feed, setup

DUE = et(2026, 11, 23, 9, 30)


def evidence(source, item=ITEM, now=DUE, **changes):
    booking = source.extract(item, now)
    s = booking.signal
    rate = replace(booking.rate, total_minor=71400, source="q" * 32)
    return replace(i.Evidence(s.key, s.revision, s.evidence, False, 95, rate, now,
                              now + timedelta(minutes=10)), **changes)


def start(data, items=(ITEM,)):
    setup(data)
    source = feed(items)
    tick.run(now=NOW, practice_feed=source)
    return source


def fire(source, proof, now=DUE, policy=None, clock=None):
    source.review = i.Review(policy or i.Policy(90, 18600),
                             lambda keys: {key: proof(key) for key in keys}, clock or (lambda: now))
    tick.run(now=now, practice_feed=source)
    return source.result


def test_restart_same_and_new_revision_no_repeat(data_dir):
    s = start(data_dir)
    result = fire(s, lambda key: evidence(s))
    choice, = result.decisions
    assert choice.reason == "preview" and choice.savings_minor == 18600
    assert choice.decide_by == DUE + timedelta(minutes=10)
    for hour, minute, rev in [(10, 0, 1), (10, 30, 2), (11, 0, 2)]:
        now = et(2026, 11, 23, hour, minute)
        item = replace(ITEM, revision=rev)
        again = feed((item,))
        out = fire(again, lambda key: evidence(again, item, now), now)
        assert [d.reason for d in out.decisions] == ([] if minute else ["duplicate"])
    with closing(store.open_store(data_dir)) as db:
        for table in ("offers", "send_ledger", "deliveries"):
            assert not db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert db.execute("SELECT count(*) FROM practice_previews").fetchone()[0] == 1


@pytest.mark.parametrize("changes,reason", [({"handled": True}, "handled"), ({"handled": None}, "unknown"),
    ({"confidence": 89}, "confidence"), ({"confidence": True}, "confidence"), ({"confidence": 101}, "confidence"),
    ({"revision": 2}, "unverified"), ({"revision": True}, "unverified"), ({"evidence": "x"}, "unverified"),
    ({"checked_at": DUE - timedelta(minutes=15)}, "stale"), ({"valid_until": DUE}, "stale"),
    ({"quote": None}, "unverified")])
def test_silent(data_dir, changes, reason):
    s = start(data_dir)
    decision, = fire(s, lambda key: evidence(s, **changes)).decisions
    assert decision.reason == reason and decision.savings_minor is None
    if reason == "handled":
        again = fire(feed(), lambda key: evidence(s), DUE + timedelta(minutes=30))
        assert again.due == 0


def test_threshold(data_dir):
    s = start(data_dir)
    assert fire(s, lambda key: evidence(s), policy=i.Policy(90, 18601)).decisions[0].reason == "value"


def test_incomplete_snapshot_cannot_release(data_dir):
    start(data_dir)
    calls = []
    out = fire(feed(()), lambda key: calls.append(key))
    assert not calls and out.decisions[0].reason == "unverified"


def test_recheck_handled(data_dir):
    s = start(data_dir)
    reads = iter([False, True])
    out = fire(s, lambda key: evidence(s, handled=next(reads)))
    assert out.decisions[0].reason == "handled"
    assert fire(feed(), lambda key: None, DUE + timedelta(minutes=30)).due == 0


def test_expiry_during_review(data_dir):
    s = start(data_dir)
    out = fire(s, lambda key: evidence(s), clock=lambda: DUE + timedelta(minutes=10))
    assert out.decisions[0].reason == "stale"


def test_hold_at_release_rolls_back(data_dir):
    s = start(data_dir)
    calls = []
    def proof(key):
        calls.append(key)
        if len(calls) == 2:
            paths.hold_path(data_dir).touch()
        return evidence(s)
    assert fire(s, proof) is None and len(calls) == 2
    paths.hold_path(data_dir).unlink()
    later = DUE + timedelta(minutes=30)
    assert fire(feed(), lambda key: evidence(s, now=later), later).decisions[0].reason == "preview"


def test_budget(data_dir):
    s = start(data_dir)
    with closing(store.open_store(data_dir)) as db:
        from ruby import caps
        for n in range(caps.global_used(db, DUE)["hour_cap"]):
            assert caps.global_claim(db, DUE, surface="tick", kind="offer", ref=n) is None
    assert fire(s, lambda key: evidence(s)).decisions[0].reason == "global_hour_cap"


def test_only_one_at_a_time(data_dir):
    other = replace(ITEM, body=ITEM.body.replace("ABC999", "ABC998"))
    s = start(data_dir, (other, ITEM))
    proofs = {e.key: e for e in (evidence(s), evidence(s, other))}
    assert sorted(d.reason for d in fire(s, proofs.get).decisions) == ["gap", "preview"]


def test_entire_batch_revalidated_after_slow_lookup(data_dir):
    other = replace(ITEM, body=ITEM.body.replace("ABC999", "ABC998"))
    s = start(data_dir, (other, ITEM))
    proofs = {e.key: e for e in (evidence(s), evidence(s, other))}
    seen = set()
    def lookup(key):
        seen.add(key)
        return proofs[key]
    out = fire(s, lookup, clock=lambda: DUE + timedelta(minutes=10 if len(seen) == 2 else 0))
    assert [d.reason for d in out.decisions] == ["stale", "stale"]


def test_threshold_replaced_during_read(data_dir):
    s = start(data_dir)
    def read():
        s.review = replace(s.review, policy=i.Policy(1, 0))
        return (ITEM,)
    s.read = read
    assert fire(s, lambda key: evidence(s), policy=i.Policy(100, 20000)) is None


def test_changed_quote(data_dir):
    s = start(data_dir)
    proof = evidence(s)
    proofs = iter([proof, replace(proof, quote=replace(proof.quote, total_minor=70000))])
    assert fire(s, lambda key: next(proofs)).decisions[0].reason == "changed"


def test_mismatched_account_cannot_close(data_dir):
    s = start(data_dir)
    proof = evidence(s, handled=True)
    wrong = replace(proof, key=replace(proof.key, scope="f"*64))
    assert fire(s, lambda key: wrong).decisions[0].reason == "unverified"
    assert fire(feed(), lambda key: None, DUE + timedelta(minutes=30)).due == 1


@pytest.mark.parametrize("values", [(False, 100), (101, 100), (80, -1), (80, True)])
def test_policy_refuses_bad_thresholds(values):
    with pytest.raises(ValueError):
        i.Policy(*values)


def test_controls_changed_while_reviewing(data_dir, monkeypatch):
    from ruby import controls
    s = start(data_dir)
    original = controls.effective
    def proof(key):
        monkeypatch.setattr(controls, "effective", lambda data, at: replace(original(data, at), digest="new"))
        return evidence(s)
    assert fire(s, proof) is None


def test_rejection_does_not_spend_budget(data_dir):
    s = start(data_dir)
    assert fire(s, lambda key: evidence(s, confidence=30)).decisions[0].reason == "confidence"
    now = DUE + timedelta(minutes=30)
    assert fire(feed(), lambda key: evidence(s, now=now), now).decisions[0].reason == "preview"


def test_shadow_budget_survives_restart(data_dir):
    other = replace(ITEM, body=ITEM.body.replace("ABC999", "ABC998"))
    s = start(data_dir, (ITEM, other))
    first = evidence(s)
    assert "preview" in [d.reason for d in fire(s, lambda k: first).decisions]
    # Simulate a second evaluation before the gap clears, in a reopened store.
    from ruby import controls
    now = DUE + timedelta(minutes=15)
    again = feed((other,))
    again.review = i.Review(i.Policy(90, 18600), lambda keys: {key: evidence(again, other, now) for key in keys}, lambda: now)
    with closing(store.open_store(data_dir)) as db, controls.zone_scope(data_dir, now):
        again.process(db, now, lambda: True)
        assert "gap" in [d.reason for d in again.result.decisions]
        assert db.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 0

def test_regressing_handled_snapshot_does_not_close(data_dir):
    s = start(data_dir)
    first = evidence(s)
    snapshots = iter([first, replace(first, checked_at=DUE-timedelta(minutes=1), handled=True)])
    out = fire(s, lambda key: next(snapshots))
    assert out.decisions[0].reason == "stale"
    assert fire(feed(), lambda key: None, DUE + timedelta(minutes=30)).due == 1


def test_cross_booking_change_at_refresh(data_dir):
    other = replace(ITEM, body=ITEM.body.replace("ABC999", "ABC998"))
    s = start(data_dir, (ITEM, other))
    proofs = {e.key: e for e in (evidence(s), evidence(s, other))}
    first, second = sorted(proofs, key=lambda k: k.item)
    seen = []

    def snapshot(keys):
        assert keys == (first, second)
        if seen:
            proofs[first] = replace(proofs[first], handled=True)
        seen.append(keys)
        return proofs

    s.review = i.Review(i.Policy(90, 18600), snapshot, lambda: DUE)
    tick.run(now=DUE, practice_feed=s)
    out = s.result
    assert len(seen) == 2
    assert [d.reason for d in out.decisions] == ["handled", "preview"]


def test_new_revision_extends_watch_at_old_deadline(data_dir):
    initial = replace(ITEM, body=ITEM.body.replace("2026-12-01T16:00", "2026-11-23T09:30"))
    start(data_dir, (initial,))
    extended = replace(ITEM, revision=2)
    s = feed((extended,))
    tick.run(now=DUE, practice_feed=s)
    assert s.result.admitted == 1
    later = DUE + timedelta(minutes=30)
    decision, = fire(s, lambda key: evidence(s, extended, later), later).decisions
    assert decision.reason == "preview"

def test_missing_release_evidence_never_previews(data_dir):
    s = start(data_dir)
    proof = evidence(s)
    snapshots = iter([{proof.key: proof}, {}])
    s.review = i.Review(i.Policy(90, 18600), lambda keys: next(snapshots), lambda: DUE)
    tick.run(now=DUE, practice_feed=s)
    assert s.result.decisions[0].reason == "unverified"

@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("case", ["other_bad", "other_conflict", "same_bad", "unknown", "same_conflict"])
def test_extension_survives_unrelated_refusal(data_dir, reverse, case):
    initial = replace(ITEM, body=ITEM.body.replace("2026-12-01T16:00", "2026-11-23T09:30"))
    start(data_dir, (initial,))
    extended = replace(ITEM, revision=2)
    other = replace(extended, body=ITEM.body.replace("ABC999", "DEF999"))
    extras = {
        "other_bad": (replace(other, body=other.body[:-6]),),
        "other_conflict": (other, replace(other, body=other.body.replace("900.00", "850.00"))),
        "same_bad": (replace(extended, body=ITEM.body[:-6]),),
        "unknown": (replace(extended, body="unknown reservation"),),
        "same_conflict": (replace(extended, body=ITEM.body.replace("900.00", "850.00")),),
    }
    items = (extended, *extras[case], replace(ITEM, body=ITEM.body.replace("ABC999", "XYZ888")))
    mixed = feed(items[::-1] if reverse else items)
    tick.run(now=DUE, practice_feed=mixed)
    assert mixed.result is None
    later = DUE + timedelta(minutes=30)
    s = feed((extended,))
    result = fire(s, lambda key: evidence(s, extended, later), later)
    expected = ["preview"] if case.startswith("other_") else []
    assert [decision.reason for decision in result.decisions] == expected
    assert result.admitted == 0
