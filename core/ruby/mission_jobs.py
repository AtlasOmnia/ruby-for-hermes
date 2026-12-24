"""Beta 5 (G): the optional, separately enabled mission job and its lifecycle. Standard library only.

One local no-agent Hermes cron job per Ruby profile, owned through a private registry, never through a name:

* ``[ruby-missions m<16 hex>]`` runs the fixed entry ``ruby_missions.py`` every 10 minutes on Ruby's clock, with
  ``catch_up=False`` and ``grace_minutes=0`` (Hermes floors that at its 120 s tick tolerance): a missed slot is
  fast-forwarded, never replayed. ``deliver`` and ``failure_deliver`` are ``local``; no prompt, no toolsets.
* Nothing creates it but an explicit :func:`enable`. ``rubyctl install`` / ``upgrade`` / ``reschedule`` never do.
* Registration is plumbing, not permission: the fired entry only reaches ``ruby.missions.worker.main()`` (a W2
  zero-argument function returning ``int``) and the worker decides from its own settings whether anything runs.
  A missing or unloadable worker fails closed.

Ownership is the registry row (``workspace/mission_job/job.json``) AND the job matching the fixed definition
exactly (:func:`ownership`). Every scheduler mutation persists an intent first (``pending``) inside Hermes' cron
store lock; a crash between the intent and the finalized row is reconciled on the next lifecycle call by the
random registration name the intent recorded before the job existed. A job is adopted only when exactly one job
carries that name AND matches the fixed definition; a lookalike, a duplicate or a hand-edited job is never
adopted, changed or removed (``needs_review``). Foreign jobs are never touched.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import inspect
import json
import os
import re
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ideas, win_io

SCHEMA = "ruby-mission-job/v1"
ENTRY = "ruby_missions.py"
ENTRY_SHA256 = "87f99d03e2a840f74f17a92fe8f3817b3ecb371b3a75602cbf2c45c98f8ab9cd"   # ruby_missions.py packaged bytes (tests compare)
TAG = "[ruby-missions "
DIRNAME = "mission_job"
REGISTRY = "job.json"
FIRES = "last_fire.json"
LOCK = ".lock"
CADENCE = "*/10 * * * *"
PERIOD = timedelta(minutes=10)
GRACE_MINUTES = 0
LATEST_START_BEFORE_DEADLINE = timedelta(minutes=15)
CREATE_SKEW = timedelta(seconds=120)      # Hermes' clock vs ours when proving an interrupted create
WORKER_MODULE = "ruby.missions.worker"
WORKER_FILES = ("ruby/missions/__init__.py", "ruby/missions/worker.py")
PAUSE_REASON = "Disabled in Ruby missions"
NAME_RE = re.compile(r"^\[ruby-missions m[0-9a-f]{16}\]$")
STATES = ("absent", "enabled", "disabled")
OPS = ("create", "resume", "pause", "remove")
LOCK_TIMEOUT_S = 10.0
FILE_MAX = 1 << 16
FIXED = dict(prompt="", script=ENTRY, no_agent=True, enabled_toolsets=[], deliver="local", failure_deliver="local",
             attach_to_session=False, catch_up=False, grace_minutes=GRACE_MINUTES)
NOTE = ("Registration does not authorize execution: each fire only starts Ruby's mission worker, which decides from "
        "its own mission settings (off by default) whether any prep runs, and works on a quote comparison only after "
        "you start it in Controls.")


class MissionJobError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@contextlib.contextmanager
def _codes():
    """Report the scheduler guard's fixed codes as this module's."""
    try:
        yield
    except ideas.IdeasError as exc:
        raise MissionJobError(exc.code) from None


# ---------------------------------------------------------------- time and schedule

def _now() -> datetime:
    with _codes():
        return ideas._now()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _instant(value) -> datetime:
    return ideas._instant(value)


def latest_start(deadline: datetime) -> datetime:
    """The last instant a mission run may still start for a decision due at ``deadline`` (aware)."""
    if not isinstance(deadline, datetime) or deadline.tzinfo is None:
        raise MissionJobError("invalid:deadline")
    return deadline - LATEST_START_BEFORE_DEADLINE


def may_start(now: datetime, deadline: datetime) -> bool:
    """False at or after :func:`latest_start`; a missed window is never caught up later."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise MissionJobError("invalid:now")
    return now < latest_start(deadline)


def _on_lattice(dt: datetime) -> bool:
    local = dt.astimezone(ideas._tz())
    return local.minute % 10 == 0 and local.second == 0 and local.microsecond == 0


# ---------------------------------------------------------------- paths and registry

def _safe_node(path: Path, *, directory: bool = False) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    except OSError:
        raise MissionJobError("unsafe_path") from None
    ok = win_io.is_dir_stat(st) if directory else (win_io.is_reg_stat(st) and st.st_nlink == 1)
    if not ok:
        raise MissionJobError("unsafe_path")


def check_paths(home: Path) -> Path:
    """The Ruby profile home, its scheduler and this module's own nodes, all plain (no links); returns workspace."""
    home = Path(home)
    with _codes():
        ideas.check_paths(home)
    data = home / "workspace"
    _safe_node(data / DIRNAME, directory=True)
    for rel in (REGISTRY, FIRES, LOCK):
        _safe_node(data / DIRNAME / rel)
    _safe_node(home / "scripts" / ENTRY)
    for rel in ("ruby/missions", *WORKER_FILES, "ruby/mission_jobs.py"):
        _safe_node(home / "scripts" / rel, directory=rel == "ruby/missions")
    if not data.is_dir():
        raise MissionJobError("no_workspace")
    return data


def _dir(data: Path, create: bool) -> Path | None:
    d = data / DIRNAME
    try:
        st = os.lstat(d)
    except FileNotFoundError:
        if not create:
            return None
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:   # a concurrent first enable created it: re-check what is there now
            pass
        st = os.lstat(d)
    if not win_io.is_dir_stat(st):
        raise MissionJobError("unsafe_path")
    return d


def empty() -> dict:
    return {"schema": SCHEMA, "seq": 0, "state": "absent", "job_id": None, "name": None, "job_created_at": None,
            "enabled_at": None, "updated_at": None, "pending": None}


def _valid_pending(p) -> bool:
    if p is None:
        return True
    return (isinstance(p, dict) and set(p) == {"op", "name", "job_id", "at", "before"} and p["op"] in OPS
            and isinstance(p["name"], str) and NAME_RE.match(p["name"]) is not None
            and (p["job_id"] is None or isinstance(p["job_id"], str)) and isinstance(p["at"], str)
            and p["before"] in STATES)


def _valid(doc) -> bool:
    if not isinstance(doc, dict) or set(doc) != set(empty()) or doc["schema"] != SCHEMA:
        return False
    if type(doc["seq"]) is not int or doc["seq"] < 0 or doc["state"] not in STATES:
        return False
    for key in ("job_id", "name", "job_created_at", "enabled_at", "updated_at"):
        if doc[key] is not None and not isinstance(doc[key], str):
            return False
    if doc["name"] is not None and not NAME_RE.match(doc["name"]):
        return False
    if (doc["state"] == "absent") != (doc["job_id"] is None):
        return False
    if doc["job_id"] is not None and (doc["name"] is None or doc["job_created_at"] is None
                                      or doc["enabled_at"] is None):
        return False
    try:
        for key in ("job_created_at", "enabled_at", "updated_at"):
            if doc[key] is not None:
                _instant(doc[key])
        if doc["pending"] is not None:
            _instant(doc["pending"]["at"])
    except (TypeError, ValueError, OverflowError, KeyError):
        return False
    return _valid_pending(doc["pending"])


def load(data: Path) -> dict:
    """The registry, or :func:`empty` when Ruby never registered the job. Invalid or unsafe: refused."""
    d = _dir(data, create=False)
    if d is None:
        return empty()
    with _codes():
        doc = ideas._read_json(d / REGISTRY)
    if doc is None:
        return empty()
    if not _valid(doc):
        raise MissionJobError("registry_invalid")
    return doc


def _save(data: Path, reg: dict) -> None:
    if not _valid(reg):
        raise MissionJobError("registry_invalid")
    d = _dir(data, create=True)
    assert d is not None
    with _codes():
        ideas._write_json(d / REGISTRY, reg)
    if ideas._canon(load(data)) != ideas._canon(reg):
        raise MissionJobError("registry_unverified")


@contextlib.contextmanager
def locked(data: Path):
    """This registry's own exclusive lock (never the Ideas lock). Order: Ideas, then this, then the cron store."""
    d = _dir(data, create=True)
    assert d is not None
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
                    raise MissionJobError("busy") from None
                _time.sleep(0.05)
        check_paths(data.parent)
        if not win_io.same_file(fd, d / LOCK):
            raise MissionJobError("unsafe_path")   # archived by an uninstall while we waited
        yield d
    finally:
        try:
            if held and win_io.IS_WINDOWS:
                win_io.unlock(fd)
        finally:
            os.close(fd)


# ---------------------------------------------------------------- installed files

def _pinned_file(path: Path, digest: str | None) -> bool:
    try:
        st = os.lstat(path)
        if not win_io.is_reg_stat(st) or st.st_nlink != 1 or st.st_size > (1 << 20):
            return False
        if digest is None:
            return True
        with os.fdopen(win_io.open_file(path, os.O_RDONLY), "rb") as fh:
            live = os.fstat(fh.fileno())
            same = win_io.same_file(fh, path) if win_io.IS_WINDOWS else os.path.samestat(live, st)
            return same and hashlib.sha256(fh.read((1 << 20) + 1)).hexdigest() == digest
    except OSError:
        return False


def entry_installed(home: Path) -> bool:
    """The packaged ``ruby_missions.py`` bytes, as a plain file in the profile's scripts dir."""
    return _pinned_file(Path(home) / "scripts" / ENTRY, ENTRY_SHA256)


def worker_installed(home: Path) -> bool:
    """The W2 worker package files are installed beside Ruby's package (plain files). Not proof it loads."""
    scripts = Path(home) / "scripts"
    try:
        if not win_io.is_dir_stat(os.lstat(scripts / "ruby" / "missions")):
            return False
    except OSError:
        return False
    return all(_pinned_file(scripts / rel, None) for rel in WORKER_FILES)


# ---------------------------------------------------------------- ownership

def _want(reg_like: dict, job_id: str, created_at) -> dict:
    return dict(FIXED, id=job_id, name=reg_like["name"], created_at=created_at, timezone=ideas.tz_name(),
                schedule=dict(kind="cron", expr=CADENCE, display=CADENCE), schedule_display=CADENCE,
                repeat={"times": None}, skills=[], skill=None, model=None, provider=None, base_url=None,
                monitor_script=None, monitor_url=None, monitor_state=None, context_from=None, origin=None,
                workdir=None)


def _shape(job: dict, want: dict) -> str:
    """``active`` / ``paused`` when *job* is exactly the fixed definition in a clean lifecycle state, else ``drift``."""
    config = {k: v for k, v in (ideas._job_print(job) or {}).items() if k not in ideas._LIFECYCLE}
    active = job.get("enabled") is True and job.get("state") == "scheduled" and job.get("paused_at") is None
    paused = job.get("enabled") is False and job.get("state") == "paused" and bool(job.get("paused_at"))
    try:
        if paused:
            _instant(job["paused_at"])
        if active or job.get("next_run_at") is not None:
            if not _on_lattice(_instant(job["next_run_at"])):
                return "drift"
    except (KeyError, TypeError, ValueError, OverflowError):
        return "drift"
    if not (active or paused) or ideas._canon(config) != ideas._canon(want):
        return "drift"
    return "active" if active else "paused"


def ownership(reg: dict, jobs: dict) -> tuple[str, dict | None]:
    """``ok`` / ``missing`` / ``drift`` for the registered job (``missing`` when none is registered)."""
    job = jobs.get(reg.get("job_id") or "")
    if job is None:
        return "missing", None
    shape = _shape(job, _want(reg, reg["job_id"], reg["job_created_at"]))
    return ("drift" if shape == "drift" else "ok"), job


def _adoptable(pending: dict, jobs: dict) -> tuple[str, dict | None]:
    """An interrupted create: ``none`` (no job carries the registration name), ``one`` (exactly one, fixed
    definition, created after the intent) or ``needs_review`` (a duplicate, a lookalike or a changed job)."""
    named = [j for j in jobs.values() if j.get("name") == pending["name"]]
    if not named:
        return "none", None
    if len(named) != 1:
        return "needs_review", None
    job = named[0]
    try:
        created = _instant(job["created_at"])
        if created < _instant(pending["at"]) - CREATE_SKEW:
            return "needs_review", None
    except (KeyError, TypeError, ValueError, OverflowError):
        return "needs_review", None
    if _shape(job, _want(pending, job.get("id"), job["created_at"])) != "active":
        return "needs_review", None
    return "one", job


def owned_job_id(data: Path, jobs: dict) -> str | None:
    """The job ID Ruby owns now (registered and exactly as set up), for verify / uninstall; ``None`` when there is
    none or the registered job drifted (left alone). An unreconciled intent is refused (``registration_pending``)."""
    reg = load(data)
    if reg["pending"] is not None:
        raise MissionJobError("registration_pending")
    status, _job = ownership(reg, jobs)
    return reg["job_id"] if status == "ok" else None


# ---------------------------------------------------------------- read-only status

def _scheduler_state(job: dict | None) -> str:
    if job is None:
        return "none"
    if job.get("enabled") is True and job.get("state") == "scheduled":
        return "active"
    return "paused" if job.get("enabled") is False else "other"


def status(home) -> dict:
    """Read-only view for rubyctl / Controls: never creates the registry, a lock or a job."""
    try:
        home = Path(home)
        data = check_paths(home)
        reg = load(data)
        with _codes():
            jobs = ideas.snapshot(home)
        own, job = ownership(reg, jobs)
        if reg["job_id"] is None:
            own = "none"
        return {"ok": True, "state": reg["state"], "job_id": reg["job_id"], "name": reg["name"], "ownership": own,
                "scheduler": _scheduler_state(job if own == "ok" else None),
                "next_run_at": job.get("next_run_at") if own == "ok" and job else None,
                "last_run_at": job.get("last_run_at") if own == "ok" and job else None,
                "last_status": job.get("last_status") if own == "ok" and job else None,
                "pending": reg["pending"]["op"] if reg["pending"] else None,
                "cadence": CADENCE, "catch_up": False, "latest_start_minutes_before_deadline": 15,
                "entry_installed": entry_installed(home), "worker_installed": worker_installed(home),
                "authorizes_execution": False, "note": NOTE}
    except MissionJobError as exc:
        return {"ok": False, "code": exc.code}
    except Exception as exc:  # noqa: BLE001 — fixed code only
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}


def preview(home, op: str) -> dict:
    """What :func:`enable` / :func:`disable` / :func:`remove` would do now (dry run; changes nothing)."""
    st = status(home)
    if not st["ok"]:
        return st
    if op not in ("enable", "disable", "remove", "recover"):
        return {"ok": False, "code": "invalid:op"}
    jid = st["job_id"]
    if st["pending"]:
        effects = [f"reconcile the interrupted {st['pending']} first (adopt only an exact owned job; else stop)"]
    else:
        effects = []
    if st["ownership"] == "drift":
        return {"ok": False, "code": "job_drift", "effects": effects}
    if op == "enable":
        if st["ownership"] == "ok" and st["scheduler"] == "active":
            effects.append(f"nothing: mission job {jid} is already enabled")
        elif st["ownership"] == "ok":
            effects.append(f"resume mission job {jid} at its next future 10-minute slot (no catch-up)")
        else:
            effects.append(f"create one local no-agent job ({CADENCE}, {ideas.tz_name()}, catch_up off, script "
                           f"{ENTRY})")
        effects.append(NOTE)
    elif op == "disable":
        effects.append(f"pause mission job {jid}" if st["ownership"] == "ok" and st["scheduler"] == "active"
                       else "nothing: no enabled mission job")
    elif op == "remove":
        effects.append(f"remove mission job {jid}" if st["ownership"] == "ok" else "nothing: no owned mission job")
    return {"ok": True, "effects": effects}


# ---------------------------------------------------------------- lifecycle (under both locks)

def _cron(home: Path, cj):
    if cj is not None:
        return cj
    with _codes():
        return ideas.cron_api(home)


@contextlib.contextmanager
def _transaction(cj, home: Path):
    with _codes(), ideas.store_transaction(cj, home) as jobs:
        yield jobs


def _snap(home: Path) -> dict:
    with _codes():
        return ideas.snapshot(home)


def _finish(data: Path, reg: dict, **row) -> dict:
    reg = dict(reg, **row, pending=None, seq=reg["seq"] + 1, updated_at=_iso(_now()))
    _save(data, reg)
    return reg


def _intent(data: Path, reg: dict, op: str, name: str, job_id: str | None) -> dict:
    pending = {"op": op, "name": name, "job_id": job_id, "at": _iso(_now()), "before": reg["state"]}
    intent = dict(reg, pending=pending)
    _save(data, intent)
    return intent


def _recover(cj, home: Path, data: Path, reg: dict) -> dict:
    """Settle an interrupted intent from the scheduler's actual state. Never guesses: anything that is not provably
    Ruby's exact job stops with ``needs_review`` and changes nothing."""
    p = reg["pending"]
    if p is None:
        return reg
    jobs = _snap(home)
    base = {k: v for k, v in reg.items()}
    if p["op"] == "create":
        found, job = _adoptable(p, jobs)
        if found == "none":
            return _finish(data, base)            # the create never reached the store: the row stays as it was
        if found != "one":
            raise MissionJobError("needs_review")
        return _finish(data, base, state="enabled", job_id=job["id"], name=p["name"],
                       job_created_at=job["created_at"], enabled_at=p["at"])
    status, job = ownership(reg, jobs)
    if status == "drift":
        raise MissionJobError("needs_review")
    if status == "missing":
        return _finish(data, base, **_absent())
    if p["op"] == "remove":
        if not cj.remove_job(reg["job_id"]) or reg["job_id"] in _snap(home):
            raise MissionJobError("scheduler_error")
        return _finish(data, base, **_absent())
    shape = _scheduler_state(job)
    return _finish(data, base, state="enabled" if shape == "active" else "disabled",
                   enabled_at=p["at"] if p["op"] == "resume" else reg["enabled_at"])


def _absent() -> dict:
    return {"state": "absent", "job_id": None, "name": None, "job_created_at": None, "enabled_at": None}


def _result(reg: dict, changed: bool, **extra) -> dict:
    return {"ok": True, "state": reg["state"], "job_id": reg["job_id"], "changed": changed, **extra}


def _run(home, verb, cj):
    try:
        home = Path(home)
        data = check_paths(home)
        cj = _cron(home, cj)
        with locked(data):
            return verb(cj, home, data)
    except MissionJobError as exc:
        return {"ok": False, "code": exc.code}
    except Exception as exc:  # noqa: BLE001 — fixed code only, never data
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}


def _enable(cj, home: Path, data: Path) -> dict:
    with _transaction(cj, home):
        reg = _recover(cj, home, data, load(data))
        if not entry_installed(home):
            raise MissionJobError("entry_missing")
        if not worker_installed(home):
            raise MissionJobError("worker_missing")
        jobs = _snap(home)
        status, job = ownership(reg, jobs)
        if status == "drift":
            raise MissionJobError("job_drift")
        if status == "ok" and _scheduler_state(job) == "active":
            if reg["state"] != "enabled":
                reg = _finish(data, reg, state="enabled")
            return _result(reg, False, next_run_at=job.get("next_run_at"))
        if status == "ok":
            intent = _intent(data, reg, "resume", reg["name"], reg["job_id"])
            # One update regenerates a future slot; a bare resume would keep the slot missed while paused.
            got = cj.update_job(reg["job_id"], {"schedule": CADENCE, "next_run_at": None, "enabled": True,
                                                "state": "scheduled", "paused_at": None, "paused_reason": None})
            row = dict(state="enabled", enabled_at=intent["pending"]["at"])
        else:
            if reg["job_id"] is not None:       # removed behind Ruby's back: the row is stale, start over
                reg = _finish(data, reg, **_absent())
            name = f"{TAG}m{os.urandom(8).hex()}]"
            if any(j.get("name") == name for j in jobs.values()):
                raise MissionJobError("needs_review")
            intent = _intent(data, reg, "create", name, None)
            got = cj.create_job(schedule=CADENCE, name=name, timezone=ideas.tz_name(), **FIXED)
            if not got or got.get("id") in jobs:
                raise MissionJobError("scheduler_error")
            row = dict(state="enabled", job_id=got["id"], name=name, job_created_at=got["created_at"],
                       enabled_at=intent["pending"]["at"])
        # Verify the scheduler's own record before the row is final; on failure the intent stays for recovery.
        status, saved = ownership(dict(intent, **row), _snap(home))
        if not got or status != "ok" or _scheduler_state(saved) != "active" or not saved.get("next_run_at"):
            raise MissionJobError("scheduler_error")
        if _instant(saved["next_run_at"]) <= _now().astimezone(timezone.utc):
            raise MissionJobError("scheduler_error")
        return _result(_finish(data, intent, **row), True, next_run_at=saved["next_run_at"])


def _disable(cj, home: Path, data: Path) -> dict:
    with _transaction(cj, home):
        reg = _recover(cj, home, data, load(data))
        status, job = ownership(reg, _snap(home))
        if status == "drift":
            raise MissionJobError("job_drift")
        if status == "missing":
            if reg["job_id"] is not None:
                reg = _finish(data, reg, **_absent())
            return _result(reg, False)
        if _scheduler_state(job) != "active":
            if reg["state"] != "disabled":
                reg = _finish(data, reg, state="disabled")
            return _result(reg, False)
        intent = _intent(data, reg, "pause", reg["name"], reg["job_id"])
        got = cj.pause_job(reg["job_id"], reason=PAUSE_REASON)
        status, saved = ownership(intent, _snap(home))
        if not got or status != "ok" or _scheduler_state(saved) != "paused":
            raise MissionJobError("scheduler_error")
        return _result(_finish(data, intent, state="disabled"), True)


def _remove(cj, home: Path, data: Path) -> dict:
    with _transaction(cj, home):
        reg = _recover(cj, home, data, load(data))
        status, _job = ownership(reg, _snap(home))
        if status == "drift":
            raise MissionJobError("job_drift")   # hand-edited: left in place for the operator
        if status == "missing":
            if reg["job_id"] is not None:
                reg = _finish(data, reg, **_absent())
            return _result(reg, False)
        intent = _intent(data, reg, "remove", reg["name"], reg["job_id"])
        if not cj.remove_job(reg["job_id"]) or reg["job_id"] in _snap(home):
            raise MissionJobError("scheduler_error")
        return _result(_finish(data, intent, **_absent()), True)


def _recover_only(cj, home: Path, data: Path) -> dict:
    with _transaction(cj, home):
        before = load(data)
        reg = _recover(cj, home, data, before)
        return _result(reg, before["pending"] is not None)


def enable(home, cj=None) -> dict:
    """Create (or resume) the one owned mission job. Idempotent; refuses without the packaged entry and an installed
    worker; reconciles an interrupted earlier call first. Never authorizes execution (see :data:`NOTE`)."""
    try:
        if not entry_installed(home):   # retired / uninstalled profile: refuse before the registry dir is created
            return {"ok": False, "code": "entry_missing"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}
    return _run(home, _enable, cj)


def _retire(cj, home: Path, data: Path) -> dict:
    """Uninstall fence (under this registry's lock, inside Ruby's Ideas lock): settle the owned job like
    :func:`remove`, then unlink the pinned entry so no later :func:`enable` (which needs the entry under this same
    lock) and no fire can register or start anything again. A hand-edited job is left alone and reported."""
    try:
        res = _remove(cj, home, data)
    except MissionJobError as exc:
        if exc.code != "job_drift":
            raise
        res = {"ok": False, "code": "job_drift"}
    entry = home / "scripts" / ENTRY
    if entry_installed(home):              # exactly the packaged bytes: removing them loses nothing
        os.unlink(entry)
    if os.path.lexists(entry) and entry_installed(home):
        raise MissionJobError("scheduler_error")
    return dict(res, fenced=True)


def retire(home, cj=None) -> dict:
    """``rubyctl uninstall`` only: remove the owned job and fence the profile against a concurrent or later
    :func:`enable` (see :func:`_retire`). ``{"ok", "code"?, "fenced"}``; ``job_drift`` still fences."""
    return _run(home, _retire, cj)


def disable(home, cj=None) -> dict:
    """Pause the owned job (kept registered); idempotent."""
    return _run(home, _disable, cj)


def remove(home, cj=None) -> dict:
    """Remove the owned job and clear the row; idempotent. A changed job is refused and left alone."""
    return _run(home, _remove, cj)


def recover(home, cj=None) -> dict:
    """Only settle an interrupted intent (adopt the exact owned job, finish a removal, or clear a create that never
    reached the store); ``needs_review`` otherwise."""
    return _run(home, _recover_only, cj)


# ---------------------------------------------------------------- the fixed cron entry

def claimed_fire(reg: dict, job: dict | None, now: datetime) -> str | None:
    """The on-time 10-minute slot Hermes is firing the owned job for right now, or ``None``. A manual run, a late or
    catch-up dispatch, a slot from before enablement, a dead or stale fire claim, or a slot older than one period is
    not a scheduled execution."""
    if job is None or ownership(reg, {job.get("id"): job})[0] != "ok" or job.get("enabled") is not True:
        return None
    if job.get("pending_slot") is not None:
        return None
    claim, dispatch = job.get("fire_claim"), job.get("last_dispatch")
    if not isinstance(claim, dict) or not ideas._claim_live(claim, now) or not isinstance(dispatch, dict):
        return None
    if dispatch.get("kind") != "on_time":
        return None
    try:
        at = now.astimezone(timezone.utc)
        scheduled = _instant(dispatch["scheduled_at"])
        if (not _on_lattice(scheduled) or scheduled <= max(_instant(reg["enabled_at"]), _instant(job["created_at"]))
                or (job.get("last_run_at") and _instant(job["last_run_at"]) >= scheduled)
                or not scheduled <= _instant(dispatch["dispatched_at"]) <= _instant(claim["at"]) <= at
                or at - scheduled > PERIOD or _instant(job["next_run_at"]) <= at):
            return None
        return scheduled.isoformat()
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _fence(data: Path, job_id: str, slot: str | None) -> bool:
    """Record that *slot* of *job_id* started; False when it (or a later slot) already did. A re-fire of the same
    claim, e.g. after the scheduler or the worker died, never starts the worker twice: recovery waits for the next
    authorized slot. The lock is released before the worker runs, so disable / remove never wait on it."""
    if slot is None:
        return False
    with locked(data) as d:
        with _codes():
            last = ideas._read_json(d / FIRES)
        if last is not None:
            if (not isinstance(last, dict) or set(last) != {"job_id", "slot"} or not isinstance(last["slot"], str)
                    or not isinstance(last["job_id"], str)):
                raise MissionJobError("registry_invalid")
            if last["job_id"] == job_id and _instant(last["slot"]) >= _instant(slot):
                return False
        with _codes():
            ideas._write_json(d / FIRES, {"job_id": job_id, "slot": slot})
        return True


def _load_worker(home: Path):
    """``ruby.missions.worker.main`` from THIS profile's scripts dir, zero-argument; ``None`` when missing, failing
    to import, loaded from anywhere else, or of another shape."""
    expected = (Path(home) / "scripts" / "ruby" / "missions" / "worker.py").resolve()
    if not worker_installed(home):
        return None
    try:
        mod = importlib.import_module(WORKER_MODULE)
        if Path(getattr(mod, "__file__", "") or "").resolve() != expected:
            return None
        fn = getattr(mod, "main", None)
        if not callable(fn):
            return None
        inspect.signature(fn).bind()
        return fn
    except Exception:  # noqa: BLE001 — any import or shape failure: fail closed
        return None


def scheduled_main(home: Path) -> int:
    """Entry of ``ruby_missions.py`` (``home`` = the profile home). Runs the worker only for an on-time fire of the
    registered, unchanged, enabled job, with no HOLD and no unreconciled intent. Prints one fixed line on refusal,
    never data; the worker's own output is its own."""
    def refuse(code: str) -> int:
        print(f"ruby missions: not run ({code})")
        return 1

    try:
        home = Path(home)
        data = check_paths(home)
        reg = load(data)
        if reg["pending"] is not None:
            return refuse("registration_pending")
        if reg["state"] != "enabled" or reg["job_id"] is None:
            return refuse("not_enabled")
        now = _now()
        jobs = _snap(home)
        status, job = ownership(reg, jobs)
        if status != "ok":
            return refuse(f"job_{status}")
        if claimed_fire(reg, job, now) is None:
            return refuse("not_scheduled_fire")
        if not entry_installed(home):
            return refuse("entry_changed")
        if ideas._held(data, now):
            return refuse("held")
        main = _load_worker(home)
        if main is None:
            return refuse("worker_unavailable")
        slot = claimed_fire(reg, job, now)
        if not _fence(data, reg["job_id"], slot):
            return refuse("already_started")
    except MissionJobError as exc:
        return refuse(exc.code)
    except Exception as exc:  # noqa: BLE001
        return refuse(f"internal:{type(exc).__name__}")
    try:
        rc = main()
    except Exception as exc:  # noqa: BLE001 — the worker's failure is reported, never its data
        return refuse(f"worker_failed:{type(exc).__name__}")
    if type(rc) is not int:
        return refuse("worker_result_invalid")
    return rc
