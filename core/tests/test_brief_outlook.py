"""Morning outlook: persistent commitments, a dedicated 7-day lookahead and coverage gaps in the real morning brief.

End to end through ``tick.run`` -> ``rhythm.maybe_run`` with the unchanged Todoist / calendar collectors (fake HTTP /
fake Almanac), the migrated store, the learn logic's approved rules, the dates ledger and the gaps logic. Every task,
event and title is invented; nothing touches the network, a real profile or a real data dir.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, ROUTER_CFG
from rhythm_helpers import Routed, q, rdoc, setup
from router_helpers import FakeClock
from send_helpers import Boom, FakeTelegram
from ruby import planning_dates as md
from ruby import planning_drafts, planning_gaps, planning_learn, planning_outlook, router, store, tick
from ruby.collectors import base
from ruby.collectors import calendar as cal_collector
from ruby.collectors import todoist as td_collector

MON = et(2026, 12, 14, 8, 0)          # Monday brief slot (weekday 08:00)
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        "calendar": {"lanes": {"Home": "personal"}}, "todoist": {"projects": {"Home": "personal"}},
        **{k: {} for k in ("travel", "reminders", "weather", "bills", "mail")}}


def _task(tid, title, due):
    return {"id": tid, "content": title, "description": "", "project_id": "p1", "due": {"date": due}, "priority": 1,
            "deadline": None}


def _event(eid, title, start):
    end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
    return {"id": eid, "occurrence": start, "title": title, "start": start, "end": end, "allDay": False,
            "calendar": "Home", "recurring": False, "location": "1 Sample Road"}


def world(tasks, events, calls=None):
    """The real Todoist / calendar collectors over fake transports; the fake Almanac honours the asked window."""
    calls = calls if calls is not None else []

    def http(url, headers, timeout):
        if "/projects" in url:
            return 200, {"results": [{"id": "p1", "name": "Home"}]}
        return 200, {"results": list(tasks() if callable(tasks) else tasks)}

    def almanac(req, timeout):
        lo, hi = datetime.fromisoformat(req["start"]), datetime.fromisoformat(req["end"])
        evs = events() if callable(events) else events
        return {"events": [e for e in evs if lo <= datetime.fromisoformat(e["start"]) < hi]}

    def todo(sec, now):
        calls.append(("todoist", sec.get("horizon_h")))
        return td_collector.collect(sec, now, http=http, env={"TODOIST_API_KEY": "x"})

    def cal(sec, now):
        calls.append(("calendar", sec.get("horizon_h")))
        return cal_collector.collect(sec, now, almanac=almanac)

    def empty(source):
        def fn(sec, now, *rest):
            calls.append((source, None))
            return base.Result([], base.coverage(source, True, None, 0))
        return fn
    return {"todoist": todo, "calendar": cal, **{s: empty(s) for s in ("travel", "reminders", "weather", "bills",
                                                                       "mail")}}


def prepare(data, **kw):
    setup(data, **kw)
    (data / "collectors.json").write_text(json.dumps(CCFG))


def brief(now, collectors, items=(), transport=None):
    r = Routed(rhythm_docs=[rdoc("brief", items)])
    clock = FakeClock()
    rt = router.Router(dict(ROUTER_CFG), transport=r, clock=clock.monotonic, sleep=clock.sleep)
    tg = transport if transport is not None else FakeTelegram()
    tick.run(now=now, collectors=collectors, judge_router=rt, clock=clock.monotonic, transport=tg)
    return r, tg


def last_run(data) -> dict:
    return q(data, "SELECT * FROM rhythm_runs WHERE slot = 'brief' ORDER BY id DESC LIMIT 1")[0]


def n_shown(data) -> int:
    return q(data, "SELECT count(*) n FROM sqlite_master WHERE name = 'planning_dates_shown'")[0]["n"] and \
        q(data, "SELECT count(*) n FROM planning_dates_shown")[0]["n"]


def conn_for(data):
    return store.open_store(data)


TASKS = [_task("t1", "Return the drill", "2026-12-14"), _task("t2", "Renew the parking permit", "2026-12-17")]
EVENTS = [_event("e1", "School concert", "2026-12-19T18:00:00-05:00")]
WEEK = ["This week:", "• Renew the parking permit — due Thu Dec 17 (in 3 days)",
        "• School concert — Sat Dec 19 at 6 PM (in 5 days)"]     # Todoist is asked for all 7 days: no caveat


# ---------------------------------------------------------------- the brief

def test_brief_shows_this_week_from_a_dedicated_lookahead_without_spill_into_today(data_dir):
    prepare(data_dir)
    calls = []
    r, tg = brief(MON, world(TASKS, EVENTS, calls), [("todoist:t1", "Return the drill is due today.")])
    assert tg.texts() == ["\n".join(["[R1] Morning brief", "• Return the drill is due today.", *WEEK])]
    user = r.rhythm_user()
    assert "Return the drill" in user                                       # today's input is unchanged ...
    assert "parking permit" not in user and "School concert" not in user   # ... the lookahead never spills into it
    assert ("calendar", planning_outlook.week_end_h(MON)) in calls                                       # same collectors, a 7-day horizon
    assert ("todoist", planning_outlook.week_end_h(MON)) in calls               # Todoist: through the end of local day 7
    assert round(planning_outlook.week_end_h(MON) * 3600) == 184 * 3600 - 1        # Mon 08:00 -> Mon Dec 21 23:59:59
    assert ("calendar", 24) in calls                                       # today's own snapshot keeps its horizon
    assert "Sample Road" not in tg.texts()[0]                              # places never leave through the outlook
    row = last_run(data_dir)
    assert (row["outcome"], row["items_shown"]) == ("sent", 1)
    assert json.loads(row["dropped"])["outlook"]["items"] == 2
    assert n_shown(data_dir) == 2                                          # marked only after the confirmed send


def test_unchanged_this_week_items_stay_explicit_and_compact_after_two_mentions(data_dir):
    prepare(data_dir)
    tasks = [_task("t9", "Pay the water bill", "2026-12-21")]
    texts = []
    for day in range(4):
        _, tg = brief(MON + timedelta(days=day), world(tasks, []))
        texts.append(tg.texts()[0])
    assert "• Pay the water bill — due Mon Dec 21 (in 7 days)" in texts[0]
    for t in texts[1:]:                                       # 2nd, 3rd and 4th unchanged mention: still named
        assert "• Pay the water bill — Mon Dec 21" in t.splitlines()
        assert "already mentioned" not in t
    moved = [_task("t9", "Pay the water bill", "2026-12-19")]  # a change is shown in full again
    _, tg = brief(MON + timedelta(days=4), world(moved, []))
    assert "• Pay the water bill — due tomorrow (Sat Dec 19)" in tg.texts()[0].splitlines()


def test_outlook_is_never_marked_before_a_confirmed_live_delivery(data_dir):
    prepare(data_dir, rhythm_mode="shadow")
    brief(MON, world(TASKS, EVENTS), transport=Boom())
    row = last_run(data_dir)
    assert row["outcome"] == "shadow" and "This week:" in row["text"]
    assert n_shown(data_dir) == 0 and q(data_dir, "SELECT count(*) n FROM planning_dates_reminders")[0]["n"] == 0
    prepare(data_dir)                                                       # now live, but the send is unconfirmed
    brief(MON + timedelta(days=1), world(TASKS, EVENTS), transport=FakeTelegram(responses=[(500, {"ok": False})]))
    assert last_run(data_dir)["outcome"] == "unconfirmed" and n_shown(data_dir) == 0
    _, tg = brief(MON + timedelta(days=2), world(TASKS, EVENTS))            # never marked: still shown in full
    assert "• School concert — Sat Dec 19 at 6 PM (in 3 days)" in tg.texts()[0].splitlines()
    assert last_run(data_dir)["outcome"] == "sent" and n_shown(data_dir) == 2


def _approve(data, correction, params):
    conn = conn_for(data)
    try:
        rid = planning_learn.report(conn, correction, params, MON - timedelta(days=1))["rule_id"]
        planning_learn.approve(conn, rid, planning_learn.show(conn, rid)["digest"], MON - timedelta(days=1),
                           via=planning_learn.OWNER_CLI)
    finally:
        conn.close()


def test_approved_learned_rules_hold_sources_and_cap_items(data_dir):
    prepare(data_dir)
    _approve(data_dir, "unwanted_source", {"source": "todoist"})
    _, tg = brief(MON, world(TASKS, EVENTS))
    lines = tg.texts()[0].splitlines()
    assert "• School concert — Sat Dec 19 at 6 PM (in 5 days)" in lines
    assert not any("parking permit" in x or "Return the drill" in x for x in lines)
    assert json.loads(last_run(data_dir)["dropped"])["outlook"]["held"] == 1


def test_learned_max_items_counts_brief_items_and_this_week_lines(data_dir):
    prepare(data_dir)
    _approve(data_dir, "too_many", {"n": 2})
    events = EVENTS + [_event("e2", "Piano recital", "2026-12-20T15:00:00-05:00")]
    _, tg = brief(MON, world(TASKS, events), [("todoist:t1", "Return the drill is due today.")])
    lines = tg.texts()[0].splitlines()
    assert [x for x in lines if x.startswith("• ")] == ["• Return the drill is due today.",
                                                       "• Renew the parking permit — due Thu Dec 17 (in 3 days)"]
    assert "Plus 2 more this week." in lines


def test_learned_quiet_before_keeps_the_brief_silent(data_dir):
    prepare(data_dir)
    _approve(data_dir, "too_early", {"day_type": "weekday", "hour": 9})
    r, tg = brief(MON, world(TASKS, EVENTS))
    row = last_run(data_dir)
    assert (row["outcome"], row["silent_reason"]) == ("silent", "learned_quiet")
    assert r.rhythm_posts() == [] and tg.calls == [] and n_shown(data_dir) == 0


def test_quiet_dismissed_and_protected_commitments(data_dir, tmp_path, monkeypatch):
    from imsg_helpers import FakeImsg, write_binding
    prepare(data_dir)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"ok": "G1"}})
    conn = conn_for(data_dir)
    try:
        md.record(conn, ref="told:swap", owner="owner", kind="deadline", title="Shift swap form", due="2026-12-17",
                  now=MON, lane="work", protected=True)
        k1 = md.record(conn, ref="told:a", owner="owner", kind="task", title="Book the vet", due="2026-12-16",
                       now=MON)["key"]
        k2 = md.record(conn, ref="told:b", owner="owner", kind="task", title="Fix the gate", due="2026-12-18",
                       now=MON)["key"]
        md.dismiss(conn, k1, MON, scope="date")
        md.quiet(conn, k2, until=MON + timedelta(days=2), now=MON)
    finally:
        conn.close()
    tg = Boom()
    brief(MON, world([], []), transport=tg)
    text = fake.texts()[0]
    assert "A WORK item needs you soon — check WORK tasks." in text.splitlines()
    assert "Shift swap form" not in text and "Book the vet" not in text and "Fix the gate" not in text
    assert tg.calls == []                                                   # protected / WORK content: iMessage only


def test_ledger_only_commitments_via_owner_cli_and_gaps_reach_the_brief(data_dir):
    prepare(data_dir)
    env = {**os.environ, "RUBY_DATA": str(data_dir)}

    def cli(*args):
        p = subprocess.run([sys.executable, "-m", "ruby.planning_commitments", "--now", MON.isoformat(), *args],
                           cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None)
    rc, out = cli("add", "Sign the trip slip", "--due", "2026-12-14")
    assert rc == 0 and out["ok"] and out["created"]
    rc, out = cli("add", "Send the signed lease", "--due", "2026-12-16", "--waiting")
    assert rc == 0 and out["ok"]
    rc, out = cli("add", "Sign the trip slip", "--due", "2026-12-14")         # told again unchanged: one item
    assert rc == 0 and not out["created"]
    rc, out = cli("list")
    assert sorted(i["title"] for i in out["items"]) == ["Send the signed lease", "Sign the trip slip"]
    assert cli("add", "Remind me", "--due", "2026-12-15", "--owner", "ruby")[0] == 2      # argparse refuses it
    conn = conn_for(data_dir)
    try:
        cov = {"sources": [{"source": "mail", "ok": False, "error": "timeout", "n": 0}]}
        planning_gaps.observe_sources(conn, {"coverage": cov}, MON - timedelta(minutes=30), expected=("mail",))
    finally:
        conn.close()
    _, tg = brief(MON, world([], []))
    lines = tg.texts()[0].splitlines()
    assert lines[lines.index("Also today:") + 1] == "• Sign the trip slip — due today"
    assert "• Waiting on: Send the signed lease — due Wed Dec 16 (in 2 days)" in lines
    assert not any("mail failing" in line for line in lines)  # this brief actually rechecked mail
    rc, out = cli("done", "told:sign-the-trip-slip")
    assert rc == 0 and out["state"] == "done"


def test_an_ungrounded_figure_is_withheld_at_the_outlook_boundary(data_dir, monkeypatch):
    from ruby import planning_outlook
    prepare(data_dir)
    monkeypatch.setitem(planning_outlook.TEMPLATES, "task", "• {title} — due in a couple of days, maybe 3")
    _, tg = brief(MON, world(TASKS, EVENTS))
    text = tg.texts()[0]
    assert "parking permit" not in text and "• School concert — Sat Dec 19 at 6 PM (in 5 days)" in text
    assert json.loads(last_run(data_dir)["dropped"])["outlook"]["ungrounded"] == 1
    d = planning_drafts.Draft("t", MON)
    d.source("x", {"at": "2026-12-19T23:30:00+00:00"})
    d.verified("day", "x", "at", "wday")
    d.verified("clock", "x", "at", "clock")
    d.line("{day} at {clock}")
    assert d.render() == "Sat Dec 19 at 6:30 PM"


# ---------------------------------------------------------------- completion is never inferred from a partial view

def _snap(records, *sources, n=None):
    return {"records": records, "coverage": [{"source": s, "ok": True, "error": None,
                                              "n": len([r for r in records if r["source"] == s]) if n is None else n}
                                             for s in sources]}


def _rec(tid, due):
    return base.record("personal", "todoist", f"todoist:{tid}", store.iso(MON), title=f"Task {tid}", due=due)


def test_completion_is_not_inferred_from_short_capped_or_lookahead_windows(data_dir):
    conn = conn_for(data_dir)
    try:
        md.observe(conn, _snap([_rec("a", "2026-12-15T20:00:00-05:00"), _rec("b", "2026-12-14")], "todoist"), MON)
        later = MON + timedelta(hours=1)
        short = {"todoist": {"horizon_h": 24, "limit": 100}}
        assert md.observe(conn, _snap([_rec("b", "2026-12-14")], "todoist"), later, ccfg=short)["closed"] == 0
        assert md.get(conn, "todoist:a")["state"] == "open"               # 36 h ahead: outside a 24 h horizon
        capped = {"todoist": {"horizon_h": 48, "limit": 1}}
        assert md.observe(conn, _snap([_rec("b", "2026-12-14")], "todoist"), later, ccfg=capped)["closed"] == 0
        assert md.get(conn, "todoist:a")["state"] == "open"               # the list hit its limit before Dec 15
        bad = dict(_rec("a", "2026-12-15T20:00:00-05:00"), due="not a date")
        assert md.observe(conn, _snap([bad, _rec("b", "2026-12-14")], "todoist"), later)["closed"] == 0
        assert md.get(conn, "todoist:a")["state"] == "open"               # present with an unreadable due: not gone
        assert md.observe(conn, _snap([_rec("c", "2026-12-19")], "todoist"), later, lookahead=True)["closed"] == 1
        assert md.get(conn, "todoist:a")["state"] == "done"               # a complete view of tomorrow: gone
        assert md.observe(conn, _snap([], "todoist"), later, lookahead=True)["closed"] == 0
        assert md.get(conn, "todoist:c")["state"] == "open"               # Todoist's server filter stops at 2 days
        md.observe(conn, _snap([_rec("d", "2026-12-14")], "todoist"), later, lookahead=True)
        with pytest.raises(md.DatesError):
            md.get(conn, "todoist:d")                                      # the lookahead never writes today
        cal = base.record("personal", "calendar", "cal:x", store.iso(MON), title="Recital", event_id="e9",
                          recurring=False, start="2026-12-19T15:00:00-05:00", all_day=False)
        md.observe(conn, _snap([cal], "calendar"), later, lookahead=True)
        assert md.observe(conn, _snap([], "calendar"), later, lookahead=True)["closed"] == 1    # complete window
        assert md.observe(conn, _snap([], "todoist"), later)["closed"] == 1   # the full default view closes b
        assert md.get(conn, "todoist:b")["state"] == "done" and md.get(conn, "todoist:c")["state"] == "open"
    finally:
        conn.close()
