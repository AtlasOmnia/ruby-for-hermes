"""Ruby over the 0.1.2 service pin: every iMessage send goes by handle with the service forced to iMessage; a
non-iMessage row on ANY surface trips Ruby's ``wrong_recipient`` stop (HOLD) and imsgcore's durable SERVICE_STOP, so no
surface keeps sending; ``plain_owner`` is refused with ``any;-;``; provenance prefixes are exactly the two 1:1 forms.
Synthetic binding, fake ``imsg rpc`` at the subprocess boundary."""
from __future__ import annotations

from datetime import timedelta

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, NOT_STARTED, sms_status, write_binding
from send_helpers import CHAT, FakeTelegram
from test_imsg_channel import T0, _deliver, _offer, world  # noqa: F401

ANY = f"any;-;{HANDLE}"
PIN = {"to": HANDLE, "service": "imessage", "allow_sms_fallback": False}


@pytest.fixture(params=[ANY, CHAT_GUID], ids=["any", "imessage"])
def bound(request, world):
    write_binding(world.home, world.fake, chat_guid=request.param, fallback="telegram")
    (world.home / ".env").write_text(f"TELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_HOME_CHANNEL={CHAT}\n")
    return request.param


def _creds(world):
    from ruby import sender
    return sender.load_credentials(world.home)


def test_offer_goes_by_handle_with_service_forced_and_owns_the_bound_chat(world, bound):
    from ruby import store
    from ruby.imsgcore import ledger
    world.fake.set({"send": {"ok": "G-O", "chat_guid": bound}})
    conn = store.open_store(world.data)
    assert _deliver(conn, world, _offer(conn)) == "confirmed"
    params = [c["params"] for c in world.fake.calls("send")]
    assert len(params) == 1 and {k: v for k, v in params[0].items() if k != "text"} == PIN
    assert params[0]["text"].startswith("RUBY [H")
    lconn = ledger.open_ledger(world.data / "imsg" / "ledger.sqlite")
    assert dict(ledger.owner_of(lconn, "G-O"))["chat_guid"] == bound


def test_refused_service_on_a_plain_send_text_surface_stops_ruby_and_every_later_send(world, bound):
    """Day plan / digest / rhythm / control confirmations / support all call ``send_text``; the stop lives there."""
    from ruby import sender
    world.fake.set({"send": {"ok": "G-S", "chat_guid": bound}, "status": {"G-S": sms_status("G-S")}})
    tg = FakeTelegram()
    res = sender.send_text(_creds(world), "[D1] plan", tg, now=T0, data=world.data)
    assert res.state == "refused_service" and not res.confirmed and tg.calls == []
    assert (world.data / "HOLD").exists()
    assert (world.data / "imsg" / "SERVICE_STOP").exists()
    world.fake.set({"send": {"error": NOT_STARTED}})
    again = sender.send_text(_creds(world), "something else", tg, now=T0 + timedelta(minutes=1), data=world.data)
    assert again.state == "refused" and again.reason == "service_stop"
    assert len(world.fake.calls("send")) == 1 and tg.calls == []           # no send, no Telegram fallback


def test_refused_service_without_a_data_dir_still_stops_in_the_profile_workspace(world, bound):
    """``phone.confirm`` calls ``send_text`` without ``data``: the stop must still land in Ruby's data dir."""
    from ruby import phone, store
    world.fake.set({"send": {"ok": "G-S", "chat_guid": bound}, "status": {"G-S": sms_status("G-S")}})
    conn = store.open_store(world.data)
    assert phone.confirm(conn, world.home, "RUBY ok", T0, FakeTelegram()) == "unconfirmed"
    assert (world.data / "HOLD").exists()
    rows = conn.execute("SELECT kind, condition FROM safety_events").fetchall()
    assert [tuple(r) for r in rows] == [("stop", "wrong_recipient")]


def test_offer_refused_service_records_exactly_one_stop(world, bound):
    from ruby import store
    world.fake.set({"send": {"ok": "G-S", "chat_guid": bound}, "status": {"G-S": sms_status("G-S")}})
    conn = store.open_store(world.data)
    assert _deliver(conn, world, _offer(conn)) == "unconfirmed"
    assert (world.data / "HOLD").read_text().startswith("auto-stop:wrong_recipient")
    rows = conn.execute("SELECT kind, condition FROM safety_events").fetchall()
    assert [tuple(r) for r in rows] == [("stop", "wrong_recipient")]                 # one stop, not two


def test_plain_owner_with_any_binding_refuses_credentials_never_telegram(world):
    from ruby import sender, store
    write_binding(world.home, world.fake, chat_guid=ANY, plain_owner=True)
    with pytest.raises(sender.CredentialsError):
        sender.load_credentials(world.home)
    conn = store.open_store(world.data)
    tg = FakeTelegram()
    assert _deliver(conn, world, _offer(conn), transport=tg) == "refused:no_credentials"
    assert tg.calls == [] and world.fake.calls("send") == []


@pytest.mark.parametrize("chat", [f"any;+;{HANDLE}", f"iMessage;+;chat123456", "any;;x", "iMessage;x"])
def test_channel_source_never_gives_a_grant_valid_pointer_outside_the_two_1to1_forms(chat):
    from ruby import issuer
    from ruby.hands import authority
    src = issuer.channel_source(chat, "A1B2C3D4-0001", HANDLE)
    assert src is None or not str(src.get("chat_id", "")).startswith("imsg:")
    assert src is None or not authority.check_source(src)



def test_upstream_may_have_completed_is_resolved_from_the_bound_chat_and_owned(world, bound, monkeypatch):
    """R2 F3: imsg 0.20.0 answers -32001 may_have_completed when its own verifier saw no row in 8 s; the vendored
    core looks the row up read-only in the bound chat before settling on unconfirmed. Exactly one send."""
    from datetime import timezone
    from ruby import sender
    from ruby.imsgcore import ledger, outbound
    from imsg_helpers import ROWID
    monkeypatch.setattr(outbound, "RECEIPT_POLL_S", (0.0,))
    row = {"id": 900, "chat_id": ROWID, "chat_guid": bound, "is_group": False, "guid": "G-LATE", "is_from_me": True,
           "sender": HANDLE, "text": "RUBY [D1] plan", "created_at": T0.astimezone(timezone.utc).isoformat()}
    world.fake.set({"send": {"upstream_no_row": True}, "history": [row]})
    tg = FakeTelegram()
    res = sender.send_text(_creds(world), "[D1] plan", tg, now=T0, data=world.data)
    assert res.state == "confirmed" and res.transport == "imessage" and tg.calls == []
    assert len(world.fake.calls("send")) == 1
    lconn = ledger.open_ledger(world.data / "imsg" / "ledger.sqlite")
    assert dict(ledger.owner_of(lconn, "G-LATE"))["chat_guid"] == bound


def test_sends_refused_by_the_stop_are_listed_for_the_operator(world, bound):
    """R2 F8: the ledger has no row for a send refused by SERVICE_STOP; imsgcore lists it (no body, no handle)."""
    from ruby import sender
    from ruby.imsgcore import config as icfg, outbound
    cfg = icfg.load(world.home)
    outbound.trip_service_stop(cfg, T0)
    res = sender.send_text(_creds(world), "[D2] private plan text", FakeTelegram(), now=T0, data=world.data,
                           ref="dayplan:2")
    assert res.state == "refused" and res.reason == "service_stop" and world.fake.calls("send") == []
    rows = outbound.refused_while_stopped(cfg, since=T0)
    assert [(r["reason"], r["ref"]) for r in rows] == [("service_stop", "dayplan:2")]
    raw = (world.data / "imsg" / outbound.REFUSED_LOG).read_text()
    assert "private" not in raw and HANDLE not in raw
