"""Shared fakes for collector tests. Everything external (Almanac, HTTP, Mail) is injected; nothing is live."""
from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path

from conftest import et

FIX = Path(__file__).resolve().parent / "fixtures"
NOW = et(2026, 11, 23, 9, 0)  # Monday 09:00 ET


def load(name: str):
    return json.loads((FIX / name).read_text())


class FakeAlmanac:
    """Callable like the bridge runner: ``runner(request, timeout) -> dict``; records every request."""

    def __init__(self, answers: dict | None = None):
        self.answers = answers or {}
        self.calls: list[dict] = []

    def __call__(self, request: dict, timeout: float) -> dict:
        from ruby.collectors.almanac import AlmanacError
        self.calls.append(copy.deepcopy(request))
        ans = self.answers.get(request["op"])
        if ans is None:
            raise AlmanacError("bad_request", f'Unknown op "{request["op"]}".')
        if isinstance(ans, Exception):
            raise ans
        if callable(ans):
            return ans(request)
        return copy.deepcopy(ans)


class FakeHTTP:
    """``http(url, headers, timeout) -> (status, obj)`` keyed by URL prefix."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url: str, headers: dict, timeout: float):
        self.calls.append((url, dict(headers)))
        for prefix, ans in self.routes.items():
            if url.startswith(prefix):
                if isinstance(ans, Exception):
                    raise ans
                return copy.deepcopy(ans)
        return (404, {"error": "not found"})


MAIL_SCHEMA = """
CREATE TABLE mailboxes (ROWID INTEGER PRIMARY KEY, url TEXT);
CREATE TABLE addresses (ROWID INTEGER PRIMARY KEY, address TEXT, comment TEXT);
CREATE TABLE subjects (ROWID INTEGER PRIMARY KEY, subject TEXT);
CREATE TABLE messages (ROWID INTEGER PRIMARY KEY, message_id INTEGER, sender INTEGER, subject_prefix TEXT,
    subject INTEGER, summary INTEGER, date_sent INTEGER, date_received INTEGER, mailbox INTEGER, flags INTEGER,
    read INTEGER, flagged INTEGER, deleted INTEGER, list_id_hash INTEGER, automated_conversation INTEGER);
CREATE TABLE labels (message_id INTEGER, mailbox_id INTEGER);
"""

ACC_HOME = "11111111-1111-1111-1111-111111111111"
ACC_BIZ = "22222222-2222-2222-2222-222222222222"
ACC_WORK = "33333333-3333-3333-3333-333333333333"
ACCOUNTS = {ACC_HOME: {"name": "Home Mail Example", "email": "me@home.example"},
            ACC_BIZ: {"name": "Biz Mail Example", "email": "me@biz.example"},
            ACC_WORK: {"name": "Work Mail Example", "email": "me@work.example"}}


def build_mail_db(path: Path) -> Path:
    """Envelope Index *structure* with invented rows."""
    conn = sqlite3.connect(path)
    conn.executescript(MAIL_SCHEMA)
    boxes = [(1, f"imap://{ACC_HOME}/INBOX"), (2, f"imap://{ACC_BIZ}/%5BGmail%5D/All%20Mail"),
             (3, f"imap://{ACC_BIZ}/INBOX"), (4, f"ews://{ACC_WORK}/Inbox"), (5, f"imap://{ACC_HOME}/Sent")]
    conn.executemany("INSERT INTO mailboxes VALUES (?,?)", boxes)
    conn.executemany("INSERT INTO addresses VALUES (?,?,?)", [
        (1, "friend@pals.example", "A Friend"), (2, "no-reply@shop.example", "Shop"),
        (3, "client@customer.example", "Client"), (4, "colleague@work.example", "Colleague"),
        (5, "news@list.example", "Newsletter")])
    conn.executemany("INSERT INTO subjects VALUES (?,?)", [
        (1, "Dinner Saturday?"), (2, "Your order shipped"), (3, "Quote for next week"),
        (4, "Resident incident follow-up"), (5, "Weekly digest"), (6, "Old thing")])
    now = int(NOW.timestamp())
    h = 3600
    rows = [
        # ROWID, sender, prefix, subject, received, mailbox, read, flagged, deleted, list, automated
        (10, 1, "", 1, now - 2 * h, 1, 0, 0, 0, None, 0),     # personal unread, question -> needs_reply
        (11, 2, "", 2, now - 3 * h, 1, 0, 0, 0, None, 1),     # automated
        (12, 3, "Re: ", 3, now - 1 * h, 2, 0, 1, 0, None, 0),  # biz, Gmail All Mail + INBOX label, flagged
        (13, 4, "", 4, now - 4 * h, 4, 0, 0, 0, None, 0),     # work (work lane) unread
        (14, 4, "", 6, now - 5 * h, 4, 1, 1, 0, None, 0),     # work flagged
        (15, 5, "", 5, now - 2 * h, 1, 0, 0, 0, 77, 0),       # list mail
        (16, 1, "", 6, now - 30 * h, 1, 0, 0, 0, None, 0),    # older than 24h
        (17, 1, "", 6, now - 1 * h, 1, 1, 0, 0, None, 0),     # read, not flagged -> excluded
        (18, 1, "", 6, now - 1 * h, 1, 0, 0, 1, None, 0),     # deleted
        (19, 1, "", 6, now - 1 * h, 5, 0, 0, 0, None, 0),     # Sent box -> excluded
    ]
    conn.executemany("INSERT INTO messages (ROWID, sender, subject_prefix, subject, date_received, mailbox, read, "
                     "flagged, deleted, list_id_hash, automated_conversation, summary) VALUES "
                     "(?,?,?,?,?,?,?,?,?,?,?,999)", rows)
    conn.execute("INSERT INTO labels VALUES (12, 3)")
    conn.commit()
    conn.close()
    return path
