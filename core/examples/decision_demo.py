"""python -m examples.decision_demo from core. Fictional check-ins, no sender."""
from dataclasses import replace
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from examples.detection_demo import CONFIRMATION
from ruby import detection, interruptions, tick


def main():
    with TemporaryDirectory() as root:
        data = Path(root) / "workspace"
        data.mkdir()
        os.environ.update(RUBY_DATA=str(data), HERMES_HOME=root, RUBY_MODE="shadow")
        (data / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
            "environment": "synthetic", "strict": True, "sources": {}}}))
        item = detection.Confirmation("personal", False, 1, CONFIRMATION)
        secret = os.urandom(32)
        now = datetime(2026, 11, 23, 9, tzinfo=ZoneInfo("America/New_York"))
        for confidence, handled in [(95, False), (60, False), (95, False), (95, False), (95, True), (95, False)]:
            feed = detection.PracticeFeed(secret, "demo", 1, lambda: True, lambda: (item,))
            booked = feed.extract(item, now)
            quote = replace(booked.rate, total_minor=71400, source="fictional-rate")
            proof = interruptions.Evidence(booked.signal.key, 1, booked.signal.evidence, handled, confidence,
                                           quote, now, now + timedelta(minutes=10))
            feed.review = interruptions.Review(interruptions.Policy(90, 2500), lambda keys: {proof.key: proof}, lambda: now)
            tick.run(now=now, practice_feed=feed)
            if feed.result is None:
                raise SystemExit("Practice unavailable")
            print(now.isoformat(), feed.result)
            now += timedelta(minutes=30)


if __name__ == "__main__":
    main()
