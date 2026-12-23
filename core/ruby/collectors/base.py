"""Collector building blocks: lane-tagged records, coverage entries, lane mapping, bounded text, env lookup.

Every collector returns a :class:`Result` ``(records, coverage)`` and never raises: failures become a
coverage entry ``{source, ok: False, error: <short code>, n: 0}``. Error codes are codes or exception
class names only, never exception messages (which can carry source content).
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, NamedTuple

from .. import planning_firewall as firewall
from ..schedule import to_local
from ..store import iso

LANES = ("personal", "business", "work")
IGNORE = "ignore"
STRICT_LANE = "work"  # unmapped sources fall to the strictest output policy unless configured otherwise
MAX_TEXT = 200


class CollectorError(Exception):
    """A failure with a short, content-free code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Result(NamedTuple):
    records: list
    coverage: dict


def coverage(source: str, ok: bool, error: str | None, n: int) -> dict:
    return {"source": source, "ok": bool(ok), "error": error, "n": int(n)}


def record(lane: str, source: str, ref: str, fetched_at: str, **fields) -> dict:
    if lane not in LANES:
        raise ValueError(f"unknown lane {lane!r}")
    return {"lane": lane, "source": source, "ref": ref, "fetched_at": fetched_at, **fields}


def failed(source: str, error: str) -> Result:
    return Result([], coverage(source, False, error, 0))


def error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code and len(code) <= 40:
        return code
    return type(exc).__name__


def admit(cfg) -> None:
    """Planning firewall gate, first thing in every collector body: a stamped section the firewall did not admit (or a
    stamp that is not a parse-time :class:`~ruby.planning_firewall.Admission`) is never read. No stamp = no policy."""
    if isinstance(cfg, dict) and firewall.KEY in cfg and not firewall.admitted(cfg):
        raise CollectorError("firewall_refused")


def guarded(source: str, fn: Callable[[], Result]) -> Result:
    """Run a collector body; any exception becomes a coverage failure."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — a collector must never raise into the tick
        return failed(source, error_code(exc))


def clip(value, limit: int = MAX_TEXT) -> str | None:
    """``value`` on one line, cut to ``limit``. Review 10: a value that must be cut is scrubbed whole first
    (``secrets.scrub``), so the cut never keeps an unrecognisable piece of a secret; an uncut value is unchanged (a
    recognised secret in it still keeps its item from a hosted route)."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    from .. import secrets   # only on a cut: Controls' provider snapshot (PROVIDER_TRUST) holds this file, not secrets
    text = " ".join(secrets.scrub(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def resolve_lane(names, mapping: dict, default: str) -> str:
    """First of ``names`` (casefold exact match) found in ``mapping`` wins; else ``default``."""
    folded = {str(k).casefold(): v for k, v in (mapping or {}).items()}
    for name in names:
        if name and str(name).casefold() in folded:
            return folded[str(name).casefold()]
    return default


def stamp(now: datetime) -> str:
    return iso(now)


def local_iso(dt: datetime) -> str:
    return to_local(dt).isoformat(timespec="seconds")


def env_value(name: str, env: Mapping | None = None, env_file: Path | None = None) -> str | None:
    """``env`` (default ``os.environ``) first, then a ``KEY=VALUE`` profile ``.env`` file (read-only).

    An injected ``env`` (tests) disables the default profile-file lookup unless ``env_file`` is given.
    """
    injected = env is not None
    env = os.environ if env is None else env
    if env.get(name):
        return env[name]
    if env_file is None:
        if injected:
            return None
        home = os.environ.get("HERMES_HOME")
        env_file = Path(home).expanduser() / ".env" if home else Path.home() / ".hermes" / ".env"
    try:
        lines = Path(env_file).read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().removeprefix("export ").strip() == name:
            value = value.strip().strip('"').strip("'")
            return value or None
    return None
