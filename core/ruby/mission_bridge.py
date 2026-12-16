"""Beta 5 W2 reply bridge: the one Ruby-side path from a verified mission to an exact, authenticated Hands action.

Prepared mission work (``ruby.missions``) never reaches Hands by itself. This bridge connects Ruby's existing,
authenticated surfaces to the trusted issuer (``ruby.mission_issuer``) and Hands' deny-only guard
(``ruby.hands.mission_guard``):

1. :func:`propose` / :func:`propose_undo` (trusted local CLI ``scripts/ruby_mission_offer.py`` only, after a local
   human challenge) register one immutable offer bound to the exact current mission (id, plan digest, generation,
   occurrence, listed artifact digests), the current policy revision, the enrolled profile and lane, and the exact
   Todoist change or undo target.
2. :func:`deliver` sends that full offer, with its confirm code, through Ruby's existing sender
   (``sender.deliver_offer``: pilot mode, HOLD, validator, planning firewall, caps, hours) and records the confirmed
   message as the offer's only delivery.
3. :func:`on_reply` is called from Ruby's authenticated inbound reply path (``feedback.record_text_feedback``, wiring
   in ``evidence/reply/feedback-wiring.patch``). Only ``approve <code>`` from the enrolled user, as a reply to exactly
   that message, can approve; any other consent word to it is spent and refused. Before acceptance and again before
   publication the mission, policy, HOLD, STOP and production workspace are re-verified; a stale offer is revoked.
4. :func:`invalidate` (runtime: before config changes, input changes and cancellation) revokes every binding.
   :func:`revocations_pending` says, without side effects, whether a recorded revocation has not reached Hands.
   :func:`sync` re-verifies every open link, revokes stale ones, flushes revocations and resumes interrupted
   publications by their original ids.
5. :func:`status` returns sanitized, content-free state and Hands receipts (no text, titles, paths or tokens).
   ``undo_available`` / ``undo_blocked`` come from :func:`undo_blocked`, the same predicate :func:`propose_undo`
   enforces.

Channel: mission approval is qualified for authenticated Telegram replies only. iMessage approval was never
qualified; an iMessage enrollment (new, or one written by earlier code) turns mission actions off
(``channel_unqualified``) and its open offers are retired by :func:`sync`.

Undo contract (conservative): a mission undo is offered only while the act is complete inside Hands' undo window,
Ruby's actual mission gate is open (not disabled, held or stopped) and the act's mission is still the current,
uncancelled generation under the current policy with no issuer revocation covering it. Nothing is loosened to make
an undo possible; a moved, re-planned, cancelled, disabled or expired mission forfeits the provider undo.

State: ``<data>/mission_authority/`` (owner-only): the issuer ledger and ``bridge.json`` (enrollment). Nothing is
created unless :func:`enroll` ran; every prerequisite missing means mission actions stay off. The bridge never
approves anything itself, never writes Hands' areas except through the issuer, and holds no undo token.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import mission_issuer as mi
from .hands import authority, mission_guard, protocol

STATE = "mission_authority"                 # parent: add to ``paths.STATE_NAMES``
CONFIG = "bridge.json"
CONFIG_SCHEMA = "ruby-mission-bridge/v1"
CONFIG_KEYS = frozenset({"schema", "profile", "lanes", "authorized", "enrolled_at"})
DEFAULT_TTL = timedelta(hours=6)
MAX_CONFIG_BYTES = 4096
LIVE_STATES = ("offered", "accepted", "published")
_CODE_RE = re.compile(r"approve\s+([0-9a-f]{%d})" % mi.CONFIRM_LEN)
CONSENT_WORDS = frozenset({"go", "do it", "yes", "ok", "okay", "approve", "approved", "sure", "y", "👍", "✅"})

APPROVED = "Approved: exactly this change is queued once. Ruby will report only what Hands confirms."
APPROVED_LATER = ("Approved, not queued yet: exactly this change will be queued once Hands is reachable, unless it is "
                  "revoked first.")
NOT_APPROVED = ("Not approved: nothing was queued. To allow it, reply \"approve\" and the code shown in that "
                "message.")
STALE = "Not approved: this offer no longer matches the current mission or settings, so nothing was queued."
HELD = "Not approved: Ruby is on hold, so nothing was queued."
UNAVAILABLE = "Not approved: mission actions are not available right now, so nothing was queued."


class BridgeError(RuntimeError):
    """A refusal with a stable, content-free reason code (``.code``)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------- helpers ----------

def _aware(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    return now.astimezone(timezone.utc).replace(microsecond=0)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _sha(obj) -> str:
    return hashlib.sha256(authority.canonical_json(obj)).hexdigest()


def state_dir(data) -> Path:
    return Path(data) / STATE


def queue_root(data) -> Path:
    from . import acting
    return acting.queue_root(Path(data))


def occurrence_key(lane: str, occurrence_id: str) -> str:
    """The content-free occurrence key Hands sees (never the local occurrence id itself)."""
    return "m" + hashlib.sha256(f"{lane}|{occurrence_id}".encode("utf-8")).hexdigest()[:32]


def _data_of(conn) -> Path:
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row["file"] if isinstance(row, sqlite3.Row) else row[2]).parent


# ---------- enrollment (trusted local CLI only) ----------

def _valid_authorized(items) -> bool:
    if not isinstance(items, list) or not 1 <= len(items) <= authority.MAX_GRANT_SOURCES:
        return False
    for item in items:
        users = item.get("user_ids") if isinstance(item, dict) else None
        if (not isinstance(item, dict) or set(item) != {"chat_id", "user_ids"} or not authority.id_ok(item["chat_id"])
                or not isinstance(users, list) or not 1 <= len(users) <= 8 or
                not all(authority.id_ok(u) and u.startswith("imsg:") == item["chat_id"].startswith("imsg:")
                        for u in users)):
            return False
    return True


def _unqualified(items) -> bool:
    """True when an enrollment names an iMessage pointer: that channel is not qualified for mission approval."""
    return any(str(v).startswith("imsg:") for item in items for v in [item["chat_id"], *item["user_ids"]])


def _parse_config(doc) -> dict:
    if (not isinstance(doc, dict) or set(doc) != CONFIG_KEYS or doc.get("schema") != CONFIG_SCHEMA or
            not isinstance(doc.get("profile"), str) or mission_guard.PROFILE_RE.fullmatch(doc["profile"]) is None or
            not isinstance(doc.get("lanes"), list) or not doc["lanes"] or len(set(doc["lanes"])) != len(doc["lanes"])
            or not all(lane in protocol.ORIGIN_LANES for lane in doc["lanes"]) or
            not _valid_authorized(doc.get("authorized")) or authority.parse_ts(doc.get("enrolled_at")) is None):
        raise BridgeError("bridge_config_invalid")
    if _unqualified(doc["authorized"]):
        raise BridgeError("channel_unqualified")     # also a prior iMessage enrollment: mission actions stay off
    return doc


def load_config(data) -> dict | None:
    """The enrollment, or ``None`` when not enrolled. Malformed / linked / oversized -> ``bridge_config_invalid``."""
    path = state_dir(data) / CONFIG
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file() or path.lstat().st_size > MAX_CONFIG_BYTES:
        raise BridgeError("bridge_config_invalid")
    if mi._WINDOWS:                                      # mode bits say nothing there: owner / DACL / reparse
        try:
            mi._private(path, directory=False)
        except mi.IssuerError as exc:
            raise BridgeError("bridge_config_invalid") from exc
    try:
        return _parse_config(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise BridgeError("bridge_config_invalid") from exc


def enroll(data, *, profile: str, lanes, authorized, now: datetime) -> dict:
    """Explicit opt-in (local CLI after a human challenge): record which profile, lanes and authenticated sender
    may approve mission actions. Exclusive, never overwritten (re-enrollment = remove the state first)."""
    now = _aware(now)
    doc = _parse_config({"schema": CONFIG_SCHEMA, "profile": profile, "lanes": list(lanes),
                         "authorized": authorized, "enrolled_at": _iso(now)})
    if not Path(data).is_dir():
        raise BridgeError("no_workspace")
    mi.open_ledger(state_dir(data)).close()            # owner-only directory + ledger (ACLs via the portable helper)
    path = state_dir(data) / CONFIG
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError as exc:
        raise BridgeError("already_enrolled") from exc
    with os.fdopen(fd, "wb") as fh:
        fh.write(authority.canonical_json(doc))
        fh.flush()
        os.fsync(fh.fileno())
    try:
        mi._private(path, directory=False)
    except mi.IssuerError as exc:
        raise BridgeError(exc.code) from exc
    return {"ok": True, "profile": profile, "lanes": list(lanes)}


# ---------- prerequisites ----------

def readiness(data) -> tuple[dict | None, str | None]:
    """``(config, None)`` when mission actions may be offered at all, else ``(None, code)``. Missing anything = off."""
    from . import paths
    try:
        cfg = load_config(data)
    except BridgeError as exc:
        return None, exc.code
    if cfg is None:
        return None, "not_enrolled"
    if paths.hold_path(Path(data)).exists():
        return None, "held"
    live, why = authority.workspace_live(Path(data))
    if not live:
        return None, f"workspace:{why}"[:40]
    if why != "production":
        return None, "workspace:not_production"
    if not mission_guard.available(queue_root(data)):
        return None, "hands_unavailable"
    return cfg, None


def _ledger(data, *, create: bool = False):
    try:
        return mi.open_ledger(state_dir(data), create=create)
    except mi.IssuerError as exc:
        raise BridgeError(exc.code) from exc


# ---------- the exact current mission ----------

def _mission(data, mission_id: str) -> dict | None:
    """Read-only snapshot of one mission from the mission ledger (never creates anything)."""
    from .missions import store
    try:
        conn = store.open_existing(Path(data))
    except store.LedgerError:
        return None
    if conn is None:
        return None
    try:
        m = store.mission(conn, mission_id)
        if m is None:
            return None
        meta = {k: v for k, v in conn.execute("SELECT key, value FROM meta WHERE key IN "
                                              "('profile', 'settings_revision')")}
        newer = conn.execute("SELECT count(*) FROM missions WHERE occurrence_id = ? AND generation > ?",
                             (m["occurrence_id"], m["generation"])).fetchone()[0]
        artifacts = sorted([r["name"], r["digest"], r["size"]] for r in conn.execute(
            "SELECT name, digest, size FROM artifacts WHERE mission_id = ? AND state = 'listed'", (mission_id,)))
        return {"id": m["id"], "occurrence_id": m["occurrence_id"], "lane": m["lane"], "status": m["status"],
                "generation": m["generation"], "policy_revision": m["policy_revision"],
                "plan_digest": m["plan_digest"], "listed": bool(m["listed"]), "deadline": m["deadline"],
                "public": bool(m["public"]), "profile": meta.get("profile"),
                "settings_revision": int(meta["settings_revision"]) if meta.get("settings_revision") else None,
                "newer": newer, "artifacts": artifacts}
    except (sqlite3.Error, KeyError, ValueError):
        return None
    finally:
        conn.close()


def _evidence(m: dict) -> str:
    return _sha({"mission_id": m["id"], "plan_digest": m["plan_digest"], "generation": m["generation"],
                 "policy_revision": m["policy_revision"], "artifacts": m["artifacts"]})


def _why_stale(m: dict | None, offer: dict, link, cfg: dict, *, kind: str) -> str | None:
    """None when ``offer`` still describes the exact current mission, policy, profile and lane."""
    if m is None:
        return "mission:missing"
    if m["profile"] != cfg["profile"] or offer["profile"] != cfg["profile"]:
        return "mission:wrong_profile"
    if offer["lane"] not in cfg["lanes"] or m["lane"] != offer["lane"]:
        return "mission:lane"
    if offer["occurrence"] != occurrence_key(m["lane"], m["occurrence_id"]) or link["mission_id"] != m["id"]:
        return "mission:occurrence"
    if m["newer"] or m["generation"] != offer["generation"] or m["status"] == "superseded":
        return "mission:stale_generation"
    if m["status"] == "cancelled":
        return "mission:cancelled"
    if m["settings_revision"] is None or m["settings_revision"] != offer["policy_revision"] or \
            m["policy_revision"] != offer["policy_revision"]:
        return "mission:stale_policy"
    if link["plan_digest"] != m["plan_digest"]:
        return "mission:plan_changed"
    if kind == "act":
        if m["status"] != "complete" or not m["listed"]:
            return "mission:not_current"
        if _evidence(m) != offer["evidence_digest"]:
            return "mission:evidence_changed"
    elif m["status"] not in ("complete", "undone", "expired"):
        return "mission:not_current"
    return None


def _revoke_stale(conn, root, offer: dict, m: dict | None, why: str, now) -> None:
    """Deny the stale offer at Hands and in the issuer ledger: a moved / missing occurrence, a policy change or a
    cancellation denies that whole scope; a packet that is merely no longer current denies only this offer."""
    if why in ("mission:not_current", "mission:evidence_changed", "mission:plan_changed", "mission:stopped"):
        acc = conn.execute("SELECT binding_id FROM acceptances WHERE offer_id = ?", (offer["offer_id"],)).fetchone()
        if acc is None:
            mi.withdraw(conn, offer["offer_id"], why)
        else:
            mi.revoke(conn, root, kind="binding", profile=offer["profile"], now=now, binding_id=acc["binding_id"])
        return
    if why == "mission:stale_policy":
        current = m["settings_revision"] if m and m["settings_revision"] else 0
        mi.revoke(conn, root, kind="policy", profile=offer["profile"], now=now,
                  min_revision=max(current, offer["policy_revision"] + 1))
    elif why == "mission:cancelled":
        mi.revoke(conn, root, kind="cancel", profile=offer["profile"], now=now, lane=offer["lane"],
                  occurrence=offer["occurrence"])
    else:
        mi.revoke(conn, root, kind="occurrence", profile=offer["profile"], now=now, lane=offer["lane"],
                  occurrence=offer["occurrence"], min_generation=offer["generation"] + 1)


def _link(conn, offer_id):
    return conn.execute("SELECT * FROM links WHERE offer_id = ?", (offer_id,)).fetchone()


def _check(data, conn, offer_id: str, cfg: dict, now) -> tuple[dict, object]:
    """Fresh re-verification of one offer; a stale one is revoked here and refused."""
    view = mi.offer_view(conn, offer_id)
    link = _link(conn, offer_id)
    if link is None:
        raise BridgeError("offer:unlinked")
    from . import phone
    # STOP is a durable cutoff, even after a temporary HOLD ends. Revoke this
    # exact binding, not a newer offer for the same occurrence.
    if phone.before_stop(data, link["created_at"]) or phone.before_stop(data, now):
        _revoke_stale(conn, queue_root(data), view, None, "mission:stopped", now)
        raise BridgeError("mission:stopped")
    m = _mission(data, link["mission_id"])
    why = _why_stale(m, view, link, cfg, kind=view["kind"])
    if why:
        _revoke_stale(conn, queue_root(data), view, m, why, now)
        raise BridgeError(why)
    if view["kind"] == "undo" and view["state"] in ("offered", "accepted"):
        why = _undo_block(data, conn, view["undo_of"], cfg, now)[0]
        if why:                                       # this undo offer only: the act itself is judged separately
            _revoke_stale(conn, queue_root(data), view, m, "mission:not_current", now)
            raise BridgeError(why)
    closed = _gate(data, now, policy_revision=view["policy_revision"])
    if closed:
        raise BridgeError(closed)
    return view, link


def _publish_current(data, conn, offer_id, now):
    """Serialize the final check and queue handoff against policy changes and local Off."""
    from .missions import configuration
    try:
        with configuration.locked(Path(data)):
            cfg, why = readiness(data)
            if why:
                raise BridgeError(why)
            _check(data, conn, offer_id, cfg, now)
            mi.publish(conn, queue_root(data), offer_id, now=now)
    except (configuration.ConfigError, OSError) as exc:
        raise BridgeError("mission:gate_error") from exc


# ---------- 1. offers (trusted local CLI) ----------

def _register(data, conn, offer: dict, mission_id: str, plan_digest: str, now) -> dict:
    view = mi.register_offer(conn, offer, now=now)
    conn.execute("INSERT OR IGNORE INTO links(offer_id, mission_id, plan_digest, created_at) VALUES (?,?,?,?)",
                 (view["offer_id"], mission_id, plan_digest, _iso(now)))
    link = _link(conn, view["offer_id"])
    if link["mission_id"] != mission_id or link["plan_digest"] != plan_digest:
        raise BridgeError("offer:conflict")
    return view


def _expiry(now, m, ttl) -> datetime:
    deadline = authority.parse_ts(m["deadline"])
    if deadline is None or deadline <= now + timedelta(minutes=5):
        raise BridgeError("mission:past_deadline")
    return min(now + min(ttl, mi.MAX_OFFER_TTL), deadline)


def propose(data, *, mission_id: str, action_type: str, tasks: list, evidence_sources: list, now: datetime,
            ttl: timedelta = DEFAULT_TTL) -> dict:
    """One exact offer for a Todoist change tied to a verified, current mission packet -> the local offer view
    (ids, fingerprints, values and confirm code only)."""
    now = _aware(now)
    cfg, why = readiness(data)
    if why:
        raise BridgeError(why)
    closed = _gate(data, now)
    if closed:
        raise BridgeError(closed)
    m = _mission(data, mission_id)
    if m is None:
        raise BridgeError("mission:missing")
    closed = _gate(data, now, policy_revision=m["policy_revision"])
    if closed:
        raise BridgeError(closed)
    sources = authority.clean_sources(list(evidence_sources or []) + (["web"] if m["public"] else []))
    if sources is None:
        raise BridgeError("offer:evidence")
    offer = {"kind": "act", "profile": cfg["profile"], "environment": "production", "lane": m["lane"],
             "occurrence": occurrence_key(m["lane"], m["occurrence_id"]), "generation": m["generation"],
             "policy_revision": m["policy_revision"], "expires_at": _iso(_expiry(now, m, ttl)),
             "action_type": action_type, "tasks": tasks, "undo_of": None, "evidence_sources": sources,
             "evidence_digest": _evidence(m)}
    why = _why_stale(m, offer, {"mission_id": m["id"], "plan_digest": m["plan_digest"]}, cfg, kind="act")
    if why:
        raise BridgeError(why)
    conn = _ledger(data)
    try:
        return _register(data, conn, offer, m["id"], m["plan_digest"], now)
    except mi.IssuerError as exc:
        raise BridgeError(exc.code) from exc
    finally:
        conn.close()


def _gate(data, now, *, policy_revision=None) -> str | None:
    """Ruby's actual mission gate (``configuration.gate_state``, hours ignored): ``None`` when open, else
    ``mission:<code>`` (not set up, disabled, held, stopped, environment changed, unreadable)."""
    try:
        from .missions import configuration
        code = configuration.gate_state(Path(data), revision=None, now=now, hours=False)
        if code is None and policy_revision is not None:
            doc = configuration.load(Path(data))
            if not doc or doc["policy_revision"] != policy_revision:
                return "mission:stale_policy"
    except Exception:  # noqa: BLE001 — unreadable gate state never allows an undo
        return "mission:gate_error"
    return None if code is None else f"mission:{code}"[:40]


def _undo_block(data, conn, request_id, cfg: dict, now) -> tuple[str | None, dict | None]:
    """The one undo-eligibility predicate (:func:`propose_undo`, :func:`status`, :func:`_check`) ->
    ``(None, context)`` when a separate undo may be offered, else ``(code, None)``. Conservative: any doubt refuses."""
    row = conn.execute("SELECT a.offer_id FROM acceptances a JOIN offers o ON o.offer_id = a.offer_id "
                       "WHERE a.request_id = ? AND o.kind = 'act'", (request_id,)).fetchone()
    if row is None:
        return "undo:unknown", None
    original = mi.offer_view(conn, row["offer_id"])
    link = _link(conn, row["offer_id"])
    if link is None:
        return "offer:unlinked", None
    why = _gate(data, now, policy_revision=original["policy_revision"])
    if why:
        return why, None
    rec = mi.receipt(queue_root(data), request_id, now=now)
    if rec is None or rec["kind"] != "act" or rec["resolution"] != "complete":
        return "undo:unavailable", None               # not executed, reversed, unresolved or no effect
    if not rec["undo_available"]:
        return "undo:expired", None                   # complete, but Hands' undo window has passed
    m = _mission(data, link["mission_id"])
    current = {**original, "generation": m["generation"] if m else 0,
               "policy_revision": m["policy_revision"] if m else 0}
    why = _why_stale(m, current, link, cfg, kind="undo")
    if why:
        return why, None
    if m["status"] == "expired":
        return "mission:expired", None
    probe = {"binding_id": "", "profile": cfg["profile"], "lane": original["lane"],
             "occurrence": original["occurrence"], "generation": m["generation"],
             "policy_revision": m["policy_revision"], "issued_at": _iso(now)}
    why = mission_guard.denied_by(mi._revocation_docs(conn), probe)   # cancel / policy / occurrence / all, as Hands
    if why:
        return why, None
    return None, {"original": original, "link": link, "mission": m, "receipt": rec}


def undo_blocked(data, *, request_id: str, now: datetime) -> str | None:
    """Read-only: ``None`` when :func:`propose_undo` would offer an undo for ``request_id`` now, else its refusal
    code. Never creates anything."""
    now = _aware(now)
    cfg, why = readiness(data)
    if why:
        return why
    if not mi.ledger_exists(state_dir(data)):
        return "undo:unknown"
    try:
        conn = _ledger(data)
    except BridgeError as exc:
        return exc.code
    try:
        return _undo_block(data, conn, request_id, cfg, now)[0]
    except (mi.IssuerError, sqlite3.Error, ValueError) as exc:
        return getattr(exc, "code", "undo:unavailable")
    finally:
        conn.close()


def propose_undo(data, *, request_id: str, now: datetime, ttl: timedelta = DEFAULT_TTL) -> dict:
    """A separate undo offer for one completed mission act (its own delivery and reply), only while
    :func:`undo_blocked` finds nothing in the way (the same predicate ``status`` reports)."""
    now = _aware(now)
    cfg, why = readiness(data)
    if why:
        raise BridgeError(why)
    conn = _ledger(data)
    try:
        why, ctx = _undo_block(data, conn, request_id, cfg, now)
        if why:
            raise BridgeError(why)
        original, link, m, rec = ctx["original"], ctx["link"], ctx["mission"], ctx["receipt"]
        until = authority.parse_ts(rec["undo_expires_at"])
        expires = min(now + min(ttl, mi.MAX_OFFER_TTL), until)
        offer = {"kind": "undo", "profile": cfg["profile"], "environment": "production", "lane": original["lane"],
                 "occurrence": original["occurrence"], "generation": m["generation"],
                 "policy_revision": m["policy_revision"], "expires_at": _iso(expires),
                 "action_type": protocol.UNDO, "tasks": None, "undo_of": request_id, "evidence_sources": ["user"],
                 "evidence_digest": _evidence(m)}
        return _register(data, conn, offer, m["id"], m["plan_digest"], now)
    except mi.IssuerError as exc:
        raise BridgeError(exc.code) from exc
    finally:
        conn.close()


# ---------- 2. delivery through Ruby's existing sender ----------

def offer_text(view: dict, *, timezone_name: str | None = None) -> str:
    """The full offer message: fixed wording, counts, dates and priorities only (never task text), plus the code.
    The deadline is shown in ``timezone_name`` (the user's trusted zone; ``None``: the legacy schedule zone)."""
    code = view["confirm_code"]
    until = authority.parse_ts(view["expires_at"])
    if timezone_name is None:
        from .schedule import to_local
        local = to_local(until)
    else:
        local = until.astimezone(authority.local_zone(timezone_name))
    when = local.strftime("%a %b %d %H:%M")
    if view["kind"] == "undo":
        what = "Mission undo: put back the Todoist change Ruby made for this mission."
    else:
        tasks = view["tasks"] or []
        n = len(tasks)
        noun = "task" if n == 1 else "tasks"
        if view["action_type"] == "todoist.reschedule":
            dates = sorted({t.get("due_date") for t in tasks if t.get("due_date")})
            what = f"Mission action: move {n} Todoist {noun} to {', '.join(dates)}."
        else:
            prios = sorted({str(t.get("priority")) for t in tasks if t.get("priority") is not None})
            what = f"Mission action: set {n} Todoist {noun} to priority {', '.join(prios)}."
    return (f"{what} Reply approve {code} to this message before {when} to allow exactly this, once. "
            "Any other reply does nothing.")


def _settle_delivery(data, rconn, conn, offer_id: str, ruby_offer_id: int, now) -> bool:
    d = rconn.execute("SELECT chat_id, message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed' "
                      "ORDER BY id DESC LIMIT 1", (ruby_offer_id,)).fetchone()
    if d is None or d["chat_id"] is None or d["message_ref"] is None:
        return False
    from . import issuer
    src = issuer.channel_source(d["chat_id"], d["message_ref"], "0")
    if src is None or src["chat_id"].startswith("imsg:"):
        return False                                  # only a Telegram delivery can carry a mission approval
    current = conn.execute("SELECT 1 FROM deliveries WHERE offer_id = ?", (offer_id,)).fetchone()
    if current is None:
        mi.record_delivery(conn, offer_id, chat_id=src["chat_id"], message_id=src["message_id"], now=now)
    return True


def deliver(data, offer_id: str, *, now: datetime, transport=None, creds=None) -> dict:
    """Send the full offer once through ``sender.deliver_offer`` and bind its confirmed message to the offer.
    -> ``{ok, offer_id, delivery}``; a repeat after a crash settles the recorded delivery and never resends."""
    from . import acting, paths, sender, store, validate
    from .schedule import band_at
    now = _aware(now)
    cfg, why = readiness(data)
    if why:
        return {"ok": False, "offer_id": offer_id, "code": why}
    conn = _ledger(data)
    rconn = store.open_store(Path(data))
    try:
        try:
            view, link = _check(data, conn, offer_id, cfg, now)
        except mi.IssuerError as exc:
            return {"ok": False, "offer_id": offer_id, "code": exc.code}
        except BridgeError as exc:
            return {"ok": False, "offer_id": offer_id, "code": exc.code}
        if view["state"] != "offered":
            return {"ok": False, "offer_id": offer_id, "code": f"offer:{view['state']}"}
        if link["ruby_offer_id"] is not None:
            ok = _settle_delivery(data, rconn, conn, offer_id, link["ruby_offer_id"], now)
            return {"ok": ok, "offer_id": offer_id, "delivery": "confirmed" if ok else "attempted"}
        try:
            rcfg = paths.load_config(Path(data))
        except paths.ConfigError:
            return {"ok": False, "offer_id": offer_id, "code": "config_invalid"}
        from . import ideas
        try:
            text = offer_text(view, timezone_name=ideas.tz_name(data, now))
        except ideas.IdeasError as exc:
            return {"ok": False, "offer_id": offer_id, "code": exc.code}
        gate = acting.send_gate(rconn, rcfg, now)
        if gate:
            return {"ok": False, "offer_id": offer_id, "code": f"send:{gate}"}
        item = {"lane": view["lane"], "source": "hands", "ref": f"mission:{offer_id}"}
        if not validate.validate(text, kind="offer", item=item, records=[]).ok:
            return {"ok": False, "offer_id": offer_id, "code": "validator"}
        oid = store.create_offer(rconn, tag=store.next_offer_tag(rconn), lane=view["lane"],
                                 item_ref=f"mission:{offer_id}", text=text, now=now, band=band_at(now).name,
                                 expires_at=authority.parse_ts(view["expires_at"]), kind="offer",
                                 trigger="mission_offer")
        rconn.commit()
        conn.execute("UPDATE links SET ruby_offer_id = ? WHERE offer_id = ? AND ruby_offer_id IS NULL",
                     (oid, offer_id))              # intent before effect: one message per offer, ever
        closed = _gate(data, now)
        if closed:
            return {"ok": False, "offer_id": offer_id, "code": closed}
        out = sender.deliver_offer(rconn, oid, data=Path(data), now=now,
                                   transport=transport or sender.urllib_transport, creds=creds,
                                   revalidate=lambda t: validate.validate(t, kind="offer", item=item, records=[]),
                                   work_taint=False)
        rconn.commit()
        ok = out == "confirmed" and _settle_delivery(data, rconn, conn, offer_id, oid, now)
        return {"ok": ok, "offer_id": offer_id, "delivery": out}
    finally:
        rconn.close()
        conn.close()


# ---------- 3. the authenticated reply ----------

def _norm(text) -> str:
    return " ".join(str(text or "").lower().replace("\ufe0f", "").split()).strip(" .!?…")


def on_reply(conn, *, chat_id, reply_to_message_id, text, now: datetime, source) -> dict | None:
    """A reply in Ruby's home chat, already identity-checked by ``feedback.record_text_feedback`` (``source`` is
    its grant source, None for anyone not explicitly allowed). ``None`` = not an answer to a mission offer (legacy
    handling continues). Otherwise ``{target: "mission", offer_id, state, code, confirm}``; ``confirm`` is one fixed
    line for Ruby's sender."""
    norm = _norm(text)
    match = _CODE_RE.fullmatch(norm)
    if match is None and norm not in CONSENT_WORDS:
        return None
    if chat_id is None or reply_to_message_id is None:
        return None
    d = conn.execute("SELECT offer_id FROM deliveries WHERE chat_id = ? AND message_ref = ? AND status = 'confirmed' "
                     "ORDER BY id DESC LIMIT 1", (str(chat_id), str(reply_to_message_id))).fetchone()
    if d is None:
        return None
    data = _data_of(conn)
    if not mi.ledger_exists(state_dir(data)):
        return None                                   # not enrolled: nothing is created
    try:
        ledger = _ledger(data)
    except BridgeError:
        return None
    try:
        link = ledger.execute("SELECT * FROM links WHERE ruby_offer_id = ?", (d["offer_id"],)).fetchone()
        if link is None:
            return None
        offer_id = link["offer_id"]
        if source is None:
            return None                               # not the enrolled user: nothing approved, nothing spent
        return _approve(data, ledger, offer_id, chat_id, reply_to_message_id, match, source, now)
    finally:
        ledger.close()


def _out(offer_id, state, code, confirm) -> dict:
    return {"target": "mission", "offer_id": offer_id, "state": state, "code": code, "confirm": confirm}


def _approve(data, ledger, offer_id, chat_id, reply_to, match, source, now) -> dict:
    from . import issuer, phone
    now = _aware(now)
    cfg, why = readiness(data)
    if why:
        return _out(offer_id, "refused", why, HELD if why == "held" else UNAVAILABLE)
    from . import controls
    if controls.effective(Path(data), now).fail_closed:      # safety4: invalid v4 settings approve nothing
        return _out(offer_id, "refused", "settings_invalid", UNAVAILABLE)
    link = _link(ledger, offer_id)
    if phone.before_stop(data, link["created_at"]) or phone.before_stop(data, now):
        return _out(offer_id, "refused", "stopped", UNAVAILABLE)
    try:
        _check(data, ledger, offer_id, cfg, now)
    except (BridgeError, mi.IssuerError) as exc:
        return _out(offer_id, "refused", exc.code, STALE)
    target = issuer.channel_source(chat_id, reply_to, source["user_id"])
    if target is None:
        return _out(offer_id, "refused", "reply:source", NOT_APPROVED)
    if source["chat_id"].startswith("imsg:") or target["chat_id"].startswith("imsg:"):
        return _out(offer_id, "refused", "reply:channel", NOT_APPROVED)      # Telegram is the only qualified path
    reply = mi.AuthenticatedReply(
        channel="telegram",
        chat_id=source["chat_id"], message_id=source["message_id"], user_id=source["user_id"],
        in_reply_to=target["message_id"], decision="approve" if match else "generic",
        confirm_code=match.group(1).upper() if match else "")
    try:
        mi.accept_reply(ledger, reply, authorized=cfg["authorized"], now=now)
    except mi.IssuerError as exc:
        return _out(offer_id, "refused", exc.code, NOT_APPROVED)
    try:
        _publish_current(data, ledger, offer_id, now)
    except (BridgeError, mi.IssuerError) as exc:
        if isinstance(exc, mi.IssuerError) and exc.code in ("hands_unavailable", "revocation:pending"):
            return _out(offer_id, "accepted", exc.code, APPROVED_LATER)
        # A refusal must survive recovery. Revoke just this binding, including
        # at Hands if a concurrent recovery has begun publishing it.
        try:
            view = mi.offer_view(ledger, offer_id)
            if view["state"] == "accepted":
                _revoke_stale(ledger, queue_root(data), view, None, "mission:not_current", now)
            state = mi.offer_view(ledger, offer_id)["state"]
            if state in ("revoked", "expired") and not ledger.execute(
                    "SELECT 1 FROM publications WHERE offer_id = ?", (offer_id,)).fetchone():
                return _out(offer_id, "revoked", exc.code, STALE)
        except (sqlite3.Error, OSError, mi.IssuerError, BridgeError):
            pass
        return _out(offer_id, "accepted", exc.code,
                    "Approval recorded. Cancellation is unconfirmed; the change may still run. Check Hands before retrying.")
    return _out(offer_id, "published", None, APPROVED)


# ---------- 4. revocation and recovery ----------

def invalidate(data, *, now: datetime) -> bool:
    """Revoke every mission binding before a settings / input change or a cancellation. True = safe to proceed:
    not enrolled (nothing exists, nothing is created), or the revocation is latched here AND either Hands received
    it or nothing was ever published to Hands. False = could not prove that: the caller must not proceed (HOLD)."""
    now = _aware(now)
    d = state_dir(data)
    if not os.path.lexists(d):
        return True
    if not authority._real_dir(d):                    # a link, junction or other reparse point is never trusted
        return False
    if not mi.ledger_exists(d):
        return True
    try:
        conn = mi.open_ledger(d, create=False)
    except mi.IssuerError:
        return False
    try:
        profiles = sorted({r[0] for r in conn.execute("SELECT DISTINCT profile FROM offers")})
        try:
            cfg = load_config(data)
        except BridgeError:
            cfg = None
        if cfg is not None and cfg["profile"] not in profiles:
            profiles.append(cfg["profile"])
        root = queue_root(data)
        ok = True
        for profile in profiles:
            out = mi.revoke(conn, root, kind="all", profile=profile, now=now)
            ok = ok and out["published"]
        if ok:
            return True
        ever = conn.execute("SELECT count(*) FROM publications").fetchone()[0]
        return ever == 0                              # nothing reached Hands; the latched revocation blocks publish
    except (mi.IssuerError, sqlite3.Error, OSError, ValueError):
        return False
    finally:
        conn.close()


def sync(data, *, now: datetime) -> dict:
    """Re-verify every open offer against the current mission and policy (revoke stale ones), flush unpublished
    revocations and resume accepted-but-unpublished offers by their original ids. Content-free counts."""
    now = _aware(now)
    if not mi.ledger_exists(state_dir(data)):
        return {"ok": True, "state": "absent"}
    conn = _ledger(data)
    try:
        root = queue_root(data)
        flushed = mi.flush_revocations(conn, root)
        ready, why = readiness(data)
        why = why or _gate(data, now)
        counts = {"revoked": 0, "published": 0, "pending": 0}
        try:
            cfg = load_config(data)                   # stale offers are revoked even under HOLD (deny-only)
        except BridgeError as exc:
            cfg = None
            if exc.code == "channel_unqualified":     # e.g. a prior iMessage enrollment: retire its open offers
                counts["revoked"] += _retire_open(conn, root, now, exc.code)
        for row in conn.execute("SELECT o.offer_id, o.state FROM offers o JOIN links l ON l.offer_id = o.offer_id "
                                "WHERE o.state IN ('offered','accepted','published') ORDER BY o.offer_id").fetchall():
            if cfg is None:
                break
            try:
                _check(data, conn, row["offer_id"], cfg, now)
            except BridgeError:
                # A closed gate can withhold an action without a confirmed revocation.
                state = conn.execute("SELECT state FROM offers WHERE offer_id = ?", (row["offer_id"],)).fetchone()
                counts["revoked" if state and state[0] == "revoked" else "pending"] += 1
                continue
            if row["state"] == "accepted" and ready is not None and not why:
                try:
                    _publish_current(data, conn, row["offer_id"], now)
                    counts["published"] += 1
                except (BridgeError, mi.IssuerError):
                    counts["pending"] += 1
        return {"ok": flushed and why is None, "code": why, "revocations_pending": mi.pending_revocations(conn),
                **counts}
    finally:
        conn.close()


def _retire_open(conn, root, now, code: str) -> int:
    """Deny-only: withdraw every open, never-accepted offer and revoke the binding of every accepted one."""
    n = 0
    for row in conn.execute("SELECT o.offer_id, o.profile, a.binding_id FROM offers o LEFT JOIN acceptances a "
                            "ON a.offer_id = o.offer_id WHERE o.state IN ('offered','accepted','published') "
                            "ORDER BY o.offer_id").fetchall():
        if row["binding_id"] is None:
            n += mi.withdraw(conn, row["offer_id"], code)
        else:
            mi.revoke(conn, root, kind="binding", profile=row["profile"], now=now, binding_id=row["binding_id"])
            n += 1
    return n


def revocations_pending(data) -> bool:
    """True while a revocation recorded in the issuer ledger has not reached Hands' area. No side effects: nothing
    is created, migrated, tightened, flushed or published (read-only SQLite). Absent state = False. Anything that
    cannot be read safely (a link or reparse point, not owner-only, unreadable, a newer schema) = True."""
    d = state_dir(data)
    if not os.path.lexists(d):
        return False
    if not authority._real_dir(d):
        return True
    path = d / mi._LEDGER
    if not os.path.lexists(path):
        return False
    try:
        helper = mi._permissions()
        if helper is not None:
            helper.check_dir(d, private=True)
            if not helper.check_file(path, private=True):
                return True                           # vanished while checking
        elif mi._WINDOWS:
            return True
        else:
            info = os.lstat(path)
            if (not os.path.isfile(path) or os.path.islink(path) or info.st_uid != os.geteuid() or
                    info.st_mode & 0o077 or info.st_nlink != 1):
                return True
        conn = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5.0)
    except Exception:  # noqa: BLE001 — permissions.UnsafeStorage, OSError, sqlite3.Error: fail closed
        return True
    try:
        conn.execute("PRAGMA query_only=1")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(mi._MIGRATIONS):
            return True
        if version == 0 and conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0:
            return False                              # created, never migrated: nothing was ever recorded
        return conn.execute("SELECT count(*) FROM revocations WHERE published = 0").fetchone()[0] > 0
    except sqlite3.Error:
        return True
    finally:
        conn.close()


# ---------- 5. sanitized status ----------

def status(data, *, now: datetime) -> dict:
    """Content-free state of every mission offer plus Hands' sanitized receipts (unresolved stays visible while
    mission actions are off). Never creates anything."""
    now = _aware(now)
    cfg, why = readiness(data)
    why = why or _gate(data, now)
    out = {"ok": True, "enabled": why is None, "code": why, "offers": []}
    if not mi.ledger_exists(state_dir(data)):
        return out
    try:
        conn = _ledger(data)
    except BridgeError as exc:
        return {"ok": False, "enabled": False, "code": exc.code, "offers": []}
    try:
        root = queue_root(data)
        for row in conn.execute("SELECT o.offer_id, l.mission_id FROM offers o LEFT JOIN links l "
                                "ON l.offer_id = o.offer_id ORDER BY o.created_at, o.offer_id").fetchall():
            st = mi.status(conn, root, row["offer_id"], now=now)
            rec = st["receipt"]
            item = {"offer_id": st["offer_id"], "kind": st["kind"], "state": st["state"], "code": st["code"],
                    "mission_id": row["mission_id"], "request_id": st["request_id"], "published": st["published"],
                    "resolution": rec["resolution"] if rec else None, "undo_available": False}
            if st["kind"] == "act":                   # exactly what propose_undo would decide now
                blocked = why or ("undo:unavailable" if st["request_id"] is None else
                                  _undo_block(data, conn, st["request_id"], cfg, now)[0])
                item.update(undo_available=blocked is None, undo_blocked=blocked)
            out["offers"].append(item)
        out["revocations_pending"] = mi.pending_revocations(conn)
        return out
    finally:
        conn.close()
