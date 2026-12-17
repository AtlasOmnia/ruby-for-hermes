"""Synthetic timing boundary for private task names in a mixed preview."""
import json

import pytest

import dayplan_helpers
from dayplan_helpers import DAYPLAN_SCHEMA_NAME, ROUTER_CFG, FakeClock, events, item, t
from ruby import router, store, tick
from ruby.dayplan import driver
from test_dayplan_live import queues  # noqa: F401
from test_private_imsg_titles import TITLE, Routed, phone, scenario  # noqa: F401


@pytest.mark.parametrize("delay,named", [(61, True), (121, False)])
def test_preview_after_model_delay(data_dir, queues, phone, delay, named):
    _, world, tg = scenario(data_dir)
    path = data_dir / "config.json"
    cfg = json.loads(path.read_text())
    cfg["dayplan"]["calendar_titles"] = "protected"
    path.write_text(json.dumps(cfg))
    clock = FakeClock()
    model = Routed(plans=[{"items": [item("todoist:9"), item("todoist:4")]}])

    def delayed(method, url, body, *args, **kwargs):
        if method == "POST" and body["response_format"]["json_schema"]["name"] == DAYPLAN_SCHEMA_NAME:
            clock.sleep(delay)
        return model(method, url, body, *args, **kwargs)

    collectors = world.collectors()
    original = collectors["todoist"]

    def fresh(cfg, now):
        result = original(cfg, now)
        for row in result.records:
            row["fetched_at"] = store.iso(now)
        return result

    collectors["todoist"] = fresh
    phone.set({"send": {"ok": "PLAN"}})
    route = router.Router(dict(ROUTER_CFG), transport=delayed, sleep=clock.sleep, clock=clock.monotonic)
    tick.run(now=t(8), collectors=collectors, transport=tg, judge_router=route, clock=clock.monotonic)
    wire, = phone.texts()
    assert "Preview only" in wire and "Reply go" not in wire
    assert (TITLE in wire) == named
    assert not tg.calls and TITLE not in repr(events(data_dir))


@pytest.mark.parametrize("path", ["offer", "preview", "start_nudge", "end_check"])
@pytest.mark.parametrize("delay,weekday", [(120, True), (121, True), (120, False)])
def test_title_at_dispatch(data_dir, queues, phone, monkeypatch, path, delay, weekday):
    fire, _, tg = scenario(data_dir)
    if path == "preview":
        config = data_dir / "config.json"
        cfg = json.loads(config.read_text())
        cfg["dayplan"]["calendar_titles"] = "protected"
        config.write_text(json.dumps(cfg))
    at = t(8)
    if path in ("start_nudge", "end_check"):
        phone.set({"send": {"ok": "PLAN"}})
        fire(at)
        at = t(9, 10)
        if path == "end_check":
            phone.set({"send": {"ok": "START"}})
            fire(at)
            at = t(9, 40)

    clock = FakeClock()
    monkeypatch.setattr(dayplan_helpers, "FakeClock", lambda: clock)
    original_event = driver._event
    kind = driver.PLAN_OFFER if path in ("offer", "preview") else path
    claims = []

    original_offer = driver._offer_plan
    original_wire = driver.Live._wire_copy

    def delayed_copy(*args, **kwargs):
        candidate = original_wire(*args, **kwargs)
        if candidate:
            clock.sleep(119)  # Offer check still passes; claiming can cross the limit.
        return candidate

    def slow_offer(*args, **kwargs):
        original_offer(*args, **kwargs)
        clock.sleep(119)  # The loop still receives the earlier planning decision.

    def claim(*args, **kwargs):
        eid = original_event(*args, **kwargs)
        if kwargs.get("outcome") == "send_claimed" and kwargs.get("ping_kind") == kind:
            claims.append(eid)
            clock.sleep(delay - 119)
            if not weekday:
                monkeypatch.setattr(driver, "weekday_lane_ok", lambda band: False)
        return eid

    if kind == driver.PLAN_OFFER:
        monkeypatch.setattr(driver.Live, "_wire_copy", delayed_copy)
    else:
        monkeypatch.setattr(driver, "_offer_plan", slow_offer)
    monkeypatch.setattr(driver, "_event", claim)
    phone.set({"send": {"ok": "TARGET"}})
    fire(at)
    event, = events(data_dir, "ping", ping_kind=kind, outcome="sent")
    assert claims == [event["id"]]
    wire = phone.texts()[-1]
    assert ("Preview only" in wire) == (path == "preview")
    assert not tg.calls and TITLE not in repr(events(data_dir))
    if weekday and delay <= 120:
        assert TITLE in wire
    else:
        assert wire == f"RUBY [D1] {event['text']}"
