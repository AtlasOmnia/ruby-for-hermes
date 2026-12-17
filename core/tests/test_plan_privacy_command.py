"""Local configuration round trip; synthetic profile only."""
import json
import subprocess
import sys
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "rubyctl.py"


def test_plan_titles_command(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"other": "kept", "dayplan": {"mode": "off"}}))

    def run(*args):
        return subprocess.run([sys.executable, str(CLI), "dayplan", "titles", *args,
                               "--data-dir", str(tmp_path)], text=True, capture_output=True)

    default = run()
    assert default.returncode == 0 and "messages=protected" in default.stdout and "calendar=standard" in default.stdout
    assert run("calendar", "protected").returncode == 0
    assert run("messages", "private").returncode == 0
    current = run()
    assert current.returncode == 0 and "messages=private" in current.stdout and "calendar=protected" in current.stdout
    raw = path.read_bytes()
    assert run("calendar", "private").returncode == 2
    assert run("messages", "public").returncode == 2
    assert run("messages", "private", "unexpected").returncode == 2
    assert path.read_bytes() == raw
    assert run("messages", "protected").returncode == 0
    assert json.loads(path.read_text()) == {"other": "kept", "dayplan": {"mode": "off",
        "work_message_titles": "protected", "calendar_titles": "protected"}}
