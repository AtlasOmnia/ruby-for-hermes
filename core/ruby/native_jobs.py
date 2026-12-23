"""Native notifications, lifecycle lane: the owner's ONE opt-in choice of a Hermes home channel for Ruby's fixed,
content-free notice, and the single pinned Hermes cron job that prints it.

Public API (every error is a :class:`NativeError`, a ``ValueError`` whose text is a fixed lower_snake code):

* :func:`status` ``(data) -> {"state", "selected", "options": [{"platform", "code"}], "revision"}``. Read-only:
  never creates the state file, the lock, a job or the store. ``state`` is one of :data:`STATES`.
* :func:`select` ``(data, platform, code)`` -- ``code`` must be the one :func:`status` offers for ``platform`` now.
* :func:`disconnect` ``(data, revision)`` -- ``revision`` must be the current :func:`status` revision.
* :func:`resume` ``(data, revision)`` -- the owner's way back: ends the hold a disconnect left, so Ruby's usual
  messages may be sent again. Only from ``held``, with the current revision.
* :func:`uninstall` ``(data)`` -- ``rubyctl uninstall``: remove Ruby's own notice job, keep the hold.
* :func:`route` ``(data) -> NativeRoute | None`` -- the route the tick passes to ``sender.deliver_offer`` and the
  notice script passes to ``native_offers.take_notice``; ``None`` (hold) unless :func:`status` is ``active``.

Where it runs. Only inside the verified Ruby profile: ``HERMES_HOME`` must be this process's Hermes home, Hermes must
verify it (``hermes_host.verify_profile``) as the ``ruby`` profile, and ``data`` must be exactly its workspace (the
one ``paths.data_dir()`` names). Any other directory is ``wrong_data``.

What is stored. ``<workspace>/native-notices.json`` (owner-only, atomic replace, strict JSON) and the lock
``<workspace>/native-notices.lock``; no other state name. The file holds the selection generation, the platform key,
a digest of the pinned target, the owned job's id / name / creation time / zone, and an interrupted intent. Never a
deliver token, chat id or credential: the token lives only in Hermes' own cron store (the job's ``deliver``).

Options and codes. Options come only from the parent's ``native_targets.eligible() -> {platform: token}`` (home
channels Hermes resolves to one explicit target; topics / threads / @names / ambiguous routes already refused). A
code is an opaque SHA-256 bound to the exact profile, platform, target and current revision; the revision is a
digest of the current state including the selection generation, so any change (a new generation, a moved home, a
paused or edited job) makes older codes and revisions stale.

The job. One ``no_agent`` Hermes cron job per selection generation, named ``[ruby-notice g<N> <8 hex>]``, running the
fixed packaged ``ruby_notice.py`` (bytes pinned in :data:`SCRIPT_SHA256`) on :data:`CADENCE` in Ruby's zone, with
``deliver`` pinned to the selected token and :data:`FIXED` (``failure_deliver=local``, ``wrap_response=False``,
``attach_to_session=False``, no origin, no prompt, no toolsets, no catch-up). It is created paused, verified, and
resumed only when Ruby's installed ``[ruby] Tick`` job is active (the install's activation is respected); not installed
is ``no_job``. Ownership is the registered id AND the exact job shape AND its target digest; any other job running
``ruby_notice.py`` is a duplicate. Drift, duplicates or a stale target all fail closed (no route; the notice script
prints nothing). Only Ruby's own job ids are ever paused, changed or removed.

Order. Select: refuse with a saved private ``messages`` choice; write ``messages-disconnected`` (the legacy channel
hold) BEFORE anything is activated; persist an intent; remove the previous generation's job; create, verify, resume,
verify; finish. A failure removes the new job and leaves the hold (``held``); a crash leaves the intent (``invalid``,
no route) until :func:`disconnect` / :func:`uninstall` / :func:`select` reconcile it (own jobs only). Disconnect keeps
``messages-disconnected`` and the state file (``held``): nothing resumes the old destination until a new explicit
selection or an explicit :func:`resume`. Resume removes the state file, then the hold (a crash between them is still
``held``); it changes no mode, HOLD, credential or schedule. ``held`` is also shown for a hold with no state file (a
disconnected private channel). No selection ever made = no file = no behavior change.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ideas, native_offers, native_targets, paths, win_io
from .missions import permissions

SCHEMA = "ruby-native-notices/v1"
STATE_FILE = "native-notices.json"
LOCK_FILE = "native-notices.lock"
MARKER = "messages-disconnected"
MARKER_BODY = b"held\n"            # byte-identical to provider_setup.disconnect's hold marker
SCRIPT = "ruby_notice.py"
SCRIPT_SHA256 = "cf97311c575f7b724452be7073e1dd8222f9196af301e20373f2614710843f99"   # packaged bytes (tests compare)
TAG = "[ruby-notice "
NAME_RE = re.compile(r"^\[ruby-notice g[0-9]{1,9} [0-9a-f]{8}\]$")
CADENCE = "10,40 * * * *"          # just after each */30 tick; take_notice re-checks hours, quiet, HOLD, stops
PAUSE_REASON = "Ruby notices: created paused like Ruby's installed jobs; resume with them"
FIXED = dict(prompt="", script=SCRIPT, no_agent=True, enabled_toolsets=[], failure_deliver="local",
             attach_to_session=False, wrap_response=False, catch_up=False, grace_minutes=0)
STATES = ("off", "active", "paused", "changed", "unavailable", "invalid", "held")
OPS = ("select", "disconnect", "resume", "uninstall")
MAX_BYTES = 16 * 1024
LOCK_TIMEOUT_S = 10.0
CREATE_SKEW = timedelta(seconds=120)
CREATE_CALL = [0, ["prompt", "schedule", "name", "deliver", "origin", "script", "enabled_toolsets", "no_agent",
                   "attach_to_session", "failure_deliver", "catch_up", "paused", "paused_reason", "timezone",
                   "grace_minutes", "wrap_response"]]
_PLATFORM = re.compile(r"[a-z][a-z0-9_]{0,31}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_UNSAFE_TOKEN = re.compile(r"[\s,\x00-\x1f\x7f]")
_SEL_KEYS = {"platform", "target_sha256", "job_id", "job_name", "job_created_at", "timezone", "selected_at"}
_PENDING_KEYS = {"op", "generation", "at", "job_name", "platform", "target_sha256", "old_job_id", "old_job_name",
                 "old_target_sha256"}


class NativeError(ValueError):
    """A content-free refusal: ``str(exc)`` is the fixed code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@contextlib.contextmanager
def _codes():
    """The scheduler guard's and storage checks' fixed codes, as this module's."""
    try:
        yield
    except ideas.IdeasError as exc:
        raise NativeError(exc.code.split(":")[0]) from None
    except permissions.UnsafeStorage:
        raise NativeError("unsafe_storage") from None


def _canon(doc) -> bytes:
    return ideas._canon(doc)


def _sha(*parts) -> str:
    return hashlib.sha256(_canon(list(parts))).hexdigest()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


# ---------------------------------------------------------------- context: the verified Ruby profile only

@dataclass(frozen=True)
class _Ctx:
    home: Path
    data: Path
    profile: str


def _context(data) -> _Ctx:
    """The verified Ruby profile this process runs in, and ``data`` exactly as its workspace (never another dir)."""
    env = os.environ.get("HERMES_HOME")
    if not isinstance(data, (str, Path)) or not env:
        raise NativeError("wrong_data" if env else "profile_unverified")
    data = Path(data)
    if not data.is_absolute():
        raise NativeError("wrong_data")
    try:
        ideas.cron_api(Path(env))            # Hermes on this interpreter's path (the installed agent), never data's
    except ideas.IdeasError:
        pass                                 # no scheduler: reported as unavailable below; identity still checked
    from . import hermes_host
    try:
        import hermes_constants
        home = Path(hermes_constants.get_hermes_home())
        name = hermes_host.verify_profile(home)
    except Exception:  # noqa: BLE001 -- no Hermes, a custom or unverifiable home: nothing to offer or change
        raise NativeError("profile_unverified") from None
    if name != ideas.PROFILE or home != Path(env):
        raise NativeError("profile_unverified")
    if data != home / "workspace" or paths.profile_home(data) != home or Path(paths.data_dir()) != data:
        raise NativeError("wrong_data")
    with _codes():
        ideas.check_paths(home)
    if not data.is_dir():
        raise NativeError("no_workspace")
    return _Ctx(home=home, data=data, profile=name)


# ---------------------------------------------------------------- the state file

def _valid_iso(value) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _valid_selection(s) -> bool:
    return (isinstance(s, dict) and set(s) == _SEL_KEYS and isinstance(s["platform"], str)
            and _PLATFORM.fullmatch(s["platform"]) is not None and isinstance(s["target_sha256"], str)
            and _HEX64.fullmatch(s["target_sha256"]) is not None and isinstance(s["job_id"], str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", s["job_id"]) is not None
            and isinstance(s["job_name"], str) and NAME_RE.match(s["job_name"]) is not None
            and _valid_iso(s["job_created_at"]) and isinstance(s["timezone"], str) and s["timezone"]
            and _valid_iso(s["selected_at"]))


def _valid_pending(p) -> bool:
    if p is None:
        return True
    if not isinstance(p, dict) or set(p) != _PENDING_KEYS or p["op"] not in OPS:
        return False
    if type(p["generation"]) is not int or p["generation"] < 0 or not _valid_iso(p["at"]):
        return False
    for key in ("job_name", "old_job_name"):
        if p[key] is not None and not (isinstance(p[key], str) and NAME_RE.match(p[key])):
            return False
    for key in ("target_sha256", "old_target_sha256"):
        if p[key] is not None and not (isinstance(p[key], str) and _HEX64.fullmatch(p[key])):
            return False
    if p["platform"] is not None and not (isinstance(p["platform"], str) and _PLATFORM.fullmatch(p["platform"])):
        return False
    return p["old_job_id"] is None or isinstance(p["old_job_id"], str)


def _valid(doc) -> bool:
    return (isinstance(doc, dict) and set(doc) == {"schema", "generation", "selection", "pending"}
            and doc["schema"] == SCHEMA and type(doc["generation"]) is int and doc["generation"] >= 0
            and (doc["selection"] is None or _valid_selection(doc["selection"])) and _valid_pending(doc["pending"]))


def _strict(raw: bytes):
    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError("duplicate key")
        return dict(items)

    def const(_name):
        raise ValueError("constant")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=const)


def _read_state(data: Path) -> dict | None:
    """The validated state, ``None`` when no choice was ever made. Unsafe or malformed: ``state_invalid``."""
    try:
        raw = permissions.read_private_file(data / STATE_FILE, limit=MAX_BYTES)
    except permissions.UnsafeStorage:
        raise NativeError("state_invalid") from None
    if raw is None:
        if os.path.lexists(data / STATE_FILE):
            raise NativeError("state_invalid")
        return None
    try:
        doc = _strict(raw)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise NativeError("state_invalid") from None
    if not _valid(doc):
        raise NativeError("state_invalid")
    return doc


def _write_bytes(data: Path, name: str, body: bytes) -> None:
    """Owner-only ``<data>/<name>``: exclusive temp beside it, fsync, atomic replace, directory sync."""
    target = data / name
    win_io.check_path_length(target, reserve=24)
    tmp = data / f".{name}.{secrets.token_hex(8)}"
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            permissions.check_fd(fd, private=True)
            view = memoryview(body)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        win_io.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    win_io.sync_dir(data, nofollow=True)


def _save(data: Path, doc: dict) -> dict:
    if not _valid(doc):
        raise NativeError("state_invalid")
    with _codes():
        _write_bytes(data, STATE_FILE, json.dumps(doc, sort_keys=True, indent=1).encode("utf-8") + b"\n")
    if _canon(_read_state(data)) != _canon(doc):
        raise NativeError("state_unverified")
    return doc


def _held_doc(generation: int) -> dict:
    return {"schema": SCHEMA, "generation": generation, "selection": None, "pending": None}


def _hold_messages(data: Path) -> None:
    """The legacy private-channel hold (``provider_setup.disconnect``'s marker), written before any activation and
    kept on disconnect. An existing entry, safe or not, is left as it is (its presence is the hold)."""
    if not os.path.lexists(data / MARKER):
        with _codes():
            _write_bytes(data, MARKER, MARKER_BODY)
    if not os.path.lexists(data / MARKER):
        raise NativeError("hold_unverified")


def _resumes(data: Path) -> int:
    """How often a hold was ended here: :func:`resume` adds one byte to the lock file, which nothing else writes.
    Part of every revision, so nothing offered before a resume is accepted after it. Losing the file (uninstall archives
    it) restarts the count; an old resume still fails then, because the hold's own identity differs."""
    try:
        return os.lstat(data / LOCK_FILE).st_size
    except OSError:
        return 0


def _hold_stamp(data: Path):
    """What makes one hold different from the next (its file identity); ``None`` without a hold."""
    try:
        st = os.lstat(data / MARKER)
    except OSError:
        return None
    return [st.st_ino, st.st_mtime_ns]


def _bare_hold(data: Path) -> bool:
    """The hold is there although no notice choice is saved and nothing else owns the messages (a private channel
    that was disconnected, or an interrupted :func:`resume`)."""
    if not os.path.lexists(data / MARKER):
        return False
    try:
        _no_private_channel(data)
    except NativeError:
        return False
    return True


@contextlib.contextmanager
def _locked(data: Path):
    """This state's own exclusive lock (``native-notices.lock``), yielding its fd. Order: provider settings, this,
    the cron store."""
    with _codes():
        fd = win_io.open_file(data / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    held = False
    try:
        with _codes():
            permissions.check_fd(fd, private=True)
        deadline = _time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                win_io.lock(fd, exclusive=True, blocking=False)
                held = True
                break
            except BlockingIOError:
                if _time.monotonic() > deadline:
                    raise NativeError("busy") from None
                _time.sleep(0.05)
        if not win_io.same_file(fd, data / LOCK_FILE):
            raise NativeError("unsafe_storage")
        yield fd
    finally:
        try:
            if held and win_io.IS_WINDOWS:
                win_io.unlock(fd)
        finally:
            os.close(fd)


# ---------------------------------------------------------------- Hermes side: options, install, the job

def _eligible() -> dict | None:
    """The parent's ``native_targets.eligible()``; ``None`` when it is absent, fails or answers out of contract."""
    fn = getattr(native_targets, "eligible", None)
    if not callable(fn):
        return None
    try:
        got = fn()
    except Exception:  # noqa: BLE001 -- an unreadable host offers nothing
        return None
    if not isinstance(got, dict):
        return None
    for platform, token in got.items():
        if (not isinstance(platform, str) or not _PLATFORM.fullmatch(platform) or not isinstance(token, str)
                or not token.startswith(platform + ":") or len(token) > 512 or _UNSAFE_TOKEN.search(token)):
            return None
    return dict(got)


def _target_sha(ctx: _Ctx, platform: str, token) -> str:
    return _sha("ruby-native-target/v1", ctx.profile, str(ctx.home), platform, token)


def _cron(ctx: _Ctx):
    """``cron.jobs`` with the extra call shape this job needs (bound, never called), else ``None``."""
    try:
        cj = ideas.cron_api(ctx.home)
    except ideas.IdeasError:
        return None
    return cj if ideas._binds(getattr(cj, "create_job", None), CREATE_CALL) else None


def _jobs(ctx: _Ctx) -> dict | None:
    try:
        return ideas.snapshot(ctx.home)
    except ideas.IdeasError:
        return None


def script_installed(home: Path) -> bool:
    """The packaged ``ruby_notice.py`` bytes, a plain single-link file in the profile's scripts dir."""
    p = Path(home) / "scripts" / SCRIPT
    try:
        st = os.lstat(p)
        if not win_io.is_reg_stat(st) or st.st_nlink != 1 or st.st_size > 65536:
            return False
        with os.fdopen(win_io.open_file(p, os.O_RDONLY), "rb") as fh:
            live = os.fstat(fh.fileno())
            same = win_io.same_file(fh, p) if win_io.IS_WINDOWS else os.path.samestat(live, st)
            return same and hashlib.sha256(fh.read(65537)).hexdigest() == SCRIPT_SHA256
    except OSError:
        return False


def _install_state(ctx: _Ctx, jobs: dict | None) -> str | None:
    """``active`` / ``paused`` for Ruby's installed ``[ruby] Tick`` job (named by rubyctl's manifest), else None."""
    if jobs is None:
        return None
    try:
        manifest = ideas._read_json(ctx.data / "manifest.json")
    except ideas.IdeasError:
        return None
    tick = manifest.get("jobs", {}).get("tick") if isinstance(manifest, dict) and isinstance(
        manifest.get("jobs"), dict) else None
    job = jobs.get(tick) if isinstance(tick, str) else None
    if not isinstance(job, dict) or job.get("script") != "ruby_tick.py":
        return None
    return "active" if job.get("enabled") is True and job.get("state") == "scheduled" else "paused"


def _want(sel_like: dict, job: dict) -> dict:
    return dict(FIXED, id=sel_like["job_id"], name=sel_like["job_name"], created_at=sel_like["job_created_at"],
                timezone=sel_like["timezone"], deliver=job.get("deliver"),
                schedule=dict(kind="cron", expr=CADENCE, display=CADENCE), schedule_display=CADENCE,
                repeat={"times": None}, skills=[], skill=None, model=None, provider=None, base_url=None,
                monitor_script=None, monitor_url=None, monitor_state=None, context_from=None, origin=None,
                workdir=None)


def _shape(ctx: _Ctx, sel_like: dict, job: dict | None) -> str:
    """``active`` / ``paused`` when ``job`` is exactly the fixed definition, pinned to the selection's target, in a
    clean lifecycle state; ``missing`` / ``drift`` otherwise."""
    if job is None:
        return "missing"
    config = {k: v for k, v in (ideas._job_print(job) or {}).items() if k not in ideas._LIFECYCLE}
    active = job.get("enabled") is True and job.get("state") == "scheduled" and job.get("paused_at") is None
    paused = job.get("enabled") is False and job.get("state") == "paused" and bool(job.get("paused_at"))
    try:
        if active:
            ideas._instant(job["next_run_at"])
        if paused:
            ideas._instant(job["paused_at"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return "drift"
    if (not (active or paused) or _canon(config) != _canon(_want(sel_like, job))
            or not isinstance(job.get("deliver"), str)
            or _target_sha(ctx, sel_like["platform"], job["deliver"]) != sel_like["target_sha256"]):
        return "drift"
    return "active" if active else "paused"


def _runs_script(job) -> bool:
    return isinstance(job, dict) and Path(str(job.get("script") or "")).name == SCRIPT


def _others(jobs: dict, own: str | None) -> list:
    """Jobs other than Ruby's registered one that run the notice script or carry its name tag (duplicates)."""
    return [jid for jid, j in jobs.items() if jid != own
            and (_runs_script(j) or str(j.get("name") or "").startswith(TAG))]


# ---------------------------------------------------------------- the view (shared by status, route, changes)

@dataclass
class _View:
    state: str
    selected: str
    options: dict                 # platform -> token (server-side only), {} when nothing may be offered
    revision: str
    base: str                     # the revision without the hold, which ``select`` writes between its two checks
    doc: dict | None
    jobs: dict | None
    cj: object
    install: str | None
    broken: bool = False


def _view(ctx: _Ctx, *, eligible: dict | None | bool = False, jobs: dict | None | bool = False) -> _View:
    doc, broken = None, False
    try:
        doc = _read_state(ctx.data)
    except NativeError:
        broken = True
    cj = _cron(ctx)
    jobs = _jobs(ctx) if jobs is False else jobs
    if cj is None:
        jobs = None
    tokens = _eligible() if eligible is False else eligible
    install = _install_state(ctx, jobs)
    script = script_installed(ctx.home)
    sel = doc["selection"] if doc else None
    own = sel["job_id"] if sel else None
    shape = _shape(ctx, sel, jobs.get(own)) if sel and jobs is not None else None
    dups = _others(jobs, own) if jobs is not None else []
    if broken or (doc and doc["pending"] is not None):
        state = "invalid"
    elif sel is None:
        state = "held" if doc else "off"
    elif jobs is None:
        state = "unavailable"
    elif shape in ("missing", "drift") or dups:
        state = "invalid"
    elif tokens is None or sel["platform"] not in tokens:
        state = "unavailable"
    elif _target_sha(ctx, sel["platform"], tokens[sel["platform"]]) != sel["target_sha256"] \
            or jobs[own].get("deliver") != tokens[sel["platform"]]:
        state = "changed"
    elif shape == "paused" and script and install is not None:
        state = "paused"                       # the notice job itself: resume it, or choose the platform again
    elif shape != "active" or not script or install is None:
        state = "unavailable"
    else:
        state = "active"
    offerable = (state != "invalid" and tokens is not None and install is not None and script and not dups
                 and jobs is not None)
    if state == "off" and not offerable:
        state = "unavailable"
    options = dict(tokens) if offerable else {}
    job_print = None
    if own and jobs is not None and jobs.get(own) is not None:
        job_print = {k: v for k, v in (ideas._job_print(jobs[own]) or {}).items()
                     if k not in ("next_run_at", "paused_at", "paused_reason")}
        job_print["deliver"] = _target_sha(ctx, sel["platform"], job_print.get("deliver"))
    base = _sha("ruby-native-revision/v1", ctx.profile, str(ctx.home), "broken" if broken else doc, state,
                sorted((p, _target_sha(ctx, p, t)) for p, t in options.items()), job_print, install, script,
                sorted(dups), _resumes(ctx.data))
    if doc is None and not broken and _bare_hold(ctx.data):
        state = "held"
    revision = _sha(base, _hold_stamp(ctx.data)) if state == "held" else base
    return _View(state=state, selected=sel["platform"] if sel and not broken else "", options=options,
                 revision=revision, base=base, doc=doc, jobs=jobs, cj=cj, install=install, broken=broken)


def _code(ctx: _Ctx, platform: str, token: str, revision: str) -> str:
    return _sha("ruby-native-code/v1", ctx.profile, str(ctx.home), platform, token, revision)


def _public(ctx: _Ctx, v: _View) -> dict:
    return {"state": v.state, "selected": v.selected,
            "options": [{"platform": p, "code": _code(ctx, p, t, v.revision)} for p, t in sorted(v.options.items())],
            "revision": v.revision}


def status(data: Path) -> dict:
    """The owner-facing state (exact shape in the module docstring). Writes nothing; never shows a token."""
    ctx = _context(data)
    return _public(ctx, _view(ctx))


# ---------------------------------------------------------------- route (tick + notice script)

def _fingerprint(ctx: _Ctx, doc: dict) -> str:
    sel = doc["selection"]
    return "n" + _sha("ruby-native-route/v1", ctx.profile, str(ctx.home), sel["platform"], sel["target_sha256"],
                      doc["generation"], sel["job_id"])[:40]


def _current(data, platform: str, fingerprint: str) -> bool:
    try:
        r = route(data)
    except Exception:  # noqa: BLE001
        return False
    return r is not None and r.platform == platform and r.fingerprint == fingerprint


def route(data: Path):
    """``native_offers.NativeRoute`` for the active selection (its ``current()`` re-runs this whole check), else
    ``None``: off, held, changed, unavailable, invalid, paused, drifted, duplicated or any error."""
    try:
        ctx = _context(data)
        v = _view(ctx)
        if v.state != "active" or v.doc is None:
            return None
        sel = v.doc["selection"]
        fp = _fingerprint(ctx, v.doc)
        d = ctx.data
        return native_offers.NativeRoute(platform=sel["platform"], fingerprint=fp,
                                         current=lambda: _current(d, sel["platform"], fp))
    except Exception:  # noqa: BLE001 -- fail closed: no route is a hold
        return None


# ---------------------------------------------------------------- changes (under the locks)

@contextlib.contextmanager
def _transaction(cj, home: Path):
    with _codes(), ideas.store_transaction(cj, home) as jobs:
        yield jobs


def _remove_own(cj, home: Path, job_id: str) -> None:
    with _codes():
        if not cj.remove_job(job_id) or job_id in ideas.snapshot(home):
            raise NativeError("scheduler_error")


def _recover(ctx: _Ctx, cj, doc: dict, jobs: dict) -> dict:
    """Settle an interrupted intent to the hold: remove only jobs provably Ruby's (the intent's new job by its
    random name and target, the previous generation's registered job by id, name and target)."""
    p = doc["pending"]
    if p is None:
        return doc
    named = [j for j in jobs.values() if p["job_name"] and j.get("name") == p["job_name"]]
    if len(named) > 1:
        raise NativeError("needs_review")
    for job in named:
        try:
            fresh = ideas._instant(job["created_at"]) >= ideas._instant(p["at"]) - CREATE_SKEW
        except (KeyError, TypeError, ValueError, OverflowError):
            fresh = False
        if (not fresh or not _runs_script(job) or job.get("no_agent") is not True
                or _target_sha(ctx, p["platform"], job.get("deliver")) != p["target_sha256"]):
            raise NativeError("needs_review")
        _remove_own(cj, ctx.home, job["id"])
    old = jobs.get(p["old_job_id"] or "")
    if old is not None:
        if (old.get("name") != p["old_job_name"] or not _runs_script(old)
                or not isinstance(old.get("deliver"), str)
                or _target_sha(ctx, (doc["selection"] or {}).get("platform") or old["deliver"].split(":")[0],
                               old["deliver"]) != p["old_target_sha256"]):
            raise NativeError("needs_review")
        _remove_own(cj, ctx.home, old["id"])
    return _save(ctx.data, _held_doc(p["generation"]))


def _settle(ctx: _Ctx, cj, doc: dict | None, jobs: dict) -> tuple[dict | None, bool]:
    """Recover any intent, then remove the registered job if it is exactly Ruby's. Returns the doc and whether a
    registered job was left in place because it was changed outside Ruby."""
    if doc is None:
        return None, False
    if doc["pending"] is not None:
        return _recover(ctx, cj, doc, jobs), False
    sel = doc["selection"]
    if sel is None:
        return doc, False
    shape = _shape(ctx, sel, jobs.get(sel["job_id"]))
    if shape in ("active", "paused"):
        _remove_own(cj, ctx.home, sel["job_id"])
    return doc, shape == "drift"


def _check_request(platform, code) -> None:
    if (not isinstance(platform, str) or not _PLATFORM.fullmatch(platform) or not isinstance(code, str)
            or not _HEX64.fullmatch(code)):
        raise NativeError("invalid_request")


def _no_private_channel(data: Path) -> None:
    from . import host_relay, provider_setup
    try:
        if host_relay.present(data):
            raise NativeError("host_relay_present")
    except host_relay.RelayError:
        raise NativeError("provider_settings_invalid") from None
    try:
        if "messages" in provider_setup.load(data):
            raise NativeError("private_channel_selected")
    except provider_setup.SetupError:
        raise NativeError("provider_settings_invalid") from None


def _resume_like_install(cj, ctx: _Ctx, sel: dict, install: str) -> None:
    if install != "active":
        return
    # One update regenerates a future slot (a bare resume could keep a slot missed while paused).
    got = cj.update_job(sel["job_id"], {"schedule": CADENCE, "next_run_at": None, "enabled": True,
                                        "state": "scheduled", "paused_at": None, "paused_reason": None})
    saved = (_jobs(ctx) or {}).get(sel["job_id"])
    if not got or _shape(ctx, sel, saved) != "active":
        raise NativeError("scheduler_error")
    if ideas._instant(saved["next_run_at"]) <= datetime.now(timezone.utc):
        raise NativeError("scheduler_error")


def _check_select(ctx: _Ctx, platform: str, code: str) -> tuple[_View, str]:
    """Every refusal ``select`` can give before it changes anything (read-only; run again under the locks)."""
    _no_private_channel(ctx.data)
    v = _view(ctx)
    if v.broken:
        raise NativeError("state_invalid")             # unsafe or damaged state file: disconnect first
    if v.state == "invalid":
        old = v.doc["selection"] if v.doc else None
        if old and v.jobs is not None and _shape(ctx, old, v.jobs.get(old["job_id"])) == "drift":
            raise NativeError("job_drift")             # changed outside Ruby: never replaced, never removed
        if v.jobs is not None and _others(v.jobs, old["job_id"] if old else None):
            raise NativeError("duplicate_job")
        raise NativeError("state_invalid")             # damaged state or an interrupted change: disconnect first
    if v.install is None:
        raise NativeError("no_job" if v.jobs is not None else "unavailable")
    token = v.options.get(platform)
    if token is None or code != _code(ctx, platform, token, v.revision):
        raise NativeError("code_mismatch")
    return v, token


def select(data: Path, platform: str, code: str) -> None:
    """Select ``platform`` for native notices with the ``code`` :func:`status` offered for it now (fresh
    generation, one pinned job; see the module docstring for the order and the failure hold). A refusal writes
    nothing (not even the lock)."""
    ctx = _context(data)
    _check_request(platform, code)
    _check_select(ctx, platform, code)
    from . import provider_setup
    with provider_setup._Locked(ctx.data), _locked(ctx.data):
        v, token = _check_select(ctx, platform, code)
        cj = v.cj
        now = ideas._now()
        with _codes():
            zone = ideas.tz_name(ctx.data, now)
        old = v.doc["selection"] if v.doc else None
        _hold_messages(ctx.data)                                    # before anything can be activated
        with _transaction(cj, ctx.home) as jobs:
            if _view(ctx, eligible=v.options, jobs=jobs).base != v.base:
                raise NativeError("stale_revision")
            doc = v.doc or _held_doc(0)
            gen = doc["generation"] + 1
            name = f"{TAG}g{gen} {secrets.token_hex(4)}]"
            target = _target_sha(ctx, platform, token)
            intent = _save(ctx.data, dict(doc, pending={
                "op": "select", "generation": gen, "at": _iso(now), "job_name": name, "platform": platform,
                "target_sha256": target, "old_job_id": old["job_id"] if old else None,
                "old_job_name": old["job_name"] if old else None,
                "old_target_sha256": old["target_sha256"] if old else None}))
            created = None
            try:
                if old and old["job_id"] in jobs:
                    _remove_own(cj, ctx.home, old["job_id"])
                created = cj.create_job(prompt="", schedule=CADENCE, name=name, deliver=token, origin=None,
                                        timezone=zone, paused=True, paused_reason=PAUSE_REASON,
                                        **{k: v_ for k, v_ in FIXED.items() if k != "prompt"})
                if not isinstance(created, dict) or created.get("id") in jobs:
                    raise NativeError("scheduler_error")
                sel = {"platform": platform, "target_sha256": target, "job_id": created["id"], "job_name": name,
                       "job_created_at": created["created_at"], "timezone": zone, "selected_at": _iso(now)}
                if _shape(ctx, sel, (_jobs(ctx) or {}).get(created["id"])) != "paused":
                    raise NativeError("scheduler_error")
                _resume_like_install(cj, ctx, sel, v.install)
                _save(ctx.data, {"schema": SCHEMA, "generation": gen, "selection": sel, "pending": None})
            except Exception as exc:
                _rollback(ctx, cj, intent, created)
                if isinstance(exc, NativeError):
                    raise
                raise NativeError("scheduler_error") from None


def _rollback(ctx: _Ctx, cj, intent: dict, created) -> None:
    """A failed select ends held: the new job removed, the previous generation's job gone, the intent cleared.
    If even that fails, the intent stays (``invalid``, no route) for the next change to reconcile."""
    with contextlib.suppress(Exception):
        jobs = _jobs(ctx) or {}
        if isinstance(created, dict) and created.get("id") in jobs \
                and jobs[created["id"]].get("name") == intent["pending"]["job_name"]:
            _remove_own(cj, ctx.home, created["id"])
        _recover(ctx, cj, intent, _jobs(ctx) or {})


def disconnect(data: Path, revision: str) -> None:
    """Stop native notices: Ruby's own job removed, the selection cleared to ``held``, ``messages-disconnected``
    kept. ``revision`` must be the current one. A registered job changed outside Ruby is left alone and reported
    (``job_drift``) after the hold is saved."""
    ctx = _context(data)
    if not isinstance(revision, str) or not _HEX64.fullmatch(revision):
        raise NativeError("invalid_request")
    if revision != _view(ctx).revision:
        raise NativeError("stale_revision")
    if not os.path.lexists(ctx.data / STATE_FILE):
        return                                                  # never selected: nothing to do, nothing written
    with _locked(ctx.data):
        v = _view(ctx)
        if revision != v.revision:
            raise NativeError("stale_revision")
        _end(ctx, v)
        remaining = _jobs(ctx)
        if remaining is None:
            raise NativeError("jobs_unavailable")
        if _others(remaining, None):
            raise NativeError("duplicate_job")


def resume(data: Path, revision: str) -> None:
    """End the hold a disconnect left: Ruby's usual messages may be sent again. Only from ``held`` with the current
    ``revision``; refused while another choice owns the messages or a job still runs the notice script. Every other
    gate (mode, HOLD, hours, limits, the WORK rule) is untouched."""
    ctx = _context(data)
    if not isinstance(revision, str) or not _HEX64.fullmatch(revision):
        raise NativeError("invalid_request")
    _check_resume(ctx, revision)
    from . import provider_setup
    with provider_setup._Locked(ctx.data), _locked(ctx.data) as fd:
        _check_resume(ctx, revision)
        try:
            os.lseek(fd, 0, os.SEEK_END)                        # first: see _resumes
            os.write(fd, b"r")
            os.fsync(fd)
            for name in (STATE_FILE, MARKER):                   # the hold goes last: a crash here is still held
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(ctx.data / name)
                win_io.sync_dir(ctx.data, nofollow=True)
        except (OSError, permissions.UnsafeStorage):
            raise NativeError("unsafe_storage") from None


def _check_resume(ctx: _Ctx, revision: str) -> None:
    v = _view(ctx)
    if revision != v.revision:
        raise NativeError("stale_revision")
    if v.state != "held":
        raise NativeError("nothing_to_change")
    _no_private_channel(ctx.data)
    if v.jobs is None:
        raise NativeError("jobs_unavailable")
    if _others(v.jobs, None):
        raise NativeError("duplicate_job")


def uninstall(data: Path) -> None:
    """``rubyctl uninstall``: remove Ruby's own notice job and keep the hold; nothing to do when no choice was
    ever made (no file is created). ``job_drift`` as for :func:`disconnect`."""
    ctx = _context(data)
    if not os.path.lexists(ctx.data / STATE_FILE):
        return
    with _locked(ctx.data):
        _end(ctx, _view(ctx))


def _end(ctx: _Ctx, v: _View) -> None:
    if v.doc is None and not os.path.lexists(ctx.data / STATE_FILE):
        return                                                  # never selected: no behavior change
    if v.cj is None or v.jobs is None:
        raise NativeError("unavailable")
    _hold_messages(ctx.data)
    with _transaction(v.cj, ctx.home) as jobs:
        doc, drift = _settle(ctx, v.cj, v.doc, jobs)
        gen = (doc["generation"] if doc else 0) + 1
        _save(ctx.data, _held_doc(gen))
    if drift:
        raise NativeError("job_drift")
