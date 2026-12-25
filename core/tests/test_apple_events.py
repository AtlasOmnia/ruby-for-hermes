"""Issue #39: the built-in Apple Calendar and Reminders reader (``ruby.collectors.apple_events``).

Recorded-shape script output with invented data goes through the real parser and the real collectors; a stand-in
``osascript`` program prints it (no EventKit, no real calendar). The script's own logic runs in JavaScript against a
stub of the EventKit objects. Nothing here asks macOS for access or reads a real event or reminder.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from collector_helpers import FakeAlmanac
from ruby.collectors import almanac, apple_events, calendar, config, reminders, travel

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 10, 20, 8, 0, tzinfo=NY)
LANES = {"lanes": {"Home Example": "personal", "Work Example": "work"}}
posix = pytest.mark.skipif(os.name == "nt", reason="the stand-in osascript is a POSIX script")


def pair(dt: datetime) -> list:
    return [int(dt.timestamp()), int(dt.utcoffset().total_seconds())]


def at(day: int, hour: int, minute: int = 0, month: int = 10, zone=NY) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=zone)


def row(eid, start, end, **kw) -> dict:
    out = {"id": eid, "title": kw.pop("title", "Sample"), "start": pair(start), "end": pair(end), "allDay": False,
           "calendar": "Home Example", "account": "iCloud", "location": "", "recurring": False, "status": 1,
           "timeZone": "America/New_York"}
    out.update(kw)
    return out


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(apple_events, "sys", SimpleNamespace(platform="darwin"))


def fake_osascript(tmp_path: Path, doc, sleep: float = 0.0, raw: str | None = None) -> tuple[Path, Path]:
    """A stand-in for /usr/bin/osascript: records its argv and stdin, waits ``sleep`` s, prints ``doc``."""
    log, out = tmp_path / "osascript.log", tmp_path / "osascript.out"
    out.write_text(raw if raw is not None else json.dumps(doc))
    exe = tmp_path / "osascript"
    exe.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n"
                   f"src = sys.stdin.read()\n"
                   f"open({str(log)!r}, 'a').write(json.dumps({{'argv': sys.argv[1:], 'script': src, "
                   f"'tz': os.environ.get('TZ')}}) + '\\n')\n"
                   f"time.sleep({sleep})\nsys.stdout.write(open({str(out)!r}).read())\n")
    exe.chmod(0o755)
    return exe, log


def sub(tmp_path: Path, name: str) -> Path:
    (tmp_path / name).mkdir()
    return tmp_path / name


def calls(log: Path) -> list:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def builtin(tmp_path, doc, **kw):
    exe, log = fake_osascript(tmp_path, doc, **kw)
    return apple_events.make_runner(osascript=str(exe)), log


def collect(tmp_path, rows, cfg=None):
    run, log = builtin(tmp_path, {"ok": True, "events": rows})
    res = calendar.collect({**LANES, "horizon_h": 24 * 30, **(cfg or {})}, NOW, almanac=run)
    return res, log


# ---------------------------------------------------------------- events: repeating, moved, cancelled, all-day, zones

@posix
def test_repeating_event_every_date_across_the_clock_change(tmp_path, mac):
    weekly = [row("SER-1", at(d, 9, month=m), at(d, 9, 30, month=m), recurring=True, title="Weekly sync")
              for m, d in ((10, 22), (10, 29), (11, 5), (11, 12))]   # US clocks go back on 1 Nov 2026
    res, log = collect(tmp_path, weekly)
    assert res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 4}
    assert [r["start"] for r in res.records] == ["2026-10-22T09:00:00-04:00", "2026-10-29T09:00:00-04:00",
                                                 "2026-11-05T09:00:00-05:00", "2026-11-12T09:00:00-05:00"]
    assert len({r["ref"] for r in res.records}) == 4 and all(r["recurring"] for r in res.records)
    req = json.loads(calls(log)[0]["argv"][-1])
    start, end = calendar.window(NOW, 24 * 30)
    assert req == {"op": "find", "start": datetime.fromisoformat(start).timestamp(),
                   "end": datetime.fromisoformat(end).timestamp()}
    assert calls(log)[0]["script"] == apple_events.SCRIPT and calls(log)[0]["argv"][:3] == ["-l", "JavaScript", "-"]
    assert calls(log)[0]["tz"] is None     # this Mac's own zone, as Almanac writes times: the same ids either way


@posix
def test_moved_occurrence_keeps_its_new_time_and_the_almanac_identity(tmp_path, mac):
    rows = [row("SER-2", at(22, 9), at(22, 10), recurring=True),
            row("SER-2", at(29, 14), at(29, 15), recurring=True),     # this week's meeting moved to the afternoon
            row("SER-2", at(5, 9, month=11), at(5, 10, month=11), recurring=True)]
    res, _ = collect(tmp_path, rows)
    moved = [r for r in res.records if r["start"].startswith("2026-10-29")]
    assert [r["start"] for r in moved] == ["2026-10-29T14:00:00-04:00"]
    assert moved[0]["occurrence"] == "2026-10-29T14:00:00-04:00"     # Almanac's occurrence: the start as it is now
    assert moved[0]["ref"] == calendar.event_ref("SER-2", "2026-10-29T14:00:00-04:00")


@posix
def test_cancelled_dates_and_cancelled_events_are_not_busy_time(tmp_path, mac):
    rows = [row("SER-3", at(22, 11), at(22, 12), recurring=True),
            # 29 Oct was cancelled from the series: EventKit leaves that date out, and nothing is made up for it
            row("SER-3", at(5, 11, month=11), at(5, 12, month=11), recurring=True),
            row("ONE-1", at(23, 15), at(23, 16), status=3, title="Called off"),
            row("ONE-2", at(23, 17), at(23, 18), status=2, title="Maybe")]
    res, _ = collect(tmp_path, rows)
    assert [(r["event_id"], r["start"][:10]) for r in res.records] == [
        ("SER-3", "2026-10-22"), ("ONE-2", "2026-10-23"), ("SER-3", "2026-11-05")]
    assert "Called off" not in json.dumps(res.records)


@posix
def test_all_day_events_keep_their_days_including_over_the_clock_change(tmp_path, mac):
    rows = [row("DAY-1", at(23, 0), at(23, 23, 59).replace(second=59), allDay=True, timeZone=""),
            row("DAY-2", at(26, 0), at(28, 23, 59).replace(second=59), allDay=True, timeZone=""),
            row("DAY-3", at(31, 0), at(1, 23, 59, month=11).replace(second=59), allDay=True, timeZone=""),
            row("DAY-4", at(2, 0, month=11), at(3, 0, month=11), allDay=True, timeZone="")]   # end at midnight
    res, _ = collect(tmp_path, rows)
    days = {r["event_id"]: (r["start_date"], r["end_date"], r["busy"]) for r in res.records}
    assert days == {"DAY-1": ("2026-10-23", "2026-10-23", False), "DAY-2": ("2026-10-26", "2026-10-28", False),
                    "DAY-3": ("2026-10-31", "2026-11-01", False), "DAY-4": ("2026-11-02", "2026-11-02", False)}
    assert {r["all_day"] for r in res.records} == {True}


@posix
def test_an_event_set_in_another_time_zone_is_read_at_its_real_time(tmp_path, mac):
    london = row("TZ-1", at(4, 9, month=11, zone=ZoneInfo("Europe/London")),
                 at(4, 10, month=11, zone=ZoneInfo("Europe/London")), timeZone="Europe/London")
    london["start"][1] = london["end"][1] = -18000     # the script writes times in this Mac's own zone (New York)
    run, _ = builtin(tmp_path, {"ok": True, "events": [london]})
    doc = run({"op": "find", "start": "2026-11-04T00:00:00-05:00", "end": "2026-11-05T00:00:00-05:00"}, 5)
    assert doc["events"][0]["start"] == "2026-11-04T04:00:00-05:00" and doc["events"][0]["timeZone"] == "Europe/London"


# ---------------------------------------------------------------- switching readers: same identity, nothing new

def almanac_event(r: dict) -> dict:
    """What Almanac's bridge writes for the same EventKit event (Almanac HermesCommand.json)."""
    out = {"id": r["id"], "occurrence": apple_events.iso(r["start"]), "title": r["title"],
           "start": apple_events.iso(r["start"]), "end": apple_events.iso(r["end"]), "allDay": r["allDay"],
           "calendar": r["calendar"], "calendarId": "CAL-1", "color": "#3B82F6", "account": r["account"],
           "editable": True, "recurring": r["recurring"], "attachments": 0}
    if r["timeZone"]:
        out["timeZone"] = r["timeZone"]
    if r["allDay"]:
        out["startDate"], out["endDate"] = apple_events.iso(r["start"])[:10], apple_events.iso(r["end"])[:10]
    if r["location"]:
        out["location"] = r["location"]
    return out


@posix
def test_switching_from_almanac_keeps_every_event_and_reminder_identity(tmp_path, mac):
    rows = [row("SER-1", at(22, 9), at(22, 9, 30), recurring=True, location="Sample Hall"),
            row("SER-1", at(5, 9, month=11), at(5, 9, 30, month=11), recurring=True, location="Sample Hall"),
            row("DAY-1", at(23, 0), at(23, 23, 59).replace(second=59), allDay=True, timeZone=""),
            row("WRK-1", at(21, 13), at(21, 14), calendar="Work Example", account="Exchange")]
    (tmp_path / "alm").mkdir()
    (tmp_path / "alm" / "find.json").write_text(json.dumps({"ok": True, "events": [almanac_event(r) for r in rows]}))
    old = calendar.collect({**LANES, "horizon_h": 24 * 30}, NOW, almanac=almanac.make_runner(json_dir=tmp_path / "alm"))
    new, _ = collect(tmp_path, rows)
    assert old.records and new.records == old.records

    due = [{"id": "REM-1", "title": "Return library book", "list": "Home Example", "completed": False,
            "due": pair(at(21, 0)), "dueHasTime": False},
           {"id": "REM-2", "title": "Call the plumber", "list": "Home Example", "completed": False,
            "due": pair(at(20, 17)), "dueHasTime": True}]
    shaped = [{"id": "REM-2", "title": "Call the plumber", "list": "Home Example", "due": "2026-10-20T17:00:00-04:00",
               "dueHasTime": True, "notes": "private"},
              {"id": "REM-1", "title": "Return library book", "list": "Home Example", "due": "2026-10-21",
               "dueHasTime": False}]
    (tmp_path / "alm" / "reminders.json").write_text(json.dumps({"ok": True, "reminders": shaped, "total": 2}))
    lists = {"lists": {"Home Example": "personal"}}
    old = reminders.collect(lists, NOW, almanac=almanac.make_runner(json_dir=tmp_path / "alm"))
    run, _ = builtin(tmp_path / "alm", {"ok": True, "reminders": due})
    new = reminders.collect(lists, NOW, almanac=run)
    assert [r["ref"] for r in new.records] == ["reminder:REM-2", "reminder:REM-1"] and new.records == old.records


# ---------------------------------------------------------------- permission, nothing there, slow, bad output

@posix
@pytest.mark.parametrize("status,state", [(0, "not_asked"), (1, "restricted"), (2, "denied"), (4, "add_only")])
def test_missing_permission_is_never_an_empty_day(tmp_path, mac, status, state):
    run, _ = builtin(tmp_path, {"ok": False, "code": "no_access", "status": status})
    for res in (calendar.collect(LANES, NOW, almanac=run), reminders.collect({}, NOW, almanac=run)):
        assert res.records == [] and res.coverage["ok"] is False and res.coverage["error"] == "no_access"
    with pytest.raises(almanac.AlmanacError) as exc:
        run({"op": "reminders"}, 5)
    assert exc.value.code == "no_access" and state in exc.value.message
    empty, _ = builtin(sub(tmp_path, "empty"), {"ok": True, "events": []})
    res = calendar.collect(LANES, NOW, almanac=empty)
    assert res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 0}


@posix
def test_a_slow_calendar_is_cut_off_at_the_time_limit(tmp_path, mac):
    run, _ = builtin(tmp_path, {"ok": True, "events": []}, sleep=30)
    started = time.monotonic()
    res = calendar.collect({**LANES, "timeout_s": 1}, NOW, almanac=run)
    assert res.coverage["error"] == "timeout" and res.records == [] and time.monotonic() - started < 10
    late, _ = builtin(sub(tmp_path, "late"), {"ok": False, "code": "timeout"})   # Reminders' own wait ran out
    assert reminders.collect({}, NOW, almanac=late).coverage["error"] == "timeout"


@posix
def test_window_cap_and_bad_output_never_look_like_success(tmp_path, mac):
    run, log = builtin(tmp_path, {"ok": True, "events": []})
    with pytest.raises(almanac.AlmanacError) as exc:
        run({"op": "find", "start": "2026-01-01T00:00:00-05:00", "end": "2030-01-02T00:00:00-05:00"}, 5)
    assert exc.value.code == "bad_request" and not calls(log)
    for i, (raw, code) in enumerate((("not json", "could_not_read"), ('{"ok": true, "events": [{"id": 1}]}', "bad_result"),
                                     ('{"ok": true}', "bad_result"), ('{"ok": false, "code": "anything"}', "could_not_read"),
                                     (" " * (almanac.MAX_RESULT_BYTES + 1), "too_large"))):
        bad, _ = builtin(sub(tmp_path, f"bad{i}"), None, raw=raw)
        res = calendar.collect(LANES, NOW, almanac=bad)
        assert res.coverage["ok"] is False and res.coverage["error"] == code, raw[:40]


@posix
def test_reminders_shape_order_limit_and_no_notes(tmp_path, mac):
    rows = [{"id": "R-%d" % i, "title": "Task %d" % i, "list": "Home Example", "completed": False,
             "due": pair(at(21, 9 + i)), "dueHasTime": True, "notes": "never read"} for i in range(3)]
    rows += [{"id": "R-done", "title": "Done", "list": "Home Example", "completed": True, "due": pair(at(20, 9)),
              "dueHasTime": True},
             {"id": "R-none", "title": "Someday", "list": "Home Example", "completed": False, "due": None,
              "dueHasTime": False}]
    run, _ = builtin(tmp_path, {"ok": True, "reminders": list(reversed(rows))})
    doc = run({"op": "reminders", "limit": 2}, 5)
    assert [r["id"] for r in doc["reminders"]] == ["R-0", "R-1"] and doc["total"] == 4
    assert "notes" not in json.dumps(doc) and "completed" not in json.dumps(doc)
    res = reminders.collect({"lists": {"Home Example": "personal"}}, NOW, almanac=run)
    assert [r["title"] for r in res.records] == ["Task 0", "Task 1", "Task 2"]


# ---------------------------------------------------------------- read only, by construction

def test_the_reader_script_has_no_write_or_request_call():
    words = set(re.findall(r"[A-Za-z_]+", apple_events.SCRIPT))
    bad = {w for w in words if re.match(r"(?i)(save|remove|commit|delete|reset|request|refresh|write)", w)}
    assert bad == set(), bad
    as_argument = r"[(,]\s*(null|undefined)\s*[,)]"      # an Objective-C argument: NSNull, not nil
    assert not re.search(as_argument, apple_events.SCRIPT + apple_events.SETUP_SCRIPT)
    setup_words = set(re.findall(r"[A-Za-z_]+", apple_events.SETUP_SCRIPT))
    assert not {w for w in setup_words if re.match(r"(?i)(save|remove|commit|delete|reset)", w)}
    core = Path(apple_events.__file__).resolve().parents[2]
    users = sorted(p.relative_to(core).as_posix() for p in (core / "ruby").rglob("*.py")
                   if re.search(r"\b(request_access|SETUP_SCRIPT)\b", p.read_text(encoding="utf-8")))
    assert users == ["ruby/apple_events_setup.py", "ruby/collectors/apple_events.py"]


def test_requests_only_the_read_ops():
    run = apple_events.make_runner(osascript="/nonexistent")
    for op in ("create_event", "delete_reminder", "complete_reminder", "calendars"):
        with pytest.raises(almanac.AlmanacError) as exc:
            run({"op": op}, 1)
        assert exc.value.code == "refused"


# ---------------------------------------------------------------- the script itself, against EventKit stubs

STUB = r"""
function run(argv) {
  var a = JSON.parse(argv[0]), calls = [];
  var at = function (s, o) { return {timeIntervalSince1970: s, off: o}; };
  var list = function (xs) { return {count: String(xs.length), objectAtIndex: function (i) { return xs[i]; }}; };
  var events = [
    {calendarItemIdentifier: 'E1', title: 'Weekly sync', startDate: at(1792674000, -14400), endDate: at(1792675800, -14400),
     allDay: false, calendar: {title: 'Home Example', source: {title: 'iCloud'}}, location: null, hasRecurrenceRules: true,
     status: '1', timeZone: {name: 'America/New_York'}},
    {calendarItemIdentifier: 'E2', title: 'Holiday', startDate: at(1792728000, -14400), endDate: at(1792814399, -14400),
     allDay: true, calendar: null, location: 'Sample Park', hasRecurrenceRules: false, status: '0', timeZone: null}];
  var rems = [
    {calendarItemIdentifier: 'R1', title: 'Timed', calendar: {title: 'Home Example'}, completed: false,
     dueDateComponents: {hour: '11', sec: 1792681200, off: -14400}},
    {calendarItemIdentifier: 'R2', title: 'Day only', calendar: {title: 'Home Example'}, completed: false,
     dueDateComponents: {hour: '9223372036854775807', sec: 1792641600, off: -14400}},
    {calendarItemIdentifier: 'R3', title: 'Undated', calendar: null, completed: true, dueDateComponents: null}];
  // A JS null reaching Objective-C becomes NSNull, which EventKit rejects (-[NSNull count]); only K.nil is nil.
  var NIL = {isNil: function () { return true; }};
  var nil = function (v) { if (v !== NIL) throw new Error('plain ' + v + ' where nil is needed'); return 'nil'; };
  var store = {
    predicateForEventsWithStartDateEndDateCalendars: function (s, e, c) { calls.push(['range', s.sec, e.sec, nil(c)]); return 'P'; },
    eventsMatchingPredicate: function (p) { calls.push('events'); return list(events); },
    predicateForIncompleteRemindersWithDueDateStartingEndingCalendars: function (a, b, c) { nil(a); nil(b); nil(c); return 'R'; },
    fetchRemindersMatchingPredicateCompletion: function (p, cb) { calls.push('fetch'); if (!a.never) cb(list(rems)); }
  };
  var K = {
    nil: NIL,
    status: function (t) { calls.push('status' + t); return a.status; },
    store: function () { calls.push('store'); return store; },
    date: function (s) { return {sec: s}; },
    zone: {secondsFromGMTForDate: function (d) { return String(d.off); }},
    calendar: {dateFromComponents: function (c) { return at(c.sec, c.off); }},
    unwrap: function (v) { return v; },
    wait: function (seconds, done) { calls.push(['wait', seconds, done()]); }
  };
  return JSON.stringify({out: handle(a.req, K), calls: calls});
}
"""


def stub(req, status=3, **kw):
    p = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-",
                        json.dumps({"req": req, "status": status, **kw})],
                       input=apple_events.SCRIPT + STUB, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


needs_osascript = pytest.mark.skipif(not Path("/usr/bin/osascript").exists(), reason="macOS only")


@needs_osascript
def test_script_never_touches_the_store_without_full_access():
    for status in (0, 1, 2, 4):
        for op in ("find", "reminders"):
            got = stub({"op": op, "start": 1, "end": 2, "wait": 1}, status=status)
            assert got["out"] == {"ok": False, "code": "no_access", "status": status}
            assert got["calls"] == ["status%d" % (0 if op == "find" else 1)]
    assert stub({"op": "travel"})["out"] == {"ok": False, "code": "refused"}
    assert stub({"op": "status"}, status=2)["out"] == {"ok": True, "calendar": 2, "reminders": 2}


@needs_osascript
def test_script_events_through_the_parser():
    got = stub({"op": "find", "start": 1792641600, "end": 1792900800})
    assert got["calls"] == ["status0", "store", ["range", 1792641600, 1792900800, "nil"], "events"]
    rows = got["out"]["events"]
    assert rows[0] == {"id": "E1", "title": "Weekly sync", "start": [1792674000, -14400], "end": [1792675800, -14400],
                       "allDay": False, "calendar": "Home Example", "account": "iCloud", "location": "",
                       "recurring": True, "status": 1, "timeZone": "America/New_York"}
    e1, e2 = (apple_events.event(r) for r in rows)
    assert e1["start"] == "2026-10-22T09:00:00-04:00" and "location" not in e1
    assert (e2["allDay"], e2["startDate"], e2["endDate"], e2["calendar"], e2["location"]) == (
        True, "2026-10-23", "2026-10-23", "", "Sample Park") and "timeZone" not in e2


@needs_osascript
def test_script_reminders_and_its_own_wait():
    got = stub({"op": "reminders", "wait": 7})
    assert got["calls"] == ["status1", "store", "fetch", ["wait", 7, True]]
    r1, r2, r3 = (apple_events.reminder(r) for r in got["out"]["reminders"])
    assert (r1["due"], r1["dueHasTime"]) == ("2026-10-22T11:00:00-04:00", True)
    assert (r2["due"], r2["dueHasTime"]) == ("2026-10-22", False)
    assert "due" not in r3 and r3["completed"] is True and r3["list"] == ""
    never = stub({"op": "reminders", "wait": 2}, never=True)
    assert never["out"] == {"ok": False, "code": "timeout"} and never["calls"][-1] == ["wait", 2, False]


# The real script against real EventKit, predicates only: nothing is fetched, no store is read. It runs only when both
# access answers are already decided, so it can never show a permission prompt.
LIVE_PREDICATES = r"""
function run(argv) {
  ObjC.import('EventKit');
  var K = bind(), seen = {};
  if (K.status(0) === 0 || K.status(1) === 0) return JSON.stringify({skip: 'access not decided yet'});
  var real = K.store();
  K.status = function () { return 3; };
  K.store = function () { return {
    predicateForEventsWithStartDateEndDateCalendars: function (a, b, c) {
      var p = real.predicateForEventsWithStartDateEndDateCalendars(a, b, c); seen.events = ObjC.unwrap(p.className); return p; },
    eventsMatchingPredicate: function () { return $.NSArray.array; },
    predicateForIncompleteRemindersWithDueDateStartingEndingCalendars: function (a, b, c) {
      var p = real.predicateForIncompleteRemindersWithDueDateStartingEndingCalendars(a, b, c), cals = p.valueForKey('calendars');
      seen.reminderCalendars = cals.isNil() ? 'nil' : ObjC.unwrap(cals.className); return p; },
    fetchRemindersMatchingPredicateCompletion: function (p, cb) { cb($.NSArray.array); }
  }; };
  var out = {};
  ['find', 'reminders'].forEach(function (op) {
    try { out[op] = handle({op: op, start: 1792641600, end: 1792728000, wait: 1}, K); }
    catch (e) { out[op] = 'threw ' + String(e).slice(0, 160); }
  });
  return JSON.stringify({seen: seen, out: out});
}
"""


@needs_osascript
def test_real_eventkit_predicates_get_nil_not_nsnull():
    p = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-", "{}"], input=apple_events.SCRIPT + LIVE_PREDICATES,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    if "skip" in got:
        pytest.skip(got["skip"])
    assert got["out"] == {"find": {"ok": True, "events": []}, "reminders": {"ok": True, "reminders": []}}, got
    assert got["seen"] == {"events": "CADEventPredicate", "reminderCalendars": "nil"}, got


@posix
def test_a_crashed_osascript_is_a_named_read_failure(tmp_path, mac):
    exe = tmp_path / "osascript"
    exe.write_text(f"#!{sys.executable}\nimport os, signal, sys\nsys.stdin.read()\nos.kill(os.getpid(), signal.SIGABRT)\n")
    exe.chmod(0o755)
    run = apple_events.make_runner(osascript=str(exe))
    assert subprocess.run([str(exe)], input="", capture_output=True).returncode == -6
    for res in (calendar.collect(LANES, NOW, almanac=run), reminders.collect({}, NOW, almanac=run)):
        assert res.records == [] and res.coverage["ok"] is False and res.coverage["error"] == "could_not_read"
    got = apple_events.read_open_reminders({}, osascript=str(exe))
    assert (got["state"], got["error"], got["items"]) == ("failed", "could_not_read", [])
    assert apple_events.access(osascript=str(exe)) == {"calendar": "unknown", "reminders": "unknown"}


# ---------------------------------------------------------------- choosing the reader; travel keeps its backup

def test_config_choice_and_choose():
    assert "apple_reader" not in config.parse({})
    assert config.parse({"apple_reader": "builtin"})["apple_reader"] == "builtin"
    for bad in ("eventkit", True, None, ""):
        with pytest.raises(config.ConfigError):
            config.parse({"apple_reader": bad})
    alm = FakeAlmanac({})
    assert apple_events.choose(config.parse({}), alm) is alm
    assert apple_events.choose(config.parse({"apple_reader": "almanac"}), alm) is alm
    fixtures = str(Path("/fixtures").absolute())         # with a drive on Windows
    assert apple_events.choose(config.parse({"apple_reader": "builtin", "almanac": {"json_dir": fixtures}}),
                               alm) is alm
    assert apple_events.choose(config.parse({"apple_reader": "builtin"}), alm) is not alm


def test_travel_keeps_the_openstreetmap_backup_with_the_builtin_reader():
    from test_collectors_travel import HOME, Clock, Geo, Route, by_event, cfg, events
    for absent in (None, FakeAlmanac({"travel": almanac.AlmanacError("not_installed")})):
        geo, route = Geo(), Route()
        res = travel.collect(cfg(home_coords=HOME), datetime(2026, 11, 23, 9, tzinfo=NY), events(),
                             almanac=apple_events.make_runner(travel=absent, osascript="/nonexistent"),
                             geocode=geo, route=route, clock=Clock())
        p1 = by_event(res)["EVT-P1"]
        assert p1["source"] == "osrm_estimate" and p1["minutes"] == 21 and route.calls
        assert res.coverage["error"] in ("almanac_unsupported", "almanac_not_installed")


# ---------------------------------------------------------------- the owner's setup command (no real request)

def test_request_access_runs_once_as_its_own_osascript_job(tmp_path, monkeypatch):
    monkeypatch.setattr(apple_events, "sys", SimpleNamespace(platform="darwin"))
    seen = []

    def launchctl(argv, **kw):
        seen.append(argv)
        if argv[1] == "bootstrap":
            import plistlib
            doc = plistlib.loads(Path(argv[3]).read_bytes())
            seen.append(doc)
            Path(doc["ProgramArguments"][-1]).write_text(json.dumps({"ok": True, "calendar": 3, "reminders": 2}))
        return SimpleNamespace(returncode=0)

    got = apple_events.request_access(["reminders", "calendar"], run=launchctl, uid=501, tmp=tmp_path,
                                      sleep=lambda s: None)
    assert got == {"calendar": "allowed", "reminders": "denied"}
    boot, doc, out = seen
    assert boot[:3] == ["/bin/launchctl", "bootstrap", "gui/501"] and out[:2] == ["/bin/launchctl", "bootout"]
    assert out[2] == "gui/501/" + doc["Label"] and doc["Label"].startswith("com.atlasomnia.ruby.apple-access.")
    assert doc["ProgramArguments"][:3] == ["/usr/bin/osascript", "-l", "JavaScript"]
    assert json.loads(doc["ProgramArguments"][4]) == ["calendar", "reminders"] and "KeepAlive" not in doc
    assert list(tmp_path.iterdir()) == []          # script, plist and answer are removed


def test_setup_command_only_explains_without_ask(monkeypatch):
    from ruby import apple_events_setup as S
    monkeypatch.setattr(S, "sys", SimpleNamespace(platform="darwin"))
    asked = []
    doc = S.setup([], False, request=lambda names: asked.append(names))
    assert doc["result"] == "preview" and not asked and "osascript" in doc["explain"]
    doc = S.setup(["reminders"], True, request=lambda names: asked.append(names) or {"reminders": "denied"})
    assert asked == [["reminders"]] and doc["access"] == {"reminders": "denied"}
    assert "System Settings > Privacy & Security > Reminders" in doc["help"][0] and "osascript" in doc["help"][0]


def test_status_names_a_missing_permission_from_the_last_scheduled_check(data_dir):
    from ruby import apple_events_setup as S, store
    config.path(data_dir).write_text(json.dumps({"apple_reader": "builtin", "calendar": {}, "reminders": {}}))
    conn = store.open_store(data_dir)
    cov = {"sources": [{"source": "calendar", "ok": False, "error": "no_access", "n": 0},
                       {"source": "reminders", "ok": True, "error": None, "n": 3}]}
    conn.execute("INSERT INTO ticks (tick_id, started_at, local_date, decision, coverage) VALUES (?, ?, ?, ?, ?)",
                 ("t-1", "2026-10-20T12:00:00+00:00", "2026-10-20", "skipped_source", json.dumps(cov)))
    conn.commit()
    conn.close()
    doc = S.status(data_dir)
    assert doc["reader"] == "builtin"
    assert doc["sources"] == {"calendar": {"enabled": True, "last_check": "no_access"},
                              "reminders": {"enabled": True, "last_check": "ok"}}
    assert len(doc["help"]) == 1 and "Privacy & Security > Calendars" in doc["help"][0]


# ---------------------------------------------------------------- the whole open set, for day plans (issue #37)

@posix
def test_open_set_includes_undated_reminders_and_says_how_complete_it_is(tmp_path, mac):
    from datetime import date
    rows = [{"id": "R-1", "title": "Pay the sample bill", "list": "Home Example", "completed": False,
             "due": pair(at(21, 9)), "dueHasTime": True},
            {"id": "R-2", "title": "Sort the garage", "list": "Home Example", "completed": False, "due": None,
             "dueHasTime": False},
            {"id": "R-3", "title": "Return the form", "list": "Work Example", "completed": False,
             "due": pair(at(22, 0)), "dueHasTime": False},
            {"id": "R-4", "title": "Private list item", "list": "Hidden Example", "completed": False, "due": None,
             "dueHasTime": False},
            {"id": "R-5", "title": "Already done", "list": "Home Example", "completed": True, "due": None,
             "dueHasTime": False}]
    exe, _ = fake_osascript(tmp_path, {"ok": True, "reminders": rows})
    cfg = {"lists": {"Home Example": "personal", "Hidden Example": "ignore"}}
    got = apple_events.read_open_reminders(cfg, osascript=str(exe))
    assert (got["state"], got["windowed"], got["error"], got["total"]) == ("complete", False, None, 3)
    assert [(i["id"], i["lane"], i["due"]) for i in got["items"]] == [
        ("R-1", "personal", at(21, 9)), ("R-3", "work", date(2026, 10, 22)), ("R-2", "personal", None)]
    assert got["items"][0]["due"].utcoffset() is not None and all(i["revision"] for i in got["items"])
    cut = apple_events.read_open_reminders(cfg, osascript=str(exe), limit=2)
    assert (cut["state"], cut["error"], cut["total"], len(cut["items"])) == ("partial", "limit", 3, 2)
    # The check-ins keep today's behaviour: only dated reminders in their window.
    run = apple_events.make_runner(osascript=str(exe))
    assert [r["title"] for r in reminders.collect(cfg, NOW, almanac=run).records] == [
        "Pay the sample bill", "Return the form"]


@posix
@pytest.mark.parametrize("doc,code", [({"ok": False, "code": "no_access", "status": 2}, "no_access"),
                                      ({"ok": False, "code": "timeout"}, "timeout"),
                                      ({"ok": True, "reminders": [{"id": ""}]}, "bad_result")])
def test_open_set_failure_carries_no_items(tmp_path, mac, doc, code):
    exe, _ = fake_osascript(tmp_path, doc)
    got = apple_events.read_open_reminders({}, osascript=str(exe))
    assert got == {"state": "failed", "windowed": False, "error": code, "total": None, "items": []}


@pytest.mark.parametrize("source", ["calendar", "reminders"])
def test_missing_permission_help_prints_the_command_that_asks(source, monkeypatch, capsys):
    """Beta 11.14 review revA2 F2: the help names the setup command with ``--ask``; run as printed, it asks."""
    import re
    import rubyctl
    from ruby import apple_events_setup as S
    text = apple_events.help_text(source)
    command = re.findall(r"`([^`]+)`", text)
    assert command == ["rubyctl.py apple setup --ask"]
    seen = []
    monkeypatch.setattr(S, "setup", lambda sources, ask: seen.append((sources, ask)) or {"result": "asked"})
    monkeypatch.setattr(rubyctl, "_redirected_home", lambda home: None)
    assert command[0].split()[:2] == ["rubyctl.py", "apple"]
    assert rubyctl.apple_main(command[0].split()[2:]) == 0
    assert seen == [([], True)]
