"""Host relay: native notifications where the HOST carries the text and reports a receipt.

Native notices (``ruby.native_offers`` / ``ruby.native_jobs``) hand a judged offer to one Hermes home channel as a fixed,
content-free notice; the offer text stays local and nothing can ever bind feedback to it. A host relay is the same
handoff for a parent agent that already owns a trusted private conversation with the owner (for example a chief-of-staff
profile on the same Hermes install): the parent takes the pending offer texts, decides whether and when to deliver each
one in its own conversation, and reports what happened. Ruby still never sends anything and holds no channel
credential, bot account or chat id.

Flow (every step re-checks the route and the existing send gates; nothing grants authority):

1. ``enable`` stores ``host-relay.json`` (owner-only): host label, platform, a digest of the host's target (never the
   target itself) and a generation that only ever increases (kept in the ledger too, so a replaced or deleted state
   file can never bring an old fingerprint back). It is a two-step consent like the other route choices: without
   ``confirm`` it only returns ``confirm_relay``; the same request with that code enables. While the file exists in any
   form ``provider_setup.native_present`` is true, so the ``messages`` role is owned by this route and every other Ruby
   message path stays fenced, exactly as for native notices. It cannot coexist with ``native-notices.json`` or a saved
   private channel. **The target digest is the host's attestation**: Ruby cannot verify where the host delivers, so
   enabling the relay is a statement that the host's conversation is the owner's private one.
2. The tick calls ``sender.deliver_offer(..., channel_binding=route(data))`` unchanged: the route is a
   ``native_offers.NativeRoute`` whose platform is ``relay_<platform>``. Every sender gate runs as for native notices
   (personal-lane ``offer`` without a proposal, or a ``question``, only, mode, HOLD, expiry, validator, duplicate, firewall, global budget,
   Controls quiet hours / DND / busy, claim, service stop, WORK taint); the claim ends ``unconfirmed`` /
   ``native:pending``.
3. The host runs :func:`take` (``rubyctl relay take --generation N``): one ``BEGIN IMMEDIATE`` transaction through
   ``native_offers.take_rows`` (same lapses and gates as the notice job) returns the live texts once, each with a
   ``deliver_by`` (:data:`DELIVER_WINDOW` after the take, never past the offer's expiry): the gates were checked at
   the take, so the host must deliver promptly or decline. A ``--generation`` that is not the current one is refused
   (``generation_mismatch``, nothing taken), never answered like "nothing to send".
4. The host reports each taken handoff exactly once: :func:`confirm` with the evidence it actually has -- the
   platform message id(s) it got back, or (``evidence="host_ack"``) its delivery layer's positive acknowledgement
   without an id -- and the time it delivered (``deliveries.status = confirmed``, ``error = relay:confirmed``, like
   ``sender.adopt_imsg``'s late confirmation). A delivery at or after ``deliver_by``, or during HOLD, is still
   recorded truthfully (it reached the owner) but as ``relay:confirmed_late`` / ``relay:confirmed_held`` and trips a
   safety stop (``relay_late`` / ``hold_violation``: HOLD + shadow), so quiet hours, HOLD and expiry are never left to
   the host's honour. An offer that was withdrawn or expired meanwhile cannot be confirmed. Or :func:`decline` with a fixed reason code when it decided not to deliver (known not sent: the
   delivery becomes ``not_sent``, the offer ``expired`` and the budget slot is given back). A taken handoff that is
   neither confirmed nor declined within :data:`CONFIRM_TTL` becomes ``relay:unconfirmed`` (it may have reached the
   owner, so it keeps its budget slot; it has no receipt, so nothing can bind to it), whatever generation it was taken
   under. No receipt is ever invented.
   :func:`disable` lapses every still-pending handoff (known not sent, slot back); :func:`disconnect` also turns
   taken ones into ``relay:unconfirmed`` and removes the state file, so the other message paths are free again
   (``rubyctl uninstall`` disconnects first, before anything is archived).
5. :func:`feedback` (``rubyctl relay feedback``): the host passes the owner's reply to one of the confirmed messages:
   by its anchor (``reply_to``), or by ``ref`` when the host bound the reply to its own message itself; a confirmed
   delivery without an anchor adopts the replied-to platform message id as its anchor on the first bound reply.
   Only the ``ruby.channel_feedback`` reply vocabulary becomes a label (``store.set_feedback(source="reply")``);
   approval, undo, handling and phone-control words are ``no_authority``; every inbound id counts once (replay);
   replies older than :data:`FEEDBACK_WINDOW` are refused. The host is responsible for authenticating that the reply
   came from the owner in the bound conversation; Ruby binds it only to its own confirmed delivery.

Storage: ``host-relay.json`` and ``host-relay.sqlite3`` (generation counter, take times, HOLD intervals, anchors and consumed reply
ids; owner-only, pruned after twice the feedback window; its write lock also serialises enable / disable /
disconnect). No new Ruby store schema.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import hold_lock, native_offers, paths, store, win_io
from .schedule import to_utc

SCHEMA = "ruby-host-relay/v1"
STATE_FILE = "host-relay.json"
LEDGER_FILE = "host-relay.sqlite3"
PLATFORM_PREFIX = "relay_"
CONFIRMED = "relay:confirmed"
CONFIRMED_LATE = "relay:confirmed_late"
CONFIRMED_HELD = "relay:confirmed_held"
UNCONFIRMED = "relay:unconfirmed"
CONFIRM_TTL = timedelta(hours=2)
DELIVER_WINDOW = timedelta(minutes=10)
CLOCK_SKEW = timedelta(seconds=30)
FEEDBACK_WINDOW = timedelta(days=7)
MAX_BYTES = 4096
MAX_IDS = 16
STATES = ("off", "active", "disabled", "invalid")
_LABEL = re.compile(r"[a-z][a-z0-9_]{0,23}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MSGID = re.compile(r"[A-Za-z0-9._:\-]{1,128}")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,39}")
_REF = re.compile(r"delivery:([0-9]{1,12})")
_CODE = re.compile(r"[0-9a-f]{12}")
EVIDENCE = ("message_id", "host_ack")
MAX_TAKE = 8


class RelayError(ValueError):
    """A refusal whose single argument is a fixed lower_snake code."""


def _iso(dt: datetime) -> str:
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise RelayError("aware_time_required")
    return to_utc(dt).isoformat()


def _sha(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- the state file

def present(data) -> bool:
    """``host-relay.json`` exists in any form (never opened or followed). Unreadable is ``unsafe_storage``."""
    try:
        (Path(data) / STATE_FILE).lstat()
    except FileNotFoundError:
        return False
    except OSError:
        raise RelayError("unsafe_storage") from None
    return True


def _valid(doc) -> bool:
    return (type(doc) is dict and set(doc) == {"schema", "generation", "host", "platform", "target_sha256", "enabled",
                                               "changed_at"}
            and doc["schema"] == SCHEMA and type(doc["generation"]) is int and 1 <= doc["generation"] < 10**9
            and type(doc["host"]) is str and _LABEL.fullmatch(doc["host"]) is not None
            and type(doc["platform"]) is str and _LABEL.fullmatch(doc["platform"]) is not None
            and type(doc["target_sha256"]) is str and _DIGEST.fullmatch(doc["target_sha256"]) is not None
            and type(doc["enabled"]) is bool and type(doc["changed_at"]) is str and _aware(doc["changed_at"]))


def _aware(text: str) -> bool:
    try:
        return datetime.fromisoformat(text).tzinfo is not None
    except ValueError:
        return False


def _no_duplicates(pairs):
    keys = [k for k, _v in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _read(data: Path) -> dict | None:
    """The state, ``None`` when absent; :class:`RelayError` ``invalid`` for a link, a non-file, unsafe permissions or bad JSON."""
    p = Path(data) / STATE_FILE
    try:
        st = p.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise RelayError("invalid") from None
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES or (os.name == "posix" and st.st_mode & 0o077):
        raise RelayError("invalid")
    try:
        if os.name == "nt":
            from .missions import permissions
            permissions.check_dir(p.parent)
            raw = permissions.read_private_file(p, limit=MAX_BYTES)
            if raw is None:  # disappeared after lstat
                raise RelayError("invalid")
        else:
            raw = p.read_bytes()
        doc = json.loads(raw, parse_constant=lambda _c: (_ for _ in ()).throw(ValueError()),
                         object_pairs_hook=_no_duplicates)
    except Exception:  # noqa: BLE001
        raise RelayError("invalid") from None
    if not _valid(doc):
        raise RelayError("invalid")
    return doc


def _write(data: Path, doc: dict) -> None:
    p = Path(data) / STATE_FILE
    tmp = p.with_name(f".{STATE_FILE}.{secrets.token_hex(6)}.tmp")
    if os.name == "nt":
        _private_windows_dir(p.parent)
    fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            if os.name == "nt":
                from .missions import permissions
                try:
                    permissions.check_fd(fd)  # verify inheritance before writing any bytes
                except (permissions.UnsafeStorage, OSError):
                    raise RelayError("unsafe_storage") from None
            stream.write(json.dumps(doc, sort_keys=True, ensure_ascii=True).encode())
            stream.flush()
            os.fsync(fd)
        win_io.replace(tmp, p)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _private_windows_dir(directory: Path) -> None:
    # State, ledger and SQLite journals inherit this DACL. Never tighten an existing workspace.
    from .missions import permissions
    try:
        permissions.check_dir(directory)
    except (permissions.UnsafeStorage, OSError):
        raise RelayError("unsafe_storage") from None


def _check_data(data) -> Path:
    """``data`` must be exactly Ruby's data dir for this process (never another profile's workspace)."""
    if not isinstance(data, (str, Path)):
        raise RelayError("wrong_data")
    d = Path(data)
    try:
        if not d.is_absolute() or not d.is_dir() or d.resolve() != Path(paths.data_dir()).resolve():
            raise RelayError("wrong_data")
    except OSError:
        raise RelayError("wrong_data") from None
    return d


def status(data) -> dict:
    """``{"state", "host", "platform", "generation"}``; never the target or any identity. Writes nothing. A relay
    whose ledger :func:`_ledger` would refuse reads ``invalid`` too: ``take`` cannot hand anything off then."""
    invalid = {"state": "invalid", "host": "", "platform": "", "generation": 0}
    try:
        doc = _read(Path(data))
    except RelayError:
        return invalid
    if doc is None:
        return {"state": "off", "host": "", "platform": "", "generation": 0}
    if _ledger_refused(Path(data)):
        return invalid
    return {"state": "active" if doc["enabled"] else "disabled", "host": doc["host"], "platform": doc["platform"],
            "generation": doc["generation"]}


def _ledger_refused(data: Path) -> bool:
    """The checks :func:`_ledger` makes on an existing ledger, without creating or opening it: a link, a non-file,
    unsafe permissions or an unreadable entry. An absent ledger is not refused (``take`` creates it owner-only)."""
    import stat as _stat
    p = Path(data) / LEDGER_FILE
    try:
        st = p.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if not _stat.S_ISREG(st.st_mode) or (os.name == "posix" and st.st_mode & 0o077):
        return True
    if os.name == "nt":
        from .missions import permissions
        try:
            permissions.check_dir(p.parent)
            if not permissions.check_file(p):
                return True
            for suffix in ("-journal", "-wal", "-shm"):
                permissions.check_file(p.with_name(p.name + suffix))  # absent is fine
        except (permissions.UnsafeStorage, OSError):
            return True
    return False


def _confirm_code(d: Path, host: str, platform: str, target_sha256: str) -> str:
    return _sha("confirm-relay", SCHEMA, str(d.resolve()), host, platform, target_sha256)[:12]


def enable(data, *, host: str, platform: str, target_sha256: str, now: datetime, confirm: str | None = None) -> dict:
    """Select (or re-point) the relay. Without ``confirm``: nothing changes, returns ``{"confirm_relay": code}``; with
    that code: a new, strictly higher generation, so older handoffs lapse as ``target_changed``. Refused beside native
    notices or a saved private channel."""
    from . import provider_setup
    d = _check_data(data)
    if not (isinstance(host, str) and _LABEL.fullmatch(host) and isinstance(platform, str)
            and _LABEL.fullmatch(platform) and isinstance(target_sha256, str) and _DIGEST.fullmatch(target_sha256)):
        raise RelayError("invalid_request")
    _iso(now)
    if provider_setup.native_file_present(d):
        raise RelayError("native_notices_present")
    try:
        if "messages" in provider_setup.load(d):
            raise RelayError("private_channel_present")
    except provider_setup.SetupError:
        raise RelayError("providers_invalid") from None
    code = _confirm_code(d, host, platform, target_sha256)
    if confirm is None:
        return {**status(d), "confirm_relay": code}
    if not (isinstance(confirm, str) and _CODE.fullmatch(confirm) and secrets.compare_digest(confirm, code)):
        raise RelayError("confirm_mismatch")
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")              # serialises enable / disable / disconnect
        try:
            try:
                old = _read(d)
            except RelayError:
                old = None                   # an invalid file is replaced by an explicit new selection
            gen = max((old or {}).get("generation", 0), _max_generation(lconn)) + 1
            if gen >= 10**9:
                raise RelayError("generation_exhausted")
            _write(d, {"schema": SCHEMA, "generation": gen, "host": host, "platform": platform,
                       "target_sha256": target_sha256, "enabled": True, "changed_at": _iso(now)})
            lconn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('generation', ?)", (gen,))
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    # Return this selection, not a concurrent re-point after releasing the lock.
    return {"state": "active", "host": host, "platform": platform, "generation": gen}


def _max_generation(lconn) -> int:
    row = lconn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    return int(row["value"]) if row is not None else 0


def _lapse_relay(conn, now: datetime, reason: str, *, taken_too: bool) -> int:
    """Every relay handoff (any generation) still pending -> known not sent; with ``taken_too`` every taken one ->
    ``relay:unconfirmed`` (it may have reached the owner). Inside the caller's write transaction."""
    n = 0
    for r in conn.execute("SELECT d.id did, o.id oid, o.tag FROM deliveries d JOIN offers o ON o.id = d.offer_id "
                          "WHERE d.status = 'unconfirmed' AND d.error = ? AND d.transport LIKE ?",
                          (native_offers.PENDING, "native:" + PLATFORM_PREFIX + "%")).fetchall():
        native_offers._lapse(conn, r, now, reason)
        n += 1
    if taken_too:
        n += conn.execute("UPDATE deliveries SET error = ? WHERE status = 'unconfirmed' AND error = ? AND transport "
                          "LIKE ?", (UNCONFIRMED, native_offers.TAKEN, "native:" + PLATFORM_PREFIX + "%")).rowcount
    return n


def _change_state(data, now: datetime, *, conn, drop: bool) -> dict:
    d = _check_data(data)
    _iso(now)
    if conn is not None:
        _owned(conn, d)
    lconn = _ledger(d)
    try:
        # Lock order matches take/confirm: store transaction first, then the relay ledger.
        if conn is not None:
            conn.execute("BEGIN IMMEDIATE")
        lconn.execute("BEGIN IMMEDIATE")
        try:
            try:
                doc = _read(d)
            except RelayError:
                doc = None if drop else _raise("invalid")
            if doc is None and not drop:
                raise RelayError("not_set_up")
            if doc is not None:
                lconn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('generation', ?)",
                              (max(doc["generation"], _max_generation(lconn)),))
            lapsed = 0
            if conn is not None:
                lapsed = _lapse_relay(conn, now, "relay:disconnected" if drop else "relay:disabled",
                                      taken_too=drop)
                conn.execute("COMMIT")
            if drop:
                try:
                    (d / STATE_FILE).unlink()
                except FileNotFoundError:
                    pass
            else:
                _write(d, {**doc, "enabled": False, "changed_at": _iso(now)})
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    except Exception:
        if conn is not None and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        lconn.close()
    return {**status(d), "lapsed": lapsed}


def _raise(code: str):
    raise RelayError(code)


def disable(data, *, now: datetime, conn=None) -> dict:
    """Stop handing off. Still-pending handoffs lapse (known not sent); the file stays (messages stay fenced:
    nothing falls back to another channel)."""
    return _change_state(data, now, conn=conn, drop=False)


def disconnect(data, *, now: datetime, conn=None) -> dict:
    """Remove the relay: pending handoffs lapse, taken ones become ``relay:unconfirmed``, the state file goes (the
    ledger stays, so generations keep increasing if it is enabled again)."""
    return _change_state(data, now, conn=conn, drop=True)


def remove(data) -> None:
    """Delete the state and the ledger (after :func:`disconnect`; used by tests and by an uninstall that archives)."""
    d = Path(data)
    for name in (STATE_FILE, LEDGER_FILE, LEDGER_FILE + "-journal", LEDGER_FILE + "-wal", LEDGER_FILE + "-shm"):
        try:
            (d / name).unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------- the route (tick + host)

def _fingerprint(data: Path, doc: dict) -> str:
    return "r" + _sha(SCHEMA, str(Path(data).resolve()), doc["host"], doc["platform"], doc["target_sha256"],
                      doc["generation"])[:40]


def _current(data: Path, fingerprint: str) -> bool:
    try:
        doc = _read(data)
    except Exception:  # noqa: BLE001
        return False
    return bool(doc and doc["enabled"] and _fingerprint(data, doc) == fingerprint)


def route(data):
    """``native_offers.NativeRoute`` (platform ``relay_<platform>``) while the relay is active, else ``None``. Its
    ``current()`` re-reads the state file."""
    try:
        d = Path(data)
        doc = _read(d)
        if not doc or not doc["enabled"]:
            return None
        fp = _fingerprint(d, doc)
        return native_offers.NativeRoute(platform=PLATFORM_PREFIX + doc["platform"], fingerprint=fp,
                                         current=lambda: _current(d, fp))
    except Exception:  # noqa: BLE001 — fail closed: no route is a hold
        return None


def _route_for(data: Path):
    r = route(data)
    if r is None:
        raise RelayError("not_active")
    return r


# ---------------------------------------------------------------- the ledger (anchors + consumed replies)

def _ledger(data: Path) -> sqlite3.Connection:
    import stat as _stat
    p = Path(data) / LEDGER_FILE
    if os.name == "nt":
        _private_windows_dir(p.parent)
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
    except FileExistsError:
        pass
    st = p.lstat()
    if not _stat.S_ISREG(st.st_mode) or (os.name == "posix" and st.st_mode & 0o077):
        raise RelayError("unsafe_storage")
    if os.name == "nt":
        from .missions import permissions
        try:
            if not permissions.check_file(p):
                raise RelayError("unsafe_storage")
            for suffix in ("-journal", "-wal", "-shm"):
                permissions.check_file(p.with_name(p.name + suffix))  # absent is fine
        except (permissions.UnsafeStorage, OSError):
            raise RelayError("unsafe_storage") from None
    conn = sqlite3.connect(str(p), isolation_level=None, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS anchors (fingerprint TEXT NOT NULL, message_id TEXT NOT NULL,
            delivery_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (fingerprint, message_id));
        CREATE TABLE IF NOT EXISTS consumed (fingerprint TEXT NOT NULL, inbound_id TEXT NOT NULL,
            delivery_id INTEGER NOT NULL, label TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (fingerprint, inbound_id));
        CREATE TABLE IF NOT EXISTS taken (delivery_id INTEGER PRIMARY KEY, taken_at TEXT NOT NULL,
            deliver_by TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS holds (started TEXT NOT NULL, ended TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
    """)
    return conn


def _prune(lconn, now: datetime) -> None:
    cut = _iso(now - 2 * FEEDBACK_WINDOW)
    lconn.execute("DELETE FROM anchors WHERE at < ?", (cut,))
    lconn.execute("DELETE FROM consumed WHERE at < ?", (cut,))
    lconn.execute("DELETE FROM taken WHERE taken_at < ?", (cut,))


def _owned(conn, data: Path) -> None:
    if not native_offers._owns(conn, data):
        raise RelayError("wrong_store")


def _hold_start(data: Path) -> datetime | None:
    """Current continuous HOLD, including a replacement pause or stronger stop."""
    from .hands import authority
    path = paths.hold_path(data)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    text = authority._read_small(path) or ""
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        doc = None
    if isinstance(doc, dict) and doc.get("by") in ("phone", "ui"):
        for key in ("relay_since", "since", "set_at"):
            start = authority.parse_ts(doc.get(key))
            if start is not None:
                return to_utc(start)
    if text.startswith("auto-stop:"):
        text = text.partition(" ")[2]
    return authority.parse_ts(text.strip()) or datetime.fromtimestamp(st.st_mtime, timezone.utc)


def hold_since(data: Path, now: datetime) -> datetime:
    """Carry forward the start on replacement without making STOP depend on a working ledger."""
    if os.path.lexists(Path(data) / STATE_FILE):
        return _hold_start(Path(data)) or now
    return now


def remember_hold(data: Path, now: datetime | None = None) -> None:
    """Persist the half-open interval *before* lifting. If journalling fails, leave HOLD on."""
    data = Path(data)
    if not present(data):
        return
    start = _hold_start(data)
    if start is None:
        return
    end = now or datetime.now(timezone.utc)
    lconn = _ledger(data)
    try:
        lconn.execute("INSERT INTO holds(started, ended) VALUES (?, ?)", (_iso(start), _iso(end)))
        lconn.execute("DELETE FROM holds WHERE ended < ?", (_iso(end - 2 * FEEDBACK_WINDOW),))
    finally:
        lconn.close()


def _held_at(data: Path, lconn, when: datetime) -> bool:
    start = _hold_start(data)
    if start is not None and start <= when:
        return True
    stamp = _iso(when)
    return lconn.execute("SELECT 1 FROM holds WHERE started <= ? AND ended > ? LIMIT 1",
                         (stamp, stamp)).fetchone() is not None


def _window(lconn, did: int, now: datetime):
    """Missing pickup evidence is uncertain too; never infer a fresh window from the attempt."""
    t = lconn.execute("SELECT taken_at, deliver_by FROM taken WHERE delivery_id = ?", (did,)).fetchone()
    if t and to_utc(now) < to_utc(datetime.fromisoformat(t["taken_at"])) + CONFIRM_TTL:
        return t
    return None


def _expire(conn, did: int) -> None:
    conn.execute("UPDATE deliveries SET error = ? WHERE id = ? AND status = 'unconfirmed' AND error = ?",
                 (UNCONFIRMED, did, native_offers.TAKEN))


def _require_window(conn, lconn, did: int, now: datetime):
    t = _window(lconn, did, now)
    if t is None:
        _expire(conn, did)
        conn.execute("COMMIT")  # persist uncertainty even though we refuse the report
        raise RelayError("too_late")
    return t


def _sweep(conn, lconn, now: datetime) -> None:
    for row in conn.execute("SELECT id FROM deliveries WHERE status = 'unconfirmed' AND error = ? "
                            "AND transport GLOB 'native:relay_*'", (native_offers.TAKEN,)).fetchall():
        if _window(lconn, row["id"], now) is None:
            _expire(conn, row["id"])


# ---------------------------------------------------------------- host operations

def take(conn, *, data, now: datetime, generation: int | None = None, limit: int = 1) -> list[dict]:
    """The live handoffs pinned to the active relay, consumed once (at most ``limit``, oldest first; the rest stay
    pending): ``[{"generation", "ref", "tag", "text", "expires_at", "deliver_by"}]``; ``[]`` means nothing to send.
    A ``generation`` that is not the relay's current one (re-pointed, or set up again since the host saved it) raises
    :class:`RelayError` ``generation_mismatch`` with nothing consumed, so it never reads as "nothing to send"; the host
    re-reads ``relay status``. Any other error is ``[]`` with nothing consumed."""
    try:
        d = Path(data)
        _owned(conn, d)
        if type(generation) is not int or not 1 <= generation < 10**9 or not present(d):
            return []
        _iso(now)
        if type(limit) is not int or not 1 <= limit <= MAX_TAKE:
            return []
    except Exception:  # noqa: BLE001
        return []
    try:
        lconn = _ledger(d)
    except Exception:  # noqa: BLE001
        return []
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except Exception:  # noqa: BLE001
            return []
        out = []
        try:
            lconn.execute("BEGIN IMMEDIATE")
            doc = _read(d)
            if doc and (doc["generation"] != generation or _max_generation(lconn) != generation):
                raise RelayError("generation_mismatch")
            if not doc or not doc["enabled"]:
                raise RelayError("not_active")
            r = _route_for(d)
            if r.fingerprint != _fingerprint(d, doc):
                raise RelayError("generation_mismatch")
            _sweep(conn, lconn, now)
            rows = native_offers.take_rows(conn, d, now, r, limit=limit)
            for x in rows:
                by = to_utc(now) + DELIVER_WINDOW
                if x["expires_at"]:
                    by = min(by, to_utc(datetime.fromisoformat(x["expires_at"])))
                lconn.execute("INSERT OR REPLACE INTO taken(delivery_id, taken_at, deliver_by) VALUES (?,?,?)",
                              (x["did"], _iso(now), _iso(by)))
                out.append({"generation": generation, "ref": f"delivery:{x['did']}", "tag": x["tag"],
                            "text": x["text"],
                            "expires_at": x["expires_at"], "deliver_by": _iso(by)})
            lconn.execute("COMMIT")
            conn.execute("COMMIT")
        except Exception as exc:  # noqa: BLE001
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            if isinstance(exc, RelayError) and exc.args == ("generation_mismatch",):
                raise RelayError("generation_mismatch") from None   # after the rollback: nothing consumed
            return []
        return out
    finally:
        lconn.close()


def _taken_row(conn, r, did: int):
    return conn.execute(
        "SELECT d.id did, d.attempted_at, d.status, d.error, o.id oid, o.tag, o.item_ref, o.shadow, o.state ostate, "
        "o.created_at offer_created_at FROM deliveries d "
        "JOIN offers o ON o.id = d.offer_id WHERE d.id = ? AND d.transport = ? AND d.chat_id = ?",
        (did, r.transport, r.chat_ref)).fetchone()


def _ref_id(ref) -> int:
    m = _REF.fullmatch(ref) if isinstance(ref, str) else None
    if m is None:
        raise RelayError("invalid_ref")
    return int(m.group(1))


def confirm(conn, *, data, now: datetime, ref: str, message_ids: list[str] | tuple = (),
            evidence: str = "message_id", delivered_at: datetime | None = None,
            cleared_at: datetime | None = None) -> dict:
    """The host delivered a taken handoff at ``delivered_at`` (default: now). ``evidence="message_id"``: the platform
    message id(s) it got back (first = the main message). ``evidence="host_ack"``: its delivery layer acknowledged the
    send positively but returned no id (no anchor yet; the first bound reply adopts one). Nothing else confirms. A
    delivery past ``deliver_by`` or after a HOLD appeared is recorded as such and trips a safety stop. ``cleared_at``
    (only the assistant plugin's own entry passes it: when Ruby cleared this send just before it started) judges
    lateness by that time instead; a HOLD is still judged by the delivery time."""
    from . import safety
    d = Path(data)
    _owned(conn, d)
    r = _route_for(d)
    did = _ref_id(ref)
    if evidence not in EVIDENCE or not isinstance(message_ids, (list, tuple)):
        raise RelayError("invalid_evidence")
    message_ids = list(message_ids)
    if (evidence == "message_id") != bool(message_ids):
        raise RelayError("invalid_evidence")
    if (len(message_ids) > MAX_IDS or not all(isinstance(m, str) and _MSGID.fullmatch(m) for m in message_ids)
            or len(set(message_ids)) != len(message_ids)):
        raise RelayError("invalid_message_id")
    when = to_utc(delivered_at if delivered_at is not None else now)
    _iso(now)
    _iso(when)
    if when > to_utc(now) + CLOCK_SKEW:
        raise RelayError("invalid_delivered_at")
    lconn = _ledger(d)
    stop = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = _taken_row(conn, r, did)
            if row is None:
                raise RelayError("unknown_ref")
            if row["status"] != "unconfirmed" or row["error"] != native_offers.TAKEN:
                raise RelayError("not_taken")
            # Same order as a lift: stabilize the live file before the journal snapshot.
            with hold_lock.locked(d):
                lconn.execute("BEGIN IMMEDIATE")
                t = _require_window(conn, lconn, did, now)
                if row["shadow"]:
                    raise RelayError("shadow")
                if row["ostate"] != "unconfirmed":
                    raise RelayError("offer_closed")         # withdrawn / expired meanwhile: nothing to learn from
                taken_at = to_utc(datetime.fromisoformat(t["taken_at"]))
                deliver_by = to_utc(datetime.fromisoformat(t["deliver_by"]))
                if when < taken_at - CLOCK_SKEW:
                    raise RelayError("invalid_delivered_at")
                held = _held_at(d, lconn, when)
            mark = CONFIRMED
            if held:
                mark, stop = CONFIRMED_HELD, "hold_violation"
            elif (min(when, to_utc(cleared_at)) if cleared_at is not None else when) >= deliver_by:
                mark, stop = CONFIRMED_LATE, "relay_late"
            for m in message_ids:
                if lconn.execute("SELECT 1 FROM anchors WHERE fingerprint = ? AND message_id = ?",
                                 (r.fingerprint, m)).fetchone():
                    raise RelayError("duplicate_message_id")
            conn.execute("UPDATE deliveries SET status = 'confirmed', message_ref = ?, error = ? WHERE id = ? AND "
                         "status = 'unconfirmed' AND error = ?",
                         (message_ids[0] if message_ids else None, mark, did, native_offers.TAKEN))
            for m in message_ids:
                lconn.execute("INSERT INTO anchors(fingerprint, message_id, delivery_id, at) VALUES (?,?,?,?)",
                              (r.fingerprint, m, did, _iso(now)))
            lconn.execute("COMMIT")
            conn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        _prune(lconn, now)
    finally:
        lconn.close()
    if stop is not None:
        safety.stop(conn, d, stop, now, ref=row["tag"])
    return {"ref": ref, "state": "confirmed", "tag": row["tag"], "evidence": evidence,
            **({"safety_stop": stop} if stop else {})}


def decline(conn, *, data, now: datetime, ref: str, reason: str) -> dict:
    """The host decided not to deliver a taken (or still pending) handoff: known not sent."""
    from . import caps
    d = Path(data)
    _owned(conn, d)
    r = _route_for(d)
    did = _ref_id(ref)
    if not isinstance(reason, str) or not _REASON.fullmatch(reason):
        raise RelayError("invalid_reason")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _taken_row(conn, r, did)
        if row is None:
            raise RelayError("unknown_ref")
        if row["status"] != "unconfirmed" or row["error"] not in (native_offers.TAKEN, native_offers.PENDING):
            raise RelayError("not_taken")
        if row["error"] == native_offers.TAKEN:
            lconn = _ledger(d)
            try:
                _require_window(conn, lconn, did, now)
            finally:
                lconn.close()
        why = f"relay:declined:{reason}"[:80]
        conn.execute("UPDATE deliveries SET status = 'not_sent', error = ?, onboarding = 0 WHERE id = ?", (why, did))
        conn.execute("UPDATE offers SET state = 'expired', state_reason = ?, updated_at = ? WHERE id = ? AND "
                     "state = 'unconfirmed'", (why, store.iso(now), row["oid"]))
        caps.release_unsent(conn, surface="offer", ref=row["tag"], now=now)
        run = _rhythm_run(row["item_ref"])
        if run is not None:      # a declined Daily Rhythm message is not lost: its slot reopens once (see rhythm)
            from . import rhythm
            conn.execute("SAVEPOINT rhythm_reopen")
            try:
                rhythm.reopen_after_decline(conn, run, now)
                conn.execute("RELEASE rhythm_reopen")
            except Exception:    # the decline itself must still stand; the slot just stays closed
                conn.execute("ROLLBACK TO rhythm_reopen")
                conn.execute("RELEASE rhythm_reopen")
        notice_slot = _rhythm_mute_slot(row["item_ref"])
        if notice_slot is not None:   # an explicitly declined notice is known unsent: keep it owed
            from . import rhythm
            conn.execute("SAVEPOINT rhythm_notice")
            try:
                rhythm.requeue_mute_notice(conn, notice_slot, row["offer_created_at"])
                conn.execute("RELEASE rhythm_notice")
            except Exception:    # the decline itself must still stand; the notice just stays closed
                conn.execute("ROLLBACK TO rhythm_notice")
                conn.execute("RELEASE rhythm_notice")
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return {"ref": ref, "state": "declined", "tag": row["tag"]}


def _rhythm_run(item_ref) -> int | None:
    """``rhythm:<slot>:<run>`` -> the rhythm run's primary key (a relayed Daily Rhythm message), else ``None``."""
    parts = str(item_ref or "").split(":")
    if len(parts) == 3 and parts[0] == "rhythm" and parts[2].isascii() and parts[2].isdecimal():
        return int(parts[2])
    return None


def _rhythm_mute_slot(item_ref) -> str | None:
    """``rhythm:mute:<slot>`` -> the muted slot for a relayed mute notice, else ``None``."""
    parts = str(item_ref or "").split(":")
    return parts[2] if len(parts) == 3 and parts[0] == "rhythm" and parts[1] == "mute" else None


def feedback(conn, *, data, now: datetime, reply_to: str, inbound_id: str, text: str, ref: str | None = None) -> dict:
    """The owner's reply (as authenticated by the host) to one of this relay's confirmed messages -> at most one label.
    ``reply_to`` is the replied-to platform message id. With ``ref`` the host bound the reply to that delivery itself:
    an unanchored confirmed delivery adopts ``reply_to`` as its anchor; an anchored one must match it. Returns
    ``{"result": "label", ...}`` or ``{"result": <refusal code>}``; only a label (and its adopted anchor) is written."""
    from . import channel_feedback
    d = Path(data)
    _owned(conn, d)
    r = _route_for(d)
    if not (isinstance(reply_to, str) and _MSGID.fullmatch(reply_to) and isinstance(inbound_id, str)
            and _MSGID.fullmatch(inbound_id)):
        raise RelayError("invalid_message_id")
    did = _ref_id(ref) if ref is not None else None
    lconn = _ledger(d)
    try:
        if lconn.execute("SELECT 1 FROM anchors WHERE fingerprint = ? AND message_id = ?",
                         (r.fingerprint, inbound_id)).fetchone():
            return {"result": "echo"}
        if reply_to == inbound_id:
            return {"result": "receipt_mismatch"}          # a reply cannot anchor itself
        a = lconn.execute("SELECT delivery_id FROM anchors WHERE fingerprint = ? AND message_id = ?",
                          (r.fingerprint, reply_to)).fetchone()
        adopt = False
        if a is not None:
            if did is not None and a["delivery_id"] != did:
                return {"result": "receipt_mismatch"}
            did = a["delivery_id"]
        elif did is None:
            return {"result": "no_receipt"}
        else:
            if lconn.execute("SELECT 1 FROM anchors WHERE fingerprint = ? AND delivery_id = ?",
                             (r.fingerprint, did)).fetchone():
                return {"result": "receipt_mismatch"}       # anchored elsewhere: this reply is to another message
            adopt = True
        row = conn.execute("SELECT d.offer_id, d.attempted_at, o.tag, o.kind, o.item_ref FROM deliveries d JOIN offers o ON o.id = "
                           "d.offer_id WHERE d.id = ? AND d.status = 'confirmed' AND d.transport = ? AND d.chat_id = ? "
                           "AND o.shadow = 0", (did, r.transport, r.chat_ref)).fetchone()
        if row is None:
            return {"result": "no_receipt" if a is None else "receipt_mismatch"}
        if to_utc(datetime.fromisoformat(row["attempted_at"])) + FEEDBACK_WINDOW < to_utc(now):
            return {"result": "expired"}
        if lconn.execute("SELECT 1 FROM consumed WHERE fingerprint = ? AND inbound_id = ?",
                         (r.fingerprint, inbound_id)).fetchone():
            return {"result": "replay"}
        kind, label, reaction = channel_feedback.classify(text)
        from . import feedback as _fb, questions
        asked = (row["kind"] == "question" and conn.execute(
            "SELECT 1 FROM questions WHERE offer_id = ? AND state IN ('asked','answered')", (row["offer_id"],)).fetchone() is not None)
        norm = _fb._norm_reply(text)
        handling_state = _fb.HANDLING_WORDS.get(norm)
        # classify() caps rating length. A long argument must not hide a command head.
        control = (kind == "control" or norm in channel_feedback.CONTROL_WORDS
                   or norm.split(" ", 1)[0] in channel_feedback.CONTROL_HEADS)
        if handling_state is not None:
            action = "handling"
        elif control and not (asked and norm in ("yes", "no")):
            return {"result": "no_authority"}
        elif asked and kind != "label":
            action = "answer"
        elif kind == "label":
            action = "label"
        else:
            return {"result": "not_feedback"}
        if action == "handling" and not row["item_ref"]:
            return {"result": "not_feedback"}
        label = {"answer": "answer", "handling": "handling"}.get(action, label)
        try:
            lconn.execute("BEGIN IMMEDIATE")
            if adopt:
                lconn.execute("INSERT INTO anchors(fingerprint, message_id, delivery_id, at) VALUES (?,?,?,?)",
                              (r.fingerprint, reply_to, did, _iso(now)))
            lconn.execute("INSERT INTO consumed(fingerprint, inbound_id, delivery_id, label, at) VALUES (?,?,?,?,?)",
                          (r.fingerprint, inbound_id, did, label, _iso(now)))
            lconn.execute("COMMIT")
        except sqlite3.IntegrityError:
            lconn.execute("ROLLBACK")
            return {"result": "replay"}
        if adopt:
            conn.execute("UPDATE deliveries SET message_ref = ? WHERE id = ? AND message_ref IS NULL", (reply_to, did))
        if action == "answer":
            ans = questions.answer_for_offer(conn, row["offer_id"], text, now)
            return {"result": "answer" if ans else "not_feedback", "tag": row["tag"], "ref": f"delivery:{did}"}
        if action == "handling":
            from . import handling
            try:
                handling.mark(conn, row["item_ref"], now=now, state=handling_state, source="reply",
                              hours_doc=_fb._hours_doc(conn, now))
            except handling.HandlingError:
                return {"result": "not_feedback"}
            return {"result": "handling", "state": handling_state, "tag": row["tag"], "ref": f"delivery:{did}"}
        store.set_feedback(conn, row["offer_id"], label, now, reaction=reaction, source="reply")
        run = _rhythm_run(row["item_ref"])
        if run is not None:      # a reply to a relayed Daily Rhythm message labels its run (and feeds the auto-mute)
            from . import rhythm
            try:
                rhythm.on_label(conn, run, label, reaction, now)
            except Exception:  # noqa: BLE001 — the offer label is recorded either way
                pass
        return {"result": "label", "label": label, "tag": row["tag"], "ref": f"delivery:{did}"}
    finally:
        lconn.close()


def history(conn, *, data, now: datetime, days: int = 7) -> list[dict]:
    """Content-free lifecycle of this relay's handoffs (any generation) in the last ``days``: ref, tag, state
    (``pending`` | ``taken`` | ``delivered`` | ``declined`` | ``lapsed`` | ``unconfirmed``), times and the label."""
    _owned(conn, Path(data))
    # No relay rows: standalone history must not create a relay ledger.
    if conn.execute("SELECT 1 FROM deliveries WHERE status = 'unconfirmed' AND error = ? "
                    "AND transport GLOB 'native:relay_*' LIMIT 1", (native_offers.TAKEN,)).fetchone():
        lconn = _ledger(Path(data))
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _sweep(conn, lconn, now)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            lconn.close()
    since = _iso(now - timedelta(days=max(1, min(int(days), 60))))
    rows = conn.execute(
        "SELECT d.id did, d.status, d.error, d.attempted_at, o.tag, o.kind, "
        "(SELECT label FROM feedback f WHERE f.offer_id = o.id AND f.source = 'reply') label FROM deliveries d "
        "JOIN offers o ON o.id = d.offer_id WHERE d.transport LIKE ? AND d.attempted_at >= ? ORDER BY d.id",
        ("native:" + PLATFORM_PREFIX + "%", since)).fetchall()
    out = []
    for x in rows:
        err = x["error"] or ""
        if x["status"] == "confirmed":
            st = "delivered"
        elif err == native_offers.PENDING:
            st = "pending"
        elif err == native_offers.TAKEN:
            st = "taken"
        elif err.startswith("relay:declined:"):
            st = "declined"
        elif err == UNCONFIRMED:
            st = "unconfirmed"
        else:
            st = "lapsed"
        out.append({"ref": f"delivery:{x['did']}", "tag": x["tag"], "state": st, "at": x["attempted_at"],
                    "reason": err[:80] if st in ("declined", "lapsed") else "", "label": x["label"] or ""})
    return out
