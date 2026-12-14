"""StopFix (review N3): a Telegram send -- a Telegram-only credential or the Telegram fallback -- must not proceed when
the profile's ``imsg.json`` exists but cannot be read or parsed, because then the binding's own ledger directory (where
a custom ``SERVICE_STOP`` marker lives) cannot be determined. That fails closed (``state`` ``refused``, reason
``service_stop_unknown``). An absent ``imsg.json`` is a Telegram-only profile and still only consults the default
``<data>/imsg/SERVICE_STOP``. Fake transports and the FakeImsg subprocess fake only; any real socket use fails."""
from __future__ import annotations

import json
import logging
import socket
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
from send_helpers import CHAT, TOKEN, Boom, FakeTelegram, write_env

T0 = datetime.fromisoformat("2026-11-27T09:00:00-05:00")
UNKNOWN = "service_stop_unknown"


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real socket use in an offline test")
    for name in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


@pytest.fixture
def world(tmp_path, monkeypatch):
    from ruby import paths, store
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    for k in ("RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR", "HERMES_HOME"):
        monkeypatch.delenv(k, raising=False)
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=1))
    write_env(home)
    store.open_store(data).close()
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    return SimpleNamespace(home=home, data=data, fake=fake, tmp=tmp_path)


def _stop(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"refused_service {T0.isoformat()}\n")
    return path


def _tg_creds():
    from ruby import sender
    return sender.Credentials(token=TOKEN, chat_id=CHAT)


def _custom_stop_then_break(world, breaker):
    """A disabled binding with a custom ledger whose SERVICE_STOP is set; Telegram creds are loaded while it is still
    valid, then the config becomes unreadable / invalid (``breaker``) before the send."""
    from ruby import sender
    ledger = world.tmp / "elsewhere" / "ledger.sqlite"
    write_binding(world.home, world.fake, enabled=False, ledger=str(ledger))
    _stop(ledger.parent / "SERVICE_STOP")
    creds = sender.load_credentials(world.home)
    assert creds.channel == "telegram" and creds.imsg is None
    breaker(world.home / "imsg.json")
    return creds, ledger


def _truncated(path):
    path.write_text(path.read_text()[:20])            # an editor mid-save: not JSON


def _schema_invalid(path):
    doc = json.loads(path.read_text())
    doc["ledger"] = "relative/ledger.sqlite"         # parse() refuses it: the ledger dir is unknowable
    path.write_text(json.dumps(doc))


def _unknown_key(path):
    doc = json.loads(path.read_text())
    doc["surprise"] = True
    path.write_text(json.dumps(doc))


def _directory(path):
    path.unlink()
    path.mkdir()                                     # exists, read_text raises IsADirectoryError


def _empty(path):
    path.write_text("")


BREAKERS = [_truncated, _schema_invalid, _unknown_key, _directory, _empty]


# ---------- fail closed: unreadable / invalid config, Telegram-only credentials ----------

@pytest.mark.parametrize("breaker", BREAKERS, ids=lambda f: f.__name__.strip("_"))
@pytest.mark.parametrize("pass_data", [True, False])
def test_unreadable_config_with_custom_stop_refuses_telegram(world, breaker, pass_data):
    from ruby import sender
    creds, ledger = _custom_stop_then_break(world, breaker)
    tg = Boom()
    res = sender.send_text(creds, "[H1] hello", tg, now=T0, data=world.data if pass_data else None,
                           ref="delivery:7")
    assert tg.calls == []
    assert res.confirmed is False and res.state == "refused" and res.reason == UNKNOWN and res.transport is None


@pytest.mark.parametrize("breaker", BREAKERS, ids=lambda f: f.__name__.strip("_"))
def test_unreadable_config_refuses_telegram_even_without_any_marker(world, breaker):
    """The location cannot be determined, so the absence of a marker cannot be shown either: fail closed."""
    from ruby import sender
    (world.home / "imsg.json").write_text("{}")
    breaker(world.home / "imsg.json")
    tg = Boom()
    res = sender.send_text(_tg_creds(), "[H1] hello", tg, now=T0, data=world.data)
    assert tg.calls == [] and res.confirmed is False and res.state == "refused" and res.reason == UNKNOWN


def test_os_error_while_loading_config_refuses_telegram(world, monkeypatch):
    from ruby import sender
    from ruby.imsgcore import config as icfg
    write_binding(world.home, world.fake, enabled=False)

    def denied(profile_home):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(icfg, "load", denied)
    tg = Boom()
    res = sender.send_text(_tg_creds(), "[H1] hello", tg, now=T0, data=world.data)
    assert tg.calls == [] and res.confirmed is False and res.state == "refused" and res.reason == UNKNOWN


def test_unknown_refusal_writes_no_listing_and_logs_no_body_or_token(world, caplog):
    from ruby import sender
    creds, ledger = _custom_stop_then_break(world, _truncated)
    with caplog.at_level(logging.DEBUG, logger="ruby.sender"):
        res = sender.send_text(creds, "[H1] private body", Boom(), now=T0, data=world.data, ref="delivery:7")
    assert res.reason == UNKNOWN
    assert not (world.data / "imsg" / "SERVICE_STOP.refused.jsonl").exists()
    assert not (ledger.parent / "SERVICE_STOP.refused.jsonl").exists()
    assert caplog.records, "the fail-closed refusal is logged, not silent"
    text = caplog.text
    assert "private body" not in text and TOKEN not in text and CHAT not in text


def test_imessage_only_text_on_unreadable_config_is_refused_not_held(world):
    """The stop gate runs before the WORK hold: the result is a refusal, never a send."""
    from ruby import sender
    creds, _ = _custom_stop_then_break(world, _truncated)
    tg = Boom()
    res = sender.send_text(creds, "[H1] hello", tg, now=T0, data=world.data, imessage_only=True)
    assert tg.calls == [] and res.state == "refused" and res.reason == UNKNOWN


def test_deliver_offer_with_preloaded_creds_on_unreadable_config_never_sends(world):
    from ruby import sender, store
    from ruby.validate import Verdict
    creds, _ = _custom_stop_then_break(world, _truncated)
    conn = store.open_store(world.data)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:101",
                             text="A task offer", now=T0, band="weekday", expires_at=T0 + timedelta(hours=8))
    tg = Boom()
    alerts = []
    out = sender.deliver_offer(conn, oid, data=world.data, now=T0, transport=tg, creds=creds,
                               revalidate=lambda x: Verdict(True), work_taint=False,
                               report=lambda tag, why: alerts.append(why))
    assert out == "unconfirmed" and tg.calls == []
    assert alerts == [UNKNOWN]
    row = conn.execute("SELECT status, error FROM deliveries").fetchone()
    assert (row["status"], row["error"]) == ("unconfirmed", UNKNOWN)


# ---------- preserved: the default marker wins with its listing; absent config is Telegram-only ----------

def test_default_marker_with_unreadable_config_keeps_service_stop_and_listing(world):
    from ruby import sender
    creds, _ = _custom_stop_then_break(world, _truncated)
    _stop(world.data / "imsg" / "SERVICE_STOP")
    tg = Boom()
    res = sender.send_text(creds, "[H1] hello", tg, now=T0, data=world.data, ref="delivery:9")
    assert tg.calls == [] and res.reason == "service_stop" and res.state == "refused"
    log = [json.loads(x) for x in (world.data / "imsg" / "SERVICE_STOP.refused.jsonl").read_text().splitlines()]
    assert [(r["reason"], r["ref"]) for r in log] == [("service_stop", "delivery:9")]


@pytest.mark.parametrize("pass_data", [True, False])
def test_absent_config_telegram_only_still_sends(world, pass_data):
    from ruby import sender
    assert not (world.home / "imsg.json").exists()
    creds = sender.load_credentials(world.home)
    tg = FakeTelegram()
    res = sender.send_text(creds, "[H1] hello", tg, now=T0, data=world.data if pass_data else None)
    assert res.confirmed is True and len(tg.calls) == 1


def test_absent_config_telegram_only_still_honours_default_marker(world):
    from ruby import sender
    _stop(world.data / "imsg" / "SERVICE_STOP")
    tg = Boom()
    res = sender.send_text(_tg_creds(), "[H1] hello", tg, now=T0, data=world.data)
    assert tg.calls == [] and res.reason == "service_stop"


def test_valid_disabled_binding_without_stop_still_sends_telegram(world):
    from ruby import sender
    write_binding(world.home, world.fake, enabled=False, ledger=str(world.tmp / "elsewhere" / "ledger.sqlite"))
    tg = FakeTelegram()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0, data=world.data)
    assert res.confirmed is True and len(tg.calls) == 1


def test_bound_imessage_fallback_unchanged_when_config_is_valid(world):
    from ruby import sender
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    tg = FakeTelegram()
    res = sender.send_text(sender.load_credentials(world.home), "[H1] hello", tg, now=T0, data=world.data)
    assert res.confirmed is True and res.transport == "telegram" and len(tg.calls) == 1


def test_load_credentials_still_refuses_an_invalid_binding(world):
    """Unchanged API: an invalid binding never means Telegram at load time either."""
    from ruby import sender
    (world.home / "imsg.json").write_text("{not json")
    with pytest.raises(sender.CredentialsError):
        sender.load_credentials(world.home)
