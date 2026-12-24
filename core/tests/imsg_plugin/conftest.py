"""Shared synthetic fixtures. Nothing here is a real handle, chat or message; nothing reaches Messages or chat.db."""
from __future__ import annotations

import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2] / "plugins"
sys.path.insert(0, str(REPO / "ruby_imsg"))

HANDLE = "synthetic.user@example.invalid"
CHAT_GUID = f"iMessage;-;{HANDLE}"
ROWID = 7
NOW = datetime(2026, 1, 5, 15, 0, tzinfo=timezone.utc)


class Fake:
    def __init__(self, tmp: Path):
        self.dir = tmp
        self.scenario = tmp / "scenario.json"
        self.log = tmp / "imsg-log.jsonl"
        self.bin = tmp / "imsg"
        self.bin.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv[0] = 'imsg'\n"
                            f"runpy.run_path({str(Path(__file__).with_name('fake_imsg.py'))!r}, run_name='__main__')\n")
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IXUSR)
        self.set({})
        os.environ["FAKE_IMSG_SCENARIO"] = str(self.scenario)
        os.environ["FAKE_IMSG_LOG"] = str(self.log)

    def set(self, doc: dict) -> None:
        self.scenario.write_text(json.dumps(doc))

    def calls(self, method: str | None = None) -> list:
        if not self.log.exists():
            return []
        rows = [json.loads(x) for x in self.log.read_text().splitlines() if x.strip()]
        return [r for r in rows if method is None or r["method"] == method]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake(tmp_path)
    yield f
    monkeypatch.delenv("FAKE_IMSG_SCENARIO", raising=False)
    monkeypatch.delenv("FAKE_IMSG_LOG", raising=False)


def binding(tmp_path: Path, fake: Fake | None = None, **over) -> dict:
    doc = {"owner": "ruby", "chat_guid": CHAT_GUID, "chat_rowid": ROWID, "allowed_sender": HANDLE,
           "imsg_bin": str(fake.bin) if fake else "imsg", "ledger": str(tmp_path / "ledger.sqlite"),
           "send_timeout_s": 10}
    doc.update(over)
    return doc


@pytest.fixture
def cfg(tmp_path, fake):
    from imsgcore import config as icfg
    return icfg.parse(binding(tmp_path, fake), profile_home=tmp_path)


def msg(guid: str, *, text="hello", reply_to=None, sender=HANDLE, from_me=False, created=None, chat_id=ROWID,
        chat_guid=CHAT_GUID, is_group=False, rowid=100, **extra) -> dict:
    m = {"id": rowid, "chat_id": chat_id, "chat_guid": chat_guid, "chat_identifier": HANDLE, "is_group": is_group,
         "participants": [HANDLE], "guid": guid, "sender": sender, "is_from_me": from_me, "text": text,
         "created_at": (created or NOW).isoformat().replace("+00:00", "Z"), "attachments": [], "reactions": []}
    if reply_to is not None:
        m["reply_to_guid"] = reply_to
    m.update(extra)
    return m
