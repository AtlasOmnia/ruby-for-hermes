"""Opt-in check monitor: one fixed alert when Ruby's scheduled checks stop running (issue #25).

Ruby records missed checks (``ruby.planning_gaps``) only when a later check runs, so while Hermes' scheduler is down
silence looks like "nothing needs you". This module is run every :data:`EVERY` by the operating system's own scheduler
(``rubyctl monitor enable``, ``ruby_monitor.py``), never by Ruby's jobs, Hermes' scheduler or a model.

- Evidence: the newest finished ``ticks`` row. Any row counts, also a held, quiet or failed one: this asks whether the
  checks run, not how they end (a model that can't be reached is ``ruby.outage``). A live ``tick`` lease is a check
  still running.
- Overdue: one whole check interval at the user's level plus one more half-hour check, counted over the expected
  points of ``planning_gaps`` (active hours, days off, Off rules and quiet windows excluded), the newest of them at
  least :data:`SETTLE` old. Only points since the monitor itself has been running without a break and under the same
  saved settings count: after sleep, a restart or a settings change (which may open hours that were closed when their
  points passed) Ruby gets the same time to come back.
- Quiet: outside active hours, on HOLD or an unreadable STOP, iMessage service stop, planning firewall, practice mode,
  unusable settings or store, and when Ruby never ran.
- One alert per outage. It is claimed on disk before the send; only a send that certainly did not start is tried again.
  The next finished check ends the outage. The text is fixed: no times, titles or other content.
- Delivery is ``hermes send`` to the home channel of the platform the user named for this monitor. It works without a
  running gateway on the platforms Hermes documents for that command.

It reads Ruby's store and writes only ``check-monitor.json`` and its lock.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from . import controls, paths, phone, planning_boundary, planning_gaps, schedule, sender, store, win_io
from .hands import authority
from .missions import permissions

SCHEMA = "ruby-check-monitor/v1"
STATE_FILE = "check-monitor.json"
LOCK_FILE = "check-monitor.lock"
EVERY = timedelta(minutes=10)
AWAY = timedelta(minutes=25)        # a longer break between two runs: the monitor was not watching
SETTLE = timedelta(minutes=10)      # how long a check gets to appear after its scheduled time
LOOKBACK = timedelta(days=7)
SEND_TIMEOUT_S = 120
SERVICES = ("launchd", "systemd", "own")
RESULTS = ("sending", "sent", "unconfirmed")
ALERT = ("Ruby's scheduled checks have stopped running. Until they start again, silence doesn't mean that nothing needs "
         "you. Check that Hermes is running on Ruby's computer.")
TEST = "This is a test from Ruby's check monitor. If Ruby's scheduled checks stop running, an alert will arrive here."
_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")
_KEYS = {"schema", "to", "hermes", "service", "enabled_at", "watching_since", "last_run_at",
         "last_result", "settings", "alert"}


class MonitorError(ValueError):
    """``str()`` is a fixed code."""


# ---------- state ----------

def _aware(value) -> bool:
    try:
        return isinstance(value, str) and store.parse_iso(value).tzinfo is not None
    except ValueError:
        return False


def _valid(doc) -> bool:
    if not isinstance(doc, dict) or set(doc) != _KEYS or doc["schema"] != SCHEMA or doc["service"] not in SERVICES:
        return False
    a = doc["alert"]
    return (isinstance(doc["to"], str) and _PLATFORM.fullmatch(doc["to"]) is not None
            and isinstance(doc["hermes"], str) and Path(doc["hermes"]).is_absolute()
            and _aware(doc["enabled_at"]) and _aware(doc["watching_since"])
            and (doc["last_result"] is None or isinstance(doc["last_result"], str)) and isinstance(doc["settings"], str)
            and (doc["last_run_at"] is None or _aware(doc["last_run_at"]))
            and (a is None or (isinstance(a, dict) and set(a) == {"at", "last_check", "result"} and _aware(a["at"])
                               and _aware(a["last_check"]) and a["result"] in RESULTS)))


def load(data: Path) -> dict | None:
    """The saved choice, ``None`` = off. Damaged or not private: :class:`MonitorError` ``state_invalid``."""
    try:
        raw = permissions.read_private_file(Path(data) / STATE_FILE, limit=8192)
        doc = None if raw is None else json.loads(raw.decode("utf-8"))
    except (permissions.UnsafeStorage, ValueError):
        raise MonitorError("state_invalid") from None
    if raw is not None and not _valid(doc):
        raise MonitorError("state_invalid")
    return doc


def _save(data: Path, doc: dict) -> None:
    phone._atomic_write(Path(data) / STATE_FILE, json.dumps(doc, sort_keys=True))


@contextlib.contextmanager
def _locked(data: Path, *, blocking: bool):
    fd = win_io.open_file(Path(data) / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        win_io.lock(fd, exclusive=True, blocking=blocking)
        try:
            yield
        finally:
            win_io.unlock(fd)
    finally:
        os.close(fd)


def _settings(eff) -> str:
    """Names the saved settings in force; any save, damage or repair changes it."""
    return "unusable" if eff.fail_closed else eff.digest or eff.source_state


def enable(data: Path, *, to: str, hermes: str, service: str, now: datetime) -> None:
    doc = {"schema": SCHEMA, "to": to, "hermes": hermes, "service": service, "enabled_at": store.iso(now),
           "watching_since": store.iso(now), "last_run_at": None, "last_result": None,
           "settings": _settings(controls.effective(data, now)), "alert": None}
    if not isinstance(to, str) or not _PLATFORM.fullmatch(to):
        raise MonitorError("invalid_platform")
    if not _valid(doc):
        raise MonitorError("hermes_not_found")
    with _locked(data, blocking=True):
        with contextlib.suppress(MonitorError):
            old = load(data)
            # Enabling again during an outage does not alert again, unless the alert may never have arrived and the
            # user now names another channel.
            if old and old["alert"] and (old["to"] == to or old["alert"]["result"] == "sent"):
                doc["alert"] = old["alert"]
        _save(data, doc)
        try:
            load(data)
        except MonitorError:            # e.g. a Windows folder other accounts can open: no run would accept the file
            (Path(data) / STATE_FILE).unlink(missing_ok=True)
            raise MonitorError("workspace_not_private") from None


def disable(data: Path) -> None:
    if os.path.lexists(Path(data) / STATE_FILE):
        with _locked(data, blocking=True):
            (Path(data) / STATE_FILE).unlink(missing_ok=True)


# ---------- the decision ----------

@contextlib.contextmanager
def _store(data: Path):
    """Ruby's store for reading. Kept open for the whole decision: the planning firewall's own read-only connection
    would otherwise be the last to close and leave ``ruby.db-wal`` / ``-shm`` behind."""
    conn = store.open_existing(data)
    if conn is None:
        raise MonitorError("store_unavailable")
    try:
        conn.execute("PRAGMA query_only = ON")
        yield conn
    finally:
        conn.close()


def _last_check(conn, now: datetime) -> tuple[datetime | None, bool]:
    """(start of the newest finished check, is one running now, its session scan included)."""
    row = conn.execute("SELECT started_at FROM ticks WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    leases = conn.execute("SELECT expires_at FROM leases WHERE name IN ('tick', 'scan')").fetchall()
    return (None if row is None else store.parse_iso(row[0]),
            any(store.to_utc(store.parse_iso(r[0])) > store.to_utc(now) for r in leases))


def _paused(data: Path, now: datetime) -> bool:
    if authority.hold_state(data, now)[0]:
        return True
    hold = phone.read_hold(data)            # an expired pause, which only a check would lift, may cover a kept stop
    return isinstance(hold, dict) and phone.kept_hold(hold, now) is not None


def _missed_enough(data: Path, since: datetime, now: datetime) -> bool:
    """Walk the expected half-hour points back from ``now`` to ``since``. The points are Ruby's local :00 and :30 (UTC
    :15 and :45 in a 45-minute zone); Hermes' cron does not fire again in the hour an autumn clock change repeats."""
    u, eff = store.to_utc(now), controls.effective(data, now)
    zone = schedule.zone_for(eff.hours if eff.v4 else None)
    local = now.astimezone(zone)
    g = u - timedelta(minutes=local.minute % 30, seconds=local.second, microseconds=local.microsecond)
    oldest = max(store.to_utc(since), u - LOOKBACK)
    need, missed = None, 0
    while g > oldest:
        eff = controls.effective(data, schedule.to_local(g))
        point = planning_gaps._point(eff, g)
        if point is not None and point[1] == "expected" and not g.astimezone(zone).fold:
            if need is None:
                if u - g < SETTLE:
                    return False
                band = schedule.band_in(g, eff.hours if eff.v4 else None)
                need = eff.interval(band.name) // 30 + 1
            missed += 1
            if missed >= need:
                return True
        g -= planning_gaps.GRID
    return False


def evaluate(data: Path, state: dict, last: datetime | None, running: bool, now: datetime) -> str:
    """``overdue`` or why there is nothing to say. Reads only."""
    if last is None:
        return "never_ran"
    if paths.load_config(data)["mode"] != "pilot":
        return "practice"
    if _paused(data, now):
        return "paused"
    if sender._service_stop_dir(sender.Credentials(token="", chat_id=""), data) is not None \
            or planning_boundary.live_refusal(data) is not None:
        return "stopped"
    eff = controls.effective(data, now)
    if eff.fail_closed:
        raise MonitorError("settings_unusable")
    if not eff.hours_open or eff.dnd_active or schedule.band_in(now, eff.hours if eff.v4 else None) is None:
        return "closed"
    if running:
        return "running"
    since = max(store.to_utc(last), store.to_utc(store.parse_iso(state["watching_since"])))
    return "overdue" if _missed_enough(data, since, now) else "ok"


def run(data: Path, now: datetime, *, send=None) -> str:
    """One monitor run; returns a fixed word. ``send(state, text)`` answers ``sent`` / ``unconfirmed`` / ``not_sent``."""
    data = Path(data)
    if not os.path.lexists(data / STATE_FILE):
        return "off"
    try:
        with _locked(data, blocking=False):
            return _run(data, now, send or (lambda state, text: hermes_send(data, state, text)))
    except BlockingIOError:
        return "busy"


def _run(data: Path, now: datetime, send) -> str:
    try:
        state = load(data)
    except MonitorError as exc:
        return str(exc)
    if state is None:
        return "off"
    prev = store.parse_iso(state["last_run_at"] or state["enabled_at"])
    if not timedelta(0) <= store.to_utc(now) - store.to_utc(prev) <= AWAY:
        state["watching_since"] = store.iso(now)
    settings = _settings(controls.effective(data, now))
    if settings != state["settings"]:
        state["settings"], state["watching_since"] = settings, store.iso(now)
    state["last_run_at"] = store.iso(now)
    try:
        with _store(data) as conn:
            last, running = _last_check(conn, now)
            alert = state["alert"]
            if alert and last and store.to_utc(last) > store.to_utc(store.parse_iso(alert["last_check"])):
                state["alert"] = None                              # a check finished: that outage is over
            word = evaluate(data, state, last, running, now)
    except Exception:  # noqa: BLE001 -- settings or store it cannot read are never proof of an outage
        word = "unreadable"
    state["last_result"] = word
    if word != "overdue" or state["alert"] is not None:
        _save(data, state)
        return word
    state["alert"] = {"at": store.iso(now), "last_check": store.iso(last), "result": "sending"}
    _save(data, state)
    result = send(state, ALERT)
    if result == "not_sent":
        state["alert"] = None
    else:
        state["alert"]["result"] = result
    _save(data, state)
    return word


def hermes_send(data: Path, state: dict, text: str) -> str:
    """One ``hermes send`` as the ruby profile. Exit 2 is a usage error, before any send; exit 1 and a timeout can
    follow a message that did go out."""
    env = {**os.environ, "HERMES_HOME": str(paths.profile_home(data)), "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    try:
        r = subprocess.run([state["hermes"], "send", "--quiet", "--to", state["to"], text], env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=SEND_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return "unconfirmed"
    except OSError:
        return "not_sent"
    return {0: "sent", 2: "not_sent"}.get(r.returncode, "unconfirmed")
