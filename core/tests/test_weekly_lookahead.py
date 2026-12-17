"""The brief's 7-day lookahead really asks Todoist for seven local days (the daily view keeps its own
filter), shows day 7, never day 8, never spills into today, and says so honestly when the list was capped or paged out.

The real Todoist collector over a synthetic HTTP transport that honours the asked filter the way Todoist's
``next N days`` does (N counts today). Every task is invented; nothing touches the network or a real profile.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, timedelta

from test_brief_outlook import MON, _task, brief, conn_for, prepare
from ruby import planning_dates as md
from ruby import planning_outlook, store
from ruby.collectors import base
from ruby.collectors import config as cconfig
from ruby.collectors import todoist as td

TODAY = MON.date()                                          # Mon Dec 14, brief at 08:00
DAY = {n: (TODAY + timedelta(days=n)).isoformat() for n in range(10)}
TASKS = [_task("t0", "Water the plants", DAY[0]),
         _task("t2", "Renew the parking permit", DAY[2]),
         _task("t7", "Pay the water bill", DAY[7]),
         dict(_task("t7b", "Pick up the cake", DAY[7]), due={"date": DAY[7] + "T18:00:00",
                                                             "datetime": DAY[7] + "T18:00:00-05:00"}),
         _task("t8", "Return the library books", DAY[8])]


class Server:
    """``http(url, headers, timeout)``: projects + ``tasks/filter`` answering only what the filter covers."""

    def __init__(self, tasks, *, endless_pages=False):
        self.tasks, self.endless, self.queries = tasks, endless_pages, []

    def __call__(self, url, headers, timeout):
        if "/projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}]}
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        query = qs["query"][0]
        self.queries.append(query)
        m = re.search(r"next (\d+) days", query)
        last = TODAY + timedelta(days=int(m.group(1)) - 1 if m else 0)
        out = [t for t in self.tasks if date.fromisoformat(t["due"]["date"][:10]) <= last]
        if self.endless:
            page = int((qs.get("cursor") or ["0"])[0])
            return 200, {"results": out[page:page + 1], "next_cursor": str(page + 1)}
        return 200, {"results": out}


def collectors(server):
    def todo(sec, now):
        return td.collect(sec, now, http=server, env={"TODOIST_API_KEY": "x"})

    def empty(source):
        return lambda sec, now, *rest: base.Result([], base.coverage(source, True, None, 0))
    return {"todoist": todo, **{s: empty(s) for s in ("calendar", "travel", "reminders", "weather", "bills", "mail")}}


CCFG = {"schema": "ruby-collectors/v1", "todoist": {"projects": {"Home": "personal"}}}


def test_lookahead_asks_todoist_for_seven_local_days_and_the_daily_view_keeps_its_filter():
    cfg = cconfig.parse(CCFG)
    srv = Server(TASKS)
    daily = td.collect(cfg["todoist"], MON, http=srv, env={"TODOIST_API_KEY": "x"})
    assert srv.queries == [td.QUERY] == ["overdue | today | next 3 days"]          # daily view: unchanged
    assert sorted(r["title"] for r in daily.records) == ["Renew the parking permit", "Water the plants"]
    srv.queries.clear()
    sec = planning_outlook.lookahead_config(cfg, now=MON)["todoist"]
    week = td.collect(sec, MON, http=srv, env={"TODOIST_API_KEY": "x"})
    assert srv.queries == ["overdue | today | next 8 days"]                         # today + 7 local days
    titles = {r["title"]: r for r in week.records}
    assert "Pay the water bill" in titles and "Pick up the cake" in titles       # day 7, all day long
    assert "Return the library books" not in titles                               # day 8: outside
    assert week.coverage == {"source": "todoist", "ok": True, "error": None, "n": 4}
    assert td.server_days(MON, 48) == 2 and td.server_days(MON, sec["horizon_h"]) == 7


def test_brief_this_week_shows_day_seven_not_day_eight_and_nothing_spills_into_today(data_dir):
    prepare(data_dir)
    srv = Server(TASKS)
    r, tg = brief(MON, collectors(srv))
    assert "overdue | today | next 8 days" in srv.queries and td.QUERY in srv.queries
    lines = tg.texts()[0].splitlines()
    week = lines[lines.index("This week:"):]
    assert "• Pay the water bill — due Mon Dec 21 (in 7 days)" in week
    assert "• Pick up the cake — due Mon Dec 21 at 6 PM (in 7 days)" in week
    assert not any("library books" in x for x in lines)                          # day 8 never shown
    assert not any(x.startswith("This week may be incomplete") for x in lines)    # a full 7-day view: no caveat
    assert "Also today:" not in lines and not any("Water the plants" in x for x in week)
    user = r.rhythm_user()
    assert "Water the plants" in user                                            # today stays on the brief's path
    assert "water bill" not in user and "cake" not in user and "library" not in user   # the lookahead never spills


def test_capped_and_paged_out_lookahead_say_so_and_close_nothing(data_dir):
    conn = conn_for(data_dir)
    try:
        cfg = cconfig.parse(CCFG)
        seed = base.record("personal", "todoist", "todoist:gone", store.iso(MON), title="Task gone", due=DAY[1])
        md.observe(conn, {"records": [seed], "coverage": [{"source": "todoist", "ok": True, "error": None, "n": 1}]},
                   MON - timedelta(days=1))
        assert md.get(conn, "todoist:gone")["state"] == "open"
        paged = planning_outlook.lookahead(conn, cfg, MON, collectors=collectors(Server(TASKS, endless_pages=True)))
        assert paged["capped"] == ["todoist"] and paged["ok"] is True
        assert md.get(conn, "todoist:gone")["state"] == "open"                   # a paged-out view proves no absence
        assert planning_outlook._caveat(MON, paged) == "This week may be incomplete: some tasks may be missing."
        full = planning_outlook.lookahead(conn, cfg, MON, collectors=collectors(Server(TASKS)))
        assert full["capped"] == [] and planning_outlook._caveat(MON, full) is None
        assert md.get(conn, "todoist:gone")["state"] == "done"                   # a complete view of tomorrow: gone
        capped = cconfig.parse({**CCFG, "todoist": {**CCFG["todoist"], "limit": 2}})
        look = planning_outlook.lookahead(conn, capped, MON, collectors=collectors(Server(TASKS)))
        assert look["capped"] == ["todoist"]
        assert planning_outlook._caveat(MON, look) == "This week may be incomplete: some tasks may be missing."
    finally:
        conn.close()


def test_a_paged_out_todoist_list_is_reported_not_silently_truncated():
    res = td.collect({"projects": {"Home": "personal"}, "horizon_h": 48}, MON,
                     http=Server(TASKS, endless_pages=True), env={"TODOIST_API_KEY": "x"})
    assert res.coverage == {"source": "todoist", "ok": True, "error": td.INCOMPLETE, "n": 2}
