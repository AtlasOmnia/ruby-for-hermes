"""Ruby Ideas engine v1: approved recurring routines, run by Hermes cron, results kept locally.

Public API (Ruby Controls Ideas contract; ``home`` is Ruby's HERMES_HOME, ``<home>/workspace`` her data dir):

    view(home)                                   -> {"engine", "revision", "routines", "capabilities"}
    preview(home, op, base_revision)             -> {"ok": True, "digest", "effects"} | {"ok": False, "code"}
    commit(home, op, base_revision, digest)      -> {"ok": True, "revision"}          | {"ok": False, "code"}

Nothing else is public except :func:`runner_main` (the fixed cron script's entry, see ``ruby_ideas_run.py``).

How a routine works, enforced in code:

* A routine is one row in ``workspace/ideas/routines.json`` plus exactly one Hermes cron job created through the
  supported store API (``cron.jobs.create_job`` / ``update_job`` / ``pause_job`` / ``remove_job``,
  inside ``use_cron_store(home)``; never a raw ``jobs.json`` edit). The job is ``no_agent`` with the fixed script
  ``ruby_ideas_run.py`` (profile ``scripts/``), an empty prompt, no toolsets, local success and failure routes,
  no catch-up beyond Hermes' minimum tick tolerance and the routine's time zone pinned. No outbound messages.
* A routine runs on the zone in its row (``timezone``; absent = America/New_York, the only zone earlier versions had). A
  new routine takes the zone saved in Controls. A saved zone reaches existing routines only through
  ``rubyctl reschedule`` (:func:`move_routine`).
* Ownership binds ID, creation stamp, opaque name and the full configuration, excluding only known bookkeeping.
  Browse and preview use strict, non-repairing snapshots. Approved mutations compare again under the Hermes
  store lock. Interrupted two-store operations stop pending operator reconciliation; no tag-based cleanup.
* The runner requires a live Hermes claim and matching scheduled dispatch after activation. A manual or stale
  fire never grants a routine a slot. While any Ruby HOLD is in force it skips. Results are read-only summaries of data Ruby
  already keeps (goals, counts from the latest tick snapshot, the Bills Register) or clearly labelled check-in notes;
  the user's description is quoted as data, never followed as an instruction.
"""
from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import logging
import os
import re
import sqlite3
import stat
import sys
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import hours, planning_drafts, schedule
from . import win_io
from .win_io import fcntl  # POSIX module (None on Windows): the identity Hermes' cron.jobs must share

SCHEMA = "ruby-ideas/v1"
ENGINE = "v1"
RUNNER = "ruby_ideas_run.py"
RUNNER_SHA256 = "2f2f9ee6ba36aae87d80627b86d6fe648b226bc3e725df0dee446ad1916bf6e1"
TAG = "[ruby-idea "
DIRNAME = "ideas"
REGISTRY = "routines.json"
RESULTS = "results.json"
LOCK = ".lock"
MAX_ROUTINES = 12
TITLE_MAX = 80
DESC_MAX = 280
RESULT_MAX = 1500
FILE_MAX = 1 << 20
USED_DIGESTS = 200
RUN_WINDOW = timedelta(seconds=120)  # Hermes' minimum tick tolerance, not a lookback for missed runs
GRACE_MINUTES = 0
LOCK_TIMEOUT_S = 10.0
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
             "sat": "Saturday", "sun": "Sunday"}
CRON_DOW = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 0}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAYS_RE = re.compile(r"^(daily|weekdays|weekly:(mon|tue|wed|thu|fri|sat|sun))$")
ID_RE = re.compile(r"^r[0-9a-f]{8}$")
OPS = {
    "create": ("action", "recipe", "title", "description", "time", "days"),
    "edit": ("action", "id", "recipe", "title", "description", "time", "days"),
    "pause": ("action", "id"),
    "resume": ("action", "id"),
    "remove": ("action", "id"),
}
PROFILE = "ruby"
DESTINATION = ("Results stay on this Mac: the latest one is shown here in Ideas (Ruby's workspace, "
               "ideas/results.json). Nothing is sent to you or anyone else.")
MECHANISM = (f"How it runs: one Hermes cron job runs Ruby's fixed local script {RUNNER} (no AI agent, no tools, "
             f"no commands; output stays local). Skipped while Ruby is on HOLD.")

# recipe id -> (short label, what the routine really produces). Only these offer activation. The other catalog cards
# stay chat-only: sorting mail, subscription finding and package tracking need mail bodies, the web or an agent run,
# and an overnight research run needs an agent; none of that is in a fixed local script.
CAPABILITIES = {
    "morning-plan": ("Morning summary",
                     "A short local summary: your active goals, milestones due within a week, and how many calendar "
                     "items and tasks Ruby's latest check found. Read-only; nothing is changed or sent."),
    "bill-watcher": ("Bill check",
                     "Counts all dated active and autopay bills overdue or due within 7 days in your Bills Register. "
                     "Shows up to the first 8 by due date. Read-only: it never pays or changes autopay."),
    "habit-nudge": ("Habit check-in",
                    "A check-in note at your chosen time about the habit you describe. Ruby doesn't send it or "
                    "track whether you did it."),
    "savings-check-in": ("Savings check-in",
                         "A check-in note listing up to 5 active finance goals, their momentum and when you last logged "
                         "progress. It doesn't read any accounts or move money."),
    "custom": ("Your own check-in",
               "A recurring check-in note with the words you write, shown here at your chosen time. Ruby keeps your "
               "words as a note, not as instructions, and takes no action on them."),
}
DESC_REQUIRED = ("custom", "habit-nudge")


class IdeasError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- small helpers

def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise IdeasError("invalid:now")
        return dt
    return datetime.now(timezone.utc)


def tz_name(data=None, now: datetime | None = None) -> str:
    """Ruby's trusted local zone. No ``data``: the legacy runtime zone (routines whose row names no zone). With
    ``data``: the Controls v4 ``hours.timezone`` that ``controls.effective(data, now)`` resolved, else the legacy zone
    (v1-v3 or absent settings). Never taken from a request; ``IdeasError`` when a v4 zone is not a valid IANA zone or the stored v4 settings are invalid (``fail_closed``: never the legacy zone in their place)."""
    if data is None:
        return hours.RUNTIME_TZ
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    from . import controls             # lazy: controls is heavier and must not import Ideas back
    return effective_tz_name(controls.effective(Path(data), now))


def effective_tz_name(eff) -> str:
    """The zone of a resolved ``controls.Effective`` (see :func:`tz_name`). safety4: invalid v4 settings
    (``fail_closed``) raise ``IdeasError`` -- plan grants and mission days are refused, never put on New York."""
    if eff is not None and getattr(eff, "fail_closed", False) is True:
        raise IdeasError("invalid:hours_timezone")
    if eff is None or eff.v4 is not True:
        return hours.RUNTIME_TZ
    name = (eff.hours or {}).get("timezone")
    try:
        hours.zone(name)
    except hours.HoursError:
        raise IdeasError("invalid:hours_timezone") from None
    return name


def _tz() -> ZoneInfo:
    return ZoneInfo(tz_name())


def routine_zone(r: dict) -> str:
    return r.get("timezone") or tz_name()


def _in_zone(r: dict, zone: str) -> dict:
    """The row in ``zone``. America/New_York is stored as no zone at all: the record earlier versions wrote and read."""
    row = {k: v for k, v in r.items() if k != "timezone"}
    return row if zone == tz_name() else {**row, "timezone": zone}


def _canon(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _sha(doc) -> str:
    return hashlib.sha256(_canon(doc)).hexdigest()


def _safe_node(path: Path, *, directory=False) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    if directory:
        safe = win_io.is_dir_stat(st)
    else:
        safe = win_io.is_reg_stat(st) and st.st_nlink == 1
    if not safe:
        raise IdeasError("unsafe_path")


def check_paths(home: Path) -> None:
    """Validate before any loader, lock, chmod, output cleanup or archive operation. Missing is not a link."""
    if home.name != PROFILE or home.parent.name != "profiles":
        raise IdeasError("wrong_profile")
    try:
        if not home.is_absolute() or home.resolve() != home:
            raise IdeasError("unsafe_path")
        for rel in (".", "workspace", "workspace/ideas", "scripts", "scripts/ruby", "cron", "cron/output",
                    "cron/cancels", "cron/backups", "ruby-archive"):
            _safe_node(home / rel, directory=True)
        for rel in ("jobs.json", ".jobs.lock", "notepad.db", "notepad.db-shm", "notepad.db-wal", "notepad.db-journal",
                    "executions.db", "executions.db-shm", "executions.db-wal", "executions.db-journal"):
            _safe_node(home / "cron" / rel)
        for rel in (REGISTRY, RESULTS, LOCK):
            _safe_node(home / "workspace" / DIRNAME / rel)
        _safe_node(home / "workspace/manifest.json")
        for rel in (RUNNER, "ruby/__init__.py", "ruby/ideas.py", "ruby/win_io.py"):
            _safe_node(home / "scripts" / rel)
        output = home / "cron/output"
        if output.is_dir():
            for entry in output.iterdir():
                if win_io.is_link(entry):
                    raise IdeasError("unsafe_path")
    except (OSError, RuntimeError):
        raise IdeasError("unsafe_path") from None


def _data(home: Path) -> Path:
    check_paths(home)
    data = home / "workspace"
    if not data.is_dir():
        raise IdeasError("no_workspace")
    return data


def _dir(data: Path, create: bool) -> Path | None:
    d = data / DIRNAME
    try:
        st = os.lstat(d)
    except FileNotFoundError:
        if not create:
            return None
        os.mkdir(d, 0o700)
        st = os.lstat(d)
    if not win_io.is_dir_stat(st):
        raise IdeasError("unsafe_path")
    return d


def _read_json(path: Path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if not win_io.is_reg_stat(st) or st.st_size > FILE_MAX:
        raise IdeasError("unsafe_path")
    try:
        with os.fdopen(win_io.open_file(path, os.O_RDONLY), "rb") as fh:
            doc = json.loads(fh.read(FILE_MAX + 1).decode(), object_pairs_hook=_unique_object)
        if doc is None:
            raise ValueError
        return doc
    except (OSError, ValueError, RecursionError):
        raise IdeasError("registry_invalid") from None


def _write_json(path: Path, doc) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, nofollow=False)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:   # newline="": same bytes on Windows
            fh.write(json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False))
            fh.flush()
            os.fsync(fh.fileno())
        win_io.replace(tmp, path)
        # The pending rename must survive a crash before the separate scheduler mutation.
        win_io.sync_dir(path.parent, nofollow=True)
    finally:
        if tmp.exists():
            tmp.unlink()


@contextlib.contextmanager
def _locked(data: Path):
    d = _dir(data, create=True)
    assert d is not None  # create=True
    fd = win_io.open_file(d / LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    held = False
    try:
        deadline = _time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                win_io.lock(fd, exclusive=True, blocking=False)
                held = True
                break
            except BlockingIOError:
                if _time.monotonic() > deadline:
                    raise IdeasError("busy") from None
                _time.sleep(0.05)
        check_paths(data.parent)
        if not win_io.same_file(fd, d / LOCK):
            raise IdeasError("unsafe_path")  # uninstall may have archived the directory while we waited
        yield d
    finally:
        try:
            if held and win_io.IS_WINDOWS:
                win_io.unlock(fd)   # Windows: release explicitly; closing only releases it eventually
        finally:
            os.close(fd)   # POSIX: closing releases the lock


# ---------------------------------------------------------------- registry

def _empty() -> dict:
    return {"schema": SCHEMA, "seq": 0, "routines": [], "used_digests": [], "pending": None}


def _valid_routine(r) -> bool:
    return (isinstance(r, dict) and isinstance(r.get("id"), str) and ID_RE.match(r["id"]) is not None
            and isinstance(r.get("recipe"), str) and r["recipe"] in CAPABILITIES and isinstance(r.get("title"), str)
            and isinstance(r.get("description"), str) and isinstance(r.get("time"), str)
            and TIME_RE.match(r["time"]) is not None and isinstance(r.get("days"), str)
            and DAYS_RE.match(r["days"]) is not None and isinstance(r.get("enabled"), bool)
            and (r.get("job_id") is None or isinstance(r.get("job_id"), str))
            and ("timezone" not in r or isinstance(r["timezone"], str)))


def load_registry(data: Path) -> dict:
    d = _dir(data, create=False)
    doc = _read_json(d / REGISTRY) if d is not None else None
    if doc is None:
        return _empty()
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA or type(doc.get("seq")) is not int
            or not isinstance(doc.get("routines"), list) or not all(_valid_routine(r) for r in doc["routines"])
            or not isinstance(doc.get("used_digests"), list)):
        raise IdeasError("registry_invalid")
    for field in ("id", "job_id"):
        if len({r.get(field) for r in doc["routines"]}) != len(doc["routines"]):
            raise IdeasError("registry_invalid")
    doc.setdefault("pending", None)
    return doc


def _save_registry(data: Path, reg: dict) -> None:
    directory = _dir(data, create=True)
    assert directory is not None  # create=True
    _write_json(directory / REGISTRY, reg)


def load_results(data: Path) -> dict:
    d = _dir(data, create=False)
    try:
        doc = _read_json(d / RESULTS) if d is not None else None
    except IdeasError:
        return {}
    return doc if isinstance(doc, dict) else {}


# ---------------------------------------------------------------- Hermes cron (supported store API only)

def _agent_dir() -> Path:
    return Path(os.environ.get("HERMES_AGENT_DIR") or (Path.home() / ".hermes" / "hermes-agent"))


_DEPS_ATTACHED: list = []


def _attach_dependency_env(agent: Path) -> None:
    """A bare interpreter (``sys.prefix == sys.base_prefix``: the Hermes store Python the dashboard runs on, which the
    Controls plugin starts Ruby's v5 entry with) carries none of Hermes' dependencies. Attach the dependency
    environment Hermes selected for this checkout (``pm.environments.selected_venv``, the one its cron runs profile
    scripts on) the way Hermes' own ``pm/_venv_entry.py`` does: ``site.addsitedir`` of its site-packages, and only when
    that environment's Python version is this interpreter's (never mix compiled extensions). A venv interpreter (the
    Hermes venv, a test environment) is used as it is."""
    if sys.prefix != sys.base_prefix or _DEPS_ATTACHED:
        return
    import site
    from pm.environments import selected_venv, site_packages, venv_python_version
    venv = selected_venv(agent)
    sp = site_packages(venv)
    if venv_python_version(venv) != tuple(sys.version_info[:2]) or not sp.is_dir():
        raise IdeasError("scheduler_unavailable")
    site.addsitedir(str(sp))
    _DEPS_ATTACHED.append(str(sp))


def cron_api(home: Path):
    """``cron.jobs`` from the installed Hermes (``HERMES_AGENT_DIR`` or ``~/.hermes/hermes-agent``). Needs Hermes'
    dependencies: the Hermes venv interpreter, or a bare interpreter plus the selected dependency environment (see
    :func:`_attach_dependency_env`). Every call into it runs inside ``use_cron_store(home)``."""
    try:
        if not os.environ.get("HERMES_HOME"):
            os.environ["HERMES_HOME"] = str(home)
        root = logging.getLogger()
        if not root.handlers:   # Hermes logs warnings; never let them reach this process's stderr
            root.addHandler(logging.NullHandler())
        agent = str(_agent_dir())
        if agent not in sys.path:
            sys.path.insert(0, agent)
        if "cron.jobs" not in sys.modules:
            _attach_dependency_env(Path(agent))
        from cron import jobs as cj  # noqa: WPS433 (supported store API)
        cap = cron_capability(cj)
        if cap["missing"]:
            raise IdeasError("scheduler_unavailable")
        if not cap["ok"]:
            raise IdeasError(cap["code"])   # an unsupported call shape: refuse before any read or job change
        if (not _hermes_lock_backend(cj) or not hasattr(cj, "_jobs_file_lock")
                or not hasattr(cj, "_jobs_lock_state") or not cj._ensure_croniter()):
            raise IdeasError("scheduler_unavailable")
        return cj
    except IdeasError:
        raise
    except Exception:  # noqa: BLE001 — import failure of any kind: no scheduler
        raise IdeasError("scheduler_unavailable") from None


# The Hermes ``cron.jobs`` capability interface Ruby relies on: every function and the exact call shape Ruby uses
# (positional argument count, keyword names). Checked by binding against the installed signatures before any read or
# change; never by calling and catching TypeError. ``parse_schedule`` has two supported shapes (``timezone`` named =
# "zoned", else "legacy"); Ruby's zone always reaches ``compute_next_run`` and ``create_job``, so next runs are on
# Ruby's wall clock with either. Plain data: ``rubyctl`` install/status can pin or print it (T5).
CRON_INTERFACE = {
    "parse_schedule": {"forms": {"zoned": [1, ["timezone"]], "legacy": [1, []]}},
    "compute_next_run": {"call": [1, ["timezone"]]},
    "create_job": {"call": [0, ["schedule", "name", "timezone", "prompt", "script", "no_agent", "enabled_toolsets",
                                "deliver", "failure_deliver", "attach_to_session", "catch_up", "grace_minutes"]]},
    "update_job": {"call": [2, []]},
    "pause_job": {"call": [1, ["reason"]]},
    "remove_job": {"call": [1, []]},
    "is_job_runnable": {"call": [1, []]},
    "use_cron_store": {"call": [1, []]},
    "_acquire_flock": {"call": [2, []]},
    "_jobs_lock_file": {"call": [0, []]},
    "_current_cron_store": {"call": [0, []]},
    "ensure_dirs": {"call": [0, []]},
    "get_cron_output_dir": {"call": [0, []]},
    "_ensure_croniter": {"call": [0, []]},
    "_jobs_lock": {"present": True},
    "claim_job_for_fire": {"present": True},
}


def _binds(fn, call) -> bool:
    npos, keys = call
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):   # no introspectable signature: not a shape Ruby can vouch for
        return False
    try:
        sig.bind(*([None] * npos), **dict.fromkeys(keys))
    except TypeError:                 # Signature.bind only: a probe of the shape, never a real call
        return False
    return True


def _parse_schedule_form(fn) -> str | None:
    try:
        named = "timezone" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return None
    form = "zoned" if named else "legacy"
    return form if _binds(fn, CRON_INTERFACE["parse_schedule"]["forms"][form]) else None


def cron_capability(cj) -> dict:
    """Does this ``cron.jobs`` offer the interface above? ``missing``: names absent or not callable (the scheduler is
    unavailable); ``incompatible``: present with a call shape Ruby does not support, refused as ``code``
    ``scheduler_incompatible:<first name>`` with a ``message`` saying what to do. Reads signatures only."""
    missing, incompatible, form = [], [], None
    for name, spec in CRON_INTERFACE.items():
        fn = getattr(cj, name, None)
        if not callable(fn):
            missing.append(name)
        elif name == "parse_schedule":
            form = _parse_schedule_form(fn)
            if form is None:
                incompatible.append(name)
        elif "call" in spec and not _binds(fn, spec["call"]):
            incompatible.append(name)
    ok = not missing and not incompatible
    bad = incompatible[0] if incompatible and not missing else None
    return {"ok": ok, "parse_schedule": form if ok else None, "missing": missing, "incompatible": incompatible,
            "code": f"scheduler_incompatible:{bad}" if bad else None,
            "message": (f"This Hermes' cron.jobs.{bad} has a call signature Ruby does not support, so Ideas routines "
                        f"cannot be scheduled. Nothing was changed. Install a Hermes version Ruby supports or update "
                        f"Ruby.") if bad else None}


def _parse_schedule(cj, expr: str, zone: str) -> dict:
    """The supported form only (see :data:`CRON_INTERFACE`); a TypeError from inside it propagates."""
    if _parse_schedule_form(cj.parse_schedule) == "zoned":
        return cj.parse_schedule(expr, timezone=zone)
    return cj.parse_schedule(expr)


def _hermes_lock_backend(cj) -> bool:
    """Hermes' cron.jobs takes its cross-process lock with exactly the primitive Ruby contends with: ``fcntl.flock``
    on POSIX; on Windows ``msvcrt.locking`` (byte 0, length 1, the range :mod:`ruby.win_io` locks) with ``fcntl``
    explicitly absent. Anything else (no backend, which Hermes degrades to in-process locking, or an unknown one)
    is an unknown scheduler state: refuse."""
    if not win_io.IS_WINDOWS:
        return getattr(cj, "fcntl", None) is fcntl
    return (hasattr(cj, "fcntl") and cj.fcntl is None and win_io.msvcrt is not None
            and getattr(cj, "msvcrt", None) is win_io.msvcrt)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _instant(value) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("missing zone")
    return dt.astimezone(timezone.utc)


def snapshot(home: Path) -> dict:
    """Never call load_jobs on a read path: it creates dirs and persists repairs. Require canonical input
    before mutations too, so a Hermes API call can't silently normalize another job during our write."""
    check_paths(home)
    path = home / "cron/jobs.json"
    try:
        try:
            fd = win_io.open_file(path, os.O_RDONLY)
        except FileNotFoundError:
            return {}
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > FILE_MAX:
                raise IdeasError("unsafe_path")
            raw = f.read(FILE_MAX + 1)
        doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        json.dumps(doc, allow_nan=False)
        if (len(raw) > FILE_MAX or not isinstance(doc, dict) or set(doc) - {"jobs", "updated_at"}
                or not isinstance(doc.get("jobs"), list)):
            raise ValueError
        jobs = {}
        for job in doc["jobs"]:
            jid = job["id"]
            if (not isinstance(jid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", jid)
                    or jid in jobs or not isinstance(job.get("schedule"), dict)):
                raise ValueError
            repeat = job.get("repeat", {})
            if not isinstance(repeat, dict) or type(repeat.get("completed", 0)) is not int or repeat.get("completed", 0) < 0:
                raise ValueError
            for field in ("next_run_at", "last_run_at"):
                if job.get(field) is not None:
                    _instant(job[field])
            jobs[jid] = job
        return jobs
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise IdeasError("scheduler_unavailable") from None


@contextlib.contextmanager
def store_transaction(cj, home: Path):
    """Strict variant of Hermes cron.jobs._jobs_lock. Its outer entry *continues unlocked* on timeout
    or OS error. Take the same RLock and actual flock ourselves, then join the thread-local reentrant
    protocol only while both are held. No global patching, no writes to the lock or store contents.
    Keep this section short; no data collection, plugin CLI, etc. under the shared scheduler lock."""
    check_paths(home)
    from hermes_constants import get_hermes_home
    if Path(get_hermes_home()) != home:
        raise IdeasError("wrong_profile")  # remove_job also clears profile-local notepad outside use_cron_store
    with cj.use_cron_store(home), cj._jobs_file_lock:
        state = cj._jobs_lock_state
        lock = home / "cron/.jobs.lock"
        if (getattr(state, "depth", 0) or cj._jobs_lock_file() != lock
                or cj.get_cron_output_dir() != home / "cron/output"
                or cj._current_cron_store().jobs_file != home / "cron/jobs.json"
                or not _hermes_lock_backend(cj)):
            raise IdeasError("scheduler_unavailable")
        cj.ensure_dirs()
        fd = win_io.open_file(lock, os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, "r+b") as handle:
            if win_io.IS_WINDOWS:
                # Hermes' msvcrt.locking locks at the current offset: byte 0, the range its own callers take.
                handle.seek(0)
                try:
                    acquired = cj._acquire_flock(handle, 2.0)
                except OSError:   # msvcrt LK_LOCK gives up with an error, not False: still no lock
                    raise IdeasError("busy") from None
            else:
                acquired = cj._acquire_flock(handle, 2.0)
            if acquired is not True:
                raise IdeasError("busy")
            try:
                if not win_io.same_file(fd, lock):
                    raise IdeasError("unsafe_path")
                state.depth, state.load_stamp = 1, None
                try:
                    yield snapshot(home)
                finally:
                    state.depth, state.load_stamp = 0, None
            finally:
                if win_io.IS_WINDOWS:
                    win_io.unlock(fd)   # POSIX: closing the handle releases the flock


def schedule_expr(t: str, days: str) -> str:
    hh, mm = t.split(":")
    dow = "*" if days == "daily" else ("1-5" if days == "weekdays" else str(CRON_DOW[days.split(":")[1]]))
    return f"{int(mm)} {int(hh)} * * {dow}"


def schedule_words(t: str, days: str, zone: str = hours.RUNTIME_TZ) -> str:
    when = ("every day" if days == "daily" else "every weekday (Monday to Friday)" if days == "weekdays"
            else f"every {DAY_NAMES[days.split(':')[1]]}")
    return f"{when} at {t} ({zone})"


def job_name(r: dict) -> str:
    return f"{TAG}{r['id']}]"


# Allow only these bookkeeping changes between approvals. Unknown execution knobs fail closed.
_RUNTIME = {"last_run_at", "last_run_silent", "last_status", "last_error", "last_delivery_error",
            "last_delivery_unverified", "last_failure", "failure_streak", "fire_claim", "last_dispatch",
            "canonical_completions", "preflight_alerted", "last_fire_error", "pending_slot"}
_LIFECYCLE = {"enabled", "state", "paused_at", "paused_reason", "next_run_at"}
_FIXED = dict(prompt="", script=RUNNER, no_agent=True, enabled_toolsets=[], deliver="local", failure_deliver="local",
              attach_to_session=False, catch_up=False, grace_minutes=GRACE_MINUTES)


def _job_print(job: dict | None) -> dict | None:
    if job is None:
        return None
    doc = {k: v for k, v in job.items() if k not in _RUNTIME}
    if isinstance(doc.get("repeat"), dict):
        doc["repeat"] = {k: v for k, v in doc["repeat"].items() if k != "completed"}
    return doc


def ownership(r: dict, jobs: dict) -> tuple[str, dict | None]:
    job = jobs.get(r.get("job_id") or "")
    if job is None:
        return "missing", None
    expr = schedule_expr(r["time"], r["days"])
    want = dict(_FIXED, id=r["job_id"], name=job_name(r), created_at=r.get("job_created_at"),
                timezone=routine_zone(r),
                schedule=dict(kind="cron", expr=expr, display=expr), schedule_display=expr, repeat={"times": None},
                skills=[], skill=None, model=None, provider=None, base_url=None, monitor_script=None, monitor_url=None,
                monitor_state=None, context_from=None, origin=None, workdir=None)
    config = {k: v for k, v in (_job_print(job) or {}).items() if k not in _LIFECYCLE}
    active = job.get("enabled") is True and job.get("state") == "scheduled" and job.get("paused_at") is None
    paused = job.get("enabled") is False and job.get("state") == "paused" and bool(job.get("paused_at"))
    try:
        _instant(r["job_created_at"])
        _instant(r["eligible_after"])
        if paused:
            _instant(job["paused_at"])
        if active or job.get("next_run_at") is not None:
            nxt = _instant(job["next_run_at"])
            local_slot = due_slot(r, nxt)
            if not local_slot or local_slot.astimezone(timezone.utc) != nxt:
                return "drift", job
    except (KeyError, TypeError, ValueError, OverflowError):
        return "drift", job
    ok = (active or paused) and _canon(config) == _canon(want)
    return ("ok" if ok else "drift"), job


def revision(reg: dict, jobs: dict | None) -> str:
    rows = reg["routines"]
    owned = None if jobs is None else [_job_print(jobs.get(r.get("job_id") or "")) for r in reg["routines"]]
    h = _sha({"seq": reg["seq"], "rows": rows, "jobs": owned, "pending": reg.get("pending"), "tz": tz_name()})
    return f"r{reg['seq']}-{h[:16]}" if jobs is not None else f"r{reg['seq']}-unavailable"


def _runnable(cj, job: dict | None) -> bool | None:
    try:
        return cj.is_job_runnable(job) if job is not None else None
    except Exception:  # noqa: BLE001 — unavailable must not be mistaken for an ordinary pause
        return None


def _next_run_words(cj, home: Path, expr: str, zone: str) -> str | None:
    try:
        with cj.use_cron_store(home):
            nxt = cj.compute_next_run(_parse_schedule(cj, expr, zone), timezone=zone)
    except (OSError, ValueError, OverflowError):   # no next run; a TypeError (API drift) is never hidden here
        return None
    if not nxt:
        return None
    dt = datetime.fromisoformat(nxt).astimezone(ZoneInfo(zone))
    return dt.strftime("%A %Y-%m-%d at %H:%M")


# ---------------------------------------------------------------- op validation

def _text(v, field: str, limit: int, *, required: bool) -> str:
    """Plain text: no control characters (a description may wrap lines; they become spaces), whitespace collapsed."""
    if not isinstance(v, str):
        raise IdeasError(f"invalid:{field}")
    if any((ord(c) < 32 and c not in "\n\t") or 127 <= ord(c) < 160 or c in "\u2028\u2029\u202e\u2066\u2067"
           for c in v) or (field == "title" and ("\n" in v or "\t" in v)):
        raise IdeasError(f"invalid:{field}")
    t = " ".join(v.split())
    if len(t) > limit or (required and not t):
        raise IdeasError(f"invalid:{field}")
    return t


def normalize(op) -> dict:
    if not isinstance(op, dict) or not isinstance(op.get("action"), str) or op["action"] not in OPS:
        raise IdeasError("invalid:op")
    want = OPS[op["action"]]
    if set(op) != set(want):
        raise IdeasError("invalid:field")
    n = {"action": op["action"]}
    if "id" in want:
        if not isinstance(op["id"], str) or not ID_RE.match(op["id"]):
            raise IdeasError("invalid:id")
        n["id"] = op["id"]
    if "recipe" in want:
        if not isinstance(op["recipe"], str) or op["recipe"] not in CAPABILITIES:
            raise IdeasError("unsupported_recipe")
        n["recipe"] = op["recipe"]
        n["title"] = _text(op["title"], "title", TITLE_MAX, required=True)
        n["description"] = _text(op["description"], "description", DESC_MAX,
                                 required=op["recipe"] in DESC_REQUIRED)
        if not isinstance(op["time"], str) or not TIME_RE.match(op["time"]):
            raise IdeasError("invalid:time")
        if not isinstance(op["days"], str) or not DAYS_RE.match(op["days"]):
            raise IdeasError("invalid:days")
        n["time"], n["days"] = op["time"], op["days"]
    return n


def _check_content(data: Path, now: datetime, *texts: str) -> None:
    """Refuse secrets and text that repeats a protected (WORK) record, with Ruby's own checks."""
    from . import goals, secrets
    for t in texts:
        if t and secrets.contains(t):
            raise IdeasError("secret_content")
    with _ro(data) as conn:
        if conn is None:
            return
        try:
            ctx = goals.Ctx(conn=conn, data=data, now=now, actor="controls", writable=False, tz=ZoneInfo("UTC"))
            goals.check_work_text(ctx, *[t for t in texts if t])
        except goals.GoalError:
            raise IdeasError("work_content") from None


def runner_installed(home: Path) -> bool:
    p = Path(home) / "scripts" / RUNNER
    try:
        st = os.lstat(p)
        if not win_io.is_reg_stat(st) or st.st_size > 65536:
            return False
        with os.fdopen(win_io.open_file(p, os.O_RDONLY), "rb") as fh:
            live = os.fstat(fh.fileno())
            same = win_io.same_file(fh, p) if win_io.IS_WINDOWS else os.path.samestat(live, st)
            return (live.st_nlink == 1 and same
                    and hashlib.sha256(fh.read(65537)).hexdigest() == RUNNER_SHA256)
    except OSError:
        return False


# ---------------------------------------------------------------- plan (shared by preview and commit)

def _find(reg: dict, rid: str) -> dict:
    for r in reg["routines"]:
        if r["id"] == rid:
            return r
    raise IdeasError("not_found")


def _quote(s: str) -> str:
    return f"\u201c{s}\u201d"


def _plan(cj, home: Path, data: Path, reg: dict, jobs: dict, n: dict, now: datetime) -> tuple[list[str], dict]:
    """Effects shown to the user, and the core the digest binds. Raises the refusal code."""
    act = n["action"]
    if reg.get("pending") is not None:
        raise IdeasError("registry_pending")
    if act in ("create", "edit", "resume") and not runner_installed(home):
        raise IdeasError("runner_missing")
    if act in ("create", "edit"):
        _check_content(data, now, n["title"], n["description"])
    if act == "create":
        if len(reg["routines"]) >= MAX_ROUTINES:
            raise IdeasError("limit")
        expr, zone = schedule_expr(n["time"], n["days"]), tz_name(data, now)
        nxt = _next_run_words(cj, home, expr, zone)
        if not nxt:
            raise IdeasError("scheduler_unavailable")
        eff = [f"Schedule {_quote(n['title'])}: {schedule_words(n['time'], n['days'], zone)}, next slot after approval "
               f"(currently {nxt}). No backfill.",
               f"What it does: {CAPABILITIES[n['recipe']][1]}",
               DESTINATION, MECHANISM]
        if n["description"]:
            eff.append(f"Your words {_quote(n['description'])} are kept as a note shown with the result; Ruby does "
                       f"not follow them as instructions.")
        return eff, {"expr": expr, "job_id": None, "zone": zone}
    r = _find(reg, n["id"])
    state, job = ownership(r, jobs)
    name = _quote(r["title"])
    zone = routine_zone(r)               # a saved zone reaches an existing routine only through `rubyctl reschedule`
    when = schedule_words(r["time"], r["days"], zone)
    if act == "remove":
        if state == "ok":
            eff = [f"Remove {name} ({when}) and delete its Hermes cron job {r['job_id']}.",
                   "Its latest result is deleted from Ideas. Nothing else changes."]
        elif state == "missing":
            eff = [f"Remove {name} from Ideas. Its Hermes cron job is already gone, so no job is touched."]
        else:
            eff = [f"Remove {name} from Ideas. Its Hermes cron job {r['job_id']} was changed outside Ruby, so Ruby "
                   f"leaves that job alone (remove it with hermes cron if you want it gone); it no longer produces "
                   f"results here."]
        return eff, {"expr": None, "job_id": r.get("job_id"), "state": state}
    if state != "ok":
        raise IdeasError("job_missing" if state == "missing" else "job_drift")
    running = _runnable(cj, job)
    if job is None or running is not job["enabled"]:
        raise IdeasError("scheduler_unavailable")
    if running and not r["enabled"]:
        # A resume outside Ideas cannot enable a paused registry row, even via a subsequent edit.
        raise IdeasError("job_drift")
    if act == "pause":
        if not running:
            raise IdeasError("no_change")
        return ([f"Pause {name} ({when}). Its Hermes cron job stays but does not run until you resume it.",
                 "The latest result stays visible."], {"expr": None, "job_id": r["job_id"]})
    if act == "resume":
        if running:
            raise IdeasError("no_change")
        expr = schedule_expr(r["time"], r["days"])
        nxt = _next_run_words(cj, home, expr, zone)
        if not nxt:
            raise IdeasError("scheduler_unavailable")
        return ([f"Resume {name}: {when}, next run {nxt}.",
                 f"What it does: {CAPABILITIES[r['recipe']][1]}", DESTINATION, MECHANISM,
                 "Runs missed while it was paused are not made up."], {"expr": expr, "job_id": r["job_id"]})
    # edit
    changes = []
    for k, label in (("recipe", "type"), ("title", "name"), ("description", "note"), ("time", "time"),
                     ("days", "days")):
        if n[k] != r[k]:
            changes.append(f"{label} {_quote(r[k] or '(none)')} \u2192 {_quote(n[k] or '(none)')}")
    if not changes:
        raise IdeasError("no_change")
    expr = schedule_expr(n["time"], n["days"])
    eff = [*(f"Change {change}." for change in changes), f"Routine: {name}.",
           f"New schedule: {schedule_words(n['time'], n['days'], zone)}." if expr != schedule_expr(r["time"], r["days"])
           else f"Schedule unchanged: {when}.",
           f"What it does: {CAPABILITIES[n['recipe']][1]}", DESTINATION]
    eff.append("It stays running on the schedule above." if running
               else "It stays paused; nothing runs until you resume it.")
    if n["description"]:
        eff.append(f"Your words {_quote(n['description'])} are kept as a note; Ruby does not follow them as "
                   f"instructions.")
    return eff, {"expr": expr, "job_id": r["job_id"], "running": running}


def _digest(n: dict, base_revision: str, core: dict, effects: list[str]) -> str:
    return _sha({"v": 1, "engine": ENGINE, "profile": PROFILE, "base_revision": base_revision, "op": n,
                 "tz": tz_name(), "runner_sha": RUNNER_SHA256, "job": _FIXED, "plan": core, "effects": effects})


# ---------------------------------------------------------------- public API

def view(home) -> dict:
    """Extra ``ideas`` fields for GET /v5/state. Never invoke the repairing scheduler loader."""
    home = Path(home)
    out = {"engine": ENGINE, "revision": "unavailable", "routines": [], "capabilities": {}}
    try:
        data = _data(home)
        reg = load_registry(data)
    except IdeasError:
        return out
    try:
        cj = cron_api(home)
        jobs = snapshot(home)
    except IdeasError:
        cj = jobs = None
    results = load_results(data)
    out["revision"] = revision(reg, jobs)
    ready = jobs is not None and reg.get("pending") is None and runner_installed(home)
    if ready:
        out["capabilities"] = {k: v[1] for k, v in CAPABILITIES.items()}
    for r in reg["routines"]:
        row = {k: r[k] for k in ("id", "recipe", "title", "description", "time", "days")}
        if not ready or jobs is None:
            row["enabled"] = False
        else:
            state, job = ownership(r, jobs)
            row["enabled"] = bool(state == "ok" and r["enabled"] and _runnable(cj, job))
        res = results.get(r["id"])
        if isinstance(res, dict) and isinstance(res.get("last_result"), str):
            row["last_result"] = res["last_result"][:RESULT_MAX]
            if isinstance(res.get("last_run"), str):
                row["last_run"] = res["last_run"]
        out["routines"].append(row)
    return out


def preview(home, op, base_revision) -> dict:
    try:
        home = Path(home)
        data = _data(home)
        n = normalize(op)
        reg = load_registry(data)
        cj = cron_api(home)
        jobs = snapshot(home)
        if not isinstance(base_revision, str) or base_revision != revision(reg, jobs):
            raise IdeasError("stale_revision")
        effects, core = _plan(cj, home, data, reg, jobs, n, _now())
        return {"ok": True, "digest": _digest(n, base_revision, core, effects), "effects": effects}
    except IdeasError as exc:
        return {"ok": False, "code": exc.code}
    except Exception as exc:  # noqa: BLE001 — fixed code only
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}


def commit(home, op, base_revision, digest) -> dict:
    try:
        home = Path(home)
        data = _data(home)
        n = normalize(op)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise IdeasError("digest_mismatch")
        cj = cron_api(home)
        with _locked(data):
            reg = load_registry(data)
            if digest in reg["used_digests"]:
                raise IdeasError("replay")
            jobs = snapshot(home)
            if not isinstance(base_revision, str) or base_revision != revision(reg, jobs):
                raise IdeasError("stale_revision")
            effects, core = _plan(cj, home, data, reg, jobs, n, _now())
            if digest != _digest(n, base_revision, core, effects):
                raise IdeasError("digest_mismatch")
            _apply(cj, home, data, reg, jobs, n, core, digest)
            return {"ok": True, "revision": revision(reg, snapshot(home))}
    except IdeasError as exc:
        return {"ok": False, "code": exc.code}
    except Exception as exc:  # noqa: BLE001 — fixed code only
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}


# ---------------------------------------------------------------- apply / recover (under the lock)

def _stamp(now: datetime) -> str:
    return now.astimezone(_tz()).isoformat(timespec="seconds")


def _finish(data: Path, reg: dict, digest: str) -> None:
    reg["pending"] = None
    reg["seq"] += 1
    reg["used_digests"] = (reg["used_digests"] + [digest])[-USED_DIGESTS:]
    _save_registry(data, reg)


def _new_id(reg: dict) -> str:
    have = {r["id"] for r in reg["routines"]}
    while True:
        rid = "r" + os.urandom(4).hex()
        if rid not in have:
            return rid


def _apply(cj, home: Path, data: Path, reg: dict, jobs: dict, n: dict, core: dict, digest: str) -> None:
    act = n["action"]
    before = None if act == "create" else _find(reg, n["id"])
    row = dict(before) if before else {"id": _new_id(reg), "enabled": True, "created_at": _stamp(_now())}
    if act in ("create", "edit"):
        row.update({k: n[k] for k in ("recipe", "title", "description", "time", "days")})
    if act == "create":
        row = _in_zone(row, core["zone"])
    if act == "edit":
        row["enabled"] = core["running"]
    elif act in ("pause", "resume"):
        row["enabled"] = act == "resume"

    # Persist an intent, never infer ownership later from a name. A crash before finalization blocks
    # writes and dispatch until reconciled by an operator; even a forged commit cannot run recovery.
    base = revision(reg, jobs)
    with store_transaction(cj, home) as current:
        if revision(reg, current) != base:
            raise IdeasError("stale_revision")
        pending = {"action": act, "id": row["id"], "before": before, "after": None if act == "remove" else row,
                   "digest": digest}
        intent = dict(reg, pending=pending)
        _save_registry(data, intent)
        if _canon(load_registry(data)) != _canon(intent):
            raise IdeasError("registry_pending")
        try:
            latest = snapshot(home)
            if revision(reg, latest) != base:
                raise IdeasError("stale_revision")
            if act in ("create", "resume", "edit") and not runner_installed(home):
                raise IdeasError("runner_missing")
        except IdeasError:
            check_paths(home)
            _save_registry(data, reg)  # no scheduler mutation was attempted
            raise
        if act == "remove":
            if core["state"] == "ok":
                if not cj.remove_job(row["job_id"]) or row["job_id"] in snapshot(home):
                    raise IdeasError("scheduler_error")
            reg["routines"].remove(before)
            _drop_result(data, row["id"])
        else:
            if act == "create":
                job = cj.create_job(schedule=core["expr"], name=job_name(row), timezone=core["zone"], **_FIXED)
                if job["id"] in latest:
                    raise IdeasError("scheduler_error")
                row.update(job_id=job["id"], job_created_at=job["created_at"])
                reg["routines"].append(row)
            else:
                if act == "pause":
                    job = cj.pause_job(row["job_id"], reason="Paused in Ruby Ideas")
                else:
                    # A single update regenerates a future occurrence; resume_job alone keeps a missed one.
                    update = {"schedule": core["expr"], "next_run_at": None}
                    if act == "resume":
                        update.update(enabled=True, state="scheduled", paused_at=None, paused_reason=None)
                    job = cj.update_job(row["job_id"], update)
                reg["routines"][reg["routines"].index(before)] = row
            row["updated_at"] = row["eligible_after"] = _now().astimezone(timezone.utc).isoformat()
            status, saved = ownership(row, snapshot(home))
            if (not job or status != "ok" or not saved or _runnable(cj, saved) != row["enabled"]
                    or (row["enabled"] and not saved.get("next_run_at"))):
                raise IdeasError("scheduler_error")
        _finish(data, reg, digest)


# ---------------------------------------------------------------- time zone (``rubyctl reschedule``)

def zone_moves(reg: dict, zone: str) -> list[dict]:
    """The routines not on ``zone`` yet, plus one whose earlier move was interrupted. Read-only."""
    pending = reg.get("pending") or {}
    half = pending.get("id") if pending.get("action") == "move" else None
    return [r for r in reg["routines"] if routine_zone(r) != zone or r["id"] == half]


def move_state(reg: dict, r: dict, jobs: dict) -> str:
    """``ok`` when :func:`move_routine` may move ``r``, else the refusal code. Read-only. The job must be exactly the
    approved one, or the one an interrupted move of this routine was writing."""
    pending = reg.get("pending")
    rows = [r]
    if pending is not None:
        if pending.get("action") != "move":
            return "registry_pending"
        if pending.get("id") == r["id"] and _valid_routine(pending.get("after")):
            rows.append(pending["after"])
    states = [ownership(x, jobs) for x in rows]
    job = states[0][1]
    if job is None:
        return "job_missing"
    if all(state != "ok" for state, _ in states) or (job["enabled"] and not r["enabled"]):
        return "job_drift"
    return "ok"


def move_routine(cj, home: Path, rid: str, zone: str) -> None:
    """Put one existing routine on ``zone``: same clock time and days, same routine, job, approval, results and paused
    state. Uses the same recorded intent as :func:`_apply`: a run cut off in between dispatches nothing, and the next
    call finishes from whichever side the job is on. A job changed outside Ruby is refused and left alone."""
    hours.zone(zone)
    data = _data(home)
    with _locked(data):
        reg = load_registry(data)
        before = _find(reg, rid)
        with store_transaction(cj, home) as jobs:
            state = move_state(reg, before, jobs)
            pending = reg.get("pending")
            if state == "ok" and pending is not None and pending["id"] != rid:
                state = "registry_pending"           # finish the interrupted routine first
            if state != "ok":
                if state != "registry_pending" and pending is not None and pending["id"] == rid:
                    _save_registry(data, dict(reg, pending=None))   # its job is gone or was changed since: only this
                raise IdeasError(state)                             # routine stays off, the others work again
            job, row = jobs[before["job_id"]], _in_zone(before, zone)
            _save_registry(data, dict(reg, pending={"action": "move", "id": rid, "before": before, "after": row,
                                                    "digest": None}))
            try:
                cj.update_job(row["job_id"], {"schedule": schedule_expr(row["time"], row["days"]), "timezone": zone,
                                              "next_run_at": None})
            except Exception:  # noqa: BLE001 — fixed code only; the check below decides what happened
                pass
            row["updated_at"] = row["eligible_after"] = _now().astimezone(timezone.utc).isoformat()
            current = snapshot(home)
            status, saved = ownership(row, current)
            if (status != "ok" or not saved or saved["enabled"] is not job["enabled"]
                    or (saved["enabled"] and not saved.get("next_run_at"))):
                if pending is None and _canon(current.get(row["job_id"])) == _canon(job):
                    _save_registry(data, reg)        # the scheduler changed nothing: neither did this
                raise IdeasError("scheduler_error")
            reg["routines"][reg["routines"].index(before)] = row
            reg["pending"] = None
            reg["seq"] += 1
            _save_registry(data, reg)


def _drop_result(data: Path, rid: str) -> None:
    d = _dir(data, create=False)
    if d is None:
        return
    res = load_results(data)
    if rid in res:
        res.pop(rid)
        _write_json(d / RESULTS, res)


# ---------------------------------------------------------------- runner (the fixed cron script)

def due_slot(r: dict, now: datetime) -> datetime | None:
    """The routine's scheduled local instant within the last ``RUN_WINDOW`` (today or just before midnight), or
    ``None``. Slot instants are computed in the routine's zone; comparisons are in UTC."""
    tz = hours.zone(routine_zone(r))
    hh, mm = (int(x) for x in r["time"].split(":"))
    local = now.astimezone(tz)
    for day in (local.date(), local.date() - timedelta(days=1)):
        dname = DAYS[day.weekday()]
        if r["days"] == "weekdays" and day.weekday() >= 5:
            continue
        if r["days"].startswith("weekly:") and r["days"] != f"weekly:{dname}":
            continue
        slot = datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
        delta = now.astimezone(timezone.utc) - slot.astimezone(timezone.utc)
        if timedelta(0) <= delta <= RUN_WINDOW:
            return slot
    return None


@contextlib.contextmanager
def _ro(data: Path):
    from .stable_read import ReadRefused, stable_read
    try:
        with stable_read(data) as conn:
            yield conn
    except ReadRefused as exc:
        raise IdeasError(str(exc)) from exc


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _hm(iso_text: str | None) -> str | None:
    try:
        return schedule.to_local(datetime.fromisoformat(iso_text)).strftime("%a %H:%M") if iso_text else None
    except (TypeError, ValueError):
        return None


MOMENTUM_WORDS = {"on_track": "on track", "at_risk": "at risk", "behind": "behind", "unknown": "no momentum set"}


def _goals(conn, category: str | None = None) -> list[dict]:
    if conn is None or not _has(conn, "goals"):
        return []
    q = "SELECT id, title, category, momentum, target_date FROM goals WHERE status = 'active'"
    args: tuple = ()
    if category:
        q += " AND category = ?"
        args = (category,)
    return [dict(r) for r in conn.execute(q + " ORDER BY id", args)]


# Result builders write a grounded draft (``planning_drafts``): every figure is read from a registered source record,
# recalculated, an explicitly labelled estimate or a ``[missing: …]`` placeholder with a follow-up. Literal digits
# are refused, so limits shown to the user come from POLICY, not from the wording.
POLICY = {"horizon_days": 7, "goals_shown": 5, "bills_shown": 8}
GOAL_FOLLOW = "Set a target date for {%s} under Goals."


def _add_goals(d, gs: list[dict]) -> list[str]:
    refs = []
    for g in gs:
        refs.append(d.source(f"goal:{g['id']}", g))
        d.verified(f"g{g['id']}", refs[-1], "title")
    return refs


def _r_morning(d, conn, data: Path, r: dict, now: datetime) -> None:
    local = schedule.to_local(now)
    d.verified("today", "clock", "now", "day")
    d.line("Morning summary for {today} (read-only).")
    gs = _goals(conn)
    if gs:
        d.calculated("n_goals", "count", _add_goals(d, gs))
        shown = ", ".join(f"{{g{g['id']}}} ({MOMENTUM_WORDS.get(g['momentum'], 'no momentum set')})"
                          for g in gs[:POLICY["goals_shown"]])
        d.line(f"Active goals ({{n_goals}}): {shown}" + (" and more." if len(gs) > POLICY["goals_shown"] else "."))
    else:
        d.line("No active goals yet.")
    if conn is not None and _has(conn, "goal_milestones") and gs:
        horizon = (local.date() + timedelta(days=POLICY["horizon_days"])).isoformat()
        rows = conn.execute("SELECT m.title, m.due, g.title AS goal FROM goal_milestones m JOIN goals g ON "
                            "g.id = m.goal_id WHERE g.status = 'active' AND m.done_at IS NULL AND m.due IS NOT NULL "
                            "AND m.due <= ? ORDER BY m.due LIMIT ?", (horizon, POLICY["goals_shown"])).fetchall()
        for i, m in enumerate(rows):
            ref = d.source(f"milestone#{i}", dict(m))
            for field, fmt in (("title", "text"), ("due", "date"), ("goal", "text")):
                d.verified(f"m{i}_{field}", ref, field, fmt, label="due date",
                           follow_up=f"Fix the due date of {{m{i}_title}} under Goals." if field == "due" else None)
            late = " (overdue)" if m["due"] < local.date().isoformat() else ""
            d.line(f"Milestone due {{m{i}_due}}{late}: {{m{i}_title}} ({{m{i}_goal}}).")
    snap = None
    if conn is not None and _has(conn, "tick_snapshots"):
        snap = conn.execute("SELECT captured_at, records FROM tick_snapshots ORDER BY captured_at DESC LIMIT 1"
                            ).fetchone()
    try:
        recs = json.loads(snap["records"]) if snap else None
    except (TypeError, ValueError):
        recs = None
    if snap is not None and isinstance(recs, list):
        d.source("snapshot", dict(snap))
        d.verified("snap_at", "snapshot", "captured_at", "hm", label="time",
                   follow_up="Ruby's latest check has no readable time; its next check records one.")
        cal, tasks = [], []
        for i, x in enumerate(recs):
            if isinstance(x, dict) and x.get("source") in ("calendar", "todoist", "reminders"):
                (cal if x["source"] == "calendar" else tasks).append(d.source(f"snap#{i}", x))
        d.calculated("n_cal", "count", cal)
        d.calculated("n_tasks", "count", tasks)
        d.line("Ruby's latest check ({snap_at}) found {n_cal} calendar item{n_cal?s} and {n_tasks} task{n_tasks?s} "
               "in its window.")
    else:
        d.missing("counts", "calendar and task counts",
                  "Ruby has no recent calendar or task check; counts appear here after its next check.")
        d.line("Calendar and tasks: {counts}.")


def _r_bills(d, conn, data: Path, r: dict, now: datetime) -> None:
    from .collectors import bills
    from .collectors import config as ccfg
    d.source("policy", POLICY)
    d.verified("horizon", "policy", "horizon_days", "int")
    try:
        from . import planning_boundary
        planning_boundary.policy(data)    # planning firewall: a bound store without its policy reads no register
        cfg = ccfg.load(data)
    except Exception:  # noqa: BLE001 — invalid collectors.json (or a refused firewall binding)
        d.missing("settings", "readable source settings", "Fix Ruby's collectors.json so it can be read.")
        d.line("Bill check: {settings}. Ruby's source settings can't be read, so no bills were checked.")
        return
    sec = cfg.get("bills") if isinstance(cfg, dict) else None
    if not isinstance(cfg, dict) or not isinstance(sec, dict) or not sec.get("path") or not ccfg.enabled(cfg, "bills"):
        d.missing("register", "Bills Register",
                  "Point bills.path in Ruby's collectors.json at your Bills Register to have it checked.")
        d.line("Bill check: {register}. Your Bills Register isn't set up for Ruby, so there was nothing to check.")
        return
    # The tick's short lookback and clipped row count would give a false all-clear here. The collector
    # already parses and sorts the whole table before slicing; keep its eligibility and masking rules.
    res = bills.collect({**sec, "horizon_days": POLICY["horizon_days"],
                         "overdue_days": schedule.to_local(now).date().toordinal() - 1, "limit": sys.maxsize}, now)
    if not res.coverage.get("ok"):
        d.missing("register", "readable Bills Register",
                  "Check that the Bills Register file is in place and keeps its table format.")
        d.line("Bill check: {register}. Ruby couldn't read your Bills Register this time.")
        return
    refs = [d.source(f"bill#{i}", b) for i, b in enumerate(res.records)]
    due = [ref for ref in refs if d.sources[ref].get("eligible")]
    unconfirmed = [ref for ref in refs if d.sources[ref].get("needs_confirmation")]
    if not due:
        d.line("Bill check: no dated active or autopay entries found overdue or due within {horizon} days. "
               "Entries without a valid due date aren't covered.")
    else:
        d.calculated("n_due", "count", due)
        d.verified("shown", "policy", "bills_shown", "int")
        d.line("Bill check: {n_due} bill{n_due?s} overdue or due within {horizon} days. "
               "Dated active and autopay entries only.")
        if len(due) > POLICY["bills_shown"]:
            d.line("Showing only the first {shown} by due date.")
    priced = []
    for i, ref in enumerate(due):
        b = d.sources[ref]
        d.verified(f"b{i}_payee", ref, "payee", label="payee", follow_up="Give every Bills Register entry a payee.")
        d.verified(f"b{i}_due", ref, "next_due", "date")
        d.verified(f"b{i}_amt", ref, "amount", "money", label="amount",
                   follow_up=f"Add the amount for {{b{i}_payee}} in your Bills Register.")
        if d.facts[f"b{i}_amt"].kind == "verified":
            priced.append(f"b{i}_amt")
        if i < POLICY["bills_shown"]:
            when = "overdue since {%s}" % f"b{i}_due" if b.get("overdue") else "due {%s}" % f"b{i}_due"
            d.line(f"- {{b{i}_payee}}: {when}, {{b{i}_amt}}" + (", autopay." if b.get("autopay") else "."))
    if priced:
        d.calculated("total", "sum", priced)
        d.calculated("n_priced", "count", priced)
        d.line("Listed amounts total {total} across {n_priced} bill{n_priced?s} with an amount.")
    if unconfirmed:
        d.calculated("n_unconfirmed", "count", unconfirmed)
        d.line("{n_unconfirmed} proposed entr{n_unconfirmed?ies:y} still need{n_unconfirmed?:s} your confirmation in the register.")
        for i, ref in enumerate(unconfirmed[:POLICY["bills_shown"]]):
            b = d.sources[ref]
            d.verified(f"p{i}_payee", ref, "payee", label="payee", follow_up="Give every Bills Register entry a payee.")
            if isinstance(b.get("amount"), float):
                d.estimate(f"p{i}_amt", b["amount"], "amount on an entry you haven't confirmed")
                d.line(f"- {{p{i}_payee}} (proposed): {{p{i}_amt}}.")
            else:
                d.line(f"- {{p{i}_payee}} (proposed, no amount yet).")
    d.line("Nothing was paid or changed.", keep=True)


def _r_habit(d, conn, data: Path, r: dict, now: datetime) -> None:
    d.line("Check-in note: {title}.")
    if r["description"]:
        d.line("Your habit: \u201c{note}\u201d.")
    d.line("Did you make time for it today? If you want it logged, tell Ruby in chat.")
    d.line("(A note shown here only; Ruby didn't message you or record anything.)", keep=True)


def _r_savings(d, conn, data: Path, r: dict, now: datetime) -> None:
    d.line("Savings check-in note.")
    gs = _goals(conn, "finance")
    refs = _add_goals(d, gs)
    if conn is None or not _has(conn, "goals"):
        d.line("Ruby's finance goals aren't available to check this time.")
    elif not gs:
        d.line("You have no active finance goals in Ruby yet; add one under Goals to see it here.")
    elif len(gs) > POLICY["goals_shown"]:
        d.source("policy", POLICY)
        d.verified("shown", "policy", "goals_shown", "int")
        d.calculated("n_goals", "count", refs)
        d.line("Showing the first {shown} of {n_goals} active finance goals.")
    for g, ref in list(zip(gs, refs))[:POLICY["goals_shown"]]:
        k = f"g{g['id']}"
        d.verified(f"{k}_target", ref, "target_date", "date", label="target date", follow_up=GOAL_FOLLOW % k)
        last = None
        if _has(conn, "goal_entries"):
            row = conn.execute("SELECT max(at) FROM goal_entries WHERE goal_id = ?", (g["id"],)).fetchone()
            last = row[0] if row else None
        if last:
            d.source(f"{ref}:last", {"at": last})
            d.verified(f"{k}_last", f"{ref}:last", "at", "date", label="date", follow_up="Log progress again in chat.")
        d.line(f"- {{{k}}}: {MOMENTUM_WORDS.get(g['momentum'], 'no momentum set')}, target {{{k}_target}}; "
               + (f"last progress logged {{{k}_last}}." if last else "last progress never logged."))
    if r["description"]:
        d.line("Your note: \u201c{note}\u201d.", keep=True)
    d.line("Anything to log about your savings? Tell Ruby in chat. (Ruby read no accounts.)", keep=True)


def _r_custom(d, conn, data: Path, r: dict, now: datetime) -> None:
    d.line("Check-in note: {title}.")
    d.line("You asked to be reminded: \u201c{note}\u201d.")
    d.line("This is a note for you to reflect on; Ruby keeps it here and takes no action on it.", keep=True)


BUILDERS = {"morning-plan": _r_morning, "bill-watcher": _r_bills,
            "habit-nudge": _r_habit, "savings-check-in": _r_savings, "custom": _r_custom}
WITHHELD = "This result was withheld: it would have shown a figure Ruby couldn't ground ({code})."


def build_result(data: Path, r: dict, now: datetime) -> str:
    """The draft boundary: the only text a routine result can carry is a rendered grounded draft, or the fixed
    withheld line (a fixed code, never data) when a builder tried to show an unsupported figure."""
    zone = routine_zone(r)       # dates and times in the text are the routine's own
    with schedule.scoped(None if zone == tz_name() else {**hours.DEFAULT, "timezone": zone}):
        return _build_result(data, r, now)


def _build_result(data: Path, r: dict, now: datetime) -> str:
    recipe = r["recipe"]
    source = _ro(data) if recipe in ("morning-plan", "savings-check-in") else contextlib.nullcontext()
    try:
        d = planning_drafts.Draft(recipe, now)
        d.source("routine", {"title": r["title"], "description": r["description"]})
        d.verified("title", "routine", "title")
        if r["description"]:
            d.verified("note", "routine", "description")
        with source as conn:
            BUILDERS[recipe](d, conn, data, r, now)
        if recipe in ("morning-plan", "bill-watcher") and r.get("description"):
            d.line("Your note: \u201c{note}\u201d.", keep=True)
        return d.render(RESULT_MAX)
    except planning_drafts.DraftError as exc:
        return WITHHELD.format(code=exc.code)


def _held(data: Path, now: datetime) -> bool:
    try:
        from . import controls
        return bool(controls._held(data, now))
    except Exception:  # noqa: BLE001 — unreadable HOLD state: treat as held (fail closed)
        return True


# Fire-claim liveness, equivalent to the installed Hermes helpers (requalify on Hermes changes):
# cron/jobs.py ``_claim_is_live`` (aware ``at`` aged within [0, FIRE_CLAIM_TTL_SECONDS) and owner not provably dead),
# cron/scheduler_ownership.py ``_claim_owner_is_dead`` (``adopted_by`` overrides ``by``; only a ``host:pid[...]``
# owner on THIS host whose pid provably no longer exists is dead) and gateway/status.py ``_pid_exists``.
# The runner reimplements them rather than importing Hermes into the fixed script; tests compare both.
FIRE_CLAIM_TTL_S = 300          # cron.constants.FIRE_CLAIM_TTL_SECONDS
_CLAIM_REQUIRED = frozenset({"by", "at"})
_CLAIM_ALLOWED = _CLAIM_REQUIRED | {"adopted_by"}   # cron/fire_claim_loss.py adopt_fire_claim_owner


def _pid_exists(pid: int) -> bool:
    """POSIX ``gateway.status._pid_exists``: psutil, zombies dead; else ``os.kill(pid, 0)`` (no ``ps`` subprocess
    from the fixed script, so without psutil a zombie counts as alive until the claim TTL). Windows, like Hermes there:
    ``OpenProcess`` only, never psutil and never ``os.kill`` (it would signal the console group); any probe failure
    is not proof of life, so the claim is not treated as live (no publication)."""
    if win_io.IS_WINDOWS:
        return win_io.windows_pid_exists(pid)
    try:
        import psutil  # type: ignore
    except ImportError:
        psutil = None
    if psutil is not None:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return False
        except getattr(psutil, "NoSuchProcess", ()):
            return False
        except Exception:  # noqa: BLE001 — fall through to the authoritative check, as Hermes does
            pass
        return bool(psutil.pid_exists(pid))
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _claim_owner_dead(claim: dict) -> bool:
    parts = str(claim.get("adopted_by") or claim.get("by") or "").split(":")
    if len(parts) < 2 or not parts[1].isdigit():
        return False
    try:
        import socket
        if parts[0] != socket.gethostname():
            return False
        return not _pid_exists(int(parts[1]))
    except Exception:  # noqa: BLE001 — a failed probe proves nothing (Hermes: fail safe to the TTL)
        return False


def _claim_live(claim, now: datetime) -> bool:
    """A well-formed Hermes fire claim that Hermes itself would treat as live at ``now``. Shape is checked here;
    liveness never comes from the key set. A dead owner (``adopted_by`` first) releases the claim at once."""
    if (not isinstance(claim, dict) or not _CLAIM_REQUIRED <= set(claim) <= _CLAIM_ALLOWED
            or not isinstance(claim["by"], str) or not re.fullmatch(r".+:[a-f0-9]{32}", claim["by"])
            or ("adopted_by" in claim and (not isinstance(claim["adopted_by"], str) or not claim["adopted_by"]))):
        return False
    try:
        age = (now.astimezone(timezone.utc) - _instant(claim["at"])).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return False
    return 0 <= age < FIRE_CLAIM_TTL_S and not _claim_owner_dead(claim)


def _claimed_slot(r: dict, jobs: dict, now: datetime) -> str | None:
    """A scan stamps last_dispatch + pending_slot. Only claim_job_for_fire clears pending_slot and
    establishes the live claim. A manual/extra claim, a scan without a claim, or a claim whose owner
    has exited (even if its record is otherwise unchanged) is not a dispatch."""
    status, job = ownership(r, jobs)
    if status != "ok" or not r["enabled"] or not job or not job["enabled"] or job.get("pending_slot") is not None:
        return None
    claim, dispatch = job.get("fire_claim"), job.get("last_dispatch")
    if (not isinstance(claim, dict) or not _claim_live(claim, now) or not isinstance(dispatch, dict)
            or dispatch.get("kind") != "on_time"):
        return None
    try:
        slot = due_slot(r, now)
        scheduled = _instant(dispatch["scheduled_at"])
        if (slot is None or scheduled != slot.astimezone(timezone.utc)
                or scheduled.astimezone(slot.tzinfo).strftime("%H:%M") != r["time"]
                or scheduled <= max(_instant(r["eligible_after"]), _instant(job["created_at"]))
                or (job.get("last_run_at") and _instant(job["last_run_at"]) >= scheduled)
                or not scheduled <= _instant(dispatch["dispatched_at"]) <= _instant(claim["at"]) <= now.astimezone(timezone.utc)
                or _instant(job["next_run_at"]) <= now.astimezone(timezone.utc)):
            return None
        return slot.isoformat()
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def run_due(home: Path, now: datetime) -> dict:
    """The fixed script gets no job ID. Only currently claimed, approved occurrences can coalesce. Every
    published row's claim must still be live when the result is written (its owner may exit while sources
    are read); liveness at publication uses ``now`` advanced by the elapsed monotonic time."""
    started = _time.monotonic()
    home = Path(home)
    data = _data(home)
    empty = {"ran": [], "held": 0, "already_done": 0}
    if not runner_installed(home) or not _dir(data, create=False):
        return empty
    with _locked(data) as d:
        reg = load_registry(data)
        if reg.get("pending") is not None:
            return empty
        jobs = snapshot(home)
        before = load_results(data)
        results = dict(before)
        ran, held, skipped = [], 0, 0
        for r in reg["routines"]:
            key = _claimed_slot(r, jobs, now)
            if key is None:
                continue
            prev = results.get(r["id"], {})
            # Date and clock time without the offset: a date that comes round again after a move to a zone further
            # west has already had its run.
            if str(prev.get("slot"))[:16] == key[:16]:
                skipped += 1
                continue
            if _held(data, now):
                results[r["id"]] = {**prev, "slot": key, "held_at": _stamp(now)}
                held += 1
                continue
            try:
                text = build_result(data, r, now)
            except Exception:  # noqa: BLE001 — one routine never breaks the others
                text = "This routine couldn't be prepared this time (Ruby's data could not be read)."
            results[r["id"]] = {"slot": key, "last_result": text, "last_run": _stamp(now)}
            ran.append(r["id"])
        if results != before:
            # Don't hold up cron while reading local sources. Revalidate under its actual flock before publishing.
            lock_path = home / "cron/.jobs.lock"
            with os.fdopen(win_io.open_file(lock_path, os.O_RDONLY), "rb") as lock:
                win_io.lock(lock, exclusive=False, blocking=False)
                try:
                    current = snapshot(home)
                    if not win_io.same_file(lock, lock_path) or not runner_installed(home):
                        return empty
                    for row in reg["routines"]:
                        if before.get(row["id"]) != results.get(row["id"]):
                            jid = row["job_id"]
                            if _canon(current.get(jid)) != _canon(jobs[jid]):
                                return empty
                    if ran and _held(data, now):
                        return empty
                    # Last check before the write: an unchanged record can still name an owner that has exited.
                    published = now + timedelta(seconds=max(0.0, _time.monotonic() - started))
                    for row in reg["routines"]:
                        if (before.get(row["id"]) != results.get(row["id"])
                                and not _claim_live(current[row["job_id"]].get("fire_claim"), published)):
                            return empty
                    _write_json(d / RESULTS, results)
                finally:
                    if win_io.IS_WINDOWS:
                        win_io.unlock(lock)   # POSIX: closing the file releases the flock
    return {"ran": ran, "held": held, "already_done": skipped}


def runner_main(home: Path) -> int:
    """Entry of ``ruby_ideas_run.py``: ``home`` is the profile home (the script's scripts dir's parent). Prints one
    short local line (cron delivery is ``local``); a fixed code on failure, never data."""
    try:
        res = run_due(home, _now())
    except IdeasError as exc:
        print(f"ruby ideas: not run ({exc.code})")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"ruby ideas: not run (internal:{type(exc).__name__})")
        return 1
    if res["ran"]:
        print(f"ruby ideas: {len(res['ran'])} routine result(s) updated in Ideas")
    elif res["held"]:
        print("ruby ideas: skipped while Ruby is on HOLD")
    return 0
