"""Almanac headless bridge runner (same file protocol as the Almanac Hermes plugin; read-only ops only).

Almanac holds the Calendar/Reminders permission. A request JSON is written to a private folder, a separate
background instance runs ``open -g -n -W -a Almanac --args --hermes-command=<file>`` and writes
``<file>.result.json``; both files are removed afterwards. Ruby only ever sends ``find``, ``reminders``
and ``travel`` (all read-only).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from datetime import datetime, timezone

READ_ONLY_OPS = frozenset({"find", "reminders", "travel", "calendars"})
MAX_RESULT_BYTES = 2_000_000


class AlmanacError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(code)
        self.code = code
        self.message = message

    @property
    def unsupported(self) -> bool:
        return "unknown op" in (self.message or "").lower()


def default_bridge_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "Almanac" / "HermesBridge"


def app_path(override: str | None = None) -> Path | None:
    cands = [Path(override).expanduser()] if override else []
    cands += [Path.home() / "Applications" / "Almanac.app", Path("/Applications/Almanac.app")]
    for c in cands:
        binary = c / "Contents" / "MacOS" / "Almanac"
        if binary.is_file() and os.access(binary, os.X_OK):
            return c
    return None


def _read_json_result(path: Path) -> dict:
    try:
        if path.stat().st_size > MAX_RESULT_BYTES:
            raise AlmanacError("json_invalid")
        result = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AlmanacError("json_missing") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AlmanacError("json_invalid") from exc
    if not isinstance(result, dict):
        raise AlmanacError("json_invalid")
    if result.get("ok") is not True:
        if "ok" not in result:
            raise AlmanacError("json_invalid")
        raise AlmanacError(str(result.get("code") or "error")[:40], str(result.get("error") or ""))
    return result


def _inside_find_window(event: dict, start: str, end: str) -> bool:
    def parse(value, naive_tz=None):
        if not isinstance(value, str):
            raise ValueError("timestamp must be a string")
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            if naive_tz is None:
                raise ValueError("timestamp must include a timezone")
            dt = dt.replace(tzinfo=naive_tz)
        return dt.astimezone(timezone.utc)

    lower = parse(start)
    upper = parse(end)
    request_zone = datetime.fromisoformat(start.replace("Z", "+00:00")).tzinfo
    event_start = parse(event.get("start"), request_zone)
    if event.get("end") is None:
        return lower <= event_start < upper
    event_end = parse(event["end"], request_zone)
    if event_end < event_start:
        raise ValueError("event end precedes start")
    return event_start < upper and event_end > lower


def _json_runner(json_dir: str | os.PathLike):
    root = Path(json_dir).expanduser()
    files = {"find": "find.json", "reminders": "reminders.json", "travel": "travel.json"}

    def run(request: dict, timeout: float) -> dict:
        op = request.get("op")
        if op not in READ_ONLY_OPS:
            raise AlmanacError("refused", "Ruby only sends read-only Almanac ops.")
        name = files.get(op)
        if name is None:
            raise AlmanacError("json_missing")
        result = _read_json_result(root / name)
        key = {"find": "events", "reminders": "reminders", "travel": "items"}[op]
        rows = result.get(key)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise AlmanacError("json_invalid")
        if op == "find":
            try:
                result["events"] = [row for row in rows if _inside_find_window(row, request["start"], request["end"])]
            except (KeyError, TypeError, ValueError):
                raise AlmanacError("json_invalid") from None
            if "total" in result and not result.get("truncated"):
                result["total"] = len(result["events"])
        return result

    return run


def make_runner(app: str | None = None, bridge_dir: str | None = None, *, json_dir: str | os.PathLike | None = None):
    """Return ``runner(request, timeout) -> dict`` (raises AlmanacError).

    When ``json_dir`` is set, read the operation's JSON document locally and never start a process.
    """
    if json_dir is not None:
        return _json_runner(json_dir)

    def run(request: dict, timeout: float) -> dict:
        if request.get("op") not in READ_ONLY_OPS:
            raise AlmanacError("refused", "Ruby only sends read-only Almanac ops.")
        if sys.platform != "darwin":
            raise AlmanacError("unsupported_platform")
        found = app_path(app)
        if found is None:
            raise AlmanacError("not_installed")
        d = Path(bridge_dir).expanduser() if bridge_dir else default_bridge_dir()
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        req = d / f"req-{uuid.uuid4().hex}.json"
        res = Path(str(req) + ".result.json")
        try:
            fd = os.open(req, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(request, fh)
            try:
                subprocess.run(["/usr/bin/open", "-g", "-n", "-W", "-a", str(found), "--args",
                                f"--hermes-command={req}"], capture_output=True, text=True,
                               timeout=max(1.0, timeout), check=False)
            except subprocess.TimeoutExpired as exc:
                raise AlmanacError("timeout") from exc
            if not res.exists():
                raise AlmanacError("no_result")
            if res.stat().st_size > MAX_RESULT_BYTES:
                raise AlmanacError("too_large")
            result = json.loads(res.read_text(encoding="utf-8"))
            if not isinstance(result, dict):
                raise AlmanacError("bad_result")
            if result.get("ok") is not True:
                raise AlmanacError(str(result.get("code") or "error")[:40], str(result.get("error") or ""))
            return result
        finally:
            for p in (req, res):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass

    return run
