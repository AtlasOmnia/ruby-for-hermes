"""The CLI must refuse every Hermes home before opening or writing a simulation directory.

Use synthetic account and environment homes, including aliases and missing leaves.
"""
from __future__ import annotations

import io
import os
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

pwd = pytest.importorskip("pwd", reason="The simulator CLI requires Unix account lookup")

from rubysim import cli, contract as C

T0 = datetime(2026, 12, 16, 15, 0, 0, tzinfo=timezone.utc)
SCRATCH = ("profiles", "example", "cache", "scratch", "practice")
FIRM = "/System/Volumes/Data"


def run(sim, verb: str = "init", **env) -> tuple:
    out = io.StringIO()
    code = cli.main(["--sim-dir", str(sim), verb], env={"SIM_NOW": C.time_text(T0), **env}, out=out)
    return code, out.getvalue()


def tree(root: Path) -> dict:
    out = {}
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(base) / name
            out[str(path.relative_to(root))] = "link" if path.is_symlink() else ("dir" if path.is_dir() else
                                                                                  path.read_bytes())
    return out


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A stand-in account home (``pwd`` patched), no environment homes near it, and a recorder on SimDir.open."""
    base = Path(os.path.realpath(str(tmp_path)))
    acct = base / "acct"
    acct.mkdir()
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: types.SimpleNamespace(pw_dir=str(acct)))
    opened = []
    real_open = C.SimDir.open

    def recorder(path, *, create=False):
        opened.append(str(path))
        return real_open(path, create=create)

    monkeypatch.setattr(C.SimDir, "open", recorder)
    return types.SimpleNamespace(base=base, acct=acct, opened=opened)


def case_alias(path: Path, part: str) -> Path:
    """``path`` with its LAST component named ``part`` spelled in upper case (the stand-in's own component, never
    one of the runner's scratch path above it); skip when the volume is case-sensitive."""
    parts = list(path.parts)
    i = len(parts) - 1 - parts[::-1].index(part)
    parts[i] = part.upper()
    alias = Path(*parts)
    probe = Path(*parts[:i + 1])
    if not (probe.exists() and os.path.samefile(probe, Path(*path.parts[:i + 1]))):
        pytest.skip("case-sensitive volume: no case alias")
    return alias


def firm_alias(path: Path):
    """The firmlink spelling of ``path`` when this Mac has one for its nearest existing ancestor, else None."""
    probe = path
    while not probe.exists():
        probe = probe.parent
    alias = Path(FIRM + str(probe))
    if alias.exists() and os.path.samefile(alias, probe):
        return Path(FIRM + str(path))
    return None


def assert_refused(w, paths, verbs=("init", "status"), **env) -> None:
    before = tree(w.base)
    for path in paths:
        for verb in verbs:
            code, text = run(path, verb, **env)
            assert code == 1 and "refused: sim:unsafe_dir" in text, (str(path), verb, code, text)
    assert w.opened == [], w.opened                    # refused by the CLI guard, before SimDir.open
    assert tree(w.base) == before                      # and nothing written anywhere


# ==================================================================== the account's ~/.hermes

def test_account_home_aliases_are_refused(world):
    w = world
    hermes = w.acct / ".hermes"
    (hermes / "profiles" / "other").mkdir(parents=True)
    os.symlink(w.acct, w.base / "acct-link")
    leaf = hermes / "profiles" / "other" / "sim"
    paths = [
        leaf,                                                                    # control: canonical spelling
        case_alias(leaf, ".hermes"),                                             # .HERMES (case-insensitive APFS)
        case_alias(leaf, "profiles"),
        w.base / "acct-link" / ".HERMES" / "profiles" / "other" / "sim",          # symlink plus case
        case_alias(hermes, ".hermes"),                                           # the home itself, aliased
    ]
    firm = firm_alias(leaf)
    assert firm is not None or sys.platform != "darwin"                         # macOS: the runner's tmp has one
    if firm is not None:
        paths.append(firm)                                                       # /System/Volumes/Data/...
    assert_refused(w, paths)


def test_account_home_nonexistent_leaves_and_a_missing_home_are_refused(world, monkeypatch):
    w = world
    hermes = w.acct / ".hermes"
    (hermes / "profiles").mkdir(parents=True)
    deep = hermes / "profiles" / "new" / "deeper" / "sim"                       # nonexistent intermediate dirs
    paths = [deep, case_alias(deep, ".hermes")]
    firm = firm_alias(deep)
    if firm is not None:
        paths.append(firm)
    assert_refused(w, paths)
    bare = w.base / "bare"                                                       # an account with no ~/.hermes yet
    bare.mkdir()
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: types.SimpleNamespace(pw_dir=str(bare)))
    paths = [bare / ".hermes", bare / ".HERMES", bare / ".Hermes" / "sim", bare / ".HERMES" / "profiles" / "x" / "sim"]
    firm = firm_alias(bare / ".hermes")
    if firm is not None:
        paths.append(firm)
    assert_refused(w, paths)
    assert not (bare / ".hermes").exists()


# ==================================================================== $HOME/.hermes and $HERMES_HOME

def test_environment_homes_aliases_are_refused(world, monkeypatch):
    w = world
    envhome = w.base / "envhome"
    (envhome / ".hermes" / "profiles" / "x").mkdir(parents=True)
    envhermes = w.base / "envhermes"
    (envhermes / "profiles" / "y").mkdir(parents=True)
    os.symlink(envhermes, w.base / "envhermes-link")
    monkeypatch.setenv("HOME", str(envhome))
    monkeypatch.setenv("HERMES_HOME", str(envhermes))
    home_leaf = envhome / ".hermes" / "profiles" / "x" / "sim"
    hh_leaf = envhermes / "profiles" / "y" / "sim"
    paths = [home_leaf, hh_leaf,                                                 # controls: canonical spellings
             case_alias(home_leaf, ".hermes"), case_alias(hh_leaf, "envhermes"),
             case_alias(envhermes, "envhermes"),
             w.base / "envhermes-link" / "profiles" / "y" / "sim"]
    for leaf in (home_leaf, hh_leaf):
        firm = firm_alias(leaf)
        if firm is not None:
            paths.append(firm)
    assert_refused(w, paths)


def test_environment_homes_that_do_not_exist_yet_are_refused(world, monkeypatch):
    w = world
    missing = w.base / "missing-hermes"                                          # $HERMES_HOME not created yet
    monkeypatch.setenv("HOME", str(w.base / "missing-home"))                     # nor $HOME
    monkeypatch.setenv("HERMES_HOME", str(missing))
    case_alias(w.base / "x", w.base.name)                                        # skips on a case-sensitive volume
    paths = [missing, w.base / "MISSING-HERMES", w.base / "Missing-Hermes" / "sim",
             w.base / "MISSING-HOME" / ".hermes", w.base / "missing-home" / ".HERMES" / "profiles" / "sim"]
    firm = firm_alias(missing)
    if firm is not None:
        paths.append(firm)
    assert_refused(w, paths)
    assert not missing.exists() and not (w.base / "missing-home").exists()


def test_homes_named_only_in_the_cli_env_are_refused(world, monkeypatch):
    w = world
    monkeypatch.delenv("HERMES_HOME", raising=False)
    target = w.base / "given-hermes"
    target.mkdir()
    assert_refused(w, [target / "sim"], HERMES_HOME=str(target))
    given_home = w.base / "given-home"
    (given_home / ".hermes").mkdir(parents=True)
    assert_refused(w, [given_home / ".hermes" / "sim"], HOME=str(given_home))


def test_case_aliases_of_homes_named_only_in_the_cli_env_are_refused(world, monkeypatch):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    target = world.base / "given-hermes"
    target.mkdir()
    given_home = world.base / "given-home"
    (given_home / ".hermes").mkdir(parents=True)
    assert_refused(world, [case_alias(target / "sim", "given-hermes")], HERMES_HOME=str(target))
    assert_refused(world, [case_alias(given_home / ".hermes" / "sim", ".hermes")], HOME=str(given_home))


def test_profile_scratch_descendants_are_refused(world):
    scratch = (world.acct / ".hermes").joinpath(*SCRATCH)
    work = scratch / "test"
    work.mkdir(parents=True)
    other = world.acct / ".hermes" / "profiles" / "other"
    other.mkdir()
    os.symlink(other, work / "inner-escape")
    os.symlink(work, world.base / "scratch-link")
    assert_refused(world, [scratch, work, work / "sim", work / "inner-escape" / "sim",
                           world.base / "scratch-link" / "sim"])


def test_profile_scratch_aliases_are_refused(world):
    scratch = (world.acct / ".hermes").joinpath(*SCRATCH)
    (scratch / "test").mkdir(parents=True)
    (scratch.parent / "other").mkdir()
    assert_refused(world, [case_alias(scratch, ".hermes"), case_alias(scratch / "test" / "sim", ".hermes"),
                           case_alias(scratch.parent / "other" / "sim", ".hermes"),
                           case_alias(scratch.parents[2] / "sim", scratch.parents[2].name)])


# ==================================================================== controls: no over-refusal, fail closed

def test_lookalike_names_outside_every_home_still_work(world, monkeypatch):
    w = world
    (w.acct / ".hermes").mkdir()
    envhermes = w.base / "envhermes"
    envhermes.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(envhermes))
    for path in (w.acct / ".hermes-practice", w.base / "envhermes-2" / "sim", w.base / "elsewhere" / "sim"):
        path.parent.mkdir(parents=True, exist_ok=True)
        code, text = run(path)
        assert code == 0, (str(path), text)
        assert (path / C.MARKER).is_file()


def test_an_unknown_account_home_or_an_unreadable_path_fails_closed(world, monkeypatch):
    w = world

    def gone(_uid):
        raise KeyError(_uid)

    os.symlink(w.base / "loop-b", w.base / "loop-a")
    os.symlink(w.base / "loop-a", w.base / "loop-b")
    assert_refused(w, [w.base / "loop-a" / "sim"])
    monkeypatch.setattr(pwd, "getpwuid", gone)
    assert_refused(w, [w.base / "elsewhere"])
