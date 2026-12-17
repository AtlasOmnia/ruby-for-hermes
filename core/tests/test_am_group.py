"""Exercise morning grouping through tick with synthetic tasks and a scripted router."""
import pytest

from acting_helpers import overdue_records
from conftest import et
from judge_helpers import ROUTER_CFG, cal, collectors, task
from rhythm_helpers import Routed, decision, q, rdoc, run, setup
from router_helpers import FakeClock
from ruby import acting, paths, router, store, tick
from send_helpers import FakeTelegram

NOW = et(2026, 11, 23, 8, 0)
NEXT = et(2026, 11, 23, 8, 30)
TODAY = "2026-11-23"
FIRST = task(1, TODAY)
TASKS = {"todoist": [FIRST, task(2, TODAY, title="Water the plants")]}
OFFER = decision("offer", "todoist:1", "Renew the library card today.", time_critical=True)
BRIEF = rdoc("brief", [("todoist:1", "Library card due today.")])
INVALID = rdoc("brief", [("todoist:404", "Unknown task.")])


@pytest.mark.parametrize("timeout", [False, True])
def test_live_brief_owns_cooldown_despite_model_urgency(data_dir, timeout):
    setup(data_dir)
    tg = FakeTelegram([TimeoutError()] if timeout else None)
    model = Routed([OFFER], [BRIEF])
    one = {"todoist": [FIRST]}
    row = run(NOW, one, model, tg)
    assert row["rhythm_outcome"] == ("unconfirmed" if timeout else "sent")
    assert row["reason"] == "deferred_to_brief"
    assert not q(data_dir, "SELECT * FROM offers")
    assert q(data_dir, "SELECT topic, offer_id FROM offer_topics") == [{"topic": "todoist:1", "offer_id": None}]
    assert run(NEXT, one, model, tg)["reason"] == "all_held_back:cooldown"
    assert len(tg.calls) == 1 and tg.texts()[0].startswith("[R")


def test_unchanged_unmentioned_task_can_wake_again(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    model = Routed([OFFER, OFFER], [rdoc("brief", [("todoist:2", "Water the plants today.")])])
    assert run(NOW, TASKS, model, tg)["reason"] == "deferred_to_brief"
    assert len(tg.calls) == 1
    assert run(NEXT, TASKS, model, tg)["reason"] == "sent"
    assert len(tg.calls) == 2 and OFFER["text"] in tg.texts()[1]


@pytest.mark.parametrize("brief,status", [(INVALID, "failed"), (rdoc("brief"), "silent")])
def test_single_fallback_and_no_second_brief(data_dir, brief, status):
    setup(data_dir, morning_empty="skip")
    model, tg = Routed([OFFER], [brief]), FakeTelegram()
    row = run(NOW, TASKS, model, tg)
    assert (row["reason"], row["rhythm_outcome"]) == ("sent", status)
    assert len(model.rhythm_posts()) == len(q(data_dir, "SELECT * FROM rhythm_runs")) == 1
    assert len(tg.calls) == 1 and OFFER["text"] in tg.texts()[0]


def test_hold_arrives_during_brief(data_dir):
    setup(data_dir)
    model, tg = Routed([OFFER], [INVALID]), FakeTelegram()

    def pause(*args, **kwargs):
        response = model(*args, **kwargs)
        if model.rhythm_posts():
            paths.hold_path(data_dir).touch()
        return response

    assert run(NOW, TASKS, pause, tg)["reason"] == "held"
    assert not tg.calls and not q(data_dir, "SELECT * FROM offers")


@pytest.mark.parametrize("before,during", [(0, 75), (40, 35)])
def test_expiry_counts_work_before_judgment_and_in_brief(data_dir, monkeypatch, before, during):
    setup(data_dir)
    clock, tg = FakeClock(), FakeTelegram()
    model = Routed([OFFER], [INVALID])
    original = acting.collect

    def collect(*args, **kwargs):
        clock.sleep(before)
        return original(*args, **kwargs)

    def respond(*args, **kwargs):
        response = model(*args, **kwargs)
        if model.rhythm_posts():
            clock.sleep(during)
        return response

    monkeypatch.setattr(acting, "collect", collect)
    route = router.Router(dict(ROUTER_CFG), transport=respond, sleep=clock.sleep, clock=clock.monotonic)
    sources = collectors({"todoist": [task(1, TODAY + "T08:01:00-05:00")]})
    row = tick.run(now=NOW, collectors=sources, clock=clock.monotonic, judge_router=route, transport=tg)
    assert (row["rhythm_outcome"], row["reason"]) == ("failed", "expired")
    assert not tg.calls


def test_imminent_event_precedes_brief(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    visit = cal("visit", TODAY + "T08:40:00-05:00")
    alert = decision("offer", "cal:visit", "Dentist appointment in forty minutes.")
    row = run(NOW, dict(TASKS, calendar=[visit]), Routed([alert], [BRIEF]), tg)
    assert row["rhythm_outcome"] == row["reason"] == "sent"
    assert alert["text"] in tg.texts()[0] and tg.texts()[1].startswith("[R")


def test_approval_has_a_separate_reply_target(data_dir):
    setup(data_dir)
    db = store.open_store(data_dir)
    kind = "todoist.reschedule"
    try:
        acting.set_level(db, kind, "ask", by="test", now=NOW, override=True)
    finally:
        db.close()
    tg = FakeTelegram()
    ref = "todoist:100"
    pick = decision("offer", ref, "An overdue chore needs attention.")
    pick["proposed_action"] = {"action_type": kind, "reason_ref": ref,
                               "params": {"tasks": [{"ref": ref, "due_date": "2026-11-25"}]}}
    tasks = overdue_records(1, 0) + [FIRST]
    row = run(NOW, {"todoist": tasks}, Routed([pick], [BRIEF]), tg)
    assert row["reason"] == row["rhythm_outcome"] == "sent"
    assert "Reply go" in tg.texts()[0]
    assert q(data_dir, "SELECT offer_id, level FROM proposals") == [{"offer_id": row["offer_id"], "level": "ask"}]
