"""Ruby Controls v0.1 — the single settings authority (contract ``docs/design/controls-contract-v1.md``).

The user's desktop control board (the separate Ruby Controls plugin) never writes Ruby files itself: it calls
``ruby_controls.py`` (installed beside ``ruby_tick.py``), which uses this module to validate, normalize, digest and
save (revision CAS, ``flock``, atomic replace). The tick reads the saved settings with :func:`effective`, enforces
them at the tick / send boundaries (``tick``, ``judge_tick``, ``caps.global_claim``) and writes the acknowledgement
``effective.json`` (:func:`acknowledge`) — the only proof that the runtime loaded a revision.

Safety: every level stays inside the installed S17 envelope (12 weekday / 6 weekend / 3 per hour counted texts,
>= 30 min gap, reserved brief / plan / digest unchanged); missing or invalid settings mean the **current** installed
behaviour; nothing here changes mode, ramp, executor levels, grants, sources, facts, the never-list, HOLD ownership,
STOP invalidation, privacy or command authorization. User pause / stop / resume go through :func:`control`, which
reuses the phone-command HOLD / STOP authority (``ruby.phone``) with ``by: "ui"`` and never lifts a CLI / automatic
HOLD.

S18 (contract ``docs/design/controls-contract-v2.md``, schema ``ruby-controls/v2``; v1 stays frozen, accepted and
digest-identical): the only way above the envelope is an explicit, previewed (digest-bound) temporary
``support_boost`` evaluated by :mod:`ruby.support_budget` (15 min - 8 h, one local day, never past 22:00, hard ceiling
asserted). Expiry, a STOP after it was set, any HOLD, an active override or a v1 save all restore the saved level;
no saved level is ever raised. :func:`status` adds ``support_budget`` and the frozen optional
``ruby-controls-behavior/v1`` view (``next_checkin`` / promises / suppression; absent data = ``unknown``).
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import importlib
import importlib.util
import json
import os
import re
import secrets
import stat
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import support_budget as sb
from .schedule import BANDS, TZ, TZ_NAME, band_at, slot_at, to_local, to_utc

SCHEMA = "ruby-controls/v1"
SCHEMA_V2 = "ruby-controls/v2"            # S18: v1 + optional ``support_boost`` (backward compatible)
SCHEMAS = (SCHEMA, SCHEMA_V2)
EFFECTIVE_SCHEMA = "ruby-controls-effective/v1"
CONTRACT_SHA256 = "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
CONTRACT_V2_SHA256 = "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
DIRNAME, SETTINGS, EFFECTIVE, LOCK = "controls", "settings.json", "effective.json", ".lock"
MAX_BYTES = 8192
SAVED_VIA = "controls-ui"

LEVELS = ("quiet", "balanced", "active", "close")
DIMS = ("current",) + LEVELS
PRESETS = DIMS + ("custom",)
TONES = ("default", "brief", "direct", "gentle")

CHECKS = {  # minutes between lightweight checks per band (all on the */30 8-22 cron grid)
    "current": {"weekday": 30, "evening": 60, "weekend": 90},
    "quiet": {"weekday": 90, "evening": 120, "weekend": 180},
    "balanced": {"weekday": 60, "evening": 60, "weekend": 90},
    "active": {"weekday": 30, "evening": 60, "weekend": 60},
    "close": {"weekday": 30, "evening": 30, "weekend": 30},
}
NUDGES = {  # counted proactive texts (S17 global budget) and the minimum gap between counted texts
    "current": {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30},
    "quiet": {"weekday": 4, "weekend": 2, "hour": 1, "gap_min": 120},
    "balanced": {"weekday": 8, "weekend": 4, "hour": 2, "gap_min": 60},
    "active": {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30},
    "close": {"weekday": 12, "weekend": 6, "hour": 3, "gap_min": 30},
}
ENVELOPE = {"weekday": 12, "weekend": 6, "per_hour": 3, "min_gap_min": 30}
BASE_GAP_MIN = 30
FOLLOW_DEFAULTS = {"one_thing": False, "starting_help": False, "transition_reminders": True,
                   "no_reply_followup": True, "dismissed_stay_dismissed": False, "tone": "default"}
DND_DEFAULT = {"enabled": False, "timezone": TZ_NAME, "weekday": None, "weekend": None}
SUPPORT_DEFAULT = {"preset": "current", "checks": "current", "nudges": "current"}
ONE_THING_WINDOW = timedelta(hours=3)
DISMISSED_MUTE_DAYS = 3650.0
OVERRIDE_MIN, OVERRIDE_MAX = timedelta(minutes=15), timedelta(hours=24)
INPUT_KEYS = {"schema", "profile", "support", "override", "dnd", "busy_suppression", "follow_through"}
STORED_KEYS = INPUT_KEYS | {"revision", "saved_at", "saved_via"}
V2_KEYS = {"support_boost"}
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_TZ_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]{0,30}(/[A-Za-z0-9_+\-]{1,30}){0,2}")
CONTROL_ACTIONS = ("pause_1h", "stop_today", "resume")

# Envelope is a hard invariant of this module (asserted at import as well as in tests).
for _n in NUDGES.values():
    assert _n["weekday"] <= 12 and _n["weekend"] <= 6 and _n["hour"] <= 3 and _n["gap_min"] >= BASE_GAP_MIN
for _c in CHECKS.values():
    assert all(m >= 30 and m % 30 == 0 for m in _c.values())


class ControlsError(ValueError):
    """Refusal with a fixed code (never paths, text or stack traces)."""

    def __init__(self, code: str, detail: dict | None = None):
        super().__init__(code)
        self.code = code
        self.detail = detail or {}


# ---------- validation ----------

def _bool(v, where: str) -> bool:
    if type(v) is not bool:
        raise ControlsError(f"invalid:{where}")
    return v


def _ts(v, where: str) -> datetime:
    if not isinstance(v, str) or len(v) > 40:
        raise ControlsError(f"invalid:{where}")
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise ControlsError(f"invalid:{where}") from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ControlsError(f"invalid:{where}")
    return dt


def _zone(name) -> ZoneInfo:
    if not isinstance(name, str) or not (name == "UTC" or _TZ_RE.fullmatch(name)) or ".." in name:
        raise ControlsError("invalid:dnd")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ControlsError("invalid:dnd") from None


def _window(v):
    if v is None:
        return None
    if not isinstance(v, dict) or set(v) != {"start", "end"}:
        raise ControlsError("invalid:dnd")
    s, e = v["start"], v["end"]
    if not (isinstance(s, str) and isinstance(e, str) and _HHMM.fullmatch(s) and _HHMM.fullmatch(e)) or s == e:
        raise ControlsError("invalid:dnd")
    return {"start": s, "end": e}


def validate(doc, *, profile: str, stored: bool = False) -> dict:
    """Strict allowlist -> normalized settings (every block explicit, defaults = current behaviour)."""
    if not isinstance(doc, dict):
        raise ControlsError("invalid:schema")
    schema = doc.get("schema")
    allowed = (STORED_KEYS if stored else INPUT_KEYS) | (V2_KEYS if schema == SCHEMA_V2 else set())
    if set(doc) - allowed:
        raise ControlsError("unknown_field")
    if schema not in SCHEMAS:
        raise ControlsError("invalid:schema")
    if doc.get("profile") != profile:
        raise ControlsError("wrong_profile")
    sup = doc.get("support", SUPPORT_DEFAULT)
    if not isinstance(sup, dict):
        raise ControlsError("invalid:support")
    if set(sup) - {"preset", "checks", "nudges"}:
        raise ControlsError("unknown_field")
    if set(sup) != {"preset", "checks", "nudges"}:
        raise ControlsError("invalid:support")
    pre, chk, ndg = sup["preset"], sup["checks"], sup["nudges"]
    if pre not in PRESETS or chk not in DIMS or ndg not in DIMS:
        raise ControlsError("invalid:support")
    if pre != "custom" and not (chk == ndg == pre):
        raise ControlsError("invalid:support")
    ovr = doc.get("override")
    if ovr is not None:
        if not isinstance(ovr, dict) or set(ovr) != {"level", "set_at", "expires_at"} or ovr["level"] not in LEVELS:
            raise ControlsError("invalid:override")
        s_at, e_at = _ts(ovr["set_at"], "override"), _ts(ovr["expires_at"], "override")
        if not (OVERRIDE_MIN <= to_utc(e_at) - to_utc(s_at) <= OVERRIDE_MAX):
            raise ControlsError("invalid:override")
        ovr = {"level": ovr["level"], "set_at": ovr["set_at"], "expires_at": ovr["expires_at"]}
    dnd = doc.get("dnd", DND_DEFAULT)
    if not isinstance(dnd, dict):
        raise ControlsError("invalid:dnd")
    if set(dnd) - set(DND_DEFAULT):
        raise ControlsError("unknown_field")
    if set(dnd) != set(DND_DEFAULT):
        raise ControlsError("invalid:dnd")
    _bool(dnd["enabled"], "dnd")
    _zone(dnd["timezone"])
    dnd = {"enabled": dnd["enabled"], "timezone": dnd["timezone"], "weekday": _window(dnd["weekday"]),
           "weekend": _window(dnd["weekend"])}
    busy = _bool(doc.get("busy_suppression", False), "busy_suppression")
    ft_in = doc.get("follow_through", {})
    if not isinstance(ft_in, dict):
        raise ControlsError("invalid:follow_through")
    if set(ft_in) - set(FOLLOW_DEFAULTS):
        raise ControlsError("unknown_field")
    ft = dict(FOLLOW_DEFAULTS)
    for k, v in ft_in.items():
        if k == "tone":
            if v not in TONES:
                raise ControlsError("invalid:follow_through")
        elif type(v) is not bool:
            raise ControlsError("invalid:follow_through")
        ft[k] = v
    out = {"schema": schema, "profile": profile, "support": {"preset": pre, "checks": chk, "nudges": ndg},
           "override": ovr, "dnd": dnd, "busy_suppression": busy, "follow_through": ft}
    if schema == SCHEMA_V2:
        try:
            boost = sb.validate(doc.get("support_boost"))
        except sb.BudgetError:
            raise ControlsError("invalid:support_boost") from None
        if boost is not None and ovr is not None:
            raise ControlsError("invalid:support_boost")   # one temporary change at a time
        out["support_boost"] = boost
    if stored:
        rev = doc.get("revision")
        if type(rev) is not int or rev < 1:
            raise ControlsError("invalid:revision")
        out["revision"] = rev
        out["saved_at"] = doc.get("saved_at")
        out["saved_via"] = doc.get("saved_via")
    return out


def _settings_part(norm: dict) -> dict:
    """v1 documents digest exactly as before S18; v2 adds ``support_boost``."""
    keys = ("schema", "profile", "support", "override", "dnd", "busy_suppression", "follow_through")
    return {k: norm[k] for k in keys + (("support_boost",) if "support_boost" in norm else ())}


def digest(norm: dict) -> str:
    raw = json.dumps(_settings_part(norm), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------- files ----------

def profile_of(data: Path) -> str:
    return Path(data).parent.name


def _cdir(data: Path, create: bool) -> Path | None:
    d = Path(data) / DIRNAME
    try:
        st = os.lstat(d)
    except FileNotFoundError:
        if not create:
            return None
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(d)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise ControlsError("unsafe_path")
    return d


def _read_file(path: Path):
    """-> parsed JSON or raises ControlsError(unsafe_path | too_large | unreadable); None when absent."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ControlsError("unsafe_path") from None
        raise ControlsError("unreadable") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ControlsError("unsafe_path")
        if st.st_size > MAX_BYTES:
            raise ControlsError("too_large")
        raw = os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        raise ControlsError("too_large")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ControlsError("unreadable") from None


def _atomic_write(directory: Path, name: str, doc: dict) -> None:
    body = json.dumps(doc, indent=1, sort_keys=True).encode()
    if len(body) > MAX_BYTES:
        raise ControlsError("too_large")
    tmp = directory / f".{name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        target = directory / name
        if os.path.islink(target):
            raise ControlsError("unsafe_path")
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    dfd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


class _Locked:
    def __init__(self, directory: Path):
        self.path = directory / LOCK

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


def read_settings(data: Path) -> tuple[dict | None, str, str | None]:
    """-> (normalized stored settings | None, ``absent`` | ``ok`` | ``invalid``, code)."""
    try:
        d = _cdir(data, create=False)
        if d is None:
            return None, "absent", None
        raw = _read_file(d / SETTINGS)
        if raw is None:
            return None, "absent", None
        return validate(raw, profile=profile_of(data), stored=True), "ok", None
    except ControlsError as exc:
        return None, "invalid", exc.code


def _raw_revision(d: Path) -> int:
    try:
        raw = _read_file(d / SETTINGS)
    except ControlsError as exc:
        if exc.code == "unsafe_path":
            raise
        return 0
    if isinstance(raw, dict) and type(raw.get("revision")) is int and raw["revision"] > 0:
        return raw["revision"]
    return 0


def read_revision(data: Path) -> int:
    d = _cdir(data, create=False)
    return 0 if d is None else _raw_revision(d)


def preview(data: Path, settings) -> dict:
    norm = validate(settings, profile=profile_of(data))
    lv_c, lv_n = norm["support"]["checks"], norm["support"]["nudges"]
    effects = {"checks": CHECKS[lv_c], "nudges": NUDGES[lv_n], "checks_level": lv_c, "nudges_level": lv_n,
               "follow_through": norm["follow_through"], "dnd": norm["dnd"],
               "busy_suppression": norm["busy_suppression"], "override": norm["override"],
               "permissions_change": False}
    if "support_boost" in norm:   # v2 only: v1 preview bytes are unchanged
        effects["support_budget"] = sb.preview(norm["support_boost"], base_level=lv_n, base_nudges=NUDGES[lv_n])
    return {"normalized": norm, "digest": digest(norm), "effects": effects}


def save(data: Path, settings, *, base_revision: int, now: datetime, digest: str | None = None,
         via: str = SAVED_VIA) -> dict:
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    if type(base_revision) is not int or base_revision < 0:
        raise ControlsError("invalid:base_revision")
    norm = validate(settings, profile=profile_of(data))
    if norm["override"] is not None and to_utc(_ts(norm["override"]["expires_at"], "override")) <= to_utc(now):
        raise ControlsError("invalid:override")
    boost = norm.get("support_boost")
    if boost is not None:
        if digest is None:
            raise ControlsError("digest_required")   # a higher budget is committed only from a shown preview
        try:
            sb.check_save(boost, now)
        except sb.BudgetError:
            raise ControlsError("invalid:support_boost") from None
    dg = globals()["digest"](norm)
    if digest is not None and digest != dg:
        raise ControlsError("digest_mismatch")
    d = _cdir(data, create=True)
    with _Locked(d):
        cur = _raw_revision(d)
        if base_revision != cur:
            raise ControlsError("stale_revision", {"current_revision": cur})
        doc = {**_settings_part(norm), "revision": cur + 1, "saved_at": now.isoformat(timespec="seconds"),
               "saved_via": via}
        _atomic_write(d, SETTINGS, doc)
    return {"revision": cur + 1, "digest": dg}


# ---------- time rules ----------

def _mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_dnd(dnd: dict | None, now: datetime) -> bool:
    """Wall-clock DND in the configured zone; a window belongs to the local day it starts in."""
    if not dnd or not dnd.get("enabled"):
        return False
    local = now.astimezone(ZoneInfo(dnd["timezone"]))
    t = local.hour * 60 + local.minute

    def win(day) -> dict | None:
        return dnd.get("weekend" if day.weekday() >= 5 else "weekday")

    today, yesterday = win(local.date()), win(local.date() - timedelta(days=1))
    if today:
        s, e = _mins(today["start"]), _mins(today["end"])
        if (s < e and s <= t < e) or (s > e and t >= s):
            return True
    if yesterday:
        s, e = _mins(yesterday["start"]), _mins(yesterday["end"])
        if s > e and t < e:
            return True
    return False


# ---------- effective ----------

@dataclass
class Effective:
    now: datetime
    profile: str
    source_state: str = "absent"
    code: str | None = None
    revision: int = 0
    digest: str | None = None
    checks_level: str = "current"
    nudges_level: str = "current"
    dnd: dict = field(default_factory=lambda: dict(DND_DEFAULT))
    busy_suppression: bool = False
    follow_through: dict = field(default_factory=lambda: dict(FOLLOW_DEFAULTS))
    override: dict | None = None
    override_active: bool = False
    override_expired: bool = False
    boost: dict | None = None
    boost_state: str = "none"
    boost_restored_at: str | None = None

    @property
    def checks(self) -> dict:
        return CHECKS[self.checks_level]      # a support boost never changes the check cadence

    @property
    def boost_active(self) -> bool:
        return self.boost is not None and self.boost_state == "active"

    @property
    def nudges(self) -> dict:
        return sb.clamp(sb.NUDGES) if self.boost_active else NUDGES[self.nudges_level]

    @property
    def dnd_enabled(self) -> bool:
        return bool(self.dnd.get("enabled"))

    @property
    def dnd_active(self) -> bool:
        return in_dnd(self.dnd, self.now)

    def interval(self, band_name: str) -> int:
        return self.checks[band_name]

    def mute_days(self, default: float) -> float:
        return DISMISSED_MUTE_DAYS if self.follow_through.get("dismissed_stay_dismissed") else float(default)

    def preferences_prompt(self) -> str | None:
        ft = self.follow_through
        lines = []
        if ft["tone"] != "default":
            lines.append({"brief": "Tone: brief — one short sentence when possible.",
                          "direct": "Tone: direct — plain and to the point, no softening.",
                          "gentle": "Tone: gentle — warm and low-pressure."}[ft["tone"]])
        if ft["one_thing"]:
            lines.append("One thing at a time: an offer is about a single item only.")
        if ft["starting_help"]:
            lines.append("Starting help: when an item is due to start, you may suggest a tiny first step to begin.")
        if not ft["transition_reminders"]:
            lines.append("No transition reminders: do not nudge about moving between activities.")
        if not ft["no_reply_followup"]:
            lines.append("No follow-ups: do not repeat an offer the user has not answered.")
        if not lines:
            return None
        return ("## USER PREFERENCES (set by the user in Ruby Controls; style only — they never grant permission, "
                "change caps or allow an action)\n" + "\n".join(lines))

    def applied(self) -> dict:
        out = {"checks": self.checks, "nudges": self.nudges, "checks_level": self.checks_level,
               "nudges_level": self.nudges_level, "dnd": self.dnd, "busy_suppression": self.busy_suppression,
               "follow_through": self.follow_through, "override": self.override,
               "override_expired": self.override_expired}
        if self.boost is not None:   # only for a v2 file carrying a boost: v1 acknowledgements are unchanged
            out["support_budget"] = {"state": self.boost_state, "level": self.boost["level"],
                                     "expires_at": self.boost["expires_at"]}
        return out


def effective(data: Path, now: datetime) -> Effective:
    """What the runtime uses now. Never raises: unreadable / invalid / wrong-profile settings -> current behaviour."""
    eff = Effective(now=now, profile=profile_of(data))
    norm, state, code = read_settings(data)
    eff.source_state, eff.code = state, code
    if state != "ok":
        if state == "invalid":
            try:
                eff.revision = read_revision(data)
            except ControlsError:
                eff.revision = 0
        return eff
    eff.revision, eff.digest = norm["revision"], digest(norm)
    eff.checks_level, eff.nudges_level = norm["support"]["checks"], norm["support"]["nudges"]
    eff.dnd, eff.busy_suppression, eff.follow_through = norm["dnd"], norm["busy_suppression"], norm["follow_through"]
    if norm["override"] is not None:
        eff.override = norm["override"]
        if to_utc(now) < to_utc(datetime.fromisoformat(norm["override"]["expires_at"])):
            eff.override_active = True
            eff.checks_level = eff.nudges_level = norm["override"]["level"]
        else:
            eff.override_expired = True
    if norm.get("support_boost") is not None:
        eff.boost = norm["support_boost"]
        stopped = _last_stop(data)
        eff.boost_state = sb.state(eff.boost, now, held=_held(data, now), stopped_at=stopped,
                                   override_active=eff.override_active)
        eff.boost_restored_at = sb.restored_at(eff.boost, eff.boost_state, stopped)
    return eff


def _held(data: Path, now: datetime) -> bool:
    """Any HOLD in force (user HOLD until its expiry; operator / CLI / unreadable HOLD always). Fail closed."""
    from . import phone
    from .hands import authority
    try:
        h = phone.read_hold(data)
    except Exception:  # noqa: BLE001 — unreadable HOLD state counts as held
        return True
    if h is None:
        return False
    if h == "other":
        return True
    return not authority.phone_hold_expired(h, now)


def _last_stop(data: Path) -> datetime | None:
    from . import phone
    try:
        return phone.last_stop(data)
    except Exception:  # noqa: BLE001 — unreadable STOP: treat as a STOP now (the boost is void)
        return datetime.now(timezone.utc)


def held_for_conn(conn, now: datetime) -> bool:
    """HOLD for the data dir owning ``conn`` (S18 support kinds). Unresolvable data dir = held (fail closed)."""
    data = _data_of(conn)
    return True if data is None else _held(data, now)


def acknowledge(data: Path, eff: Effective, *, now: datetime, tick_id: str | None,
                busy_until: datetime | None = None) -> None:
    """Runtime acknowledgement: written only by the Ruby tick, with exactly the revision / digest it used."""
    from . import __version__
    d = _cdir(data, create=True)
    doc = {"schema": EFFECTIVE_SCHEMA, "profile": eff.profile, "revision": eff.revision,
           "settings_digest": eff.digest, "source_state": eff.source_state, "code": eff.code,
           "observed_at": now.isoformat(timespec="seconds"), "tick_id": tick_id, "ruby_version": __version__,
           "applied": eff.applied(),
           "busy_until": busy_until.isoformat(timespec="seconds") if busy_until else None}
    with _Locked(d):
        _atomic_write(d, EFFECTIVE, doc)


def read_effective(data: Path) -> dict | None:
    try:
        d = _cdir(data, create=False)
        doc = None if d is None else _read_file(d / EFFECTIVE)
    except ControlsError:
        return None
    if not isinstance(doc, dict) or doc.get("schema") != EFFECTIVE_SCHEMA or doc.get("profile") != profile_of(data):
        return None
    return doc


# ---------- in-tick context (one tick process) ----------

_CTX: dict = {"data": None, "eff": None, "busy_until": None}


def begin_tick(data: Path, now: datetime, tick_id: str | None) -> Effective:
    eff = effective(data, now)
    _CTX.update(data=str(Path(data)), eff=eff, busy_until=None, tick_id=tick_id)
    try:
        acknowledge(data, eff, now=now, tick_id=tick_id)
    except (ControlsError, OSError):
        pass  # an unwritable acknowledgement never blocks the tick; the UI keeps showing "not loaded"
    return eff


def end_tick() -> None:
    _CTX.update(data=None, eff=None, busy_until=None)


def busy_from(records, now: datetime) -> datetime | None:
    """End of a busy, non-all-day calendar event covering ``now`` in the snapshot (latest end), else None."""
    until = None
    for r in records or ():
        if r.get("source") != "calendar" or not r.get("busy") or r.get("all_day"):
            continue
        try:
            s, e = datetime.fromisoformat(r["start"]), datetime.fromisoformat(r["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if s.tzinfo is None or e.tzinfo is None:
            continue
        if to_utc(s) <= to_utc(now) < to_utc(e) and (until is None or to_utc(e) > to_utc(until)):
            until = e
    return until


def note_busy(data: Path, until: datetime | None, now: datetime) -> None:
    if _CTX.get("data") != str(Path(data)) or _CTX.get("eff") is None:
        return
    _CTX["busy_until"] = until
    try:
        acknowledge(data, _CTX["eff"], now=now, tick_id=_CTX.get("tick_id"), busy_until=until)
    except (ControlsError, OSError):
        pass


def _data_of(conn) -> Path | None:
    try:
        for row in conn.execute("PRAGMA database_list"):
            if row[1] == "main" and row[2]:
                return Path(row[2]).parent
    except Exception:  # noqa: BLE001
        return None
    return None


def for_conn(conn, now: datetime) -> tuple[Effective | None, datetime | None]:
    """(effective, busy_until) for the data dir that owns ``conn``; (None, None) when it cannot be resolved."""
    data = _data_of(conn)
    if data is None:
        return None, None
    if _CTX.get("data") == str(data) and _CTX.get("eff") is not None:
        eff = _CTX["eff"]
        eff = Effective(**{**eff.__dict__, "now": now})
        if eff.override_active and to_utc(now) >= to_utc(datetime.fromisoformat(eff.override["expires_at"])):
            eff = effective(data, now)
        elif eff.boost is not None:   # S18: expiry / STOP / HOLD can end a boost mid-tick; re-read, never cache it
            eff = effective(data, now)
        return eff, _CTX.get("busy_until")
    eff = effective(data, now)
    busy = None
    ack = read_effective(data)
    if ack and ack.get("busy_until"):
        try:
            busy = datetime.fromisoformat(ack["busy_until"])
        except ValueError:
            busy = None
    return eff, busy


def send_block(conn, now: datetime, *, surface: str, kind: str) -> str | None:
    """Controls gate shared by every outbound surface (``caps.global_claim``). Confirmations are never blocked."""
    if kind == "confirm":
        return None
    eff, busy = for_conn(conn, now)
    if eff is None:
        return None
    if eff.dnd_active:
        return "controls_dnd"
    if eff.busy_suppression and busy is not None and to_utc(now) < to_utc(busy):
        return "controls_busy"
    if surface == "dayplan" and kind == "ping" and not eff.follow_through["transition_reminders"]:
        return "controls_transitions"
    return None


def gap_block(conn, now: datetime, kind: str | None = None) -> str | None:
    """Counted-text minimum gap for levels above the installed 30 min (the installed behaviour has no global gap).
    S18: an active boost enforces its 20 min gap on every unsolicited counted kind; agreed kinds (``checkin`` /
    ``conversation``) skip only this gap, at every level."""
    eff, _ = for_conn(conn, now)
    if eff is None or kind in sb.AGREED_KINDS:
        return None
    if not eff.boost_active and eff.nudges["gap_min"] <= BASE_GAP_MIN:
        return None
    row = conn.execute("SELECT max(at) FROM send_ledger WHERE counted = 1").fetchone()
    if not row or not row[0]:
        return None
    last = datetime.fromisoformat(row[0])
    return "controls_gap" if to_utc(now) - to_utc(last) < timedelta(minutes=eff.nudges["gap_min"]) else None


# ---------- user pause / stop / resume (UI) ----------

def control(data: Path, action: str, *, now: datetime) -> dict:
    """``pause_1h`` / ``stop_today`` = a user HOLD by ``ui`` (stop also writes the STOP epoch and voids open asks);
    ``resume`` lifts only a user (``ui`` / ``phone``) HOLD. Never overwrites or lifts a CLI / automatic HOLD."""
    from . import phone, store
    if action not in CONTROL_ACTIONS:
        raise ControlsError("invalid:action")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    data = Path(data)
    source = {"chat_id": "ui", "message_id": "0", "user_id": "ui"}
    stop_id = expires = None
    if action == "resume":
        outcome = lift_user_hold(data)
    else:
        expires = now + timedelta(hours=1) if action == "pause_1h" else phone.next_0400(now)
        ok = write_ui_hold(data, command=action, now=now, expires_at=expires)
        outcome = "hold_set" if ok else "hold_kept"
        if action == "stop_today":
            stop_id = phone.write_stop(data, command="stop_today", now=now, source=source, by="ui")
    conn = store.open_existing(data)
    try:
        if conn is not None:
            if stop_id:
                phone.void_pending(conn, data, now)
            phone._log(conn, now, f"ui:{action}", outcome, source, stop_id, expires)
    finally:
        if conn is not None:
            conn.close()
    return {"action": action, "outcome": outcome,
            "expires_at": expires.isoformat(timespec="seconds") if expires else None, "stop": bool(stop_id)}


def write_ui_hold(data: Path, *, command: str, now: datetime, expires_at: datetime | None) -> bool:
    from . import paths, phone
    if phone.read_hold(data) == "other":
        return False
    doc = {"v": 1, "by": "ui", "command": command, "set_at": now.isoformat(timespec="seconds"),
           "expires_at": expires_at.isoformat(timespec="seconds") if expires_at else None,
           "source": {"chat_id": "ui", "message_id": "0", "user_id": "ui"}}
    phone._atomic_write(paths.hold_path(Path(data)), json.dumps(doc, sort_keys=True))
    return True


def lift_user_hold(data: Path) -> str:
    from . import paths, phone
    h = phone.read_hold(data)
    if h is None:
        return "none"
    if h == "other":
        return "refused"
    try:
        os.unlink(paths.hold_path(Path(data)))
    except FileNotFoundError:
        pass
    return "lifted"


# ---------- status (read-only, for the UI) ----------

def _hold(data: Path, now: datetime) -> dict:
    from . import phone
    h = phone.read_hold(data)
    if h is None:
        return {"held": False}
    if h == "other":
        return {"held": True, "by": "operator", "liftable_from_ui": False, "expires_at": None}
    return {"held": True, "by": h.get("by"), "command": h.get("command"), "liftable_from_ui": True,
            "expires_at": h.get("expires_at")}


def next_check(data: Path, now: datetime, conn=None) -> datetime | None:
    """Next local slot start (effective cadence) that is inside a band, outside DND and after any user HOLD expiry.
    ``None`` while an operator HOLD (no expiry) is on or nothing is found within 3 days."""
    from . import store
    hold = _hold(data, now)
    start = now
    if hold["held"]:
        if not hold.get("expires_at"):
            return None
        start = max(now, datetime.fromisoformat(hold["expires_at"]))
    local = to_local(start)
    t = local.replace(minute=(local.minute // 30) * 30, second=0, microsecond=0)
    if t < local:
        t += timedelta(minutes=30)
    for _ in range(3 * 48):
        eff = effective(data, t)
        band = band_at(t)
        if band is not None and not eff.dnd_active:
            slot = slot_at(t, eff.interval(band.name))
            if slot is not None and slot.start == t:
                ran = conn is not None and store.slot_ran(conn, slot.key)
                if not ran:
                    return t
        t = to_local(to_utc(t) + timedelta(minutes=30))
    return None


def _permissions(data: Path) -> dict:
    """Read-only view of what Ruby is actually configured to do (true config or explicit ``unavailable``)."""
    from . import paths
    out: dict = {}
    try:
        cfg = paths.load_config(data)
        out["mode"] = {"state": "ok", "mode": cfg["mode"], "ramp": cfg["ramp"]}
    except Exception:  # noqa: BLE001
        out["mode"] = {"state": "unavailable"}
    try:
        raw = _read_plain(Path(data) / "collectors.json")
        out["sources"] = {"state": "ok", "configured": sorted(k for k in raw if k not in ("schema", "timeouts_s",
                                                                                           "lane_labels"))} \
            if isinstance(raw, dict) else {"state": "unavailable"}
    except Exception:  # noqa: BLE001
        out["sources"] = {"state": "unavailable"}
    try:
        from . import acting, store
        conn = store.open_existing(Path(data))
        if conn is None:
            out["actions"] = {"state": "unavailable", "code": "no_store"}
        else:
            try:
                out["actions"] = {"state": "ok", "levels": {k: (v.get("level") if isinstance(v, dict) else v)
                                                           for k, v in acting.levels(conn).items()}}
            finally:
                conn.close()
    except Exception:  # noqa: BLE001
        out["actions"] = {"state": "unavailable"}
    out["editable_here"] = False
    out["note"] = ("Controls change how often Ruby checks in and texts. They never change what Ruby may read or do: "
                   "sources, grants and action levels stay exactly as configured with rubyctl.")
    return out


def _read_plain(path: Path):
    if not path.exists() or path.is_symlink() or path.stat().st_size > 65536:
        return None
    return json.loads(path.read_text())


def status(data: Path, now: datetime) -> dict:
    from . import caps, store
    data = Path(data)
    norm, state, code = read_settings(data)
    eff_now = effective(data, now)
    ack = read_effective(data)
    saved = None
    if norm is not None:
        saved = {**norm, "digest": digest(norm)}
    loaded = bool(ack and saved and ack.get("revision") == saved["revision"]
                  and ack.get("settings_digest") == saved["digest"])
    pending = bool(saved) and not loaded
    conn = store.open_existing(data)
    counters = None
    try:
        if conn is not None:
            counters = caps.global_used(conn, now)
        nxt = next_check(data, now, conn)
        behavior = _behavior(conn, data, now)
    finally:
        if conn is not None:
            conn.close()
    if counters is None:
        n = eff_now.nudges
        counters = {"counted_today": 0, "counted_hour": 0, "reserved_today": {},
                    "day_cap": n["weekend"] if to_local(now).weekday() >= 5 else n["weekday"], "hour_cap": n["hour"],
                    "state": "no_store", "support": {k: 0 for k in sb.SUPPORT_KINDS}, "boost": eff_now.boost_active}
    nc = behavior["next_checkin"]
    try:
        revision = read_revision(data)
    except ControlsError:
        revision = None
    return {"profile": profile_of(data), "now": now.isoformat(timespec="seconds"), "settings": saved,
            "revision": revision,
            "settings_state": state, "settings_code": code, "effective": ack, "loaded": loaded, "pending": pending,
            "override": {"active": eff_now.override_active, "expired": eff_now.override_expired,
                         "level": (eff_now.override or {}).get("level"),
                         "expires_at": (eff_now.override or {}).get("expires_at")},
            "dnd_active": eff_now.dnd_active, "hold": _hold(data, now), "counters": counters,
            "next_check": nxt.isoformat(timespec="seconds") if nxt else None, "permissions": _permissions(data),
            "support_budget": _support_view(eff_now), "behavior": behavior,
            "next_checkin": nc["at"] if nc["state"] == "scheduled" else None, "next_checkin_state": nc["state"]}


def _support_view(eff: Effective) -> dict:
    b = eff.boost
    return {"schema": sb.SCHEMA, "state": eff.boost_state, "saved": dict(b) if b else None,
            "effective": {"level": sb.LEVEL if eff.boost_active else eff.nudges_level, "nudges": eff.nudges,
                          "active": eff.boost_active},
            "expires_at": b["expires_at"] if b else None, "restored_at": eff.boost_restored_at,
            "restores_to": {"nudges_level": eff.nudges_level, "nudges": NUDGES[eff.nudges_level]} if b else None,
            "hard_ceiling": dict(sb.HARD_CEILING), "permissions_change": False, "quiet_override": False,
            "checks_change": False}


def behavior_provider():
    """The optional runtime provider of the frozen behavior view: ``ruby.followups.status_view(conn, data, now)``.
    ``None`` while that module (or function) does not exist: every section then reads ``unknown``."""
    name = f"{__package__}.followups"
    if importlib.util.find_spec(name) is None:
        return None
    return getattr(importlib.import_module(name), "status_view", None)


def _behavior(conn, data: Path, now: datetime) -> dict:
    try:
        prov = behavior_provider()
        if prov is None:
            return sb.behavior_unknown("no_provider")
        return sb.normalize_behavior(prov(conn, data, now))
    except Exception:  # noqa: BLE001 — a fixed code only; never a trace, a path or provider text
        return sb.behavior_unknown("provider_error")


def describe(contract: str | None = None) -> dict:
    """v1 (default, byte-identical for v1 clients) or, on request, the v2 description with the boost policy."""
    if contract not in (None, SCHEMA, SCHEMA_V2):
        raise ControlsError("unknown_contract")
    out = {"schema": SCHEMA, "contract_sha256": CONTRACT_SHA256, "presets": list(LEVELS), "dims": list(DIMS),
           "checks": CHECKS, "nudges": NUDGES, "envelope": ENVELOPE, "tones": list(TONES),
           "follow_defaults": FOLLOW_DEFAULTS, "dnd_default": DND_DEFAULT, "support_default": SUPPORT_DEFAULT,
           "override_minutes": {"min": 15, "max": 24 * 60}, "control_actions": list(CONTROL_ACTIONS),
           "bands_timezone": TZ_NAME}
    if contract == SCHEMA_V2:
        out.update(schema=SCHEMA_V2, contract_sha256=CONTRACT_V2_SHA256, schemas=list(SCHEMAS),
                   support_budget=sb.describe(), behavior_schema=sb.BEHAVIOR_SCHEMA)
    return out
