"""Collector config ``collectors.json`` (in the Ruby data dir), schema ``ruby-collectors/v1``.

Generic: no calendar/account/project names, coordinates or paths are defaulted. A source section that is
absent (or ``"enabled": false``) is not collected. Unmapped calendars/projects/lists/accounts fall to the
strictest lane (``work``) unless ``unmapped_lane`` says otherwise. Until R6 that made a missing mapping only *more*
restricted (WORK texts were pointer-only). Since R6 (owner, 2026-12-04, confirmed 2026-12-05) WORK-lane texts may be
worded plainly, content and names included, so an unmapped source's records can appear in texts like any WORK record
(iMessage only); the WORK lane still means: no questions, no proposed actions, no Telegram fallback.
See ``config/collectors.example.json``.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit

from .. import planning_firewall as firewall
from .base import IGNORE, LANES, STRICT_LANE

LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &-]{0,23}$")  # = ruby.validate.LABEL_RE (S13 lane_labels seam)

SCHEMA = "ruby-collectors/v1"
FILE_NAME = "collectors.json"
SOURCES = ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")
APPLE_READERS = ("builtin", "almanac")   # ``builtin`` = ruby.collectors.apple_events (macOS, no extra app)

DEFAULT_TIMEOUTS = {"default": 20, "calendar": 35, "travel": 30, "todoist": 20, "reminders": 35, "weather": 20,
                    "bills": 5, "mail": 10, "notes_obsidian": 10, "notes_apple": 30, "notes_notion": 45,
                    "notes_evernote": 45, "notes_keep": 10, "notes_keepworkspace": 30}
# ``notes.<kind>`` -> snapshot source. Issue #40: notion / evernote / keep follow the notes contract
# (``collectors.notes_contract``); so does any other kind whose section says ``"contract": "ruby-notes/v1"``.
NOTES_KINDS = {"obsidian": "notes_obsidian", "apple": "notes_apple", "notion": "notes_notion",
               "evernote": "notes_evernote", "keep": "notes_keep", "keepworkspace": "notes_keepworkspace"}
NOTES_CONTRACT = "ruby-notes/v1"            # = notes_contract.CONTRACT (kept literal: Controls runs this file alone)
NOTES_KIND_RE = re.compile(r"[a-z][a-z0-9]{1,23}", re.ASCII)            # = notes_contract.KIND_RE
NOTES_SOURCE_RE = re.compile(r"notes_[a-z][a-z0-9]{1,23}", re.ASCII)    # = notes_contract.SOURCE_RE
NOTES_MCP = ("notes_notion", "notes_evernote")
NOTES_NOT_POSSIBLE = {
    "onenote": "notes.onenote: OneNote cannot be connected: Microsoft offers no OneNote connection Hermes can use "
               "(see docs/NOTES.md). Export the notebooks to Markdown and read that folder instead.",
}

DEFAULTS = {
    "calendar": {"lanes": {}, "accounts": {}, "unmapped_lane": STRICT_LANE, "horizon_h": 24, "limit": 300},
    "travel": {"budget_s": 25, "max_events": 8,
               "osrm": {"enabled": True, "lanes": ["personal", "business"], "home_coords": None, "coord_decimals": 2,
                        "mode": "driving"}},
    "todoist": {"projects": {}, "unmapped_lane": STRICT_LANE, "horizon_h": 48, "env_var": "TODOIST_API_KEY",
                "limit": 100},
    "reminders": {"lists": {}, "unmapped_lane": STRICT_LANE, "horizon_h": 48, "limit": 100},
    "weather": {"lat": None, "lon": None, "hours": 24, "block_h": 3},
    "bills": {"path": None, "horizon_days": 7, "overdue_days": 14, "limit": 50},
    "mail": {"accounts": {}, "unmapped_lane": STRICT_LANE, "since_h": 24, "limit": 200,
             "bodies": {"enabled": True, "per_message_chars": 2000, "total_chars": 20000, "max_messages": 50}},
    # Notes (S7). Configured as ``notes: {obsidian: {...}, apple: {...}}``; parsed into flat per-source sections.
    # Ticks read ``since_h`` within the tick timeout (``timeouts_s``); the twice-daily learned-profile scan (S9) reads
    # ``scan_since_h`` (30 days) with its own ``scan_limit`` / ``scan_total_chars`` and a larger ``scan_timeout_s``.
    "notes_obsidian": {"vault": None, "folders": {}, "unmapped_lane": STRICT_LANE, "exclude": [".obsidian/*", ".trash/*"],
                       "since_h": 24, "recent": 10, "limit": 50, "per_note_chars": 1500, "total_chars": 12000,
                       "max_file_bytes": 512000, "scan_since_h": 720, "scan_limit": 200, "scan_total_chars": 120000,
                       "scan_timeout_s": 30},
    "notes_apple": {"folders": {}, "unmapped_lane": STRICT_LANE, "exclude_folders": ["Recently Deleted"],
                    "since_h": 24, "recent": 10, "limit": 50, "per_note_chars": 1500, "total_chars": 12000,
                    "scan_since_h": 720, "scan_limit": 200, "scan_total_chars": 120000, "scan_timeout_s": 150},
    # Issue #40: every contract app (``notes_<kind>``) starts from these; the tick reads them, the learned-profile
    # scan does not.
    "notes_app": {"folders": {}, "unmapped_lane": STRICT_LANE, "since_h": 24, "recent": 10, "limit": 50,
                  "per_note_chars": 1500, "total_chars": 12000},
}
DEFAULTS["notes_notion"] = {**DEFAULTS["notes_app"], "server": None, "limit": 20}
DEFAULTS["notes_evernote"] = {**DEFAULTS["notes_app"], "server": None, "limit": 20}
DEFAULTS["notes_keep"] = {**DEFAULTS["notes_app"], "export_dir": None, "max_file_bytes": 512000}
# review revA1 F2: Google Keep for Workspace accounts, live (``collectors.notes_keep_workspace``). Only the path of the
# administrator's service-account key and the one mailbox to read; never the key itself.
DEFAULTS["notes_keepworkspace"] = {**DEFAULTS["notes_app"], "key_file": None, "mailbox": None}
NOTES_APP_KEYS = {"notes_notion": ("server",), "notes_evernote": ("server",), "notes_keep": ("export_dir",
                                                                                            "max_file_bytes"),
                  "notes_keepworkspace": ("key_file", "mailbox")}
NOTES_MAILBOX_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+", re.ASCII)
NOTES_MCP_LIMIT = 25        # each picked Notion page / Evernote note is one more read
NOTES_INTS = ("recent", "limit", "per_note_chars", "total_chars", "max_file_bytes", "scan_limit", "scan_total_chars")
MAPPING_KEYS = {"calendar": ("lanes", "accounts"), "todoist": ("projects",), "reminders": ("lists",),
                "mail": ("accounts",), "notes_obsidian": ("folders",), "notes_apple": ("folders",)}


def is_notes_source(source) -> bool:
    return isinstance(source, str) and NOTES_SOURCE_RE.fullmatch(source) is not None


class ConfigError(ValueError):
    pass


# ``mail.wider`` (issue #28, ``mail_wider``). Checked here because Controls runs this file without the mail readers.
WIDER_DEFAULTS = {"enabled": False, "days": 30, "limit": 15, "spam_folders": [], "skip_folders": []}
WIDER_BOUNDS = {"days": (1, 90), "limit": (1, 50)}


def parse_wider(given) -> dict:
    if not isinstance(given, dict):
        raise ConfigError("mail.wider must be an object")
    given = {k: v for k, v in given.items() if not str(k).startswith("_")}
    if set(given) - set(WIDER_DEFAULTS):
        raise ConfigError(f"mail.wider: only {sorted(WIDER_DEFAULTS)} are allowed")
    out = {**WIDER_DEFAULTS, **given}
    if type(out["enabled"]) is not bool:
        raise ConfigError("mail.wider.enabled must be true or false")
    for key, (lo, hi) in WIDER_BOUNDS.items():
        if type(out[key]) is not int or not lo <= out[key] <= hi:
            raise ConfigError(f"mail.wider.{key} must be a whole number from {lo} to {hi}")
    for key in ("spam_folders", "skip_folders"):
        if not isinstance(out[key], list) or not all(isinstance(x, str) and x.strip() for x in out[key]):
            raise ConfigError(f"mail.wider.{key} must be a list of folder names")
    return out


def _absolute_path(key: str, value) -> str:
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ConfigError(f"{key} must be an absolute path")
    return value


def _loopback_url(key: str, value, *, trailing_slash: bool = False) -> str:
    message = f"{key} must be an absolute loopback http(s) URL"
    if (not isinstance(value, str) or not value or value != value.strip() or "\\" in value
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ConfigError(message)
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # Validate port syntax and range.
    except ValueError as exc:
        raise ConfigError(message) from exc
    if (parts.scheme.lower() not in ("http", "https") or not parts.netloc or host is None
            or host.casefold() not in ("127.0.0.1", "::1", "localhost")
            or parts.username is not None or parts.password is not None or parts.query or parts.fragment):
        raise ConfigError(message)
    if trailing_slash:
        return value.rstrip("/") + "/"
    return value


def _merge(default: dict, given: dict) -> dict:
    out = copy.deepcopy(default)
    for k, v in given.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("lanes", "accounts", "projects",
                                                                                "lists", "folders"):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _check_connector(source, given, cfg):
    if not {'provider', 'account', 'connector_lane'}.intersection(given):
        return
    window = {'calendar': 'horizon_h', 'mail': 'since_h', 'todoist': 'horizon_h'}
    if source not in window or given.get('provider') != 'hermes':
        raise ConfigError(f'{source}: invalid connector provider')
    allowed = {'provider', 'account', 'connector_lane', 'enabled', window[source]}
    if source != 'todoist':
        allowed.add('limit')
    if any(k not in allowed and not k.startswith('_') for k in given):
        raise ConfigError(f'{source}: incompatible connector options')
    account = given.get('account')
    if not isinstance(account, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,31}', account):
        raise ConfigError(f'{source}: explicit connector account alias required')
    if given.get('connector_lane') not in LANES:
        raise ConfigError(f'{source}: connector_lane must be personal, business or work')
    if type(given.get('enabled', True)) is not bool:
        raise ConfigError(f'{source}: enabled must be true or false')
    for key, maximum in ((window[source], 168), ('limit', 500)):
        if key in given and (type(given[key]) is not int or not 1 <= given[key] <= maximum):
            raise ConfigError(f'{source}: invalid {key}')
    seconds = cfg['timeouts_s'].get(source, cfg['timeouts_s']['default'])
    if isinstance(seconds, bool) or not 1 <= seconds <= 120:
        raise ConfigError(f'{source}: connector timeout outside 1-120 seconds')


def parse(doc) -> dict:
    if not isinstance(doc, dict):
        raise ConfigError("collectors config must be an object")
    if doc.get("schema", SCHEMA) != SCHEMA:
        raise ConfigError(f"schema must be {SCHEMA}")
    cfg: dict = {"schema": SCHEMA}
    timeouts = doc.get("timeouts_s", {})
    if not isinstance(timeouts, dict) or not all(_is_num(v) and v > 0 for v in timeouts.values()):
        raise ConfigError("timeouts_s must map source -> positive seconds")
    cfg["timeouts_s"] = {**DEFAULT_TIMEOUTS, **timeouts}
    alm = doc.get("almanac", {})
    if not isinstance(alm, dict):
        raise ConfigError("almanac must be an object")
    if "command" in alm:
        raise ConfigError("almanac.command is not supported; use almanac.json_dir")
    cfg["almanac"] = {"app": alm.get("app"), "bridge_dir": alm.get("bridge_dir")}
    if "json_dir" in alm:
        cfg["almanac"]["json_dir"] = _absolute_path("almanac.json_dir", alm["json_dir"])
    if "apple_reader" in doc:   # issue #39: who reads Apple Calendar and Reminders; absent = Almanac, as before
        if doc["apple_reader"] not in APPLE_READERS:
            raise ConfigError(f"apple_reader must be one of {list(APPLE_READERS)}")
        cfg["apple_reader"] = doc["apple_reader"]
    labels = doc.get("lane_labels", {})
    if not isinstance(labels, dict) or set(labels) - {"work"}:
        raise ConfigError("lane_labels must be an object with only pointer lanes (work)")
    for lane, label in labels.items():
        if not isinstance(label, str) or not LABEL_RE.match(label):
            raise ConfigError(f"lane_labels.{lane} must be 1-24 letters, digits, spaces, '&' or '-'")
    cfg["lane_labels"] = dict(labels)
    sections = {s: doc[s] for s in SOURCES if s in doc}
    if "notes" in doc:
        nd = doc["notes"]
        if not isinstance(nd, dict):
            raise ConfigError("notes must be an object")
        for kind, message in NOTES_NOT_POSSIBLE.items():
            if kind in nd:
                raise ConfigError(message)
        contract = {k for k, v in nd.items() if k not in NOTES_KINDS and isinstance(v, dict)
                    and v.get("contract") == NOTES_CONTRACT and NOTES_KIND_RE.fullmatch(k)}
        unknown = {k for k in nd if not k.startswith("_")} - set(NOTES_KINDS) - contract - {"enabled"}
        if unknown:
            raise ConfigError(f"notes: unknown kinds {sorted(unknown)} (expected {sorted(NOTES_KINDS)})")
        for kind in [*NOTES_KINDS, *sorted(contract)]:
            if kind in nd and nd.get("enabled", True) is not False:
                sections[NOTES_KINDS.get(kind, f"notes_{kind}")] = nd[kind]
    for source, given in sections.items():
        if not isinstance(given, dict):
            raise ConfigError(f"{source} must be an object")
        _check_connector(source, given, cfg)
        sec = _merge(DEFAULTS.get(source) or DEFAULTS["notes_app"],
                     {k: v for k, v in given.items() if not k.startswith("_")})
        if source == "todoist" and "base_url" in given:
            sec["base_url"] = _loopback_url("todoist.base_url", given["base_url"], trailing_slash=True)
        if source == "weather" and "base_url" in given:
            sec["base_url"] = _loopback_url("weather.base_url", given["base_url"])
        if source == "mail":
            for key in ("mail_home", "accounts_db"):
                if key in given:
                    sec[key] = _absolute_path(f"mail.{key}", given[key])
            if "wider" in given:   # issue #28: opt-in; no key at all unless the owner wrote one
                sec["wider"] = parse_wider(given["wider"])
        for key in MAPPING_KEYS.get(source, ("folders",) if is_notes_source(source) else ()):
            mapping = sec.get(key)
            if not isinstance(mapping, dict):
                raise ConfigError(f"{source}.{key} must be an object")
            bad = {k: v for k, v in mapping.items() if v not in (*LANES, IGNORE)}
            if bad:
                raise ConfigError(f"{source}.{key}: lanes must be one of {LANES + (IGNORE,)}")
        if "unmapped_lane" in sec and sec["unmapped_lane"] not in (*LANES, IGNORE):
            raise ConfigError(f"{source}.unmapped_lane must be one of {LANES + (IGNORE,)}")
        if source == "travel":
            osrm = sec["osrm"]
            if not isinstance(osrm, dict) or type(osrm.get("enabled")) is not bool:
                raise ConfigError("travel.osrm must be an object with a boolean enabled flag")
            lanes = osrm.get("lanes")
            if not isinstance(lanes, list) or any(lane not in ("personal", "business") for lane in lanes):
                raise ConfigError("travel.osrm.lanes must list only personal or business")
            hc = osrm.get("home_coords")
            if hc is not None and not (isinstance(hc, dict) and _is_num(hc.get("lat")) and _is_num(hc.get("lon"))):
                raise ConfigError("travel.osrm.home_coords must be {lat, lon} or null")
        if is_notes_source(source):
            _check_notes(source, sec)
        if source == "weather":
            if sec.get("temperature_unit", "fahrenheit") not in ("celsius", "fahrenheit"):
                raise ConfigError("weather.temperature_unit must be celsius or fahrenheit")
            for k in ("lat", "lon"):
                if sec[k] is not None and not _is_num(sec[k]):
                    raise ConfigError(f"weather.{k} must be a number or null")
        cfg[source] = sec
    if (cfg.get('calendar', {}).get('provider') == 'hermes' and enabled(cfg, 'calendar')
            and (enabled(cfg, 'travel') or 'json_dir' in cfg['almanac'])):
        raise ConfigError('Google Calendar cannot be combined with travel or calendar fixtures')
    if "firewall" in doc:  # planning firewall: stamp each enabled section; strict refusals fail the whole config
        try:
            firewall.apply(cfg, doc["firewall"], list(sections))
        except firewall.FirewallError as exc:
            raise ConfigError(str(exc)) from exc
    return cfg


def _check_notes(source: str, sec: dict) -> None:
    for k in ("since_h", "scan_since_h"):
        if k in sec and (not _is_num(sec[k]) or sec[k] <= 0):
            raise ConfigError(f"{source}.{k} must be a positive number")
    for k in NOTES_INTS:
        if k in sec and (isinstance(sec[k], bool) or not isinstance(sec[k], int) or sec[k] < 0):
            raise ConfigError(f"{source}.{k} must be a non-negative integer")
    for k in ("exclude", "exclude_folders"):
        if k in sec and not (isinstance(sec[k], list) and all(isinstance(x, str) for x in sec[k])):
            raise ConfigError(f"{source}.{k} must be a list of strings")
    if source == "notes_obsidian" and sec.get("enabled", True) is not False:
        if not isinstance(sec.get("vault"), str) or not sec["vault"].strip():
            raise ConfigError("notes.obsidian.vault must be the vault root path")
    for k in ("timeout_s", "scan_timeout_s"):
        if k in sec and (not _is_num(sec[k]) or sec[k] <= 0):
            raise ConfigError(f"{source}.{k} must be positive seconds")
    if source in ("notes_obsidian", "notes_apple"):
        return
    _check_notes_app(source, sec)


def _check_notes_app(source: str, sec: dict) -> None:
    """Issue #40: the contract apps' own keys. Nothing here is a password or a token: sign-ins stay in Hermes."""
    name = "notes." + source.removeprefix("notes_")
    if type(sec.get("enabled", True)) is not bool:
        raise ConfigError(f"{name}.enabled must be true or false")
    allowed = set(DEFAULTS["notes_app"]) | {"enabled", "timeout_s", *NOTES_APP_KEYS.get(source, ())}
    if source not in NOTES_KINDS.values():
        allowed |= {"contract", "options"}
        if not isinstance(sec.get("options", {}), dict):
            raise ConfigError(f"{name}.options must be an object")
    extra = set(sec) - allowed
    if extra:
        raise ConfigError(f"{name}: unknown settings {sorted(extra)}")
    if source in NOTES_MCP:
        if sec.get("limit", 0) > NOTES_MCP_LIMIT:
            raise ConfigError(f"{name}.limit must be at most {NOTES_MCP_LIMIT}")
        server = sec.get("server")
        if sec.get("enabled", True) and (not isinstance(server, str)
                                         or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", server)):
            raise ConfigError(f"{name}.server must name the Hermes MCP server (letters, digits, - or _)")
    if source == "notes_keep" and sec.get("enabled", True):
        _absolute_path(f"{name}.export_dir", sec.get("export_dir"))
    if source == "notes_keepworkspace" and sec.get("enabled", True):
        _absolute_path(f"{name}.key_file", sec.get("key_file"))
        if not isinstance(sec.get("mailbox"), str) or not NOTES_MAILBOX_RE.fullmatch(sec["mailbox"]):
            raise ConfigError(f"{name}.mailbox must be one Google Workspace email address")


def _is_num(v) -> bool:
    try:
        return type(v) in (int, float) and math.isfinite(v)
    except OverflowError:
        return False


def path(data_dir: Path) -> Path:
    return data_dir / FILE_NAME


MAX_SETTINGS = 262144


def decode(raw: bytes) -> dict:
    """Choices and scheduled reads must agree on what constitutes a valid document."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ConfigError("duplicate collector setting")
        return obj

    def invalid(_):
        raise ConfigError("non-finite collector setting")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ConfigError("non-finite collector setting")
        return number

    if len(raw) > MAX_SETTINGS:
        raise ConfigError("collector settings too large")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid,
                         parse_float=finite_float)
    except (ValueError, RecursionError) as exc:
        raise ConfigError("collectors.json unreadable") from exc
    if not isinstance(doc, dict):
        raise ConfigError("collector settings must be an object")
    for name in ("calendar", "reminders", "travel", "todoist"):
        if isinstance(doc.get(name), dict) and type(doc[name].get("enabled", False)) is not bool:
            raise ConfigError("invalid collector flag")
    return doc


def apply_task_holds(data_dir, cfg):
    if cfg is None:
        return None
    out = dict(cfg)
    for name in ("reminders", "todoist"):
        if name not in cfg:
            continue
        try:
            (data_dir / (name + "-disconnected")).lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ConfigError("task hold unreadable") from exc
        out[name] = {**cfg[name], "enabled": False}
    return out


def load(data_dir: Path) -> dict | None:
    """``None`` when no collectors.json exists (S1 behaviour); ConfigError when it is invalid."""
    p = path(data_dir)
    if not p.exists():
        return None
    try:
        with p.open("rb") as fh:
            doc = decode(fh.read(MAX_SETTINGS + 1))
    except OSError as exc:
        raise ConfigError("collectors.json unreadable") from exc
    return apply_task_holds(data_dir, parse(doc))


def enabled(cfg: dict, source: str) -> bool:
    sec = cfg.get(source)
    return isinstance(sec, dict) and sec.get("enabled", True) is not False
