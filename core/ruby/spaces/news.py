"""The Tech News Space: kept headlines, saved copies, settings and the background worker.

:func:`handle` answers a signed-in browser or desktop and never fetches: ``refresh`` only queues. :func:`run_due` is
the worker, started explicitly by the parent, never by the dashboard. It fetches what was queued, and at 07:00 in the
chosen zone what was opted in to. It sends only through the ``deliver`` it is given.

State is one row per Space in ``<workspace>/spaces/news/news.sqlite3``, created by the first review or change. It is read and
written only inside a transaction of the Spaces store (:mod:`ruby.spaces.storage`), so access, HOLD, STOP, the account
and the Space itself cannot change between the check and the commit. Lock order: Spaces store, HOLD, this file.
Collecting and delivering happen outside every transaction and are fenced by a claim.

A row belongs to one store, account and store generation. After a disable or an account change nothing in it runs until
the settings are saved again; another account sees none of it. Errors are ``ValueError`` with a fixed code.

Interests are the owner's own words. They are kept in that row, matched on this computer by
:mod:`ruby.spaces.relevance` and shown only in the signed-in FEED: never to a collector, a brief, a log or a counter.
"""
from __future__ import annotations

import base64
import importlib
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
import zoneinfo
from contextlib import contextmanager, suppress
from datetime import datetime, time as clock_time, timezone
from pathlib import Path

from .. import win_io
from ..missions import permissions
from ..secrets import contains as _has_secret
from . import policy, service, storage
from .contract import CONTRACT, Context
from .policy import Refused

FOCUSES = ("top", "ai_only", "ai_startups", "gadgets")
HOUR = 7
MAX_STORIES, MAX_SAVED, MAX_STORY = 60, 200, 3500     # JSON bytes per story; all together fit one response
MAX_THUMBNAILS, MAX_THUMBNAIL = 10, 16000             # characters of base64 each
MAX_INTERESTS, MAX_HIGHLIGHTS, MAX_REASON = 8, 3, 300
RESERVE = 32 * 1024                                   # of one response: the kept brief and what is wrapped around it
QUEUE_SECONDS, LEASE_SECONDS = 3600, 600              # how long a queued refresh and one running fetch stay valid
BACKOFF, MAX_BACKOFF = 900, 7200                      # automatic retries: 15 min, doubling, at most 2 hours apart
BRIEF_SECONDS, BRIEF_TRIES, BRIEF_STORIES = 5 * 3600, 3, 5      # a morning brief is not sent after noon
VERSION, REVIEW_VERSION = 1, 2
_REVIEWS = [sql for sql in storage.DDL if sql.startswith(("CREATE TABLE pending(", "CREATE TABLE receipts("))]
DDL = "CREATE TABLE feeds(space TEXT PRIMARY KEY, version INTEGER NOT NULL CHECK (version > 0), doc TEXT NOT NULL)"

STORY = {"id": str, "title": str, "summary": str, "category": str, "source": str, "url": str, "published": int}
_IDLE = {"queued": 0, "bound": "", "claim": "", "claimed": 0, "failures": 0, "retry": 0}
_FRESH = {"store": "", "owner": "", "generation": 0, "focus": "", "daily": False, "brief": False, "zone": "UTC",
          "updated": 0, "error": "", "stories": [], "saved": [], "brief_day": "", "brief_tries": 0,
          "brief_done": False, "interests": [], "zone_set": False, "thumbnails": {}, **_IDLE}
_ADDED = ("interests", "zone_set", "thumbnails")      # missing, all together, in rows kept before these existed
_FIELDS = {"read": {}, "refresh": {"version": int}, "save": {"version": int, "story": str},
           "unsave": {"version": int, "story": str},
           "settings_confirm": {"token": str},
           "settings_preview": {"version": int, "focus": str, "daily": bool, "brief": bool, "zone": str}}
_STORY_ID = re.compile(r"[0-9a-f]{64}", re.ASCII)
_LINK = re.compile(r"\bwww\.|\.\w{2,}/|\.(?:com|org|gov|edu|info|dev|app|xyz)\b", re.I)
_COUNTERS = ("fetched", "failed", "discarded", "cancelled", "briefs", "briefs_failed", "briefs_unconfigured")


@contextmanager
def _fixed_codes():
    try:
        yield
        return
    except Refused as exc:
        code = exc.code
    except sqlite3.Error as exc:
        code = service._SQLITE.get((getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF, "storage_error")
    except OSError:
        code = "storage_error"
    except Exception:  # noqa: BLE001 -- the caller gets a fixed code, never an exception or its text
        code = "internal"
    raise ValueError(code) from None


# ---------- the private file ----------

def _locate(data: Path, *, create: bool) -> Path | None:
    folder = data / storage.DIR_NAME / "news"
    path = folder / "news.sqlite3"
    if create:
        storage._safe(permissions.make_private_dir, folder)
        try:
            os.close(win_io.open_file(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
        except OSError:
            raise Refused("unsafe_storage") from None
    elif not os.path.lexists(folder):
        return None
    storage._safe(permissions.check_dir, folder)
    if any(os.path.lexists(folder / (path.name + suffix)) for suffix in ("-wal", "-shm")):
        raise Refused("unsafe_storage")
    storage._check_journal(folder / (path.name + "-journal"))
    if not storage._safe(permissions.check_file, path):
        return None
    head = storage._header(path)
    if not head:
        return path if create else None
    if len(head) < 100 or not head.startswith(b"SQLite format 3\0"):
        raise Refused("store_corrupt")
    if head[18:20] != b"\1\1":
        raise Refused("unsupported_store")
    return path


@contextmanager
def _db(data: Path, *, write: bool = False, create: bool = False):
    """The news rows, or None when nothing was ever kept. Only inside a transaction of the Spaces store."""
    path = _locate(data, create=create)
    if path is None:
        yield None
        return
    known = storage._identity(path)
    try:
        conn = storage._begin(path, "rw" if write else "ro")
    except sqlite3.OperationalError as exc:
        if write or exc.sqlite_errorcode & 0xFF not in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN):
            raise
        storage._recover(path)                     # a writer died; go back to its last completed change
        conn = storage._begin(path, "ro")
    try:
        found = [row[0] for row in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL")]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if not found and not version:
            if not create:
                yield None
                return
            conn.execute(DDL)
            conn.execute(f"PRAGMA user_version = {VERSION}")
        elif (version, found) not in ((VERSION, [DDL]), (REVIEW_VERSION, [DDL, *_REVIEWS])):
            raise Refused("unsupported_store")
        yield conn
        if write:
            storage._finish(conn, path, known)
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()


def _typed(doc, like: dict) -> bool:
    return type(doc) is dict and {key: type(value) for key, value in doc.items()} == like


def _row(news, sid: str) -> tuple | None:
    if news is None:
        return None
    row = news.execute("SELECT version, doc FROM feeds WHERE space = ?", (sid,)).fetchone()
    if row is None:
        return None
    doc = service._load(row["doc"])
    if not any(key in doc for key in _ADDED):       # UTC was the default then: a choice only if something ran on it
        doc.update(interests=[], thumbnails={},
                   zone_set=doc.get("zone") != "UTC" or bool(doc.get("daily") or doc.get("brief")))
    shape = {key: type(value) for key, value in _FRESH.items()}
    if "coverage" in doc:  # absent until the first coverage change (legacy inbox binding)
        shape["coverage"] = str
        if not isinstance(doc["coverage"], str) or not re.fullmatch(r"[0-9a-f]{32}", doc["coverage"]):
            raise Refused("store_corrupt")
    if not _typed(doc, shape) \
            or not all(_typed(story, STORY) for story in doc["stories"] + doc["saved"]) \
            or len(doc["interests"]) > MAX_INTERESTS \
            or not all(type(name) is str and 2 <= len(name) <= 48 for name in doc["interests"]):
        raise Refused("store_corrupt")
    return row["version"], doc


def _keep(news, sid: str, version: int, doc: dict) -> None:
    news.execute("INSERT INTO feeds VALUES (?, ?, ?) ON CONFLICT (space) DO UPDATE SET version = excluded.version, "
                 "doc = excluded.doc", (sid, version, service._json({**doc, "thumbnails": _thumbnails(doc)})))


def _thumbnails(doc: dict) -> dict:
    """The usable pictures of stories that are still shown: the page first, then saved copies."""
    ids = dict.fromkeys(story["id"] for story in doc["stories"] + doc["saved"])
    good = [sid for sid in ids if _jpeg(doc["thumbnails"].get(sid))]
    return {sid: doc["thumbnails"][sid] for sid in good[:MAX_THUMBNAILS]}


def _jpeg(text) -> bool:
    """Whether ``text`` is the one canonical base64 form of something that starts and ends as a JPEG."""
    if type(text) is not str or not 0 < len(text) <= MAX_THUMBNAIL:
        return False
    try:
        raw = base64.b64decode(text, validate=True)
    except ValueError:
        return False
    return raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9") and base64.b64encode(raw).decode() == text


# ---------- what a Space's news is right now ----------

def _marker(definition: dict) -> str | None:
    """The coverage named by a Tech News definition; None for every other Space."""
    for focus in FOCUSES:
        if definition == {"schema": CONTRACT, "title": "Tech News",
                          "fields": [{"key": "tech_news_" + focus, "label": "Coverage", "type": "text"}],
                          "widgets": [{"type": "table", "title": "Headlines"}]}:
            return focus
    return None


def _state(conn, store, news, sid: str, stop: str) -> tuple:
    """``(version, state, bound)`` as it counts for this store, account and Space. ``bound`` ties queued work to the
    Space's revision and the last STOP, so an archive and restore in between ends it too."""
    space = service._space(conn, sid)
    focus = _marker(service._load(space["definition"]))
    if focus is None:
        raise Refused("not_news")
    bound = f'{space["rev"]}:{stop}'
    here = {"store": store["store_id"], "owner": store["owner"] or "", "generation": store["generation"]}
    version, doc = _row(news, sid) or (0, None)
    if doc is None or doc["store"] != here["store"] or doc["owner"] not in ("", here["owner"]):
        return version + 1, {**_FRESH, **here, "focus": focus}, bound
    if doc["generation"] != here["generation"]:
        return version + 1, {**doc, **here, **_IDLE, "daily": False, "brief": False}, bound
    return version, doc, bound


def _pending(doc: dict, bound: str, now: int) -> bool:
    return bool(doc["queued"]) and doc["bound"] == bound and 0 <= now - doc["queued"] < QUEUE_SECONDS


def _view(version: int, doc: dict, bound: str, now: int) -> dict:
    pending, error = _pending(doc, bound, now), doc["error"]
    if doc["queued"] and not pending:
        error = "refresh_expired" if doc["bound"] == bound else "refresh_cancelled"
    elif not error and _zone(doc["zone"]) is None:
        error = "unknown_timezone"
    feed = {**{key: doc[key] for key in ("focus", "daily", "brief", "zone", "zone_set", "interests")},
            "version": version, "updated": doc["updated"], "pending": pending, "error": error,
            "stories": doc["stories"], "saved": doc["saved"], "highlights": _highlights(doc)}
    room, thumbnails = service.MAX_RESPONSE - RESERVE - len(json.dumps(feed)), {}
    for sid, image in _thumbnails(doc).items():     # pictures only fill what the text leaves free
        room -= len(image) + 80
        if room < 0:
            break
        thumbnails[sid] = image
    return {**feed, "thumbnails": thumbnails}


def _highlights(doc: dict) -> list:
    """Why a headline on the page may matter to the owner, worked out on this computer."""
    try:
        relevance = importlib.import_module(".relevance", __package__)
    except ImportError:
        return []
    shown = {story["id"] for story in doc["stories"]}
    return [item for item in relevance.highlights(doc["stories"], doc["saved"], doc["interests"])
            if _typed(item, {"id": str, "reason": str}) and item["id"] in shown
            and 0 < len(item["reason"]) <= MAX_REASON][:MAX_HIGHLIGHTS]


def _zone(name: str):
    if name == "UTC":
        return timezone.utc
    try:
        return zoneinfo.ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def _morning(name: str, now: int) -> tuple | None:
    """``(07:00 as Unix seconds, local date)`` once it is 07:00 there today, else None."""
    zone = _zone(name)
    if zone is None:
        return None
    day = datetime.fromtimestamp(now, zone).date()
    at = int(datetime.combine(day, clock_time(HOUR), zone).timestamp())
    return (at, day.isoformat()) if now >= at else None


# ---------- browser and desktop ----------

def handle(ctx: Context, request: dict) -> dict:
    """One ``{"op": "news", "id", "action", ...}`` request -> FEED or a settings review."""
    with _fixed_codes():
        action = _check(request)
        sid = request["id"]
        _show(ctx, sid)
        if ctx.actor not in ("web", "desktop"):
            raise Refused("forbidden")
        feed = _read(ctx, sid) if action == "read" else _change(ctx, sid, request)
        _show(ctx, sid)
        return feed


def _check(request) -> str:
    action = request.get("action") if type(request) is dict else None
    if type(action) is not str or action not in _FIELDS:
        raise Refused("invalid_request")
    fields = {"op": str, "id": str, "action": str, **_FIELDS[action]}
    if action == "settings_preview" and "interests" in request:
        fields["interests"] = list
    if not _typed(request, fields) or request["op"] != "news":
        raise Refused("invalid_request")
    if "story" in request and not _STORY_ID.fullmatch(request["story"]):
        raise Refused("invalid_request")
    if action == "settings_confirm" and not service._CHECKS["token"](request["token"]):
        raise Refused("invalid_request")
    if action == "settings_preview":
        if request["focus"] not in FOCUSES:
            raise Refused("invalid_request")
        if request["zone"] != "UTC" and request["zone"] not in zoneinfo.available_timezones():
            raise Refused("unknown_timezone")
        _interests(request.get("interests", []))
    return action


def _interests(names: list) -> list:
    """Short plain names of projects or topics, repeats left out. Links, commands and secrets are refused."""
    out = {}
    for name in names:
        name = " ".join(unicodedata.normalize("NFC", name).split()) if type(name) is str else ""
        if not 2 <= len(name) <= 48 or not any(c.isalpha() for c in name) or _LINK.search(name) or _has_secret(name) \
                or not all(word == "&" or word.casefold() == ".net" or word[0].isalnum() and all(
                    c in ".+#&/'’-" or unicodedata.category(c)[0] in "LMN" for c in word) for word in name.split()):
            raise Refused("invalid_interests")
        out.setdefault(name.casefold(), name)
    if len(out) > MAX_INTERESTS:
        raise Refused("invalid_interests")
    return list(out.values())


def _show(ctx: Context, sid: str) -> None:
    reply = service.handle(ctx, {"op": "show", "id": sid})
    if reply.get("ok") is not True:
        raise Refused(reply["code"])
    if _marker(reply["space"]["definition"]) is None:
        raise Refused("not_news")


def _read(ctx: Context, sid: str) -> dict:
    def work(conn, stop):
        now = policy.now(ctx)
        with _db(ctx.data) as news:
            return _view(*_state(conn, service._settings(conn), news, sid, stop), now)
    return service._read(ctx, work, with_stop=True)


def _choices(doc: dict) -> dict:
    return {key: doc[key] for key in ("focus", "daily", "brief", "zone", "interests")}


def _review(ctx, news, store, now, request, version, doc, revision):
    # Add the two existing review tables lazily. No feed row or change of feed version on preview.
    if news.execute("PRAGMA user_version").fetchone()[0] == VERSION:
        for statement in _REVIEWS:
            news.execute(statement)
        news.execute(f"PRAGMA user_version = {REVIEW_VERSION}")
    settings = _choices(doc)
    settings.update({key: request[key] for key in settings if key in request})
    if "interests" in request:
        settings["interests"] = _interests(request["interests"])
    plan = {"id": request["id"], "rev": revision, "store": store["store_id"], "version": version,
            "before": _choices(doc), "settings": settings, "topics_supplied": "interests" in request}
    token = secrets.token_urlsafe(32)
    binding = policy.review_binding(ctx.data, now, issue=True)
    service._issue(news, ctx, store, now, binding, token, plan)
    return {"token": token, "settings": settings, "version": version}


def _change(ctx: Context, sid: str, request: dict) -> dict:
    action = request["action"]

    def work(conn, store, now, stop):
        space = service._space(conn, sid)
        if space["archived"]:
            raise Refused("archived")
        switched = False
        # Keep the receipt, token consumption and feed write in ONE news transaction. A crash cannot
        # leave a changed feed with a reusable review, even before the outer Spaces lock is released.
        with _db(ctx.data, write=True, create=action != "settings_confirm") as news:
            if news is None:
                raise Refused("unknown_token")
            version, doc, bound = _state(conn, store, news, sid, stop)
            now = policy.now(ctx)  # the news lock may itself have waited
            if action == "settings_confirm":
                if news.execute("PRAGMA user_version").fetchone()[0] != REVIEW_VERSION:
                    raise Refused("unknown_token")
                row, code = service._take(news, ctx, request["token"], store, now)
                if code:
                    return code
                plan = service._load(row["change"])
                if plan["store"] != store["store_id"] or plan["id"] != sid:
                    return "unknown_token"
                if (plan["rev"] != space["rev"] or plan["version"] != version or plan["before"] != _choices(doc)):
                    return "stale"
                settings = dict(plan["settings"])
                if not plan["topics_supplied"]:
                    del settings["interests"]
                _check(dict(op="news", id=sid, action="settings_preview", version=version, **settings))
                _settings(doc, settings, now, bound)
                service._receipt(news, row, "already_applied")
                if doc["focus"] != plan["before"]["focus"]:
                    _brief_folder(ctx.data)  # unsafe inbox still refuses before commit
                    doc["coverage"] = secrets.token_hex(16)
                    switched = True
            else:
                if request["version"] != version:
                    raise Refused("stale")
                if action == "settings_preview":
                    return _review(ctx, news, store, now, request, version, doc, space["rev"])
                _CHANGES[action](doc, request, now, bound)
            _keep(news, sid, version + 1, doc)
            if action == "settings_confirm" and not row["created"] <= policy.now(ctx) < row["expires"]:
                raise Refused("expired")
        if switched:
            # The committed binding already hides the file. Still under the Spaces
            # lock, so cleanup cannot remove a replacement from the new coverage.
            try:
                _forget_brief(ctx.data, sid)
            except (OSError, Refused):
                pass  # a busy obsolete file can be replaced by the next delivery
        return _view(version + 1, doc, bound, now)

    result = service._write(ctx, work)
    if isinstance(result, str):  # commit consumption on mismatch before reporting the refusal
        raise Refused(result)
    return result


def _brief_folder(data: Path) -> Path | None:
    folder = data / storage.DIR_NAME / storage.BRIEF_DIR
    if not os.path.lexists(folder):
        return None
    storage._safe(permissions.check_dir, folder)
    return folder


def _forget_brief(data: Path, sid: str) -> None:
    folder = _brief_folder(data)
    if folder is not None:
        (folder / f"{sid}.json").unlink(missing_ok=True)
        win_io.sync_dir(folder, nofollow=True)


def _refresh(doc: dict, request: dict, now: int, bound: str) -> None:
    doc.update(queued=now, bound=bound, failures=0, retry=0, error="")


def _save(doc: dict, request: dict, now: int, bound: str) -> None:
    if any(story["id"] == request["story"] for story in doc["saved"]):
        return
    story = next((story for story in doc["stories"] if story["id"] == request["story"]), None)
    if story is None:
        raise Refused("story_not_found")
    if len(doc["saved"]) >= MAX_SAVED:
        raise Refused("saved_limit")
    doc["saved"] = [story, *doc["saved"]]


def _unsave(doc: dict, request: dict, now: int, bound: str) -> None:
    doc["saved"] = [story for story in doc["saved"] if story["id"] != request["story"]]


def _settings(doc: dict, request: dict, now: int, bound: str) -> None:
    if request["focus"] != doc["focus"]:           # the old coverage's headlines and brief do not belong under the new
        doc.update(stories=[], updated=0, error="", brief_day="", brief_tries=0, brief_done=False, **_IDLE)
    if (doc["daily"] and not request["daily"]) or (doc["brief"] and not request["brief"]):
        doc.update(claim="", claimed=0)            # a fetch that is running now is dropped when it comes back
    doc.update({key: request[key] for key in ("focus", "daily", "brief", "zone")}, failures=0, retry=0)
    if "interests" in request:
        doc["interests"] = _interests(request["interests"])
    # An older page sends its UTC default along with every change, so there UTC alone is no choice yet.
    doc["zone_set"] |= "interests" in request or request["zone"] != "UTC" or request["daily"] or request["brief"]


_CHANGES = {"refresh": _refresh, "save": _save, "unsave": _unsave}


# ---------- the worker ----------

def run_due(data: Path, now: int, *, collect=None, deliver=None) -> dict:
    """Do what is due once and count it. ``collect(focus, now) -> stories`` replaces the default,
    :func:`ruby.spaces.feeds.collect_with_thumbnails`; without ``deliver(space id, local date, text) -> bool`` no brief
    is sent. Nothing runs while Spaces is off or held, and a HOLD seen here also ends every queued refresh."""
    with _fixed_codes():
        started = time.monotonic()
        if type(now) is not int:
            raise Refused("invalid_context")
        ctx = Context(data, "tick", "ruby-news", "news-worker", secrets.token_hex(16),
                      lambda: now + int(time.monotonic() - started))
        policy.check_context(ctx)
        counts = dict.fromkeys(_COUNTERS, 0)
        try:
            for sid in _scan(ctx):
                for step, source in ((_fetch, collect), (_brief, deliver)):
                    try:
                        step(ctx, sid, source, counts)
                    except Refused as exc:         # this Space was archived or changed meanwhile
                        if exc.code not in ("not_found", "not_news"):
                            raise
                        counts["discarded"] += 1
        except Refused as exc:
            if exc.code not in ("held", "disabled"):
                raise
            if isinstance(exc, _Held):
                if exc.failure is not None:
                    raise exc.failure
                counts["cancelled"] = exc.cancelled
                if not exc.cancelled:
                    # There may still be timestamps left from an earlier page refusal.
                    with suppress(Exception):
                        _cancel(ctx)
        return counts


def _scan(ctx: Context) -> list:
    """Observe HOLD and retire old work before Resume or another click can win the fence."""
    with storage.writing(ctx.data, fenced=True) as conn:
        if conn is None:
            return []
        store = service._settings(conn)
        now = policy.now(ctx)
        with _observation(ctx):
            stop = policy.gate(ctx.data, now)  # even a disabled store can have work to retire
            policy.authorize(ctx, store)
            due = _due(ctx, conn, store, now, stop)
            policy.gate(ctx.data, policy.now(ctx))
            return due


def _due(ctx: Context, conn, store, now: int, stop: str) -> list:
    out = []
    with _db(ctx.data) as news:
        for row in news.execute("SELECT space FROM feeds ORDER BY space").fetchall() if news is not None else ():
            try:
                _, doc, bound = _state(conn, store, news, row["space"], stop)
            except Refused as exc:
                if exc.code not in ("not_found", "not_news"):
                    raise
                continue
            if not service._space(conn, row["space"])["archived"] \
                    and (_fetch_due(doc, bound, now) or _brief_due(doc, now)):
                out.append(row["space"])
    return out


def _cancel(ctx: Context, *, rows=None) -> int:
    """Under the page fence revoke the binding and claim immediately. Leave only the request time for
    the later sweep, which can erase it only with continuing access and HOLD. A new click always
    writes a nonempty binding, even if its timestamp is identical."""
    if rows is not None:
        return _cancel_rows(rows, revoke=True)
    with storage.writing(ctx.data, fenced=True) as conn:
        if conn is None:
            return 0
        policy.authorize(ctx, service._settings(conn), need_enabled=ctx.actor != "tick")
        if not policy.held(ctx.data, policy.now(ctx)):
            return 0
        with _db(ctx.data, write=True) as news:
            return _cancel_rows(news, sweep=True)


def _cancel_locked(ctx: Context) -> int | None:
    with _db(ctx.data, write=True) as news:
        if news is None:
            # An absent/unreadable database cannot prove revocation of an armed queue.
            return None
        if ctx.actor in ("web", "desktop"):
            return _cancel(ctx, rows=news)
        return _cancel_rows(news)


def _cancel_rows(news, *, revoke=False, sweep=False) -> int:
    count = 0
    for row in news.execute("SELECT space FROM feeds").fetchall() if news is not None else ():
        version, doc = _row(news, row["space"])
        if doc["queued"] and not doc["bound"] and not doc["claim"]:
            if not revoke:  # sweep or worker: already revoked, never count it twice
                _keep(news, row["space"], version, {**doc, "queued": 0})
        elif not sweep and (doc["queued"] or doc["claim"]):
            _keep(news, row["space"], version + 1,
                  {**doc, **_IDLE, "queued": doc["queued"] if revoke else 0,
                   "error": "refresh_cancelled" if doc["queued"] else doc["error"]})
            count += 1
    return count


class _Held(Refused):
    """Carry the fenced cancellation outcome through collector and delivery callbacks."""
    def __init__(self, cancelled: int, failure: Exception | None = None):
        super().__init__("held")
        self.cancelled = cancelled
        self.failure = failure


_CHECK = b"ruby-news-hold-check/1\n"


def _arm(ctx: Context) -> Path | None:
    """Inside the Spaces reservation and HOLD lock, before observing HOLD. No storage, no check.

    A leftover check may have seen HOLD and died before committing cancellation. Retire *all* old
    requests and claims before admitting even a same-second replacement. Never guess from clocks,
    a now-absent HOLD or the review epoch (a completely unseen pause is not a cancellation).
    """
    folder = ctx.data / storage.DIR_NAME / "news"
    try:
        folder.lstat()
    except FileNotFoundError:
        return None  # first news creation requires this same reservation
    storage._safe(permissions.check_dir, folder)
    # The reservation excludes other writers. A crash before replace can leave a
    # staging file, but no HOLD observation. Never clean up by filename alone.
    for entry in folder.iterdir():
        if not re.fullmatch(r"\.hold-[0-9a-f]{16}", entry.name):
            continue
        if not storage._safe(permissions.check_file, entry):
            raise Refused("unsafe_storage")
        fragment = storage._safe(permissions.read_private_file, entry, limit=len(_CHECK))
        if fragment is None or not _CHECK.startswith(fragment):
            raise Refused("unsafe_storage")
        entry.unlink()
    marker = folder / ".hold-check"
    if storage._safe(permissions.check_file, marker):
        content = storage._safe(permissions.read_private_file, marker, limit=len(_CHECK))
        if content is None or not _CHECK.startswith(content):
            raise Refused("unsafe_storage")
        with _db(ctx.data, write=True) as rows:
            if rows is None:
                raise Refused("unsafe_storage")
            _cancel_rows(rows)
        if content == _CHECK:
            win_io.sync_dir(folder, nofollow=True)
            return marker
        # Older builds wrote in place. Retire a partial marker only after the
        # cancellation has committed, then start a fresh check below.
        marker.unlink()
    try:
        if not (folder / "news.sqlite3").lstat().st_size:
            return None
    except FileNotFoundError:
        return None
    # Publish only a complete check. A failed write must not leave a partial header
    # at the live name, where it would permanently block the next observation.
    pending = folder / (".hold-" + secrets.token_hex(8))
    fd = win_io.open_file(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            storage._safe(permissions.check_fd, fd)
            if out.write(_CHECK) != len(_CHECK):
                raise Refused("unsafe_storage")
            out.flush()
            os.fsync(fd)
        if storage._safe(permissions.check_file, marker):
            raise Refused("unsafe_storage")
        win_io.replace(pending, marker)
    except BaseException:
        with suppress(OSError):
            pending.unlink()
        raise
    win_io.sync_dir(folder, nofollow=True)
    return marker


@contextmanager
def _observation(ctx: Context):
    """Cover each authorized page/worker check with a durable intent independent of SQLite.
    Remove only after a clear check or a committed cancellation. A failed page cleanup still
    reports held; a worker failure must escape even a collector that swallows its guard error.
    """
    marker = _arm(ctx)

    def disarm():
        if marker is not None:
            if storage._safe(permissions.read_private_file, marker, limit=len(_CHECK)) != _CHECK:
                raise Refused("unsafe_storage")
            marker.unlink()
            win_io.sync_dir(marker.parent, nofollow=True)

    try:
        yield
    except Refused as exc:
        if exc.code != "held":
            disarm()
            raise
        try:
            cancelled = _cancel_locked(ctx)
            if marker is not None and cancelled is None:
                raise Refused("unsafe_storage")
            disarm()
        except Exception as failure:  # noqa: BLE001 -- leave an uncommitted marker for recovery
            if ctx.actor == "tick":
                raise _Held(0, failure) from None
        else:
            if ctx.actor == "tick":
                raise _Held(cancelled or 0) from None
        raise
    except Exception:
        disarm()
        raise
    else:
        disarm()


def _claimed(ctx: Context, sid: str, work, *, unarchived: bool = True):
    """``work(news, version, state, bound, now)`` on the current row, with every check made again under the lock."""
    with storage.writing(ctx.data, fenced=True) as conn:
        store = service._settings(conn)
        policy.authorize(ctx, store)
        now = policy.now(ctx)
        with _observation(ctx):
            stop = policy.gate(ctx.data, now)
        if unarchived and service._space(conn, sid)["archived"]:
            return None
        with _db(ctx.data, write=True) as news:
            return work(news, *_state(conn, store, news, sid, stop), now) if news is not None else None


# Scope the check to this worker invocation without changing the two-argument
# collector contract. The image worker captures it explicitly before spawning.
from contextvars import ContextVar  # noqa: E402

_request_guard = ContextVar("news_request_guard", default=None)


def _fetch_due(doc: dict, bound: str, now: int) -> bool:
    if doc["claim"] and 0 <= now - doc["claimed"] < LEASE_SECONDS:
        return False
    if _pending(doc, bound, now):
        return True
    morning = _morning(doc["zone"], now) if doc["daily"] or doc["brief"] else None
    return morning is not None and not morning[0] <= doc["updated"] <= now and not 0 < doc["retry"] - now <= MAX_BACKOFF


def _fetch(ctx: Context, sid: str, collect, counts: dict) -> None:
    token = secrets.token_hex(16)

    def claim(news, version, doc, bound, now):
        if not _fetch_due(doc, bound, now):
            return None
        _keep(news, sid, version, {**doc, "claim": token, "claimed": now})
        return doc["focus"], bound
    got = _claimed(ctx, sid, claim)
    if got is None:
        return
    denied = False
    pause = None

    def live(doc, bound):
        return (not denied and doc["claim"] == token and bound == got[1]
                and 0 <= policy.now(ctx) - doc["claimed"] < LEASE_SECONDS)

    def before_request():
        # A fresh transaction on the calling thread. Release every lock before
        # transport, and never resume this collection after a failed check.
        nonlocal denied, pause
        try:
            if not denied and _claimed(ctx, sid, lambda db, v, doc, bound, at: live(doc, bound)):
                return
        except _Held as exc:
            denied, pause = True, exc
            raise
        except Exception:  # noqa: BLE001 -- unprovable authority also ends the batch
            denied = True
            raise
        denied = True
        raise Refused("refresh_cancelled")

    guard = _request_guard.set(before_request)
    try:
        stories, thumbnails, error = _collect(collect, got[0], policy.now(ctx))
    finally:
        _request_guard.reset(guard)
    if pause is not None:
        raise pause

    def finish(news, version, doc, bound, now):
        if doc["claim"] != token:                  # settings, access or another worker ended this fetch
            return "discarded"
        accepted = live(doc, bound)
        doc.update(claim="", claimed=0)
        if not accepted:
            _keep(news, sid, version, doc)
            return "discarded"
        doc.update(queued=0, bound="", error=error)
        if error:
            wait = min(BACKOFF * 2 ** min(doc["failures"], 8), MAX_BACKOFF)
            doc.update(failures=doc["failures"] + 1, retry=now + wait)
        else:
            doc.update(stories=stories, thumbnails={**doc["thumbnails"], **thumbnails}, updated=now, failures=0,
                       retry=0)
        _keep(news, sid, version + 1, doc)
        return "failed" if error else "fetched"
    counts[_claimed(ctx, sid, finish, unarchived=False) or "discarded"] += 1


def _collect(collect, focus: str, now: int) -> tuple:
    """``(stories, {story id: picture}, "")`` or ``([], {}, fixed code)``. A bad picture never costs a story."""
    try:
        feeds = importlib.import_module(".feeds", __package__)
        both = None if collect else getattr(feeds, "collect_with_thumbnails", None)
        raw, thumbnails = both(focus, now) if both else ((collect or feeds.collect)(focus, now), {})
        if type(raw) is not list:
            return [], {}, "invalid_feed"
        out = {}
        for item in raw:
            try:
                story = feeds.validate_story(item)
            except ValueError:
                continue
            if _typed(story, STORY) and _STORY_ID.fullmatch(story["id"]) and len(json.dumps(story)) <= MAX_STORY:
                out.setdefault(story["id"], story)
        if not out:
            return [], {}, "invalid_feed" if raw else "no_stories"
        return list(out.values())[:MAX_STORIES], thumbnails if type(thumbnails) is dict else {}, ""
    except ImportError:
        return [], {}, "unavailable"
    except ValueError as exc:
        return [], {}, str(exc) if service._CODE.fullmatch(str(exc)) else "fetch_failed"
    except Exception:  # noqa: BLE001 -- its text may name an address or a path
        return [], {}, "fetch_failed"


def _brief_due(doc: dict, now: int) -> str | None:
    """The local date whose brief may go out now: opted in, still morning there, and headlines from this morning."""
    morning = _morning(doc["zone"], now) if doc["brief"] and doc["stories"] else None
    if morning is None or now >= morning[0] + BRIEF_SECONDS or not morning[0] <= doc["updated"] <= now:
        return None
    if doc["brief_day"] == morning[1] and (doc["brief_done"] or doc["brief_tries"] >= BRIEF_TRIES):
        return None
    return morning[1]


def _brief(ctx: Context, sid: str, deliver, counts: dict) -> None:
    """At most one brief per Space, coverage and local day. It is marked done before it is handed over; only a plain
    ``False`` (not sent) opens it again. After an exception or a crash nobody knows, so it is not repeated."""
    def claim(news, version, doc, bound, now):
        day = _brief_due(doc, now)
        if day is None or deliver is None:
            return day and (day, "")
        tries = doc["brief_tries"] + 1 if doc["brief_day"] == day else 1
        _keep(news, sid, version, {**doc, "brief_day": day, "brief_tries": tries, "brief_done": True})
        return day, _text(day, doc["stories"]), doc["focus"], tries
    got = _claimed(ctx, sid, claim)
    if got is None:
        return
    if deliver is None:
        counts["briefs_unconfigured"] += 1
        return
    try:
        sent = deliver(sid, *got[:2])
    except _Held:
        counts["briefs_failed"] += 1
        raise
    except Exception:  # noqa: BLE001 -- unknown outcome
        sent = None
    counts["briefs" if sent is True else "briefs_failed"] += 1
    if sent is False:
        def reopen(news, version, doc, bound, now):
            if doc["brief_day"] == got[0] and (doc["focus"], doc["brief_tries"]) == got[2:]:
                _keep(news, sid, version, {**doc, "brief_done": False})
        _claimed(ctx, sid, reopen)


def _text(day: str, stories: list) -> str:
    lines = [f'- {_line(story["title"], 140)} ({_line(story["source"], 40)})' for story in stories[:BRIEF_STORIES]]
    return "\n".join([f"Tech News, {day}", *lines, "Open Tech News in Ruby Spaces to read more."])


def _line(text: str, limit: int) -> str:
    """One line of someone else's text that cannot act as a Hermes reply directive (``MEDIA:<path>``, ``[[...]]``)."""
    text = re.sub(r"(?i)media\s*:", "media -", " ".join(text.split()))
    return service._short(re.sub(r"\[{2,}", "[", text), limit)
