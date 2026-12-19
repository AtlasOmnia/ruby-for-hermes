"""Read-only discovery and explicit changes to the existing collector settings.

No host tools, bridge calls, permission probes or arbitrary app paths here.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from . import provider_setup as ps
from .collectors import almanac, config
from .missions import permissions

SOURCES = ("calendar", "reminders", "travel")
LIMIT = config.MAX_SETTINGS
HOLD = "reminders-disconnected"


def availability():
    if sys.platform != "darwin":
        return "unsupported"
    try:
        app = almanac.app_path()
        return "detected" if app else "absent"
    except (OSError, RuntimeError):
        return "unavailable"


def _read(data):
    path = data / config.FILE_NAME
    ps._check_workspace(data)
    permissions.check_file(path, private=False)
    raw = ps._read_plain(path, LIMIT, "invalid_settings")
    doc = config.decode(raw) if raw is not None else {"schema": config.SCHEMA}
    cfg = config.parse(doc)
    held = {name for name in ("reminders", "todoist") if permissions.check_file(data / (name + "-disconnected"))}
    digest = hashlib.sha256(json.dumps(sorted(held)).encode() + (raw or b""))
    return doc, cfg, held, digest.hexdigest()


def _view(doc, cfg, held, revision, tasks):
    custom = any(cfg["almanac"].get(k) is not None for k in ("app", "bridge_dir", "json_dir"))
    status = "custom" if custom else availability()
    blocked = None if status == "detected" else "unavailable"
    if doc.get("firewall", {}).get("environment", "production") != "production":
        blocked = "demo"
    blocks = dict.fromkeys(SOURCES, blocked)
    active = {s: config.enabled(cfg, s) for s in SOURCES}
    if cfg.get("calendar", {}).get("provider") == "hermes":
        active["calendar"] = False
        blocks["calendar"] = "calendar_conflict"
    if "reminders" in held:
        active["reminders"] = False
    if tasks or (config.enabled(cfg, "todoist") and "todoist" not in held):
        blocks["reminders"] = "tasks_conflict"
    if not active["calendar"]:
        blocks["travel"] = "needs_calendar"
        if active["travel"]:
            # A dormant travel setup must not start merely by connecting Calendar.
            blocks["calendar"] = blocks["calendar"] or "legacy_travel"
    if "travel" in cfg and cfg["travel"]["osrm"].get("enabled") is not False:
        blocks["travel"] = "legacy_travel"
    return {"availability": status, "revision": revision,
            "sources": {s: {"enabled": active[s], "block": blocks[s]} for s in SOURCES}}


def inspect(data, tasks):
    try:
        return _view(*_read(Path(data)), tasks or ps.ticktick_present(data))
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError, permissions.UnsafeStorage):
        return {"availability": "unavailable", "revision": None,
                "sources": {s: {"enabled": False, "block": "settings_invalid"} for s in SOURCES}}


def resume_collector(data, source):
    """Explicitly release only one previously configured manual task reader."""
    if source not in ("todoist", "reminders"):
        raise ps.SetupError("unknown_source")
    data = Path(data)
    with ps._Locked(data):
        try:
            _, cfg, held, _ = _read(data)
            if source not in held or not config.enabled(cfg, source):
                raise ps.SetupError("nothing_to_change")
            other = "reminders" if source == "todoist" else "todoist"
            if ps.ticktick_present(data) or "tasks" in ps.load(data) or (config.enabled(cfg, other) and other not in held):
                raise ps.SetupError("tasks_conflict")
            (data / (source + "-disconnected")).unlink()
            ps.win_io.sync_dir(data, nofollow=True)
        except ps.SetupError:
            raise
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError, permissions.UnsafeStorage):
            raise ps.SetupError("collector_settings_invalid") from None


def change(data, source, enabled, expected):
    if source not in SOURCES or type(enabled) is not bool:
        raise ps.SetupError("invalid_settings")
    data = Path(data)
    with ps._Locked(data):
        try:
            doc, cfg, held, revision = _read(data)
            view = _view(doc, cfg, held, revision, "tasks" in ps.load(data) or ps.ticktick_present(data))
            row = view["sources"][source]
            if view != expected or row["enabled"] == enabled or (enabled and row["block"]):
                raise ps.SetupError("stale_intent")
            section = doc.setdefault(source, {})
            section["enabled"] = enabled
            if source == "travel" and enabled:
                section.setdefault("osrm", {})["enabled"] = False
            if source == "calendar" and not enabled and config.enabled(cfg, "travel"):
                doc["travel"]["enabled"] = False
            config.parse(doc)
            body = (json.dumps(doc, indent=2, allow_nan=False) + "\n").encode()
            if len(body) > LIMIT or _read(data)[3] != revision:
                raise ps.SetupError("stale_intent")
            ps._write_bytes(data, config.FILE_NAME, body)
            if source == "reminders" and enabled and "reminders" in held:
                # Only this explicit opt-in releases the hold; Todoist was checked off above.
                (data / HOLD).unlink()
                ps.win_io.sync_dir(data, nofollow=True)
        except ps.SetupError:
            raise
        except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError, permissions.UnsafeStorage):
            raise ps.SetupError("invalid_settings") from None
