"""Phase-2 retain (synthetic only): the opaque preview_retry marker survives unrelated judgments until its
target cadence, is consumed exactly once there (also on a competing wake) or expires, and a fail-closed retry
tick never swallows a coincident verified deadline lead. Scripted judge: no model behaviour is implied.

Day: Mon 2027-01-04, family block 08:00-11:00, rule "Defer routine work during family time".
"""
import json
import re
from contextlib import closing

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
        self.text = messages[-1]["content"]
        self.refs = re.findall(r'^<record ref="([^"]+)"', self.text, re.M)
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
        offers = [r[0] for r in list(core.execute("SELECT item_ref FROM offers ORDER BY id"))[before:]]
        assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        state = store.get_wake_state(core) or {}
    row = dict(t=now.strftime("%H:%M"), reason=result["reason"], gate=result["gate_reason"], offers=offers,
               shown=getattr(judge, "refs", None), marker=state.get("preview_retry"), keys=sorted(state))
    print(row)
    return row


def timed(world, created, ref, text, due):
    iso = store.iso(due)
    with closing(store.open_store(world.data)) as core, core:
        core.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at,source_profile) "
                     "VALUES (?,'work','session_scan','open','commitment',?,?,?,?,'ruby')",
                     (ref, text, iso, json.dumps({"confirmed_due": iso}), store.iso(created)))


def deferred(world, now, block):
    got = step(world, now, [block])
    assert got["reason"] == "defer" and got["marker"], got
    assert re.fullmatch("[0-9a-f]{64}", got["marker"]), got  # opaque digest, no plaintext
    return got["marker"]


def test_unrelated_judgment_carries_same_marker_to_target(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    m0 = deferred(world, at(1, 4, 9), block)
    add(world, at(1, 4, 9, 25), "scan:other", "Submit form by noon")
    mid = step(world, at(1, 4, 9, 30), [block], want="scan:other")
    assert mid["reason"] == "shadow_prepared" and mid["offers"] == ["scan:other"], mid
    assert mid["marker"] == m0, ("marker dropped or changed by an unrelated judgment", mid)
    assert "preview_retry" in mid["keys"] and len(mid["keys"]) == len(set(mid["keys"]))
    end = step(world, at(1, 4, 11), [block])
    # held_back:1 is the ordinary cooldown note for the just-offered scan:other.
    assert end["gate"].startswith("not_before_reached") and (end["offers"], end["marker"]) == (["scan:blue"], None), end
    again = step(world, at(1, 4, 11, 30), [block])
    assert again["gate"] != "not_before_reached" and again["offers"] == [], again  # consumed once


def test_deadline_wake_during_block_carries_marker(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    timed(world, at(1, 4, 8, 50), "scan:due", "Submit form by noon", at(1, 4, 12))
    m0 = deferred(world, at(1, 4, 9), block)
    cross = step(world, at(1, 4, 10), [block], want="scan:due")
    assert cross["gate"] == "deadline_approaching" and cross["marker"] == m0, cross
    end = step(world, at(1, 4, 11), [block])
    assert end["gate"].startswith("not_before_reached") and end["marker"] is None, end


def test_competing_wake_at_target_consumes_marker(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    deferred(world, at(1, 4, 9), block)
    add(world, at(1, 4, 10, 55), "scan:other", "Submit form by noon")
    end = step(world, at(1, 4, 11), [block], want="scan:other")
    assert end["gate"] != "not_before_reached" and end["offers"] == ["scan:other"], end
    assert end["marker"] is None, ("target reached on a competing wake must consume the hint", end)
    later = [step(world, at(1, 4, hh, mm), [block]) for hh, mm in ((11, 30), (12, 0))]
    assert all(t["gate"] != "not_before_reached" for t in later), later  # no rolling retry


def test_missed_target_expires_not_carried(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    deferred(world, at(1, 4, 9), block)
    late = step(world, at(1, 4, 12), [block])  # 11:00 tick never ran
    assert late["gate"] != "not_before_reached", late
    add(world, at(1, 4, 12, 25), "scan:other", "Submit form by noon")
    judged = step(world, at(1, 4, 12, 30), [block], want="scan:other")
    assert judged["offers"] == ["scan:other"] and judged["marker"] is None, judged  # past target: dropped


def test_fail_closed_retry_keeps_coincident_lead_without_rolling(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    timed(world, at(1, 4, 8, 50), "scan:due", "Submit form by 1pm", at(1, 4, 13))
    deferred(world, at(1, 4, 9), block)
    lost = step(world, at(1, 4, 11), [])
    assert (lost["reason"], lost["gate"], lost["shown"], lost["marker"]) == (
        "retry_unverified", "not_before_reached", None, None), lost
    nxt = step(world, at(1, 4, 11, 30), [], want="scan:due")
    assert nxt["gate"].startswith("deadline_approaching") and nxt["shown"], nxt
    assert nxt["offers"] == ["scan:due"], nxt
    rest = [step(world, at(1, 4, hh, mm), []) for hh, mm in ((12, 0), (12, 30))]
    assert all(t["gate"] != "not_before_reached" and t["shown"] is None for t in rest), rest  # no rolling


def test_still_blocked_retry_keeps_coincident_lead(world):
    rule(world)
    add(world, at(1, 4, 8, 50))
    timed(world, at(1, 4, 8, 50), "scan:due", "Submit form by 1pm", at(1, 4, 13))
    deferred(world, at(1, 4, 9), family(8, 11))
    # Control: block extended at the target. With a visible verified deadline the retry tick is judged (the
    # lead is shown, not swallowed); the still-deferred item is not re-armed and no retry rolls on.
    held = step(world, at(1, 4, 11), [family(8, 12)])
    assert held["reason"] == "defer" and held["gate"].startswith("not_before_reached"), held
    assert "scan:due" in (held["shown"] or []) and held["marker"] is None, held
    nxt = step(world, at(1, 4, 11, 30), [family(8, 12)], want="scan:due")
    assert nxt["gate"] != "not_before_reached", nxt


def test_control_fail_closed_without_lead_is_unchanged(world):
    block = family(8, 11)
    rule(world)
    add(world, at(1, 4, 8, 50))
    deferred(world, at(1, 4, 9), block)
    lost = step(world, at(1, 4, 11), [])
    assert (lost["reason"], lost["shown"], lost["marker"]) == ("retry_unverified", None, None), lost
    nxt = step(world, at(1, 4, 11, 30), [])
    assert nxt["gate"] == "no_change" and nxt["shown"] is None, nxt
