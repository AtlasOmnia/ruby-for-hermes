"""S16b Day Driver in SHADOW (docs/design/s16-dayplan-contract.md; design §3, §6, §7, §11a). Invented world:
Monday 2026-11-23, a 08:00–09:00 meeting, three tasks (personal, business, work). Shadow sends and changes nothing."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta

import pytest

from child_env import child_env
from conftest import REPO
from dayplan_helpers import (DAYPLAN_SCHEMA_NAME, ET, Routed, World, blocks, cal, events, hm, item, pin_check_in_style,
                             q, run, setup, t, task)
from send_helpers import FakeTelegram

WORK_TITLE = "Quarterly incident binder for the east wing"   # invented WORK-lane text that must never leak


def world(meeting=True):
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"))
    w.add(task(3, "2026-11-23", lane="business", title="Quote follow-up for the office job"))
    w.add(task(9, "2026-11-23", lane="work", title=WORK_TITLE))
    if meeting:
        w.add(cal("standup", "2026-11-23T08:00:00-05:00", end="2026-11-23T09:00:00-05:00", title="Team standup"))
    return w


def plan_doc(*items):
    return {"items": list(items) or [item("todoist:1", 30), item("todoist:3", 45), item("todoist:9", 30)]}


def planned(data_dir, w=None, doc=None, **cfg):
    setup(data_dir, **cfg)
    w = w or world()
    r = Routed(plans=[doc or plan_doc()])
    run(t(8, 0), w, r)
    return w, r


# ---- plan at the brief slot --------------------------------------------------------------------------------------

def test_plan_stored_at_brief_slot_in_shadow_even_with_rhythm_off(data_dir):
    w, r = planned(data_dir)
    assert r.names().count(DAYPLAN_SCHEMA_NAME) == 1
    plans = q(data_dir, "SELECT * FROM day_plans")
    assert len(plans) == 1 and plans[0]["outcome"] == "planned" and plans[0]["mode"] == "shadow"
    assert plans[0]["local_date"] == "2026-11-23" and plans[0]["blocks_planned"] == 3
    assert [b["ref"] for b in blocks(data_dir)] == ["todoist:1", "todoist:3", "todoist:9"]
    assert q(data_dir, "SELECT count(*) n FROM rhythm_runs")[0]["n"] == 0      # rhythm stayed off
    plan_rows = events(data_dir, "plan")
    assert len(plan_rows) == 1 and plan_rows[0]["shadow"] == 1
    assert [b["ref"] for b in json.loads(plan_rows[0]["blocks"])] == ["todoist:1", "todoist:3", "todoist:9"]
    # once per day: later ticks never call the planner again
    run(t(8, 30), w, r)
    run(t(9, 0), w, r)
    assert r.names().count(DAYPLAN_SCHEMA_NAME) == 1
    assert len(q(data_dir, "SELECT * FROM day_plans")) == 1
    assert q(data_dir, "SELECT dayplan_plan FROM ticks WHERE dayplan_plan IS NOT NULL")[0]["dayplan_plan"] == "planned"


def test_no_plan_outside_brief_slot(data_dir):
    setup(data_dir)
    r = Routed(plans=[])
    run(t(9, 0), world(), r)          # brief window 08:00-08:30 missed: never replayed
    run(t(10, 0), world(), r)
    assert DAYPLAN_SCHEMA_NAME not in r.names()
    assert q(data_dir, "SELECT count(*) n FROM day_plans")[0]["n"] == 0


def test_plan_prompt_shows_all_todoist_tasks_and_validates_refs(data_dir):
    w, r = planned(data_dir, doc=plan_doc(item("todoist:1"), item("todoist:999"), item("cal:x")))
    user = r.dayplan_user()
    for ref in ("todoist:1", "todoist:3", "todoist:9"):
        assert f'<record ref="{ref}"' in user
    assert "Team standup" not in user                          # calendar is placement input, not a plan item
    p = q(data_dir, "SELECT * FROM day_plans")[0]
    assert p["items_proposed"] == 3 and p["items_valid"] == 1
    assert [x[1] for x in json.loads(p["rejects"])] == ["ref_not_shown", "ref_not_shown"]


def test_placement_uses_calendar_free_gaps_and_buffers(data_dir):
    planned(data_dir)
    got = [(b["ref"], hm(b["start"]), hm(b["end"])) for b in blocks(data_dir)]
    # meeting 08:00-09:00 + 10 min buffer; 10 min between blocks
    assert got == [("todoist:1", "09:10", "09:40"), ("todoist:3", "09:50", "10:35"), ("todoist:9", "10:45", "11:15")]


def test_placement_without_meeting_reserves_approval_time(data_dir):
    planned(data_dir, w=world(meeting=False))
    assert hm(blocks(data_dir)[0]["start"]) == "08:15"


def test_weekend_plan_has_no_work_lane_records(data_dir):
    setup(data_dir)
    w = World()
    w.add(task(5, "2026-11-28", title="Book the vet visit"))
    w.add(task(3, "2026-11-28", lane="business", title="Quote follow-up for the office job"))
    r = Routed(plans=[{"items": [item("todoist:5"), item("todoist:3")]}])
    run(t(9, 0, day=28), w, r)
    user = r.dayplan_user()
    assert '<record ref="todoist:5"' in user and '<record ref="todoist:3"' not in user
    assert [b["ref"] for b in blocks(data_dir)] == ["todoist:5"]


# ---- would-nudge / would-ask / no-reply / completion / escalation -------------------------------------------------

def test_would_nudge_at_block_start_and_would_ask_at_block_end(data_dir):
    pin_check_in_style(data_dir)                          # legacy wording pinned (quick_replies)
    w, r = planned(data_dir)
    run(t(9, 5), w, r)
    assert events(data_dir, "ping") == []                       # block 1 starts 09:10
    run(t(9, 10), w, r)
    nudges = events(data_dir, "ping", ping_kind="start_nudge")
    assert len(nudges) == 1 and nudges[0]["outcome"] == "would" and nudges[0]["ref"] == "todoist:1"
    assert "Renew library card" in nudges[0]["text"] and "30 min" in nudges[0]["text"]
    run(t(9, 30), w, r)
    assert len(events(data_dir, "ping")) == 1                    # one nudge per block, no end check yet
    run(t(9, 40), w, r)
    checks = events(data_dir, "ping", ping_kind="end_check")
    assert len(checks) == 1 and checks[0]["outcome"] == "would" and checks[0]["ref"] == "todoist:1"
    for reply in ("done", "+30", "later", "tomorrow", "skip"):
        assert reply in checks[0]["text"]


def test_start_nudges_can_be_switched_off(data_dir):
    w, r = planned(data_dir, start_nudges=False)
    run(t(9, 10), w, r)
    run(t(9, 40), w, r)
    assert [e["ping_kind"] for e in events(data_dir, "ping")] == ["end_check"]


def test_no_reply_moves_block_to_next_free_slot_today_only(data_dir):
    w, r = planned(data_dir)
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r)
    moves = events(data_dir, "request", action="calendar.block.move")
    assert len(moves) == 1 and moves[0]["reason"] == "no_reply" and moves[0]["shadow"] == 1
    assert moves[0]["calendar"] == "Ruby"
    b1 = [b for b in blocks(data_dir) if b["ref"] == "todoist:1"][0]
    assert (hm(b1["start"]), hm(b1["end"]), b1["slips"], b1["state"]) == ("11:25", "11:55", 1, "planned")
    assert events(data_dir, "request", action="todoist.reschedule") == []   # never a push on no reply
    assert events(data_dir, "ping", ping_kind="end_check")[0]["ignored_at"] is not None


def test_no_reply_with_no_slot_left_today_leaves_block(data_dir):
    w = world()
    w.add(cal("offsite", "2026-11-23T09:45:00-05:00", end="2026-11-23T18:00:00-05:00", title="Offsite"),
          appears=t(9, 20))
    _, r = planned(data_dir, w=w, doc=plan_doc(item("todoist:1", 30)))
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r)
    b1 = blocks(data_dir)[0]
    assert b1["state"] == "left" and b1["slips"] == 0
    assert events(data_dir, "request", action="calendar.block.move") == []
    assert events(data_dir, "request", action="todoist.reschedule") == []


def test_completion_in_todoist_marks_block_done(data_dir):
    w = world()
    w.rows = [(rec, a, t(9, 30) if rec["ref"] == "todoist:1" else g) for rec, a, g in w.rows]
    _, r = planned(data_dir, w=w)
    run(t(9, 10), w, r)
    run(t(9, 40), w, r)
    b1 = [b for b in blocks(data_dir) if b["ref"] == "todoist:1"][0]
    assert b1["state"] == "done" and b1["done_at"] is not None
    done = events(data_dir, "request", action="calendar.block.complete")
    assert len(done) == 1 and done[0]["title"] == "✓ Renew library card"
    assert events(data_dir, "ping", ping_kind="end_check") == []          # no end check for a finished task


def test_slip_escalation_at_three_asks_shape_and_never_moves_a_fourth_time(data_dir):
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"))
    _, r = planned(data_dir, w=w, doc=plan_doc(item("todoist:1", 20)))
    now = t(8, 0)
    for _ in range(40):                       # tick every 10 min through the day
        now += timedelta(minutes=10)
        run(now, w, r)
    b1 = blocks(data_dir)[0]
    assert b1["slips"] == 3 and b1["state"] == "escalated"
    assert len(events(data_dir, "request", action="calendar.block.move")) == 3
    shapes = events(data_dir, "ping", ping_kind="ask_shape")
    assert len(shapes) == 1
    assert "moved 3 times" in shapes[0]["text"] and "Drop it, shrink it, or pick a fixed time?" in shapes[0]["text"]


def test_meeting_landing_on_future_block_conflict_moves_it_without_a_slip(data_dir):
    w = world()
    w.add(cal("call", "2026-11-23T09:45:00-05:00", end="2026-11-23T10:30:00-05:00", title="Vendor call"),
          appears=t(9, 20))
    _, r = planned(data_dir, w=w)
    run(t(9, 20), w, r)
    mv = events(data_dir, "request", action="calendar.block.move")
    assert [(m["ref"], m["reason"]) for m in mv] == [("todoist:3", "conflict")]
    b3 = [b for b in blocks(data_dir) if b["ref"] == "todoist:3"][0]
    assert b3["slips"] == 0 and hm(b3["start"]) >= "10:40"


# ---- caps in the loop ---------------------------------------------------------------------------------------------

def test_busy_event_in_progress_suppresses_would_ping(data_dir):
    w = world()
    w.add(cal("call", "2026-11-23T09:15:00-05:00", end="2026-11-23T10:00:00-05:00", title="Vendor call"),
          appears=t(9, 12))
    _, r = planned(data_dir, w=w)
    run(t(9, 10), w, r)
    run(t(9, 40), w, r)
    check = q(data_dir, "SELECT * FROM day_events WHERE ping_kind = 'end_check'")
    assert len(check) == 1 and check[0]["outcome"] == "suppressed" and check[0]["reason"] == "busy"
    from ruby import dayplan, store
    conn = store.open_store(data_dir)
    try:
        assert all(row["outcome"] != "suppressed" for row in dayplan.actions_since(conn, 0))
    finally:
        conn.close()


def test_spacing_and_hourly_caps_apply_across_blocks(data_dir):
    w = World()
    for i in (1, 2, 4, 5):
        w.add(task(i, "2026-11-23", title=f"Invented task {i}"))
    doc = {"items": [item(f"todoist:{i}", 10) for i in (1, 2, 4, 5)]}
    _, r = planned(data_dir, w=w, doc=doc, start_nudges=True)
    now = t(8, 0)
    for _ in range(12):
        now += timedelta(minutes=5)
        run(now, w, r)
    would = [e for e in events(data_dir, "ping") if e["outcome"] == "would"]
    times = [hm(e["at"]) for e in would]
    for a, b in zip(would, would[1:]):
        assert (datetime_of(b) - datetime_of(a)) >= timedelta(minutes=20), times
    reasons = {e["reason"] for e in events(data_dir, "ping") if e["outcome"] == "suppressed"}
    assert reasons & {"spacing", "hourly_cap"}


def datetime_of(e):
    from datetime import datetime
    return datetime.fromisoformat(e["at"])


def test_three_ignored_questions_start_backoff(data_dir):
    w = World()
    for i in (1, 2, 4):
        w.add(task(i, "2026-11-23", title=f"Invented task {i}"))
    doc = {"items": [item(f"todoist:{i}", 15) for i in (1, 2, 4)]}
    _, r = planned(data_dir, w=w, doc=doc, start_nudges=False)
    now = t(8, 0)
    for _ in range(30):
        now += timedelta(minutes=10)
        run(now, w, r)
    p = q(data_dir, "SELECT backoff_at, backoff_budget FROM day_plans")[0]
    assert p["backoff_at"] is not None and p["backoff_budget"] == (10 - 3) // 2
    after = [e for e in events(data_dir, "ping") if e["outcome"] == "would" and e["at"] > p["backoff_at"]]
    assert len(after) <= p["backoff_budget"]
    for a, b in zip(after, after[1:]):
        assert datetime_of(b) - datetime_of(a) >= timedelta(minutes=40)


# ---- lanes ----------------------------------------------------------------------------------------------------------

def test_work_block_is_pointer_only_everywhere(data_dir):
    w, r = planned(data_dir)
    now = t(8, 0)
    for _ in range(20):
        now += timedelta(minutes=10)
        run(now, w, r)
    b = [x for x in blocks(data_dir) if x["ref"] == "todoist:9"][0]
    assert b["pointer_only"] == 1 and b["title"] is None and b["why"] is None
    rows = q(data_dir, "SELECT * FROM day_events WHERE ref = 'todoist:9'")
    assert rows
    for row in rows:
        blob = json.dumps(row)
        assert WORK_TITLE not in blob and "incident" not in blob.lower()
        if row["title"] is not None:
            assert row["title"] in ("WORK — focus block", "✓ WORK — focus block")
        if row["title_policy"] is not None:
            assert row["title_policy"] == "pointer_only"
    plan_blocks = json.loads(events(data_dir, "plan")[0]["blocks"])
    assert [x["title_policy"] for x in plan_blocks if x["ref"] == "todoist:9"] == ["pointer_only"]
    nudge = [x for x in rows if x["ping_kind"] == "start_nudge"][0]
    assert nudge["text"].startswith("WORK — focus block")


# ---- modes / safety -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["ask", "act"])
def test_ask_and_act_rejected_in_this_slice(data_dir, mode):
    from ruby import dayplan, store
    from ruby.dayplan import driver
    with pytest.raises(driver.ConfigError):
        dayplan.set_mode(data_dir, mode, by="test", now=t(12))
    with pytest.raises(driver.ConfigError):
        driver.parse_config({"mode": mode})
    raw = json.loads((data_dir / "config.json").read_text()) if (data_dir / "config.json").exists() else {}
    assert (raw.get("dayplan") or {}).get("mode") in (None, "off")


def test_hand_edited_ask_mode_holds_the_tick(data_dir):
    setup(data_dir)
    raw = json.loads((data_dir / "config.json").read_text())
    raw["dayplan"]["mode"] = "act"
    (data_dir / "config.json").write_text(json.dumps(raw))
    rec = run(t(8, 0), world(), Routed())
    assert rec["reason"] == "config_invalid"


def test_mode_off_runs_nothing(data_dir):
    setup(data_dir, dayplan_mode="off")
    r = Routed(plans=[])
    w = world()
    for hh, mm in ((8, 0), (9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r)
    assert DAYPLAN_SCHEMA_NAME not in r.names()
    for table in ("day_plans", "day_blocks", "day_events"):
        assert q(data_dir, f"SELECT count(*) n FROM {table}")[0]["n"] == 0


def test_absent_block_ships_off(data_dir):
    from ruby.dayplan import driver
    assert driver.parse_config(None)["mode"] == "off"
    setup(data_dir, dayplan_mode=None)
    r = Routed(plans=[])
    run(t(8, 0), world(), r)
    assert DAYPLAN_SCHEMA_NAME not in r.names()


def test_shadow_sends_nothing_and_writes_no_executor_or_hands_request(data_dir, tmp_path, monkeypatch):
    hands_q = tmp_path / "hands-queue"
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(hands_q))
    w, r = planned(data_dir)
    tg = FakeTelegram()
    now = t(8, 0)
    for _ in range(60):
        now += timedelta(minutes=10)
        run(now, w, r, tg)
    assert events(data_dir, "ping") and events(data_dir, "request")       # the driver did work …
    assert tg.calls == []                                                   # … but nothing was sent
    assert not hands_q.exists() or not any(hands_q.rglob("*"))
    assert q(data_dir, "SELECT count(*) n FROM proposals")[0]["n"] == 0                # no S10 acting proposal
    home = data_dir.parent
    assert not any(home.rglob("ruby-requests"))
    assert {e["shadow"] for e in events(data_dir)} == {1}


def test_rhythm_brief_text_never_mentions_the_plan_in_shadow(data_dir, monkeypatch):
    from rhythm_helpers import rdoc

    def brief(body):
        return rdoc("brief", [("todoist:1", "Library card renewal is due today.")])
    texts = {}
    for mode in ("off", "shadow"):
        d = data_dir / mode
        d.mkdir()
        setup(d, dayplan_mode=mode, rhythm_mode="live")
        tg = FakeTelegram()
        r = Routed(plans=[plan_doc()] if mode == "shadow" else [], rhythm_doc=brief)
        from dayplan_helpers import FakeClock, ROUTER_CFG
        from ruby import router, tick
        clock = FakeClock()
        rt = router.Router(dict(ROUTER_CFG), transport=r, clock=clock.monotonic, sleep=clock.sleep)
        monkeypatch.setenv("RUBY_DATA", str(d))
        # R6 r3 recorded pin edit: the world without its WORK task -- a brief whose prompt shows WORK content is
        # iMessage-only (owner decision 3, review R2 finding 2) and this harness is Telegram-only
        w = World()
        for rec, _appears, _gone in world().rows:
            if rec.get("lane") != "work":
                w.add(rec)
        tick.run(now=t(8, 0), collectors=w.collectors(), judge_router=rt, clock=clock.monotonic, transport=tg)
        texts[mode] = [x for x in tg.texts() if x.startswith("[R")]
    assert texts["off"] and texts["off"] == texts["shadow"]
    for x in texts["shadow"]:
        assert "plan" not in x.lower() and "block" not in x.lower()


# ---- gym seam ---------------------------------------------------------------------------------------------------------

def test_gym_seam_actions_since_and_record_reply(data_dir):
    from ruby import dayplan, store
    assert dayplan.CONTRACT == "ruby-dayplan/v1"
    w, r = planned(data_dir)
    run(t(9, 10), w, r)
    run(t(9, 40), w, r)
    conn = store.open_store(data_dir)
    try:
        rows = dayplan.actions_since(conn, 0)
        kinds = [x["kind"] for x in rows]
        assert kinds[0] == "plan" and "ping" in kinds
        for key in ("id", "kind", "ping_kind", "block_id", "ref", "text", "action", "target", "calendar", "start",
                    "end", "due", "title", "title_policy", "reason", "blocks", "unplaced", "shadow", "mode", "at"):
            assert key in rows[0]
        last = rows[-1]["id"]
        assert dayplan.actions_since(conn, last) == []
        check = [x for x in rows if x["ping_kind"] == "end_check"][0]
        dayplan.record_reply(conn, action_id=str(check["id"]), reply="tomorrow", now=t(9, 45))
        new = dayplan.actions_since(conn, last)
    finally:
        conn.close()
    acts = [x["action"] for x in new]
    assert acts == ["calendar.block.remove", "todoist.reschedule"]
    assert new[1]["due"] == "2026-11-24" and new[1]["reason"] == "reply"
    b1 = [b for b in blocks(data_dir) if b["ref"] == "todoist:1"][0]
    assert b1["state"] == "pushed" and b1["slips"] == 1


def test_actions_since_works_on_a_read_only_connection(data_dir):
    import sqlite3
    from ruby import dayplan, store
    planned(data_dir)
    conn = sqlite3.connect((data_dir / "ruby.db").as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        assert [r["kind"] for r in dayplan.actions_since(conn, 0)] == ["plan"]
    finally:
        conn.close()


# ---- digest + rubyctl ---------------------------------------------------------------------------------------------------

def test_digest_section_lists_plan_would_pings_moves_and_counts(data_dir):
    from ruby import digest, store
    w, r = planned(data_dir)
    for hh, mm in ((9, 10), (9, 40), (10, 0)):
        run(t(hh, mm), w, r)
    conn = store.open_store(data_dir)
    try:
        plan = digest.compose(conn, t(21, 0), digest.load_config(data_dir))
    finally:
        conn.close()
    lines = [x for x in plan["items"] if x[0] == "dayplan"]
    assert len(lines) == 1
    line = lines[0][4]
    assert line.startswith("[shadow]") and "dayplan 2026-11-23" in line
    assert "09:10" in line and "Renew library card" in line and "WORK — focus block" in line
    assert WORK_TITLE not in line
    assert "nudge" in line and "end-check" in line and "no_reply" in line
    assert "would-pings 2" in line and "moved 1" in line


def test_digest_posts_dayplan_line_once(data_dir):
    from ruby import digest, store
    w, r = planned(data_dir, ruby_mode="shadow")
    run(t(9, 10), w, r)
    tg = FakeTelegram()
    conn = store.open_store(data_dir)
    try:
        digest.run(conn, data_dir, t(21, 0), trigger="manual", transport=tg)
        digest.run(conn, data_dir, t(21, 30), trigger="manual", transport=tg)
        rows = conn.execute("SELECT * FROM digest_items WHERE kind = 'dayplan'").fetchall()
    finally:
        conn.close()
    assert len(rows) == 1 and rows[0]["day_plan_id"] is not None
    assert sum(1 for x in tg.texts() if "dayplan 2026-11-23" in x) == 1


def _ctl(data_dir, *args):
    return subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "dayplan", *args, "--data-dir", str(data_dir)],
                          capture_output=True, text=True,
                          env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(data_dir.parent / "child-home"),
                                         "RUBY_DATA": str(data_dir)},
                                        home=data_dir.parent / "child-home"))


def test_rubyctl_dayplan_status_show_and_set_mode(data_dir):
    planned(data_dir)
    out = _ctl(data_dir, "status")
    assert out.returncode == 0 and "dayplan mode shadow" in out.stdout
    out = _ctl(data_dir, "show", "--date", "2026-11-23")
    assert out.returncode == 0 and "09:10" in out.stdout and "Renew library card" in out.stdout
    assert WORK_TITLE not in out.stdout and "WORK — focus block" in out.stdout
    assert _ctl(data_dir, "set-mode", "off", "--by", "test").returncode == 0
    assert json.loads((data_dir / "config.json").read_text())["dayplan"]["mode"] == "off"
    for mode in ("ask", "act"):
        bad = _ctl(data_dir, "set-mode", mode, "--by", "test")
        assert bad.returncode == 2 and "not available" in (bad.stdout + bad.stderr)
    assert json.loads((data_dir / "config.json").read_text())["dayplan"]["mode"] == "off"


# ---- store -------------------------------------------------------------------------------------------------------------

def test_store_v19_adds_day_tables_forward_only(data_dir):
    from ruby import store
    assert store.SCHEMA_VERSION >= 19   # S16c: v20 on top
    conn = store.open_store(data_dir)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"day_plans", "day_blocks", "day_events"} <= names
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ticks)")}
        assert {"dayplan_plan", "dayplan_pings", "dayplan_suppressed", "dayplan_moves"} <= cols
        cols = {r[1] for r in conn.execute("PRAGMA table_info(digest_items)")}
        assert {"rhythm_run_id", "day_plan_id"} <= cols
    finally:
        conn.close()


def test_store_v19_forward_migration_keeps_v18_digest_rows(tmp_path):
    from ruby import store
    conn = store.connect(tmp_path / "ruby.db")
    for version, sql in enumerate(store.MIGRATIONS[:18], start=1):
        for statement in sql.split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO rhythm_runs(run_id, local_date, slot, day_type, mode, outcome, created_at) "
                 "VALUES ('r1', '2026-11-22', 'brief', 'weekend', 'shadow', 'shadow', 'x')")
    conn.execute("INSERT INTO digest_items(local_date, kind, text, state, created_at, updated_at, rhythm_run_id) "
                 "VALUES ('2026-11-22', 'rhythm', '[shadow] [R1] rhythm brief', 'confirmed', 'x', 'x', 1)")
    assert store.migrate(conn) == store.SCHEMA_VERSION >= 19
    row = conn.execute("SELECT kind, rhythm_run_id, day_plan_id FROM digest_items").fetchone()
    assert tuple(row) == ("rhythm", 1, None)
    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'")}
    assert "export_v1_feedback" in views
    conn.close()


# ---- S16b repair: defects found by the ruby-gym v1.3.0 day split -------------------------------

def test_reply_replan_never_places_into_a_known_meeting(data_dir):
    from ruby import dayplan, store
    w = world()
    w.add(cal("long", "2026-11-23T10:00:00-05:00", end="2026-11-23T12:00:00-05:00", title="Long review"),
          appears=t(9, 20))
    _, r = planned(data_dir, w=w, doc=plan_doc(item("todoist:1", 30)))
    run(t(9, 10), w, r)
    run(t(9, 40), w, r)
    check = events(data_dir, "ping", ping_kind="end_check")[0]
    conn = store.open_store(data_dir)
    try:
        dayplan.record_reply(conn, action_id=str(check["id"]), reply="later", now=t(9, 45))
    finally:
        conn.close()
    mv = events(data_dir, "request", action="calendar.block.move")
    assert len(mv) == 1 and mv[0]["reason"] == "reply"
    assert hm(mv[0]["start"]) >= "12:10"                       # after the meeting + travel buffer


def test_slips_count_per_task_across_days_and_never_a_fourth_move(data_dir):
    w = World()
    w.add(task(1, "2026-11-23", title="Renew library card"))
    setup(data_dir)
    r = Routed(plans=[plan_doc(item("todoist:1", 20)), plan_doc(item("todoist:1", 20))])
    for hh, mm in ((8, 0), (8, 35), (8, 55), (9, 15), (9, 35)):        # Monday: two no-reply moves
        run(t(hh, mm), w, r)
    assert len(events(data_dir, "request", action="calendar.block.move")) == 2
    now = t(8, 0, day=24)                                             # Tuesday: the same task again
    for _ in range(12):
        run(now, w, r)
        now += timedelta(minutes=20)
    moves = events(data_dir, "request", action="calendar.block.move")
    assert len(moves) == 3                                            # one more slip, then the shape question
    tue = [e for e in events(data_dir, "ping") if e["local_date"] == "2026-11-24"]
    assert "ask_shape" in [e["ping_kind"] for e in tue]
    tue_block = [b for b in blocks(data_dir) if b["local_date"] == "2026-11-24"][0]
    assert tue_block["state"] == "escalated" and tue_block["slips"] == 3


def test_meeting_only_in_the_buffer_does_not_move_a_block(data_dir):
    w = world()
    w.add(cal("short", "2026-11-23T10:40:00-05:00", end="2026-11-23T11:00:00-05:00", title="Quick sync"),
          appears=t(9, 20))
    _, r = planned(data_dir, w=w)
    run(t(9, 20), w, r)
    mv = events(data_dir, "request", action="calendar.block.move")
    assert [(m["ref"], m["reason"]) for m in mv] == [("todoist:9", "conflict")]   # 10:45 block really overlaps


def test_conflict_with_no_slot_left_removes_the_block(data_dir):
    """S17 R7: no grantless remove — one conflict question; the shadow reply seam ``remove`` then logs the removes."""
    from ruby import dayplan, store
    w = world()
    w.add(cal("offsite", "2026-11-23T09:45:00-05:00", end="2026-11-23T18:00:00-05:00", title="Offsite"),
          appears=t(9, 20))
    _, r = planned(data_dir, w=w)
    run(t(9, 20), w, r)
    assert events(data_dir, "request", action="calendar.block.remove") == []
    ask = [e for e in events(data_dir, "ping", ping_kind="conflict_ask") if e["outcome"] == "would"]
    assert len(ask) == 1
    conn = store.open_store(data_dir)
    try:
        dayplan.record_reply(conn, action_id=f"ruby-day-{ask[0]['id']}", reply="remove", now=t(9, 22))
        conn.commit()
    finally:
        conn.close()
    rm = events(data_dir, "request", action="calendar.block.remove")
    assert sorted(x["ref"] for x in rm) == ["todoist:3", "todoist:9"] and {x["reason"] for x in rm} == {"conflict"}
    assert {b["ref"]: b["state"] for b in blocks(data_dir)} == {"todoist:1": "planned", "todoist:3": "dropped",
                                                                "todoist:9": "dropped"}
