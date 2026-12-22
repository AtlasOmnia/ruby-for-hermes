"""Store isolation through the plugin's REAL authenticated dashboard routes on the real host app: Ruby's v5 bridge
reads Ruby's store only from a private, WAL-inclusive snapshot, never opens ``workspace/ruby.db`` or its sidecars with
SQLite, and a store linked to another profile's store is refused before any reader runs (plugin scope AND the bridge's
own fence). Both bridge interpreters: the host venv and its bare base Python (disposable dependency selection).

Run with ``RC_RUBY_WORKTREE=1 scripts/run_backend_tests.sh <ruby checkout> <new synthetic root>``. Synthetic data only;
stores are written by Ruby's own ``ruby.store`` in a child process; every byte of the store and its sidecars (``-shm``
included) is compared before and after each request."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT, RUBY_HOME, live_wal_readable

BASE = "/api/plugins/ruby-controls"
SCRIPTS = RUBY_HOME / "scripts"
WS = RUBY_HOME / "workspace"
SIBLING = ROOT / "profiles" / "other-synthetic" / "workspace"
CORE = Path((os.environ.get("PYTHONPATH") or "/nonexistent").split(os.pathsep)[0])
HOST_PY = sys.executable
TMP = ROOT / "tmp"
NOW = "2026-12-12T15:00:00+00:00"
PROTECTED = "Synthetic protected subject"
WAL_GOAL = "Only in the WAL"
SIBLING_GOAL = "Only in synthetic sibling"
STORE = ("ruby.db", "ruby.db-wal", "ruby.db-shm", "ruby.db-journal")
CUSTOM = {"action": "create", "recipe": "custom", "title": "Local check-in", "description": "A synthetic note",
          "time": "09:00", "days": "daily"}

pytestmark = pytest.mark.skipif(not (SCRIPTS / "ruby" / "store.py").is_file() or
                                not (SCRIPTS / "ruby_controls_goals.py").is_file(),
                                reason="the synthetic Ruby has no v5 bridge (run with RC_RUBY_WORKTREE=1)")

# Ruby's own store code in a child process: idle | live (writer stays open until stdin closes) | crashed (DB + WAL
# copied without SHM). Committed rows after a TRUNCATE checkpoint live only in the WAL.
WRITER = r"""
import json, shutil, sys
from pathlib import Path
from ruby import goals, store
mode, ws, title, slug = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]
NOW = "2026-12-12T15:00:00+00:00"
d = ws if mode != "crashed" else Path(sys.argv[6])
c = store.open_store(d)
c.executescript(goals.DDL)
c.execute("PRAGMA wal_autocheckpoint = 0")
if mode != "idle":
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
c.execute("INSERT INTO goals (slug, title, category, created_at, updated_at) VALUES (?,?,?,?,?)",
          (slug, title, "other", NOW, NOW))
c.execute("INSERT INTO tick_snapshots (tick_id, captured_at, records) VALUES (?,?,?)",
          ("synthetic", NOW, json.dumps([{"lane": "work", "source": "calendar", "title": sys.argv[5]}])))
if mode == "crashed":
    for n in ("ruby.db", "ruby.db-wal"):
        shutil.copyfile(d / n, ws / n)
if mode == "idle":
    c.close()
    for s in ("-wal", "-shm"):     # Apple SQLite may keep an EMPTY persistent WAL / SHM after the last close
        p = ws / ("ruby.db" + s)
        if p.exists():
            assert s == "-shm" or p.stat().st_size == 0
            p.unlink()
print("ready", flush=True)
sys.stdin.read()
"""


def _plugin():
    for m in list(sys.modules.values()):
        if getattr(m, "PLUGIN", None) == "ruby-controls" and hasattr(m, "_intents"):
            return m
    raise AssertionError("plugin module not loaded by the host")


@pytest.fixture(autouse=True)
def sandbox_children(monkeypatch):
    # As the integration suite: every child uses the disposable home and temp root (the dashboard strips these).
    original = subprocess.Popen

    def launch(*args, **kwargs):
        if kwargs.get("env") is not None:
            kwargs["env"] = {**kwargs["env"], "HOME": str(ROOT / "home"), "TMPDIR": str(TMP),
                             "RUBY_NO_NETWORK": "1", "PYTHONDONTWRITEBYTECODE": "1", "HERMES_DISABLE_LAZY_INSTALLS": "1"}
        return original(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)


@pytest.fixture(params=["host-venv", "bare-store"])
def interp(request, monkeypatch):
    state = None
    if request.param == "bare-store":
        from pm.environments import install_key
        monkeypatch.setattr(sys, "executable", sys._base_executable)
        state = ROOT / "installs" / install_key(CORE)
        selected = state / "environments" / "synthetic"
        selected.mkdir(parents=True)
        for name in ("pyvenv.cfg", "lib", "bin"):
            (selected / name).symlink_to(Path(sys.prefix) / name)
        (state / "facts.json").write_text(json.dumps({"packages": {"venv": {"environment": str(selected)}}}))
    yield request.param
    if state is not None:
        shutil.rmtree(state)


@pytest.fixture
def clean(tmp_path):
    """Ruby's workspace without a store, the Goals switch on; everything restored afterwards."""
    aside = tmp_path / "aside"
    aside.mkdir()
    keep = [n for n in (*STORE, "goals", "PROACTIVE_PREFERENCES.md") if os.path.lexists(WS / n)]
    for n in keep:
        shutil.move(str(WS / n), str(aside / n))
    ctl = WS / "controls"
    had_ctl, switch = ctl.exists(), ctl / "goals.json"
    old_switch = switch.read_bytes() if switch.exists() else None
    ctl.mkdir(exist_ok=True)
    switch.write_text('{"schema": "ruby-goals/v1", "mode": "on"}')
    procs = []
    yield procs
    for p in procs:
        if p.poll() is None:
            p.stdin.close()
            p.wait(timeout=30)
    for n in (*STORE, "goals", "PROACTIVE_PREFERENCES.md"):
        p = WS / n
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        elif os.path.lexists(p):
            p.unlink()
    shutil.rmtree(SIBLING.parent, ignore_errors=True)
    shutil.rmtree(ROOT / "crash-src", ignore_errors=True)
    if old_switch is None:
        switch.unlink()
    else:
        switch.write_bytes(old_switch)
    if not had_ctl:
        ctl.rmdir()
    for n in keep:
        shutil.move(str(aside / n), str(WS / n))


def _writer(procs, mode, ws, title=WAL_GOAL, slug="wal-only"):
    ws.mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(ROOT / "home"), "TMPDIR": str(TMP),
           "PYTHONPATH": str(SCRIPTS), "PYTHONDONTWRITEBYTECODE": "1"}
    crash = ROOT / "crash-src"   # outside every profile; removed as soon as the copy is made
    p = subprocess.Popen([HOST_PY, "-B", "-c", WRITER, mode, str(ws), title, slug, PROTECTED, str(crash)],
                         stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    procs.append(p)
    line = p.stdout.readline()
    assert line.strip() == "ready", p.stderr.read()
    if mode != "live":
        p.stdin.close()
        assert p.wait(timeout=30) == 0
        shutil.rmtree(crash, ignore_errors=True)
    return p


def files(d: Path) -> dict:
    return {p.name: (p.lstat().st_size, p.lstat().st_mtime_ns, p.lstat().st_ino,
                     hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() and not p.is_symlink() else None)
            for p in d.iterdir() if p.name.startswith("ruby.db")}


def _routes(goal="wal-only"):
    """Every authenticated status / preview route that reads Ruby's store: name -> (method, path, body)."""
    t = "ruby"
    return {
        "v5_state": ("GET", "/v5/state", None),
        "goals_show": ("POST", "/goals/show", {"target_profile": t, "goal": goal}),
        "goals_preview_protected": ("POST", "/goals/preview", {"target_profile": t, "base_revision": 0,
                                                               "op": {"op": "create", "title": PROTECTED,
                                                                      "category": "other"}}),
        "goals_preview_ok": ("POST", "/goals/preview", {"target_profile": t, "base_revision": 0,
                                                        "op": {"op": "create", "title": "Walk more",
                                                               "category": "health"}}),
        "steering_preview_protected": ("POST", "/steering/preview", {"target_profile": t,
                                                                     "text": f"Never mention {PROTECTED}."}),
        "steering_preview_ok": ("POST", "/steering/preview", {"target_profile": t, "text": "Keep check-ins short."}),
        "ideas_preview_protected": ("POST", "/ideas/preview", {"target_profile": t, "base_revision": "r0",
                                                               "op": {**CUSTOM, "description": PROTECTED}}),
    }


def _req(client, auth, method, path, body):
    r = client.request(method, BASE + path, json=body, headers=auth)
    return r.status_code, r.json()


def _ideas_rev(client, auth):
    v5 = _req(client, auth, "GET", "/v5/state", None)[1]["v5"]
    assert v5["ok"], v5
    return v5["status"]["ideas"]["revision"]


def _no_private_left():
    left = [p.name for p in TMP.iterdir() if p.name.startswith("ruby-controls-ro-")]
    assert not left, left


@pytest.mark.parametrize("writer", ["live", "crashed"])
def test_committed_wal_read_through_routes_without_touching_store(host, interp, clean, writer):
    client, auth = host
    _writer(clean, writer, WS)
    assert (WS / "ruby.db-wal").stat().st_size > 0 and (WS / "ruby.db-shm").exists() == (writer == "live")
    before = files(WS)
    assert client.get(BASE + "/v5/state").status_code == 401                        # the host's auth gate
    assert _req(client, auth, "POST", "/goals/preview", {"target_profile": "other"})[0] == 403
    got = {}
    for name, (method, path, body) in _routes().items():
        got[name] = _req(client, auth, method, path, body)
        assert files(WS) == before, f"{name} touched the store or a sidecar"
        _no_private_left()
    st, doc = got["v5_state"]
    assert st == 200 and doc["scope"]["state"] == "ruby" and doc["v5"]["ok"], doc
    status = doc["v5"]["status"]
    assert [g["title"] for g in status["goals"]["goals"]] == [WAL_GOAL]           # the WAL-only row is visible
    assert status["steering"]["mutes"]["ok"] and status["activity"]["ticks"]["ok"]
    assert got["goals_show"][0] == 200 and got["goals_show"][1]["goal"]["title"] == WAL_GOAL
    for name in ("goals_preview_protected", "steering_preview_protected", "ideas_preview_protected"):
        assert got[name] == (400, {"ok": False, "code": "work_content"}), (name, got[name])
    assert got["goals_preview_ok"][0] == 200 and got["steering_preview_ok"][0] == 200
    pv = _req(client, auth, "POST", "/ideas/preview",
              {"target_profile": "ruby", "base_revision": _ideas_rev(client, auth), "op": CUSTOM})
    if writer == "live" and live_wal_readable():
        assert pv[0] == 200 and pv[1]["intent"], pv                                # the engine previews too
    else:
        # The private Controls snapshot above must see committed WAL rows everywhere. The independent
        # Ideas guard additionally requires a confined observer and SHM (core/SQLITE-OBSERVER.md).
        # Neither a crashed writer nor a host without that observer may mint an intent by bypassing this guard.
        assert pv == (503, {"ok": False, "code": "engine_error"}), pv
    assert files(WS) == before
    _no_private_left()


def test_idle_store_gets_no_sidecars_through_routes(host, interp, clean):
    client, auth = host
    _writer(clean, "idle", WS)
    before = files(WS)
    assert set(before) == {"ruby.db"}
    for name, (method, path, body) in _routes().items():
        st, doc = _req(client, auth, method, path, body)
        assert files(WS) == before, f"{name} created {sorted(set(files(WS)) - set(before))}"
        _no_private_left()
        if name == "v5_state":
            assert doc["v5"]["status"]["goals"]["goals"][0]["title"] == WAL_GOAL
        if name.endswith("_ok") or name == "goals_show":
            assert st == 200, (name, doc)
        if name.endswith("_protected"):
            assert (st, doc["code"]) == (400, "work_content"), (name, doc)
    pv = _req(client, auth, "POST", "/ideas/preview",
              {"target_profile": "ruby", "base_revision": _ideas_rev(client, auth), "op": CUSTOM})
    assert pv[0] == 200, pv
    assert files(WS) == before


LINKS = ["db-symlink", "wal-symlink", "shm-symlink", "journal-symlink", "db-hardlink"]


def _link(kind_which):
    kind, which = kind_which.split("-")
    name = {"db": "ruby.db", "wal": "ruby.db-wal", "shm": "ruby.db-shm", "journal": "ruby.db-journal"}[kind]
    if kind == "journal":
        (SIBLING / name).write_bytes(b"")
    (WS / name).unlink(missing_ok=True)
    if which == "symlink":
        (WS / name).symlink_to(SIBLING / name)
    else:
        os.link(SIBLING / name, WS / name)


@pytest.mark.parametrize("fence", ["plugin-and-bridge", "bridge-only"])
@pytest.mark.parametrize("link", LINKS)
def test_sibling_store_links_refused_on_every_route(host, interp, clean, monkeypatch, link, fence):
    client, auth = host
    _writer(clean, "idle", WS, title="Ruby's own goal", slug="own")
    _writer(clean, "live", SIBLING, title=SIBLING_GOAL, slug="other")
    # a goals intent minted while the store was still Ruby's own: its commit must not reach the sibling either
    op = {"op": "create", "title": "Walk more", "category": "health"}
    pv = _req(client, auth, "POST", "/goals/preview", {"target_profile": "ruby", "base_revision": 0, "op": op})
    assert pv[0] == 200, pv
    _link(link)
    if fence == "bridge-only":   # the plugin's lstat scope check is bypassed: Ruby's bridge must refuse on its own
        monkeypatch.setattr(_plugin(), "_store_paths_ok", lambda home: True)
    sib_before, ws_before = files(SIBLING), files(WS)
    routes = _routes(goal="other")
    if fence == "plugin-and-bridge":
        # v1-v4 (ruby_controls.py -> ruby/controls.py) keeps its own SQLite reader, outside this change: only the
        # plugin's scope fence keeps it off a linked store, so it is exercised here and not in the bridge-only case.
        routes["v1_state"] = ("GET", "/state", None)
    for name, (method, path, body) in routes.items():
        st, doc = _req(client, auth, method, path, body)
        assert SIBLING_GOAL not in json.dumps(doc), (name, doc)
        assert files(SIBLING) == sib_before and files(WS) == ws_before, (link, fence, name)
        _no_private_left()
        if method == "GET" and fence == "plugin-and-bridge":
            assert st == 200 and doc["scope"]["state"] == "unsafe_path" and "v5" not in doc and "ruby" not in doc, doc
        elif method == "GET":
            assert st == 200 and doc["scope"]["state"] == "ruby" and doc["v5"] == {"ok": False, "code": "unsafe_path"}
        else:
            assert (st, doc["code"]) == (409, "unsafe_path"), (name, st, doc)
    c = _req(client, auth, "POST", "/goals/commit", {"target_profile": "ruby", "op": op, "intent": pv[1]["intent"],
                                                      "digest": pv[1]["digest"], "base_revision": pv[1]["base_revision"]})
    assert c == (409, {"ok": False, "code": "unsafe_path"}), c
    assert files(SIBLING) == sib_before and files(WS) == ws_before
