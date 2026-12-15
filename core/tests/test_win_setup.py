"""Native Windows port of rubyctl's practice-mode setup / status / verify and recovery (offline).

Runs on every platform. Windows-only logic is exercised by switching ``rubyctl._windows``; the real Win32 probes run
only on Windows; the subprocess round trip runs against the local Hermes checkout when one is present (located the
same way rubyctl locates it: HERMES_AGENT_DIR, else <platform default home>/hermes-agent) and skips with the exact
reason when the checkout or a platform-capable Ruby scheduler guard is missing. Every subprocess gets a disposable
HOME / USERPROFILE / LOCALAPPDATA / APPDATA / HERMES_HOME / temp dir and RUBY_NO_NETWORK=1; nothing touches a real
Hermes home, and the fake ``hermes`` CLI never runs the real one.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO

import rubyctl

ON_WINDOWS = os.name == "nt"
windows_only = pytest.mark.skipif(not ON_WINDOWS, reason="real Win32 behaviour; native Windows only")

AGENT = rubyctl.agent_dir()   # resolved before any test swaps the environment


def _agent_python() -> str:
    py = rubyctl.venv_exe(AGENT, "python")
    return str(py) if py.exists() else sys.executable


PY = _agent_python()


@pytest.fixture
def as_windows(monkeypatch):
    monkeypatch.setattr(rubyctl, "_windows", lambda: True)


@pytest.fixture
def as_posix(monkeypatch):
    monkeypatch.setattr(rubyctl, "_windows", lambda: False)


# ---------------------------------------------------------------- Hermes paths


def test_default_home_windows_is_localappdata(as_windows, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.delenv("HERMES_AGENT_DIR", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "some-profile"))   # a profile home is never taken as the root
    assert rubyctl.default_hermes_home() == tmp_path / "Local" / "hermes"
    assert rubyctl.agent_dir() == tmp_path / "Local" / "hermes" / "hermes-agent"


def test_default_home_windows_without_localappdata(as_windows, monkeypatch, tmp_path):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(rubyctl.Path, "home", classmethod(lambda cls: tmp_path))
    assert rubyctl.default_hermes_home() == tmp_path / "AppData" / "Local" / "hermes"


def test_default_home_posix_unchanged(as_posix, monkeypatch, tmp_path):
    monkeypatch.setattr(rubyctl.sys, "platform", "darwin")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "ignored"))
    monkeypatch.setattr(rubyctl.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("HERMES_AGENT_DIR", raising=False)
    assert rubyctl.default_hermes_home() == tmp_path / ".hermes"
    assert rubyctl.agent_dir() == tmp_path / ".hermes" / "hermes-agent"


def test_default_home_linux_resolution(as_posix, monkeypatch, tmp_path):
    monkeypatch.setattr(rubyctl.sys, "platform", "linux")
    monkeypatch.setattr(rubyctl.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("HERMES_ROOT_HOME", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    assert rubyctl.default_hermes_home() == tmp_path / ".hermes"

    profile_only = tmp_path / "profile"
    profile_only.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(profile_only))
    assert rubyctl.default_hermes_home() == tmp_path / ".hermes"

    root_home = tmp_path / "opt-data"
    (root_home / "profiles").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(root_home))
    assert rubyctl.default_hermes_home() == root_home

    explicit = tmp_path / "explicit-root"
    monkeypatch.setenv("HERMES_ROOT_HOME", str(explicit))
    assert rubyctl.default_hermes_home() == explicit


def test_agent_dir_linux_fallback_to_sys_prefix(as_posix, monkeypatch, tmp_path):
    monkeypatch.setattr(rubyctl.sys, "platform", "linux")
    monkeypatch.delenv("HERMES_AGENT_DIR", raising=False)
    monkeypatch.delenv("HERMES_ROOT_HOME", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setattr(rubyctl.Path, "home", classmethod(lambda cls: tmp_path))
    agent = tmp_path / "opt-hermes"
    (agent / "cron").mkdir(parents=True)
    venv = agent / ".venv"
    venv.mkdir()
    monkeypatch.setattr(rubyctl.sys, "prefix", str(venv))
    assert rubyctl.agent_dir() == agent


def test_agent_dir_override(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_AGENT_DIR", str(tmp_path / "agent"))
    assert rubyctl.agent_dir() == tmp_path / "agent"


def test_hermes_bin_windows_venv_scripts(as_windows, monkeypatch, tmp_path):
    agent = tmp_path / "agent"
    exe = agent / "venv" / "Scripts" / "hermes.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setenv("HERMES_AGENT_DIR", str(agent))
    monkeypatch.delenv("RUBY_HERMES_BIN", raising=False)
    assert rubyctl.hermes_bin() == str(exe)
    assert rubyctl.venv_exe(agent, "python") == agent / "venv" / "Scripts" / "python.exe"
    exe.unlink()   # no venv launcher: fall back to PATH (which resolves hermes.exe / hermes.cmd through PATHEXT)
    monkeypatch.setattr(rubyctl.shutil, "which", lambda name: str(tmp_path / "bin" / "hermes.exe"))
    assert rubyctl.hermes_bin() == str(tmp_path / "bin" / "hermes.exe")
    monkeypatch.setenv("RUBY_HERMES_BIN", str(tmp_path / "fake.cmd"))
    assert rubyctl.hermes_bin() == str(tmp_path / "fake.cmd")


def test_hermes_bin_posix_venv_bin(as_posix, monkeypatch, tmp_path):
    agent = tmp_path / "agent"
    exe = agent / "venv" / "bin" / "hermes"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    monkeypatch.setenv("HERMES_AGENT_DIR", str(agent))
    monkeypatch.delenv("RUBY_HERMES_BIN", raising=False)
    assert rubyctl.hermes_bin() == str(exe)


# ---------------------------------------------------------------- scheduler / CLI command lines


def test_profile_command_line_windows(as_windows):
    profile = Path("C:\\Users\\Test User\\AppData\\Local\\hermes\\profiles\\ruby")
    line = rubyctl.with_profile_home(profile, "hermes cron resume <job id>")
    assert line == f'cmd /c "set HERMES_HOME={profile}&& hermes cron resume <job id>"'
    assert "$" not in line   # pastes into PowerShell unchanged (nothing for it to expand)


def test_profile_command_line_posix(as_posix):
    from pathlib import PurePosixPath
    line = rubyctl.with_profile_home(PurePosixPath("/h/profiles/ruby"), "hermes cron pause <job id>")
    assert line == "HERMES_HOME=/h/profiles/ruby hermes cron pause <job id>"


@windows_only
@pytest.mark.parametrize("shell", ["cmd", "powershell"])
def test_profile_command_line_runs_in_cmd_and_powershell(tmp_path, shell):
    """Real shells: the printed line sets HERMES_HOME (path spaces included) for its one command, pasted unchanged
    into cmd.exe or Windows PowerShell."""
    profile = tmp_path / "with space" / "profiles" / "ruby"
    line = rubyctl.with_profile_home(profile, "set HERMES_HOME")   # `set NAME` lists the variable without % expansion
    env = {k: v for k, v in os.environ.items() if k.upper() != "HERMES_HOME"}
    if shell == "cmd":   # a string, not a list: list2cmdline's \" escaping is not cmd.exe syntax
        argv = f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /c {line}'
    else:
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if ps is None:
            pytest.skip("no PowerShell on PATH")
        argv = [ps, "-NoProfile", "-NonInteractive", "-Command", line]
    r = subprocess.run(argv, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
    assert r.returncode == 0 and f"HERMES_HOME={profile}" in r.stdout, (argv, r.stdout, r.stderr)


def test_admin_report_without_credentials_makes_no_call(monkeypatch, tmp_path):
    """status / verify on a fresh practice install: no Telegram credentials, so the diagnostic never opens a socket."""
    import ruby.sender as sender

    def boom(*a, **k):
        raise AssertionError("network transport called without credentials")

    monkeypatch.setattr(sender, "urllib_transport", boom)
    assert rubyctl.admin_report(tmp_path).startswith("telegram admin check skipped")


def test_redirected_home_refusal_names_resolution_on_windows(as_windows, monkeypatch, tmp_path, capsys):
    (tmp_path / "real").mkdir()
    spelled = tmp_path / "real" / ".." / "real"
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "status", "--hermes-home", str(spelled)])
    assert rubyctl.main() == 2
    out = capsys.readouterr().out
    assert out.startswith("REFUSED: redirected Hermes home (") and "resolves to" in out


# ---------------------------------------------------------------- disposable subprocess environment


def _env(tmp: Path, **extra: str) -> dict:
    keep = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "OS"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    home, tmpd = tmp / "userhome", tmp / "tmp"
    for d in (home, tmpd, home / "AppData" / "Local", home / "AppData" / "Roaming"):
        d.mkdir(parents=True, exist_ok=True)
    env.update({"HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local"),
                "APPDATA": str(home / "AppData" / "Roaming"), "HERMES_HOME": str(tmp / "unused-hermes-home"),
                "TMPDIR": str(tmpd), "TEMP": str(tmpd), "TMP": str(tmpd), "RUBY_NO_NETWORK": "1",
                "HERMES_AGENT_DIR": str(AGENT), "PYTHONDONTWRITEBYTECODE": "1", "HERMES_MACHINE_ID": "test"})
    env.update(extra)
    return env


def _py(tmp: Path, code: str, *argv: str, **extra: str) -> subprocess.CompletedProcess:
    """Run *code* with rubyctl importable, argv = ["rubyctl.py", *argv]."""
    boot = (f"import sys; sys.path.insert(0, {str(REPO)!r}); sys.argv = ['rubyctl.py', *{list(argv)!r}]\n" + code)
    return subprocess.run([PY, "-c", boot], capture_output=True, text=True, timeout=180, cwd=str(tmp),
                          env=_env(tmp, **extra), stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")


GUARD_MISSING = "sys.modules['ruby.ideas'] = None   # the scheduler guard cannot load on this platform\n"
RUN_MAIN = "import rubyctl; sys.exit(rubyctl.main())\n"


def test_scheduler_guard_unavailable_fails_closed(tmp_path):
    """A Ruby scheduler guard that cannot load (e.g. a POSIX-only lock import on native Windows) refuses every
    scheduler command with a reason, writes nothing, and the operator's freeze (HOLD) still works."""
    home = tmp_path / "root"
    profile = home / "profiles" / "ruby"
    profile.mkdir(parents=True)
    for cmd, rc in (("status", 1), ("verify", 1), ("install", 2), ("upgrade", 2), ("reschedule", 2),
                    ("uninstall", 2)):
        r = _py(tmp_path, GUARD_MISSING + RUN_MAIN, cmd, "--hermes-home", str(home))
        assert r.returncode == rc, (cmd, r.stdout, r.stderr)
        assert "REFUSED: Ruby scheduler guard unavailable on this platform" in r.stdout, (cmd, r.stdout, r.stderr)
        assert "Traceback" not in r.stderr, (cmd, r.stderr)
    assert sorted(p.name for p in profile.iterdir()) == [], "nothing may be written while the guard is unavailable"
    r = _py(tmp_path, GUARD_MISSING + RUN_MAIN, "hold", "--hermes-home", str(home))
    assert r.returncode == 0 and (profile / "workspace" / "HOLD").exists(), r.stdout + r.stderr
    r = _py(tmp_path, GUARD_MISSING + RUN_MAIN, "unhold", "--hermes-home", str(home))
    assert r.returncode == 0 and not (profile / "workspace" / "HOLD").exists(), r.stdout + r.stderr


def test_status_lines_survive_non_utf8_console(tmp_path):
    """Windows pipes (SSH, redirection) use the ANSI code page; the rhythm status lines carry '·' and '👎'."""
    data = tmp_path / "ws"
    data.mkdir()
    r = _py(tmp_path, RUN_MAIN, "rhythm", "status", "--data-dir", str(data), PYTHONIOENCODING="cp1252")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rhythm mode" in r.stdout and "\\U0001f44e" in r.stdout and "UnicodeEncodeError" not in r.stderr
    # Negative control: without the console guard the same command crashes on this encoding.
    r = _py(tmp_path, "import rubyctl; rubyctl._safe_console = lambda: None; sys.exit(rubyctl.main())\n",
            "rhythm", "status", "--data-dir", str(data), PYTHONIOENCODING="cp1252")
    assert r.returncode != 0 and "UnicodeEncodeError" in r.stderr


def test_profile_config_yaml_read_as_utf8_regardless_of_locale(tmp_path):
    """Hermes writes config.yaml as UTF-8; Windows' default text encoding is the ANSI code page (cp1252 cannot even
    decode byte 0x9D). Forced here with a non-UTF-8 locale where the platform allows it."""
    try:
        import yaml  # noqa: F401
    except ImportError:
        pytest.skip("PyYAML not available to this Python")
    home = tmp_path / "root"
    profile = home / "profiles" / "ruby"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_bytes("# nota bene: ŝ ‘quoted’\nplugins:\n  enabled: [ruby_feedback]\n"
                                          .encode("utf-8"))
    code = ("import locale, rubyctl, json\n"
            f"P = rubyctl.paths(rubyctl.Path({str(home)!r}))\n"
            "print(json.dumps({'enc': locale.getpreferredencoding(False), 'on': rubyctl.plugin_enabled(P)}))\n")
    extra = {} if ON_WINDOWS else {"PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "LC_ALL": "C", "LANG": "C"}
    r = _py(tmp_path, code, **extra)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["on"] is True
    if out["enc"].lower().replace("-", "") in ("utf8",):
        pytest.skip(f"could not force a non-UTF-8 default encoding here ({out['enc']}); positive read checked only")


# ---------------------------------------------------------------- recovery (uninstall) on Windows semantics


def test_busy_probe_reports_held_state_and_skips_links(tmp_path):
    data = tmp_path / "ws"
    (data / "ideas").mkdir(parents=True)
    (data / "ruby.db").write_text("x")
    (data / "ideas" / "registry.json").write_text("{}")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ruby.db").write_text("not Ruby's")
    try:
        (data / "ideas" / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass   # unprivileged Windows: no symlinks; the link case is then simply absent
    held = {data / "ruby.db"}
    seen = []

    def probe(p):
        seen.append(p)
        return p not in held

    state = [data / "ruby.db", data / "ideas"]
    assert rubyctl.busy_state_files(state, probe=probe) == [str(data / "ruby.db")]
    assert all(outside not in p.parents and p != outside for p in seen), "links must never be followed"
    assert data / "ideas" / "registry.json" in seen


def test_busy_probe_is_a_noop_on_posix(as_posix, tmp_path):
    (tmp_path / "ruby.db").write_text("x")
    assert rubyctl.busy_state_files([tmp_path / "ruby.db"]) == []


def _ideas_dir(tmp_path: Path) -> tuple[Path, Path]:
    src = tmp_path / "ws" / "ideas"
    src.mkdir(parents=True)
    (src / "registry.json").write_text('{"routines": []}')
    (src / "results.jsonl").write_text("")
    (src / ".lock").write_text("")
    archive = tmp_path / "archive"
    archive.mkdir()
    return src, archive


def _rename_refusing(monkeypatch, refused: set):
    real = os.rename

    def fake(a, b, *args, **kwargs):
        if Path(a) in refused:
            raise PermissionError(5, "Access is denied (simulated: open handle inside)", str(a))
        return real(a, b, *args, **kwargs)

    monkeypatch.setattr(rubyctl.os, "rename", fake)


def test_windows_archive_defers_held_ideas_lock(as_windows, monkeypatch, tmp_path, capsys):
    src, archive = _ideas_dir(tmp_path)
    _rename_refusing(monkeypatch, {src})
    post: dict = {}
    rubyctl._archive_one(src, archive / "ideas", post, ".lock")
    assert post["ideas_dir"] == src
    assert sorted(p.name for p in (archive / "ideas").iterdir()) == ["registry.json", "results.jsonl"]
    assert [p.name for p in src.iterdir()] == [".lock"]
    post["ok"] = ["UNINSTALL OK: test"]
    assert rubyctl._finish_deferred(post, ".lock") == 0
    assert not src.exists() and "UNINSTALL OK: test" in capsys.readouterr().out


def test_windows_deferred_cleanup_keeps_late_ideas_writes(as_windows, monkeypatch, tmp_path, capsys):
    src, archive = _ideas_dir(tmp_path)
    _rename_refusing(monkeypatch, {src})
    post: dict = {}
    rubyctl._archive_one(src, archive / "ideas", post, ".lock")
    (src / "registry.json").write_text('{"late": true}')   # a writer got the lock after ours was released
    post["ok"] = ["UNINSTALL OK: test"]
    assert rubyctl._finish_deferred(post, ".lock") == 1
    out = capsys.readouterr().out
    assert "UNINSTALL INCOMPLETE" in out and "UNINSTALL OK" not in out
    assert (src / "registry.json").read_text() == '{"late": true}'


def test_windows_archive_never_copies_a_held_file(as_windows, monkeypatch, tmp_path):
    db = tmp_path / "ws" / "ruby.db"
    db.parent.mkdir(parents=True)
    db.write_text("live")
    (tmp_path / "archive").mkdir()
    _rename_refusing(monkeypatch, {db})
    with pytest.raises(PermissionError):
        rubyctl._archive_one(db, tmp_path / "archive" / "ruby.db", None, ".lock")
    assert db.read_text() == "live" and not (tmp_path / "archive" / "ruby.db").exists()


def test_posix_archive_unchanged(as_posix, tmp_path):
    src, archive = _ideas_dir(tmp_path)
    post: dict = {}
    rubyctl._archive_one(src, archive / "ideas", post, ".lock")
    assert not src.exists() and (archive / "ideas" / ".lock").exists() and post == {}


@windows_only
def test_win_probe_detects_open_sqlite_and_file_handles(tmp_path):
    import sqlite3

    db = tmp_path / "ruby.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    try:
        assert rubyctl.busy_state_files([db]) == [str(db)]
    finally:
        conn.close()
    assert rubyctl.busy_state_files([db]) == []
    f = tmp_path / "config.json"
    f.write_text("{}")
    with open(f, encoding="utf-8"):
        held = rubyctl.busy_state_files([tmp_path])
        assert str(f) in held and set(held) <= {str(f), str(tmp_path)}, held
    assert rubyctl.busy_state_files([tmp_path]) == []
    assert rubyctl.busy_state_files([tmp_path / "missing"]) == []


@windows_only
def test_win_unlink_clears_readonly_attribute(tmp_path):
    f = tmp_path / "ruby_tick.py"
    f.write_text("# installed")
    os.chmod(f, stat.S_IREAD)
    rubyctl._unlink(f)
    assert not f.exists()


# ---------------------------------------------------------------- practice-mode round trip (real cron store API)

FAKE_HERMES_PY = r'''
# Fake `hermes plugins enable|disable <name>` with the real resolution rule: the plugin must exist under
# $HERMES_HOME/plugins/<name>; enable puts it on plugins.enabled (off .disabled), disable the reverse.
import os, sys
from pathlib import Path
try:
    import yaml
    _load = yaml.safe_load
    _dump = yaml.safe_dump
except ImportError:
    import io
    from ruamel.yaml import YAML
    _y = YAML(typ="safe")
    _load = _y.load
    def _dump(doc):
        buf = io.StringIO()
        _y.dump(doc, buf)
        return buf.getvalue()
home = Path(os.environ["HERMES_HOME"])
with open(os.environ["FAKE_HERMES_LOG"], "a", encoding="utf-8") as fh:
    fh.write(str(home) + " " + " ".join(sys.argv[1:]) + "\n")
verb, name = sys.argv[2], sys.argv[3]
if not (home / "plugins" / name / "plugin.yaml").exists():
    print(f"No plugin named '{name}'.")
    sys.exit(1)
cfg = home / "config.yaml"
doc = (_load(cfg.read_text(encoding="utf-8")) or {}) if cfg.exists() else {}
plugins = doc.setdefault("plugins", {})
enabled, disabled = set(plugins.get("enabled") or ()), set(plugins.get("disabled") or ())
if verb == "enable":
    enabled.add(name); disabled.discard(name)
else:
    enabled.discard(name); disabled.add(name)
plugins.update(enabled=sorted(enabled), disabled=sorted(disabled))
cfg.write_text(_dump(doc), encoding="utf-8")
'''


def _fake_hermes(tmp: Path) -> tuple[Path, Path]:
    script = tmp / "fake_hermes.py"
    script.write_text(FAKE_HERMES_PY, encoding="utf-8")
    if ON_WINDOWS:   # CreateProcess cannot run a shebang script; a .cmd shim can be (cmd.exe runs it)
        exe = tmp / "fake-hermes.cmd"
        exe.write_text(f'@"{PY}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp / "fake-hermes"
        exe.write_text(f'#!/bin/sh\nexec "{PY}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe, tmp / "fake-hermes.log"


def _guard_probe(tmp: Path) -> str | None:
    """None when Ruby's scheduler guard works on this platform; else the refusal it prints."""
    empty = tmp / "probe-root"
    empty.mkdir()
    r = _py(tmp, RUN_MAIN, "status", "--hermes-home", str(empty))
    if r.returncode == 0 and "not installed" in r.stdout:
        return None
    return (r.stdout + r.stderr).strip()[-400:]


def _ruby_jobs(profile: Path) -> list[dict]:
    path = profile / "cron" / "jobs.json"
    jobs = json.loads(path.read_text(encoding="utf-8")).get("jobs", []) if path.exists() else []
    return [j for j in jobs if str(j.get("name", "")).startswith("[ruby]")]


@pytest.mark.skipif(not (AGENT / "cron" / "jobs.py").exists(), reason=f"Hermes agent not present at {AGENT}")
def test_practice_mode_round_trip(tmp_path):
    reason = _guard_probe(tmp_path)
    if reason is not None:
        pytest.skip(f"Ruby scheduler guard not usable on this platform yet (locking lane): {reason}")
    exe, log = _fake_hermes(tmp_path)
    extra = {"RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log)}
    env_home = Path(_env(tmp_path)["LOCALAPPDATA"]) / "hermes" if ON_WINDOWS else Path(_env(tmp_path)["HOME"]) / ".hermes"
    home = env_home   # the platform default root of the disposable environment
    profile = home / "profiles" / "ruby"
    profile.mkdir(parents=True)

    def ctl(*args: str, default_home: bool = False, code: str = RUN_MAIN) -> subprocess.CompletedProcess:
        argv = list(args) if default_home else [*args, "--hermes-home", str(home)]
        return _py(tmp_path, code, *argv, **extra)

    r = ctl("install", "--dry-run")
    assert r.returncode == 0 and "DRY RUN" in r.stdout and "PAUSED until explicit opt-in" in r.stdout, r.stdout + r.stderr
    assert not (profile / "scripts").exists() and not (profile / "workspace" / "manifest.json").exists()

    r = ctl("install")
    assert r.returncode == 0 and "VERIFY OK" in r.stdout, r.stdout + r.stderr
    assert "mode shadow (ramp week1; set by install-default" in r.stdout
    hint = (f'cmd /c "set HERMES_HOME={profile}&& hermes cron resume <job id>"' if ON_WINDOWS
            else f"HERMES_HOME={profile} hermes cron resume <job id>")
    assert hint in r.stdout, r.stdout
    jobs = _ruby_jobs(profile)
    assert len(jobs) == 3 and all(j["enabled"] is False and j["state"] == "paused" and j["next_run_at"] is None
                                  for j in jobs), jobs
    assert all(j["no_agent"] is True and j["deliver"] == "local" for j in jobs)
    assert log.read_text(encoding="utf-8").splitlines() == [f"{profile} plugins enable ruby_feedback"]
    assert not (home / "plugins").exists() and not (home / "cron").exists(), "root home untouched"

    r = ctl("status", default_home=True)   # read-only: the default root must be the platform's Hermes home
    assert r.returncode == 0 and "VERIFY OK" in r.stdout and "hold: off" in r.stdout, r.stdout + r.stderr
    assert "telegram admin check skipped: no Telegram credentials" in r.stdout
    assert ctl("verify").returncode == 0

    assert ctl("hold").returncode == 0
    assert "hold: ON" in ctl("status").stdout
    assert ctl("unhold").returncode == 0
    assert "hold: off" in ctl("status").stdout
    r = ctl("mode")
    assert r.returncode == 0 and r.stdout.startswith("mode shadow"), r.stdout + r.stderr

    # Recovery: an uninstall that finds Ruby's state held open refuses before removing anything.
    busy = "import rubyctl; rubyctl.busy_state_files = lambda state, probe=None: [str(state[0])]\n" + RUN_MAIN
    r = ctl("uninstall", code=busy)
    assert r.returncode == 2 and "REFUSED: Ruby state is in use" in r.stdout, r.stdout + r.stderr
    assert (profile / "workspace" / "manifest.json").exists() and len(_ruby_jobs(profile)) == 3
    assert ctl("verify").returncode == 0

    r = ctl("uninstall", "--dry-run")
    assert r.returncode == 0 and "DRY RUN" in r.stdout
    r = ctl("uninstall")
    assert r.returncode == 0 and "UNINSTALL OK" in r.stdout, r.stdout + r.stderr
    archives = sorted((profile / "ruby-archive").iterdir())
    assert len(archives) == 1
    assert (archives[0] / "manifest.json").exists() and (archives[0] / "ideas").is_dir()
    assert (archives[0] / "config.json").exists()
    assert not (profile / "workspace" / "ideas").exists() and not (profile / "workspace" / "manifest.json").exists()
    assert _ruby_jobs(profile) == [] and not (profile / "scripts" / "ruby").exists()
    assert not (profile / "plugins" / "ruby_feedback").exists()

    r = ctl("status")
    assert r.returncode == 0 and "not installed" in r.stdout
    assert ctl("verify").returncode == 1
    r = ctl("uninstall")
    assert r.returncode == 0 and "nothing to uninstall" in r.stdout, r.stdout + r.stderr
    shutil.rmtree(tmp_path / "tmp", ignore_errors=True)
