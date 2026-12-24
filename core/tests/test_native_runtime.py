"""Native notifications, runtime lane.

``native-notices.json`` (any form, even unsafe) fences every other message path; the tick's native route comes only
from ``ruby.native_jobs.route(data)`` (else the messages role holds); a private channel choice never coexists with
it; ``rubyctl notices`` drives the shared status / select / disconnect API (``api``: one bounded JSON request on stdin,
one status dict or ``{"error": code}`` on stdout); packaging, verify and uninstall carry the notice entry and job.

Synthetic and offline. ``ruby.native_jobs`` and ``ruby_notice.py`` belong to the lifecycle lane: a fixture honouring
the W2 contract stands in, in memory or written into a throwaway copy of this tree (driven as a subprocess against a
real throwaway Hermes cron store). No live profile, Telegram, gateway, credential or socket is used.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest

from child_env import child_env, privacy_gaps
from conftest import REPO, et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import Boom
from ruby import native_offers as no, paths, provider_runtime as pr, provider_setup, rollup, sender, store, tick
from ruby.validate import Verdict

T0 = et(2026, 12, 15, 10, 0)              # Tuesday 10:00 local, inside the legacy hours
FP = "sha256-0123456789abcdef0123"
TEXT = "Your library card renewal is due today."
TOKEN = "telegram:-1001234567890"         # a synthetic deliver token: server-side only, never printed
AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))
PY = AGENT / "venv" / "bin" / "python"
HAS_CRON = (AGENT / "cron" / "jobs.py").exists()
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class Native:
    """In-memory ``ruby.native_jobs``: ``route(data)`` answers ``answer`` (a NativeRoute, None, anything, or raises)."""

    def __init__(self):
        self.answer, self.calls = None, []

    def route(self, data):
        self.calls.append(Path(data))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def native(monkeypatch):
    import ruby
    n = Native()
    mod = types.ModuleType("ruby.native_jobs")
    mod.route = n.route
    monkeypatch.setitem(sys.modules, "ruby.native_jobs", mod)
    monkeypatch.setattr(ruby, "native_jobs", mod, raising=False)
    return n


def mark(data: Path, kind: str = "file", tmp: Path | None = None) -> Path:
    p = data / "native-notices.json"
    if kind == "file":
        p.write_text("{}")
        p.chmod(0o600)
    elif kind == "world_readable":
        p.write_text("{}")
        p.chmod(0o644)
    elif kind == "empty":
        p.write_bytes(b"")
    elif kind == "symlink":
        (tmp / "elsewhere.json").write_text("{}")
        p.symlink_to(tmp / "elsewhere.json")
    elif kind == "dangling_symlink":
        p.symlink_to(tmp / "missing.json")
    elif kind == "directory":
        p.mkdir()
    return p


def route(platform="telegram", current=lambda: True):
    return no.NativeRoute(platform=platform, fingerprint=FP, current=current)


# ---------- presence fences ----------

def test_without_native_state_nothing_changes(data_dir, native):
    assert pr.saved_roles(data_dir) == frozenset() and pr.messages_fenced(data_dir) is False
    rt = pr.resolve(data_dir, None)
    assert rt.legacy and rt.summary() == {"tasks": "legacy", "model": "legacy", "messages": "legacy"}
    assert rt.channel_route is None and native.calls == []


@pytest.mark.parametrize("kind", ["file", "world_readable", "empty", "symlink", "dangling_symlink", "directory"])
def test_native_file_presence_fences_every_other_message_path(data_dir, tmp_path, native, kind):
    mark(data_dir, kind, tmp_path)
    assert "messages" in pr.saved_roles(data_dir) and pr.messages_fenced(data_dir) is True
    t = Boom()
    res = sender.send_text(sender.Credentials(token="T", chat_id="1"), "hello", t, data=data_dir, now=T0)
    assert (res.confirmed, res.state, res.reason) == (False, "held", "channel:binding_required") and t.calls == []
    assert native.calls == []                                   # presence alone fences; nothing is read for it


def test_unreadable_native_state_location_fails_closed(data_dir, native, monkeypatch):
    real = Path.lstat

    def lstat(self, *a, **k):
        if self.name == "native-notices.json":
            raise PermissionError("denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "lstat", lstat)
    assert pr.messages_fenced(data_dir) is True
    with pytest.raises(provider_setup.SetupError) as exc:
        pr.resolve(data_dir, None)
    assert exc.value.code == "unsafe_storage" and native.calls == []


# ---------- the route comes only from native_jobs.route ----------

def test_native_route_is_resolved_only_through_native_jobs(data_dir, native):
    mark(data_dir)
    native.answer = r = route()
    rt = pr.resolve(data_dir, None)                             # no host needed: tasks and model stay legacy
    assert rt.channel_route is r and native.calls == [data_dir]
    assert rt.summary() == {"tasks": "legacy", "model": "legacy", "messages": "selected"}
    assert rt.messages_fenced and rt.secondary_fenced and rt.judgment_refusal("pilot") is None


@pytest.mark.parametrize("answer, want", [
    (None, "native_held"),
    (ValueError("stale_selection"), "native_stale_selection"),
    (ValueError(f"no route for {TOKEN}"), "native_error"),
    (RuntimeError(f"boom {TOKEN}"), "native_error"),
    (TOKEN, "native_route_invalid"),
    (types.SimpleNamespace(platform="telegram", fingerprint=FP, current=lambda: True), "native_route_invalid"),
])
def test_no_native_route_holds_the_messages_role(data_dir, native, answer, want):
    mark(data_dir)
    native.answer = answer
    rt = pr.resolve(data_dir, None)
    assert rt.channel_route is None and rt.refused == {"messages": want} and TOKEN not in want
    assert rt.judgment_refusal("pilot") == f"provider:messages:{want}" and rt.judgment_refusal("shadow") is None


def test_missing_native_module_holds(data_dir, monkeypatch):
    import ruby
    mark(data_dir)
    monkeypatch.setitem(sys.modules, "ruby.native_jobs", None)
    monkeypatch.delattr(ruby, "native_jobs", raising=False)
    assert pr.resolve(data_dir, None).refused == {"messages": "native_unavailable"}


def test_native_and_a_private_channel_choice_never_coexist(data_dir, tmp_path, native):
    w = _world(data_dir, tmp_path)
    w.choose(tasks=None, model=None)                           # a private channel saved before native appeared
    mark(data_dir)
    native.answer = route()
    rt = pr.resolve(data_dir, w.host())
    assert rt.refused == {"messages": "native_conflict"} and rt.channel_route is None and native.calls == []


def test_private_channel_select_is_refused_while_native_state_exists(data_dir, tmp_path, native):
    w = _world(data_dir, tmp_path)
    mark(data_dir)
    inv = w.inventory()
    with pytest.raises(provider_setup.SetupError) as exc:
        provider_setup.select(data_dir, inv, "messages", "private-discord", now=T0)
    assert exc.value.code == "native_notices_present"
    assert not (data_dir / provider_setup.FILE_NAME).exists()
    provider_setup.select(data_dir, inv, "tasks", "boardly", now=T0)    # other roles stay selectable
    assert set(provider_setup.load(data_dir)) == {"tasks"}


# ---------- real ticks ----------

def _pilot(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(CCFG))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=3))


def _tick(data_dir, monkeypatch, mode="pilot"):
    _pilot(data_dir)
    if mode == "shadow":
        paths.set_mode(data_dir, "shadow", by="t", now=T0 - timedelta(days=2))
    monkeypatch.setattr(sender, "load_credentials", lambda *a, **k: pytest.fail("credentials read"))
    r, rt, c = make_router(ready_script(decision("offer", "todoist:1", TEXT)))
    calls, t = [], Boom()
    rec = tick.run(now=T0, collectors=collectors({"todoist": [task(1, "2026-12-15")]}, calls),
                   judge_router=r, clock=c.monotonic, transport=t)
    return rec, rt, calls, t


def test_real_tick_hands_off_on_the_native_route_with_legacy_tasks_and_model(data_dir, native, monkeypatch):
    mark(data_dir)
    native.answer = r = route()
    rec, model, reads, t = _tick(data_dir, monkeypatch)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "unconfirmed", "unconfirmed")
    assert rec["providers"] == {"tasks": "legacy", "model": "legacy", "messages": "selected"}
    assert model.calls and ("todoist", T0) in reads and t.calls == []       # tasks and model stay usable
    conn = store.open_store(data_dir)
    try:
        d = dict(conn.execute("SELECT transport, chat_id, status, error FROM deliveries").fetchone())
        assert d == {"transport": "native:telegram", "chat_id": "native:" + FP, "status": "unconfirmed",
                     "error": no.PENDING}
        assert no.take_notice(conn, data=data_dir, now=T0 + timedelta(minutes=2), route=r) == no.NOTICE
    finally:
        conn.close()


def test_real_tick_without_a_native_route_holds_in_pilot_and_judges_in_shadow(data_dir, native, monkeypatch):
    mark(data_dir)
    rec, model, _, t = _tick(data_dir, monkeypatch)
    assert (rec["decision"], rec["reason"]) == ("held", "provider:messages:native_held")
    assert model.calls == [] and t.calls == []
    paths.set_mode(data_dir, "shadow", by="t", now=T0 - timedelta(minutes=1))
    r, model, c = make_router(ready_script(decision("offer", "todoist:1", TEXT)))
    rec = tick.run(now=T0 + timedelta(hours=1), collectors=collectors({"todoist": [task(1, "2026-12-15")]}),
                   judge_router=r, clock=c.monotonic, transport=t)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared") and model.calls and t.calls == []


def test_native_choice_beside_saved_tasks_and_model_uses_their_host(data_dir, tmp_path, native, monkeypatch):
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)   # the Hermes route refuses it; sockets stay patched
    w = _world(data_dir, tmp_path)
    w.choose(messages=None)
    mark(data_dir)
    native.answer = route()
    rec = w.run(host=w.host())
    assert rec["providers"] == {"tasks": "selected", "model": "selected", "messages": "selected"}
    assert (rec["decision"], rec["reason"]) == ("offer", "unconfirmed")
    assert w.gw.calls == [] and w.tg == [] and w.legacy_task_reads() == []
    assert [d["transport"] for d in w.rows("SELECT transport FROM deliveries")] == ["native:telegram"]


def test_native_state_fences_secondary_surfaces(data_dir, native, monkeypatch):
    from ruby import acting, mission_bridge, mission_issuer, outage
    seen = {}
    monkeypatch.setattr(tick, "_support_step", lambda *a, **k: seen.update(support=True))
    monkeypatch.setattr(acting, "collect", lambda conn, data, cfg, now, transport=None: seen.update(acting=cfg["mode"]))
    monkeypatch.setattr(outage, "step", lambda *a, **k: seen.update(outage=k["open_slot"]))
    mark(data_dir)
    native.answer = route()
    _tick(data_dir, monkeypatch)
    assert seen == {"acting": "shadow", "outage": False}       # Max support never runs; reports recorded shadow
    synced = []
    monkeypatch.setattr(mission_issuer, "ledger_exists", lambda state: True)
    monkeypatch.setattr(mission_bridge, "sync", lambda *a, **k: synced.append(1) or {})
    monkeypatch.setattr(mission_issuer, "open_ledger", lambda state, create=False: types.SimpleNamespace(
        close=lambda: None))
    monkeypatch.setattr(mission_issuer, "flush_revocations", lambda conn, root: True)
    monkeypatch.setattr(mission_issuer, "pending_revocations", lambda conn: 0)
    out = tick.mission_sync(data_dir, T0)
    assert (out["state"], out["reason"], synced) == ("deny_only", "provider_messages", [])


def _world(data_dir, tmp_path):
    test_runtime6 = pytest.importorskip("test_runtime6")
    if test_runtime6.H is None:
        pytest.skip("HERMES_AGENT_DIR gateway source not importable")
    return test_runtime6.World(data_dir, tmp_path)


# ---------- rollup, state names ----------

def test_rollup_counts_native_handoffs_apart_from_send_failures(data_dir):
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=3))
    conn = store.open_store(data_dir)
    try:
        rows = []
        for i, (status, error) in enumerate([("unconfirmed", no.PENDING), ("unconfirmed", no.TAKEN),
                                             ("not_sent", "native:lapsed"), ("unconfirmed", None)]):
            oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=f"t:{i}",
                                     text=f"{TEXT} {i}", now=T0, band="weekday", kind="offer", shadow=False,
                                     expires_at=T0 + timedelta(hours=3))
            conn.execute("UPDATE offers SET state = ?, updated_at = ? WHERE id = ?",
                         ("unconfirmed" if status == "unconfirmed" else "expired", store.iso(T0), oid))
            transport = "telegram" if error is None else "native:telegram"
            conn.execute("INSERT INTO deliveries (offer_id, transport, status, error, attempted_at) VALUES "
                         "(?, ?, ?, ?, ?)", (oid, transport, status, error, store.iso(T0)))
            rows.append(oid)
        conn.commit()
        doc = rollup.build(conn, T0 + timedelta(minutes=5), paths.load_config(data_dir), hold=False)
    finally:
        conn.close()
    assert doc["errors"]["send_failures"] == 1                  # only the Telegram claim with no receipt
    assert doc["productivity"]["native_notices"] == {"pending": 1, "taken": 1, "lapsed": 1}
    assert TEXT not in json.dumps(doc)


def test_state_names_cover_the_native_files_and_keep_the_workspace_private(data_dir):
    import rubyctl
    for name in ("native-notices.json", "native-notices.lock"):
        assert name in paths.STATE_NAMES and name in rubyctl.state_names()
        (data_dir / name).write_text("{}")
    data_dir.chmod(0o755)
    store.open_store(data_dir).close()
    assert privacy_gaps(data_dir, 0o700) == []


def test_the_notice_entry_ships_with_the_package():
    import rubyctl
    src = rubyctl.sources()
    assert src["ruby_notice.py"] == REPO / "ruby_notice.py" and rubyctl.NOTICE_ENTRY == "ruby_notice.py"


# ---------- rubyctl notices / verify / uninstall in a throwaway copy ----------

FIXTURE_NATIVE_JOBS = r'''"""TEST FIXTURE ONLY (test_native_runtime): stands in for the lifecycle lane's ruby.native_jobs (W2 contract)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

from . import native_offers, provider_setup

FILE, SCRIPT = "native-notices.json", "ruby_notice.py"
LEAK = "telegram:-1001234567890"


def _mode():
    return os.environ.get("FIXTURE_NATIVE_MODE", "")


def _home():
    import hermes_constants
    return Path(hermes_constants.get_hermes_home()).resolve()


def _own(data):
    data = Path(data)
    if data.resolve() != _home() / "workspace":
        raise ValueError("data_mismatch")
    return data


def _eligible():
    return json.loads(os.environ.get("FIXTURE_ELIGIBLE", "{}"))


def _state(data):
    p = data / FILE
    if not os.path.lexists(p):
        return {"selected": "", "token_sha": "", "generation": 0, "held": False, "job_id": None}
    return json.loads(p.read_text())


def _rev(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _code(platform, token, rev):
    return hashlib.sha256(f"{_home().name}\0{platform}\0{token}\0{rev}".encode()).hexdigest()


def _write(data, state):
    (data / FILE).write_text(json.dumps(state))
    os.chmod(data / FILE, 0o600)


def status(data):
    mode = _mode()
    if mode == "noisy":
        print(LEAK)
        print(LEAK, file=sys.stderr)
    if mode == "crash":
        raise RuntimeError("boom " + LEAK)
    if mode == "unsafe_error":
        raise ValueError("token " + LEAK)
    data = _own(data)
    s, el = _state(data), _eligible()
    rev = _rev(s)
    if s["held"]:
        state = "held"
    elif not s["selected"]:
        state = "off"
    elif s["selected"] not in el:
        state = "unavailable"
    elif _sha(el[s["selected"]]) != s["token_sha"]:
        state = "changed"
    else:
        state = "active"
    out = {"state": state, "selected": s["selected"], "revision": rev,
           "options": [{"platform": p, "code": _code(p, t, rev)} for p, t in sorted(el.items())]}
    if mode == "leak":
        out["token"] = LEAK
    if mode == "leak_option":
        out["options"] = [{"platform": LEAK, "code": "0" * 64}]
    return out


def select(data, platform, code):
    data = _own(data)
    if "messages" in provider_setup.load(data):
        raise ValueError("private_channel_selected")
    s, el = _state(data), _eligible()
    if platform not in el or code != _code(platform, el[platform], _rev(s)):
        raise ValueError("stale_code")
    provider_setup._write_bytes(data, "messages-disconnected", b"held\n")
    from cron import jobs as cj
    if s["job_id"]:
        cj.remove_job(s["job_id"])
    job = cj.create_job(prompt="", schedule="*/30 * * * *", name="[ruby] Notify", deliver=el[platform], script=SCRIPT,
                        no_agent=True, enabled_toolsets=[], failure_deliver="local", catch_up=False,
                        wrap_response=False, attach_to_session=False, paused=True)
    _write(data, {"selected": platform, "token_sha": _sha(el[platform]), "generation": s["generation"] + 1,
                  "held": False, "job_id": job["id"]})


def disconnect(data, revision):
    data = _own(data)
    s = _state(data)
    if revision != _rev(s):
        raise ValueError("stale_revision")
    if s["job_id"]:
        from cron import jobs as cj
        cj.remove_job(s["job_id"])
    _write(data, {**s, "selected": "", "token_sha": "", "held": True, "job_id": None,
                  "generation": s["generation"] + 1})


def uninstall(data):
    if _mode() == "uninstall_fail":
        raise ValueError("job_drift")
    data = _own(data)
    s = _state(data)
    if s["job_id"]:
        from cron import jobs as cj
        cj.remove_job(s["job_id"])
        _write(data, {**s, "selected": "", "token_sha": "", "held": True, "job_id": None})
    with open(data.parent / "fixture-uninstall.log", "a") as fh:
        fh.write("uninstall\n")


def route(data):
    if status(data)["state"] != "active":
        return None
    s = _state(Path(data))
    return native_offers.NativeRoute(platform=s["selected"], fingerprint="sha256-" + s["token_sha"][:40],
                                     current=lambda: route(data) is not None)
'''

FIXTURE_NOTICE = '''#!/usr/bin/env python3
"""TEST FIXTURE ONLY (test_native_runtime): stands in for the lifecycle lane's guarded notice entry; prints nothing."""
'''

needs_cron = pytest.mark.skipif(not HAS_CRON, reason="Hermes agent not present")


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """A throwaway copy of this tree with the lifecycle files stood in by fixtures."""
    root = tmp_path_factory.mktemp("tree") / "core"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache", "docs"))
    (root / "ruby" / "native_jobs.py").write_text(FIXTURE_NATIVE_JOBS)
    (root / "ruby_notice.py").write_text(FIXTURE_NOTICE)
    return root


@pytest.fixture
def home(tmp_path):
    profile = tmp_path / "profiles" / "ruby"
    (profile / "workspace").mkdir(parents=True)
    return tmp_path


def run(tree: Path, home: Path, *args: str, stdin: bytes | None = None, mode: str = "",
        eligible: dict | None = None) -> subprocess.CompletedProcess:
    import test_rubyctl
    exe, log = test_rubyctl.fake_hermes(home)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": os.environ.get("TMPDIR", str(home)),
           "HERMES_AGENT_DIR": str(AGENT), "PYTHONDONTWRITEBYTECODE": "1", "RUBY_NO_NETWORK": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log),
           "FIXTURE_ELIGIBLE": json.dumps({"telegram": TOKEN} if eligible is None else eligible),
           "FIXTURE_NATIVE_MODE": mode}
    python = str(PY) if PY.exists() else sys.executable
    return subprocess.run([python, "-B", str(tree / "rubyctl.py"), *args, "--hermes-home", str(home)],
                          input=stdin, capture_output=True, timeout=120, cwd=str(home), env=child_env(env))


def api(tree, home, req, **kw) -> tuple[int, dict, subprocess.CompletedProcess]:
    raw = req if isinstance(req, bytes) else json.dumps(req).encode()
    p = run(tree, home, "notices", "api", stdin=raw, **kw)
    lines = p.stdout.decode().splitlines()
    assert len(lines) == 1, p.stdout + p.stderr
    return p.returncode, json.loads(lines[0]), p


def files(root: Path) -> dict:
    return {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob("*") if p.is_file()}


def cron_jobs(home: Path) -> list[dict]:
    path = home / "profiles" / "ruby" / "cron" / "jobs.json"
    return json.loads(path.read_text()).get("jobs", []) if path.exists() else []


STATUS_KEYS = {"state", "selected", "options", "revision"}


@needs_cron
def test_api_status_is_the_exact_shape_writes_nothing_and_shows_no_token(tree, home):
    before = files(home / "profiles")
    rc, doc, p = api(tree, home, {"op": "status"})
    assert rc == 0 and set(doc) == STATUS_KEYS and doc["state"] == "off" and doc["selected"] == ""
    assert [set(o) for o in doc["options"]] == [{"platform", "code"}] and doc["options"][0]["platform"] == "telegram"
    assert files(home / "profiles") == before
    assert TOKEN.encode() not in p.stdout + p.stderr and b"-1001234567890" not in p.stdout


@needs_cron
def test_api_select_and_disconnect_follow_the_shown_code_and_revision(tree, home):
    _, st, _ = api(tree, home, {"op": "status"})
    code = st["options"][0]["code"]
    assert api(tree, home, {"op": "select", "platform": "telegram", "code": "0" * 64})[:2] == (1, {"error": "stale_code"})
    rc, st2, p = api(tree, home, {"op": "select", "platform": "telegram", "code": code})
    assert rc == 0 and (st2["state"], st2["selected"]) == ("active", "telegram") and set(st2) == STATUS_KEYS
    assert TOKEN.encode() not in p.stdout
    data = home / "profiles" / "ruby" / "workspace"
    assert (data / "native-notices.json").exists() and (data / "messages-disconnected").exists()
    (job,) = [j for j in cron_jobs(home) if j.get("script") == "ruby_notice.py"]
    assert job["deliver"] == TOKEN                               # the pinned token lives in the cron store only
    human = run(tree, home, "notices", "status")
    assert human.returncode == 0 and b"active" in human.stdout and TOKEN.encode() not in human.stdout
    assert no.NOTICE.encode() in human.stdout and b"notices review" in human.stdout
    assert api(tree, home, {"op": "disconnect", "revision": st["revision"]})[:2] == (1, {"error": "stale_revision"})
    rc, st3, _ = api(tree, home, {"op": "disconnect", "revision": st2["revision"]})
    assert rc == 0 and (st3["state"], st3["selected"]) == ("held", "")
    assert [j for j in cron_jobs(home) if j.get("script") == "ruby_notice.py"] == []
    assert (data / "messages-disconnected").exists()


@needs_cron
@pytest.mark.parametrize("raw", [
    b"", b"not json", b"[1]", b'{"op": "status", "x": 1}', b'{"op": "status", "platform": "telegram"}',
    b'{"op": "disconnect", "revision": "abcdef0123", "code": "abcdef0123"}', b'{"op": "select", "platform": "telegram"}',
    b'{"op": "select", "platform": 1, "code": "x"}', b'{"op": "status"}{"op": "status"}',
    b'{"op": "status", "op": "status"}', b'{"op": "approve"}', b'{"op": "reply", "text": "yes"}',
    b'{"op": "disconnect", "revision": NaN}', b'{"op": "status"}' + b" " * 5000,
    b'{"op": "select", "platform": "telegram", "code": "' + b"a" * 600 + b'"}', b"[" * 2000 + b"]" * 2000,
], ids=lambda raw: f"req{len(raw)}")
def test_api_refuses_anything_but_the_three_requests(tree, home, raw):
    rc, doc, _ = api(tree, home, raw)
    assert (rc, doc) == (2, {"error": "invalid_request"})
    assert not (home / "profiles" / "ruby" / "workspace" / "native-notices.json").exists()


@needs_cron
@pytest.mark.parametrize("mode, want", [("crash", "internal_error"), ("unsafe_error", "refused"),
                                        ("leak", "invalid_status"), ("leak_option", "invalid_status")])
def test_api_never_passes_private_text_through(tree, home, mode, want):
    rc, doc, p = api(tree, home, {"op": "status"}, mode=mode)
    assert (rc, doc) == (1, {"error": want})
    assert b"-1001234567890" not in p.stdout + p.stderr and b"Traceback" not in p.stderr


@needs_cron
def test_api_keeps_stray_module_output_off_stdout(tree, home):
    rc, doc, p = api(tree, home, {"op": "status"}, mode="noisy")
    assert rc == 0 and doc["state"] == "off" and b"-1001234567890" not in p.stdout + p.stderr


@needs_cron
def test_notices_use_the_profile_only(tree, home, tmp_path):
    p = run(tree, home, "notices", "api", "--data-dir", str(tmp_path), stdin=b'{"op": "status"}')
    assert p.returncode == 2 and json.loads(p.stdout) == {"error": "invalid_request"}
    p = run(tree, home, "notices", "status", "--data-dir", str(tmp_path))
    assert p.returncode == 2
    link = tmp_path / "linked-home"
    link.symlink_to(home)
    p = run(tree, link, "notices", "api", stdin=b'{"op": "status"}')
    assert p.returncode == 2 and json.loads(p.stdout) == {"error": "redirected_home"}
    shutil.rmtree(home / "profiles")
    p = run(tree, home, "notices", "api", stdin=b'{"op": "status"}')
    assert p.returncode == 1 and json.loads(p.stdout) == {"error": "no_profile"}


@needs_cron
def test_review_prints_the_private_text_locally_and_api_never_does(tree, home, monkeypatch):
    data = home / "profiles" / "ruby" / "workspace"
    paths.set_mode(data, "pilot", by="t", now=T0 - timedelta(days=3))
    conn = store.open_store(data)
    try:
        oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="tasks:1", text=TEXT,
                                 now=T0, band="weekday", kind="offer", shadow=False,
                                 expires_at=T0 + timedelta(days=3650))
        assert sender.deliver_offer(conn, oid, data=data, now=T0, transport=Boom(), channel_binding=route(),
                                    revalidate=lambda text: Verdict(True),
                                    work_taint=False) == "unconfirmed"
    finally:
        conn.close()
    p = run(tree, home, "notices", "review")
    assert p.returncode == 0 and f"[H{oid}] {TEXT}".encode() in p.stdout
    assert b"approve" not in p.stdout.lower() and b"reply" not in p.stdout.lower()
    rc, doc, p = api(tree, home, {"op": "status"})
    assert rc == 0 and TEXT.encode() not in p.stdout


@needs_cron
def test_install_verify_and_uninstall_carry_the_notice_job(tree, home):
    profile, data = home / "profiles" / "ruby", home / "profiles" / "ruby" / "workspace"
    p = run(tree, home, "install")
    out = p.stdout.decode()
    assert p.returncode == 0 and "VERIFY OK" in out and "native notices: off" in out, out + p.stderr.decode()
    assert (profile / "scripts" / "ruby_notice.py").exists() and (profile / "scripts" / "ruby" / "native_jobs.py").exists()
    _, st, _ = api(tree, home, {"op": "status"})
    assert api(tree, home, {"op": "select", "platform": "telegram", "code": st["options"][0]["code"]})[0] == 0
    p = run(tree, home, "verify")
    out = p.stdout.decode()
    assert p.returncode == 0 and "VERIFY OK" in out and "native notices: active (telegram)" in out, out
    assert TOKEN not in out
    # a second job on the notice entry is never counted as Ruby's
    stray = subprocess.run([str(PY) if PY.exists() else sys.executable, "-B", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); from cron import jobs as cj; "
                            "cj.create_job(prompt='', schedule='*/30 * * * *', name='stray', deliver='local', "
                            "script='ruby_notice.py', no_agent=True, paused=True)", str(AGENT)],
                           env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(home), "HERMES_HOME": str(profile),
                                          "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1"}),
                           capture_output=True, timeout=60)
    assert stray.returncode == 0, stray.stderr
    p = run(tree, home, "verify")
    assert p.returncode == 1 and b"more than one native notice job" in p.stdout
    stray_id = next(j["id"] for j in cron_jobs(home) if j["name"] == "stray")
    doc = json.loads((profile / "cron" / "jobs.json").read_text())
    doc["jobs"] = [j for j in doc["jobs"] if j["id"] != stray_id]
    (profile / "cron" / "jobs.json").write_text(json.dumps(doc))
    p = run(tree, home, "uninstall", "--dry-run")
    assert p.returncode == 0 and b"ruby.native_jobs.uninstall" in p.stdout
    p = run(tree, home, "uninstall", mode="uninstall_fail")
    assert p.returncode == 1 and b"native notice job not removed (job_drift)" in p.stdout
    assert (data / "manifest.json").exists() and (profile / "scripts" / "ruby_notice.py").exists()
    p = run(tree, home, "uninstall")
    out = p.stdout.decode()
    assert p.returncode == 0 and "UNINSTALL OK" in out, out + p.stderr.decode()
    assert (profile / "fixture-uninstall.log").read_text() == "uninstall\n"
    assert [j for j in cron_jobs(home) if j.get("script") == "ruby_notice.py"] == []
    assert not (data / "native-notices.json").exists() and not (profile / "scripts" / "ruby_notice.py").exists()
    (archive,) = (profile / "ruby-archive").iterdir()
    assert (archive / "native-notices.json").exists() and (archive / "messages-disconnected").exists()


@needs_cron
def test_verify_refuses_a_notice_job_without_a_native_choice(tree, home):
    profile = home / "profiles" / "ruby"
    assert run(tree, home, "install").returncode == 0
    subprocess.run([str(PY) if PY.exists() else sys.executable, "-B", "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); from cron import jobs as cj; "
                    "cj.create_job(prompt='', schedule='*/30 * * * *', name='stray', deliver='local', "
                    "script='ruby_notice.py', no_agent=True, paused=True)", str(AGENT)],
                   env=child_env({"PATH": "/usr/bin:/bin", "HOME": str(home), "HERMES_HOME": str(profile),
                                  "HERMES_DISABLE_LAZY_INSTALLS": "1", "PYTHONDONTWRITEBYTECODE": "1"}),
                   capture_output=True, timeout=60, check=True)
    p = run(tree, home, "verify")
    assert p.returncode == 1 and b"without a native notice choice" in p.stdout
