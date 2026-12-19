"""Exercise the offline demo entry points with redirected Windows-style output."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize(("module", "expected"), [
    ("integrations_demo", b"Ruby Controls -> Setup -> Connections."),
    ("notice_feedback_demo", b"One local label; delivery still unconfirmed, no receipt."),
])
def test_offline_demo_cli(tmp_path, module, expected):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH") if k in os.environ}
    for key in ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR"):
        env[key] = str(tmp_path)
    env["PYTHONIOENCODING"] = "cp1252:strict"
    result = subprocess.run([sys.executable, "-B", "-m", f"examples.{module}"],
                            cwd=Path(__file__).resolve().parents[1], env=env,
                            capture_output=True, timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert expected in result.stdout
