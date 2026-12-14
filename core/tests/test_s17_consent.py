"""S17b — useful ≠ apply (plan Phase 2.2) and agent-free grant issuance (Phase 1.4).

👍 is feedback everywhere; applying needs an explicit reply bound to the exact message: ``go`` on today's plan
message, ``go`` / ``do it`` on an ask-level action offer. The plugin path (an authenticated Telegram update) is the
only issuer of grants; a tick never writes one. Invented world: test_dayplan_live's Monday + test_acting's offer.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from child_env import privacy_gaps
from dayplan_helpers import blocks, events, q, run, t
from s17_helpers import USER
from send_helpers import CHAT, FakeTelegram
from test_dayplan_live import (CAL, _conn, check_msg, incoming, plan_msg, planned, queues, react,  # noqa: F401
                               reply)


def go(data_dir, message_id, now, *, text="go", sender=USER, allowed=(USER,), msg="901"):
    from ruby import feedback
    conn = _conn(data_dir)
    try:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_id, text=text, now=now,
                                             sender_id=sender, allowed_users=set(allowed), message_id=msg)
    finally:
        conn.close()


def grants(root):
    return [json.loads(p.read_text()) for p in sorted((root / "grants").glob("*.json"))]


# ---------- Day Driver plan ----------

def test_plan_text_asks_for_go_not_a_reaction(data_dir, queues):
    planned(data_dir)
    text = events(data_dir, "ping", ping_kind="plan_offer", outcome="sent")[0]["text"]
    assert "Reply go" in text and "👍" not in text


def test_thumbs_up_on_plan_is_feedback_only(data_dir, queues):
    calq, handq = queues
    planned(data_dir)
    out = react(data_dir, plan_msg(data_dir), t(8, 5))
    assert out and out.get("target") == "dayplan" and not out.get("accepted")
    assert incoming(calq) == [] and grants(calq) == [] and grants(handq) == []
    assert q(data_dir, "SELECT accepted_at FROM day_plans")[0]["accepted_at"] is None


def test_go_reply_issues_one_exact_grant_per_request(data_dir, queues):
    from ruby.hands import authority
    calq, _ = queues
    planned(data_dir)
    out = go(data_dir, plan_msg(data_dir), t(8, 5))
    assert out["target"] == "dayplan" and out["accepted"] is True and out["confirm"]
    docs = {d["request_id"]: d for d in incoming(calq)}
    gs = grants(calq)
    assert len(docs) == 3 and len(gs) == 3
    for g in gs:
        d = docs[g["request_id"]]
        assert g["action_type"] == d["action_type"] == "calendar.block.create"
        assert g["params_sha256"] == authority.params_sha256(d["params"])
        assert g["source"] == {"chat_id": CHAT, "message_id": "901", "user_id": USER}
        issued, expires = (authority.parse_ts(g[k]) for k in ("issued_at", "expires_at"))
        assert issued == t(8, 5) and expires - issued <= timedelta(hours=2) and expires <= t(0, 0, day=24)
        assert privacy_gaps(calq / "grants" / f"{g['grant_id']}.json", 0o600) == []
    assert go(data_dir, plan_msg(data_dir), t(8, 6))["accepted"] is False      # a second go changes nothing
    assert len(incoming(calq)) == 3 and len(grants(calq)) == 3


def test_plan_grant_never_outlives_the_local_day(data_dir, queues):
    from ruby.hands import authority
    calq, _ = queues
    w, r, tg = planned(data_dir)
    assert authority.plan_grant_expiry(t(23, 0)) == t(0, 0, day=24)
    assert authority.plan_grant_expiry(t(8, 5)) == t(10, 5)


@pytest.mark.parametrize("kw", [dict(sender=None), dict(sender="31337"), dict(allowed=()), dict(text="go!!! now"),
                                dict(text="yes"), dict(text="👍")])
def test_go_needs_the_exact_word_from_the_authorized_user(data_dir, queues, kw):
    calq, _ = queues
    planned(data_dir)
    go(data_dir, plan_msg(data_dir), t(8, 5), **kw)
    assert incoming(calq) == [] and grants(calq) == []


def test_go_on_a_nudge_or_unknown_message_is_not_a_plan_acceptance(data_dir, queues):
    calq, _ = queues
    planned(data_dir)
    assert go(data_dir, "55555", t(8, 5)) is None
    assert incoming(calq) == []


def test_go_is_refused_when_the_plan_changed_since_the_message(data_dir, queues):
    calq, _ = queues
    planned(data_dir)
    conn = _conn(data_dir)
    try:
        conn.execute("UPDATE day_blocks SET start = ?, end = ? WHERE ref = 'todoist:1'",
                     ("2026-11-23T16:00:00+00:00", "2026-11-23T16:30:00+00:00"))
    finally:
        conn.close()
    out = go(data_dir, plan_msg(data_dir), t(8, 5))
    assert out["accepted"] is False and out.get("reason") == "plan_changed"
    assert incoming(calq) == [] and grants(calq) == []


def test_go_after_a_stop_on_a_plan_offered_before_it_is_void(data_dir, queues):
    from ruby import phone
    calq, _ = queues
    planned(data_dir)
    phone.write_stop(data_dir, command="stop", now=t(8, 3), source={"chat_id": CHAT, "message_id": "2",
                                                                   "user_id": USER})
    out = go(data_dir, plan_msg(data_dir), t(8, 5))
    assert out["accepted"] is False and out.get("reason") == "stopped"
    assert incoming(calq) == [] and grants(calq) == []


def test_consent_given_before_stop_does_not_revive_after_resume(data_dir, queues):
    from ruby import phone
    calq, _ = queues
    w, r, tg = planned(data_dir)
    go(data_dir, plan_msg(data_dir), t(8, 5))
    phone.write_stop(data_dir, command="stop", now=t(8, 6), source={"chat_id": CHAT, "message_id": "3",
                                                                   "user_id": USER})
    # HOLD lifted again (resume): the old acceptance must not drive block pings or new requests
    before = len(incoming(calq))
    for hh, mm in ((9, 10), (9, 40), (10, 30), (11, 30)):
        run(t(hh, mm), w, r, tg)
    assert [e for e in events(data_dir, "ping") if e["outcome"] == "sent" and e["ping_kind"] != "plan_offer"] == []
    assert len(incoming(calq)) == before


# ---------- the grant issuer is agent-free: ticks never write grants ----------

def test_ticks_never_issue_grants_and_reply_driven_requests_do(data_dir, queues):
    calq, _ = queues
    w, r, tg = planned(data_dir)
    go(data_dir, plan_msg(data_dir), t(8, 5))
    issued = {g["request_id"] for g in grants(calq)}
    run(t(9, 10), w, r, tg)
    run(t(9, 40), w, r, tg)
    mid = check_msg(data_dir)
    assert {g["request_id"] for g in grants(calq)} == issued           # ticks wrote none
    from ruby import feedback
    conn = _conn(data_dir)
    try:
        out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                            from_bot=False, reply_to_message_id=mid, text="done", now=t(9, 45),
                                            sender_id=USER, allowed_users={USER}, message_id="950")
    finally:
        conn.close()
    assert out["kind"] == "close"
    done = [d for d in incoming(calq) if d["action_type"] == "calendar.block.mark_done"]
    assert len(done) == 1
    g = [g for g in grants(calq) if g["request_id"] == done[0]["request_id"]]
    assert len(g) == 1 and g[0]["source"]["message_id"] == "950"
    # no reply on later checks: the tick's no-reply moves are requested without any grant (standing policy only)
    for hh, mm in ((10, 30), (11, 0), (11, 30), (12, 0), (13, 0)):
        run(t(hh, mm), w, r, tg)
    granted = {g["request_id"] for g in grants(calq)}
    for d in incoming(calq):
        if d["action_type"] == "calendar.block.move":
            assert d["request_id"] not in granted


def test_only_agent_free_modules_call_the_grant_writer():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "ruby"
    callers = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.py")
                     if "write_grant(" in p.read_text(encoding="utf-8"))
    assert callers == ["hands/authority.py", "issuer.py"]


# ---------- hands ask offers ----------

def _ask_offer(data):
    from datetime import datetime
    from ruby import acting, sender, store
    from ruby.validate import Verdict
    conn = store.open_store(data)
    T0 = datetime.fromisoformat("2026-11-27T09:00:00-05:00")
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                             text="A task offer", now=T0, band="weekday", expires_at=T0 + timedelta(hours=8))
    assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=FakeTelegram(),   # R6 r3 recorded pin edit:
                                revalidate=lambda x: Verdict(True), work_taint=False) == "confirmed"   # no model call
    mid = conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0]
    pid = acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="ask",
                                 plan=[{"id": "101", "seen": "0123456789abcdef", "due_date": "2026-11-30"}],
                                 origin_lane="personal", offer_id=oid, now=T0, reason_ref="todoist:101",
                                 evidence_sources=["todoist"])
    return conn, oid, mid, pid, T0


@pytest.fixture
def hands_pilot(data_dir, tmp_path, monkeypatch):
    from ruby import paths
    from ruby.hands import queue as hq
    from send_helpers import write_env
    root = tmp_path / "hands" / "workspace" / "queue"
    hq.ensure(root)
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    from datetime import datetime
    paths.set_mode(data_dir, "pilot", by="t", now=datetime.fromisoformat("2026-10-27T09:00:00-05:00"))
    write_env(data_dir.parent)
    return data_dir, root


def test_thumbs_up_on_an_ask_offer_makes_no_request(hands_pilot):
    from ruby import feedback
    data, root = hands_pilot
    conn, oid, mid, pid, T0 = _ask_offer(data)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=mid, emojis=["👍"], now=T0 + timedelta(minutes=1))
    assert list((root / "incoming").glob("*.json")) == [] and grants(root) == []
    assert conn.execute("SELECT status FROM proposals WHERE id = ?", (pid,)).fetchone()[0] == "offered"
    assert conn.execute("SELECT label FROM feedback WHERE offer_id = ?", (oid,)).fetchone()[0] == "useful"


@pytest.mark.parametrize("word", ["go", "do it", "Do it", "GO"])
def test_reply_go_or_do_it_on_an_ask_offer_requests_with_a_grant(hands_pilot, word):
    from ruby import feedback
    from ruby.hands import authority, protocol
    data, root = hands_pilot
    conn, oid, mid, pid, T0 = _ask_offer(data)
    out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                        from_bot=False, reply_to_message_id=mid, text=word,
                                        now=T0 + timedelta(minutes=2), sender_id=USER, allowed_users={USER},
                                        message_id="960")
    assert out["target"] == "offer" and out["request"] == "requested" and out["confirm"]
    reqs = [json.loads(p.read_text()) for p in (root / "incoming").glob("*.json")]
    assert len(reqs) == 1 and protocol.validate_request(reqs[0], T0 + timedelta(minutes=3)) == (True, "ok")
    g = grants(root)
    assert len(g) == 1 and g[0]["request_id"] == reqs[0]["request_id"]
    assert g[0]["params_sha256"] == authority.params_sha256(reqs[0]["params"])


def test_reply_go_on_an_offer_from_another_user_or_after_stop_does_nothing(hands_pilot):
    from ruby import feedback, phone
    data, root = hands_pilot
    conn, oid, mid, pid, T0 = _ask_offer(data)
    kw = dict(home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False, reply_to_message_id=mid,
              text="go", now=T0 + timedelta(minutes=2), allowed_users={USER}, message_id="961")
    feedback.record_text_feedback(conn, sender_id="31337", **kw)
    assert grants(root) == []
    phone.write_stop(data, command="stop", now=T0 + timedelta(minutes=1),
                     source={"chat_id": CHAT, "message_id": "4", "user_id": USER})
    phone.void_pending(conn, data, T0 + timedelta(minutes=1))
    feedback.record_text_feedback(conn, sender_id=USER, **kw)
    assert grants(root) == [] and list((root / "incoming").glob("*.json")) == []
    row = conn.execute("SELECT status, code FROM proposals WHERE id = ?", (pid,)).fetchone()
    assert (row["status"], row["code"]) == ("expired", "stopped")
