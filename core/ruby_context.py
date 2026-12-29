#!/usr/bin/env python3
"""Ruby local context: a standalone operator CLI for opt-in, inert ``ruby-context/v1`` items.

    python3 ruby_context.py status
    python3 ruby_context.py enable | disable
    python3 ruby_context.py allow  --source S          (explicit source allowlist; needs enable)
    python3 ruby_context.py revoke --source S          (removes the source and all of its items and feedback)
    python3 ruby_context.py import --source S  < payload.json    (one payload on stdin, at most 16 KiB)
    python3 ruby_context.py import-conversation --source S  < summary.json
                                                       (one sanitized ruby-conversation-summary/v1 export on stdin,
                                                        at most 16 KiB; stored as an inert ``conversation`` item)
    python3 ruby_context.py list [--source S]          (metadata only, never the text)
    python3 ruby_context.py preview --source S --id I  (one item's text, terminal-safe)
    python3 ruby_context.py delete  --source S --id I
    python3 ruby_context.py purge                      (drop expired items and their feedback now)
    python3 ruby_context.py suggest [--about TEXT] [--limit 1-10]
    python3 ruby_context.py feedback --source S --id I --label useful|not_useful|done

Storage is ``<workspace>/context`` (see :mod:`ruby.context_store`), where the workspace is ``RUBY_DATA`` or this
script dir's sibling ``workspace`` and must already exist; it is never created here. Off by default: until
``enable`` nothing is written, and only ``status``, ``disable`` and the removal commands (``revoke``, ``delete``,
``purge``) run; ``disable`` hides items but keeps them. Every command that finds a stored item past its expiry first
removes it (and its feedback) under the exclusive lock and saves atomically, so read commands do not leave expired
text at rest; a store written by an earlier build with unkeyed tombstones is re-keyed the same way (see
:mod:`ruby.context_store`). When nothing has expired and nothing needs re-keying, reads write nothing. ``RUBY_NOW``
(ISO 8601 with offset) fixes the clock for tests; without it the wall clock is used.

One ASCII JSON line on stdout and nothing on stderr. Exit 0 = done, 1 = refused (``{"ok": false, "code": ...}`` with
a fixed code that never contains payload text or paths), 2 = usage. Nothing here sends, schedules, runs a command,
changes Ruby's mode or permissions, or calls a model or the network; suggestions are local output only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import context_input as ci  # noqa: E402
from ruby import context_review as cr  # noqa: E402
from ruby import context_store as cs  # noqa: E402

COMMANDS = {  # command -> (required options, optional options)
    "status": ((), ()), "enable": ((), ()), "disable": ((), ()), "purge": ((), ()),
    "allow": (("source",), ()), "revoke": (("source",), ()), "import": (("source",), ()),
    "import-conversation": (("source",), ()),
    "list": ((), ("source",)), "preview": (("source", "id"), ()), "delete": (("source", "id"), ()),
    "suggest": ((), ("about", "limit")), "feedback": (("source", "id", "label"), ()),
}
OPTIONS = ("source", "id", "label", "about", "limit")


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a fixed refusal on stdout, never argparse's text on stderr
        raise SystemExit(2)


def _limit(text: str) -> int:
    value = int(text)
    if not 1 <= value <= cr.MAX_LIMIT:
        raise ValueError
    return value


def _parse(argv: list):
    ap = _Parser(prog="ruby_context.py", add_help=False, allow_abbrev=False)
    ap.add_argument("cmd", choices=tuple(COMMANDS))
    for opt in ("source", "id", "label", "about"):
        ap.add_argument("--" + opt)
    ap.add_argument("--limit", type=_limit)
    a = ap.parse_args(argv)
    required, optional = COMMANDS[a.cmd]
    given = {o for o in OPTIONS if getattr(a, o) is not None}
    if not set(required) <= given or given - set(required) - set(optional):
        raise SystemExit(2)
    return a


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if not raw:
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise cs.ContextError("bad_clock") from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise cs.ContextError("bad_clock")
    return dt.astimezone(timezone.utc)


def _workspace() -> Path:
    env = os.environ.get("RUBY_DATA")
    return Path(env) if env else Path(__file__).resolve().parent.parent / "workspace"


def _read_stdin() -> bytes:
    """At most ``MAX_BYTES + 1`` bytes: enough to tell an over-limit payload without reading the rest."""
    stream = getattr(sys.stdin, "buffer", None)
    if stream is None:
        return b""
    chunks, total = [], 0
    while total <= ci.MAX_BYTES:
        chunk = stream.read(ci.MAX_BYTES + 1 - total)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _meta(k: str, item: dict) -> dict:
    source, _, ident = k.partition("/")
    return {"ref": k, "source": source, "id": ident, "kind": item["kind"], "observed_at": item["observed_at"],
            "expires_at": item["expires_at"], "chars": len(item["text"])}


def _on(store: cs.Store) -> dict:
    if not store.exists or not store.state["enabled"]:
        raise cs.ContextError("context_off")
    return store.state


def _stale(store: cs.Store, now: datetime) -> bool:
    """Whether the stored file must be rewritten before answering: expired text, or unkeyed v1 tombstones."""
    return store.exists and (store.migrate or cs.has_expired(store.state, now))


def _cleanup(store: cs.Store, now: datetime) -> int:
    """Drop expired items and re-key v1 tombstones under this exclusive session and save atomically; writes nothing
    when there is neither."""
    if not _stale(store, now):
        return 0
    removed = cs.purge_expired(store.state, now)
    store.save()
    return removed


def _read(cmd: str, store: cs.Store, now: datetime, a, ws: Path) -> dict:
    if cmd == "status":
        st = store.state
        return {"enabled": st["enabled"], "sources": list(st["sources"]), "items": len(cs.live_items(st, now)),
                "limit": cs.item_limit(ws)}
    state = _on(store)
    if cmd == "list":
        return {"items": [_meta(k, item) for k, item in cs.live_items(state, now, a.source)]}
    if cmd == "preview":
        found = [(k, item) for k, item in cs.live_items(state, now, a.source) if k == cs.key(a.source, a.id)]
        if not found:
            raise cs.ContextError("not_found")
        k, item = found[0]
        return {"item": {**_meta(k, item), "text": cr.safe_text(item["text"])}}
    return {"suggestions": cr.suggest(state, now, about=a.about, limit=a.limit or cr.DEFAULT_LIMIT),
            "delivery": "none"}


def run(argv: list, *, workspace: Path | None = None) -> dict:
    a = _parse(argv)
    now = _now()
    ws = Path(workspace) if workspace is not None else _workspace()
    cmd = a.cmd
    if a.source is not None:
        cs.check_source(a.source)
    if a.id is not None:
        cs.check_id(a.id)

    if cmd in ("status", "list", "preview", "suggest"):
        with cs.Store(ws) as store:                     # shared: nothing expired means nothing is written
            if not _stale(store, now):
                return _read(cmd, store, now, a, ws)
        with cs.Store(ws, write=True) as store:         # exclusive: reload, purge, save atomically, then answer
            _cleanup(store, now)
            return _read(cmd, store, now, a, ws)

    raw = _read_stdin() if cmd in ("import", "import-conversation") else b""
    with cs.Store(ws, create=(cmd == "enable"), write=True) as store:
        st = store.state
        purged = _cleanup(store, now)                   # before any refusal below, so expiry is never deferred
        if cmd == "enable":
            st["enabled"] = True
            store.save()
            return {"enabled": True, "sources": list(st["sources"])}
        if not store.exists:  # nothing stored: removals are already done, everything else is off
            if cmd == "disable":
                return {"enabled": False}
            if cmd in ("revoke",):
                return {"removed": 0, "sources": []}
            if cmd == "delete":
                return {"result": "absent"}
            if cmd == "purge":
                return {"removed": 0}
            raise cs.ContextError("context_off")
        if cmd == "disable":
            if st["enabled"]:
                st["enabled"] = False
                store.save()
            return {"enabled": False}
        if cmd == "revoke":
            removed = cs.revoke(st, a.source)
            store.save()
            return {"removed": removed, "sources": list(st["sources"])}
        if cmd == "delete":
            result = cs.delete(st, a.source, a.id, now)
            store.save()
            return {"result": result}
        if cmd == "purge":
            return {"removed": purged}
        _on(store)
        if cmd in ("import", "import-conversation"):
            limit = cs.item_limit(ws)
        if cmd == "allow":
            sources = cs.allow(st, a.source)
            store.save()
            return {"sources": list(sources)}
        if cmd == "import":
            result, k = cs.import_payload(st, raw, source=a.source, now=now, max_items=limit)
            if result != "unchanged":
                store.save()
            source, _, ident = k.partition("/")
            return {"result": result, "ref": k, "source": source, "id": ident}
        if cmd == "import-conversation":
            from ruby import context_export as ce  # loaded only for this command
            result, k = ce.import_conversation(st, raw, source=a.source, now=now, max_items=limit)
            if result != "unchanged":
                store.save()
            source, _, ident = k.partition("/")
            return {"result": result, "ref": k, "source": source, "id": ident, "kind": ce.KIND}
        counts = cr.record_feedback(st, a.source, a.id, a.label, now)
        store.save()
        return {"ref": cs.key(a.source, a.id), "feedback": counts}


def run_safe(argv: list, *, workspace: Path | None = None) -> tuple:
    """(document, exit code): refusals and internal errors become fixed codes, never a trace, a path or content."""
    try:
        return {"ok": True, **run(argv, workspace=workspace)}, 0
    except SystemExit:
        return {"ok": False, "code": "usage"}, 2
    except cs.ContextError as exc:
        return {"ok": False, "code": exc.code}, 1
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "code": f"internal:{type(exc).__name__}"}, 1


def main(argv: list) -> int:
    doc, rc = run_safe(argv)
    sys.stdout.write(json.dumps(doc, sort_keys=True, ensure_ascii=True) + "\n")
    sys.stdout.flush()
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
