"""#43: the ready-made assistant plugin's side of the host relay (``plugins/ruby_relay`` + ``ruby.relay_cli``).

``plugins/ruby_relay`` runs in the user's main assistant (another Hermes profile on this computer). It reaches Ruby
only through ``ruby.relay_cli`` (Ruby's own profile, a child process), never in its process. Every message it
delivers is Ruby's exact text after ``Ruby: ``. A reply belongs to Ruby only when it replies to one of Ruby's
messages there, or is exactly an answer Ruby's one waiting message accepts; everything else stays the assistant's.
Approvals (``go``, ``undo``, plan answers) need the person and the private chat the user confirmed with a test
message (Hermes' own verified sender id and chat id, stored here only as digests) plus the Ruby message the reply
answers. A reply from anyone else, from a group, written by the assistant itself, forwarded, edited or delayed is
refused. Day plans and Max support use :func:`text_route` (a ``work_channels.MinimumRoute`` with verified replies,
no work permission); judged offers and Daily Rhythm keep ``host_relay``'s handoffs and gates. Delivery is sent, not
sent or unknown; unknown is never sent again.

Round 2: approvals. While the user has also turned on "approvals through your assistant" (:func:`approvals_ready`:
an explicit, separately confirmed ``grant_source`` entry in ``ruby-hands``' ``hands.json`` that names only this
binding's pointers, never another chat's ids), a verified reply of the confirmed person takes exactly the path a
Telegram reply takes (``questions.record_reply`` -> ``feedback.record_text_feedback`` -> ``acting`` -> the user's
grant -> Hands), with a grant source made only of this binding's pointers. Without that entry nothing that would
change something is offered here (the plain suggestion still goes). A relay without a confirmed person (the
terminal-only relay) keeps ``host_relay``'s rules unchanged. Each assistant profile polls with its own name; only the
chosen one is handed anything and only its chat's replies can be Ruby's.

Kept out of ``host_relay`` on purpose: that module is in the static import closure Ruby Controls pins for its
provider card, and nothing there imports this one. The new rows are lazy tables in ``host-relay.sqlite3``;
``host-relay.json`` keeps its exact format, so an older Ruby still reads (and holds) the same relay.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import native_offers, paths
from .host_relay import (CLOCK_SKEW, CONFIRM_TTL, FEEDBACK_WINDOW, LEDGER_FILE, MAX_TAKE, PLATFORM_PREFIX, RelayError,
                         _DIGEST, _MSGID, _REASON, _check_data, _fingerprint, _iso, _ledger_refused, _owned, _read,
                         feedback, present, route, status, take)
from .host_relay import _ledger as _hr_ledger
from .schedule import to_utc

_ASSISTANT_TABLES = """
    CREATE TABLE IF NOT EXISTS texts (id INTEGER PRIMARY KEY, ref TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
        generation INTEGER NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL, deliver_by TEXT NOT NULL,
        state TEXT NOT NULL, message_id TEXT, taken_at TEXT, settled_at TEXT, reason TEXT);
    CREATE TABLE IF NOT EXISTS binding (singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        generation INTEGER NOT NULL, platform TEXT NOT NULL, profile TEXT NOT NULL, chat_sha256 TEXT NOT NULL,
        owner_sha256 TEXT NOT NULL, chat_name TEXT NOT NULL, owner_name TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS pairing (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), profile TEXT NOT NULL,
        platform TEXT NOT NULL, chat_sha256 TEXT NOT NULL, chat_name TEXT NOT NULL, text_id INTEGER NOT NULL,
        owner_sha256 TEXT, owner_name TEXT, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS earlier (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), kind TEXT NOT NULL,
        fingerprint TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS pieces (generation INTEGER NOT NULL, message_id TEXT NOT NULL, ref TEXT NOT NULL,
        state TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (generation, message_id));
    CREATE TABLE IF NOT EXISTS approvals (singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        generation INTEGER NOT NULL, chat_ptr TEXT NOT NULL, user_ptr TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS confirm_links (text_id INTEGER PRIMARY KEY, proposal_id INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS refusals (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), reason TEXT NOT NULL,
        at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cleanup (kind TEXT NOT NULL, entry TEXT NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (kind, entry));
    CREATE TABLE IF NOT EXISTS handed (ref TEXT PRIMARY KEY, mode TEXT NOT NULL, generation INTEGER NOT NULL,
        fingerprint TEXT NOT NULL, profile TEXT NOT NULL, platform TEXT NOT NULL, chat_sha256 TEXT NOT NULL,
        owner_sha256 TEXT NOT NULL, ruby_mode TEXT NOT NULL, approvals INTEGER NOT NULL, calendar INTEGER NOT NULL,
        taken_at TEXT NOT NULL, cleared_at TEXT);
"""

PREFIX = "Ruby: "


def _ledger(d) -> sqlite3.Connection:
    """The relay ledger (``host_relay._ledger``) with this module's tables, created lazily on first use."""
    conn = _hr_ledger(d)
    conn.executescript(_ASSISTANT_TABLES)
    return conn
TEXT_WAIT = timedelta(seconds=45)       # a day-plan / support text waits this long for the assistant to take it
TEXT_GRACE = timedelta(seconds=20)      # ... then this long for the receipt of a taken one (else: unknown)
TEST_WAIT = timedelta(minutes=10)       # the setup test message
SEEN_FRESH = timedelta(seconds=90)      # the plugin polls every 20 s: older means the assistant is off
WAITING_WINDOW = timedelta(hours=12)    # an unquoted answer only matches a Ruby message this recent
APPROVAL_DELAY = timedelta(minutes=15)  # a reply written longer ago than this (a delayed update) acts on nothing
POLL_STEP = 0.5
WAKE_FILE = "host-relay.wake"
MARKER = "host-relay.assistant"         # the chosen assistant profile's name while set up (the plugin's cheap check)
MAX_PIECES = 16
UNKNOWN_PIECE = ("I can't be sure that message reached you in full, so I can't act on a reply to it. Nothing "
                 "changed.")

_TEXT_REF = re.compile(r"text:([0-9]{1,12})")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_PLATFORM_NAME = re.compile(r"[a-z][a-z0-9_]{0,23}")
NOT_YOURS = "I can only take the replies my message asks for. Nothing changed."
# The plugin's own refusals before a send (its destination proof, ``plugins/ruby_relay``): known not sent, each shown
# in Ruby Controls in plain words. Any other decline reason is shown as a plain "not sent".
REFUSALS = ("not_private", "other_person", "no_proof", "matrix_encrypted", "unsupported_platform", "too_long",
            "chat_unknown", "late", "check_failed")
# The plugin asks Ruby once more about each taken message after its proof and right before the send (:func:`check`).
# The send must still fit before ``deliver_by``: Hermes' standalone Discord sender gives a whole send 30 s, and its
# Telegram sender waits 20 s for the service's answer; Matrix's sender allows 45 s per event, so a slow Matrix send
# can land after ``deliver_by``. It is judged by its clearance time then (``host_relay.confirm``), never sent twice.
SEND_MARGIN = timedelta(seconds=30)


def _clock() -> datetime:
    return datetime.now(timezone.utc)


def _pause(seconds: float) -> None:
    import time
    time.sleep(seconds)


def chat_digest(platform: str, chat_id) -> str:
    """The stored form of the confirmed private chat (the plugin computes the same; Ruby never keeps the id)."""
    return hashlib.sha256(f"ruby-relay-chat:{platform}:{chat_id}".encode()).hexdigest()


def person_digest(platform: str, user_id) -> str:
    """The stored form of the confirmed person: Hermes' verified sender id on that platform."""
    return hashlib.sha256(f"ruby-relay-person:{platform}:{user_id}".encode()).hexdigest()


def _name(value) -> str:
    text = " ".join(str(value or "").split())[:80]
    return "".join(c for c in text if ord(c) >= 32 and ord(c) != 127)


def _touch_wake(d: Path) -> None:
    """A hint for the plugin that a text waits (it checks this file's time every second). Never required."""
    try:
        fd = os.open(d / WAKE_FILE, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, b"1")
        finally:
            os.close(fd)
        os.utime(d / WAKE_FILE)
    except OSError:
        pass


def _write_marker(d: Path, profile: str) -> None:
    """The chosen assistant's profile name, for the plugin's cheap "is there anything to do" check. A hint only:
    every call is checked again against the binding / pairing."""
    try:
        fd = os.open(d / MARKER, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, profile.encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def _drop_marker(d: Path) -> None:
    try:
        if os.path.lexists(d / MARKER):
            os.unlink(d / MARKER)
    except OSError:
        pass


def _binding(lconn, doc):
    """The confirmed person and chat of this exact selection (generation, platform and chat digest), or None."""
    if not doc:
        return None
    row = lconn.execute("SELECT * FROM binding WHERE singleton = 1").fetchone()
    if row is None or row["generation"] != doc["generation"] or row["platform"] != doc["platform"] \
            or row["chat_sha256"] != doc["target_sha256"]:
        return None
    return row


def _seen(lconn) -> datetime | None:
    row = lconn.execute("SELECT value FROM meta WHERE key = 'seen_at'").fetchone()
    return datetime.fromtimestamp(int(row["value"]), timezone.utc) if row is not None else None


def _fresh(lconn, now: datetime) -> bool:
    seen = _seen(lconn)
    return seen is not None and to_utc(now) - seen <= SEEN_FRESH and seen - to_utc(now) <= CLOCK_SKEW


def _identity(d: Path, doc: dict, b):
    from .channel_contract import ChannelIdentity
    return ChannelIdentity(PLATFORM_PREFIX + doc["platform"], profile=b["profile"], account=doc["host"],
                           owner=b["owner_sha256"], destination=native_offers.TRANSPORT_PREFIX + _fingerprint(d, doc),
                           generation=doc["generation"])


_CAPS = dict(private_chat=True, fixed_destination=True, confirmed_destination=True, full_text=True,
             delivery_outcome=True, verified_replies=True)


def text_route(data):
    """The relay as a ``work_channels.MinimumRoute`` for day plans and Max support, or None: only while the relay
    is active, its person and chat are confirmed (:func:`bind`) and the assistant polled within :data:`SEEN_FRESH`.
    ``current()`` re-reads all three before every send. It carries no work permission (none can be saved for it)."""
    from . import work_channels
    from .channel_contract import Channel, ChannelCapabilities
    d = Path(data)
    try:
        doc = _read(d)
        if not doc or not doc["enabled"] or _ledger_refused(d):
            return None
        lconn = _ledger(d)
        try:
            b = _binding(lconn, doc)
            if b is None:
                return None
            ident = _identity(d, doc, b)
        finally:
            lconn.close()
    except Exception:  # noqa: BLE001 — fail closed: no route
        return None
    caps = ChannelCapabilities(**_CAPS)

    def current():
        doc2 = _read(d)
        if not doc2 or not doc2["enabled"] or _ledger_refused(d):
            return None
        lc = _ledger(d)
        try:
            b2 = _binding(lc, doc2)
            if b2 is None or _identity(d, doc2, b2) != ident or not _fresh(lc, _clock()):
                return None
        finally:
            lc.close()
        return Channel(ident, caps, current=True)

    return work_channels.MinimumRoute(channel=Channel(ident, caps, current=True), current=current,
                                      send=lambda identity, text, ref: _send_text(d, identity, text, ref),
                                      ledger_path=d.absolute() / "channels" / "ledger.sqlite3")


class _Sent:
    def __init__(self, success: bool, *, message_id=None, chat_id=None, nothing_sent: bool = False, more=()):
        self.success, self.message_id, self.chat_id, self.nothing_sent = success, message_id, chat_id, nothing_sent
        self.continuation_message_ids = tuple(more)


def _send_text(d: Path, identity, text: str, ref: str):
    """One text for the assistant to deliver, then wait for what happened: a receipt (sent), a known no-send (the
    assistant did not take it in time, or declined) or unknown (taken, no receipt). Never queued twice. Max support's
    reset (numbered choices that change the task list) is not offered here unless approvals through the assistant
    are on: it could not be approved."""
    now = _clock()
    if isinstance(ref, str) and ref.startswith("support:reset:") and approvals_ready(d) is not True:
        return _Sent(False, nothing_sent=True)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            doc = _read(d)
            if (not doc or not doc["enabled"] or doc["generation"] != identity.generation
                    or _binding(lconn, doc) is None or not isinstance(text, str) or not text.strip()):
                lconn.execute("ROLLBACK")
                return _Sent(False, nothing_sent=True)
            tid = lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) "
                                "VALUES (?, 'text', ?, ?, ?, ?, 'pending')",
                                (ref, doc["generation"], text, _iso(now), _iso(now + TEXT_WAIT))).lastrowid
            lconn.execute("COMMIT")
        except sqlite3.IntegrityError:          # this claim was queued before: it may have gone out
            lconn.execute("ROLLBACK")
            return _Sent(False)
    finally:
        lconn.close()
    _touch_wake(d)
    while True:
        _pause(POLL_STEP)
        now = _clock()
        lconn = _ledger(d)
        try:
            row = lconn.execute("SELECT state, message_id, deliver_by FROM texts WHERE id = ?", (tid,)).fetchone()
            by = to_utc(datetime.fromisoformat(row["deliver_by"]))
            if row["state"] == "confirmed":
                more = [x[0] for x in lconn.execute("SELECT message_id FROM pieces WHERE ref = ? AND state = 'sent' "
                                                    "AND message_id != ? ORDER BY rowid",
                                                    (f"text:{tid}", row["message_id"]))]
                return _Sent(True, message_id=row["message_id"], chat_id=identity.destination, more=more)
            if row["state"] in ("declined", "lapsed"):
                return _Sent(False, nothing_sent=True)
            if row["state"] == "pending" and now >= by:
                if lconn.execute("UPDATE texts SET state = 'lapsed', settled_at = ?, reason = 'not_taken' WHERE id = ? "
                                 "AND state = 'pending'", (_iso(now), tid)).rowcount:
                    return _Sent(False, nothing_sent=True)
            elif row["state"] != "pending" and now >= by + TEXT_GRACE:
                return _Sent(False)             # taken, no receipt: it may have arrived; never sent again
        finally:
            lconn.close()


def _pairing(lconn):
    return lconn.execute("SELECT p.*, t.state test_state, t.message_id test_message_id, t.reason test_reason FROM "
                         "pairing p LEFT JOIN texts t ON t.id = p.text_id WHERE p.singleton = 1").fetchone()


def pair(data, *, profile: str, platform: str, chat_sha256: str, chat_name: str, now: datetime) -> dict:
    """Setup: one test message for the chosen assistant and private chat (pressed by the user in Controls). The
    assistant delivers it; the user replies to it there, which confirms the person (:func:`reply`). Refused while a
    relay exists: turn it off first. Writes only the relay ledger (and the plugin's marker)."""
    d = _check_data(data)
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile) and isinstance(platform, str)
            and _PLATFORM_NAME.fullmatch(platform) and isinstance(chat_sha256, str) and _DIGEST.fullmatch(chat_sha256)):
        raise RelayError("invalid_request")
    _iso(now)
    if present(d):
        raise RelayError("relay_present")
    text = ("This is a test message from Ruby. Reply to this message (any word) so Ruby knows it reached you, "
            "then finish in Ruby Controls.")
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            old = lconn.execute("SELECT text_id FROM pairing WHERE singleton = 1").fetchone()
            if old is not None:   # a newer test replaces the older one; an older one still waiting is not sent
                lconn.execute("UPDATE texts SET state = 'lapsed', settled_at = ?, reason = 'replaced' WHERE id = ? "
                              "AND state = 'pending'", (_iso(now), old["text_id"]))
            tid = lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) VALUES "
                                "(?, 'test', 0, ?, ?, ?, 'pending')",
                                (f"test:{secrets.token_hex(8)}", text, _iso(now), _iso(now + TEST_WAIT))).lastrowid
            lconn.execute("INSERT OR REPLACE INTO pairing(singleton, profile, platform, chat_sha256, chat_name, "
                          "text_id, owner_sha256, owner_name, at) VALUES (1, ?, ?, ?, ?, ?, NULL, NULL, ?)",
                          (profile, platform, chat_sha256, _name(chat_name), tid, _iso(now)))
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    _write_marker(d, profile)
    _touch_wake(d)
    return pairing_view(d)


def _ledger_ready(d: Path) -> bool:
    return (d / LEDGER_FILE).exists() and not _ledger_refused(d)


def pairing_view(data) -> dict | None:
    """``{profile, platform, chat_name, test: waiting|taken|sent|not_sent|unknown, person, reason}`` or None (no ids).
    ``reason``: the plugin's own refusal code (:data:`REFUSALS`) when the test message was refused, else None."""
    d = Path(data)
    if not _ledger_ready(d):
        return None
    lconn = _ledger(d)
    try:
        p = _pairing(lconn)
    finally:
        lconn.close()
    if p is None:
        return None
    test = {"pending": "waiting", "taken": "taken", "confirmed": "sent", "declined": "not_sent",
            "lapsed": "not_sent", "unconfirmed": "unknown"}.get(p["test_state"], "not_sent")
    return {"profile": p["profile"], "platform": p["platform"], "chat_name": p["chat_name"], "test": test,
            "person": p["owner_name"] if p["owner_sha256"] else None, "reason": _refusal(p["test_reason"])}


def _refusal(reason) -> str | None:
    code = str(reason or "").removeprefix("relay:declined:")
    return code if code in REFUSALS else None


def note_refusal(data, *, reason, now: datetime) -> None:
    """The plugin refused a send before it (:data:`REFUSALS`): kept (one row) so Controls can say why, until the
    next delivered message clears it."""
    if reason not in REFUSALS:
        return
    lconn = _ledger(Path(data))
    try:
        lconn.execute("INSERT OR REPLACE INTO refusals(singleton, reason, at) VALUES (1, ?, ?)", (reason, _iso(now)))
    finally:
        lconn.close()


def clear_refusal(data) -> None:
    lconn = _ledger(Path(data))
    try:
        lconn.execute("DELETE FROM refusals")
    finally:
        lconn.close()


def paired(data):
    """The pairing the user's reply to the test message confirmed, as ``(profile, platform, chat_sha256)``, or None."""
    d = Path(data)
    if not _ledger_ready(d):
        return None
    lconn = _ledger(d)
    try:
        p = _pairing(lconn)
    finally:
        lconn.close()
    if p is None or not p["owner_sha256"] or p["test_state"] != "confirmed":
        return None
    return p["profile"], p["platform"], p["chat_sha256"]


def bind(data, *, now: datetime, generation: int) -> None:
    """The confirmed person and chat of the pairing become this generation's binding (right after :func:`enable`)."""
    d = Path(data)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            p = _pairing(lconn)
            doc = _read(d)
            if (p is None or not p["owner_sha256"] or p["test_state"] != "confirmed" or not doc
                    or doc["generation"] != generation or doc["target_sha256"] != p["chat_sha256"]
                    or doc["platform"] != p["platform"]):
                raise RelayError("not_paired")
            lconn.execute("INSERT OR REPLACE INTO binding(singleton, generation, platform, profile, chat_sha256, "
                          "owner_sha256, chat_name, owner_name, at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (generation, p["platform"], p["profile"], p["chat_sha256"], p["owner_sha256"],
                           p["chat_name"], p["owner_name"], _iso(now)))
            lconn.execute("DELETE FROM pairing WHERE singleton = 1")
            lconn.execute("DELETE FROM approvals")          # approvals are confirmed again for every new binding
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    _write_marker(d, p["profile"])


def owner_profile(data) -> str | None:
    """The one assistant profile that may poll and pass replies now: the binding's, else the pairing's. Writes
    nothing (no ledger is created)."""
    d = Path(data)
    if not _ledger_ready(d):
        return None
    try:
        doc = _read(d)
    except RelayError:
        doc = None
    lconn = _ledger(d)
    try:
        b = _binding(lconn, doc) if doc and doc["enabled"] else None
        if b is not None:
            return b["profile"]
        p = _pairing(lconn) if doc is None else None
        return p["profile"] if p is not None else None
    finally:
        lconn.close()


# ---------------------------------------------------------------- approvals through the assistant (round 2)

def _ptr(*parts) -> str:
    """A pointer in the form ``ruby-hands`` already accepts for grant sources (``imsg:`` + 32 hex, the iMessage
    pointer form): content-free, and never equal to a Telegram id or to another chat's pointer."""
    return "imsg:" + hashlib.sha256(json.dumps(["ruby-relay-grant", *parts]).encode()).hexdigest()[:32]


def grant_entry(b) -> dict:
    """The ``hands.json`` ``grant_source`` entry for exactly this binding (its chat, its person, its generation)."""
    return {"chat_id": _ptr("chat", b["chat_sha256"], b["generation"]),
            "user_ids": [_ptr("person", b["owner_sha256"], b["generation"])]}


def relay_source(b, message_id: str) -> dict:
    """The grant source of one verified reply of the confirmed person (pointers only)."""
    e = grant_entry(b)
    return {"chat_id": e["chat_id"], "message_id": _ptr("message", b["generation"], str(message_id)),
            "user_id": e["user_ids"][0]}


def hands_file(data) -> Path:
    """``ruby-hands``' ``hands.json`` (the sibling profile next to Ruby's, or ``RUBY_HANDS_QUEUE``'s parent)."""
    from . import acting
    return acting.queue_root(Path(data)).parent / "hands.json"


def hands_sources(data) -> list | None:
    """The grant sources ``hands.json`` lists ([] when absent), or None when it cannot be read as a plain file."""
    p = hands_file(data)
    if not os.path.lexists(p):
        return []
    if p.is_symlink() or not p.is_file():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    src = doc.get("grant_source")
    return [] if src is None else [x for x in (src if isinstance(src, list) else [src]) if isinstance(x, dict)]


def _approved(lconn, b):
    row = lconn.execute("SELECT * FROM approvals WHERE singleton = 1").fetchone()
    e = grant_entry(b)
    if row is None or row["generation"] != b["generation"] or row["chat_ptr"] != e["chat_id"] \
            or row["user_ptr"] != e["user_ids"][0]:
        return None
    return row


def unsafe_folder(data) -> str | None:
    """None while Hermes' shared folders around Ruby's profile (the home, ``profiles``, ``state``) are real folders
    nobody else can modify (``permissions.check_hermes_folders``, the check calendar setup uses), else the name of
    the first one that is not (``home`` when it cannot be checked). Approvals through the assistant are never added
    or used then; removing them still works. Reads only."""
    from .missions import permissions
    try:
        permissions.check_hermes_folders(Path(data).absolute().parent.parent.parent)
    except permissions.SharedFolderUnsafe as exc:
        return exc.name
    except Exception:  # noqa: BLE001 — a link, a missing or raced folder: not known to be safe
        return "home"
    return None


def approvals_ready(data, fingerprint: str | None = None):
    """``None``: no assistant relay with a confirmed person (the terminal-only relay, or none): its rules stay as
    before. ``False``: a confirmed person, but approvals through the assistant are off (or the route is stale, or
    anything is unreadable). ``True``: the user turned them on for this exact binding and ``hands.json`` lists
    exactly this binding's entry. Writes nothing."""
    d = Path(data)
    try:
        if not _ledger_ready(d):
            return None
        doc = _read(d)
        if not doc or not doc["enabled"]:
            return None
        lconn = _ledger(d)
        try:
            b = _binding(lconn, doc)
            if b is None:
                return None
            if fingerprint is not None and _fingerprint(d, doc) != fingerprint:
                return False
            if _approved(lconn, b) is None:
                return False
            entry = grant_entry(b)
        finally:
            lconn.close()
        if unsafe_folder(d) is not None:     # a shared Hermes folder others can change: the entry is not used
            return False
    except Exception:  # noqa: BLE001 — unreadable: nothing can be approved
        return False
    return entry in (hands_sources(d) or [])


def approvals_binding(data):
    """The current binding (for :mod:`ruby.relay_setup`), or None."""
    d = Path(data)
    if not _ledger_ready(d):
        return None
    try:
        doc = _read(d)
    except RelayError:
        return None
    if not doc or not doc["enabled"]:
        return None
    lconn = _ledger(d)
    try:
        return _binding(lconn, doc)
    finally:
        lconn.close()


def set_approvals(data, *, on: bool, now: datetime) -> None:
    """Record (``on``) or forget the user's confirmed choice for the current binding. Only the relay ledger."""
    d = Path(data)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            doc = _read(d)
            b = _binding(lconn, doc) if doc and doc["enabled"] else None
            if on and b is None:
                raise RelayError("not_bound")
            lconn.execute("DELETE FROM approvals")
            if on:
                e = grant_entry(b)
                lconn.execute("INSERT INTO approvals(singleton, generation, chat_ptr, user_ptr, at) VALUES "
                              "(1, ?, ?, ?, ?)", (b["generation"], e["chat_id"], e["user_ids"][0], _iso(now)))
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()


def approvals_view(data) -> str:
    """``on`` | ``off`` | ``hands_missing`` (chosen, but ``hands.json`` no longer lists the entry) | ``left`` (not
    chosen, but ``hands.json`` still lists this binding's entry: Stop approvals removes it again) | ``none``."""
    ready = approvals_ready(data)
    if ready is None:
        return "none"
    if ready:
        return "on"
    d = Path(data)
    lconn = _ledger(d)
    try:
        b = approvals_binding(d)
        chosen = b is not None and _approved(lconn, b) is not None
    finally:
        lconn.close()
    if chosen:
        return "hands_missing"
    return "left" if b is not None and grant_entry(b) in (hands_sources(d) or []) else "off"


# ---------------------------------------------------------------- day-plan calendar blocks through the assistant
# (combine of #43 with #45): the same Allow approvals step also adds one grant_sources entry for exactly this relay's
# chat and person to the calendar profile Ruby's own setup installed. Someone's own calendar tool is never changed.

CALENDAR_PROFILE = "ruby-calendar"


def calendar_workspace(data) -> Path:
    """Ruby's optional calendar profile beside Ruby's (``<root>/profiles/ruby-calendar/workspace`` for Ruby's
    ``<root>/profiles/ruby/workspace``): the same place #45's result sentence looks (``dayplan.calq``)."""
    return Path(data).absolute().parent.parent / CALENDAR_PROFILE / "workspace"


def _private_json(path: Path) -> dict:
    from .missions import permissions
    permissions.check_dir(path.parent, private=True)
    raw = permissions.read_private_file(path, limit=65536)
    if raw is None:
        raise ValueError("missing")
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("not_object")
    return doc


def calendar_config(data, *, strict: bool = True):
    """``(path, settings)`` of ``calendar.json`` when the calendar profile is the one Ruby's own setup installed for
    this Ruby (its install manifest is there and its HOLD / STOP files are this Ruby's), else None. ``strict`` (adding
    an entry, offering blocks) also needs the verified Ruby-created calendar (``owned-calendar.json``) to be the one
    it holds and Ruby's day plan to use that same calendar. Reads only; nothing is created."""
    d = Path(data).absolute()
    ws = calendar_workspace(d)
    try:
        manifest = _private_json(ws / "calendar-manifest.json")
        cfg = _private_json(ws / "calendar.json")
        if (not isinstance(manifest.get("files"), dict) or cfg.get("hold_file") != str(d / "HOLD")
                or cfg.get("stop_file") != str(d / "STOP") or not isinstance(cfg.get("grant_sources"), list)):
            return None
        if strict:
            from .dayplan import driver
            owned = _private_json(ws / "owned-calendar.json")
            cid = cfg.get("calendar_id")
            if (owned.get("state") != "verified" or not isinstance(cid, str) or cid != owned.get("calendar_id")
                    or driver.load_config(d)["calendar_id"] != cid):
                return None
    except Exception:  # noqa: BLE001 — absent, unsafe or unreadable: not Ruby's own setup
        return None
    return ws / "calendar.json", cfg


def calendar_entry(b) -> dict:
    """The calendar profile's ``grant_sources`` entry for exactly this binding (the Hands entry's two pointers)."""
    e = grant_entry(b)
    return {"chat_id": e["chat_id"], "user_id": e["user_ids"][0]}


def calendar_ready(data, fingerprint: str | None = None, *, since: datetime | None = None):
    """As :func:`approvals_ready`, for day-plan calendar blocks: ``True`` only while approvals through the assistant
    are chosen for this exact binding and Ruby's own calendar profile (strict) lists exactly this binding's entry.
    Read again at every call: when the plan is offered and again at ``go``. ``since`` (the plan message's time, at
    ``go``): the choice must already have been made then, so a plan sent without calendar blocks never gains them.
    Writes nothing."""
    d = Path(data)
    try:
        if not _ledger_ready(d):
            return None
        doc = _read(d)
        if not doc or not doc["enabled"]:
            return None
        lconn = _ledger(d)
        try:
            b = _binding(lconn, doc)
            if b is None:
                return None
            if fingerprint is not None and _fingerprint(d, doc) != fingerprint:
                return False
            row = _approved(lconn, b)
            if row is None:
                return False
            if since is not None and datetime.fromisoformat(row["at"]) > since:
                return False
            entry = calendar_entry(b)
        finally:
            lconn.close()
        if unsafe_folder(d) is not None:     # as approvals_ready
            return False
        got = calendar_config(d)
    except Exception:  # noqa: BLE001 — unreadable: nothing goes to a calendar
        return False
    return got is not None and entry in got[1]["grant_sources"]


def calendar_view(data) -> str:
    """``none`` (no confirmed person) | ``not_set_up`` (no Ruby calendar profile for the plan's calendar) | ``on`` |
    ``missing`` (approvals chosen, the profile set up, its entry not there) | ``left`` (approvals not chosen, the entry
    still there: Stop approvals removes it again) | ``off``."""
    d = Path(data)
    b = approvals_binding(d)
    if b is None:
        return "none"
    entry = calendar_entry(b)
    loose = calendar_config(d, strict=False)
    present = loose is not None and entry in loose[1]["grant_sources"]
    lconn = _ledger(d)
    try:
        chosen = _approved(lconn, b) is not None
    finally:
        lconn.close()
    if not chosen:
        return "left" if present else "off"
    if calendar_config(d) is None:
        return "not_set_up"
    return "on" if present else "missing"


def assistant_view(data, now: datetime) -> dict:
    """Content-free: relay state, whether the assistant polled lately (``running`` | ``off`` | ``never``), the
    confirmed chat and person by name, approvals, and the last 7 days' day-plan / support texts by outcome."""
    d = Path(data)
    out = {**status(d), "assistant": "never", "bound": False, "chat_name": "", "person": "", "profile": "",
           "approvals": "none", "calendar": "none", "texts": {"sent": 0, "not_sent": 0, "unknown": 0},
           "refused": None, "cleanup": []}
    if not _ledger_ready(d):
        return out
    try:
        doc = _read(d)
    except RelayError:
        doc = None
    lconn = _ledger(d)
    try:
        if _seen(lconn) is not None:
            out["assistant"] = "running" if _fresh(lconn, now) else "off"
        b = _binding(lconn, doc)
        if b is not None:
            out.update(bound=True, chat_name=b["chat_name"], person=b["owner_name"], profile=b["profile"])
        for r in lconn.execute("SELECT state, COUNT(*) n FROM texts WHERE kind = 'text' AND created_at >= ? AND "
                               "state != 'pending' GROUP BY state", (_iso(now - timedelta(days=7)),)):
            out["texts"][{"confirmed": "sent", "declined": "not_sent", "lapsed": "not_sent"}.get(
                r["state"], "unknown")] += r["n"]
        ref = lconn.execute("SELECT reason, at FROM refusals WHERE singleton = 1").fetchone()
        if ref is not None and ref["reason"] in REFUSALS and ref["at"] >= _iso(now - timedelta(days=7)):
            out["refused"] = ref["reason"]
        out["cleanup"] = sorted({r["kind"] for r in lconn.execute("SELECT kind FROM cleanup")})
    finally:
        lconn.close()
    if out["bound"]:
        out["approvals"] = approvals_view(d)
        out["calendar"] = calendar_view(d)
    return out


def _sweep_texts(lconn, now: datetime) -> None:
    lconn.execute("UPDATE texts SET state = 'lapsed', settled_at = ?, reason = 'not_taken' WHERE state = 'pending' "
                  "AND deliver_by <= ?", (_iso(now), _iso(now)))
    lconn.execute("UPDATE texts SET state = 'unconfirmed', settled_at = ? WHERE state = 'taken' AND taken_at < ?",
                  (_iso(now), _iso(now - CONFIRM_TTL)))


def _check_profile(profile) -> str:
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)):
        raise RelayError("invalid_request")
    return profile


def poll(conn, *, data, now: datetime, profile: str, limit: int = MAX_TAKE) -> dict:
    """The plugin's one call per poll, with its own profile name: records that the chosen assistant is running,
    then hands over what it must deliver now, each exactly once (a text taken here is never returned again, whatever
    happens next). Another profile (``mode`` ``other``) is handed nothing and records nothing. ``conn`` is Ruby's
    store or None. Returns the selection (the chat only as its digest), Ruby's recent message ids (every piece) and,
    when exactly one Ruby message waits for an answer, the exact answers it accepts. Offers go through :func:`take`
    and its gates."""
    d = Path(data)
    _iso(now)
    _check_profile(profile)
    out = {"mode": "off", "generation": 0, "platform": "", "chat": "", "handoffs": [], "anchors": [], "unquoted": []}
    try:
        doc = _read(d)
    except RelayError:
        doc = None
    if _ledger_refused(d):
        return {**out, "mode": "invalid"}
    snap = _hand_flags(d, doc)          # read before anything is taken (see :func:`check`)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            b = _binding(lconn, doc) if doc and doc["enabled"] else None
            p = _pairing(lconn) if b is None and doc is None else None
            owner = b["profile"] if b is not None else (p["profile"] if p is not None else None)
            if owner != profile:
                lconn.execute("ROLLBACK")
                return {**out, "mode": "other" if owner is not None else "off"}
            lconn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('seen_at', ?)",
                          (int(to_utc(now).timestamp()),))
            _sweep_texts(lconn, now)
            held = paths.hold_path(d).exists()
            rows = []
            if b is not None:
                out.update(mode="active", generation=doc["generation"], platform=doc["platform"],
                           chat=b["chat_sha256"], person=b["owner_sha256"])   # the plugin proves it before sending
                snap.update(mode="active", generation=doc["generation"], fingerprint=_fingerprint(d, doc),
                            profile=b["profile"], platform=doc["platform"], chat_sha256=b["chat_sha256"],
                            owner_sha256=b["owner_sha256"])
                rows = lconn.execute("SELECT id, text, deliver_by FROM texts WHERE kind IN ('text', 'confirm') AND "
                                     "state = 'pending' AND generation = ? ORDER BY id LIMIT ?",
                                     (doc["generation"], limit)).fetchall()
            else:
                out.update(mode="pairing", platform=p["platform"], chat=p["chat_sha256"])
                snap.update(mode="pairing", generation=0, fingerprint="", profile=p["profile"],
                            platform=p["platform"], chat_sha256=p["chat_sha256"], owner_sha256="", approvals=0,
                            calendar=0)
                rows = lconn.execute("SELECT id, text, deliver_by FROM texts WHERE id = ? AND state = 'pending'",
                                     (p["text_id"],)).fetchall()
                if p["test_message_id"]:
                    out["anchors"].append(p["test_message_id"])
            for r in rows:
                if held:          # Pause Ruby / a safety HOLD: known not sent, never later
                    lconn.execute("UPDATE texts SET state = 'lapsed', settled_at = ?, reason = 'held' WHERE id = ?",
                                  (_iso(now), r["id"]))
                    continue
                lconn.execute("UPDATE texts SET state = 'taken', taken_at = ? WHERE id = ? AND state = 'pending'",
                              (_iso(now), r["id"]))
                out["handoffs"].append({"ref": f"text:{r['id']}", "text": r["text"], "deliver_by": r["deliver_by"]})
            _record_handed(lconn, [h["ref"] for h in out["handoffs"]], snap, now)
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    if out["mode"] != "active":
        return out
    if conn is not None and len(out["handoffs"]) < limit:
        taken = take(conn, data=d, now=now, generation=doc["generation"], limit=limit - len(out["handoffs"]))
        for h in taken:
            out["handoffs"].append({"ref": h["ref"], "text": h["text"], "deliver_by": h["deliver_by"]})
        if taken:
            lconn = _ledger(d)
            try:
                _record_handed(lconn, [h["ref"] for h in taken], snap, now)
            finally:
                lconn.close()
    lconn = _ledger(d)
    try:
        fp = _fingerprint(d, doc)
        since = _iso(now - FEEDBACK_WINDOW)
        mids = {r[0] for r in lconn.execute("SELECT message_id FROM anchors WHERE fingerprint = ? AND at >= ?",
                                            (fp, since))}
        mids |= {r[0] for r in lconn.execute("SELECT message_id FROM texts WHERE generation = ? AND state = "
                                             "'confirmed' AND message_id IS NOT NULL AND created_at >= ?",
                                             (doc["generation"], since))}
        mids |= {r[0] for r in lconn.execute("SELECT message_id FROM pieces WHERE generation = ? AND at >= ?",
                                             (doc["generation"], since))}
        out["anchors"] = sorted(mids)
        if conn is not None:
            waiting = _waiting(conn, lconn, d, doc, now, ready=approvals_ready(d) is True)
            if len(waiting) == 1:
                out["unquoted"] = sorted(waiting[0]["words"])
    finally:
        lconn.close()
    return out


def _text_id(ref) -> int:
    m = _TEXT_REF.fullmatch(ref) if isinstance(ref, str) else None
    if m is None:
        raise RelayError("invalid_ref")
    return int(m.group(1))


# ---------------------------------------------------------------- the plugin's last question before a send

def _hand_flags(d: Path, doc) -> dict:
    """What was in force just before a poll handed messages over: Ruby's mode, and whether approvals (and calendar
    blocks) through the assistant were on. :func:`check` compares against it."""
    try:
        ruby_mode = str(paths.load_config(d)["mode"])
    except Exception:  # noqa: BLE001 — unreadable: nothing can match it later
        ruby_mode = ""
    on = bool(doc and doc["enabled"])
    return {"ruby_mode": ruby_mode, "approvals": int(on and approvals_ready(d) is True),
            "calendar": int(on and calendar_ready(d) is True)}


def _record_handed(lconn, refs, snap: dict, now: datetime) -> None:
    lconn.execute("DELETE FROM handed WHERE taken_at < ?", (_iso(now - 2 * FEEDBACK_WINDOW),))
    for ref in refs:
        lconn.execute("INSERT OR REPLACE INTO handed(ref, mode, generation, fingerprint, profile, platform, "
                      "chat_sha256, owner_sha256, ruby_mode, approvals, calendar, taken_at, cleared_at) VALUES "
                      "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                      (ref, snap["mode"], snap["generation"], snap["fingerprint"], snap["profile"], snap["platform"],
                       snap["chat_sha256"], snap["owner_sha256"], snap["ruby_mode"], snap["approvals"],
                       snap["calendar"], _iso(now)))


def cleared_at(data, ref) -> datetime | None:
    """When :func:`check` last cleared ``ref`` for sending, or None."""
    d = Path(data)
    if not _ledger_ready(d):
        return None
    lconn = _ledger(d)
    try:
        row = lconn.execute("SELECT cleared_at FROM handed WHERE ref = ?", (str(ref),)).fetchone()
    finally:
        lconn.close()
    return to_utc(datetime.fromisoformat(row["cleared_at"])) if row is not None and row["cleared_at"] else None


def _text_gate(conn, now: datetime, kind: str, ref: str) -> str | None:
    """The user's hours, do-not-disturb and busy time for one text, by the gate its budget claim used
    (``controls.send_block``), asked again now. A confirmation and the pairing test message answer something the user
    just did: never held back, as before. ``ref`` is the caller's own (``support:<kind>:...``, ``dayplan:<event>``)."""
    if kind != "text":
        return None
    if conn is None:
        return "store_unavailable"
    from . import controls
    surface, _, rest = ref.partition(":")
    what = rest.partition(":")[0] if surface == "support" else surface
    if surface == "dayplan":             # a plan message is not a transition reminder; anything unknown counts as one
        from .dayplan.driver import PLAN_OFFER
        row = conn.execute("SELECT ping_kind FROM day_events WHERE id = ?", (int(rest),)).fetchone() \
            if rest.isascii() and rest.isdigit() and len(rest) < 19 else None
        what = "plan" if row is not None and row[0] == PLAN_OFFER else "ping"
    return controls.send_block(conn, now, surface=surface, kind=what)


def _why_not(conn, lconn, d: Path, now: datetime, profile: str, ref: str, snap):
    """``(reason, deliver_by)``: ``reason`` None when ``ref`` may go out now. Reads only."""
    from . import controls, phone
    if snap is None:                    # never handed over by a poll: nothing of this plugin's to decline
        return "not_handed", None
    if snap["profile"] != profile:
        return "changed", None
    try:
        doc = _read(d)
    except RelayError:
        doc = None
    text = ref.startswith("text:")
    if snap["mode"] == "active":
        b = _binding(lconn, doc) if doc and doc["enabled"] else None
        if (b is None or doc["generation"] != snap["generation"] or _fingerprint(d, doc) != snap["fingerprint"]
                or b["profile"] != profile or b["chat_sha256"] != snap["chat_sha256"]
                or b["owner_sha256"] != snap["owner_sha256"]):
            return "changed", None
    else:
        p = _pairing(lconn) if doc is None else None
        if (p is None or not text or p["text_id"] != _text_id(ref) or p["profile"] != profile
                or p["platform"] != snap["platform"] or p["chat_sha256"] != snap["chat_sha256"]):
            return "changed", None
    r = None
    if text:
        row = lconn.execute("SELECT state, deliver_by, kind, ref FROM texts WHERE id = ?",
                            (_text_id(ref),)).fetchone()
        if row is None or row["state"] != "taken":
            return "settled", None
        by = row["deliver_by"]
    else:
        from .host_relay import _ref_id, _taken_row, _window
        r = route(d)
        if conn is None or r is None:
            return "changed", None
        did = _ref_id(ref)
        row = _taken_row(conn, r, did)
        t = _window(lconn, did, now)
        if row is None or row["status"] != "unconfirmed" or row["error"] != native_offers.TAKEN or t is None:
            return "settled", None
        if row["shadow"] or row["ostate"] != "unconfirmed":
            return "changed", None
        by = t["deliver_by"]
    if paths.hold_path(d).exists() or controls._held(d, now):
        return "held", None
    taken = to_utc(datetime.fromisoformat(snap["taken_at"])).replace(microsecond=0)   # a STOP keeps whole seconds
    if phone.before_stop(d, taken):
        return "stopped", None
    try:
        ruby_mode = str(paths.load_config(d)["mode"])
    except Exception:  # noqa: BLE001
        ruby_mode = None
    if ruby_mode != snap["ruby_mode"]:
        return "mode_changed", None
    if r is not None:
        gate = native_offers._gate(conn, d, now, r)       # every gate the take used, once more
        if gate is not None:
            return ("held" if gate == "held" else "mode_changed" if gate in ("not_pilot", "config_invalid")
                    else "gate_closed"), None
        if (native_offers._has_proposal(conn, row["oid"])
                and native_offers.approvals(conn, r) != "approve"):
            return "approvals_changed", None
    fp = snap["fingerprint"] or None
    if snap["approvals"] and approvals_ready(d, fp) is not True:
        return "approvals_changed", None
    if snap["calendar"] and calendar_ready(d, fp) is not True:
        return "approvals_changed", None
    if text and _text_gate(conn, now, row["kind"], row["ref"]) is not None:
        return "gate_closed", None
    if to_utc(datetime.fromisoformat(by)) - to_utc(now) < SEND_MARGIN:
        return "late", None
    return None, by


def check(conn, *, data, now: datetime, profile: str, ref) -> dict:
    """The plugin's last question about one taken ``ref``, after its destination proof and directly before its send:
    may it go out now? Yes only while the same profile, relay generation, selection and binding (or pairing) are
    current, the ref is taken and not settled, there is no HOLD, no STOP since it was taken, Ruby's mode and the
    approvals in force when it was taken are unchanged (an offer that carries a proposal needs approvals now, as at the
    take), every gate the take used is still open, and ``deliver_by`` is at least :data:`SEND_MARGIN` away. Yes:
    ``{"ok": True, "deliver_by"}``, with the clearance time recorded (``host_relay.confirm`` judges this plugin's
    lateness by it). No: the ref is declined here (known not sent, its own reason) and ``{"ok": False, "reason"}``.
    Writes only that bookkeeping."""
    d = Path(data)
    _iso(now)
    if not isinstance(ref, str) or not (_TEXT_REF.fullmatch(ref) or ref.startswith("delivery:")):
        raise RelayError("invalid_ref")
    if conn is not None:
        _owned(conn, d)
    started = time.monotonic()
    lconn = _ledger(d)
    try:
        snap = lconn.execute("SELECT * FROM handed WHERE ref = ?", (ref,)).fetchone()
        why, by = _why_not(conn, lconn, d, now, profile, ref, snap)
        if why is None:
            # Recording the clearance can wait for another reader of the ledger. So it comes first, and every rule is
            # read again after it, at the time it is then: a Pause that finished during that wait wins.
            lconn.execute("UPDATE handed SET cleared_at = ? WHERE ref = ?", (_iso(now), ref))
            now = now + timedelta(seconds=time.monotonic() - started)
            why, by = _why_not(conn, lconn, d, now, profile, ref, snap)
            if why is None:
                return {"ok": True, "ref": ref, "deliver_by": by}
    finally:
        lconn.close()
    if why in ("settled", "not_handed"):   # nothing of this plugin's left to decline: never sent from here
        return {"ok": False, "ref": ref, "reason": why}
    try:
        if ref.startswith("text:"):
            decline_text(d, now=now, ref=ref, reason=why)
        else:
            from .host_relay import decline
            decline(conn, data=d, now=now, ref=ref, reason=why)
        note_refusal(d, reason=why, now=now)
    except (RelayError, sqlite3.Error):  # the relay went away meanwhile: the ref stays as it is, never sent
        return {"ok": False, "ref": ref, "reason": why, "declined": False}
    return {"ok": False, "ref": ref, "reason": why, "declined": True}


def _ids(message_ids) -> list[str]:
    if isinstance(message_ids, str):
        message_ids = [message_ids]
    if (not isinstance(message_ids, (list, tuple)) or not 1 <= len(message_ids) <= MAX_PIECES
            or not all(isinstance(m, str) and _MSGID.fullmatch(m) for m in message_ids)
            or len(set(message_ids)) != len(message_ids)):
        raise RelayError("invalid_message_id")
    return list(message_ids)


def confirm_text(data, *, now: datetime, ref: str, message_ids) -> dict:
    """The assistant delivered a taken text as ``message_ids`` (its platform's receipt: every piece when Hermes split
    it, the first is the one Ruby records). A late receipt is recorded as it is: the message did arrive. Only the
    ledger is written, and for a confirmation that offers an undo, its link in Ruby's store."""
    tid = _text_id(ref)
    ids = _ids(message_ids)
    _iso(now)
    d = Path(data)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            n = lconn.execute("UPDATE texts SET state = 'confirmed', message_id = ?, settled_at = ? WHERE id = ? AND "
                              "state IN ('taken', 'unconfirmed')", (ids[0], _iso(now), tid)).rowcount
            row = lconn.execute("SELECT kind, generation FROM texts WHERE id = ?", (tid,)).fetchone()
            if n and row["generation"]:
                for m in ids:
                    lconn.execute("INSERT OR REPLACE INTO pieces(generation, message_id, ref, state, at) VALUES "
                                  "(?, ?, ?, 'sent', ?)", (row["generation"], m, ref, _iso(now)))
            link = lconn.execute("SELECT proposal_id FROM confirm_links WHERE text_id = ?", (tid,)).fetchone() \
                if n and row["kind"] == "confirm" else None
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    if not n:
        raise RelayError("not_taken")
    if link is not None:
        _link_confirmation(d, link["proposal_id"], ids[0], now)
    return {"ref": ref, "state": "confirmed"}


def _link_confirmation(d: Path, proposal_id: int, message_id: str, now: datetime) -> None:
    """A delivered "doing it now" confirmation: a reply "undo" to it is about that proposal (as on Telegram)."""
    from . import acting, store
    r = route(d)
    conn = store.open_existing(d)
    if r is None or conn is None:
        return
    try:
        acting.link_confirmation(conn, proposal_id, transport=r.transport, chat_id=r.chat_ref, message_ref=message_id,
                                 now=now)
    except Exception:  # noqa: BLE001 — no link: "undo" to this message then does nothing, never a guess
        pass
    finally:
        conn.close()


def record_unknown(data, *, now: datetime, ref: str, message_ids) -> dict:
    """A send that failed after some pieces landed (Hermes reports their ids): the delivery stays unknown (never
    "sent", never "not sent", never handed over again); a reply to one of those pieces is Ruby's, and acts on
    nothing."""
    ids = _ids(message_ids)
    _iso(now)
    d = Path(data)
    doc = _read(d)
    lconn = _ledger(d)
    try:
        if isinstance(ref, str) and ref.startswith("text:"):
            row = lconn.execute("SELECT generation FROM texts WHERE id = ?", (_text_id(ref),)).fetchone()
            gen = row["generation"] if row is not None else None
        else:
            from .host_relay import _ref_id
            _ref_id(ref)
            gen = doc["generation"] if doc else None
        if not gen:
            raise RelayError("unknown_ref")
        for m in ids:
            lconn.execute("INSERT OR IGNORE INTO pieces(generation, message_id, ref, state, at) VALUES "
                          "(?, ?, ?, 'unknown', ?)", (gen, m, ref, _iso(now)))
    finally:
        lconn.close()
    return {"ref": ref, "state": "unknown"}


def decline_text(data, *, now: datetime, ref: str, reason: str) -> dict:
    """The assistant knows it did not deliver a taken text: known not sent."""
    tid = _text_id(ref)
    if not isinstance(reason, str) or not _REASON.fullmatch(reason):
        raise RelayError("invalid_reason")
    _iso(now)
    lconn = _ledger(Path(data))
    try:
        n = lconn.execute("UPDATE texts SET state = 'declined', settled_at = ?, reason = ? WHERE id = ? AND state IN "
                          "('taken', 'pending')", (_iso(now), f"relay:declined:{reason}"[:80], tid)).rowcount
    finally:
        lconn.close()
    if not n:
        raise RelayError("not_taken")
    return {"ref": ref, "state": "declined"}


def _text_words(conn, ref: str):
    """The exact answers a delivered day-plan message still accepts (its closed vocabulary), else None."""
    from .dayplan import driver
    parts = str(ref).split(":")
    if len(parts) != 2 or parts[0] != "dayplan" or not parts[1].isdecimal():
        return None
    ev = conn.execute("SELECT * FROM day_events WHERE id = ? AND kind = 'ping'", (int(parts[1]),)).fetchone()
    if ev is None or ev["outcome"] != "sent" or ev["reply"] is not None:
        return None
    kind = ev["ping_kind"]
    if kind == driver.PLAN_OFFER:
        plan = conn.execute("SELECT accepted_at, declined_at FROM day_plans WHERE plan_id = ?",
                            (ev["plan_id"],)).fetchone()
        ok = plan is not None and plan["accepted_at"] is None and plan["declined_at"] is None
        return set(driver.GO_WORDS) if ok else None
    if kind == driver.CONFLICT_ASK:
        return set(driver.REMOVE_WORDS | driver.KEEP_WORDS)
    if kind == "ask_shape":
        return set(driver.SHAPE_WORDS)
    if kind in ("start_nudge", "end_check"):
        return set(driver.REPLY_WORDS)
    return None


def _waiting(conn, lconn, d: Path, doc: dict, now: datetime, *, ready: bool = False) -> list[dict]:
    """Ruby's messages on this relay that still wait for an answer (recent, unanswered), each with the exact answers
    it accepts: an asked question (yes / no), a suggestion with an open change to approve (go / do it, only while
    approvals through the assistant are on) and a day-plan message. An unquoted reply goes to Ruby only when there is
    exactly one of them."""
    from . import acting
    fp = _fingerprint(d, doc)
    since = _iso(now - WAITING_WINDOW)
    out, seen = [], set()
    for a in lconn.execute("SELECT message_id, delivery_id FROM anchors WHERE fingerprint = ? AND at >= ? "
                           "ORDER BY rowid", (fp, since)).fetchall():
        if a["delivery_id"] in seen:
            continue
        seen.add(a["delivery_id"])
        q = conn.execute("SELECT 1 FROM deliveries d JOIN offers o ON o.id = d.offer_id JOIN questions q ON "
                         "q.offer_id = o.id WHERE d.id = ? AND d.status = 'confirmed' AND o.kind = 'question' AND "
                         "q.state = 'asked' AND o.shadow = 0", (a["delivery_id"],)).fetchone()
        if q is not None:
            out.append({"anchor": a["message_id"], "words": {"yes", "no"}})
            continue
        if ready:
            pr = conn.execute("SELECT p.created_at FROM deliveries d JOIN proposals p ON p.offer_id = d.offer_id "
                              "WHERE d.id = ? AND d.status = 'confirmed' AND p.level = 'ask' AND p.status = 'offered' "
                              "ORDER BY p.id DESC LIMIT 1", (a["delivery_id"],)).fetchone()
            if pr is not None and to_utc(now) - to_utc(datetime.fromisoformat(pr["created_at"])) <= acting.ASK_WINDOW:
                out.append({"anchor": a["message_id"], "words": set(acting.APPLY_WORDS)})
    for t in lconn.execute("SELECT id, ref, message_id FROM texts WHERE kind = 'text' AND generation = ? AND state = "
                           "'confirmed' AND settled_at >= ?", (doc["generation"], since)).fetchall():
        if lconn.execute("SELECT 1 FROM consumed WHERE fingerprint = ? AND delivery_id = ?",
                         (fp, -t["id"])).fetchone():
            continue
        words = _text_words(conn, t["ref"])
        if words:
            out.append({"anchor": t["message_id"], "words": words})
    return out


def _answer(owner: str, result: str, text: str | None = None) -> dict:
    return {"owner": owner, "result": result, "reply": PREFIX + text if text else None}


def _when(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return to_utc(dt) if dt is not None and dt.tzinfo is not None else None


REPLY_KEYS = frozenset({"platform", "chat_id", "user_id", "message_id", "reply_to", "text", "sent_at", "chat_type",
                        "is_bot", "forwarded", "edited", "user_name", "profile"})
_OFFER_REPLIES = {"label": None, "replay": None, "answer": "Thanks, noted.", "handling": "Noted.",
                  "expired": "That message is too old to answer. Nothing changed.",
                  "no_authority": "There is nothing to approve on that message. Nothing changed."}


def _resolve(conn, lconn, fp: str, doc: dict, mid: str):
    """Which Ruby message ``mid`` (any piece) is: ``("offer", delivery id, its recorded id)``, ``("text", text id,
    its recorded id)``, ``("unknown", None, mid)`` (a piece of a send that stayed unknown) or ``(None, None, None)``."""
    a = lconn.execute("SELECT delivery_id FROM anchors WHERE fingerprint = ? AND message_id = ?", (fp, mid)).fetchone()
    if a is not None:
        d = conn.execute("SELECT message_ref FROM deliveries WHERE id = ?", (a["delivery_id"],)).fetchone()
        return "offer", a["delivery_id"], (d["message_ref"] if d is not None and d["message_ref"] else mid)
    t = lconn.execute("SELECT id, message_id FROM texts WHERE message_id = ? AND state = 'confirmed' AND generation = ?",
                      (mid, doc["generation"])).fetchone()
    pc = lconn.execute("SELECT ref, state FROM pieces WHERE generation = ? AND message_id = ?",
                       (doc["generation"], mid)).fetchone()
    if t is None and pc is not None and pc["state"] == "sent" and str(pc["ref"]).startswith("text:"):
        t = lconn.execute("SELECT id, message_id FROM texts WHERE id = ? AND state = 'confirmed'",
                          (_text_id(pc["ref"]),)).fetchone()
    if t is not None:
        return "text", t["id"], t["message_id"]
    if pc is not None and pc["state"] == "unknown":
        return "unknown", None, mid
    return None, None, None


def reply(conn, *, data, now: datetime, msg: dict) -> dict:
    """One message from the assistant's chat as Hermes' gateway admitted it (the plugin passes the platform's own ids
    and flags and its own profile name, before any model turn) -> ``{"owner": "ruby" | "assistant", "result": code,
    "reply": "Ruby: ..." or None}``. ``assistant``: not Ruby's; the assistant handles it unchanged. ``ruby``: Ruby's;
    the model never sees it."""
    from . import feedback as fb
    d = Path(data)
    _owned(conn, d)
    _iso(now)
    if not isinstance(msg, dict) or set(msg) != REPLY_KEYS:
        raise RelayError("invalid_request")
    platform, chat, user, mid, reply_to, text = (msg[k] for k in ("platform", "chat_id", "user_id", "message_id",
                                                                  "reply_to", "text"))
    if not (isinstance(platform, str) and _PLATFORM_NAME.fullmatch(platform) and isinstance(chat, str) and chat
            and isinstance(user, str) and user and isinstance(mid, str) and _MSGID.fullmatch(mid)
            and (reply_to is None or isinstance(reply_to, str) and _MSGID.fullmatch(reply_to))
            and isinstance(text, str) and len(text) <= 4000):
        raise RelayError("invalid_request")
    profile = _check_profile(msg["profile"])
    direct = msg["chat_type"] == "dm"
    trusted = direct and msg["is_bot"] is False and msg["forwarded"] is False and msg["edited"] is False
    norm = fb._norm_reply(text)
    try:
        doc = _read(d)
    except RelayError:
        doc = None
    lconn = _ledger(d)
    try:
        # ---- setup: a reply to the test message names the person (Hermes' verified sender id, as a digest)
        p = None if doc else _pairing(lconn)
        if p is not None and reply_to is not None and reply_to == p["test_message_id"]:
            if profile != p["profile"] or platform != p["platform"] or chat_digest(platform, chat) != p["chat_sha256"]:
                return _answer("assistant", "other_chat")
            if not trusted:
                return _answer("ruby", "refused")
            lconn.execute("UPDATE pairing SET owner_sha256 = ?, owner_name = ? WHERE singleton = 1",
                          (person_digest(platform, user), _name(msg["user_name"]) or "you"))
            return _answer("ruby", "paired", "Thank you, that reached you. Finish turning this on in Ruby Controls.")
        b = _binding(lconn, doc) if doc and doc["enabled"] else None
        if (b is None or profile != b["profile"] or platform != doc["platform"]
                or chat_digest(platform, chat) != b["chat_sha256"]):
            return _answer("assistant", "other_chat")
        r = route(d)
        if r is None:
            return _answer("assistant", "not_active")
        fp = r.fingerprint
        if lconn.execute("SELECT 1 FROM consumed WHERE fingerprint = ? AND inbound_id = ?", (fp, mid)).fetchone():
            return _answer("ruby", "replay")           # a repeated update of a message Ruby already took: once
        ready = approvals_ready(d, fp) is True
        # ---- whose message is it? A reply to a Ruby message, or exactly the answer of the one waiting message
        if reply_to is not None:
            anchor_mid = reply_to
        else:
            waiting = _waiting(conn, lconn, d, doc, now, ready=ready) if trusted else []
            if len(waiting) != 1 or norm not in waiting[0]["words"]:
                return _answer("assistant", "ambiguous" if any(norm in w["words"] for w in waiting) else "not_ruby")
            if person_digest(platform, user) != b["owner_sha256"]:
                return _answer("assistant", "not_owner")
            anchor_mid = waiting[0]["anchor"]
        kind, key, main = _resolve(conn, lconn, fp, doc, anchor_mid)
        if kind is None:
            return _answer("assistant", "not_ruby")
        # ---- Ruby's: refused unless the confirmed person wrote it, just now, in the confirmed private chat
        if not direct:
            return _answer("ruby", "group")
        if msg["is_bot"] is not False:
            return _answer("ruby", "assistant_message")
        if person_digest(platform, user) != b["owner_sha256"]:
            return _answer("ruby", "not_owner", "Only the person who set this up can answer Ruby here. Nothing "
                                                "changed.")
        if msg["forwarded"] is not False or msg["edited"] is not False:
            return _answer("ruby", "not_direct", "Forwarded or edited replies do not count. Reply to the message "
                                                 "itself. Nothing changed.")
        if lconn.execute("SELECT 1 FROM consumed WHERE fingerprint = ? AND inbound_id = ?", (fp, mid)).fetchone():
            return _answer("ruby", "replay")
        sent_at = _when(msg["sent_at"])
        if sent_at is None or to_utc(now) - sent_at > APPROVAL_DELAY or sent_at - to_utc(now) > CLOCK_SKEW:
            try:
                lconn.execute("INSERT INTO consumed(fingerprint, inbound_id, delivery_id, label, at) VALUES "
                              "(?, ?, 0, 'too_late', ?)", (fp, mid, _iso(now)))
            except sqlite3.IntegrityError:
                return _answer("ruby", "replay")
            return _answer("ruby", "too_late", "That reply reached me too late to act on. Nothing changed.")
        if kind == "unknown":
            try:
                lconn.execute("INSERT INTO consumed(fingerprint, inbound_id, delivery_id, label, at) VALUES "
                              "(?, ?, 0, 'unknown_piece', ?)", (fp, mid, _iso(now)))
            except sqlite3.IntegrityError:
                return _answer("ruby", "replay")
            return _answer("ruby", "unknown_delivery", UNKNOWN_PIECE)
        if kind == "offer" and (fb.reply_rating(text) is not None or norm in fb.TOO_MUCH):
            # a rating of a judged offer: host_relay's label path, exactly as before
            res = feedback(conn, data=d, now=now, reply_to=anchor_mid, inbound_id=mid, text=text).get("result")
            return _answer("ruby", res, _OFFER_REPLIES.get(res, NOT_YOURS))
        try:
            lconn.execute("INSERT INTO consumed(fingerprint, inbound_id, delivery_id, label, at) VALUES (?, ?, ?, "
                          "'reply', ?)", (fp, mid, key if kind == "offer" else -key, _iso(now)))
        except sqlite3.IntegrityError:
            return _answer("ruby", "replay")
        return _as_on_telegram(conn, d, r, doc, b, main, mid, text, now, ready)
    finally:
        lconn.close()


def _as_on_telegram(conn, d: Path, r, doc: dict, b, anchor: str, mid: str, text: str, now: datetime,
                    ready: bool) -> dict:
    """The confirmed person's verified reply to one of Ruby's messages here, through the same path (vocabulary,
    windows, caps, confirmations, replay rules, HOLD and STOP) a Telegram reply takes in ``ruby_feedback``. The grant
    source is this binding's pointers only, and only while approvals through the assistant are on."""
    from . import feedback as fb, questions
    sender = "relay:" + b["owner_sha256"][:24]
    kw = dict(home_chat_id=r.chat_ref, chat_id=r.chat_ref, chat_type="dm", from_bot=False,
              reply_to_message_id=anchor, text=text, now=now, sender_id=sender, allowed_users={sender})
    if questions.record_reply(conn, **kw) is not None:
        return _answer("ruby", "answer", "Thanks, noted.")
    if questions.is_question_reply(conn, chat_id=r.chat_ref, reply_to_message_id=anchor):
        return _answer("ruby", "not_feedback", NOT_YOURS)     # discussion of a question acts on nothing
    plan_ready = ready or calendar_ready(d, r.fingerprint) is True
    got = fb.record_text_feedback(conn, message_id=mid, transport=r.transport,
                                  relay_source=relay_source(b, mid) if ready else None,
                                  relay_plan_source=relay_source(b, mid) if plan_ready else None, **kw)
    if not isinstance(got, dict):
        return _answer("ruby", "not_feedback", NOT_YOURS)
    if got.get("confirm"):
        return _confirm(conn, d, doc, str(got["confirm"]), got.get("undo_of"), now, ready)
    if got.get("accepted") is not False and got.get("reason") is None:
        return _answer("ruby", "handled")
    return _answer("ruby", "not_feedback", NOT_YOURS)


def _confirm(conn, d: Path, doc: dict, text: str, undo_of, now: datetime, ready: bool) -> dict:
    """One fixed confirmation, bounded like ``phone.confirm`` (``caps`` ``control`` / ``confirm``). One that offers an
    undo goes out as a Ruby message through the assistant (its receipt links the undo, :func:`confirm_text`); any
    other is the hook's short reply."""
    from . import caps
    try:
        if caps.global_claim(conn, now, surface="control", kind="confirm") is not None:
            return _answer("ruby", "handled")
    except Exception:  # noqa: BLE001 — no ledger, no confirmation (as phone.confirm)
        return _answer("ruby", "handled")
    if undo_of is None:
        return _answer("ruby", "handled", text)
    lconn = _ledger(d)
    try:
        lconn.execute("BEGIN IMMEDIATE")
        try:
            tid = lconn.execute("INSERT INTO texts(ref, kind, generation, text, created_at, deliver_by, state) "
                                "VALUES (?, 'confirm', ?, ?, ?, ?, 'pending')",
                                (f"confirm:{secrets.token_hex(8)}", doc["generation"], text, _iso(now),
                                 _iso(now + TEXT_WAIT))).lastrowid
            lconn.execute("INSERT INTO confirm_links(text_id, proposal_id) VALUES (?, ?)", (tid, int(undo_of)))
            lconn.execute("COMMIT")
        except Exception:
            if lconn.in_transaction:
                lconn.execute("ROLLBACK")
            raise
    finally:
        lconn.close()
    _touch_wake(d)
    return _answer("ruby", "handled")


def remember_earlier(data, *, kind: str, fingerprint: str, now: datetime) -> None:
    """The user's way of getting messages just before this relay was turned on (``telegram`` / ``imessage`` with a
    fingerprint of its exact chat, or ``none``), so turning the relay off can name it and restore exactly that."""
    lconn = _ledger(Path(data))
    try:
        lconn.execute("INSERT OR REPLACE INTO earlier(singleton, kind, fingerprint, at) VALUES (1, ?, ?, ?)",
                      (kind, fingerprint, _iso(now)))
    finally:
        lconn.close()


def earlier(data) -> dict | None:
    d = Path(data)
    if not _ledger_ready(d):
        return None
    lconn = _ledger(d)
    try:
        row = lconn.execute("SELECT kind, fingerprint FROM earlier WHERE singleton = 1").fetchone()
    finally:
        lconn.close()
    return dict(row) if row is not None else None


def keep_cleanup(data, entries, *, now: datetime) -> None:
    """A cleanup-only record of the exact entries Ruby added (``[(kind, entry)]``, kind ``hands`` / ``calendar``),
    kept across turning the relay off until each is confirmed removed (:func:`drop_cleanup`). It grants nothing:
    nothing that decides approvals reads it; it only lets Stop approvals remove exactly those entries again."""
    lconn = _ledger(Path(data))
    try:
        for kind, entry in entries:
            lconn.execute("INSERT OR IGNORE INTO cleanup(kind, entry, at) VALUES (?, ?, ?)",
                          (kind, json.dumps(entry, sort_keys=True), _iso(now)))
    finally:
        lconn.close()


def cleanup_entries(data) -> list:
    """``[(kind, entry)]`` still to be removed (see :func:`keep_cleanup`); an absent ledger has none."""
    d = Path(data)
    if not _ledger_ready(d):
        return []
    lconn = _ledger(d)
    try:
        return [(r["kind"], json.loads(r["entry"])) for r in
                lconn.execute("SELECT kind, entry FROM cleanup ORDER BY kind, entry")]
    finally:
        lconn.close()


def drop_cleanup(data, kind: str, entry) -> None:
    lconn = _ledger(Path(data))
    try:
        lconn.execute("DELETE FROM cleanup WHERE kind = ? AND entry = ?", (kind, json.dumps(entry, sort_keys=True)))
    finally:
        lconn.close()


def forget_setup(data) -> None:
    """After turning off: the earlier way, the binding and the approvals choice are spent (a new setup records them
    again); the plugin's marker goes, so the assistant stops polling. A cleanup-only record stays (:func:`keep_cleanup`)."""
    d = Path(data)
    lconn = _ledger(d)
    try:
        lconn.execute("DELETE FROM earlier")
        lconn.execute("DELETE FROM binding")
        lconn.execute("DELETE FROM approvals")
    finally:
        lconn.close()
    _drop_marker(d)
