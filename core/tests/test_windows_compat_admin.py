"""Windows practice compatibility for the group-admin warning: ``rubyctl status`` / ``verify`` run the fail-closed
``hermes_incompatibility`` pre-check before the Telegram admin check. With no Hermes checkout, or with one whose
``cron.jobs`` lacks a function Ruby uses or offers an unsupported call shape, they print ``INCOMPATIBLE Hermes at
<agent>: …`` and exit 1, never reaching verification or Telegram. The compatible path (warning printed, exit code
kept) is ``test_group_admin``, with an explicit synthetic host.

Independent of whatever Hermes checkout the test host provides: the absent-host cases hide every importable ``cron``
package (``sys.modules``, ``sys.path`` and meta-path finders such as an editable Hermes install in the interpreter's
venv) and point ``HERMES_AGENT_DIR`` (or the redirected default home) at a path that does not exist; the incompatible
cases inject explicit synthetic ``cron.jobs`` modules. Token, chat and user ids are invented; offline."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

import pytest

from send_helpers import FakeTelegram
from ruby import sender
from test_group_admin import TOKEN, _installed, compatible_hermes, member, synthetic_cron_jobs


def _is_cron(name: str) -> bool:
    return name == "cron" or name.startswith("cron.")


@pytest.fixture
def no_hermes_on_path(tmp_path, monkeypatch):
    """No ``cron`` package importable except through rubyctl's own ``agent_dir()`` insert; process state is restored
    afterwards (``cron_api`` writes ``HERMES_HOME`` and ``sys.path`` directly)."""
    saved = [n for n in sys.modules if _is_cron(n)]
    for name in saved:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "path", [p for p in sys.path
                                      if not ((Path(p or ".") / "cron").exists()
                                              or (Path(p or ".") / "cron.py").exists())])
    # A non-path finder (e.g. setuptools' editable-install finder for a Hermes checkout) maps ``cron`` regardless of
    # sys.path; only those that resolve it are hidden (asked by name; nothing is imported).
    monkeypatch.setattr(sys, "meta_path", [f for f in sys.meta_path if f is importlib.machinery.PathFinder
                                           or not hasattr(f, "find_spec") or f.find_spec("cron", None) is None])
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "process-hermes-home"))
    assert importlib.util.find_spec("cron") is None, "a cron package is still importable; cannot model no Hermes"
    yield
    for name in [n for n in sys.modules if _is_cron(n) and n not in saved]:
        del sys.modules[name]


def _run(monkeypatch, home: Path, cmd: str, tg: FakeTelegram) -> tuple[int, list]:
    import rubyctl
    verified: list = []
    monkeypatch.setattr(rubyctl, "verify_installed", lambda h, cj=None: verified.append(h) or 0)
    monkeypatch.setattr(sender, "urllib_transport", tg)
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", cmd, "--hermes-home", str(home)])
    return rubyctl.main(), verified


def _assert_refused_before_admin_check(out: str, rc: int, verified: list, tg: FakeTelegram) -> None:
    assert rc == 1
    assert out.startswith("INCOMPATIBLE Hermes at ") and "Nothing was changed." in out
    assert "not an administrator" not in out and "admin status" not in out and "WARNING" not in out
    assert verified == [] and tg.calls == [] and TOKEN not in out


@pytest.mark.parametrize("cmd", ["status", "verify"])
def test_absent_hermes_refuses_before_the_admin_check(tmp_path, monkeypatch, capsys, no_hermes_on_path, cmd):
    agent = tmp_path / "absent-hermes-agent"
    monkeypatch.setenv("HERMES_AGENT_DIR", str(agent))
    tg = FakeTelegram([member("member")])
    rc, verified = _run(monkeypatch, _installed(tmp_path), cmd, tg)
    out = capsys.readouterr().out
    _assert_refused_before_admin_check(out, rc, verified, tg)
    assert f"Hermes at {agent}: cron.jobs cannot be imported (ModuleNotFoundError)" in out
    assert not agent.exists()


@pytest.mark.parametrize("platform", [None, "linux"], ids=["host", "linux"])
def test_absent_default_hermes_is_the_redirected_home_not_a_live_install(tmp_path, monkeypatch, capsys,
                                                                         no_hermes_on_path, platform):
    """Without ``HERMES_AGENT_DIR`` the agent defaults below the redirected home (``LOCALAPPDATA`` on Windows,
    ``HOME`` elsewhere), so an isolated run refuses there instead of using a live Hermes install. The ``linux`` case
    runs rubyctl's Linux branch on any host; the interpreter's prefix is synthetic, since on Linux rubyctl also tries
    the checkout above the running venv (pytest is often run with the Hermes venv's Python)."""
    import rubyctl
    if platform is not None:
        monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "interpreter" / "venv"))
    user = tmp_path / "user"
    for var, sub in (("HOME", ""), ("USERPROFILE", ""), ("LOCALAPPDATA", "AppData/Local")):
        monkeypatch.setenv(var, str(user / sub))
    monkeypatch.delenv("HERMES_AGENT_DIR", raising=False)
    agent = rubyctl.agent_dir()
    assert agent == rubyctl.default_hermes_home() / "hermes-agent" and agent.is_relative_to(user)
    tg = FakeTelegram([member("member")])
    rc, verified = _run(monkeypatch, _installed(tmp_path), "verify", tg)
    out = capsys.readouterr().out
    _assert_refused_before_admin_check(out, rc, verified, tg)
    assert f"Hermes at {agent}: cron.jobs cannot be imported" in out


def test_hermes_checkout_without_a_cron_store_api_is_refused(tmp_path, monkeypatch, capsys, no_hermes_on_path):
    """A real import through ``agent_dir()``: the checkout has ``cron/jobs.py`` but only part of the API."""
    agent = tmp_path / "old-hermes-agent"
    (agent / "cron").mkdir(parents=True)
    (agent / "cron" / "__init__.py").write_text("")
    (agent / "cron" / "jobs.py").write_text("def get_job(job_id):\n    raise AssertionError('never called')\n")
    monkeypatch.setenv("HERMES_AGENT_DIR", str(agent))
    tg = FakeTelegram([member("member")])
    rc, verified = _run(monkeypatch, _installed(tmp_path), "status", tg)
    out = capsys.readouterr().out
    _assert_refused_before_admin_check(out, rc, verified, tg)
    assert f"Hermes at {agent}: it lacks cron.jobs.parse_schedule, " in out and "cron.jobs.create_job" in out
    assert "cron.jobs.get_job" not in out


def _no_args():
    raise AssertionError("never called")


@pytest.mark.parametrize("override,expected", [
    ({"create_job": None}, "it lacks cron.jobs.create_job."),
    ({"claim_job_for_fire": None}, "it lacks cron.jobs.claim_job_for_fire."),
    ({"get_job": _no_args}, "it has a call signature Ruby does not support for cron.jobs.get_job."),
    ({"parse_schedule": _no_args}, "it has a call signature Ruby does not support for cron.jobs.parse_schedule."),
    ({"remove_job": None, "pause_job": _no_args},
     "it lacks cron.jobs.remove_job and has a call signature Ruby does not support for cron.jobs.pause_job."),
], ids=["missing-create_job", "missing-claim_job_for_fire", "bad-get_job", "bad-parse_schedule", "missing-and-bad"])
@pytest.mark.parametrize("cmd", ["status", "verify"])
def test_incompatible_synthetic_hermes_refuses_before_the_admin_check(tmp_path, monkeypatch, capsys, cmd, override,
                                                                      expected):
    import rubyctl
    monkeypatch.setattr(rubyctl, "cron_api", lambda profile: synthetic_cron_jobs(**override))
    tg = FakeTelegram([member("member")])
    rc, verified = _run(monkeypatch, _installed(tmp_path), cmd, tg)
    out = capsys.readouterr().out
    _assert_refused_before_admin_check(out, rc, verified, tg)
    assert f"Hermes at {rubyctl.agent_dir()}: {expected}" in out


def test_synthetic_capability_fixture_is_compatible(tmp_path, compatible_hermes):
    """The fixture ``test_group_admin`` uses passes the real pre-check, so its warning tests exercise status / verify
    past it, not a stubbed pre-check."""
    import rubyctl
    assert rubyctl.hermes_incompatibility(rubyctl.paths(_installed(tmp_path).resolve())) is None