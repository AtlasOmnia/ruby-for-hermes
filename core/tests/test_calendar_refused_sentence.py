"""Combine of #45: a request the calendar profile refused changed nothing, and the result sentence says so on its own
instead of counting it as "could not be confirmed". Invented in-memory journal only."""
import json
import sqlite3

import pytest

from ruby import provider_runtime, sender


@pytest.fixture
def world(tmp_path, monkeypatch):
    data = tmp_path / "profiles/ruby/workspace"
    data.mkdir(parents=True, mode=0o700)
    manifest = tmp_path / "profiles/ruby-calendar/workspace/calendar-manifest.json"
    manifest.parent.mkdir(parents=True, mode=0o700)
    manifest.write_text("{}")
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE day_events(id INTEGER PRIMARY KEY, request_id TEXT, status TEXT, kind TEXT, "
                 "shadow INTEGER, outcome TEXT, action TEXT)")
    monkeypatch.setattr(sender, "_service_stop_dir", lambda *a: None)
    monkeypatch.setattr(sender, "_firewall_refusal", lambda *a: None)
    monkeypatch.setattr(provider_runtime, "messages_fenced", lambda *a: False)
    sent = []

    def transport(url, body, timeout):
        sent.append(body["text"])
        return 200, json.dumps({"ok": True, "result": {"message_id": len(sent), "chat": {"id": 424242}}}).encode()
    yield conn, data, sent, transport
    conn.close()


def seed(conn, *statuses):
    for n, status in enumerate(statuses, 1):
        conn.execute("INSERT INTO day_events VALUES (?,?,?,'request',0,'requested','calendar.block.create')",
                     (n, f"invented-{n}", status))


def send(world):
    conn, data, sent, transport = world
    assert sender.send_text(sender.Credentials("synthetic-not-a-token", "424242"), "Ordinary check-in.", transport,
                            data=data, conn=conn).confirmed
    return sent[-1]


@pytest.mark.parametrize("statuses,sentence", [
    (("executed", "failed", "refused"), "Calendar update: 1 change confirmed; 1 change could not be confirmed; "
                                        "1 change was refused, so nothing changed for it."),
    (("refused", "rejected"), "Calendar update: 0 changes confirmed; 0 changes could not be confirmed; "
                              "2 changes were refused, so nothing changed for them."),
    (("executed", "failed"), "Calendar update: 1 change confirmed; 1 change could not be confirmed."),
])
def test_refused_is_said_separately_and_plainly(world, statuses, sentence):
    seed(world[0], *statuses)
    assert send(world) == "Ordinary check-in.\n\n" + sentence
    assert send(world) == "Ordinary check-in."                       # once
