"""Telegram group-admin check (spec §7a): Telegram delivers ``message_reaction`` updates in a group only when the bot
is an administrator, so ``rubyctl verify`` / ``status`` warn (never fail) when Ruby's home chat is a group and the
bot is not an admin. Read-only ``getChatMember`` through an injected transport; the token is never printed; a network
failure is an "admin status unknown" warning. Token, chat and user ids are invented."""
from __future__ import annotations

import json
import sys

import pytest

from send_helpers import FakeTelegram
from ruby import sender

TOKEN = "987654321:AAinventedSECRETtoken"
GROUP = "-100424242"


def env(home, chat=GROUP, token=TOKEN):
    (home / ".env").write_text(f"TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_HOME_CHANNEL={chat}\n")
    return home


def member(status):
    return 200, json.dumps({"ok": True, "result": {"status": status, "user": {"id": 987654321, "is_bot": True}}}
                           ).encode()


@pytest.mark.parametrize("status", ["administrator", "creator"])
def test_admin_bot_in_home_group_is_ok(tmp_path, status):
    tg = FakeTelegram([member(status)])
    level, msg = sender.group_admin_check(env(tmp_path), transport=tg)
    assert level == "ok" and "administrator" in msg
    (call,) = tg.calls
    assert call["url"].endswith("/getChatMember")
    assert call["payload"] == {"chat_id": GROUP, "user_id": 987654321}
    assert TOKEN not in msg


@pytest.mark.parametrize("status", ["member", "restricted", "left", "kicked"])
def test_non_admin_bot_in_home_group_warns(tmp_path, status):
    level, msg = sender.group_admin_check(env(tmp_path), transport=FakeTelegram([member(status)]))
    assert level == "warning" and msg.startswith("WARNING") and "not an administrator" in msg
    assert "reaction" in msg and TOKEN not in msg


@pytest.mark.parametrize("response", [
    OSError(f"connection refused to https://api.telegram.org/bot{TOKEN}/getChatMember"),
    TimeoutError("timed out"),
    (502, b"bad gateway"),
    (200, b"not json"),
    (200, json.dumps({"ok": False, "description": "chat not found"}).encode()),
    (200, json.dumps({"ok": True, "result": {}}).encode()),
])
def test_unknown_admin_status_is_a_warning_without_the_token(tmp_path, response):
    level, msg = sender.group_admin_check(env(tmp_path), transport=FakeTelegram([response]))
    assert level == "warning" and "admin status unknown" in msg
    assert TOKEN not in msg and "AAinvented" not in msg


def test_private_home_chat_needs_no_check(tmp_path):
    tg = FakeTelegram()
    level, _ = sender.group_admin_check(env(tmp_path, chat="424242"), transport=tg)
    assert level == "ok" and tg.calls == []


def test_missing_credentials_skip_the_check(tmp_path):
    tg = FakeTelegram()
    level, msg = sender.group_admin_check(tmp_path, transport=tg)
    assert level == "skipped" and tg.calls == []
    (tmp_path / ".env").write_text(f"TELEGRAM_HOME_CHANNEL={GROUP}\n")
    assert sender.group_admin_check(tmp_path, transport=tg)[0] == "skipped" and tg.calls == []


def test_non_numeric_bot_id_is_unknown_not_an_error(tmp_path):
    tg = FakeTelegram()
    level, msg = sender.group_admin_check(env(tmp_path, token="notanid:secret"), transport=tg)
    assert level == "warning" and "admin status unknown" in msg and tg.calls == [] and "secret" not in msg


def _installed(tmp_path):
    home = tmp_path / "hermes"
    profile = home / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    (profile / "workspace" / "manifest.json").write_text("{}")
    env(profile)
    return home


@pytest.mark.parametrize("cmd,verify_rc", [("status", 0), ("verify", 0), ("verify", 1)])
def test_rubyctl_prints_warning_and_keeps_the_exit_code(tmp_path, monkeypatch, capsys, cmd, verify_rc):
    import rubyctl
    home = _installed(tmp_path)
    monkeypatch.setattr(rubyctl, "verify_installed", lambda h, cj=None: verify_rc)
    monkeypatch.setattr(rubyctl, "budgets_report", lambda data, now=None: "budgets: test")
    monkeypatch.setattr(sender, "urllib_transport", FakeTelegram([member("member")]))
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", cmd, "--hermes-home", str(home)])
    assert rubyctl.main() == verify_rc
    out = capsys.readouterr().out
    assert "WARNING" in out and "not an administrator" in out and TOKEN not in out


def test_rubyctl_network_failure_is_unknown_warning_not_failure(tmp_path, monkeypatch, capsys):
    import rubyctl
    home = _installed(tmp_path)
    monkeypatch.setattr(rubyctl, "verify_installed", lambda h, cj=None: 0)
    monkeypatch.setattr(sender, "urllib_transport", FakeTelegram([OSError(f"bot{TOKEN} unreachable")]))
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "verify", "--hermes-home", str(home)])
    assert rubyctl.main() == 0
    out = capsys.readouterr().out
    assert "admin status unknown" in out and TOKEN not in out
