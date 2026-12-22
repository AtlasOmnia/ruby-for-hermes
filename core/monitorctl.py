"""``rubyctl monitor``: turn the opt-in check monitor (``ruby.check_monitor``) on and off and register it with the
operating system's scheduler: a LaunchAgent on macOS, a systemd user timer on Linux. Anywhere else (Windows, a
container without systemd) or with ``--own-scheduler`` nothing is registered and the command to schedule is printed.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import rubyctl
from ruby import check_monitor as M
from ruby import store

ENTRY = "ruby_monitor.py"
SECONDS = int(M.EVERY.total_seconds())
UNLOAD_WAIT_S = 25          # launchd ends a running job within 20 s of a bootout


def user_home() -> Path:
    return Path.home()


def _call(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def scheduler(call=_call) -> str | None:
    if sys.platform == "darwin":
        return "launchd"
    if sys.platform.startswith("linux") and shutil.which("systemctl") \
            and call(["systemctl", "--user", "show-environment"]):
        return "systemd"
    return None


def _label(P: dict) -> str:
    return "ruby-check-monitor-" + hashlib.sha256(str(P["profile"]).encode()).hexdigest()[:8]


def _files(P: dict) -> dict[str, list[Path]]:
    name, home = _label(P), user_home()
    units = home / ".config" / "systemd" / "user"
    return {"launchd": [home / "Library" / "LaunchAgents" / f"{name}.plist"],
            "systemd": [units / f"{name}.service", units / f"{name}.timer"]}


def command(P: dict) -> list[str]:
    return [sys.executable, "-B", str(P["scripts"] / ENTRY)]


def _unit_word(text: str) -> str:
    """One quoted ExecStart word: systemd expands ``%`` and ``$`` and reads backslash escapes."""
    for a, b in (("\\", "\\\\"), ('"', '\\"'), ("%", "%%"), ("$", "$$")):
        text = text.replace(a, b)
    return f'"{text}"'


def _start(P: dict, kind: str, call) -> bool:
    files, name = _files(P)[kind], _label(P)
    files[0].parent.mkdir(parents=True, exist_ok=True)
    if kind == "launchd":
        files[0].write_bytes(plistlib.dumps({
            "Label": name, "ProgramArguments": command(P), "StartInterval": SECONDS, "RunAtLoad": True,
            "ProcessType": "Background", "StandardOutPath": os.devnull, "StandardErrorPath": os.devnull}))
        return call(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(files[0])])
    files[0].write_text("[Unit]\nDescription=Ruby check monitor\n\n[Service]\nType=oneshot\nExecStart="
                        + " ".join(map(_unit_word, command(P))) + "\n", encoding="utf-8")
    files[1].write_text("[Unit]\nDescription=Ruby check monitor\n\n[Timer]\nOnActiveSec=60\n"
                        f"OnUnitActiveSec={SECONDS}\nAccuracySec=30\n\n[Install]\nWantedBy=timers.target\n",
                        encoding="utf-8")
    return call(["systemctl", "--user", "daemon-reload"]) and \
        call(["systemctl", "--user", "enable", "--now", f"{name}.timer"])


def _stop(P: dict, call) -> bool:
    """Unregister whatever this profile's monitor registered; nothing registered = no call. The files always go, so
    nothing starts again after the next login; ``False``: the scheduler could not be told now (no user session)."""
    done = True
    name = _label(P)
    for kind, files in _files(P).items():
        if not any(os.path.lexists(f) for f in files):
            continue
        if kind == "launchd":
            target = f"gui/{os.getuid()}/{name}"
            call(["launchctl", "bootout", target])
            end = time.monotonic() + UNLOAD_WAIT_S      # a run still ending would make the next bootstrap fail
            while (loaded := call(["launchctl", "print", target])) and time.monotonic() < end:
                time.sleep(0.5)
            done = done and not loaded
        else:
            done = call(["systemctl", "--user", "disable", "--now", f"{name}.timer"]) and done
            files = [*files, files[1].parent / "timers.target.wants" / files[1].name]
        for f in files:
            f.unlink(missing_ok=True)
        if kind == "systemd":
            call(["systemctl", "--user", "daemon-reload"])
    return done


def enable(P: dict, to: str, *, own: bool, now: datetime, kind: str | None, call=_call) -> bool:
    if not (P["scripts"] / ENTRY).is_file():
        raise M.MonitorError("not_installed")
    service = "own" if own or kind is None else kind
    hermes = shutil.which(rubyctl.hermes_bin()) or rubyctl.hermes_bin()
    M.enable(P["data"], to=to, hermes=hermes, service=service, now=now)     # refuses a bad choice before any change
    _stop(P, call)
    if service == "own":
        words = command(P)
        print("Have your own scheduler run this every 10 minutes (20 at most), as this user:\n  "
              + (subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)))
    elif not _start(P, service, call):
        _stop(P, call)
        M.disable(P["data"])
        print("The check monitor is off now: the system's scheduler did not accept it. Try again, or use "
              "--own-scheduler.")
        raise M.MonitorError("scheduler_refused")
    return True


def disable(P: dict, *, call=_call) -> None:
    """Also ``rubyctl uninstall``. Without its state a run that is still scheduled does nothing."""
    own = False
    if os.path.lexists(P["data"] / M.STATE_FILE):
        try:
            own = M.load(P["data"])["service"] == "own"
        except M.MonitorError:
            own = True                       # unreadable: remind anyway
    M.disable(P["data"])
    if not _stop(P, call):
        print("check monitor: off. The system's scheduler could not be reached; its entry does nothing now and is "
              "gone after a restart.")
    if own:
        print("check monitor: off. If you added it to your own scheduler, remove that entry yourself.")


def status_line(P: dict, now: datetime) -> str:
    try:
        st = M.load(P["data"])
    except M.MonitorError as exc:
        return f"check monitor: {exc} (run `rubyctl monitor disable`, then enable it again)"
    if st is None:
        return "check monitor: off"
    line = f"check monitor: on, alerts go to your {st['to']} home channel; "
    seen = store.parse_iso(st["last_run_at"] or st["enabled_at"])
    age = int((store.to_utc(now) - store.to_utc(seen)).total_seconds() // 60)
    line += f"last ran {age} min ago" if st["last_run_at"] else "it has not run yet"
    if age * 60 > 2.5 * SECONDS:
        line += " (NOT RUNNING: " + ("check your own scheduler)" if st["service"] == "own" else "enable it again)")
    if st["last_result"] == "unreadable":
        line += "; it CAN'T CHECK: Ruby's settings or database can't be read"
    if st["alert"]:
        line += f"; Ruby's checks are stopped, alert {st['alert']['result']}"
    return line


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="rubyctl.py monitor", allow_abbrev=False)
    ap.add_argument("verb", choices=["status", "enable", "test", "disable"])
    ap.add_argument("--to", metavar="PLATFORM", help="enable: the platform whose Hermes home channel gets the alert")
    ap.add_argument("--own-scheduler", action="store_true", help="enable: register nothing, print the command to run")
    ap.add_argument("--hermes-home", default=str(rubyctl.default_hermes_home()))
    a = ap.parse_args(argv)
    if (a.verb == "enable") != (a.to is not None) or (a.own_scheduler and a.verb != "enable"):
        ap.error("usage: monitor enable --to PLATFORM [--own-scheduler] | status | test | disable")
    home = Path(a.hermes_home).expanduser().absolute()
    if refusal := rubyctl._redirected_home(home):
        print(refusal)
        return 2
    P = rubyctl.paths(home)
    if not P["data"].is_dir():
        print(f"REFUSED: Ruby is not installed at {P['profile']}")
        return 2
    now = datetime.now(timezone.utc)
    try:
        if a.verb == "enable":
            enable(P, a.to, own=a.own_scheduler, now=now, kind=scheduler())
            print("Send yourself a test with `rubyctl monitor test`. Turn it off with `rubyctl monitor disable`.")
        elif a.verb == "disable":
            disable(P)
        elif a.verb == "test":
            st = M.load(P["data"])
            if st is None:
                raise M.MonitorError("off")
            result = M.hermes_send(P["data"], st, M.TEST)
            print(f"test message: {result}")
            return 0 if result == "sent" else 1
    except M.MonitorError as exc:
        print(f"error: {exc}")
        return 1
    print(status_line(P, now))
    return 0
