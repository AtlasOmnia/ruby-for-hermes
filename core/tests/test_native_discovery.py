"""discovery lane: :func:`ruby.native_targets.discover` against the real stock Hermes cron scheduler.

Every Hermes-side step runs in a fresh interpreter (under ``sandbox-exec`` with remote network denied when present)
against a synthetic Hermes root in the test's temp dir: the installed public Hermes (``HERMES_AGENT_DIR``) supplies the
profile identity checks, gateway config, platform plugins (Telegram, Discord), ``cron_delivery_targets``, the
delivery resolver, the cron store and ``cron.scheduler.tick``. Delivery goes through Hermes' own live-adapter lane
into two isolated simulated adapters (they record and acknowledge, nothing leaves the process); the standalone lane
and the reconnect queue are replaced by tripwires, so any fallback fails the test. Tokens and ids are synthetic.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from child_env import child_env
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
SANDBOX = Path("/usr/bin/sandbox-exec")
NO_REMOTE = "(version 1)(allow default)(deny network-outbound (remote ip))"
LITERAL = "Ruby has a suggestion. Open Ruby to review it."
TG, TG_THREAD, TG_NEW, TG_ENV = "-1001234567890", "42", "-1009876543210", "-1005550001111"
DC = "900800700600500400"

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "scheduler_delivery.py").exists()
                                or not (AGENT / "plugins" / "platforms" / "telegram").is_dir(),
                                reason="installed Hermes (HERMES_AGENT_DIR) not present")

TOKENS_ENV = "TELEGRAM_BOT_TOKEN=123456:synthetic-not-a-key\nDISCORD_BOT_TOKEN=synthetic.discord.not-a-key\n"


def _config(telegram=f'{{platform: telegram, chat_id: "{TG}", name: Home, thread_id: "{TG_THREAD}"}}',
            discord=f'{{platform: discord, chat_id: "{DC}", name: Home}}', extra: str = "") -> str:
    out = "platforms:\n"
    for name, home in (("telegram", telegram), ("discord", discord)):
        out += f"  {name}:\n    enabled: true\n" + (f"    home_channel: {home}\n" if home else "")
    return out + extra


def _profile(tmp_path: Path, *, config: str | None = None, env: str = TOKENS_ENV, name: str = "ruby") -> Path:
    profile = tmp_path / "h" / ".hermes" / "profiles" / name
    (profile / "scripts").mkdir(parents=True, exist_ok=True)
    (profile / "config.yaml").write_text(_config() if config is None else config)
    (profile / ".env").write_text(env)
    (profile / "scripts" / "notice.py").write_text(f"print({LITERAL!r})\n")
    (profile / "scripts" / "broken.py").write_text("import sys\nprint('private detail 1234')\nsys.exit(3)\n")
    return profile


def _py(tmp_path: Path, profile: Path, code: str, *, path=None, no_site: bool = False, **extra) -> dict:
    """Run ``code`` (after :data:`HARNESS`) in a fresh interpreter; returns its last stdout line as JSON."""
    path = [REPO, AGENT] if path is None else path
    src = "import sys\nsys.path[0:0] = " + repr([str(p) for p in path]) + "\n" + HARNESS + textwrap.dedent(code)
    # no_site: skip site-packages so a venv that installs Hermes (editable finder or .pth) cannot supply it
    argv = [sys.executable, *(["-S"] if no_site else []), "-c", src]
    if SANDBOX.exists():
        argv = [str(SANDBOX), "-p", NO_REMOTE] + argv
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "h"), "TMPDIR": str(tmp_path), "HERMES_HOME": str(profile),
           "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1", "HERMES_DISABLE_LAZY_INSTALLS": "1", **extra}
    r = subprocess.run(argv, capture_output=True, text=True, timeout=240, cwd=str(tmp_path), env=child_env(env))
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-4000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


# The child side. Imports Hermes lazily so a child without Hermes on its path can still call ``discover``.
HARNESS = textwrap.dedent(f"""
    import json, os
    from pathlib import Path
    LITERAL = {LITERAL!r}

    def world():
        import asyncio, threading
        from gateway.config import Platform
        from gateway.platforms.base import SendResult
        from cron import scheduler_delivery as sd
        sent, fallback = [], []

        class SimulatedAdapter:
            # Records the live-lane send and acknowledges it with a message id; nothing leaves the process.
            def __init__(self, name):
                self.name = name

            async def send(self, chat_id, content, reply_to=None, metadata=None):
                sent.append({{"adapter": self.name, "chat_id": chat_id,
                             "thread_id": (metadata or {{}}).get("thread_id"), "content": content}})
                return SendResult(success=True, message_id=str(1000 + len(sent)))

        def tripwire(*a, **k):
            fallback.append(1)
            raise AssertionError("standalone/queue fallback reached")

        sd._standalone_send = tripwire
        sd._queue_for_live_reconnect = tripwire
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, daemon=True).start()
        adapters = {{Platform(p): SimulatedAdapter(p) for p in ("telegram", "discord")}}
        return sent, fallback, adapters, loop

    def notice_job(deliver, script="notice.py", **kw):
        from cron import jobs as cj
        opts = dict(failure_deliver="local", wrap_response=False)
        opts.update(kw)
        return cj.create_job(prompt=None, schedule="every 1h", name="[ruby] Notice", deliver=deliver, script=script,
                             no_agent=True, **opts)["id"]

    def fire(job_id, w):
        from datetime import datetime, timedelta, timezone
        from cron import jobs as cj, scheduler as sch
        sent, fallback, adapters, loop = w
        del sent[:]
        cj.update_job(job_id, {{"next_run_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}})
        n = sch.tick(verbose=False, adapters=adapters, loop=loop)
        job = cj.get_job(job_id)
        return {{"ticked": n, "sent": list(sent), "fallback": len(fallback), "status": job.get("last_status"),
                "delivery_error": job.get("last_delivery_error"), "error": job.get("last_error")}}

    def tree(root):
        return sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
                      for p in Path(root).rglob("*") if p.is_file())
""")


def _expect(adapter: str, chat: str, thread=None, content: str = LITERAL) -> list:
    return [{"adapter": adapter, "chat_id": chat, "thread_id": thread, "content": content}]


# ---------------------------------------------------------------- discovery

def test_discover_offers_each_home_as_one_exact_token(tmp_path):
    profile = _profile(tmp_path)
    out = _py(tmp_path, profile, """
        from cron import scheduler as sch, scheduler_delivery as sd
        from ruby import native_targets
        root = Path(os.environ["HOME"]) / ".hermes"
        with sch._fire_secret_scope():          # a stock read first: a fresh profile's first load writes SOUL.md
            stock = sorted(t["id"] for t in sd.cron_delivery_targets())   # and a config backup (Hermes' own)
        before, env_before = tree(root), dict(os.environ)
        got = native_targets.discover()
        print(json.dumps({"got": got, "stock": stock, "same_tree": tree(root) == before,
                          "env_changed": sorted(k for k in set(env_before) | set(os.environ)
                                                if env_before.get(k) != os.environ.get(k))}))
    """)
    assert out["got"] == {"telegram": f"telegram:{TG}:{TG_THREAD}", "discord": f"discord:{DC}"}
    assert out["stock"] == ["bot-chat:default", "bot-chat:ruby", "discord", "telegram"]   # Bot Chat never offered
    assert out["same_tree"] is True                       # discovery writes nothing under the Hermes root
    print(json.dumps({"discover": out["got"], "env_changed_by_discover": out["env_changed"]}))


# ---------------------------------------------------------------- the real stock scheduler delivers each pin

def test_stock_tick_delivers_each_pinned_token_only_to_its_home(tmp_path):
    profile = _profile(tmp_path)
    out = _py(tmp_path, profile, """
        from ruby import native_targets
        w = world()
        got = native_targets.discover()
        runs = {name: fire(notice_job(token), w) for name, token in got.items()}
        print(json.dumps({"got": got, "runs": runs}))
    """)
    assert set(out["got"]) == {"telegram", "discord"}
    expect = {"telegram": _expect("telegram", TG, TG_THREAD), "discord": _expect("discord", DC)}
    for name, run in out["runs"].items():
        assert run["ticked"] == 1 and run["fallback"] == 0, run
        assert run["sent"] == expect[name], run                      # one send, the pinned home, the literal only
        assert (run["status"], run["delivery_error"], run["error"]) == ("ok", None, None)
    print(json.dumps({n: r["sent"] for n, r in out["runs"].items()}))


def test_home_change_never_moves_a_pinned_job_and_is_visible_to_discover(tmp_path):
    profile = _profile(tmp_path)
    first = _py(tmp_path, profile, """
        from ruby import native_targets
        got = native_targets.discover()
        print(json.dumps({"token": got["telegram"], "pinned": notice_job(got["telegram"]),
                          "bare": notice_job("telegram")}))
    """)
    # The owner moves the Telegram home (e.g. /sethome in another chat).
    (profile / "config.yaml").write_text(_config(telegram=f'{{platform: telegram, chat_id: "{TG_NEW}", name: Home}}'))
    moved = _py(tmp_path, profile, f"""
        from ruby import native_targets
        w = world()
        print(json.dumps({{"now": native_targets.discover(), "pinned": fire({first['pinned']!r}, w),
                          "bare": fire({first['bare']!r}, w)}}))
    """)
    assert moved["now"]["telegram"] == f"telegram:{TG_NEW}" != first["token"]   # the parent's pin comparison sees it
    assert moved["pinned"]["sent"] == _expect("telegram", TG, TG_THREAD)         # the pin stays put ...
    assert moved["bare"]["sent"] == _expect("telegram", TG_NEW)                  # ... a bare name would have followed
    # The home is removed: Telegram is no longer offered; the pinned job still reaches only its own chat.
    (profile / "config.yaml").write_text(_config(telegram=None))
    gone = _py(tmp_path, profile, f"""
        from ruby import native_targets
        w = world()
        print(json.dumps({{"now": native_targets.discover(), "pinned": fire({first['pinned']!r}, w),
                          "bare": fire({first['bare']!r}, w)}}))
    """)
    assert gone["now"] == {"discord": f"discord:{DC}"}
    assert gone["pinned"]["sent"] == _expect("telegram", TG, TG_THREAD) and gone["pinned"]["fallback"] == 0
    assert gone["bare"]["sent"] == [] and gone["bare"]["fallback"] == 0          # nothing falls over to Discord
    assert gone["bare"]["status"] == "delivery_failed" and "no delivery target resolved" in gone["bare"]["delivery_error"]
    print(json.dumps({"pinned": first["token"], "after_move": moved["now"], "after_removal": gone["now"]}))


def test_env_home_channel_wins_as_it_does_at_fire_time(tmp_path):
    # .env names another Telegram home than config.yaml: the fire resolves .env, so discover must too.
    profile = _profile(tmp_path, env=TOKENS_ENV + f"TELEGRAM_HOME_CHANNEL={TG_ENV}\n")
    out = _py(tmp_path, profile, """
        from cron import scheduler_delivery as sd
        from ruby import native_targets
        w = world()
        unscoped = sd.resolve_cron_destination({"id": "x", "name": "x"}, "telegram")[0]
        got = native_targets.discover()
        print(json.dumps({"got": got, "unscoped": unscoped, "bare": fire(notice_job("telegram"), w),
                          "pinned": fire(notice_job(got["telegram"]), w)}))
    """)
    assert out["got"]["telegram"] == f"telegram:{TG_ENV}"
    assert out["bare"]["sent"] == out["pinned"]["sent"] == _expect("telegram", TG_ENV)
    # Outside the fire's secret scope (a process that never loaded the profile .env) the same resolver reads
    # config.yaml: that is the mismatch discover avoids by resolving under ``_fire_secret_scope``.
    print(json.dumps({"discover": out["got"]["telegram"], "unscoped_home": out["unscoped"]}))


# ---------------------------------------------------------------- refusals

MATRIX_ENV = "MATRIX_HOMESERVER=https://matrix.home.example\nMATRIX_ACCESS_TOKEN=synthetic-matrix-not-a-key\n"


def _matrix(room: str) -> str:
    return f'  matrix:\n    enabled: true\n    home_channel: {{platform: matrix, chat_id: "{room}", name: Home}}\n'


def test_uncertain_homes_are_never_offered(tmp_path):
    clean = {"discord": f"discord:{DC}"}
    cases = {
        # a channel NAME: the explicit token would go through the channel directory (here: another chat) ...
        "directory_name": (_config(telegram='{platform: telegram, chat_id: "general", name: Home}'),
                           TOKENS_ENV, {"platforms": {"telegram": [{"id": TG_NEW, "name": "general"}]}}),
        # ... or, with no directory entry yet, be handed through unresolved (and follow a later directory entry)
        "unresolved_name": (_config(telegram='{platform: telegram, chat_id: "general", name: Home}'), TOKENS_ENV,
                            None),
        # a named Telegram DM topic: created on send, never a fixed lane
        "named_topic": (_config(telegram='{platform: telegram, chat_id: "123456789", name: Home, thread_id: Ruby}'),
                        TOKENS_ENV, None),
        # a comma would split the deliver value into two targets; whitespace inside an id
        "comma": (_config(telegram=f'{{platform: telegram, chat_id: "{TG},{TG_NEW}", name: Home}}'), TOKENS_ENV, None),
        "space": (_config(telegram='{platform: telegram, chat_id: "-100 123", name: Home}'), TOKENS_ENV, None),
        # a Matrix room id Hermes accepts as explicit as written: the comma splits it into two deliver targets
        "matrix_comma": (_config(telegram=None, extra=_matrix("!dm,room:home.example")), TOKENS_ENV + MATRIX_ENV,
                         None),
        # connected but no home channel; home set but the platform is not connected (no bot token)
        "no_home": (_config(telegram=None), TOKENS_ENV, None),
        "not_connected": (_config(), "DISCORD_BOT_TOKEN=synthetic.discord.not-a-key\n", None),
        # relay-fronted (process env or profile .env): a connector transport this lane cannot verify
        "relay_fronted_dotenv": (_config(), TOKENS_ENV + "GATEWAY_RELAY_PLATFORMS=telegram\n", None),
        "relay_fronted_env": (_config(), TOKENS_ENV, None),
        # control: a clean Matrix room id (with its ':') round-trips and is offered
        "matrix_clean": (_config(telegram=None, extra=_matrix("!dmroom:home.example")), TOKENS_ENV + MATRIX_ENV, None),
    }
    extra = {"relay_fronted_env": {"GATEWAY_RELAY_PLATFORMS": "telegram"}}
    expect = {"matrix_clean": {**clean, "matrix": "matrix:!dmroom:home.example"}}
    seen = {}
    for case, (config, env, directory) in cases.items():
        profile = _profile(tmp_path / case, config=config, env=env)
        if directory is not None:
            (profile / "channel_directory.json").write_text(json.dumps(directory))
        seen[case] = _py(tmp_path / case, profile, """
            from ruby import native_targets
            print(json.dumps(native_targets.discover()))
        """, **extra.get(case, {}))
    for case, got in seen.items():
        assert got == expect.get(case, clean), (case, got)    # the uncertain home refused; the clean one still offered
    print(json.dumps(seen))


def test_unverified_profile_or_no_hermes_offers_nothing(tmp_path):
    profile = _profile(tmp_path)
    gone = _profile(tmp_path, name="gone")          # a complete profile, then deleted in Hermes (tombstoned)
    code = """
        from ruby import native_targets
        print(json.dumps(native_targets.discover()))
    """
    assert _py(tmp_path, gone, """
        import hermes_constants as hc
        from cron import scheduler as sch, scheduler_delivery as sd
        stone = hc.profile_tombstone_path(Path(os.environ["HERMES_HOME"]))
        stone.parent.mkdir(parents=True, exist_ok=True)
        stone.write_bytes(hc.TOMBSTONE_DELETED)
        with sch._fire_secret_scope():
            homes = [t["id"] for t in sd.cron_delivery_targets() if t["home_target_set"]]
        print(json.dumps(homes))
    """) == ["telegram", "discord", "bot-chat:default", "bot-chat:ruby"]   # stock still lists the deleted one's homes
    assert _py(tmp_path, gone, code) == {}                           # ... discover offers nothing for it
    assert _py(tmp_path, profile, code, path=[REPO], no_site=True) == {}   # standalone Ruby: Hermes not importable
    assert _py(tmp_path, profile, code) != {}


# ---------------------------------------------------------------- job options the parent must pin

def test_failure_lane_and_wrapper_must_be_pinned_on_the_job(tmp_path):
    profile = _profile(tmp_path)
    out = _py(tmp_path, profile, """
        from ruby import native_targets
        w = world()
        token = native_targets.discover()["discord"]
        print(json.dumps({
            "failed_local": fire(notice_job(token, script="broken.py"), w),
            "failed_default": fire(notice_job(token, script="broken.py", failure_deliver=None), w),
            "wrapped": fire(notice_job(token, wrap_response=None), w)}))
    """)
    assert out["failed_local"]["sent"] == [] and out["failed_local"]["status"] == "error"
    # Without failure_deliver=local, Hermes' failure notice (dynamic text: job name, id, commands) goes to the chat.
    (leaked,) = out["failed_default"]["sent"]
    assert leaked["content"] != LITERAL and "[ruby] Notice" in leaked["content"] and "hermes cron" in leaked["content"]
    # Without wrap_response=False, Hermes wraps the literal in its job header and footer.
    (wrapped,) = out["wrapped"]["sent"]
    assert wrapped["content"] != LITERAL and LITERAL in wrapped["content"] and "[ruby] Notice" in wrapped["content"]
