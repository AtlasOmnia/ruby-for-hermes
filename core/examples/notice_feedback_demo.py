"""Run from core: python -m examples.notice_feedback_demo. No host, delivery or existing profile."""
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import rubyctl
from ruby import native_jobs, native_offers, paths, sender, store
from ruby.validate import Verdict

START = datetime(2026, 12, 15, 15, tzinfo=timezone.utc)


class Clock(datetime):
    at = START

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz)


def demo(home):
    data = rubyctl.paths(home)["data"]
    data.mkdir(parents=True)
    paths.set_mode(data, "pilot", by="demo", now=START - timedelta(days=3))
    route = native_offers.NativeRoute("discord", "demo-route", lambda: True)

    def cli(*args):
        return rubyctl.notices_main([*args, "--hermes-home", str(home)])

    with closing(store.open_store(data)) as conn, patch.object(native_jobs, "route", return_value=route), \
            patch.object(rubyctl, "datetime", Clock):
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:1",
                                 text="Your library card renewal is due today.", now=START, band="weekday",
                                 kind="offer", shadow=False, expires_at=START + timedelta(hours=3))
        result = sender.deliver_offer(conn, oid, data=data, now=START, transport=object(), channel_binding=route,
                                      revalidate=lambda text: Verdict(True), work_taint=False)
        assert result == "unconfirmed"
        assert cli("review") == 0
        assert cli("feedback", "H1", "helpful") == 0
        assert cli("feedback", "H1", "not-helpful") == 0
        paths.hold_path(data).touch()
        print("During HOLD:")
        assert cli("feedback", "H1", "helpful") == 1
        paths.hold_path(data).unlink()
        Clock.at = START + timedelta(hours=3)
        print("After expiry:")
        assert cli("feedback", "H1", "helpful") == 1
        assert [tuple(r) for r in conn.execute("SELECT source, label FROM feedback")] == [("native_owner", "not_useful")]
        assert tuple(conn.execute("SELECT status, message_ref FROM deliveries").fetchone()) == ("unconfirmed", None)
        print("One local label; delivery still unconfirmed, no receipt.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, patch.dict(
        os.environ, {"HOME": tmp, "USERPROFILE": tmp, "PATH": os.defpath}, clear=True
    ):
        demo(Path(tmp).resolve())
