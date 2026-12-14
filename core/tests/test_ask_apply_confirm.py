"""An approved (reply ``go``) ask-level Todoist reschedule gets exactly one truthful outcome message.

Repro: the reply ``go`` answers "Okay, doing it now." before anything ran; hands then executes (or refuses), but
``acting.collect`` only queued a report for ``act`` proposals, so the user never heard the outcome. Now the offer's
proposal gets one report from the executor's real response: "Applied: ..." only when hands executed, a "Not done"
line otherwise. The action is requested once; collecting again never sends again or re-requests.

Every record is invented. Todoist is ``fake_todoist.FakeTodoist`` on 127.0.0.1, Telegram is ``FakeTelegram``.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest

from acting_helpers import T0, incoming, queue_dirs
from fake_todoist import FakeTodoist
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, feedback, paths, sender, store
from ruby.hands import executor, protocol
from ruby.validate import Verdict

TYPE = "todoist.reschedule"


@pytest.fixture
def world(data_dir, tmp_path, monkeypatch):
    hands_data = tmp_path / "hands" / "workspace"
    root = queue_dirs(hands_data / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    with FakeTodoist() as fake:
        (hands_data / "hands.json").write_text(json.dumps({
            "todoist_base_url": fake.base_url, "ruby_workspace": str(data_dir),
            "grant_source": {"chat_id": CHAT, "user_ids": [CHAT]}}))
        monkeypatch.setenv("TODOIST_API_TOKEN", fake.token)
        yield data_dir, hands_data, root, fake


def _offer_and_go(data, fake):
    conn = store.open_store(data)
    acting.set_level(conn, TYPE, "ask", by="t", now=T0 - timedelta(days=1), override=True)
    task = fake.add("101", content="Invented chore", due_date="2026-11-20")
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                             text="An invented chore is overdue. Reply go and I'll move 1 Todoist task to Mon Nov 30 "
                                  "(undo within 24 h).", now=T0, band="weekday", expires_at=T0 + timedelta(hours=8))
    assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=FakeTelegram(),
                                revalidate=lambda x: Verdict(True), work_taint=False) == "confirmed"
    pid = acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask",
                                 plan=[{"id": "101", "seen": protocol.fingerprint(task), "due_date": "2026-11-30"}],
                                 origin_lane="personal", offer_id=oid, now=T0, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    mid = conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0]
    out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                        reply_to_message_id=mid, text="go", now=T0 + timedelta(minutes=2),
                                        sender_id=CHAT, allowed_users={CHAT}, message_id="980")
    assert out["request"] == "requested" and "done" not in out["confirm"].lower()
    return conn, pid


def _posts(fake):
    return [r for r in fake.requests if r[0] == "POST"]


def test_approved_reschedule_sends_one_applied_confirmation_and_never_repeats(world):
    data, hands_data, root, fake = world
    conn, pid = _offer_and_go(data, fake)
    assert len(incoming(root)) == 1
    executor.run_once(now=T0 + timedelta(minutes=3), data=hands_data)
    assert fake.tasks["101"]["due"]["date"] == "2026-11-30" and len(_posts(fake)) == 1
    cfg = paths.load_config(data)
    tg = FakeTelegram()
    out = acting.collect(conn, data, cfg, T0 + timedelta(minutes=5), transport=tg)
    assert out["executed"] == 1 and out["reports"] == 0 and tg.calls == []   # the normal 30 min spacing still holds
    out = acting.collect(conn, data, cfg, T0 + timedelta(minutes=31), transport=tg)
    assert out["reports"] == 1
    assert len(tg.texts()) == 1
    assert re.sub(r"^\[H\d+\] ", "", tg.texts()[0]).startswith("Applied: 1 Todoist task now due Mon Nov 30.")
    # a later tick: no second confirmation, no second request, no second write
    acting.collect(conn, data, cfg, T0 + timedelta(minutes=70), transport=tg)
    executor.run_once(now=T0 + timedelta(minutes=71), data=hands_data)
    assert len(tg.texts()) == 1 and incoming(root) == [] and len(_posts(fake)) == 1
    row = conn.execute("SELECT status, report_offer_id FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert row["status"] == "executed" and row["report_offer_id"] is not None


def test_approved_reschedule_that_hands_refuses_reports_not_done_once(world):
    data, hands_data, root, fake = world
    conn, pid = _offer_and_go(data, fake)
    fake.tasks["101"]["content"] = "Invented chore, edited after the offer"   # drift: hands must not write
    executor.run_once(now=T0 + timedelta(minutes=3), data=hands_data)
    assert _posts(fake) == [] and fake.tasks["101"]["due"]["date"] == "2026-11-20"
    cfg = paths.load_config(data)
    tg = FakeTelegram()
    out = acting.collect(conn, data, cfg, T0 + timedelta(minutes=5), transport=tg)
    assert out["refused"] == 1 and out["reports"] == 0 and tg.calls == []   # the normal 30 min spacing still holds
    out = acting.collect(conn, data, cfg, T0 + timedelta(minutes=31), transport=tg)
    assert out["reports"] == 1 and len(tg.texts()) == 1
    text = re.sub(r"^\[H\d+\] ", "", tg.texts()[0])   # the offer tag prefix
    assert text.startswith("Not done:") and "Applied" not in text and "now due" not in text
    assert "undo" not in text.lower()
    acting.collect(conn, data, cfg, T0 + timedelta(minutes=70), transport=tg)
    assert len(tg.texts()) == 1 and incoming(root) == [] and _posts(fake) == []
    row = conn.execute("SELECT status, code FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert (row["status"], row["code"]) == ("refused", "drift")
