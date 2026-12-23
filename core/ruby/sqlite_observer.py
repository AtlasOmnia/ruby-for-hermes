"""Bounded SQLite observer using a kernel write-denied worker (macOS and Linux).

The source database is NEVER opened by SQLite in this process. The worker's
sandbox denies every filesystem write, including native SQLite WAL/SHM writes:
sandbox-exec on macOS, Landlock plus a seccomp allowlist on Linux.
Existing read-only SHM is supported by SQLite; missing/recovery-required SHM,
unsupported platforms and sandbox launch failures are unavailable, never a stale
DB-only/immutable fallback. A read transaction remains pinned in the worker.

This module is byte-identically vendored in the standalone dashboard. No private
Hermes API, extension, compiler, on-disk snapshot or permission change is needed.
"""
import json
import sysconfig
import stat
import threading
import os
from pathlib import Path
import select
import signal
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable, Optional

# No directory content grants: runtime files are an explicit, finite set.
_POLICY = '(version 1)(allow default)(deny file-write*)(deny network*)'
_SPAWN = threading.local()
# Stdlib files (relative to the base install's stdlib directory) that the fixed
# _WORKER imports from disk, per CPython minor version. Derived by tracing the
# unconfined worker's sys.modules origins (tests re-derive the trace on the
# running interpreter and require equality). Any other interpreter is
# unqualified and fails closed. Nothing is resolved through the host sys.path.
_WORKER_STDLIB = {
    # CPython 3.9.6 (traced)
    (3, 9): '''_collections_abc.py abc.py codecs.py collections/__init__.py collections/abc.py copyreg.py
        datetime.py encodings/__init__.py encodings/aliases.py encodings/cp437.py
        encodings/latin_1.py encodings/utf_8.py enum.py functools.py genericpath.py heapq.py io.py
        json/__init__.py json/decoder.py json/encoder.py json/scanner.py keyword.py
        lib-dynload/_datetime.cpython-39-darwin.so lib-dynload/_heapq.cpython-39-darwin.so
        lib-dynload/_json.cpython-39-darwin.so lib-dynload/_sqlite3.cpython-39-darwin.so
        lib-dynload/math.cpython-39-darwin.so lib-dynload/resource.cpython-39-darwin.so operator.py
        os.py posixpath.py re.py reprlib.py signal.py sqlite3/__init__.py sqlite3/dbapi2.py
        sre_compile.py sre_constants.py sre_parse.py stat.py types.py'''.split(),
    # CPython 3.11.15 (traced)
    (3, 11): '''collections/__init__.py collections/abc.py copyreg.py datetime.py encodings/__init__.py
        encodings/aliases.py encodings/utf_8.py enum.py functools.py json/__init__.py
        json/decoder.py json/encoder.py json/scanner.py keyword.py operator.py re/__init__.py
        re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py signal.py
        sqlite3/__init__.py sqlite3/dbapi2.py types.py'''.split(),
    # CPython 3.14.9 (traced)
    (3, 14): '''_py_warnings.py collections/__init__.py copyreg.py datetime.py encodings/__init__.py
        encodings/aliases.py encodings/utf_8.py enum.py functools.py json/__init__.py
        json/decoder.py json/encoder.py json/scanner.py keyword.py linecache.py operator.py
        re/__init__.py re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py
        signal.py sqlite3/__init__.py sqlite3/dbapi2.py types.py warnings.py'''.split(),
}
# The same trace for the Linux worker (_LINUX_WORKER, which adds ctypes and
# struct). Linux grants no stdlib reads: these files load before the worker
# confines itself. The table only decides which interpreters are qualified.
# lib-dynload names omit the build's extension suffix.
_LINUX_STDLIB = {
    # CPython 3.11.18 (traced)
    (3, 11): '''collections/__init__.py collections/abc.py copyreg.py ctypes/__init__.py ctypes/_endian.py datetime.py
        encodings/__init__.py encodings/aliases.py encodings/utf_8.py enum.py functools.py json/__init__.py
        json/decoder.py json/encoder.py json/scanner.py keyword.py lib-dynload/_ctypes lib-dynload/_datetime
        lib-dynload/_json lib-dynload/_sqlite3 lib-dynload/_struct lib-dynload/math lib-dynload/resource
        operator.py re/__init__.py re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py
        signal.py sqlite3/__init__.py sqlite3/dbapi2.py struct.py types.py'''.split(),
    # CPython 3.12.16 (traced)
    (3, 12): '''collections/__init__.py collections/abc.py copyreg.py ctypes/__init__.py ctypes/_endian.py datetime.py
        encodings/__init__.py encodings/aliases.py encodings/utf_8.py enum.py functools.py json/__init__.py
        json/decoder.py json/encoder.py json/scanner.py keyword.py lib-dynload/_ctypes lib-dynload/_datetime
        lib-dynload/_json lib-dynload/_sqlite3 lib-dynload/_struct lib-dynload/resource operator.py re/__init__.py
        re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py signal.py sqlite3/__init__.py
        sqlite3/dbapi2.py struct.py types.py warnings.py'''.split(),
    # CPython 3.13.18 (traced)
    (3, 13): '''_weakrefset.py collections/__init__.py copyreg.py ctypes/__init__.py ctypes/_endian.py datetime.py
        encodings/__init__.py encodings/aliases.py encodings/utf_8.py enum.py functools.py json/__init__.py
        json/decoder.py json/encoder.py json/scanner.py keyword.py lib-dynload/_ctypes lib-dynload/_datetime
        lib-dynload/_json lib-dynload/_sqlite3 lib-dynload/_struct lib-dynload/resource linecache.py operator.py
        re/__init__.py re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py signal.py
        sqlite3/__init__.py sqlite3/dbapi2.py struct.py sysconfig/__init__.py threading.py types.py
        warnings.py'''.split(),
    # CPython 3.14.11 (traced)
    (3, 14): '''_py_warnings.py _weakrefset.py collections/__init__.py copyreg.py ctypes/__init__.py ctypes/_endian.py
        datetime.py encodings/__init__.py encodings/aliases.py encodings/utf_8.py enum.py functools.py
        json/__init__.py json/decoder.py json/encoder.py json/scanner.py keyword.py lib-dynload/_ctypes
        lib-dynload/_json lib-dynload/_sqlite3 lib-dynload/_struct lib-dynload/resource linecache.py operator.py
        re/__init__.py re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py signal.py
        sqlite3/__init__.py sqlite3/dbapi2.py struct.py sysconfig/__init__.py threading.py types.py
        warnings.py'''.split(),
}


def _stdlib_roots():
    """Resolved stdlib and platstdlib of the BASE install (never a venv)."""
    paths = sysconfig.get_paths(vars={'base': sys.base_prefix, 'platbase': sys.base_exec_prefix,
                                      'installed_base': sys.base_prefix, 'installed_platbase': sys.base_exec_prefix})
    roots = []
    for key in ('stdlib', 'platstdlib'):
        root = Path(paths[key]).resolve()
        if root not in roots:
            roots.append(root)
    return roots


def _pinned(path, roots, regular):
    """Exact, symlink-free path inside a stdlib root, else fail closed."""
    if Path(os.path.realpath(path)) != path or not any(path == r or r in path.parents for r in roots):
        raise ValueError('observer_runtime_unpinned')
    mode = os.lstat(path).st_mode
    if not (stat.S_ISREG(mode) if regular else stat.S_ISDIR(mode)):
        raise ValueError('observer_runtime_unpinned')
    return path


def _runtime_files():
    executable = Path(sys.executable).resolve()
    # Exact non-recursive literals only. '/' is read by dyld's shared-cache
    # finder before main() (denial aborts with SIGABRT); a venv interpreter's
    # own pyvenv.cfg selects its stdlib prefix.
    # /dev/urandom seeds hash randomization on interpreters without getentropy.
    files = {str(executable), '/', '/dev/urandom'}
    for cfg in (executable.parent / 'pyvenv.cfg', executable.parent.parent / 'pyvenv.cfg'):
        try:
            mode = os.lstat(cfg).st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISREG(mode):  # a symlinked or special pyvenv.cfg grants nothing
            files.add(str(cfg))
    names = _WORKER_STDLIB.get(tuple(sys.version_info[:2]))
    if names is None or sys.implementation.name != 'cpython':
        raise ValueError('observer_interpreter_unqualified')
    roots = _stdlib_roots()
    for rel in names:
        origin = _pinned(Path(os.path.normpath(roots[0] / rel)), roots, True)
        files.add(str(origin))
        # The import system lists each containing stdlib directory (names
        # only); the literal does not cover the directory's children.
        files.add(str(_pinned(origin.parent, roots, False)))
        if origin.suffix == '.py':
            cached = origin.parent / '__pycache__' / (origin.stem + '.' + sys.implementation.cache_tag + '.pyc')
            try:
                if stat.S_ISREG(os.lstat(cached).st_mode):
                    files.add(str(_pinned(cached, roots, True)))
            except FileNotFoundError:
                pass
    # Framework and ordinary CPython builds; absent candidates grant no reads.
    for base in (Path(sys.base_prefix), Path(sys.base_prefix) / 'lib'):
        for name in ('Python3', 'Python', 'libpython' + sysconfig.get_python_version() + '.dylib'):
            p = base / name
            if p.is_file():
                files.add(str(p.resolve()))
    # macOS maps the OS shared cache before Python starts. Enumerate exact OS
    # cache files, never allow a system directory subtree or a private root.
    cache = Path('/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld')
    if cache.is_dir():
        entries = sorted(cache.glob('dyld_shared_cache_arm64e*'))
        if len(entries) > 128:
            raise ValueError('observer_runtime_limit')
        files.update(str(p.resolve()) for p in entries if p.is_file())
    files.add('/usr/lib/dyld')
    return sorted(files)


def _identity(path):
    p = Path(os.path.abspath(path))
    if p != p.resolve():
        raise ValueError('observer_symlink')
    result = []
    for suffix in ('', '-wal', '-shm'):
        item = Path(str(p) + suffix)
        try:
            s = item.lstat()
        except FileNotFoundError:
            if not suffix:
                raise
            result.append(None)
            continue
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
            raise ValueError('observer_nonregular')
        result.append([s.st_dev, s.st_ino])
    return str(p), result


def _quote(path):
    """SBPL string literal. Paths that would need escaping are refused, never mis-quoted."""
    if any(c in '"\\()' or ord(c) < 0x20 or ord(c) == 0x7f for c in path):
        raise ValueError('observer_unquotable_path')
    return '"' + path + '"'


def _render(files):
    # One literal set governs both file contents and extended-attribute values
    # (resource forks included); attribute-name listing stays metadata.
    allowed = '(require-any ' + ' '.join('(literal ' + _quote(p) + ')' for p in files) + ')'
    return (_POLICY + '(deny file-read-data (require-not ' + allowed + '))'
            + '(deny file-read-xattr (require-not ' + allowed + '))')


def _policy(path):
    return _render(_runtime_files() + [str(path) + suffix for suffix in ('', '-wal', '-shm')])

_ENV = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'}
_MAX_MESSAGE = 8 * 1024 * 1024
_LIFETIME = 5.0
# A caller's first read of a store (the session scan without a watermark) must look at every row once: every bound
# (wall, CPU, VM instructions) three times as large. The worker accepts only 1 or 3.
_LONG = 3
# The worker's own bounds end it by signal: signal.alarm (SIGALRM) and RLIMIT_CPU (SIGXCPU).
_OUT_OF_TIME = tuple(-getattr(signal, name) for name in ('SIGALRM', 'SIGXCPU') if hasattr(signal, name))
_WORKER = r'''
import json, resource, signal, sqlite3, sys, time, os, stat

def identity_matches():
    expected = json.loads(sys.argv[2])
    for suffix, identity in zip(('', '-wal', '-shm'), expected):
        p = sys.argv[1] + suffix
        if p != os.path.realpath(p):
            return False
        try:
            s = os.lstat(p)
        except FileNotFoundError:
            if identity is None:
                continue
            return False
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or [s.st_dev, s.st_ino] != identity:
            return False
    return True

SCALE = {'1': 1, '3': 3}.get(sys.argv[3] if len(sys.argv) > 3 else '1')
if SCALE is None:
    sys.exit(1)
signal.alarm(5 * SCALE)
resource.setrlimit(resource.RLIMIT_CPU, (3 * SCALE, 3 * SCALE))
MAX = 8 * 1024 * 1024
spent = 0
steps = 0
def bound():
    global steps
    steps += 1
    return int(steps > 20000 * SCALE)
def encode(v):
    return {"blob": v.hex()} if isinstance(v, bytes) else v
def decode(v):
    return bytes.fromhex(v["blob"]) if isinstance(v, dict) else v
def send(value):
    global spent
    raw = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    spent += len(raw)
    if len(raw) > MAX or spent > 4 * MAX:
        raise ValueError("observer_limit")
    sys.stdout.write(raw + "\n")
    sys.stdout.flush()
def authorize(action, a, b, db, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
                  sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if a == "table_info" or (a in ("database_list", "query_only", "user_version") and b is None):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY
try:
    if not identity_matches():
        raise ValueError('observer_identity')
    # Percent-encoded file URI without pathlib/urllib (keeps the import closure small).
    safe = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-._~"
    uri = "file://" + "".join(chr(b) if b in safe else "%%%02X" % b for b in os.fsencode(sys.argv[1]))
    c = sqlite3.connect(uri + "?mode=ro", uri=True, timeout=0.5)
    # Best effort: Apple SQLite reports zero (unsupported/no-op). Wall/CPU/VM
    # and protocol bounds remain mandatory on every supported interpreter.
    c.execute("PRAGMA hard_heap_limit=67108864").fetchall()
    c.execute("PRAGMA query_only=ON")
    c.execute("PRAGMA temp_store=MEMORY")
    c.set_progress_handler(bound, 1000)
    c.execute("BEGIN")
    c.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
    if not identity_matches():
        raise ValueError('observer_identity')
    c.set_authorizer(authorize)
    send({"ready": True})
    while True:
        line = sys.stdin.buffer.readline(65537)
        if not line:
            break
        if len(line) > 65536 or not line.endswith(b"\n"):
            raise ValueError("observer_limit")
        try:
            req = json.loads(line)
            values = req["params"]
            params = {k: decode(v) for k, v in values.items()} if isinstance(values, dict) else [decode(v) for v in values]
            cur = c.execute(req["sql"], params)
            columns = [col[0] for col in cur.description] if cur.description else []
            rows = []
            size = 0
            for row in cur:
                row = [encode(v) for v in row]
                size += len(json.dumps(row, ensure_ascii=True))
                if size > MAX or len(rows) >= 100000:
                    raise ValueError("observer_limit")
                rows.append(row)
            send({"columns": columns, "rows": rows})
        except sqlite3.Error:
            send({"error": "limit" if steps > 20000 * SCALE else "read_error"})
    c.close()
except Exception:
    send({"error": "read_error"})
    sys.exit(1)
'''

# Runs in the worker before _WORKER, which it never reaches unless every step
# succeeded. Order matters: imports, then descriptors, Landlock, seccomp, and
# finally checks that both are in force.
_CONFINE = r'''
import json, resource, signal, sqlite3, sys, time, os, stat, errno

def refuse():
    sys.stdout.write('{"error":"confinement"}\n')
    sys.exit(1)

try:
    import ctypes, struct
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
except (ImportError, OSError, AttributeError):
    refuse()

# Audit architecture and syscall numbers. ANY has no argument the kernel could
# write a file with; the others are allowed with checked arguments only.
SYSTEMS = {
    'x86_64': {
        'arch': 0xC000003E,
        # read close stat fstat lstat lseek mmap mprotect munmap brk rt_sigaction rt_sigprocmask rt_sigreturn
        # pread64 access sched_yield mremap madvise nanosleep alarm setitimer getpid exit uname getcwd readlink
        # gettimeofday getrusage sysinfo getuid getgid geteuid getegid sigaltstack gettid time futex
        # clock_gettime clock_getres clock_nanosleep exit_group newfstatat readlinkat faccessat getrandom statx
        # faccessat2
        'any': (0, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 17, 21, 24, 25, 28, 35, 37, 38, 39, 60, 63, 79, 89,
                96, 98, 99, 102, 104, 107, 108, 131, 186, 201, 202, 228, 229, 230, 231, 262, 267, 269, 318, 332,
                439),
        'open': ((2, 1), (257, 2)), 'write': 1, 'fcntl': 72, 'prctl': 157, 'prlimit64': 302, 'socket': 41},
    'aarch64': {
        'arch': 0xC00000B7,
        # getcwd faccessat close lseek read pread64 readlinkat newfstatat fstat exit exit_group futex nanosleep
        # setitimer clock_gettime clock_getres clock_nanosleep sched_yield sigaltstack rt_sigaction
        # rt_sigprocmask rt_sigreturn uname getrusage gettimeofday getpid getuid geteuid getgid getegid gettid
        # sysinfo brk munmap mremap mmap mprotect madvise getrandom statx faccessat2
        'any': (17, 48, 57, 62, 63, 67, 78, 79, 80, 93, 94, 98, 101, 103, 113, 114, 115, 124, 132, 134, 135, 139,
                160, 165, 169, 172, 174, 175, 176, 177, 178, 179, 214, 215, 216, 222, 226, 233, 278, 291, 439),
        'open': ((56, 2),), 'write': 64, 'fcntl': 25, 'prctl': 167, 'prlimit64': 261, 'socket': 198}}

def call(number, *args):
    ctypes.set_errno(0)
    return libc.syscall(ctypes.c_long(number), *(a if isinstance(a, bytes) else ctypes.c_long(a) for a in args))

def need(ok):
    if not ok:
        raise OSError('confinement')  # reported to the parent as a refusal

def denied(path, flags):
    try:
        os.close(os.open(path, flags))
    except OSError as e:
        return e.errno
    return 0

def landlock(path, identity):
    # ABI 3 (Linux 6.2) is the first that controls truncation.
    abi = call(444, 0, 0, 1)
    need(abi >= 3)
    # Handle every file right the ABI has, TCP bind/connect (4), device ioctls (5) and
    # abstract sockets/signals (6). Handled and not granted below means denied.
    ruleset = call(444, struct.pack('=QQQ', 0xFFFF if abi >= 5 else 0x7FFF, 3 if abi >= 4 else 0,
                                    3 if abi >= 6 else 0), 24, 0)
    need(ruleset >= 0)
    for suffix, expected in zip(('', '-wal', '-shm'), identity):
        try:
            fd = os.open(path + suffix, os.O_PATH | os.O_NOFOLLOW)
        except OSError:
            continue
        s = os.fstat(fd)
        # Bound to the inode the parent checked. A replaced file gets no grant and
        # the identity check in the reader reports it.
        if stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and [s.st_dev, s.st_ino] == expected:
            need(call(445, ruleset, 1, struct.pack('=Qi', 4, fd), 0) == 0)  # read file
        os.close(fd)
    need(denied('/', os.O_RDONLY) == 0)
    need(call(446, ruleset, 0) == 0)
    os.close(ruleset)
    need(denied('/', os.O_RDONLY) == errno.EACCES)

def program(system):
    allow, refuse = (0x06, 0, 0, 0x7FFF0000), (0x06, 0, 0, 0x00050000 | errno.EPERM)
    code = [(0x20, 0, 0, 4), (0x15, 1, 0, system['arch']), (0x06, 0, 0, 0x80000000), (0x20, 0, 0, 0)]
    def when(number, body):
        code.extend([(0x15, 0, len(body), number)] + body)
    def only(index, values):
        body = [(0x20, 0, 0, 16 + 8 * index)]
        for value in values:
            body += [(0x15, 0, 1, value), allow]
        return body + [refuse]
    # Exact numbers only, so x32 numbers (bit 30 set) and later syscalls are refused.
    for number in system['any']:
        when(number, [allow])
    for number, index in system['open']:
        # No write mode, O_CREAT, O_TRUNC or O_TMPFILE.
        when(number, [(0x20, 0, 0, 16 + 8 * index), (0x45, 0, 1, 0o20001103), refuse, allow])
    when(system['write'], only(0, (1, 2)))
    # F_GETFD F_SETFD F_GETFL, record locks (POSIX and open-file)
    when(system['fcntl'], only(1, (1, 2, 3, 5, 6, 7, 36, 37, 38)))
    # PR_GET_DUMPABLE PR_GET_SECCOMP PR_GET_NO_NEW_PRIVS
    when(system['prctl'], only(0, (3, 21, 39)))
    when(system['prlimit64'], only(0, (0,)))  # this process
    return code + [refuse]

def seccomp(system):
    code = program(system)
    body = ctypes.create_string_buffer(b''.join(struct.pack('=HBBI', *c) for c in code))
    header = ctypes.create_string_buffer(struct.pack('@HP', len(code), ctypes.addressof(body)))
    need(call(system['prctl'], 22, 2, ctypes.addressof(header), 0, 0) == 0)  # PR_SET_SECCOMP, filter

def confine():
    system = SYSTEMS.get(os.uname().machine)
    need(sys.platform == 'linux' and system and sys.maxsize == 2 ** 63 - 1 and sys.byteorder == 'little')
    for fd in os.listdir('/proc/self/fd'):
        if int(fd) > 2:
            try:
                os.close(int(fd))
            except OSError:  # the listing's own descriptor
                pass
    need(all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1, 2)))
    need(call(system['prctl'], 4, 0, 0, 0, 0) == 0)   # no core dump beside the source
    need(call(system['prctl'], 38, 1, 0, 0, 0) == 0)  # no new privileges
    landlock(sys.argv[1], json.loads(sys.argv[2]))
    seccomp(system)
    need([call(system['prctl'], n, 0, 0, 0, 0) for n in (3, 39, 21)] == [0, 1, 2])
    need(call(system['socket'], 1, 1, 0) == -1 and ctypes.get_errno() == errno.EPERM)
    need(denied(sys.argv[1], os.O_RDWR) == errno.EPERM)

try:
    confine()
except Exception:
    refuse()
sys.stdout.write('{"confined":true}\n')
sys.stdout.flush()
# The source stays closed until the parent has checked this process with the kernel.
if sys.stdin.buffer.readline(3) != b'go\n':
    sys.exit(1)
'''
_LINUX_WORKER = _CONFINE + _WORKER


class _Unconfined(ValueError):
    """The platform cannot confine a worker (missing, too old or not in force)."""


def _qualify_linux():
    names = _LINUX_STDLIB.get(tuple(sys.version_info[:2]))
    if names is None or sys.implementation.name != 'cpython':
        raise ValueError('observer_interpreter_unqualified')
    roots = _stdlib_roots()
    for rel in names:
        found = roots[0] / rel
        if rel.startswith('lib-dynload/'):
            if rel[len('lib-dynload/'):] in sys.builtin_module_names:
                continue  # compiled into this build's interpreter, as in most standalone builds
            built = [r / (rel + str(sysconfig.get_config_var('EXT_SUFFIX'))) for r in roots]
            found = next((f for f in built if os.path.lexists(f)), built[0])
        _pinned(Path(os.path.normpath(found)), roots, True)


def _kernel_status(task):
    """NoNewPrivs, Seccomp mode and filter count, as the kernel reports them."""
    with open('/proc/' + task + '/status', encoding='ascii', errors='replace') as f:
        fields = dict(line.split(':', 1) for line in f if ':' in line)
    return [int(fields[k]) for k in ('NoNewPrivs', 'Seccomp', 'Seccomp_filters')]


def _command(path, long_read=False):
    path, identity = _identity(path)
    scale = str(_LONG if long_read else 1)
    if sys.platform == 'linux':
        _qualify_linux()
        return [str(Path(sys.executable).resolve()), '-I', '-S', '-B', '-c', _LINUX_WORKER, path, json.dumps(identity),
                scale]
    return ['/usr/bin/sandbox-exec', '-p', _policy(path), str(Path(sys.executable).resolve()),
            '-I', '-S', '-B', '-c', _WORKER, path, json.dumps(identity), scale]


def allows_audit_spawn(args):
    """One thread-local, exact launch issued by the trusted connection constructor."""
    executable, argv, cwd, env = args
    expected = getattr(_SPAWN, 'command', None)
    return (expected is not None and isinstance(argv, (list, tuple))
            and executable == expected[0]
            and list(argv) == expected and cwd is None and env == _ENV)


class _Cursor:
    def __init__(self, rows, description):
        self._rows = iter(rows)
        self.description = description
        self.rowcount = -1

    def fetchone(self):
        return next(self._rows, None)

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return self._rows


class ReadOnlyConnection:
    """Small execute/fetch/row_factory interface used by both observer callers.

    One worker, one SQLite transaction, at most five seconds of wall time,
    three CPU seconds and twenty million VM instructions (three times each with
    ``long_read``). Every failure is sqlite3.OperationalError (running past a
    bound is ``observer_timeout``); consumers must report unavailable rather
    than substitute empty current data.
    """
    def __init__(self, path, long_read=False):
        self.row_factory: Optional[Callable[..., Any]] = None
        self._process = None
        self._input_fd = None
        self._metadata = None
        self._exit = None
        self._buffer = b''
        self._deadline = time.monotonic() + _LIFETIME * (_LONG if long_read else 1)
        if sys.platform not in ('darwin', 'linux'):
            raise sqlite3.OperationalError('observer_confinement_unavailable')
        try:
            # Only our newly allocated anonymous pipe is writable by the parent.
            # No file-open exemption is needed in the production audit hook.
            read_fd, self._input_fd = os.pipe()
            try:
                command = _command(path, long_read)
                _SPAWN.command = command
                try:
                    self._process = subprocess.Popen(command, env=dict(_ENV),
                                                     stdin=read_fd, stdout=subprocess.PIPE,
                                                     stderr=subprocess.PIPE, close_fds=True)
                finally:
                    _SPAWN.command = None
            finally:
                os.close(read_fd)
            os.set_blocking(self._input_fd, False)
            if sys.platform == 'linux':
                self._require_confined()
            if self._receive() != {'ready': True}:
                raise sqlite3.OperationalError('observer_unavailable')
            # Local SQLite is used ONLY for sqlite3.Row metadata, never source IO.
            self._metadata = sqlite3.connect(':memory:')
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.close()
            raise sqlite3.OperationalError('observer_confinement_unavailable' if isinstance(exc, _Unconfined)
                                           else self._failure(exc)) from None

    def _failure(self, exc):
        """After close: past the parent's deadline, the worker's instruction bound, or ended by its own wall or CPU
        bound is observer_timeout; anything else is observer_unavailable."""
        late = isinstance(exc, sqlite3.OperationalError) and exc.args == ('observer_timeout',)
        return 'observer_timeout' if late or self._exit in _OUT_OF_TIME else 'observer_unavailable'

    def _require_confined(self):
        """Let the worker open the source once its own checks passed and the kernel reports its added filter."""
        assert self._process is not None
        if self._receive() != {'confined': True}:
            raise _Unconfined
        try:
            own, worker = _kernel_status('thread-self'), _kernel_status(str(self._process.pid))
        except (OSError, KeyError, ValueError):
            raise _Unconfined from None
        if worker[:2] != [1, 2] or worker[2] <= own[2]:
            raise _Unconfined
        self._send(b'go\n')

    def _receive(self):
        assert self._process is not None and self._process.stdout is not None
        while b'\n' not in self._buffer:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0 or not select.select([self._process.stdout], [], [], remaining)[0]:
                raise sqlite3.OperationalError('observer_timeout')
            block = os.read(self._process.stdout.fileno(), 65536)
            if not block or len(self._buffer) + len(block) > _MAX_MESSAGE:
                raise sqlite3.OperationalError('observer_unavailable')
            self._buffer += block
        line, self._buffer = self._buffer.split(b'\n', 1)
        return json.loads(line)

    def _send(self, raw):
        assert self._input_fd is not None
        while raw:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self._input_fd], [], remaining)[1]:
                raise sqlite3.OperationalError("observer_timeout")
            written = os.write(self._input_fd, raw)
            raw = raw[written:]

    def execute(self, sql, parameters=()):
        if self._process is None:
            raise sqlite3.OperationalError('observer_closed')
        def encode(value):
            return {'blob': value.hex()} if isinstance(value, bytes) else value
        params = ({k: encode(v) for k, v in parameters.items()} if isinstance(parameters, dict)
                  else [encode(v) for v in parameters])
        try:
            raw = json.dumps({'sql': sql, 'params': params}, ensure_ascii=True).encode('ascii') + b'\n'
            if len(raw) > 65536:
                raise sqlite3.OperationalError('observer_limit')
            self._send(raw)
            response = self._receive()
            if 'error' in response:
                if response['error'] == 'limit':
                    raise sqlite3.OperationalError('observer_timeout')
                raise sqlite3.DatabaseError('observer_read_error')
            columns = response['columns']
            description = tuple((name, None, None, None, None, None, None) for name in columns)
            meta = None
            factory = self.row_factory
            if factory is not None and columns:
                assert self._metadata is not None
                meta = self._metadata.execute('SELECT ' + ','.join('NULL AS "' + name.replace('"', '""') + '"' for name in columns))
            rows = []
            for values in response['rows']:
                row = tuple(bytes.fromhex(v['blob']) if isinstance(v, dict) else v for v in values)
                rows.append(factory(meta, row) if meta is not None and factory is not None else row)
            return _Cursor(rows, description)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.OperationalError) as exc:
            self.close()
            raise sqlite3.OperationalError(self._failure(exc)) from None

    def close(self):
        p, self._process = self._process, None
        fd, self._input_fd = self._input_fd, None
        if fd is not None:
            os.close(fd)
        if p is not None:
            # EOF lets SQLite release locks; a stalled worker is killed and reaped.
            assert p.stdout is not None and p.stderr is not None
            try:
                p.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=1)
            self._exit = p.returncode
            p.stdout.close()
            p.stderr.close()
        if self._metadata is not None:
            self._metadata.close()
            self._metadata = None

    def __del__(self):
        self.close()
