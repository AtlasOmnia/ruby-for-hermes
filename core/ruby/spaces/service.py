"""Ruby Spaces service: the only way to read or change Spaces (contract ``ruby-spaces/v1``).

:func:`handle` takes a trusted context and an untrusted request and always answers with plain JSON data. Changes are
reviewed first: ``preview`` runs the change for real, undoes it and keeps the exact result under a one-time token;
``confirm`` applies that kept change and nothing else. Derived information is read from its source on every ``show``
and is never stored here.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import importlib
import json
import math
import re
import secrets
import sqlite3
from dataclasses import replace

from .. import hold_lock, secrets as secret_text
from . import policy, storage
from .contract import CONTRACT, Context
from .policy import Refused

MAX_SPACES, MAX_ROWS, PAGE = 50, 2000, 50          # archived Spaces count: they are kept, not deleted
MAX_REQUEST, MAX_RESPONSE = 48 * 1024, 1024 * 1024
MAX_DEFINITION, MAX_VALUES, MAX_PROJECTION = 32 * 1024, 12 * 1024, 256 * 1024
MAX_TITLE, MAX_DEPTH, MAX_INT = 100, 16, 2 ** 53 - 1
MAX_REVIEW = 128 * 1024                            # UTF-8 bytes of the text that says what an undo puts back
TOKEN_SECONDS, MAX_PENDING, MAX_RECEIPTS = 120, 32, 500
SOURCES = ("goals", "research")
VISIBILITY = ("always", "weekdays", "weekends", "hidden")
_SPACE, _ROW = re.compile(r"spc_[0-9a-f]{12}", re.ASCII), re.compile(r"rec_[0-9a-f]{12}", re.ASCII)
_TOKEN, _CODE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII), re.compile(r"[a-z][a-z0-9_]{2,47}", re.ASCII)

_CHECKS = {
    "id": lambda v: type(v) is str and _SPACE.fullmatch(v),
    "row": lambda v: type(v) is str and _ROW.fullmatch(v),
    "token": lambda v: type(v) is str and _TOKEN.fullmatch(v),
    "rev": lambda v: type(v) is int and v > 0,
    "offset": lambda v: type(v) is int and v >= 0,
    "archived": lambda v: type(v) is bool,
    "pinned": lambda v: type(v) is bool,
    "visibility": lambda v: type(v) is str and v in VISIBILITY,
    "source": lambda v: type(v) is str and v in SOURCES,
    "text": lambda v: type(v) is str and v.strip(),
    "definition": lambda v: type(v) is dict,
    "values": lambda v: type(v) is dict,
    "change": lambda v: type(v) is dict,
    "identity": lambda v: True,                    # policy.owner_digest has its own refusal
}
_OPS = {"status": (), "enable": (), "disable": (), "tick": (), "list": (), "show": ("id",), "export": ("id",),
        "preview": ("change",), "confirm": ("token",), "cancel": ("token",), "owner": ("identity",),
        "first_preview": ("change",), "first_confirm": ("token",), "first_cancel": ("token",),
        "grant": ("id", "rev", "source"), "revoke": ("id", "rev", "source")}
_OPTIONAL = {"list": ("archived",), "show": ("offset",)}
_KINDS = {"create": ("definition",), "describe": ("text",), "redesign": ("id", "rev", "text"),
          "revise": ("id", "rev", "definition"), "add": ("id", "rev", "values"),
          "update": ("id", "rev", "row", "values"), "remove": ("id", "rev", "row"), "archive": ("id", "rev"),
          "restore": ("id", "rev"), "duplicate": ("id", "rev"), "undo": ("id", "rev"),
          "preferences": ("id", "rev", "pinned", "visibility")}


def handle(ctx: Context, request: dict) -> dict:
    try:
        policy.check_context(ctx)
        if type(request) is dict and request.get("op") in ("assistant", "news"):
            if ctx.actor not in ("desktop", "web"):
                raise Refused("forbidden")
            _plain(request)
            _sized(request, MAX_REQUEST)
            storage.check_workspace(ctx.data)
            return _interactive(ctx, request)
        op = _parse(ctx, request)
        storage.check_workspace(ctx.data)
        return _HANDLERS[op](ctx, request)
    except Refused as exc:
        code = exc.code
        if code == "held" and ctx.actor in ("desktop", "web") and request.get("op") not in policy.FIRST_OPS:
            _forget_held(ctx, exc)
    except sqlite3.Error as exc:
        code = _SQLITE.get((getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF, "storage_error")
    except ImportError:
        code = "unavailable"
    except OSError:
        code = "storage_error"
    except Exception:  # noqa: BLE001 -- the caller gets a fixed code, never an exception or its text
        code = "internal"
    return {"ok": False, "code": code}


_SQLITE = {sqlite3.SQLITE_BUSY: "busy", sqlite3.SQLITE_LOCKED: "busy", sqlite3.SQLITE_FULL: "storage_full",
           sqlite3.SQLITE_CORRUPT: "store_corrupt", sqlite3.SQLITE_NOTADB: "store_corrupt"}


# ---------- strict input ----------

def _forget_held(ctx, reason):
    """Drop what was waiting when HOLD refused this caller. Best effort: what was waiting is refused later by its
    binding, not by this. HOLD may be over by now, so each step asks for access and HOLD again inside its own change,
    and a step that fails neither stops the next one nor changes the refusal."""
    def tickets():
        importlib.import_module(".handoff", __package__)._end(ctx.data, reason, lambda: policy.now(ctx), ctx)

    def news():
        importlib.import_module(".news", __package__)._cancel(ctx)
    for step in (lambda: _forget_reviews(ctx), tickets, news):
        with contextlib.suppress(Exception):
            step()


def _forget_reviews(ctx: Context) -> None:
    """Not :func:`_void`: a new generation would also switch off the daily news settings."""
    with storage.writing(ctx.data, fenced=True) as conn:
        policy.authorize(ctx, _settings(conn))
        if policy.held(ctx.data, policy.now(ctx), policy.review_binding):
            conn.execute("DELETE FROM pending WHERE true")      # without WHERE, SQLite rewrites even an empty table


def _interactive(ctx: Context, request: dict) -> dict:
    # Only an authenticated private view can resolve a suggestion. Any resulting
    # review still uses the ordinary holder-bound, single-use confirmation path.
    def binding(conn, stop):
        state = _settings(conn)
        return state["store_id"], state["generation"], stop

    before, admitted = _read(ctx, binding, with_stop=True), None
    try:
        if request["op"] == "news":
            result = importlib.import_module(".news", __package__).handle(ctx, request)
            if request["action"] != "settings_preview" and result["brief"]:
                result["inbox"] = importlib.import_module(".worker", __package__).read_brief(ctx, request["id"])
        else:
            if set(request) == {"op", "ticket"} and type(request["ticket"]) is str:
                intent, admitted = importlib.import_module(".handoff", __package__).admit(ctx, request["ticket"])
            elif set(request) == {"op", "intent"} and type(request["intent"]) is dict:
                intent = request["intent"]
            else:
                raise Refused("invalid_request")
            result = importlib.import_module(".conversation", __package__).resolve(
                replace(ctx, admitted=admitted), intent)
    except ValueError as exc:
        code = str(exc)
        raise Refused(code if _CODE.fullmatch(code) else "invalid_request") from None
    if before != _read(ctx, binding, with_stop=True):
        raise Refused("forbidden")
    if admitted is not None and admitted != _write(
            ctx, lambda conn, store, now, stop: policy.review_binding(ctx.data, now)):
        raise Refused("unknown_ticket")            # a pause came and went since the ticket was used up
    reply = {"ok": True, "result": result}
    _sized(reply, 1024 * 1024)
    return reply


def _plain(value, depth: int = 0) -> None:
    kind = type(value)
    if (kind in (str, bool, type(None)) or kind is int and abs(value) <= MAX_INT
            or kind is float and math.isfinite(value)):
        return
    if kind not in (dict, list) or depth >= MAX_DEPTH:
        raise Refused("invalid_request")
    if kind is dict and not all(type(key) is str for key in value):
        raise Refused("invalid_request")
    for item in value.values() if kind is dict else value:
        _plain(item, depth + 1)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _sized(value, limit: int) -> str:
    text = _json(value)
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise Refused("invalid_request") from None
    if size > limit:
        raise Refused("too_large")
    return text


def _fields(doc: dict, tag: str, required: tuple, optional: tuple = ()) -> None:
    keys = set(doc) - {tag}
    if not set(required) <= keys <= {*required, *optional} or not all(_CHECKS[key](doc[key]) for key in keys):
        raise Refused("invalid_request")


def _parse(ctx: Context, request) -> str:
    if type(request) is not dict:
        raise Refused("invalid_request")
    _plain(request)
    _sized(request, MAX_REQUEST)
    op = request.get("op")
    if type(op) is not str:
        raise Refused("invalid_request")
    if op not in _OPS:
        raise Refused("unknown_op")
    policy.check_actor(ctx, op)
    _fields(request, "op", _OPS[op], _OPTIONAL.get(op, ()))
    if op in ("preview", "first_preview"):
        kind = request["change"].get("kind")
        if op == "first_preview" and kind not in ("create", "describe"):
            raise Refused("invalid_request")
        if type(kind) is not str or kind not in _KINDS:
            raise Refused("invalid_request")
        _fields(request["change"], "kind", _KINDS[kind])
        if kind == "update" and not request["change"]["values"]:
            raise Refused("invalid_request")
    return op


def _pure(module: str, name: str, *args, **kwargs) -> dict:
    """Call a sibling with copies of its arguments; its ``ValueError`` codes pass through, other text does not."""
    call = getattr(importlib.import_module("." + module, __package__), name)
    try:
        out = call(*(json.loads(_json(a)) if type(a) is dict else a for a in args), **kwargs)
    except ValueError as exc:
        code = str(exc)
        raise Refused(code if _CODE.fullmatch(code) else "invalid_change") from None
    if type(out) is not dict:
        raise Refused("invalid_change")
    return out


def _definition(doc: dict) -> dict:
    doc = _pure("schema", "validate", doc)
    _sized(doc, MAX_DEFINITION)
    if type(doc.get("title")) is not str or not 0 < len(doc["title"]) <= MAX_TITLE:
        raise Refused("invalid_change")
    return doc


def _values(definition: dict, raw: dict, *, partial: bool = False) -> dict:
    """Checked values for exactly the given keys (a validator that adds blanks must not blank stored fields)."""
    got = _pure("schema", "values", definition, raw, partial=partial)
    if not set(raw) <= set(got):
        raise Refused("invalid_change")
    out = {key: got[key] for key in raw}
    _sized(out, MAX_VALUES)
    return out


def _filled(values: dict) -> dict:
    return {key: value for key, value in values.items() if value is not None and value != ""}


# ---------- one authorized read or change ----------

def _settings(conn):
    return conn.execute("SELECT * FROM store").fetchone() if conn is not None else None


def _page_fence(ctx, store):
    """Only an authorized page may arm or recover a news cancellation. Keep HOLD refusal
    precedence for an unauthorized reader, without granting it a cleanup side effect."""
    if ctx.actor in ("web", "desktop") and policy.access_error(ctx, store) is None:
        return importlib.import_module(".news", __package__)._observation(ctx)
    return contextlib.nullcontext()


class _ReadComplete(Exception):
    """Roll back a read reservation rather than invoking the store commit path."""


@contextlib.contextmanager
def _snapshot(ctx):
    if ctx.actor not in ("desktop", "web"):
        with storage.reading(ctx.data) as conn:
            yield conn
        return
    # A shared reader waiting for HOLD could block a fenced writer's COMMIT.
    # Reserve the store first, but never commit a page read.
    with contextlib.suppress(_ReadComplete):
        with storage.writing(ctx.data, fenced=False) as conn:
            if conn is not None:
                conn.execute("PRAGMA query_only = ON")
            yield conn
            raise _ReadComplete


def _read(ctx: Context, work, *, with_stop=False):
    """One snapshot. Fence each page decision, not the work between them."""
    def check():
        at = policy.now(ctx)
        if not fence:
            return policy.gate(ctx.data, at)
        with hold_lock.locked(ctx.data), _page_fence(ctx, store):
            return policy.gate(ctx.data, at)

    with _snapshot(ctx) as conn:
        store = _settings(conn)
        fence = store is not None and ctx.actor in ("desktop", "web")
        if fence:
            # First news creation needs this same store reservation. With no
            # news directory there is nothing to cancel, even at the final gate.
            try:
                (ctx.data / storage.DIR_NAME / "news").lstat()
            except FileNotFoundError:
                fence = False
        stop = check()
        policy.authorize(ctx, store)
        out = work(conn, stop) if with_stop else work(conn)
        check()
        return out


def _write(ctx: Context, work, *, fenced: bool = True, observation=None):
    """``work(conn, settings, now, stop)`` in one transaction. Clock, HOLD and access are read after the lock.
    ``fenced=False`` is only for taking access away, which HOLD never blocks."""
    with storage.writing(ctx.data, fenced=fenced) as conn:
        store = _settings(conn)
        policy.authorize(ctx, store)
        now = policy.now(ctx)
        if not fenced:
            return work(conn, store, now, "")
        with observation(ctx) if observation else _page_fence(ctx, store):
            stop = policy.gate(ctx.data, now)
            return work(conn, store, now, stop)


# ---------- setup (operator) ----------

def _check_absence(ctx: Context, conn) -> None:
    """A missing or empty store cannot certify withdrawal if a review record survives."""
    if conn is not None:
        return
    # Check the name only, never read the binding or follow a dangling link.
    try:
        (ctx.data / storage.DIR_NAME / ".review-epoch").lstat()
    except FileNotFoundError:
        return
    raise Refused("recovery_required")


def _status(ctx: Context, request: dict) -> dict:
    with storage.reading(ctx.data) as conn:
        store = _settings(conn)
        policy.authorize(ctx, store, need_enabled=False)
        _check_absence(ctx, conn)
        if store is None and ctx.actor == "desktop":
            with contextlib.suppress(Refused, OSError, ImportError, AttributeError):
                storage.first_site(ctx.data)
                policy.gate(ctx.data, policy.now(ctx))
                return {**_enabled(False), "first_use": True}
        return _enabled(store is not None and bool(store["enabled"]))


def _enabled(value: bool) -> dict:
    return {"ok": True, "enabled": value, "contract": CONTRACT}


def _void(conn) -> None:
    """Forget every waiting review; tokens from before can no longer match."""
    conn.execute("DELETE FROM pending")
    conn.execute("UPDATE store SET generation = generation + 1")


def _first_change(change: dict) -> dict:
    normalized = _normalize(change, None)
    if importlib.import_module(".news", __package__)._marker(normalized["definition"]):
        raise Refused("invalid_change")
    return normalized


def _first_preview(ctx: Context, request: dict) -> dict:
    storage.first_site(ctx.data)
    policy.gate(ctx.data, policy.now(ctx))
    with hold_lock.locked(ctx.data):
        now = policy.now(ctx)
        token, expires = secrets.token_urlsafe(32), now + TOKEN_SECONDS
        change = _first_change(request["change"])
        bound = policy.first_binding(ctx, now, token, ctx.event, expires, change)
        # Controls retains the binding and the exact change, not the user's words. Only the token goes back
        # as a reference; the HTTP client can never supply a review or a replacement definition on confirm.
        return {"ok": True, "token": token, "summary": _create_summary(change["definition"]),
                "change": change, "expires": expires, "binding": bound}


def _first_finish(ctx: Context, request: dict) -> dict:
    review = ctx.first_review
    if (type(review) is not dict or set(review) != {"event", "binding", "change", "expires"}
            or type(review["event"]) is not str or type(review["binding"]) is not str
            or type(review["expires"]) is not int or type(review["change"]) is not dict):
        raise Refused("unknown_token")
    change = review["change"]
    expires = review["expires"]

    def verify():
        now = policy.now(ctx)
        bound = policy.first_binding(ctx, now, request["token"], review["event"], expires, change)
        if bound != review["binding"]:
            raise Refused("unknown_token")
        if review["event"] == ctx.event:
            raise Refused("new_event_required")
        if not expires - TOKEN_SECONDS <= now < expires:
            raise Refused("expired")

    storage.first_site(ctx.data)
    if request["op"] == "first_cancel":
        with hold_lock.locked(ctx.data):
            verify()
        return {"ok": True}
    with storage.first_store(ctx.data, verify) as conn:
        if (set(change) != {"kind", "definition"} or change["kind"] != "create"
                or _first_change(change) != change):
            raise Refused("invalid_change")
        _new_store(conn, storage.workspace_digest(ctx.data))
        sid, rev, _ = _apply(conn, change, policy.now(ctx))
    return {"ok": True, "id": sid, "rev": rev}


def _new_store(conn, here) -> None:
    conn.execute("INSERT INTO store VALUES (1, 1, 1, ?, ?, NULL)", (secrets.token_hex(32), here))


def _enable(ctx: Context, request: dict) -> dict:
    policy.gate(ctx.data, policy.now(ctx))         # under HOLD not even the folder is made
    here = storage.workspace_digest(ctx.data)
    with storage.writing(ctx.data, fenced=True, create=True) as conn:
        policy.gate(ctx.data, policy.now(ctx))
        store = _settings(conn)
        if store is None:
            _new_store(conn, here)
        elif store["workspace"] != here:           # a copied or moved store: data stays, permissions do not
            conn.execute("DELETE FROM grants")
            conn.execute("DELETE FROM receipts")
            conn.execute("UPDATE store SET enabled = 1, owner = NULL, workspace = ?, store_id = ?",
                         (here, secrets.token_hex(32)))
            _void(conn)
        elif not store["enabled"]:
            conn.execute("UPDATE store SET enabled = 1")
            _void(conn)
    return _enabled(True)


def _disable(ctx: Context, request: dict) -> dict:
    with storage.writing(ctx.data, fenced=False) as conn:
        _check_absence(ctx, conn)
        if conn is not None:
            conn.execute("UPDATE store SET enabled = 0")
            conn.execute("DELETE FROM grants")
            _void(conn)
    return _enabled(False)


def _owner(ctx: Context, request: dict) -> dict:
    identity = request["identity"]
    if identity is None:
        with storage.writing(ctx.data, fenced=False) as conn:
            _check_absence(ctx, conn)
            if conn is not None and _settings(conn)["owner"] is not None:
                conn.execute("UPDATE store SET owner = NULL")
                _void(conn)
        return {"ok": True, "enrolled": False}
    digest = policy.owner_digest(identity)

    def work(conn, store, now, stop):
        if store["owner"] != digest:
            conn.execute("UPDATE store SET owner = ?", (digest,))
            _void(conn)
        return {"ok": True, "enrolled": True}
    return _write(ctx, work)


def _grant(ctx: Context, request: dict) -> dict:
    _read(ctx, lambda conn: _open_space(conn, request))
    if _project(ctx, request["source"]) is None:
        raise Refused("source_unavailable")

    def work(conn, store, now, stop):
        space = _open_space(conn, request)
        conn.execute("INSERT OR REPLACE INTO grants VALUES (?, ?, ?, NULL)",
                     (space["id"], request["source"], secrets.token_hex(16)))
        return {"ok": True, "id": space["id"], "rev": _bump(conn, space, now)}
    return _write(ctx, work)


def _revoke(ctx: Context, request: dict) -> dict:
    def work(conn, store, now, stop):
        space = _space(conn, request["id"], request["rev"])
        if not conn.execute("DELETE FROM grants WHERE space = ? AND source = ?",
                            (space["id"], request["source"])).rowcount:
            raise Refused("not_granted")
        return {"ok": True, "id": space["id"], "rev": _bump(conn, space, now)}
    return _write(ctx, work, fenced=False)


# ---------- reading ----------

def _space(conn, sid: str, rev: int | None = None):
    row = conn.execute("SELECT * FROM spaces WHERE id = ?", (sid,)).fetchone()
    if row is None:
        raise Refused("not_found")
    if rev is not None and row["rev"] != rev:
        raise Refused("stale")
    return row


def _open_space(conn, change: dict):
    space = _space(conn, change["id"], change["rev"])
    if space["archived"]:
        raise Refused("archived")
    return space


def _load(text: str) -> dict:
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if type(doc) is not dict:
        raise Refused("store_corrupt")
    return doc


def _summary(space) -> dict:
    return {"id": space["id"], "title": space["title"], "rev": space["rev"], "archived": bool(space["archived"]),
            "pinned": bool(space["pinned"]), "visibility": space["visibility"]}


def _list(ctx: Context, request: dict) -> dict:
    rows = _read(ctx, lambda conn: conn.execute("SELECT * FROM spaces WHERE archived = ? ORDER BY pinned DESC, seq",
                                                (request.get("archived", False),)).fetchall())
    return {"ok": True, "spaces": [_summary(row) for row in rows]}


def _export(ctx: Context, request: dict) -> dict:
    definition = _read(ctx, lambda conn: _load(_space(conn, request["id"])["definition"]))
    return {"ok": True, "definition": _pure("templates", "export", definition)}


def _show(ctx: Context, request: dict) -> dict:
    sid, offset = request["id"], request.get("offset", 0)

    def grant(conn):
        _space(conn, sid)
        return conn.execute("SELECT g.source, g.epoch FROM grants g JOIN spaces s ON s.id = g.space "
                            "WHERE s.id = ? AND NOT s.archived", (sid,)).fetchone()
    before = _read(ctx, grant)
    projection = _project(ctx, before["source"]) if before is not None else None

    def detail(conn):       # a second look: access, the grant and the rows as they are after the source was read
        after = grant(conn)
        same = before is not None and after is not None and after["epoch"] == before["epoch"]
        return _detail(conn, _space(conn, sid), offset, projection if same else None)
    return {"ok": True, "space": _read(ctx, detail)}


def _detail(conn, space, offset: int, projection) -> dict:
    total = conn.execute("SELECT count(*) FROM records WHERE space = ?", (space["id"],)).fetchone()[0]
    out = {**_summary(space), "definition": _load(space["definition"]), "rows": [], "total": total, "offset": offset,
           "updated": space["updated"], "projection": projection}
    room = MAX_RESPONSE - 1024 - len(json.dumps(out))
    for row in conn.execute("SELECT id, vals FROM records WHERE space = ? ORDER BY position LIMIT ? OFFSET ?",
                            (space["id"], PAGE, min(offset, MAX_INT))):
        item = {"id": row["id"], "values": _load(row["vals"])}
        room -= len(json.dumps(item)) + 2
        if room < 0:        # a shorter page; the next one starts at offset + len(rows)
            break
        out["rows"].append(item)
    return out


# ---------- derived information ----------

def _project(ctx: Context, source: str) -> dict | None:
    """What the source says now, or None when it is unavailable, withdrawn or not exactly the agreed shape."""
    now = policy.now(ctx)
    # Resolve through the active module registry, not a cached package attribute.
    # Keep the canonical name visible to the mission snapshot dependency scanner.
    refresh = (importlib.import_module("ruby.spaces.refresh") if __package__ == "ruby.spaces"
               else importlib.import_module(".refresh", __package__))
    try:
        got = refresh.project(ctx.data, source, now)
    except Exception:  # noqa: BLE001 -- a source that fails is unavailable; its error may hold private text
        return None
    if type(got) is not dict or set(got) != {"source", "as_of", "items"} or got["source"] != source \
            or type(got["as_of"]) is not int or not 0 <= got["as_of"] <= now or type(got["items"]) is not list:
        return None
    for item in got["items"]:
        if type(item) is not dict or set(item) != {"title", "status"} or not all(type(v) is str for v in item.values()):
            return None
    if len(json.dumps(got)) > MAX_PROJECTION:
        return None
    items = [dict(item) for item in got["items"] if not any(secret_text.contains(v) for v in item.values())]
    return {"source": source, "as_of": got["as_of"], "items": items}


def _tick(ctx: Context, request: dict) -> dict:
    """Look at each granted source once and count the Spaces for which it now says something else. Only a keyed
    digest is kept. Sources are read before the transaction; a grant that changed meanwhile is skipped."""
    def due(conn):
        jobs = conn.execute("SELECT g.* FROM grants g JOIN spaces s ON s.id = g.space WHERE NOT s.archived").fetchall()
        old = conn.execute("SELECT count(*) FROM pending WHERE expires <= ?", (policy.now(ctx),)).fetchone()[0]
        return _settings(conn)["store_id"], jobs, old
    store_id, jobs, old = _read(ctx, due)
    markers = {}
    for source in sorted({job["source"] for job in jobs}):
        seen = _project(ctx, source)
        markers[source] = seen and hmac.new(bytes.fromhex(store_id), _json([source, seen["items"]]).encode(
            "utf-8", "surrogatepass"), hashlib.sha256).hexdigest()
    changed = [job for job in jobs if job["marker"] != markers[job["source"]]]
    if not changed and not old:
        return {"ok": True, "refreshed": 0}

    def work(conn, store, now, stop):
        conn.execute("DELETE FROM pending WHERE expires <= ?", (now,))
        count = 0
        for job in changed:
            marker = markers[job["source"]]
            done = conn.execute("UPDATE grants SET marker = ? WHERE space = ? AND epoch = ? AND space IN "
                                "(SELECT id FROM spaces WHERE NOT archived)",
                                (marker, job["space"], job["epoch"])).rowcount
            count += done if marker else 0
        return {"ok": True, "refreshed": count}
    return _write(ctx, work)


# ---------- review and confirm ----------

def _issue(conn, ctx: Context, store, now: int, bound: str, token: str, change: dict) -> int:
    """Keep a bounded review in the same database as the eventual change."""
    expires = now + TOKEN_SECONDS
    conn.execute("DELETE FROM pending WHERE expires <= ? OR rowid NOT IN "
                 "(SELECT rowid FROM pending ORDER BY rowid DESC LIMIT ?)", (now, MAX_PENDING - 1))
    conn.execute("INSERT INTO pending VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (policy.digest(token), policy.holder(ctx), policy.digest(ctx.event), store["generation"], bound,
                  _json(change), now, expires))
    return expires


def _preview(ctx: Context, request: dict) -> dict:
    change = request["change"]
    current = _read(ctx, lambda conn: _load(_space(conn, change["id"], change["rev"])["definition"])
                    if "id" in change else None)
    change = _normalize(change, current)
    token = secrets.token_urlsafe(32)

    def work(conn, store, now, stop):
        conn.execute("SAVEPOINT trial")
        _, _, summary = _apply(conn, change, now)
        conn.execute("ROLLBACK TO trial")
        conn.execute("RELEASE trial")
        # A ticket's own review has to be made under the binding the ticket was accepted under.
        bound = policy.review_binding(ctx.data, now, issue=ctx.admitted is None)
        if ctx.admitted is not None and bound != ctx.admitted:
            raise Refused("unknown_ticket")
        expires = _issue(conn, ctx, store, now, bound, token, change)
        return {"ok": True, "token": token, "summary": summary, "change": change, "expires": expires}
    return _write(ctx, work)


def _normalize(change: dict, current: dict | None) -> dict:
    """The exact change that will be shown and, once confirmed, applied. Words become a definition here, once."""
    kind = change["kind"]
    if kind == "describe":
        return {"kind": "create", "definition": _definition(_pure("builder", "build", change["text"]))}
    if kind == "redesign":
        return {"kind": "revise", "id": change["id"], "rev": change["rev"],
                "definition": _definition(_pure("builder", "build", change["text"], current))}
    if kind in ("create", "revise"):
        return {**change, "definition": _definition(change["definition"])}
    if kind == "add":
        return {**change, "values": _filled(_values(current, change["values"]))}
    if kind == "update":
        return {**change, "values": _values(current, change["values"], partial=True)}
    return dict(change)


def _take(conn, ctx: Context, token: str, store, now: int) -> tuple:
    """Use up a review: ``(pending row, None)`` or ``(None, refusal code)``. Only its own proposing event leaves it
    waiting; any other mismatch ends it for good."""
    key, holder, bound = policy.digest(token), policy.holder(ctx), policy.review_binding(ctx.data, now)
    row = conn.execute("SELECT * FROM pending WHERE token = ?", (key,)).fetchone()
    if row is None:
        past = conn.execute("SELECT outcome FROM receipts WHERE token = ? AND holder = ?", (key, holder)).fetchone()
        return None, past["outcome"] if past else "unknown_token"
    if row["holder"] == holder and row["event"] == policy.digest(ctx.event):
        raise Refused("new_event_required")
    conn.execute("DELETE FROM pending WHERE token = ?", (key,))
    if row["holder"] != holder or row["generation"] != store["generation"] or row["stop"] != bound:
        return None, "unknown_token"
    if not row["created"] <= now < row["expires"]:
        return None, "expired"
    return row, None


def _receipt(conn, row, outcome: str) -> None:
    conn.execute("INSERT INTO receipts VALUES (?, ?, ?)", (row["token"], row["holder"], outcome))
    conn.execute("DELETE FROM receipts WHERE rowid NOT IN (SELECT rowid FROM receipts ORDER BY rowid DESC LIMIT ?)",
                 (MAX_RECEIPTS,))


def _confirm(ctx: Context, request: dict) -> dict:
    def work(conn, store, now, stop):
        row, code = _take(conn, ctx, request["token"], store, now)
        if code:
            return {"ok": False, "code": code}
        conn.execute("SAVEPOINT change")
        try:
            sid, rev, _ = _apply(conn, _load(row["change"]), now)
        except Refused as exc:                     # the review stays used up, the change does not happen
            conn.execute("ROLLBACK TO change")
            conn.execute("RELEASE change")
            return {"ok": False, "code": exc.code}
        conn.execute("RELEASE change")
        _receipt(conn, row, "already_applied")
        return {"ok": True, "id": sid, "rev": rev}
    return _write(ctx, work)


def _cancel(ctx: Context, request: dict) -> dict:
    def work(conn, store, now, stop):
        row, code = _take(conn, ctx, request["token"], store, now)
        if code:
            return {"ok": False, "code": code}
        _receipt(conn, row, "cancelled")
        return {"ok": True}
    return _write(ctx, work)


# ---------- changes (inside the caller's transaction) ----------

def _create_summary(doc: dict) -> str:
    return (f'Create "{doc["title"]}" with fields {_names(f["label"] for f in doc["fields"])} '
            f'and {len(doc["widgets"])} widget{ "" if len(doc["widgets"]) == 1 else "s"}.')


def _apply(conn, change: dict, now: int) -> tuple:
    """Apply one normalized change: ``(space id, new revision, what it does in words)``."""
    kind = change["kind"]
    if kind == "create":
        doc = change["definition"]
        sid = _insert(conn, doc, now)
        return sid, 1, _create_summary(doc)
    space = _space(conn, change["id"], change["rev"])
    if kind == "duplicate":
        return _duplicate(conn, space, now)
    if space["archived"] and kind not in ("restore", "undo"):
        raise Refused("archived")
    inverse, text = _CHANGES[kind](conn, space, change)
    if kind == "revise" and space["title"] == "Tech News":
        marker = importlib.import_module(".news", __package__)._marker
        if marker(_load(space["definition"])) and not marker(change["definition"]):
            text = "This replaces the Tech News front page with a table. Headline updates and briefs will stop. " + text
    if inverse is None:
        conn.execute("DELETE FROM undo WHERE space = ?", (space["id"],))
    else:
        conn.execute("INSERT OR REPLACE INTO undo VALUES (?, ?, ?)", (space["id"], kind, _json(inverse)))
    return space["id"], _bump(conn, space, now), text


def _bump(conn, space, now: int) -> int:
    conn.execute("UPDATE spaces SET rev = rev + 1, updated = ? WHERE id = ?", (now, space["id"]))
    return space["rev"] + 1


def _insert(conn, definition: dict, now: int) -> str:
    count, last = conn.execute("SELECT count(*), coalesce(max(seq), 0) FROM spaces").fetchone()
    if count >= MAX_SPACES:
        raise Refused("space_limit")
    sid = "spc_" + secrets.token_hex(6)
    conn.execute("INSERT INTO spaces VALUES (?, ?, ?, ?, 1, 0, 0, 'always', ?)",
                 (sid, last + 1, definition["title"], _json(definition), now))
    return sid


def _duplicate(conn, space, now: int) -> tuple:
    definition = _load(space["definition"])
    definition["title"] = definition["title"][:MAX_TITLE - 7] + " (copy)"
    definition = _definition(definition)
    sid = _insert(conn, definition, now)
    rows = conn.execute("SELECT position, vals FROM records WHERE space = ?", (space["id"],)).fetchall()
    conn.executemany("INSERT INTO records VALUES (?, ?, ?, ?)",
                     (("rec_" + secrets.token_hex(6), sid, row["position"], row["vals"]) for row in rows))
    return sid, 1, (f'Copy "{space["title"]}" and its {len(rows)} entries to "{definition["title"]}". '
                    "Connected sources are not copied.")


def _record(conn, space, change: dict):
    row = conn.execute("SELECT * FROM records WHERE id = ? AND space = ?", (change["row"], space["id"])).fetchone()
    if row is None:
        raise Refused("row_not_found")
    return row


def _revise(conn, space, change: dict) -> tuple:
    old, new = _load(space["definition"]), change["definition"]
    was, will = ({f["key"]: f for f in doc["fields"]} for doc in (old, new))
    for row in conn.execute("SELECT vals FROM records WHERE space = ?", (space["id"],)):
        values = _load(row["vals"])
        for key in values:
            kinds = {was[key]["type"], will[key]["type"]} if key in will else set()
            if not kinds or len(kinds) > 1 and "money" in kinds:      # 5 units must not turn into 5 cents
                raise Refused("data_loss")
        try:
            kept = _values(new, values)
        except Refused:
            raise Refused("data_loss") from None
        if _json(kept) != _json(values):
            raise Refused("data_loss")
    conn.execute("UPDATE spaces SET title = ?, definition = ? WHERE id = ?", (new["title"], _json(new), space["id"]))
    added, gone = [[a[k]["label"] for k in a if k not in b] for a, b in ((will, was), (was, will))]
    text = f'Change the layout of "{space["title"]}"'
    if new["title"] != space["title"]:
        text += f' and rename it "{new["title"]}"'
    text += "." + (f" New fields: {_names(added)}." if added else "") + (f" Removed empty fields: {_names(gone)}."
                                                                          if gone else "")
    return {"definition": old}, text


def _add(conn, space, change: dict) -> tuple:
    count, last = conn.execute("SELECT count(*), coalesce(max(position), 0) FROM records WHERE space = ?",
                               (space["id"],)).fetchone()
    if count >= MAX_ROWS:
        raise Refused("row_limit")
    rid = "rec_" + secrets.token_hex(6)
    conn.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (rid, space["id"], last + 1, _json(change["values"])))
    return {"row": rid}, f'Add to "{space["title"]}": {_words(space, change["values"])}.'


def _update(conn, space, change: dict) -> tuple:
    row = _record(conn, space, change)
    old = _load(row["vals"])
    new = _values(_load(space["definition"]), _filled({**old, **change["values"]}))
    conn.execute("UPDATE records SET vals = ? WHERE id = ?", (_json(new), row["id"]))
    before = {key: old.get(key) for key in change["values"]}
    text = f'Update an entry in "{space["title"]}": {_words(space, change["values"])} (was {_words(space, before)}).'
    return {"row": row["id"], "vals": old}, text


def _remove(conn, space, change: dict) -> tuple:
    row = _record(conn, space, change)
    old = _load(row["vals"])
    conn.execute("DELETE FROM records WHERE id = ?", (row["id"],))
    return ({"row": row["id"], "position": row["position"], "vals": old},
            f'Remove from "{space["title"]}": {_words(space, old)}.')


def _archive(conn, space, change: dict) -> tuple:
    conn.execute("UPDATE spaces SET archived = 1 WHERE id = ?", (space["id"],))
    return {"archived": 0}, f'Archive "{space["title"]}". Its entries are kept.'


def _restore(conn, space, change: dict) -> tuple:
    if not space["archived"]:
        raise Refused("not_archived")
    conn.execute("UPDATE spaces SET archived = 0 WHERE id = ?", (space["id"],))
    return {"archived": 1}, f'Restore "{space["title"]}" from the archive.'


def _preferences(conn, space, change: dict) -> tuple:
    conn.execute("UPDATE spaces SET pinned = ?, visibility = ? WHERE id = ?",
                 (change["pinned"], change["visibility"], space["id"]))
    text = f'{"Pin" if change["pinned"] else "Do not pin"} "{space["title"]}"; show it: {change["visibility"]}.'
    return {"pinned": space["pinned"], "visibility": space["visibility"]}, text


def _undo(conn, space, change: dict) -> tuple:
    last = conn.execute("SELECT * FROM undo WHERE space = ?", (space["id"],)).fetchone()
    if last is None:
        raise Refused("nothing_to_undo")
    sid, kind, old = space["id"], last["kind"], _load(last["inverse"])
    shown = None
    if kind == "revise":
        conn.execute("UPDATE spaces SET title = ?, definition = ? WHERE id = ?",
                     (old["definition"]["title"], _json(old["definition"]), sid))
        exact = {"definition": old["definition"]}
    elif kind == "add":
        shown = _load(_record(conn, space, old)["vals"])
        conn.execute("DELETE FROM records WHERE id = ?", (old["row"],))
        exact = {"row": old["row"], "values": shown}
    elif kind == "update":
        now = _load(_record(conn, space, old)["vals"])
        conn.execute("UPDATE records SET vals = ? WHERE id = ?", (_json(old["vals"]), old["row"]))
        shown = {**dict.fromkeys(now), **old["vals"]}          # a field filled in since then becomes empty again
        exact = {"row": old["row"], "values": old["vals"]}
    elif kind == "remove":
        conn.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (old["row"], sid, old["position"], _json(old["vals"])))
        shown = old["vals"]
        exact = {"row": old["row"], "position": old["position"], "values": shown}
    elif kind == "preferences":
        conn.execute("UPDATE spaces SET pinned = ?, visibility = ? WHERE id = ?",
                     (old["pinned"], old["visibility"], sid))
        exact = {"pinned": bool(old["pinned"]), "visibility": old["visibility"]}
    else:
        conn.execute("UPDATE spaces SET archived = ? WHERE id = ?", (old["archived"], sid))
        exact = {"archived": bool(old["archived"])}
    return None, _undo_review(space, kind, shown, exact)


def _undo_review(space, kind: str, shown: dict | None, exact: dict) -> str:
    """Everything an undo does, in words and then as the exact record. Never shortened: too long is refused."""
    text = f'Undo the last change to "{space["title"]}": {_UNDONE[kind]}'
    note = ""
    if shown is not None:
        text += f' {exact["row"]} ({_words(space, shown, MAX_REVIEW)})'
        if any(f["type"] == "money" and f["key"] in shown for f in _load(space["definition"])["fields"]):
            note = " (money in cents)"
    record = {"space": space["id"], "rev": space["rev"], "undo": kind, **exact}
    text += f".\nExact record{note}:\n" + json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2)
    if len(text.encode("utf-8")) > MAX_REVIEW:
        raise Refused("too_large")
    return text


_CHANGES = {"revise": _revise, "add": _add, "update": _update, "remove": _remove, "archive": _archive,
            "restore": _restore, "preferences": _preferences, "undo": _undo}
_UNDONE = {"revise": "go back to the previous layout", "add": "remove the added entry",
           "update": "put back the entry's earlier values", "remove": "put back the removed entry",
           "archive": "take it out of the archive", "restore": "archive it again",
           "preferences": "put back the earlier display settings"}


# ---------- the review in words ----------

def _short(text: str, limit: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _names(labels) -> str:
    return ", ".join(_short(label) for label in labels)


def _words(space, values: dict, limit: int = 60) -> str:
    parts = []
    for field in _load(space["definition"])["fields"]:
        if field["key"] in values:
            value = values[field["key"]]
            if value is None or value == "":
                text = "empty"
            elif type(value) is bool:
                text = "yes" if value else "no"
            elif field["type"] == "money":
                text = f'{"-" if value < 0 else ""}{abs(value) // 100}.{abs(value) % 100:02d}'
            else:
                text = _short(str(value), limit)
            parts.append(f'{_short(field["label"], limit)}: {text}')
    return "; ".join(parts) or "an empty entry"


_HANDLERS = {"status": _status, "enable": _enable, "disable": _disable, "owner": _owner, "grant": _grant,
             "revoke": _revoke, "list": _list, "show": _show, "export": _export, "preview": _preview,
             "first_preview": _first_preview, "first_confirm": _first_finish, "first_cancel": _first_finish,
             "confirm": _confirm, "cancel": _cancel, "tick": _tick}
