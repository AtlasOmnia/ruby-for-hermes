# SQLite observer boundary

`ruby/runtime_status.py` reads source SQLite only through `ruby/sqlite_observer.py`.
The session scanner and the Mail collector use the same boundary for WAL stores (see "Callers" below).
The standalone dashboard vendors the **same bytes** as `sqlite_observer.py` beside
`hermes_dashboard.py`; both files must travel together when separately packaging.
This change does not alter the normal store/writer, schemas, validator, grants or
Controls contracts.

## Callers

- `ruby/runtime_status.py`: every source read.
- `ruby/scanner.py` `connect_ro` (the session scan, `ruby/learn.py`, `ruby/learned.py`) and
  `ruby/collectors/mail.py` `connect_ro` (the Mail collector and `ruby/mail_triage.py`): a store is treated as WAL
  when its header says WAL or a `-wal`/`-shm` file sits beside it. A WAL store is read through
  `scanner.ObservedConnection`, one sandboxed worker per statement, so each statement sees the latest commit and the
  bounds below apply to each statement. A rollback-journal store is still opened in-process with `mode=ro` and
  `query_only`.
- `ruby/ideas.py`: Ruby's own store, through the observer while a `-wal` or `-shm` sits beside it (a `-journal` is
  `busy`); with no sidecar, an immutable read checked with a before/after file stamp.

What these callers refuse (they report an error such as `db_error` or `store_unavailable`, never stale or
partial rows, and create no file beside the source):

- **Idle WAL stores.** A WAL store whose writer closed it cleanly (WAL header, no `-shm`, no `-wal` or an empty one),
  for example the `state.db` of a Hermes profile whose gateway is not running. The missing SHM fails closed, so that
  profile is not scanned until its writer is live again. The session scan recognizes this case before any worker
  starts (lstat and the 100-byte header, classification only) and reports it as `wal_idle`.
- **A WAL copied without its `-shm`.**
- **Hosts without a confinement.** The observer needs macOS `sandbox-exec`, or Linux with Landlock ABI 3 (Linux 6.2)
  or newer and seccomp, on x86_64 or aarch64 (see "Linux"). On Windows and on other Linux hosts every WAL source store
  is refused; only rollback-journal stores can be read there.
- **An already-sandboxed Ruby process on macOS** (nested sandbox refused; see accepted limit 4).
- **Large results.** A query over the response bounds becomes unavailable; for Mail that is `store_unavailable`.
- **Reads that run out of time.** A statement past the wall, CPU or instruction bound (below) is `observer_timeout`;
  the session scan reports it as `read_timeout`. Nothing partial is returned.

On macOS the helper launches a fixed standard-library worker with `/usr/bin/sandbox-exec`.
The policy is generated per open and has exactly this shape:

```
(version 1)(allow default)(deny file-write*)(deny network*)
(deny file-read-data  (require-not (require-any (literal "…") …)))
(deny file-read-xattr (require-not (require-any <the same literal set>)))
```

There are **no filesystem-write exceptions** and no network exceptions. SQLite's
C-level open, SHM mapping, creation, truncation and unlink are governed by that
OS policy, not Python audit hooks. Every read grant is a `literal`; the policy
never contains `subpath`, `regex` or prefix filters. The same literal set
governs file contents and extended-attribute values (including the
`com.apple.ResourceFork` attribute), so a non-granted file's xattrs and resource
fork are denied like its data.

Read grants (`_runtime_files` plus the database):
- the approved database path and its `-wal` and `-shm` paths;
- the resolved interpreter binary, the base install's `Python3`/`Python`/
  `libpython` image when present, `/usr/lib/dyld` and the exact
  `dyld_shared_cache_arm64e*` files (dyld maps them before `main`);
- `/dev/urandom` (hash randomization seed on 3.9);
- the interpreter's own `pyvenv.cfg` (beside `bin/` or its parent), only when it
  is a regular, non-symlink file; a symlinked `pyvenv.cfg` grants nothing;
- the stdlib files the fixed worker imports from disk (`_WORKER_STDLIB`, keyed
  by CPython minor version and relative to the base install's stdlib), their
  existing `__pycache__/*.<cache_tag>.pyc`, and their containing directories;
- directory literals: `/` (non-recursive, required by dyld's cache finder) and
  only the stdlib directories that contain a granted module. A directory
  literal permits listing that directory's names, not reading its children.

Pinning: module files are resolved against the base install's `stdlib` /
`platstdlib` (sysconfig paths of `sys.base_prefix`, resolved), never through the
host `sys.path`, so a shadowing module on the host path grants nothing. Every
module file and listing directory must be inside those roots, symlink-free and
of the expected type; otherwise the open fails closed (`observer_unavailable`).
Paths that would need escaping in the policy string (containing `"`, `\`, `(`,
`)` or control characters) are refused rather than quoted; other non-ASCII
paths are emitted as raw UTF-8.

Qualified interpreters on macOS (closure traced, and all observer suites run, on each):
CPython 3.9.6 (Xcode `/usr/bin/python3`), CPython 3.11.15 (core runtime / test
venv) and CPython 3.14.9 (a standalone CPython 3.14.9 build). Any other
CPython minor version or implementation is `observer_interpreter_unqualified`
and the reader reports unavailable. A different patch release of a qualified
minor version is attempted with the same table; if it imports a file the table
lacks, the sandbox denies it and the reader fails closed. The tests re-trace the
worker on the running interpreter and require equality with the table.

## Linux

The parent starts the same reader behind a fixed preamble (`_CONFINE`), with no extra program, package or root right.
The worker confines itself in this order, and opens the source only at the end:

1. Import everything the reader needs. Nothing can be read from the standard library afterwards.
2. Close every descriptor above 2, and refuse unless stdin, stdout and stderr are pipes.
3. Set `PR_SET_DUMPABLE` to 0 (a crash leaves no core dump) and `no_new_privs`.
4. **Landlock.** Every file right of the kernel's ABI is handled, so it is denied unless granted: reading, listing,
   executing, writing, creating, removing, renaming, truncating (ABI 3), device ioctls (ABI 5). The only grant is
   *read file* on the database, `-wal` and `-shm`, each bound to the inode the parent checked. TCP bind and connect
   (ABI 4), abstract sockets and signals (ABI 6) are denied where the kernel has them.
5. **seccomp.** An allowlist of exact syscall numbers for x86_64 or aarch64; everything else returns `EPERM`. That
   covers what Landlock does not: all sockets including UNIX ones, `chmod`, `chown`, times, extended attributes,
   `ptrace`, `io_uring`, new processes, signals to other processes, and syscalls added later. `open`/`openat` are
   refused with a write mode, `O_CREAT`, `O_TRUNC` or `O_TMPFILE`; `write` works on stdout and stderr only; `fcntl`
   only for descriptor flags and record locks. Another audit architecture (32-bit calls) kills the process, and x32
   numbers are not on the list.
6. Check that both are in force: listing `/` worked before Landlock and now fails, opening the database for writing
   and creating a socket fail, and the kernel reports the seccomp mode, `no_new_privs` and the dumpable flag.

The worker then reports `{"confined":true}` and waits. The parent reads the worker's `/proc/<pid>/status` and requires
`NoNewPrivs`, seccomp filter mode and more filters than its own thread has before it lets the worker open the source.
The kernel shows no Landlock state there, so the proof for Landlock is the worker's own before/after check.
A missing, too old or ineffective mechanism is `observer_confinement_unavailable`. There is no unconfined fallback and
no reduced mode.

SQLite first tries to open `-wal` and `-shm` for writing, is refused by the kernel, and continues read-only. A missing
`-shm` therefore fails and is never created. The reader takes the same shared record locks as any SQLite reader.

Qualified interpreters on Linux (`_LINUX_STDLIB`, traced and tested the same way): CPython 3.11.18, 3.12.16, 3.13.18
and 3.14.11. Another minor version is unqualified and refused (`observer_unavailable`). The table grants nothing on
Linux, because the imports finish before the confinement; it pins the listed files to the base install's stdlib. So it
does not depend on where a build puts its stdlib: the folder is resolved first, and an extension module that the
interpreter reports as compiled in has no file to pin. Any other listed file must exist inside that folder and must not
be a link.

Tested in two places:

- aarch64, Linux 7.2 (Landlock ABI 10), all four versions, in unprivileged containers with Docker's default seccomp
  profile, on tmpfs (3.13 also on overlayfs). 3.12 and 3.14 also from a copy laid out like a standalone
  build: a full-version folder behind a minor-version link, used through a venv.
- x86_64, Linux 6.6 (Landlock ABI 3), Ubuntu 24.04 in WSL2 on ext4: Ubuntu's Python 3.12.3 and a standalone 3.11.15
  build with every listed extension module compiled in.

A standalone 3.14 build on Linux has not run. On macOS, a standalone 3.14.9 build imports exactly the stdlib source files
in the 3.14 row. Containers and service managers that block the Landlock system calls get the refusal.

Differences from macOS: listing any directory and reading any extended attribute are denied; `stat` and `readlink`
still work on any path. A replaced file cannot be read, because the grant follows
the checked inode (accepted limit 1 does not apply). An already confined parent works, up to the kernel's Landlock
nesting limit.

## Identity, protocol and limits

Identity checks: the host refuses a symlinked database path or symlinked parent
(`observer_symlink`) and non-regular or hard-linked DB/WAL/SHM files
(`observer_nonregular`). It passes `(st_dev, st_ino)` for each to the worker,
which repeats the symlink/regular/`st_nlink == 1`/identity check before opening
and again after its read transaction starts, and refuses on any mismatch.
The parent never opens the source through SQLite. Existing SHM is mapped
read-only by SQLite; no immutable flag, raw copy, journal-mode change or chmod is
used. An early SHM check is classification only and is not the safety boundary.

The worker pins a real read transaction and serves typed query results through
pipes. This preserves uncheckpointed committed WAL rows, SQLite rowids, views,
PRAGMA metadata, embedded-NUL strings and blobs. The parent's local `:memory:`
connection constructs `sqlite3.Row` metadata only. The connection wrapper exposes
only the execute/fetch/iteration/row_factory/close operations the observers use;
it is not a general writable SQLite connection.

Bounds: five seconds wall lifetime, three CPU seconds, twenty million SQLite VM
instructions, 64 KiB requests, 8 MiB/100000 rows per response,
32 MiB aggregate responses. A 64 MiB SQLite heap cap is requested where supported;
Apple SQLite reports zero and does not enforce that optional cap. Expiry/error/limit is unavailable, never empty or
stale successful data. Running past the wall, CPU or instruction bound is reported as `observer_timeout` (the
parent's deadline, the worker's `limit` answer, or the worker ended by its own `SIGALRM`/`SIGXCPU`); every other
failure keeps its code.

First reads (`long_read`): the session scan's first read of a store (no watermark yet) has to look at every row once,
so its statements run with fifteen seconds wall, nine CPU seconds and sixty million instructions. The worker takes a
scale argument and accepts only `1` or `3`; anything else exits before the source is opened. Only the bounds change:
the sandbox, the identity checks, the authorizer, the response bounds and the audit hook's exact-command check are the
same. Later scans read only messages above the watermark with the normal bounds. Close releases the read transaction and reaps the child.
The production Python audit hook (`runtime_status._read_only_audit`) allows only
the exact fixed worker command and sanitized environment issued by the
connection constructor on the same thread. It is a blocklist, not a complete
process fence: it denies `subprocess.*`, `os.exec*`, `os.spawn*`, `socket.*`,
`os.system`, writable `open` and the listed filesystem mutations, but
`os.posix_spawn` and `os.fork` events are **not** blocked (observed allowed).
Native confinement of the source database is the worker sandbox, not this hook.

Accepted limits (owner, 2026-12-03, trusted-launcher threat model):
1. Check/open swap window: grants are path literals and identity is checked
   before and after SQLite opens, but SQLite's own `open()` is not bound to the
   checked inode; an A→B→A rename inside the DB directory is not detected.
2. Visible file metadata: `stat`/`lstat`/`getattrlist`, existence, xattr
   *names* and the names in `/` and in the granted stdlib directories stay
   visible to the worker; file contents and xattr values do not.
3. Unconfined parent preflight: the host reads the DB header and checks SHM
   presence before the worker exists (classification only).
4. Already-sandboxed hosts: nested `sandbox_apply` is refused (EPERM), so such
   hosts report unavailable; there is no unconfined fallback.

Supported hosts: macOS with functional `sandbox-exec`, or Linux as described above,
and SQLite read-only WAL support. Unsupported platforms, denied sandbox startup (including
an already-sandboxed parent on macOS), missing SHM, recovery-needed WAL, corruption
or limit exhaustion fail closed. No unconfined fallback is provided. Existing host
sandbox compatibility must be qualified before any deployment; these staged
changes do not authorize installation or service changes.

Tests run against writable synthetic databases, **without an external write
fence masking product behavior**. The writer-close test closes a real last writer
at the OS-stat/open seam. Stable-WAL tests require current uncheckpointed rows and
byte/directory invariance, not merely refusal. Other tests cover snapshot lifetime,
rollback journal, typed data, limits, native libc writes, exact production audit,
and missing/corrupt/unsupported cases. Policy tests assert the literal-only shape
and the exact directory-literal set, the traced closure, xattr/resource-fork and
listing denials with positive controls, shadowed and unpinned modules,
symlinked `pyvenv.cfg`, non-ASCII and unquotable paths, symlink and swap
refusals with positive controls, and a nested host through `ReadOnlyConnection`.
On Linux, `tests/test_sqlite_observer_linux.py` runs hostile code behind the production
preamble, with an unconfined control, with each mechanism alone, and beside a concurrent
writer process. On macOS, native probes that need `ctypes`/`socket` run under the production rule shape
plus their own traced stdlib files (`tests/observer_probe.py`), never by
widening the production allowlist. On Apple's SQLite an empty persistent WAL
may survive writer close; the missing-SHM fixture removes only empty inactive
sidecars after all writers close, never active or committed WAL data.
