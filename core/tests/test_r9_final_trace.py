"""Repair 9 check2: independent check of the final-gate tracer change and the NOTICES_TRUST pin at 7bd61bb.

Fresh fictional refs ``scan:c2*``; real strict-shadow ``tick.run`` per check time; a new ``PreviewJudgment`` host every
tick; a deterministic chooser (dated ref first, else first visible, obeys NOT NOW). For every case the persisted
``offers`` table is compared with what ``r8_trace.Tracer`` attributes as ``contacted``, frame by frame.
A negative control re-creates the pre-change (wake.evaluate-first) observation and must produce the mismatch.
Observes ``r8_trace`` and product code only; edits neither.
"""
import hashlib
import re
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from r8_trace import REF_LINE, Tracer, attribute
from test_controls_pins import CORE, check_bytes, table
from test_preview_judgment import NOW, NORMAL, db, world  # noqa: F401 (fixtures)
from ruby import judge_tick, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

A, B, C, D, E = "scan:c2a", "scan:c2b", "scan:c2c", "scan:c2d", "scan:c2e"
DUE = "2027-02-11"
# topics must come from the product vocabulary (run1: invented topics -> error:ValueError in every tick)
ITEMS = {A: dict(NORMAL), B: dict(NORMAL, topic="meeting", deadline=True), C: dict(NORMAL, topic="refund"),
         D: dict(NORMAL, topic="subscription"), E: dict(NORMAL, topic="meeting", deadline=True)}
DATED = {B, E}
REFS = (A, B, C, D, E)
NOT_NOW = re.compile(r"^- (scan:c2[a-z]): ", re.M)
REASON = "displaced_reconsidered"


def prio(refs):
    return next((r for r in refs if r in DATED), refs[0] if refs else None)


class Judge:
    def __init__(self, frame, calls):
        self.frame, self.calls = frame, calls

    def wait_ready(self, *a, **kw):
        return RouterResult("ok")

    def complete(self, messages, *a, **kw):
        content = messages[-1]["content"]
        held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
        self.calls.append(self.frame)
        pick = prio([r for r in REF_LINE.findall(content) if r not in held])
        if pick is None:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, "Want a hand with this?", lane="personal"))


def insert(world, rows, when):
    with closing(store.open_store(world.data)) as conn, conn:
        for ref, due in rows:
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,created_at) "
                         "VALUES (?,'personal','session_scan','open','follow_up','Check item',?,?)",
                         (ref, due, store.iso(when)))


def drive(world, db, tracer, *, flag, frames, arrivals):
    """``arrivals``: {frame: rows inserted just before that frame's tick}. ``flag`` None = default constructor."""
    calls, out = [], []
    for i in range(frames):
        when = NOW + timedelta(minutes=30 * i)
        if i in arrivals:
            insert(world, arrivals[i], when)
        judge = Judge(i, calls)
        kw = {} if flag is None else {"reconsider_displaced": flag}
        host = PreviewJudgment(db, "ruby", judge, lambda row: ITEMS[row["ref"]], lambda: "v1", **kw)
        tracer.begin(i)
        r = tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=host)
        tracer.end(r)
        out.append({"min": 30 * i, "reason": r.get("reason"), "pick": r.get("item_ref"),
                    "gate": (r.get("gate_reason") or "").split(",")})
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        offers = [r for r, s in conn.execute("SELECT item_ref,shadow FROM offers ORDER BY id") if s == 1]
        assert conn.execute("SELECT COUNT(*) FROM offers WHERE shadow != 1").fetchone()[0] == 0
    return out, offers


def traced(tracer):
    return [(f["frame"], r) for f in tracer.frames for r in REFS if attribute(f, r) == "contacted"]


def agree(out, tracer, offers):
    """Persisted offers == tracer contacts, and every traced gate is the gate the final tick result reports."""
    t = traced(tracer)
    assert [r for _, r in t] == offers, (t, offers, out)
    assert t == [(i, f["pick"]) for i, f in enumerate(out) if f["reason"] == "shadow_prepared"], (t, out)
    for f, o in zip(tracer.frames, out):
        if "gate" in f:
            assert o["gate"][:len(f["gate"])] == f["gate"], (f, o)
            assert f["woke"] is (f["gate"] != ["no_change"]), f
    return t


SCENARIOS = {
    # post-override: B (dated) wins at 0, A and C ride on displaced_reconsidered at 30/60 (opt-in) ...
    "override_optin": (True, 8, {0: [(A, None), (B, DUE), (C, None)]}, [(0, B), (1, A), (2, C)]),
    # ... paired default host: no override; A waits for max_silence (180 = frame 6), C never in 8 frames
    "override_default": (None, 8, {0: [(A, None), (B, DUE), (C, None)]}, [(0, B), (6, A)]),
    # ordinary: D alone at 0, a new dated E arrives at 60 (frame 2): plain change wakes, no override
    "ordinary_default": (None, 4, {0: [(D, None)], 2: [(E, DUE)]}, [(0, D), (2, E)]),
    "ordinary_optin": (True, 4, {0: [(D, None)], 2: [(E, DUE)]}, [(0, D), (2, E)]),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_c1_persisted_offers_match_the_final_gate_tracer(world, db, monkeypatch, name):
    flag, frames, arrivals, want = SCENARIOS[name]
    tracer = Tracer(monkeypatch)
    out, offers = drive(world, db, tracer, flag=flag, frames=frames, arrivals=arrivals)
    assert agree(out, tracer, offers) == want, (out, tracer.frames)
    overridden = [f["frame"] for f in tracer.frames if f.get("gate", [None])[0] == REASON]
    assert overridden == ([1, 2] if name == "override_optin" else []), tracer.frames


def test_c2_negative_control_pre_change_observation_mismatches(world, db, monkeypatch):
    """Re-create the old tracer: record wake.evaluate's raw verdict first (first write wins over collect)."""
    tracer = Tracer(monkeypatch)
    orig = judge_tick.wake.evaluate

    def evaluate(*a, **kw):
        g = orig(*a, **kw)
        tracer._put("woke", bool(g.wake))
        tracer._put("gate", list(g.reasons))
        return g

    monkeypatch.setattr(judge_tick.wake, "evaluate", evaluate)
    out, offers = drive(world, db, tracer, flag=True, frames=3, arrivals={0: [(A, None), (B, DUE), (C, None)]})
    assert offers == [B, A, C] and out[1]["gate"][0] == REASON and out[2]["gate"][0] == REASON, out
    assert [r for _, r in traced(tracer)] == [B], tracer.frames            # the line-155 mismatch shape returns
    assert tracer.frames[1]["gate"] == ["no_change"] and attribute(tracer.frames[1], A) == "wake"
    with pytest.raises(AssertionError):
        agree(out, tracer, offers)


def _skipped_tick(world, db, monkeypatch, tracer):
    insert(world, [(A, None)], NOW)

    def boom(*a, **kw):
        raise RuntimeError("fictional source outage")

    monkeypatch.setattr(judge_tick.snapshot, "build", boom)
    judge = Judge(0, [])
    host = PreviewJudgment(db, "ruby", judge, lambda row: ITEMS[row["ref"]], lambda: "v1", reconsider_displaced=True)
    if tracer:
        tracer.begin(0)
    r = tick.run(now=NOW, judge_router=judge, clock=lambda: 0, preview_judgment=host)
    if tracer:
        tracer.end(r)
    return r


def test_c3a_skipped_source_control_without_tracer(world, db, monkeypatch):
    """collect() returns None on a snapshot failure; untraced, the tick records snapshot_error and does not fail."""
    r = _skipped_tick(world, db, monkeypatch, None)
    assert r.get("reason") == "snapshot_error" and r.get("decision") != "failed", r



def test_c3b_skipped_source_with_tracer_installed(world, db, monkeypatch):
    tracer = Tracer(monkeypatch)
    r = _skipped_tick(world, db, monkeypatch, tracer)
    assert r.get("reason") == "snapshot_error" and r.get("decision") != "failed", r


def test_c4_notices_trust_pin_independent_recompute_and_negative_control():
    pins = table("NOTICES_TRUST")
    assert pins and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in pins.values()), pins
    for rel, want in pins.items():
        data = (CORE / rel).read_bytes()
        assert hashlib.sha256(data).hexdigest() == want, rel
        assert hashlib.sha256(data + b"\n").hexdigest() != want, rel     # a one-byte change is caught
    check_bytes(pins)
    rel = sorted(pins)[0]
    bad = dict(pins, **{rel: ("0" if pins[rel][0] != "0" else "1") + pins[rel][1:]})
    with pytest.raises(AssertionError):
        check_bytes(bad)
