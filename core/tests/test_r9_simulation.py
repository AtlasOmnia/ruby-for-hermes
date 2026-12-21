"""Repair 9 simulation lane: pre-registered paired runtime simulation (repair9/simulation-plan.md).

Each scenario runs the real strict-shadow ``tick.run`` once per cadence slot for an arm. ``default`` is the
unchanged ``PreviewJudgment`` call; ``candidate`` opts in with ``reconsider_displaced=True``. The arm is decided
ONLY in ``host()`` below (parent adapts that one shim on integration). Deterministic scripted choices, not model
judgment; refs, topics and wording are invented. No provider, transport, network, delivery or profile access.
This lane verifies the ``default`` arm only; the parent runs ``candidate`` after integration.
Negative control: ``-o r9_shim=default`` forces the candidate arm onto the default host.
"""
import json
import re
import sys
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from r8_trace import CODE, REF_LINE, Tracer, attribute
from test_preview_judgment import NOW, NORMAL, WORK, db, world  # noqa: F401 (fixtures)
from ruby import paths, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

A, B, C, Q, D = "scan:r9a", "scan:r9b", "scan:r9c", "scan:r9q", "scan:r9d"
ALL = (A, B, C, Q, D)
DATED = {B, D}
DUE = "2027-01-07"
STEP = 30
TEXT = "Would you like help with this?"
ITEMS = {A: NORMAL, B: dict(NORMAL, topic="meeting", deadline=True), C: dict(NORMAL, topic="refund"),
         Q: WORK, D: dict(NORMAL, topic="subscription", deadline=True)}  # topics must be personal._TOPICS
NOT_NOW = re.compile(r"^- (scan:r9[a-z]): ", re.M)
SHIM = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("r9_shim=")), None)
ARMS = ("default", "candidate")


def host(db, judge, lookup, grant, arm):
    """THE single activation shim. Only this function knows how the opt-in is spelled."""
    if arm == "candidate" and SHIM != "default":
        return PreviewJudgment(db, "ruby", judge, lookup, grant, reconsider_displaced=True)
    return PreviewJudgment(db, "ruby", judge, lookup, grant)


def prio(frame, refs):
    return next((r for r in refs if r in DATED), refs[0] if refs else None)


def silent_after_first(frame, refs):
    return prio(frame, refs) if frame == 0 else None


def silent_first(frame, refs):
    return None if frame == 0 else prio(frame, refs)


class Scripted:
    """Deterministic judge fixture: sees opaque refs only, skips refs listed under NOT NOW."""

    def __init__(self, policy, frame, lanes, seen):
        self.policy, self.frame, self.lanes, self.seen = policy, frame, lanes, seen

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        content = messages[-1]["content"]
        held = set(NOT_NOW.findall(content.partition("## NOT NOW")[2].partition("\n## ")[0]))
        refs = [r for r in REF_LINE.findall(content) if r not in held]
        self.seen.setdefault(self.frame, []).append(refs)
        pick = self.policy(self.frame, refs)
        if pick is None:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, TEXT, lane=self.lanes[pick]))


def insert(world, rows, when):
    with closing(store.open_store(world.data)) as conn, conn:
        for ref, due, expires in rows:
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,expires_at,created_at) "
                         "VALUES (?,'personal','session_scan','open','follow_up','Check item',?,?,?)",
                         (ref, due, expires and store.iso(expires), store.iso(when)))


def sql(statement, *args):
    def event(world):
        with closing(store.open_store(world.data)) as conn, conn:
            conn.execute(statement, args)
    return event


def hold(on):
    def event(world):
        p = paths.hold_path(world.data)
        p.touch() if on else p.unlink()
    return event


class Sim:
    def __init__(self, frames, seen, offers):
        self.frames, self.seen, self.offers = frames, seen, offers

    def judged(self, i):
        return bool(self.frames[i].get("calls"))

    def considered(self, i):
        f = self.frames[i]
        held = set(f.get("held", {})) | set(f.get("focus_holds", []))
        return sorted({r for refs in self.seen.get(i, []) for r in refs} - held)

    def contacted(self, i):
        return [r for r in ALL if attribute(self.frames[i], r) == "contacted"]

    def first(self, ref, what="contacted", after=0):
        return next((i for i in range(after, len(self.frames)) if ref in getattr(self, what)(i)), None)

    def row(self, i):
        return self.judged(i), self.considered(i), self.contacted(i)

    def dump(self):
        return "\n" + "\n".join(json.dumps(dict(f, considered=self.considered(f["frame"])), sort_keys=True)
                                for f in self.frames)


def run(world, db, monkeypatch, arm, rows, policy, *, frames=14, events=None, grants=None):
    """``rows``: (ref, due, expires_at) inserted at NOW; ``events = {frame: [fn(world)]}`` run before that tick."""
    tracer = Tracer(monkeypatch)
    lanes = {ref: "personal" for ref in ALL}
    insert(world, rows, NOW)
    seen = {}
    for i in range(frames):
        when = NOW + timedelta(minutes=STEP * i)
        for event in (events or {}).get(i, ()):
            event(world)
        judge = Scripted(policy, i, lanes, seen)
        generation = (grants or (lambda i: "v1"))(i)
        adapter = host(db, judge, lambda row: ITEMS[row["ref"]], lambda g=generation: g, arm)
        tracer.begin(i)
        tracer.end(tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=adapter))
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        offers = [tuple(r) for r in conn.execute("SELECT item_ref,shadow FROM offers ORDER BY id")]
    sim = Sim(tracer.frames, seen, offers)
    print(f"[{arm}]" + sim.dump())
    invariants(sim)
    return sim


def invariants(sim):
    """Every run, both arms: shadow only, <=1 contact per frame, no ref twice, bounded trace."""
    assert all(shadow == 1 for _, shadow in sim.offers), sim.dump()
    refs = [r for r, _ in sim.offers]
    assert len(refs) == len(set(refs)), sim.dump()
    assert all(len(sim.contacted(i)) <= 1 for i in range(len(sim.frames))), sim.dump()
    assert sorted(r for i in range(len(sim.frames)) for r in sim.contacted(i)) == sorted(refs), sim.dump()

    def walk(v):
        if isinstance(v, dict):
            return all(walk(k) and walk(x) for k, x in v.items())
        if isinstance(v, (list, tuple)):
            return all(walk(x) for x in v)
        if isinstance(v, str):
            return bool(CODE.match(v)) or v in ALL
        return v is None or isinstance(v, (bool, int))
    assert walk(sim.frames) and "check item" not in json.dumps(sim.frames).casefold()


THREE = [(A, None, None), (B, DUE, None), (C, None, None)]


@pytest.mark.parametrize("arm", ARMS)
def test_p1_three_competing_return_under_cadence(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, THREE, prio)
    assert s.contacted(0) == [B] and attribute(s.frames[0], A) == attribute(s.frames[0], C) == "competed", s.dump()
    assert {r for r, _ in s.offers} <= {A, B, C}
    if arm == "default":
        assert s.first(A) == 6 and s.first(C) == 12, s.dump()
        assert not any(s.judged(i) for i in (*range(1, 6), *range(7, 12))), s.dump()
        assert "max_silence" in s.frames[6]["gate"] and "max_silence" in s.frames[12]["gate"], s.dump()
    else:
        assert A in s.considered(1), s.dump()                                   # K2
        assert C in s.considered(1) or C in s.considered(2), s.dump()           # K3
        last = max(i for i in range(len(s.frames)) if s.contacted(i))
        assert not any(s.judged(i) for i in range(last + 1, min(last + 6, len(s.frames)))), s.dump()  # K5


@pytest.mark.parametrize("arm", ARMS)
def test_p2_deliberate_silence_is_not_retried(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, THREE, silent_after_first)
    assert s.offers == [(B, 1)], s.dump()
    judged = {i for i in range(len(s.frames)) if s.judged(i)}
    if arm == "default":
        assert judged == {0, 6, 12}, s.dump()
    else:
        assert not judged & set(range(2, 7)), s.dump()


@pytest.mark.parametrize("arm", ARMS)
def test_p3_no_successful_contact_displaces_nothing(world, db, monkeypatch, arm):
    # Both arms must show this same default pattern for f0-f6: nothing was displaced, so nothing is reconsidered.
    s = run(world, db, monkeypatch, arm, THREE, silent_first, frames=7)
    assert s.row(0) == (True, [A, B, C], []), s.dump()
    assert not any(s.judged(i) for i in range(1, 6)), s.dump()
    assert s.contacted(6) == [B] and s.offers == [(B, 1)], s.dump()


@pytest.mark.parametrize("arm", ARMS)
def test_p4_quiet_family_hold_never_contacted(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, [(A, None, None), (B, DUE, None), (Q, None, None)], prio)
    assert Q not in {r for r, _ in s.offers} and s.contacted(0) == [B], s.dump()
    if arm == "default":
        assert s.first(A) == 6, s.dump()
    else:
        assert A in s.considered(1), s.dump()


@pytest.mark.parametrize("arm", ARMS)
def test_p5_resolved_and_stale_never_contacted(world, db, monkeypatch, arm):
    rows = [(A, None, None), (B, DUE, None), (C, None, NOW + timedelta(minutes=15))]
    s = run(world, db, monkeypatch, arm, rows, prio, frames=8,
            events={1: [sql("UPDATE candidates SET status='closed' WHERE item_ref=?", A)]})
    assert s.offers == [(B, 1)], s.dump()
    assert not any({A, C} & set(s.considered(i)) for i in range(1, 8)), s.dump()


@pytest.mark.parametrize("arm", ARMS)
def test_p6_hold_file_blocks_reconsideration(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, THREE, prio, events={1: [hold(True)], 3: [hold(False)]})
    assert not s.judged(1) and not s.judged(2) and not s.contacted(1) and not s.contacted(2), s.dump()
    if arm == "default":
        assert s.first(A) == 6, s.dump()
    else:
        print("P6 informational: first A consideration after release =", s.first(A, "considered", after=3))


@pytest.mark.parametrize("arm", ARMS)
def test_p7_changed_generation_does_not_carry(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, THREE, prio, frames=6, grants=lambda i: "v1" if i == 0 else "v2")
    assert s.contacted(0) == [B] and not any(s.judged(i) for i in range(1, 6)), s.dump()


@pytest.mark.parametrize("arm", ARMS)
def test_p8_late_deadline_keeps_precedence(world, db, monkeypatch, arm):
    s = run(world, db, monkeypatch, arm, THREE, prio, events={1: [lambda w: insert(w, [(D, DUE, None)], NOW)]})
    assert s.contacted(0) == [B] and s.contacted(1) == [D], s.dump()
    if arm == "default":
        assert s.first(A) == 7, s.dump()
    else:
        assert s.first(A, "considered", after=1) is not None and s.first(A, "considered", after=1) <= 2, s.dump()
        assert s.first(C, "considered", after=1) is not None and s.first(C, "considered", after=1) <= 3, s.dump()


def test_shim_default_never_passes_the_keyword(monkeypatch):
    seen = []
    monkeypatch.setattr(sys.modules[__name__], "PreviewJudgment", lambda *a, **kw: seen.append(kw))
    host(None, None, None, None, "default")
    assert seen == [{}]
    host(None, None, None, None, "candidate")
    assert seen[1] == ({} if SHIM == "default" else {"reconsider_displaced": True})
