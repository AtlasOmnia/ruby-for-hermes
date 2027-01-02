"""Every supported way HOLD ends, and what each one says when it cannot finish.

Before HOLD goes, ``ruby.review_epoch.advance`` must have ended the Spaces reviews and links from before it. Here a spy
stands in for that module, so these tests cover the lift paths only: once, in order, under the lock, and on any fault
HOLD stays and nobody reports a lift. Everything is invented; nothing reaches a real profile or network.
"""
from __future__ import annotations

import ast
import importlib
import io
import json
import os
import re
import sys
import time
from datetime import timedelta
from types import ModuleType, SimpleNamespace

import pytest

import ruby_controls
import rubyctl
from conftest import REPO, et
from ruby import controls, hold_lock, host_relay, paths, phone, safety, store, tick, win_io
from s17_helpers import CHAT, USER
from send_helpers import FakeTelegram
from test_s17_phone import event, hook, profile  # noqa: F401  (the real gateway hook on a synthetic profile)

NOW = et(2026, 11, 23, 15, 0)
LATER = NOW + timedelta(hours=2, seconds=5, microseconds=900_000)
SECRET = "epoch-3f9c-never-shown"
STUCK = "Ruby could not resume safely, so it stays on hold. Reply resume to try again."
LIFTS = ("cli", "ui", "phone", "expiry")


class Fault(Exception):
    """Like the helper's own refusals: not an OSError, and its text must not be repeated."""


def install(monkeypatch, module, package="ruby"):
    """Make ``from . import review_epoch`` inside ``package`` find ``module`` (None: not importable)."""
    monkeypatch.setitem(sys.modules, f"{package}.review_epoch", module)
    parent = importlib.import_module(package)
    if module is None:
        monkeypatch.delattr(parent, "review_epoch", raising=False)
    else:
        monkeypatch.setattr(parent, "review_epoch", module, raising=False)


@pytest.fixture
def w(profile, monkeypatch):  # noqa: F811
    """One workspace, plus the order in which journal, advance and unlink really happened."""
    data = profile / "workspace"
    hold = paths.hold_path(data)
    log, calls, fault = [], [], SimpleNamespace(advance=None, unlink=None)
    remember, unlink = host_relay.remember_hold, os.unlink

    def journal(where, now=None):
        log.append("journal")
        return remember(where, now)

    def advance(where, at):
        fd = win_io.open_file(data / ".HOLD.lock", os.O_RDWR)     # a descriptor of its own, as another process has
        try:
            with pytest.raises(BlockingIOError):
                win_io.lock(fd, exclusive=True, blocking=False)
        finally:
            os.close(fd)
        assert hold_lock._local.owner.publishing
        calls.append((where, at, hold.read_bytes()))
        log.append("advance")
        if fault.advance:
            raise fault.advance

    def remove(path, *args, **kwargs):
        if os.fspath(path) == os.fspath(hold):
            log.append("unlink")
            if fault.unlink:
                raise fault.unlink
        return unlink(path, *args, **kwargs)

    spy = ModuleType("ruby.review_epoch")
    spy.advance = advance
    install(monkeypatch, spy)
    monkeypatch.setattr(host_relay, "remember_hold", journal)
    monkeypatch.setattr(os, "unlink", remove)
    return SimpleNamespace(home=profile, data=data, hold=hold, log=log, calls=calls, fault=fault, spy=spy)


def pause(w, hours=1):
    assert phone.write_phone_hold(w.data, command="pause", now=NOW, expires_at=NOW + timedelta(hours=hours), source={})
    return w.hold.read_bytes()


def cli(w, command="unhold"):
    argv, sys.argv = sys.argv, ["rubyctl", command, "--hermes-home", str(w.home.parents[1])]
    try:
        return rubyctl.main()
    finally:
        sys.argv = argv


def say(w, text, now=LATER):
    tg, conn = FakeTelegram(), store.open_store(w.data)
    try:
        out = phone.handle(w.home, conn, ident={"home_chat_id": CHAT, "allowed_users": [USER]}, chat_id=CHAT,
                           user_id=USER, from_bot=False, message_id="1", text=text, now=now, transport=tg)
    finally:
        conn.close()
    return out["outcome"], tg.texts()


def lift(w, route):
    """What the route tells its caller, in one comparable value."""
    if route == "cli":
        return cli(w)
    if route == "ui":
        try:
            return controls.control(w.data, "resume", now=LATER)["outcome"]
        except controls.ControlsError as exc:
            return exc.code
    if route == "phone":
        return say(w, "resume")
    return phone.expire_hold(w.data, LATER)


DONE = {"cli": 0, "ui": "lifted", "phone": ("lifted", [phone.CONFIRM["resume"]]), "expiry": True}
FAILED = {"cli": 1, "ui": "resume_failed", "phone": ("failed", [STUCK]), "expiry": False}


def events(w):
    conn = store.open_store(w.data)
    try:
        return [tuple(r) for r in conn.execute("SELECT command, outcome FROM control_events ORDER BY id")]
    finally:
        conn.close()


# ---------- a lift that works ----------

@pytest.mark.parametrize("route", LIFTS)
def test_every_lift_advances_once_before_hold_goes(w, route):
    held = pause(w)
    before = int(time.time())
    assert lift(w, route) == DONE[route]
    after = int(time.time())
    assert w.log == ["journal", "advance", "unlink"] and not os.path.lexists(w.hold)
    [(where, at, seen)] = w.calls
    assert where == w.data and seen == held and type(at) is int
    if route == "cli":                                   # no time of its own: the wall clock
        assert before <= at <= after
    else:
        assert at == int(LATER.timestamp())


@pytest.mark.parametrize("command", ["stop", "stop today", "pause 1h"])
@pytest.mark.parametrize("route", ["cli", "ui", "phone"])
def test_an_active_hold_of_any_kind_is_lifted_the_same_way(w, route, command):
    say(w, command, now=LATER - timedelta(minutes=1))
    assert lift(w, route) == DONE[route]
    assert w.log == ["journal", "advance", "unlink"]


@pytest.mark.parametrize("auto", [False, True])
def test_cli_lifts_an_operator_or_automatic_hold(w, auto):
    if auto:
        conn = store.open_store(w.data)
        try:
            safety.stop(conn, w.data, "duplicate_send", NOW)
        finally:
            conn.close()
    else:
        assert cli(w, "hold") == 0
    assert w.log == []                                   # going on hold writes nothing new
    assert cli(w) == 0 and w.log == ["journal", "advance", "unlink"]


def test_each_cycle_advances_again_even_with_the_same_bytes(w):
    first = pause(w)
    lift(w, "ui")
    assert pause(w) == first
    lift(w, "ui")
    assert [seen for _, _, seen in w.calls] == [first, first]


# ---------- nothing to lift ----------

def test_no_hold_advances_nothing(w, capsys):
    assert [lift(w, r) for r in LIFTS] == [0, "none", ("none", [phone.CONFIRM["resume_none"]]), False]
    assert w.log == [] and capsys.readouterr().out == "HOLD off\n"


def test_a_missing_profile_stays_missing(tmp_path, monkeypatch, capsys):
    install(monkeypatch, None)
    data = tmp_path / "gone" / "profiles" / "ruby" / "workspace"
    w = SimpleNamespace(data=data, home=data.parent)
    assert cli(w) == 0 and capsys.readouterr().out == "HOLD off\n"
    assert phone.lift_phone_hold(data, now=LATER) == "none" and phone.expire_hold(data, LATER) is False
    assert not (tmp_path / "gone").exists()


@pytest.mark.parametrize("route,says", [("ui", "refused"), ("phone", ("refused", [phone.CONFIRM["resume_refused"]])),
                                        ("expiry", False)])
def test_an_operator_hold_is_refused_without_an_advance(w, route, says):
    cli(w, "hold")
    held = w.hold.read_bytes()
    assert lift(w, route) == says
    assert w.log == [] and w.hold.read_bytes() == held


def test_a_pause_that_has_not_expired_is_left_alone(w):
    held = pause(w, hours=24)
    assert lift(w, "expiry") is False
    assert w.log == [] and w.hold.read_bytes() == held


def test_putting_back_a_stronger_stop_is_not_a_lift(w):
    w.fault.advance = Fault(SECRET)                      # would fail if it were asked
    say(w, "stop", now=NOW)
    assert controls.write_ui_hold(w.data, command="pause", now=NOW, expires_at=NOW + timedelta(hours=1))
    assert phone.expire_hold(w.data, LATER) is True
    assert phone.read_hold(w.data)["command"] == "stop" and w.log == []


@pytest.mark.parametrize("route", LIFTS)
@pytest.mark.parametrize("change", ["replaced", "gone"])
def test_hold_changed_while_journalling_advances_nothing(w, monkeypatch, capsys, route, change):
    held = pause(w)

    def nested(data, now=None):
        if change == "gone":
            w.hold.rename(w.hold.with_name("elsewhere"))
        else:                                            # identical bytes, still somebody else's HOLD
            with hold_lock.writing(data):
                phone._atomic_write(w.hold, held.decode())

    monkeypatch.setattr(host_relay, "remember_hold", nested)
    assert lift(w, route) == {"cli": 2, "ui": "refused", "phone": ("refused", [phone.CONFIRM["resume_refused"]]),
                              "expiry": False}[route]
    assert w.log == [] and os.path.lexists(w.hold) is (change == "replaced")
    if route == "cli":
        assert capsys.readouterr().out == "REFUSED: HOLD changed\n"


# ---------- a lift that cannot finish ----------

def break_it(w, monkeypatch, kind):
    """Returns the steps that may still have happened."""
    if kind == "advance":
        w.fault.advance = Fault(SECRET)
        return ["journal", "advance"]
    if kind == "disk":
        w.fault.advance = OSError(28, SECRET, str(w.data / SECRET))
        return ["journal", "advance"]
    if kind == "missing":
        install(monkeypatch, None)
        return ["journal"]
    if kind == "broken":
        install(monkeypatch, ModuleType("ruby.review_epoch"))
        return ["journal"]
    if kind == "unlink":
        w.fault.unlink = PermissionError(13, SECRET, str(w.data / SECRET))
        return ["journal", "advance", "unlink"]

    def journal(data, now=None):
        raise OSError(5, SECRET)
    monkeypatch.setattr(host_relay, "remember_hold", journal)
    return []


@pytest.mark.parametrize("route", LIFTS)
@pytest.mark.parametrize("kind", ["advance", "disk", "missing", "broken", "unlink", "journal"])
def test_any_fault_keeps_hold_and_is_reported_as_a_failure(w, monkeypatch, capsys, caplog, route, kind):
    held = pause(w)
    with monkeypatch.context() as mp:
        steps = break_it(w, mp, kind)
        told = lift(w, route)
    assert told == FAILED[route]
    assert w.hold.read_bytes() == held and w.log == steps
    assert not list(w.data.glob(".HOLD.*.tmp"))
    out = capsys.readouterr()
    shown = out.out + out.err + caplog.text + repr(told) + repr(events(w))
    assert SECRET not in shown and str(w.data) not in shown and "Traceback" not in shown
    if route == "cli":
        assert re.fullmatch(r"FAILED: HOLD not lifted \(\w+\)\. [^\n]+\n", out.out) and not out.err
    elif route == "expiry":
        assert [r.message for r in caplog.records if r.name == "ruby.phone"]
    else:
        assert events(w) == [({"ui": "ui:resume", "phone": "resume"}[route], "failed")]
    # the lock was let go and the next try works
    w.fault.advance = w.fault.unlink = None
    w.log.clear()
    assert lift(w, route) == DONE[route] and not w.hold.exists()
    assert w.log == ["journal", "advance", "unlink"]


@pytest.mark.parametrize("route", ["cli", "ui", "phone"])
@pytest.mark.parametrize("entry", ["HOLD", "workspace"])
def test_what_cannot_be_examined_is_not_called_absent(w, monkeypatch, capsys, route, entry):
    """``is_dir`` and ``lexists`` may read an I/O error as "no HOLD"; then a held Ruby would be reported as running."""
    pause(w)
    target = os.fspath(w.hold if entry == "HOLD" else w.data)
    with monkeypatch.context() as mp:
        for name in ("stat", "lstat"):
            real = getattr(os, name)

            def unreadable(path, *args, real=real, **kwargs):
                if isinstance(path, (str, os.PathLike)) and os.fspath(path) == target and \
                        sys._getframe(1).f_globals["__name__"] == "ruby.phone":
                    raise PermissionError(13, SECRET, target)
                return real(path, *args, **kwargs)
            mp.setattr(os, name, unreadable)
        assert lift(w, route) == FAILED[route]
    assert w.hold.exists() and "HOLD off" not in capsys.readouterr().out


def test_a_failed_resume_never_becomes_a_chat_turn(hook, profile, monkeypatch):  # noqa: F811
    """Through the registered gateway hook, which loads Ruby under a private package name."""
    package = hook.mod._modules(profile)[4].__package__
    install(monkeypatch, None, package)
    hook.call(event("pause 2h"), NOW)
    held = (hook.data / "HOLD").read_bytes()
    assert hook.call(event("resume", message_id="901"), NOW) == {"action": "skip", "reason": "ruby_control"}
    assert hook.tg.texts()[-1] == STUCK
    assert (hook.data / "HOLD").read_bytes() == held
    spy, seen = ModuleType(f"{package}.review_epoch"), []
    spy.advance = lambda data, at: seen.append(at)
    install(monkeypatch, spy, package)
    hook.call(event("resume", message_id="902"), NOW)
    assert hook.tg.texts()[-1] == phone.CONFIRM["resume"]
    assert seen == [int(NOW.timestamp())] and not (hook.data / "HOLD").exists()


def test_the_controls_entry_answers_with_the_fixed_code(w, monkeypatch, capsys):
    pause(w)
    w.fault.advance = Fault(SECRET)
    monkeypatch.setenv("HERMES_HOME", str(w.home))
    monkeypatch.setenv("RUBY_NOW", LATER.isoformat())

    def post():
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"action": "resume"})))
        assert ruby_controls.main(["ruby_controls.py", "control"]) == 0
        return json.loads(capsys.readouterr().out)
    assert post() == {"ok": False, "code": "resume_failed"} and w.hold.exists()
    w.fault.advance = None
    assert post()["outcome"] == "lifted" and not w.hold.exists()


def test_the_tick_stays_held_and_the_next_one_recovers(w):
    held = pause(w)
    w.fault.advance = Fault(SECRET)
    tg = FakeTelegram()
    rec = tick.run(now=LATER, collectors={}, transport=tg)
    assert (rec["decision"], rec["reason"]) == ("held", "HOLD") and tg.calls == []
    assert w.hold.read_bytes() == held
    w.fault.advance = None
    assert tick.run(now=LATER + timedelta(minutes=30), collectors={}, transport=tg)["decision"] != "held"
    assert not w.hold.exists()


def test_going_on_hold_needs_nothing_from_the_helper(w, monkeypatch):
    install(monkeypatch, None)
    assert say(w, "stop")[0] == "hold_set"
    before = w.hold.read_bytes()
    for text in ("stop today", "pause 1h"):
        assert say(w, text)[0] == "hold_kept"
        assert w.hold.read_bytes() == before
    assert controls.control(w.data, "pause_1h", now=LATER)["outcome"] == "hold_set"
    assert controls.control(w.data, "stop_today", now=LATER)["outcome"] == "hold_kept"
    assert phone.read_hold(w.data)["keeps"]["command"] == "stop"
    conn = store.open_store(w.data)
    try:
        safety.stop(conn, w.data, "duplicate_send", LATER)
    finally:
        conn.close()
    assert phone.read_hold(w.data) == "other" and cli(w, "hold") == 0
    assert w.log == [] and w.hold.exists()


# ---------- there is no other way out ----------

REMOVERS = {"unlink", "remove", "rename", "renames", "replace", "move", "rmtree", "_unlink", "truncate"}
ROOT = REPO.parent
TOOLS = ("controls/scripts/harness/plugin_host_probe.py", "core/examples/notice_feedback_demo.py")


def product():
    """Shipped Python: no tests, and not what only ever runs on an invented profile of its own (two tools, and the
    ``rubysim`` simulation, whose HOLD is ``control/HOLD`` in a marked directory and never a Ruby workspace's)."""
    for top in ("core", "controls"):
        for path in sorted((ROOT / top).rglob("*.py")):
            name = path.relative_to(ROOT).as_posix()
            if not {"tests", "tests_windows", "__pycache__"} & set(path.relative_to(ROOT).parts) and \
                    name not in TOOLS and not name.startswith("core/rubysim/"):
                yield name, ast.parse(path.read_text(encoding="utf-8"))


def names_hold(node, known):
    """Does this expression lead to the HOLD file: the literal, ``hold_path()``, ``P["hold"]`` or a name for one?"""
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and n.value in ("HOLD", "hold"):
            return True
        if isinstance(n, (ast.Name, ast.Attribute)):
            name = n.id if isinstance(n, ast.Name) else n.attr
            if name in known or name == "hold_path":
                return True
    return False


def removals(tree):
    """(function, call) of every call that could take the HOLD file away."""
    shared = set()
    constants = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                 for t in n.targets if isinstance(t, ast.Name)}
    if constants.get("HOLD", "HOLD") == "HOLD":          # Apple setup's own HOLD is "reminders-disconnected"
        shared.add("HOLD")
    found = []
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    top = ast.Module([n for n in tree.body if not isinstance(n, (*functions, ast.ClassDef))], [])
    top.name = "<module>"
    for fn in [top, *(n for n in ast.walk(tree) if isinstance(n, functions))]:
        known = set(shared)
        bound = [(t, n.value) for n in ast.walk(fn) if isinstance(n, ast.Assign) for t in n.targets]
        bound += [(n.target, n.iter) for n in ast.walk(fn) if isinstance(n, ast.For)]
        for _ in range(3):                               # a name for a name for the path
            known |= {t.id for t, value in bound if isinstance(t, ast.Name) and names_hold(value, known)}
        for n in ast.walk(fn):
            if isinstance(n, ast.Call):
                name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                target = [*n.args, *([n.func.value] if isinstance(n.func, ast.Attribute) else [])]
                if name in REMOVERS and any(names_hold(a, known) for a in target):
                    found.append((fn.name, ast.unparse(n)))
    return found


@pytest.mark.parametrize("code", [
    "def f(d): (d / 'HOLD').unlink()", "def f(d): os.remove(paths.hold_path(d))", "def f(P): P['hold'].unlink()",
    "def f(d):\n p = d / 'HOLD'\n q = p\n os.replace(q, d / 'x')", "HOLD = 'HOLD'\ndef f(d): shutil.move(d / HOLD, d)",
    "def f(d): (d / authority.HOLD).rename(d / 'x')", "def f(d):\n for p in (d / 'STOP', d / 'HOLD'): p.unlink()"])
def test_the_scan_sees_each_way_to_remove_hold(code):
    assert [fn for fn, _ in removals(ast.parse(code))] == ["f"]
    assert [fn for fn, _ in removals(ast.parse("if d:\n p = d / 'HOLD'\n p.unlink()"))] == ["<module>"]


def test_hold_has_one_exit():
    trees = dict(product())
    assert len(trees) > 100
    assert [(name, *hit) for name, tree in trees.items() for hit in removals(tree)] == [
        ("core/ruby/phone.py", "_remove_hold", "os.unlink(paths.hold_path(Path(data)))")]
    callers = sorted((name, fn.name) for name, tree in trees.items() for fn in ast.walk(tree)
                     if isinstance(fn, ast.FunctionDef) for n in ast.walk(fn)
                     if isinstance(n, ast.Call) and ast.unparse(n.func).split(".")[-1] == "_remove_hold")
    assert callers == [("core/ruby/phone.py", "expire_hold"), ("core/ruby/phone.py", "lift_phone_hold"),
                       ("core/rubyctl.py", "main")]


def test_uninstall_takes_spaces_away_before_hold():
    """The archive moves state in this order and stops at the first failure: HOLD never leaves reviews behind."""
    names = rubyctl.state_names()
    assert names.index("spaces") < names.index("HOLD")


def test_the_lift_path_does_not_load_spaces_and_spaces_reads_stop_in_one_place():
    tree = ast.parse((REPO / "ruby" / "phone.py").read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            assert "spaces" not in ast.unparse(n)
    assert not any("review_epoch" in ast.unparse(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)))
    readers = [p.name for p in sorted((REPO / "ruby" / "spaces").glob("*.py"))
               if re.search(r"\bread_stop\b|authority\.STOP\b", p.read_text(encoding="utf-8"))]
    assert readers == ["policy.py"]
