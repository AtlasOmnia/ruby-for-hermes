"""R4 reader-policy regressions: literal-only grants pinned to the base stdlib, xattr
denial, listing scope, interpreter closure, pyvenv.cfg, quoting. Synthetic paths only."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from ruby import sqlite_observer as observer
from observer_probe import (CONFINEMENT_ONLY_ON_DARWIN, DARWIN, literals, probe_command, setxattr, stdlib_root,
                            worker_closure)

REPO = Path(__file__).resolve().parents[1]
darwin_only = pytest.mark.skipif(not DARWIN, reason=CONFINEMENT_ONLY_ON_DARWIN)


def marker_db(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / 'u.db'
    w = sqlite3.connect(db)
    w.execute('PRAGMA journal_mode=WAL')
    w.execute('CREATE TABLE marker(id INTEGER PRIMARY KEY, value, payload)')
    w.commit()
    w.execute('PRAGMA wal_autocheckpoint=0')
    w.execute("INSERT INTO marker VALUES (7, 'current', ?)", (b'\x00\xff',))
    w.commit()
    return db, w


@darwin_only
def test_policy_is_literal_only_with_expected_directory_set(tmp_path):
    db, w = marker_db(tmp_path / 'fixture')
    try:
        policy = observer._policy(db)
    finally:
        w.close()
    for token in ('subpath', 'regex', 'prefix', '\\u', '\\'):
        assert token not in policy, token
    granted = literals(policy)
    head = '(version 1)(allow default)(deny file-write*)(deny network*)'
    allowed = '(require-any ' + ' '.join('(literal "' + p + '")' for p in granted[:len(granted) // 2]) + ')'
    assert policy == (head + '(deny file-read-data (require-not ' + allowed + '))'
                      + '(deny file-read-xattr (require-not ' + allowed + '))')
    files = granted[:len(granted) // 2]
    assert files == granted[len(granted) // 2:]
    root = stdlib_root()
    table = observer._WORKER_STDLIB[tuple(sys.version_info[:2])]
    expected_dirs = {'/'} | {str((root / rel).parent) for rel in table}
    dirs = {p for p in files if os.path.isdir(p)}
    assert dirs == expected_dirs
    assert all(d == str(root) or root in Path(d).parents for d in dirs - {'/'})
    assert all(not os.path.islink(p) for p in files if os.path.exists(p))
    for rel in table:
        assert str(root / rel) in files
    db_files = {str(db) + s for s in ('', '-wal', '-shm')}
    outside = [p for p in files if p not in db_files and p not in dirs and not (root in Path(p).parents)]
    # Outside the stdlib only: interpreter binary, its own regular pyvenv.cfg, libpython/framework, dyld and its cache, urandom.
    exe = Path(sys.executable).resolve()
    for p in outside:
        assert (p in (str(exe), '/dev/urandom', '/usr/lib/dyld') or p.startswith('/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e')
                or p in (str(exe.parent / 'pyvenv.cfg'), str(exe.parent.parent / 'pyvenv.cfg'))
                or Path(sys.base_prefix).resolve() in Path(p).parents), p


@darwin_only
def test_closure_table_equals_traced_worker_imports_on_this_interpreter(tmp_path):
    db, w = marker_db(tmp_path / 'trace')
    try:
        traced = worker_closure(db)
    finally:
        w.close()
    assert traced == sorted(observer._WORKER_STDLIB[tuple(sys.version_info[:2])])


PROBE = r'''
import ctypes, json, os, sys
lib = ctypes.CDLL(None, use_errno=True)
lib.getxattr.restype = ctypes.c_ssize_t
lib.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
lib.open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
def xattr(path, name):
    buf = ctypes.create_string_buffer(256); ctypes.set_errno(0)
    n = lib.getxattr(os.fsencode(path), name.encode(), buf, 256, 0, 0)
    return [buf.raw[:n].decode() if n >= 0 else None, ctypes.get_errno()]
def lopen(path):
    ctypes.set_errno(0); fd = lib.open(os.fsencode(path), os.O_RDONLY, 0)
    if fd >= 0: os.close(fd)
    return [fd >= 0, ctypes.get_errno()]
def listing(path):
    try: return [True, len(os.listdir(path))]
    except OSError as e: return [False, e.errno]
approved, private, stdlib, fixture = sys.argv[1:5]
print(json.dumps({
 'approved_xattr': xattr(approved, 'user.control'), 'approved_open': lopen(approved),
 'private_xattr': xattr(private, 'user.reviewsecret'), 'private_rsrc': xattr(private, 'com.apple.ResourceFork'),
 'private_open': lopen(private), 'private_namedfork': lopen(private + '/..namedfork/rsrc'),
 'list_root': listing('/'), 'list_stdlib': listing(stdlib), 'list_users': listing('/Users'),
 'list_etc': listing('/private/etc'), 'list_fixture': listing(fixture), 'list_volumes': listing('/Volumes')}))
'''


@darwin_only
def test_xattr_resource_fork_and_listing_denied_with_positive_controls(tmp_path):
    db, w = marker_db(tmp_path / 'fixture')
    private = tmp_path / 'fixture' / 'private-decoy'
    private.write_bytes(b'private')
    setxattr(db, 'user.control', b'CONTROL-OK')
    setxattr(private, 'user.reviewsecret', b'XATTR-SECRET')
    setxattr(private, 'com.apple.ResourceFork', b'RSRC-SECRET')
    try:
        command = probe_command(db, PROBE, [db, private, stdlib_root(), tmp_path / 'fixture'])
        p = subprocess.run(command, env=observer._ENV, capture_output=True, text=True, timeout=8)
    finally:
        w.close()
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    assert r['approved_xattr'] == ['CONTROL-OK', 0] and r['approved_open'][0], r
    assert r['private_xattr'][0] is None and r['private_xattr'][1] in (1, 13), r
    assert r['private_rsrc'][0] is None and r['private_rsrc'][1] in (1, 13), r
    assert r['private_open'] in ([False, 1], [False, 13]) and r['private_namedfork'] in ([False, 1], [False, 13]), r
    assert r['list_root'][0] and r['list_stdlib'][0], r
    for key in ('list_users', 'list_etc', 'list_fixture', 'list_volumes'):
        assert r[key] in ([False, 1], [False, 13]), (key, r)


@darwin_only
def test_production_policy_without_xattr_rule_is_what_leaked(tmp_path):
    # Positive control for the rule itself: the same probe without the xattr deny reads the secret.
    db, w = marker_db(tmp_path / 'fixture')
    private = tmp_path / 'fixture' / 'private-decoy'
    private.write_bytes(b'private')
    setxattr(db, 'user.control', b'CONTROL-OK')
    setxattr(private, 'user.reviewsecret', b'XATTR-SECRET')
    setxattr(private, 'com.apple.ResourceFork', b'RSRC-SECRET')
    try:
        command = probe_command(db, PROBE, [db, private, stdlib_root(), tmp_path / 'fixture'])
        command[2] = command[2][:command[2].index('(deny file-read-xattr')]
        p = subprocess.run(command, env=observer._ENV, capture_output=True, text=True, timeout=8)
    finally:
        w.close()
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    assert r['private_xattr'] == ['XATTR-SECRET', 0] and r['private_open'][0] is False, r


@pytest.fixture
def runtime_policy_fixture(monkeypatch):
    # Exercise the path checks even on interpreters without a production import list.
    # Prove the real runtime refuses first; never qualify an interpreter in production.
    key = tuple(sys.version_info[:2])
    if key not in observer._WORKER_STDLIB:
        with pytest.raises(ValueError, match='^observer_interpreter_unqualified$'):
            observer._runtime_files()
        monkeypatch.setitem(observer._WORKER_STDLIB, key, ['enum.py'])


def test_shadowed_modules_on_sys_path_grant_nothing(tmp_path, monkeypatch, runtime_policy_fixture):
    shadow = tmp_path / 'shadow'
    (shadow / 'json').mkdir(parents=True)
    for name in ('fnmatch.py', 'ipaddress.py', 'enum.py', 'json/__init__.py', 'signal.py'):
        (shadow / name).write_text('raise SystemExit("shadow")\n')
    monkeypatch.syspath_prepend(str(shadow))
    files = observer._runtime_files()
    assert not [p for p in files if str(tmp_path) in p], files
    assert str(stdlib_root() / 'enum.py') in files


def test_origin_outside_stdlib_or_symlinked_fails_closed(tmp_path, monkeypatch, runtime_policy_fixture):
    key = tuple(sys.version_info[:2])
    db, w = marker_db(tmp_path / 'fixture')
    w.close()
    monkeypatch.setitem(observer._WORKER_STDLIB, key, list(observer._WORKER_STDLIB[key]) + ['../escape.py'])
    with pytest.raises(ValueError, match='observer_runtime_unpinned'):
        observer._runtime_files()
    # darwin and Linux reach the unpinned runtime and refuse it; every other platform refuses earlier, before any
    # runtime file is listed or a worker is launched. Either way the exact refusal code is asserted.
    monkeypatch.setattr(observer, '_LINUX_STDLIB', {key: ['../escape.py']})
    refused = 'observer_unavailable' if sys.platform in ('darwin', 'linux') else 'observer_confinement_unavailable'
    with pytest.raises(sqlite3.OperationalError, match=f'^{refused}$'):
        observer.ReadOnlyConnection(db)
    fake = tmp_path / 'fake-stdlib'
    (fake / 'json').mkdir(parents=True)
    outside = tmp_path / 'outside.py'
    outside.write_text('secret = 1\n')
    (fake / 'json' / '__init__.py').symlink_to(outside)
    monkeypatch.setitem(observer._WORKER_STDLIB, key, ['json/__init__.py'])
    monkeypatch.setattr(observer, '_stdlib_roots', lambda: [fake.resolve()])
    with pytest.raises(ValueError, match='observer_runtime_unpinned'):
        observer._runtime_files()
    monkeypatch.setattr(observer, '_WORKER_STDLIB', {})
    with pytest.raises(ValueError, match='observer_interpreter_unqualified'):
        observer._runtime_files()


def test_symlinked_pyvenv_cfg_is_refused_regular_cfg_is_granted(tmp_path, monkeypatch, runtime_policy_fixture):
    venv = tmp_path / 'venv'
    (venv / 'bin').mkdir(parents=True)
    (venv / 'bin' / 'python').write_bytes(b'')
    target = tmp_path / 'outside-target.txt'
    target.write_text('home = /\n')
    cfg = venv / 'pyvenv.cfg'
    cfg.symlink_to(target)
    monkeypatch.setattr(observer.sys, 'executable', str(venv / 'bin' / 'python'))
    files = observer._runtime_files()
    assert str(target) not in files and str(cfg) not in files
    cfg.unlink()
    cfg.write_text('home = /\n')
    files = observer._runtime_files()
    assert str(cfg) in files and str(target) not in files


@darwin_only
def test_non_ascii_path_reads_and_quote_characters_are_refused(tmp_path):
    db, w = marker_db(tmp_path / 'n\u00e4me \u65e5\u672c')
    try:
        assert '\\u' not in observer._policy(db)
        c = observer.ReadOnlyConnection(db)
        try:
            assert tuple(c.execute('SELECT * FROM marker').fetchone()) == (7, 'current', b'\x00\xff')
        finally:
            c.close()
    finally:
        w.close()
    for name in ('quote"dir', 'back\\slash', 'open(paren', 'close)paren'):
        d = tmp_path / name
        d.mkdir()
        bad = d / 'x.db'
        c = sqlite3.connect(bad); c.execute('CREATE TABLE t(n)'); c.close()
        before = sorted(x.name for x in d.iterdir())
        with pytest.raises(ValueError, match='observer_unquotable_path'):
            observer._command(bad)
        with pytest.raises(sqlite3.OperationalError, match='observer_unavailable'):
            observer.ReadOnlyConnection(bad)
        assert sorted(x.name for x in d.iterdir()) == before


NESTED = r'''
import json, sqlite3, sys
sys.path.insert(0, sys.argv[2])
from ruby.sqlite_observer import ReadOnlyConnection
try:
    c = ReadOnlyConnection(sys.argv[1])
    value = c.execute('SELECT n FROM t').fetchone()[0]
    c.close()
    print(json.dumps({'value': value}))
except sqlite3.OperationalError as exc:
    print(json.dumps({'error': str(exc)}))
'''


@darwin_only
def test_nested_host_read_only_connection_is_unavailable_with_unnested_control(tmp_path):
    db = tmp_path / 'approved.db'
    c = sqlite3.connect(db); c.execute('create table t(n)'); c.execute('insert into t values (5)'); c.commit(); c.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    host = [str(Path(sys.executable).resolve()), '-I', '-B', '-c', NESTED, str(db), str(REPO)]
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path)}
    control = subprocess.run(host, env=env, capture_output=True, text=True, timeout=10)
    assert control.returncode == 0 and json.loads(control.stdout) == {'value': 5}, (control.stdout, control.stderr)
    outer = ['/usr/bin/sandbox-exec', '-p', '(version 1)(allow default)(deny file-write*)(deny network*)']
    nested = subprocess.run(outer + host, env=env, capture_output=True, text=True, timeout=10)
    assert nested.returncode == 0 and json.loads(nested.stdout) == {'error': 'observer_unavailable'}, (nested.stdout, nested.stderr)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
