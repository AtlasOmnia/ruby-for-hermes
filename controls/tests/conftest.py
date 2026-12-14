"""Backend tests against the REAL Hermes host app (``hermes_cli.web_server.app``) in a disposable synthetic root.

``scripts/run_backend_tests.sh`` creates the root (outside ``~/.hermes``), installs this plugin into the synthetic
``profiles/ruby`` (enabled in that profile's ``config.yaml``) and the Ruby candidate's scripts beside it, exports the
isolation variables and runs pytest with the Hermes test interpreter. The host mounts plugin routes at import time,
so nothing may import ``hermes_cli`` before this conftest has checked the scope.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("RC_SYNTH_ROOT", "/nonexistent"))
RUBY_HOME = ROOT / "profiles" / "ruby"
REAL_HERMES = Path.home().resolve() / ".hermes"


LAUNCH = Path(os.environ.get("HERMES_HOME", "")).name


def pytest_configure(config):
    home = Path(os.environ.get("HERMES_HOME", "")).resolve()
    if not ROOT.is_dir() or home not in (RUBY_HOME.resolve(), (ROOT / "profiles" / "assistant").resolve()):
        raise pytest.UsageError("run through scripts/run_backend_tests.sh (synthetic HERMES_HOME required)")
    if str(home).startswith(str(REAL_HERMES)):
        raise pytest.UsageError("refusing a HERMES_HOME under the real ~/.hermes")


def pytest_collection_modifyitems(config, items):
    """Each module declares the launch profile it needs (``LAUNCH_PROFILE``); the runner runs both."""
    for item in items:
        want = getattr(item.module, "LAUNCH_PROFILE", "ruby")
        if want != LAUNCH:
            item.add_marker(pytest.mark.skip(reason=f"needs launch profile {want} (runner runs it separately)"))


@pytest.fixture(scope="session")
def host():
    from fastapi.testclient import TestClient
    import hermes_cli.web_server as ws
    client = TestClient(ws.app)  # no lifespan: only the routes, the auth guard and the plugin mount
    token = ws._SESSION_TOKEN
    return client, {ws._SESSION_HEADER_NAME: token}


@pytest.fixture
def ruby_ws():
    ws = RUBY_HOME / "workspace"
    ctl = ws / "controls"
    for name in ("settings.json", "effective.json"):
        p = ctl / name
        if p.exists() or p.is_symlink():
            p.unlink()
    for name in ("HOLD", "STOP"):
        if (ws / name).exists():
            (ws / name).unlink()
    return ws
