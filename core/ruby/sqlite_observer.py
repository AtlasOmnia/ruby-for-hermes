"""Bounded SQLite observer using a kernel write-denied worker (macOS only).

The source database is NEVER opened by SQLite in this process. The worker's
sandbox denies every filesystem write, including native SQLite WAL/SHM writes.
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

signal.alarm(5)
resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
MAX = 8 * 1024 * 1024
spent = 0
steps = 0
def bound():
    global steps
    steps += 1
    return int(steps > 20000)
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
            send({"error": "read_error"})
    c.close()
except Exception:
    send({"error": "read_error"})
    sys.exit(1)
'''


def _command(path):
    path, identity = _identity(path)
    return ['/usr/bin/sandbox-exec', '-p', _policy(path), str(Path(sys.executable).resolve()),
            '-I', '-S', '-B', '-c', _WORKER, path, json.dumps(identity)]


def allows_audit_spawn(args):
    """One thread-local, exact launch issued by the trusted connection constructor."""
    executable, argv, cwd, env = args
    expected = getattr(_SPAWN, 'command', None)
    return (expected is not None and isinstance(argv, (list, tuple))
            and executable == '/usr/bin/sandbox-exec'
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

    One worker, one SQLite transaction, at most five seconds of wall time and
    twenty million VM instructions. Every failure is sqlite3.OperationalError;
    consumers must report unavailable rather than substitute empty current data.
    """
    def __init__(self, path):
        self.row_factory: Optional[Callable[..., Any]] = None
        self._process = None
        self._input_fd = None
        self._metadata = None
        self._buffer = b''
        self._deadline = time.monotonic() + _LIFETIME
        if sys.platform != 'darwin':
            raise sqlite3.OperationalError('observer_confinement_unavailable')
        try:
            # Only our newly allocated anonymous pipe is writable by the parent.
            # No file-open exemption is needed in the production audit hook.
            read_fd, self._input_fd = os.pipe()
            try:
                command = _command(path)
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
            if self._receive() != {'ready': True}:
                raise sqlite3.OperationalError('observer_unavailable')
            # Local SQLite is used ONLY for sqlite3.Row metadata, never source IO.
            self._metadata = sqlite3.connect(':memory:')
        except (OSError, ValueError, sqlite3.Error):
            self.close()
            raise sqlite3.OperationalError('observer_unavailable') from None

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
        except (OSError, ValueError, KeyError, TypeError, sqlite3.OperationalError):
            self.close()
            raise sqlite3.OperationalError('observer_unavailable') from None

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
            p.stdout.close()
            p.stderr.close()
        if self._metadata is not None:
            self._metadata.close()
            self._metadata = None

    def __del__(self):
        self.close()
