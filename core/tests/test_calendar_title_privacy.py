"""Synthetic calendar privacy tests. No external calendar or messaging connection."""
import json

import pytest

from dayplan_helpers import blocks, events, hm, item, run, t
from ruby.dayplan import driver
from test_dayplan_live import accept, incoming, planned, plan_doc, plan_msg, queues, reply  # noqa: F401


def change(data, value):
    path = data / "config.json"
    settings = json.loads(path.read_text())
    settings["dayplan"]["calendar_titles"] = value
    path.write_text(json.dumps(settings))


@pytest.mark.parametrize("value", [True, None, [], "private", "show"])
def test_reject_unknown_calendar_setting(value):
    with pytest.raises(driver.ConfigError):
        driver.parse_config({"calendar_titles": value})


def test_protected_plan_cannot_later_grant_named_writes(data_dir, queues):
    _, _, tg = planned(data_dir, calendar_titles="protected")
    text, = tg.texts()
    assert "Preview only" in text and "Reply go" not in text
    offer, = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")
    assert not offer["plan_sha"] and not offer["blocks"]
    change(data_dir, "standard")
    assert not accept(data_dir)["accepted"]
    assert not incoming(queues[0])


def test_stricter_setting_applies_to_earlier_offer(data_dir, queues):
    planned(data_dir)
    change(data_dir, "protected")
    result = accept(data_dir)
    assert not result["accepted"] and "privacy" in result["confirm"]
    assert not incoming(queues[0])


def test_protected_retry_grants_only_shown_work(data_dir, queues):
    doc = plan_doc(item("todoist:1"), item("todoist:9"))
    records, model, messages = planned(data_dir, doc=doc, calendar_titles="protected", caps={"quiet_end": "09:05"})
    run(t(9, 5), records, model, messages)
    assert [(b["lane"], hm(b["start"])) for b in blocks(data_dir)] == [("personal", "09:10"), ("work", "09:50")]
    wire = messages.texts()[0]
    assert "09:10" not in wire and "09:50" in wire and "Reply go" in wire
    sent, = events(data_dir, "ping", outcome="sent", ping_kind="plan_offer")
    shown, = json.loads(sent["blocks"])
    assert shown["ref"] == "todoist:9"
    result = accept(data_dir, t(9, 6))
    assert result["accepted"] and result["blocks"] == 1
    request, = incoming(queues[0])
    block, = request["params"]["blocks"]
    assert block["title_ref"] == shown["ref"] and block["title_policy"] == "pointer_only"


def test_mixed_preview_does_not_invite_go(data_dir, queues):
    planned(data_dir, calendar_titles="protected")
    result = reply(data_dir, plan_msg(data_dir), "sounds good", t(8, 5))
    assert not result["accepted"] and "go" not in result["confirm"].lower()
    assert not incoming(queues[0])


def test_work_only_calendar_remains_generic(data_dir, queues):
    _, _, tg = planned(data_dir, doc=plan_doc(item("todoist:9", 30)), calendar_titles="protected")
    assert "Reply go" in tg.texts()[0]
    assert accept(data_dir)["accepted"]
    req, = incoming(queues[0])
    assert req["params"]["blocks"][0]["title_policy"] == "pointer_only"
