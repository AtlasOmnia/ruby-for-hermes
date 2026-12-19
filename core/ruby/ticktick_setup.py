"""Explicit, workspace-local TickTick Today selection. Never edit the host MCP config."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from . import paths, planning_firewall as firewall, provider_choices, provider_setup as ps, task_sources
from .collectors import base, config
from .missions import permissions

FILE_NAME = ps.TICKTICK_FILE
_SCHEMA = "ruby-ticktick/v1"
_SERVER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_ADAPTER = provider_choices.Adapter("tasks", "ticktick", "ticktick_today", frozenset({"read"}))


def _validate(server, lane):
    if not isinstance(server, str) or not _SERVER.fullmatch(server) or lane not in base.LANES:
        raise ps.SetupError("invalid_settings")


def _selection(data):
    if not ps.ticktick_present(data):
        return None
    ps._check_workspace(data)
    try:
        path = data / FILE_NAME
        permissions.check_file(path)
        raw = permissions.read_private_file(path, limit=1024)
        if raw is None:
            raise ValueError
        doc = ps._strict_json(raw)
        if not isinstance(doc, dict) or set(doc) != {"schema", "server", "lane"} or doc["schema"] != _SCHEMA:
            raise ValueError
        _validate(doc["server"], doc["lane"])
        return doc
    except (permissions.UnsafeStorage, OSError, ValueError, RecursionError):
        raise ps.SetupError("invalid_settings") from None


def _configured(server):
    try:
        from .ticktick_mcp import configured
        return configured(server) is True
    except Exception:  # connector absence must never prevent disabling a selection
        return False


def status(data: Path) -> dict:
    doc = _selection(Path(data))
    if doc is None:
        return dict(enabled=False, server=None, lane=None, configured=False)
    return dict(enabled=True, server=doc["server"], lane=doc["lane"], configured=_configured(doc["server"]))


def _exclusive(data, cfg):
    if "tasks" in ps.load(data) or any(config.enabled(cfg or {}, name) for name in ("todoist", "reminders")):
        raise ps.SetupError("tasks_conflict")


def apply(data: Path, *, enabled: bool, server: str, lane: str, expected: dict) -> dict:
    data = Path(data)
    if type(enabled) is not bool:
        raise ps.SetupError("invalid_settings")
    with ps._Locked(data):
        current = status(data)
        if (not isinstance(expected, dict) or expected != current or type(expected["enabled"]) is not bool
                or type(expected["configured"]) is not bool):
            raise ps.SetupError("stale_intent")
        if enabled:
            _validate(server, lane)
            try:
                permissions.check_file(config.path(data), private=False)
                cfg = config.load(data)
            except (permissions.UnsafeStorage, OSError, config.ConfigError):
                raise ps.SetupError("collector_settings_invalid") from None
            _exclusive(data, cfg)
            if not _configured(server):
                raise ps.SetupError("unavailable")
            doc = dict(schema=_SCHEMA, server=server, lane=lane)
            ps._write_bytes(data, FILE_NAME, json.dumps(doc, sort_keys=True).encode() + b"\n")
        elif current["enabled"]:
            (data / FILE_NAME).unlink()
            ps.win_io.sync_dir(data, nofollow=True)
        result = status(data)
        if result["enabled"] != enabled or (enabled and (result["server"], result["lane"]) != (server, lane)):
            raise ps.SetupError("verification_failed")
        return result


def attach(data, rt, cfg, now):
    """Join the normal snapshot. This real connector cannot be relabelled as synthetic input."""
    doc = _selection(data)
    if doc is None or "tasks" in rt.saved:
        raise ps.SetupError("tasks_conflict")
    _exclusive(data, cfg)
    server, lane = doc["server"], doc["lane"]
    policy = firewall.policy_of(cfg)

    def check():
        permissions.check_file(config.path(data), private=False)
        current = config.load(data)
        _exclusive(data, current)
        if (_selection(data) != doc or paths.hold_path(data).exists() or firewall.policy_of(current) != policy
                or (policy is not None and (policy["environment"] != firewall.PRODUCTION
                                            or policy["sources"].get("tasks") != firewall.PRODUCTION))):
            raise base.CollectorError("read_refused")

    def read(binding, arguments, *, account, timeout):
        check()
        if binding != _ADAPTER.binding or arguments or account != server or not _configured(server):
            raise base.CollectorError("unavailable")
        check()  # setup or policy may have changed during host discovery
        try:
            from .ticktick_mcp import read_today
            from .ticktick_payload import tasks
            items = tasks(read_today(server), lane=lane, now=now)
            if (not isinstance(items, list) or len(items) > task_sources.MAX_ITEMS
                    or any(item["lane"] != lane or not isinstance(item["id"], str)
                           or not isinstance(item["due"], str) or item["priority"] not in task_sources.PRIORITIES
                           for item in items)):
                raise ValueError
            rows = [dict(item, completed=False) for item in items]
        except Exception:  # never propagate connector messages, codes or provider content
            raise base.CollectorError("read_failed") from None
        check()
        return {"tasks": rows, "window_ok": True}

    mapping = task_sources.TaskMapping(
        binding=_ADAPTER.binding, items=("tasks",), complete=("window_ok",), complete_value=True,
        item_id="id", title="title", completed="completed", completed_values=frozenset({True}),
        open_values=frozenset({False}), lane=lane, due="due", priority="priority", windowed=True,
        priority_map=tuple((v, v) for v in task_sources.PRIORITIES))
    rt.task_binding = task_sources.bind(adapter=_ADAPTER.key, account=server, mapping=mapping, read=read,
                                        inventory={"tasks": {_ADAPTER.key: _ADAPTER}})
    rt.saved = rt.saved | {"tasks"}
    rt.selected["tasks"] = _ADAPTER.key
    return cfg if cfg is not None else config.parse({})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ruby.ticktick_setup", allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    for command in ("enable", "disable"):
        p = sub.add_parser(command, allow_abbrev=False)
        if command == "enable":
            p.add_argument("server")
            p.add_argument("lane", choices=base.LANES)
        p.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        data = paths.data_dir()
        result = status(data)
        if args.command != "status":
            result = apply(data, enabled=args.command == "enable", server=getattr(args, "server", ""),
                           lane=getattr(args, "lane", ""), expected=result)
    except ps.SetupError as exc:
        parser.error(exc.code)
    except (OSError, permissions.UnsafeStorage):
        parser.error("unsafe_storage")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
