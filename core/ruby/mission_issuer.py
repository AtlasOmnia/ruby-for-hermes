"""Beta 5 trusted mission issuer: the only Ruby code that turns an exact, authenticated reply to one delivered mission
offer into a Hands grant, binding and request (contracts ``ruby-mission-offer/v1``, ``ruby-mission-binding/v1``,
``ruby-mission-revocation/v1``; executor side in ``ruby.hands.mission_guard``).

Flow (each step durable in the issuer's own owner-only ledger, never in Ruby's legacy tables):

1. :func:`register_offer` — one immutable, content-addressed offer per reviewed operation (profile, environment, lane,
   occurrence / generation, policy revision, expiry, exact action and task ids / fingerprints / changes, evidence).
   Returns the local view to show and its ``confirm_code``.
2. :func:`record_delivery` — the sender's verified delivery of that full offer message (not a content-free alert).
3. :func:`accept_reply` — an :class:`AuthenticatedReply` built by the qualified channel adapter (authenticated
   Telegram only: iMessage approval was never qualified and is refused; never a dashboard, Controls click or model
   output) that answers exactly that delivered message from an
   authorized user, says ``approve`` and repeats the offer's confirm code. Each reply message is usable once. Allocates
   the original request, binding and grant ids and stores the documents before anything is published.
4. :func:`publish` — idempotent, resumable publication: binding, then grant, then request (no clobber), so Hands
   never sees a request without both; :func:`recover` resumes interrupted publications by their original ids.
5. :func:`revoke` — deny-only live revocation input for Hands (binding, occurrence generation floor, cancellation,
   policy floor, all-before-now). It also blocks every matching unpublished offer here.
6. :func:`receipt` / :func:`status` — sanitized, token-free status by opaque id, readable with mission dispatch off.

Undo is a separate offer (``kind = "undo"``, ``undo_of`` = the original mission request) needing its own delivery and
reply. Mission requests never carry or return an undo token. This module mints no grant without step 3, imports no
mission engine and is not callable from the mission worker by design (the worker gets no queue root or ledger).
Honest limit (as ``ruby.issuer``): the issuer and model-bearing processes run as the same OS user.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .hands import authority, mission_guard, protocol, queue as hqueue

OFFER_SCHEMA = "ruby-mission-offer/v1"
OFFER_KEYS = frozenset({"kind", "profile", "environment", "lane", "occurrence", "generation", "policy_revision",
                        "expires_at", "action_type", "tasks", "undo_of", "evidence_sources", "evidence_digest"})
REPLY_CHANNELS = ("telegram",)          # the only qualified mission approval channel (iMessage: refused)
MAX_OFFER_TTL = timedelta(seconds=protocol.MAX_REQUEST_TTL_S)
CONFIRM_LEN = 6
RECEIPT_KEYS = frozenset({"v", "schema", "request_id", "kind", "binding_id", "status", "code", "resolution",
                          "counts", "reconcile", "undo_expires_at"})
_LEDGER = "mission_authority.db"
_WINDOWS = os.name == "nt"               # POSIX mode bits do not describe a Windows DACL
_MIGRATIONS = [
    """
    CREATE TABLE offers (
        offer_id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, doc TEXT NOT NULL, kind TEXT NOT NULL,
        profile TEXT NOT NULL, environment TEXT NOT NULL, lane TEXT NOT NULL, occurrence TEXT NOT NULL,
        generation INTEGER NOT NULL, policy_revision INTEGER NOT NULL, expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('offered','accepted','published','revoked','expired')), code TEXT);
    CREATE TABLE deliveries (
        offer_id TEXT PRIMARY KEY REFERENCES offers(offer_id), chat_id TEXT NOT NULL, message_id TEXT NOT NULL,
        delivered_at TEXT NOT NULL, UNIQUE (chat_id, message_id));
    CREATE TABLE replies (
        chat_id TEXT NOT NULL, message_id TEXT NOT NULL, user_id TEXT NOT NULL, received_at TEXT NOT NULL,
        offer_id TEXT, outcome TEXT NOT NULL, PRIMARY KEY (chat_id, message_id));
    CREATE TABLE acceptances (
        offer_id TEXT PRIMARY KEY REFERENCES offers(offer_id), request_id TEXT NOT NULL UNIQUE,
        binding_id TEXT NOT NULL UNIQUE, grant_id TEXT NOT NULL UNIQUE, reply_chat_id TEXT NOT NULL,
        reply_message_id TEXT NOT NULL, accepted_at TEXT NOT NULL, request_doc TEXT NOT NULL,
        grant_doc TEXT NOT NULL, binding_doc TEXT NOT NULL, UNIQUE (reply_chat_id, reply_message_id));
    CREATE TABLE publications (offer_id TEXT NOT NULL, step TEXT NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (offer_id, step));
    CREATE TABLE revocations (name TEXT PRIMARY KEY, doc TEXT NOT NULL, at TEXT NOT NULL,
        published INTEGER NOT NULL DEFAULT 0);
    """,
    # W2 reply bridge (``ruby.mission_bridge``): which mission generation and which Ruby offer message carry an offer
    """
    CREATE TABLE links (
        offer_id TEXT PRIMARY KEY REFERENCES offers(offer_id), mission_id TEXT NOT NULL, plan_digest TEXT NOT NULL,
        ruby_offer_id INTEGER UNIQUE, created_at TEXT NOT NULL);
    """,
]


class IssuerError(RuntimeError):
    """A refusal with a stable, content-free reason code (``.code``)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class AuthenticatedReply:
    """One inbound reply exactly as the qualified authenticated channel adapter (Telegram) observed it. ``chat_id``
    / ``message_id`` / ``user_id`` are Telegram ids (``imsg:`` pointers are refused, ``reply:channel``);
    ``in_reply_to`` is the delivered offer message id; ``decision`` must be
    ``approve`` and ``confirm_code`` the code shown with that offer."""
    channel: str
    chat_id: str
    message_id: str
    user_id: str
    in_reply_to: str
    decision: str
    confirm_code: str


# ---------- helpers ----------

def _aware(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    return now.astimezone(timezone.utc).replace(microsecond=0)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _canon(value) -> str:
    return authority.canonical_json(value).decode("utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def offer_digest(offer: dict) -> str:
    return hashlib.sha256(authority.canonical_json({"schema": OFFER_SCHEMA, **offer})).hexdigest()


def confirm_code(digest: str) -> str:
    return digest[:CONFIRM_LEN].upper()


_PERMISSION_API = ("make_private_dir", "check_dir", "check_file")


def _permissions():
    """The portable owner-only checks (``ruby.missions.permissions``), lazily; ``None`` when not shipped. API used
    here: ``make_private_dir(path)`` (create owner-only: POSIX 0700, Windows a protected DACL for this user,
    SYSTEM and Administrators), ``check_dir(path, private=True)`` / ``check_file(path, private=True)`` (owner,
    DACL / macOS extended ACL, no link / junction / reparse point, one hard link for files), raising
    ``UnsafeStorage`` and never repairing anything."""
    try:
        from .missions import permissions
    except ImportError:
        return None
    if not all(callable(getattr(permissions, name, None)) for name in _PERMISSION_API) or \
            not isinstance(getattr(permissions, "UnsafeStorage", None), type):
        return None
    return permissions


def _private(path: Path, *, directory: bool) -> None:
    """Owner-only enforcement for the issuer's state. POSIX: exact 0700 / 0600, owned by this user, never a link,
    a ledger file has one link (a loose mode on our own real entry is tightened), then the portable check (macOS
    extended ACLs). Windows: POSIX mode bits say nothing about the DACL, so the portable check is required; without
    it the state is refused (mission authority stays unavailable, fail closed). Nothing is repaired on Windows."""
    helper = _permissions()
    if helper is None and _WINDOWS:
        raise IssuerError("ledger_acl_unavailable")
    try:
        if not _WINDOWS:
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode) or (stat.S_ISDIR(info.st_mode) != directory) or \
                    (not directory and not stat.S_ISREG(info.st_mode)):
                raise IssuerError("ledger_unavailable")
            if info.st_uid != os.geteuid() or (not directory and info.st_nlink != 1):
                raise IssuerError("ledger_unavailable")
            want = 0o700 if directory else 0o600
            if stat.S_IMODE(info.st_mode) != want:
                os.chmod(path, want)            # checked above: a real entry of ours, not a link
                if stat.S_IMODE(os.lstat(path).st_mode) != want:
                    raise IssuerError("ledger_unavailable")
        if helper is not None:
            if directory:
                helper.check_dir(path, private=True)
            elif not helper.check_file(path, private=True):
                raise IssuerError("ledger_unavailable")          # vanished while checking
    except OSError as exc:
        raise IssuerError("ledger_unavailable") from exc
    except Exception as exc:  # noqa: BLE001 — permissions.UnsafeStorage (content-free code), never repaired
        if helper is not None and isinstance(exc, helper.UnsafeStorage):
            raise IssuerError("ledger_unavailable") from exc
        raise


def _make_dir(d: Path) -> None:
    """Create the state directory owner-only (Windows: protected DACL via the portable helper, never the parent's
    inheritable ACL). An existing entry is left for :func:`_private` to verify."""
    helper = _permissions()
    if helper is None and _WINDOWS:
        raise IssuerError("ledger_acl_unavailable")
    try:
        if helper is not None:
            helper.make_private_dir(d)
        else:
            os.mkdir(d, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise IssuerError("ledger_unavailable") from exc
    except Exception as exc:  # noqa: BLE001 — permissions.UnsafeStorage
        if helper is not None and isinstance(exc, helper.UnsafeStorage):
            raise IssuerError("ledger_unavailable") from exc
        raise


def ledger_exists(directory) -> bool:
    """True when an issuer ledger file is present in ``directory`` (nothing is created or opened)."""
    return os.path.lexists(Path(directory) / _LEDGER)


def open_ledger(directory, *, create: bool = True) -> sqlite3.Connection:
    """Open (or, with ``create``, create) the issuer's private ledger in ``directory``: owner-only (POSIX modes,
    Windows ACLs through the portable helper), never through a link. ``create=False`` refuses an absent ledger
    (``ledger_absent``) and creates nothing."""
    d = Path(directory)
    if not create and not ledger_exists(d):
        raise IssuerError("ledger_absent")
    if os.path.islink(d) or (os.path.lexists(d) and not authority._real_dir(d)):
        raise IssuerError("ledger_unavailable")
    if not os.path.lexists(d):
        _make_dir(d)
    if d.is_symlink() or not authority._real_dir(d):
        raise IssuerError("ledger_unavailable")
    _private(d, directory=True)
    path = d / _LEDGER
    for candidate in (path, path.with_name(path.name + "-journal")):
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            raise IssuerError("ledger_unavailable")
    if not os.path.lexists(path):            # exclusive, owner-only creation before SQLite ever opens it
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        try:
            os.close(os.open(path, flags, 0o600))
        except FileExistsError:
            pass
        except OSError as exc:
            raise IssuerError("ledger_unavailable") from exc
    _private(path, directory=False)
    conn = sqlite3.connect(path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=FULL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > len(_MIGRATIONS):
        conn.close()
        raise IssuerError("ledger_version")
    for index in range(version, len(_MIGRATIONS)):
        conn.execute("BEGIN IMMEDIATE")
        for statement in _MIGRATIONS[index].split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version={index + 1}")
        conn.execute("COMMIT")
    _private(path, directory=False)
    return conn


def _offer_row(conn, offer_id):
    row = conn.execute("SELECT * FROM offers WHERE offer_id = ?", (offer_id,)).fetchone()
    if row is None:
        raise IssuerError("offer:unknown")
    return row


def _revocation_docs(conn) -> list:
    return [json.loads(r[0]) for r in conn.execute("SELECT doc FROM revocations ORDER BY name")]


def _denied(conn, row, *, binding_id=None, issued_at=None) -> str | None:
    probe = {"binding_id": binding_id or "", "profile": row["profile"], "lane": row["lane"],
             "occurrence": row["occurrence"], "generation": row["generation"],
             "policy_revision": row["policy_revision"], "issued_at": issued_at or row["created_at"]}
    return mission_guard.denied_by(_revocation_docs(conn), probe)


# ---------- 1. offers ----------

def _check_offer(conn, offer, now) -> None:
    if not isinstance(offer, dict) or set(offer) != OFFER_KEYS:
        raise IssuerError("offer:keys")
    kind = offer["kind"]
    if kind not in mission_guard.KINDS:
        raise IssuerError("offer:kind")
    if offer["lane"] not in protocol.ORIGIN_LANES:          # WORK-lane content never reaches Hands, in code
        raise IssuerError("never:work_lane" if offer["lane"] == "work" else "offer:lane")
    if (not isinstance(offer["profile"], str) or mission_guard.PROFILE_RE.fullmatch(offer["profile"]) is None or
            offer["environment"] not in mission_guard.ENVIRONMENTS or not isinstance(offer["occurrence"], str) or
            mission_guard.OCCURRENCE_RE.fullmatch(offer["occurrence"]) is None or
            not mission_guard._positive_int(offer["generation"]) or
            not mission_guard._positive_int(offer["policy_revision"])):
        raise IssuerError("offer:binding")
    if not isinstance(offer["evidence_digest"], str) or authority.SHA_RE.fullmatch(offer["evidence_digest"]) is None:
        raise IssuerError("offer:evidence")
    expires = authority.parse_ts(offer["expires_at"])
    if expires is None or expires <= now or expires - now > MAX_OFFER_TTL:
        raise IssuerError("offer:expires_at")
    dummy = {"request_id": "msn_" + "0" * 32, "binding_id": "b" + "0" * 32, "origin_lane": offer["lane"],
             "now": now, "ttl_s": 3600}
    try:
        if kind == "act":
            if offer["undo_of"] is not None:
                raise IssuerError("offer:undo_of")
            reason = protocol.never_reason(offer["action_type"]) if isinstance(offer["action_type"], str) else None
            if reason:
                raise IssuerError(f"never:{reason}")
            if authority.clean_sources(offer["evidence_sources"]) != offer["evidence_sources"]:
                raise IssuerError("offer:evidence")
            protocol.build_mission_request(offer["action_type"], offer["tasks"],
                                           evidence_sources=offer["evidence_sources"], **dummy)
        else:
            if offer["action_type"] != protocol.UNDO or offer["tasks"] is not None or \
                    offer["evidence_sources"] != ["user"]:
                raise IssuerError("offer:undo")
            protocol.build_mission_undo(offer["undo_of"], **dummy)
            original = conn.execute(
                "SELECT o.* FROM acceptances a JOIN offers o ON o.offer_id = a.offer_id WHERE a.request_id = ?",
                (offer["undo_of"],)).fetchone()
            pubs = {r[0] for r in conn.execute("SELECT step FROM publications WHERE offer_id = ?",
                                               (original["offer_id"],))} if original is not None else set()
            if (original is None or original["kind"] != "act" or "request" not in pubs or
                    (original["profile"], original["environment"], original["lane"], original["occurrence"]) !=
                    (offer["profile"], offer["environment"], offer["lane"], offer["occurrence"])):
                raise IssuerError("offer:undo_target")
    except protocol.ProtocolError as exc:
        raise IssuerError(f"offer:{exc.code}") from exc


def register_offer(conn, offer: dict, *, now: datetime) -> dict:
    """Record one immutable offer (idempotent for identical content) -> its local view (:func:`offer_view`).
    Content defines identity: a changed plan is a different offer and needs its own delivery and reply."""
    now = _aware(now)
    _check_offer(conn, offer, now)
    digest = offer_digest(offer)
    offer_id = "o" + digest[:32]
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute("SELECT digest FROM offers WHERE offer_id = ?", (offer_id,)).fetchone()
        if existing is None:
            conn.execute("INSERT INTO offers(offer_id, digest, doc, kind, profile, environment, lane, occurrence, "
                         "generation, policy_revision, expires_at, created_at, state) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'offered')",
                         (offer_id, digest, _canon(offer), offer["kind"], offer["profile"], offer["environment"],
                          offer["lane"], offer["occurrence"], offer["generation"], offer["policy_revision"],
                          offer["expires_at"], _iso(now)))
        elif existing["digest"] != digest:
            raise IssuerError("offer:conflict")
        row = _offer_row(conn, offer_id)
        why = _denied(conn, row)
        if why and row["state"] == "offered":
            conn.execute("UPDATE offers SET state='revoked', code=? WHERE offer_id=?", (why, offer_id))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    if why:
        raise IssuerError("offer:revoked")
    return offer_view(conn, offer_id)


def offer_view(conn, offer_id: str) -> dict:
    """Everything the user must see locally before approving (ids, fingerprints and values only; no task text)."""
    row = _offer_row(conn, offer_id)
    offer = json.loads(row["doc"])
    return {"offer_id": offer_id, "offer_digest": row["digest"], "confirm_code": confirm_code(row["digest"]),
            "state": row["state"], **{k: offer[k] for k in sorted(OFFER_KEYS)}}


# ---------- 2. delivery ----------

def record_delivery(conn, offer_id: str, *, chat_id: str, message_id: str, now: datetime) -> None:
    """Bind the offer to the one message the sender confirmed delivered (the full offer, with its confirm code)."""
    now = _aware(now)
    if not authority.id_ok(chat_id) or not authority.id_ok(message_id):
        raise IssuerError("delivery:ids")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _offer_row(conn, offer_id)
        if row["state"] != "offered":
            raise IssuerError(f"offer:{row['state']}")
        if now >= authority.parse_ts(row["expires_at"]):
            raise IssuerError("offer:expired")
        current = conn.execute("SELECT chat_id, message_id FROM deliveries WHERE offer_id = ?", (offer_id,)).fetchone()
        if current is not None:
            if (current["chat_id"], current["message_id"]) != (chat_id, message_id):
                raise IssuerError("delivery:conflict")
        else:
            try:
                conn.execute("INSERT INTO deliveries(offer_id, chat_id, message_id, delivered_at) VALUES (?,?,?,?)",
                             (offer_id, chat_id, message_id, _iso(now)))
            except sqlite3.IntegrityError as exc:       # that message already carries another offer
                raise IssuerError("delivery:conflict") from exc
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


# ---------- 3. authenticated reply ----------

def _reply_source(reply) -> dict:
    if not isinstance(reply, AuthenticatedReply):
        raise IssuerError("reply:unauthenticated")
    if reply.channel not in REPLY_CHANNELS:
        raise IssuerError("reply:channel")
    src = {"chat_id": reply.chat_id, "message_id": reply.message_id, "user_id": reply.user_id}
    if not authority.check_source(src) or not authority.id_ok(reply.in_reply_to):
        raise IssuerError("reply:source")
    if (reply.channel == "imessage") != reply.chat_id.startswith("imsg:") or \
            any(str(v).startswith("imsg:") for v in (*src.values(), reply.in_reply_to)):
        raise IssuerError("reply:channel")
    return src


def accept_reply(conn, reply: AuthenticatedReply, *, authorized, now: datetime) -> dict:
    """Turn one authenticated reply into the stored (unpublished) request, binding and grant. ``authorized`` is the
    grant-source configuration (``{chat_id, user_ids}`` or a list of up to two), the same shape Hands checks. Every
    evaluated reply message is consumed, accepted or not. -> ``{offer_id, request_id, binding_id, state}``."""
    now = _aware(now)
    src = _reply_source(reply)
    if not any(isinstance(c.get("user_ids"), list) and c.get("chat_id") == src["chat_id"] and
               src["user_id"] in c["user_ids"] for c in authority.source_configs(authorized)):
        raise IssuerError("reply:source")
    conn.execute("BEGIN IMMEDIATE")
    outcome = None
    try:
        try:
            conn.execute("INSERT INTO replies(chat_id, message_id, user_id, received_at, outcome) "
                         "VALUES (?,?,?,?, 'pending')", (src["chat_id"], src["message_id"], src["user_id"], _iso(now)))
        except sqlite3.IntegrityError as exc:
            raise IssuerError("reply:replay") from exc
        result = _accept(conn, reply, src, now)
        outcome = "accepted"
        conn.execute("UPDATE replies SET outcome=?, offer_id=? WHERE chat_id=? AND message_id=?",
                     (outcome, result["offer_id"], src["chat_id"], src["message_id"]))
        conn.execute("COMMIT")
        return result
    except IssuerError as exc:
        if exc.code == "reply:replay":
            conn.execute("ROLLBACK")
        else:                                   # the reply message is spent even though it authorized nothing
            conn.execute("UPDATE replies SET outcome=? WHERE chat_id=? AND message_id=?",
                         (exc.code, src["chat_id"], src["message_id"]))
            conn.execute("COMMIT")
        raise
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _accept(conn, reply, src, now) -> dict:
    delivery = conn.execute("SELECT offer_id, chat_id, message_id FROM deliveries WHERE chat_id = ? AND "
                            "message_id = ?", (src["chat_id"], reply.in_reply_to)).fetchone()
    if delivery is None or delivery["message_id"] == src["message_id"]:
        raise IssuerError("reply:no_delivery")
    row = _offer_row(conn, delivery["offer_id"])
    if row["state"] != "offered":
        raise IssuerError(f"offer:{row['state']}")
    offer_expires = authority.parse_ts(row["expires_at"])
    if now >= offer_expires:
        conn.execute("UPDATE offers SET state='expired', code='offer:expired' WHERE offer_id=?", (row["offer_id"],))
        raise IssuerError("offer:expired")
    if reply.decision != "approve":
        raise IssuerError("reply:decision")
    if not isinstance(reply.confirm_code, str) or not hmac.compare_digest(
            reply.confirm_code.strip().upper().encode(), confirm_code(row["digest"]).encode()):
        raise IssuerError("reply:code")              # generic assent ("ok", a thumbs-up) never approves
    why = _denied(conn, row)
    if why:
        conn.execute("UPDATE offers SET state='revoked', code=? WHERE offer_id=?", (why, row["offer_id"]))
        raise IssuerError("offer:revoked")
    offer = json.loads(row["doc"])
    if offer["kind"] == "undo":
        _check_offer(conn, {**offer, "expires_at": _iso(offer_expires)}, now)   # its original is still the target
    seed = f"{row['digest']}|{src['chat_id']}|{src['message_id']}"
    request_id, binding_id = "msn_" + _sha("request|" + seed)[:32], "b" + _sha("binding|" + seed)[:32]
    expires = min(offer_expires, now + authority.GRANT_TTL)
    ttl = int((expires - now).total_seconds())
    if ttl < 60:
        raise IssuerError("offer:expired")
    expires = now + timedelta(seconds=ttl)
    try:
        if offer["kind"] == "act":
            doc = protocol.build_mission_request(offer["action_type"], offer["tasks"], request_id=request_id,
                                                 binding_id=binding_id, origin_lane=offer["lane"], now=now,
                                                 evidence_sources=offer["evidence_sources"], ttl_s=ttl)
        else:
            doc = protocol.build_mission_undo(offer["undo_of"], request_id=request_id, binding_id=binding_id,
                                              origin_lane=offer["lane"], now=now, ttl_s=ttl)
        grant = authority.build_grant(request_id=request_id, action_type=doc["action_type"], params=doc["params"],
                                      source=src, now=now, expires_at=expires)
    except (protocol.ProtocolError, ValueError) as exc:
        raise IssuerError("offer:unbuildable") from exc
    binding = {"v": 1, "schema": mission_guard.BINDING_SCHEMA, "binding_id": binding_id, "kind": offer["kind"],
               "request_id": request_id, "action_type": doc["action_type"],
               "params_sha256": authority.params_sha256(doc["params"]), "grant_id": grant["grant_id"],
               "offer_digest": row["digest"], "evidence_sources": doc["evidence_sources"],
               "evidence_digest": offer["evidence_digest"], "profile": offer["profile"],
               "environment": offer["environment"], "lane": offer["lane"], "occurrence": offer["occurrence"],
               "generation": offer["generation"], "policy_revision": offer["policy_revision"],
               "undo_of": offer["undo_of"], "issued_at": grant["issued_at"], "expires_at": grant["expires_at"],
               "reply": dict(grant["source"]),
               "delivery": {"chat_id": delivery["chat_id"], "message_id": delivery["message_id"]}}
    binding["binding_sha256"] = mission_guard.binding_digest(binding)
    conn.execute("INSERT INTO acceptances(offer_id, request_id, binding_id, grant_id, reply_chat_id, reply_message_id, "
                 "accepted_at, request_doc, grant_doc, binding_doc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (row["offer_id"], request_id, binding_id, grant["grant_id"], src["chat_id"], src["message_id"],
                  _iso(now), _canon(doc), _canon(grant), _canon(binding)))
    conn.execute("UPDATE offers SET state='accepted' WHERE offer_id=?", (row["offer_id"],))
    return {"offer_id": row["offer_id"], "request_id": request_id, "binding_id": binding_id, "state": "accepted"}


# ---------- 4. publication ----------

def _write_new(directory: Path, name: str, payload: bytes) -> None:
    """Exclusive, no-clobber creation; an identical existing file is success, a different one a conflict."""
    if directory.is_symlink() or not authority._real_dir(directory):
        raise IssuerError("hands_unavailable")
    final = directory / name
    if os.path.lexists(final):
        if final.is_symlink() or not final.is_file() or final.read_bytes() != payload:
            raise IssuerError("publish:conflict")
        return
    temp = directory / f".{name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(temp, final)
        except FileExistsError:
            if final.read_bytes() != payload:
                raise IssuerError("publish:conflict") from None
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _step(conn, offer_id, step, now) -> None:
    conn.execute("INSERT OR IGNORE INTO publications(offer_id, step, at) VALUES (?,?,?)", (offer_id, step, _iso(now)))


def publish(conn, root, offer_id: str, *, now: datetime) -> dict:
    """Publish an accepted offer into Hands' queue ``root``: binding, grant, request, each idempotent. Safe to repeat
    after a crash at any point (original ids, no duplicate, no clobber). Never creates Hands' directories; refuses
    once the offer is revoked or its binding expired."""
    now = _aware(now)
    if not flush_revocations(conn, root):    # Hands must have seen every revocation before anything new reaches it
        raise IssuerError("revocation:pending")
    row = _offer_row(conn, offer_id)
    acc = conn.execute("SELECT * FROM acceptances WHERE offer_id = ?", (offer_id,)).fetchone()
    if acc is None or row["state"] not in ("accepted", "published"):
        raise IssuerError(f"offer:{row['state']}" if row["state"] != "offered" else "offer:not_accepted")
    binding, grant, doc = json.loads(acc["binding_doc"]), json.loads(acc["grant_doc"]), json.loads(acc["request_doc"])
    why = _denied(conn, row, binding_id=binding["binding_id"], issued_at=binding["issued_at"])
    if why:
        conn.execute("UPDATE offers SET state='revoked', code=? WHERE offer_id=?", (why, offer_id))
        raise IssuerError("offer:revoked")
    if now >= authority.parse_ts(binding["expires_at"]):
        conn.execute("UPDATE offers SET state='expired', code='binding:expired' WHERE offer_id=?", (offer_id,))
        raise IssuerError("offer:expired")
    root = Path(root)
    _write_new(mission_guard.area(root) / mission_guard.BINDINGS, f"{doc['request_id']}.json",
               authority.canonical_json(binding))
    _step(conn, offer_id, "binding", now)
    from . import issuer
    try:
        issuer.publish(root, grant)          # no-op when already written, consumed (used) or voided by STOP
    except issuer.IssueError as exc:
        raise IssuerError("hands_unavailable") from exc
    _step(conn, offer_id, "grant", now)
    try:
        hqueue.enqueue(root, doc)            # idempotent by request id across every queue area
    except (hqueue.QueueUnavailable, OSError) as exc:
        raise IssuerError("hands_unavailable") from exc
    _step(conn, offer_id, "request", now)
    conn.execute("UPDATE offers SET state='published' WHERE offer_id=? AND state='accepted'", (offer_id,))
    return {"offer_id": offer_id, "request_id": doc["request_id"], "binding_id": binding["binding_id"],
            "state": "published"}


def recover(conn, root, *, now: datetime) -> list:
    """Resume every accepted-but-unpublished offer by its original ids -> ``[(offer_id, state or code)]``."""
    out = []
    for (offer_id,) in conn.execute("SELECT offer_id FROM offers WHERE state = 'accepted' ORDER BY offer_id"
                                    ).fetchall():
        try:
            out.append((offer_id, publish(conn, root, offer_id, now=now)["state"]))
        except IssuerError as exc:
            out.append((offer_id, exc.code))
    return out


# ---------- 5. live revocation input ----------

def revoke(conn, root, *, kind: str, profile: str, now: datetime, binding_id: str | None = None,
           lane: str | None = None, occurrence: str | None = None, min_generation: int | None = None,
           min_revision: int | None = None) -> dict:
    """Write one deny-only revocation for Hands and apply it to this ledger. Kinds: ``binding`` (binding_id),
    ``occurrence`` (lane, occurrence, min_generation: every older generation), ``cancel`` (lane, occurrence),
    ``policy`` (min_revision), ``all`` (every binding issued at or before now). -> ``{name, published}``;
    ``published`` False = Hands' mission area is unavailable (nothing there can run either; the caller should HOLD)."""
    now = _aware(now)
    fields = {"binding": {"binding_id": binding_id},
              "occurrence": {"lane": lane, "occurrence": occurrence, "min_generation": min_generation},
              "cancel": {"lane": lane, "occurrence": occurrence},
              "policy": {"min_revision": min_revision}, "all": {}}.get(kind)
    if fields is None:
        raise IssuerError("revocation:kind")
    doc = {"v": 1, "schema": mission_guard.REVOCATION_SCHEMA, "kind": kind, "profile": profile, "at": _iso(now),
           **fields}
    if not mission_guard.valid_revocation(doc):
        raise IssuerError("revocation:invalid")
    name = mission_guard.revocation_name(doc)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT OR IGNORE INTO revocations(name, doc, at) VALUES (?,?,?)", (name, _canon(doc), _iso(now)))
        for row in conn.execute("SELECT * FROM offers WHERE state IN ('offered','accepted','published')").fetchall():
            acc = conn.execute("SELECT binding_doc FROM acceptances WHERE offer_id = ?", (row["offer_id"],)).fetchone()
            b = json.loads(acc["binding_doc"]) if acc else {}
            why = _denied(conn, row, binding_id=b.get("binding_id"), issued_at=b.get("issued_at"))
            if why:
                conn.execute("UPDATE offers SET state='revoked', code=? WHERE offer_id=?", (why, row["offer_id"]))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return {"name": name, "published": _publish_revocation(conn, root, name, doc)}


def _publish_revocation(conn, root, name: str, doc: dict) -> bool:
    try:
        _write_new(mission_guard.area(root) / mission_guard.REVOCATIONS, name, authority.canonical_json(doc))
    except (IssuerError, OSError):
        return False
    conn.execute("UPDATE revocations SET published = 1 WHERE name = ?", (name,))
    return True


def pending_revocations(conn) -> int:
    """Revocations recorded here that Hands' area has not received yet."""
    return conn.execute("SELECT count(*) FROM revocations WHERE published = 0").fetchone()[0]


def flush_revocations(conn, root) -> bool:
    """Retry every unpublished revocation -> True when none is left pending. :func:`publish` refuses
    (``revocation:pending``) while any is, so a revocation that missed Hands can never be overtaken."""
    for row in conn.execute("SELECT name, doc FROM revocations WHERE published = 0 ORDER BY name").fetchall():
        _publish_revocation(conn, root, row["name"], json.loads(row["doc"]))
    return pending_revocations(conn) == 0


def withdraw(conn, offer_id: str, code: str) -> bool:
    """Retire one offer that was never accepted (nothing of it reached Hands). True when it was open."""
    return conn.execute("UPDATE offers SET state='revoked', code=? WHERE offer_id=? AND state='offered'",
                        (str(code)[:40], offer_id)).rowcount == 1


# ---------- 6. sanitized status ----------

def receipt(root, request_id: str, *, now: datetime) -> dict | None:
    """Hands' sanitized receipt for one mission request (no token, no task text), plus ``undo_available``."""
    now = _aware(now)
    if not isinstance(request_id, str) or protocol.MISSION_REQUEST_ID_RE.fullmatch(request_id) is None:
        return None
    path = mission_guard.area(root) / mission_guard.RECEIPTS / f"{request_id}.json"
    doc = authority.read_json(path)
    if (not isinstance(doc, dict) or set(doc) != RECEIPT_KEYS or doc.get("schema") != mission_guard.RECEIPT_SCHEMA or
            doc.get("request_id") != request_id):
        return None
    until = authority.parse_ts(doc.get("undo_expires_at")) if doc.get("undo_expires_at") else None
    return {**doc, "undo_available": bool(doc["resolution"] == "complete" and doc["kind"] == "act" and
                                          until is not None and now < until)}


def status(conn, root, offer_id: str, *, now: datetime) -> dict:
    """Content-free status of one offer: state, opaque ids, publication steps and the Hands receipt."""
    row = _offer_row(conn, offer_id)
    acc = conn.execute("SELECT request_id, binding_id FROM acceptances WHERE offer_id = ?", (offer_id,)).fetchone()
    steps = sorted(r[0] for r in conn.execute("SELECT step FROM publications WHERE offer_id = ?", (offer_id,)))
    return {"offer_id": offer_id, "state": row["state"], "code": row["code"], "kind": row["kind"],
            "request_id": acc["request_id"] if acc else None, "binding_id": acc["binding_id"] if acc else None,
            "published": steps, "receipt": receipt(root, acc["request_id"], now=now) if acc else None}
