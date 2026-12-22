"""Synthetic exact-read confinement regression; never opens live profile data."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from ruby import sqlite_observer as observer
from observer_probe import CONFINEMENT_ONLY_ON_DARWIN, DARWIN, NOT_OBSERVED, OBSERVED, probe_command

darwin_only = pytest.mark.skipif(not DARWIN, reason=CONFINEMENT_ONLY_ON_DARWIN)
observed_only = pytest.mark.skipif(not OBSERVED, reason=NOT_OBSERVED)


@darwin_only
def test_native_private_read_network_and_write_denied(tmp_path):
    approved = tmp_path / 'approved.db'
    approved.write_bytes(b'approved')
    private = tmp_path / 'private-decoy'
    private.write_bytes(b'private')
    unrelated = tmp_path / 'unrelated.db'
    unrelated.write_bytes(b'unrelated')
    code = r'''
import ctypes, json, os, socket, sys
lib = ctypes.CDLL(None, use_errno=True)
lib.open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
results = []
for p, flags in [(sys.argv[1], os.O_RDONLY), (sys.argv[2], os.O_RDONLY),
                 (sys.argv[3], os.O_RDONLY), (sys.argv[4], os.O_WRONLY|os.O_CREAT)]:
    ctypes.set_errno(0)
    fd = lib.open(os.fsencode(p), flags, 0o600)
    results.append([fd >= 0, ctypes.get_errno()])
    if fd >= 0: os.close(fd)
s = socket.socket()
try:
    s.connect(('127.0.0.1', 9))
    results.append([True, 0])
except OSError as e:
    results.append([False, e.errno])
print(json.dumps(results))
'''
    command = probe_command(approved, code, [approved, private, unrelated, tmp_path / 'outside-write'])
    p = subprocess.run(command, capture_output=True, text=True, timeout=8)
    assert p.returncode == 0, p.stderr
    result = json.loads(p.stdout)
    assert result[0][0], result
    assert all(not ok and err in (1, 13) for ok, err in result[1:]), result
    assert not (tmp_path / 'outside-write').exists()


@observed_only
def test_symlink_input_is_not_authority(tmp_path):
    db = tmp_path / 'real.db'
    c = sqlite3.connect(db); c.execute('create table t(n)'); c.execute('insert into t values (3)'); c.commit(); c.close()
    alias = tmp_path / 'alias.db'; alias.symlink_to(db)
    linked = tmp_path / 'linked-dir'; linked.symlink_to(tmp_path, target_is_directory=True)
    control = observer.ReadOnlyConnection(db)  # positive control: the real path is readable
    try:
        assert control.execute('select n from t').fetchone()[0] == 3
    finally:
        control.close()
    for path in (alias, linked / 'real.db'):
        try:
            observer._command(path)
        except ValueError as exc:
            assert str(exc) == 'observer_symlink'
        else:
            raise AssertionError('symlink must not acquire read authority')
        try:
            observer.ReadOnlyConnection(path)
        except sqlite3.OperationalError as exc:
            assert str(exc) == 'observer_unavailable'
        else:
            raise AssertionError('symlink must not acquire read authority')


@darwin_only
def test_swap_after_issuance_is_unavailable(tmp_path):
    db = tmp_path / 'approved.db'
    c = sqlite3.connect(db); c.execute('create table t(n)'); c.close()
    command = observer._command(db)
    control = subprocess.run(command, env=observer._ENV, capture_output=True, text=True, timeout=8)
    assert (control.returncode, control.stdout, control.stderr) == (0, '{"ready":true}\n', '')  # positive control
    replacement = tmp_path / 'replacement.db'
    c = sqlite3.connect(replacement); c.execute('create table private(n)'); c.close()
    replacement.replace(db)
    p = subprocess.run(command, env=observer._ENV, capture_output=True, text=True, timeout=8)
    # The worker started and its identity check refused (not a startup abort -6 or sandbox failure 71).
    assert (p.returncode, p.stdout, p.stderr) == (1, '{"error":"read_error"}\n', '')
    reissued = subprocess.run(observer._command(db), env=observer._ENV, capture_output=True, text=True, timeout=8)
    assert (reissued.returncode, reissued.stdout) == (0, '{"ready":true}\n')


@darwin_only
def test_nested_host_remains_unavailable(tmp_path):
    db = tmp_path / 'approved.db'
    c = sqlite3.connect(db); c.execute('create table t(n)'); c.close()
    command = observer._command(db)
    outer = ['/usr/bin/sandbox-exec', '-p', '(version 1)(allow default)(deny file-write*)(deny network*)']
    p = subprocess.run(outer + command, env=observer._ENV, capture_output=True, text=True, timeout=8)
    assert p.returncode != 0
    assert 'sandbox_apply' in p.stderr and 'Operation not permitted' in p.stderr


@observed_only
def test_command_alone_does_not_grant_audit_authority(tmp_path):
    db = tmp_path / 'approved.db'; db.write_bytes(b'synthetic')
    command = observer._command(db)
    assert not observer.allows_audit_spawn((command[0], command, None, observer._ENV))

