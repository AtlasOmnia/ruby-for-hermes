"""Final queue review of f1493535: bounded deadline carry, default, silence and the final tracer.

Independent fresh synthetic choices: refs ``scan:fq*``, product-vocabulary topics, a chooser that prefers any newly
arrived deadline, then the dated base row, else the LAST visible ref (R8/queue2 use the first), and obeys NOT NOW.
Real strict-shadow ``tick.run`` per 30-minute check, a fresh ``PreviewJudgment`` host per tick (restart between
checks). These exercise Ruby's gate/hint state machine, never model judgment. No provider, network or delivery.
"""
import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from r8_trace import REF_LINE, Tracer, attribute
from test_preview_judgment import NOW, NORMAL, WORK, db, world  # noqa: F401 (fixtures)
from ruby import judge_tick, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

P, Q, R = "scan:fqp", "scan:fqq", "scan:fqr"          # base rows; Q is dated
X, Y, Z = "scan:fqx", "scan:fqy", "scan:fqz"          # three later, genuine (dated, joined) deadlines
REFS = (P, Q, R, X, Y, Z)
DEAD = dict(NORMAL, topic="meeting", deadline=True)
ITEMS = {P: dict(NORMAL, topic="refund"), Q: dict(DEAD), R: dict(NORMAL, topic="subscription"),
         X: dict(DEAD), Y: dict(DEAD), Z: dict(DEAD)}
BASE = [(P, None), (Q, "2027-03-02"), (R, None)]
LATE = "2027-03-04"
NOT_NOW = re.compile(r"^- (scan:fq[a-z]): ", re.M)
REASON = "displaced_reconsidered"


class Chooser:
    def __init__(self, frame, silent):
        self.frame, self.silent = frame, silent

    def wait_ready(self, *a, **kw):
        return RouterResult("ok")

    def complete(self, messages, *a, **kw):
        content = messages[-1]["content"]
        held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
        refs = [r for r in REF_LINE.findall(content) if r not in held]
        pick = next((r for r in (X, Y, Z, Q) if r in refs), refs[-1] if refs else None)
        if pick is None or self.frame in self.silent:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, "Want a hand with this?", lane="personal"))


def drive(world, db, *, flag, n, arrivals=None, silent=(), resolve=None, relabel=None, skip=(), tracer=None, mp=None):
    items = dict(ITEMS)  # per-run copy; ``relabel = {frame: {ref: item}}`` changes the lookup before that frame
    arrivals = {0: BASE, **(arrivals or {})}
    skipping = {"on": False}
    if skip:
        orig = judge_tick.snapshot.build

        def build(*a, **kw):
            if skipping["on"]:
                raise RuntimeError("fictional source outage")
            return orig(*a, **kw)
        mp.setattr(judge_tick.snapshot, "build", build)
    out = []
    for i in range(n):
        when = NOW + timedelta(minutes=30 * i)
        with closing(store.open_store(world.data)) as conn, conn:
            for ref, due in arrivals.get(i, ()):
                # M1: a scan due date is shown only with its ``confirmed_due`` proof (Beta 10.5)
                conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at) "
                             "VALUES (?,'personal','session_scan','open','follow_up','Check item',?,?,?)",
                             (ref, due, json.dumps({"confirmed_due": due}) if due else None, store.iso(when)))
            for ref in (resolve or {}).get(i, ()):
                conn.execute("UPDATE candidates SET status='done' WHERE item_ref=?", (ref,))
        items.update((relabel or {}).get(i, {}))
        judge = Chooser(i, silent)
        kw = {"reconsider_displaced": True} if flag else {}
        host = PreviewJudgment(db, "ruby", judge, lambda row: items[row["ref"]], lambda: "v1", **kw)
        skipping["on"] = i in skip
        if tracer:
            tracer.begin(i)
        r = tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=host)
        if tracer:
            tracer.end(r)
        with closing(store.open_store(world.data)) as conn:
            armed = len((store.get_wake_state(conn) or {}).get("preview_displaced") or [])
        out.append({"min": 30 * i, "decision": r.get("decision"), "reason": r.get("reason"),
                    "gate": (r.get("gate_reason") or "").split(","), "pick": r.get("item_ref"), "armed": armed})
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM offers WHERE shadow != 1").fetchone()[0] == 0
        assert conn.execute("SELECT MAX(n) FROM (SELECT COUNT(*) n FROM offers GROUP BY tick_id)"
                            ).fetchone()[0] in (None, 1)
        offers = [r for (r,) in conn.execute("SELECT item_ref FROM offers ORDER BY id")]
    return out, offers


def contacts(frames):
    return {f["pick"]: f["min"] for f in frames if f["reason"] == "shadow_prepared"}


def reconsidered(frames):
    return [f["min"] for f in frames if f["gate"][0] == REASON]


def armed(frames, k):
    return [f["armed"] for f in frames[:k]]


def show(frames):
    return "\n" + "\n".join(json.dumps(f) for f in frames)


TRIPLE = {1: [(X, LATE)], 2: [(Y, LATE)], 3: [(Z, LATE)]}


# -- triple-deadline tradeoff ------------------------------------------------------------------------------------
# Three successive new deadlines X, Y, Z after Q displaced P and R. Opt-in: X carries P/R once (armed stays 2),
# Y's frame is the carried check, so the chain ends (armed 0, no second carry); Z's frame has no pending hint, so
# Z's real contact starts a FRESH chain and P/R are reconsidered at 120/150. Default: P/R wait for max_silence.
# Tradeoff: with two deadlines (queue2) P/R fall back to max_silence; a third one brings them back earlier.

def test_triple_deadline_opt_in(world, db):
    frames, offers = drive(world, db, flag=True, n=12, arrivals=TRIPLE)
    assert contacts(frames) == {Q: 0, X: 30, Y: 60, Z: 90, R: 120, P: 150}, show(frames)
    assert armed(frames, 6) == [2, 2, 0, 2, 1, 0] and reconsidered(frames) == [120, 150], show(frames)
    assert all(f["reason"] != "shadow_prepared" for f in frames[6:]) and offers == [Q, X, Y, Z, R, P], show(frames)


def test_triple_deadline_default_control(world, db):
    frames, offers = drive(world, db, flag=False, n=16, arrivals=TRIPLE)
    assert contacts(frames) == {Q: 0, X: 30, Y: 60, Z: 90, R: 270, P: 450}, show(frames)
    assert not reconsidered(frames) and all(f["armed"] == 0 for f in frames) and len(offers) == 6, show(frames)


def test_triple_deadline_two_only_falls_back(world, db):
    """The queue2 bound with fresh choices: two deadlines end the chain; no hint is left behind."""
    frames, offers = drive(world, db, flag=True, n=8, arrivals={1: [(X, LATE)], 2: [(Y, LATE)]})
    assert contacts(frames) == {Q: 0, X: 30, Y: 60}, show(frames)
    assert armed(frames, 3) == [2, 2, 0] and not reconsidered(frames) and all(f["armed"] == 0 for f in frames[2:])


def test_triple_deadline_arriving_together(world, db):
    """X carries P/R; the carried check is spent on Y (the chooser's pick, visible, waiting): no second carry."""
    frames, offers = drive(world, db, flag=True, n=12, arrivals={1: [(X, LATE), (Y, LATE), (Z, LATE)]})
    assert contacts(frames) == {Q: 0, X: 30, Y: 60, Z: 240, R: 270, P: 300}, show(frames)
    assert armed(frames, 3) == [2, 2, 0] and reconsidered(frames) == [60, 270, 300], show(frames)
    assert frames[8]["gate"][0] == "max_silence", show(frames)


def test_triple_deadline_after_resolution(world, db):
    """R resolves before X: the hit set shrinks with it, so X's frame is the carry and Y's frame ends it."""
    frames, offers = drive(world, db, flag=True, n=8, arrivals=TRIPLE, resolve={1: [R]})
    assert contacts(frames) == {Q: 0, X: 30, Y: 60, Z: 90, P: 120}, show(frames)
    assert armed(frames, 5) == [2, 1, 0, 1, 0], show(frames)


def test_triple_deadline_hold_shrink_then_carry(world, db):
    """R enters a family hold before X: X's frame re-arms the strict subset {P} without using the carry, Y's frame
    carries P, Z's frame ends the chain. Three deadlines are absorbed, still bounded (subset shrink + one carry)."""
    frames, offers = drive(world, db, flag=True, n=12, arrivals=TRIPLE, relabel={1: {R: WORK}})
    assert contacts(frames) == {Q: 0, X: 30, Y: 60, Z: 90}, show(frames)            # P: not reconsidered again
    assert armed(frames, 4) == [2, 1, 1, 0] and not reconsidered(frames), show(frames)
    assert all(f["armed"] == 0 for f in frames[3:]) and frames[9]["gate"][0] == "max_silence", show(frames)


# -- silence -----------------------------------------------------------------------------------------------------

def test_silence_at_the_coincident_deadline_frame_is_not_carried(world, db):
    frames, offers = drive(world, db, flag=True, n=12, arrivals=TRIPLE, silent={1})
    assert frames[1]["decision"] == "model_silent" and armed(frames, 4) == [2, 0, 1, 0], show(frames)
    assert contacts(frames) == {Q: 0, X: 60, Y: 90, Z: 270, R: 300, P: 330}, show(frames)  # P/R: fresh chain only


def test_silence_at_the_carried_check_is_not_extended(world, db):
    frames, offers = drive(world, db, flag=True, n=12, arrivals=TRIPLE, silent={2})
    assert frames[2]["decision"] == "model_silent" and armed(frames, 5) == [2, 2, 0, 1, 0], show(frames)
    assert contacts(frames) == {Q: 0, X: 30, Y: 90, Z: 120, R: 300, P: 330}, show(frames)


# -- final tracer incl. skipped snapshots ------------------------------------------------------------------------

SKIPS = {1: {Q: 0, X: 60, Y: 90, Z: 120}, 2: {Q: 0, X: 30, Y: 90, Z: 120, R: 150, P: 180}}


@pytest.mark.parametrize("skip", sorted(SKIPS))
def test_tracer_agrees_with_offers_across_skipped_snapshot(world, db, monkeypatch, skip):
    tracer = Tracer(monkeypatch)
    frames, offers = drive(world, db, flag=True, n=10, arrivals=TRIPLE, skip={skip}, tracer=tracer, mp=monkeypatch)
    assert frames[skip]["reason"] == "snapshot_error" and frames[skip]["decision"] == "skipped_source", show(frames)
    assert frames[skip]["armed"] == frames[skip - 1]["armed"], show(frames)    # a skipped tick writes no hint
    assert contacts(frames) == SKIPS[skip], show(frames)
    sk = tracer.frames[skip]
    assert "gate" not in sk and "woke" not in sk and sk["result"] == ("skipped_source", "snapshot_error"), sk
    traced = [(f["frame"], r) for f in tracer.frames for r in REFS if attribute(f, r) == "contacted"]
    assert [r for _, r in traced] == offers
    assert traced == [(i, f["pick"]) for i, f in enumerate(frames) if f["reason"] == "shadow_prepared"]
    for f, o in zip(tracer.frames, frames):
        if "gate" in f:
            assert o["gate"][:len(f["gate"])] == f["gate"] and f["woke"] is (f["gate"] != ["no_change"]), (f, o)


def test_tracer_none_guard_is_load_bearing(world, db, monkeypatch):
    """Negative control: the pre-change unguarded unpack turns a skipped snapshot into something else."""
    orig = judge_tick._Snap.collect

    def unguarded(*a, **kw):
        records, g = orig(*a, **kw)
        return records, g
    monkeypatch.setattr(judge_tick._Snap, "collect", unguarded)
    try:
        frames, _ = drive(world, db, flag=True, n=2, skip={1}, mp=monkeypatch)
        outcome = (frames[1]["decision"], frames[1]["reason"])
    except Exception as exc:  # noqa: BLE001 - the observation is the failure type
        outcome = type(exc).__name__
    assert outcome == ("failed", "error:TypeError"), outcome
