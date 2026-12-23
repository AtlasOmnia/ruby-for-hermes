"""Acceptance: the real joined native notices lifecycle through the Controls backend, against stock Hermes, offline.

Everything is real except the outside world. The REAL host app (``hermes_cli.web_server.app``, its auth gate and
plugin mount) serves ``GET /notices`` / ``POST /notices``. The backend runs the committed ``NOTICES_TRUST`` pins (not
monkeypatched) from the candidate core the install manifest names, in its private snapshot child, against the stock
Hermes checkout that runs this dashboard. In that child, Ruby's own ``ruby.native_jobs`` lists the options through the
parent's real ``native_targets.eligible()`` (stock ``cron_delivery_targets`` + resolver), and it selects, switches and
disconnects in the real stock cron store of the synthetic ``ruby`` profile. That profile has a Telegram and a Discord
home channel configured with synthetic bot tokens. Nothing is ever sent: no scheduler runs and no adapter exists.
``proof-acceptance/run.sh`` runs the whole process under ``sandbox-exec`` (remote network and live-home reads and
writes denied). Invented ids only.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME

BASE = "/api/plugins/ruby-controls"
WS = RUBY_HOME / "workspace"
MANIFEST = WS / "manifest.json"
CONFIG = RUBY_HOME / "config.yaml"
DOTENV = RUBY_HOME / ".env"
STORE = RUBY_HOME / "cron" / "jobs.json"
CORE = Path(os.environ.get("RC_RUBY_CORE", "/nonexistent"))
TG, DC = "-1001234567890", "900800700600500400"
TG_BOT, DC_BOT = "123456:synthetic-not-a-key", "synthetic.discord.not-a-key"
TOKENS = {"telegram": f"telegram:{TG}", "discord": f"discord:{DC}"}
RAW = (TG, DC, TG_BOT, DC_BOT, "telegram:", "discord:", "chat_id", "deliver")
STATUS_KEYS = {"state", "selected", "options", "revision"}
NOTICE_ENV = ["HERMES_DISABLE_LAZY_INSTALLS", "HERMES_HOME", "HOME", "LANG", "PATH"]


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


def _config() -> str:
    out = "plugins:\n  enabled:\n  - ruby-controls\nplatforms:\n"
    for name, chat in (("telegram", TG), ("discord", DC)):
        out += f'  {name}:\n    enabled: true\n    home_channel: {{platform: {name}, chat_id: "{chat}", name: Home}}\n'
    return out


def _stock(code: str) -> str:
    """Run ``code`` with the stock Hermes cron store API in a fresh interpreter scoped to the synthetic profile
    (what ``rubyctl install`` does to register Ruby's tick job); returns its last stdout line."""
    agent = _plugin()._notices_agent_dir()
    assert agent, "the dashboard's Hermes checkout has no cron store"
    src = f"import sys\nsys.path.insert(0, {agent!r})\nfrom pathlib import Path\nHOME = Path({str(RUBY_HOME)!r})\n" + code
    r = subprocess.run([sys.executable, "-I", "-B", "-c", src], capture_output=True, text=True, timeout=120,
                       cwd=str(RUBY_HOME), env={"HERMES_HOME": str(RUBY_HOME), "HOME": os.environ["HOME"],
                                                "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                                                "HERMES_DISABLE_LAZY_INSTALLS": "1"})
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    return r.stdout.strip().splitlines()[-1]


def _jobs() -> dict:
    return {j["id"]: j for j in json.loads(STORE.read_text())["jobs"]}


def _notice_jobs() -> list[dict]:
    return [j for j in _jobs().values() if Path(str(j.get("script") or "")).name == "ruby_notice.py"]


def _snapshots() -> list[str]:
    return sorted(p.name for p in Path(tempfile.gettempdir()).glob("rc-notices-*"))


@pytest.fixture
def installed():
    """The synthetic ``ruby`` profile as an installed Ruby with two configured home channels: the packaged scripts
    (staged by the runner), Telegram + Discord enabled with synthetic bot tokens, Ruby's ``[ruby] Tick`` job active
    in the stock cron store and the install manifest naming it and the trusted candidate checkout."""
    api = _plugin()
    for rel in ("ruby_notice.py", "ruby/native_jobs.py", "ruby/native_targets.py"):
        assert (RUBY_HOME / "scripts" / rel).read_bytes() == (CORE / rel).read_bytes(), rel
    assert "ruby/native_jobs.py" in api.NOTICES_TRUST
    pins = {rel: hashlib.sha256((CORE / rel).read_bytes()).hexdigest() for rel in api.NOTICES_TRUST}
    assert pins == api.NOTICES_TRUST, "NOTICES_TRUST is not the candidate core: re-pin before acceptance"
    old_config = CONFIG.read_bytes()
    CONFIG.write_text(_config())
    DOTENV.write_text(f"TELEGRAM_BOT_TOKEN={TG_BOT}\nDISCORD_BOT_TOKEN={DC_BOT}\n")
    DOTENV.chmod(0o600)
    spec = next(j for j in json.loads((CORE / "jobs" / "jobs.json").read_text())["jobs"] if j["key"] == "tick")
    tick = _stock(f"""
from cron import jobs as cj
with cj.use_cron_store(HOME):
    job = cj.create_job(prompt="", schedule={spec['schedule']!r}, name={spec['name']!r}, deliver="local",
                        script={spec['script']!r}, enabled_toolsets=[], no_agent=True, catch_up=False,
                        timezone={spec['timezone']!r})
print(job["id"])
""")
    MANIFEST.write_text(json.dumps({"repo": str(CORE), "commit": "0" * 40, "profile": "ruby",
                                    "hermes_home": str(ROOT), "files": {}, "jobs": {"tick": tick}}))
    yield tick
    for name in ("manifest.json", "native-notices.json", "native-notices.lock", "messages-disconnected"):
        p = WS / name
        if p.exists() or p.is_symlink():
            p.unlink()
    _stock(f"""
from cron import jobs as cj
with cj.use_cron_store(HOME):
    for j in cj.list_jobs(include_disabled=True):
        cj.remove_job(j["id"])
print("ok")
""")
    DOTENV.unlink()
    CONFIG.write_bytes(old_config)


@pytest.fixture
def spawns(monkeypatch):
    api, seen = _plugin(), []
    real = api.subprocess.run

    def spy(argv, *a, **kw):
        if any(str(x).endswith(api.NOTICES_DRIVER) for x in argv):
            seen.append((list(argv), sorted((kw.get("env") or {}).keys())))
        return real(argv, *a, **kw)
    monkeypatch.setattr(api.subprocess, "run", spy)
    return seen


def _clear(text: str, *ids: str):
    """No deliver token, chat id, bot token, job id or local path in anything the browser receives."""
    for s in (*RAW, *ids, str(ROOT), str(CORE), "Traceback"):
        assert s not in text, (s, text)


def _get(client, auth, *ids) -> dict:
    r = client.get(f"{BASE}/notices", headers=auth)
    assert r.status_code == 200, r.text
    _clear(r.text, *ids)
    st = r.json()
    assert set(st) == STATUS_KEYS and all(set(o) == {"platform", "code"} for o in st["options"])
    return st


def _post(client, auth, *ids, **body):
    r = client.post(f"{BASE}/notices", headers=auth, json={"target_profile": "ruby", **body})
    _clear(r.text, *ids)
    return r


def _codes(st) -> dict:
    return {o["platform"]: o["code"] for o in st["options"]}


def _state_file_clear():
    raw = (WS / "native-notices.json").read_text()
    for s in (TG, DC, TG_BOT, DC_BOT, "telegram:", "discord:"):
        assert s not in raw, s
    assert (WS / "native-notices.json").stat().st_mode & 0o777 == 0o600
    return json.loads(raw)


def test_list_select_switch_disconnect_through_the_real_joined_stack(host, installed, spawns):
    client, auth = host
    tick = installed
    tick_before = _jobs()[tick]
    snaps = _snapshots()

    # List: both configured home channels, nothing preselected, nothing written by reading.
    before = sorted(p.name for p in WS.iterdir())
    off = _get(client, auth, tick)
    assert off["state"] == "off" and off["selected"] == ""
    assert sorted(_codes(off)) == ["discord", "telegram"]
    assert sorted(p.name for p in WS.iterdir()) == before and _notice_jobs() == []
    assert not (WS / "messages-disconnected").exists()

    # Unauthenticated: never reaches Ruby.
    n = len(spawns)
    assert client.post(f"{BASE}/notices", json={"target_profile": "ruby", "op": "select", "platform": "telegram",
                                                "code": _codes(off)["telegram"]}).status_code == 401
    assert len(spawns) == n and _notice_jobs() == []

    # Select Telegram with the reviewed code: one pinned job, legacy messages held first.
    r = _post(client, auth, tick, op="select", platform="telegram", code=_codes(off)["telegram"])
    assert r.status_code == 200, r.text
    tg = r.json()
    assert tg["state"] == "active" and tg["selected"] == "telegram" and tg["revision"] != off["revision"]
    assert _get(client, auth, tick) == tg
    [job1] = _notice_jobs()
    _clear(json.dumps(tg), job1["id"])
    assert job1["deliver"] == TOKENS["telegram"] and job1["no_agent"] is True and job1["enabled"] is True
    assert job1["failure_deliver"] == "local" and job1["wrap_response"] is False and job1.get("origin") is None
    assert job1["name"].startswith("[ruby-notice g1 ")
    assert (WS / "messages-disconnected").read_bytes() == b"held\n"
    saved = _state_file_clear()
    assert saved["generation"] == 1 and saved["selection"]["platform"] == "telegram"
    assert saved["selection"]["job_id"] == job1["id"]

    # The code reviewed while off is stale now; a replay never moves the choice.
    r = _post(client, auth, tick, job1["id"], op="select", platform="discord", code=_codes(off)["discord"])
    assert r.status_code == 409 and r.json() == {"ok": False, "code": "stale_choice"}
    assert [j["id"] for j in _notice_jobs()] == [job1["id"]]

    # Switch to Discord with the code offered now: the old generation's job is gone, one new pinned job.
    assert sorted(_codes(tg)) == ["discord", "telegram"]
    r = _post(client, auth, tick, job1["id"], op="select", platform="discord", code=_codes(tg)["discord"])
    assert r.status_code == 200, r.text
    dc = r.json()
    assert dc["state"] == "active" and dc["selected"] == "discord" and dc["revision"] != tg["revision"]
    [job2] = _notice_jobs()
    assert job2["id"] != job1["id"] and job1["id"] not in _jobs()
    assert job2["deliver"] == TOKENS["discord"] and job2["name"].startswith("[ruby-notice g2 ")
    _clear(json.dumps(dc), job1["id"], job2["id"])
    saved = _state_file_clear()
    assert saved["generation"] == 2 and saved["selection"]["platform"] == "discord"
    r = _post(client, auth, tick, job2["id"], op="select", platform="telegram", code=_codes(tg)["telegram"])
    assert r.status_code == 409 and r.json()["code"] == "stale_choice"

    # Disconnect: a revision reviewed before the switch is refused; the current one holds.
    r = _post(client, auth, tick, job2["id"], op="disconnect", revision=tg["revision"])
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    assert [j["id"] for j in _notice_jobs()] == [job2["id"]]
    r = _post(client, auth, tick, job2["id"], op="disconnect", revision=dc["revision"])
    assert r.status_code == 200, r.text
    held = r.json()
    assert held["state"] == "held" and held["selected"] == ""
    assert _notice_jobs() == [] and (WS / "messages-disconnected").read_bytes() == b"held\n"
    saved = _state_file_clear()
    assert saved["selection"] is None and saved["pending"] is None and saved["generation"] == 3
    r = _post(client, auth, tick, op="disconnect", revision=dc["revision"])                 # replay
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    assert _get(client, auth, tick, job1["id"], job2["id"]) == held

    # Resume: a used revision is refused; the current one ends the hold and leaves nothing behind.
    r = _post(client, auth, tick, op="resume", revision=dc["revision"])
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    r = _post(client, auth, tick, op="resume", revision=held["revision"])
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "off" and r.json()["selected"] == "" and _notice_jobs() == []
    assert not (WS / "messages-disconnected").exists() and not (WS / "native-notices.json").exists()

    # Ruby's own tick job was never touched; only notice jobs came and went.
    assert set(_jobs()) == {tick}
    assert {k: v for k, v in _jobs()[tick].items() if k not in ("next_run_at", "last_run_at")} == \
        {k: v for k, v in tick_before.items() if k not in ("next_run_at", "last_run_at")}

    # Every request ran the pinned snapshot child, never the checkout, with the minimal environment.
    assert len(spawns) >= 9 and _snapshots() == snaps
    for argv, env in spawns:
        assert argv[0] == sys.executable and argv[1:3] == ["-I", "-B"]
        assert Path(argv[3]).parent.name.startswith("rc-notices-") and str(CORE) not in " ".join(argv)
        assert env == NOTICE_ENV
