"""Test-only support for observer policy probes (never imported by production code).

Native probes need ctypes/socket inside the sandbox. Production grants only the
worker's own stdlib closure, so a probe runs under the production rule shape
rendered by ``sqlite_observer._render`` with the production file list plus the
probe's own traced stdlib files. Every extra literal is asserted to be a stdlib
file or directory, so a denial observed under the probe policy implies the same
denial under the strictly smaller production policy.
"""
import ast
import json
import os
import re
import subprocess
import sys
import sysconfig
from pathlib import Path

from ruby import sqlite_observer as observer

# The confined worker (sandbox-exec SBPL policy, resource/signal.alarm bounds, dyld cache, macOS xattr and
# ..namedfork) exists only on darwin. Linux has its own worker (test_sqlite_observer_linux.py); every other platform
# refuses before any pipe, worker or file is created. Tests that need a rendered policy are gated on DARWIN, tests of
# either confined worker on OBSERVED; the refusal itself is asserted on real
# Windows by test_win_observer_refusal.py and everywhere by test_unsupported_confinement_fails_closed.
DARWIN = sys.platform == 'darwin'
CONFINEMENT_ONLY_ON_DARWIN = ('macOS-only confined observer worker (sandbox-exec); non-darwin refusal is asserted by '
                              'test_win_observer_refusal.py')



def _landlock_abi():
    import ctypes
    lib = ctypes.CDLL(None, use_errno=True)
    lib.syscall.restype = ctypes.c_long
    return lib.syscall(ctypes.c_long(444), None, ctypes.c_long(0), ctypes.c_long(1))


# The Linux worker needs Landlock ABI 3 or newer, x86_64 or aarch64, and a CPython version it was traced on.
LINUX_CONFINED = (sys.platform == 'linux' and sys.version_info[:2] in ((3, 11), (3, 12), (3, 13), (3, 14))
                  and os.uname().machine in ('x86_64', 'aarch64') and _landlock_abi() >= 3)
NO_LINUX_CONFINEMENT = 'needs Linux with Landlock ABI 3+ on x86_64 or aarch64 and CPython 3.11 to 3.14'
OBSERVED = DARWIN or LINUX_CONFINED
NOT_OBSERVED = 'no confined observer worker here (macOS sandbox-exec, or ' + NO_LINUX_CONFINEMENT[6:] + ')'

LITERAL = re.compile(r'\(literal "([^"]*)"\)')
_DUMP = ("import atexit, sys\n"
         "def _dump():\n"
         "    out = sorted((n, getattr(getattr(m, '__spec__', None), 'origin', None)) for n, m in list(sys.modules.items()))\n"
         "    sys.stderr.write('TRACE' + repr(out) + '\\n')\n"
         "atexit.register(_dump)\n")


def stdlib_root():
    paths = sysconfig.get_paths(vars={'base': sys.base_prefix, 'platbase': sys.base_exec_prefix,
                                      'installed_base': sys.base_prefix, 'installed_platbase': sys.base_exec_prefix})
    return Path(paths['stdlib']).resolve()


def literals(policy):
    return LITERAL.findall(policy)


def trace(code, args=(), stdin=''):
    """Run code unconfined exactly like the worker (-I -S -B, worker env); return file-backed module origins."""
    wrapped = _DUMP + 'exec(compile(' + repr(code) + ", '<string>', 'exec'), {'__name__': '__main__'})\n"
    p = subprocess.run([str(Path(sys.executable).resolve()), '-I', '-S', '-B', '-c', wrapped] + [str(a) for a in args],
                       env=dict(observer._ENV), input=stdin, capture_output=True, text=True, timeout=10)
    line = [l for l in p.stderr.splitlines() if l.startswith('TRACE')][-1]
    origins = dict(ast.literal_eval(line[5:]))
    files = sorted({str(Path(o).resolve()) for o in origins.values() if o not in (None, 'built-in', 'frozen')})
    return p, files


def worker_closure(db):
    """Stdlib-relative files the exact production worker imports for ready/query/error/EOF and identity failure."""
    path, identity = observer._identity(db)
    requests = [{'sql': 'SELECT * FROM marker WHERE payload=?', 'params': [{'blob': '00ff'}]},
                {'sql': 'UPDATE marker SET value=1', 'params': []}, {'sql': 'PRAGMA user_version', 'params': []}]
    ok, files = trace(observer._WORKER, [path, json.dumps(identity)], ''.join(json.dumps(r) + '\n' for r in requests))
    assert ok.returncode == 0 and '"ready":true' in ok.stdout and '"blob":"00ff"' in ok.stdout, (ok.returncode, ok.stdout)
    bad, more = trace(observer._WORKER, [path, json.dumps([[0, 0], None, None])])
    assert bad.returncode == 1 and bad.stdout == '{"error":"read_error"}\n', (bad.returncode, bad.stdout)
    root = stdlib_root()
    return sorted({str(Path(f).relative_to(root)) for f in files + more})


def probe_command(db, code, args):
    """Production command with the probe code and a probe policy = production literals + probe stdlib closure."""
    command = observer._command(db)
    production = literals(command[2])
    _, extra = trace(code.split('\n', 2)[1])  # first line after the leading newline holds the probe's imports
    root = stdlib_root()
    extra = sorted(set(extra) | {str(Path(f).parent) for f in extra})
    assert all(Path(f) == root or root in Path(f).parents for f in extra), extra
    files = observer._runtime_files() + extra + [command[9] + s for s in ('', '-wal', '-shm')]
    policy = observer._render(files)
    assert set(production) <= set(literals(policy))
    assert set(literals(policy)) - set(production) <= set(extra)
    command[2] = policy
    command[8] = code
    command[9:] = [str(a) for a in args]
    return command


def setxattr(path, name, value):
    import ctypes
    lib = ctypes.CDLL(None, use_errno=True)
    lib.setxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    if lib.setxattr(os.fsencode(str(path)), name.encode(), value, len(value), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'setxattr')
