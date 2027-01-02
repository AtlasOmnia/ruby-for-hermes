"""Proposals waiting to go from chat to the signed-in browser: ``<workspace>/spaces/handoff/<ticket>.json``.

Chat only adds one: it learns nothing about saved Spaces, and every reason the queue cannot take a proposal is the same
``unavailable``. A ticket finds a proposal, it does not permit anything: :func:`take` needs the same web or desktop
access as every Spaces request, and what it returns still has to be resolved, reviewed and confirmed there.

A proposal is taken once, within 15 minutes, and only while the store, its generation (enable, disable and owner
changes), the last STOP and the last pause (:func:`ruby.spaces.policy.review_binding`) are those it was made under. A
HOLD seen by either side also empties the queue, if it is still on by then. Both sides work inside the Spaces store's
write lock and then HOLD, as :mod:`ruby.spaces.storage` orders them; that store is not changed.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from pathlib import Path

from .. import secrets as secret_text
from .. import win_io
from ..missions import permissions
from . import policy, schema, service, storage
from .contract import Context
from .policy import Refused

DIR_NAME = "handoff"
TTL, MAX_WAITING = 15 * 60, 32
MAX_INTENT = 24 * 1024                      # UTF-8 bytes of compact JSON
_TICKET, _FILE = re.compile(r"[0-9a-f]{32}"), re.compile(r"[0-9a-f]{32}\.json")
# Besides what ``schema.inert`` refuses: addresses without a scheme, and Markdown links.
_LINK = re.compile(r"\b(?:mailto|tel):|\]\(|\b[\w-]+\.[a-z]{2,}(?::[0-9]+)?/", re.I)


def propose(data: Path, intent: dict, now: int) -> str:
    """Keep one checked intent and return its ticket. ``ValueError`` codes other than ``unavailable`` are about the
    intent alone and are decided before anything of Ruby's is read."""
    try:
        if not isinstance(data, Path) or not data.is_absolute() or type(now) is not int \
                or not 0 < now <= policy.MAX_NOW:
            raise Refused("invalid_request")
        intent = _checked(intent)
    except Refused as exc:
        raise ValueError(exc.code) from None
    except Exception:  # noqa: BLE001 -- chat gets a fixed code, never an error's text
        raise ValueError("unavailable") from None
    started = time.monotonic()
    try:
        with storage.writing(data, fenced=True) as conn:
            store = conn and conn.execute("SELECT enabled, generation, store_id FROM store").fetchone()
            if not store or not store["enabled"]:
                raise Refused("disabled")
            return _add(data, intent, _bound(store, policy.review_binding(data, now, issue=True)), now)
    except Exception as exc:  # noqa: BLE001 -- which of them it was is not for chat to know
        _end(data, exc, lambda: now + int(time.monotonic() - started))
        raise ValueError("unavailable") from None


def take(ctx: Context, ticket: str) -> dict:
    """Use up a proposal and return its intent. Access is decided first, so nobody else learns whether it exists."""
    return admit(ctx, ticket)[0]


def admit(ctx: Context, ticket: str) -> tuple:
    """:func:`take` for the service: ``(intent, the review binding it was accepted under)``."""
    def work(conn, store, now, stop):
        bound = policy.review_binding(ctx.data, now)
        return _remove(ctx.data, ticket, store, now, bound), bound

    try:
        policy.check_context(ctx)
        policy.check_actor(ctx, "preview")
        if ctx.actor not in ("web", "desktop"):
            raise Refused("forbidden")
        intent, bound = service._write(ctx, work)
        return _checked(intent), bound
    except Refused as exc:
        _end(ctx.data, exc, lambda: policy.now(ctx), ctx)
        code = exc.code
    except sqlite3.Error as exc:
        code = service._SQLITE.get((getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF, "storage_error")
    except ImportError:
        code = "unavailable"
    except OSError:
        code = "storage_error"
    except Exception:  # noqa: BLE001 -- the caller gets a fixed code, never an exception or its text
        code = "internal"
    raise ValueError(code)


# ---------- the intent ----------

def _strings(value):
    if type(value) is str:
        yield value
    elif type(value) in (dict, list):
        for item in (*value, *value.values()) if type(value) is dict else value:
            yield from _strings(item)


def _checked(intent) -> dict:
    """The intent as the shared validator returns it, without links, markup, hidden characters or secrets."""
    if type(intent) is not dict:
        raise Refused("invalid_request")
    service._plain(intent)
    service._sized(intent, MAX_INTENT)
    intent = service._pure("conversation", "validate", intent)
    service._plain(intent)
    whole = service._sized(intent, MAX_INTENT)
    for text in _strings(intent):
        flat = unicodedata.normalize("NFKC", text)
        if not all(schema.inert(part) for part in re.split(r"[\n\r\t]", flat)) or _LINK.search(flat):
            raise Refused("unsafe_text")
    # The whole document too: a label such as "password" makes its value a secret.
    if secret_text.contains(whole) or any(secret_text.contains(text) for text in _strings(intent)):
        raise Refused("secret")
    return intent


# ---------- the files (inside the store's write lock) ----------

def _bound(store, binding: str) -> str:
    return policy.digest([store["store_id"], store["generation"], binding])


def _load(path: Path) -> dict | None:
    """One waiting proposal, or None when it is absent or damaged. An unsafe file is refused."""
    try:
        raw = permissions.read_private_file(path, limit=MAX_INTENT + 1024)
        doc = json.loads(raw) if raw else None
    except permissions.UnsafeStorage as exc:
        if exc.code != "too_large":
            raise Refused("unsafe_storage") from None
        return None
    except (ValueError, RecursionError):
        return None
    if type(doc) is not dict or set(doc) != {"created", "bound", "intent"} or type(doc["created"]) is not int:
        return None
    return doc


def _add(data: Path, intent: dict, bound: str, now: int) -> str:
    folder = data / storage.DIR_NAME / DIR_NAME
    storage._safe(permissions.make_private_dir, folder)
    _sweep(folder, bound, now)
    ticket = secrets.token_hex(16)
    path = folder / f"{ticket}.json"
    fd = win_io.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(service._json({"created": now, "bound": bound, "intent": intent}).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        win_io.sync_dir(folder, nofollow=True)
    except BaseException:
        os.unlink(path)
        raise
    return ticket


def _files(folder: Path) -> list:
    return [folder / name for name in os.listdir(folder) if _FILE.fullmatch(name)]


def _sweep(folder: Path, bound: str, now: int) -> None:
    """Drop what can no longer be taken, then the oldest until one more fits. A proposal from a slightly later clock
    stays: its writer had the lock first."""
    live = []
    for path in _files(folder):
        doc = _load(path)
        if doc and doc["bound"] == bound and abs(now - doc["created"]) < TTL:
            live.append((doc["created"], os.lstat(path).st_mtime_ns, path))
        else:
            os.unlink(path)
    for _, _, path in sorted(live)[:max(0, len(live) - MAX_WAITING + 1)]:
        os.unlink(path)


def _remove(data: Path, ticket, store, now: int, binding: str | None) -> dict:
    if type(ticket) is not str or not _TICKET.fullmatch(ticket):
        raise Refused("invalid_request")
    folder = data / storage.DIR_NAME / DIR_NAME
    if not os.path.lexists(folder):
        raise Refused("unknown_ticket")
    storage._safe(permissions.check_dir, folder)
    path = folder / f"{ticket}.json"
    doc = _load(path)
    if doc is None:
        raise Refused("unknown_ticket")
    os.unlink(path)                                # gone for good before anyone sees it
    win_io.sync_dir(folder, nofollow=True)
    if binding is None or doc["bound"] != _bound(store, binding):
        raise Refused("unknown_ticket")
    if not doc["created"] <= now < doc["created"] + TTL:
        raise Refused("expired")
    return doc["intent"]


def _end(data, why: Exception, clock, ctx: Context | None = None) -> None:
    """Under HOLD, or with Spaces off, nothing waiting may be used later: remove it. Never follows a link. This may run
    long after the refusal, so the reason and a browser's access must still hold inside this change; otherwise the
    queue may already carry newer proposals. Chat has no ``ctx``."""
    code = getattr(why, "code", None)
    if code not in ("held", "disabled"):
        return
    with contextlib.suppress(Exception):           # best effort: an old proposal is refused by its binding anyway
        with storage.writing(data, fenced=True) as conn:
            store = service._settings(conn)
            if store is None:
                return
            if ctx is not None:
                policy.authorize(ctx, store, need_enabled=code == "held")
            if store["enabled"] if code == "disabled" else not policy.held(data, clock(), policy.review_binding):
                return
            folder = data / storage.DIR_NAME / DIR_NAME
            permissions.check_dir(folder)
            for path in _files(folder):
                os.unlink(path)
