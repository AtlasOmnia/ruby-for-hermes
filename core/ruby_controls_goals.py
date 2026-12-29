#!/usr/bin/env python3
"""Ruby Controls v5 bridge (contract ``docs/design/controls-contract-v5.md``): Goals, Ideas, Steering and Activity
for the Ruby Controls desktop plugin. Installed beside ``ruby_controls.py`` in the Ruby profile's scripts dir and
called only by the plugin's authenticated backend:

    python ruby_controls_goals.py <describe|status|goals_show|goals_preview|goals_save|steering_preview|steering_save
                                   |ideas_preview|ideas_save>

One JSON object on stdin and on stdout. Refusals are ``{"ok": false, "code": <fixed code>}`` with exit 0; nothing
is printed to stderr. This entry is separate from ``ruby_controls.py`` on purpose: the v1-v4 settings document,
its revision and its commands are untouched.

What it does and does not do:
* Goals writes go through Ruby's own Goals Slice 1 code (``ruby_goals.run`` with actor ``controls`` = the human,
  provenance ``told``), so every validator, the WORK rules, the ``controls/goals.json`` switch and the store's write
  lock apply exactly as for ``rubyctl goals``. A save needs the digest of what was previewed and the goals revision
  (the newest ``goal_events`` id) the preview was based on.
* Steering edits the plain-language page ``workspace/PROACTIVE_PREFERENCES.md``. While the switch
  ``workspace/controls/steering.json`` is on (Controls never sets it), Ruby's check-in and daily rhythm prompts show the
  page to her local model as bounded user guidance (``ruby.steering``: user message only, never the system prompt; it
  can only narrow what she says); otherwise it is guidance for Ruby's chat agent only. Saves are CAS-checked by the
  page's sha and refused with secrets or WORK text.
* Ideas is the catalog. Without Ruby's routine engine (``ruby/ideas.py``, imported lazily) it is read-only and
  "Set up" is a chat phrase. With the engine (addendum ``docs/design/controls-contract-v5-ideas.md``) status adds the
  engine's routines, revision and capabilities, and ``ideas_preview`` / ``ideas_save`` pass one checked op to the
  engine's ``preview`` / ``commit``; the engine owns scheduling, its revision and its digest. This bridge only checks
  the op's shape (a routine's description is stored data, never instructions), refuses secrets and protected work
  text, bounds what the engine returns and never schedules anything itself. A missing or broken engine leaves every
  other command and the old read-only Ideas view unchanged.
* The overnight ideas (addendum ``docs/design/controls-contract-v5-prep.md``) can be read and marked useful or not
  useful (``ruby.prepreview``). The addendum ``docs/design/controls-contract-v5-prep-offers.md`` adds the user's on/off
  choice for sending one a day (``ruby.prep_offers``), refused while the usefulness bar is not met.
* Goal help (``ruby.goal_help``, all off until ``rubyctl goals help ... on``): ``goal_notes`` lists the open facts about
  goals (``ruby.goal_fact.view``, with this entry's clock) and the offers of legwork (``ruby.goal_offers.view``); ``goal_notes_review`` keeps
  "useful" or "not useful"; ``goal_offers_decline`` / ``goal_offers_preview`` / ``goal_offers_accept`` /
  ``goal_offers_brief`` / ``goal_offers_result`` are his side of an offer. A yes writes the brief file and returns the
  brief; nothing is started. These read Ruby's store through those two modules (``store.open_existing``: never created,
  never migrated), not through this entry's snapshot.
* Activity reads Hermes' own cron records for this profile, Ruby's tick log, outage record and source coverage
  (fixed codes and counts only, never raw errors or record content).
* Every status / preview read of Ruby's store (Goals list / show / revision, the WORK tripwire, Steering use and mutes,
  Activity) uses one private, WAL-inclusive snapshot per call (``_snapshot`` below); the profile's ``ruby.db`` and its
  sidecars are never opened by SQLite here, and a store that is, or has a sidecar that is, a link is ``unsafe_path``.
  Goal writes still go through ``ruby_goals.run_safe`` (Ruby's own write lock and validators).
Nothing in this file sends, schedules, calls a model or touches the network.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import controls, goals, secrets, store  # noqa: E402

try:   # the steering follow-up (``ruby.steering``); a Ruby package without it keeps the v5 behaviour and labels
    from ruby import steering  # noqa: E402
except ImportError:  # an older package (test_steering runs this case in a subprocess)
    steering = None

SCHEMA = "ruby-controls/v5"
CONTRACT_V5_SHA256 = "1711b4f4408324ce1688d3ee2b3b3b3d5595ac306705f484d6f7ce813f23f28b"
MAX_STDIN = 16384
STEERING_FILE = "PROACTIVE_PREFERENCES.md"
STEERING_MAX = 4000
STEERING_READ_MAX = 65536
CRON_MAX_BYTES = 1 << 20
NOTE_MAX = goals.TEXT_MAX
CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_:.\-]{0,47}$")
SOURCE_DARK = timedelta(hours=2)
TICKS_SHOWN = 12
MUTES_SHOWN = 20

OPS = {   # op -> (required fields, optional fields)
    "create": (("title", "category"), ("why", "target", "parent")),
    "update": (("goal",), ("title", "why", "target", "category", "momentum")),
    "progress": (("goal", "text"), ()),
    "note": (("goal", "text"), ()),
    "milestone_add": (("goal", "title"), ("due",)),
    "milestone_done": (("goal", "milestone"), ()),
    "complete": (("goal",), ()),
    "delete": (("goal",), ()),
}
VERB = {"milestone_add": "milestone-add", "milestone_done": "milestone-done"}
FLAG = {"goal": "--goal", "title": "--title", "category": "--category", "why": "--why", "target": "--target",
        "parent": "--parent", "momentum": "--momentum", "text": "--text", "due": "--due", "milestone": "--milestone"}

MECHANISM = {
    "goals": "enforced by Ruby (her goal store validates and writes; Controls only previews and confirms)",
    "steering": "guidance to Ruby's local model for her check-ins and daily brief, midday check and wrap-up while "
                "the steering switch (controls/steering.json) is on, and to her chat agent; it can only narrow what "
                "she says (mutes, thumbs-down drops, caps, hours and every other gate stay enforced in code)"
    if steering is not None else
    "guidance to Ruby's chat agent (no Ruby code reads this page yet; mutes and thumbs-down drops are the enforced part)",
    "ideas": "guidance only: Ruby has no recipe engine yet; set-up happens in chat and every recurring job needs "
             "your yes naming its schedule",
}
IDEAS_ENGINE_MECHANISM = (
    "Cards marked as routines run on Ruby's own schedule only after you preview and approve the named schedule here; "
    "each run keeps its result local and shows it in Ideas (no new messages are sent). Other cards are set up in "
    "chat. A custom routine's description is a recurring check-in you wrote, kept as text, never run as instructions.")

# Ideas: the seed recipes of the Goals + Ideas design (section 5), in Ruby's own words. None is built as code yet,
# so every card is "chat_only": the plugin shows the phrase to send; nothing is installed or scheduled from here.
IDEAS = (
    {"id": "inbox-triage", "title": "Inbox triage", "category": "mail",
     "one_liner": "Sort recent mail into a short list of what needs you.",
     "reads": ["mail"], "creates": ["two scans a day", "a note in your brief"],
     "never_without_yes": ["send", "unsubscribe", "archive", "delete", "click links"]},
    {"id": "morning-plan", "title": "Morning plan", "category": "planning",
     "one_liner": "One short plan for the day from your calendar, tasks and goals.",
     "reads": ["calendar", "todoist", "goals", "mail summary"], "creates": ["one daily message"],
     "never_without_yes": ["any Todoist or calendar change"]},
    {"id": "subscription-finder", "title": "Subscription finder", "category": "money",
     "one_liner": "Find subscriptions and price rises in bill-like mail.",
     "reads": ["mail (bodies of bill-like mail)", "bills register"],
     "creates": ["a monthly rescan", "renewal tracking items"],
     "never_without_yes": ["cancel", "unsubscribe", "contact a provider"]},
    {"id": "bill-watcher", "title": "Bill and renewal watcher", "category": "money",
     "one_liner": "Remind you before bills and renewals are due.",
     "reads": ["bills register", "bill mail"], "creates": ["pre-due reminders"],
     "never_without_yes": ["pay", "change autopay"]},
    {"id": "habit-nudge", "title": "Habit nudge", "category": "goals",
     "one_liner": "At most one timed nudge a day for a goal habit.",
     "reads": ["goals", "calendar"], "creates": ["at most one nudge a day"], "never_without_yes": []},
    {"id": "savings-check-in", "title": "Savings check-in", "category": "goals",
     "one_liner": "Check in on your savings goals using the progress you log with Ruby.",
     "reads": ["goal log (what you report)"], "creates": ["a recurring check-in"],
     "never_without_yes": ["move money", "contact a provider"]},
    {"id": "overnight-report", "title": "Overnight job, breakfast report", "category": "research",
     "one_liner": "One research run overnight, reported in your morning brief.",
     "reads": ["your chat request", "web (no work details)"], "creates": ["one overnight run"],
     "never_without_yes": ["buy", "book", "submit forms"]},
    {"id": "package-tracking", "title": "Package and flight tracking", "category": "tracking",
     "one_liner": "Keep an eye on a delivery or flight until it resolves.",
     "reads": ["mail", "calendar", "web status pages"], "creates": ["a tracking item", "a day-of check"],
     "never_without_yes": []},
)
EMAIL_RULE = ("Never send an email autonomously. Every send requires explicit, per-message approval in the same "
              "conversation turn.")

# Ideas routines (addendum ``ruby-controls/v5-ideas``): Ruby's engine ``ruby/ideas.py`` exports exactly
# ``view(home) -> dict``, ``preview(home, op, base_revision) -> dict`` and ``commit(home, op, base_revision, digest)
# -> dict``. It is imported lazily, so a Ruby package without it (or with a broken one) keeps the read-only Ideas.
IDEAS_CONTRACT = "ruby-controls/v5-ideas"
IDEAS_CONTRACT_SHA256 = "2b0a17b817629da4662677cd6aa142775a16d0ae522c30746dffde2686fa50ba"   # docs/design/controls-contract-v5-ideas.md
IDEAS_ENGINE = "v1"
PREP_OFFERS_CONTRACT = "ruby-controls/v5-prep-offers"
PREP_OFFERS_CONTRACT_SHA256 = "00017e7f26bb80ee605672241565846ada9d7d82fa8400c8ad4efc807d30f2fb"   # docs/design/controls-contract-v5-prep-offers.md
CONVERSATIONS_CONTRACT = "ruby-controls/v5-conversations"
CONVERSATIONS_CONTRACT_SHA256 = "de5c2fb72c681cb29922ec4d9320916ee299ee6497a9a1dd7ae68ed9f1b5da07"
# #37: choosing today's tasks from a list without due dates (docs/design/controls-contract-v5-dayplan-picks.md)
PICKS_CONTRACT = "ruby-controls/v5-dayplan-picks"
PICKS_CONTRACT_SHA256 = "ae3c5794072104b8f48cfd6205d13b0e548e3502a869896a87326899c6889b9a"
PREP_CONTRACT = "ruby-controls/v5-prep"
PREP_CONTRACT_SHA256 = "3f1ad31e981f79e66b514e7ed8468c8a07e2c12a995db9f81ac70e711731030e"   # docs/design/controls-contract-v5-prep.md
IDEAS_OPS = {   # action -> the exact fields (all required, nothing else accepted)
    "create": ("recipe", "title", "description", "time", "days"),
    "edit": ("id", "recipe", "title", "description", "time", "days"),
    "pause": ("id",), "resume": ("id",), "remove": ("id",),
}
IDEAS_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
IDEAS_TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
IDEAS_DAYS_RE = re.compile(r"^(?:daily|weekdays|weekly:(?:mon|tue|wed|thu|fri|sat|sun))$")
IDEAS_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,63}$")
IDEAS_RECIPE_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,47}$")
IDEAS_REV_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
IDEAS_DIGEST_RE = re.compile(r"^[A-Za-z0-9_.:\-]{16,128}$")
IDEAS_TITLE_MAX = 200
IDEAS_DESCRIPTION_MAX = 2000
IDEAS_RESULT_MAX = 4000
IDEAS_LAST_RUN_MAX = 64
IDEAS_CAPABILITY_MAX = 400
IDEAS_ROUTINES_MAX = 100
IDEAS_CAPABILITIES_MAX = 64
IDEAS_EFFECTS_MAX = 24
IDEAS_EFFECT_MAX = 600


class Refusal(Exception):
    def __init__(self, code: str, **detail):
        super().__init__(code)
        self.code, self.detail = code, detail


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("RUBY_NOW must carry a UTC offset")
        return dt
    return datetime.now(timezone.utc)


def _digest(doc) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _code(v) -> str | None:
    return v if isinstance(v, str) and CODE_RE.match(v) else (None if v in (None, "") else "error")


# ---------------------------------------------------------------- read-only store access
# Every status / preview read of Ruby's store (Goals, WORK check, Steering, mutes, Activity) goes through ONE private
# snapshot per entry call; nothing here opens the profile's ruby.db with SQLite. SQLite's own mode=ro open of an idle
# WAL database creates ruby.db-wal / -shm, and a writable open checkpoints and removes a committed WAL on close.
# The snapshot: pin the workspace with O_NOFOLLOW directory fds, require ruby.db and every sidecar to be absent or a
# plain single-link file, copy ruby.db and its committed WAL through O_NOFOLLOW fds into a fresh 0700 temp dir, and
# accept it only if the source's identity, size, mtime and ctime are unchanged across the copy (else retry, then
# ``store_busy``). SQLite recovers the copied WAL (committed frames only) and folds it into the private copy, which is
# reopened ``immutable`` read-only and unlinked; the source bytes and directory are never touched. A rollback journal,
# sidecars without a database or a snapshot that keeps changing are refused, never read around.
# Native Windows has no directory fds or O_NOFOLLOW: every directory from the drive root to the workspace must be a
# real directory (no symlink, junction or other reparse point), each store file a plain single-link file whose opened
# handle matches its lstat identity before and after a binary copy; the chain is re-checked after the copy. The
# private dir is an owner-only (ACL) mkdtemp under the caller's TEMP, and the folded copy is loaded into an in-memory
# database before the private dir is removed (Windows cannot remove a file SQLite still holds open).

DB_SIDECARS = ("-wal", "-shm", "-journal")
SNAPSHOT_MAX_BYTES = 1 << 30
SNAPSHOT_TRIES = 3
# Native Windows (no ``dir_fd``, ``O_DIRECTORY`` or ``O_NOFOLLOW``; CRT descriptors default to text mode; an open file
# cannot be unlinked) takes the portable branch below. POSIX keeps the pinned directory-fd walk unchanged.
_PINNED = (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd
           and os.stat in os.supports_dir_fd)
_UNLINK_OPEN = os.name != "nt"   # POSIX: the open private copy may be removed; Windows: copy it into memory first
_O_INHERIT = getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOINHERIT", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)   # Windows: never let the CRT translate CR/LF or stop at Ctrl-Z
_O_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
_O_SRC = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | _O_INHERIT | _O_BINARY
_O_DST = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | _O_INHERIT | _O_BINARY
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
# Windows: ``tempfile.mkdtemp``'s mode 0o700 becomes an owner-only ACL from these releases (CVE-2024-4030 fix).
_WIN_PRIVATE_MKDTEMP = sys.version_info >= (3, 13) or (3, 12, 4) <= sys.version_info[:3] < (3, 13) \
    or (3, 11, 10) <= sys.version_info[:3] < (3, 12)
_SNAP: dict = {}   # one snapshot per entry call: str(data) -> sqlite3.Connection | None


class _Moved(Exception):
    """The source changed while it was copied."""


def _linkish(st) -> bool:
    """A symlink or, on Windows, any reparse point (junction, mount point, symlink, cloud placeholder ...): never
    followed or read around. ``lstat`` on Windows reports a junction as a plain directory, hence the attribute."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _real_dir(st) -> bool:
    return stat.S_ISDIR(st.st_mode) and not _linkish(st)


def _single(st) -> bool:
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not _linkish(st)


def _db_names(data: Path) -> tuple[str, ...]:
    base = store.db_path(data).name
    return (base, *(base + s for s in DB_SIDECARS))


def _db_paths_ok(data: Path) -> bool:
    """ruby.db and its -wal / -shm / -journal: each absent or a regular, non-symlink, single-link file (a link to a
    sibling profile's store would otherwise be read, or written, as Ruby's). lstat only: never opens or repairs."""
    for name in _db_names(data):
        try:
            st = (Path(data) / name).lstat()
        except FileNotFoundError:
            continue
        if not _single(st):
            return False
    return True


def _chain(path: Path) -> Path:
    """Portable (Windows) stand-in for ``_pin_dir``: every component of the absolute path, root first, is a real
    directory (lstat: no symlink, junction or other reparse point). Open files below it keep it from being renamed
    on Windows; the snapshot re-checks the chain after copying."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise Refusal("unsafe_path")
    try:
        for p in (*reversed(path.parents), path):
            if not _real_dir(p.lstat()):
                raise Refusal("unsafe_path")
    except FileNotFoundError:
        raise Refusal("no_workspace") from None
    except OSError:
        raise Refusal("unsafe_path") from None
    return path


def _open_in(d, name: str, flags: int, mode: int = 0o777) -> int:
    """Open ``name`` in a pinned directory fd (POSIX) or a checked directory path (Windows)."""
    if isinstance(d, int):
        return os.open(name, flags, mode, dir_fd=d)
    return os.open(os.path.join(d, name), flags, mode)


def _lstat_in(d, name: str):
    if isinstance(d, int):
        return os.stat(name, dir_fd=d, follow_symlinks=False)
    return os.lstat(os.path.join(d, name))


def _pin_dir(path: Path) -> int:
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise Refusal("unsafe_path")
    fd = None
    try:
        for part in path.parts:
            nfd = os.open(part, _O_DIR, dir_fd=fd)
            if fd is not None:
                os.close(fd)
            fd = nfd
    except FileNotFoundError:
        if fd is not None:
            os.close(fd)
        raise Refusal("no_workspace") from None
    except OSError:
        if fd is not None:
            os.close(fd)
        raise Refusal("unsafe_path") from None
    assert fd is not None
    return fd


def _ident(st, full: bool):
    if not _single(st):
        raise Refusal("unsafe_path")
    if not _PINNED:   # Windows: name lstat and handle fstat agree on dev / ino / size / mtime; ctime's meaning varies
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) if full else (st.st_dev, st.st_ino)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns) if full else (st.st_dev, st.st_ino)


def _stamps(dfd, names) -> tuple:
    """(db, wal, shm, journal). Content stamps for db / wal; identity only for -shm (readers update it)."""
    out = []
    for i, name in enumerate(names):
        try:
            st = _lstat_in(dfd, name)
        except FileNotFoundError:
            out.append(None)
            continue
        out.append(_ident(st, i < 2))
    return tuple(out)


def _copy(src_dfd, name: str, dst_dfd, want: tuple) -> None:
    """Copy one store file into the private dir. POSIX opens it ``O_NOFOLLOW`` in the pinned dir; Windows opens the
    checked path (the lstat stamp ``want`` already refused a link or reparse point) and the handle's own identity
    must equal that stamp, before and after the copy, or the copy is discarded."""
    fd = _open_in(src_dfd, name, _O_SRC)
    try:
        if _ident(os.fstat(fd), True) != want:
            raise _Moved
        out = _open_in(dst_dfd, name, _O_DST, 0o600)
        try:
            left = want[2]
            while True:
                chunk = os.read(fd, 1 << 20)
                if not chunk:
                    break
                left -= len(chunk)
                if left < 0:
                    raise _Moved
                view = memoryview(chunk)
                while view:
                    view = view[os.write(out, view):]
            if left:
                raise _Moved
        finally:
            os.close(out)
        if _ident(os.fstat(fd), True) != want:
            raise _Moved
    finally:
        os.close(fd)


def _private_dir() -> str:
    base = os.environ.get("TMPDIR")
    if hasattr(os, "geteuid"):
        tmp = tempfile.mkdtemp(prefix="ruby-controls-ro-", dir=base if base and os.path.isabs(base) else None)
        st = os.lstat(tmp)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise Refusal("store_busy")
        return tmp
    # Windows: no uid or mode bits. Only an explicit, absolute, real temp dir (the plugin passes the user's own
    # TEMP), never tempfile's fallback to the working directory (the profile home), and only on a Python whose
    # mkdtemp applies an owner-only ACL.
    base = base or os.environ.get("TEMP") or os.environ.get("TMP")
    if not _WIN_PRIVATE_MKDTEMP or not base or not os.path.isabs(base):
        raise Refusal("store_busy")
    try:
        if not _real_dir(os.lstat(base)):
            raise Refusal("store_busy")
        tmp = tempfile.mkdtemp(prefix="ruby-controls-ro-", dir=base)
        if not _real_dir(os.lstat(tmp)):
            shutil.rmtree(tmp, ignore_errors=True)
            raise Refusal("store_busy")
    except OSError:
        raise Refusal("store_busy") from None
    return tmp


def _materialize(copy: Path) -> sqlite3.Connection:
    """Fold the copied WAL into the private copy (SQLite's own recovery: committed frames only), then reopen it
    immutable / query-only. Runs only on the private copy. Where an open file cannot be removed (Windows), the
    folded copy is loaded into a private in-memory database and closed, so no copy outlives this call."""
    w = sqlite3.connect(str(copy), timeout=0, isolation_level=None)
    try:
        if w.execute("PRAGMA journal_mode = DELETE").fetchone()[0] != "delete":
            raise Refusal("store_busy")
    finally:
        w.close()
    if any(os.path.lexists(str(copy) + s) for s in DB_SIDECARS):
        raise Refusal("store_busy")
    conn = sqlite3.connect(copy.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0)
    try:
        if not _UNLINK_OPEN:
            mem = sqlite3.connect(":memory:", timeout=0)
            try:
                conn.backup(mem)
            except BaseException:
                mem.close()
                raise
            conn.close()
            conn = mem
        conn.execute("PRAGMA query_only = 1")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except BaseException:
        conn.close()
        raise
    conn.row_factory = sqlite3.Row
    return conn


def _snapshot(data: Path) -> sqlite3.Connection | None:
    """A private, read-only, WAL-inclusive copy of ``data/ruby.db``; ``None`` when there is no store."""
    names = _db_names(data)
    dfd = _pin_dir(data) if _PINNED else _chain(data)
    try:
        for attempt in range(SNAPSHOT_TRIES):
            before = _stamps(dfd, names)
            if before[0] is None:
                if any(before[1:]):
                    raise Refusal("store_busy")    # sidecars without a database: never guess
                return None
            if before[3] is not None:
                raise Refusal("store_busy")        # a rollback journal: a write in progress or a crash to recover
            if before[0][2] + (before[1][2] if before[1] else 0) > SNAPSHOT_MAX_BYTES:
                raise Refusal("store_busy")
            tmp = _private_dir()
            try:
                tfd = os.open(tmp, _O_DIR) if _PINNED else tmp
                try:
                    _copy(dfd, names[0], tfd, before[0])
                    if before[1] is not None:
                        _copy(dfd, names[1], tfd, before[1])
                    if _stamps(dfd, names) != before:
                        raise _Moved
                    if not _PINNED:
                        _chain(data)               # Windows: the directory chain is still links-free
                finally:
                    if _PINNED:
                        os.close(tfd)
                return _materialize(Path(tmp) / names[0])   # open before the private files are removed below
            except _Moved:
                pass
            except sqlite3.Error:
                raise Refusal("store_busy") from None
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            time.sleep(0.05 * (attempt + 1))
        raise Refusal("store_busy")
    finally:
        if _PINNED:
            os.close(dfd)


@contextlib.contextmanager
def _store(data: Path):
    """The entry call's shared snapshot connection (or ``None``: no store). Callers never close it."""
    key = str(data)
    if key not in _SNAP:
        if not _db_paths_ok(data):
            raise Refusal("unsafe_path")
        _SNAP[key] = _snapshot(data)
    yield _SNAP[key]


def _drop_snapshots() -> None:
    """After a write (the next read must see it) and at the end of every entry call."""
    while _SNAP:
        conn = _SNAP.popitem()[1]
        if conn is not None:
            conn.close()


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def goals_revision(data: Path) -> int:
    with _store(data) as conn:
        if conn is None:
            return 0
        # every goal write leaves a goal_events row, except a progress entry (goal_entries): both ids only grow
        return sum(int(conn.execute(f"SELECT coalesce(max(id), 0) FROM {t}").fetchone()[0])
                   for t in ("goal_events", "goal_entries") if _has(conn, t))


# ---------------------------------------------------------------- describe

def describe() -> dict:
    eng, _why = ideas_engine()
    out = {"schema": SCHEMA, "contract_sha256": CONTRACT_V5_SHA256,
           "kinds": ["goals", "steering"] + (["ideas"] if eng is not None else []),
           "read_only": (["ideas", "activity"] if eng is None else ["activity"]),
           "mechanism": {**MECHANISM, **({"ideas": IDEAS_ENGINE_MECHANISM} if eng is not None else {})},
           "goals": {"ops": sorted(OPS), "categories": list(goals.CATEGORIES), "momentum": list(goals.MOMENTUM),
                     "title_max": goals.TITLE_MAX, "why_max": goals.WHY_MAX, "text_max": NOTE_MAX,
                     "milestone_max": goals.MILESTONE_MAX, "subgoal_levels": 1, "provenance": "told",
                     "reopen": False, "goal_jobs": False},
           "steering": {"max_chars": STEERING_MAX, "file": STEERING_FILE},
           "codes": ["goals_off", "goals_config", "no_store", "store_version", "invalid:op", "invalid:field",
                     "invalid:goal", "stale_revision", "digest_mismatch", "steering_secret", "work_content",
                     "invalid:steering", "not_found", "wrong_profile", "unsafe_path"]}
    out["conversations_contract"] = {"schema": CONVERSATIONS_CONTRACT, "sha256": CONVERSATIONS_CONTRACT_SHA256}
    out["prep_contract"] = {"schema": PREP_CONTRACT, "sha256": PREP_CONTRACT_SHA256}
    out["prep_offers_contract"] = {"schema": PREP_OFFERS_CONTRACT, "sha256": PREP_OFFERS_CONTRACT_SHA256}
    out["dayplan_picks_contract"] = {"schema": PICKS_CONTRACT, "sha256": PICKS_CONTRACT_SHA256}
    out["calendar_contract"] = {"schema": "ruby-controls/v5-calendar", "sha256": "2900886790ee85bab0d80cd6409a45f146d9e39c26165adc182310fc793097b0"}
    if eng is not None:   # only a Ruby whose package carries the engine names the addendum
        out["ideas_contract"] = {"schema": IDEAS_CONTRACT, "sha256": IDEAS_CONTRACT_SHA256}
        out["ideas"] = {"engine": IDEAS_ENGINE, "actions": {a: list(f) for a, f in IDEAS_OPS.items()},
                        "days": ["daily", "weekdays"] + [f"weekly:{d}" for d in IDEAS_DAYS], "time": "HH:MM local",
                        "title_max": IDEAS_TITLE_MAX, "description_max": IDEAS_DESCRIPTION_MAX}
        out["codes"] = out["codes"] + ["needs_ideas_engine", "engine_error", "ideas_secret", "invalid:base_revision",
                                       "invalid:digest"]
    return out


# ---------------------------------------------------------------- goals

def _goals_run(data: Path, argv: list[str]) -> dict:
    """A goal WRITE through Ruby's own entry (its write lock and validators); the next read takes a new snapshot."""
    import ruby_goals
    try:
        doc, _rc = ruby_goals.run_safe(argv, actor="controls", data=data)
    finally:
        _drop_snapshots()
    return doc


def _goals_read(data: Path, verb: str, key: str | None = None) -> dict:
    """``list`` / ``show`` with Ruby's own goal code (``ruby_goals.run``'s read path: switch, schema, timezone), on
    the entry's private snapshot and never writable: a status read does not adopt an outside notes edit (it only
    reports it, as with the switch off); Ruby's next goal write or chat read adopts it."""
    import ruby_goals
    with _store(data) as conn:
        if conn is None:
            return {"ok": False, "code": "no_store"}
        try:
            goals.load_switch(data)
            if store.schema_version(conn) != store.SCHEMA_VERSION:
                return {"ok": False, "code": "store_version"}
            now = _now()
            ctx = goals.Ctx(conn=conn, data=data, now=now, actor="controls", writable=False,
                            tz=ruby_goals._tz(data, now))
            if verb == "list":
                return {"ok": True, **goals.list_goals(ctx, "all")}
            return {"ok": True, **goals.show(ctx, key)}
        except goals.GoalError as exc:
            return {"ok": False, "code": exc.code}
        except Refusal:
            raise
        except Exception as exc:  # noqa: BLE001 — as ruby_goals.run_safe: a fixed code, never a trace
            return {"ok": False, "code": f"internal:{type(exc).__name__}"}


def goals_view(data: Path) -> dict:
    try:
        switch = goals.load_switch(data)
    except goals.GoalError as exc:
        switch = exc.code
    doc = _goals_read(data, "list")
    out = {"switch": switch, "writable": switch == "on", "revision": goals_revision(data)}
    try:   # goal help (``ruby.goal_help``): named only while the goal check at entry is on, so off reads as before
        from ruby import goal_help
        if goal_help.load(data)["check"]:
            out["check"] = "on"
    except ImportError:   # an older Ruby package
        pass
    if not doc.get("ok"):
        return {**out, "ok": False, "code": doc.get("code")}
    rows = doc["goals"]
    return {**out, "ok": True, "goals": rows, "active": sum(1 for g in rows if g["status"] == "active"),
            "completed": sum(1 for g in rows if g["status"] == "completed")}


def goals_show(data: Path, payload: dict) -> dict:
    key = payload.get("goal")
    if not isinstance(key, str) or not key or len(key) > goals.SLUG_MAX:
        raise Refusal("invalid:goal")
    doc = _goals_read(data, "show", key)
    if not doc.get("ok"):
        raise Refusal(doc.get("code") or "not_found")
    return {"goal": doc["goal"], "revision": goals_revision(data)}


def _clean(v, field: str):
    if not isinstance(v, (str, int)) or isinstance(v, bool):
        raise Refusal("invalid:field", field=field)
    v = str(v).strip()
    if not v or len(v) > 2000:
        raise Refusal("invalid:field", field=field)
    return v


def normalize_op(op) -> dict:
    if not isinstance(op, dict) or op.get("op") not in OPS:
        raise Refusal("invalid:op")
    req, opt = OPS[op["op"]]
    if set(op) - {"op", *req, *opt}:
        raise Refusal("invalid:field", field=sorted(set(op) - {"op", *req, *opt})[0])
    out = {"op": op["op"]}
    for f in req:
        if op.get(f) in (None, ""):
            raise Refusal("invalid:field", field=f)
        out[f] = _clean(op[f], f)
    for f in opt:
        if op.get(f) not in (None, ""):
            out[f] = _clean(op[f], f)
    if op["op"] == "update" and len(out) == 2:
        raise Refusal("invalid:field", field="nothing_to_change")
    try:   # format checks with Ruby's own validators (the save re-validates everything under the write lock)
        if "title" in out:
            out["title"] = goals.v_text(out["title"], goals.MILESTONE_MAX) if out["op"] == "milestone_add" \
                else goals.v_title(out["title"])
        if "category" in out:
            out["category"] = goals.v_category(out["category"])
        if "why" in out:
            out["why"] = goals.v_why(out["why"])
        for f in ("target", "due"):
            if f in out:
                out[f] = goals.v_date(out[f])
        if "momentum" in out:
            out["momentum"] = goals.v_momentum(out["momentum"])
        if "text" in out:
            out["text"] = goals.v_text(out["text"])
    except goals.GoalError as exc:
        raise Refusal(exc.code) from None
    if out["op"] == "milestone_done" and not out["milestone"].isdigit():
        raise Refusal("invalid:field", field="milestone")
    return out


def _argv(n: dict) -> list[str]:
    argv = [VERB.get(n["op"], n["op"])]
    for k, v in n.items():
        if k != "op":
            argv.append(f"{FLAG[k]}={v}")   # one word, so a text that starts with "-" is never read as an option
    return argv + ["--provenance", "told"]


def _effects(data: Path, n: dict) -> list[str]:
    op = n["op"]
    if op == "create":
        bits = [n["category"]] + ([f"by {n['target']}"] if n.get("target") else []) \
            + ([f"subgoal of {n['parent']}"] if n.get("parent") else [])
        return [f"Create the goal \u201c{n['title']}\u201d ({', '.join(bits)}) and its notes page.",
                "Recorded as you said it (provenance: told). Nothing is scheduled."]
    g = goals_show(data, {"goal": n["goal"]})["goal"]
    name = f"\u201c{g['title']}\u201d"
    if op == "update":
        return [f"Change {name}: " + "; ".join(f"{k} {g.get('target_date' if k == 'target' else k)!r} \u2192 {v!r}"
                                               for k, v in n.items() if k not in ("op", "goal")) + "."]
    if op == "progress":
        return [f"Add a dated progress entry to {name} (you said)."]
    if op == "note":
        return [f"Append a dated line to {name}'s notes page (you said)."]
    if op == "milestone_add":
        return [f"Add the milestone \u201c{n['title']}\u201d" + (f" due {n['due']}" if n.get("due") else "")
                + f" to {name}."]
    if op == "milestone_done":
        ms = [m for m in g["milestones"] if str(m["id"]) == n["milestone"]]
        if not ms:
            raise Refusal("not_found", field="milestone")
        return [f"Mark the milestone \u201c{ms[0]['title']}\u201d of {name} done (by you)."]
    if op == "complete":
        return [f"Mark {name} completed (closed by you). There is no reopen in this version."]
    subs = g.get("subgoals") or []
    return [f"Delete {name}" + (f" and its subgoals {', '.join(subs)}" if subs else "") + ".",
            "Goal-owned jobs: none (Ruby has no goal jobs yet), so nothing else is deleted.",
            "The notes page stays on disk."]


def goals_preview(data: Path, payload: dict) -> dict:
    n = normalize_op(payload.get("op"))
    if goals.load_switch(data) != "on":
        raise Refusal("goals_off")
    _work_check(data, _now(), "\n".join(n.get(f, "") for f in ("title", "why", "text")))
    return {"kind": "goals", "normalized": n, "digest": _digest(n), "revision": goals_revision(data),
            "effects": _effects(data, n)}


def goals_save(data: Path, payload: dict) -> dict:
    n = normalize_op(payload.get("op"))
    if payload.get("digest") != _digest(n):
        raise Refusal("digest_mismatch")
    cur = goals_revision(data)
    if payload.get("base_revision") != cur:
        raise Refusal("stale_revision", current_revision=cur)
    doc = _goals_run(data, _argv(n))
    if not doc.get("ok"):
        raise Refusal(doc.get("code") or "internal")
    res = {k: doc[k] for k in ("line", "lines") if k in doc}
    slug = (doc.get("goal") or {}).get("slug") if isinstance(doc.get("goal"), dict) else None
    return {"kind": "goals", "saved": True, "revision": goals_revision(data), **res,
            **({"goal": slug} if slug else {})}


# ---------------------------------------------------------------- steering

def _steering_path(data: Path) -> Path:
    return Path(data) / STEERING_FILE


def _read_steering(data: Path) -> tuple[str | None, str]:
    p = _steering_path(data)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return None, "absent"
    if _linkish(st) or not stat.S_ISREG(st.st_mode) or st.st_size > STEERING_READ_MAX:
        raise Refusal("unsafe_path")
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal("invalid:steering") from None
    return text, hashlib.sha256(raw).hexdigest()


def _mutes(data: Path, now: datetime) -> dict:
    with _store(data) as conn:
        if conn is None:
            return {"ok": False, "code": "no_store"}
        out = {"ok": True, "mutes": [], "mutes_total": 0, "rhythm_mutes": []}
        if _has(conn, "mutes"):
            out["mutes_total"] = conn.execute("SELECT count(*) FROM mutes").fetchone()[0]
            out["mutes"] = [{"kind": _code(r["namespace"]) or "error", "source": _code(r["source"]) or "error",
                             "muted_at": r["muted_at"]}
                            for r in conn.execute("SELECT namespace, source, muted_at FROM mutes "
                                                  "ORDER BY muted_at DESC LIMIT ?", (MUTES_SHOWN,))]
        if _has(conn, "rhythm_mutes"):
            out["rhythm_mutes"] = [{"slot": r["slot"], "muted_at": r["muted_at"]} for r in conn.execute(
                "SELECT slot, muted_at FROM rhythm_mutes WHERE cleared_at IS NULL ORDER BY muted_at DESC")]
        return out


STEERING_UNUSED = {   # ruby.steering.load code -> why Ruby's prompts run as if there were no page (fixed text)
    "absent": "no page is saved yet", "empty": "the page is empty", "unsafe_path": "the page is not a regular file",
    "invalid": "the page is not plain text within 4,000 characters", "secret": "the page looks like it holds a secret",
    "work_text": "the page repeats a protected work item", "too_long": "the page is too long once prepared",
    "no_store": "Ruby has no store yet", "error": "the page could not be checked",
}


def steering_use(data: Path, now: datetime) -> dict:
    """Whether Ruby's check-in / daily rhythm prompts would show the page now (``ruby.steering.load``, the same code
    the tick runs; read-only store), as a fixed code and a plain label. Never the page text. Without the steering
    module (an older Ruby package) the v5 label, unchanged."""
    if steering is None:
        return {"mechanism": MECHANISM["steering"]}
    sw = steering.switch(data)
    if sw != "on":
        why = "the steering switch file is invalid" if sw == "config" else "the steering switch is off"
        return {"switch": sw, "in_ruby_prompts": False, "use_code": sw,
                "mechanism": f"Not read by Ruby's check-ins or daily messages ({why}, controls/steering.json): "
                             f"guidance to her chat agent only. Mutes and thumbs-down drops are the enforced part."}
    with _store(data) as conn:
        section, code = steering.load(conn, data, now)
    if section is not None:
        return {"switch": sw, "in_ruby_prompts": True, "use_code": "ok",
                "mechanism": "In use: Ruby's check-ins and daily brief, midday check and wrap-up show this page to "
                             "her local model as guidance. It can only narrow what she says; mutes, thumbs-down "
                             "drops, caps, hours, HOLD/STOP and every other gate stay enforced in code."}
    return {"switch": sw, "in_ruby_prompts": False, "use_code": code,
            "mechanism": f"Not in use right now ({STEERING_UNUSED.get(code, 'not usable')}): Ruby's check-ins and "
                         f"daily messages run as if there were no page. Mutes and thumbs-down drops are the enforced "
                         f"part."}


def steering_view(data: Path, now: datetime) -> dict:
    try:
        text, sha = _read_steering(data)
    except Refusal as exc:
        return {"ok": False, "code": exc.code, "mutes": _mutes(data, now)}
    return {"ok": True, "exists": text is not None, "text": (text or "")[:STEERING_MAX], "sha": sha,
            "chars": len(text or ""), "too_long": len(text or "") > STEERING_MAX, "max_chars": STEERING_MAX,
            **steering_use(data, now), "mutes": _mutes(data, now)}


def _work_check(data: Path, now: datetime, text: str) -> None:
    """The protected-phrase tripwire on the entry's private snapshot (committed WAL rows included). A store at an
    unexpected schema is still checked (``goals._snapshots`` tolerates a missing table); no store: nothing to echo."""
    with _store(data) as conn:
        if conn is None:
            return   # no store, no protected records to echo
        try:
            ctx = goals.Ctx(conn=conn, data=data, now=now, actor="controls", writable=False, tz=ZoneInfo("UTC"))
            for line in text.splitlines():
                goals.check_work_text(ctx, line)
        except goals.GoalError as exc:
            raise Refusal("work_content" if exc.code.startswith("work") else exc.code) from None


def normalize_steering(text, data: Path, now: datetime) -> str:
    if not isinstance(text, str):
        raise Refusal("invalid:steering")
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(t) > STEERING_MAX or any(ord(c) < 32 and c not in "\n\t" for c in t) or "\x7f" in t:
        raise Refusal("invalid:steering")
    t = t.rstrip() + ("\n" if t.strip() else "")
    if secrets.contains(t):
        raise Refusal("steering_secret")
    _work_check(data, now, t)
    return t


def steering_preview(data: Path, payload: dict, now: datetime) -> dict:
    t = normalize_steering(payload.get("text"), data, now)
    cur, sha = _read_steering(data)
    if steering is None:
        use = MECHANISM["steering"]
    elif steering.switch(data) == "on":
        use = ("Ruby's check-ins and daily brief, midday check and wrap-up will show it to her local model as "
               "guidance (it can only narrow what she says; every gate stays enforced in code)")
    else:
        use = ("The steering switch (controls/steering.json) is not on: Ruby's check-ins and daily messages do not "
               "read it; it is guidance to her chat agent only")
    return {"kind": "steering", "normalized": t, "digest": _digest({"text": t}), "base_sha": sha,
            "effects": [f"Save {len(t)} characters to Ruby's steering page "
                        f"({'replacing' if cur is not None else 'creating'} it).", use + "."]}


def steering_save(data: Path, payload: dict, now: datetime) -> dict:
    t = normalize_steering(payload.get("text"), data, now)
    if payload.get("digest") != _digest({"text": t}):
        raise Refusal("digest_mismatch")
    _cur, sha = _read_steering(data)
    if payload.get("base_sha") != sha:
        raise Refusal("stale_revision", current_sha=sha)
    p = _steering_path(data)
    tmp = p.with_name(f".{STEERING_FILE}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY | _O_INHERIT, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:   # bytes: the saved page is exactly ``t`` (LF), also on Windows
            fh.write(t.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        _c2, sha2 = _read_steering(data)
        if sha2 != sha:   # changed between the check and the write: never overwrite someone else's edit
            raise Refusal("stale_revision", current_sha=sha2)
        _replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {"kind": "steering", "saved": True, "sha": hashlib.sha256(t.encode()).hexdigest(), "chars": len(t)}


REPLACE_TRIES = 5 if os.name == "nt" else 1   # Windows: a rename over a page another process holds open fails briefly


def _replace(src: Path, dst: Path) -> None:
    """``os.replace``; on Windows a reader holding the page open (Ruby's tick) makes it fail for a moment, so retry
    briefly and then refuse with a fixed code (the temp file is removed by the caller)."""
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if REPLACE_TRIES == 1:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise Refusal("store_busy")


# ---------------------------------------------------------------- activity, ideas

def _ideas_paths_ok(home: Path) -> bool:
    # Independently fence the bridge: status reads Activity before it asks the engine for Ideas.
    # Missing paths are normal before the first routine. Never create or repair them here.
    for rel in ("cron", "cron/output", "workspace/ideas", "scripts", "scripts/ruby"):
        with contextlib.suppress(FileNotFoundError):
            if not _real_dir((home / rel).lstat()):
                return False
    for rel in ("cron/jobs.json", "cron/.jobs.lock", "workspace/ideas/routines.json", "workspace/ideas/results.json",
                "workspace/ideas/.lock", "scripts/ruby/ideas.py", "scripts/ruby_ideas_run.py"):
        with contextlib.suppress(FileNotFoundError):
            if not _single((home / rel).lstat()):
                return False
    return True


def _cron_read_pinned(home: Path) -> bytes | None:
    """POSIX: pin each directory (``O_NOFOLLOW``) and check the opened file, not a pathname that can change after
    lstat. ``None``: unsafe."""
    with contextlib.ExitStack() as stack:
        parent = None
        for part in (*home.parts, "cron"):
            parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open("jobs.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > CRON_MAX_BYTES:
                return None
            raw = f.read(CRON_MAX_BYTES + 1)
            return None if len(raw) > CRON_MAX_BYTES else raw


def _cron_read_portable(home: Path) -> bytes | None:
    """Windows: every directory from the root to ``cron`` is real (no link, junction or reparse point), the file is a
    plain single-link file, and the opened handle is that same file (dev / ino), read in binary. ``None``: unsafe."""
    for p in (*reversed(home.parents), home, home / "cron"):
        if not _real_dir(p.lstat()):
            return None
    path = home / "cron" / "jobs.json"
    st = path.lstat()
    if not _single(st) or st.st_size > CRON_MAX_BYTES:
        return None
    fd = os.open(path, os.O_RDONLY | _O_BINARY | _O_INHERIT)
    with os.fdopen(fd, "rb") as f:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_nlink != 1 or (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            return None
        raw = f.read(CRON_MAX_BYTES + 1)
        return None if len(raw) > CRON_MAX_BYTES else raw


def _cron_jobs(home: Path) -> dict:
    unsafe = {"ok": False, "code": "unsafe_path", "jobs": []}
    if not home.is_absolute() or ".." in home.parts:
        return unsafe
    try:
        raw = _cron_read_pinned(home) if _PINNED else _cron_read_portable(home)
    except FileNotFoundError:
        return {"ok": False, "code": "no_cron_file", "jobs": []}
    except OSError:
        return unsafe
    if raw is None:
        return unsafe
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {"ok": False, "code": "cron_unreadable", "jobs": []}
    rows = doc.get("jobs", []) if isinstance(doc, dict) else []
    jobs = []
    for j in rows if isinstance(rows, list) else []:
        if not isinstance(j, dict):
            continue
        streak = j.get("failure_streak") if type(j.get("failure_streak")) is int else 0
        last = _code(j.get("last_status"))
        paused = j.get("state") == "paused" or bool(j.get("paused_at")) or j.get("enabled") is False
        state = "paused" if paused else ("failed" if last == "error" else ("ok" if last in ("ok", "success")
                                                                             else (last or "not_run")))
        jobs.append({"name": str(j.get("name") or j.get("id") or "job")[:80], "state": state,
                     "last_status": last, "failure_streak": streak, "red": streak >= 2,
                     "last_run_at": j.get("last_run_at") if isinstance(j.get("last_run_at"), str) else None,
                     "next_run_at": j.get("next_run_at") if isinstance(j.get("next_run_at"), str) else None,
                     "p0": str(j.get("name") or "").startswith("[ruby-p0]")})
    return {"ok": True, "jobs": jobs}


def _store_activity(data: Path, now: datetime) -> dict:
    with _store(data) as conn:
        if conn is None:
            return {"ticks": {"ok": False, "code": "no_store"}, "inbox": {"state": "unknown", "code": "no_store"},
                    "model_health": {"state": "unknown", "code": "no_store"}}
        out = {}
        if _has(conn, "ticks"):
            rows = conn.execute("SELECT started_at, decision, outcome, coverage FROM ticks ORDER BY started_at DESC "
                                "LIMIT 200").fetchall()
            out["ticks"] = {"ok": True, "recent": [{"at": r["started_at"], "decision": _code(r["decision"]),
                                                    "outcome": _code(r["outcome"])} for r in rows[:TICKS_SHOWN]]}
            out["inbox"] = _inbox(rows, now)
        else:
            out["ticks"] = {"ok": True, "recent": []}
            out["inbox"] = {"state": "unknown", "code": "no_ticks"}
        try:
            from ruby import outage
            out["model_health"] = outage.view(conn if _has(conn, "model_outage") else None, now)
        except Exception as exc:  # noqa: BLE001 — fixed code only
            out["model_health"] = {"state": "unknown", "code": f"internal:{type(exc).__name__}"}
        if out["ticks"]["ok"] and not out["ticks"]["recent"]:   # a store from install: nothing has checked the model yet
            out["model_health"] = {"state": "unknown", "code": "no_ticks"}
        return out


def _inbox(rows, now: datetime) -> dict:
    """The mail source as Ruby's ticks saw it: counts and fixed codes only (the ticks row holds no content)."""
    last_seen = last_ok = None
    for r in rows:
        try:
            cov = json.loads(r["coverage"]) if r["coverage"] else None
        except ValueError:
            continue
        srcs = cov.get("sources") if isinstance(cov, dict) else None
        mail = next((s for s in srcs if isinstance(s, dict) and s.get("source") == "mail"), None) \
            if isinstance(srcs, list) else None
        if mail is None:
            continue
        if last_seen is None:
            last_seen = {"at": r["started_at"], "ok": bool(mail.get("ok")), "code": _code(mail.get("error")),
                         "items": mail.get("n") if type(mail.get("n")) is int else None}
        if mail.get("ok"):
            last_ok = r["started_at"]
            break
    if last_seen is None:
        return {"state": "not_configured", "code": "mail_not_in_ticks"}
    dark = last_ok is None or now - datetime.fromisoformat(last_ok) > SOURCE_DARK
    state = "ok" if last_seen["ok"] and not dark else ("dark" if dark else "failed")
    return {"state": state, "last_check_at": last_seen["at"], "last_ok_at": last_ok, "code": last_seen["code"],
            "items": last_seen["items"], "scope": "INBOX, unread or flagged, last 24 h (Ruby's mail reader)"}


def activity_view(home: Path, data: Path, now: datetime) -> dict:
    cron = _cron_jobs(home)
    act = _store_activity(data, now)
    red = [j["name"] for j in cron["jobs"] if j["red"]]
    failing = [j["name"] for j in cron["jobs"] if j["state"] == "failed"]
    mh = act["model_health"]   # before Ruby's first check nothing is known about the model, and nothing is wrong
    alerts = len(failing) + (1 if mh.get("state") not in ("ok", None) and mh.get("code") != "no_ticks" else 0) \
        + (1 if act["inbox"].get("state") in ("dark", "failed") else 0)
    return {"cron": cron, **act, "red_jobs": red, "failing_jobs": failing, "alerts": alerts}


def ideas_view(cron: dict, extra: dict | None = None) -> dict:
    """The catalog and the ``[ruby-p0]`` jobs, as before; with the engine (``extra`` from ``ideas_extra``) also the
    engine's fields, and only the cards the engine names in ``capabilities`` become activatable routines."""
    installed = [j for j in cron.get("jobs", []) if j["p0"]]
    caps = (extra or {}).get("capabilities") if (extra or {}).get("engine") == IDEAS_ENGINE else None
    catalog = []
    for i in IDEAS:
        card = {**i, "availability": "chat_only", "approval": "per item, same conversation turn",
                "setup_phrase": f"Ruby, set up {i['title'].lower()} for me. Show me first value before "
                                f"you schedule anything.",
                **({"invariant": EMAIL_RULE} if "mail" in " ".join(i["reads"]) else {})}
        if caps and i["id"] in caps:
            card.update(availability="routine", capability=caps[i["id"]],
                        approval="preview, then your explicit approval of the named schedule")
        catalog.append(card)
    out = {"catalog": catalog, "installed": installed, "engine": "none", "mechanism": MECHANISM["ideas"]}
    if extra:
        out.update(extra)
        if extra.get("engine") == IDEAS_ENGINE:
            out["mechanism"] = IDEAS_ENGINE_MECHANISM
    return out


# ---------------------------------------------------------------- the overnight ideas

def _prep_on(data: Path) -> dict | None:
    """``None`` when the overnight pass is on, else the view that says it is not."""
    from ruby import anticipate
    try:
        cfg = anticipate.load_prep(data)
    except anticipate.ConfigError:
        return {"on": False, "code": "prep_config"}
    return None if cfg is not None and cfg["mode"] != "off" else {"on": False}


@contextlib.contextmanager
def _prep_store(data: Path, now: datetime):
    off = _prep_on(data)
    if off:
        raise Refusal(off.get("code") or "prep_off")
    with controls.zone_scope(data, now), _store(data) as conn:
        if conn is not None and store.schema_version(conn) != store.SCHEMA_VERSION:
            raise Refusal("store_version")
        yield conn


def prep_state(data: Path, now: datetime) -> dict:
    """The review's own read: apart from ``status``, because it goes through two weeks of snapshots."""
    from ruby import paths, prep_offers, prepreview
    off = _prep_on(data)
    if off:
        return {"prep": off}
    try:
        practice = paths.load_config(data)["mode"] == "shadow"
    except paths.ConfigError:
        practice = False        # not known: nothing is claimed about it
    with _prep_store(data, now) as conn:
        prep, on, why = prepreview.view(conn, now, prepreview.withholder(conn, data, now)), prep_offers.chosen(conn), None
        if on and prep["met"]:
            why = prep_offers.held(conn, now)
    # practice mode sends nothing, so there is no channel for a WORK-derived idea to wait for
    return {"prep": prep, "offers": {"on": on, "practice": practice, "held": None if practice and why == "work" else why}}


def prep_review(data: Path, payload: dict, now: datetime) -> dict:
    from ruby import prepreview
    for f in ("id", "answer"):
        if f not in payload:
            raise Refusal("invalid:field", field=f)
    extra = set(payload) - {"id", "answer"}
    if extra:
        raise Refusal("invalid:field", field=sorted(extra)[0])
    if type(payload["id"]) is not int or not 0 < payload["id"] < 1 << 53:
        raise Refusal("invalid:field", field="id")
    if payload["answer"] not in prepreview.ANSWERS:
        raise Refusal("invalid:field", field="answer")
    with _prep_store(data, now) as conn:
        if not prepreview.can_answer(conn, payload["id"], now, prepreview.withholder(conn, data, now)):
            raise Refusal("not_found")
    try:
        conn = store.open_existing(data)
        if conn is None:
            raise Refusal("no_store")
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            if not prepreview.save(conn, payload["id"], payload["answer"], now):
                raise Refusal("not_found")
            return {"kind": "prep", "saved": True, "id": payload["id"], "answer": payload["answer"],
                    **prepreview.count(conn)}
        finally:
            conn.close()
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None


def prep_offers_set(data: Path, payload: dict, now: datetime) -> dict:
    """The user's on/off choice for sending one idea a day. "On" is refused while the bar is not met."""
    from ruby import prep_offers, prepreview
    if set(payload) != {"on"} or type(payload["on"]) is not bool:
        raise Refusal("invalid:field", field="on")
    with _prep_store(data, now):     # refuses while the pass is off or the store is at another version
        pass
    try:
        conn = store.open_existing(data)
        if conn is None:
            raise Refusal("no_store")
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            if not prep_offers.choose(conn, payload["on"], now):
                raise Refusal("prep_bar")
            return {"kind": "prep_offers", "saved": True, "on": payload["on"], **prepreview.count(conn)}
        finally:
            conn.close()
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None


# ---------------------------------------------------------------- today's tasks (#37, v5-dayplan-picks)

def _today(now: datetime) -> str:
    from ruby.schedule import to_local
    return to_local(now).date().isoformat()


def dayplan_picks(data: Path, now: datetime) -> dict:
    """The undated tasks Ruby saw at its last check (nothing is read from the list here) and today's picks.
    WORK tasks are not listed."""
    from ruby.dayplan import tasklist
    day = _today(now)
    conn = store.open_existing(data)
    if conn is None:
        return {"kind": "dayplan_picks", "date": day, "max": tasklist.MAX_PICKS, "tasks": []}
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        rows = tasklist.choices(conn)
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None
    finally:
        conn.close()
    tasks = [{"ref": r["ref"], "title": str(r["title"] or "")[:200], "lane": r["lane"], "picked": r["picked_on"] == day}
             for r in rows if r["lane"] != "work"]
    return {"kind": "dayplan_picks", "date": day, "max": tasklist.MAX_PICKS, "tasks": tasks}


def dayplan_pick(data: Path, payload: dict, now: datetime) -> dict:
    """Today's picks become exactly ``refs``. Only listed (non-WORK) tasks can be picked."""
    from ruby.dayplan import tasklist
    refs = payload.get("refs") if isinstance(payload, dict) else None
    if set(payload or {}) != {"refs"} or not isinstance(refs, list) or len(refs) > tasklist.MAX_PICKS \
            or not all(isinstance(r, str) and 0 < len(r) <= 200 for r in refs):
        raise Refusal("invalid:field", field="refs")
    day = _today(now)
    try:
        conn = store.open_existing(data)
        if conn is None:
            raise Refusal("no_store")
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            listed = {r["ref"] for r in tasklist.choices(conn) if r["lane"] != "work"}
            if any(r not in listed for r in refs):
                raise Refusal("not_found")
            got = tasklist.pick(conn, refs, local_date=day, now=now)
            conn.commit()
            return {"kind": "dayplan_picks", "saved": True, "date": day, "picked": len(got)}
        finally:
            conn.close()
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None


# ---------------------------------------------------------------- ideas routines (engine bridge)

@contextlib.contextmanager
def _quiet():
    """The engine (and what it imports) must never write to this entry's stdout (one JSON object) or stderr."""
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        yield


def ideas_engine():
    """``(module, None)`` or ``(None, code)``: ``absent`` (no ``ruby/ideas.py``), ``engine_import`` (it fails to
    import), ``engine_shape`` (it lacks ``view`` / ``preview`` / ``commit``). Imported lazily, never at load time."""
    try:
        with _quiet():
            if importlib.util.find_spec("ruby.ideas") is None:
                return None, "absent"
            mod = importlib.import_module("ruby.ideas")
    except Exception:  # noqa: BLE001 — a broken engine is a fixed code, never a trace
        return None, "engine_import"
    if not all(callable(getattr(mod, f, None)) for f in ("view", "preview", "commit")):
        return None, "engine_shape"
    return mod, None


def _engine_call(fn, *args) -> dict:
    try:
        with _quiet():
            res = fn(*args)
    except Exception:  # noqa: BLE001
        raise Refusal("engine_error") from None
    if not isinstance(res, dict):
        raise Refusal("engine_error")
    return res


def _engine_refusal(res: dict) -> Refusal:
    code = res.get("code")
    return Refusal(code if isinstance(code, str) and CODE_RE.match(code) else "engine_error")


def _plain(v, cap: int, *, empty=False, newlines=False) -> bool:
    return isinstance(v, str) and (empty or v.strip() != "") and len(v) <= cap \
        and not any((ord(c) < 32 and not (newlines and c in "\n\t")) or c == "\x7f" for c in v)


def _clean_routine(r) -> dict:
    if not isinstance(r, dict):
        raise Refusal("engine_shape")
    if not (isinstance(r.get("id"), str) and IDEAS_ID_RE.match(r["id"])
            and isinstance(r.get("recipe"), str) and IDEAS_RECIPE_RE.match(r["recipe"])
            and _plain(r.get("title"), IDEAS_TITLE_MAX)
            and _plain(r.get("description"), IDEAS_DESCRIPTION_MAX, empty=True, newlines=True)
            and isinstance(r.get("time"), str) and IDEAS_TIME_RE.match(r["time"])
            and isinstance(r.get("days"), str) and IDEAS_DAYS_RE.match(r["days"])
            and type(r.get("enabled")) is bool):
        raise Refusal("engine_shape")
    out = {k: r[k] for k in ("id", "recipe", "title", "description", "time", "days", "enabled")}
    res, run = r.get("last_result"), r.get("last_run")
    if res is not None:
        if not isinstance(res, str):
            raise Refusal("engine_shape")
        res = "".join(c for c in res if c in "\n\t" or (ord(c) >= 32 and c != "\x7f"))
        if secrets.contains(res):   # a result is shown on the page: never one that looks like a credential
            out["last_result"], out["last_result_withheld"] = None, "secret"
        else:
            out["last_result"] = res if len(res) <= IDEAS_RESULT_MAX else res[:IDEAS_RESULT_MAX - 1] + "\u2026"
    if run is not None:
        if not _plain(run, IDEAS_LAST_RUN_MAX):
            raise Refusal("engine_shape")
        out["last_run"] = run
    return out


def _clean_view(got) -> dict:
    if not isinstance(got, dict) or got.get("engine") != IDEAS_ENGINE:
        raise Refusal("engine_shape")
    rev, routines, caps = got.get("revision"), got.get("routines"), got.get("capabilities")
    if not (isinstance(rev, str) and IDEAS_REV_RE.match(rev)) or not isinstance(routines, list) \
            or len(routines) > IDEAS_ROUTINES_MAX or not isinstance(caps, dict) or len(caps) > IDEAS_CAPABILITIES_MAX:
        raise Refusal("engine_shape")
    for k, v in caps.items():
        if not (isinstance(k, str) and IDEAS_RECIPE_RE.match(k)) or not _plain(v, IDEAS_CAPABILITY_MAX):
            raise Refusal("engine_shape")
    return {"engine": IDEAS_ENGINE, "revision": rev, "routines": [_clean_routine(r) for r in routines],
            "capabilities": dict(caps)}


def ideas_extra(home: Path) -> dict | None:
    """The engine's extra Ideas fields for status, bounded; ``None`` without an engine (the old view unchanged); an
    ``unavailable`` marker with a fixed code when it is broken. Read only: ``view`` is the only engine call here."""
    eng, why = ideas_engine()
    if eng is None:
        return None if why == "absent" else {"engine": "unavailable", "engine_code": why}
    try:
        got = _engine_call(eng.view, home)
        if got.get("ok") is False:
            raise _engine_refusal(got)
        return _clean_view(got)
    except Refusal as exc:
        return {"engine": "unavailable", "engine_code": exc.code}


def normalize_ideas_op(op) -> dict:
    """Shape check only (the engine validates everything again and owns ids, recipes and schedules). Values are
    passed on unchanged so the engine's digest covers exactly what the person previewed."""
    if not isinstance(op, dict) or not isinstance(op.get("action"), str) or op["action"] not in IDEAS_OPS:
        raise Refusal("invalid:op")
    want = IDEAS_OPS[op["action"]]
    extra = set(op) - {"action", *want}
    if extra:
        raise Refusal("invalid:field", field=sorted(extra)[0])
    for f in want:
        if f not in op:
            raise Refusal("invalid:field", field=f)
    ok = {"id": lambda v: isinstance(v, str) and IDEAS_ID_RE.match(v),
          "recipe": lambda v: isinstance(v, str) and IDEAS_RECIPE_RE.match(v),
          "title": lambda v: _plain(v, IDEAS_TITLE_MAX),
          "description": lambda v: _plain(v, IDEAS_DESCRIPTION_MAX, empty=True, newlines=True),
          "time": lambda v: isinstance(v, str) and IDEAS_TIME_RE.match(v),
          "days": lambda v: isinstance(v, str) and IDEAS_DAYS_RE.match(v)}
    for f in want:
        if not ok[f](op[f]):
            raise Refusal("invalid:field", field=f)
    return {"action": op["action"], **{f: op[f] for f in want}}


def _ideas_base(v) -> str:
    if not (isinstance(v, str) and IDEAS_REV_RE.match(v)):
        raise Refusal("invalid:base_revision")
    return v


def _ideas_text_check(data: Path, now: datetime, n: dict) -> None:
    text = "\n".join(n[f] for f in ("title", "description") if f in n)
    if text and secrets.contains(text):
        raise Refusal("ideas_secret")
    if text:
        _work_check(data, now, text)


def _need_engine():
    eng, why = ideas_engine()
    if eng is None:
        raise Refusal("needs_ideas_engine" if why == "absent" else "engine_error")
    return eng


def ideas_preview(home: Path, data: Path, payload: dict, now: datetime) -> dict:
    n = normalize_ideas_op(payload.get("op"))
    base = _ideas_base(payload.get("base_revision"))
    _ideas_text_check(data, now, n)
    res = _engine_call(_need_engine().preview, home, n, base)
    if res.get("ok") is not True:
        raise _engine_refusal(res)
    dg, fx = res.get("digest"), res.get("effects")
    if not (isinstance(dg, str) and IDEAS_DIGEST_RE.match(dg)) or not isinstance(fx, list) or not fx \
            or len(fx) > IDEAS_EFFECTS_MAX or not all(_plain(e, IDEAS_EFFECT_MAX) for e in fx):
        raise Refusal("engine_error")   # an approval needs a digest and plain effects to show; never a bare yes
    return {"kind": "ideas", "ideas_contract_sha256": IDEAS_CONTRACT_SHA256, "normalized": n, "base_revision": base,
            "digest": dg, "effects": list(fx)}


def ideas_save(home: Path, data: Path, payload: dict, now: datetime) -> dict:
    n = normalize_ideas_op(payload.get("op"))
    base = _ideas_base(payload.get("base_revision"))
    dg = payload.get("digest")
    if not (isinstance(dg, str) and IDEAS_DIGEST_RE.match(dg)):
        raise Refusal("invalid:digest")
    _ideas_text_check(data, now, n)
    res = _engine_call(_need_engine().commit, home, n, base, dg)
    if res.get("ok") is not True:
        raise _engine_refusal(res)
    return {"kind": "ideas", "ideas_contract_sha256": IDEAS_CONTRACT_SHA256, "saved": True}


# ---------------------------------------------------------------- goal help: notes about goals and offers of legwork
# The Overnight ideas card's "About your goals" list: at most one plain fact per goal (``ruby.goal_fact``, switch
# ``fact``) and offers of legwork (``ruby.goal_offers``, switch ``offers``); both switches live in
# ``controls/goal_help.json`` and only ``rubyctl goals help`` sets them. Every command here reads or keeps what those
# two modules already hold. None of them calls a model, builds a router, starts anything or sends anything: a yes writes
# the brief file (``goal_offers.accept``) and he pastes the brief into his main assistant himself. While a switch is off
# its commands say only ``goal_help_off``, before the payload is looked at.

GOAL_OFF = "goal_help_off"
GOAL_OFFER_ID = re.compile(r"^of[0-9a-f]{12}$")
GOAL_NOTES_SHOWN = 20                   # facts, and offers, listed at once
# A fact is the line ``ruby.goal_fact.write`` wrote: up to three steps, each a name, a result and its working with the
# date counts spelled out. The longest that module can write with ordinary words is under 3,800 characters (three
# 200-character sums of 16 date counts each, eight-word names); the recorded ones are 63 to 229. So no line it writes is
# left out for its length; anything longer is not that module's line. A fact is shown whole or not at all, never cut.
GOAL_FACT_MAX = 4000
GOAL_NEEDS_MAX, GOAL_NEED_MAX, GOAL_ANSWER_MAX = 2, 60, 200      # as ``ruby.goal_offers`` keeps them
GOAL_RESULT_ROWS, GOAL_RESULT_COLUMNS = 200, 8                   # the result table's caps, checked again here
_GOAL_CTRL = re.compile("[\x00-\x1f\x7f-\x9f]")
GOAL_OFFER_EFFECTS = [
    "Ruby writes the brief for this offer to a file in her workspace (handoffs/<offer id>/brief.md) and shows it here.",
    "Nothing is started and nothing is sent. You paste the brief into your main assistant yourself.",
]


def _goal_on(data: Path) -> dict:
    """Ruby's goal-help switches; a Ruby package without them has all three off."""
    try:
        from ruby import goal_help
    except ImportError:
        return {"check": False, "fact": False, "offers": False}
    return goal_help.load(data)


def _goal_need(data: Path, key: str) -> None:
    if _goal_on(data)[key] is not True:
        raise Refusal(GOAL_OFF)


def _goal_fields(payload: dict, fields) -> None:
    for f in fields:
        if f not in payload:
            raise Refusal("invalid:field", field=f)
    extra = set(payload) - set(fields)
    if extra:
        raise Refusal("invalid:field", field=sorted(extra)[0])


def _goal_line(v, limit: int) -> str | None:
    """One line of plain text within ``limit``, or ``None``. Never cut, never reworded."""
    if not isinstance(v, str) or _GOAL_CTRL.search(v.replace("\n", " ").replace("\t", " ")):
        return None
    s = " ".join(v.split())
    return s if 0 < len(s) <= limit else None


def _goal_facts(data: Path, now: datetime) -> list:
    from ruby import goal_fact
    out = []
    for f in goal_fact.view(data, now):
        if not isinstance(f, dict) or type(f.get("id")) is not int or not 0 < f["id"] < 1 << 53:
            continue
        text = _goal_line(f.get("text"), GOAL_FACT_MAX)
        if text is None or secrets.contains(text):
            continue
        try:
            _work_check(data, now, text)
        except Refusal:
            continue
        out.append({"id": f["id"], "text": text, "title": _goal_line(f.get("title"), goals.TITLE_MAX),
                    "day": f["day"] if isinstance(f.get("day"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["day"])
                    else None})
        if len(out) == GOAL_NOTES_SHOWN:
            break
    return out


def _goal_offer_rows(data: Path, now: datetime) -> list:
    from ruby import goal_offers
    return [{"id": o["id"], "goal": o["goal"], "state": o["state"], "text": o["text"], "needs": o["needs"],
             "returns": o["returns"], "columns": o["columns"], "expires_at": o["expires_at"],
             "result_file": o.get("result_file") is True}
            for o in goal_offers.view(data, now=now)["offers"][:GOAL_NOTES_SHOWN]]


def goal_notes(data: Path, payload: dict, now: datetime) -> dict:
    """Read-only: the open facts and the offers, each only while its switch is on. With both off: two empty lists."""
    _goal_fields(payload, ())
    on = _goal_on(data)
    return {"kind": "goal_notes", "on": {"fact": on["fact"] is True, "offers": on["offers"] is True},
            "facts": _goal_facts(data, now) if on["fact"] is True else [],
            "offers": _goal_offer_rows(data, now) if on["offers"] is True else []}


def goal_notes_review(data: Path, payload: dict, now: datetime) -> dict:
    """Keep "useful" or "not useful" for one fact. Sends nothing and turns nothing on."""
    _goal_need(data, "fact")
    _goal_fields(payload, ("id", "useful"))
    if type(payload["id"]) is not int or not 0 < payload["id"] < 1 << 53:
        raise Refusal("invalid:field", field="id")
    if type(payload["useful"]) is not bool:
        raise Refusal("invalid:field", field="useful")
    from ruby import goal_fact
    try:
        kept = goal_fact.review(data, payload["id"], payload["useful"], now)
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None
    if kept is not True:
        raise Refusal("not_found")
    return {"kind": "goal_notes", "saved": True, "id": payload["id"], "useful": payload["useful"]}


def _goal_offer_id(payload: dict, more=()) -> str:
    _goal_fields(payload, ("id", *more))
    if not isinstance(payload["id"], str) or not GOAL_OFFER_ID.match(payload["id"]):
        raise Refusal("invalid:field", field="id")
    return payload["id"]


def _goal_offer_needs(payload: dict) -> dict:
    """What he typed, one line per need, as ``goal_offers.accept`` will keep it (it checks every one again)."""
    needs = payload["needs"]
    if not isinstance(needs, dict) or len(needs) > GOAL_NEEDS_MAX:
        raise Refusal("invalid:field", field="needs")
    out = {}
    for k, v in needs.items():
        if not isinstance(k, str) or not 0 < len(k) <= GOAL_NEED_MAX or not isinstance(v, str) or _GOAL_CTRL.search(v) \
                or len(v) > GOAL_ANSWER_MAX:
            raise Refusal("invalid:field", field="needs")
        out[k] = " ".join(v.split())
    return out


def _goal_offer(fn, *args, **kw) -> dict:
    """One call into ``ruby.goal_offers``; its refusal becomes this entry's, as a fixed code."""
    try:
        res = fn(*args, **kw)
    except sqlite3.OperationalError:
        raise Refusal("store_busy") from None
    if res.get("ok") is not True:
        code = res.get("code")
        raise Refusal(GOAL_OFF if code == "off" else code if isinstance(code, str) and CODE_RE.match(code) else "internal")
    return res


def goal_offers_decline(data: Path, payload: dict, now: datetime) -> dict:
    """His "No thanks". Nothing is deleted."""
    _goal_need(data, "offers")
    oid = _goal_offer_id(payload)
    from ruby import goal_offers
    res = _goal_offer(goal_offers.decline, data, oid, now=now)
    return {"kind": "goal_offer", "saved": True, "id": oid, "state": res["state"]}


def goal_offers_preview(data: Path, payload: dict, now: datetime) -> dict:
    """What a yes would do, and the digest the yes must carry. Writes nothing."""
    _goal_need(data, "offers")
    oid = _goal_offer_id(payload, ("needs",))
    needs = _goal_offer_needs(payload)
    from ruby import goal_offers
    offer = next((o for o in goal_offers.view(data, now=now)["offers"] if o["id"] == oid), None)
    if offer is None:
        raise Refusal("not_found")
    if offer["state"] not in ("offered", "accepted"):
        raise Refusal("wrong_state")
    if set(needs) != set(offer["needs"]):
        raise Refusal("needs_mismatch")
    if not all(needs.values()):
        raise Refusal("needs_missing")
    if any(secrets.contains(v) for v in needs.values()):
        raise Refusal("needs_refused")
    _work_check(data, now, "\n".join(needs.values()))
    n = {"id": oid, "needs": needs}
    return {"kind": "goal_offer", "normalized": n, "digest": _digest(n), "state": offer["state"],
            "effects": list(GOAL_OFFER_EFFECTS)}


def goal_offers_accept(data: Path, payload: dict, now: datetime) -> dict:
    """His yes: exactly the previewed offer and answers. Ruby writes the brief file and returns the brief; she starts
    nothing."""
    _goal_need(data, "offers")
    oid = _goal_offer_id(payload, ("needs", "digest"))
    needs = _goal_offer_needs(payload)
    if payload["digest"] != _digest({"id": oid, "needs": needs}):
        raise Refusal("digest_mismatch")
    from ruby import goal_offers
    res = _goal_offer(goal_offers.accept, data, oid, needs, now=now)
    return {"kind": "goal_offer", "saved": True, "id": oid, "state": res["state"], "brief": res["brief"]}


def goal_offers_brief(data: Path, payload: dict, now: datetime) -> dict:
    """The brief of an offer he said yes to (``goal_offers.brief`` refuses any other state)."""
    _goal_need(data, "offers")
    oid = _goal_offer_id(payload)
    from ruby import goal_offers
    res = _goal_offer(goal_offers.brief, data, oid, now=now)
    return {"kind": "goal_offer", "id": oid, "brief": res["brief"]}


def goal_offers_result(data: Path, payload: dict, now: datetime) -> dict:
    """The result file as rows of text for a table (``goal_offers.read_result``: a small plain CSV or a refusal)."""
    _goal_need(data, "offers")
    oid = _goal_offer_id(payload)
    from ruby import goal_offers
    res = _goal_offer(goal_offers.read_result, data, oid, now=now)
    columns, rows = res["columns"], res["rows"]
    if len(columns) > GOAL_RESULT_COLUMNS or len(rows) > GOAL_RESULT_ROWS \
            or any(len(r) != len(columns) for r in rows) or not all(isinstance(c, str) for r in (columns, *rows) for c in r):
        raise Refusal("result_invalid")
    return {"kind": "goal_offer", "id": oid, "state": res["state"], "goal": res["goal"], "text_only": True,
            "count": len(rows), "columns": columns, "rows": rows}


GOAL_COMMANDS = {"goal_notes": goal_notes, "goal_notes_review": goal_notes_review,
                 "goal_offers_decline": goal_offers_decline, "goal_offers_preview": goal_offers_preview,
                 "goal_offers_accept": goal_offers_accept, "goal_offers_brief": goal_offers_brief,
                 "goal_offers_result": goal_offers_result}


# ---------------------------------------------------------------- entry

def run(cmd: str, payload: dict) -> dict:
    if cmd == "describe":
        return {"ok": True, **describe()}
    home = os.environ.get("HERMES_HOME")
    if not home:
        return {"ok": False, "code": "no_workspace"}
    home = Path(home)
    data = home / "workspace"
    if controls.profile_of(data) != "ruby" or home.parent.name != "profiles":
        return {"ok": False, "code": "wrong_profile"}
    unsafe = {"ok": False, "code": "unsafe_path"}
    if not home.is_absolute() or ".." in home.parts:
        return unsafe
    try:
        for path in (*reversed(home.parents), home, data):
            if not _real_dir(path.lstat()):
                return unsafe
        if cmd in ("status", "ideas_preview", "ideas_save") and not _ideas_paths_ok(home):
            return unsafe
        # Ruby's own store and its sidecars, for every command, before any reader (or Goals writer) runs.
        if not _db_paths_ok(data):
            return unsafe
    except FileNotFoundError:
        return {"ok": False, "code": "no_workspace"}
    except OSError:
        return unsafe
    try:
        return _dispatch(cmd, home, data, payload)
    finally:
        _drop_snapshots()


def _dispatch(cmd: str, home: Path, data: Path, payload: dict) -> dict:
    unsafe = {"ok": False, "code": "unsafe_path"}
    now = _now()
    if cmd == "status":
        act = activity_view(home, data, now)
        if act["cron"].get("code") == "unsafe_path":
            return unsafe
        return {"ok": True, "schema": SCHEMA, "now": store.iso(now.astimezone(timezone.utc)),
                "goals": goals_view(data), "steering": steering_view(data, now),
                "ideas": ideas_view(act["cron"], ideas_extra(home)), "activity": act}
    if cmd == "goals_show":
        return {"ok": True, **goals_show(data, payload)}
    if cmd == "goals_preview":
        return {"ok": True, **goals_preview(data, payload)}
    if cmd == "goals_save":
        return {"ok": True, **goals_save(data, payload)}
    if cmd == "steering_preview":
        return {"ok": True, **steering_preview(data, payload, now)}
    if cmd == "steering_save":
        return {"ok": True, **steering_save(data, payload, now)}
    if cmd in ("conversations_state", "conversations_save"):
        from ruby import conversations
        try:
            if cmd == "conversations_save":
                return {"ok": True, **conversations.save(data, payload)}
            summaries = None
            with _store(data) as conn:
                if conn is not None and _has(conn, "scans"):
                    row = conn.execute("SELECT stores FROM scans ORDER BY id DESC LIMIT 1").fetchone()
                    if row and row[0]:
                        try:
                            summaries = json.loads(row[0])
                        except (TypeError, ValueError):
                            summaries = None
            return {"ok": True, "conversations": conversations.view(data, summaries)}
        except conversations.ChoiceError as exc:
            return {"ok": False, "code": str(exc)}
        except controls.ControlsError as exc:
            return {"ok": False, "code": exc.code}
    if cmd == "prep_state":
        return {"ok": True, **prep_state(data, now)}
    if cmd == "prep_review":
        return {"ok": True, **prep_review(data, payload, now)}
    if cmd == "prep_offers":
        return {"ok": True, **prep_offers_set(data, payload, now)}
    if cmd in GOAL_COMMANDS:   # goal help: the "About your goals" list (facts and offers of legwork)
        return {"ok": True, **GOAL_COMMANDS[cmd](data, payload, now)}
    if cmd in ("calendar_state", "calendar_preview", "calendar_apply"):
        import calendarctl
        root = home.parent.parent
        try:
            if cmd == "calendar_state":
                if payload:
                    raise ValueError("invalid:field")
                return {"ok": True, **calendarctl.state(root)}
            if set(payload) != ({"op"} if cmd == "calendar_preview" else {"op", "revision"}):
                raise ValueError("invalid:field")
            if cmd == "calendar_preview":
                return {"ok": True, "review": calendarctl.preview(root, payload["op"])}
            return {"ok": True, "result": calendarctl.perform(root, payload["op"], expected=payload["revision"])}
        except ValueError as exc:
            code = str(exc)
            return {"ok": False, "code": code if all(c.isalnum() or c in "_:" for c in code) else "calendar_unavailable"}
        except Exception:
            return {"ok": False, "code": "calendar_unavailable"}
    if cmd == "dayplan_picks":
        return {"ok": True, **dayplan_picks(data, now)}
    if cmd == "dayplan_pick":
        return {"ok": True, **dayplan_pick(data, payload, now)}
    if cmd == "ideas_preview":
        return {"ok": True, **ideas_preview(home, data, payload, now)}
    if cmd == "ideas_save":
        return {"ok": True, **ideas_save(home, data, payload, now)}
    return {"ok": False, "code": "unknown_command"}


def _out(doc: dict) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True))
    sys.stdout.flush()
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return _out({"ok": False, "code": "usage"})
    raw = sys.stdin.read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        return _out({"ok": False, "code": "too_large"})
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return _out({"ok": False, "code": "bad_json"})
    if not isinstance(payload, dict):
        return _out({"ok": False, "code": "bad_json"})
    try:
        return _out(run(argv[1], payload))
    except Refusal as exc:
        return _out({"ok": False, "code": exc.code, **exc.detail})
    except goals.GoalError as exc:
        return _out({"ok": False, "code": exc.code})
    except Exception as exc:  # noqa: BLE001 — fixed code only, never a trace or a path
        return _out({"ok": False, "code": f"internal:{type(exc).__name__}"})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
