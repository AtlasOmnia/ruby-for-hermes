"""Linux-port unit tests: YAML shim fallback, plugin_cli timeout retry, binding-less reconcile no-op."""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import rubyctl
from ruby import sender, yamlcompat


def test_yamlcompat_falls_back_to_ruamel(monkeypatch):
    import pytest
    pytest.importorskip('ruamel.yaml', reason='optional safe YAML fallback; exercised on Linux')
    monkeypatch.setitem(sys.modules, "yaml", None)
    doc = yamlcompat.safe_load("plugins:\n  enabled:\n  - ruby_feedback\n")
    assert doc == {"plugins": {"enabled": ["ruby_feedback"]}}


def test_plugin_cli_retries_once_on_timeout(monkeypatch, tmp_path):
    timeouts = []

    def fake_run(cmd, **kw):
        timeouts.append(kw["timeout"])
        if len(timeouts) == 1:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return SimpleNamespace(returncode=0, stdout="enabled", stderr="")

    monkeypatch.setattr(rubyctl, "hermes_bin", lambda: "hermes")
    monkeypatch.setattr(rubyctl.subprocess, "run", fake_run)
    ok, out = rubyctl.plugin_cli(tmp_path, "enable")
    assert ok is True and out == "enabled"
    assert timeouts == [120, 300]


def test_plugin_cli_fails_when_retry_also_times_out(monkeypatch, tmp_path):
    timeouts = []

    def fake_run(cmd, **kw):
        timeouts.append(kw["timeout"])
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(rubyctl, "hermes_bin", lambda: "hermes")
    monkeypatch.setattr(rubyctl.subprocess, "run", fake_run)
    ok, out = rubyctl.plugin_cli(tmp_path, "enable")
    assert ok is False and out == "TimeoutExpired"
    assert timeouts == [120, 300]


def test_reconcile_imsg_without_binding_is_a_noop(tmp_path):
    # With no iMessage binding present, reconciliation is a no-op on every OS: the code spawns whatever
    # `imsg_bin` a binding names (macOS `imsg` in production, a fake in tests), so it is not platform-gated.
    out = sender.reconcile_imsg(None, tmp_path, datetime.now(timezone.utc))
    assert out == {"reconciled": 0, "adopted": 0, "refused_service": 0}
