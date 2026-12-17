"""Run from core: python -m examples.detection_demo. Synthetic, isolated, no jobs."""
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from ruby import detection, tick


CONFIRMATION = """Reservation ABC999 confirmed at INN42
Stay: 2026-12-03 to 2026-12-07; 4 guests; 2 queens; breakfast included
Total including taxes and fees: USD 900.00
Free cancellation before 2026-12-01T16:00:00-05:00"""


def main():
    with TemporaryDirectory() as root:
        data = Path(root) / "workspace"
        data.mkdir()
        os.environ.update(RUBY_DATA=str(data), HERMES_HOME=root, RUBY_MODE="shadow")
        (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
            "environment": "synthetic", "strict": True, "sources": {}}}))
        booking = detection.Confirmation("personal", False, 1, CONFIRMATION)
        inputs = (booking, booking, detection.Confirmation("work", True, 1, CONFIRMATION))
        practice = detection.PracticeFeed(os.urandom(32), "demo", 1, lambda: True, lambda: inputs)
        for minute in (0, 30):
            now = datetime(2026, 11, 23, 9, minute, tzinfo=ZoneInfo("America/New_York"))
            tick.run(now=now, practice_feed=practice)
            print(now.isoformat(), practice.result)
            if practice.result is None:
                raise SystemExit("Practice unavailable")


if __name__ == "__main__":
    main()
