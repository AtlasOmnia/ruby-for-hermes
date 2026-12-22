"""Isolation: private root safety, profile binding, no network, no legacy or cross-lane reach, confined writes."""
from __future__ import annotations

import ast
import inspect
import os
import socket
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from ruby.missions import engine, feedback
from test_engine_support import CORE, NOW, Prep, all_files, event, listed, make_data, missions, run, settings

PKG = CORE / "ruby" / "missions"
OWN = {"__init__.py", "engine.py", "policy.py", "store.py", "artifacts.py", "feedback.py"}
posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX ownership/permission/symlink semantics")


def refused(data, code):
    prep = Prep()
    assert run(data, settings(), [event()], prepare=prep) == {"status": "refused", "reason": code}
    assert prep.calls == []


# ---------------------------------------------------------------- root safety

@posix_only
def test_symlinked_missions_root_is_refused(tmp_path):
    data = make_data(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (data / "missions").symlink_to(elsewhere, target_is_directory=True)
    refused(data, "unsafe_link")
    assert list(elsewhere.iterdir()) == []


@posix_only
def test_symlinked_artifacts_dir_is_refused(tmp_path):
    data = make_data(tmp_path)
    (data / "missions").mkdir(mode=0o700)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (data / "missions" / "artifacts").symlink_to(elsewhere, target_is_directory=True)
    refused(data, "unsafe_link")
    assert list(elsewhere.iterdir()) == []


@posix_only
@pytest.mark.parametrize("name", ["ledger.db", "ledger.db-wal", "ledger.db-journal"])
def test_symlinked_ledger_files_are_refused(tmp_path, name):
    data = make_data(tmp_path)
    run(data, settings(), [])
    target = tmp_path / "outside.db"
    target.write_bytes(b"outside")
    p = data / "missions" / name
    if p.exists():
        p.unlink()
    p.symlink_to(target)
    refused(data, "unsafe_link")
    assert target.read_bytes() == b"outside"


@posix_only
def test_hardlinked_ledger_is_refused(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(), [])
    os.link(data / "missions" / "ledger.db", tmp_path / "copy.db")
    refused(data, "unsafe_links")


@posix_only
@pytest.mark.parametrize("where,mode", [("missions", 0o750), ("artifacts", 0o705), ("data", 0o777),
                                        ("data", 0o720)])
def test_loose_permissions_are_refused_never_fixed(tmp_path, where, mode):
    data = make_data(tmp_path)
    run(data, settings(), [])
    path = {"missions": data / "missions", "artifacts": data / "missions" / "artifacts", "data": data}[where]
    os.chmod(path, mode)
    try:
        refused(data, "unsafe_permissions")
        assert path.stat().st_mode & 0o777 == mode
    finally:
        os.chmod(path, 0o700)


@posix_only
def test_fresh_root_is_owner_only(tmp_path):
    data = make_data(tmp_path)
    old = os.umask(0)
    try:
        run(data, settings(), [event()])
    finally:
        os.umask(old)
    assert (data / "missions").stat().st_mode & 0o777 == 0o700
    assert (data / "missions" / "artifacts").stat().st_mode & 0o777 == 0o700
    assert (data / "missions" / "ledger.db").stat().st_mode & 0o777 == 0o600
    for p in (data / "missions" / "artifacts").iterdir():
        assert p.stat().st_mode & 0o777 == 0o600


def test_ledger_is_bound_to_profile_and_environment(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(), [event()])
    mid = missions(data)[0]["id"]
    prep = Prep()
    for other in (settings(profile="other"), settings(environment="prod")):
        assert run(data, other, [event()], prepare=prep) == {"status": "refused", "reason": "wrong_profile"}
        assert engine.cancel(data, other, mid, now=NOW)["reason"] == "wrong_profile"
        assert engine.read_artifact(data, other, listed(data)[0]["id"], now=NOW)["reason"] == "wrong_profile"
        assert feedback.record_feedback(data, other, mid, "useful", now=NOW, gate=lambda: True)["reason"] == \
            "wrong_profile"
    assert prep.calls == [] and missions(data)[0]["status"] == "complete"


def test_newer_schema_is_refused(tmp_path):
    data = make_data(tmp_path)
    run(data, settings(), [])
    conn = sqlite3.connect(str(data / "missions" / "ledger.db"))
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    refused(data, "schema_newer")
    assert engine.status(data) == {"ledger": "refused", "reason": "schema_mismatch"}


# ---------------------------------------------------------------- confinement

def test_writes_stay_under_data_missions_and_legacy_state_is_untouched(tmp_path, monkeypatch):
    data = make_data(tmp_path)
    legacy = {"ruby.db": b"SQLite format 3\x00synthetic legacy", "config.json": b'{"mode": "shadow"}',
              "HOLD": b""}
    for name, content in legacy.items():
        (data / name).write_bytes(content)
    # The home canary must not read the real $HOME: a real user home is huge
    # (snapshotting every byte of it OOM-killed the suite) and busy (background
    # daemons touching ~/.cache would make any comparison flaky even if it fit
    # in RAM). Point HOME at a small fake home seeded with legacy-shaped files:
    # anything that resolves ~ or $HOME lands there and is caught by the
    # snapshot below, as is any other write outside data/missions via the
    # tmp_path sweep.
    home = tmp_path / "home"
    home.mkdir()
    for name, content in legacy.items():
        (home / name).write_bytes(content)
    monkeypatch.setenv("HOME", str(home))
    # Windows expanduser resolves USERPROFILE rather than HOME.
    monkeypatch.setenv("USERPROFILE", str(home))
    profile_home = os.getenv("USERPROFILE")
    assert profile_home == str(home) and Path.home() == home
    home_before = all_files(home)
    outside_before = {k: v for k, v in all_files(tmp_path).items() if not k.startswith(data.name + "/missions/")}
    s = settings()
    run(data, s, [event(), event("occ-2", kind="meeting", hours=30)])
    mid = missions(data)[0]["id"]
    feedback.record_feedback(data, s, mid, "useful", now=NOW, gate=lambda: True)
    engine.undo(data, s, mid, now=NOW)
    run(data, s, [], now=NOW + timedelta(hours=1))
    outside_after = {k: v for k, v in all_files(tmp_path).items() if not k.startswith(data.name + "/missions/")}
    assert outside_after == outside_before
    for name, content in legacy.items():
        assert (data / name).read_bytes() == content
    assert all_files(home) == home_before


def test_confinement_test_never_snapshots_the_real_home(tmp_path, monkeypatch):
    # Regression pin: the confinement test above used to snapshot every byte under
    # the real $HOME into a dict — 86 GB peak on a real user home, OOM-killing the
    # whole suite. It must point HOME at a small fake home instead. The pin re-runs
    # the confinement test under spies on every enumeration primitive a snapshot can
    # be built from: Path.rglob/glob/iterdir at the pathlib level (so the pin does
    # not depend on how this interpreter's pathlib resolves os.scandir — stock and
    # patched builds bind it differently) plus os.scandir and os.listdir. A root is
    # an offender when it is the real home or a directory under it — except the pin's
    # own tmp_path (TMPDIR may live under the home; the fake home lives there on
    # purpose) and, for the shared primitives, except sys.path entries and their
    # subtrees, which the import machinery legitimately scans and which may also
    # live under the home. Every enumeration root is checked in both its abspath
    # and realpath form (and decoded from bytes), so neither a symlinked alias of
    # the home nor a bytes-typed root can slip through. The spies yield nothing
    # for an offender root, so the pin can exercise pre-fix code shapes without
    # OOM. The liveness assert keeps "spy never reached" from masquerading as
    # "spy found nothing".
    real_home = os.environ.get("HOME")
    if not real_home or not Path(real_home).is_dir():
        pytest.skip("no HOME set")
    reals = {Path(os.path.abspath(real_home)), Path(os.path.realpath(real_home))}
    tmp = os.path.abspath(str(tmp_path))
    sys_exact = {os.path.abspath(sp) for sp in sys.path if sp}
    # sys.path entries at or above the home (e.g. sys.path[0] == cwd when pytest
    # is invoked from $HOME) must not contribute subtree prefixes: exempting the
    # home itself or an ancestor would exempt every subtree and disable the
    # machinery layer. The exact-match exemption stays — the import machinery
    # legitimately scans a sys.path entry that is the home — but home subtrees
    # like ~/.cache stay protected even in that non-standard layout.
    sys_prefixes = tuple(
        sp + os.sep for sp in sys_exact
        if Path(sp) not in reals and not any(Path(sp) in r.parents for r in reals)
    )

    def in_tmp(p: Path) -> bool:
        s = str(p)
        return s == tmp or s.startswith(tmp + os.sep)

    def under_syspath(s: str) -> bool:
        return s in sys_exact or s.startswith(sys_prefixes)

    def homeish(p: Path) -> bool:
        return any(p == r or r in p.parents for r in reals)

    def machinery_offender(path) -> bool:
        # The exact home root is never scanned by legitimate machinery; a subtree
        # of it is only legitimate when it is the pin's tmp tree or a sys.path
        # entry (repo, venv) that the import system walks.
        return any(homeish(p) and not in_tmp(p) and not under_syspath(str(p))
                   for p in roots(path))

    def rglob_offender(path) -> bool:
        # rglob is the pure test-code surface, so it gets no sys.path exemption:
        # a snapshot rooted at a sys.path subtree under the home is still a
        # real-home snapshot.
        return any(homeish(p) and not in_tmp(p) for p in roots(path))

    def roots(path) -> list:
        # Both resolved forms of an enumeration root, decoded from bytes. abspath
        # alone lets a symlink planted under tmp_path (pointing at the home) hide
        # behind its own tmp prefix, and str(bytes) would mangle bytes roots.
        s = os.fsdecode(os.fspath(path))
        return [Path(os.path.abspath(s)), Path(os.path.realpath(s))]

    # Offender judgment happens at enumeration time, inside the spies (the cwd
    # at that moment resolves relative roots), never deferred to a final
    # re-check that a chdir-ing test could re-resolve against a different cwd.
    liveness, offenders = [], []
    real_rglob, real_scandir, real_listdir = Path.rglob, os.scandir, os.listdir
    real_glob, real_iterdir = Path.glob, Path.iterdir

    class _EmptyScandir:
        # os.walk/glob.glob use `with os.scandir(...)` and os.walk calls next()
        # directly — the empty stand-in must be a context-manager iterator or the
        # mutation crashes inside the test instead of tripping the pin.
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return iter(())

        def __next__(self):
            raise StopIteration

    def spy_rglob(self, pattern):
        if rglob_offender(self):
            offenders.append(os.fsdecode(os.fspath(self)))
            return iter(())
        liveness.append(os.fsdecode(os.fspath(self)))
        return real_rglob(self, pattern)

    def spy_glob(self, pattern, **kw):
        if machinery_offender(self):
            offenders.append(os.fsdecode(os.fspath(self)))
            return iter(())
        return real_glob(self, pattern, **kw)

    def spy_iterdir(self):
        if machinery_offender(self):
            offenders.append(os.fsdecode(os.fspath(self)))
            return iter(())
        return real_iterdir(self)

    def spy_scandir(path=".", *a, **k):
        if isinstance(path, int):
            return real_scandir(path, *a, **k)
        if machinery_offender(path):
            offenders.append(os.fsdecode(os.fspath(path)))
            return _EmptyScandir()
        return real_scandir(path, *a, **k)

    def spy_listdir(path=".", *a, **k):
        if machinery_offender(path):
            offenders.append(os.fsdecode(os.fspath(path)))
            return []
        return real_listdir(path, *a, **k)

    monkeypatch.setattr(Path, "rglob", spy_rglob)
    monkeypatch.setattr(Path, "glob", spy_glob)
    monkeypatch.setattr(Path, "iterdir", spy_iterdir)
    monkeypatch.setattr(os, "scandir", spy_scandir)
    monkeypatch.setattr(os, "listdir", spy_listdir)
    fn = globals()["test_writes_stay_under_data_missions_and_legacy_state_is_untouched"]
    if "monkeypatch" not in inspect.signature(fn).parameters:
        pytest.fail("confinement test must take monkeypatch so HOME redirection is auto-restored")
    fn(tmp_path, monkeypatch=monkeypatch)
    assert liveness, "rglob spy never reached — pin is vacuous"
    assert offenders == [], "isolation test snapshotted the real home"


def test_runs_with_all_network_primitives_disabled(tmp_path, monkeypatch):
    def no_net(*a, **k):
        raise AssertionError("network attempted")
    for name in ("socket", "create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, no_net)
    data = make_data(tmp_path)
    out = run(data, settings(), [event()])
    assert len(out["completed"]) == 1


# ---------------------------------------------------------------- static boundaries

def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, path.name
            yield node.module or ""
            if node.module == "ruby.missions":
                yield from ("ruby.missions." + a.name for a in node.names)


def test_engine_modules_import_only_stdlib_win_io_and_each_other():
    present = {p.name for p in PKG.glob("*.py")}
    assert OWN <= present
    forbidden_std = {"socket", "ssl", "http", "urllib", "subprocess", "ftplib", "smtplib", "asyncio", "pickle",
                     "multiprocessing", "ctypes", "pwd", "getpass", "importlib"}
    allowed_ruby = {"ruby", "ruby.win_io", "ruby.missions", "ruby.missions.permissions"} | \
        {f"ruby.missions.{n[:-3]}" for n in OWN}             # permissions: ctypes boundary, test_portable_acl
    for name in sorted(OWN):
        for module in _imports(PKG / name):
            if module.startswith("ruby"):
                assert module in allowed_ruby, (name, module)
            else:
                root = module.split(".")[0]
                assert root in sys.stdlib_module_names and root not in forbidden_std, (name, module)


def test_engine_sources_name_no_hands_queue_grant_or_legacy_store():
    banned = ("ruby.hands", "ruby.acting", "ruby.issuer", "ruby.sender", "ruby.store", "ruby.prepstore",
              "ruby.anticipate", "ruby.missions.research", "ruby.missions.render", "ruby.missions.transport",
              "ruby.missions.worker", "planning_learn", "steering", "ruby.db", "prep_needs", "HERMES_HOME",
              "TODOIST", "token")
    for name in sorted(OWN):
        src = (PKG / name).read_text(encoding="utf-8")
        tree = ast.parse(src)
        consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        mods = list(_imports(PKG / name))
        for b in banned:
            assert not any(m == b or m.startswith(b + ".") for m in mods), (name, b)
        for b in ("ruby.db", "prep_needs", "HERMES_HOME", "TODOIST_API_TOKEN", "ruby-hands", "queue/"):
            assert not any(b in c for c in consts), (name, b)
        assert "os.environ" not in src and "getenv" not in src, name
        # Home-resolution vectors beyond $HOME: __import__/import_module reach
        # pwd/getpass past the import ban (importlib is also banned outright —
        # no sealed module needs it); Path.home()/expanduser() resolve home at
        # collection time, before any test can redirect HOME.
        for b in ("__import__", "import_module", "Path.home", "expanduser"):
            assert b not in src, (name, b)


def test_live_but_unsealed_modules_stay_bounded():
    # permissions.py, win_io.py and ruby/__init__.py are live during run_once
    # (store.py imports permissions, which imports win_io; artifacts.py imports
    # win_io directly; importing any ruby module executes ruby/__init__.py) but
    # sit outside OWN, so the import test above never scans them. Each gets its
    # own import ceiling over FULL dotted module names — relative imports are
    # resolved to their absolute names so a live module cannot pull an unsealed
    # sibling in invisibly — plus string bans, because ctypes is admitted for
    # the win_io calls and is exactly what could be pointed at libc getpwuid
    # and friends.
    targets = {
        (PKG / "permissions.py", "ruby.missions.permissions"): {
            "__future__", "errno", "os", "stat", "struct", "sys",
            "ctypes", "msvcrt", "ruby.win_io"},
        (PKG.parent / "win_io.py", "ruby.win_io"): {
            "__future__", "errno", "os", "stat", "time", "ctypes", "msvcrt", "fcntl"},
        # ruby/__init__.py is docstring + __version__ only; any import added
        # there must be a conscious edit to this ceiling.
        (PKG.parent / "__init__.py", "ruby"): set(),
    }
    for (path, dotted), ceiling in targets.items():
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        pkg = dotted.rsplit(".", 1)[0]
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    if node.module:
                        mods.add(node.module)
                else:
                    base = pkg
                    for _ in range(node.level - 1):
                        base = base.rsplit(".", 1)[0] if "." in base else ""
                    parts = ([node.module] if node.module else []) + [a.name for a in node.names]
                    for p in parts:
                        mods.add(f"{base}.{p}" if base else p)
        assert mods <= ceiling, (dotted, mods)
        for b in ("getpwuid", "expanduser", "Path.home", "__import__", "import_module"):
            assert b not in src, (dotted, b)


def test_ledger_files_contain_only_expected_tables():
    from ruby.missions import store
    names = {line.split("(")[0].split()[-1] for line in store.MIGRATIONS[0].split(";")
             if line.strip().startswith("CREATE TABLE")}
    assert names == {"meta", "worker_lease", "missions", "steps", "attempts", "reservations", "artifacts",
                     "transitions", "feedback", "proposals", "preferences"}
