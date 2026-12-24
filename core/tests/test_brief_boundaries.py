"""Brief boundaries: the S14.1 weekday-band WORK rule and the send-refusal path of the morning brief's outlook.

- Off the weekday band (a weekend brief), no business / WORK-lane commitment reaches the brief's outlook: not from
  the brief's own snapshot, not from the 7-day lookahead, not from told commitments; no title, no pointer, no "Plus N
  more" count, no iMessage-only taint, and nothing of theirs is marked as shown (a weekday brief still names them).
- A firewall refusal is logged with its own ``firewall:<code>`` and never re-runs the brief pipeline (model call,
  lookahead, ledger writes) on each tick; a WORK text held off Telegram keeps its label and its retry. Neither marks
  an unsent brief as delivered.

End to end through ``tick.run`` with the real Todoist / calendar collectors over fake transports. Every task, event,
title and chat is invented; nothing touches the network, a real profile or a real data dir.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from conftest import et
from send_helpers import FakeTelegram
from test_brief_outlook import brief, conn_for, last_run, n_shown, prepare
from ruby import planning_dates as md
from ruby import planning_firewall as fw
from ruby import planning_outlook
from ruby.collectors import base
from ruby.collectors import calendar as cal_collector
from ruby.collectors import todoist as td_collector

SAT = et(2026, 12, 19, 9, 0)          # weekend brief slot (weekend 09:00): band "weekend", no WORK lanes
MON = et(2026, 12, 21, 8, 0)          # weekday brief slot (weekday 08:00): band "weekday"
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        "calendar": {"lanes": {"Home": "personal", "Office": "work"}},
        "todoist": {"projects": {"Home": "personal", "Biz": "business"}},
        **{k: {} for k in ("travel", "reminders", "weather", "bills", "mail")}}
WORK_TITLES = ("Synthetic quarterly deck", "Synthetic invoice run", "Synthetic planning review", "Shift swap form")
PERSONAL = "• Synthetic garden prep — due Mon Dec 21 (in 2 days)"


def _task(tid, title, due, project):
    return {"id": tid, "content": title, "description": "", "project_id": project, "due": {"date": due},
            "priority": 1, "deadline": None}


def _event(eid, title, start, calendar):
    end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
    return {"id": eid, "occurrence": start, "title": title, "start": start, "end": end, "allDay": False,
            "calendar": calendar, "recurring": False, "location": ""}


TASKS = [_task("b1", "Synthetic invoice run", "2026-12-22", "p2")]                 # business lane, lookahead only
EVENTS = [_event("w1", "Synthetic planning review", "2026-12-22T10:00:00-05:00", "Office")]   # WORK lane, lookahead


def world(tasks=TASKS, events=EVENTS):
    def http(url, headers, timeout):
        if "/projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}, {"id": "p2", "name": "Biz"}]}
        return 200, {"results": list(tasks)}

    def almanac(req, timeout):
        lo, hi = datetime.fromisoformat(req["start"]), datetime.fromisoformat(req["end"])
        return {"events": [e for e in events if lo <= datetime.fromisoformat(e["start"]) < hi]}

    def empty(source):
        return lambda sec, now, *rest: base.Result([], base.coverage(source, True, None, 0))
    return {"todoist": lambda sec, now: td_collector.collect(sec, now, http=http, env={"TODOIST_API_KEY": "x"}),
            "calendar": lambda sec, now: cal_collector.collect(sec, now, almanac=almanac),
            **{s: empty(s) for s in ("travel", "reminders", "weather", "bills", "mail")}}


def _prepare(data, **kw):
    prepare(data, **kw)
    (data / "collectors.json").write_text(json.dumps(CCFG))


def _told(data, now):
    conn = conn_for(data)
    try:
        md.record(conn, ref="told:deck", owner="owner", kind="deadline", title="Synthetic quarterly deck",
                  due="2026-12-21", now=now, lane="work")
        md.record(conn, ref="told:swap", owner="owner", kind="deadline", title="Shift swap form", due="2026-12-22",
                  now=now, lane="work", protected=True)
        md.record(conn, ref="told:garden", owner="owner", kind="task", title="Synthetic garden prep",
                  due="2026-12-21", now=now)
        conn.commit()
    finally:
        conn.close()


def _q(data, sql, args=()):
    conn = conn_for(data)
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


# ---------------------------------------------------------------- the weekday band rule in the outlook

def test_weekend_brief_carries_no_work_or_business_commitment_and_stays_deliverable(data_dir):
    _prepare(data_dir)
    _told(data_dir, SAT - timedelta(days=1))
    r, tg = brief(SAT, world())                                         # a Telegram-only profile
    row = last_run(data_dir)
    assert (row["outcome"], row["reason"]) == ("sent", None)            # not held as an iMessage-only WORK text
    text = tg.texts()[0]
    assert PERSONAL in text.splitlines()
    for title in WORK_TITLES:                                           # told, snapshot and lookahead: none of them
        assert title not in text
    assert "WORK" not in text and "Plus" not in text                     # no pointer, no count standing in for them
    outlook = json.loads(row["dropped"])["outlook"]
    assert outlook["items"] == 1 and outlook["off_band"] == 4            # counts only
    assert "Synthetic planning review" not in r.rhythm_user()           # the lookahead never reaches the model
    marked = _q(data_dir, "SELECT i.lane, i.title FROM planning_dates_reminders m JOIN planning_dates_items i "
                          "ON i.id = m.item_id")
    assert marked == [{"lane": "personal", "title": "Synthetic garden prep"}]   # marking: the shown line only
    assert n_shown(data_dir) == 1


def test_work_commitments_held_off_a_weekend_brief_are_still_named_in_full_on_a_weekday(data_dir):
    _prepare(data_dir)
    _told(data_dir, SAT - timedelta(days=1))
    brief(SAT, world())
    assert last_run(data_dir)["outcome"] == "sent"
    conn = conn_for(data_dir)
    try:
        open_items = {it["title"]: it for it in md.entries(conn, MON)}
        for title in ("Synthetic quarterly deck", "Synthetic invoice run", "Synthetic planning review"):
            assert open_items[title]["mentions"] == 0                   # never marked: no stage consumed on Saturday
        section = planning_outlook.build(conn, MON, ccfg={}, held_items=lambda c, i, n: set(), item_cap=None,
                                     band="weekday")
    finally:
        conn.close()
    lines = [x.split(" (not re-checked since")[0] for x in section["lines"]]   # Monday's view did not re-collect
    assert "• Synthetic invoice run — due tomorrow (Tue Dec 22)" in lines
    assert "• Synthetic planning review — tomorrow at 10 AM (Tue Dec 22)" in lines
    assert "A WORK item needs you tomorrow — check WORK tasks." in lines
    assert "• Synthetic quarterly deck — due today" in lines
    assert section["work"] is True and section["codes"]["off_band"] == 0


def test_outlook_build_applies_the_band_rule_to_every_source(data_dir):
    conn = conn_for(data_dir)
    try:
        md.record(conn, ref="told:deck", owner="owner", kind="deadline", title="Synthetic quarterly deck",
                  due="2026-12-21", now=SAT, lane="work")
        md.record(conn, ref="told:biz", owner="owner", kind="task", title="Synthetic invoice run", due="2026-12-22",
                  now=SAT, lane="business")
        md.record(conn, ref="told:swap", owner="owner", kind="deadline", title="Shift swap form", due="2026-12-22",
                  now=SAT, lane="work", protected=True)
        md.record(conn, ref="told:garden", owner="owner", kind="task", title="Synthetic garden prep",
                  due="2026-12-21", now=SAT)
        seen = []

        def held(c, items, now):
            seen.extend(it["lane"] for it in items)
            return set()
        for band in ("weekend", "evening", None):                      # every off-band brief, an unknown band too
            seen.clear()
            section = planning_outlook.build(conn, SAT, ccfg={}, held_items=held, item_cap=1, band=band)
            assert section["lines"] == ["This week:", PERSONAL]           # the cap is not spent and no "Plus N more"
            assert section["work"] is False and len(section["shown"]) == 1
            assert section["codes"]["off_band"] == 3 and seen == ["personal"]
            assert planning_outlook.mark(conn, section, SAT, "sent") <= 1
        rows = conn.execute("SELECT i.lane FROM planning_dates_reminders m JOIN planning_dates_items i ON i.id = m.item_id"
                            ).fetchall()
        assert {r[0] for r in rows} == {"personal"}                      # marking: off-band items stay unconsumed
    finally:
        conn.close()


# ---------------------------------------------------------------- refusal logging and retry

def _demo_firewall(data):
    """A strict demo workspace: one Todoist harness seam declared demo (admitted and read), no live source."""
    doc = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
           "todoist": {"base_url": "http://127.0.0.1:8765/", "projects": {"Home": "personal"}},
           "firewall": {"schema": fw.SCHEMA, "environment": "demo", "strict": True, "sources": {"todoist": "demo"}}}
    (data / "collectors.json").write_text(json.dumps(doc))


def test_firewall_refusal_is_logged_with_its_code_and_never_reruns_the_brief_pipeline(data_dir):
    _prepare(data_dir)
    _told(data_dir, SAT - timedelta(days=1))
    _demo_firewall(data_dir)
    posts = 0
    for minutes in (0, 10, 20):                                         # three ticks inside the brief's slot window
        r, tg = brief(SAT + timedelta(minutes=minutes), world([], []))
        posts += len(r.rhythm_posts())
        row = last_run(data_dir)
        assert (row["outcome"], row["reason"]) == ("refused", "send_refused:firewall:non_production_environment")
        assert row["consumed"] == 0 and tg.calls == []                   # not consumed: a fixed config is retried
    assert posts == 0                                                   # no model call while live output is refused
    assert n_shown(data_dir) == 0                                       # nothing marked, no cooldown, no items
    assert _q(data_dir, "SELECT count(*) n FROM rhythm_items")[0]["n"] == 0
    assert _q(data_dir, "SELECT count(*) n FROM send_ledger WHERE surface = 'rhythm'")[0]["n"] == 0
    assert _q(data_dir, "SELECT count(*) n FROM rhythm_runs WHERE outcome IN ('sent', 'unconfirmed')")[0]["n"] == 0


def test_a_work_brief_held_off_telegram_keeps_its_label_and_its_retry(data_dir):
    _prepare(data_dir)
    _told(data_dir, MON - timedelta(days=1))                            # a weekday brief: WORK lines are allowed
    r, tg = brief(MON, world([], []))
    row = last_run(data_dir)
    # #38 part 1 recorded pin edit (issue #38: a WORK item never holds the personal part; left out per item before composition
    # on Telegram; was: the whole brief held as work_imessage_only): the personal part is sent, no WORK title shown
    assert (row["outcome"], row["consumed"]) == ("sent", 1)
    assert len(tg.texts()) == 1 and "garden prep" in tg.texts()[0]
    assert not any(w in tg.texts()[0] or w in r.rhythm_user() for w in WORK_TITLES)
    assert _q(data_dir, "SELECT count(*) n FROM rhythm_items")[0]["n"] == 0
    assert len(r.rhythm_posts()) == 1
