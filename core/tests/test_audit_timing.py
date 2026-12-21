"""Independent audit of 4831cc1 (cooling-return retry) against its parent.

Invented data only; the real shadow tick via the r8 learning probe (authenticated
receipts, ``Presentation.finalize``). No provider, delivery or proposal. The
parent is emulated exactly by ``_Round._cooled -> None`` (the commit's only
behavioural change; ``_first_start`` is a pure extraction of ``_resume``'s scan).
Trace lines hold frame ids, reason codes and counts only.
"""
from datetime import timedelta
import json

import pytest

import r8_learning_probe as p
from r8_learning_probe import NEXT, PROFILE, Timeline
from ruby import personal
from ruby.preview_judgment import _Round
from test_loop_ledger import at

EXPLICIT = "Defer routine work during family time"
ORIGINAL = _Round._cooled


def confirm(when):
    def hook(t):
        with t.private() as db, db:
            personal.confirm(db, PROFILE, int(when.timestamp()), personal.propose(EXPLICIT))
    return hook


def run(tmp_path, monkeypatch, *, delay, times, text="Review drawing 5", before_d1=None, mutant=None, tag="a"):
    """d0 1/4 09:00 offer; one 'irrelevant' reply at 09:30+delay; probe d1 1/5 09:00.
    ``times``: (instant, context, hook-or-None) frames after d1."""
    if mutant:
        monkeypatch.setattr(_Round, "_cooled", mutant)
    t = Timeline(p.arm(tmp_path, monkeypatch, tag), tag)
    t.add(at(1, 4), "scan:plan4", "Review drawing 4")
    record, item = t.frame(at(1, 4), close=True)
    assert t.feedback(record, item, 1, "irrelevant", at(1, 4) + NEXT, delay=delay)
    if before_d1:
        before_d1(t)
    t.add(at(1, 5), "scan:probe", text)
    t.frame(at(1, 5), probe="d1")
    for k, (when, ctx, hook) in enumerate(times):
        if hook:
            hook(t)
        t.frame(when, context=ctx, probe=f"t{k}")
    frames = [t.probe("d1")] + [t.probe(f"t{k}") for k in range(len(times))]
    print(json.dumps(dict(tag=tag, mutant=getattr(mutant, "__name__", None),
                          frames=[{k: f[k] for k in ("probe", "reason", "gate", "hold", "probe_offers", "deadline", "bound")}
                                  for f in frames]), sort_keys=True))
    return frames


def offers(frames):
    return [f["probe_offers"] for f in frames]


FAM = "family"
# Vote 1/4 09:37 (off-grid) -> cooling ends 1/5 09:37 -> first eligible cadence 10:00.
OFFGRID = [(at(1, 5, 9, 30), FAM, None), (at(1, 5, 10), FAM, None), (at(1, 5, 10, 30), FAM, None),
           (at(1, 5, 11), FAM, None), (at(1, 5, 12), FAM, None), (at(1, 5, 13), FAM, None)]


def offgrid(tmp_path, monkeypatch, mutant=None):
    return run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=OFFGRID, mutant=mutant)


def test_offgrid_vote_returns_once_at_first_eligible_cadence(tmp_path, monkeypatch):
    f = offgrid(tmp_path, monkeypatch)
    assert (f[0]["hold"], f[0]["reason"], f[0]["probe_offers"]) == ("cooling", "defer", 0)
    assert f[1]["hold"] == "cooling" and f[1]["probe_offers"] == 0          # 09:30 still cooling: never early
    assert f[2]["hold"] is None and "not_before_reached" in f[2]["gate"]  # 10:00 the single retry
    assert offers(f)[:6] == [0, 0, 1, 0, 0, 0]                              # exactly once through 12:00


def test_parent_loses_offgrid_return_until_silence_floor(tmp_path, monkeypatch):
    # Parent: retry at 09:30 is spent while still cooling; no 10:00 return.
    f = offgrid(tmp_path, monkeypatch, mutant=lambda self, ref: None)
    assert f[1]["hold"] == "cooling" and f[2]["probe_offers"] == 0


def _late(self, ref):
    start = ORIGINAL(self, ref)
    return start and start + timedelta(minutes=30)


def _early(self, ref):
    start = ORIGINAL(self, ref)
    return start and start - timedelta(minutes=30)


def _unverified(self, ref):
    # Drops the hold_kind=='cooling' precondition: also fires for explicit holds.
    item = self.snapshot[0].get(ref)
    now = int(self.check().timestamp())
    ends = [r["votes"][-1][0] + personal._DAY for r in personal._load(self.host.db, self.host.profile)["rows"]
            if r["votes"] and personal._matches(r, item)]
    from datetime import datetime, timezone
    return self._first_start(datetime.fromtimestamp(max(ends), timezone.utc)) if ends and now else None


@pytest.mark.parametrize("mutant", [lambda self, ref: None, _late, _early], ids=["parent", "late", "early"])
def test_mutants_killed_by_offgrid_scenario(tmp_path, monkeypatch, mutant):
    assert offers(offgrid(tmp_path, monkeypatch, mutant=mutant))[:6] != [0, 0, 1, 0, 0, 0]


def test_probe_block_removed_after_deferral_is_unbound_not_cooling(tmp_path, monkeypatch):
    # Recorded limitation, not 4831cc1: with no calendar block the labeler binds
    # no item, so the 10:00 retry is refused 'retry_unverified' (spent, no offer).
    times = [(at(1, 5, 9, 30), None, None), (at(1, 5, 10), None, None), (at(1, 5, 10, 30), None, None)]
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times)
    assert f[0]["hold"] == "cooling" and not any(x["bound"] for x in f[1:])
    assert f[2]["reason"] == "retry_unverified" and sum(offers(f)) == 0


def test_context_change_to_professional(tmp_path, monkeypatch):
    times = [(at(1, 5, 10), "professional", None), (at(1, 5, 10, 30), "professional", None)]
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times)
    assert offers(f) == [0, 1, 0] and f[1]["hold"] is None


def test_explicit_block_takes_precedence_over_cooling(tmp_path, monkeypatch):
    times = [(at(1, 5, 10), FAM, None), (at(1, 5, 11), FAM, None), (at(1, 5, 11, 30), FAM, None),
             (at(1, 5, 12), FAM, None), (at(1, 5, 12, 30), FAM, None)]
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times, before_d1=confirm(at(1, 4, 12)))
    assert f[0]["hold"] == "explicit" and all(x["hold"] == "explicit" for x in f[1:4])
    assert offers(f) == [0, 0, 0, 0, 1, 0]                                    # block end 12:00, not cooling end


def test_explicit_rule_landing_mid_cooling(tmp_path, monkeypatch):
    # Retry targeted 10:00 for cooling; an explicit family rule lands at 09:45.
    times = [(at(1, 5, 10), FAM, confirm(at(1, 5, 9, 45))), (at(1, 5, 11), FAM, None),
             (at(1, 5, 12), FAM, None), (at(1, 5, 12, 30), FAM, None), (at(1, 5, 13), FAM, None)]
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times)
    assert f[1]["hold"] == "explicit" and f[1]["reason"] == "defer"          # never offered inside the block
    # One boundary per deferral (spent at 10:00): no 12:00 block-end retry; the
    # 3h max_silence floor returns it at 13:00. Expected policy, also on parent.
    assert offers(f) == [0, 0, 0, 0, 0, 1] and f[5]["gate"] == "max_silence"


def test_probe_unverified_cooled_mutant_masked_by_block_end(tmp_path, monkeypatch):
    times = [(at(1, 5, 10), FAM, None), (at(1, 5, 12), FAM, None)]
    good = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times, before_d1=confirm(at(1, 4, 12)))
    bad = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), times=times, before_d1=confirm(at(1, 4, 12)),
              mutant=_unverified, tag="b")
    # The mutant's 10:00 target outranks nothing (max with the 12:00 block end),
    # so it is masked by max(): recorded, and both must still hold inside the block.
    assert offers(good)[:2] == [0, 0] and offers(bad)[:2] == [0, 0]


def test_deadline_is_never_deferred_by_cooling(tmp_path, monkeypatch):
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), text="Review drawing 5 due tomorrow",
            times=[(at(1, 5, 9, 30), FAM, None), (at(1, 5, 10), FAM, None)])
    assert f[0]["deadline"] and f[0]["hold"] is None and f[0]["probe_offers"] == 1


def test_deadline_beats_explicit_and_cooling(tmp_path, monkeypatch):
    f = run(tmp_path, monkeypatch, delay=timedelta(minutes=7), text="Review drawing 5 due tomorrow",
            times=[(at(1, 5, 10), FAM, None)], before_d1=confirm(at(1, 4, 12)))
    assert f[0]["deadline"] and f[0]["hold"] is None and f[0]["probe_offers"] == 1


def _writes(db, profile, now, item):
    out = personal.decide(db, profile, now, item)
    personal._init(db)
    personal._save(db, profile, personal._load(db, profile))    # same body, but a write
    return out


def _mutates(db, profile, now, item):
    out = personal.decide(db, profile, now, item)
    item["cents"] = 1
    return out


@pytest.mark.parametrize("control", [_writes, _mutates], ids=["writes", "mutates_item"])
def test_readonly_spy_detects_negative_controls(tmp_path, monkeypatch, control):
    calls = []
    real = personal.decide

    def spy(db, profile, now, item):
        snap, changes = json.dumps(item, sort_keys=True), db.total_changes
        monkeypatch.setattr(personal, "decide", real)
        try:
            out = control(db, profile, now, item)
        finally:
            monkeypatch.setattr(personal, "decide", spy)
        calls.append(json.dumps(item, sort_keys=True) == snap and db.total_changes == changes)
        return out

    monkeypatch.setattr(personal, "decide", spy)
    try:
        offgrid(tmp_path, monkeypatch)
    except (AssertionError, ValueError, KeyError) as exc:  # downstream may refuse; the spy record is the verdict
        print(json.dumps(dict(control=control.__name__, downstream=type(exc).__name__)))
    assert calls and not all(calls)


def test_future_time_decide_is_read_only(tmp_path, monkeypatch):
    calls, real = [], personal.decide

    def spy(db, profile, now, item):
        snap, body, changes = json.dumps(item, sort_keys=True), json.dumps(personal._load(db, profile)), db.total_changes
        out = real(db, profile, now, item)
        calls.append(dict(now=now, item=json.loads(snap), item_same=json.dumps(item, sort_keys=True) == snap,
                          body_same=json.dumps(personal._load(db, profile)) == body,
                          writes=db.total_changes - changes))
        return out

    monkeypatch.setattr(personal, "decide", spy)
    f = offgrid(tmp_path, monkeypatch)
    assert offers(f)[:6] == [0, 0, 1, 0, 0, 0]
    end = int(at(1, 5, 9, 37).timestamp())
    future = [c for c in calls if c["now"] == end]
    item = future[0]["item"] if future else None
    assert future, "runtime never evaluated decide at the cooling end"
    assert all(c["item_same"] and c["body_same"] and c["writes"] == 0 for c in calls)
    # Direct: far-future evaluation leaves the whole private store byte-identical.
    t = Timeline.__new__(Timeline)
    t.world = type("W", (), {"data": tmp_path / "a"})()
    with t.private() as db:
        dump = list(db.iterdump())
        now = int(at(1, 5, 9, 0).timestamp())
        present = real(db, PROFILE, now, item)
        for when in (end, end + personal._DAY, 253402300799):
            real(db, PROFILE, when, item)
            personal.hold_kind(db, PROFILE, when, item)
        assert list(db.iterdump()) == dump and not db.in_transaction
        assert real(db, PROFILE, now, item) == present and present["timing"] == "defer"
    print(json.dumps(dict(future_calls=len(future), total_calls=len(calls))))
