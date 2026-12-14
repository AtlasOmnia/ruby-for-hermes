"""Ruby over a service-agnostic 1:1 binding (``any;-;<handle>``, what Messages reports on macOS 26+): the exact
configured GUID is the only chat Ruby sends to or accepts from; provenance stays pointer-only; invalid variants still
refuse every send (never silently Telegram). Synthetic binding, fake ``imsg rpc`` at the subprocess boundary."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, NOT_STARTED, write_binding
from send_helpers import CHAT, FakeTelegram
from test_imsg_channel import T0, _deliver, _delivery, _ev, _hook, _ledger, _offer, _sent_ask, grants, world  # noqa: F401

ANY = f"any;-;{HANDLE}"


def _ptr(raw):
    return "imsg:" + hashlib.sha256(raw.encode()).hexdigest()[:32]


def test_any_binding_makes_imessage_primary_with_the_exact_chat(world):
    from ruby import sender
    write_binding(world.home, world.fake, chat_guid=ANY)
    creds = sender.load_credentials(world.home)
    assert creds.channel == "imessage" and creds.chat_id == ANY and HANDLE not in repr(creds)


@pytest.mark.parametrize("over", [{"chat_guid": f"any;+;{HANDLE}"}, {"chat_guid": f"ANY;-;{HANDLE}"},
                                  {"chat_guid": "any;-;other.user@example.invalid"},
                                  {"chat_guid": f"any;-;{HANDLE};"}, {"chat_guid": f"SMS;-;{HANDLE}"}])
def test_invalid_any_variants_fail_closed_never_silently_telegram(world, over):
    from ruby import sender, store
    write_binding(world.home, world.fake, **over)
    with pytest.raises(sender.CredentialsError):
        sender.load_credentials(world.home)
    conn = store.open_store(world.data)
    tg = FakeTelegram()
    assert _deliver(conn, world, _offer(conn), transport=tg) == "refused:no_credentials"
    assert tg.calls == [] and world.fake.calls("send") == []


def test_offer_goes_to_the_exact_any_chat_once_with_prefix_and_owned_guid(world):
    from ruby import store
    write_binding(world.home, world.fake, chat_guid=ANY)
    world.fake.set({"send": {"ok": "G-OFFER"}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    assert _deliver(conn, world, oid) == "confirmed"
    sends = world.fake.calls("send")
    assert len(sends) == 1 and "chat_guid" not in sends[0]["params"]
    assert (sends[0]["params"]["to"], sends[0]["params"]["service"]) == (HANDLE, "imessage")
    assert sends[0]["params"]["text"].startswith("RUBY [H")
    assert _delivery(conn, oid) == {"transport": "imessage", "status": "confirmed", "chat_id": ANY,
                                    "message_ref": "G-OFFER"}
    ledger, lconn = _ledger(world)
    assert dict(ledger.owner_of(lconn, "G-OFFER"))["chat_guid"] == ANY


def test_any_not_started_falls_back_to_telegram_once(world):
    from ruby import store
    write_binding(world.home, world.fake, chat_guid=ANY, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    oid = _offer(conn)
    tg = FakeTelegram()
    assert _deliver(conn, world, oid, transport=tg) == "confirmed"
    assert len(tg.calls) == 1 and len(world.fake.calls("send")) == 1
    assert _delivery(conn, oid)["transport"] == "telegram" and _delivery(conn, oid)["chat_id"] == CHAT


def test_go_bound_to_rubys_guid_in_the_any_chat_grants_once_with_pointer_source(world, monkeypatch):
    write_binding(world.home, world.fake, chat_guid=ANY)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-C1"}})
    assert hook.call(_ev("go", reply_to="G-ASK", mid="A1B2C3D4-0001", chat=ANY), T0 + timedelta(minutes=2)) == \
        {"action": "skip", "reason": "ruby_consent"}
    gs = grants(world.root)
    assert len(gs) == 1 and HANDLE not in json.dumps(gs)
    assert gs[0]["source"] == {"chat_id": _ptr(ANY), "message_id": "imsg:A1B2C3D4-0001", "user_id": _ptr(HANDLE)}


def test_non_exact_chats_or_senders_never_reach_ruby_under_an_any_binding(world, monkeypatch):
    write_binding(world.home, world.fake, chat_guid=ANY)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    for ev in (_ev("go", reply_to="G-ASK", chat=CHAT_GUID), _ev("go", reply_to="G-ASK", chat=f"any;+;{HANDLE}"),
               _ev("go", reply_to="G-ASK", chat=f"SMS;-;{HANDLE}"),
               _ev("go", reply_to="G-ASK", chat=ANY, user="other.user@example.invalid")):
        assert hook.call(ev, T0 + timedelta(minutes=2)) == {"action": "skip", "reason": "ruby_imsg_unbound"}
    assert grants(world.root) == []


def test_reply_stop_in_the_any_chat_holds_with_pointer_only_provenance(world, monkeypatch):
    write_binding(world.home, world.fake, chat_guid=ANY)            # plain_owner is refused with any;-; (0.1.2)
    _sent_ask(world)
    hook = _hook(world, monkeypatch)
    world.fake.set({"send": {"ok": "G-STOP"}})
    assert hook.call(_ev("stop", reply_to="G-ASK", mid="A1B2C3D4-00S1", chat=ANY), T0) == \
        {"action": "skip", "reason": "ruby_control"}
    assert (world.data / "HOLD").exists() and world.fake.texts()[-1].startswith("RUBY ")
    sqlite = (".sqlite", ".db", ".sqlite-wal", ".db-wal", ".sqlite-shm", ".db-shm")    # REVIEW F6: SQLite out of scope
    leaked = [p.name for p in world.data.rglob("*") if p.is_file() and not p.name.endswith(sqlite)
              and HANDLE.encode() in p.read_bytes()]
    assert leaked == []


@pytest.mark.parametrize("chat", [ANY, CHAT_GUID])
def test_channel_source_is_pointer_only_for_both_1to1_forms(chat):
    from ruby import issuer
    assert issuer.channel_source(chat, "A1B2C3D4-0009", HANDLE) == \
        {"chat_id": _ptr(chat), "message_id": "imsg:A1B2C3D4-0009", "user_id": _ptr(HANDLE)}
