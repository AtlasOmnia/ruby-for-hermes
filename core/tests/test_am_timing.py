"""Exercise plan timing through scheduled ticks and authenticated replies."""
import json
from datetime import datetime, timedelta

import pytest

from dayplan_helpers import (DAYPLAN_SCHEMA_NAME, ROUTER_CFG, FakeClock, FakeTelegram, Routed,
                             blocks, events, hm, item, q, run, t)
from ruby import router, tick
from test_dayplan_live import accept, incoming, live, plan_doc, planned, queues, world  # noqa: F401


@pytest.mark.parametrize("seconds,expected", [(0, "08:15"), (61.5, "08:20")])
def test_lead_starts_after_planning(data_dir, queues, seconds, expected):
    live(data_dir)
    clock, messages = FakeClock(), FakeTelegram()
    model = Routed(plans=[plan_doc()])

    def delayed_model(method, url, body, *args, **kwargs):
        if method == "POST" and body["response_format"]["json_schema"]["name"] == DAYPLAN_SCHEMA_NAME:
            clock.sleep(seconds)
        return model(method, url, body, *args, **kwargs)

    route = router.Router(dict(ROUTER_CFG), transport=delayed_model, sleep=clock.sleep, clock=clock.monotonic)
    tick.run(now=t(8), collectors=world(meeting=False).collectors(), transport=messages,
             judge_router=route, clock=clock.monotonic)
    sent, = events(data_dir, "ping", outcome="sent", ping_kind="plan_offer")
    assert hm(blocks(data_dir)[0]["start"]) == expected
    assert expected in messages.texts()[0]
    ready = t(8) + timedelta(seconds=seconds)
    assert hm(sent["at"]) == hm(ready.isoformat())
    for row in json.loads(sent["blocks"]):
        assert datetime.fromisoformat(row["start"]) >= ready + timedelta(minutes=15)


def requested_refs(queues):
    return sorted(row["title_ref"] for request in incoming(queues[0]) for row in request["params"]["blocks"])


def test_retry_excludes_near_start_from_message_and_calendar(data_dir, queues):
    records, model, messages = planned(data_dir, caps={"quiet_end": "09:05"})
    run(t(9, 5), records, model, messages)
    sent, = events(data_dir, "ping", outcome="sent", ping_kind="plan_offer")
    assert "09:10" not in messages.texts()[0]
    assert "09:50" in messages.texts()[0]
    assert [row["ref"] for row in json.loads(sent["blocks"])] == ["todoist:3", "todoist:9"]
    assert accept(data_dir, t(9, 6))["blocks"] == 2
    assert requested_refs(queues) == ["todoist:3", "todoist:9"]


def test_go_during_a_block_does_not_grant_it(data_dir, queues):
    planned(data_dir)
    result = accept(data_dir, t(9, 20))
    assert result["accepted"] and result["partial"] and result["blocks"] == 2
    assert "started" in result["confirm"]
    assert requested_refs(queues) == ["todoist:3", "todoist:9"]


@pytest.mark.parametrize("minute", [10, 40])
def test_go_at_or_after_last_start_leaves_plan_unaccepted(data_dir, queues, minute):
    planned(data_dir, doc=plan_doc(item("todoist:1")))
    result = accept(data_dir, t(9, minute))
    assert not result["accepted"] and result["reason"] == "plan_changed"
    assert "nothing" in result["confirm"].lower()
    assert not incoming(queues[0]) and not events(data_dir, "request")
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None
