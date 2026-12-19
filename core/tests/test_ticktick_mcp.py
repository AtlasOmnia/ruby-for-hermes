"""TickTick is opt-in, scoped and read-only, including when Hermes is absent."""
import json
import subprocess

import pytest

from ruby import ticktick_mcp as tt


TOOL = "list_undone_tasks_by_time_query"
ENTRY = {"url": "https://mcp.ticktick.com", "auth": "oauth", "oauth": {"scope": "tasks:read"},
         "sampling": {"enabled": False}, "tools": {"include": [TOOL]}}


@pytest.fixture
def profile(tmp_path, monkeypatch):
    home = tmp_path / ".hermes/profiles/ruby"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_DATA", str(home / "workspace"))
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    monkeypatch.delenv("HERMES_SAFE_MODE", raising=False)
    return home / "config.yaml"


def put(profile, **changes):
    profile.write_text(json.dumps({"mcp_servers": {"my-tasks": {**ENTRY, **changes},
                                                  "other": {"command": "never-run"}}}))


def test_config_only(profile, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected launch"))
    put(profile)
    assert tt.configured("my-tasks") is True
    for name in ("other", "ticktick", "../my-tasks", None):
        assert tt.configured(name) is False
    monkeypatch.setenv("RUBY_DATA", str(profile.parents[1] / "other/workspace"))
    assert not tt.configured("my-tasks")
    monkeypatch.delenv("RUBY_DATA")
    monkeypatch.setenv("HERMES_SAFE_MODE", "1")
    assert not tt.configured("my-tasks")
    monkeypatch.delenv("HERMES_SAFE_MODE")
    profile.parents[2].joinpath("config.yaml").write_bytes(profile.read_bytes())
    monkeypatch.setenv("HERMES_HOME", str(profile.parents[2]))
    assert not tt.configured("my-tasks")


@pytest.mark.parametrize("bad", [{"url": "https://mcp.ticktick.com/"}, {"url": "https://mcp.ticktick.com@evil.invalid"},
    {"auth": "header"}, {"headers": {"Authorization": "private"}}, {"command": "bad"}, {"oauth": {}},
    {"oauth": {"scope": "tasks:read tasks:write"}}, {"enabled": False}, {"disabled": True},
    {"tools": {"include": []}}, {"tools": {"exclude": ["list_*"]}}, {"tools": {"include": ["create_task"]}},
    {"tools": {"include": False}}, {"verify": False}, {"transport": "sse"}])
def test_denied_before_launch(profile, monkeypatch, bad):
    put(profile, **bad)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected launch"))
    assert not tt.configured("my-tasks")
    with pytest.raises(RuntimeError, match="^ticktick_unavailable$"):
        tt.read_today("my-tasks")


def test_offline_and_alias_collision(profile, monkeypatch):
    put(profile)
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(RuntimeError, match="^ticktick_unavailable$"):
        tt.read_today("my-tasks")
    profile.write_text(json.dumps({"mcp_servers": {"my_tasks": ENTRY, "my.tasks": {"url": "unrelated"}}}))
    assert not tt.configured("my_tasks")


def test_bounded_and_sanitized(profile, monkeypatch):
    put(profile)
    from ruby import ticktick_setup
    workspace = profile.parent / "workspace"
    workspace.mkdir(mode=0o700)
    ticktick_setup.apply(workspace, enabled=True, server="my-tasks", lane="personal",
                         expected=ticktick_setup.status(workspace))
    def timeout(*args, **kwargs):
        assert 0 < kwargs["timeout"] <= 30
        raise subprocess.TimeoutExpired("private", 10, output=b"private")
    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="^ticktick_unavailable$") as exc:
        tt.read_today("my-tasks")
    assert exc.value.__context__ is None
