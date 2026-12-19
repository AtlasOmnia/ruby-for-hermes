"""The strict simulation configuration (``config.json`` in a sim dir). Simulation only.

``config.json`` = ``{"schema": "ruby-sim/v1", "policy": <autonomy.load_policy input>, "ui": {...}}``. Everything is
read through the contract's strict JSON reader at :data:`CONFIG_LIMIT`; any problem (duplicate or unknown keys,
``1e999``, ``"false"`` strings where a boolean belongs, a null anywhere, a policy that lowers a level) is
``sim:config_invalid``. Writing a new config changes the gate's ``config_digest``: an approval granted under the old
config is then refused ``changed``.

Simulation components are imported lazily through :func:`component`, so the CLI can
explain a missing component instead of failing at import time.
"""
from __future__ import annotations

import hashlib
import importlib
from dataclasses import dataclass
from datetime import timedelta
from types import MappingProxyType
from typing import Any, Mapping

from rubysim import contract as C

CONFIG_LIMIT = 64 * 1024
TOP_KEYS = frozenset({"schema", "policy", "ui"})
UI_KEYS = frozenset({"proposal_ttl_minutes", "approval_ttl_minutes", "default_lane", "json_output"})
UI_BOUNDS = {"proposal_ttl_minutes": (1, 24 * 60), "approval_ttl_minutes": (1, 120)}
COMPONENTS = ("autonomy", "world", "flows", "transactions", "ports")

DEFAULT_PROFILE = "sim-owner"
DEFAULT_USER = "owner-1"
DEFAULT_UI = {"proposal_ttl_minutes": 60, "approval_ttl_minutes": 30, "default_lane": "personal",
              "json_output": False}


class ComponentMissing(C.SimRefusal):
    """A rubysim component is not installed in this checkout (``sim:missing``)."""

    def __init__(self, name: str):
        super().__init__("missing")
        self.component = name


def component(name: str):
    """Import ``rubysim.<name>`` (one of :data:`COMPONENTS`); :class:`ComponentMissing` when it is absent."""
    if name not in COMPONENTS:
        raise ValueError(f"unknown rubysim component: {name!r}")
    full = "rubysim." + name
    try:
        return importlib.import_module(full)
    except ModuleNotFoundError as exc:
        if exc.name == full:
            raise ComponentMissing(name) from None
        raise


def _invalid():
    raise C.SimRefusal("config_invalid")


def plain(value):
    """Deep copy into plain JSON types (mappings -> dict, sequences -> list)."""
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def _no_nulls(value) -> None:
    if value is None:
        _invalid()
    if isinstance(value, Mapping):
        for item in value.values():
            _no_nulls(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _no_nulls(item)


def _bounded_int(value, lo: int, hi: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        _invalid()
    return value


@dataclass(frozen=True)
class UiConfig:
    """CLI display and lifetime settings (strict, exact keys)."""
    proposal_ttl_minutes: int
    approval_ttl_minutes: int
    default_lane: str
    json_output: bool

    @property
    def proposal_ttl(self) -> timedelta:
        return timedelta(minutes=self.proposal_ttl_minutes)

    @property
    def approval_ttl(self) -> timedelta:
        return timedelta(minutes=self.approval_ttl_minutes)

    def to_doc(self) -> dict:
        return {"proposal_ttl_minutes": self.proposal_ttl_minutes,
                "approval_ttl_minutes": self.approval_ttl_minutes,
                "default_lane": self.default_lane, "json_output": self.json_output}


def _ui(doc) -> UiConfig:
    if not isinstance(doc, Mapping) or set(doc) != UI_KEYS:
        _invalid()
    lo, hi = UI_BOUNDS["proposal_ttl_minutes"]
    proposal_ttl = _bounded_int(doc["proposal_ttl_minutes"], lo, hi)
    lo, hi = UI_BOUNDS["approval_ttl_minutes"]
    approval_ttl = _bounded_int(doc["approval_ttl_minutes"], lo, hi)
    lane = doc["default_lane"]
    if not isinstance(lane, str) or lane not in C.LANES:
        _invalid()                       # "work" is never a default: it is refused for every proposal
    if not isinstance(doc["json_output"], bool):
        _invalid()                       # the string "false" is not a boolean
    return UiConfig(proposal_ttl, approval_ttl, lane, doc["json_output"])


@dataclass(frozen=True)
class SimConfig:
    """A validated config: ``policy`` is ``AutonomyPolicy``; ``doc`` the exact document; ``digest`` the sha256
    of its canonical bytes (equal to the gate's ``config_digest`` once written with :meth:`to_bytes`)."""
    policy: Any
    ui: UiConfig
    doc: Mapping
    digest: str

    def to_doc(self) -> dict:
        return plain(self.doc)

    def to_bytes(self) -> bytes:
        return C.dumps(self.to_doc(), limit=CONFIG_LIMIT)


def config_from_doc(doc, *, now=None) -> SimConfig:
    """Validate an already parsed config document (see :func:`load_config`). ``now`` (the CLI/demo clock) lets the
    policy loader refuse routine rules expiring more than 30 days ahead at load time."""
    if not isinstance(doc, Mapping) or set(doc) != TOP_KEYS:
        _invalid()
    if doc["schema"] != C.SCHEMA:
        _invalid()
    _no_nulls(doc)
    try:
        data = C.dumps(plain(doc), limit=CONFIG_LIMIT)
    except C.SimRefusal:
        _invalid()
    ui = _ui(doc["ui"])
    if not isinstance(doc["policy"], Mapping):
        _invalid()
    autonomy = component("autonomy")
    try:
        policy = autonomy.load_policy(doc["policy"], now=now)
    except C.SimRefusal as exc:
        if isinstance(exc, ComponentMissing):
            raise
        _invalid()
    except (ValueError, TypeError, KeyError):
        _invalid()
    return SimConfig(policy=policy, ui=ui, doc=MappingProxyType(C.loads_strict(data, limit=CONFIG_LIMIT)),
                     digest=hashlib.sha256(data).hexdigest())


def load_config(text, *, now=None) -> SimConfig:
    """Strictly parse and validate ``config.json`` text or bytes (≤ 64 KiB). Any problem: ``sim:config_invalid``."""
    try:
        doc = C.loads_strict(text, limit=CONFIG_LIMIT)
    except C.SimRefusal:
        _invalid()
    return config_from_doc(doc, now=now)


def default_config_doc(profile: str = DEFAULT_PROFILE, user_id: str = DEFAULT_USER) -> dict:
    """The starter config ``init`` writes: owner consent through the CLI only, no raised levels, no routine rules
    (nothing runs without an explicit ``grant`` except observe/prepare actions)."""
    C.Actor(profile, "cli", user_id)                       # validates both names
    return {"schema": C.SCHEMA,
            "policy": {"profile": profile, "route": "sim-memory",
                       "owner": {"profile": profile, "channel": "cli", "user_id": user_id},
                       "levels": {}, "routine": [], "revision": 1},
            "ui": dict(DEFAULT_UI)}
