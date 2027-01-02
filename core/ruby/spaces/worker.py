"""The Tech News worker: ``ruby_spaces.py news-run`` (docs/NEWS-WORKER.md).

    news-run                  do what is due once: queued refreshes and opted-in 07:00 updates
    news-run --inbox          the same, and keep each opted-in morning brief in its Space's local inbox
    news-run read --id ID     the latest brief kept for one Space

Nothing starts this by itself. The owner schedules it; what it may do is still each Space's own saved choice. The only
delivery is a private file, ``<workspace>/spaces/briefs/<space id>.json``: no message, notification, webhook, shell or
destination setting exists here. A run prints counters only, never a headline, so a scheduler that forwards output
forwards nothing private.

A brief is written inside the Spaces store's write lock, after access, HOLD, the Space and the opt-in are checked again
there. It belongs to one store, account, store generation and coverage generation. Output is ASCII JSON;
exit 0 = done, 1 = refused with a fixed code, 2 = usage.
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path

from .. import win_io
from ..missions import permissions
from . import cli, news, policy, service, storage
from .contract import Context
from .policy import Refused

DIR_NAME = storage.BRIEF_DIR
MAX_BRIEF = storage.MAX_BRIEF                       # bytes; news.py writes at most five short lines


def _clock() -> int:
    return int(time.time())


def _context(data: Path, actor: str) -> Context:
    who = ("ruby-news", "news-worker") if actor == "tick" else ("local-operator", "local-cli")
    return Context(data, actor, *who, secrets.token_hex(16), _clock)


def _bound(store, doc) -> str:
    binding = [store["store_id"], store["owner"] or "", store["generation"]]
    if "coverage" in doc:  # keep pre-switch briefs readable without rewriting them
        binding.append(doc["coverage"])
    return policy.digest(binding)


def inbox(data: Path):
    """The ``deliver`` of :func:`ruby.spaces.news.run_due` that keeps the brief on this computer, replacing the last
    one. A pause ends the run; other failures are retryable because replacing a brief is idempotent."""
    def deliver(sid: str, day: str, text: str) -> bool:
        def keep(conn, store, now, stop):
            if service._space(conn, sid)["archived"]:
                return False
            with news._db(data) as rows:
                _, doc, _ = news._state(conn, store, rows, sid, stop)
            if not doc["brief"] or doc["brief_day"] != day or text != news._text(day, doc["stories"]):
                return False
            _put(data, sid, {"bound": _bound(store, doc), "day": day, "kept": now, "text": text})
            return True
        try:
            return service._write(_context(data, "tick"), keep, observation=news._observation)
        except news._Held:
            raise
        except Exception:  # noqa: BLE001 -- counted as failed; its text may name a private path
            return False
    return deliver


def _put(data: Path, sid: str, doc: dict) -> None:
    folder = data / storage.DIR_NAME / DIR_NAME
    storage._safe(permissions.make_private_dir, folder)
    path, part = folder / f"{sid}.json", folder / f"{sid}.part"
    if os.path.lexists(part):                                    # a writer that died; the store lock is ours
        os.unlink(part)
    fd = win_io.open_file(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(service._json(doc).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        win_io.replace(part, path)
    except BaseException:
        os.unlink(part)
        raise
    win_io.sync_dir(folder, nofollow=True)


def read_brief(ctx: Context, sid: str) -> dict | None:
    """``{"day", "kept", "text"}`` of the latest brief, or None. The same access as opening the Space, checked before
    and after; ``ValueError`` with a fixed code otherwise."""
    with news._fixed_codes():
        news._show(ctx, sid)

        def read(conn):
            store = service._settings(conn)
            with news._db(ctx.data) as rows:
                row = news._row(rows, sid)
                if row is None or row[1]["store"] != store["store_id"]:
                    return None
                return _get(ctx.data, sid, _bound(store, row[1]))

        doc = service._read(ctx, read)
        news._show(ctx, sid)
        return doc


def _get(data: Path, sid: str, bound: str) -> dict | None:
    folder = data / storage.DIR_NAME / DIR_NAME
    if not os.path.lexists(folder):
        return None
    storage._safe(permissions.check_dir, folder)
    raw = storage._safe(permissions.read_private_file, folder / f"{sid}.json", limit=MAX_BRIEF)
    if raw is None:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        doc = None
    if not news._typed(doc, {"bound": str, "day": str, "kept": int, "text": str}):
        raise Refused("store_corrupt")
    return {key: doc[key] for key in ("day", "kept", "text")} if doc["bound"] == bound else None


def main(argv: list) -> int:
    """``argv`` is what follows ``news-run``."""
    code = 0
    try:
        if argv in ([], ["--inbox"]):
            data = cli.workspace()
            reply = {"ok": True, **news.run_due(data, _clock(), deliver=inbox(data) if argv else None)}
        elif len(argv) == 3 and argv[:2] == ["read", "--id"]:
            reply = {"ok": True, "brief": read_brief(_context(cli.workspace(), "operator"), argv[2])}
        else:
            reply, code = {"ok": False, "code": "usage"}, 2
    except (cli.Refused, ValueError) as exc:                     # both carry a fixed code and nothing else
        reply, code = {"ok": False, "code": str(exc)}, 1
    sys.stdout.write(json.dumps(reply, indent=1) + "\n")
    sys.stdout.flush()
    return code
