"""The opt-in check monitor (``ruby.check_monitor``, ``ruby_monitor.py``, ``monitorctl``): one fixed alert when Ruby's
scheduled checks stop. Synthetic stores and clocks; sends and OS scheduler calls are doubles, nothing is installed."""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

import monitorctl
import rubyctl
import test_rubyctl
from conftest import REPO, et
from ruby import check_monitor as M
from ruby import controls, paths, phone, schedule, store
from ruby import hours as H
from ruby.missions import permissions

posix = pytest.mark.skipif(os.name == "nt", reason="launchd and systemd are never registered on Windows")
MON = (2026, 12, 14)
HERMES = str(REPO / "example-hermes")       # never started: absolute on every platform
STEP = timedelta(minutes=10)


def mon(hh, mm=0):
    return et(*MON, hh, mm)


class World:
    def __init__(self, data):
        self.data, self.sent, self.result = data, [], "sent"
        paths.set_mode(data, "pilot", by="tester", now=mon(7))
        store.open_store(data).close()

    def enable(self, at):
        M.enable(self.data, to="telegram", hermes=HERMES, service="own", now=at)

    def tick(self, at, decision="interval_not_due"):
        conn = store.open_store(self.data)
        try:
            slot = schedule.slot_at(at)
            store.record_tick(conn, {"tick_id": f"t{at.timestamp()}", "started_at": store.iso(at),
                                     "finished_at": store.iso(at), "local_date": at.date().isoformat(),
                                     "slot_key": slot.key if slot else None, "decision": decision, "reason": "t",
                                     "outcome": "x"})
        finally:
            conn.close()

    def send(self, state, text):
        # the claim is on disk before anything is sent
        assert M.load(self.data)["alert"]["result"] == "sending"
        self.sent.append((state["to"], text))
        return self.result

    def run(self, at):
        return M.run(self.data, at, send=self.send)

    def watch(self, start, end, *, ticks=()):
        """Monitor runs every 10 minutes in ``[start, end)``; ``ticks``: (start, end) spans in which Ruby's job runs."""
        out, t = [], start
        while t < end:
            if t.minute % 30 == 0 and any(a <= t < b for a, b in ticks) and controls.tick_gate(self.data, t):
                self.tick(t)
            out.append(self.run(t + timedelta(seconds=5)))
            t = (t.astimezone(timezone.utc) + STEP).astimezone(start.tzinfo)
        return out


@pytest.fixture
def w(relay_data):
    schedule.set_shape(None)
    yield World(relay_data)
    schedule.set_shape(None)


# ---------- when it alerts ----------

def test_a_stopped_job_sends_one_fixed_alert(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(15), ticks=[(mon(9), mon(10, 1))])
    assert w.sent == [("telegram", M.ALERT)]
    alert = M.load(w.data)["alert"]
    assert alert["result"] == "sent" and alert["last_check"] == store.iso(mon(10))
    # 10:30 and 11:00 were both missed; the 11:00 one had ten minutes to appear
    assert mon(11, 10) <= store.parse_iso(alert["at"]) < mon(11, 20)


def test_healthy_checks_never_alert(w):
    w.enable(mon(9))
    out = w.watch(mon(9), mon(23, 50), ticks=[(mon(0), mon(23, 59))])
    assert w.sent == [] and "overdue" not in out


def test_a_single_missed_check_is_not_an_outage(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(13), ticks=[(mon(9), mon(10, 1)), (mon(11), mon(13))])
    assert w.sent == []


def test_recovery_rearms_and_a_second_outage_alerts_again(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(18), ticks=[(mon(9), mon(9, 1)), (mon(12), mon(14, 1))])
    assert len(w.sent) == 2
    w.tick(mon(18))
    w.run(mon(18, 1))
    assert M.load(w.data)["alert"] is None


def test_one_outage_across_a_night_and_a_restart_alerts_once(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(12), ticks=[(mon(9), mon(9, 1))])
    w.watch(mon(20), mon(20) + timedelta(hours=20))          # the monitor itself was away for hours in between
    assert len(w.sent) == 1


def test_overnight_hours_are_not_an_outage(w):
    w.enable(mon(21))
    day2 = mon(8) + timedelta(days=1)
    w.watch(mon(21), day2 + timedelta(hours=3), ticks=[(mon(21), mon(23)), (day2, day2 + timedelta(hours=3))])
    assert w.sent == []


def test_checks_lost_late_in_the_evening_wait_for_the_morning(w):
    """Down 22:00-23:00, back by 08:00: silence. Still down at 08:00: the alert waits for active hours."""
    w.enable(mon(21))
    day2 = mon(8) + timedelta(days=1)
    out = w.watch(mon(21), day2, ticks=[(mon(21), mon(21, 31))])
    late = [r for r in out[-50:]]
    assert set(late) == {"closed"}
    n = len(w.sent)
    w.watch(day2, day2 + timedelta(minutes=10))
    assert len(w.sent) == n                                     # the 08:00 check may still be starting
    w.watch(day2 + timedelta(minutes=10), day2 + timedelta(minutes=20))
    assert len(w.sent) == 1


def test_a_computer_that_slept_gives_ruby_time_to_come_back(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(10), ticks=[(mon(9), mon(10))])
    assert w.run(mon(15, 12)) == "ok"                          # five hours asleep: nothing was observed
    w.watch(mon(15, 20), mon(18), ticks=[(mon(15, 30), mon(18))])
    assert w.sent == []


def test_after_a_reboot_with_hermes_still_down_it_alerts(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(10), ticks=[(mon(9), mon(10))])
    w.watch(mon(15), mon(17))
    assert len(w.sent) == 1


def test_a_slow_check_that_is_still_running_is_not_an_outage(w):
    w.enable(mon(9))
    w.watch(mon(9), mon(9, 40), ticks=[(mon(9), mon(9, 1))])
    conn = store.open_store(w.data)
    assert store.acquire_lease(conn, "tick", "h", 3600, mon(9, 30))
    conn.close()
    assert "running" in w.watch(mon(9, 40), mon(10, 20)) and w.sent == []
    w.watch(mon(10, 20), mon(11, 30))                          # the lease ran out: a dead check does not hide it
    assert len(w.sent) == 1


def test_a_long_session_scan_after_a_check_is_not_an_outage(w):
    w.enable(mon(9))
    w.tick(mon(9))
    conn = store.open_store(w.data)
    assert store.acquire_lease(conn, "scan", "h", 7200, mon(9, 5))
    conn.close()
    w.watch(mon(9), mon(11))
    assert w.sent == []


def v4(zone="America/New_York", start="08:00", end="22:30"):
    return {"timezone": zone, "evening_from": "19:00", "busy_suppression": False, "quiet_extra": [],
            "days": {d: {"start": start, "end": end} for d in H.DAYS}}


def use(monkeypatch, box):
    monkeypatch.setattr(controls, "effective", lambda data, now: controls.Effective(
        now=now, profile="ruby", v4=True, source_state="ok", digest=json.dumps(box["hours"]), hours=box["hours"],
        checks_level=box.get("checks", "current"),
        fail_closed=box.get("broken", False)))


@pytest.mark.parametrize("change", ["longer hours", "repaired"])
def test_a_settings_change_does_not_turn_closed_hours_into_missed_checks(w, monkeypatch, change):
    box = {"hours": v4(end="18:00")} if change == "longer hours" else {"hours": v4(), "broken": True}
    use(monkeypatch, box)
    w.enable(mon(17))
    w.tick(mon(17, 30))
    w.watch(mon(17, 30), mon(20, 10))
    box.update(hours=v4(), broken=False)
    w.watch(mon(20, 10), mon(22), ticks=[(mon(20, 30), mon(22))])
    assert w.sent == []


def test_a_settings_change_still_lets_a_real_outage_alert(w, monkeypatch):
    box = {"hours": v4(end="18:00")}
    use(monkeypatch, box)
    w.enable(mon(17))
    w.tick(mon(17, 30))
    w.watch(mon(17, 30), mon(20, 10))
    box["hours"] = v4()
    w.watch(mon(20, 10), mon(22))
    assert len(w.sent) == 1


def test_the_repeated_autumn_hour_is_not_an_outage(w, monkeypatch):
    """Hermes' cron fires 05:30Z (01:30 EDT) and next 07:00Z (02:00 EST)."""
    use(monkeypatch, {"hours": v4(start="00:00", end="24:00"), "checks": "max"})      # 30 minutes on a Sunday too
    z = lambda h, m=0: datetime(2026, 11, 1, h, m, tzinfo=timezone.utc)  # noqa: E731
    w.enable(z(4))
    w.watch(z(4), z(10), ticks=[(z(4), z(5, 31)), (z(7), z(10))])
    assert w.sent == []


def test_a_45_minute_zone_needs_two_missed_checks_too(w, monkeypatch):
    use(monkeypatch, {"hours": v4("Asia/Kathmandu")})
    z = lambda h, m=0: datetime(2026, 12, 14, h, m, tzinfo=timezone.utc)  # noqa: E731
    w.enable(z(5))
    fires = {z(5, 15), z(5, 45), z(6, 45)}                       # local 11:00, 11:30, 12:30; 12:00 is missed
    t = z(5)
    while t < z(9):
        if t in fires:
            w.tick(t)
        w.run(t + timedelta(seconds=5))
        if t == z(7, 10):
            assert w.sent == []
        t += timedelta(minutes=5)
    assert len(w.sent) == 1 and store.parse_iso(M.load(w.data)["alert"]["at"]) >= z(7, 55)


# ---------- slower checks, quiet windows, pauses, stops, practice ----------

def test_slower_check_intervals_wait_longer(w, monkeypatch):
    real = controls.effective

    def slow(data, now):
        eff = real(data, now)
        monkeypatch.setitem(eff.__dict__, "checks_level", "slow_test")
        return eff
    monkeypatch.setitem(controls.CHECKS, "slow_test", {"weekday": 120, "evening": 120, "weekend": 120})
    monkeypatch.setattr(controls, "effective", slow)
    w.enable(mon(9))
    w.watch(mon(9), mon(11), ticks=[(mon(9), mon(9, 1))])
    assert w.sent == []                                         # 30-minute checks would have alerted at 10:10
    w.watch(mon(11), mon(12))
    assert len(w.sent) == 1


@pytest.mark.parametrize("hold", ["operator", "phone", "ui_keeps_stop"])
def test_a_paused_ruby_is_left_alone(w, hold):
    w.enable(mon(9))
    if hold == "operator":
        paths.hold_path(w.data).write_text("x")
    elif hold == "phone":
        assert phone.write_phone_hold(w.data, command="pause", now=mon(9), expires_at=mon(13), source={})
    else:   # an expired Controls pause over a stop that is still in force
        paths.hold_path(w.data).write_text(json.dumps({
            "v": 1, "by": "ui", "command": "pause", "set_at": mon(9).isoformat(), "expires_at": mon(9, 5).isoformat(),
            "keeps": {"by": "phone", "command": "stop", "set_at": mon(8).isoformat(), "expires_at": None}}))
    w.tick(mon(9))
    assert set(w.watch(mon(9, 10), mon(13))) == {"paused"} and w.sent == []


def test_an_expired_pause_no_longer_hides_a_stopped_job(w):
    w.enable(mon(9))
    w.tick(mon(9))
    assert phone.write_phone_hold(w.data, command="pause", now=mon(9), expires_at=mon(10), source={})
    w.watch(mon(9), mon(12))                                    # only a check lifts it, and no check runs
    assert len(w.sent) == 1


def test_stop_and_an_unreadable_stop_marker_stay_quiet(w):
    w.enable(mon(9))
    w.tick(mon(9))
    (w.data / "STOP").write_text("{broken")
    assert set(w.watch(mon(9), mon(12))) == {"paused"} and w.sent == []


def test_imessage_service_stop_stays_quiet(w):
    w.enable(mon(9))
    w.tick(mon(9))
    (w.data / "imsg").mkdir()
    (w.data / "imsg" / "SERVICE_STOP").write_text("x")
    assert set(w.watch(mon(9), mon(12))) == {"stopped"} and w.sent == []


def test_a_practice_firewall_stays_quiet(w):
    w.enable(mon(9))
    w.tick(mon(9))
    (w.data / "collectors.json").write_text(json.dumps(
        {"firewall": {"environment": "synthetic", "strict": True, "sources": {}}}))
    assert set(w.watch(mon(9), mon(12))) == {"stopped"} and w.sent == []


def test_practice_mode_never_sends(w):
    paths.set_mode(w.data, "shadow", by="tester", now=mon(7))
    w.enable(mon(9))
    w.tick(mon(9))
    assert set(w.watch(mon(9), mon(12))) == {"practice"} and w.sent == []


def test_quiet_windows_and_days_off_are_respected(w, monkeypatch):
    shape = {"timezone": "America/New_York", "evening_from": "19:00", "busy_suppression": False,
             "days": {d: {"start": "08:00", "end": "22:30"} for d in H.DAYS} | {"tue": "off"},
             "quiet_extra": [{"days": ["mon"], "start": "09:30", "end": "13:00"}]}

    def eff(data, now):
        return controls.Effective(now=now, profile="ruby", v4=True, hours=shape)
    monkeypatch.setattr(controls, "effective", eff)
    w.enable(mon(9))
    out = w.watch(mon(9), mon(13), ticks=[(mon(9), mon(9, 1))])
    assert w.sent == [] and "closed" in out
    w.watch(mon(13), mon(13, 40))
    assert w.sent == []
    w.watch(mon(13, 40), mon(14))
    assert len(w.sent) == 1
    w.tick(mon(22))
    tue = mon(0) + timedelta(days=1)
    assert set(w.watch(tue, tue + timedelta(hours=23))) == {"closed"} and len(w.sent) == 1


def test_hours_stepped_down_to_off_are_respected(w, monkeypatch):
    real = controls.effective

    def eff(data, now):
        e = real(data, now)
        e.off_now = store.to_utc(now) >= store.to_utc(mon(10, 5))
        return e
    monkeypatch.setattr(controls, "effective", eff)
    w.enable(mon(9))
    w.tick(mon(9) - timedelta(minutes=30))                      # 09:00-ish checks are missed, then Off begins
    w.run(mon(9))
    w.run(mon(9, 20))
    assert w.watch(mon(10, 10), mon(12))[0] == "closed" and w.sent == []


def test_unusable_settings_or_store_stay_quiet(w, monkeypatch):
    w.enable(mon(9))
    w.tick(mon(9))
    (w.data / "config.json").write_text("{broken")
    assert w.run(mon(12)) == "unreadable"
    paths._write_config(w.data, {"mode": "pilot", "mode_set_by": "t", "mode_set_at": "x", "mode_set_via": "rubyctl"})
    monkeypatch.setattr(controls, "effective",
                        lambda data, now: controls.Effective(now=now, profile="ruby", fail_closed=True))
    assert w.run(mon(12, 10)) == "unreadable"
    monkeypatch.undo()
    paths.db_path(w.data).unlink()
    assert w.run(mon(12, 20)) == "unreadable" and w.sent == []


def test_ruby_that_never_ran_is_not_an_outage(w):
    w.enable(mon(9))
    assert set(w.watch(mon(9), mon(14))) == {"never_ran"} and w.sent == []


# ---------- one alert, no content, no stray files ----------

@pytest.mark.parametrize("result,count", [("sent", 1), ("unconfirmed", 1), ("not_sent", 8)])
def test_only_a_send_that_certainly_did_not_happen_is_tried_again(w, result, count):
    w.result = result
    w.enable(mon(9))
    w.tick(mon(9))
    w.watch(mon(9), mon(12, 10))
    assert len(w.sent) == count
    assert (M.load(w.data)["alert"] or {}).get("result") == (None if result == "not_sent" else result)


@pytest.mark.parametrize("result,to,count", [("sent", "telegram", 1), ("unconfirmed", "telegram", 1),
                                             ("sent", "discord", 1), ("unconfirmed", "discord", 2)])
def test_enabling_again_during_an_outage(w, result, to, count):
    """No second alert, except on another channel when the first may never have arrived."""
    w.result = result
    w.enable(mon(9))
    w.tick(mon(9))
    w.watch(mon(9), mon(11))
    M.enable(w.data, to=to, hermes=HERMES, service="own", now=mon(11))
    w.watch(mon(11), mon(14))
    assert len(w.sent) == count and w.sent[-1][0] == (to if count == 2 else "telegram")


def test_a_crash_after_the_claim_never_sends_twice(w):
    w.enable(mon(9))
    w.tick(mon(9))

    def boom(state, text):
        raise KeyboardInterrupt
    w.watch(mon(9), mon(10, 10))
    with pytest.raises(KeyboardInterrupt):
        M.run(w.data, mon(10, 11), send=boom)
    w.watch(mon(10, 20), mon(13))
    assert w.sent == []


def test_the_texts_are_fixed_and_the_state_holds_no_content(w):
    for text in (M.ALERT, M.TEST):
        assert "{" not in text and "%" not in text and "MEDIA" not in text and len(text) < 240
    w.enable(mon(9))
    w.tick(mon(9))
    w.watch(mon(9), mon(12))
    assert set(M.load(w.data)) == {"schema", "to", "hermes", "service", "enabled_at", "watching_since", "last_run_at",
                                   "last_result", "settings", "alert"}


def test_off_means_no_files_and_a_run_changes_only_its_own_state(w):
    before = sorted(p.name for p in w.data.iterdir())
    assert w.run(mon(12)) == "off" and sorted(p.name for p in w.data.iterdir()) == before
    w.enable(mon(9))
    w.tick(mon(9))
    conn = store.open_existing(w.data)
    rows = list(map(tuple, conn.execute("SELECT * FROM ticks")))
    conn.close()
    w.watch(mon(9), mon(12))
    assert sorted(p.name for p in w.data.iterdir()) == sorted([*before, M.STATE_FILE, M.LOCK_FILE])
    conn = store.open_existing(w.data)
    assert list(map(tuple, conn.execute("SELECT * FROM ticks"))) == rows
    assert conn.execute("SELECT COUNT(*) FROM send_ledger").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize("raw", ["", "[]", "{}", '{"schema": "x"}'])
def test_a_damaged_state_file_is_reported_and_never_sends(w, raw):
    w.enable(mon(9))
    (w.data / M.STATE_FILE).write_text(raw)
    os.chmod(w.data / M.STATE_FILE, 0o600)
    assert w.run(mon(12)) == "state_invalid" and w.sent == []


@pytest.mark.parametrize("to", ["", "Telegram", "telegram:123", "a b", "--list", "x" * 40])
def test_only_a_home_channel_platform_can_be_chosen(w, to):
    with pytest.raises(M.MonitorError, match="invalid_platform"):
        M.enable(w.data, to=to, hermes=HERMES, service="own", now=mon(9))


@pytest.mark.parametrize("rc,want", [(0, "sent"), (1, "unconfirmed"), (2, "not_sent")])
def test_hermes_send_is_called_for_the_ruby_profile(w, monkeypatch, rc, want):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return subprocess.CompletedProcess(cmd, rc)
    monkeypatch.setattr(subprocess, "run", run)
    w.enable(mon(9))
    assert M.hermes_send(w.data, M.load(w.data), M.ALERT) == want
    assert seen["cmd"] == [HERMES, "send", "--quiet", "--to", "telegram", M.ALERT]
    assert seen["env"]["HERMES_HOME"] == str(w.data.parent) and seen["env"]["HERMES_DISABLE_LAZY_INSTALLS"] == "1"
    for exc, got in ((FileNotFoundError(), "not_sent"), (subprocess.TimeoutExpired("x", 1), "unconfirmed")):
        monkeypatch.setattr(subprocess, "run", lambda *a, exc=exc, **k: (_ for _ in ()).throw(exc))
        assert M.hermes_send(w.data, M.load(w.data), M.ALERT) == got


def test_it_does_not_need_rubys_job_model_or_hermes_modules():
    """A fresh process loads the monitor without the tick, the model path or anything from Hermes."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import ruby.check_monitor; "
            "print([m for m in sys.modules if m.split('.')[0] in ('cron', 'gateway', 'hermes_cli', 'hermes_constants')"
            " or m in ('ruby.tick', 'ruby.judge', 'ruby.router')])")
    r = subprocess.run([sys.executable, "-B", "-c", code, str(REPO)], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "[]", r.stdout + r.stderr


# ---------- the installed entry, end to end with a fake `hermes` ----------

@pytest.mark.skipif(os.name == "nt", reason="the fake hermes is a shell script")
def test_installed_entry_sends_through_hermes_once(tmp_path):
    profile = tmp_path / "profiles" / "ruby"
    scripts, data = profile / "scripts", profile / "workspace"
    data.mkdir(parents=True)
    for rel, src in rubyctl.sources().items():
        (scripts / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, scripts / rel)
    log = tmp_path / "log"
    exe = tmp_path / "hermes"
    exe.write_text(f'#!/bin/sh\necho "$HERMES_HOME|$*" >> "{log}"\necho noise\n')
    exe.chmod(0o755)
    world = World(data)
    M.enable(data, to="telegram", hermes=str(exe), service="own", now=mon(9))
    world.tick(mon(9))

    def fire(at):
        r = subprocess.run([sys.executable, "-B", str(scripts / "ruby_monitor.py")], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "RUBY_NOW": at.isoformat()}, timeout=60)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    t = mon(9)
    while t < mon(11):
        fire(t)
        t += STEP
    assert log.read_text().splitlines() == [f"{profile}|send --quiet --to telegram {M.ALERT}"]
    assert not list(scripts.rglob("__pycache__"))


# ---------- monitorctl: the operating system's scheduler ----------

class Host:
    """Records scheduler calls; ``fail`` names a verb that fails."""

    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, cmd):
        self.calls.append(cmd)
        if "print" in cmd:                      # launchctl print: is it (still) loaded?
            return False
        return not (self.fail and self.fail in cmd)


@pytest.fixture
def P(tmp_path, monkeypatch):
    home = tmp_path / "her mes&%$"
    P = rubyctl.paths(home)
    P["profile"].mkdir(parents=True)
    assert permissions.make_private_dir(P["data"])
    P["scripts"].mkdir()
    (P["scripts"] / "ruby_monitor.py").write_text("# installed\n")
    monkeypatch.setattr(monitorctl, "user_home", lambda: tmp_path / "user")
    monkeypatch.setattr(monitorctl.rubyctl, "hermes_bin", lambda: str(tmp_path / "hermes"))
    (tmp_path / "hermes").write_text("")
    return P


@posix
def test_launchd_enable_and_disable(P, tmp_path):
    host = Host()
    assert monitorctl.enable(P, "telegram", own=False, now=mon(9), kind="launchd", call=host)
    (plist,) = (tmp_path / "user" / "Library" / "LaunchAgents").iterdir()
    doc = plistlib.loads(plist.read_bytes())
    assert doc["ProgramArguments"] == [sys.executable, "-B", str(P["scripts"] / "ruby_monitor.py")]
    assert doc["StartInterval"] == 600 and plist.stem == doc["Label"]
    assert host.calls[-1][:2] == ["launchctl", "bootstrap"] and host.calls[-1][-1] == str(plist)
    assert M.load(P["data"])["service"] == "launchd"
    monitorctl.disable(P, call=host)
    assert not plist.exists() and M.load(P["data"]) is None and any("bootout" in c for c in host.calls)


@posix
def test_systemd_units_quote_awkward_paths(P, tmp_path):
    host = Host()
    assert monitorctl.enable(P, "telegram", own=False, now=mon(9), kind="systemd", call=host)
    d = tmp_path / "user" / ".config" / "systemd" / "user"
    units = {p.suffix: p.read_text() for p in d.iterdir()}
    assert "OnUnitActiveSec=600" in units[".timer"] and "&%%$$/profiles/ruby/scripts/ruby_monitor.py" in units[".service"]
    assert host.calls[-1][:4] == ["systemctl", "--user", "enable", "--now"]
    monitorctl.disable(P, call=host)
    assert list(d.iterdir()) == [] and M.load(P["data"]) is None


@posix
@pytest.mark.parametrize("kind,verb", [("launchd", "bootstrap"), ("systemd", "enable")])
def test_a_scheduler_that_refuses_leaves_nothing_behind(P, tmp_path, kind, verb):
    with pytest.raises(M.MonitorError, match="scheduler_refused"):
        monitorctl.enable(P, "telegram", own=False, now=mon(9), kind=kind, call=Host(fail=verb))
    assert M.load(P["data"]) is None and not [p for p in (tmp_path / "user").rglob("*") if p.is_file()]


def test_without_a_supported_scheduler_the_user_gets_the_command(P, tmp_path, capsys):
    host = Host()
    assert monitorctl.enable(P, "telegram", own=True, now=mon(9), kind="launchd", call=host)
    assert monitorctl.enable(P, "telegram", own=False, now=mon(9), kind=None, call=host)
    assert "ruby_monitor.py" in capsys.readouterr().out and host.calls == []
    assert M.load(P["data"])["service"] == "own" and not (tmp_path / "user").exists()


@posix
def test_launchd_waits_for_the_old_run_to_end(P, monkeypatch):
    host = Host()
    monitorctl.enable(P, "telegram", own=False, now=mon(9), kind="launchd", call=host)
    left, order = [2], []

    def slow(cmd):
        order.append(cmd[1])
        if cmd[1] == "print":
            left[0] -= 1
            return left[0] >= 0
        return cmd[1] != "bootstrap" or left[0] < 0
    monkeypatch.setattr(monitorctl.time, "sleep", lambda s: None)
    monitorctl.enable(P, "telegram", own=False, now=mon(10), kind="launchd", call=slow)
    assert order == ["bootout", "print", "print", "print", "bootstrap"]


@posix
@pytest.mark.parametrize("missing", [None, ".timer"])
def test_systemd_without_a_user_session_can_still_be_removed(P, tmp_path, capsys, missing):
    monitorctl.enable(P, "telegram", own=False, now=mon(9), kind="systemd", call=Host())
    d = tmp_path / "user" / ".config" / "systemd" / "user"
    (d / "timers.target.wants").mkdir()
    (timer,) = d.glob("*.timer")
    (d / "timers.target.wants" / timer.name).symlink_to(timer)
    if missing:
        timer.unlink()
    monitorctl.disable(P, call=lambda cmd: False)
    assert not [p for p in d.rglob("*") if p.is_symlink() or p.is_file()] and M.load(P["data"]) is None
    assert "gone after a restart" in capsys.readouterr().out


@posix
def test_a_refused_choice_leaves_a_working_monitor_alone(P):
    host = Host()
    monitorctl.enable(P, "telegram", own=False, now=mon(9), kind="launchd", call=host)
    n = len(host.calls)
    with pytest.raises(M.MonitorError, match="invalid_platform"):
        monitorctl.enable(P, "telegram:123", own=False, now=mon(10), kind="launchd", call=host)
    assert len(host.calls) == n and M.load(P["data"])["to"] == "telegram"


def test_a_workspace_the_monitor_would_not_trust_is_refused_at_once(P, monkeypatch):
    def unsafe(path, *, limit):
        raise permissions.UnsafeStorage("unsafe_acl")
    monkeypatch.setattr(permissions, "read_private_file", unsafe)
    with pytest.raises(M.MonitorError, match="workspace_not_private"):
        monitorctl.enable(P, "telegram", own=True, now=mon(9), kind=None, call=Host())
    assert not (P["data"] / M.STATE_FILE).exists()


def test_enable_needs_the_installed_entry(P):
    (P["scripts"] / "ruby_monitor.py").unlink()
    with pytest.raises(M.MonitorError, match="not_installed"):
        monitorctl.enable(P, "telegram", own=True, now=mon(9), kind=None, call=Host())


def test_status_says_when_the_monitor_itself_is_not_running(P):
    now = mon(9)
    assert monitorctl.status_line(P, now) == "check monitor: off"
    monitorctl.enable(P, "telegram", own=True, now=now, kind=None, call=Host())
    assert "has not run yet" in monitorctl.status_line(P, now) and "NOT RUNNING" not in monitorctl.status_line(P, now)
    assert "NOT RUNNING" in monitorctl.status_line(P, now + timedelta(days=3))
    M.run(P["data"], now, send=None)                            # there is no store here
    assert "CAN'T CHECK" in monitorctl.status_line(P, now)
    assert "last ran" in monitorctl.status_line(P, now) and "NOT RUNNING" not in monitorctl.status_line(P, now)
    assert "NOT RUNNING" in monitorctl.status_line(P, now + timedelta(hours=2))


@pytest.mark.skipif(not (test_rubyctl.AGENT / "cron" / "jobs.py").exists(), reason="Hermes agent not present")
def test_the_command_line_round_trip_and_uninstall(tmp_path, monkeypatch):
    ctl, home = test_rubyctl.ctl, tmp_path
    data = home / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True)
    env = {"HOME": str(tmp_path / "user")}
    assert "VERIFY OK" in ctl(home, "install", extra_env=env).stdout
    assert "check monitor: off" in ctl(home, "status", extra_env=env).stdout
    r = ctl(home, "monitor", "enable", "--to", "telegram", "--own-scheduler", extra_env=env)
    assert r.returncode == 0 and "ruby_monitor.py" in r.stdout and "monitor: on" in r.stdout, r.stdout + r.stderr
    assert ctl(home, "monitor", "enable", extra_env=env).returncode == 2
    assert "check monitor: on" in ctl(home, "status", extra_env=env).stdout
    # A LaunchAgent this profile registered earlier goes too (the label is not loaded, so launchctl changes nothing).
    monkeypatch.setattr(monitorctl, "user_home", lambda: tmp_path / "user")
    (plist,) = monitorctl._files(rubyctl.paths(home))["launchd"]
    if os.name != "nt":                         # Windows never registers one
        plist.parent.mkdir(parents=True)
        plist.write_text("x")
    r = ctl(home, "uninstall", extra_env=env)
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    assert "remove that entry yourself" in r.stdout and not plist.exists() and not (data / M.STATE_FILE).exists() and not (data / M.LOCK_FILE).exists()
    assert not (home / "profiles" / "ruby" / "scripts" / "ruby_monitor.py").exists()


def test_package_and_uninstall_cover_the_monitor():
    assert {"ruby_monitor.py", "ruby/check_monitor.py"} <= set(rubyctl.sources())
    assert {M.STATE_FILE, M.LOCK_FILE} <= set(rubyctl.state_names())
