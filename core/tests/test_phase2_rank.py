"""Phase 2 rank: competing confirmed deadlines through real strict-shadow ticks.

Fictional records, sandboxed home, scripted judge. The judge picks the first
visible, eligible, not-held record, so these tests show changed prompt ordering
and contact coverage at equal volume; they say nothing about model compliance.
"""
from contextlib import closing
from datetime import timedelta
import re

import pytest

from judge_helpers import decision
from ruby import extract, judge_tick, patterns, store, tick, wake
from ruby.preview_cycle import Record
from ruby.preview_evidence import Binding, Block, Selection, Snapshot
from ruby.preview_judgment import PreviewJudgment, _Round
from ruby.router import RouterResult
from test_loop_ledger import at
from test_preview_evidence import G
from test_preview_judgment import Fixture, NOW, db, world  # noqa: F401

TEXT = "Would you like help reviewing your checklist?"
DAY2 = at(1, 7)
LOOM, KITE, DRUM = "Review the loom design", "Review the kite design", "Review the drum design"


def stage(world, specs):
    # M1: ``confirmed_due`` is the Beta 10.5 proof; an unproven scan due is not shown (``schedule_evidence``)
    scans = [dict(kind="commitment", lane="personal", text=text, due=due, confirmed_due=due, source_profile="ruby",
                  session_ref="s", message_ref=text, confidence=.92, local_only=False) for text, due in specs]
    with closing(store.open_store(world.data)) as conn:
        assert extract._commit(conn, "ruby", scans, None, NOW, "scan", 7)[0] == len(scans)
        rows = judge_tick.candidate_records(conn, NOW)[0]
    return {r["text"]: r["ref"] for r in rows}


def snapshot(rows, when, context):
    """Exact verified native facts for every staged row; a calendar block only if asked."""
    stamp = int(when.timestamp())
    out = []
    for row in rows:
        due = int(wake.parse_when(row["due"])[0].timestamp()) if row["due"] else None
        uid = re.sub(r"[^a-z]", "", row["text"].lower())[:20]
        f = dict(id=uid, topic="work", observed=stamp, due=due, cents=None, verified=True,
                 routine=False, status="ready")
        out.append(Binding(G, dict(row), uid, 2, stamp, stamp + 3600, Record("ruby", "home", 2, None, native=f),
                           due is None))
    blocks = (Block(G, "explicit_user", stamp - 600, stamp + 3000, context),) if context else ()
    return Snapshot(G, tuple(out), blocks)


def fire(world, db, when, *, prefer=None, context=None):
    with closing(store.open_store(world.data)) as conn:
        rows = judge_tick.candidate_records(conn, when)[0]
    s = snapshot(rows, when, context)
    plan = Selection(G, lambda: s, lambda: int(when.timestamp()))
    eligible = {r["ref"] for r in rows if plan.eligible(r)}
    assert len(eligible) == len(rows)
    seen = []

    class Judge(Fixture):
        def complete(self, messages, *args, **kwargs):
            text = messages[-1]["content"]
            held = set(re.findall(r"^- (scan:\w+): ", text, re.M))
            order = re.findall(r'^<record ref="(scan:\w+)"', text, re.M)
            visible = [ref for ref in order if ref in eligible and ref not in held]
            pick = prefer if prefer in visible else next(iter(visible), None)
            seen.append(dict(order=order, held=sorted(held), pick=pick, prompt=text))
            if pick is None:
                return RouterResult("ok", decision("silent"))
            return RouterResult("ok", decision("offer", pick, TEXT))

    judge = Judge(None)
    preview = PreviewJudgment(db, "ruby", judge, plan.lookup, plan.grant)
    with closing(store.open_store(world.data)) as conn:
        before = conn.execute("SELECT count(*) FROM offers").fetchone()[0]
    result = tick.run(now=when, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
    with closing(store.open_store(world.data)) as conn:
        assert not conn.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        offers = [tuple(r) for r in conn.execute("SELECT item_ref,shadow,text FROM offers ORDER BY id")][before:]
    assert all(shadow == 1 and text == TEXT for _, shadow, text in offers)
    return result, seen, [ref for ref, _, _ in offers]


def name(refs, ref):
    return {v: k.split()[2] for k, v in refs.items()}.get(ref, ref)


def journey(world, db, monkeypatch, case):
    loom_due = "2027-01-07T11:30" if case == "urgent" else "2027-01-07T13:30"
    specs = [(LOOM, loom_due), (KITE, "2027-01-07T16:30")]
    if case == "same_date":
        specs.append((DRUM, loom_due))
    refs = stage(world, specs)
    loom, kite = refs[LOOM], refs[KITE]
    assert loom < kite  # natural (source, ref) prompt order puts the earlier deadline first
    context = "professional" if case == "context" else None
    log = []
    views = []
    original = _Round.order

    def order(self, view, *args):
        out = original(self, view, *args)
        views.append((view, out))
        return out

    monkeypatch.setattr(_Round, "order", order)

    def step(when, **kw):
        result, seen, offers = fire(world, db, when, context=context, **kw)
        log.append(dict(at=when.isoformat(), gate=result["gate_reason"], reason=result["reason"],
                        prompts=[[name(refs, r) for r in s["order"]] for s in seen],
                        held=[[name(refs, r) for r in s["held"]] for s in seen],
                        picks=[name(refs, s["pick"]) for s in seen], offers=[name(refs, r) for r in offers]))
        print(log[-1])
        return result, seen, offers

    first = step(NOW, prefer=refs.get(DRUM))
    assert first[0]["reason"] == "shadow_prepared"
    assert first[1][0]["order"] == sorted(refs.values())  # no shadow evidence yet: natural order
    if case == "both":
        step(NOW + timedelta(hours=3))  # max silence; the scripted pick skips the cooled-down loom
    with closing(store.open_store(world.data)) as conn, conn:
        if case == "moved":
            conn.execute("UPDATE candidates SET due='2027-01-07T14:00' WHERE item_ref=?", (loom,))
        if case == "resolved":
            conn.execute("UPDATE candidates SET status='closed' WHERE item_ref=?", (kite,))
        if case == "same_date":
            conn.execute("UPDATE candidates SET status='closed' WHERE item_ref=?", (refs[DRUM],))
    if case == "hint":
        hit = patterns.Hit(dict(id="p1", need_type="deadline", signals=[], offer_shape="reminder",
                                confidence=0.8), [loom], 0.8)
        monkeypatch.setattr(judge_tick, "_hints", lambda *args: [hit])
    result, seen, offers = step(DAY2)
    with closing(store.open_store(world.data)) as conn:
        total = [r[0] for r in conn.execute("SELECT item_ref FROM offers WHERE shadow=1 ORDER BY id")]
    return refs, log, result, seen, offers, total, views


def swapped_only(before, after, refs):
    """The rank change permutes the rendered record rows only: same rows, budget and other bytes."""
    a, b = before.messages[-1]["content"].splitlines(), after.messages[-1]["content"].splitlines()
    assert after.messages[:-1] == before.messages[:-1] and sorted(a) == sorted(b) and len(a) == len(b)
    moved = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    assert all(a[i].startswith("<record ") for i in moved)
    assert (after.prefix_hash, after.records_shown, after.dropped) == (before.prefix_hash, before.records_shown,
                                                                       before.dropped)
    assert list(after.refs) == refs and set(before.refs) == set(refs)
    return moved


@pytest.mark.parametrize("case", ["context_free", "context"])
def test_unaddressed_deadline_precedes_addressed_competitor(world, db, monkeypatch, case):
    refs, log, result, seen, offers, total, views = journey(world, db, monkeypatch, case)
    loom, kite = refs[LOOM], refs[KITE]
    assert result["reason"] == "shadow_prepared" and result["gate_reason"].startswith("time_bucket"), log
    call, = seen
    assert not call["held"]  # the addressed loom is visible and not held: only ordering decides
    assert call["order"] == [kite, loom], log
    assert offers == [kite] and total == [loom, kite], log  # both deadlines, same two-offer volume
    before, after = views[-1]
    assert list(before.refs) == [loom, kite]
    assert len(swapped_only(before, after, [kite, loom])) == 2
    assert after.messages[-1]["content"] == call["prompt"]


@pytest.mark.parametrize("case", ["both", "moved", "resolved", "same_date", "urgent", "hint"])
def test_negative_controls_keep_natural_order(world, db, monkeypatch, case):
    refs, log, result, seen, offers, total, views = journey(world, db, monkeypatch, case)
    loom, kite = refs[LOOM], refs[KITE]
    call, = seen
    assert not call["held"]
    assert call["order"] == [loom] + ([] if case == "resolved" else [kite]), log
    assert result["reason"] == "shadow_prepared" and offers == [loom], log
    assert ("## LEARNED PATTERNS" in call["prompt"]) is (case == "hint")
    before, after = views[-1]
    assert after is before  # unchanged view object: no permutation, no rebuilt hash
    expected = {"both": [loom, kite, loom], "same_date": [refs.get(DRUM), loom]}.get(case, [loom, loom])
    assert total == expected, log
