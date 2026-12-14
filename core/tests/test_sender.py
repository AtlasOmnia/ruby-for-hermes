"""S5 sender: Telegram sendMessage through an injected transport and the offer state machine (spec §3, §7)."""
from __future__ import annotations

import json
import logging
import sqlite3
import urllib.error
from datetime import timedelta

import pytest

from conftest import et
from send_helpers import CHAT, TOKEN, Boom, FakeTelegram, write_env
from ruby import paths, rollup, sender, store
from ruby.validate import Verdict

T0 = et(2026, 11, 23, 9, 0)
OK = lambda text: Verdict(True)  # noqa: E731


@pytest.fixture
def pilot(data_dir):
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    write_env(data_dir.parent)
    return data_dir


def offer(conn, text="Your library card renewal is due today.", shadow=False, expires=None, lane="personal"):
    return store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref="todoist:1", text=text,
                              now=T0, band="weekday", expires_at=expires or T0 + timedelta(hours=3), shadow=shadow)


def deliver(conn, data, oid, transport, now=T0, **kw):
    kw.setdefault("revalidate", OK)
    kw.setdefault("work_taint", False)    # R6 r3 recorded pin edit: hand-made offers, no model call (unknown = WORK)
    return sender.deliver_offer(conn, oid, data=data, now=now, transport=transport, **kw)


def test_confirmed_send_is_plain_text_with_tag_and_stores_message_id(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = FakeTelegram()
    assert deliver(conn, pilot, oid, t) == "confirmed"
    assert len(t.calls) == 1
    call = t.calls[0]
    assert call["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert call["payload"]["chat_id"] == CHAT
    # v0.11: the very first live text also carries the one-time onboarding line (same message, no extra text)
    assert call["payload"]["text"] == "[H1] Your library card renewal is due today.\n\n" + sender.ONBOARDING
    assert "parse_mode" not in call["payload"]                     # plain text, never markup
    assert store.offer_state(conn, oid) == "confirmed"
    d = dict(conn.execute("SELECT * FROM deliveries WHERE offer_id = ?", (oid,)).fetchone())
    assert (d["status"], d["message_ref"], d["chat_id"], d["transport"]) == ("confirmed", "101", CHAT, "telegram")


def test_send_claimed_is_committed_before_the_http_call(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn)
    seen = []

    def check(url, payload):
        other = store.connect(paths.db_path(pilot))           # a second connection sees the committed claim
        seen.append(other.execute("SELECT state FROM offers WHERE id = ?", (oid,)).fetchone()[0])
        seen.append(other.execute("SELECT status FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()[0])
        other.close()

    assert deliver(conn, pilot, oid, FakeTelegram(on_call=check)) == "confirmed"
    assert seen == ["send_claimed", "claimed"]


def test_claim_write_failure_means_no_send(pilot, monkeypatch):
    conn = store.open_store(pilot)
    oid = offer(conn)

    def fail(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "claim_send", fail)
    t = FakeTelegram()
    assert deliver(conn, pilot, oid, t) == "refused:claim_failed"
    assert t.calls == [] and store.offer_state(conn, oid) == "prepared"


def test_crash_between_send_claimed_and_http_is_reconciled_never_resent(pilot, monkeypatch):
    conn = store.open_store(pilot)
    oid = offer(conn)

    def crash(*a, **k):
        raise KeyboardInterrupt  # process dies after the claim commit, before any HTTP

    monkeypatch.setattr(sender, "send_text", crash)
    t = FakeTelegram()
    with pytest.raises(KeyboardInterrupt):
        deliver(conn, pilot, oid, t)
    assert store.offer_state(conn, oid) == "send_claimed" and t.calls == []
    monkeypatch.undo()
    got = []
    counts = sender.sweep(conn, T0 + timedelta(minutes=5), report=lambda tag, why: got.append((tag, why)))
    assert store.offer_state(conn, oid) == "send_claimed" and counts["orphaned"] == 0   # not yet stale
    counts = sender.sweep(conn, T0 + timedelta(minutes=15), report=lambda tag, why: got.append((tag, why)))
    assert counts["orphaned"] == 1 and store.offer_state(conn, oid) == "unconfirmed"
    assert got == [("H1", "claim_orphaned")]
    assert deliver(conn, pilot, oid, t, now=T0 + timedelta(minutes=16)) == "refused:state_unconfirmed"
    assert t.calls == []                                          # uncertain sends are never retried


@pytest.mark.parametrize("response,reason", [
    (TimeoutError("timed out"), "timeout"),
    ((502, b"<html>bad gateway</html>"), "http_502"),
    ((503, b""), "http_503"),
    (urllib.error.URLError("connection refused"), "error:URLError"),
    ((200, b'{"ok": false, "description": "x"}'), "api_not_ok"),
    ((200, b"not json"), "bad_response"),
])
def test_uncertain_send_is_unconfirmed_and_never_retried(pilot, response, reason):
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = FakeTelegram([response])
    got = []
    assert deliver(conn, pilot, oid, t, report=lambda tag, why: got.append((tag, why))) == "unconfirmed"
    assert len(t.calls) == 1                                      # exactly one attempt, no blind retry
    assert store.offer_state(conn, oid) == "unconfirmed"
    assert got == [("H1", reason)]
    d = conn.execute("SELECT status, error, message_ref FROM deliveries WHERE offer_id = ?", (oid,)).fetchone()
    assert (d["status"], d["error"], d["message_ref"]) == ("unconfirmed", reason, None)
    assert deliver(conn, pilot, oid, t) == "refused:state_unconfirmed" and len(t.calls) == 1


def test_client_error_is_a_definite_failure_and_not_retried(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = FakeTelegram([(403, b'{"ok": false, "error_code": 403}')])
    assert deliver(conn, pilot, oid, t) == "unconfirmed"
    assert conn.execute("SELECT error FROM deliveries").fetchone()[0] == "http_403"
    assert deliver(conn, pilot, oid, t) == "refused:state_unconfirmed" and len(t.calls) == 1


def test_default_report_logs_tag_and_reason_and_counts_without_body(pilot, caplog):
    conn = store.open_store(pilot)
    oid = offer(conn, text="Secret-ish body words that must not be logged.")
    caplog.set_level(logging.DEBUG)
    assert deliver(conn, pilot, oid, FakeTelegram([(500, b"")])) == "unconfirmed"
    assert "H1" in caplog.text and "http_500" in caplog.text
    assert "Secret-ish" not in caplog.text
    alerts = [dict(r) for r in conn.execute("SELECT tag, reason FROM send_alerts")]
    assert alerts == [{"tag": "H1", "reason": "http_500"}]
    doc = rollup.build(conn, T0, paths.load_config(pilot), hold=False)
    assert doc["errors"]["send_failures"] == 1 and doc["errors"]["send_alerts"] == 1
    assert "Secret-ish" not in json.dumps(doc)


def test_token_never_in_logs_db_rollup_or_reprs(pilot, caplog):
    conn = store.open_store(pilot)
    oid = offer(conn)
    caplog.set_level(logging.DEBUG)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    t = FakeTelegram([urllib.error.URLError(f"failed for {url}"), (500, f"echo {TOKEN}".encode())])
    deliver(conn, pilot, oid, t)
    oid2 = offer(conn)
    deliver(conn, pilot, oid2, t)
    creds = sender.load_credentials(pilot.parent)
    dump = "\n".join(conn.iterdump())
    doc = json.dumps(rollup.build(conn, T0, paths.load_config(pilot), hold=False))
    for blob in (caplog.text, dump, doc, repr(creds), str(creds)):
        assert TOKEN not in blob and TOKEN.split(":")[1] not in blob


def test_revalidated_immediately_before_send(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = FakeTelegram()
    got = []
    out = deliver(conn, pilot, oid, t, revalidate=lambda text: Verdict(False, "street_address"),
                  report=lambda tag, why: got.append((tag, why)))
    assert out == "refused:validator" and t.calls == []
    assert store.offer_state(conn, oid) == "expired"
    assert conn.execute("SELECT state_reason FROM offers").fetchone()[0] == "validator:street_address"
    assert got == [("H1", "validator:street_address")]


def test_revalidate_is_required(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn)
    with pytest.raises(TypeError):
        sender.deliver_offer(conn, oid, data=pilot, now=T0, transport=FakeTelegram())


def test_shadow_offers_and_shadow_mode_never_reach_send_message(data_dir):
    write_env(data_dir.parent)
    conn = store.open_store(data_dir)
    t = Boom()
    o1 = offer(conn, shadow=True)
    o2 = offer(conn)
    assert deliver(conn, data_dir, o1, t) == "refused:shadow_offer"
    assert deliver(conn, data_dir, o2, t) == "refused:not_pilot"     # config mode is shadow (default)
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    assert deliver(conn, data_dir, o1, t) == "refused:shadow_offer"   # a shadow offer stays shadow in pilot
    assert t.calls == [] and store.offer_state(conn, o1) == "prepared"


def test_hold_blocks_send(pilot):
    (pilot / "HOLD").write_text("x")
    conn = store.open_store(pilot)
    oid = offer(conn)
    t = Boom()
    assert deliver(conn, pilot, oid, t) == "refused:held" and t.calls == []
    assert store.offer_state(conn, oid) == "prepared"


def test_expired_offer_is_not_sent(pilot):
    conn = store.open_store(pilot)
    oid = offer(conn, expires=T0 + timedelta(minutes=10))
    t = Boom()
    assert deliver(conn, pilot, oid, t, now=T0 + timedelta(minutes=11)) == "refused:expired"
    assert store.offer_state(conn, oid) == "expired"


def test_missing_credentials_expire_the_offer_with_an_alert(data_dir):
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    conn = store.open_store(data_dir)
    oid = offer(conn)
    got = []
    out = deliver(conn, data_dir, oid, Boom(), report=lambda tag, why: got.append((tag, why)))
    assert out == "refused:no_credentials" and store.offer_state(conn, oid) == "expired"
    assert got == [("H1", "no_credentials")]


def test_credentials_parse_export_quotes_and_comments(tmp_path):
    write_env(tmp_path)
    c = sender.load_credentials(tmp_path)
    assert (c.token, c.chat_id) == (TOKEN, CHAT)
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN='abc:def'\n")
    with pytest.raises(sender.CredentialsError) as e:
        sender.load_credentials(tmp_path)
    assert "abc:def" not in str(e.value) and "TELEGRAM_HOME_CHANNEL" in str(e.value)


def test_sweep_expires_offers_and_labels_unreacted_confirmed_offers(pilot):
    conn = store.open_store(pilot)
    exp = T0 + timedelta(hours=1)
    sent, unconf, prep, labelled = (offer(conn, text=f"Renewal reminder {i}.", expires=exp) for i in range(4))
    t = FakeTelegram([(200, b'{"ok": true, "result": {"message_id": 7}}'), (504, b""),
                      (200, b'{"ok": true, "result": {"message_id": 9}}')])
    deliver(conn, pilot, sent, t)
    deliver(conn, pilot, unconf, t)
    deliver(conn, pilot, labelled, t)
    store.set_feedback(conn, labelled, "useful", T0 + timedelta(minutes=5), reaction="👍")
    counts = sender.sweep(conn, exp + timedelta(minutes=1))
    assert counts["expired"] == 4
    assert {store.offer_state(conn, o) for o in (sent, unconf, prep, labelled)} == {"expired"}
    fb = {r["offer_id"]: r["label"] for r in conn.execute("SELECT offer_id, label FROM feedback")}
    assert fb == {sent: "no_reaction", labelled: "useful"}           # unconfirmed sends are not labelled
