"""PLAN-R3 T5: a day suggestion is accepted only by the authenticated reply ``go`` to that exact delivered message.

The suggestion rides on the existing ask-level ``todoist.reschedule`` proposal (T4); the store does not mark it, the
proposal's plan holds the suggested day. Acceptance goes through the existing reply path
(``feedback.record_text_feedback`` -> ``acting.apply_by_message`` -> ``issuer`` grant + Hands request). T5 adds the
expiry: once the proposed day has passed, or a later tick saw the task with a different fingerprint, the reply creates
nothing and gets one plain notice that never claims the change was made.

The offer comes from the real tick (``tick.run``) with the fake model, real Controls v4 files and a fake Telegram, as
in ``test_day_suggestion``. Records, refs and texts are invented. No network, no model, no real profile.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import timedelta

import pytest

from acting_helpers import T0, incoming, queue_dirs, rec
from judge_helpers import decision
from send_helpers import CHAT, FakeTelegram
from test_day_suggestion import ITEM, LINE, NO_DEADLINE, OTHER, TEXT, offer, run, setup
from ruby import acting, feedback, sender, store, validate
from ruby.hands import authority

TYPE = "todoist.reschedule"
DAY = "2026-11-30"


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


def grants(root):
    return [json.loads(p.read_text()) for p in sorted((root / "grants").glob("*.json"))]


def conn_of(data):
    return closing(store.open_store(data))


def go(data, reply_to, now, *, text="go", chat=CHAT, sender_id=CHAT, from_bot=False, msg="980"):
    with conn_of(data) as conn, conn:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=chat, chat_type="private",
                                             from_bot=from_bot, reply_to_message_id=reply_to, text=text, now=now,
                                             sender_id=sender_id, allowed_users={CHAT}, message_id=msg)


def message_of(data, offer_id):
    with conn_of(data) as conn:
        return conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed'",
                            (offer_id,)).fetchone()[0]


def proposal(data):
    with conn_of(data) as conn:
        (p,) = [dict(r) for r in conn.execute("SELECT * FROM proposals")]
        return p


def issued(data):
    with conn_of(data) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM grants_issued")]


@pytest.fixture
def suggested(data_dir, qroot):
    """A delivered day suggestion (Max level, reschedule at ask): (data, root, message id, offer id)."""
    data = setup(data_dir, level="max", action_level="ask")
    row, tg, _ = run([ITEM, OTHER], offer())
    assert (row["outcome"], row["suggestion"]) == ("sent", "offered") and len(tg.calls) == 1
    assert f"{TEXT} {LINE}" in tg.texts()[0]                       # the sender adds its tag / first-day note
    assert grants(qroot) == [] and incoming(qroot) == []          # the tick itself never grants or requests
    return data, qroot, message_of(data, row["offer_id"]), row["offer_id"]


def nothing_created(data, root):
    assert grants(root) == [] and incoming(root) == [] and issued(data) == []


def plain_notice(out, code):
    """A refused acceptance: one plain notice that never says the change was made."""
    assert out["request"] == "expired" and out["code"] == code
    text = out["confirm"]
    assert isinstance(text, str) and text.startswith("Not done:") and "nothing in Todoist changed" in text
    assert not validate.CLAIM_RE.search(text) and "Okay" not in text and "now due" not in text


# ---------------------------------------------------------------- the one way in

def test_go_to_the_suggestion_message_creates_one_grant_and_one_request_for_that_task_and_day(suggested):
    data, root, mid, oid = suggested
    out = go(data, mid, T0 + timedelta(minutes=5))
    assert (out["target"], out["offer_id"], out["request"]) == ("offer", oid, "requested")
    assert out["confirm"] == acting.APPLY_CONFIRM["requested"]
    (req,) = incoming(root)
    assert req["action_type"] == TYPE
    assert [(t["id"], t["due_date"]) for t in req["params"]["tasks"]] == [("100", DAY)]
    assert req["params"]["tasks"][0]["seen"] == ITEM["fp"]
    (g,) = grants(root)
    assert g["request_id"] == req["request_id"] and g["action_type"] == TYPE
    assert g["params_sha256"] == authority.params_sha256(req["params"])
    (gi,) = issued(data)
    assert (gi["request_id"], gi["chat_id"], gi["message_id"], gi["user_id"]) == (req["request_id"], CHAT, "980", CHAT)
    p = proposal(data)
    assert (p["status"], p["offer_id"], p["request_id"]) == ("requested", oid, req["request_id"])


def test_a_second_go_creates_nothing_more(suggested):
    data, root, mid, _ = suggested
    assert go(data, mid, T0 + timedelta(minutes=5))["request"] == "requested"
    assert go(data, mid, T0 + timedelta(minutes=6), msg="981") is None
    assert go(data, mid, T0 + timedelta(minutes=7), text="do it", msg="982") is None
    assert len(grants(root)) == 1 and len(incoming(root)) == 1 and len(issued(data)) == 1


# ---------------------------------------------------------------- every other way creates nothing

def test_go_to_a_different_message_creates_nothing(suggested):
    data, root, mid, _ = suggested
    for reply_to in ("999999", str(int(mid) + 1), None):                          # no Ruby message / not a reply
        assert go(data, reply_to, T0 + timedelta(minutes=5)) is None
    with conn_of(data) as conn, conn:   # another delivered Ruby message, with no proposal behind it
        other = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                                   text="The garage shelves are due Sunday.", now=T0 + timedelta(hours=2),
                                   band="weekday", expires_at=T0 + timedelta(hours=8))
        assert sender.deliver_offer(conn, other, data=data, now=T0 + timedelta(hours=2),
                                    transport=FakeTelegram(first_id=500),
                                    revalidate=lambda x: validate.Verdict(True), work_taint=False) == "confirmed"
    other_mid = message_of(data, other)
    assert other_mid != mid
    assert go(data, other_mid, T0 + timedelta(hours=2, minutes=5)) is None
    nothing_created(data, root)
    assert proposal(data)["status"] == "offered"


def test_go_from_another_chat_or_a_bot_or_without_a_source_creates_nothing(suggested):
    data, root, mid, _ = suggested
    now = T0 + timedelta(minutes=5)
    assert go(data, mid, now, chat="555", sender_id="555") is None                 # another chat
    assert go(data, mid, now, chat="555", sender_id=CHAT) is None                  # the user, but not home
    assert go(data, mid, now, chat="-100777", sender_id=CHAT) is None              # a group that is not home
    assert go(data, mid, now, from_bot=True) is None                               # a bot (Ruby's own text)
    assert go(data, mid, now, msg=None) is None                                    # no own message id: no source
    for word in ("yes", "ok", "sure", "go ahead", "go on Monday", "👍"):
        out = go(data, mid, now, text=word)
        assert out is None or "request" not in out, word
    with conn_of(data) as conn, conn:                                              # model-bearing paths: no source
        assert acting.apply_by_message(conn, CHAT, mid, now, None) is None
        assert acting.apply_by_message(conn, CHAT, mid, now, {"chat_id": CHAT}) is None
    nothing_created(data, root)
    assert proposal(data)["status"] == "offered"


def test_model_text_never_accepts_a_suggestion(suggested):
    """The model's own words (an offer that says go, or a later judgment) are never the user's reply."""
    data, root, mid, _ = suggested
    later = {**decision("offer", item_ref="todoist:101", text="Go: reply go and it is done.", trigger="due"),
             "day_suggestion": None}
    run([ITEM, OTHER], later, now=T0 + timedelta(minutes=40))
    run([ITEM, OTHER], decision("silent"), now=T0 + timedelta(minutes=80))
    nothing_created(data, root)
    assert proposal(data)["status"] == "offered"


# ---------------------------------------------------------------- expiry: the day passed or the item changed

def test_go_after_the_suggested_day_has_passed_creates_nothing_and_sends_one_plain_notice(suggested):
    data, root, mid, _ = suggested
    out = go(data, mid, T0 + timedelta(days=4))                  # Tue Dec 1, 09:00 ET: Mon Nov 30 has passed
    plain_notice(out, "day_passed")
    nothing_created(data, root)
    assert (proposal(data)["status"], proposal(data)["code"]) == ("expired", "day_passed")
    assert go(data, mid, T0 + timedelta(days=4, minutes=1), msg="981") is None     # at most one notice
    nothing_created(data, root)


def test_the_day_check_holds_inside_the_24_hour_window(data_dir, qroot):
    """A reschedule offered for today, answered after the user's local midnight (still inside the 24 h window)."""
    data = setup(data_dir, level="max", action_level="ask")
    with conn_of(data) as conn, conn:
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:100",
                                 text="Water the plants today?", now=T0, band="weekday",
                                 expires_at=T0 + timedelta(hours=8))
        assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=FakeTelegram(),
                                    revalidate=lambda x: validate.Verdict(True), work_taint=False) == "confirmed"
        acting.create_proposal(conn, kind="judge", action_type=TYPE, level="ask",
                               plan=[{"id": "100", "seen": ITEM["fp"], "due_date": "2026-11-27"}],
                               origin_lane="personal", offer_id=oid, now=T0, reason_ref="todoist:100",
                               evidence_sources=["todoist"])
    mid = message_of(data, oid)
    out = go(data, mid, T0 + timedelta(hours=15, minutes=5))      # Sat Nov 28, 00:05 ET (15 h after the offer)
    plain_notice(out, "day_passed")
    nothing_created(data, qroot)


@pytest.mark.parametrize("changed", [
    {**rec(100, "Water the plants and the herbs"), **NO_DEADLINE},                 # retitled
    {**rec(100, "Water the plants", due="2026-11-25"), **NO_DEADLINE},             # due date edited by the user
])
def test_go_after_a_later_tick_saw_the_item_change_creates_nothing_and_sends_one_plain_notice(suggested, changed):
    data, root, mid, _ = suggested
    assert changed["fp"] != ITEM["fp"]
    run([changed, OTHER], decision("silent"), now=T0 + timedelta(minutes=30))
    out = go(data, mid, T0 + timedelta(minutes=35))
    plain_notice(out, "item_changed")
    nothing_created(data, root)
    assert (proposal(data)["status"], proposal(data)["code"]) == ("expired", "item_changed")
    assert go(data, mid, T0 + timedelta(minutes=36), msg="981") is None
    nothing_created(data, root)


def test_a_later_tick_that_saw_the_item_unchanged_still_lets_go_through(suggested):
    data, root, mid, _ = suggested
    run([ITEM, OTHER], decision("silent"), now=T0 + timedelta(minutes=30))
    with conn_of(data) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tick_snapshots").fetchone()[0] >= 2
    assert go(data, mid, T0 + timedelta(minutes=35))["request"] == "requested"
    assert len(grants(root)) == 1 and len(incoming(root)) == 1
