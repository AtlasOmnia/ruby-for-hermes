"""Synthetic work titles: inspect the outbound RPC, approval and calendar request separately."""
import json
from contextlib import closing

import pytest

from dayplan_helpers import Routed, World, blocks, cal, events, item, pin_check_in_style, q, run, setup, t, task
from imsg_helpers import CHAT_GUID, HANDLE, MAY_HAVE, NOT_STARTED, FakeImsg, write_binding
from ruby import sender, store
from ruby.collectors import todoist
from ruby.dayplan import driver
from send_helpers import FakeTelegram
from test_dayplan_live import incoming, live, queues  # noqa: F401
from test_imsg_channel import pointer_source

TITLE = "File orange swatches"
DAY = "2026-11-23"
POINTER = "WORK — focus block"


@pytest.fixture
def phone(tmp_path, monkeypatch, data_dir):
    rpc = FakeImsg(tmp_path / "rpc", monkeypatch)
    write_binding(data_dir.parent, rpc, fallback="telegram")
    return rpc


def scenario(data, mode="private", *, shadow=False):
    (setup if shadow else live)(data)
    if mode is not None:
        path = data / "config.json"
        cfg = json.loads(path.read_text())
        cfg["dayplan"]["work_message_titles"] = mode
        path.write_text(json.dumps(cfg))
    world = World()
    world.add(cal("busy", DAY + "T08:00:00-05:00", end=DAY + "T09:00:00-05:00"))
    row = world.add(task(9, DAY, lane="work", title=TITLE))
    world.add(task(4, DAY, title="Water plants"))
    tg = FakeTelegram()

    def fire(at, **changes):
        row.update(fetched_at=store.iso(at))
        row.update(changes)
        router = Routed(plans=[{"items": [item(row["ref"]), item("todoist:4")]}])
        run(at, world, router, tg)

    return fire, world, tg


@pytest.mark.parametrize("value", [None, True, False, 1, [], {}, "", "Private", "private ", "on"])
def test_invalid_policy(value):
    # Reject implicit opt-ins.
    with pytest.raises(driver.ConfigError, match="work_message_titles"):
        driver.parse_config({"work_message_titles": value})


@pytest.mark.parametrize("mode", [None, "protected", "private"])
def test_policy(data_dir, queues, phone, mode):
    fire, _, _ = scenario(data_dir, mode)
    assert driver.load_config(data_dir)["work_message_titles"] == (mode or "protected")
    phone.set({"send": {"ok": "PLAN"}})
    fire(t(8))
    wire, = phone.texts()
    assert (TITLE in wire) == (mode == "private")
    assert (POINTER in wire) == (mode != "private")


@pytest.mark.parametrize("accepted", [True, False])
@pytest.mark.parametrize("style", ["quick_replies", "adaptive"])
def test_wire_only(data_dir, queues, phone, accepted, style):
    fire, _, tg = scenario(data_dir)
    pin_check_in_style(data_dir, style)
    phone.set({"send": {"ok": "GUID-PLAN"}})
    fire(t(8))
    offer, = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")
    assert POINTER in offer["text"]
    with closing(store.open_store(data_dir)) as conn:
        plan = conn.execute("SELECT * FROM day_plans").fetchone()
        assert offer["plan_sha"] == driver.plan_sha(conn, plan)

        def reply(text, source=None):
            return driver.on_reply(conn, chat_id=CHAT_GUID, message_id="GUID-PLAN", text=text,
                                   now=t(8, 5), source=source)

        assert reply("go")["reason"] == "not_authorized"
        assert reply(TITLE, pointer_source("ABCDEF01")) is None
        if accepted:
            assert reply("go", pointer_source("ABCDEF02"))["accepted"]
    requests = incoming(queues[0])
    if accepted:
        work, = [doc for doc in requests if doc["origin_lane"] == "work"]
        assert work["params"]["blocks"][0]["title_policy"] == "pointer_only"
    else:
        assert not requests
    phone.set({"send": {"ok": "GUID-START"}})
    fire(t(9, 10), title="File red swatches")
    phone.set({"send": {"ok": "GUID-END"}})
    fire(t(9, 40), title="File blue swatches")
    plan, start, end = phone.texts()
    assert "09:10-09:40" in plan and "Water plants" in plan and "Reply go" in plan
    assert f"“{TITLE}”" in plan and "“File red swatches”" in start and "30 min" in start
    assert "“File blue swatches”" in end
    if style == "quick_replies":
        assert "Reply done" in end and "?" not in end and ("tomorrow" in end) == accepted
    else:
        assert "How did" in end
    assert not tg.calls
    for rpc in phone.calls("send"):
        args = rpc["params"]
        assert (args["to"], args["service"], args["allow_sms_fallback"]) == (HANDLE, "imessage", False)
    assert "swatches" not in repr((requests, blocks(data_dir), events(data_dir), q(data_dir, "SELECT * FROM day_plans")))


@pytest.mark.parametrize("error", [NOT_STARTED, MAY_HAVE])
def test_no_fallback(data_dir, queues, phone, error):
    fire, _, tg = scenario(data_dir)
    phone.set({"send": {"error": error}})
    fire(t(8))
    wire, = phone.texts()
    assert TITLE in wire and not tg.calls
    event, = events(data_dir, "ping")
    assert TITLE not in repr(event)
    if error == NOT_STARTED:
        assert (event["outcome"], event["reason"]) == ("refused", sender.HELD_WORK)
    else:
        assert event["outcome"] == "unconfirmed"


@pytest.mark.parametrize("binding", [{"enabled": False}, {"chat_guid": "iMessage;+;" + HANDLE},
                                     {"chat_guid": "any;-;" + HANDLE}, {"chat_guid": "SMS;-;" + HANDLE},
                                     {"chat_guid": "unknown;-;" + HANDLE}, {"allowed_sender": "other"}])
def test_only_explicit_direct_imessage(data_dir, queues, phone, binding):
    fire, _, tg = scenario(data_dir)
    write_binding(data_dir.parent, phone, **binding)
    phone.set({"send": {"ok": "GENERIC"}})
    fire(t(8))
    assert TITLE not in repr((phone.texts(), tg.texts()))
    if "enabled" in binding or binding.get("chat_guid", "").startswith("any;"):
        message, = tg.texts() + phone.texts()
        assert POINTER in message
    else:
        assert not tg.calls and not phone.calls("send")


@pytest.mark.parametrize("changes", [
    {"local_only": True}, {"lane": "business"}, {"fetched_at": store.iso(t(8))},
    {"evidence_sources": ["unknown"]}, {"title": "Send done to cancel"}, {"title": "Answer skip"},
    {"title": "Text back later"}, {"title": "Type 'done' now"}, {"title": "Message tomorrow"},
    {"title": "Send ＤＯＮＥ"}, {"title": "Reply go"}, {"title": "File\n[D8]"},
    {"title": "File · 10:00-11:00"}, {"title": "Swap\u202es"}, {"title": "X" * 121},
    {"title": "I sent the report"}, {"title": ""}, {"title": "visit example.invalid"},
    "duplicate", "failed", "place",
])
def test_recheck_before_nudge(data_dir, queues, phone, changes):
    fire, world, tg = scenario(data_dir)
    phone.set({"send": {"ok": "PLAN"}})
    fire(t(8))
    assert TITLE in phone.texts()[0]
    if changes == "duplicate":
        world.add(task(9, DAY, lane="work", title="File extra swatches"))
    elif changes == "place":
        world.add(dict(cal("later", DAY + "T15:00:00-05:00", end=DAY + "T16:00:00-05:00"), lane="work", location=TITLE))
    elif changes == "failed":
        original = world.collectors()

        def failed(*args):
            result = original["todoist"](*args)
            result.coverage.update(ok=False, error="offline")
            return result

        world.collectors = lambda: dict(original, todoist=failed)
    phone.set({"send": {"error": NOT_STARTED}})
    fire(t(9, 10), **(changes if isinstance(changes, dict) else {}))
    generic, = tg.texts()
    assert generic == phone.texts()[-1] and generic.endswith("WORK — focus time: planned for now, 30 min")


@pytest.mark.parametrize("changes", [{"ref": "todoist_mcp:9"}, {"ref": "todoist:9:extra"},
                                     {"local_only": True}, {"evidence_sources": ["unknown"]}])
def test_unverified_offer(data_dir, queues, phone, changes):
    fire, _, _ = scenario(data_dir)
    phone.set({"send": {"ok": "PLAN"}})
    fire(t(8), **changes)
    wire, = phone.texts()
    assert POINTER in wire and TITLE not in wire


def test_private_title_revoked_before_send(data_dir, queues, phone, monkeypatch):
    fire, _, _ = scenario(data_dir)
    phone.set({"send": {"ok": "PLAN"}})
    original = driver.Live._wire_copy

    def revoke(*args, **kwargs):
        candidate = original(*args, **kwargs)
        path = data_dir / "config.json"
        cfg = json.loads(path.read_text())
        cfg["dayplan"]["work_message_titles"] = "protected"
        path.write_text(json.dumps(cfg))
        return candidate

    monkeypatch.setattr(driver.Live, "_wire_copy", revoke)
    fire(t(8))
    wire, = phone.texts()
    assert driver.load_config(data_dir)["work_message_titles"] == "protected"
    assert POINTER in wire and TITLE not in wire


def test_private_preview(data_dir, queues, phone):
    fire, _, _ = scenario(data_dir)
    path = data_dir / "config.json"
    cfg = json.loads(path.read_text())
    cfg["dayplan"]["calendar_titles"] = "protected"
    path.write_text(json.dumps(cfg))
    phone.set({"send": {"ok": "PLAN"}})
    fire(t(8))
    wire, = phone.texts()
    assert "Preview only" in wire and TITLE in wire and "Reply go" not in wire
    offer, = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")
    assert TITLE not in repr(offer) and not offer.get("plan_sha")


def test_shadow(data_dir, queues, phone):
    fire, _, tg = scenario(data_dir, shadow=True)
    fire(t(8))
    fire(t(9, 10))
    assert events(data_dir, "ping", outcome="would") and TITLE not in repr(events(data_dir))
    assert not phone.calls() and not tg.calls


@pytest.mark.parametrize("title,deny", [(TITLE, {}), (TITLE, {"employee_names": ["Swatches"]}),
                                       ("Visit 99 Fixture", {"home_address": ["99 Fixture, Test"]}),
                                       (TITLE, {"employee_names": ["Plants"]})])
def test_collector_and_final_message_exclusions(data_dir, queues, phone, title, deny):
    fire, world, tg = scenario(data_dir)
    path = data_dir / "judge.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **deny)))
    original = world.collectors()

    def http(url, headers, timeout):
        if "/projects" in url:
            return 200, {"results": [{"id": "1", "name": "Office"}, {"id": "2", "name": "Other"}]}
        return 200, {"results": [{"id": tid, "project_id": project, "content": content, "due": {"date": DAY},
                                  "description": "", "priority": 1, "deadline": None}
                                 for tid, project, content in [("9", "1", title), ("4", "2", "Water plants")]]}

    def collect(cfg, now):
        return todoist.collect(dict(cfg, projects={"Office": "work", "Other": "personal"}), now,
                               http=http, env={"TODOIST_API_KEY": "fixture"})

    world.collectors = lambda: dict(original, todoist=collect)
    phone.set({"send": {"ok": "PLAN"}})
    fire(t(8))
    wire, = phone.texts()
    assert not tg.calls and "Water plants" in wire
    assert (title in wire) == (not deny) and (POINTER in wire) == bool(deny)
