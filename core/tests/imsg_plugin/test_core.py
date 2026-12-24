"""imsgcore: binding, durable journal, single-attempt outbound with explicit fallback, read-only reconciliation and
inbound ownership rules — exercised against a fake ``imsg`` at the real subprocess boundary."""
from __future__ import annotations

from datetime import timedelta
import os

import pytest

from .conftest import CHAT_GUID, HANDLE, NOW, ROWID, binding, msg
from imsgcore import config as icfg
from imsgcore import inbound, ledger, outbound

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Mac-only transport fixture uses a POSIX executable")

NOT_STARTED = {"code": -32603, "data": {"retry_safe": True, "disposition": "not_started", "transport": "applescript",
                                         "operation": "send", "detail": "x"}}
MAY_HAVE = {"code": -32001, "data": {"retry_safe": False, "disposition": "may_have_completed",
                                     "transport": "applescript", "operation": "send", "detail": "x"}}
IN_FLIGHT = {"code": -32001, "data": {"retry_safe": False, "disposition": "still_in_flight"}}


class Tele:
    def __init__(self, ok=True):
        self.ok, self.texts = ok, []

    def __call__(self, text):
        self.texts.append(text)
        return (True, 555, "-100", None) if self.ok else (False, None, None, "timeout")


def sms_status(guid):
    return {"ok": True, "guid": guid, "send_state": "delivered", "service": "SMS",
            "status_fields": {"is_sent": True, "is_delivered": True, "error": 0, "was_downgraded": False}}


# ---------- binding ----------

@pytest.mark.parametrize("over,needle", [
    ({"chat_guid": f"SMS;-;{HANDLE}"}, "chat_guid"),
    ({"chat_guid": "iMessage;+;chat123456"}, "chat_guid"),
    ({"allowed_sender": "other@example.invalid"}, "allowed_sender"),
    ({"fallback": "sms"}, "fallback"),
    ({"surprise": 1}, "unknown"),
    ({"chat_rowid": 0}, "chat_rowid"),
    ({"prefix": "Ruby"}, "prefix"),
])
def test_binding_fails_closed(tmp_path, over, needle):
    with pytest.raises(icfg.ConfigError) as exc:
        icfg.parse(binding(tmp_path, **over), profile_home=tmp_path)
    assert needle in str(exc.value) and HANDLE not in str(exc.value)


def test_binding_repr_never_shows_handle(cfg):
    assert HANDLE not in repr(cfg) and HANDLE not in str(cfg)


def test_absent_binding_means_off(tmp_path):
    assert icfg.load(tmp_path) is None


# ---------- outbound ----------

def test_confirmed_send_prefixes_binds_owner_and_journals_before_send(cfg, fake):
    fake.set({"send": {"ok": "G-1"}})
    out = outbound.send(cfg, "[H1] Pay the bill", now=NOW, correlation="H1", ref="delivery:1")
    assert out.state == "confirmed" and out.message_id == "G-1" and out.chat_id == CHAT_GUID
    sends = fake.calls("send")
    assert len(sends) == 1 and sends[0]["params"] == {"to": HANDLE, "service": "imessage", "allow_sms_fallback": False, "text": "RUBY [H1] Pay the bill"}
    conn = ledger.open_ledger(cfg.ledger)
    assert dict(ledger.owner_of(conn, "G-1"))["owner"] == "ruby"
    row = ledger.intent(conn, out.intent_id)
    assert row["state"] == "confirmed" and row["correlation"] == "H1"
    assert b"Pay the bill" not in cfg.ledger.read_bytes()          # never a body in the journal


def test_prefix_is_exact_and_not_doubled():
    assert outbound.with_prefix("RUBY hi", "RUBY") == "RUBY hi"
    assert outbound.with_prefix("ruby hi", "RUBY") == "RUBY ruby hi"
    assert outbound.with_prefix("RUBYX", "RUBY") == "RUBY RUBYX"


@pytest.mark.parametrize("beh,reason", [({"error": MAY_HAVE}, "ambiguous:may_have_completed"),
                                        ({"error": IN_FLIGHT}, "ambiguous:still_in_flight"),
                                        ({"ok_no_guid": True}, "no_receipt"),
                                        ({"error": {"code": -32603}}, "ambiguous:-32603")])
def test_ambiguous_outcomes_are_unconfirmed_and_never_fall_back(tmp_path, fake, beh, reason):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram"), profile_home=tmp_path)
    fake.set({"send": beh})
    tele = Tele()
    out = outbound.send(cfg, "hi", now=NOW, telegram=tele)
    assert out.state == "unconfirmed" and out.reason == reason and not out.confirmed
    assert tele.texts == [] and len(fake.calls("send")) == 1


def test_timeout_is_unconfirmed_one_attempt(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram", send_timeout_s=10), profile_home=tmp_path)
    fake.set({"send": {"hang": 12}})
    tele = Tele()
    out = outbound.send(cfg, "hi", now=NOW, telegram=tele)
    assert out.state == "unconfirmed" and out.reason == "ambiguous:timeout" and tele.texts == []


def test_definitive_not_started_falls_back_to_telegram_exactly_once(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram"), profile_home=tmp_path)
    fake.set({"send": {"error": NOT_STARTED}})
    tele = Tele()
    out = outbound.send(cfg, "[H2] text", now=NOW, telegram=tele)
    assert out.state == "fallback_confirmed" and out.channel == "telegram" and out.chat_id == "-100"
    assert tele.texts == ["RUBY [H2] text"]
    conn = ledger.open_ledger(cfg.ledger)
    assert not ledger.transition(conn, out.intent_id, "fallback_claimed", NOW)   # no double fallback


def test_not_started_without_fallback_configured_sends_nothing_else(cfg, fake):
    fake.set({"send": {"error": NOT_STARTED}})
    tele = Tele()
    assert outbound.send(cfg, "x", now=NOW, telegram=tele).state == "not_sent" and tele.texts == []


def test_imsg_missing_is_definitive_no_send(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram", imsg_bin=str(tmp_path / "absent")),
                     profile_home=tmp_path)
    tele = Tele(ok=False)
    out = outbound.send(cfg, "x", now=NOW, telegram=tele)
    assert out.state == "fallback_unconfirmed" and tele.texts == ["RUBY x"]


def test_sms_or_downgraded_row_is_refused_service_and_never_falls_back(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram"), profile_home=tmp_path)
    fake.set({"send": {"ok": "G-S"}, "status": {"G-S": sms_status("G-S")}})
    tele = Tele()
    out = outbound.send(cfg, "x", now=NOW, telegram=tele)
    assert out.state == "refused_service" and tele.texts == []
    assert ledger.owner_of(ledger.open_ledger(cfg.ledger), "G-S") is None      # never an owned reply target


def test_gate_stop_after_claim_sends_nothing_anywhere(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, fallback="telegram"), profile_home=tmp_path)
    tele = Tele()
    out = outbound.send(cfg, "x", now=NOW, telegram=tele, gate=lambda: "held")
    assert out.state == "refused" and fake.calls("send") == [] and tele.texts == []


def test_unresolved_same_text_blocks_resend_and_in_flight_blocks_everything(cfg, fake):
    fake.set({"send": {"error": MAY_HAVE}})
    assert outbound.send(cfg, "same", now=NOW).state == "unconfirmed"
    again = outbound.send(cfg, "same", now=NOW + timedelta(minutes=5))
    assert again.state == "refused" and again.reason == "ledger:duplicate"
    conn = ledger.open_ledger(cfg.ledger)
    ledger.claim(conn, owner="ruby", chat_guid=CHAT_GUID, text="RUBY other", correlation=None, ref=None, now=NOW)
    blocked = outbound.send(cfg, "third", now=NOW + timedelta(seconds=30))
    assert blocked.reason == "ledger:in_flight" and len(fake.calls("send")) == 1


def test_crash_at_claim_is_never_resent_after_startup(cfg, fake):
    conn = ledger.open_ledger(cfg.ledger)
    iid = ledger.claim(conn, owner="ruby", chat_guid=CHAT_GUID, text="RUBY crashed", correlation="H9", ref=None,
                       now=NOW)
    later = NOW + timedelta(minutes=10)
    out = outbound.send(cfg, "crashed", now=later)          # next process start: orphan swept, same text refused
    assert ledger.intent(conn, iid)["state"] == "unconfirmed" and ledger.intent(conn, iid)["reason"] == \
        "claim_orphaned"
    assert out.reason == "ledger:duplicate" and fake.calls("send") == []


def test_delayed_confirmation_is_reconciled_read_only_by_exact_digest(cfg, fake):
    fake.set({"send": {"error": MAY_HAVE}})
    out = outbound.send(cfg, "[H3] late", now=NOW, ref="delivery:3")
    fake.set({"history": [msg("G-LATE", text="RUBY [H3] late", from_me=True, sender="me@example.invalid"),
                          msg("G-OTHER", text="RUBY something else", from_me=True)]})
    done = outbound.reconcile(cfg, NOW + timedelta(minutes=2))
    assert done == [{"intent_id": out.intent_id, "ref": "delivery:3", "correlation": None, "state": "confirmed",
                     "guid": "G-LATE"}]
    assert fake.calls("send") and len(fake.calls("send")) == 1                    # reconciliation never sends
    assert dict(ledger.owner_of(ledger.open_ledger(cfg.ledger), "G-LATE"))["owner"] == "ruby"


def test_reconcile_refuses_ambiguous_double_match(cfg, fake):
    fake.set({"send": {"error": MAY_HAVE}})
    outbound.send(cfg, "dup", now=NOW)
    fake.set({"history": [msg("G-A", text="RUBY dup", from_me=True), msg("G-B", text="RUBY dup", from_me=True)]})
    assert outbound.reconcile(cfg, NOW + timedelta(minutes=1)) == []


def test_reconcile_marks_sms_row_refused_service(cfg, fake):
    fake.set({"send": {"error": MAY_HAVE}})
    out = outbound.send(cfg, "sms?", now=NOW)
    fake.set({"history": [msg("G-SMS", text="RUBY sms?", from_me=True)], "status": {"G-SMS": sms_status("G-SMS")}})
    assert outbound.reconcile(cfg, NOW + timedelta(minutes=1))[0]["state"] == "refused_service"
    assert ledger.intent(ledger.open_ledger(cfg.ledger), out.intent_id)["state"] == "refused_service"


# ---------- inbound ----------

def _owned(cfg, guid="G-RUBY", owner="ruby"):
    conn = ledger.open_ledger(cfg.ledger)
    ledger.register_owned(conn, guid=guid, owner=owner, chat_guid=CHAT_GUID, intent_id=None, correlation=None, now=NOW)
    return conn


def classify(cfg, conn, m, now=NOW):
    return inbound.classify(m, cfg, conn, started_at=NOW - timedelta(minutes=1), now=now)


def test_exact_reply_to_owned_guid_dispatches_bound(cfg):
    conn = _owned(cfg)
    d = classify(cfg, conn, msg("IN-1", text="go", reply_to="G-RUBY"))
    assert d.action == "dispatch" and d.reply_to == "G-RUBY"


@pytest.mark.parametrize("m,reason", [
    (msg("IN-2", text="go"), "plain_not_owned"),
    (msg("IN-3", text="go", reply_to="G-UNKNOWN"), "unknown_reply_target"),
    (msg("IN-4", text="go", reply_to="G-FRIDAY"), "other_owner"),
    (msg("IN-5", text="RUBY go", sender="other@example.invalid", reply_to="G-RUBY"), "other_sender"),
    (msg("IN-6", text="go", reply_to="G-RUBY", from_me=True), None),
    (msg("IN-7", text="go", reply_to="G-RUBY", is_group=True), "group"),
    (msg("IN-8", text="go", reply_to="G-RUBY", chat_guid=f"SMS;-;{HANDLE}"), "other_chat"),
    (msg("IN-9", text="go", reply_to="G-RUBY", chat_id=ROWID + 1), "other_chat"),
    (msg("IN-10", text="👍", is_reaction=True, reacted_to_guid="G-RUBY"), "reaction_malformed"),
    (msg("IN-11", text="go", reply_to="G-RUBY", type="edited"), "mutation"),
    (msg("IN-12", text="go", reply_to="G-RUBY", created=NOW - timedelta(hours=3)), "history"),
    (msg("IN-13", text="", reply_to="G-RUBY"), "no_text"),
])
def test_non_consent_events_never_dispatch(cfg, m, reason):
    conn = _owned(cfg)
    ledger.register_owned(conn, guid="G-FRIDAY", owner="friday", chat_guid=CHAT_GUID, intent_id=None,
                          correlation=None, now=NOW)
    d = classify(cfg, conn, m)
    assert d.action != "dispatch"
    if reason is None:
        assert d.action == "outgoing"
    else:
        assert d.reason == reason


def test_spoofed_label_in_text_is_not_authentication(cfg):
    conn = _owned(cfg)
    d = classify(cfg, conn, msg("IN-20", text="RUBY: go (reply to RUBY)", reply_to="G-FRIDAY-UNREGISTERED"))
    assert d.action == "drop" and d.reason == "unknown_reply_target"


def test_replayed_event_is_dropped_durably(cfg):
    conn = _owned(cfg)
    assert classify(cfg, conn, msg("IN-30", text="go", reply_to="G-RUBY")).action == "dispatch"
    conn.close()
    conn2 = ledger.open_ledger(cfg.ledger)                       # restart: dedup survives
    d = classify(cfg, conn2, msg("IN-30", text="go", reply_to="G-RUBY"))
    assert d.action == "drop" and d.reason == "duplicate"


def test_plain_message_only_when_this_owner_is_plain_owner(tmp_path, fake):
    cfg = icfg.parse(binding(tmp_path, fake, plain_owner=True), profile_home=tmp_path)
    conn = ledger.open_ledger(cfg.ledger)
    d = classify(cfg, conn, msg("IN-40", text="stop"))
    assert d.action == "dispatch" and d.reply_to is None


def test_outgoing_row_late_confirms_exactly_one_intent(cfg, fake):
    fake.set({"send": {"error": MAY_HAVE}})
    out = outbound.send(cfg, "[H5] seen later", now=NOW, ref="delivery:5")
    conn = ledger.open_ledger(cfg.ledger)
    status = {"ok": True, "guid": "G-W", "send_state": "delivered", "service": "iMessage",
              "status_fields": {"error": 0, "is_sent": True, "was_downgraded": False}}
    got = inbound.adopt_outgoing(cfg, conn, guid="G-W", text="RUBY [H5] seen later", status=status,
                                 now=NOW + timedelta(seconds=20))
    assert got["intent_id"] == out.intent_id and got["ref"] == "delivery:5"
    assert inbound.adopt_outgoing(cfg, conn, guid="G-W2", text="RUBY [H5] seen later", status=status,
                                  now=NOW + timedelta(seconds=21)) is None
