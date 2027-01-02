"""Ruby Controls v0.1 — the single settings authority (contract ``docs/design/controls-contract-v1.md``).

The user's desktop control board (the separate Ruby Controls plugin) never writes Ruby files itself: it calls
``ruby_controls.py`` (installed beside ``ruby_tick.py``), which uses this module to validate, normalize, digest and
save (revision CAS, ``flock`` / Windows ``LockFileEx`` via :mod:`ruby.win_io`, atomic replace). The tick reads the
saved settings with :func:`effective`, enforces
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

Daily Max hours (contract ``docs/design/controls-contract-v3.md``, schema ``ruby-controls/v3`` = v2 + optional
``support_schedule``; v1 and v2 stay frozen, accepted and digest-identical; design decision 2026-12-04): a
previewed, digest-bound ``{level: "max", start, end}`` turns the same Max budget on every local day inside
08:00-22:00. ``Effective.boost_active`` is true while the one-off boost OR today's schedule window is in force, so every
existing gate (caps, Day Driver, follow-ups, gap) follows it; HOLD / STOP / override / a v1 or v2 save end it.
"""
from __future__ import annotations

import errno
import hashlib
import importlib
import importlib.util
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import checkin_style as CS
from . import hours as H
from . import intensity as I
from . import support_budget as sb
from . import hold_lock, win_io
from .schedule import BANDS, TZ, TZ_NAME, band_at, slot_at, to_local, to_utc

SCHEMA = "ruby-controls/v1"
SCHEMA_V2 = "ruby-controls/v2"            # S18: v1 + optional ``support_boost`` (backward compatible)
SCHEMA_V3 = "ruby-controls/v3"            # daily Max hours: v2 + optional ``support_schedule`` (backward compatible)
SCHEMA_V4 = "ruby-controls/v4"            # Controls v4: intensity / one override / hours (review P1.1)
SCHEMAS = (SCHEMA, SCHEMA_V2, SCHEMA_V3)
ALL_SCHEMAS = SCHEMAS + (SCHEMA_V4,)       # order = rank: a save never goes down it without allow_downgrade
EFFECTIVE_SCHEMA = "ruby-controls-effective/v1"
CONTRACT_SHA256 = "7dba94251eb79c33b64de85c9c7dba54f56924c51529f4368aee613f52fe17e1"
CONTRACT_V2_SHA256 = "6e9b545151059e375b4d131c5a5f4a2471de33e4deb633dc30fd58102920378c"
CONTRACT_V3_SHA256 = "bbe1fee2969a13b42362d3c92c0ab29c073a9d9393df99e2978a895a472ec1fc"
CONTRACT_V4_SHA256 = "0376a0e36d413bd76311699e88f39944c357d73c72f9264777e135674794bd78"
SCHEMA_V4_FILE_SHA256 = "e6ff886767d33715fc697f5f851d2a57d05b51c0425af286675c9965133c2b50"   # ruby/schema/controls-v4.schema.json (+ optional follow_through.check_in_style)
DIRNAME, SETTINGS, EFFECTIVE, LOCK = "controls", "settings.json", "effective.json", ".lock"
MAX_BYTES = 8192
SAVED_VIA = "controls-ui"

LEVELS = ("quiet", "balanced", "active", "close")
DIMS = ("current",) + LEVELS
PRESETS = DIMS + ("custom",)
TONES = ("default", "brief", "direct", "gentle")
CHECK_IN_STYLES = CS.STYLES                # optional ``follow_through.check_in_style`` (absent = CS.DEFAULT)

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
V3_KEYS = V2_KEYS | {"support_schedule"}
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_TZ_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]{0,30}(/[A-Za-z0-9_+\-]{1,30}){0,2}")
CONTROL_ACTIONS = ("pause_1h", "stop_today", "resume")
CONTROL_ACTIONS_V4 = CONTROL_ACTIONS + ("pause",)   # v4 (P1.5): pause for ``hours`` 1-24 (as the phone command)
PAUSE_HOURS = (1, 24)
V4_INPUT_KEYS = {"schema", "profile", "intensity", "override", "hours", "follow_through"}
V4_STORED_KEYS = V4_INPUT_KEYS | {"revision", "saved_at", "saved_via"}
TIMINGS_DEFAULT = {"one_thing_window_min": 180, "reminder_after_min": 60}
TIMINGS_BOUNDS = {"one_thing_window_min": (30, 720, 30), "reminder_after_min": (15, 240, 15)}

# Envelope is a hard invariant of this module (asserted at import as well as in tests).
for _n in NUDGES.values():
    assert _n["weekday"] <= 12 and _n["weekend"] <= 6 and _n["hour"] <= 3 and _n["gap_min"] >= BASE_GAP_MIN
for _c in CHECKS.values():
    assert all(m >= 30 and m % 30 == 0 for m in _c.values())
# R6: the Controls level is the single source of the nudge limits; no level (Max included) is above the hard ceiling
for _n in list(NUDGES.values()) + [sb.NUDGES]:
    assert _n["weekday"] <= sb.HARD_CEILING["weekday"] and _n["weekend"] <= sb.HARD_CEILING["weekend"]
    assert _n["hour"] <= sb.HARD_CEILING["per_hour"] and _n["gap_min"] >= sb.HARD_CEILING["min_gap_min"]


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
    if schema == SCHEMA_V4:
        return _validate_v4(doc, profile=profile, stored=stored)
    allowed = (STORED_KEYS if stored else INPUT_KEYS) | {SCHEMA_V2: V2_KEYS, SCHEMA_V3: V3_KEYS}.get(schema, set())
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
    if set(ft_in) - (set(FOLLOW_DEFAULTS) | {CS.FIELD}):
        raise ControlsError("unknown_field")
    ft = dict(FOLLOW_DEFAULTS)
    for k, v in ft_in.items():
        if k == "tone":
            if v not in TONES:
                raise ControlsError("invalid:follow_through")
        elif k == CS.FIELD:
            if not CS.valid(v):
                raise ControlsError("invalid:check_in_style")
        elif type(v) is not bool:
            raise ControlsError("invalid:follow_through")
        ft[k] = v
    out = {"schema": schema, "profile": profile, "support": {"preset": pre, "checks": chk, "nudges": ndg},
           "override": ovr, "dnd": dnd, "busy_suppression": busy, "follow_through": ft}
    if schema in (SCHEMA_V2, SCHEMA_V3):
        try:
            boost = sb.validate(doc.get("support_boost"))
        except sb.BudgetError:
            raise ControlsError("invalid:support_boost") from None
        if boost is not None and ovr is not None:
            raise ControlsError("invalid:support_boost")   # one temporary change at a time
        out["support_boost"] = boost
    if schema == SCHEMA_V3:
        try:
            out["support_schedule"] = sb.validate_schedule(doc.get("support_schedule"))
        except sb.BudgetError:
            raise ControlsError("invalid:support_schedule") from None
    if stored:
        rev = doc.get("revision")
        if type(rev) is not int or rev < 1:
            raise ControlsError("invalid:revision")
        out["revision"] = rev
        out["saved_at"] = doc.get("saved_at")
        out["saved_via"] = doc.get("saved_via")
    return out


def _follow_v4(ft_in) -> dict:
    if not isinstance(ft_in, dict):
        raise ControlsError("invalid:follow_through")
    if set(ft_in) - (set(FOLLOW_DEFAULTS) | {"timings", CS.FIELD}):
        raise ControlsError("unknown_field")
    ft = dict(FOLLOW_DEFAULTS)
    for k, v in ft_in.items():
        if k == "timings":
            continue
        if k == "tone":
            if v not in TONES:
                raise ControlsError("invalid:follow_through")
        elif k == CS.FIELD:          # optional: kept only when given, so older files digest exactly as before
            if not CS.valid(v):
                raise ControlsError("invalid:check_in_style")
        elif type(v) is not bool:
            raise ControlsError("invalid:follow_through")
        ft[k] = v
    tm_in = ft_in.get("timings", {})
    if not isinstance(tm_in, dict) or set(tm_in) - set(TIMINGS_DEFAULT):
        raise ControlsError("invalid:follow_through")
    tm = dict(TIMINGS_DEFAULT)
    for k, v in tm_in.items():
        lo, hi, step = TIMINGS_BOUNDS[k]
        if type(v) is not int or not lo <= v <= hi or v % step:
            raise ControlsError("invalid:follow_through")
        tm[k] = v
    ft["timings"] = tm
    return ft


def _validate_v4(doc: dict, *, profile: str, stored: bool) -> dict:
    """``ruby-controls/v4``: every block explicit; refusals carry fixed codes (contract v4 section 3)."""
    if set(doc) - (V4_STORED_KEYS if stored else V4_INPUT_KEYS):
        raise ControlsError("unknown_field")
    if doc.get("profile") != profile:
        raise ControlsError("wrong_profile")
    if set(V4_INPUT_KEYS) - set(doc):
        raise ControlsError("invalid:schema")
    try:
        hrs = H.validate(doc["hours"])
    except H.HoursError as exc:
        raise ControlsError(exc.code) from None
    try:
        inten = I.validate(doc["intensity"], hrs)
    except I.IntensityError as exc:
        raise ControlsError(exc.code) from None
    ovr = doc["override"]
    if ovr is not None:
        if not isinstance(ovr, dict) or set(ovr) != {"level", "set_at", "expires_at"} or ovr["level"] not in I.LEVELS:
            raise ControlsError("invalid:override")
        s_at, e_at = _ts(ovr["set_at"], "override"), _ts(ovr["expires_at"], "override")
        if not (OVERRIDE_MIN <= to_utc(e_at) - to_utc(s_at) <= OVERRIDE_MAX):
            raise ControlsError("invalid:override")
        ovr = {"level": ovr["level"], "set_at": ovr["set_at"], "expires_at": ovr["expires_at"]}
    out = {"schema": SCHEMA_V4, "profile": profile, "intensity": inten, "override": ovr, "hours": hrs,
           "follow_through": _follow_v4(doc["follow_through"])}
    if stored:
        rev = doc.get("revision")
        if type(rev) is not int or rev < 1:
            raise ControlsError("invalid:revision")
        out["revision"] = rev
        out["saved_at"] = doc.get("saved_at")
        out["saved_via"] = doc.get("saved_via")
    return out


def _settings_part(norm: dict) -> dict:
    """v1 documents digest exactly as before S18; v2 adds ``support_boost``; v3 adds ``support_schedule``."""
    if norm.get("schema") == SCHEMA_V4:
        return {k: norm[k] for k in ("schema", "profile", "intensity", "override", "hours", "follow_through")}
    keys = ("schema", "profile", "support", "override", "dnd", "busy_suppression", "follow_through")
    keys += tuple(k for k in ("support_boost", "support_schedule") if k in norm)
    return {k: norm[k] for k in keys}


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
    if win_io.is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        raise ControlsError("unsafe_path")
    return d


def _read_file(path: Path):
    """-> parsed JSON or raises ControlsError(unsafe_path | too_large | unreadable); None when absent."""
    try:
        fd = win_io.open_file(path, os.O_RDONLY)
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
    fd = win_io.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        target = directory / name
        if win_io.is_link(target):
            raise ControlsError("unsafe_path")
        win_io.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    win_io.sync_dir(directory, nofollow=False)


class _Locked:
    """Exclusive, blocking: ``flock(LOCK_EX)`` on POSIX, ``LockFileEx`` on Windows (:mod:`ruby.win_io`)."""

    def __init__(self, directory: Path):
        self.path = directory / LOCK

    def __enter__(self):
        self.fd = win_io.open_file(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            win_io.lock(self.fd, exclusive=True, blocking=True)
        except BaseException:
            os.close(self.fd)
            raise
        return self

    def __exit__(self, *exc):
        try:
            win_io.unlock(self.fd)
        finally:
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


def _raw_schema(d: Path) -> str | None:
    try:
        raw = _read_file(d / SETTINGS)
    except ControlsError:
        return None
    return raw.get("schema") if isinstance(raw, dict) and isinstance(raw.get("schema"), str) else None


def _raw_style(d: Path) -> str | None:
    """The check-in style stored in the raw settings file (``None``: absent / unreadable)."""
    try:
        raw = _read_file(d / SETTINGS)
    except ControlsError:
        return None
    ft = raw.get("follow_through") if isinstance(raw, dict) else None
    v = ft.get(CS.FIELD) if isinstance(ft, dict) else None
    return v if CS.valid(v) else None


def read_revision(data: Path) -> int:
    d = _cdir(data, create=False)
    return 0 if d is None else _raw_revision(d)


def preview(data: Path, settings, now: datetime | None = None) -> dict:
    norm = validate(settings, profile=profile_of(data))
    now = now or datetime.now(timezone.utc)
    if norm["schema"] == SCHEMA_V4:
        return {"normalized": norm, "digest": digest(norm), "effects": _effects_v4(data, norm, now)}
    lv_c, lv_n = norm["support"]["checks"], norm["support"]["nudges"]
    effects = {"checks": CHECKS[lv_c], "nudges": NUDGES[lv_n], "checks_level": lv_c, "nudges_level": lv_n,
               "follow_through": norm["follow_through"], "dnd": norm["dnd"],
               "busy_suppression": norm["busy_suppression"], "override": norm["override"],
               "permissions_change": False}
    if CS.FIELD in norm["follow_through"]:   # check-in style: only when given (older preview bytes unchanged)
        effects["check_in_style"] = norm["follow_through"][CS.FIELD]
    if "support_boost" in norm:   # v2 only: v1 preview bytes are unchanged
        effects["support_budget"] = sb.preview(norm["support_boost"], base_level=lv_n, base_nudges=NUDGES[lv_n])
    if "support_schedule" in norm:   # v3 only: v1 / v2 preview bytes are unchanged
        effects["support_schedule"] = sb.preview_schedule(norm["support_schedule"], now, base_level=lv_n,
                                                          base_nudges=NUDGES[lv_n])
    return {"normalized": norm, "digest": digest(norm), "effects": effects}


def save(data: Path, settings, *, base_revision: int, now: datetime, digest: str | None = None,
         via: str = SAVED_VIA, allow_downgrade: bool = False) -> dict:
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    if type(base_revision) is not int or base_revision < 0:
        raise ControlsError("invalid:base_revision")
    if type(allow_downgrade) is not bool:
        raise ControlsError("invalid:allow_downgrade")
    norm = validate(settings, profile=profile_of(data))
    if norm["override"] is not None and to_utc(_ts(norm["override"]["expires_at"], "override")) <= to_utc(now):
        raise ControlsError("invalid:override")
    if norm["schema"] == SCHEMA_V4:
        if I.uses_above_close(I.from_v4(norm)) and digest is None:
            raise ControlsError("digest_required")   # anything above Close is committed only from a shown preview
        ovr = norm["override"]
        if ovr is not None and to_utc(_ts(ovr["set_at"], "override")) > to_utc(now) + sb.START_SKEW:
            raise ControlsError("invalid:override")  # a temporary level starts now, never in the future
        conflicts = config_conflicts(data, norm["hours"])
        if conflicts:
            raise ControlsError("invalid:hours_conflict", {"conflicts": conflicts})
    boost = norm.get("support_boost")
    if boost is not None:
        if digest is None:
            raise ControlsError("digest_required")   # a higher budget is committed only from a shown preview
        try:
            sb.check_save(boost, now)
        except sb.BudgetError:
            raise ControlsError("invalid:support_boost") from None
    if norm.get("support_schedule") is not None and digest is None:
        raise ControlsError("digest_required")       # daily Max hours are committed only from a shown preview
    dg = globals()["digest"](norm)
    if digest is not None and digest != dg:
        raise ControlsError("digest_mismatch")
    d = _cdir(data, create=True)
    with _Locked(d):
        cur = _raw_revision(d)
        if base_revision != cur:
            raise ControlsError("stale_revision", {"current_revision": cur})
        stored_schema = _raw_schema(d)
        if stored_schema in ALL_SCHEMAS and ALL_SCHEMAS.index(norm["schema"]) < ALL_SCHEMAS.index(stored_schema) \
                and not allow_downgrade:
            # review section 2 item 4 (design decision 2026-12-04): an older page never silently drops newer fields
            raise ControlsError("schema_downgrade", {"stored_schema": stored_schema})
        if _raw_style(d) is not None and CS.FIELD not in norm["follow_through"] and not allow_downgrade:
            # same rule as the schema guard: a page that does not know the check-in style never silently drops it
            raise ControlsError("field_drop", {"field": CS.FIELD})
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
    schedule: dict | None = None
    schedule_state: str = "none"
    # Controls v4 (one resolver for every schema; v1-v3 are upgraded in memory and resolved by the same code)
    v4: bool = False
    model: dict | None = None
    hours: dict = field(default_factory=H.legacy_hours)
    level: str = "current"
    level_source: str = "default"
    level_until: datetime | None = None
    max_on: bool = False
    off_now: bool = False
    # safety4 (audit3 F2): a stored ``ruby-controls/v4`` file that no longer validates (malformed, or its zone is not
    # in this host's tz database) -- or an unparseable file after a v4 acknowledgement -- names a zone Ruby cannot
    # use. Never the legacy New York clock: ticks, sends, plan grants, approvals and jobs fail closed until a valid
    # save repairs it. Absent and v1-v3 files keep the legacy behaviour (``False``).
    fail_closed: bool = False

    @property
    def checks(self) -> dict:
        if self.checks_level == I.MAX:
            return dict(I.MAX_CHECKS)          # v4 Max looks every 30 min (owner agreed 2026-12-04)
        return CHECKS[self.checks_level]      # a v2 / v3 support boost never changes the check cadence

    @property
    def one_off_active(self) -> bool:
        return self.boost is not None and self.boost_state == "active"

    @property
    def schedule_active(self) -> bool:
        return self.schedule is not None and self.schedule_state == "active"

    @property
    def boost_active(self) -> bool:
        """Max budget in force now (same caps from any source). v1-v3: the one-off boost or today's daily-hours
        window, decided by :func:`ruby.intensity.resolve` on the upgraded document (sameness-tested against the v3
        code); v4: the resolved level is ``max``."""
        return self.max_on

    @property
    def hours_open(self) -> bool:
        """TICK GATE: inside the day's hours and not in an ``off`` rule (never while :attr:`fail_closed`)."""
        if self.fail_closed:
            return False
        return H.is_open(self.hours, self.now) and not self.off_now

    @property
    def timings(self) -> dict:
        return dict(TIMINGS_DEFAULT, **(self.follow_through.get("timings") or {}))

    @property
    def max_until(self) -> datetime | None:
        """When the Max budget in force now ends (the later of the active boost / today's window end)."""
        if self.v4:
            return I.max_until(self.model, self.now, I.resolve(self.model, self.now, held=lambda: False,
                                                               stopped_at=lambda: None)) if self.max_on else None
        ends = []
        if self.one_off_active:
            ends.append(datetime.fromisoformat(self.boost["expires_at"]))
        if self.schedule_active:
            ends.append(sb.schedule_window(self.schedule, self.now)[1])
        return max(ends, key=to_utc) if ends else None

    @property
    def nudges(self) -> dict:
        return sb.clamp(sb.NUDGES) if self.boost_active else NUDGES[self.nudges_level]

    @property
    def dnd_enabled(self) -> bool:
        return bool(self.dnd.get("enabled"))

    @property
    def dnd_active(self) -> bool:
        if self.v4:
            return H.in_quiet_extra(self.hours, self.now)
        return in_dnd(self.dnd, self.now)

    def interval(self, band_name: str) -> int:
        return self.checks[band_name]

    @property
    def check_in_style(self) -> str:
        """Wording of Day Driver completion checks (``ruby.checkin_style``): absent key = ``CS.DEFAULT`` (adaptive);
        unusable settings = ``CS.FALLBACK`` (legacy quick replies)."""
        return CS.of_effective(self)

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
        if self.schedule is not None:   # only for a v3 file carrying daily Max hours
            out["support_schedule"] = {"state": self.schedule_state, "level": self.schedule["level"],
                                       "start": self.schedule["start"], "end": self.schedule["end"]}
        if self.v4:                     # v4 only: v1-v3 acknowledgements are unchanged
            until = self.max_until if self.max_on else self.level_until
            out.update(level=self.level, level_source=self.level_source, max_on=self.max_on, off_now=self.off_now,
                       hours_open=self.hours_open, hours=self.hours, timings=self.timings,
                       until=until.isoformat(timespec="seconds") if until else None)
        if self.fail_closed:            # stays visible (and sticky, see :func:`_fails_closed`) in the acknowledgement
            out["fail_closed"] = True
        return out


def effective(data: Path, now: datetime) -> Effective:
    """What the runtime uses now. Never raises: absent / v1-v3-invalid settings -> current behaviour; an invalid v4
    file (or zone this host cannot load) -> :attr:`Effective.fail_closed` (see :func:`_fails_closed`)."""
    eff = Effective(now=now, profile=profile_of(data))
    norm, state, code = read_settings(data)
    eff.source_state, eff.code = state, code
    if state != "ok":
        if state == "invalid":
            try:
                eff.revision = read_revision(data)
            except ControlsError:
                eff.revision = 0
            eff.fail_closed = _fails_closed(data)
        return eff
    eff.revision, eff.digest = norm["revision"], digest(norm)
    if norm["schema"] == SCHEMA_V4:
        return _effective_v4(eff, norm, data, now)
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
    if norm.get("support_schedule") is not None:
        eff.schedule = norm["support_schedule"]
        held = False
        if sb.schedule_state(eff.schedule, now, held=False, stopped_at=None, override_active=False) == "active":
            held = _held(data, now)      # HOLD / STOP are read only inside today's window
            stopped = _last_stop(data)
        else:
            stopped = None
        eff.schedule_state = sb.schedule_state(eff.schedule, now, held=held, stopped_at=stopped,
                                               override_active=eff.override_active)
    # P0.2 / P0.3: the same resolver as v4 decides Max and the levels; boost_state / schedule_state above stay the
    # display labels of v1-v3 (tests/test_controls_v4_sameness.py pins both to the v3 code over a week grid).
    model = I.upgrade(norm)
    res = I.resolve(model, now, held=lambda: _held(data, now), stopped_at=lambda: _last_stop(data))
    eff.model, eff.hours = model, model["hours"]
    eff.checks_level, eff.nudges_level = res.checks_level, res.nudges_level
    eff.level, eff.level_source, eff.level_until, eff.max_on = res.level, res.source, res.until, res.max_on
    return eff


def _effective_v4(eff: Effective, norm: dict, data: Path, now: datetime) -> Effective:
    model = I.from_v4(norm)
    eff.v4, eff.model, eff.hours = True, model, norm["hours"]
    eff.dnd = {"enabled": bool(norm["hours"]["quiet_extra"]), "timezone": norm["hours"]["timezone"],
               "weekday": None, "weekend": None}
    eff.busy_suppression, eff.follow_through = norm["hours"]["busy_suppression"], norm["follow_through"]
    if norm["override"] is not None:
        eff.override = norm["override"]
        if to_utc(now) < to_utc(datetime.fromisoformat(norm["override"]["expires_at"])):
            eff.override_active = True
        else:
            eff.override_expired = True
    res = I.resolve(model, now, held=lambda: _held(data, now), stopped_at=lambda: _last_stop(data))
    eff.checks_level, eff.nudges_level = res.checks_level, res.nudges_level
    eff.level, eff.level_source, eff.level_until = res.level, res.source, res.until
    eff.max_on, eff.off_now = res.max_on, res.off
    return eff


def _fails_closed(data: Path) -> bool:
    """Only positively identified legacy-only damage can use legacy defaults.

    An unreadable directory can hide both settings and the last acknowledgement.
    A newly saved zone can be damaged before the very first tick acknowledges it.
    Neither case is evidence that New York is the right clock.
    """
    try:
        d = _cdir(data, create=False)
        raw = None if d is None else _read_file(d / SETTINGS)
    except (ControlsError, OSError):
        return True
    if (not isinstance(raw, dict) or not isinstance(raw.get("schema"), str)
            or raw["schema"] not in ALL_SCHEMAS or raw["schema"] == SCHEMA_V4 or "hours" in raw):
        return True
    ack = read_effective(data)
    applied = ack.get("applied") if ack else None
    return isinstance(applied, dict) and ("hours" in applied or applied.get("fail_closed") is True)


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


def shape_of(eff: Effective | None) -> dict | None:
    """The day shape a runtime scope installs for ``eff``: v4 ``hours`` (its IANA zone and days) or ``None`` = the
    legacy America/New_York bands (v1-v3 files, no settings, invalid settings)."""
    return eff.hours if eff is not None and eff.v4 else None


@contextmanager
def zone_scope(data: Path, now: datetime):
    """W2 zones: run the ``with`` body on the user's day shape (``schedule.current_zone`` = the saved hours zone) and
    restore the previous shape on exit. For entry points outside the tick (standalone dream / digest / anticipate,
    status). Settings that cannot be read are the legacy clock, exactly as :func:`effective` reports them."""
    from . import schedule
    with schedule.scoped(shape_of(effective(data, now))):
        yield


@contextmanager
def conn_zone_scope(conn, now: datetime):
    """:func:`zone_scope` for the data dir owning ``conn`` (send boundary: ``caps`` / ``sender``). A connection whose
    data dir cannot be resolved (in-memory test stores) keeps the shape already in force."""
    from . import schedule
    try:
        data = _data_of(conn)
    except Exception:  # noqa: BLE001
        data = None
    if data is None:
        yield
        return
    with schedule.scoped(shape_of(effective(data, now))):
        yield


def settings_fail_closed(conn, now: datetime) -> bool:
    """safety4: ``True`` when the data dir owning ``conn`` has invalid v4 settings (:attr:`Effective.fail_closed`).
    Reply paths check it before any approval, grant or request; an unresolvable data dir keeps current behaviour."""
    eff, _ = for_conn(conn, now)
    return bool(eff is not None and eff.fail_closed)


def begin_tick(data: Path, now: datetime, tick_id: str | None) -> Effective:
    from . import schedule
    eff = effective(data, now)
    _CTX.update(data=str(Path(data)), eff=eff, busy_until=None, tick_id=tick_id)
    schedule.set_shape(shape_of(eff))
    try:
        acknowledge(data, eff, now=now, tick_id=tick_id)
    except (ControlsError, OSError):
        pass  # an unwritable acknowledgement never blocks the tick; the UI keeps showing "not loaded"
    return eff


def end_tick() -> None:
    from . import schedule
    _CTX.update(data=None, eff=None, busy_until=None)
    schedule.set_shape(None)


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
        elif eff.boost is not None or eff.schedule is not None or eff.v4:
            eff = effective(data, now)   # S18 / v3: expiry, window edges, STOP, HOLD act mid-tick; never cache them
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
    if not floor_open(eff, now):
        return "controls_off_hours"      # SEND FLOOR (decision 3): independent of the tick gate, fails closed
    if eff.dnd_active:
        return "controls_dnd"
    if eff.busy_suppression and busy is not None and to_utc(now) < to_utc(busy):
        return "controls_busy"
    if surface == "dayplan" and kind == "ping" and not eff.follow_through["transition_reminders"]:
        return "controls_transitions"
    return None


def floor_open(eff: Effective, now: datetime) -> bool:
    """The send-boundary floor: the user's hours (and ``off`` rules) checked by :func:`ruby.hours.floor_allows`,
    which shares no code with the tick gate. v1-v3 files: the legacy grid (every day 08:00-23:00 = the installed
    cron). Invalid v4 settings (:attr:`Effective.fail_closed`) or any failure -> closed."""
    if eff.fail_closed:
        return False
    try:
        h = eff.hours
        off = [r for r in ((eff.model or {}).get("intensity") or {}).get("schedule", ()) if r["level"] == I.OFF]
        return H.floor_allows(h, now, off_rules=off)
    except Exception:  # noqa: BLE001
        return False


def tick_gate(data: Path, now: datetime) -> bool:
    """TICK GATE (P1.4): ``False`` = this fire is outside the user's hours (or in an ``off`` rule) and must exit
    before taking the lease, opening the store or writing a tick row. Reads settings / HOLD / STOP only."""
    try:
        return effective(data, now).hours_open
    except Exception:  # noqa: BLE001 — unreadable settings mean installed behaviour: the legacy grid
        return H.is_open(H.legacy_hours(), now)


DREAM_MIN_GAP = timedelta(hours=2)


def dream_gate(data: Path, now: datetime) -> str | None:
    """Controls v4 (P1.4): the dream runs only in the gap between a day's end and the next start; it is skipped
    (``gap_too_short``) when that gap is shorter than :data:`DREAM_MIN_GAP`, and waits (``inside_hours``) while the
    user's hours are open. v1-v3 / no settings: ``None`` (unchanged; the dream window is already overnight)."""
    try:
        eff = effective(data, now)
    except Exception:  # noqa: BLE001
        return None
    if eff.fail_closed:
        return "settings_invalid"     # safety4: an unusable v4 zone never dreams on the legacy New York night
    if not eff.v4:
        return None
    if H.is_open(eff.hours, now):
        return "inside_hours"
    g = H.gap(eff.hours, now)
    if g is None:
        return None                   # no start within a week: the whole night is free
    if to_utc(g[1]) - to_utc(g[0]) < DREAM_MIN_GAP:
        return "gap_too_short"
    return None


def one_thing_window(ft: dict) -> timedelta:
    return timedelta(minutes=(ft.get("timings") or {}).get("one_thing_window_min", 180)) if ft else ONE_THING_WINDOW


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

def stop_today_end(data: Path, now: datetime) -> datetime:
    """Stop-for-today ends at the next day's start of hours (v4); v1-v3: the next local 04:00 (unchanged)."""
    from . import phone
    try:
        eff = effective(data, now)
        if eff.v4:
            nxt = H.next_start(eff.hours, now, next_day=True)
            if nxt is not None:
                return nxt
    except Exception:  # noqa: BLE001
        pass
    return phone.next_0400(now)


def _resume_revision_locked(data: Path) -> str:
    """Compare across child processes, not with the lock owner's process-local revision.

    Supported writers replace markers atomically. Bind the actual files as well as
    the parsed authority: two pauses can have identical bytes and second stamps.
    Directory times change for unrelated writes; use only stable IDs there.
    """
    from . import phone
    from .hands import authority

    def identity(path, *, directory=False):
        st = path.lstat()
        if not st.st_ino or not (win_io.is_dir_stat(st) if directory else
                                 win_io.is_reg_stat(st) and st.st_nlink == 1):
            raise ControlsError("resume_failed")
        key = (st.st_dev, st.st_ino, getattr(st, "st_birthtime_ns", None))
        return key if directory else (*key, st.st_ctime_ns, st.st_mtime_ns, st.st_size)

    def marker(name, read):
        try:
            instance = identity(data / name)
        except FileNotFoundError:
            return None
        value = read(data)
        if value is None:
            raise ControlsError("resume_failed")
        return instance, value

    state = (str(data.absolute()), identity(data, directory=True), identity(data / ".HOLD.lock"),
             marker(authority.HOLD, phone.read_hold), marker(authority.STOP, authority.read_stop))
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str, allow_nan=False).encode()).hexdigest()


def resume_revision(data: Path) -> str:
    try:
        with hold_lock.locked(data):
            return _resume_revision_locked(data)
    except Exception as exc:  # never return a path or marker on failed observation
        raise ControlsError("resume_failed") from exc


_DIRECT_RESUME = object()  # immediate, single-call controls; never a dashboard fallback


def control(data: Path, action: str, *, now: datetime, hours: int | None = None,
            resume_revision_expected=_DIRECT_RESUME) -> dict:
    """``pause_1h`` / ``stop_today`` = a user HOLD by ``ui`` (stop also writes the STOP epoch and voids open asks);
    ``resume`` lifts only a user (``ui`` / ``phone``) HOLD. Never overwrites or lifts a CLI / automatic HOLD. A lift
    that could not be finished is logged as ``failed`` and refused with ``resume_failed``; HOLD is then still on."""
    from . import phone, store
    if action not in CONTROL_ACTIONS_V4:
        raise ControlsError("invalid:action")
    if action == "pause":
        if type(hours) is not int or not PAUSE_HOURS[0] <= hours <= PAUSE_HOURS[1]:
            raise ControlsError("invalid:hours")
    elif hours is not None:
        raise ControlsError("invalid:hours")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    data = Path(data)
    source = {"chat_id": "ui", "message_id": "0", "user_id": "ui"}
    stop_id = expires = None
    if action == "resume":
        try:
            if resume_revision_expected is _DIRECT_RESUME:
                outcome = lift_user_hold(data, now=now)
            else:
                # Keep the same owner through the nested phone lift and unlink;
                # logging / opening the store must stay outside this lock.
                with hold_lock.locked(data):
                    if resume_revision_expected != _resume_revision_locked(data):
                        raise ControlsError("stale_revision")
                    outcome = lift_user_hold(data, now=now)
        except ControlsError as exc:
            if exc.code == "stale_revision":
                raise
            outcome = "failed"
        except Exception:  # noqa: BLE001 — a fixed code only, never a path or a marker
            outcome = "failed"
    else:
        expires = (now + timedelta(hours=1) if action == "pause_1h" else now + timedelta(hours=hours)
                   if action == "pause" else stop_today_end(data, now))
        with hold_lock.locked(data):
            ok = write_ui_hold(data, command=action, now=now, expires_at=expires)
            outcome = "hold_set" if ok else "hold_kept"
            if not ok:
                expires = None  # the requested deadline was not installed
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
    if outcome == "failed":
        raise ControlsError("resume_failed")
    return {"action": action, "outcome": outcome,
            "expires_at": expires.isoformat(timespec="seconds") if expires else None, "stop": bool(stop_id)}


UI_PAUSES = ("pause", "pause_1h")


def _kept_stop(prev, now: datetime) -> dict | None:
    """R6 (review R5 finding 3): the stronger user HOLD a Controls pause replaces, still in force at ``now``: a
    phone HOLD (stop / stop_today / pause) or a UI ``stop_today``; a UI pause passes on its own ``keeps``. ``None`` =
    nothing to keep (no HOLD, an expired one, or a plain UI pause without ``keeps``). The dream reads it
    (``dream.ui_pause``); while the pause is on, messaging is stopped as by any HOLD; R6 r2: when the pause runs out the
    tick puts the kept HOLD back (``phone.expire_hold``), so messaging stays stopped until that HOLD ends."""
    from .hands import authority
    if not isinstance(prev, dict):
        return None
    if "keeps" in prev or (prev.get("by") == "ui" and prev.get("command") in UI_PAUSES):
        # The tick may not have restored the underlying HOLD yet. Only its own expiry counts.
        try:
            return authority.retained_hold(prev, now)
        except ValueError as exc:
            raise ControlsError("invalid:keeps") from exc
    if prev.get("command") == "stop" and authority.parse_ts(prev.get("expires_at")) is not None:
        raise ControlsError("invalid:keeps")  # a dated indefinite stop cannot be safely wrapped
    if authority.phone_hold_expired(prev, now):
        return None
    return {"by": prev.get("by"), "command": prev.get("command"), "set_at": prev.get("set_at"),
            "expires_at": prev.get("expires_at"), "source": prev.get("source")}


def write_ui_hold(data: Path, *, command: str, now: datetime, expires_at: datetime | None) -> bool:
    from . import phone
    from .hands import authority
    with hold_lock.writing(data):
        prev = phone.read_hold(data)
        if prev == "other":
            return False
        doc = {"v": 1, "by": "ui", "command": command, "set_at": now.isoformat(timespec="seconds"),
               "expires_at": expires_at.isoformat(timespec="seconds") if expires_at else None,
               "source": {"chat_id": "ui", "message_id": "0", "user_id": "ui"}}
        if command == "stop_today":
            doc = phone.compose_timed_stop(prev, now, doc)
            if doc is None:
                return False
        elif command in UI_PAUSES:
            try:
                keep = _kept_stop(prev, now)
            except ControlsError:
                return False  # Do not replace a pause whose retained HOLD cannot be identified.
            if keep is not None:
                doc["keeps"] = keep
            if isinstance(prev, dict) and prev.get("by") == "ui" and prev.get("command") in UI_PAUSES:
                # The inner stop survives independently. Compare the outer UI clocks, not the effective end.
                outer = authority.parse_ts(prev.get("expires_at"))
                proposed = authority.parse_ts(doc["expires_at"])
                if outer is None or proposed is None or proposed < outer:
                    return False
                if not authority.outer_hold_expired(prev, now):
                    doc["since"] = prev.get("since") or prev.get("set_at")

        phone._write_user_hold(data, doc, now)
        return True


def lift_user_hold(data: Path, *, now: datetime | None = None) -> str:
    from . import phone
    return phone.lift_phone_hold(data, now=now)


# ---------- status (read-only, for the UI) ----------

def _hold(data: Path, now: datetime, *, effective_deadline=False) -> dict:
    """Raw outer marker by default; public status and scheduling use the effective deadline."""
    from . import phone
    h = phone.read_hold(data)
    if h is None:
        return {"held": False}
    if h == "other":
        return {"held": True, "by": "operator", "liftable_from_ui": False, "expires_at": None}
    return {"held": True, "by": h.get("by"), "command": h.get("command"), "liftable_from_ui": True,
            "expires_at": phone.effective_expiry(h, now) if effective_deadline else h.get("expires_at")}


def next_check(data: Path, now: datetime, conn=None) -> datetime | None:
    """Next local slot start (effective cadence) that is inside a band, outside DND and after any user HOLD expiry.
    ``None`` while an operator HOLD (no expiry) is on or nothing is found within 3 days. Each candidate is computed
    on the day shape (zone) in force at that candidate."""
    with zone_scope(data, now):
        return _next_check(data, now, conn, _hold(data, now, effective_deadline=True))


def _next_check(data: Path, now: datetime, conn, hold) -> datetime | None:
    from . import schedule, store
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
        h = shape_of(eff)
        band = schedule.band_in(t, h)
        if band is not None and not eff.dnd_active and eff.hours_open:
            slot = schedule.slot_in(t, eff.interval(band.name), h)
            if slot is not None and slot.start == t:
                ran = conn is not None and store.slot_ran(conn, slot.key)
                if not ran:
                    return t
        t = to_local(to_utc(t) + timedelta(minutes=30))
    return None


def _band_for(eff: Effective, t: datetime):
    from . import schedule
    prev = schedule.get_shape()
    schedule.set_shape(eff.hours if eff.v4 else None)
    try:
        return band_at(t)
    finally:
        schedule.set_shape(prev)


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
                                                                                           "lane_labels", "firewall"))} \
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
    if not path.exists() or win_io.is_link(path) or path.stat().st_size > 65536:
        return None
    return json.loads(path.read_text())


def status(data: Path, now: datetime) -> dict:
    with zone_scope(Path(data), now):        # W2 zones: day caps / next check / views on the user's zone
        return _status(Path(data), now)


def _status(data: Path, now: datetime) -> dict:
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
        hold = _hold(data, now, effective_deadline=True)
        nxt = _next_check_shaped(data, now, conn, eff_now, hold)
        behavior = _behavior(conn, data, now)
        model_health = _model_health(conn, now)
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
            "dnd_active": eff_now.dnd_active, "hold": hold, "counters": counters,
            "next_check": nxt.isoformat(timespec="seconds") if nxt else None, "permissions": _permissions(data),
            "support_budget": _support_view(eff_now), "behavior": behavior,
            # sustained model outage: always in v4; v1-v3 status bytes stay identical unless an outage is current
            **({"model_health": model_health} if eff_now.v4 or model_health.get("state") != "ok" else {}),
            "next_checkin": nc["at"] if nc["state"] == "scheduled" else None, "next_checkin_state": nc["state"],
            **({"v4": _v4_view(eff_now, now), "limits": limits_view(data, eff_now, now, counters),
                "place_list": _place_list(data, now)}   # R6 r5 (review R4 finding 4): place-only pass health
               if eff_now.v4 else {})}


def _model_health(conn, now: datetime) -> dict:
    """Sustained model-outage status (``ruby.outage.view``), read-only, fixed vocabulary only (no raw errors)."""
    from . import outage
    try:
        return outage.view(conn, now)
    except Exception:  # noqa: BLE001 — status never fails on this block
        return {"state": "unknown"}


def _place_list(data: Path, now: datetime) -> dict:
    """R6 r5 (review R4 finding 4), read-only: health of the place-only WORK calendar pass
    (``validate.place_list_health``: state ok / failing / never / unreadable, last success and failure, consecutive
    failures, counts; no place)."""
    from . import validate
    try:
        return validate.place_list_health(data, now)
    except Exception:  # noqa: BLE001 — status never fails on this block
        return {"state": "unknown"}


def limits_view(data: Path, eff: Effective, now: datetime, counters: dict) -> dict:
    """R6 (read-only, v4 status only): which limit applies right now and where it comes from. ``source`` ``controls`` =
    the Controls level in force governs every pilot send (day cap over the whole local day, its gap, its hourly cap);
    ``ramp`` = the legacy per-band ramp (no / invalid settings or the Installed level); every number is inside
    ``hard_ceiling``. ``global`` is the one send budget all surfaces share (``caps.global_used``)."""
    from . import caps, paths
    try:
        cfg = paths.load_config(data)
    except Exception:  # noqa: BLE001
        cfg = {}
    lim = caps.limits_for(eff, now, _band_for(eff, now), cfg.get("mode"), cfg.get("ramp"))
    lim.update(mode=cfg.get("mode"), hard_ceiling=dict(sb.HARD_CEILING),
               global_budget={"source": "controls" if caps.controls_authoritative(eff) else "installed",
                              "day_cap": counters.get("day_cap"), "hour_cap": counters.get("hour_cap"),
                              "reserve": max(0, caps.reserve_for(counters.get("day_cap"))
                                             - caps.urgent_for(counters.get("day_cap"), eff.max_on))
                              if caps.controls_authoritative(eff) else 0,
                              "counted_today": counters.get("counted_today"),
                              "counted_hour": counters.get("counted_hour")})
    return lim


def _v4_view(eff: Effective, now: datetime) -> dict:
    """Right now, in plain terms (v4 only): level, why, until when, hours today and the next start."""
    h = eff.hours
    w = H.window_instants(h, H.local(h, now).date())
    nxt = H.next_start(h, now)
    until = eff.max_until if eff.max_on else eff.level_until
    iso = lambda d: d.isoformat(timespec="seconds") if d else None  # noqa: E731
    return {"level": eff.level, "source": eff.level_source, "until": iso(until), "max_on": eff.max_on,
            "off_now": eff.off_now, "hours_open": eff.hours_open, "quiet_extra_now": eff.dnd_active,
            "timezone": h["timezone"], "today": {"start": iso(w[0]), "end": iso(w[1])} if w else None,
            "next_start": iso(nxt), "stop_today_until": iso(stop_today_end_for(eff, now)),
            "today_plan": I.summary(eff.model, H.local(h, now).date()),
            "checks": eff.checks, "nudges": eff.nudges, "timings": eff.timings}


def stop_today_end_for(eff: Effective, now: datetime) -> datetime | None:
    return H.next_start(eff.hours, now, next_day=True)


def _next_check_shaped(data, now, conn, eff, hold):
    from . import schedule
    prev = schedule.get_shape()
    schedule.set_shape(eff.hours if eff.v4 else None)
    try:
        return _next_check(data, now, conn, hold)
    finally:
        schedule.set_shape(prev)


def _support_view(eff: Effective) -> dict:
    """``state`` / ``expires_at`` describe the Max budget in force now: ``active`` (with its end) while the boost or
    today's daily window is on; otherwise the one-off boost's own state. ``schedule`` (v3 files only) adds the daily
    hours view: active now, until, today's window and the next start."""
    b = eff.boost
    active = eff.boost_active
    until = eff.max_until
    out = {"schema": sb.SCHEMA, "state": "active" if active else eff.boost_state, "saved": dict(b) if b else None,
           "effective": {"level": sb.LEVEL if active else eff.nudges_level, "nudges": eff.nudges,
                         "active": active},
           "expires_at": until.isoformat(timespec="seconds") if until else (b["expires_at"] if b else None),
           "restored_at": None if active else eff.boost_restored_at,
           "restores_to": {"nudges_level": eff.nudges_level, "nudges": NUDGES[eff.nudges_level]}
           if (b or eff.schedule) else None,
           "hard_ceiling": dict(sb.HARD_CEILING), "permissions_change": False, "quiet_override": False,
           "checks_change": False}
    if eff.schedule is not None:
        out["source"] = "boost" if eff.one_off_active else ("schedule" if eff.schedule_active else None)
        out["schedule"] = sb.schedule_view(eff.schedule, eff.schedule_state, eff.now)
    return out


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
    if contract not in (None, SCHEMA, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4):
        raise ControlsError("unknown_contract")
    if contract == SCHEMA_V4:
        return describe_v4()
    out = {"schema": SCHEMA, "contract_sha256": CONTRACT_SHA256, "presets": list(LEVELS), "dims": list(DIMS),
           "checks": CHECKS, "nudges": NUDGES, "envelope": ENVELOPE, "tones": list(TONES),
           "follow_defaults": FOLLOW_DEFAULTS, "dnd_default": DND_DEFAULT, "support_default": SUPPORT_DEFAULT,
           "override_minutes": {"min": 15, "max": 24 * 60}, "control_actions": list(CONTROL_ACTIONS),
           "bands_timezone": TZ_NAME}
    if contract == SCHEMA_V2:
        out.update(schema=SCHEMA_V2, contract_sha256=CONTRACT_V2_SHA256, schemas=list(SCHEMAS[:2]),
                   support_budget=sb.describe(), behavior_schema=sb.BEHAVIOR_SCHEMA)
    if contract == SCHEMA_V3:
        out.update(schema=SCHEMA_V3, contract_sha256=CONTRACT_V3_SHA256, schemas=list(SCHEMAS),
                   support_budget=sb.describe(), support_schedule=sb.describe_schedule(),
                   behavior_schema=sb.BEHAVIOR_SCHEMA)
    return out


def with_schedule(saved: dict | None, schedule: dict | None, now: datetime) -> dict:
    """Migration helper (install ``--set-schedule``): the saved settings (any schema; ``None`` = defaults) as a v3
    INPUT document carrying ``schedule``. Every other saved choice is kept; a one-off boost is carried only while it
    is still savable now (``sb.check_save``), else dropped (it already ended or was never valid to re-commit). The
    result still goes through :func:`preview` and :func:`save` (digest + base revision) like any UI save."""
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    base = {k: v for k, v in (saved or {}).items() if k in INPUT_KEYS | V3_KEYS}
    doc = {**base, "schema": SCHEMA_V3, "profile": (saved or {}).get("profile", "ruby"),
           "support_schedule": schedule}
    boost = base.get("support_boost")
    if boost is not None:
        try:
            sb.check_save(sb.validate(boost), now)
        except sb.BudgetError:
            boost = None
    doc["support_boost"] = boost
    if doc.get("override") is not None and boost is not None:
        doc["support_boost"] = None
    if doc.get("override") is not None and \
            to_utc(_ts(doc["override"]["expires_at"], "override")) <= to_utc(now):
        doc["override"] = None           # an ended override cannot be re-saved (save refuses it)
    return doc


# ---------- Controls v4 (contract docs/design/controls-contract-v4.md) ----------

# PLAN-R3 T8: what each level does besides its numbers, in plain words (``describe_v4()["level_does"]``). Text only:
# nothing reads it to decide. Sources: judge rules ruby/prompt.py (TEMPLATE_LEVELS, LEVEL_TEXT; quiet keeps the base
# rules), questions a day ruby/questions.py (LEVEL_DAILY_MAX), day suggestions ruby/judge_tick.py (_suggest), what is
# a reason to ask at Max ruby/wake.py (real_change). Doubtful settings decide with Quiet's rules (level_of).
# Spacing: ruby/judge_tick.py (JUDGE_SPACING, live only; practice mode is not spaced). Time-critical: ruby/wake.py.
_LIVE_SPACING = (" When Ruby is live, its own suggestions and questions are at least an hour apart unless an event "
                 "starts within the hour or it is time to leave.")
LEVEL_DOES = {
    "quiet": "Ruby's original rules: a message only when something is time-sensitive or needs a decision today. "
             "At most 1 question a day." + _LIVE_SPACING,
    "balanced": "A message when something clearly needs you soon. At most 1 question a day." + _LIVE_SPACING,
    "active": "Looks a few days ahead and sends a message when one would clearly help. At most 2 questions a day. "
              "May suggest a new day for a Todoist task while Todoist changes are at ask." + _LIVE_SPACING,
    "close": "Tries to move one open item forward on most checks. At most 3 questions a day. May suggest a new day "
             "for a Todoist task while Todoist changes are at ask." + _LIVE_SPACING,
    "max": "Looks for the most useful thing to ask about or offer whenever there is a real reason. At most 3 questions a "
           "day. May suggest a new day for a Todoist task while Todoist changes are at ask." + _LIVE_SPACING,
}

def level_table() -> dict:
    """Numbers behind each slider stop (all from Ruby; the page never hard-codes them)."""
    out = {}
    for lv in I.LEVELS:
        if lv == I.MAX:
            out[lv] = {"checks": dict(I.MAX_CHECKS), "nudges": sb.clamp(sb.NUDGES), "dayplan": dict(sb.DAYPLAN),
                       "follow_through": True}
        else:
            out[lv] = {"checks": CHECKS[lv], "nudges": NUDGES[lv], "follow_through": False}
    return out


def describe_v4() -> dict:
    """v3 description (so every older field keeps its meaning) plus the v4 model."""
    return {**describe(SCHEMA_V3), "schema": SCHEMA_V4, "contract_sha256": CONTRACT_V4_SHA256, "schemas": list(ALL_SCHEMAS),
            "levels": list(I.LEVELS), "default_levels": list(I.DEFAULT_LEVELS), "rule_levels": list(I.RULE_LEVELS),
            "strip_levels": list(I.STRIP_LEVELS), "level_table": level_table(), "current": {
                "checks": CHECKS["current"], "nudges": NUDGES["current"]},
            "hours_default": H.DEFAULT, "days": list(H.DAYS), "runtime_timezone": H.RUNTIME_TZ,
            "step_min": H.STEP_MIN, "min_open_min": H.MIN_OPEN_MIN, "max_quiet_extra": H.MAX_QUIET_EXTRA,
            "max_rules": I.MAX_RULES, "override_minutes": {"min": 15, "max": 24 * 60},
            "tones": list(TONES), "follow_defaults": FOLLOW_DEFAULTS, "timings_default": TIMINGS_DEFAULT,
            "timings_bounds": {k: list(v) for k, v in TIMINGS_BOUNDS.items()},
            "control_actions": list(CONTROL_ACTIONS_V4), "pause_hours": list(PAUSE_HOURS),
            "hard_ceiling": dict(sb.HARD_CEILING), "kind_limits": sb.KIND_LIMITS,
            "precedence": ["hours_floor", "stop_hold_pause", "hours_and_off", "quiet_extra_busy", "override",
                           "schedule", "default"],
            "behavior_schema": sb.BEHAVIOR_SCHEMA, "downgrade_guard": True,
            # optional follow_through.check_in_style (absent = default, adaptive); wording of completion checks only
            "check_in_styles": list(CHECK_IN_STYLES), "check_in_style_default": CS.DEFAULT,
            "level_does": dict(LEVEL_DOES)}   # PLAN-R3 T8: plain-language text per level (display only)


def config_conflicts(data: Path, hrs: dict) -> list:
    """P1.4: configured daily-message times must sit inside the new hours, or the save is refused (never clipped).
    Checks the rhythm slots (only when rhythm is on) and the digest time on every day that is open."""
    from datetime import date as _date
    from . import digest as _digest, rhythm as _rhythm
    out = []
    mon = _date(2026, 1, 5)                      # any Monday: day keys only
    try:
        rc = _rhythm.load_config(data)
    except Exception:  # noqa: BLE001 — an unreadable rhythm config is the runtime's problem, not this save's
        rc = None
    if rc and rc.get("mode") != "off":
        for slot, per in (rc.get("slots") or {}).items():
            for i, dk in enumerate(H.DAYS):
                v = (per or {}).get("weekend" if i >= 5 else "weekday")
                w = H.day_window(hrs, mon + timedelta(days=i))
                if v and w and not w[0] <= H.mins(v) < w[1]:
                    out.append(f"rhythm.{slot}.{dk}")
    try:
        dc = _digest.load_config(data) if (Path(data) / "digest.json").exists() else None   # configured only
    except Exception:  # noqa: BLE001
        dc = None
    if dc and dc.get("time"):
        for i, dk in enumerate(H.DAYS):
            w = H.day_window(hrs, mon + timedelta(days=i))
            if w and not w[0] <= H.mins(dc["time"]) < w[1]:
                out.append(f"digest.{dk}")
    return sorted(set(out))[:20]


def _effects_v4(data: Path, norm: dict, now: datetime) -> dict:
    model = I.from_v4(norm)
    loc = H.local(norm["hours"], now).date()
    week = {}
    for i in range(7):
        d = loc + timedelta(days=i)
        week[H.day_key(d)] = I.summary(model, d)
    first = I.resolve(model, now, held=lambda: False, stopped_at=lambda: None)
    out = {"level_table": level_table(), "hours": norm["hours"], "intensity": norm["intensity"],
           "override": norm["override"], "follow_through": norm["follow_through"], "week": week,
           "now": {"level": first.level, "source": first.source, "max_on": first.max_on,
                   "hours_open": H.is_open(norm["hours"], now) and not first.off},
           "above_close": I.uses_above_close(model), "digest_required": I.uses_above_close(model),
           "hard_ceiling": dict(sb.HARD_CEILING), "permissions_change": False,
           "conflicts": config_conflicts(data, norm["hours"]), "unchanged": list(sb.UNCHANGED_V4)}
    if CS.FIELD in norm["follow_through"]:   # check-in style: only when given (older preview bytes unchanged)
        out["check_in_style"] = norm["follow_through"][CS.FIELD]
    return out


def to_v4(saved: dict | None, now: datetime, *, hours_block: dict | None = None) -> dict:
    """Migration helper (installer ``--migrate-settings``): stored v1-v3 settings (``None`` = defaults) as a v4
    INPUT document with the SAME behaviour inside the hours: ``support`` -> default (+ custom), daily Max hours ->
    an every-day Max rule, a still-running boost -> a Max override (an ended one is dropped), an override as is,
    DND -> ``quiet_extra`` (only when its zone is Ruby's clock zone; otherwise refused: ``dnd_timezone_differs``).
    ``hours_block`` defaults to every day from the earliest rule start (else 08:00) to the latest rule end (else
    22:30). The result goes through :func:`preview` and :func:`save` (digest + base revision) like any page save."""
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    norm = saved if saved is not None else validate({"schema": SCHEMA, "profile": "ruby"}, profile="ruby")
    if norm.get("schema") == SCHEMA_V4:
        raise ControlsError("already_v4")
    model = I.upgrade(norm)
    rules = model["intensity"]["schedule"]
    if hours_block is None:
        st = min([r["start"] for r in rules] or [H.DEFAULT["days"]["mon"]["start"]])
        en = max([r["end"] for r in rules] or [H.DEFAULT["days"]["mon"]["end"]])
        hours_block = {"timezone": H.RUNTIME_TZ, "days": {d: {"start": st, "end": en} for d in H.DAYS},
                       "evening_from": H.DEFAULT["evening_from"], "quiet_extra": [],
                       "busy_suppression": norm["busy_suppression"]}
    dnd = norm["dnd"]
    if dnd.get("enabled"):
        if dnd["timezone"] != H.RUNTIME_TZ:
            raise ControlsError("dnd_timezone_differs")
        qx = []
        for key, days in (("weekday", list(H.WEEKDAY_KEYS)), ("weekend", list(H.WEEKEND_KEYS))):
            if dnd.get(key):
                qx.append({"days": days, "start": dnd[key]["start"], "end": dnd[key]["end"]})
        hours_block = {**hours_block, "quiet_extra": qx}
    ovr = model["override"]
    if ovr is not None and to_utc(_ts(ovr["expires_at"], "override")) <= to_utc(now):
        ovr = None                                 # an ended override / boost is dropped (save refuses it)
    if ovr is not None and ovr["level"] == I.MAX:
        try:
            sb.check_save({"level": "max", "set_at": ovr["set_at"], "expires_at": ovr["expires_at"]}, now)
        except sb.BudgetError:
            ovr = None
    return {"schema": SCHEMA_V4, "profile": norm.get("profile", "ruby"),
            "intensity": {"default": model["intensity"]["default"], "schedule": rules,
                          "custom": model["intensity"]["custom"]},
            "override": ovr, "hours": hours_block, "follow_through": dict(norm["follow_through"])}


def upgrade_view(data: Path, now: datetime) -> dict:
    """Controls v4 page support (``status {"contract": "ruby-controls/v4"}``): what :func:`to_v4` makes of the stored
    v1-v3 file, so the page shows and saves Ruby's own upgrade instead of re-deriving it (DND windows, a running
    override or boost). ``{}`` for a v4 file; ``v4_upgrade_refused`` carries the code when Ruby cannot upgrade the
    file here (invalid file, ``dnd_timezone_differs``): the page then refuses to save and points to the installer."""
    norm, state, code = read_settings(data)
    if state == "invalid":
        return {"v4_upgrade": None, "v4_upgrade_refused": code or "invalid"}
    if norm is not None and norm.get("schema") == SCHEMA_V4:
        return {}
    try:
        return {"v4_upgrade": to_v4(norm, now), "v4_upgrade_refused": None}
    except ControlsError as exc:
        return {"v4_upgrade": None, "v4_upgrade_refused": exc.code}


def acceptance_view(data: Path, now: datetime) -> dict:
    """Phase A (``status {"contract": "ruby-controls/v4"}`` only): the read-only acceptance summary
    (``ruby.outcomes.summary``, schema ``ruby-acceptance/v1``: counts per derived outcome over the last 7 days, a rate
    only from 10 closed nudges). The store is opened read-only and never created or migrated; any problem is a fixed
    code (``{"ok": false, "code": ...}``), never a trace, and never breaks ``status``."""
    import sqlite3
    from . import outcomes, store
    from .stable_read import ReadRefused, stable_read
    try:
        # A plain read-only SQLite open can still create WAL/SHM on an idle
        # store. Share the Ideas reader: immutable only for a stable sidecar-free
        # store, otherwise require the confined observer or refuse the read.
        with stable_read(data) as conn:
            if conn is None:
                return {"acceptance": {"ok": False, "code": "no_store"}}
            if conn.execute("PRAGMA user_version").fetchone()[0] != store.SCHEMA_VERSION:
                return {"acceptance": {"ok": False, "code": "store_schema"}}
            return {"acceptance": {"ok": True, **outcomes.summary(conn, now)}}
    except (sqlite3.Error, OSError, ReadRefused):
        return {"acceptance": {"ok": False, "code": "store_unreadable"}}