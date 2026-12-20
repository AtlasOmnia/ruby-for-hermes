"""Shared fixtures. Every test runs against a temporary data dir; nothing touches a real HERMES_HOME."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

REPO = Path(__file__).resolve().parents[1]  # pyproject puts the repo root on pythonpath
ET = ZoneInfo("America/New_York")


def et(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> datetime:
    """Aware wall-clock time in America/New_York."""
    return datetime(y, m, d, hh, mm, tzinfo=ET)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "workspace"
    d.mkdir()
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.delenv("RUBY_MODE", raising=False)
    monkeypatch.delenv("RUBY_GPU_LEASE", raising=False)
    monkeypatch.delenv("RUBY_NOW", raising=False)
    monkeypatch.delenv("HERMES_HOME", raising=False)  # never resolve a real profile home (.env) from a test
    monkeypatch.delenv("RUBY_PACKAGE_DIR", raising=False)
    return d


@pytest.fixture
def relay_data(data_dir, monkeypatch):
    """Create a fresh private directory, including inheritable Windows protection."""
    from ruby.missions import permissions
    d = data_dir / "relay"
    assert permissions.make_private_dir(d)
    monkeypatch.setenv("RUBY_DATA", str(d))
    return d
