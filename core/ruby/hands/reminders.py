"""Issue #37: Apple Reminders day changes for ``ruby-hands`` (``reminders.reschedule``), through EventKit in
``/usr/bin/osascript -l JavaScript``. Standard library only; nothing here imports Ruby.

The rules (the same ones the issue sets for any app):

* Permission is separate from Todoist's: the Hands config key ``reminders`` must be ``true`` (``handsctl`` writes
  it only on the user's command), and macOS must already allow this program to use Reminders. A scheduled run never
  asks macOS for access; without full access the request is refused ``no_permission``.
* Read again just before the change; the reminder must be the one the user saw (``seen`` fingerprint of its title
  and due), open, not repeating, and dated.
* Change ONLY the day: year / month / day of the due date move; the time of day, time zone, title, notes, list,
  priority and everything else stay. A start date on the same day and an alarm at exactly the due time move with
  it (they are part of "the day"); any other absolute alarm, or a start on another day, refuses the change. The
  moved alarm is the due wall time on the new day in the reminder's own zone (across a clock change too); a wall
  time that does not exist or happens twice on the new day, or a zone this computer cannot compute, is refused
  before anything is written. A floating time (no zone) and an all-day date move without a zone.
* Apple Reminders have no deadline separate from the due date, so ``deadline_state`` is positively ``none``.
* Verify by a second read against the exact planned write: due with its zone, start, every alarm, title, done and
  repeating (everything the script reads except EventKit's own ``modified``). Anything else after a write is
  "could not confirm" (``unverified``), never done and never "nothing changed". Undo for 24 hours puts back the
  exact earlier due, start, zone and alarm, only over exactly our own result (any edit in between: ``undo_drift``).

The JavaScript is small and does no reasoning: ``get`` returns the reminder's fields, ``set`` writes the exact date
components Python computed. All decisions are in Python and unit-testable with a fake runner.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ACTION = "reminders.reschedule"
OSASCRIPT = "/usr/bin/osascript"
TIMEOUT_S = 20.0


class AdapterError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


SCRIPT = r"""
ObjC.import('EventKit');
// Through the JavaScript bridge every NSInteger arrives as a STRING ("3", "2027"), and NSDateComponentUndefined
// (NSIntegerMax) as "9223372036854775807". num() converts once: a whole number in range, or null.
function num(x) {
  if (x === null || x === undefined) return null;
  var n = Number(x);
  return (isFinite(n) && Math.floor(n) === n && n >= 0 && n < 4611686018427387904) ? n : null;
}
function granted(status) { return num(status) === 3; }   // EKAuthorizationStatusFullAccess
function comps(c) {
  if (!c || c.isNil()) return null;
  var tz = c.timeZone;
  return {y: num(c.year), m: num(c.month), d: num(c.day), h: num(c.hour), mi: num(c.minute),
          tz: (tz && !tz.isNil()) ? ObjC.unwrap(tz.name) : null};
}
function mk(o) {
  var c = $.NSDateComponents.alloc.init;
  c.year = o.y; c.month = o.m; c.day = o.d;
  if (o.h !== null && o.h !== undefined) { c.hour = o.h; c.minute = o.mi; }
  if (o.tz) c.timeZone = $.NSTimeZone.timeZoneWithName(o.tz);
  return c;
}
function iso(d) { return (d && !d.isNil()) ? ObjC.unwrap(d.description) : null; }
function count(list) { return (list && !list.isNil()) ? (num(list.count) || 0) : 0; }
function fields(r) {
  var abs = [];
  for (var j = 0; j < count(r.alarms); j++) {
    var b = r.alarms.objectAtIndex(j);
    abs.push(b.absoluteDate.isNil() ? null : ObjC.unwrap(b.absoluteDate.description));
  }
  return {title: ObjC.unwrap(r.title), completed: r.completed === true, recurring: r.hasRecurrenceRules === true,
          due: comps(r.dueDateComponents), start: comps(r.startDateComponents), alarms: abs,
          modified: iso(r.lastModifiedDate)};
}
function run(argv) {
  var req = JSON.parse(argv[0]);
  if (!granted($.EKEventStore.authorizationStatusForEntityType(1))) return JSON.stringify({ok: false, code: 'no_permission'});
  var store = $.EKEventStore.alloc.init;
  var r = store.calendarItemWithIdentifier(req.id);
  if (!r || r.isNil() || !r.isKindOfClass($.EKReminder)) return JSON.stringify({ok: true, found: false});
  if (req.op === 'set') {
    r.dueDateComponents = mk(req.due);
    if (req.start) r.startDateComponents = mk(req.start);
    if (req.alarm_at) {
      for (var i = 0; i < count(r.alarms); i++) {
        var a = r.alarms.objectAtIndex(i);
        if (!a.absoluteDate.isNil() && ObjC.unwrap(a.absoluteDate.description) === req.alarm_from)
          a.absoluteDate = $.NSDate.dateWithTimeIntervalSince1970(req.alarm_at);
      }
    }
    var err = Ref();
    if (store.saveReminderCommitError(r, true, err) !== true) return JSON.stringify({ok: false, code: 'write_failed'});
    return JSON.stringify({ok: true, written: true});
  }
  var out = fields(r);
  out.ok = true; out.found = true; out.id = ObjC.unwrap(r.calendarItemIdentifier);
  return JSON.stringify(out);
}
"""


def _env() -> dict:
    keep = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR") if k in os.environ}
    return {**keep, "PATH": "/usr/bin:/bin", "LANG": "C"}


def run_script(request: dict, timeout: float = TIMEOUT_S, osascript: str = OSASCRIPT) -> dict:
    """One osascript call; any failure is a content-free code. Never prints."""
    try:
        done = subprocess.run([osascript, "-l", "JavaScript", "-e", SCRIPT, json.dumps(request)],
                              capture_output=True, text=True, timeout=timeout, env=_env(), check=False)
    except subprocess.TimeoutExpired:
        raise AdapterError("timeout") from None
    except OSError:
        raise AdapterError("unavailable") from None
    if done.returncode != 0:
        raise AdapterError("read_failed")
    try:
        doc = json.loads(done.stdout.strip() or "{}")
    except ValueError:
        raise AdapterError("read_failed") from None
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        code = doc.get("code") if isinstance(doc, dict) else None
        raise AdapterError(code if code in ("no_permission", "write_failed") else "read_failed")
    return doc


# ---------- pure rules (shared with Ruby's request side through the fingerprint) ----------

def due_key(due) -> str | None:
    """The comparable form of a due value: ``YYYY-MM-DD`` (no time) or ``YYYY-MM-DDTHH:MM`` (local wall time).
    Accepts the collector's string or the script's components."""
    if due is None:
        return None
    if isinstance(due, str):
        if len(due) == 10:
            return date.fromisoformat(due).isoformat()
        return datetime.fromisoformat(due.replace("Z", "+00:00")).strftime("%Y-%m-%dT%H:%M")
    if not isinstance(due, dict) or not all(isinstance(due.get(k), int) for k in ("y", "m", "d")):
        raise AdapterError("read_failed")
    day = date(due["y"], due["m"], due["d"]).isoformat()
    if due.get("h") is None:
        return day
    return f"{day}T{int(due['h']):02d}:{int(due.get('mi') or 0):02d}"


def fingerprint(title, due) -> str:
    """What the user saw: the title (whitespace folded) and the due key. Ruby computes it from the collected
    reminder, Hands from its fresh read; any difference is drift and nothing is changed."""
    value = json.dumps([" ".join(str(title or "").split()), due_key(due)], ensure_ascii=False)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _shift(c: dict, day: date) -> dict:
    return {**c, "y": day.year, "m": day.month, "d": day.day}


def _zone(c: dict):
    """The component's own zone (None = floating or all-day); :class:`AdapterError` ``zone_unknown`` when it names a
    zone this computer cannot compute."""
    if not c.get("tz"):
        return None
    try:
        return ZoneInfo(c["tz"])
    except Exception:  # noqa: BLE001 — an unknown zone name cannot be computed: refuse before writing
        raise AdapterError("zone_unknown") from None


def _instant(c: dict) -> datetime | None:
    """The one absolute instant of a timed, zoned component, or None (all-day / floating). Refuses a wall time that
    does not exist (``time_not_on_new_day``) or happens twice (``ambiguous_time``) on that day in its zone."""
    tz = _zone(c)
    if tz is None or c.get("h") is None:
        return None
    try:
        local = datetime(c["y"], c["m"], c["d"], int(c["h"]), int(c.get("mi") or 0), tzinfo=tz)
    except (TypeError, ValueError):
        raise AdapterError("read_failed") from None
    if local.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != local.replace(tzinfo=None):
        raise AdapterError("time_not_on_new_day")          # in the gap of a clock change (fold differs there too)
    if local.replace(fold=1).utcoffset() != local.utcoffset():
        raise AdapterError("ambiguous_time")
    return local.astimezone(timezone.utc)


def plan_change(task: dict, new_day: str) -> dict:
    """The exact write for moving ``task`` to ``new_day`` (``YYYY-MM-DD``), or :class:`AdapterError` with the
    refusal code. Only the day moves: the due (and a same-day start) keep their wall time and their own zone on the
    new day, and an alarm at exactly the due time becomes the due wall time on the new day in that zone (never a
    shift by whole UTC days, which is an hour off across a clock change). A wall time that does not exist or is
    ambiguous on the new day, or one that cannot be computed, is refused before anything is written."""
    due = task.get("due")
    if task.get("completed"):
        raise AdapterError("completed")
    if task.get("recurring"):
        raise AdapterError("recurring")
    if not isinstance(due, dict):
        raise AdapterError("undated")
    old_day = date.fromisoformat(due_key(due)[:10])
    day = date.fromisoformat(new_day)
    if day == old_day:
        raise AdapterError("no_change")
    write = {"due": _shift(due, day), "start": None, "alarm_from": None, "alarm_at": None}
    start = task.get("start")
    if isinstance(start, dict):
        if due_key(start)[:10] != old_day.isoformat():
            raise AdapterError("start_on_other_day")
        write["start"] = _shift(start, day)
        _instant(write["start"])
    new_at = _instant(write["due"])
    alarms = [a for a in task.get("alarms") or () if a is not None]
    if alarms:
        if len(alarms) > 1 or due.get("h") is None or new_at is None:
            raise AdapterError("alarm")
        when = _alarm_time(alarms[0])
        if when is None or when != _instant(due):
            raise AdapterError("alarm")
        write["alarm_from"] = alarms[0]
        write["alarm_at"] = new_at.timestamp()
    return write


def _alarm_time(text: str) -> datetime | None:
    # NSDate.description: "2026-11-23 20:00:00 +0000"
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z")
    except (TypeError, ValueError):
        return None


def _comps(c) -> tuple | None:
    """A component in a comparable form: every part the script reads, the zone included."""
    if c is None:
        return None
    if not isinstance(c, dict):
        return ("invalid",)
    return tuple(c.get(k) for k in ("y", "m", "d", "h", "mi", "tz"))


def _alarms(alarms) -> list:
    """The alarms as instants, in one fixed order: EventKit returns the same alarms in a different order from one read
    to the next, so their order is no change (a relative alarm is None; an unreadable one stays text)."""
    out = []
    for a in alarms or ():
        out.append(None if a is None else (_alarm_time(a) or ("text", a)))
    return sorted(out, key=str)


def state(task: dict) -> tuple:
    """Every field the script reads, except ``modified`` (EventKit sets it on every save): title, completed,
    repeating, due and start with their zones, and the alarms."""
    return (str(task.get("title") or ""), task.get("completed") is True, task.get("recurring") is True,
            _comps(task.get("due")), _comps(task.get("start")), _alarms(task.get("alarms")))


def state_fp(task: dict) -> str:
    """A content-free digest of :func:`state` (kept in the journal so undo can tell an edit in between)."""
    return hashlib.sha256(json.dumps(state(task), default=str, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]


def expected(before: dict, write: dict) -> dict:
    """What a read-back must show after ``write`` landed on ``before``: the due and (when written) the start exactly
    as written, the one moved alarm at its new instant, and every other field exactly as before."""
    out = dict(before)
    out["due"] = write["due"]
    if write.get("start"):
        out["start"] = write["start"]
    if write.get("alarm_from"):
        new = datetime.fromtimestamp(write["alarm_at"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S %z")
        out["alarms"] = [new if a == write["alarm_from"] else a for a in before.get("alarms") or ()]
    return out


def landed(before: dict, after: dict | None, change) -> bool:
    """The read-back shows exactly the planned write (``change``: the write, or the new day it was planned for) and
    nothing else the script reads changed: due incl. zone, start, every alarm, title, done and repeating."""
    if not isinstance(after, dict) or not isinstance(before, dict):
        return False
    try:
        write = plan_change(before, change) if isinstance(change, str) else change
        return state(after) == state(expected(before, write))
    except (AdapterError, KeyError, TypeError, ValueError):
        return False


def inverse_write(current: dict, earlier: dict) -> dict:
    """Undo's exact write over ``current`` (our own result): the earlier due and start with their zones, and the
    moved alarm back at its earlier instant (the alarm that differs between the two)."""
    write = {"due": earlier["due"], "start": earlier.get("start") or None, "alarm_from": None, "alarm_at": None}
    old = [a for a in earlier.get("alarms") or () if a is not None and a not in (current.get("alarms") or ())]
    new = [a for a in current.get("alarms") or () if a is not None and a not in (earlier.get("alarms") or ())]
    if len(old) != len(new) or len(old) > 1:
        raise AdapterError("alarm")
    if old:
        when = _alarm_time(old[0])
        if when is None:
            raise AdapterError("alarm")
        write["alarm_from"], write["alarm_at"] = new[0], when.timestamp()
    return write


class Adapter:
    """``get(id)`` -> the reminder (``None`` = positively absent) and ``set(id, write)``. ``run`` is injectable."""

    def __init__(self, run=run_script):
        self._run = run

    def get(self, reminder_id: str):
        doc = self._run({"op": "get", "id": reminder_id})
        if doc.get("found") is not True:
            return None
        if doc.get("id") != reminder_id:
            raise AdapterError("read_failed")
        return {k: doc.get(k) for k in ("id", "title", "completed", "recurring", "due", "start", "alarms", "modified")}

    def set(self, reminder_id: str, write: dict) -> None:
        doc = self._run({"op": "set", "id": reminder_id, **write})
        if doc.get("written") is not True:
            raise AdapterError("write_failed")
