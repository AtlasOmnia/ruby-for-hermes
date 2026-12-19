"""Telegram group-admin check (spec §7a): Telegram delivers ``message_reaction`` updates in a group only when the bot
is an administrator, so ``rubyctl verify`` / ``status`` warn (never fail) when Ruby's home chat is a group and the
bot is not an admin. Read-only ``getChatMember`` through an injected transport; the token is never printed; a network
failure is an "admin status unknown" warning. Token, chat and user ids are invented."""
from __future__ import annotations

import json
import sys
import types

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


def synthetic_cron_jobs(**overrides):
    """An explicit synthetic Hermes ``cron.jobs``: every function Ruby uses (``ruby.ideas.CRON_INTERFACE`` plus
    ``rubyctl.RUBYCTL_CRON_CALLS``) in a call shape Ruby supports, modelled on the supported Hermes signatures. Ruby's
    compatibility check only reads signatures, so each body refuses to run. ``name=None`` removes a function and
    ``name=fn`` replaces it, to model an incompatible Hermes."""
    def probe_only(*_a, **_k):
        raise AssertionError("synthetic cron.jobs: signature probe only, never called")

    def parse_schedule(schedule, *, timezone=None): probe_only()
    def compute_next_run(schedule, last_run_at=None, *, timezone=None): probe_only()
    def create_job(prompt, schedule, name=None, repeat=None, deliver=None, script=None, enabled_toolsets=None,
                   no_agent=False, attach_to_session=None, failure_deliver=None, catch_up=None, grace_minutes=None,
                   timezone=None, paused=False, paused_reason=None): probe_only()
    def get_job(job_id): probe_only()
    def update_job(job_id, updates): probe_only()
    def pause_job(job_id, reason=None, *, skip_missed=False): probe_only()
    def remove_job(job_id): probe_only()
    def is_job_runnable(job): probe_only()
    def use_cron_store(home): probe_only()
    def _acquire_flock(lock_fd, timeout): probe_only()
    def _jobs_lock_file(): probe_only()
    def _current_cron_store(): probe_only()
    def ensure_dirs(): probe_only()
    def get_cron_output_dir(): probe_only()
    def _ensure_croniter(): probe_only()
    def _jobs_lock(): probe_only()
    def claim_job_for_fire(job_id, *, claim_ttl_seconds=0, force=False, manual=False, return_job=False,
                           occurrence=None): probe_only()

    fns = {k: v for k, v in locals().items() if callable(v) and k != "probe_only"}
    unknown = set(overrides) - set(fns)
    assert not unknown, f"not a cron.jobs function Ruby uses: {sorted(unknown)}"
    mod = types.ModuleType("cron.jobs", "synthetic Hermes cron.jobs (test fixture)")
    for name, fn in {**fns, **overrides}.items():
        if fn is not None:
            setattr(mod, name, fn)
    return mod


@pytest.fixture
def compatible_hermes(monkeypatch):
    """A supported Hermes host for the warning tests, made explicit: ``rubyctl.cron_api`` returns the synthetic module
    above, so ``hermes_incompatibility`` still runs its real signature checks but no Hermes checkout (or PYTHONPATH
    entry) on the test host is imported. The refusal without a host is covered in ``test_windows_compat_admin``."""
    import rubyctl
    from ruby import compat
    plugins = types.ModuleType("hermes_cli.plugins")
    plugins.VALID_HOOKS = {"gateway_platform_event", "pre_gateway_dispatch",
                           "post_gateway_admission", "pre_llm_call"}
    manifest = types.ModuleType("hermes_cli.plugins_manifest")

    def requires_hermes_error(meta):
        # Model 1.0.4, accepting both the loader minimum and the tested range.
        if meta["requires_hermes"] not in {">=1.0", ">=1.0,<1.1"}:
            return "unsupported synthetic version requirement"
        return None

    manifest.requires_hermes_error = requires_hermes_error
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins", plugins)
    monkeypatch.setitem(sys.modules, "hermes_cli.plugins_manifest", manifest)
    for name, attrs in (("cron.scheduler", compat.SCHEDULER_ATTRS),
                        ("cron.scheduler_delivery", compat.DELIVERY_FUNCS)):
        module = types.ModuleType(name)
        for attr in attrs:
            setattr(module, attr, lambda: pytest.fail("probe only"))
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    cj = synthetic_cron_jobs()
    monkeypatch.setattr(rubyctl, "cron_api", lambda profile: cj)
    return cj


@pytest.mark.parametrize("cmd,verify_rc", [("status", 0), ("verify", 0), ("verify", 1)])
def test_rubyctl_prints_warning_and_keeps_the_exit_code(tmp_path, monkeypatch, capsys, compatible_hermes, cmd,
                                                        verify_rc):
    import rubyctl
    home = _installed(tmp_path)
    monkeypatch.setattr(rubyctl, "verify_installed", lambda h, cj=None: verify_rc)
    monkeypatch.setattr(rubyctl, "budgets_report", lambda data, now=None: "budgets: test")
    monkeypatch.setattr(sender, "urllib_transport", FakeTelegram([member("member")]))
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", cmd, "--hermes-home", str(home)])
    assert rubyctl.main() == verify_rc
    out = capsys.readouterr().out
    assert "WARNING" in out and "not an administrator" in out and TOKEN not in out


def test_rubyctl_network_failure_is_unknown_warning_not_failure(tmp_path, monkeypatch, capsys, compatible_hermes):
    import rubyctl
    home = _installed(tmp_path)
    monkeypatch.setattr(rubyctl, "verify_installed", lambda h, cj=None: 0)
    monkeypatch.setattr(sender, "urllib_transport", FakeTelegram([OSError(f"bot{TOKEN} unreachable")]))
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "verify", "--hermes-home", str(home)])
    assert rubyctl.main() == 0
    out = capsys.readouterr().out
    assert "admin status unknown" in out and TOKEN not in out