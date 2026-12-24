"""Issue #37: Apple Reminders day changes in ruby-hands (``reminders.reschedule``). EventKit is replaced by an
in-memory double that answers the script's two requests (``get`` / ``set``) the way the JavaScript does; nothing
runs osascript and no real reminder is read or written. Ids, titles and dates are invented."""
from __future__ import annotations

import copy
import importlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

NOW = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)
RID = "4A1B2C3D-0000-4000-8000-00000000AA01"
GRANT_SOURCE = {"chat_id": "424242", "user_ids": ["424242"]}


def mods():
    return tuple(importlib.import_module(f"ruby.hands.{m}") for m in ("executor", "protocol", "log", "reminders",
                                                                       "authority"))


class FakeEventKit:
    """The JavaScript's contract: ``get`` -> fields or ``found: false``; ``set`` -> writes exactly the components."""

    def __init__(self, **rems):
        self.rems = {k: copy.deepcopy(v) for k, v in rems.items()}
        self.calls: list = []
        self.ignore_set = False
        self.lose_after_set = False
        self.no_permission = False

    def __call__(self, req):
        self.calls.append(copy.deepcopy(req))
        r = self.rems.get(req["id"])
        if self.no_permission:
            raise importlib.import_module("ruby.hands.reminders").AdapterError("no_permission")
        if req["op"] == "set":
            if r is None:
                return {"ok": True, "found": False}
            if not self.ignore_set:
                r["due"] = dict(req["due"])
                if req.get("start"):
                    r["start"] = dict(req["start"])
                if req.get("alarm_at"):
                    r["alarms"] = [datetime.fromtimestamp(req["alarm_at"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S %z")
                                   if a == req["alarm_from"] else a for a in r["alarms"]]
            if self.lose_after_set:
                self.rems.pop(req["id"], None)
                raise importlib.import_module("ruby.hands.reminders").AdapterError("read_failed")
            return {"ok": True, "written": True}
        if r is None:
            return {"ok": True, "found": False}
        return {"ok": True, "found": True, "id": req["id"], **copy.deepcopy(r)}

    def sets(self):
        return [c for c in self.calls if c["op"] == "set"]


def reminder(title="Water the plants", due=None, **extra):
    base = {"title": title, "completed": False, "recurring": False,
            "due": due or {"y": 2026, "m": 11, "d": 23, "h": 15, "mi": 30, "tz": "America/New_York"},
            "start": None, "alarms": [], "modified": "2026-11-20 10:00:00 +0000"}
    base.update(extra)
    return base


def configure(data: Path, *, permitted=True):
    data.mkdir(parents=True, exist_ok=True)
    control = data.parent / f"{data.name}-ruby-control"
    control.mkdir(exist_ok=True)
    raw = {"ruby_workspace": str(control), "grant_source": GRANT_SOURCE}
    if permitted:
        raw["reminders"] = True
    (data / "hands.json").write_text(json.dumps(raw), encoding="utf-8")
    importlib.import_module("ruby.hands.queue").ensure(data / "queue")
    return data


def build(p, r, rem, day="2026-11-24", request_id="dayrem_0001", now=NOW):
    seen = r.fingerprint(rem["title"], rem["due"])
    return p.build_request("reminders.reschedule", [{"id": RID, "seen": seen, "due_date": day}],
                           request_id=request_id, why_ref="dayplan:b1", origin_lane="personal", level="ask", now=now,
                           evidence_sources=["dayplan", "reminders"])


def run(data, doc, kit, *, now=NOW, with_grant=True):
    executor, p, log, r, authority = mods()
    if with_grant and doc.get("action_type") != p.UNDO:
        g = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"], params=doc["params"],
                                  source={"chat_id": "424242", "message_id": "901", "user_id": "424242"}, now=now)
        authority.write_grant(data / "queue", g)
    conn = log.open_log(data)
    config = executor.load_config(data)        # no Todoist token at all: Reminders needs none
    try:
        return executor.process(conn, doc, now=now, adapter_factory=lambda cfg: None, config=config,
                                reminders_adapter=r.Adapter(run=kit)), conn
    except BaseException:
        conn.close()
        raise


def test_changes_only_the_day_reads_it_back_and_undoes_within_24_hours(tmp_path):
    executor, p, log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    assert resp["status"] == "executed" and resp["ok"] is True and resp["undo_token"]
    after = kit.rems[RID]
    assert after["due"] == {**rem["due"], "d": 24}                        # same time, same zone, next day
    assert {k: after[k] for k in ("title", "completed", "recurring", "start", "alarms")} == \
        {k: rem[k] for k in ("title", "completed", "recurring", "start", "alarms")}
    row = log.get_by_request(conn, "dayrem_0001")
    assert row["action_type"] == "reminders.reschedule" and row["status"] == "executed"
    conn.close()
    undo = p.build_undo(resp["undo_token"], request_id="dayrem_undo1", why_ref="dayplan:b1",
                        now=NOW + timedelta(hours=2))
    out, conn = run(data, undo, kit, now=NOW + timedelta(hours=2))
    assert out["status"] == "undone" and kit.rems[RID]["due"] == rem["due"]
    conn.close()


def test_no_permission_in_hands_means_nothing_is_read_or_written(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands", permitted=False)
    resp, conn = run(data, build(p, r, rem), kit)
    assert (resp["status"], resp["code"]) == ("refused", "not_permitted") and kit.calls == []
    conn.close()


def test_the_reply_grant_is_required(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit, with_grant=False)
    assert resp["status"] == "refused" and kit.sets() == []
    conn.close()


@pytest.mark.parametrize("change, code", [
    ({"title": "Water the plants and the herbs"}, "drift"),
    ({"due": {"y": 2026, "m": 11, "d": 23, "h": 16, "mi": 0, "tz": "America/New_York"}}, "drift"),
    ({"completed": True}, "completed"),
    ({"recurring": True}, "recurring"),
    ({"start": {"y": 2026, "m": 11, "d": 20, "h": None, "mi": None, "tz": None}}, "start_on_other_day"),
    ({"alarms": ["2026-11-23 13:00:00 +0000"]}, "alarm"),
])
def test_read_again_and_refuse_before_any_write(tmp_path, change, code):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    doc = build(p, r, rem)                              # the user saw ``rem``
    kit = FakeEventKit(**{RID: {**rem, **change}})       # what the reminder is now
    data = configure(tmp_path / "hands")
    resp, conn = run(data, doc, kit)
    assert (resp["status"], resp["code"]) == ("refused", code) and kit.sets() == []
    conn.close()


def test_a_missing_reminder_is_drift_not_a_write(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit()
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    assert (resp["status"], resp["code"]) == ("refused", "drift") and kit.sets() == []
    conn.close()


def test_start_on_the_same_day_and_an_alarm_at_the_due_time_move_with_the_day(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder(start={"y": 2026, "m": 11, "d": 23, "h": 15, "mi": 30, "tz": "America/New_York"},
                   alarms=["2026-11-23 20:30:00 +0000"])
    kit = FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    assert resp["status"] == "executed"
    assert kit.rems[RID]["start"]["d"] == 24 and kit.rems[RID]["alarms"] == ["2026-11-24 20:30:00 +0000"]
    conn.close()


def test_a_write_that_did_not_land_is_never_reported_changed(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    kit.ignore_set = True
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    # #37 review: a read-back that is not the planned write is "could not confirm", never "nothing changed"
    assert resp["status"] == "failed" and resp["code"] == "unverified" and "undo_token" not in {
        k for k, v in resp.items() if v}
    conn.close()


def test_a_lost_read_back_is_unverified_and_never_retried(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    kit.lose_after_set = True
    data = configure(tmp_path / "hands")
    doc = build(p, r, rem)
    resp, conn = run(data, doc, kit)
    assert (resp["status"], resp["code"]) == ("failed", "unverified") and len(kit.sets()) == 1
    conn.close()
    again, conn = run(data, doc, kit, with_grant=False)    # the same request again: answered from the journal
    assert again["code"] == "unverified" and len(kit.sets()) == 1
    conn.close()


def test_without_macos_access_nothing_changes(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    kit.no_permission = True
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    assert (resp["status"], resp["code"]) == ("failed", "no_permission")
    conn.close()


def test_undo_refuses_when_the_reminder_changed_since_and_after_the_window(tmp_path):
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    kit = FakeEventKit(**{RID: rem})
    data = configure(tmp_path / "hands")
    resp, conn = run(data, build(p, r, rem), kit)
    conn.close()
    kit.rems[RID]["title"] = "Water the plants twice"
    undo = p.build_undo(resp["undo_token"], request_id="dayrem_undo2", why_ref="dayplan:b1", now=NOW)
    out, conn = run(data, undo, kit)
    assert (out["status"], out["code"]) == ("refused", "undo_drift")
    conn.close()
    late = NOW + timedelta(hours=37)
    undo = p.build_undo(resp["undo_token"], request_id="dayrem_undo3", why_ref="dayplan:b1", now=late)
    out, conn = run(data, undo, kit, now=late)
    assert (out["status"], out["code"]) == ("refused", "undo_expired")
    conn.close()


def test_protocol_shape_and_boundaries():
    _executor, p, _log, r, _ = mods()
    rem = reminder()
    doc = build(p, r, rem)
    assert p.validate_request(doc, NOW) == (True, "ok")
    assert "reminders.reschedule" not in p.ALLOWLIST          # never offered to the judge as an action
    work = {**doc, "origin_lane": "work"}
    assert p.validate_request(work, NOW) == (False, "never:work_lane")
    mission = {**doc, "request_id": "msn_" + "0" * 32, "why_ref": "mission:x"}
    assert p.validate_request(mission, NOW)[1] in ("not_allowlisted", "schema:v")


def test_the_script_only_reads_and_writes_the_one_reminder_and_never_asks_for_access():
    _executor, _p, _log, r, _ = mods()
    s = r.SCRIPT
    for forbidden in ("requestAccess", "requestFullAccess", "removeReminder", "removeCalendar", "saveCalendar",
                      "predicateFor", "fetchReminders"):
        assert forbidden not in s
    assert s.count("saveReminderCommitError") == 1 and "calendarItemWithIdentifier" in s


def test_hands_config_refuses_a_non_boolean_switch(tmp_path):
    executor, *_ = mods()
    data = configure(tmp_path / "hands")
    raw = json.loads((data / "hands.json").read_text())
    raw["reminders"] = "true"
    (data / "hands.json").write_text(json.dumps(raw))
    with pytest.raises(executor.ConfigError):
        executor.load_config(data)
