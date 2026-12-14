"""S18 FR10: Max support (due check-ins / reminders / the reset, all through ``followups.send_support``) over the
accepted imsg channel. One shared interruption budget whatever the channel, replies bind only through the exact
registered GUID of a confirmed Ruby delivery, a wrong assistant / unknown GUID / unthreaded word never touches a
follow-up, a replayed inbound event is dispatched once, an ambiguous send is never re-sent, fallen back or reminded,
and only definitive no-send evidence permits the single Telegram fallback (which then owns the reply binding).
Synthetic binding, fake ``imsg rpc`` at the real subprocess boundary, invented Telegram, real Ruby hook."""
from __future__ import annotations

from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

import max_world as mw
from imsg_helpers import CHAT_GUID, HANDLE, MAY_HAVE, NOT_STARTED, ROWID, FakeImsg, sms_status, write_binding
from max_world import CHAT, t
from ruby import caps, followups, paths, sender, store
from send_helpers import Boom, FakeTelegram
from test_imsg_channel import _ev, _hook
from test_max_followups import agree, data, row, snap  # noqa: F401 — ``data`` is the shared Max fixture

DUE = t(17, 0)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return FakeImsg(tmp_path / "imsgfake", monkeypatch)


def _step(data, now, tg):
    conn = store.open_store(data)
    try:
        return followups.step(conn, data=data, cfg=paths.load_config(data), snap=snap(), now=now, transport=tg,
                              label="WORK")
    finally:
        conn.close()


def _claims(data):
    return mw._q(data, "SELECT kind, counted, surface FROM send_ledger ORDER BY id")


def _spy_channels(monkeypatch, after=None):
    seen, real = [], caps.global_claim

    def spy(*a, **k):
        seen.append(k.get("channel"))
        why = real(*a, **k)
        if after is not None and why is None:
            after()
        return why
    monkeypatch.setattr(caps, "global_claim", spy)
    return seen


def _hook_for(data, monkeypatch):
    return _hook(SimpleNamespace(home=data.parent), monkeypatch)


def _sent_checkin(data, fake, monkeypatch, guid="G-CHK1", **binding):
    write_binding(data.parent, fake, **binding)
    fid = agree(data, DUE)
    fake.set({"send": {"ok": guid}})
    assert _step(data, DUE, Boom())["sent"] == 1
    return fid


# ---------- outbound: one shared budget, exact prefix, owned GUID ----------

def test_checkin_goes_out_once_over_imessage_on_the_one_shared_claim(data, fake, monkeypatch):
    seen = _spy_channels(monkeypatch)
    fid = _sent_checkin(data, fake, monkeypatch, fallback="telegram")
    assert len(fake.calls("send")) == 1 and fake.texts()[0].startswith("RUBY ")
    r = row(data, fid)
    assert (r["state"], r["chat_id"], r["message_id"]) == ("sent", CHAT_GUID, "G-CHK1")
    assert _claims(data) == [{"kind": "checkin", "counted": 1, "surface": "support"}]
    assert seen == ["imessage"]                         # the claim names the channel actually used, once


def test_budget_spent_on_telegram_also_suppresses_the_imessage_checkin(data, fake, monkeypatch):
    write_binding(data.parent, fake, fallback="telegram")
    fid = agree(data, DUE)
    conn = store.open_store(data)
    try:
        for n in range(3):                              # the rolling-hour cap spent on another channel
            assert caps.global_claim(conn, DUE - timedelta(minutes=50 - n), surface="offer", kind="offer",
                                     ref=f"o{n}", channel="telegram") is None
    finally:
        conn.close()
    tg = Boom()
    assert _step(data, DUE, tg)["sent"] == 0
    assert fake.calls("send") == [] and tg.calls == [] and row(data, fid)["state"] != "sent"


# ---------- inbound: exact GUID owner only ----------

def test_reply_to_the_exact_checkin_guid_closes_it_through_the_real_hook(data, fake, monkeypatch):
    fid = _sent_checkin(data, fake, monkeypatch)
    hook = _hook_for(data, monkeypatch)
    fake.set({"send": {"ok": "G-CONF1"}})
    assert hook.call(_ev("done", reply_to="G-CHK1", mid="A1B2C3D4-0D01"), DUE + timedelta(minutes=5)) == \
        {"action": "skip", "reason": "ruby_consent"}
    assert row(data, fid)["state"] == "done"
    assert fake.texts()[-1].startswith("RUBY ") and len(fake.calls("send")) == 2


def test_wrong_assistant_or_unknown_guid_never_touches_the_followup(data, fake, monkeypatch):
    from ruby.imsgcore import ledger
    fid = _sent_checkin(data, fake, monkeypatch)
    lconn = ledger.open_ledger(sender.imsg_binding(data.parent).ledger)
    ledger.register_owned(lconn, guid="G-ASSISTANT", owner="assistant", chat_guid=CHAT_GUID, intent_id=None,
                          correlation=None, now=DUE)
    lconn.close()
    hook = _hook_for(data, monkeypatch)
    for n, (text, rt) in enumerate((("done", "G-ASSISTANT"), ("RUBY done", "G-ASSISTANT"), ("done", "G-NOBODY"))):
        assert hook.call(_ev(text, reply_to=rt, mid=f"A1B2C3D4-0W0{n}"), DUE + timedelta(minutes=5)) == \
            {"action": "skip", "reason": "ruby_imsg_unbound"}
    assert row(data, fid)["state"] == "sent" and len(fake.calls("send")) == 1


def test_unthreaded_words_never_apply_and_generic_consent_clarifies_once(data, fake, monkeypatch):
    fid = _sent_checkin(data, fake, monkeypatch, plain_owner=True)
    hook = _hook_for(data, monkeypatch)
    fake.set({"sends": [{"ok": "G-CL1"}, {"ok": "G-CL2"}]})
    at = DUE + timedelta(minutes=5)
    assert hook.call(_ev("done", mid="A1B2C3D4-0P01"), at) is None           # a plain chat turn, not an answer
    assert hook.call(_ev("yes", mid="A1B2C3D4-0P02"), at) == {"action": "skip", "reason": "ruby_clarify"}
    assert hook.call(_ev("go", mid="A1B2C3D4-0P03"), at + timedelta(minutes=1)) == \
        {"action": "skip", "reason": "ruby_clarify"}
    assert row(data, fid)["state"] == "sent"
    assert len(fake.calls("send")) == 2 and fake.texts()[-1].startswith("RUBY ")   # one clarification only


def test_replayed_inbound_event_is_dispatched_once_and_history_never(data, fake, monkeypatch):
    from ruby.imsgcore import inbound, ledger
    fid = _sent_checkin(data, fake, monkeypatch)
    cfg = sender.imsg_binding(data.parent)
    lconn = ledger.open_ledger(cfg.ledger)
    hook = _hook_for(data, monkeypatch)
    fake.set({"sends": [{"ok": "G-CONF2"}, {"ok": "G-CONF3"}]})
    at = DUE + timedelta(minutes=5)
    started = DUE + timedelta(minutes=1)

    def msg(guid, rowid, created):
        return {"id": rowid, "guid": guid, "chat_id": ROWID, "chat_guid": CHAT_GUID, "is_group": False,
                "is_from_me": False, "sender": HANDLE, "text": "done", "reply_to_guid": "G-CHK1",
                "created_at": created.astimezone(timezone.utc).isoformat()}
    old = inbound.classify(msg("A1B2C3D4-0H00", 90, DUE - timedelta(minutes=30)), cfg, lconn, started_at=started,
                           now=at)
    assert (old.action, old.reason) == ("drop", "history")
    dispatched = 0
    for _ in range(3):                                   # the same event delivered three times
        d = inbound.classify(msg("A1B2C3D4-0R01", 91, at), cfg, lconn, started_at=started, now=at)
        if d.action == "dispatch":
            dispatched += 1
            hook.call(_ev(d.text, reply_to=d.reply_to, mid=d.guid), at)
        else:
            assert d.reason == "duplicate"
    lconn.close()
    assert dispatched == 1 and row(data, fid)["state"] == "done" and len(fake.calls("send")) == 2


# ---------- delivery ambiguity ----------

def test_ambiguous_checkin_is_never_resent_fallen_back_or_reminded(data, fake, monkeypatch):
    write_binding(data.parent, fake, fallback="telegram")
    fid = agree(data, DUE)
    fake.set({"send": {"error": MAY_HAVE}})
    tg = Boom()
    assert _step(data, DUE, tg)["unconfirmed"] == 1
    for hh, mm in ((17, 30), (18, 0), (19, 0), (20, 0), (21, 30)):
        _step(data, t(hh, mm), tg)
    r = row(data, fid)
    assert r["state"] == "unconfirmed" and r["message_id"] is None and r["reminder_message_id"] is None
    assert len(fake.calls("send")) == 1 and tg.calls == []
    assert _claims(data) == [{"kind": "checkin", "counted": 1, "surface": "support"}]


def test_definitive_no_send_falls_back_to_telegram_once_and_the_reply_binds_there(data, fake, monkeypatch):
    seen = _spy_channels(monkeypatch)
    write_binding(data.parent, fake, fallback="telegram")
    fid = agree(data, DUE)
    fake.set({"send": {"error": NOT_STARTED}})
    tg = FakeTelegram()
    assert _step(data, DUE, tg)["sent"] == 1
    assert len(fake.calls("send")) == 1 and len(tg.calls) == 1 and tg.texts()[0].startswith("RUBY ")
    assert _claims(data) == [{"kind": "checkin", "counted": 1, "surface": "support"}] and seen == ["imessage"]
    r = row(data, fid)
    assert r["chat_id"] == CHAT and r["message_id"] == "101"            # the chat the fallback really went to
    assert not paths.hold_path(data).exists()
    conn = store.open_store(data)
    try:
        out = followups.on_reply(conn, chat_id=CHAT, message_id="101", text="done", now=DUE + timedelta(minutes=5),
                                 source={"chat_id": CHAT, "message_id": "555", "user_id": mw.USER})
    finally:
        conn.close()
    assert out and out["state"] == "done" and row(data, fid)["state"] == "done"


def test_sms_service_row_is_a_stop_and_never_a_fallback(data, fake, monkeypatch):
    write_binding(data.parent, fake, fallback="telegram")
    fid = agree(data, DUE)
    fake.set({"send": {"ok": "G-SMS"}, "status": {"G-SMS": sms_status("G-SMS")}})
    tg = Boom()
    _step(data, DUE, tg)
    assert tg.calls == [] and len(fake.calls("send")) == 1 and paths.hold_path(data).exists()
    assert row(data, fid)["state"] == "unconfirmed" and row(data, fid)["message_id"] is None


def test_hold_after_the_shared_claim_stops_the_imessage_send_and_the_fallback(data, fake, monkeypatch):
    write_binding(data.parent, fake, fallback="telegram")
    fid = agree(data, DUE)
    _spy_channels(monkeypatch, after=lambda: paths.hold_path(data).write_text("{}"))
    tg = Boom()
    _step(data, DUE, tg)
    assert fake.calls("send") == [] and tg.calls == [] and row(data, fid)["message_id"] is None
