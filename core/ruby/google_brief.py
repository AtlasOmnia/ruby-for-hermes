"""Beta 4 proactive Google companion (Brief): opt-in, owner-only, nothing Google-derived at rest.

What it does
- Reads bounded Gmail / Calendar signals through the protected sibling reducers only -- ``ruby.google_mail.signals``
  and ``ruby.google_agenda.signals`` (each page through ``hosted_read._CountRead``: data-use exactly empty or
  ``{"no_training"}``; every validation, admission, host policy, account, expiry and profile check kept there) --
  after this module has run ``base.admit``, ``hosted_read._count_section`` and ``hosted_read._profile`` on the same
  section. The integers are re-validated here, turned into fixed safe template text by ``ruby.google_reason.compose``
  (which owns templates, inference and model policy) and re-checked again before anyone sees them.
- Foreground: :func:`preview` (``python -m ruby.private_watch --brief``), for an explicitly enabled config.
- Scheduled (no terminal needed for the run itself): the existing tick (``ruby.tick``) and the rhythm slot path
  (``ruby.rhythm.maybe_run``) call :func:`tick` / :func:`scheduled` for the morning ``brief``, ``midday`` and ``wrap``
  slots and, between them, at most one safe ``nudge`` / preparation check per 30-minute window. The text goes to
  the owner only, through one non-blocking write to the FIFO of a private terminal companion
  (``python -m ruby.private_watch --companion``, :func:`companion`): owner-only directory 0700 and FIFO 0600, kernel
  buffer only (never a file), at most one atomic frame, no queue, no retry; with no companion attached nothing is
  read at all. The normal sender (Telegram / iMessage) is never used: it is cloud and journals text.
- Never stored: no tick / rhythm row, snapshot, prompt to Ruby's router, log, digest, bench, feedback, learning or
  export receives Google input or derived text. The only state is ``google_private/state.json``: the schedule keys
  attempted today (claimed *before* any read, so it carries nothing about what was read). A crash after the claim
  therefore never retries; an ambiguous delivery is never retried; nothing claims a confirmed delivery.

Config ``google_brief.json`` in the workspace (owner-only regular file; never written by Ruby; never in
``collectors.json``): ``enabled`` (bool, default false), ``mail`` / ``calendar`` (explicit connector aliases, at
least one; never a profile name), ``lane`` (required: personal | business | work), ``inference`` (bool, default
false: passed to ``google_reason.compose``, never for the ``work`` lane), ``delivery`` (bool, default false: scheduled
output). Anything else is
refused; a refusal only stops this companion, never the ordinary tick.

Gates (all fail closed, fixed codes only): config, profile binding (``HERMES_HOME`` / workspace), HOLD (incl. user
pause), STOP, collectors config, planning firewall (production input; live output for scheduled), Ruby ``pilot``,
the user's hours / quiet / off rules (``controls.floor_open`` / ``dnd_active``), the work-lane band rule, a daily
nudge budget (:data:`DAILY_ATTEMPTS` 30-minute windows; ``brief`` / ``midday`` / ``wrap`` are reserved, never counted),
once per slot, freshness (:data:`STALE_S`), HOLD / STOP again right before output, and on the
companion side once more right before display. Any configured source that fails or answers out of contract fails
the whole run: a missing calendar is never "free time", and scheduling / free-time wording is refused whenever the
calendar was not read.
"""
from __future__ import annotations

import errno
import importlib
import json
import os
import re
import select
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import paths, win_io
from .collectors import base

FILE_NAME = "google_brief.json"
KEYS = frozenset({"enabled", "mail", "calendar", "lane", "inference", "delivery"})
FLAGS = ("enabled", "inference", "delivery")
LANES = base.LANES
SOURCES = {"mail": "google_mail", "calendar": "google_agenda"}   # config key -> sibling module (signals)
REASON = "google_reason"
PRIVATE_DIR = "google_private"
FIFO_NAME = "companion.fifo"
STATE_NAME = "state.json"
LOCK_NAME = "state.lock"
MAX_CONFIG_BYTES = 4096
MAX_STATE_BYTES = 4096
TIMEOUT_S = 20
STALE_S = 75.0
MAX_TEXT = 500
SCHEDULED_SLOTS = ("brief", "midday", "wrap", "nudge")
NAMED_SLOTS = ("brief", "midday", "wrap")   # once a day each, never counted against the nudge budget
NUDGE_MIN = 30
DAILY_ATTEMPTS = 30                         # nudge windows a day: the default 08:00-23:00 bands' 30-minute grid
MAIL_KEYS = ("unread", "important", "reply", "urgent")
MAIL_MAX = 500
AGENDA_RANGES = {"busy": (0, 500), "next_minutes": (-1, 1440), "conflicts": (0, 500), "prep_minutes": (-1, 1440)}
PREP_KINDS = ("none", "meeting", "review", "interview", "travel", "presentation")
FRAME_START, FRAME_END, FRAME_NL = b"\x1e", b"\n", "\x1f"
READY = "Google companion ready: scheduled Google lines appear only here. Ctrl-C to stop."

_ALIAS = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")   # = collectors.config / hosted_read connector alias
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_KEY = re.compile(r"(brief|midday|wrap|nudge-\d{4})")
# Defence in depth over google_reason's fixed templates (never a substitute for them):
_CLAIM = re.compile(r"\bI(?:'ve| have)?\s+(?:sent|replied|scheduled|booked|moved|declined|accepted|marked|archived|"
                    r"deleted|drafted|cancel+ed|answered)\b", re.I)
_RAW = re.compile(r"@|://|\bwww\.|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}")
_FREE = re.compile(r"\b(?:free|availab\w*|open (?:slot|time|calendar|afternoon|morning)|no (?:meetings|events)|"
                   r"nothing (?:on|scheduled|booked)|clear (?:day|calendar|schedule)|calendar is (?:clear|empty|open)|"
                   r"schedul\w*|reschedul\w*|book\w*|decline\w*|accept\w*)", re.I)


class GoogleBriefError(Exception):
    """A refusal with a short fixed code (never provider text, an alias or an exception message)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _attempt(code: str, fn, *args, **kwargs):
    """``fn(...)``, or :class:`GoogleBriefError` ``code`` raised outside the handler (no chained provider error)."""
    ok = False
    try:
        value = fn(*args, **kwargs)
        ok = True
    except Exception:  # noqa: BLE001 — its text may carry provider content; only the fixed code leaves
        value = None
    if not ok:
        raise GoogleBriefError(code)
    return value


# ---------- config ----------

def parse(doc) -> dict:
    """The validated config (defaults: everything off). Raises :class:`GoogleBriefError` ``config_invalid``."""
    if type(doc) is not dict or not doc or any(type(k) is not str for k in doc) or set(doc) - KEYS:
        raise GoogleBriefError("config_invalid")
    cfg = {}
    for key in FLAGS:
        value = doc.get(key, False)
        if type(value) is not bool:
            raise GoogleBriefError("config_invalid")
        cfg[key] = value
    for key in SOURCES:
        value = doc.get(key)
        if key in doc and (type(value) is not str or not _ALIAS.fullmatch(value)):
            raise GoogleBriefError("config_invalid")
        cfg[key] = value
    if cfg["mail"] is None and cfg["calendar"] is None:
        raise GoogleBriefError("config_invalid")
    lane = doc.get("lane")
    if type(lane) is not str or lane not in LANES:   # required: never defaulted to a looser lane
        raise GoogleBriefError("config_invalid")
    cfg["lane"] = lane
    return {k: cfg[k] for k in ("enabled", "mail", "calendar", "lane", "inference", "delivery")}


def _owner_only(st, kind, code: str) -> None:
    getuid = getattr(os, "getuid", None)
    if getuid is None or not kind(st.st_mode) or st.st_uid != getuid() or st.st_mode & 0o077:
        raise GoogleBriefError(code)


def _read_private(path: Path, limit: int, code: str) -> bytes | None:
    """Bytes of an owner-only regular file (no symlink, same inode as checked), None when absent."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        st = None
    if st is None:
        raise GoogleBriefError(code)
    _owner_only(st, stat.S_ISREG, code)
    if st.st_size > limit:
        raise GoogleBriefError(code)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = _attempt(code, os.open, path, flags)
    try:
        fst = os.fstat(fd)
        same = (fst.st_ino, fst.st_dev) == (st.st_ino, st.st_dev)
        raw = os.read(fd, limit + 1) if same else b""
    finally:
        os.close(fd)
    if not same:
        raise GoogleBriefError(code)
    _owner_only(fst, stat.S_ISREG, code)
    if len(raw) > limit:
        raise GoogleBriefError(code)
    return raw


def _is_profile(data: Path, alias: str) -> bool:
    home = paths.profile_home(data)
    if alias in ("default", home.name):
        return True
    return home.parent.name == "profiles" and os.path.lexists(home.parent / alias)


def load_config(data) -> dict | None:
    """``None`` when ``google_brief.json`` is absent (off); the parsed config; or :class:`GoogleBriefError`."""
    data = Path(data)
    raw = _read_private(data / FILE_NAME, MAX_CONFIG_BYTES, "config_not_owner_only")
    if raw is None:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        doc = None
    cfg = parse(doc)
    if any(cfg[s] is not None and _is_profile(data, cfg[s]) for s in SOURCES):
        raise GoogleBriefError("alias_is_profile")
    return cfg


def covers_calendar(data) -> bool:
    """True when an enabled ``google_brief.json`` names a Google calendar that the ordinary snapshot never reads
    (or the file exists but cannot be validated): the ordinary brief must then not call the day clear."""
    if data is None:
        return False
    try:
        cfg = load_config(data)
    except GoogleBriefError:
        return True
    except Exception:  # noqa: BLE001 — unknown: fail closed (no clear-day claim)
        return True
    return bool(cfg and cfg["enabled"] and cfg["calendar"])


def section(cfg: dict, source: str) -> dict:
    return {"provider": "hermes", "account": cfg[source], "connector_lane": cfg["lane"], "timeout_s": TIMEOUT_S}


# ---------- gates ----------

def _bound() -> None:
    """``hosted_read._profile`` with its own fixed code (unbound vs. another profile's data); never chained."""
    from .collectors import hosted_read
    code = None
    try:
        hosted_read._profile()
    except base.CollectorError as exc:
        code = exc.code if exc.code in ("profile_unbound", "profile_mismatch") else "profile_unbound"
    except Exception:  # noqa: BLE001
        code = "profile_unbound"
    if code is not None:
        raise GoogleBriefError(code)


def _guard(data: Path, now, *, scheduled: bool) -> None:
    from . import controls, planning_boundary
    from .collectors import config as collectors_config
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise GoogleBriefError("clock_invalid")
    _bound()
    if data.is_symlink() or Path(_attempt("profile_mismatch", paths.data_dir)) != data:
        raise GoogleBriefError("profile_mismatch")
    if _attempt("held", controls._held, data, now) or os.path.lexists(paths.hold_path(data)):
        raise GoogleBriefError("held")
    if os.path.lexists(data / "STOP"):
        raise GoogleBriefError("stopped")
    _attempt("collectors_invalid", collectors_config.load, data)
    _attempt("firewall", planning_boundary.require_input, data, "production")
    if not scheduled:
        return
    if _attempt("ruby_config_invalid", paths.load_config, data)["mode"] != "pilot":
        raise GoogleBriefError("not_pilot")
    if planning_boundary.live_refusal(data) is not None:
        raise GoogleBriefError("firewall")
    eff = _attempt("controls", controls.effective, data, now)
    if not controls.floor_open(eff, now) or eff.dnd_active or eff.off_now:
        raise GoogleBriefError("quiet")


def _band(cfg: dict, now: datetime) -> None:
    from .schedule import WEEKDAY_LANES, band_at, weekday_lane_ok
    band = band_at(now)
    if band is None:
        raise GoogleBriefError("off_band")
    if cfg["lane"] in WEEKDAY_LANES and not weekday_lane_ok(band.name):
        raise GoogleBriefError("lane_off_band")


# ---------- signals and text ----------

def _mail(raw) -> dict:
    if type(raw) is not dict or set(raw) != set(MAIL_KEYS) or any(type(raw[k]) is not int for k in MAIL_KEYS):
        raise ValueError
    out = {k: raw[k] for k in MAIL_KEYS}
    if not all(0 <= v <= MAIL_MAX for v in out.values()) or any(out[k] > out["unread"] for k in MAIL_KEYS[1:]):
        raise ValueError
    return out


def _agenda(raw) -> dict:
    if type(raw) is not dict or set(raw) != set(AGENDA_RANGES) | {"prep_kind"}:
        raise ValueError
    out = {}
    for key, (low, high) in AGENDA_RANGES.items():
        if type(raw[key]) is not int or not low <= raw[key] <= high:
            raise ValueError
        out[key] = raw[key]
    kind = raw["prep_kind"]
    if type(kind) is not str or kind not in PREP_KINDS:
        raise ValueError
    out["prep_kind"] = PREP_KINDS[PREP_KINDS.index(kind)]
    return out


VALIDATE = {"mail": _mail, "calendar": _agenda}


def _sibling(name: str, attr: str):
    module = _attempt("module_unavailable", importlib.import_module, f"{__package__}.{name}")
    fn = getattr(module, attr, None)
    if not callable(fn):
        raise GoogleBriefError("module_unavailable")
    return fn


def _read(cfg: dict, now: datetime) -> tuple:
    """``(mail, agenda)`` validated signals (None = not configured); any configured failure fails the run."""
    from .collectors import hosted_read
    out = {}
    for source, module in SOURCES.items():
        if cfg[source] is None:
            out[source] = None
            continue
        sec = section(cfg, source)
        _attempt("firewall", base.admit, sec)
        _attempt("config_invalid", hosted_read._count_section, sec)
        _bound()
        signals = _sibling(module, "signals")
        raw = _attempt(f"{source}_unavailable", signals, dict(sec), now)
        out[source] = _attempt(f"{source}_invalid", VALIDATE[source], raw)
        raw = None
    return out["mail"], out["calendar"]


def _long_id(text: str) -> bool:
    return any(len(tok) >= 12 and any(c.isdigit() for c in tok) for tok in re.split(r"[^A-Za-z0-9_-]+", text))


def safe_text(text, *, agenda_read: bool) -> str:
    """The template text if it is plain, bounded and free of provider-looking strings, else ``text_invalid`` /
    ``text_unsafe``. Without a calendar read nothing may sound like free time or a scheduling action."""
    if type(text) is not str or len(text) > MAX_TEXT:
        raise GoogleBriefError("text_invalid")
    text = text.strip()
    if any(not (ch.isprintable() or ch == "\n") for ch in text) or FRAME_NL in text:
        raise GoogleBriefError("text_invalid")
    if _CLAIM.search(text) or _RAW.search(text) or _long_id(text):
        raise GoogleBriefError("text_invalid")
    if not agenda_read and _FREE.search(text):
        raise GoogleBriefError("text_unsafe")
    return text


def _compose(cfg: dict, mail, agenda, slot: str) -> str:
    compose = _sibling(REASON, "compose")
    text = _attempt("reason_failed", compose, None if mail is None else dict(mail),
                    None if agenda is None else dict(agenda), slot=slot, inference=_inference(cfg))
    return safe_text(text, agenda_read=agenda is not None)


def _inference(cfg: dict) -> bool:
    """The opt-in model ranking, never for the WORK lane: Ruby keeps WORK-lane content off every cloud host (as the
    router and the sender do), so its Google signals are ranked by the fixed deterministic order only."""
    return cfg["inference"] is True and cfg["lane"] != base.STRICT_LANE


def _nothing(cfg: dict) -> str:
    if cfg["mail"] and cfg["calendar"]:
        return "Google brief: nothing flagged in Gmail or Calendar right now."
    if cfg["mail"]:
        return ("Google brief: nothing flagged in Gmail right now. Calendar is not set up here, so this says nothing "
                "about your day.")
    return "Google brief: nothing flagged in Calendar right now. Gmail is not set up here."


def _later(now: datetime, t0: float) -> datetime:
    return now + timedelta(seconds=max(0.0, time.monotonic() - t0))


# ---------- foreground ----------

def preview(data, now) -> str:
    """Foreground text for an explicitly enabled config (``delivery`` not needed). Raises
    :class:`GoogleBriefError`; writes nothing."""
    data = Path(data)
    cfg = load_config(data)
    if cfg is None or not cfg["enabled"]:
        raise GoogleBriefError("disabled")
    _guard(data, now, scheduled=False)
    t0 = time.monotonic()
    mail, agenda = _read(cfg, now)
    text = _compose(cfg, mail, agenda, "preview")
    mail = agenda = None
    if time.monotonic() - t0 > STALE_S:
        raise GoogleBriefError("stale")
    _guard(data, _later(now, t0), scheduled=False)   # a HOLD / STOP during the read: nothing is shown
    return text or _nothing(cfg)


# ---------- scheduled ----------

def slot_key(slot: str, now: datetime) -> str:
    from .schedule import to_local
    if slot != "nudge":
        return slot
    local = to_local(now)
    return f"nudge-{local.hour:02d}{local.minute // NUDGE_MIN * NUDGE_MIN:02d}"


def tick(data, now, *, rcfg: dict, open_slot: bool = True) -> str:
    """The tick entry: the rhythm slot due now (``brief`` / ``midday`` / ``wrap`` at the rhythm config's times,
    whatever the rhythm mode) or a ``nudge``. Never raises; returns a fixed code."""
    if not open_slot:
        return "closed"
    try:
        from . import rhythm
        hit = rhythm.slot_at(now, rcfg)
    except Exception:  # noqa: BLE001
        return "error"
    return scheduled(data, now, slot=hit[0] if hit else "nudge")


def scheduled(data, now, *, slot: str, held=None) -> str:
    """One scheduled companion run. Never raises; returns a fixed code (``offered`` = one frame was written to an
    attached companion; never proof that anyone saw it)."""
    try:
        return _scheduled(Path(data), now, slot, held)
    except GoogleBriefError as exc:
        return exc.code
    except Exception:  # noqa: BLE001
        return "error"


def _scheduled(data: Path, now, slot: str, held) -> str:
    if slot not in SCHEDULED_SLOTS:
        return "slot_invalid"
    cfg = load_config(data)
    if cfg is None or not cfg["enabled"]:
        return "disabled"
    if not cfg["delivery"]:
        return "delivery_off"
    _guard(data, now, scheduled=True)
    _band(cfg, now)
    if held is not None and held():
        return "held"
    _probe(data)                      # no companion attached: nothing to show, so nothing is read or claimed
    if not _claim(data, now, slot_key(slot, now)):
        return "repeated"
    t0 = time.monotonic()
    mail, agenda = _read(cfg, now)
    text = _compose(cfg, mail, agenda, slot)
    mail = agenda = None
    if not text:
        return "nothing"
    if time.monotonic() - t0 > STALE_S:
        return "stale"
    _guard(data, _later(now, t0), scheduled=True)
    if held is not None and held():
        return "held"
    return _emit(data, text)


# ---------- private state (schedule keys only) ----------

def _private_dir(data: Path, *, create: bool) -> Path | None:
    d = data / PRIVATE_DIR
    failed = False
    if create:
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        except OSError:
            failed = True
    if failed:
        raise GoogleBriefError("private_dir_unsafe")
    try:
        st = os.lstat(d)
    except FileNotFoundError:
        return None
    except OSError:
        st = None
    if st is None:
        raise GoogleBriefError("private_dir_unsafe")
    _owner_only(st, stat.S_ISDIR, "private_dir_unsafe")
    return d


def _state(d: Path, today: str) -> dict:
    raw = _read_private(d / STATE_NAME, MAX_STATE_BYTES, "state_invalid")
    if raw is None:
        return {"v": 1, "date": today, "keys": []}
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        doc = None
    if (type(doc) is not dict or set(doc) != {"v", "date", "keys"} or doc["v"] != 1 or type(doc["date"]) is not str
            or not _DATE.fullmatch(doc["date"]) or type(doc["keys"]) is not list
            or len(doc["keys"]) > DAILY_ATTEMPTS + len(NAMED_SLOTS) or len(set(doc["keys"])) != len(doc["keys"])
            or any(type(k) is not str or not _KEY.fullmatch(k) for k in doc["keys"])):
        raise GoogleBriefError("state_invalid")
    if doc["date"] != today:
        return {"v": 1, "date": today, "keys": []}
    return doc


def _write_state(d: Path, doc: dict) -> None:
    tmp = d / f".{STATE_NAME}.{os.getpid()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    body = json.dumps(doc, sort_keys=True).encode()
    ok = False
    try:
        fd = os.open(tmp, flags, 0o600)
        try:
            os.write(fd, body)
            os.fsync(fd)
        finally:
            os.close(fd)
        win_io.replace(tmp, d / STATE_NAME)
        ok = True
    except OSError:
        pass
    finally:
        if not ok:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if not ok:
        raise GoogleBriefError("state_unwritable")


def _claim(data: Path, now: datetime, key: str) -> bool:
    """Record ``key`` as attempted today before any read (False: already attempted). Raises ``budget`` when the
    day's :data:`DAILY_ATTEMPTS` nudge windows are used up; the named slots (:data:`NAMED_SLOTS`, once a day each)
    are reserved and never counted, so nudges can never starve the midday or wrap-up line."""
    from .schedule import to_local
    fcntl = _attempt("platform_unsupported", importlib.import_module, "fcntl")
    d = _private_dir(data, create=True)
    if d is None:
        raise GoogleBriefError("private_dir_unsafe")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = _attempt("state_invalid", os.open, d / LOCK_NAME, flags, 0o600)
    try:
        _owner_only(os.fstat(fd), stat.S_ISREG, "state_invalid")
        fcntl.flock(fd, fcntl.LOCK_EX)
        doc = _state(d, to_local(now).date().isoformat())
        if key in doc["keys"]:
            return False
        if key not in NAMED_SLOTS and sum(k not in NAMED_SLOTS for k in doc["keys"]) >= DAILY_ATTEMPTS:
            raise GoogleBriefError("budget")
        doc["keys"].append(key)
        _write_state(d, doc)
        return True
    finally:
        os.close(fd)


# ---------- owner-only sink: the private terminal companion's FIFO ----------

def _pipe_buf() -> int:
    return min(int(getattr(select, "PIPE_BUF", 512)), 4096)


def _flags(*names: str) -> int:
    out = 0
    for name in names:
        out |= getattr(os, name, 0)
    return out


def _open_sink(data: Path):
    """A write fd on an attached companion's FIFO, None when no companion listens. Raises on an unsafe sink."""
    d = _private_dir(Path(data), create=False)
    if d is None:
        return None
    p = d / FIFO_NAME
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return None
    except OSError:
        st = None
    if st is None:
        raise GoogleBriefError("sink_unsafe")
    _owner_only(st, stat.S_ISFIFO, "sink_unsafe")
    err = None
    try:
        fd = os.open(p, os.O_WRONLY | _flags("O_NONBLOCK", "O_NOFOLLOW", "O_CLOEXEC"))
    except OSError as exc:
        err, fd = exc.errno, None
    if fd is None:
        if err in (errno.ENXIO, errno.ENOENT):   # no reader attached (or removed meanwhile)
            return None
        raise GoogleBriefError("sink_unavailable")
    ok = False
    try:
        fst = os.fstat(fd)
        ok = (fst.st_ino, fst.st_dev) == (st.st_ino, st.st_dev)
        if ok:
            _owner_only(fst, stat.S_ISFIFO, "sink_unsafe")
    finally:
        if not ok:
            os.close(fd)
    if not ok:
        raise GoogleBriefError("sink_unsafe")
    return fd


def _probe(data: Path) -> None:
    fd = _open_sink(data)
    if fd is None:
        raise GoogleBriefError("no_listener")
    os.close(fd)


def _frame(text: str) -> bytes:
    frame = FRAME_START + text.replace("\n", FRAME_NL).encode("utf-8") + FRAME_END
    if len(frame) > _pipe_buf():           # one atomic write or nothing: never split, never queued
        raise GoogleBriefError("text_too_long")
    return frame


def _emit(data: Path, text: str) -> str:
    frame = _frame(text)
    fd = _open_sink(data)
    if fd is None:
        raise GoogleBriefError("no_listener")
    try:
        try:
            n = os.write(fd, frame)
        except OSError:                       # full / gone: dropped, never retried
            n = -1
    finally:
        os.close(fd)
    if n != len(frame):
        raise GoogleBriefError("not_offered")
    return "offered"


def _unframe(frame: bytes) -> str | None:
    if not frame.startswith(FRAME_START):
        return None
    try:
        text = frame[len(FRAME_START):].decode("utf-8")
    except UnicodeDecodeError:
        return None
    text = text.replace(FRAME_NL, "\n")
    try:
        return safe_text(text, agenda_read=True) or None
    except GoogleBriefError:
        return None


def companion(data, show, *, stop=None, poll: float = 1.0, ready=None) -> None:
    """Private terminal sink (foreground only; ``python -m ruby.private_watch --companion``): creates the owner-only
    FIFO, shows each valid frame once through ``show`` after HOLD / STOP / profile are checked again, keeps nothing,
    and removes the FIFO on exit. Raises :class:`GoogleBriefError` on any refusal (a held line is dropped)."""
    data = Path(data)
    now = lambda: datetime.now(timezone.utc)  # noqa: E731
    _guard(data, now(), scheduled=False)
    cfg = load_config(data)
    if cfg is None or not cfg["enabled"] or not cfg["delivery"]:
        raise GoogleBriefError("disabled")
    if not hasattr(os, "mkfifo"):
        raise GoogleBriefError("platform_unsupported")
    d = _private_dir(data, create=True)
    if d is None:
        raise GoogleBriefError("private_dir_unsafe")
    p = d / FIFO_NAME
    fd = _open_sink(data)
    if fd is not None:
        os.close(fd)
        raise GoogleBriefError("companion_running")
    if os.path.lexists(p):                    # a FIFO left by an ended companion (it never holds content)
        _owner_only(os.lstat(p), stat.S_ISFIFO, "sink_unsafe")
        _attempt("sink_unavailable", os.unlink, p)
    _attempt("sink_unavailable", os.mkfifo, p, 0o600)
    mine = os.lstat(p)
    _owner_only(mine, stat.S_ISFIFO, "sink_unsafe")
    rfd = keep = None
    try:
        rfd = _attempt("sink_unavailable", os.open, p, os.O_RDONLY | _flags("O_NONBLOCK", "O_NOFOLLOW", "O_CLOEXEC"))
        keep = _attempt("sink_unavailable", os.open, p, os.O_WRONLY | _flags("O_NONBLOCK", "O_NOFOLLOW", "O_CLOEXEC"))
        if (os.fstat(rfd).st_ino, os.fstat(keep).st_ino) != (mine.st_ino, mine.st_ino):
            raise GoogleBriefError("sink_unsafe")
        if ready is not None:
            ready()
        buf = b""
        while not (stop is not None and stop()):
            readable, _, _ = select.select([rfd], [], [], poll)
            if not readable:
                continue
            try:
                chunk = os.read(rfd, 4096)
            except BlockingIOError:
                continue
            buf += chunk
            while FRAME_END in buf:
                frame, _, buf = buf.partition(FRAME_END)
                text = _unframe(frame)
                frame = b""
                if text is None:
                    continue
                _guard(data, now(), scheduled=False)
                show(text)
                text = None
            if len(buf) > 2 * _pipe_buf():
                buf = b""
    finally:
        for f in (keep, rfd):
            if f is not None:
                os.close(f)
        try:
            if os.lstat(p).st_ino == mine.st_ino:
                os.unlink(p)
        except OSError:
            pass
