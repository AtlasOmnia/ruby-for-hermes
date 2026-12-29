"""Goal help, lane B: the overnight entry ``ruby_goal_fact.py``, the settings file and what the stage may load.

The entry does nothing while everything is off, obeys HOLD and the night's window, and calls
``goal_offers.run_night(data, router, now)`` after the facts only when that module is installed and ``offers`` is on.
Every goal here is invented.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import types

import pytest

from child_env import child_env
from conftest import REPO
from ruby import goal_fact as gf
from ruby import goal_help, router, store
from test_goal_fact import FIRE, NIGHT, WORK, Script, add_goal, forget, rows, switch

ENTRY = REPO / "ruby_goal_fact.py"
FORBIDDEN = ("ruby.sender", "ruby.imsgcore", "ruby.hands", "ruby.issuer", "ruby.phone", "ruby.caps", "ruby.acting",
             "ruby.digest", "ruby.rhythm", "ruby.dream", "ruby.judge", "ruby.tick", "ruby.backlog", "ruby.feedback",
             "ruby.goal_check")


def entry(data, *args, now=FIRE, night=NIGHT):
    env = {"PATH": "/usr/bin:/bin", "RUBY_DATA": str(data), "RUBY_NOW": now.isoformat(), "LANG": "C",
           "HOME": str(data.parent)}
    if night:
        env["RUBY_DREAM_NIGHT"] = night
    return subprocess.run([sys.executable, "-I", "-B", str(ENTRY), *args], capture_output=True, text=True,
                          env=child_env(env), timeout=60)


def dump(data):
    conn = sqlite3.connect(data / "ruby.db")
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@pytest.fixture
def ws(data_dir):
    store.open_store(data_dir).close()
    switch(data_dir)                                     # goals on; goal help not set at all
    add_goal(data_dir)
    return data_dir


@pytest.fixture
def stage(monkeypatch):
    """The entry script as a module, loaded without keeping what it changes in ``sys``."""
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("ruby_goal_fact_under_test", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- the settings file

def test_goal_help_has_the_agreed_interface_and_is_off_unless_the_file_says_on(data_dir):
    assert goal_help.SCHEMA == "ruby-goal-help/v1" and goal_help.KEYS == ("check", "fact", "offers")
    off = {"check": False, "fact": False, "offers": False}
    assert goal_help.load(data_dir) == off and goal_help.load(str(data_dir)) == off
    (data_dir / "controls").mkdir()
    path = data_dir / "controls" / "goal_help.json"
    for bad in ("{", "[]", json.dumps({"schema": "ruby-goal-help/v1", "fact": True}),
                json.dumps({"schema": "ruby-goal-help/v2", "fact": "on"}),
                json.dumps({"schema": "ruby-goal-help/v1", "fact": "on", "extra": 1}),
                json.dumps({"schema": "ruby-goal-help/v1", "fact": "on", "pad": "x" * 5000})):
        path.write_text(bad)
        assert goal_help.load(data_dir) == off, bad
    path.write_text(json.dumps({"schema": "ruby-goal-help/v1", "fact": "on"}))
    assert goal_help.load(data_dir) == {**off, "fact": True}
    path.unlink()
    real = data_dir / "elsewhere.json"
    real.write_text(json.dumps({"schema": "ruby-goal-help/v1", "fact": "on"}))
    if os.name == "posix":
        path.symlink_to(real)
        assert goal_help.load(data_dir) == off
        with pytest.raises(ValueError):
            goal_help.save(data_dir, "fact", True)
        path.unlink()
    assert goal_help.save(data_dir, "offers", True) == {**off, "offers": True}
    assert goal_help.save(str(data_dir), "fact", True) == {"check": False, "fact": True, "offers": True}
    assert json.loads(path.read_text(encoding="utf-8")) == {"schema": "ruby-goal-help/v1", "check": "off", "fact": "on", "offers": "on"}
    assert goal_help.save(data_dir, "offers", False) == goal_help.load(data_dir) == {**off, "fact": True}
    for key, on in (("facts", True), ("fact", "on"), ("fact", 1)):
        with pytest.raises(ValueError):
            goal_help.save(data_dir, key, on)


# ---------------------------------------------------------------- the entry as the dream starts it

def test_the_entry_does_nothing_while_everything_is_off(ws):
    before = dump(ws)
    files = sorted(p.name for p in ws.rglob("*"))
    p = entry(ws)
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "")
    assert dump(ws) == before and rows(ws) is None
    assert sorted(p.name for p in ws.rglob("*")) == files
    p = entry(ws, "report")
    assert p.returncode == 2 and p.stdout == ""


def test_the_entry_obeys_hold_and_the_window_and_needs_a_router(ws):
    switch(ws, fact=True)
    (ws / "HOLD").write_text("paused")
    assert entry(ws).returncode == gf.HELD
    (ws / "HOLD").unlink()
    assert entry(ws, night=None).returncode == gf.OUTSIDE
    assert entry(ws, now=FIRE.replace(hour=13)).returncode == gf.OUTSIDE
    p = entry(ws, "run")                                 # inside the window, but no router.json: nothing to ask
    assert (p.returncode, p.stdout, p.stderr) == (0, "", "") and rows(ws) is None
    (ws / "dream.json").write_text("{")
    assert entry(ws).returncode == gf.CONFIG


# ---------------------------------------------------------------- offers, after the facts

@pytest.fixture
def offers(monkeypatch, ws):
    seen = []
    fake = types.ModuleType("ruby.goal_offers")
    fake.run_night = lambda data, router_, now: seen.append((data, router_, now, rows(ws)))
    monkeypatch.setitem(sys.modules, "ruby.goal_offers", fake)
    return seen


def test_offers_run_after_the_facts_with_the_same_router(ws, stage, offers):
    switch(ws, fact=True, offers=True)
    script = Script()
    assert stage.run(ws, FIRE, NIGHT, router=script) == 0
    ((data, used, now, facts),) = offers
    assert (data, used, now) == (ws, script, FIRE)
    assert [r["outcome"] for r in facts] == ["fact"]     # the facts were written before the offers were asked for


def test_offers_alone_run_without_the_facts(ws, stage, offers):
    switch(ws, offers=True)
    script = Script()
    assert stage.run(ws, FIRE, NIGHT, router=script) == 0
    assert len(offers) == 1 and script.calls == [] and rows(ws) is None


def test_offers_are_not_called_when_off_held_outside_the_night_or_after_a_stop(ws, stage, offers):
    switch(ws, fact=True)
    assert stage.run(ws, FIRE, NIGHT, router=Script()) == 0 and offers == []
    switch(ws, fact=True, offers=True)
    (ws / "HOLD").write_text("paused")
    assert stage.run(ws, FIRE, NIGHT, router=Script()) == gf.HELD and offers == []
    (ws / "HOLD").unlink()
    assert stage.run(ws, FIRE, None, router=Script()) == gf.OUTSIDE and offers == []
    forget(ws)
    busy = Script({WORK: router.RouterResult("offline", error="ConnectionRefusedError")})
    assert stage.run(ws, FIRE, NIGHT, router=busy) == 0 and offers == []
    held = Script(before=lambda name: (ws / "HOLD").write_text("paused"))
    assert stage.run(ws, FIRE, NIGHT, router=held) == gf.HELD and offers == []


def test_the_stage_works_without_the_offers_module(ws, stage, monkeypatch):
    def absent(name):
        raise ModuleNotFoundError("No module named %r" % name, name=name)
    monkeypatch.setattr(stage.importlib, "import_module", absent)
    switch(ws, fact=True, offers=True)
    assert stage.run(ws, FIRE, NIGHT, router=Script()) == 0
    assert [r["outcome"] for r in rows(ws)] == ["fact"]

    def broken(name):                                   # the module is there but cannot load: that is not hidden
        raise ModuleNotFoundError("No module named 'ruby.missing_part'", name="ruby.missing_part")
    monkeypatch.setattr(stage.importlib, "import_module", broken)
    with pytest.raises(ModuleNotFoundError):
        stage.run(ws, FIRE, NIGHT, router=Script())


# ---------------------------------------------------------------- what the stage may load, and what was not copied

def test_the_stage_loads_no_send_path_and_not_the_goal_check():
    code = ("import sys, json, runpy; sys.path.insert(0, sys.argv[1]); import ruby.goal_fact, ruby.goal_help, "
            "ruby.anticipate; runpy.run_path(sys.argv[2], run_name='not_main'); "
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith('ruby'))))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(REPO), str(ENTRY)], capture_output=True,
                       text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-800:]
    loaded = json.loads(p.stdout.strip().splitlines()[-1])
    assert [m for m in loaded if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)] == []
    assert "ruby.goal_fact" in loaded and "ruby.goal_offers" not in loaded


def test_nothing_that_writes_prose_for_him_is_in_the_module():
    source = (REPO / "ruby" / "goal_fact.py").read_text(encoding="utf-8") + ENTRY.read_text(encoding="utf-8")
    for gone in ("Ask if you would like a draft", "OFFER", "STANDING", "WITHHELD", "_produce", "_conclude", "_stake",
                 "_note(", "DRAFT =", "REWRITE =", "NOTE =", "STAKE =", "CONCLUDE =", "You can skip", "def attend",
                 "def prepare", "def vote", "restricted=False", "LINE =", "LINE_FIX", "CHECK =", "_line(", "_mend(",
                 "_fit(", "TEXT_SCHEMA", "eval("):
        assert gone not in source.split('"""', 2)[2], gone          # the module's own docstring may name them
    for name in ("OFFER", "attend", "LINE", "LINE_FIX", "CHECK", "_line", "passes", "clean"):
        assert not hasattr(gf, name), name
