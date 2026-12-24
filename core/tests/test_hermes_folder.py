"""Where Ruby's connections look for the installed Hermes (``ruby.paths.hermes_agent_dir``).

TickTick, Gmail, Google Calendar, Todoist through Hermes and the Ideas engine import Hermes' own code. They looked only
in ``~/.hermes/hermes-agent``, so on Windows (``%LOCALAPPDATA%\\hermes``) and in the Hermes container (``/opt/hermes``)
they were unavailable unless ``HERMES_AGENT_DIR`` was set. Folders here are made up; no Hermes code is imported.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ruby import ideas, paths, ticktick_mcp
from ruby.collectors import hosted_read

NAMES = ("HERMES_AGENT_DIR", "HERMES_HOME", "HERMES_ROOT_HOME", "HERMES_DATA_DIR_SUFFIX", "LOCALAPPDATA")
CORE = Path(__file__).resolve().parents[1]


def checkout(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "hermes_constants.py").write_text("", encoding="utf-8")
    return path


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A computer with no Hermes anywhere: empty user home, foreign interpreter, no importable Hermes."""
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: user))
    monkeypatch.setattr(paths.sys, "prefix", str(tmp_path / "python"))
    monkeypatch.setattr(paths, "_module_dir", lambda: None)
    monkeypatch.setattr(paths, "_platform", lambda: "darwin")
    return user


def everywhere() -> set:
    return {paths.hermes_agent_dir(), hosted_read._agent_dir(), ideas._agent_dir()}


def test_the_usual_folder_is_used_as_before(machine):
    agent = checkout(machine / ".hermes" / "hermes-agent")
    assert everywhere() == {agent}


def test_the_setting_wins_even_when_the_folder_is_missing(machine, monkeypatch, tmp_path):
    checkout(machine / ".hermes" / "hermes-agent")
    monkeypatch.setenv("HERMES_AGENT_DIR", str(tmp_path / "chosen"))
    assert everywhere() == {tmp_path / "chosen"}


def test_an_empty_setting_counts_as_none(machine, monkeypatch):
    monkeypatch.setenv("HERMES_AGENT_DIR", "  ")
    agent = checkout(machine / ".hermes" / "hermes-agent")
    assert everywhere() == {agent}


@pytest.mark.parametrize("named", [True, False], ids=["LOCALAPPDATA", "no-LOCALAPPDATA"])
def test_windows(machine, monkeypatch, tmp_path, named):
    monkeypatch.setattr(paths, "_platform", lambda: "win32")
    base = tmp_path / "Local" if named else machine / "AppData" / "Local"
    if named:
        monkeypatch.setenv("LOCALAPPDATA", str(base))
    agent = checkout(base / "hermes" / "hermes-agent")
    assert everywhere() == {agent}


def test_the_container_through_the_running_python(machine, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "_platform", lambda: "linux")
    opt = checkout(tmp_path / "opt" / "hermes")
    (opt / ".venv").mkdir()
    monkeypatch.setattr(paths.sys, "prefix", str(opt / ".venv"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "data" / "profiles" / "ruby"))
    assert everywhere() == {opt}


def test_an_installed_hermes_module_is_the_last_resort(machine, monkeypatch, tmp_path):
    src = checkout(tmp_path / "src")
    monkeypatch.setattr(paths, "_module_dir", lambda: src)
    assert everywhere() == {src}


def test_a_hermes_home_elsewhere_with_its_own_checkout(machine, monkeypatch, tmp_path):
    root = tmp_path / "moved"
    monkeypatch.setenv("HERMES_HOME", str(root / "profiles" / "ruby"))
    agent = checkout(root / "hermes-agent")
    assert everywhere() == {agent}


def test_a_folder_without_hermes_in_it_is_passed_over(machine, monkeypatch, tmp_path):
    (machine / ".hermes" / "hermes-agent").mkdir(parents=True)
    monkeypatch.setattr(paths, "_platform", lambda: "linux")
    opt = checkout(tmp_path / "opt" / "hermes")
    monkeypatch.setattr(paths.sys, "prefix", str(opt / ".venv"))
    assert everywhere() == {opt}


def test_the_running_python_counts_only_on_linux(machine, monkeypatch, tmp_path):
    monkeypatch.setattr(paths.sys, "prefix", str(checkout(tmp_path / "project") / ".venv"))
    assert everywhere() == {machine / ".hermes" / "hermes-agent"}


def test_an_unreadable_folder_does_not_end_the_search(machine, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "_platform", lambda: "linux")
    opt = checkout(tmp_path / "opt" / "hermes")
    monkeypatch.setattr(paths.sys, "prefix", str(opt / ".venv"))
    real = Path.is_file

    def is_file(self):
        if machine in self.parents:
            raise PermissionError(13, "no")
        return real(self)
    monkeypatch.setattr(paths.Path, "is_file", is_file)
    assert everywhere() == {opt}


def test_the_module_lookup_runs_only_when_nothing_else_was_found(machine, monkeypatch):
    agent = checkout(machine / ".hermes" / "hermes-agent")
    monkeypatch.setattr(paths, "_module_dir", lambda: pytest.fail("not needed"))
    assert everywhere() == {agent}


def test_a_broken_import_finder_is_not_fatal(monkeypatch):
    def broken(name):
        raise RuntimeError("finder")
    monkeypatch.setattr(paths.importlib.util, "find_spec", broken)
    assert paths._module_dir() is None


def test_a_data_suffix_does_not_hide_the_usual_folder(machine, monkeypatch):
    monkeypatch.setenv("HERMES_DATA_DIR_SUFFIX", "-two")
    agent = checkout(machine / ".hermes" / "hermes-agent")
    assert everywhere() == {agent}
    own = checkout(machine / ".hermes-two" / "hermes-agent")
    assert everywhere() == {own}


def test_nothing_found_names_the_usual_folder(machine):
    assert everywhere() == {machine / ".hermes" / "hermes-agent"}


def test_an_unrelated_python_or_home_is_not_taken_for_hermes(machine, monkeypatch, tmp_path):
    (tmp_path / "project" / ".venv").mkdir(parents=True)
    monkeypatch.setattr(paths.sys, "prefix", str(tmp_path / "project" / ".venv"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "project" / "homes" / "one"))
    checkout(tmp_path / "project" / "hermes-agent")      # HERMES_HOME is not a profile: no root is guessed from it
    assert everywhere() == {machine / ".hermes" / "hermes-agent"}


def test_the_module_lookup_does_not_import_hermes(tmp_path):
    """``_module_dir`` in a fresh process: finds the file, runs nothing in it, survives a Python without it."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "hermes_constants.py").write_text("raise SystemExit('imported')", encoding="utf-8")
    code = ("import sys; sys.path[:0] = sys.argv[1:]; from ruby import paths; d = paths._module_dir(); "
            "print(d, 'hermes_constants' in sys.modules)")
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")}
    for extra, want in (([str(src)], str(src)), ([], "None")):
        out = subprocess.run([sys.executable, "-S", "-c", code, str(CORE), *extra], capture_output=True, text=True,
                             env=env, cwd=tmp_path).stdout
        assert out.strip() == f"{want} False"


def test_ticktick_hands_the_folder_to_its_child(machine, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "_platform", lambda: "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    agent = checkout(tmp_path / "Local" / "hermes" / "hermes-agent")
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    monkeypatch.setattr(ticktick_mcp, "_local", lambda server: tmp_path)
    monkeypatch.setattr(ticktick_mcp, "_authorization", lambda home, server: "x")
    seen = {}

    def child(argv, *, env, **kw):
        seen.update(env)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps([]).encode())
    monkeypatch.setattr(ticktick_mcp.subprocess, "run", child)
    assert ticktick_mcp.read_today("ticktick") == []
    assert seen["HERMES_AGENT_DIR"] == str(agent) and seen["LOCALAPPDATA"] == str(tmp_path / "Local")


def test_handsctl_uses_the_same_default_home_as_rubyctl(monkeypatch, tmp_path):
    """On Windows and in the container it looked in ``~/.hermes`` while rubyctl used the real one."""
    import handsctl
    import rubyctl
    monkeypatch.setattr(rubyctl, "default_hermes_home", lambda: tmp_path / "root")
    seen = []
    monkeypatch.setattr(handsctl, "hands_cmd", lambda home, *a: seen.append(home) or 0)
    assert handsctl.main(["status"]) == 0 and seen == [(tmp_path / "root").resolve()]
