"""Exact production audit plus native-IO confinement, synthetic inputs only."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from ruby import sqlite_observer
from observer_probe import CONFINEMENT_ONLY_ON_DARWIN, DARWIN, NOT_OBSERVED, OBSERVED, probe_command

darwin_only = pytest.mark.skipif(not DARWIN, reason=CONFINEMENT_ONLY_ON_DARWIN)
observed_only = pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)

CODE = r'''
import json, sqlite3, sys
from pathlib import Path
from unittest.mock import patch
from ruby.runtime_status import open_readonly, _read_only_audit
from ruby.sqlite_observer import _command, _ENV
root = Path(sys.argv[1]); db = root / 'audit.db'
w = sqlite3.connect(db)
w.execute('PRAGMA journal_mode=WAL'); w.execute('CREATE TABLE t(n)')
w.execute('INSERT INTO t VALUES (42)'); w.commit()
shm = Path(str(db) + '-shm'); original = Path.is_file; steps = []
def exists(p):
    answer = original(p)
    if sys.argv[2] == 'race' and p == shm and answer and not steps:
        w.close(); steps.append(sorted(x.name for x in root.iterdir()))
    return answer
sys.addaudithook(_read_only_audit)
c = None; value = None; error = None
with patch.object(Path, 'is_file', exists):
    try:
        c = open_readonly(db)
        value = c.execute('SELECT n FROM t').fetchone()[0]
    except sqlite3.OperationalError:
        error = 'unavailable'
if c is not None: c.close()
observed = sorted(x.name for x in root.iterdir())
import subprocess
refused = 0
commands = [['/usr/bin/true'], _command(db)]
commands[1][2] = '(version 1)(allow default)'  # any changed argument, on either platform
for command in commands:
    try:
        subprocess.run(command, env=dict(_ENV), timeout=2)
    except PermissionError:
        refused += 1
print(json.dumps({'value': value, 'error': error, 'steps': steps, 'observed': observed, 'refused': refused}))
w.close()
'''


@observed_only
def test_exact_audit_allows_only_fenced_worker_and_preserves_race(tmp_path):
    for mode in ['stable', 'race']:
        root = tmp_path / mode
        root.mkdir()
        env = {'HOME': str(root), 'TMPDIR': str(root), 'PATH': '/usr/bin:/bin',
               'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
        p = subprocess.run([sys.executable, '-B', '-c', CODE, str(root), mode], env=env,
                           capture_output=True, text=True, timeout=10)
        assert p.returncode == 0, p.stderr
        receipt = json.loads(p.stdout)
        assert receipt['refused'] == 2, receipt
        if mode == 'stable':
            assert receipt['value'] == 42 and receipt['error'] is None, receipt
        else:
            assert receipt['steps'] and receipt['observed'] == receipt['steps'][0], receipt


@darwin_only
def test_policy_denies_native_open_and_create_not_just_python_auditing(tmp_path):
    db = tmp_path / 'native.db'
    db.write_bytes(b'original')
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    # libc calls have no Python open audit event. This proves the kernel policy
    # used in the production worker, independently of Python/SQL authorizers.
    code = r'''
import ctypes, json, os, sys
lib = ctypes.CDLL(None, use_errno=True)
lib.open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
results = []
for path, flags in [(sys.argv[1], os.O_RDWR), (sys.argv[1]+'-shm', os.O_RDWR|os.O_CREAT)]:
    fd = lib.open(os.fsencode(path), flags, 0o600)
    results.append([fd, ctypes.get_errno()])
    if fd >= 0: os.close(fd)
print(json.dumps(results))
'''
    cmd = probe_command(db, code, [db])
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    assert p.returncode == 0, p.stderr
    assert all(fd == -1 and err in (1, 13) for fd, err in json.loads(p.stdout)), p.stdout
    assert sorted(p.name for p in tmp_path.iterdir()) == ['native.db']
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_unsupported_confinement_fails_closed(tmp_path, monkeypatch):
    db = tmp_path / 'x.db'
    c = sqlite3.connect(db); c.execute('CREATE TABLE t(n)'); c.close()
    before = db.read_bytes()
    monkeypatch.setattr(sqlite_observer.sys, 'platform', 'unsupported')
    try:
        sqlite_observer.ReadOnlyConnection(db)
    except sqlite3.OperationalError as exc:
        assert str(exc) == 'observer_confinement_unavailable'
    else:
        raise AssertionError('unfenced fallback must not exist')
    assert db.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ['x.db']
