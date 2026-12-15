"""Mission policy: the versioned settings schema, capability decisions and the event admission schema.

Policy comes before capability. Settings are a separate versioned side setting, disabled by default (an absent or
empty setting is ``enabled: False``), validated strictly (unknown keys, wrong types and values beyond a ceiling are
refused as ``bad_config`` and close the whole engine). Nothing in settings, an event, learned feedback or prepared
text can lift a hard restriction:

* ``purchase`` and ``delete`` are never delegated; there is no executable route.
* ``send``, ``calendar_change`` and ``task_create`` have no qualified adapter; unavailable whatever is configured.
* ``todoist_change`` needs an exact existing Hands approval; missions have no Hands route, so it is unavailable here.

Only ``local_brief``, ``local_drafts``, ``deadline_check`` and ``public_research`` are executable, each ``off``
(default), ``ask`` (once, for the exact preparation plan) or ``auto``, per lane, with an optional narrower expiry.
``public_research`` is automatic only after the disclosure preview was acknowledged for exactly the current settings
revision and the event's catalog entry is an approved public one.

Events are admitted only with exactly :data:`EVENT_KEYS`; everything else is refused before it reaches any sink.
:data:`SINKS` is the positive source -> sink table: a field reaches only the sinks named for it.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta

SETTINGS_SCHEMA = "ruby.missions.settings/1"

LANES = ("personal", "business")             # the protected ``work`` lane is never a mission lane
KINDS = ("conference", "meeting", "deadline", "comparison")
MODES = ("off", "ask", "auto")
MODE_ORDER = {"off": 0, "ask": 1, "auto": 2}

EXECUTABLE = ("local_brief", "local_drafts", "deadline_check", "public_research")
HARD_RESTRICTED = {
    "todoist_change": "exact_hands_approval_required",
    "calendar_change": "no_qualified_adapter",
    "task_create": "no_qualified_adapter",
    "send": "no_qualified_adapter",
    "purchase": "never_delegated",
    "delete": "never_delegated",
}
CAPABILITIES = EXECUTABLE + tuple(HARD_RESTRICTED)

# Ceilings: settings may narrow these, never raise them.
CEILINGS = {
    "steps_per_mission": 12,
    "active_workers": 1,
    "missions_per_day": 3,
    "public_reads_per_mission": 6,
    "invocation_seconds": 30,
    "retries": 2,
    "mission_hours": 48,
    "lead_hours": 168,
    "artifact_days": 7,
    "metadata_days": 30,
}
DEFAULT_CAPS = {**CEILINGS, "lead_hours": 72}
CAP_MINIMUM = {"retries": 0}                 # every other cap is at least 1
LATEST_START = timedelta(minutes=15)         # no new work later than 15 minutes before the decision deadline

OUTPUT_NAMES = ("brief", "intro1", "intro2", "checklist", "comparison")
OUTPUT_CAPABILITY = {"brief": "local_brief", "comparison": "local_brief", "checklist": "local_brief",
                     "intro1": "local_drafts", "intro2": "local_drafts"}

# Recipe -> required outputs, optional outputs and extra capabilities. The DAG is the same finite three steps for
# every recipe; ``required`` outputs must all be read back and verified before a mission is complete. Outputs match
# exactly what research prepares for each kind (``research.OUTPUTS``): a plan never lists an output or a capability
# (for example ``local_drafts`` for a deadline) that the recipe cannot produce, so an ``ask`` plan never asks the
# user to approve work that will not happen.
RECIPES = {
    "conference": {"required": ("brief", "comparison", "intro1", "intro2"), "optional": (), "extra": ()},
    "meeting": {"required": ("brief", "checklist"), "optional": (), "extra": ()},
    "deadline": {"required": ("brief", "checklist"), "optional": (), "extra": ("deadline_check",)},
    "comparison": {"required": ("brief", "comparison"), "optional": (), "extra": ()},
}
DAG = (("prepare", ()), ("verify", ("prepare",)), ("publish", ("verify",)))

EVENT_KEYS = frozenset({"id", "revision", "lane", "kind", "title", "deadline", "goals", "catalog_id"})
SINKS = {                                    # positive source -> sink table; anything absent reaches no sink
    "id": ("ledger", "status", "prepare"),
    "revision": ("ledger", "status", "prepare"),
    "lane": ("ledger", "status", "prepare"),
    "kind": ("ledger", "status", "prepare"),
    "deadline": ("ledger", "status", "prepare"),
    "catalog_id": ("ledger", "prepare"),
    "title": ("prepare",),                   # digested into input_digest only; never stored or shown by the engine
    "goals": ("prepare",),
}

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}")
_CATALOG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
TITLE_MAX, GOAL_MAX, GOALS_MAX = 120, 80, 8

_SETTINGS_KEYS = {"schema", "revision", "enabled", "profile", "environment", "lanes", "capabilities", "caps",
                  "catalogs", "public_disclosure", "retention"}
_REQUIRED_KEYS = {"schema", "revision", "profile", "environment"}


class SettingsError(ValueError):
    """Settings refused; ``code`` is a stable content-free reason."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class EventError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Capability:
    mode: str = "off"
    lanes: tuple = LANES
    expires: datetime | None = None


@dataclass(frozen=True)
class Settings:
    revision: int
    enabled: bool
    profile: str
    environment: str
    lanes: tuple
    capabilities: dict
    caps: dict
    catalogs: dict
    disclosure_revision: int | None
    cleanup_consent: bool
    digest: str


@dataclass(frozen=True)
class Decision:
    capability: str
    mode: str                                # effective: off / ask / auto
    reason: str


@dataclass(frozen=True)
class Event:
    id: str
    revision: int
    lane: str
    kind: str
    title: str
    deadline: datetime
    deadline_text: str
    goals: tuple
    catalog_id: str
    digest: str = field(compare=False)

    def for_prepare(self) -> dict:
        """A fresh dict with exactly the shared event keys (nothing the engine derived)."""
        return {"id": self.id, "revision": self.revision, "lane": self.lane, "kind": self.kind, "title": self.title,
                "deadline": self.deadline_text, "goals": list(self.goals), "catalog_id": self.catalog_id}


@dataclass(frozen=True)
class Plan:
    mode: str                                # off / ask / auto (most restrictive over the plan's capabilities)
    reason: str
    capabilities: tuple                      # sorted capabilities the mission may use
    outputs: tuple                           # required + allowed optional output names
    required: tuple
    public: bool


# ---------------------------------------------------------------- helpers

def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def _aware(dt) -> bool:
    return isinstance(dt, datetime) and dt.tzinfo is not None and dt.utcoffset() is not None


def _parse_time(value, code: str) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise EventError(code) if code.startswith("event") else SettingsError(code)
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise (EventError(code) if code.startswith("event") else SettingsError(code)) from None
    if not _aware(dt):
        raise EventError(code) if code.startswith("event") else SettingsError(code)
    return dt


def _plain_text(value, limit: int) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    return all(unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") for ch in value)


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------- settings

def load_settings(raw) -> Settings:
    """Validate a settings dict -> :class:`Settings`. Raises :class:`SettingsError` (fail closed)."""
    if not isinstance(raw, dict):
        raise SettingsError("settings_not_object")
    if set(raw) - _SETTINGS_KEYS:
        raise SettingsError("settings_unknown_key")
    if _REQUIRED_KEYS - set(raw):
        raise SettingsError("settings_missing_key")
    if raw["schema"] != SETTINGS_SCHEMA:
        raise SettingsError("settings_schema")
    if not _int(raw["revision"]) or raw["revision"] < 1:
        raise SettingsError("settings_revision")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise SettingsError("settings_enabled")
    for key in ("profile", "environment"):
        if not isinstance(raw[key], str) or not _PROFILE.fullmatch(raw[key]):
            raise SettingsError(f"settings_{key}")
    lanes = raw.get("lanes", [])
    if not isinstance(lanes, list) or any(l not in LANES for l in lanes) or len(set(lanes)) != len(lanes):
        raise SettingsError("settings_lanes")

    caps_raw = raw.get("caps", {})
    if not isinstance(caps_raw, dict) or set(caps_raw) - set(CEILINGS):
        raise SettingsError("settings_caps")
    caps = dict(DEFAULT_CAPS)
    for key, value in caps_raw.items():
        if not _int(value) or value < CAP_MINIMUM.get(key, 1) or value > CEILINGS[key]:
            raise SettingsError("settings_caps")
        caps[key] = value

    cap_raw = raw.get("capabilities", {})
    if not isinstance(cap_raw, dict) or set(cap_raw) - set(CAPABILITIES):
        raise SettingsError("settings_capabilities")
    capabilities = {}
    for name in CAPABILITIES:
        entry = cap_raw.get(name, {"mode": "off"})
        if not isinstance(entry, dict) or set(entry) - {"mode", "lanes", "expires"} or "mode" not in entry:
            raise SettingsError("settings_capabilities")
        if entry["mode"] not in MODES:
            raise SettingsError("settings_capabilities")
        c_lanes = entry.get("lanes", list(LANES))
        if not isinstance(c_lanes, list) or any(l not in LANES for l in c_lanes):
            raise SettingsError("settings_capabilities")
        expires = entry.get("expires")
        if expires is not None:
            expires = _parse_time(expires, "settings_capabilities")
        capabilities[name] = Capability(entry["mode"], tuple(sorted(set(c_lanes))), expires)

    catalogs_raw = raw.get("catalogs", {})
    if not isinstance(catalogs_raw, dict) or len(catalogs_raw) > 256:
        raise SettingsError("settings_catalogs")
    catalogs = {}
    for key, entry in catalogs_raw.items():
        if (not isinstance(key, str) or not _CATALOG.fullmatch(key) or not isinstance(entry, dict)
                or set(entry) != {"source"} or entry["source"] not in ("local", "public")):
            raise SettingsError("settings_catalogs")
        catalogs[key] = entry["source"]

    disclosure = raw.get("public_disclosure", {})
    if not isinstance(disclosure, dict) or set(disclosure) - {"acknowledged_revision"}:
        raise SettingsError("settings_public_disclosure")
    ack = disclosure.get("acknowledged_revision")
    if ack is not None and (not _int(ack) or ack < 1):
        raise SettingsError("settings_public_disclosure")

    retention = raw.get("retention", {})
    if not isinstance(retention, dict) or set(retention) - {"cleanup_consent"}:
        raise SettingsError("settings_retention")
    consent = retention.get("cleanup_consent", False)
    if not isinstance(consent, bool):
        raise SettingsError("settings_retention")

    return Settings(revision=raw["revision"], enabled=enabled, profile=raw["profile"],
                    environment=raw["environment"], lanes=tuple(lanes), capabilities=capabilities, caps=caps,
                    catalogs=catalogs, disclosure_revision=ack, cleanup_consent=consent, digest=digest(raw))


def decide(cfg: Settings, capability: str, lane: str, *, now: datetime) -> Decision:
    """Effective decision for one capability in one lane at ``now``; hard restrictions win over everything."""
    if capability in HARD_RESTRICTED:
        return Decision(capability, "off", HARD_RESTRICTED[capability])
    if capability not in EXECUTABLE:
        return Decision(capability, "off", "unknown_capability")
    if not cfg.enabled:
        return Decision(capability, "off", "missions_disabled")
    if lane not in cfg.lanes:
        return Decision(capability, "off", "lane_disabled")
    cap = cfg.capabilities[capability]
    if cap.mode == "off":
        return Decision(capability, "off", "capability_off")
    if lane not in cap.lanes:
        return Decision(capability, "off", "capability_lane_off")
    if cap.expires is not None and now >= cap.expires:
        return Decision(capability, "off", "capability_expired")
    if capability == "public_research":
        if cfg.disclosure_revision != cfg.revision:
            return Decision(capability, "off", "disclosure_not_acknowledged")
        if "public" not in cfg.catalogs.values():
            return Decision(capability, "off", "no_public_source")
    return Decision(capability, cap.mode, "allowed" if cap.mode == "auto" else "ask_once")


def effective_permissions(settings, *, now: datetime) -> dict:
    """Configured and effective mode with the denial reason, per capability and lane (for Controls / CLI)."""
    try:
        cfg = load_settings(settings)
    except SettingsError as exc:
        return {"ok": False, "reason": exc.code, "capabilities": {}}
    out = {}
    for name in CAPABILITIES:
        configured = cfg.capabilities[name].mode
        out[name] = {"configured": configured,
                     "lanes": {lane: {"effective": (d := decide(cfg, name, lane, now=now)).mode, "reason": d.reason}
                               for lane in LANES}}
    return {"ok": True, "enabled": cfg.enabled, "revision": cfg.revision, "caps": dict(cfg.caps),
            "ceilings": dict(CEILINGS), "capabilities": out}


def plan_for(cfg: Settings, event: Event, *, now: datetime) -> Plan:
    """The capabilities and outputs a mission for ``event`` may use, and its effective mode."""
    recipe = RECIPES[event.kind]
    if len(DAG) > cfg.caps["steps_per_mission"]:
        return Plan("off", "step_cap", (), (), recipe["required"], False)
    source = cfg.catalogs.get(event.catalog_id)
    if source is None:
        return Plan("off", "catalog_not_approved", (), (), recipe["required"], False)
    needed = {OUTPUT_CAPABILITY[n] for n in recipe["required"]} | set(recipe["extra"])
    if source == "public":
        needed.add("public_research")
    decisions = {c: decide(cfg, c, event.lane, now=now) for c in sorted(needed)}
    denied = [d for d in decisions.values() if d.mode == "off"]
    if denied:
        return Plan("off", denied[0].reason, (), (), recipe["required"], source == "public")
    caps = set(needed)
    outputs = list(recipe["required"])
    for name in recipe["optional"]:
        cap = OUTPUT_CAPABILITY[name]
        d = decisions.get(cap) or decide(cfg, cap, event.lane, now=now)
        if d.mode != "off":
            decisions[cap] = d
            caps.add(cap)
            outputs.append(name)
    mode = min((decisions[c].mode for c in caps), key=MODE_ORDER.__getitem__)
    return Plan(mode, "allowed" if mode == "auto" else "ask_once", tuple(sorted(caps)), tuple(outputs),
                recipe["required"], source == "public")


# ---------------------------------------------------------------- events

def parse_event(raw) -> Event:
    """Validate one shared event dict -> :class:`Event`. Raises :class:`EventError` with a content-free code."""
    if not isinstance(raw, dict):
        raise EventError("event_not_object")
    if set(raw) != EVENT_KEYS:
        raise EventError("event_fields")     # extra fields (attendees, notes, ...) never reach a sink
    if not isinstance(raw["id"], str) or not _ID.fullmatch(raw["id"]):
        raise EventError("event_id")
    if not _int(raw["revision"]) or raw["revision"] < 1:
        raise EventError("event_revision")
    if raw["lane"] not in LANES:
        raise EventError("event_lane")
    if raw["kind"] not in KINDS:
        raise EventError("event_kind")
    if not _plain_text(raw["title"], TITLE_MAX):
        raise EventError("event_title")
    deadline = _parse_time(raw["deadline"], "event_deadline")
    goals = raw["goals"]
    if (not isinstance(goals, list) or len(goals) > GOALS_MAX or len(set(map(str, goals))) != len(goals)
            or not all(_plain_text(g, GOAL_MAX) for g in goals)):
        raise EventError("event_goals")
    if not isinstance(raw["catalog_id"], str) or not _CATALOG.fullmatch(raw["catalog_id"]):
        raise EventError("event_catalog")
    normal = {k: raw[k] for k in sorted(EVENT_KEYS)}
    return Event(id=raw["id"], revision=raw["revision"], lane=raw["lane"], kind=raw["kind"], title=raw["title"],
                 deadline=deadline, deadline_text=raw["deadline"], goals=tuple(goals), catalog_id=raw["catalog_id"],
                 digest=digest(normal))


def parse_events(raw) -> tuple[dict, dict]:
    """The complete authoritative event list -> (valid by id, refused id -> code).

    Raises :class:`EventError` when the list as a whole cannot be trusted as complete (not a list, too long, or an
    element without a usable id): then no cancellation can be inferred and the run refuses. An id that appears twice
    is ambiguous and refused for both occurrences."""
    if not isinstance(raw, list) or len(raw) > 500:
        raise EventError("events_not_list")
    valid, refused, seen = {}, {}, set()
    for item in raw:
        ident = item.get("id") if isinstance(item, dict) else None
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            raise EventError("events_unidentified")
        if ident in seen:
            valid.pop(ident, None)
            refused[ident] = "event_duplicate"
            continue
        seen.add(ident)
        try:
            valid[ident] = parse_event(item)
        except EventError as exc:
            refused[ident] = exc.code
    return valid, refused
