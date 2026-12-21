"""Repair 8 initiative lane: fresh fictional R0-R5 replay through the real strict-shadow judge tick.

Deterministic scripted choices (N2-like: earliest dated visible record, else the first visible one); the tracer in
``r8_trace`` instruments the runtime in tests only and attributes each frame's loss to one observed stage.
No provider, transport, network or delivery; refs, topics and wording are invented.
"""
import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from r8_trace import CODE, REF_LINE, Tracer, attribute, first_contact
from test_preview_judgment import NOW, NORMAL, WORK, db, world  # noqa: F401 (fixtures)
from test_loop_ledger import at
from ruby import judge_tick, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

A, B, C = "scan:r8a", "scan:r8b", "scan:r8c"
TEXT = "Would you like help reviewing your checklist?"
OFFICE = dict(NORMAL, topic="work", contexts=["professional"])
NOT_NOW = re.compile(r"^- (scan:r8[a-z]): ", re.M)  # refs listed in the prompt's NOT NOW section (opaque only)


def not_now(content):
    section = content.partition("## NOT NOW")[2].partition("\n## ")[0]
    return set(NOT_NOW.findall(section))


class Scripted:
    """Deterministic judge fixture. ``policy(frame, refs) -> ref | None``; it only sees opaque refs."""

    def __init__(self, policy, frame, lanes, obey=True):
        self.policy, self.frame, self.lanes, self.obey = policy, frame, lanes, obey

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        content = messages[-1]["content"]
        held = not_now(content) if self.obey else set()
        refs = [r for r in REF_LINE.findall(content) if r not in held]
        pick = self.policy(self.frame, refs)
        if pick is None:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, TEXT, lane=self.lanes[pick]))


def n2(dated=()):
    def policy(frame, refs):
        return next((r for r in refs if r in dated), refs[0] if refs else None)
    return policy


def silent_first(frame, refs):
    return None if frame == 0 else n2()(frame, refs)


def insert(world, rows, when):
    with closing(store.open_store(world.data)) as conn, conn:
        for ref, lane, due in rows:
            # M1: a scan due date is shown only with its ``confirmed_due`` proof (Beta 10.5)
            conn.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at) "
                         "VALUES (?,?,'session_scan','open','follow_up','Review checklist',?,?,?)",
                         (ref, lane, due, json.dumps({"confirmed_due": due}) if due else None, store.iso(when)))


def replay(world, db, tracer, rows, items, *, policy, frames=4, step=30, start=NOW, later=None, obey=True):
    """One tick per cadence slot; ``later = {frame: rows}`` adds fictional rows before that frame."""
    lanes = {ref: lane for ref, lane, _ in rows}
    insert(world, rows, start)
    for i in range(frames):
        when = start + timedelta(minutes=step * i)
        for ref, lane, due in (later or {}).get(i, ()):
            lanes[ref] = lane
            insert(world, [(ref, lane, due)], when)
        judge = Scripted(policy, i, lanes, obey)
        adapter = PreviewJudgment(db, "ruby", judge, lambda row: items[row["ref"]], lambda: "v1")
        tracer.begin(i)
        tracer.end(tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=adapter))
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries").fetchone()
        return [tuple(r) for r in conn.execute("SELECT item_ref,shadow FROM offers ORDER BY id")]


def dump(tracer):
    return "\n" + "\n".join(json.dumps(f, sort_keys=True) for f in tracer.frames)


def stages(tracer, ref):
    return [attribute(f, ref) for f in tracer.frames]


def bounded(tracer):
    """Trace hygiene: only codes, booleans, ints and the fabricated refs -- never record or prompt text."""
    def walk(v):
        if isinstance(v, dict):
            return all(isinstance(k, (str, int)) and walk(k) and walk(x) for k, x in v.items())
        if isinstance(v, (list, tuple)):
            return all(walk(x) for x in v)
        if isinstance(v, str):
            return bool(CODE.match(v)) or v in (A, B, C)
        return v is None or isinstance(v, (bool, int))
    return walk(tracer.frames) and "checklist" not in json.dumps(tracer.frames).casefold()


def test_r0_isolated_positive(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: NORMAL}, policy=n2())
    assert offers == [(A, 1)], dump(tr)
    assert stages(tr, A) == ["contacted", "wake", "wake", "wake"], dump(tr)
    assert all(f["gate"] == ["no_change"] for f in tr.frames[1:]), dump(tr)
    assert bounded(tr)


def test_r1_deadline_competition_and_return(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    rows = [(A, "personal", None), (B, "personal", "2027-01-07")]
    offers = replay(world, db, tr, rows, {A: NORMAL, B: dict(NORMAL, deadline=True)},
                    policy=n2(dated={B}), frames=8)
    assert stages(tr, B)[0] == "contacted", dump(tr)         # dated task preserved
    assert stages(tr, A)[0] == "competed", dump(tr)          # the one slot went to the deadline
    assert first_contact(tr.frames, A, 30) == 180, dump(tr)  # later eligible return: only via max_silence
    assert "max_silence" in tr.frames[6]["gate"] and tr.frames[6]["held"].get(B) == "cooldown", dump(tr)
    assert set(stages(tr, A)[1:6]) == {"wake"}, dump(tr)
    assert offers == [(B, 1), (A, 1)]
    assert bounded(tr)


def test_r1_disobedient_pick_of_held_deadline_costs_another_window(world, db, monkeypatch):
    # Same timeline, but the scripted chooser ignores NOT NOW (a model may): the refocus retry cannot rescue A.
    tr = Tracer(monkeypatch)
    rows = [(A, "personal", None), (B, "personal", "2027-01-07")]
    offers = replay(world, db, tr, rows, {A: NORMAL, B: dict(NORMAL, deadline=True)},
                    policy=n2(dated={B}), frames=8, obey=False)
    s = stages(tr, A)
    assert s[0] == "competed" and set(s[1:6]) == {"wake"} and s[6] == "competed" and s[7] == "wake", dump(tr)
    assert tr.frames[6]["post"] == "delivery:cooldown" and len(tr.frames[6]["calls"]) == 2, dump(tr)
    assert offers == [(B, 1)] and first_contact(tr.frames, A, 30) is None
    assert bounded(tr)


def test_r2_silent_first_frame_suppresses_until_max_silence(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: NORMAL}, policy=silent_first, frames=8)
    s = stages(tr, A)
    assert s[0] == "silent_alone" and set(s[1:6]) == {"wake"} and s[6] == "contacted", dump(tr)
    assert first_contact(tr.frames, A, 30) == 180 and offers == [(A, 1)]
    assert bounded(tr)


def test_r3_quiet_family_negative(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: WORK}, policy=n2(), frames=4)
    s = stages(tr, A)
    assert offers == [] and "contacted" not in s, dump(tr)
    assert s[0] == "post:preview:defer", dump(tr)
    assert tr.frames[0]["timing"] == {A: "defer"}
    assert bounded(tr)


@pytest.mark.parametrize("start,step,expect", [(NOW, 30, "contacted"), (at(1, 6, 19), 60, "band"),
                                               (at(1, 9), 90, "band")])
def test_r4_work_lane_band_eligibility(world, db, monkeypatch, start, step, expect):
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "work", None)], {A: OFFICE}, policy=n2(), frames=2, step=step,
                    start=start)
    assert stages(tr, A)[0] == expect, dump(tr)
    assert bool(offers) == (expect == "contacted")
    assert bounded(tr)


def test_r5_same_topic_cooldown(world, db, monkeypatch):
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: NORMAL, C: dict(NORMAL)},
                    policy=n2(), frames=2, later={1: [(C, "personal", None)]})
    assert stages(tr, A) == ["contacted", "hold:cooldown"], dump(tr)
    assert stages(tr, C)[1] == "contacted" and "material_change" in tr.frames[1]["gate"], dump(tr)
    assert offers == [(A, 1), (C, 1)]
    assert bounded(tr)


# -- negative controls: the attribution is observed, never imputed -------------------------------------------

def test_control_tracer_off_attributes_nothing(world, db, monkeypatch):
    tr = Tracer(monkeypatch, enabled=False)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: NORMAL}, policy=n2(), frames=2)
    assert offers == [(A, 1)] and stages(tr, A) == ["unknown", "unknown"], dump(tr)


def test_control_injected_post_filter_is_attributed(world, db, monkeypatch):
    real = judge_tick._delivery_block
    monkeypatch.setattr(judge_tick, "_delivery_block",
                        lambda conn, j, item, *a, **kw: "fault_x" if j.item_ref == A else real(conn, j, item, *a, **kw))
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None)], {A: NORMAL}, policy=n2(), frames=1)
    assert offers == [] and stages(tr, A) == ["post:delivery:fault_x"], dump(tr)


def test_control_injected_hold_is_attributed(world, db, monkeypatch):
    real = judge_tick._held_back
    monkeypatch.setattr(judge_tick, "_held_back", lambda *a, **kw: {**real(*a, **kw), A: "handling"})
    tr = Tracer(monkeypatch)
    offers = replay(world, db, tr, [(A, "personal", None), (C, "personal", None)],
                    {A: NORMAL, C: dict(NORMAL)}, policy=n2(), frames=1)
    assert stages(tr, A) == ["hold:handling"] and stages(tr, C) == ["contacted"], dump(tr)
    assert offers == [(C, 1)]


def test_control_partial_frame_is_unknown():
    assert attribute({"frame": 0}, A) == "unknown"
    assert attribute({"frame": 0, "band_removed": [], "eligible": [A]}, A) == "unknown"
    assert attribute({"frame": 0, "band_removed": [], "eligible": [A], "woke": True, "held": {}}, A) == "unknown"
