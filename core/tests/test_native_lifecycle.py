"""lifecycle lane: ``ruby.native_jobs`` (selection, the pinned notice job, guard) and ``ruby_notice.py``.

Every Hermes-side step runs in a fresh interpreter (under ``sandbox-exec`` with remote network denied when present)
against a synthetic Hermes root in the test's temp dir. The installed public Hermes (``HERMES_AGENT_DIR``) supplies
profile verification, the gateway config, ``cron_delivery_targets``, the REAL cron store (``cron.jobs``) and the
REAL scheduler (``cron.scheduler.tick``) that spawns the installed ``ruby_notice.py``. Delivery goes into two simulated
live adapters (record and acknowledge, nothing leaves the process); the standalone lane and the reconnect queue are
tripwires. ``native_targets.eligible()`` is the parent's wrapper; it does not exist in this lane, so the installed
copy carries a fixture with the contract's shape (``discover()`` minus thread / topic tokens). Ids and tokens are
synthetic.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from child_env import child_env, link_dir, privacy_gaps
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
SANDBOX = Path("/usr/bin/sandbox-exec")
NO_REMOTE = "(version 1)(allow default)(deny network-outbound (remote ip))"
LITERAL = "Ruby has a suggestion. Open Ruby to review it."
TG, TG_NEW, DC = "-1001234567890", "-1009876543210", "900800700600500400"
TOKENS_ENV = "TELEGRAM_BOT_TOKEN=123456:synthetic-not-a-key\nDISCORD_BOT_TOKEN=synthetic.discord.not-a-key\n"
NOW = "2026-12-15T10:00:00-05:00"          # Tuesday 10:00 local, inside the legacy hours

pytestmark = pytest.mark.skipif(not (AGENT / "cron" / "scheduler.py").exists()
                                or not (AGENT / "plugins" / "platforms" / "telegram").is_dir(),
                                reason="installed Hermes (HERMES_AGENT_DIR) not present")

ELIGIBLE_FIXTURE = '''

def eligible():
    """TEST FIXTURE (lifecycle lane): the parent's wrapper -- discover() minus thread / topic tokens."""
    return {p: t for p, t in discover().items() if t.count(":") == 1}
'''


def _config(tg: str | None = TG, dc: str | None = DC) -> str:
    out = "platforms:\n"
    for name, chat in (("telegram", tg), ("discord", dc)):
        out += f"  {name}:\n    enabled: true\n"
        if chat:
            out += f'    home_channel: {{platform: {name}, chat_id: "{chat}", name: Home}}\n'
    return out


def _world(tmp_path: Path, *, tick: str | None = "active") -> Path:
    """A synthetic Hermes root with a verified ``ruby`` profile, Ruby's package + ``ruby_notice.py`` installed in
    its scripts dir, and (``tick``) an installed ``[ruby] Tick`` job ``active`` / ``paused`` in the real cron store
    with the manifest that names it (what ``rubyctl install`` leaves)."""
    root = Path(os.path.realpath(tmp_path)) / "h" / ".hermes"
    profile = root / "profiles" / "ruby"
    scripts = profile / "scripts"
    (profile / "workspace").mkdir(parents=True)
    (profile / "config.yaml").write_text(_config())
    (profile / ".env").write_text(TOKENS_ENV)
    shutil.copytree(REPO / "ruby", scripts / "ruby", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(REPO / "ruby_notice.py", scripts / "ruby_notice.py")
    with open(scripts / "ruby" / "native_targets.py", "a", encoding="utf-8") as fh:
        fh.write(ELIGIBLE_FIXTURE)
    # The cron-spawned script finds Hermes where an installed Ruby does: <root>/hermes-agent (ideas.cron_api).
    link_dir(root / "hermes-agent", AGENT)
    if tick:
        _py(tmp_path, profile, f"""
            from cron import jobs as cj
            from ruby import ideas
            spec = next(j for j in json.loads(open({str(REPO / 'jobs' / 'jobs.json')!r}).read())["jobs"]
                        if j["key"] == "tick")
            cj_ = ideas.cron_api(HOME)
            extra = {{}} if {tick == 'active'} else {{"paused": True, "paused_reason": "installed paused"}}
            with cj_.use_cron_store(HOME):
                job = cj_.create_job(prompt="", schedule=spec["schedule"], name=spec["name"], deliver="local",
                                     script=spec["script"], enabled_toolsets=[], no_agent=True, catch_up=False,
                                     timezone=spec["timezone"], **extra)
            (DATA / "manifest.json").write_text(json.dumps({{"profile": "ruby", "jobs": {{"tick": job["id"]}},
                                                            "files": {{}}}}))
            out({{"tick": job["id"]}})
        """)
    return profile


def _py(tmp_path: Path, profile: Path, code: str, **extra) -> dict:
    """Run ``code`` (after :data:`HARNESS`) in a fresh interpreter with the INSTALLED copy first on sys.path;
    returns its last stdout line as JSON."""
    path = [profile / "scripts", AGENT]
    src = "import sys\nsys.path[0:0] = " + repr([str(p) for p in path]) + "\n" + HARNESS + textwrap.dedent(code)
    argv = [sys.executable, "-c", src]
    if SANDBOX.exists():
        argv = [str(SANDBOX), "-p", NO_REMOTE] + argv
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path(os.path.realpath(tmp_path)) / "h"), "TMPDIR": str(tmp_path),
           "HERMES_HOME": str(profile), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_NOW": NOW, **extra}
    r = subprocess.run(argv, capture_output=True, text=True, timeout=300, cwd=str(tmp_path), env=child_env(env))
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-4000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


HARNESS = textwrap.dedent(f"""
    import contextlib, json, os
    from pathlib import Path
    HOME = Path(os.environ["HERMES_HOME"])
    DATA = HOME / "workspace"
    LITERAL = {LITERAL!r}

    def out(doc):
        print(json.dumps(doc, default=str))

    def call(fn, *a, **k):
        try:
            got = fn(*a, **k)
            return {{"ok": got}}
        except ValueError as exc:
            return {{"error": str(exc)}}

    def nj():
        from ruby import native_jobs
        return native_jobs

    def status():
        return nj().status(DATA)

    def code_of(st, platform):
        return next((o["code"] for o in st["options"] if o["platform"] == platform), "0" * 64)

    def select(platform):
        st = status()
        return call(nj().select, DATA, platform, code_of(st, platform))

    def jobs():
        from ruby import ideas
        return ideas.snapshot(HOME)

    def notice_jobs():
        return [j for j in jobs().values() if Path(str(j.get("script"))).name == "ruby_notice.py"]

    def world():
        import asyncio, threading
        from gateway.config import Platform
        from gateway.platforms.base import SendResult
        from cron import scheduler_delivery as sd
        sent, fallback = [], []

        class SimulatedAdapter:
            def __init__(self, name):
                self.name = name

            async def send(self, chat_id, content, reply_to=None, metadata=None):
                sent.append({{"adapter": self.name, "chat_id": chat_id, "content": content}})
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

    def fire(job_id, w):
        # Hermes' clock is moved to the job's own next slot (a real on-lattice occurrence), as the mission and
        # Ideas journeys do; the scheduler, store, claim and delivery code all run unpatched otherwise.
        import sys
        from datetime import datetime, timedelta
        from unittest import mock
        from cron import jobs as cj, scheduler as sch
        sent, fallback, adapters, loop = w
        del sent[:]
        job = cj.get_job(job_id) or {{}}
        if job.get("next_run_at") is None:
            with cj.use_cron_store(HOME):
                cj.update_job(job_id, {{"next_run_at": None}})
            job = cj.get_job(job_id) or {{}}
        slot = datetime.fromisoformat(job["next_run_at"]) + timedelta(seconds=5) if job.get("next_run_at") \\
            else datetime.now().astimezone()
        mods = [m for name, m in list(sys.modules.items()) if name.startswith("cron") and hasattr(m, "_hermes_now")]
        with contextlib.ExitStack() as stack:
            for m in mods:
                stack.enter_context(mock.patch.object(m, "_hermes_now", return_value=slot))
            n = sch.tick(verbose=False, adapters=adapters, loop=loop)
        job = cj.get_job(job_id) or {{}}
        return {{"ticked": n, "sent": list(sent), "fallback": len(fallback), "status": job.get("last_status"),
                "error": job.get("last_error")}}

    def pilot():
        from datetime import datetime, timedelta
        from ruby import paths
        paths.set_mode(DATA, "pilot", by="test", now=datetime.fromisoformat(os.environ["RUBY_NOW"]) - timedelta(days=3))

    def handoff(text):
        from datetime import datetime, timedelta
        from ruby import sender, store
        from ruby.validate import Verdict
        now = datetime.fromisoformat(os.environ["RUBY_NOW"])
        route = nj().route(DATA)
        if route is None:
            return "no_route"
        conn = store.open_store(DATA)
        try:
            oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:1",
                                     text=text, now=now, band="weekday", kind="offer", shadow=False,
                                     expires_at=now + timedelta(hours=3))

            def boom(*a, **k):
                raise AssertionError("transport reached")
            return sender.deliver_offer(conn, oid, data=DATA, now=now, transport=boom,
                                        revalidate=lambda t: Verdict(True), work_taint=False, channel_binding=route)
        finally:
            conn.close()

    def review():
        from datetime import datetime
        from ruby import native_offers, store
        conn = store.open_store(DATA)
        try:
            return native_offers.review(conn, data=DATA, now=datetime.fromisoformat(os.environ["RUBY_NOW"]))
        finally:
            conn.close()

    def tree():
        return sorted(str(p.relative_to(DATA)) for p in DATA.rglob("*"))
""")


def _state(profile: Path) -> dict:
    return json.loads((profile / "workspace" / "native-notices.json").read_text())


def _no_token(blob: str) -> None:
    for chat in (TG, TG_NEW, DC):
        assert chat not in blob and chat.lstrip("-") not in blob


SHAPE = {"prompt": "", "script": "ruby_notice.py", "no_agent": True, "enabled_toolsets": [],
         "failure_deliver": "local", "attach_to_session": False, "wrap_response": False, "catch_up": False,
         "grace_minutes": 0, "origin": None}


# ---------------------------------------------------------------- status before any choice

def test_off_lists_each_eligible_platform_with_an_opaque_code_and_writes_nothing(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        before = tree()
        a, b = status(), status()
        off_disc = call(nj().disconnect, DATA, a["revision"])
        out({"a": a, "b": b, "same_tree": tree() == before, "tree": tree(), "off_disc": off_disc,
             "routed": nj().route(DATA) is None, "mods": sorted(nj().STATES)})
    """)
    st = out["a"]
    assert out["off_disc"] == {"ok": None}
    assert set(st) == {"state", "selected", "options", "revision"}
    assert st["state"] == "off" and st["selected"] == ""
    assert [o["platform"] for o in st["options"]] == ["discord", "telegram"]
    assert all(set(o) == {"platform", "code"} and len(o["code"]) == 64 and int(o["code"], 16) >= 0
               for o in st["options"])
    assert len(st["revision"]) == 64 and out["a"] == out["b"]               # stable, read-only
    assert out["same_tree"] and "native-notices.json" not in out["tree"] and "native-notices.lock" not in out["tree"]
    assert out["routed"] is True                                            # no selection: no route
    _no_token(json.dumps(st))


def test_wrong_data_and_wrong_profile_are_refused(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        other = Path(os.environ["TMPDIR"]) / "elsewhere"
        other.mkdir()
        out({"other": call(nj().status, other), "rel": call(nj().status, Path("workspace")),
             "sel": call(nj().select, other, "telegram", "0" * 64), "route": nj().route(other) is None,
             "tree": (other / "native-notices.json").exists()})
    """)
    assert out["other"] == {"error": "wrong_data"} and out["rel"] == {"error": "wrong_data"}
    assert out["sel"] == {"error": "wrong_data"} and out["route"] is True and out["tree"] is False
    # Another profile's home is not this process's Hermes home: unverified.
    other = profile.parent / "work"
    (other / "workspace").mkdir(parents=True)
    out = _py(tmp_path, profile, f"""
        out(call(nj().status, Path({str(other / 'workspace')!r})))
    """)
    assert out == {"error": "wrong_data"}


# ---------------------------------------------------------------- select

def test_select_refusals_write_nothing(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        st = status()
        before = (tree(), notice_jobs())
        res = {
            "bad_code": call(nj().select, DATA, "telegram", "0" * 64),
            "other_code": call(nj().select, DATA, "telegram", code_of(st, "discord")),
            "unknown": call(nj().select, DATA, "slack", code_of(st, "telegram")),
            "shape": call(nj().select, DATA, "telegram", "XYZ"),
            "type": call(nj().select, DATA, None, code_of(st, "telegram")),
        }
        out({"res": res, "unchanged": (tree(), notice_jobs()) == before})
    """)
    assert out["res"] == {"bad_code": {"error": "code_mismatch"}, "other_code": {"error": "code_mismatch"},
                          "unknown": {"error": "code_mismatch"}, "shape": {"error": "invalid_request"},
                          "type": {"error": "invalid_request"}}
    assert out["unchanged"] is True


def test_private_channel_choice_cannot_coexist(tmp_path):
    profile = _world(tmp_path)
    ws = profile / "workspace"
    doc = {"schema": "ruby-providers/v1", "choices": {"messages": {
        "key": "telegram", "binding_sha256": "a" * 64, "location": "", "features": ["notify"],
        "selected_at": "2026-12-01T10:00:00-05:00"}}}
    fd = os.open(ws / "providers.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, json.dumps(doc).encode())
    os.close(fd)
    out = _py(tmp_path, profile, """
        from ruby import provider_setup
        assert "messages" in provider_setup.load(DATA)
        out({"sel": select("telegram"), "tree": tree(), "jobs": len(notice_jobs())})
    """)
    assert out["sel"] == {"error": "private_channel_selected"}
    assert "native-notices.json" not in out["tree"] and "messages-disconnected" not in out["tree"]
    assert out["jobs"] == 0


def test_not_installed_offers_nothing_and_select_is_no_job(tmp_path):
    profile = _world(tmp_path, tick=None)
    out = _py(tmp_path, profile, """
        st = status()
        out({"st": st, "sel": call(nj().select, DATA, "telegram", "0" * 64), "jobs": len(notice_jobs()),
             "tree": tree()})
    """)
    assert out["st"]["state"] == "unavailable" and out["st"]["options"] == []
    assert out["sel"] == {"error": "no_job"} and out["jobs"] == 0 and out["tree"] == []


def test_select_pins_one_job_holds_legacy_messages_and_routes(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        before = status()
        res = select("telegram")
        after = status()
        mine = notice_jobs()
        r = nj().route(DATA)
        stale = call(nj().select, DATA, "telegram", code_of(before, "telegram"))
        out({"before": before, "res": res, "after": after, "jobs": mine, "route": [r.platform, r.fingerprint,
             r.current(), r.transport] if r else None, "stale": stale, "tree": tree()})
    """)
    assert out["res"] == {"ok": None}
    after = out["after"]
    assert after["state"] == "active" and after["selected"] == "telegram"
    assert after["revision"] != out["before"]["revision"]
    assert [o["platform"] for o in after["options"]] == ["discord", "telegram"]
    assert out["stale"] == {"error": "code_mismatch"}                    # the old offer never moves the new one
    (job,) = out["jobs"]
    assert {k: job.get(k) for k in SHAPE} == SHAPE
    assert job["deliver"] == f"telegram:{TG}" and job["enabled"] is True and job["state"] == "scheduled"
    assert job["name"].startswith("[ruby-notice g1 ")
    platform, fp, current, transport = out["route"]
    assert (platform, current, transport) == ("telegram", True, "native:telegram") and TG not in fp
    assert "messages-disconnected" in out["tree"]
    for name in ("native-notices.json", "native-notices.lock"):
        assert privacy_gaps(profile / "workspace" / name, 0o600) == []
    state = _state(profile)
    assert state["generation"] == 1 and state["selection"]["platform"] == "telegram"
    assert state["selection"]["job_id"] == job["id"] and state["pending"] is None
    _no_token(json.dumps(state) + json.dumps(after))
    assert (profile / "workspace" / "messages-disconnected").read_bytes() == b"held\n"


def test_paused_install_keeps_the_notice_job_paused_and_unrouted(tmp_path):
    profile = _world(tmp_path, tick="paused")
    out = _py(tmp_path, profile, """
        res = select("telegram")
        out({"res": res, "st": status(), "jobs": notice_jobs(), "route": nj().route(DATA) is None})
    """)
    assert out["res"] == {"ok": None}
    (job,) = out["jobs"]
    assert job["enabled"] is False and job["state"] == "paused"
    assert out["st"]["state"] == "paused" and out["st"]["selected"] == "telegram" and out["route"] is True


def test_a_paused_notice_job_says_so_and_choosing_again_after_ruby_runs_starts_it(tmp_path):
    profile = _world(tmp_path, tick="paused")
    out = _py(tmp_path, profile, """
        from cron import jobs as cj
        select("telegram")
        with cj.use_cron_store(HOME):
            cj.resume_job(json.loads((DATA / "manifest.json").read_text())["jobs"]["tick"])
        only_ruby = status()                                 # Ruby runs, the alert's own job is still paused
        res = select("telegram")
        out({"only_ruby": only_ruby, "res": res, "st": status()["state"], "route": nj().route(DATA) is not None,
             "jobs": len(notice_jobs())})
    """)
    assert out["only_ruby"]["state"] == "paused" and out["only_ruby"]["selected"] == "telegram"
    assert out["res"] == {"ok": None} and out["st"] == "active" and out["route"] is True and out["jobs"] == 1


def test_reselect_is_a_fresh_generation_and_one_job(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        select("telegram")
        first = nj().route(DATA).fingerprint
        old = notice_jobs()[0]["id"]
        res = select("discord")
        mine = notice_jobs()
        r = nj().route(DATA)
        again = select("discord")
        out({"res": res, "old": old, "jobs": mine, "first": first, "fp": r.fingerprint, "platform": r.platform,
             "again": again, "after": notice_jobs(), "fp2": nj().route(DATA).fingerprint})
    """)
    assert out["res"] == {"ok": None} and out["again"] == {"ok": None}
    (job,) = out["jobs"]
    assert job["deliver"] == f"discord:{DC}" and job["id"] != out["old"] and job["name"].startswith("[ruby-notice g2 ")
    assert out["platform"] == "discord" and out["fp"] != out["first"]
    (job3,) = out["after"]
    assert job3["name"].startswith("[ruby-notice g3 ") and out["fp2"] not in (out["fp"], out["first"])
    assert _state(profile)["generation"] == 3


# ---------------------------------------------------------------- end to end through the real scheduler

def test_real_scheduler_delivers_only_the_fixed_notice_to_the_pinned_home(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        pilot()
        select("telegram")
        (job,) = notice_jobs()
        w = world()
        rev = status()["revision"]
        empty = fire(job["id"], w)                                   # nothing handed off: silent
        same_rev = status()["revision"] == rev                       # a fire never makes the revision stale
        handed = handoff("Your library card renewal is due today.")
        first = fire(job["id"], w)
        second = fire(job["id"], w)                                  # consumed once
        out({"empty": empty, "handed": handed, "first": first, "second": second, "review": review(),
             "job": job["id"], "same_rev": same_rev})
    """)
    assert out["empty"]["sent"] == [] and out["empty"]["status"] == "ok" and out["same_rev"] is True
    assert out["handed"] == "unconfirmed"
    assert out["first"]["sent"] == [{"adapter": "telegram", "chat_id": TG, "content": LITERAL}]
    assert out["first"]["fallback"] == 0 and out["first"]["status"] == "ok"
    assert out["second"]["sent"] == []
    (line,) = out["review"]                                          # the owner reads it locally
    assert line.endswith("] Your library card renewal is due today.")
    out_dir = profile / "cron" / "output" / out["job"]
    blob = "".join(p.read_text() for p in out_dir.glob("*.md"))
    assert "library card" not in blob                               # the private text never reaches cron output


def test_home_change_is_changed_and_never_follows_until_reselected(tmp_path):
    profile = _world(tmp_path)
    _py(tmp_path, profile, """
        pilot()
        select("telegram")
        out({"handed": handoff("Water the ferns.")})
    """)
    (profile / "config.yaml").write_text(_config(tg=TG_NEW))      # /sethome elsewhere
    out = _py(tmp_path, profile, """
        st = status()
        (job,) = notice_jobs()
        w = world()
        fired = fire(job["id"], w)
        out({"st": st, "route": nj().route(DATA) is None, "deliver": job["deliver"], "fired": fired,
             "no_new": handoff("Second note.")})
    """)
    assert out["st"]["state"] == "changed" and out["st"]["selected"] == "telegram" and out["route"] is True
    assert out["deliver"] == f"telegram:{TG}"                       # pinned: never moved by the home change
    assert out["fired"]["sent"] == [] and out["fired"]["fallback"] == 0
    assert out["no_new"] == "no_route"
    out = _py(tmp_path, profile, """
        res = select("telegram")                                   # explicit re-selection pins the new home
        (job,) = notice_jobs()
        w = world()
        first = fire(job["id"], w)                                 # the old generation's handoff lapses
        handed = handoff("Third note.")
        second = fire(job["id"], w)
        out({"res": res, "deliver": job["deliver"], "first": first, "handed": handed, "second": second})
    """)
    assert out["res"] == {"ok": None} and out["deliver"] == f"telegram:{TG_NEW}"
    assert out["first"]["sent"] == []
    assert out["handed"] == "unconfirmed"
    assert out["second"]["sent"] == [{"adapter": "telegram", "chat_id": TG_NEW, "content": LITERAL}]


def test_platform_gone_is_unavailable_and_silent(tmp_path):
    profile = _world(tmp_path)
    _py(tmp_path, profile, """
        pilot()
        select("telegram")
        out({"handed": handoff("Call the dentist.")})
    """)
    (profile / "config.yaml").write_text(_config(tg=None))
    out = _py(tmp_path, profile, """
        (job,) = notice_jobs()
        out({"st": status(), "route": nj().route(DATA) is None, "fired": fire(job["id"], world())})
    """)
    assert out["st"]["state"] == "unavailable" and out["route"] is True
    assert [o["platform"] for o in out["st"]["options"]] == ["discord"]
    assert out["fired"]["sent"] == []


# ---------------------------------------------------------------- guard: drift, duplicates, unsafe state

def test_hand_edited_job_is_invalid_silent_and_left_alone(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        from cron import jobs as cj
        pilot()
        select("telegram")
        handoff("Pick up the parcel.")
        (job,) = notice_jobs()
        with cj.use_cron_store(HOME):
            cj.update_job(job["id"], {"deliver": "telegram"})          # outside edit: bare home token
        st = status()
        fired = fire(job["id"], world())
        sel = select("discord")
        disc = call(nj().disconnect, DATA, status()["revision"])
        out({"st": st, "route": nj().route(DATA) is None, "fired": fired, "sel": sel, "disc": disc,
             "after": status(), "left": [j["deliver"] for j in notice_jobs()]})
    """)
    assert out["st"]["state"] == "invalid" and out["route"] is True
    assert out["fired"]["sent"] == []
    assert out["sel"] == {"error": "job_drift"}
    assert out["disc"] == {"error": "job_drift"}                       # held anyway; the edited job is not Ruby's to remove
    assert out["after"]["state"] == "held" and out["left"] == ["telegram"]


def test_duplicate_notice_job_fails_closed(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, f"""
        from cron import jobs as cj
        pilot()
        select("telegram")
        handoff("Return the library book.")
        with cj.use_cron_store(HOME):
            dup = cj.create_job(prompt="", schedule="every 1h", name="stray copy", deliver="discord:{DC}",
                                script="ruby_notice.py", no_agent=True, failure_deliver="local", wrap_response=False)
        st = status()
        w = world()
        out({{"st": st, "route": nj().route(DATA) is None, "dup": fire(dup["id"], w),
             "own": fire(next(j["id"] for j in notice_jobs() if j["id"] != dup["id"]), w),
             "sel": select("discord")}})
    """)
    assert out["st"]["state"] == "invalid" and out["route"] is True
    assert out["dup"]["sent"] == [] and out["own"]["sent"] == []
    assert out["sel"] == {"error": "duplicate_job"}


@pytest.mark.parametrize("damage", [
    pytest.param("mode", marks=pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")), "link", "garbage"])
def test_unsafe_or_damaged_state_is_invalid_and_never_routes(tmp_path, damage):
    profile = _world(tmp_path)
    _py(tmp_path, profile, """
        select("telegram")
        out({})
    """)
    f = profile / "workspace" / "native-notices.json"
    if damage == "mode":
        f.chmod(0o644)
    elif damage == "link":
        real = f.with_name("elsewhere.json")
        f.rename(real)
        f.symlink_to(real)
    else:
        f.chmod(0o600)
        f.write_text('{"schema": "ruby-native-notices/v1", "schema": "x"}')
    out = _py(tmp_path, profile, """
        st = status()
        out({"st": st, "route": nj().route(DATA) is None, "sel": call(nj().select, DATA, "discord", "0" * 64)})
    """)
    assert out["st"]["state"] == "invalid" and out["st"]["options"] == [] and out["route"] is True
    assert out["sel"] == {"error": "state_invalid"}


# ---------------------------------------------------------------- disconnect / uninstall

def test_disconnect_reports_orphan_after_damage(tmp_path):
    profile = _world(tmp_path)
    _py(tmp_path, profile, 'select("telegram"); out({})')
    (profile / "workspace" / "native-notices.json").write_text("{")
    result = _py(tmp_path, profile, """
        answer = call(nj().disconnect, DATA, status()["revision"])
        out({"answer": answer, "held": nj().route(DATA) is None})
    """)
    assert result == {"answer": {"error": "duplicate_job"}, "held": True}


def test_disconnect_needs_the_current_revision_then_holds(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        pilot()
        select("telegram")
        handoff("Book the car service.")
        st = status()
        stale = call(nj().disconnect, DATA, "0" * 64)
        bad = call(nj().disconnect, DATA, "nope")
        kept = len(notice_jobs())
        res = call(nj().disconnect, DATA, st["revision"])
        held = status()
        again = call(nj().disconnect, DATA, st["revision"])
        out({"stale": stale, "bad": bad, "kept": kept, "res": res, "held": held, "jobs": notice_jobs(),
             "route": nj().route(DATA) is None, "again": again, "tree": tree(), "review": review()})
    """)
    assert out["stale"] == {"error": "stale_revision"} and out["bad"] == {"error": "invalid_request"}
    assert out["kept"] == 1 and out["res"] == {"ok": None} and out["again"] == {"error": "stale_revision"}
    held = out["held"]
    assert held["state"] == "held" and held["selected"] == "" and out["jobs"] == [] and out["route"] is True
    assert [o["platform"] for o in held["options"]] == ["discord", "telegram"]     # re-selecting stays explicit
    assert "messages-disconnected" in out["tree"] and "native-notices.json" in out["tree"]
    state = _state(profile)
    assert state["selection"] is None and state["generation"] == 2
    out = _py(tmp_path, profile, """
        res = select("discord")
        out({"res": res, "st": status()["state"], "jobs": [j["deliver"] for j in notice_jobs()]})
    """)
    assert out == {"res": {"ok": None}, "st": "active", "jobs": [f"discord:{DC}"]}


def test_uninstall_removes_only_its_own_job_and_holds(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        from cron import jobs as cj
        with cj.use_cron_store(HOME):
            foreign = cj.create_job(prompt="say hi", schedule="0 9 * * *", name="someone else's job",
                                    deliver="local")
        before = tree()
        none = call(nj().uninstall, DATA)                             # nothing selected: nothing written
        unchanged = tree() == before
        select("telegram")
        res = call(nj().uninstall, DATA)
        out({"none": none, "unchanged": unchanged, "res": res, "st": status()["state"], "mine": notice_jobs(),
             "foreign": foreign["id"] in jobs(), "route": nj().route(DATA) is None,
             "twice": call(nj().uninstall, DATA)})
    """)
    assert out["none"] == {"ok": None} and out["unchanged"] is True
    assert out["res"] == {"ok": None} and out["mine"] == [] and out["foreign"] is True
    assert out["st"] == "held" and out["route"] is True and out["twice"] == {"ok": None}


# ---------------------------------------------------------------- resume: the owner's way back to normal messages

USUAL = """
        def usual(text):
            # The ordinary path (no notice route) through every real sender gate, into a recording transport.
            from datetime import datetime, timedelta
            from ruby import sender, store
            from ruby.validate import Verdict
            now = datetime.fromisoformat(os.environ["RUBY_NOW"])
            sent = []

            def transport(*a, **k):
                sent.append(1)
                return 200, {"ok": True, "result": {"message_id": 7}}
            conn = store.open_store(DATA)
            try:
                oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:1",
                                         text=text, now=now, band="weekday", kind="offer", shadow=False,
                                         expires_at=now + timedelta(hours=3))
                res = sender.deliver_offer(conn, oid, data=DATA, now=now, transport=transport,
                                           revalidate=lambda t: Verdict(True), work_taint=False,
                                           creds=sender.Credentials("123456:synthetic-not-a-key", "42"))
            finally:
                conn.close()
            return {"res": res, "calls": len(sent)}
"""


def test_turning_notices_off_holds_until_resume_then_usual_messages_go_out(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, USUAL + """
        from ruby import provider_runtime as pr
        pilot()
        select("telegram")
        on = usual("Return the library book.")
        call(nj().disconnect, DATA, status()["revision"])
        held = status()
        off = usual("Water the plants.")
        fenced = pr.messages_fenced(DATA)
        res = call(nj().resume, DATA, held["revision"])
        out({"on": on, "off": off, "fenced": fenced, "res": res, "after": pr.messages_fenced(DATA),
             "st": status(), "sent": usual("Call the dentist."), "tree": tree(), "jobs": notice_jobs(),
             "again": call(nj().resume, DATA, held["revision"]),
             "off_again": call(nj().resume, DATA, status()["revision"])})
    """)
    assert out["on"] == {"res": "refused:channel:binding_required", "calls": 0} == out["off"] and out["fenced"] is True
    assert out["res"] == {"ok": None} and out["after"] is False
    assert out["st"]["state"] == "off" and out["st"]["selected"] == "" and out["jobs"] == []
    assert out["sent"]["calls"] == 1
    assert "messages-disconnected" not in out["tree"] and "native-notices.json" not in out["tree"]
    assert out["again"] == {"error": "stale_revision"} and out["off_again"] == {"error": "nothing_to_change"}


def test_resume_refuses_anything_but_the_reviewed_hold_and_writes_nothing(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        def refused(rev):
            before = {p: (DATA / p).read_bytes() for p in tree() if (DATA / p).is_file()}
            got = call(nj().resume, DATA, rev)
            return got, before == {p: (DATA / p).read_bytes() for p in tree() if (DATA / p).is_file()}
        never = refused(status()["revision"])
        select("telegram")
        active = refused(status()["revision"])
        first = status()["revision"]
        call(nj().disconnect, DATA, first)
        held = status()["revision"]
        out({"never": never, "active": active, "stale": refused(first), "bad": refused("nope"),
             "zero": refused("0" * 64), "held": status()["state"]})
    """)
    assert out["never"] == out["active"] == [{"error": "nothing_to_change"}, True]
    assert out["stale"] == out["zero"] == [{"error": "stale_revision"}, True]
    assert out["bad"] == [{"error": "invalid_request"}, True] and out["held"] == "held"


def test_a_revision_reviewed_for_one_hold_never_fits_the_next(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        def hold():
            select("telegram")
            call(nj().disconnect, DATA, status()["revision"])
            return status()
        first = hold()
        call(nj().resume, DATA, first["revision"])
        second = hold()
        out({"first": first, "second": second, "old": call(nj().resume, DATA, first["revision"]),
             "code": call(nj().select, DATA, "telegram", code_of(first, "telegram")), "st": status()})
    """)
    assert out["first"]["state"] == out["second"]["state"] == "held"
    assert out["old"] == {"error": "stale_revision"} and out["code"] == {"error": "code_mismatch"}
    assert out["st"] == out["second"]


PRIVATE = """
        from ruby import provider_runtime as pr, provider_setup as ps

        def private_then_disconnected():
            fd = os.open(DATA / "providers.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.write(fd, json.dumps({"schema": "ruby-providers/v1", "choices": {"messages": {
                "key": "telegram", "binding_sha256": "a" * 64, "location": "", "features": ["notify"],
                "selected_at": "2026-12-01T10:00:00-05:00"}}}).encode())
            os.close(fd)
            ps.disconnect(DATA, "messages")
"""


def test_nothing_confirmed_before_a_hold_or_a_resume_works_after_it(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, PRIVATE + """
        off = status()
        private_then_disconnected()
        first = status()
        early = call(nj().resume, DATA, off["revision"])                     # seen before there was a hold
        ok = call(nj().resume, DATA, first["revision"])
        off_code = call(nj().select, DATA, "telegram", code_of(off, "telegram"))   # offered before the resume
        private_then_disconnected()
        old = call(nj().resume, DATA, first["revision"])
        out({"states": [off["state"], first["state"], status()["state"]], "early": early, "ok": ok,
             "off_code": off_code, "old": old, "fenced": pr.messages_fenced(DATA),
             "now": call(nj().resume, DATA, status()["revision"])})
    """)
    assert out["states"] == ["off", "held", "held"] and out["ok"] == out["now"] == {"ok": None}
    assert out["early"] == out["old"] == {"error": "stale_revision"} and out["fenced"] is True
    assert out["off_code"] == {"error": "code_mismatch"}


def test_a_used_select_code_stays_dead_after_a_resume(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        code = code_of(status(), "telegram")
        first = call(nj().select, DATA, "telegram", code)
        call(nj().disconnect, DATA, status()["revision"])
        call(nj().resume, DATA, status()["revision"])
        out({"first": first, "again": call(nj().select, DATA, "telegram", code), "st": status()["state"],
             "fresh": select("telegram")})
    """)
    assert out == {"first": {"ok": None}, "again": {"error": "code_mismatch"}, "st": "off", "fresh": {"ok": None}}


def test_resume_leaves_a_host_relay_and_a_foreign_notice_job_alone(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        from cron import jobs as cj
        select("telegram")
        call(nj().disconnect, DATA, status()["revision"])
        (DATA / "host-relay.json").write_text("{}")
        relay = call(nj().resume, DATA, status()["revision"])
        (DATA / "host-relay.json").unlink()
        with cj.use_cron_store(HOME):
            copy = cj.create_job(prompt="", schedule="0 9 * * *", name="copy", deliver="local", script="ruby_notice.py",
                                 no_agent=True, enabled_toolsets=[])
        dup = call(nj().resume, DATA, status()["revision"])
        out({"relay": relay, "dup": dup, "kept": copy["id"] in jobs(), "st": status()["state"], "tree": tree()})
    """)
    assert out["relay"] == {"error": "host_relay_present"} and out["dup"] == {"error": "duplicate_job"}
    assert out["kept"] is True and out["st"] == "held" and "messages-disconnected" in out["tree"]


def test_an_interrupted_resume_stays_held_and_can_be_finished(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        from unittest import mock
        from ruby import provider_runtime as pr
        select("telegram")
        call(nj().disconnect, DATA, status()["revision"])
        real = os.unlink

        def crash(path, *a, **k):
            if str(path).endswith("messages-disconnected"):
                raise OSError("disk")
            return real(path, *a, **k)
        with mock.patch.object(nj().os, "unlink", crash):
            first = call(nj().resume, DATA, status()["revision"])
        mid = {"st": status()["state"], "fenced": pr.messages_fenced(DATA)}
        res = call(nj().resume, DATA, status()["revision"])
        out({"first": first, "mid": mid, "res": res, "fenced": pr.messages_fenced(DATA), "st": status()["state"]})
    """)
    assert out["first"] == {"error": "unsafe_storage"} and out["mid"] == {"st": "held", "fenced": True}
    assert out["res"] == {"ok": None} and out["fenced"] is False and out["st"] == "off"


def test_a_hold_left_by_a_disconnected_private_channel_is_shown_and_can_be_resumed(tmp_path):
    profile = _world(tmp_path)
    fd = os.open(profile / "workspace" / "providers.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, json.dumps({"schema": "ruby-providers/v1", "choices": {"messages": {
        "key": "telegram", "binding_sha256": "a" * 64, "location": "", "features": ["notify"],
        "selected_at": "2026-12-01T10:00:00-05:00"}}}).encode())
    os.close(fd)
    out = _py(tmp_path, profile, """
        from ruby import provider_runtime as pr, provider_setup as ps
        chosen = status()["state"]
        ps.disconnect(DATA, "messages")
        held, fenced = status(), pr.messages_fenced(DATA)
        picked = select("telegram")                     # a held row can still choose the alert instead
        call(nj().disconnect, DATA, status()["revision"])
        res = call(nj().resume, DATA, status()["revision"])
        out({"chosen": chosen, "held": held["state"], "fenced": fenced, "picked": picked, "res": res,
             "after": pr.messages_fenced(DATA)})
    """)
    assert out == {"chosen": "off", "held": "held", "fenced": True, "picked": {"ok": None}, "res": {"ok": None},
                   "after": False}


def test_rubyctl_notices_resume(tmp_path):
    profile = _world(tmp_path)
    _py(tmp_path, profile, """
        select("telegram")
        call(nj().disconnect, DATA, status()["revision"])
        out({})
    """)
    home = profile.parent.parent

    def ctl(*args, stdin=None):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent), "TMPDIR": str(tmp_path), "RUBY_NOW": NOW,
               "HERMES_AGENT_DIR": str(AGENT), "PYTHONDONTWRITEBYTECODE": "1", "HERMES_DISABLE_LAZY_INSTALLS": "1"}
        r = subprocess.run([sys.executable, str(REPO / "rubyctl.py"), "notices", *args, "--hermes-home", str(home)],
                           input=stdin, capture_output=True, text=True, timeout=120, cwd=str(tmp_path), env=child_env(env))
        return r.returncode, r.stdout, r.stderr
    rc, text, err = ctl("status")
    line = next((ln for ln in text.splitlines() if ln.startswith("resume: ")), "")
    assert rc == 0 and line.startswith("resume: rubyctl notices resume --revision "), text + err
    rev = line.split()[-1]
    assert ctl("resume")[0] == 2                                   # the revision is required
    rc, text, _ = ctl("api", stdin=json.dumps({"op": "resume", "revision": "0" * 64}))
    assert rc == 1 and json.loads(text) == {"error": "stale_revision"}
    rc, text, _ = ctl("resume", "--revision", rev)
    assert rc == 0 and text.startswith("native notices: off (") and "resume:" not in text
    assert not os.path.lexists(profile / "workspace" / "messages-disconnected")


# ---------------------------------------------------------------- failures: rollback and crash recovery

def test_failed_activation_rolls_back_to_hold(tmp_path):
    profile = _world(tmp_path)
    out = _py(tmp_path, profile, """
        from cron import jobs as cj
        real = cj.update_job
        def refuse(job_id, updates):
            if updates.get("enabled") is True:
                raise RuntimeError("synthetic scheduler failure")
            return real(job_id, updates)
        cj.update_job = refuse
        res = select("telegram")
        cj.update_job = real
        out({"res": res, "st": status(), "jobs": notice_jobs(), "route": nj().route(DATA) is None, "tree": tree()})
    """)
    assert out["res"] == {"error": "scheduler_error"}
    assert out["jobs"] == [] and out["route"] is True and out["st"]["state"] == "held"
    assert "messages-disconnected" in out["tree"]
    assert _state(profile)["pending"] is None


def test_crash_after_create_is_invalid_then_disconnect_recovers_own_job(tmp_path):
    profile = _world(tmp_path)
    r = subprocess.run([sys.executable, "-c", "pass"])            # interpreter sanity only
    assert r.returncode == 0
    src = HARNESS + textwrap.dedent("""
        from cron import jobs as cj
        real = cj.create_job
        def crash(*a, **k):
            real(*a, **k)
            os._exit(9)
        cj.create_job = crash
        select("telegram")
    """)
    argv = [sys.executable, "-c", "import sys\nsys.path[0:0] = " + repr([str(profile / "scripts"), str(AGENT)])
            + "\n" + src]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path(os.path.realpath(tmp_path)) / "h"), "TMPDIR": str(tmp_path),
           "HERMES_HOME": str(profile), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_NOW": NOW}
    if SANDBOX.exists():
        argv = [str(SANDBOX), "-p", NO_REMOTE] + argv
    crashed = subprocess.run(argv, capture_output=True, text=True, timeout=300, cwd=str(tmp_path), env=child_env(env))
    assert crashed.returncode == 9, crashed.stderr[-3000:]
    out = _py(tmp_path, profile, """
        st = status()
        (job,) = notice_jobs()
        fired = fire(job["id"], world())
        res = call(nj().disconnect, DATA, st["revision"])
        out({"st": st, "route": nj().route(DATA) is None, "fired": fired, "res": res, "after": status()["state"],
             "jobs": notice_jobs()})
    """)
    assert out["st"]["state"] == "invalid" and out["route"] is True and out["fired"]["sent"] == []
    assert out["res"] == {"ok": None} and out["after"] == "held" and out["jobs"] == []


# ---------------------------------------------------------------- the packaged script

def test_notice_script_is_pinned_and_refuses_foreign_launches(tmp_path):
    from ruby import native_jobs
    assert hashlib.sha256((REPO / "ruby_notice.py").read_bytes()).hexdigest() == native_jobs.SCRIPT_SHA256
    profile = _world(tmp_path, tick=None)
    script = profile / "scripts" / "ruby_notice.py"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path(os.path.realpath(tmp_path)) / "h"), "HERMES_HOME": str(profile),
           "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NOW": NOW}
    for argv, extra in (([str(script)], {}), ([str(script), "x"], {}),
                        ([str(script)], {"HERMES_HOME": str(profile.parent)})):
        r = subprocess.run([sys.executable, *argv], capture_output=True, text=True, timeout=120,
                           env=child_env({**env, **extra}), cwd=str(tmp_path))
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not (profile / "workspace" / "ruby.db").exists()            # never creates the store
    if os.name == "nt":
        assert privacy_gaps(script, 0o600) == []
    else:
        assert stat.S_IMODE(script.stat().st_mode) & 0o022 == 0
