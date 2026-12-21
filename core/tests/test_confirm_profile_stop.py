"""Phone-control confirmations (``phone.confirm``) honour the service stop of the profile they answer for (#1.5).

A shared, multiplexed Hermes gateway serves Ruby's profile while its own ``HERMES_HOME`` is another home, so Ruby's
default data dir (from the environment) is not Ruby's workspace. The ruby_feedback plugin passes Ruby's profile home
explicitly; the confirmation it sends must then be checked against ``<profile>/workspace`` -- the service stop
(``imsg/SERVICE_STOP``) included -- not against the gateway's own home. Invented profile, fake transports only.
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from imsg_helpers import CHAT_GUID, HANDLE, FakeImsg, write_binding
from send_helpers import Boom, FakeTelegram, write_env

T0 = datetime.fromisoformat("2026-11-27T09:00:00-05:00")


@pytest.fixture
def shared_gateway(tmp_path, monkeypatch):
    """Ruby's profile ``<root>/profiles/ruby`` (Telegram only, live) inside a gateway whose home is the root."""
    from ruby import paths, store
    root = tmp_path / "hermes"
    home = root / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    for k in ("RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HERMES_HOME", str(root))          # the gateway process's own home, not Ruby's
    paths.set_mode(data, "pilot", by="t", now=T0)
    write_env(home)
    store.open_store(data).close()
    return home, data


def test_confirmation_is_refused_while_the_profiles_service_stop_is_set(shared_gateway):
    from ruby import phone
    home, data = shared_gateway
    stop = data / "imsg" / "SERVICE_STOP"
    stop.parent.mkdir(parents=True)
    stop.write_text(f"refused_service {T0.isoformat()}\n")
    tg = Boom()
    assert phone.confirm(None, home, "Stopped for today.", T0, tg) != "sent"
    assert tg.calls == []
    listed = [json.loads(x) for x in (data / "imsg" / "SERVICE_STOP.refused.jsonl").read_text().splitlines()]
    assert [r["reason"] for r in listed] == ["service_stop"]


def test_confirmation_without_a_stop_still_sends(shared_gateway):
    from ruby import phone
    home, _data = shared_gateway
    tg = FakeTelegram()
    assert phone.confirm(None, home, "Stopped for today.", T0, tg) == "sent"
    assert len(tg.calls) == 1


def test_imessage_stop_command_is_still_confirmed_under_the_hold_it_wrote(shared_gateway, monkeypatch):
    """A phone ``stop`` writes HOLD and then confirms it; that one confirmation is not held by the new HOLD."""
    from ruby import phone, store
    home, data = shared_gateway
    fake = FakeImsg(home.parent.parent / "imsgfake", monkeypatch)
    write_binding(home, fake)
    fake.set({"send": {"ok": "G-1", "chat_guid": CHAT_GUID}})
    conn = store.open_store(data)
    try:
        out = phone.handle(home, conn, ident={"home_chat_id": CHAT_GUID, "allowed_users": {HANDLE}},
                           chat_id=CHAT_GUID, user_id=HANDLE, from_bot=False, message_id="G-in", text="stop",
                           now=T0, transport=Boom())
    finally:
        conn.close()
    assert (data / "HOLD").exists()
    assert out["confirm"] == "sent" and len(fake.calls("send")) == 1
