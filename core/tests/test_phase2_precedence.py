"""Phase 2 precedence: a verified deadline chosen at the retry slot (synthetic only, scripted judge).

At the first tick after an explicit family block ends, the retry hint is not an exclusive claim.
Only a visible scan deadline whose ``confirmed_due`` proof matches its stored, still-future ``due``
may take the slot. Absent, mismatched or overdue proof, and undated routine work, stay barred.
"""
import json
import re
from contextlib import closing

import pytest

from ruby import judge_tick, store, tick
from ruby.preview_evidence import Snapshot
from ruby.preview_judgment import PreviewJudgment
from ruby.preview_labels import Labeler
from test_loop_ledger import at, world  # noqa: F401  (fixture)
from test_preview_followthrough import add, private, rule
from test_preview_judgment import Fixture, RouterResult, decision
from test_preview_labels import G, Router
from test_phase2_retry import family


class Pick(Fixture):
    """Scripted judge: offers ``want`` when visible, else the first visible record."""
    def __init__(self, want):
        super().__init__(lambda: None)
        self.want = want

    def complete(self, messages, *args, **kwargs):
        self.refs = re.findall(r'^<record ref="([^"]+)"', messages[-1]["content"], re.M)
        ref = self.want if self.want in self.refs else self.refs[0]
        return RouterResult("ok", decision("offer", ref, "Would you like help reviewing your checklist?"))


def step(world, now, blocks=(), want="scan:blue"):
    with closing(store.open_store(world.data)) as core, private(world) as db:
        rows, _ = judge_tick.candidate_records(core, now)
        labels = Labeler(db, Snapshot(G, (), tuple(blocks)), now, router=Router())
        labels.prepare(rows)
        judge = Pick(want)
        preview = PreviewJudgment(db, "ruby", judge, labels.lookup, lambda: "v1")
        before = core.execute("SELECT count(*) FROM offers").fetchone()[0]
        result = tick.run(now=now, judge_router=judge, clock=lambda: 0, preview_judgment=preview)
        offers = list(core.execute("SELECT item_ref,shadow FROM offers ORDER BY id"))[before:]
        assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        assert all(o[1] == 1 for o in offers)
        marker = bool((store.get_wake_state(core) or {}).get("preview_retry"))
    got = (result["reason"], result["gate_reason"], [o[0] for o in offers], getattr(judge, "refs", None), marker)
    print(now.isoformat(), got)
    return got


def timed(world, ref, due, proof):
    # proof: "match" -> confirmed_due == due, "absent" -> {}, "moved" -> confirmed_due differs.
    iso = store.iso(due)
    payload = {"match": {"confirmed_due": iso}, "absent": {},
               "moved": {"confirmed_due": store.iso(at(1, 4, 15))}}[proof]
    with closing(store.open_store(world.data)) as core, core:
        core.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at,"
                     "source_profile) VALUES (?,'work','session_scan','open','commitment',?,?,?,?,'ruby')",
                     (ref, "Submit the form", iso, json.dumps(payload), store.iso(at(1, 4, 8, 50))))


def retry_slot(world, due, proof, want):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    timed(world, "scan:due", due, proof)
    first = step(world, at(1, 4, 9), [block])
    assert first[0] == "defer" and first[4], first
    return step(world, at(1, 4, 11), [block], want=want)


def test_verified_deadline_takes_retry_slot(world):
    got = retry_slot(world, at(1, 4, 13, 30), "match", "scan:due")
    assert got == ("shadow_prepared", "not_before_reached", ["scan:due"], ["scan:blue", "scan:due"], False), got


@pytest.mark.parametrize("proof", ["absent", "moved"])
def test_unproven_date_stays_barred_at_retry_slot(world, proof):
    got = retry_slot(world, at(1, 4, 13, 30), proof, "scan:due")
    assert got[:3] == ("practice_changed", "not_before_reached", []), got


def test_retry_item_still_offered_beside_verified_deadline(world):
    got = retry_slot(world, at(1, 4, 13, 30), "match", "scan:blue")
    assert got[:3] == ("shadow_prepared", "not_before_reached", ["scan:blue"]), got


def test_undated_routine_choice_stays_barred_at_retry_slot(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    add(world, at(1, 4, 8, 50), "scan:misc", "Tidy the shared drive")
    assert step(world, at(1, 4, 9), [block])[0] == "defer"
    got = step(world, at(1, 4, 11), [block], want="scan:misc")
    assert got[:3] == ("practice_changed", "not_before_reached", []), got
