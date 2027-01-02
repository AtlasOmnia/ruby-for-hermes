"""Offline parity probe for the dashboard reader, without a host or adapter."""
import json
import runpy
from datetime import datetime, timezone
from pathlib import Path

import pytest

PAST = "2026-01-02T01:00:00Z"
FUTURE = "2026-01-03T00:00:00Z"
NOW = datetime(2026, 1, 2, 2, tzinfo=timezone.utc)
INNER = {"by": "phone", "command": "pause", "set_at": "2026-01-02T00:00:00Z", "source": {}, "expires_at": PAST}


@pytest.mark.parametrize("kept,held", [
    (INNER, False), (dict(INNER, expires_at=FUTURE), True), (dict(INNER, command="stop", expires_at=None), True),
    (dict(INNER, command="stop"), True), (dict(INNER, command="unknown"), True), (dict(INNER, keeps=INNER), True),
    ({"by": "phone", "expires_at": PAST}, True), (None, True), ("stop", True),
])
def test_dashboard_retained_marker(tmp_path, kept, held):
    markers = runpy.run_path(str(Path(__file__).resolve().parents[1] / "dashboard" / "plugin_api.py"))["_markers"]
    ws = tmp_path / "workspace"
    ws.mkdir(mode=0o700)
    for command in ("pause_1h", "pause"):
        (ws / "HOLD").write_text(json.dumps(dict(INNER, v=1, by="ui", command=command, keeps=kept)))
        assert markers(tmp_path, NOW)["held"] is held
