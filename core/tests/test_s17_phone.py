"""S17b — phone STOP / pause / resume parsed by code in ``ruby_feedback`` ``pre_gateway_dispatch`` (plan Phase 2.1).

The installed Hermes gateway honours ``{"action": "skip"}`` from this hook (verified read-only from source, see
docs/design/s17-authority-contract.md §6), so a control command never reaches the model. Everything is invented:
chat / user ids, token, Telegram transport.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO, et
from s17_helpers import CHAT, STRANGER, USER
from send_helpers import FakeTelegram, write_env


class FakeCtx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)

    def __getattr__(self, name):
        raise AssertionError(f"plugin used ctx.{name}")


def load_plugin(monkeypatch, home: Path):
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_s17_{id(home)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    return mod, ctx


def event(text, *, chat=CHAT, user=USER, chat_type="dm", is_bot=False, reply_to=None, message_id="900"):
    src = SimpleNamespace(platform=SimpleNamespace(value="telegram"), chat_id=chat, chat_type=chat_type,
                          is_bot=is_bot, profile=None, user_id=user)
    return SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False,
                           message_id=message_id)


@pytest.fixture
def profile(tmp_path, monkeypatch):
    from ruby import paths, store
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.delenv("RUBY_MODE", raising=False)
    paths.set_mode(data, "pilot", by="test", now=et(2026, 11, 20, 12))
    write_env(home)
    with (home / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={USER}\n")
    store.open_store(data).close()
    return home


@pytest.fixture
def hook(profile, monkeypatch):
    mod, ctx = load_plugin(monkeypatch, profile)
    tg = FakeTelegram()
    mod.TRANSPORT = tg
    cb = ctx.hooks["pre_gateway_dispatch"][0]

    def call(ev, at):
        monkeypatch.setenv("RUBY_NOW", at.isoformat())
        return cb(event=ev, gateway=object(), session_store=None)
    return SimpleNamespace(call=call, tg=tg, data=profile / "workspace", mod=mod)


def hold(data):
    p = data / "HOLD"
    return json.loads(p.read_text()) if p.exists() else None


def stop_marker(data):
    p = data / "STOP"
    return json.loads(p.read_text()) if p.exists() else None


# ---------- parser ----------

@pytest.mark.parametrize("text,expect", [
    ("stop", ("stop", None)), ("STOP", ("stop", None)), ("  Stop  ", ("stop", None)),
    ("stop today", ("stop_today", None)), ("Stop   Today", ("stop_today", None)),
    ("pause 2h", ("pause", 2)), ("PAUSE 12H", ("pause", 12)), ("pause 1h", ("pause", 1)), ("pause 24h", ("pause", 24)),
    ("resume", ("resume", None)),
    ("pause 0h", ("pause_invalid", None)), ("pause 25h", ("pause_invalid", None)),
    ("please stop", None), ("stop!", None), ("stop now", None), ("pause", None), ("pause 2", None),
    ("pause 2 hours", None), ("pause -1h", None), ("resume please", None), ("go", None), ("", None), (None, None),
    ("stop\ntoday", ("stop_today", None)),
])
def test_parser_accepts_only_the_exact_forms(text, expect):
    from ruby import phone
    assert phone.parse(text) == expect


# ---------- each form through the registered hook ----------

def test_stop_writes_phone_hold_and_stop_marker_skips_the_turn_and_confirms(hook):
    from ruby import phone
    at = et(2026, 11, 23, 15, 0)
    out = hook.call(event("stop", message_id="777"), at)
    assert out == {"action": "skip", "reason": "ruby_control"}
    h = hold(hook.data)
    assert h["by"] == "phone" and h["command"] == "stop" and h["expires_at"] is None
    assert h["source"] == {"chat_id": CHAT, "message_id": "777", "user_id": USER}
    s = stop_marker(hook.data)
    assert s["by"] == "phone" and s["stop_id"].startswith("s") and datetime.fromisoformat(s["at"]) == at
    assert hook.tg.texts() == [phone.CONFIRM["stop"]]
    assert hook.tg.calls[0]["payload"]["chat_id"] == CHAT


def test_stop_today_expires_at_the_next_local_0400(hook):
    hook.call(event("stop today"), et(2026, 11, 23, 15, 0))
    assert datetime.fromisoformat(hold(hook.data)["expires_at"]) == et(2026, 11, 24, 4, 0)
    assert stop_marker(hook.data) is not None
    (hook.data / "HOLD").unlink()
    hook.call(event("stop today"), et(2026, 11, 24, 2, 30))         # before 04:00: the same night's 04:00
    assert datetime.fromisoformat(hold(hook.data)["expires_at"]) == et(2026, 11, 24, 4, 0)


def test_next_0400_is_dst_safe():
    from ruby import phone
    assert phone.next_0400(et(2026, 3, 7, 22, 0)) == et(2026, 3, 8, 4, 0)       # spring forward night
    assert phone.next_0400(et(2026, 11, 1, 1, 30)) == et(2026, 11, 1, 4, 0)     # fall back night
    assert phone.next_0400(et(2026, 11, 1, 4, 0)) == et(2026, 11, 2, 4, 0)


def test_pause_sets_hold_with_expiry_and_no_stop_marker(hook):
    from ruby import phone
    at = et(2026, 11, 23, 15, 0)
    assert hook.call(event("pause 2h"), at)["action"] == "skip"
    h = hold(hook.data)
    assert h["command"] == "pause" and datetime.fromisoformat(h["expires_at"]) == at + timedelta(hours=2)
    assert stop_marker(hook.data) is None
    assert hook.tg.texts() == [phone.CONFIRM["pause"].format(hours=2)]


def test_pause_out_of_range_changes_nothing_but_is_answered(hook):
    from ruby import phone
    assert hook.call(event("pause 48h"), et(2026, 11, 23, 15, 0))["action"] == "skip"
    assert hold(hook.data) is None and stop_marker(hook.data) is None
    assert hook.tg.texts() == [phone.CONFIRM["pause_invalid"]]


def test_resume_lifts_a_phone_hold(hook):
    from ruby import phone
    hook.call(event("stop"), et(2026, 11, 23, 15, 0))
    assert hook.call(event("resume"), et(2026, 11, 23, 15, 5))["action"] == "skip"
    assert hold(hook.data) is None
    assert stop_marker(hook.data) is not None          # the STOP epoch stays: old consent never revives
    assert hook.tg.texts()[-1] == phone.CONFIRM["resume"]


@pytest.mark.parametrize("content", ["2026-11-23T10:00:00-05:00", "auto-stop:lane_violation 2026-11-23T15:00:00+00:00",
                                     json.dumps({"by": "rubyctl"}), "{broken"])
def test_resume_cannot_lift_a_mac_cli_or_auto_stop_hold(hook, content):
    from ruby import phone
    (hook.data / "HOLD").write_text(content)
    hook.call(event("resume"), et(2026, 11, 23, 15, 5))
    assert (hook.data / "HOLD").read_text() == content
    assert hook.tg.texts() == [phone.CONFIRM["resume_refused"]]


def test_phone_stop_never_overwrites_a_cli_hold_but_still_voids(hook):
    (hook.data / "HOLD").write_text("2026-11-23T10:00:00-05:00")
    hook.call(event("stop"), et(2026, 11, 23, 15, 0))
    assert (hook.data / "HOLD").read_text() == "2026-11-23T10:00:00-05:00"
    assert stop_marker(hook.data) is not None
    hook.call(event("resume"), et(2026, 11, 23, 15, 1))
    assert (hook.data / "HOLD").exists()


@pytest.mark.parametrize("kw", [dict(chat=STRANGER, user=STRANGER), dict(user=STRANGER, chat_type="group"),
                                dict(is_bot=True), dict(user=None), dict(chat=STRANGER)])
def test_other_chat_other_user_or_bot_is_ignored(hook, kw):
    assert hook.call(event("stop", **kw), et(2026, 11, 23, 15, 0)) is None
    assert hold(hook.data) is None and stop_marker(hook.data) is None and hook.tg.calls == []


def test_without_an_allowed_user_list_control_fails_closed(profile, monkeypatch):
    write_env(profile)                     # rewrites .env without TELEGRAM_ALLOWED_USERS
    mod, ctx = load_plugin(monkeypatch, profile)
    mod.TRANSPORT = FakeTelegram()
    monkeypatch.setenv("RUBY_NOW", et(2026, 11, 23, 15, 0).isoformat())
    assert ctx.hooks["pre_gateway_dispatch"][0](event=event("stop")) is None
    assert not (profile / "workspace" / "HOLD").exists()


def test_ordinary_messages_still_pass_through(hook):
    assert hook.call(event("stop the car at the shop tomorrow"), et(2026, 11, 23, 15, 0)) is None
    assert hook.call(event("pause"), et(2026, 11, 23, 15, 0)) is None
    assert hold(hook.data) is None and hook.tg.calls == []


def test_control_events_are_logged_without_text(hook):
    from ruby import store
    hook.call(event("stop today", message_id="55"), et(2026, 11, 23, 15, 0))
    hook.call(event("resume", message_id="56"), et(2026, 11, 23, 15, 1))
    conn = store.open_store(hook.data)
    try:
        rows = [dict(r) for r in conn.execute("SELECT command, outcome, chat_id, message_id, user_id FROM "
                                              "control_events ORDER BY id")]
    finally:
        conn.close()
    assert [(r["command"], r["outcome"]) for r in rows] == [("stop_today", "hold_set"), ("resume", "lifted")]
    assert rows[0]["message_id"] == "55" and rows[0]["user_id"] == USER


def test_confirmations_are_bounded_so_reserved_replies_cannot_be_abused(hook):
    from ruby import caps
    at = et(2026, 11, 23, 15, 0)
    for i in range(caps.CONFIRM_PER_HOUR + 5):
        hook.call(event("pause 1h", message_id=str(1000 + i)), at + timedelta(minutes=i))
    assert len(hook.tg.calls) == caps.CONFIRM_PER_HOUR
    assert hold(hook.data)["command"] == "pause"         # the command itself still took effect


# ---------- HOLD expiry is honoured by the tick ----------

def test_tick_lifts_an_expired_phone_pause_but_holds_while_it_lasts(hook):
    from ruby import phone
    at = et(2026, 11, 23, 15, 0)
    hook.call(event("pause 1h"), at)
    assert phone.expire_hold(hook.data, at + timedelta(minutes=30)) is False
    assert (hook.data / "HOLD").exists()
    assert phone.expire_hold(hook.data, at + timedelta(hours=1, minutes=1)) is True
    assert not (hook.data / "HOLD").exists()


def test_expire_hold_never_touches_a_non_phone_hold(tmp_path):
    from ruby import phone
    (tmp_path / "HOLD").write_text(json.dumps({"by": "rubyctl", "expires_at": "2000-01-01T00:00:00+00:00"}))
    assert phone.expire_hold(tmp_path, et(2026, 11, 23, 15, 0)) is False
    assert (tmp_path / "HOLD").exists()


def test_tick_runs_expiry_before_the_hold_check(profile, monkeypatch):
    from ruby import phone, store, tick
    data = profile / "workspace"
    at = et(2026, 11, 23, 15, 0)
    phone.write_phone_hold(data, command="pause", now=at, expires_at=at + timedelta(hours=1),
                           source={"chat_id": CHAT, "message_id": "1", "user_id": USER})
    rec = tick.run(now=at + timedelta(minutes=10), collectors={}, transport=FakeTelegram())
    assert rec["decision"] == "held"
    rec = tick.run(now=at + timedelta(hours=2), collectors={}, transport=FakeTelegram())
    assert rec["decision"] != "held" and not (data / "HOLD").exists()
