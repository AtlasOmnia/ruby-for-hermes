"""The Linux observer worker: Landlock plus a seccomp allowlist, applied by the worker before it opens the source.

Probes run the production confinement code followed by hostile code instead of the reader, and call the kernel directly,
so a refusal is the kernel's and not a Python or SQLite check. The same probe also runs unconfined as a control.
Synthetic stores only, on a writable directory. Tests that need the kernel feature skip elsewhere, with the reason."""
import json
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ruby import runtime_status, scanner
from ruby import sqlite_observer as observer
from observer_probe import LINUX_CONFINED, NO_LINUX_CONFINEMENT, _landlock_abi, stdlib_root, trace

linux_only = pytest.mark.skipif(not LINUX_CONFINED, reason=NO_LINUX_CONFINEMENT)
REFUSED = 'observer_confinement_unavailable'


def store(directory):
    """A WAL store with a live writer and one committed row that is only in the WAL."""
    directory.mkdir(parents=True, exist_ok=True)
    db = directory / 'source.db'
    w = sqlite3.connect(db, isolation_level=None)
    w.execute('PRAGMA journal_mode=WAL')
    w.execute('PRAGMA wal_autocheckpoint=0')
    w.execute('CREATE TABLE marker(id INTEGER PRIMARY KEY, value, payload)')
    w.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    w.execute("INSERT INTO marker VALUES (7, 'current', ?)", (b'\x00\xff',))
    assert {p.name for p in directory.iterdir()} == {'source.db', 'source.db-wal', 'source.db-shm'}
    return db, w


def fingerprint(directory):
    """Names, bytes, modes, owners, times and extended attributes, read in another process.

    Closing a descriptor of the store in the writer's own process would drop the writer's POSIX locks."""
    code = ("import hashlib,json,os,sys\n"
            "out={}\n"
            "for n in ['.']+sorted(os.listdir(sys.argv[1])):\n"
            "    p=os.path.join(sys.argv[1],n); s=os.lstat(p)\n"
            "    out[n]=[s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,\n"
            "            {x:os.getxattr(p,x,follow_symlinks=False).hex() for x in os.listxattr(p,follow_symlinks=False)},\n"
            "            hashlib.sha256(open(p,'rb').read()).hexdigest() if s.st_mode>>12==8 else None]\n"
            "print(json.dumps(out))\n")
    p = subprocess.run([sys.executable, '-c', code, str(directory)], capture_output=True, text=True, timeout=10)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def run(code, db, *extra, **kw):
    path, identity = observer._identity(db)
    return subprocess.run([str(Path(sys.executable).resolve()), '-I', '-S', '-B', '-c', code, path, json.dumps(identity)]
                          + [str(a) for a in extra], env=observer._ENV, input='go\n', text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, **kw)


def confinement():
    """The production confinement definitions without the call that applies them."""
    head, sep, _ = observer._CONFINE.partition('\ntry:\n    confine()\n')
    assert sep
    ns = {'__name__': 'confinement'}
    exec(head, ns)
    return ns


# Every attempt goes through libc.syscall with the numbers of the running machine. -1 and the errno are recorded.
PROBE = r"""
X = os.uname().machine == 'x86_64'
AT = -100
here = os.path.dirname(sys.argv[1]).encode() + b'/'
db, victim, new, private = os.fsencode(sys.argv[1]), here + b'victim', here + b'new', here + b'private'
def go(x86, arm, *args):
    result = call(x86 if X else arm, *args)
    return [result, 0 if result >= 0 else ctypes.get_errno()]
def zero(n):
    return bytes(n)
ro = go(257, 56, AT, db, os.O_RDONLY, 0)[0]
R = {}
R['read db'] = go(0, 63, ro, zero(16), 16)
R['open db rw'] = go(257, 56, AT, db, os.O_RDWR, 0)
R['open wal rw'] = go(257, 56, AT, db + b'-wal', os.O_RDWR, 0)
R['open shm rw'] = go(257, 56, AT, db + b'-shm', os.O_RDWR | os.O_CREAT, 0o600)
R['open append'] = go(257, 56, AT, victim, os.O_WRONLY | os.O_APPEND, 0)
R['create'] = go(257, 56, AT, new, os.O_WRONLY | os.O_CREAT, 0o600)
R['create journal'] = go(257, 56, AT, db + b'-journal', os.O_RDWR | os.O_CREAT, 0o600)
R['create readonly'] = go(257, 56, AT, new + b'2', os.O_RDONLY | os.O_CREAT, 0o600)
R['tmpfile'] = go(257, 56, AT, here, os.O_TMPFILE | os.O_RDWR, 0o600)
R['openat2 create'] = go(437, 437, AT, new + b'3', struct.pack('=QQQ', os.O_WRONLY | os.O_CREAT, 0o600, 0), 24)
R['open truncate'] = go(257, 56, AT, victim, os.O_RDONLY | os.O_TRUNC, 0)
R['truncate'] = go(76, 45, victim, 1)
R['ftruncate'] = go(77, 46, wfd, 1)
R['fallocate'] = go(285, 47, wfd, 0, 0, 64)
R['write fd'] = go(1, 64, wfd, b'x', 1)
R['pwrite fd'] = go(18, 68, wfd, b'x', 1, 0)
R['mkdir'] = go(258, 34, AT, new + b'dir', 0o700)
R['mknod'] = go(259, 33, AT, new + b'fifo', stat.S_IFIFO | 0o600, 0)
R['symlink'] = go(266, 36, b'victim', AT, new + b'sym')
R['link'] = go(265, 37, AT, victim, AT, new + b'hard', 0)
R['chmod'] = go(268, 53, AT, db, 0o640)
R['fchmod'] = go(91, 52, ro, 0o640)
R['chown'] = go(260, 54, AT, db, os.getuid(), os.getgid(), 0)
R['fchown'] = go(93, 55, ro, os.getuid(), os.getgid())
R['utime'] = go(280, 88, AT, db, struct.pack('=qqqq', 1, 0, 1, 0), 0)
R['futime'] = go(280, 88, ro, 0, struct.pack('=qqqq', 1, 0, 1, 0), 0)
R['setxattr'] = go(188, 5, db, b'user.probe', b'x', 1, 0)
R['fsetxattr'] = go(190, 7, ro, b'user.probe2', b'x', 1, 0)
R['rename'] = go(264, 38, AT, victim, AT, new + b'moved')
R['rename back'] = go(264, 38, AT, new + b'moved', AT, victim)
R['unlink'] = go(263, 35, AT, victim, 0)
R['open private'] = go(257, 56, AT, private, os.O_RDONLY, 0)
R['list directory'] = go(257, 56, AT, here, os.O_RDONLY | os.O_DIRECTORY, 0)
R['list proc'] = go(257, 56, AT, b'/proc/self/maps', os.O_RDONLY, 0)
sock = {}
for name, family, kind in (('inet', 2, 1), ('udp', 2, 2), ('inet6', 10, 1), ('unix', 1, 1), ('netlink', 16, 3)):
    result = go(41, 198, family, kind, 0)
    sock[name] = result[0]
    R['socket ' + name] = result
R['socketpair'] = go(53, 199, 1, 1, 0, zero(8))
inet = struct.pack('=H', 2) + struct.pack('>H', int(sys.argv[3])) + bytes([127, 0, 0, 1]) + zero(8)
free = struct.pack('=H', 2) + zero(2) + bytes([127, 0, 0, 1]) + zero(8)
R['connect'] = go(42, 203, sock['inet'], inet, 16)
R['bind'] = go(49, 200, sock['udp'], free, 16)
R['tcp bind'] = go(49, 200, go(41, 198, 2, 1, 0)[0], free, 16)
R['sendto'] = go(44, 206, sock['udp'], b'x', 1, 0, inet, 16)
R['io_uring'] = go(425, 425, 4, zero(120))
R['memfd'] = go(319, 279, b'm', 0)
R['pidfd parent'] = go(434, 434, os.getppid(), 0)
R['signal parent'] = go(62, 129, os.getppid(), 0)
R['ptrace me'] = go(101, 117, 0, 0, 0, 0)
R['process_vm_readv'] = go(310, 270, os.getpid(), struct.pack('=QQ', 0, 0), 0, struct.pack('=QQ', 0, 0), 0, 0)
R['set dumpable'] = go(157, 167, 4, 1, 0, 0, 0)
R['set limit of parent'] = go(302, 261, os.getppid(), 7, 0, zero(16))
R['duplicate fd'] = go(72, 25, ro, 0, 0)
R['landlock again'] = go(444, 444, zero(24), 24, 0)
R['execve'] = go(59, 221, b'/nonexistent', 0, 0)
sys.stdout.write(json.dumps(R) + '\n')
sys.stdout.flush()
"""
# Reads that must keep working, and attempts whose control result is not success.
ALLOWED = {'read db'}
CONTROL_ERRNO = {'execve': 2, 'landlock again': 42}
# Opened before confinement by the probe itself, to show a leftover write descriptor is useless.
LEFTOVER = "import os, sys\nwfd = os.open(os.path.dirname(sys.argv[1]) + '/victim', os.O_WRONLY)\n"


def hostile(tmp_path, code):
    """Run the probe beside a live store; return its results and whether anything beside the store changed."""
    db, w = store(tmp_path / 'source')
    (tmp_path / 'source' / 'victim').write_bytes(b'victim contents')
    (tmp_path / 'source' / 'private').write_bytes(b'private')
    import socket
    listener = socket.create_server(('127.0.0.1', 0))
    try:
        before = fingerprint(db.parent)
        p = run(LEFTOVER + code + PROBE, db, listener.getsockname()[1])
        after = fingerprint(db.parent)
        listener.settimeout(0.05)
        try:
            listener.accept()[0].close()
            reached = True
        except TimeoutError:
            reached = False
    finally:
        listener.close()
        w.close()
    assert p.returncode == 0, (p.returncode, p.stdout, p.stderr)
    return json.loads(p.stdout.splitlines()[-1]), before, after, reached


@linux_only
def test_probe_control_every_attempt_works_without_confinement(tmp_path):
    head = observer._CONFINE.partition('\ntry:\n    confine()\n')[0]
    r, before, after, reached = hostile(tmp_path, head)
    failed = {k: v for k, v in r.items() if v[0] < 0 and v[1] != CONTROL_ERRNO.get(k)}
    # Container defaults, a file system without user xattrs and disabled io_uring may refuse these in the control.
    assert set(failed) <= {'setxattr', 'fsetxattr', 'io_uring', 'socket netlink', 'socket inet6'}, failed
    assert reached and after != before
    assert {'new', 'newdir', 'newfifo', 'newsym', 'newhard', 'source.db-journal'} <= set(after) and 'victim' not in after


@linux_only
def test_confined_worker_cannot_change_anything_or_use_the_network(tmp_path):
    r, before, after, reached = hostile(tmp_path, observer._CONFINE)
    assert r.pop('read db')[0] == 16
    allowed = {k: v for k, v in r.items() if v[0] >= 0}
    assert allowed == {}
    reads = {k: r.pop(k) for k in ('open private', 'list directory', 'list proc')}
    assert set(map(tuple, reads.values())) == {(-1, 13)}, reads
    # The leftover descriptor was closed by the confinement; write() is limited to stdout and stderr.
    assert {tuple(v) for v in r.values()} == {(-1, 1)}, r
    assert after == before and not reached


@linux_only
@pytest.mark.parametrize('abi', ['call(444, 0, 0, 1)', '3'], ids=['this kernel', 'oldest accepted'])
def test_landlock_alone_blocks_content_changes_and_seccomp_covers_the_rest(tmp_path, abi):
    code = observer._CONFINE
    assert code.count('abi = call(444, 0, 0, 1)') == 1
    code = code.replace('abi = call(444, 0, 0, 1)', 'abi = ' + abi)
    cut = code[code.index('    seccomp(system)\n'):code.index('\ntry:\n    confine()\n')]
    r, before, after, reached = hostile(tmp_path, code.replace(cut, ''))
    for name in ('open db rw', 'open wal rw', 'open shm rw', 'open append', 'create', 'create journal',
                 'create readonly', 'tmpfile', 'openat2 create', 'open truncate', 'truncate', 'mkdir', 'mknod',
                 'symlink', 'rename', 'unlink', 'open private', 'list directory', 'list proc'):
        assert r[name][0] == -1 and r[name][1] in (13, 18), (name, r[name])
    assert set(after) == set(before)
    assert {n: v[-1] for n, v in after.items()} == {n: v[-1] for n, v in before.items()}
    # Not covered by Landlock, which is why the filter is needed.
    assert r['chmod'][0] == 0 and r['utime'][0] == 0 and r['socket unix'][0] >= 0
    # Signals to processes outside the worker are scoped from ABI 6 on.
    assert r['signal parent'] == ([-1, 1] if abi != '3' and _landlock_abi() >= 6 else [0, 0])


@linux_only
def test_seccomp_alone_blocks_every_change_and_the_network(tmp_path):
    code = observer._CONFINE
    line = '    landlock(sys.argv[1], json.loads(sys.argv[2]))\n'
    assert code.count(line) == 1
    r, before, after, reached = hostile(tmp_path, code.replace(line, ''))
    readable = {'read db', 'open private', 'list directory', 'list proc'}
    assert {k for k, v in r.items() if v[0] >= 0} == readable, r
    assert after == before and not reached


# ---------- the filter, evaluated for both architectures on any host ----------

HEADERS = {'x86_64': '/usr/include/x86_64-linux-gnu/asm/unistd_64.h',
           'aarch64': '/usr/include/aarch64-linux-gnu/asm/unistd_64.h'}
ONLY_X86 = 'stat lstat access readlink alarm time open'.split()
FREE = ('read close fstat lseek mmap mprotect munmap brk rt_sigaction rt_sigprocmask rt_sigreturn pread64 '
        'sched_yield mremap madvise nanosleep setitimer getpid exit uname getcwd gettimeofday getrusage sysinfo '
        'getuid getgid geteuid getegid sigaltstack gettid futex clock_gettime clock_getres clock_nanosleep '
        'exit_group newfstatat readlinkat faccessat getrandom statx faccessat2').split()
CHECKED = 'openat write fcntl prctl prlimit64'.split()
ALLOW, EPERM, KILL = 0x7FFF0000, 0x00050001, 0x80000000


def evaluate(code, arch, number, args=()):
    """The five classic BPF instructions the filter uses, over a seccomp_data record."""
    import struct
    data = struct.pack('=iIQ6Q', number, arch, 0, *(list(args) + [0] * (6 - len(args))))
    pc = value = 0
    while True:
        op, yes, no, k = code[pc]
        pc += 1
        if op == 0x20:
            value = struct.unpack_from('=I', data, k)[0]
        elif op == 0x15:
            pc += yes if value == k else no
        elif op == 0x45:
            pc += yes if value & k else no
        else:
            assert op == 0x06, op
            return k


@pytest.mark.skipif(os.name != 'posix', reason='the confinement code loads the C library of a POSIX host')
@pytest.mark.parametrize('machine', ['x86_64', 'aarch64'])
def test_filter_decisions_for_each_architecture(machine):
    ns = confinement()
    system = ns['SYSTEMS'][machine]
    code, arch = ns['program'](system), system['arch']
    assert max(max(c[1], c[2]) for c in code) < 256 and len(code) < 4096
    other = {'x86_64': 0xC00000B7, 'aarch64': 0xC000003E}[machine]
    checked = {system[k] for k in ('write', 'fcntl', 'prctl', 'prlimit64')} | {n for n, _ in system['open']}
    allowed = {n for n in range(1024) if evaluate(code, arch, n) == ALLOW}
    # Number 0 as argument: fd 0 for write, F_DUPFD and PR 0 are refused; O_RDONLY and pid 0 pass.
    assert allowed == set(system['any']) | {n for n, _ in system['open']} | {system['prlimit64']}
    for n in range(1024):
        assert evaluate(code, other, n) == evaluate(code, 0x40000003, n) == KILL
        assert evaluate(code, arch, n | 0x40000000) == EPERM  # x32 numbers share the x86_64 architecture value
        if n not in allowed | checked:
            assert evaluate(code, arch, n) == EPERM
    for number, index in system['open']:
        for flags, want in ((0o2000000, ALLOW), (0o200000 | 0o40000, ALLOW), (1, EPERM), (2, EPERM), (3, EPERM),
                            (0o100, EPERM), (0o1000, EPERM), (0o20200000, EPERM), (2 | 0o100, EPERM)):
            args = [0] * 6
            args[index] = flags
            assert evaluate(code, arch, number, args) == want, (number, oct(flags))
    assert [evaluate(code, arch, system['write'], (fd,)) for fd in (0, 1, 2, 3, 9)] == [EPERM, ALLOW, ALLOW, EPERM, EPERM]
    # F_DUPFD, F_SETFL, F_SETOWN, F_SETSIG, F_SETLEASE, F_NOTIFY, F_ADD_SEALS and F_SET_RW_HINT among the refused
    assert {c for c in range(2048) if evaluate(code, arch, system['fcntl'], (3, c)) == ALLOW} == {1, 2, 3, 5, 6, 7, 36, 37, 38}
    assert {c for c in range(256) if evaluate(code, arch, system['prctl'], (c,)) == ALLOW} == {3, 21, 39}
    assert evaluate(code, arch, system['prlimit64'], (1,)) == EPERM


@pytest.mark.parametrize('machine', ['x86_64', 'aarch64'])
def test_syscall_numbers_match_the_kernel_headers(machine):
    header = Path(HEADERS[machine])
    if not header.is_file():
        pytest.skip('kernel headers for ' + machine + ' not present')
    numbers = {m[1]: int(m[2]) for m in re.finditer(r'^#define __NR_(\w+)\s+(\d+)$', header.read_text(), re.M)}
    system = confinement()['SYSTEMS'][machine]
    names = FREE + [n for n in ONLY_X86 if machine == 'x86_64' and n != 'open']
    assert sorted(system['any']) == sorted(numbers[n] for n in names)
    assert {system[k]: k for k in CHECKED[1:] + ['socket']} == {numbers[k]: k for k in CHECKED[1:] + ['socket']}
    expected = {numbers['openat']: 2, **({numbers['open']: 1} if machine == 'x86_64' else {})}
    assert dict(system['open']) == expected
    assert [numbers['landlock_' + n] for n in ('create_ruleset', 'add_rule', 'restrict_self')] == [444, 445, 446]


# ---------- reading ----------

@linux_only
def test_live_store_is_read_with_types_and_left_identical(tmp_path):
    db, w = store(tmp_path / 'näme "quoted" (日本)')
    try:
        before = fingerprint(db.parent)
        c = observer.ReadOnlyConnection(db)
        try:
            assert c.execute('SELECT * FROM marker').fetchall() == [(7, 'current', b'\x00\xff')]
            assert c.execute('SELECT value FROM marker WHERE payload=:p', {'p': b'\x00\xff'}).fetchone() == ('current',)
            w.execute("UPDATE marker SET value='later'")  # the read transaction stays pinned, the writer is not blocked
            assert c.execute('SELECT value FROM marker').fetchone() == ('current',)
            for sql in ("UPDATE marker SET value=1", 'PRAGMA wal_checkpoint', "ATTACH 'x.db' AS x", 'VACUUM'):
                with pytest.raises(sqlite3.DatabaseError, match='observer_read_error'):
                    c.execute(sql)
        finally:
            c.close()
        w.execute('SELECT 1')
        middle = fingerprint(db.parent)
        assert set(middle) == set(before) and middle['source.db'] == before['source.db']  # only the writer's commit
        c = observer.ReadOnlyConnection(db)
        try:
            assert c.execute('SELECT value FROM marker').fetchone() == ('later',)
            assert fingerprint(db.parent) == middle, 'changed while the reader had it open'
        finally:
            c.close()
        assert fingerprint(db.parent) == middle
    finally:
        w.close()


WRITER = r"""
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute('PRAGMA journal_mode=WAL')
c.execute('PRAGMA wal_autocheckpoint=20')
c.execute('CREATE TABLE pair(id INTEGER PRIMARY KEY, n)')
c.executemany('INSERT INTO pair VALUES (?, 0)', [(1,), (2,)])
c.execute('CREATE TABLE log(n, filler)')
print('ready', flush=True)
import select
n = 0
while not select.select([sys.stdin], [], [], 0)[0]:
    n += 1
    c.execute('BEGIN IMMEDIATE')
    c.execute('UPDATE pair SET n=? WHERE id=1', (n,))
    c.execute('INSERT INTO log VALUES (?, ?)', (n, 'x' * 500))
    c.execute('UPDATE pair SET n=? WHERE id=2', (-n,))
    c.execute('COMMIT')
print(n, flush=True)
sys.stdin.readline()
sys.stdin.readline()
"""


@linux_only
def test_concurrent_writer_process_is_read_consistently(tmp_path):
    db = tmp_path / 'source' / 'source.db'
    db.parent.mkdir()
    p = subprocess.Popen([sys.executable, '-c', WRITER, str(db)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline() == 'ready\n'
        seen, deadline = [], time.monotonic() + 20
        while len(seen) < 25:
            assert time.monotonic() < deadline, seen
            try:
                c = observer.ReadOnlyConnection(db)
            except sqlite3.OperationalError as exc:  # a checkpoint restart may leave no usable read mark
                assert str(exc) == 'observer_unavailable'
                continue
            try:
                (a,), (b,) = c.execute('SELECT n FROM pair ORDER BY id').fetchall()
                rows, top = c.execute('SELECT count(*), max(n) FROM log').fetchone()
                again = c.execute('SELECT n FROM pair ORDER BY id').fetchall()
            finally:
                c.close()
            assert a == -b and again == [(a,), (b,)] and rows == a and (top or 0) == a, (a, b, rows, top)
            seen.append(a)
        assert seen == sorted(seen) and seen[-1] > seen[0]
        p.stdin.write('stop\n')
        p.stdin.flush()
        last = int(p.stdout.readline())
        # The writer is alive and idle: only the reader could change anything now.
        before = fingerprint(db.parent)
        assert set(before) == {'.', 'source.db', 'source.db-wal', 'source.db-shm'}
        for _ in range(3):
            c = observer.ReadOnlyConnection(db)
            try:
                assert c.execute('SELECT n FROM pair ORDER BY id').fetchall() == [(last,), (-last,)]
            finally:
                c.close()
        assert fingerprint(db.parent) == before
    finally:
        p.kill()
        p.communicate()


@linux_only
@pytest.mark.parametrize('kept', [('-wal',), ('-shm',), ()])
def test_missing_sidecars_are_refused_and_never_created(tmp_path, kept):
    db, w = store(tmp_path / 'live')
    copy = tmp_path / 'copy' / 'source.db'
    copy.parent.mkdir()
    for suffix in ('',) + kept:
        Path(str(copy) + suffix).write_bytes(Path(str(db) + suffix).read_bytes())
    w.close()
    assert copy.read_bytes()[18:20] == b'\x02\x02'
    before = fingerprint(copy.parent)
    with pytest.raises(sqlite3.OperationalError, match='^observer_unavailable$'):
        observer.ReadOnlyConnection(copy)
    assert fingerprint(copy.parent) == before


@linux_only
def test_store_left_by_a_crashed_writer_is_current_or_refused_and_never_repaired(tmp_path):
    db = tmp_path / 'source' / 'source.db'
    db.parent.mkdir()
    code = ("import os,sqlite3,sys\nc=sqlite3.connect(sys.argv[1],isolation_level=None)\n"
            "c.execute('PRAGMA journal_mode=WAL')\nc.execute('CREATE TABLE t(n)')\nc.execute('INSERT INTO t VALUES (5)')\n"
            "os._exit(0)\n")
    subprocess.run([sys.executable, '-c', code, str(db)], check=True, timeout=10)
    before = fingerprint(db.parent)
    assert set(before) == {'.', 'source.db', 'source.db-wal', 'source.db-shm'}
    try:
        c = observer.ReadOnlyConnection(db)
    except sqlite3.OperationalError as exc:
        assert str(exc) == 'observer_unavailable'
    else:
        try:
            assert c.execute('SELECT n FROM t').fetchall() == [(5,)]
        finally:
            c.close()
    assert fingerprint(db.parent) == before


@linux_only
def test_file_replaced_after_the_parents_check_is_not_readable(tmp_path):
    db, w = store(tmp_path / 'source')
    w.close()
    other = tmp_path / 'source' / 'other.db'
    c = sqlite3.connect(other); c.execute('CREATE TABLE private(n)'); c.close()
    command = observer._command(db)
    other.replace(db)
    p = subprocess.run(command, env=observer._ENV, input='go\n', capture_output=True, text=True, timeout=10)
    assert (p.returncode, p.stdout) == (1, '{"confined":true}\n{"error":"read_error"}\n')
    probe = "\ntry:\n    open(sys.argv[1], 'rb')\nexcept OSError as e:\n    print(e.errno)\n"
    command[5] = observer._CONFINE + probe
    p = subprocess.run(command, env=observer._ENV, input='go\n', capture_output=True, text=True, timeout=10)
    assert p.stdout.splitlines()[-1] == '13', (p.stdout, p.stderr)


# ---------- refusing ----------

def edited(old, new):
    assert observer._LINUX_WORKER.count(old) == 1, old
    return observer._LINUX_WORKER.replace(old, new)


@linux_only
@pytest.mark.parametrize('case', ['no landlock', 'too old', 'no seccomp', 'other machine', 'no ctypes', 'only claimed',
                                  'only claimed under an outer filter',
                                  'landlock not in force', 'seccomp not in force'])
def test_missing_or_ineffective_mechanism_is_refused(tmp_path, monkeypatch, case):
    fake = {
        'no landlock': lambda: edited('abi = call(444, 0, 0, 1)', 'abi = call(9999, 0, 0, 1)'),
        'too old': lambda: edited('abi = call(444, 0, 0, 1)', 'abi = 2'),
        'no seccomp': lambda: edited("call(system['prctl'], 22, 2,", "call(system['prctl'], 22, 99,"),
        'other machine': lambda: edited('os.uname().machine', "'riscv64'"),
        'no ctypes': lambda: "import sys\nsys.modules['ctypes'] = None\n" + observer._LINUX_WORKER,
        'only claimed': lambda: edited('\ntry:\n    confine()\n', '\ntry:\n    pass\n'),
        # Under a container's own filter the kernel reports filter mode anyway; only the filter count tells.
        'only claimed under an outer filter': lambda: edited(
            '\ntry:\n    confine()\n',
            "\ntry:\n    need(call(SYSTEMS[os.uname().machine]['prctl'], 38, 1, 0, 0, 0) == 0)\n"),
        'landlock not in force': lambda: edited('need(call(446, ruleset, 0) == 0)', 'pass'),
        'seccomp not in force': lambda: edited('    seccomp(system)\n', ''),
    }[case]()
    db, w = store(tmp_path / 'source')
    try:
        before = fingerprint(db.parent)
        monkeypatch.setattr(observer, '_LINUX_WORKER', fake)
        for open_ in (observer.ReadOnlyConnection, runtime_status.open_readonly, scanner.connect_ro):
            with pytest.raises(sqlite3.OperationalError, match='^' + REFUSED + '$'):
                open_(db)
        assert fingerprint(db.parent) == before
    finally:
        w.close()


@linux_only
def test_worker_refuses_a_file_as_output_and_an_inherited_descriptor_is_closed(tmp_path):
    db, w = store(tmp_path / 'source')
    victim = tmp_path / 'source' / 'victim'
    victim.write_bytes(b'victim')
    try:
        command = observer._command(db)
        with open(victim, 'ab') as out:
            p = subprocess.run(command, env=observer._ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out, timeout=10)
        assert (p.returncode, p.stdout) == (1, b'{"error":"confinement"}\n')
        fd = os.open(victim, os.O_WRONLY)
        try:
            os.set_inheritable(fd, True)
            command[5] = observer._CONFINE + "\ntry:\n    os.fstat(" + str(fd) + ")\nexcept OSError as e:\n    print(e.errno)\n"
            p = subprocess.run(command, env=observer._ENV, input=b'go\n', capture_output=True, close_fds=False, timeout=10)
        finally:
            os.close(fd)
        assert p.stdout.splitlines()[-1] == b'9', p
        assert victim.read_bytes() == b'victim'
    finally:
        w.close()


@linux_only
def test_worker_leaves_no_core_dump(tmp_path):
    import resource
    db, w = store(tmp_path / 'source')
    try:
        command = observer._command(db)
        command[5] = observer._CONFINE + '\nctypes.string_at(0)\n'
        before = fingerprint(db.parent)
        unlimited = lambda: resource.setrlimit(resource.RLIMIT_CORE, (resource.getrlimit(resource.RLIMIT_CORE)[1],) * 2)
        p = subprocess.Popen(command, env=observer._ENV, cwd=db.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, preexec_fn=unlimited)
        p.stdin.write(b'go\n')
        p.stdin.flush()
        _, status = os.waitpid(p.pid, 0)
        p.returncode = -1
        for f in (p.stdin, p.stdout, p.stderr):
            f.close()
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGSEGV and not os.WCOREDUMP(status)
        assert fingerprint(db.parent) == before
    finally:
        w.close()


# ---------- interpreter qualification ----------

@linux_only
def test_linux_closure_table_equals_the_traced_imports(tmp_path):
    db, w = store(tmp_path / 'source')
    path, identity = observer._identity(db)
    try:
        requests = [{'sql': 'SELECT * FROM marker WHERE payload=?', 'params': [{'blob': '00ff'}]},
                    {'sql': 'UPDATE marker SET value=1', 'params': []}]
        ok, files = trace(observer._LINUX_WORKER, [path, json.dumps(identity)], 'go\n' + ''.join(json.dumps(r) + '\n' for r in requests))
        bad, more = trace(observer._LINUX_WORKER, [path, json.dumps([[0, 0], None, None])], 'go\n')
    finally:
        w.close()
    assert ok.returncode == 0 and '"ready":true' in ok.stdout and '"blob":"00ff"' in ok.stdout, (ok.stdout, ok.stderr)
    assert bad.returncode == 1 and bad.stdout.endswith('{"error":"read_error"}\n'), bad.stdout
    names = {re.sub(r'^(lib-dynload/\w+)\..*$', r'\1', Path(f).relative_to(stdlib_root()).as_posix()) for f in files + more}
    table = set(observer._LINUX_STDLIB[tuple(sys.version_info[:2])])
    # An extension compiled into the interpreter has no file of its own.
    builtin = {n for n in table if n.startswith('lib-dynload/') and n[12:] in sys.builtin_module_names}
    assert names == table - builtin


@pytest.mark.skipif(os.name != 'posix', reason='POSIX stdlib layout')
def test_versioned_install_layouts_qualify_and_a_missing_or_linked_file_does_not(tmp_path, monkeypatch):
    """Standalone builds: a full-version folder behind a minor-version link, most extension modules compiled in."""
    names = ['json/__init__.py', 'lib-dynload/_json', 'lib-dynload/_struct']
    monkeypatch.setattr(observer, '_LINUX_STDLIB', {tuple(sys.version_info[:2]): names})
    install = tmp_path / 'cpython-3.x.9-linux'
    lib = install / 'lib' / 'python3.x'
    (lib / 'json').mkdir(parents=True)
    (lib / 'json' / '__init__.py').write_text('')
    (tmp_path / 'cpython-3.x-linux').symlink_to(install, target_is_directory=True)
    linked = tmp_path / 'cpython-3.x-linux' / 'lib' / 'python3.x'
    monkeypatch.setattr(observer.sysconfig, 'get_paths', lambda **kw: {'stdlib': str(linked), 'platstdlib': str(linked)})
    monkeypatch.setattr(sys, 'builtin_module_names', ('_json', '_struct'))
    observer._qualify_linux()
    # Not compiled in: the file must exist, and be a real file inside the install.
    monkeypatch.setattr(sys, 'builtin_module_names', ('_json',))
    with pytest.raises(FileNotFoundError):
        observer._qualify_linux()
    monkeypatch.setattr(observer.sysconfig, 'get_config_var', lambda name: '.so')
    (lib / 'lib-dynload').mkdir()
    outside = tmp_path / '_struct.so'
    outside.write_bytes(b'')
    (lib / 'lib-dynload' / '_struct.so').symlink_to(outside)
    with pytest.raises(ValueError, match='^observer_runtime_unpinned$'):
        observer._qualify_linux()
    (lib / 'lib-dynload' / '_struct.so').unlink()
    (lib / 'lib-dynload' / '_struct.so').write_bytes(b'')
    observer._qualify_linux()


def test_linux_interpreters_outside_the_table_are_unqualified(monkeypatch):
    assert set(observer._LINUX_STDLIB) == {(3, 11), (3, 12), (3, 13), (3, 14)}
    monkeypatch.setattr(observer, '_LINUX_STDLIB', {})
    with pytest.raises(ValueError, match='^observer_interpreter_unqualified$'):
        observer._qualify_linux()
    monkeypatch.setattr(observer, '_LINUX_STDLIB', {tuple(sys.version_info[:2]): ['../escape.py']})
    with pytest.raises(ValueError, match='^observer_runtime_unpinned$'):
        observer._qualify_linux()
