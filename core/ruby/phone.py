"""S17 phone control (plan Phase 2.1): ``stop``, ``stop today``, ``pause Nh``, ``resume`` from the user's phone.

Parsed by code in ``ruby_feedback`` ``pre_gateway_dispatch`` before any model turn; the hook then returns
``{"action": "skip"}`` so the command never reaches the model (the installed gateway honours it; verified read-only
from source, docs/design/s17-authority-contract.md §6). Only the exact forms (case-insensitive, surrounding /
repeated whitespace ignored) from the home chat, from a non-bot sender whose id is on ``TELEGRAM_ALLOWED_USERS``.

- ``stop``        HOLD (phone, no expiry) + STOP marker.
- ``stop today``  HOLD (phone, expires at the next local 04:00) + STOP marker.
- ``pause Nh``    HOLD (phone, expires in N hours, 1 <= N <= 24); no STOP marker (pending work is held, not voided).
- ``resume``      lifts only a phone-set HOLD; a Mac / CLI / auto-stop HOLD needs ``rubyctl unhold``.

A phone command never overwrites a non-phone HOLD. The STOP marker is a persistent epoch: executors void pending
work once per ``stop_id`` and refuse any request / grant from before it, so consent given before a STOP never revives
after ``resume``. Ruby's own open ask offers are voided too (:func:`void_pending`). Confirmations are fixed texts
(:data:`CONFIRM`) sent through the existing sender, bounded by ``caps.CONFIRM_PER_HOUR``.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, time, timedelta
from pathlib import Path

from . import caps, hold_lock, paths, store, win_io
from .hands import authority
from .schedule import current_zone, to_local
from . import hours as _h

USER_HOLD_BY = ("phone", "ui")  # Controls v0.1: the user's own pause from the phone or the desktop UI
PAUSE_RE = re.compile(r"pause ([0-9]{1,3})h", re.ASCII)
MAX_PAUSE_H = 24
CONFIRM = {
    "stop": "Stopped. Ruby is on hold and pending actions are cancelled. Reply resume to start again.",
    "stop_today": "Stopped for today. Ruby is on hold until 04:00 and pending actions are cancelled.",
    "pause": "Paused for {hours} h. Nothing will be sent or changed until then. Reply resume to start sooner.",
    "pause_invalid": "Pause takes 1h to 24h, for example: pause 2h. Nothing changed.",
    "resume": "Resumed. Earlier approvals stay cancelled; reply go again to anything you still want.",
    "resume_refused": "Ruby was put on hold from the Mac; resume it there. Nothing changed.",
    "resume_none": "Ruby is not on hold. Nothing changed.",
}


def parse(text) -> tuple[str, int | None] | None:
    if not isinstance(text, str):
        return None
    t = " ".join(text.lower().split())
    if t == "stop":
        return ("stop", None)
    if t == "stop today":
        return ("stop_today", None)
    if t == "resume":
        return ("resume", None)
    m = PAUSE_RE.fullmatch(t)
    if m:
        n = int(m.group(1))
        return ("pause", n) if 1 <= n <= MAX_PAUSE_H else ("pause_invalid", None)
    return None


def next_0400(now: datetime) -> datetime:
    """The next local 04:00 strictly after ``now`` (wall clock; DST-safe through zoneinfo)."""
    local = to_local(now)
    cand = datetime.combine(local.date(), _h.STOP_TODAY_END, tzinfo=current_zone())
    if cand <= local:
        cand = datetime.combine(local.date() + timedelta(days=1), _h.STOP_TODAY_END, tzinfo=current_zone())
    return cand


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        win_io.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_hold(data: Path):
    """``None`` (no HOLD), the phone HOLD document, or ``"other"`` (a Mac / CLI / auto-stop / unreadable HOLD)."""
    path = paths.hold_path(Path(data))
    if not os.path.lexists(path):
        return None
    doc = authority.read_json(path)
    if isinstance(doc, dict) and doc.get("v") == 1 and doc.get("by") in USER_HOLD_BY:
        return doc
    return "other"


def _write_user_hold(data: Path, doc: dict, now: datetime) -> None:
    from . import host_relay
    if os.path.lexists(Path(data) / host_relay.STATE_FILE):
        doc["relay_since"] = host_relay.hold_since(data, now).isoformat()
    _atomic_write(paths.hold_path(Path(data)), json.dumps(doc, sort_keys=True))


def write_phone_hold(data: Path, *, command: str, now: datetime, expires_at: datetime | None, source: dict) -> bool:
    """Write (or replace) a phone HOLD. Never touches a non-phone HOLD; returns False then."""
    data = Path(data)
    with hold_lock.writing(data):
        if read_hold(data) == "other":
            return False
        doc = {"v": 1, "by": "phone", "command": command, "set_at": now.isoformat(timespec="seconds"),
               "expires_at": expires_at.isoformat(timespec="seconds") if expires_at else None, "source": source}
        _write_user_hold(data, doc, now)
        return True


def write_stop(data: Path, *, command: str, now: datetime, source: dict, by: str = "phone") -> str:
    if by not in USER_HOLD_BY:
        raise ValueError("unknown stop source")
    stop_id = "s" + secrets.token_hex(8)
    doc = {"v": 1, "stop_id": stop_id, "at": now.isoformat(timespec="seconds"), "by": by, "command": command,
           "source": source}
    with hold_lock.writing(data):
        _atomic_write(Path(data) / authority.STOP, json.dumps(doc, sort_keys=True))
    return stop_id


def last_stop(data: Path) -> datetime | None:
    s = authority.read_stop(Path(data))
    return s["at"] if s else None


def before_stop(data: Path, at) -> bool:
    """True when ``at`` (datetime / ISO text) is at or before the last STOP: that consent is void."""
    stop = last_stop(data)
    if stop is None:
        return False
    when = at if isinstance(at, datetime) else authority.parse_ts(at)
    return when is None or when <= stop


def lift_phone_hold(data: Path, *, now: datetime | None = None) -> str:
    """``lifted`` | ``none`` | ``refused`` (a non-phone HOLD is never lifted from the phone)."""
    if not Path(data).is_dir():
        return "none"
    with hold_lock.locked(data):
        h = read_hold(data)
        if h is None:
            return "none"
        if h == "other":
            return "refused"
        return "lifted" if _remove_hold(data, now, h) else "refused"


def _remove_hold(data, now, expected=None) -> bool:
    """Caller holds the lock. Only CLI unhold may remove an arbitrary document."""
    from . import host_relay
    with hold_lock.locked(data) as owner:
        revision = owner.revision
        host_relay.remember_hold(data, now)
        # Same-thread callbacks during journalling can publish another HOLD,
        # even one with identical bytes. Do not unlink that successor.
        with owner.publish():
            if owner.revision != revision + 1 or (expected is not None and read_hold(data) != expected):
                return False
            try:
                os.unlink(paths.hold_path(Path(data)))
            except FileNotFoundError:
                return False
            return True


def kept_hold(h, now: datetime) -> dict | None:
    """R6 r2 (review R6 finding 2): the stronger user HOLD an expired Controls pause recorded as ``keeps``
    (``controls.write_ui_hold``), rebuilt as the HOLD document it was, when it is still in force at ``now`` (no expiry
    = until the user resumes). ``None`` = nothing to put back."""
    if not (isinstance(h, dict) and h.get("by") == "ui" and h.get("command") in ("pause", "pause_1h")):
        return None
    k = h.get("keeps")
    if not isinstance(k, dict) or k.get("by") not in USER_HOLD_BY or not isinstance(k.get("command"), str):
        return None
    doc = {"v": 1, "by": k["by"], "command": k["command"], "set_at": k.get("set_at"),
           "expires_at": k.get("expires_at"), "source": k.get("source") if isinstance(k.get("source"), dict) else {}}
    return None if authority.phone_hold_expired(doc, now) else doc


def expire_hold(data: Path, now: datetime) -> bool:
    """Lift an expired phone HOLD (run first in every tick). Only a phone HOLD, only once its expiry has passed.
    R6 r2: an expired Controls pause that recorded a stronger user HOLD still in force (``keeps``: a phone ``stop`` /
    ``pause``, ``stop today``, or the UI "Stop for today") puts that HOLD back instead of lifting it, so a short pause
    pressed after a ``stop`` does not end the stop."""
    h = read_hold(data)
    if not isinstance(h, dict) or not authority.phone_hold_expired(h, now):
        return False
    with hold_lock.locked(data) as owner:
        if read_hold(data) != h:  # preflight alone never authorizes a lift or restoration
            return False
        back = kept_hold(h, now)
        if back is not None:
            with owner.publish():
                _write_user_hold(data, back, now)
            return True
        return _remove_hold(data, now, h)


def void_pending(conn, data: Path, now: datetime) -> int:
    """STOP on Ruby's side: open ask offers can no longer be applied (``expired`` / ``stopped``). Requests already
    in an executor queue are voided there."""
    if conn is None:
        return 0
    return conn.execute("UPDATE proposals SET status = 'expired', code = 'stopped', updated_at = ? "
                        "WHERE status = 'offered'", (store.iso(now),)).rowcount


def _log(conn, now, command, outcome, source, stop_id=None, expires=None) -> None:
    if conn is None:
        return
    try:
        conn.execute("INSERT INTO control_events(at, command, outcome, chat_id, message_id, user_id, stop_id, "
                     "expires_at) VALUES (?,?,?,?,?,?,?,?)",
                     (store.iso(now), command, outcome, source.get("chat_id"), source.get("message_id"),
                      source.get("user_id"), stop_id, store.iso(expires) if expires else None))
    except Exception:  # noqa: BLE001 — logging never undoes a stop
        pass


def authorized(ident: dict, *, chat_id, user_id, from_bot) -> bool:
    """Exact authorized user in the exact home chat: never a bot, never a wildcard, never without a sender id."""
    home = ident.get("home_chat_id") if isinstance(ident, dict) else None
    allowed = {str(u).strip() for u in (ident.get("allowed_users") or ()) if str(u).strip() not in ("", "*")}
    return bool(home) and chat_id is not None and str(chat_id) == str(home) and not from_bot and \
        user_id is not None and str(user_id) in allowed


def confirm(conn, profile_home: Path, text: str, now: datetime, transport, undo_of: int | None = None) -> str:
    """Send one fixed confirmation through the existing sender; bounded (``caps.CONFIRM_PER_HOUR``). ``undo_of``: the
    proposal a reply "undo" to this message is about, linked only when the send is confirmed in the expected chat."""
    from . import sender
    if conn is not None:
        try:
            if caps.global_claim(conn, now, surface="control", kind="confirm") is not None:
                return "capped"
        except Exception:  # noqa: BLE001 — no ledger, no confirmation
            return "capped"
    try:
        creds = sender.load_credentials(Path(profile_home))
    except sender.CredentialsError:
        return "no_credentials"
    # #1.5: this profile's own workspace, not the process default (a shared gateway's home is another profile's)
    res = sender.send_text(creds, text, transport or sender.urllib_transport, now=now, conn=conn,
                           data=Path(profile_home) / "workspace", hold_gate=False)
    chat = str(res.expected_chat_id or creds.chat_id)
    if undo_of is not None and res.confirmed and res.message_id and str(res.chat_id or chat) == chat:
        from . import acting
        try:
            acting.link_confirmation(conn, undo_of, transport=res.transport or creds.channel, chat_id=chat,
                                     message_ref=res.message_id, now=now)
        except Exception:  # noqa: BLE001 — no link: "undo" to this message then does nothing, never a guess
            pass
    return "sent" if res.confirmed else "unconfirmed"


def handle(profile_home: Path, conn, *, ident: dict, chat_id, user_id, from_bot, message_id, text, now: datetime,
           transport=None) -> dict | None:
    """One possible control command. ``None`` = not a command from the authorized user (normal dispatch)."""
    cmd = parse(text)
    if cmd is None or not authorized(ident, chat_id=chat_id, user_id=user_id, from_bot=from_bot):
        return None
    name, hours = cmd
    data = Path(profile_home) / "workspace"
    from .issuer import channel_source      # iMessage: pointer-only provenance in HOLD / STOP / log
    source = channel_source(chat_id, message_id if message_id is not None else "0", user_id) or \
        {"chat_id": "0", "message_id": "0", "user_id": "0"}
    stop_id = expires = None
    if name in ("stop", "stop_today"):
        expires = next_0400(now) if name == "stop_today" else None
        with hold_lock.locked(data):
            set_ok = write_phone_hold(data, command=name, now=now, expires_at=expires, source=source)
            stop_id = write_stop(data, command=name, now=now, source=source)
        void_pending(conn, data, now)
        outcome, text_out = ("hold_set" if set_ok else "hold_kept"), CONFIRM[name]
    elif name == "pause":
        expires = now + timedelta(hours=hours)
        set_ok = write_phone_hold(data, command="pause", now=now, expires_at=expires, source=source)
        outcome, text_out = ("hold_set" if set_ok else "hold_kept"), CONFIRM["pause"].format(hours=hours)
    elif name == "pause_invalid":
        outcome, text_out = "invalid", CONFIRM["pause_invalid"]
    else:
        outcome = lift_phone_hold(data, now=now)
        text_out = {"lifted": CONFIRM["resume"], "refused": CONFIRM["resume_refused"],
                    "none": CONFIRM["resume_none"]}[outcome]
    _log(conn, now, name, outcome, source, stop_id, expires)
    sent = confirm(conn, profile_home, text_out, now, transport)
    return {"command": name, "outcome": outcome, "confirm": sent}
