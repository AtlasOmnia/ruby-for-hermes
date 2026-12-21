"""Phase 2 time lane: one bounded earlier reconsideration of a verified timed scan deadline (preview only).

Fictional chronology from the Phase 1 diagnosis: silent at 10:07 for a 13:37 deadline, hourly snapshots. Every
frame is a real strict-shadow tick (``tick.run`` with an injected preview); only the judge's answers are scripted,
so these tests show when the model is *asked*, never what a model would answer.
"""
import json
import re
import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest

from judge_helpers import decision
from test_loop_ledger import at, world  # noqa: F401  (fixture)
from ruby import handling, paths, preview_judgment, store, tick
from ruby.preview_judgment import PreviewJudgment
from ruby.router import RouterResult

T0 = at(3, 9, 10, 7)               # Tuesday, weekday band, -05:00
DUE = T0 + timedelta(minutes=210)  # 13:37
ITEM = dict(topic="work", contexts=["solo"], cents=None, routine=True, deadline=True)


class Script:
    """Scripted judge: ``picks`` is consumed one request at a time (None = silent)."""

    def __init__(self, picks):
        self.picks, self.seen = list(picks), []

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        refs = re.findall(r'^<record ref="([^"]+)"', messages[-1]["content"], re.M)
        self.seen.append(refs)
        pick = self.picks.pop(0) if self.picks else None
        if pick is None or pick not in refs:
            return RouterResult("ok", decision("silent"))
        return RouterResult("ok", decision("offer", pick, "A reminder about this item."))


def seed(world, *, ref="scan:kite", due=DUE, confirmed=True):
    text = due if isinstance(due, str) or due is None else due.isoformat()
    proof = text if confirmed is True else confirmed
    payload = json.dumps({"confirmed_due": proof}) if proof else None
    with closing(store.open_store(world.data)) as core, core:
        core.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,created_at,"
                     "source_profile) VALUES (?,'personal','session_scan','open','commitment',"
                     "'Review the design.',?,?,?,'ruby')", (ref, text, payload, store.iso(T0)))


def edit(world, sql, *args):
    with closing(store.open_store(world.data)) as core, core:
        core.execute(sql, args)


def fire(world, now, script, *, preview=True):
    """One real strict-shadow tick -> (result, offers saved by it, refs shown to the judge per request)."""
    with closing(sqlite3.connect(":memory:")) as db, closing(store.open_store(world.data)) as core:
        before = core.execute("SELECT count(*) FROM offers").fetchone()[0]
        calls = len(script.seen)
        kw = {"preview_judgment": PreviewJudgment(db, "ruby", script, lambda record: dict(ITEM), lambda: "v1")} \
            if preview else {}
        result = tick.run(now=now, judge_router=script, clock=lambda: 0, **kw)
        offers = [tuple(r) for r in core.execute("SELECT item_ref, shadow FROM offers ORDER BY id")][before:]
        assert not core.execute("SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM proposals").fetchone()
        assert all(shadow == 1 for _, shadow in offers)
    print(now.strftime("%H:%M"), result["decision"], result["gate_reason"], result["reason"], offers,
          script.seen[calls:])
    return result, offers, script.seen[calls:]


def hourly(world, script, hours=(0, 1, 2, 3), **kw):
    return [fire(world, T0 + timedelta(hours=h), script, **kw) for h in hours]


def reasons(frames):
    return [r["reason"] for r, _, _ in frames]


# --- the reproduced failure and its repair -------------------------------------------------------------------


def test_silent_first_decision_is_reconsidered_by_1207(world):
    seed(world)
    frames = hourly(world, Script([None, "scan:kite"]), hours=(0, 1, 2))
    assert reasons(frames)[:2] == ["model", "no_change"]
    # Phase 1 (finding 1): no_change here, the offer only at 13:07 on max_silence.
    result, offers, seen = frames[2]
    assert result["gate_reason"] == "deadline_approaching", result
    assert seen == [["scan:kite"]] and offers == [("scan:kite", 1)]
    assert result["reason"] == "shadow_prepared"


def test_reconsideration_is_not_forced_and_fires_once(world):
    seed(world)
    frames = hourly(world, Script([None, None, "scan:kite"]))
    result, offers, seen = frames[2]
    assert result["gate_reason"] == "deadline_approaching" and seen == [["scan:kite"]]
    assert result["decision"] == "model_silent" and not offers   # the judge may still decline
    # Same threshold, already judged after it was crossed: no second early wake, no call, no offer.
    assert frames[3][0]["reason"] == "no_change" and not frames[3][2] and not frames[3][1]


def test_time_check_is_not_rendered_as_material_change(world, monkeypatch):
    seed(world)
    seen = []
    original = preview_judgment._Round.order

    def spy(self, view, records, changed, held, band, rebuild):
        seen.append(set(changed))
        return original(self, view, records, changed, held, band, rebuild)

    monkeypatch.setattr(preview_judgment._Round, "order", spy)
    frames = hourly(world, Script([None, None]), hours=(0, 1, 2))
    assert frames[2][0]["gate_reason"] == "deadline_approaching"
    assert seen[-1] == set()


# --- provenance controls (Findings 5): only a confirmed timed date counts ------------------------------------


@pytest.mark.parametrize("confirmed", [None, "2027-03-09T13:07:00-05:00", "2027-03-09"])
def test_unconfirmed_or_mismatched_proof_keeps_old_timing(world, confirmed):
    seed(world, confirmed=confirmed)
    frames = hourly(world, Script([None, "scan:kite"]))
    assert reasons(frames) == ["model", "no_change", "no_change", "shadow_prepared"]
    assert frames[3][0]["gate_reason"] == "max_silence"


@pytest.mark.parametrize("due", [None, "2027-03-09", "2027-03-09T13:37:00"])
def test_missing_date_only_or_naive_due_never_wakes_early(world, due):
    seed(world, due=due)
    frames = hourly(world, Script([None, "scan:kite"]), hours=(0, 1, 2))
    assert reasons(frames) == ["model", "no_change", "no_change"]


def test_moved_date_follows_the_new_confirmed_date(world):
    seed(world)
    script = Script([None, None, "scan:kite"])
    fire(world, T0, script)
    later = (T0 + timedelta(minutes=270)).isoformat()   # 14:37, threshold 12:37
    edit(world, "UPDATE candidates SET due=?, payload=? WHERE item_ref='scan:kite'",
         later, json.dumps({"confirmed_due": later}))
    assert fire(world, T0 + timedelta(hours=1), script)[0]["gate_reason"] == "material_change"  # existing wake
    assert fire(world, T0 + timedelta(hours=2), script)[0]["reason"] == "no_change"   # old threshold gone
    result, offers, _ = fire(world, T0 + timedelta(hours=3), script)
    assert result["gate_reason"] == "deadline_approaching" and offers == [("scan:kite", 1)]


def test_moved_date_with_stale_proof_is_unverified(world):
    seed(world)
    script = Script([None, None, "scan:kite"])
    fire(world, T0, script)
    edit(world, "UPDATE candidates SET due=? WHERE item_ref='scan:kite'", (T0 + timedelta(minutes=150)).isoformat())
    assert fire(world, T0 + timedelta(hours=1), script)[0]["gate_reason"] == "material_change"
    assert fire(world, T0 + timedelta(hours=2), script)[0]["reason"] == "no_change"


@pytest.mark.parametrize("status", ["resolved", "closed"])
def test_resolved_item_is_not_reconsidered(world, status):
    seed(world)
    seed(world, ref="scan:loom", due=None)
    script = Script([None, None])
    fire(world, T0, script)
    edit(world, "UPDATE candidates SET status=? WHERE item_ref='scan:kite'", status)
    assert fire(world, T0 + timedelta(hours=1), script)[0]["gate_reason"] == "material_change"  # the item left
    result, offers, seen = fire(world, T0 + timedelta(hours=2), script)
    assert result["reason"] == "no_change" and not seen and not offers


def test_passed_deadline_is_not_an_approaching_one(world):
    seed(world, due=T0 + timedelta(minutes=20))        # threshold already behind the first judgment
    frames = hourly(world, Script([None, None]), hours=(0, 1))
    assert "deadline_approaching" not in frames[1][0]["gate_reason"]


# --- protections preserved -----------------------------------------------------------------------------------


def test_standard_path_is_unchanged(world):
    seed(world)
    frames = hourly(world, Script([None, "scan:kite"]), preview=False)
    assert reasons(frames) == ["model", "no_change", "no_change", "shadow_prepared"]
    assert frames[3][0]["gate_reason"] == "max_silence"


def test_cooling_item_is_not_woken_for_its_deadline(world):
    seed(world)
    frames = hourly(world, Script(["scan:kite", "scan:kite", "scan:kite"]), hours=(0, 1, 2))
    assert frames[0][1] == [("scan:kite", 1)]
    for result, offers, seen in frames[1:]:              # topic cooldown from the 10:07 offer
        assert "deadline_approaching" not in result["gate_reason"] and not seen and not offers


def test_handled_item_is_not_woken_for_its_deadline(world):
    seed(world)
    script = Script([None, "scan:kite"])
    hourly(world, script, hours=(0, 1))
    with closing(store.open_store(world.data)) as core, core:
        handling.mark(core, "scan:kite", now=T0 + timedelta(minutes=70), require_known=False)
    result, offers, seen = fire(world, T0 + timedelta(hours=2), script)
    assert result["reason"] == "no_change" and not seen and not offers


def test_hold_still_stops_the_tick(world):
    seed(world)
    script = Script([None, "scan:kite"])
    hourly(world, script, hours=(0, 1))
    paths.hold_path(world.data).touch()
    result, offers, seen = fire(world, T0 + timedelta(hours=2), script)
    assert result["reason"] == "HOLD" and not seen and not offers


def test_retry_marker_keeps_priority(world, monkeypatch):
    seed(world)
    script = Script([None, None])
    hourly(world, script, hours=(0, 1))
    monkeypatch.setattr(preview_judgment._Round, "reconsider", lambda self, prev, records: self.check())
    assert fire(world, T0 + timedelta(hours=2), script)[0]["gate_reason"] == "not_before_reached"


# --- the pure helper -----------------------------------------------------------------------------------------


def _row(due=DUE.isoformat(), proof=True, **kw):
    return {"id": 1, "item_ref": "scan:kite", "source": "session_scan", "status": "open", "due": due,
            "payload": json.dumps({"confirmed_due": due if proof is True else proof}), **kw}


def test_helper_verified_due():
    from ruby import preview_time
    assert preview_time.verified_due(_row()) == DUE
    for row in (_row(proof=None), _row(proof="2027-03-09T13:36:00-05:00"), _row(due="2027-03-09"),
                _row(due=None), _row(source="dream_connect"), _row(status="closed"), _row(payload="{bad"),
                _row(payload=json.dumps([1])), _row(payload=None), _row(due="2027-03-09T13:37:00")):
        assert preview_time.verified_due(row) is None, row


@pytest.mark.parametrize("last,now,expected", [
    (T0, T0 + timedelta(hours=1), False),                          # 11:07: threshold 11:37 not reached
    (T0, T0 + timedelta(hours=2), True),                           # 12:07
    (T0 + timedelta(minutes=95), T0 + timedelta(hours=2), False),  # judged at 11:42, after the threshold
    (T0, DUE, False),                                              # the deadline itself has arrived
])
def test_helper_threshold(last, now, expected):
    from ruby import preview_time
    assert preview_time.crossed(DUE, last, now) is expected
