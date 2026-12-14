"""Outbound: one journaled, owner-bound, single-attempt iMessage send with an explicit, at-most-once Telegram
fallback that is allowed only on definitive no-send evidence. Stdlib only.

``send(cfg, text, ...)`` -> :class:`Outcome`:

1. The text gets the owner's exact uppercase prefix (``RUBY``) by code, unless it already starts with it.
2. The intent (owner, bound chat, content digest, correlation tag) is committed to the ledger BEFORE the send.
   A pending/unresolved intent for the same text, or any in-flight intent, refuses the send (no retry, no loop).
3. One ``imsg rpc`` ``send`` to the bound handle with the service forced: ``{"to": <handle from chat_guid>,
   "service": "imessage", "allow_sms_fallback": false, "text"}``. Never a chat GUID (imsg's chat-GUID path can recover
   through the chat's original account and service, which may be SMS), never ``sms`` / ``auto``.
4. The receipt must be in the bound chat: a result ``chat_guid`` other than the configured one -> ``unconfirmed``
   (``other_chat``, never owned); its row's status is read only to trip the service stop if it is not iMessage. A
   result without a GUID, or imsg 0.20.0's ``-32001 may_have_completed`` (Messages accepted the send but imsg's own
   verifier saw no row in 8 s, e.g. because the chat's chat-level service is stale), is looked up read-only, once per
   poll step, by exact content digest among the bound chat's outgoing rows (``messages.history`` on ``chat_rowid``):
   only rows inside the claim window (checked client-side), not already owned by anyone in this ledger, exactly one
   match. Then read-only
   ``message.send_status``: the row must be ``iMessage`` (or ``iMessageLite``, which imsg groups with iMessage), not
   downgraded, ``error == 0``; the GUID is registered as owned by ``cfg.owner`` for the configured chat, and only a
   successful registration confirms. A non-iMessage row (SMS/RCS/downgraded) -> ``refused_service``: it
   may have reached the user, so never a fallback, and it trips the durable service stop (below).
5. ``not_started`` / pre-dispatch rejection / child never started -> ``not_sent``; only then, and only when
   ``cfg.fallback == "telegram"`` and a sender is supplied, one Telegram attempt (``fallback_claimed`` first).
6. Anything else (timeout, ``may_have_completed``, ``still_in_flight``, missing receipt) -> ``unconfirmed``. It is
   reconciled read-only later (:func:`reconcile`), never re-sent and never sent on another channel.

Service stop: any ``refused_service`` (at send time, in :func:`reconcile`, or adopted from the watch stream) writes
``<ledger dir>/SERVICE_STOP`` BEFORE the ledger transition. While it exists every :func:`send` is refused (reason
``service_stop``: no send, no fallback), checked before and again after the claim, for every caller of this core (the
adapter's replies and every Ruby surface). Each refusal appends ``{at, reason, ref, digest[:12]}`` (never a body or
handle) to ``SERVICE_STOP.refused.jsonl`` so an operator can list what was held back (:func:`refused_while_stopped`).
Only an operator removes the stop; Ruby's HOLD is a separate file, so clearing HOLD alone leaves Ruby silent.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config as icfg
from . import ledger
from .rpc import RpcError, RpcSession, RpcTimeout, RpcUnavailable

STATUS_TIMEOUT_S = 10.0
RECEIPT_POLL_S = (1.0, 2.0, 3.0)    # waits before each read-only receipt lookup when the send result has no GUID
SERVICE_STOP = "SERVICE_STOP"
REFUSED_LOG = "SERVICE_STOP.refused.jsonl"
IMESSAGE_SERVICES = ("iMessage", "iMessageLite")   # imsg ChatTargetResolver treats both as iMessage (case-exact)


@dataclass
class Outcome:
    state: str                      # confirmed | unconfirmed | refused_service | not_sent | fallback_confirmed |
    #                                 fallback_unconfirmed | refused
    channel: str | None = None      # imessage | telegram | None (nothing attempted)
    message_id: str | None = None   # iMessage GUID or Telegram message id
    chat_id: str | None = None      # the chat the message went to (bound chat GUID or Telegram chat)
    reason: str | None = None
    intent_id: str | None = None
    text: str | None = None         # the exact text attempted (prefixed); never logged by this module

    @property
    def confirmed(self) -> bool:
        return self.state in ("confirmed", "fallback_confirmed")

    def __repr__(self) -> str:
        return (f"Outcome(state={self.state!r}, channel={self.channel!r}, reason={self.reason!r}, "
                f"intent={self.intent_id!r})")


def with_prefix(text: str, prefix: str) -> str:
    """Exact uppercase prefix as the first word, enforced by code (not by a prompt)."""
    body = str(text)
    if body == prefix or body.startswith(prefix + " ") or body.startswith(prefix + "\n") \
            or body.startswith(prefix + ":"):
        return body
    return f"{prefix} {body}"


def _session(cfg, rpc_factory):
    return (rpc_factory or (lambda: RpcSession(cfg.imsg_bin, cfg.db)))()


def _stop_path(cfg) -> Path:
    return Path(cfg.ledger).parent / SERVICE_STOP


def service_stopped(cfg) -> bool:
    return _stop_path(cfg).exists()


def trip_service_stop(cfg, now: datetime) -> None:
    """Durable, idempotent: a non-iMessage row was observed for this binding; no further send until an operator
    removes the file. Content: a fixed reason and a timestamp only (never a handle or GUID). An existing operator gate
    (e.g. ``armed-unverified`` / ``verify-pending``) is replaced, so a real stop is never mistaken for one."""
    p = _stop_path(cfg)
    try:
        if p.read_text().startswith("refused_service "):
            return
    except OSError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(f"refused_service {ledger.iso(now)}\n")
    os.replace(tmp, p)


def _note_refused(cfg, now: datetime, ref, body: str) -> None:
    try:
        line = json.dumps({"at": ledger.iso(now), "reason": "service_stop", "ref": ref,
                           "digest": ledger.digest(cfg.owner, cfg.chat_guid, body)[:12]})
        with open(Path(cfg.ledger).parent / REFUSED_LOG, "a") as fh:
            fh.write(line + "\n")
    except OSError:  # noqa: PERF203 — the listing is best effort; the refusal itself already happened
        pass


def refused_while_stopped(cfg, *, since: datetime) -> list[dict]:
    """Sends refused by the service stop at or after ``since`` (oldest first), for operator review."""
    path = Path(cfg.ledger).parent / REFUSED_LOG
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        try:
            r = json.loads(line)
            if datetime.fromisoformat(r["at"]) >= since:
                rows.append(r)
        except (ValueError, KeyError, TypeError):
            continue
    return rows


def send_params(cfg, body: str) -> dict:
    """The only send shape: the bound handle, service forced to iMessage, imsg's SMS retry disabled."""
    handle = icfg.handle_of(cfg.chat_guid)
    if handle is None or handle != cfg.allowed_sender:
        raise ValueError("binding handle mismatch")
    return {"to": handle, "service": "imessage", "allow_sms_fallback": False, "text": body}


def classify_status(status) -> str:
    """``confirmed`` (iMessage row, no error) | ``refused_service`` (non-iMessage row) | ``unknown``."""
    if not isinstance(status, dict):
        return "unknown"
    fields = status.get("status_fields")
    service = status.get("service")
    if not isinstance(fields, dict) or not isinstance(service, str):
        return "unknown"
    if service not in IMESSAGE_SERVICES or fields.get("was_downgraded") is True:
        return "refused_service"
    if fields.get("error") != 0 or status.get("send_state") == "failed":
        return "unknown"
    return "confirmed"


def send(cfg, text: str, *, now: datetime, correlation: str | None = None, ref: str | None = None,
         telegram=None, rpc_factory=None, conn=None, gate=None) -> Outcome:
    """``telegram`` = ``callable(text) -> (confirmed: bool, message_id, chat_id, reason)`` for the explicit fallback.
    ``gate`` = ``callable() -> reason | None`` re-checked after the claim and before a fallback (STOP / HOLD)."""
    if not cfg.enabled:
        return Outcome("refused", reason="imsg_disabled")
    body = with_prefix(text, cfg.prefix)
    if service_stopped(cfg):
        _note_refused(cfg, now, ref, body)
        return Outcome("refused", reason="service_stop")
    own = conn is None
    conn = conn or ledger.open_ledger(cfg.ledger)
    try:
        ledger.sweep_orphans(conn, now)
        try:
            iid = ledger.claim(conn, owner=cfg.owner, chat_guid=cfg.chat_guid, text=body, correlation=correlation,
                               ref=ref, now=now, dup_window_s=cfg.reconcile_window_s)
        except ledger.LedgerError as exc:
            return Outcome("refused", reason=f"ledger:{exc}")
        except Exception as exc:  # noqa: BLE001 — no durable intent, no send
            return Outcome("refused", reason=f"ledger_error:{type(exc).__name__}"[:40])
        if service_stopped(cfg):                            # a stop written after the first check: never send
            ledger.transition(conn, iid, "not_sent", now, reason="service_stop")
            _note_refused(cfg, now, ref, body)
            return Outcome("refused", reason="service_stop", intent_id=iid)
        blocked = gate() if gate is not None else None     # e.g. STOP/HOLD raced the claim: never send
        if blocked:
            ledger.transition(conn, iid, "not_sent", now, reason=f"gate:{blocked}"[:40])
            return Outcome("refused", reason=f"gate:{blocked}"[:40], intent_id=iid)
        out = _attempt(cfg, conn, iid, body, now, correlation, rpc_factory)
        if out.state == "not_sent" and cfg.fallback == "telegram" and telegram is not None:
            blocked = gate() if gate is not None else None
            out = _fallback(conn, iid, body, now, telegram) if not blocked else \
                Outcome("refused", reason=f"gate:{blocked}"[:40])
        out.intent_id, out.text = iid, body
        return out
    finally:
        if own:
            conn.close()


def _attempt(cfg, conn, iid: str, body: str, now: datetime, correlation, rpc_factory) -> Outcome:
    try:
        sess = _session(cfg, rpc_factory)
    except RpcUnavailable:
        ledger.transition(conn, iid, "not_sent", now, reason="imsg_unavailable")
        return Outcome("not_sent", reason="imsg_unavailable")
    try:
        guid = None
        try:
            res = sess.call("send", send_params(cfg, body), timeout=cfg.send_timeout_s)
        except RpcError as exc:
            if exc.definitive_no_send:
                ledger.transition(conn, iid, "not_sent", now, reason=f"not_started:{exc.code}")
                return Outcome("not_sent", reason=f"not_started:{exc.code}")
            disp = (exc.data or {}).get("disposition") if exc.data else None
            why = f"ambiguous:{disp or exc.code}"[:40]
            if disp == "may_have_completed":         # imsg 0.20.0: Messages accepted it, imsg saw no row in 8 s
                guid = _receipt_from_history(sess, cfg, conn, body, now)
            if not guid:
                ledger.transition(conn, iid, "unconfirmed", now, reason=why)
                return Outcome("unconfirmed", channel="imessage", chat_id=cfg.chat_guid, reason=why)
            res = None
        except RpcTimeout as exc:
            why = f"ambiguous:{exc}"[:40]
            ledger.transition(conn, iid, "unconfirmed", now, reason=why)
            return Outcome("unconfirmed", channel="imessage", chat_id=cfg.chat_guid, reason=why)
        if res is not None:
            ok = isinstance(res, dict) and res.get("ok") is True
            guid = res.get("guid") if ok else None
            rchat = res.get("chat_guid") if ok else None
            if rchat is not None and rchat != cfg.chat_guid:
                return _other_chat(sess, cfg, conn, iid, guid, now)
            if ok and (not isinstance(guid, str) or not guid):
                guid = _receipt_from_history(sess, cfg, conn, body, now)
        if not isinstance(guid, str) or not guid:
            ledger.transition(conn, iid, "unconfirmed", now, reason="no_receipt")
            return Outcome("unconfirmed", channel="imessage", chat_id=cfg.chat_guid, reason="no_receipt")
        verdict = classify_status(_status(sess, guid))
        if verdict == "refused_service":
            trip_service_stop(cfg, now)                     # the stop is on disk before the ledger says so
            ledger.transition(conn, iid, "refused_service", now, guid=guid, reason="service")
            return Outcome("refused_service", channel="imessage", message_id=guid, chat_id=cfg.chat_guid,
                           reason="refused_service")
        if verdict != "confirmed":
            ledger.transition(conn, iid, "unconfirmed", now, guid=guid, reason="status_unknown")
            return Outcome("unconfirmed", channel="imessage", message_id=guid, chat_id=cfg.chat_guid,
                           reason="status_unknown")
        if not ledger.register_owned(conn, guid=guid, owner=cfg.owner, chat_guid=cfg.chat_guid, intent_id=iid,
                                     correlation=correlation, now=now):
            ledger.transition(conn, iid, "unconfirmed", now, reason="owned_elsewhere")   # that row is not ours
            return Outcome("unconfirmed", channel="imessage", chat_id=cfg.chat_guid, reason="owned_elsewhere")
        ledger.transition(conn, iid, "confirmed", now, guid=guid)
        return Outcome("confirmed", channel="imessage", message_id=guid, chat_id=cfg.chat_guid)
    finally:
        sess.close()


def _status(sess, guid: str):
    try:
        return sess.call("message.send_status", {"guid": guid}, timeout=STATUS_TIMEOUT_S)
    except (RpcError, RpcTimeout):
        return None


def _other_chat(sess, cfg, conn, iid: str, guid, now: datetime) -> Outcome:
    """Sent, but not into the bound chat: replies could never bind, so it is never owned and its GUID is not
    journaled. Its row's status is read only to trip the service stop when it is not an iMessage row."""
    if isinstance(guid, str) and guid and classify_status(_status(sess, guid)) == "refused_service":
        trip_service_stop(cfg, now)
        ledger.transition(conn, iid, "refused_service", now, reason="other_chat:refused_service")
        return Outcome("refused_service", channel="imessage", chat_id=cfg.chat_guid,
                       reason="other_chat:refused_service")
    ledger.transition(conn, iid, "unconfirmed", now, reason="other_chat")
    return Outcome("unconfirmed", channel="imessage", chat_id=cfg.chat_guid, reason="other_chat")


def _receipt_from_history(sess, cfg, conn, body: str, now: datetime) -> str | None:
    """Bounded read-only lookup in the bound chat only (exactly one fresh, unowned digest match)."""
    row = {"created_at": ledger.iso(now), "digest": ledger.digest(cfg.owner, cfg.chat_guid, body)}
    for wait in RECEIPT_POLL_S:
        if wait:
            time.sleep(wait)
        guid = _find_by_digest(sess, cfg, conn, row)
        if guid:
            return guid
    return None


def _fallback(conn, iid: str, body: str, now: datetime, telegram) -> Outcome:
    if not ledger.transition(conn, iid, "fallback_claimed", now, channel="telegram"):
        return Outcome("not_sent", reason="fallback_refused")
    try:
        ok, mid, chat, why = telegram(body)
    except Exception as exc:  # noqa: BLE001 — an exception after the claim is an unknown outcome
        ok, mid, chat, why = False, None, None, f"error:{type(exc).__name__}"[:40]
    ledger.transition(conn, iid, "fallback_confirmed" if ok else "fallback_unconfirmed", now,
                      guid=None, reason=None if ok else (why or "unknown"))
    return Outcome("fallback_confirmed" if ok else "fallback_unconfirmed", channel="telegram",
                   message_id=str(mid) if mid is not None else None, chat_id=str(chat) if chat is not None else None,
                   reason=None if ok else (why or "unknown"))


def reconcile(cfg, now: datetime, *, rpc_factory=None, conn=None) -> list[dict]:
    """Read-only reconciliation of ``unconfirmed`` intents inside the window: by GUID via ``message.send_status``,
    else by exact content digest among this chat's outgoing rows since the claim (``messages.history``). Exactly one
    match is required; bodies stay in memory. Returns ``[{intent_id, ref, correlation, state, guid}]`` for
    intents it resolved. It never sends."""
    own = conn is None
    conn = conn or ledger.open_ledger(cfg.ledger)
    done: list[dict] = []
    try:
        ledger.sweep_orphans(conn, now)
        rows = ledger.pending_unconfirmed(conn, cfg.owner, cfg.chat_guid, now, cfg.reconcile_window_s)
        if not rows:
            return done
        try:
            sess = _session(cfg, rpc_factory)
        except RpcUnavailable:
            return done
        try:
            for r in rows:
                guid = r["guid"]
                if not guid:
                    guid = _find_by_digest(sess, cfg, conn, r)
                if not guid:
                    continue
                try:
                    verdict = classify_status(sess.call("message.send_status", {"guid": guid},
                                                        timeout=STATUS_TIMEOUT_S))
                except (RpcError, RpcTimeout):
                    continue
                if verdict == "unknown":
                    continue
                if verdict == "refused_service":
                    trip_service_stop(cfg, now)         # the stop is on disk before the ledger says so
                if verdict == "confirmed":
                    if not ledger.register_owned(conn, guid=guid, owner=cfg.owner, chat_guid=cfg.chat_guid,
                                                 intent_id=r["id"], correlation=r["correlation"], now=now):
                        if (ledger.owner_of(conn, guid) or {"intent_id": None})["intent_id"] != r["id"]:
                            continue            # that row already belongs to another intent: never re-assign
                if ledger.transition(conn, r["id"], verdict, now, guid=guid, reason="late_" + verdict[:20]):
                    done.append({"intent_id": r["id"], "ref": r["ref"], "correlation": r["correlation"],
                                 "state": verdict, "guid": guid})
        finally:
            sess.close()
    finally:
        if own:
            conn.close()
    return done


def _created(raw) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _find_by_digest(sess, cfg, conn, row) -> str | None:
    claimed = datetime.fromisoformat(row["created_at"])
    lo, hi = claimed - timedelta(seconds=5), claimed + timedelta(seconds=cfg.reconcile_window_s)
    try:
        res = sess.call("messages.history", {"chat_id": cfg.chat_rowid, "limit": 50, "start": lo.isoformat()},
                        timeout=STATUS_TIMEOUT_S)
    except (RpcError, RpcTimeout):
        return None
    msgs = res.get("messages") if isinstance(res, dict) else None
    if not isinstance(msgs, list):
        return None
    hits = []
    for m in msgs:
        if not isinstance(m, dict) or m.get("is_from_me") is not True or m.get("chat_guid", cfg.chat_guid) \
                != cfg.chat_guid or not isinstance(m.get("text"), str) or not isinstance(m.get("guid"), str):
            continue
        created = _created(m.get("created_at"))
        if created is None or not lo <= created <= hi:          # client-side window; never trust the filter alone
            continue
        if conn is not None and ledger.owner_of(conn, m["guid"]) is not None:
            continue                                            # already someone's row: never adopt it again
        if ledger.digest(cfg.owner, cfg.chat_guid, m["text"]) == row["digest"]:
            hits.append(m["guid"])
    return hits[0] if len(set(hits)) == 1 else None
