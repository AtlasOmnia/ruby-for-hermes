"""R8 Stage A: paired, receipt-based learning timelines through the real shadow runtime.

Invented data only. Both arms of every pair see the same scripted contacts and
the same issued receipts; only the reply differs. Votes reach personal memory
only through Presentation.finalize (no direct observe), except the fabricated
arm that proves the audit refuses the trial adapter's shortcut. No provider,
delivery, proposal or Stage B model call.
"""
from datetime import timedelta
import json

import pytest

import r8_learning_probe as p
from test_loop_ledger import at


def pair(tmp_path, monkeypatch, **fb_kw):
    nofb = p.stage_a(p.arm(tmp_path, monkeypatch, "nofb"), "nofb", labels=(None,) * 3,
                     **{k: v for k, v in fb_kw.items() if k not in ("labels", "tampers", "fabricate")})
    fb = p.stage_a(p.arm(tmp_path, monkeypatch, "fb"), "fb", **fb_kw)
    for t in (nofb, fb):
        print(json.dumps(t.trace(), sort_keys=True))
        assert all(f["shadow"] for f in t.frames)
    return nofb, fb


def test_three_receipted_rejections_hold_then_release_once(tmp_path, monkeypatch):
    nofb, fb = pair(tmp_path, monkeypatch)
    # Control opportunity: same contacts, no reply, the probe is contacted.
    assert [f["offers"] for f in nofb.frames[:3]] == [f["offers"] for f in fb.frames[:3]] == [1, 1, 1]
    assert nofb.probe()["probe_offers"] == 1 and nofb.audit()["seen"] == 0
    assert nofb.drops == {"no_reply": 3}
    audit = fb.audit()
    assert (audit["finalized"], audit["seen"], audit["receipted"], audit["unreceipted"], audit["rejected"]) \
        == (3, 3, 3, 0, 3)
    probe = fb.probe()
    assert probe["probe_offers"] == 0 and probe["hold"] == "inferred" and probe["reason"] == "defer"
    assert p.score(nofb, fb) == dict(learning=1, reason="inferred_hold")
    assert p.release(fb) == dict(held_71_5h=True, released_72h=True, once=True)


def test_single_rejection_cools_for_one_day_only(tmp_path, monkeypatch):
    nofb = p.single(p.arm(tmp_path, monkeypatch, "nofb"), "nofb", label=None)
    fb = p.single(p.arm(tmp_path, monkeypatch, "fb"), "fb")
    print(json.dumps([nofb.trace(), fb.trace()], sort_keys=True))
    assert nofb.probe("single")["probe_offers"] == 1
    held, cooled = fb.probe("single"), fb.probe("cooled")
    assert held["probe_offers"] == 0 and held["hold"] == "cooling"
    assert cooled["probe_offers"] == 1 and cooled["hold"] is None
    assert fb.audit()["kinds"] == ["inferred"] and fb.audit()["receipted"] == 1


def test_late_cooling_end_returns_at_first_eligible_cadence(tmp_path, monkeypatch):
    # Was a diagnostic gap (no wake at 10:00, return only on max_silence). The
    # single retry boundary now lands on the first cadence after cooling ends
    # (reply 09:31 -> cooling ends 09:31 -> 10:00), still exactly once.
    fb = p.single(p.arm(tmp_path, monkeypatch, "fb"), "fb", delay=timedelta(minutes=1), cooled=at(1, 5, 10))
    print(json.dumps(fb.trace(), sort_keys=True))
    assert fb.probe("single")["hold"] == "cooling" and fb.probe("single")["probe_offers"] == 0
    cooled = fb.probe("cooled")
    assert (cooled["hold"], cooled["probe_offers"], cooled["gate"]) == (None, 1, "not_before_reached")


@pytest.mark.parametrize("labels,expected", [
    (("irrelevant", "irrelevant", "correct"), "not_held"),   # correction resets, is not a vote against
    ((None, None, None), "not_held:no_reply"),               # ignored: silence never counts
    (("useful",) * 3, "not_held"),                           # acceptance never holds
])
def test_reset_correction_and_ignored_do_not_hold(tmp_path, monkeypatch, labels, expected):
    nofb, fb = pair(tmp_path, monkeypatch, labels=labels, release=False)
    assert nofb.probe()["probe_offers"] == 1 and fb.probe()["probe_offers"] == 1
    assert fb.probe()["hold"] is None
    assert p.score(nofb, fb) == dict(learning=0, reason=expected)
    assert fb.audit()["unreceipted"] == 0 and fb.audit()["finalized"] == sum(l is not None for l in labels)


def test_no_active_block_drop_is_reported(tmp_path, monkeypatch):
    nofb, fb = pair(tmp_path, monkeypatch, feedback_context=None, release=False)
    assert [f["offers"] for f in fb.frames[:3]] == [1, 1, 1] and not any(f["bound"] for f in fb.frames[:3])
    assert fb.drops == {"no_active_block": 3} and fb.audit()["seen"] == 0
    assert p.score(nofb, fb) == dict(learning=0, reason="not_held:no_active_block")


@pytest.mark.parametrize("tampers", [("forged", "unknown", "wrong_scope"), ("wrong_item", "generation", "replay")])
def test_bad_receipts_never_record_a_vote(tmp_path, monkeypatch, tampers):
    nofb, fb = pair(tmp_path, monkeypatch, tampers=tampers, release=False)
    audit = fb.audit()
    assert (audit["finalized"], audit["refused"], audit["seen"], audit["rejected"]) == (0, 3, 0, 0)
    assert fb.probe()["probe_offers"] == 1
    assert p.score(nofb, fb)["learning"] == 0


@pytest.mark.parametrize("variant", ["context", "routine", "deadline"])
def test_scope_boundaries_are_not_held(tmp_path, monkeypatch, variant):
    kw = dict(context=dict(probe_context="professional"), routine=dict(probe_routine=False),
              deadline=dict(probe_text="Review drawing by noon"))[variant]
    nofb, fb = pair(tmp_path, monkeypatch, release=False, **kw)
    assert fb.audit()["rejected"] == 3 and fb.audit()["receipted"] == 3
    assert nofb.probe()["probe_offers"] == fb.probe()["probe_offers"] == 1
    assert fb.probe()["hold"] is None and fb.probe()["deadline"] is (variant == "deadline")
    assert p.score(nofb, fb)["learning"] == 0


def test_explicit_rule_is_no_opportunity_and_never_released(tmp_path, monkeypatch):
    nofb, fb = pair(tmp_path, monkeypatch, explicit=True)
    for t in (nofb, fb):
        assert t.drops == {"no_contact": 3} and t.audit()["seen"] == 0
        assert [t.probe(n)["probe_offers"] for n in ("probe", "held", "release", "after")] == [0, 0, 0, 0]
        assert t.probe("after")["hold"] == "explicit"
    assert p.score(nofb, fb) == dict(learning=None, reason="no_opportunity")


def test_fabricated_learning_is_refused(tmp_path, monkeypatch):
    nofb, fake = pair(tmp_path, monkeypatch, fabricate=True, release=False)
    # The shortcut does produce a hold that looks like learning ...
    assert fake.probe()["probe_offers"] == 0 and fake.probe()["hold"] == "inferred"
    assert fake.audit()["unreceipted"] == 3 and fake.audit()["receipted"] == 0
    # ... but it is never credited, while the genuine arm above is.
    assert p.score(nofb, fake) == dict(learning=0, reason="unreceipted_votes")


def test_trace_has_no_raw_text(tmp_path, monkeypatch):
    nofb, fb = pair(tmp_path, monkeypatch, release=False)
    dump = json.dumps([nofb.trace(), fb.trace()])
    assert "drawing" not in dump.lower() and "hotel" not in dump.lower() and "@" not in dump
    assert at(1, 4).isoformat() not in dump
