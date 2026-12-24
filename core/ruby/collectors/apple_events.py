"""Built-in Apple Calendar and Reminders reader (issue #39): read-only, no extra app, macOS only.

One JavaScript for Automation script (:data:`SCRIPT`) run by ``/usr/bin/osascript`` uses Apple's calendar framework
(EventKit) for both calendars and reminders. It answers the same requests as Almanac's bridge (``find`` and
``reminders``) in the same shape, so :mod:`.calendar` and :mod:`.reminders` read it unchanged, and it gives each event
and reminder the identity Almanac gives it (EventKit's ``calendarItemIdentifier``; an occurrence is its start in this
Mac's local time, written the way Almanac writes it). Switching readers therefore keeps the same ``cal:``/``reminder:``
refs and no event looks new.

- Read only: the script calls no save, remove, commit or request function (a test scans it).
- Permission: the script first asks EventKit for the authorization status (this never shows a prompt). Anything but
  full access is ``no_access`` and nothing is read, so a missing permission never looks like an empty day. Only
  :func:`request_access`, run by the owner's own setup command, may ask macOS for access.
- Time limit: the process is killed at the caller's timeout (``timeout``); EventKit expands every occurrence of a
  repeating event in the window (at most four years, EventKit's own limit), leaves out cancelled dates and returns a
  moved date at its new time. Events whose status is cancelled are left out here.
- Travel times are not part of this reader: a ``travel`` request goes to Almanac when it is installed; otherwise it
  fails as unsupported and the travel collector falls back to its OpenStreetMap estimate.
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import base
from .almanac import MAX_RESULT_BYTES, AlmanacError

OSASCRIPT = "/usr/bin/osascript"
READER = "builtin"
MAX_WINDOW_S = 4 * 365 * 86400   # EventKit searches at most four years at a time
EVENT_LIMIT, REMINDER_LIMIT = 2000, 200
# EKAuthorizationStatus: 0 not determined, 1 restricted, 2 denied, 3 full access, 4 write only (add events only).
STATUS = {0: "not_asked", 1: "restricted", 2: "denied", 3: "allowed", 4: "add_only"}
CANCELLED = 3   # EKEventStatusCanceled

# The reader. ``bind`` gives the real EventKit; ``handle`` only uses what it is given, so tests can hand it stubs.
# JXA turns a JavaScript ``null`` passed to an Objective-C parameter into NSNull, not nil, so every "none" argument
# is ``K.nil`` (``$()``, a real nil). Tests refuse a plain null there, and build the real predicates once.
SCRIPT = r"""
function run(argv) {
  ObjC.import('EventKit');
  return JSON.stringify(handle(JSON.parse(argv[0]), bind()));
}

function bind() {
  return {
    nil: $(),
    status: function (type) { return Number($.EKEventStore.authorizationStatusForEntityType(type)); },
    store: function () { return $.EKEventStore.alloc.init; },
    date: function (seconds) { return $.NSDate.dateWithTimeIntervalSince1970(seconds); },
    zone: $.NSTimeZone.localTimeZone,
    calendar: $.NSCalendar.currentCalendar,
    unwrap: function (v) { return ObjC.unwrap(v); },
    wait: function (seconds, done) {
      var limit = $.NSDate.dateWithTimeIntervalSinceNow(seconds);
      while (!done() && $.NSDate.date.compare(limit) < 0) {
        $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.05));
      }
    }
  };
}

var FULL_ACCESS = 3;

function isNil(v) { return v === undefined || v === null || (typeof v.isNil === 'function' && v.isNil()); }
function text(K, v) { if (isNil(v)) return ''; var u = K.unwrap(v); return (u === undefined || u === null) ? '' : String(u); }
function when(K, d) { return [Number(d.timeIntervalSince1970), Number(K.zone.secondsFromGMTForDate(d))]; }
function each(list, fn) { var n = Number(list.count); for (var i = 0; i < n; i++) fn(list.objectAtIndex(i)); }

function handle(req, K) {
  if (req.op === 'status') return {ok: true, calendar: K.status(0), reminders: K.status(1)};
  var type = req.op === 'find' ? 0 : req.op === 'reminders' ? 1 : -1;
  if (type < 0) return {ok: false, code: 'refused'};
  var status = K.status(type);
  if (status !== FULL_ACCESS) return {ok: false, code: 'no_access', status: status};
  var store = K.store();
  return type === 0 ? events(K, store, req) : reminders(K, store, req);
}

function events(K, store, req) {
  var found = store.eventsMatchingPredicate(
    store.predicateForEventsWithStartDateEndDateCalendars(K.date(req.start), K.date(req.end), K.nil));
  var rows = [];
  each(found, function (e) {
    var cal = e.calendar, allDay = e.allDay === true;
    rows.push({id: text(K, e.calendarItemIdentifier), title: text(K, e.title), start: when(K, e.startDate),
               end: when(K, e.endDate), allDay: allDay, calendar: isNil(cal) ? '' : text(K, cal.title),
               account: isNil(cal) || isNil(cal.source) ? '' : text(K, cal.source.title),
               location: text(K, e.location), recurring: e.hasRecurrenceRules === true, status: Number(e.status),
               timeZone: allDay || isNil(e.timeZone) ? '' : text(K, e.timeZone.name)});
  });
  return {ok: true, events: rows};
}

function reminders(K, store, req) {
  var out = null;
  store.fetchRemindersMatchingPredicateCompletion(
    store.predicateForIncompleteRemindersWithDueDateStartingEndingCalendars(K.nil, K.nil, K.nil),
    function (found) {
      var rows = [];
      try {
        if (!isNil(found)) each(found, function (r) {
          var due = r.dueDateComponents, row = {id: text(K, r.calendarItemIdentifier), title: text(K, r.title),
                                               list: isNil(r.calendar) ? '' : text(K, r.calendar.title),
                                               completed: r.completed === true, due: null, dueHasTime: false};
          if (!isNil(due)) {
            var d = K.calendar.dateFromComponents(due);
            if (!isNil(d)) { row.due = when(K, d); row.dueHasTime = Number(due.hour) >= 0 && Number(due.hour) < 24; }
          }
          rows.push(row);
        });
        out = {ok: true, reminders: rows};
      } catch (err) { out = {ok: false, code: 'read_failed'}; }
    });
  K.wait(req.wait, function () { return out !== null; });
  return out === null ? {ok: false, code: 'timeout'} : out;
}
"""

# Setup only (never a scheduled read): asks macOS for full access, once, for the entities named.
SETUP_SCRIPT = r"""
function run(argv) {
  ObjC.import('EventKit');
  var want = JSON.parse(argv[0]), store = $.EKEventStore.alloc.init, out = {ok: true};
  var names = {calendar: 0, reminders: 1};
  want.forEach(function (name) {
    var type = names[name], before = Number($.EKEventStore.authorizationStatusForEntityType(type)), done = false;
    if (before === 0) {
      var cb = function (granted, error) { done = true; };
      var full = type === 0 ? 'requestFullAccessToEventsWithCompletion:' : 'requestFullAccessToRemindersWithCompletion:';
      if (!store.respondsToSelector(full)) store.requestAccessToEntityTypeCompletion(type, cb);   // before macOS 14
      else if (type === 0) store.requestFullAccessToEventsWithCompletion(cb);
      else store.requestFullAccessToRemindersWithCompletion(cb);
      var limit = $.NSDate.dateWithTimeIntervalSinceNow(120);
      while (!done && $.NSDate.date.compare(limit) < 0) {
        $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.1));
      }
    }
    out[name] = Number($.EKEventStore.authorizationStatusForEntityType(type));
  });
  var path = argv[1];
  if (path) $.NSString.alloc.initWithUTF8String(JSON.stringify(out)).writeToFileAtomicallyEncodingError(path, true, 4, $());   // nil: no error out
  return JSON.stringify(out);
}
"""

WHERE = {"calendar": "Calendars", "reminders": "Reminders"}


def help_text(source: str) -> str:
    """Where to turn access on, in plain words (the setup command and status print this)."""
    pane = WHERE.get(source, "Calendars")
    return (f"Open System Settings > Privacy & Security > {pane} and turn on full access for osascript (the Apple "
            f"program Hermes' background service runs under). If it is not listed, run `rubyctl.py apple setup --ask` "
            f"once: macOS then asks for access.")


def choose(cfg: dict | None, almanac_runner):
    """The runner the collectors use: the built-in reader when ``collectors.json`` says ``"apple_reader": "builtin"``,
    otherwise ``almanac_runner`` unchanged. A declared test seam (``almanac.json_dir``) is never swapped for the live
    store. Travel requests still go to ``almanac_runner``."""
    alm = (cfg or {}).get("almanac") or {}
    if (cfg or {}).get("apple_reader") != READER or alm.get("json_dir") is not None:
        return almanac_runner
    return make_runner(travel=almanac_runner)


def _env() -> dict:
    # No TZ: the script writes local times in this Mac's own zone, the way Almanac does, so ids stay the same.
    env = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}
    if os.environ.get("HOME"):
        env["HOME"] = os.environ["HOME"]
    return env


def _script(source: str, request: dict, timeout: float, osascript: str | None) -> dict:
    if sys.platform != "darwin":
        raise AlmanacError("unsupported_platform")
    try:
        p = subprocess.run([osascript or OSASCRIPT, "-l", "JavaScript", "-", json.dumps(request)], input=source,
                           capture_output=True, text=True, timeout=max(1.0, timeout), check=False, env=_env())
    except subprocess.TimeoutExpired as exc:
        raise AlmanacError("timeout") from exc
    except OSError as exc:
        raise AlmanacError("could_not_run") from exc
    if len(p.stdout or "") > MAX_RESULT_BYTES:
        raise AlmanacError("too_large")
    try:
        doc = json.loads(p.stdout)
    except (ValueError, TypeError):
        doc = None
    if p.returncode != 0 or not isinstance(doc, dict) or "ok" not in doc:
        raise AlmanacError("could_not_read")
    return doc


def _seconds(value) -> float:
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return dt.timestamp()


def _local(pair) -> datetime:
    if (not isinstance(pair, list) or len(pair) != 2 or any(type(v) not in (int, float) for v in pair)
            or not -64800 <= pair[1] <= 64800):
        raise ValueError("bad time")
    return datetime.fromtimestamp(int(pair[0] // 1), timezone(timedelta(seconds=int(pair[1]))))


def iso(pair) -> str:
    """``[epoch seconds, offset seconds]`` -> Almanac's ISO 8601 text (whole seconds, ``Z`` at a zero offset)."""
    text = _local(pair).isoformat(timespec="seconds")
    return text[:-6] + "Z" if text.endswith("+00:00") else text


def _days(start: datetime, end: datetime) -> tuple[str, str]:
    """Almanac's first and last day of an all-day event: an end exactly at a later midnight belongs to the day before."""
    first, last = start.date(), end.date()
    if end > start and (end.hour, end.minute, end.second) == (0, 0, 0):
        last -= timedelta(days=1)
    return first.isoformat(), max(first, last).isoformat()


def _str(row: dict, key: str) -> str:
    value = row.get(key, "")
    if not isinstance(value, str):
        raise ValueError(key)
    return value


def event(row: dict) -> dict | None:
    """One script row -> one Almanac-shaped event; ``None`` for a cancelled event."""
    if not isinstance(row, dict) or type(row.get("allDay")) is not bool or type(row.get("status", 0)) is not int:
        raise ValueError("bad event")
    if row.get("status") == CANCELLED:
        return None
    start, end = _local(row["start"]), _local(row["end"])
    if end < start or not _str(row, "id"):
        raise ValueError("bad event")
    out = {"id": row["id"], "occurrence": iso(row["start"]), "title": _str(row, "title"), "start": iso(row["start"]),
           "end": iso(row["end"]), "allDay": row["allDay"], "calendar": _str(row, "calendar"),
           "account": _str(row, "account"), "recurring": row.get("recurring") is True}
    if _str(row, "timeZone"):
        out["timeZone"] = row["timeZone"]
    if row["allDay"]:
        out["startDate"], out["endDate"] = _days(start, end)
    if _str(row, "location"):
        out["location"] = row["location"]
    return out


def reminder(row: dict) -> dict:
    """One script row -> one Almanac-shaped reminder (no notes)."""
    if not isinstance(row, dict) or not _str(row, "id") or type(row.get("dueHasTime")) is not bool:
        raise ValueError("bad reminder")
    out = {"id": row["id"], "title": _str(row, "title"), "list": _str(row, "list")}
    if row.get("completed") is True:
        out["completed"] = True
    if row.get("due") is not None:
        text = iso(row["due"])
        out["due"], out["dueHasTime"] = (text if row["dueHasTime"] else text[:10]), row["dueHasTime"]
    return out


def _failure(doc: dict) -> AlmanacError:
    code = doc.get("code")
    if code == "no_access":
        status = STATUS.get(doc.get("status"), "unknown")
        return AlmanacError("no_access", f"macOS access: {status}")
    return AlmanacError(code if code in ("timeout", "refused", "read_failed") else "could_not_read")


def _open_reminders(timeout: float, osascript: str | None, clock) -> list[dict]:
    """Every open reminder in every list, dated or not, sorted as Almanac sorts them (raises AlmanacError)."""
    started = clock()
    doc = _script(SCRIPT, {"op": "reminders", "wait": max(0.5, timeout - 1.0)}, timeout, osascript)
    if doc.get("ok") is not True:
        raise _failure(doc)
    try:
        pairs = [(r.get("due"), reminder(r)) for r in doc["reminders"]]
    except (KeyError, TypeError, ValueError, OverflowError, OSError, AttributeError):
        raise AlmanacError("bad_result") from None
    if clock() - started > timeout:
        raise AlmanacError("timeout")
    pairs.sort(key=lambda p: (p[0] is None, p[0][0] if p[0] is not None else 0, p[1]["id"]))  # as Almanac
    return [r for _, r in pairs if not r.get("completed")]


def make_runner(*, travel=None, osascript: str | None = None, clock=time.monotonic):
    """Return ``runner(request, timeout) -> dict`` answering ``find`` and ``reminders`` like Almanac (raises
    :class:`AlmanacError`). ``travel`` requests go to the ``travel`` runner (Almanac), or fail as unsupported."""

    def run(request: dict, timeout: float) -> dict:
        op = request.get("op")
        if op == "travel":
            if travel is None:
                raise AlmanacError("unsupported", "unknown op")
            return travel(request, timeout)
        if op == "find":
            try:
                start, end = _seconds(request["start"]), _seconds(request["end"])
            except (KeyError, TypeError, ValueError):
                raise AlmanacError("bad_request") from None
            if not 0 < end - start <= MAX_WINDOW_S:
                raise AlmanacError("bad_request", "Search at most four years at a time.")
            doc = _script(SCRIPT, {"op": "find", "start": start, "end": end}, timeout, osascript)
            if doc.get("ok") is not True:
                raise _failure(doc)
            try:
                rows = [e for e in (event(r) for r in doc["events"]) if e is not None]
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                raise AlmanacError("bad_result") from None
            rows.sort(key=lambda e: (_seconds(e["start"]), e["id"]))
            limit = min(max(int(request.get("limit", 25)), 1), EVENT_LIMIT)
            return {"ok": True, "events": rows[:limit], "total": len(rows), "truncated": len(rows) > limit}
        if op == "reminders":
            rows = _open_reminders(timeout, osascript, clock)
            limit = min(max(int(request.get("limit", 50)), 1), REMINDER_LIMIT)
            return {"ok": True, "reminders": rows[:limit], "total": len(rows)}
        raise AlmanacError("refused", "Ruby only sends read-only requests.")

    return run


# What the built-in Reminders reader can vouch for (names of ``ruby.task_contract.TaskCapabilities``, lane-seams).
# Not ``finished_status``: it reads open reminders only, so a missing one is not evidence it was finished.
REMINDER_CAPABILITIES = ("read_open", "stable_ids", "titles", "privacy", "read_outcome", "due_dates",
                         "complete_open_set")
OPEN_SET_LIMIT = 1000


def read_open_reminders(cfg: dict | None = None, *, timeout: float = 35.0, limit: int = OPEN_SET_LIMIT,
                        osascript: str | None = None, clock=time.monotonic) -> dict:
    """ALL open reminders, with or without a due date, and an honest outcome (for day plans, issue #37).

    Separate from the check-in collector (:mod:`.reminders`), which keeps reading only dated reminders in its window.
    Returns plain data an adapter turns into ``task_contract.TaskRead``::

        {"state": "complete" | "partial" | "failed", "windowed": False, "error": code | None, "total": n,
         "items": [{"id", "title", "list", "lane", "due": date | aware datetime | None, "revision"}]}

    ``complete`` = every open reminder in every list was read (no window, nothing cut). ``partial`` = more than
    ``limit`` open reminders: the first ``limit`` (earliest due first, undated last) are returned. ``failed`` = no
    permission, a timeout or unreadable output; no items. Lists mapped to ``ignore`` in ``cfg["lists"]`` are outside
    the scope and left out (their count is not reported). Read only; never asks macOS for access."""
    cfg = cfg or {}
    try:
        rows = _open_reminders(float(timeout), osascript, clock)
    except AlmanacError as exc:
        return {"state": "failed", "windowed": False, "error": exc.code, "total": None, "items": []}
    items = []
    for r in rows:
        lane = base.resolve_lane([r["list"]], cfg.get("lists", {}), cfg.get("unmapped_lane", base.STRICT_LANE))
        if lane == base.IGNORE:
            continue
        due = r.get("due")
        if due is not None:
            due = datetime.fromisoformat(due.replace("Z", "+00:00")) if r["dueHasTime"] else date.fromisoformat(due)
        digest = hashlib.sha256(json.dumps([r["title"], r["list"], r.get("due"), r.get("dueHasTime")]).encode())
        items.append({"id": r["id"], "title": r["title"], "list": r["list"], "lane": lane, "due": due,
                      "revision": digest.hexdigest()[:16]})
    cut = len(items) > limit
    return {"state": "partial" if cut else "complete", "windowed": False, "error": "limit" if cut else None,
            "total": len(items), "items": items[:limit]}


def access(osascript: str | None = None, timeout: float = 15.0) -> dict:
    """``{"calendar": state, "reminders": state}`` for the program running this check (status probe only, no prompt).
    States: :data:`STATUS` values, ``unknown`` when the check itself failed."""
    try:
        doc = _script(SCRIPT, {"op": "status"}, timeout, osascript)
    except AlmanacError:
        doc = {}
    return {k: STATUS.get(doc.get(k), "unknown") for k in ("calendar", "reminders")}


def request_access(sources, *, osascript: str | None = None, run=subprocess.run, timeout: float = 150.0,
                   clock=time.monotonic, sleep=time.sleep, uid=None, tmp=None) -> dict:
    """The owner's setup command: ask macOS for Calendar and/or Reminders access, once, and return the states.

    Hermes' background service on a Mac runs under ``/usr/bin/osascript`` (a launchd job), and macOS gives the
    permission to that program. So the request runs the same way: a one-off launchd job whose program is
    ``osascript`` (loaded, waited for and removed; never installed in ~/Library/LaunchAgents). A source macOS has
    already answered for is not asked again; macOS shows nothing then."""
    names = [s for s in ("calendar", "reminders") if s in sources]
    if sys.platform != "darwin" or not names:
        return {s: "unknown" for s in names}
    uid = os.getuid() if uid is None else uid
    label = "com.atlasomnia.ruby.apple-access." + uuid.uuid4().hex[:12]
    folder = Path(tempfile.mkdtemp(prefix="ruby-apple-", dir=tmp))
    script, result, plist = folder / "setup.js", folder / "result.json", folder / (label + ".plist")
    domain = f"gui/{uid}"
    try:
        os.chmod(folder, 0o700)
        script.write_text(SETUP_SCRIPT, encoding="utf-8")
        with plist.open("wb") as fh:
            plistlib.dump({"Label": label, "ProgramArguments": [osascript or OSASCRIPT, "-l", "JavaScript", str(script),
                                                                json.dumps(names), str(result)],
                           "RunAtLoad": True, "LimitLoadToSessionType": "Aqua"}, fh)
        p = run(["/bin/launchctl", "bootstrap", domain, str(plist)], capture_output=True, text=True, check=False,
                timeout=30)
        if p.returncode != 0:
            return {s: "unknown" for s in names}
        try:
            deadline = clock() + timeout
            while not result.exists() and clock() < deadline:
                sleep(0.5)
        finally:
            run(["/bin/launchctl", "bootout", f"{domain}/{label}"], capture_output=True, text=True, check=False,
                timeout=30)
        try:
            doc = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        return {s: STATUS.get(doc.get(s), "unknown") if isinstance(doc, dict) else "unknown" for s in names}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
