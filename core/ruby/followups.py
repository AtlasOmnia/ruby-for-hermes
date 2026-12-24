"""S18 Max support FR04 / FR07: durable, deterministic follow-through on agreed check-backs.

A follow-up is a promise Ruby made to the user ("I'll check back around 5:00pm") or a time the user gave
(``commitments``: "by 5:45pm"). It lives in the ``followups`` table (store v24), so it survives restarts, and it is
honoured by code on the tick grid — never by the model choosing to speak and never because the item is "novel".

State machine (one row per promise; at most ONE reminder)::

    agreed --due, gates pass--> sent --60 min, no reply--> reminded --60 min--> unanswered   (silently, no text)
      |  \\--busy / quiet / caps--> deferred (visible reason + honest next-tick bound) --> agreed path again
      |   \\--past due + TTL--> expired (visible)          sent --transport unsure--> unconfirmed (never "unanswered")
      +--STOP after it was agreed--> stopped (permanent: a later resume never revives it)
    reply: done -> done | new time / later -> agreed again (ONCE) | blocked -> blocked (one fixed ask) |
           dismiss -> dismissed

Gates (never bypassed, in this order): STOP epoch, TTL, support quiet hours (22:30-08:00 UNION the user's
configured Day Driver quiet hours, S18 repair r1), calendar busy (an unknown calendar counts as busy), one check-in per
tick, then ``caps.global_claim`` (DND, controls busy, HOLD, global day / hour caps, the ``checkin`` sub-limit, quiet
again) and the unchanged output validator. A due follow-up bypasses only model silence and novelty. Silence is never
read as anything: an unanswered follow-up says nothing and claims nothing.

Honest promises (S18 repair r1): :func:`forecast` replays these gates read-only on the */30 cron grid until Max
support ends; a promise is made only for the tick it yields (:func:`promise_tick`, rendered "around <that tick>") and
``status_view`` shows the same tick, or ``deferred`` / ``unknown`` when the scheduler would not send it
(``ruby-controls-behavior/v1``). Only an explicit completed reply records ``done`` (:func:`classify`).

behavior-r2: one logical check per (task, local day) in BOTH orders with the Day Driver (:func:`owns_block_check`,
:func:`yields_to`); done / dismiss / "leave it" and the reminder's "then I'll leave it" end nudges of that task for
the day (:func:`leave_alone`); a follow-up ``done`` marks only the local block done (:func:`mark_local_done`); while
Max is off, waiting promises are shown ``deferred`` (:func:`park`, ``_parked_view``), never a stale time.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta
from pathlib import Path

from . import store
from .schedule import current_zone, to_local, to_utc
from . import hours as _h

GRID_MIN = 30                          # tick grid: jobs ``*/30 8-22`` (controls CHECKS close = 30)
FIRST_TICK, LAST_TICK = _h.FOLLOWUP_TICKS    # support-eligible ticks (support quiet 22:30-08:00)
REMINDER_AFTER = timedelta(minutes=60)
UNANSWERED_AFTER = timedelta(minutes=60)
TTL = timedelta(hours=12)              # = commitments.CHECKIN_TTL
LATER_DELAY = timedelta(hours=2)
SURFACE = "support"
WAITING = ("agreed", "deferred")
AWAITING_REPLY = ("sent", "reminded", "blocked")
FINAL = ("done", "dismissed", "unanswered", "stopped", "expired", "unconfirmed", "closed")

DONE_WORDS = ("done", "did it", "already done", "all done", "finished", "completed", "done already", "its done",
              "it's done", "yes done", "took care of it", "already did it", "already did", "handled", "sorted")
# Progress is NOT completion. Replies persist only a fixed-code support_state marker and observation time.
PROGRESS_WORDS = ("on track", "all good", "working on it", "in progress", "getting there", "almost there",
                  "going well", "making progress", "good so far", "still working on it")
DISMISS_WORDS = ("dismiss", "skip", "skip it", "drop it", "never mind", "nevermind", "no thanks", "leave it",
                 "stop asking", "no more", "not needed", "cancel")
BLOCKED_WORDS = ("blocked", "stuck", "i'm stuck", "im stuck", "i am stuck", "can't", "cant", "cannot",
                 "not possible", "blocked on it", "waiting on someone", "waiting")
PASS_WORDS = ("too much", "too many", "too often", "too much ruby", "undo", "undo it", "undo that")
REPLY_HINT = "Reply done, a new time (like 7pm), blocked, or dismiss."
BLOCKED_ASK = ("What's in the way? If it feels too big, try only the first 10 minutes: open it and write down the "
               "very next step. When you know more, reply to my follow-up with done or a new time (like 7pm).")
CONFIRM = {
    "done": "Great, noted. No more follow-ups on this one.",
    "dismissed": "OK, I'll drop this follow-up.",
    "blocked": BLOCKED_ASK,
    "rescheduled": "OK, I'll check back around {at}.",
    "once": "OK, I'll leave this one with you; no more follow-ups on it.",
    "already": "That follow-up is already closed.",
    "stopped": "Ruby was stopped since then, so this follow-up is cancelled.",
    "unclear": "I haven't marked it done. Reply done once it is finished, or a new time (like 7pm).",
    "progress": "Good to hear. I haven't marked it done: reply done once it is finished, or a new time (like 7pm).",
    "no_slot": "Today's check-in limits or quiet hours leave no time for another follow-up, so I won't follow up on "
               "this one.",
}


# ---------- activation ----------
#
# behavior-r1: Max support is ON exactly while the user's temporary Ruby Controls ``support_boost`` is ``active``
# (explicit preview + digest-bound commit; contract v2). Expiry, any HOLD, a STOP after ``set_at``, a v1 save or an
# override end it, and it never outlives the boost: nothing else has to be switched on. Default and saved
# ``close`` users without a boost are unchanged (no reset, no deterministic check-in, behavior status ``unknown``).
# The older, stamped ``config.json`` ``max_support.mode`` switch is kept only as an explicit operator setting:
# ``off`` vetoes Max even under a boost; ``live`` keeps the staged legacy opt-in (no expiry). Absent = no veto.

MODES = ("off", "live")


def _explicit_mode(data) -> str | None:
    from . import paths
    try:
        block = paths._read_config(Path(data)).get("max_support")
    except paths.ConfigError:
        return "off"                           # unreadable config: fail closed
    if block is None:
        return None
    if not isinstance(block, dict) or block.get("mode") not in MODES or not block.get("mode_set_by") or \
            not block.get("mode_set_at"):
        return "off"
    return block["mode"]


def load_mode(data) -> str:
    """The legacy operator switch: ``live`` only when explicitly stamped live; anything else = ``off``."""
    return "live" if _explicit_mode(data) == "live" else "off"


def set_mode(data, mode: str, *, by: str, now: datetime) -> dict:
    """The explicit, stamped operator setting (``off`` = veto; ``live`` = legacy opt-in). Not needed for Max."""
    from . import paths
    if mode not in MODES:
        raise ValueError(f"max_support mode must be one of {MODES}")
    if not str(by or "").strip() or now.tzinfo is None:
        raise ValueError("max_support mode change needs a non-empty 'by' and an aware time")
    d = Path(data)
    raw = paths._read_config(d)
    at = now.isoformat(timespec="seconds")
    raw["max_support"] = {"mode": mode, "mode_set_by": str(by).strip(), "mode_set_at": at}
    paths._write_config(d, raw)
    paths._history(d, {"at": at, "max_support_mode": mode, "by": str(by).strip()})
    return raw["max_support"]


def support_window(data, now: datetime) -> tuple[bool, datetime | None]:
    """-> (active, until). ``until`` = the boost's expiry (``None``: the legacy live switch, no expiry)."""
    mode = _explicit_mode(data)
    if mode == "off":
        return False, None
    if mode == "live":
        return True, None
    from . import controls
    try:
        eff = controls.effective(Path(data), now)
    except Exception:  # noqa: BLE001 — unreadable controls: Max stays off (fail closed)
        return False, None
    if eff.boost_active:   # one-off boost or today's daily Max window (v3): until = when that Max budget ends
        return True, eff.max_until
    return False, None


def active(data, now: datetime) -> bool:
    return support_window(data, now)[0]


def within_window(data, now: datetime, when: datetime) -> tuple[bool, datetime | None]:
    """Whether a check-back at ``when`` can still be kept: Max is active now and stays active until then."""
    on, until = support_window(data, now)
    return (on and (until is None or to_utc(when) < to_utc(until))), until


# ---------- time grid (honest next-tick bound) ----------

def fmt(at: datetime) -> str:
    """``5:45pm`` style local time (the form the user writes and the PROMISE parser reads)."""
    loc = to_local(at)
    return f"{loc.hour % 12 or 12}:{loc.minute:02d}{'am' if loc.hour < 12 else 'pm'}"


def _ceil_grid(at: datetime) -> datetime:
    loc = to_local(at).replace(second=0, microsecond=0) + (timedelta(minutes=1) if to_local(at).second or
                                                            to_local(at).microsecond else timedelta(0))
    over = loc.minute % GRID_MIN
    return loc if over == 0 else loc + timedelta(minutes=GRID_MIN - over)


def owner_quiet(data):
    """S18 repair r1: the user's configured Day Driver quiet window ``(quiet_start, quiet_end)`` (config may only
    widen 22:30-08:00), honoured by every support kind on top of the support quiet window. Unreadable / invalid
    config -> :data:`support_budget.OWNER_UNREADABLE` (fail closed: quiet)."""
    from . import support_budget as sb
    from .dayplan import driver
    try:
        c = driver.load_config(Path(data))["caps"]
        return (c["quiet_start"], c["quiet_end"])
    except Exception:  # noqa: BLE001 — an unreadable owner window never widens availability
        return sb.OWNER_UNREADABLE


def quiet_at(at: datetime, quiet) -> bool:
    """Support quiet at ``at``: the union of the support window and the user's window ``quiet`` (see
    :func:`owner_quiet`)."""
    from . import support_budget as sb
    return sb.in_support_quiet(at, quiet)


def next_tick(at: datetime, busy=(), quiet=None) -> datetime | None:
    """First tick of the */30 grid at or after ``at`` that is outside support quiet hours (22:30-08:00, plus the
    owner's window ``quiet`` when given) and not inside a known busy span (``[start, end)``, aware). Bounded walk
    (8 days); ``None`` = no such tick in that horizon."""
    spans = [(to_utc(s), to_utc(e)) for s, e in busy]
    t = _ceil_grid(at)
    for _ in range(8 * 48):
        if quiet_at(t, quiet):
            t = to_local(t) + timedelta(minutes=GRID_MIN)
            continue
        hit = next((e for s, e in spans if s <= to_utc(t) < e), None)
        if hit is None:
            return to_local(t)
        t = _ceil_grid(hit)
    return None


def _dt(v) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    return d if d.tzinfo is not None else d.replace(tzinfo=current_zone())


# ---------- small state helpers ----------

def event(conn, now: datetime, kind: str, target, reason: str) -> None:
    """Fixed-code suppression / deferral log (never text)."""
    conn.execute("INSERT INTO support_events(at, kind, target, reason) VALUES (?,?,?,?)",
                 (store.iso(now), str(kind)[:24], None if target is None else str(target)[:40], str(reason)[:40]))


def set_state(conn, key: str, value, now: datetime) -> None:
    conn.execute("INSERT INTO support_state(key, value, at) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET "
                 "value = excluded.value, at = excluded.at", (key, json.dumps(value, sort_keys=True), store.iso(now)))


def _progress(conn, f) -> bool:
    marker = get_state(conn, f"progress:f{f['id']}")
    return isinstance(marker, dict) and marker.get("reason") == "progress" and marker.get("agreed_at") == f["agreed_at"]


def get_state(conn, key: str):
    row = conn.execute("SELECT value FROM support_state WHERE key = ?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else None
    except ValueError:
        return None


def known_busy(conn, now: datetime) -> list:
    """Busy spans of the last successful calendar read (for the honest bound shown before the next tick)."""
    doc = get_state(conn, "busy")
    if not isinstance(doc, dict):
        return []
    out = []
    for s, e in doc.get("spans") or []:
        s, e = _dt(s), _dt(e)
        if s and e and e > s:
            out.append((s, e))
    return out


def _update(conn, fid: int, now: datetime, **fields) -> None:
    if fields.get("rescheduled") == 1 and fields.get("sent_at", False) is None:
        # A reschedule reuses the live row once. Keep only the original times and
        # receipt flags for Controls; never keep the old routing IDs or body.
        conn.execute("CREATE TABLE IF NOT EXISTS prior_checkins("
                     "followup_id INTEGER PRIMARY KEY, sent_at TEXT, reminded_at TEXT, "
                     "sent_ok INTEGER NOT NULL, reminded_ok INTEGER NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO prior_checkins SELECT id, sent_at, reminded_at, "
                     "message_id IS NOT NULL, reminder_message_id IS NOT NULL FROM followups "
                     "WHERE id=? AND sent_at IS NOT NULL", (fid,))
    fields["updated_at"] = store.iso(now)
    conn.execute(f"UPDATE followups SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                 (*fields.values(), fid))


def agree(conn, *, kind: str, due_at: datetime, now: datetime, ref=None, lane=None, title=None, reset_id=None,
          commitment_id=None, agreed_at: datetime | None = None) -> int:
    """Persist one agreed check-back (due on the honest grid tick the caller promised)."""
    if due_at.tzinfo is None or now.tzinfo is None:
        raise ValueError("naive datetime")
    at = store.iso(now)
    return conn.execute(
        "INSERT INTO followups(kind, commitment_id, reset_id, ref, lane, title, state, due_at, expires_at, agreed_at, "
        "updated_at) VALUES (?,?,?,?,?,?, 'agreed', ?,?,?,?)",
        (kind, commitment_id, reset_id, ref, lane, None if lane == "work" else title, store.iso(due_at),
         store.iso(to_utc(due_at) + TTL), store.iso(agreed_at or now), at)).lastrowid


def sync_commitments(conn, now: datetime) -> dict:
    """Seed / refresh follow-ups from live (not shadow) ``commitments``: an ``open`` commitment with a time owes
    exactly one check-in. A commitment closed elsewhere (completed: ``kept`` / ``done``; reached by an interrupt
    offer: ``missed``; ``expired``) closes a follow-up that has not gone out yet (no duplicate)."""
    counts = {"seeded": 0, "rescheduled": 0, "closed": 0}
    for c in conn.execute("SELECT * FROM commitments WHERE shadow = 0 AND due_at IS NOT NULL ORDER BY id").fetchall():
        f = conn.execute("SELECT * FROM followups WHERE commitment_id = ?", (c["id"],)).fetchone()
        due = _dt(c["due_at"])
        if f is None:
            if c["state"] == "open" and due is not None:
                agree(conn, kind="commitment", commitment_id=c["id"], ref=c["item_ref"], lane=c["lane"], due_at=due,
                      now=now, agreed_at=_dt(c["replied_at"]) or _dt(c["updated_at"]) or now)
                counts["seeded"] += 1
            continue
        if c["state"] == "open" and due is not None and f["due_at"] != store.iso(due) and f["state"] not in (
                "stopped",):
            _update(conn, f["id"], now, state="agreed", due_at=store.iso(due), expires_at=store.iso(to_utc(due) + TTL),
                    chat_id=None, message_id=None, sent_at=None, reminder_message_id=None, reminded_at=None,
                    rescheduled=f["rescheduled"] + 1)
            counts["rescheduled"] += 1
        elif c["state"] != "open" and f["state"] in WAITING and f["sent_at"] is None and f["replied_at"] is None:
            # closed elsewhere before Ruby's own follow-up ever went out (after that, the follow-up owns its cycle)
            _update(conn, f["id"], now, state="closed", closed_at=store.iso(now), last_reason=f"commitment_{c['state']}",
                    last_reason_at=store.iso(now))
            counts["closed"] += 1
    return counts


def _stopped(data, agreed_at) -> bool:
    from . import phone
    try:
        return phone.before_stop(Path(data), agreed_at)
    except Exception:  # noqa: BLE001 — an unreadable STOP marker: fail closed
        return True


# ---------- sending (shared by check-ins and the reset) ----------

def send_support(conn, *, data, cfg, transport, text: str, kind: str, ref, now: datetime, item: dict | None,
                 records: list, label: str, reply_at=None, channel_binding=None) -> dict:
    """One support text through every existing gate: live (pilot, no HOLD), the unchanged validator, credentials,
    ``caps.global_claim`` (kind ``reset`` / ``checkin`` / ``conversation``, on the profile's channel: one shared
    budget), then one send. iMessage (imsg binding): the send is journaled under ``support:<kind>:<ref>``, a HOLD that
    appears after the claim stops it and its fallback, an ambiguous result stays ``unconfirmed`` (never re-sent), a
    non-iMessage (SMS) row trips the ``wrong_recipient`` stop, and only the explicit Telegram fallback after definitive
    no-send evidence binds the reply to the Telegram chat it really went to.
    #38: ``channel_binding`` (or the run's scoped host route) is the route; a WORK item's text goes through the route
    that may carry it, with the exact grant read again after the claim. The profile's own iMessage: as before.
    -> {outcome: sent | unconfirmed | refused | suppressed, reason, chat_id, message_id}."""
    import uuid
    from . import caps, paths, safety, sender, validate, work_channels
    from .dayplan import driver
    if not driver.live_ok(data, cfg):
        return {"outcome": "suppressed", "reason": "held" if paths.hold_path(Path(data)).exists() else "not_live"}
    ok = validate.validate(text, kind="offer", item=item or {"lane": "personal", "source": SURFACE}, records=records,
                           lane_label=label).ok
    if not ok or len(text) > sender.MAX_TEXT - 16 or "\r" in text:
        return {"outcome": "refused", "reason": "validator"}
    carry = work_channels.carry(data, conn=conn, route=channel_binding, transport=transport)
    try:
        creds = (work_channels.route_credentials(carry.route) if carry.only_route
                 else sender.load_credentials(paths.profile_home(Path(data))))
    except sender.CredentialsError:
        return {"outcome": "refused", "reason": "no_credentials"}
    channel = ("imessage" if creds.channel == "imessage" else "telegram") if not carry.only_route else creds.channel
    why = caps.global_claim(conn, now, surface=SURFACE, kind=kind, ref=ref, reply_at=reply_at,
                            channel=channel if channel in ("imessage", "telegram") else None)
    if why is not None:
        return {"outcome": "suppressed", "reason": why}
    work = (item or {}).get("lane") == "work"     # R6 r2, owner decision 3: a WORK item's follow-up -> iMessage only
    via = carry.via(work, local_only=bool((item or {}).get("local_only")))
    if via is not None:
        res = sender.send_on_route(via, text, transport or sender.urllib_transport, work=work,
                                   local_only=bool((item or {}).get("local_only")), now=now, data=Path(data),
                                   ref=f"support:{kind}:{uuid.uuid4().hex}"[:80], conn=conn)   # one attempt
    elif channel == "imessage":
        res = sender.send_text(creds, text, transport or sender.urllib_transport, now=now, data=Path(data),
                               ref=f"support:{kind}:{ref}", conn=conn,   # refused_service stops inside send_text
                               imessage_only=work)
    else:
        res = sender.send_text(creds, text, transport or sender.urllib_transport, imessage_only=work,
                               data=Path(data), conn=conn, now=now)
    if res.state == "held":                    # known not sent: budget slot given back
        caps.release_unsent(conn, surface=SURFACE, ref=ref, now=now)
        return {"outcome": "refused", "reason": res.reason or sender.HELD_WORK, "chat_id": None, "message_id": None}
    if res.confirmed:
        chat = res.chat_id if channel == "imessage" and res.transport == "telegram" else creds.chat_id
        return {"outcome": "sent", "reason": None, "chat_id": str(chat), "message_id": str(res.message_id)}
    return {"outcome": "unconfirmed", "reason": str(res.reason or "unknown")[:40], "chat_id": str(creds.chat_id),
            "message_id": None}


def _follow(conn, now: datetime) -> dict:
    """The saved Ruby Controls follow-through preferences (defaults when unreadable)."""
    from . import controls
    try:
        eff, _ = controls.for_conn(conn, now)
        return dict(eff.follow_through) if eff is not None else dict(controls.FOLLOW_DEFAULTS)
    except Exception:  # noqa: BLE001
        return dict(controls.FOLLOW_DEFAULTS)


def reminder_after(conn, now: datetime) -> timedelta:
    """Controls v4 (P1.5): the user's reminder delay (``follow_through.timings.reminder_after_min``); v1-v3: 60 min."""
    m = ((_follow(conn, now) or {}).get("timings") or {}).get("reminder_after_min")
    return timedelta(minutes=m) if type(m) is int else REMINDER_AFTER


def _record_of(records: list, ref):
    return next((r for r in records if isinstance(r, dict) and r.get("ref") == ref), None)


def _pointer(f) -> bool:
    return f["lane"] == "work"


def checkin_texts(f, record: dict | None, *, reminder: bool, label: str, outcome_line: str | None = None) -> list:
    """Candidate wordings, most specific first (the caller sends the first the validator accepts). Fixed,
    non-judgemental vocabulary: no inference from silence, no claim of anything Ruby did not verify."""
    if _pointer(f):
        return [f"A {label} item needs you now — check {label} tasks."]
    title = (record or {}).get("title") or f["title"]
    names = [title, "your to-do"] if title else ["your to-do"]
    out = []
    for name in names:
        if reminder:
            out.append(f"One more follow-up on {name}, then I'll leave it. {REPLY_HINT}")
        elif f["kind"] == "reset":
            lead = f"{outcome_line} " if outcome_line else ""
            out.append(f"Follow-up on today's reset: {lead}How is {name} going? Reply done once it is finished, "
                       f"a new time (like 7pm), blocked, or dismiss.")
        else:
            out.append(f"Follow-up: {name}, you planned it for {fmt(_dt(f['due_at']))}. How did it go? {REPLY_HINT}")
    return out


def _owed_checkin_happened(conn, f, now: datetime) -> None:
    """The owed check-in happened (Ruby's own, or the Day Driver's question about the same task): the judge's
    commitment candidate must not repeat it."""
    if not f["commitment_id"]:
        return
    c = conn.execute("SELECT candidate_id FROM commitments WHERE id = ?", (f["commitment_id"],)).fetchone()
    conn.execute("UPDATE commitments SET state = 'missed', updated_at = ? WHERE id = ? AND state = 'open'",
                 (store.iso(now), f["commitment_id"]))
    if c is not None and c["candidate_id"]:
        conn.execute("UPDATE candidates SET status = 'done' WHERE id = ? AND status = 'open'", (c["candidate_id"],))


def _item(f, record) -> dict:
    if record is not None:
        return record
    return {"lane": f["lane"] or "personal", "source": SURFACE}


# ---------- the tick step ----------

def step(conn, *, data, cfg, snap: dict | None, now: datetime, transport, label: str) -> dict:
    """Due follow-ups and their single reminder on this tick. Never raises past the caller's guard."""
    counts = {"sent": 0, "reminders": 0, "deferred": 0, "expired": 0, "stopped": 0, "unanswered": 0, "closed": 0,
              "unconfirmed": 0}
    sync_commitments(conn, now)
    records = [r for r in (snap or {}).get("records") or [] if isinstance(r, dict)]
    cov = {c.get("source"): bool(c.get("ok")) for c in (snap or {}).get("coverage") or [] if isinstance(c, dict)}
    cal_ok, todo_ok = cov.get("calendar") is True, cov.get("todoist") is True
    from .dayplan import driver
    busy = [(b.start, b.end) for b in driver.busy_events(records)] if cal_ok else None
    if busy is not None:
        set_state(conn, "busy", {"date": to_local(now).date().isoformat(),
                                 "spans": [[store.iso(s), store.iso(e)] for s, e in busy]}, now)
    busy_now = None if busy is None else any(to_utc(s) <= to_utc(now) < to_utc(e) for s, e in busy)
    present = {r.get("ref") for r in records if r.get("source") == "todoist"} if todo_ok else None
    from . import snapshot as _snapshot     # only the Todoist reader that ran vouches for its refs (reader switch)
    gone_prefixes = tuple(p + ":" for p in sorted(_snapshot.ok_ref_prefixes((snap or {}).get("coverage")) &
                                                  set(_snapshot.TODOIST_REF_PREFIXES)))
    quiet = owner_quiet(data)
    sent_this_tick = False

    def gate(f, kind) -> str | None:
        if quiet_at(now, quiet):        # S18 repair r1: support quiet UNION the user's Day Driver quiet hours
            return "quiet"
        if busy_now is None:
            return "busy_unknown"
        if busy_now:
            return "busy"
        if sent_this_tick:
            return "one_per_tick"
        return None

    def defer(f, reason, kind) -> None:
        _update(conn, f["id"], now, state="deferred" if f["state"] in WAITING else f["state"], last_reason=reason,
                last_reason_at=store.iso(now))
        event(conn, now, kind, f"f{f['id']}", reason)
        counts["deferred"] += 1

    # 1) first sends (the promise) before reminders
    for f in conn.execute("SELECT * FROM followups WHERE state IN ('agreed','deferred') ORDER BY due_at, id").fetchall():
        if _stopped(data, f["agreed_at"]):
            _update(conn, f["id"], now, state="stopped", closed_at=store.iso(now), last_reason="stop",
                    last_reason_at=store.iso(now))
            event(conn, now, "checkin", f"f{f['id']}", "stopped")
            counts["stopped"] += 1
            continue
        due = _dt(f["due_at"])
        if to_utc(now) >= to_utc(_dt(f["expires_at"])):
            _update(conn, f["id"], now, state="expired", closed_at=store.iso(now), last_reason="ttl",
                    last_reason_at=store.iso(now))
            event(conn, now, "checkin", f"f{f['id']}", "expired")
            counts["expired"] += 1
            continue
        owner = yields_to(conn, f, now)
        if owner == "handling_later":    # tick focus: wait while the "later" marker is active; ask after it ends
            continue
        if owner is not None:            # behavior-r2: another question already owns this logical check
            _update(conn, f["id"], now, state="closed", closed_at=store.iso(now), last_reason=owner,
                    last_reason_at=store.iso(now))
            event(conn, now, "checkin", f"f{f['id']}", owner)
            if owner == "dayplan_asked":
                _owed_checkin_happened(conn, f, now)
            counts["closed"] += 1
            continue
        if to_utc(now) < to_utc(due):
            continue
        if present is not None and f["ref"] and str(f["ref"]).startswith(gone_prefixes) and f["ref"] not in present:
            # completed / removed in a source that reported ok: close silently (never "done" from a failed source)
            _update(conn, f["id"], now, state="closed", closed_at=store.iso(now), last_reason="gone",
                    last_reason_at=store.iso(now))
            counts["closed"] += 1
            continue
        why = gate(f, "checkin")
        if why:
            defer(f, why, "checkin")
            continue
        rec = _record_of(records, f["ref"])
        outcome = None
        if f["kind"] == "reset" and f["reset_id"]:
            from . import backlog
            outcome = backlog.outcome_line(conn, f["reset_id"])
        got = None
        for text in checkin_texts(f, rec, reminder=False, label=label, outcome_line=outcome):
            got = send_support(conn, data=data, cfg=cfg, transport=transport, text=text, kind="checkin",
                               ref=f"f{f['id']}", now=now, item=_item(f, rec), records=records, label=label)
            if got["outcome"] != "refused" or got["reason"] != "validator":
                break
        if got["outcome"] in ("sent", "unconfirmed"):
            sent_this_tick = True
            state = "sent" if got["outcome"] == "sent" else "unconfirmed"
            _update(conn, f["id"], now, state=state, chat_id=got.get("chat_id"), message_id=got.get("message_id"),
                    sent_at=store.iso(now), title=None if _pointer(f) else ((rec or {}).get("title") or f["title"]),
                    last_reason=None if state == "sent" else f"send_{got['reason']}"[:40],
                    closed_at=None if state == "sent" else store.iso(now))
            counts["sent" if state == "sent" else "unconfirmed"] += 1
            if state == "unconfirmed":
                event(conn, now, "checkin", f"f{f['id']}", "send_unconfirmed")
            _owed_checkin_happened(conn, f, now)
        else:
            defer(f, got["reason"] or got["outcome"], "checkin")

    # 2) the single reminder, then silence
    for f in conn.execute("SELECT * FROM followups WHERE state IN ('sent','reminded') ORDER BY id").fetchall():
        if _stopped(data, f["agreed_at"]):
            _update(conn, f["id"], now, state="stopped", closed_at=store.iso(now), last_reason="stop",
                    last_reason_at=store.iso(now))
            counts["stopped"] += 1
            continue
        if f["state"] == "reminded":
            if to_utc(now) - to_utc(_dt(f["reminded_at"])) >= UNANSWERED_AFTER:
                _update(conn, f["id"], now, state="closed" if _progress(conn, f) else "unanswered", closed_at=store.iso(now), last_reason="progress" if _progress(conn, f) else "no_reply",
                        last_reason_at=store.iso(now))
                counts["closed" if _progress(conn, f) else "unanswered"] += 1
            continue
        if to_utc(now) - to_utc(_dt(f["sent_at"])) < reminder_after(conn, now):
            continue
        if not _follow(conn, now).get("no_reply_followup", True):
            # Ruby Controls "no follow-ups": the user asked for no repeat of an unanswered text -> no reminder
            _update(conn, f["id"], now, state="closed" if _progress(conn, f) else "unanswered", closed_at=store.iso(now), last_reason="progress" if _progress(conn, f) else "controls_no_followup",
                    last_reason_at=store.iso(now))
            event(conn, now, "reminder", f"f{f['id']}", "controls_no_followup")
            counts["closed" if _progress(conn, f) else "unanswered"] += 1
            continue
        if to_utc(now) >= to_utc(_dt(f["expires_at"])):
            _update(conn, f["id"], now, state="closed" if _progress(conn, f) else "unanswered", closed_at=store.iso(now),
                    last_reason="progress" if _progress(conn, f) else "ttl",
                    last_reason_at=store.iso(now))
            counts["closed" if _progress(conn, f) else "unanswered"] += 1
            continue
        if present is not None and f["ref"] and str(f["ref"]).startswith(gone_prefixes) and f["ref"] not in present:
            _update(conn, f["id"], now, state="closed", closed_at=store.iso(now), last_reason="gone",
                    last_reason_at=store.iso(now))
            counts["closed"] += 1
            continue
        why = gate(f, "reminder")
        if why:
            event(conn, now, "reminder", f"f{f['id']}", why)
            counts["deferred"] += 1
            continue
        rec = _record_of(records, f["ref"])
        got = None
        for text in checkin_texts(f, rec, reminder=True, label=label):
            got = send_support(conn, data=data, cfg=cfg, transport=transport, text=text, kind="checkin",
                               ref=f"f{f['id']}r", now=now, item=_item(f, rec), records=records, label=label)
            if got["outcome"] != "refused" or got["reason"] != "validator":
                break
        if got["outcome"] == "sent":
            sent_this_tick = True
            _update(conn, f["id"], now, state="reminded", reminder_message_id=got["message_id"],
                    reminded_at=store.iso(now))
            counts["reminders"] += 1
        elif got["outcome"] == "unconfirmed":
            # an ambiguous reminder is not proof of silence either: stop here, visibly, without a second attempt
            sent_this_tick = True
            _update(conn, f["id"], now, state="unconfirmed", reminded_at=store.iso(now), closed_at=store.iso(now),
                    last_reason=f"send_{got['reason']}"[:40], last_reason_at=store.iso(now))
            event(conn, now, "reminder", f"f{f['id']}", "send_unconfirmed")
            counts["unconfirmed"] += 1
        else:
            event(conn, now, "reminder", f"f{f['id']}", got["reason"] or got["outcome"])
            counts["deferred"] += 1
    return counts


# ---------- replies ----------

def _norm(text) -> str:
    t = " ".join(str(text or "").lower().replace("’", "'").split())
    return t.strip(" .!?…")


# S18 repair r1: completion is recorded only from an explicit completed reply. A reply that merely mentions
# completion (future intent "done by 7pm" / "I'll get it done later", negation "not done yet", a question "done?",
# a quotation "\"done\"", hedges "almost done") is ``unclear``: nothing changes and the user is asked to clarify.
_COMPLETION = re.compile(r"\b(done|did it|finish\w*|complet\w*|handled|sorted|took care)\b")
_COURTESY_TAIL = ("thanks", "thank you", "thx", "ty", "already", "just now")
_QUOTES = ('"', "\u201c", "\u201d", "\u2018", "`")


def _quoted(raw: str) -> bool:
    """A quotation mark, or a single quote that is not an in-word apostrophe (``it's`` is fine, ``'done'`` is not)."""
    t = str(raw or "").replace("\u2019", "'")
    if any(q in t for q in _QUOTES):
        return True
    return any(c == "'" and not (0 < i < len(t) - 1 and t[i - 1].isalpha() and t[i + 1].isalpha())
               for i, c in enumerate(t))


def _phrase_in(t: str, vocab) -> bool:
    """``t`` (normalized) is exactly a phrase of ``vocab``, optionally followed by a courtesy word."""
    words = " ".join(re.sub(r"[.,;:!]+", " ", t).split())
    return words in vocab or any(words.endswith(" " + tail) and words[: -len(tail) - 1] in vocab
                                 for tail in _COURTESY_TAIL)


def _explicit_done(t: str) -> bool:
    """``t`` (normalized) is exactly a completed phrase, optionally followed by a courtesy word (``done, thanks``)."""
    words = " ".join(re.sub(r"[.,;:!]+", " ", t).split())
    if words in DONE_WORDS:
        return True
    for tail in _COURTESY_TAIL:
        if words.endswith(" " + tail) and words[: -len(tail) - 1] in DONE_WORDS:
            return True
    return False


def classify(text, now: datetime) -> tuple[str, datetime | None]:
    """-> (done | progress | unclear | dismiss | blocked | later | time | pass | unknown, due). Closed vocabulary;
    no model. ``done`` only for an explicit completed reply; a progress report (``on track``) is ``progress`` and any
    other mention of completion is ``unclear`` (neither is ever done)."""
    from . import commitments
    t = _norm(text)
    if not t or t in PASS_WORDS:
        return "pass", None
    if "?" not in str(text) and not _quoted(text) and _explicit_done(t):
        return "done", None
    if _COMPLETION.search(re.sub(r"[^a-z' ]+", " ", t)) or "?" in str(text) and _explicit_done(t):
        return "unclear", None
    if _phrase_in(t, PROGRESS_WORDS):
        return "progress", None
    if t in DISMISS_WORDS:
        return "dismiss", None
    if t in BLOCKED_WORDS or t.startswith(("blocked", "stuck", "i'm stuck", "waiting on")):
        return "blocked", None
    kind, due = commitments.classify(t, now)
    if kind in ("later", "time"):
        return kind, due
    return "unknown", None


def on_reply(conn, *, chat_id, message_id, text, now: datetime, source: dict | None, data=None) -> dict | None:
    """A reply to one of Ruby's follow-up messages (the check-in or its reminder, matched by chat + message id).
    ``None`` = not a follow-up message (or a word for ``feedback``). Identity: the caller's home-chat / user rule plus
    an authenticated ``source`` (the reply's sender on the allowed list)."""
    if chat_id is None or message_id is None:
        return None
    f = conn.execute("SELECT * FROM followups WHERE chat_id = ? AND (message_id = ? OR reminder_message_id = ?) "
                     "ORDER BY id DESC LIMIT 1", (str(chat_id), str(message_id), str(message_id))).fetchone()
    if f is None:
        return None
    kind, due = classify(text, now)
    if kind == "pass":
        return None
    out = {"target": "followup", "followup": f["id"], "state": f["state"]}
    if source is None:
        return {**out, "reason": "not_authorized"}
    data = Path(data) if data is not None else _data_of(conn)
    if f["state"] == "stopped" or _stopped(data, f["agreed_at"]):
        if f["state"] != "stopped":
            _update(conn, f["id"], now, state="stopped", closed_at=store.iso(now), last_reason="stop",
                    last_reason_at=store.iso(now))
        return {**out, "state": "stopped", "reason": "stopped", "confirm": CONFIRM["stopped"]}
    if f["state"] in ("done", "dismissed", "expired", "closed", "stopped"):
        return {**out, "reason": "already", "confirm": CONFIRM["already"]}
    if kind == "unknown":
        return {**out, "reason": "unrecognised", "confirm": REPLY_HINT}
    if kind == "progress":
        # Fixed-code outcome only; no raw reply, completion, new promise, or extra reminder.
        # First observation per agreement is idempotent across connection reopen / replay.
        if not _progress(conn, f):
            set_state(conn, f"progress:f{f['id']}", {"reason": "progress", "agreed_at": f["agreed_at"]}, now)
        if f["state"] == "unanswered":
            # A late recognized reply corrects silence attribution, never reopens a send cycle.
            _update(conn, f["id"], now, state="closed", last_reason="progress", last_reason_at=store.iso(now))
            out["state"] = "closed"
        return {**out, "reason": kind, "confirm": CONFIRM[kind]}
    if kind == "unclear":
        return {**out, "reason": kind, "confirm": CONFIRM[kind]}
    at = store.iso(now)
    reply = None if f["lane"] == "work" else " ".join(str(text).split())[:40]
    if kind == "done":
        _update(conn, f["id"], now, state="done", reply=reply, replied_at=at, closed_at=at)
        if f["commitment_id"]:
            conn.execute("UPDATE commitments SET state = 'done', replied_at = ?, closed_at = ?, updated_at = ? "
                         "WHERE id = ? AND state NOT IN ('kept','done')", (at, at, at, f["commitment_id"]))
        mark_local_done(conn, f, now)
        return {**out, "state": "done", "confirm": CONFIRM["done"]}
    if kind == "dismiss":
        _update(conn, f["id"], now, state="dismissed", reply=reply, replied_at=at, closed_at=at)
        return {**out, "state": "dismissed", "confirm": CONFIRM["dismissed"]}
    if kind == "blocked":
        if f["state"] == "blocked":
            return {**out, "reason": "already"}          # one fixed ask only
        _update(conn, f["id"], now, state="blocked", reply=reply, replied_at=at)
        return {**out, "state": "blocked", "confirm": CONFIRM["blocked"]}
    # later / a new time: rescheduled ONCE
    if f["rescheduled"] >= 1:
        _update(conn, f["id"], now, state="closed", reply=reply, replied_at=at, closed_at=at, last_reason="once",
                last_reason_at=at)
        return {**out, "state": "closed", "reason": "once", "confirm": CONFIRM["once"]}
    want = due if kind == "time" else to_local(now) + LATER_DELAY
    when = promise_tick(conn, data, now, want, exclude=f["id"])
    if when is None:                   # never promise a check-back the real scheduler would not send
        code, confirm = no_promise(conn, data, now, want)
        _update(conn, f["id"], now, state="closed", reply=reply, replied_at=at, closed_at=at, last_reason=code,
                last_reason_at=at)
        return {**out, "state": "closed", "reason": code, "confirm": confirm}
    _update(conn, f["id"], now, state="agreed", due_at=store.iso(when), expires_at=store.iso(to_utc(when) + TTL),
            rescheduled=f["rescheduled"] + 1, reply=reply, replied_at=at, chat_id=None, message_id=None,
            sent_at=None, reminder_message_id=None, reminded_at=None, agreed_at=at)
    return {**out, "state": "agreed", "due_at": store.iso(when), "confirm": CONFIRM["rescheduled"].format(at=fmt(when))}


def off_confirm(until: datetime | None) -> str:
    if until is not None:
        return f"Max support ends at {fmt(until)}, so I won't follow up on this one."
    return "Max support is off, so I won't follow up on this one."


# ---------- one question per logical check (Day Driver end-check of a block the reset moved) ----------

def owns_block_check(conn, block, now: datetime) -> int | None:
    """The follow-up that owns the "is it done?" question for ``block`` (a ``day_blocks`` row), else ``None``.

    Logical check identity = (task ref, local day): one question per task per day from the support side and the
    Day Driver together. A follow-up owns the block's end check when
    - it is the reset's agreed check-back for this exact moved ``block_id`` (the requested ``calendar_block``
      option), or
    - it already asked about the same task today (sent, reminded, answered, unanswered, or ``unconfirmed`` after an
      ambiguous send: a second question is never sent), or
    - it is due now while Max support is on (it asks in this tick).
    Durable (store rows only), restart-safe. A reset check-back that has not gone out while Max is off yields to the
    Day Driver and is closed, so the two can never both ask."""
    day = to_local(now).date()
    rows = conn.execute("SELECT f.*, r.options AS r_options, r.requests AS r_requests FROM followups f LEFT JOIN "
                        "support_resets r ON r.id = f.reset_id WHERE f.ref = ? ORDER BY f.id DESC",
                        (block["ref"],)).fetchall()
    on = None
    for row in rows:
        if row["state"] in ("expired", "closed", "stopped"):
            continue
        linked = False
        if row["kind"] == "reset":
            try:
                reqs = json.loads(row["r_requests"] or "{}")
                opts = json.loads(row["r_options"] or "[]")
            except ValueError:
                reqs, opts = {}, []
            linked = any(isinstance(o, dict) and o.get("kind") == "calendar_block" and o.get("option_id") in reqs
                         and (o.get("precondition") or {}).get("block_id") == block["block_id"] for o in opts)
        if row["state"] in WAITING:
            if on is None:
                on = active(_data_of(conn), now)
            if linked and not on:
                _update(conn, row["id"], now, state="closed", closed_at=store.iso(now), last_reason="dayplan_check",
                        last_reason_at=store.iso(now))
                continue
            if on and (linked or to_utc(_dt(row["due_at"])) <= to_utc(now)):
                return row["id"]
            continue
        sent = _dt(row["sent_at"])
        if linked or (sent is not None and to_local(sent).date() == day):
            return row["id"]
    return None


# ---------- behavior-r2: the reverse order, leave-alone and the local done ----------
#
# One logical check = (task ref, local day), in BOTH orders: whoever asks first owns it. A follow-up yields when the
# Day Driver already asked about the same task today AFTER the follow-up was agreed (a check agreed later, e.g. the
# user's new time, or another day is a separate legitimate event and still goes out). A reset check-back that
# reports requested actions never yields (its outcome must be reported; the Day Driver yields to it instead). After
# the user said done / dismiss / "leave it" (once), or after the single reminder promised "then I'll leave it",
# nothing more is sent about that task that day: no follow-up, no Day Driver nudge or end check.

ASKED = ("sent", "unconfirmed", "send_claimed")      # an ambiguous send may have arrived: it counts as asked


def driver_asked(conn, ref, now: datetime, since) -> bool:
    if not ref:
        return False
    day = to_local(now).date().isoformat()
    return conn.execute("SELECT 1 FROM day_events WHERE kind = 'ping' AND ref = ? AND local_date = ? AND ping_kind IN "
                        "('end_check','ask_shape') AND outcome IN (?,?,?) AND at >= ? LIMIT 1",
                        (ref, day, *ASKED, store.iso(_dt(since) if isinstance(since, str) else since))
                        ).fetchone() is not None


def _today(at, now: datetime) -> bool:
    d = _dt(at)
    return d is not None and to_local(d).date() == to_local(now).date()


def leave_alone(conn, ref, now: datetime) -> tuple[str, str] | None:
    """-> (reason, at) when Ruby promised / was told to leave ``ref`` alone today, else ``None``."""
    if not ref:
        return None
    try:  # tick focus: the user told Ruby they are handling it (``ruby.handling``; only ever adds suppression)
        from . import handling
        mk = handling.active_for(conn, [ref], now)
    except Exception:  # noqa: BLE001
        mk = None
    if mk is not None:  # "later": the user will do it later -> a waiting follow-up waits, it is not closed (yields_to)
        return ("handling_later" if mk.get("state") == "later" else "handling"), mk["set_at"]
    for f in conn.execute("SELECT * FROM followups WHERE ref = ? ORDER BY id DESC", (ref,)).fetchall():
        if f["state"] == "done" and _today(f["replied_at"], now):
            return "followup_done", f["replied_at"]
        if f["state"] == "dismissed" and _today(f["replied_at"], now):
            return "followup_dismissed", f["replied_at"]
        if f["state"] == "closed" and f["last_reason"] == "once" and _today(f["replied_at"], now):
            return "followup_left", f["replied_at"]
        if f["state"] in ("reminded", "unanswered", "unconfirmed") and f["reminded_at"] and \
                _today(f["reminded_at"], now):
            return "followup_left", f["reminded_at"]
    return None


def yields_to(conn, f, now: datetime) -> str | None:
    """Why the waiting follow-up ``f`` must not ask (closed with that reason), else ``None``."""
    if f["kind"] == "reset" and f["reset_id"]:
        r = conn.execute("SELECT requests FROM support_resets WHERE id = ?", (f["reset_id"],)).fetchone()
        if r is not None and r["requests"]:
            return None                  # it reports what Ruby requested: the Day Driver yields to it instead
    left = leave_alone(conn, f["ref"], now)
    if left is not None and to_utc(_dt(left[1])) >= to_utc(_dt(f["agreed_at"])):
        return left[0]
    if driver_asked(conn, f["ref"], now, f["agreed_at"]):
        return "dayplan_asked"
    return None


def mark_local_done(conn, f, now: datetime) -> list:
    """An authenticated follow-up ``done`` marks the corresponding LOCAL Day Driver block done: today's block of the
    same task (for a reset check-back only the block the reset moved). No request, no calendar or Todoist write."""
    day = to_local(now).date().isoformat()
    if not f["ref"]:
        return []
    rows = conn.execute("SELECT block_id FROM day_blocks WHERE ref = ? AND local_date = ? AND state IN ('planned','left')",
                        (f["ref"], day)).fetchall()
    ids = [b["block_id"] for b in rows]
    if f["kind"] == "reset":
        r = conn.execute("SELECT options, requests FROM support_resets WHERE id = ?", (f["reset_id"],)).fetchone()
        try:
            reqs = json.loads((r["requests"] if r else None) or "{}")
            opts = json.loads((r["options"] if r else None) or "[]")
        except ValueError:
            reqs, opts = {}, []
        moved = {(o.get("precondition") or {}).get("block_id") for o in opts
                 if isinstance(o, dict) and o.get("kind") == "calendar_block" and o.get("option_id") in reqs}
        ids = [i for i in ids if i in moved]
    at = store.iso(now)
    for bid in ids:
        conn.execute("UPDATE day_blocks SET state = 'done', done_at = ?, checked_at = NULL, check_event_id = NULL, "
                     "check_kind = NULL, updated_at = ? WHERE block_id = ? AND state IN ('planned','left')",
                     (at, at, bid))
        event(conn, now, "done", f"f{f['id']}", "local_block_done")
    return ids


def park(conn, now: datetime, reason: str = "max_off") -> int:
    """Max support is off (boost expired / held / stopped / vetoed): waiting follow-ups become visibly ``deferred``
    with ``reason`` (resumed if a new boost starts within their TTL); a sent one waiting for its reminder records the
    reason too. Logged once per follow-up, never a text."""
    n = 0
    for f in conn.execute("SELECT id, state, last_reason FROM followups WHERE state IN ('agreed','deferred','sent')"):
        if f["last_reason"] == reason:
            continue
        _update(conn, f["id"], now, state="deferred" if f["state"] in WAITING else f["state"], last_reason=reason,
                last_reason_at=store.iso(now))
        event(conn, now, "checkin" if f["state"] in WAITING else "reminder", f"f{f['id']}", reason)
        n += 1
    return n


def _data_of(conn) -> Path:
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row["file"] if hasattr(row, "keys") else row[2]).parent


# ---------- truthful status (ruby-controls-behavior/v1 provider) ----------
#
# S18 repair r1: one read-only forecast of what the real :func:`step` would send, used by the status view AND by every
# promise Ruby makes ("I'll check back around ..."). It walks the */30 tick grid from now to the end of Max support
# (the boost expiry; 8 days for the legacy operator switch) applying the same rules as the scheduler, in its order:
# TTL, quiet (support UNION owner), known busy spans, Controls DND / busy, first sends before reminders and one
# support text per tick, the ``checkin`` sub-cap, the global day / hour caps. It counts real ``send_ledger`` rows plus
# its own simulated sends and writes nothing (no budget is reserved). A promise it cannot place is shown ``deferred``
# with no time; the next check-in is then ``unknown``, never a time outside known eligibility. Other surfaces that
# may still spend the shared budget later cannot be known in advance: a shown time assumes they do not.

def forecast(conn, data, now: datetime, *, extra_due: datetime | None = None, exclude=None) -> dict | None:
    """-> {"until", "sends": {followup id: tick | None}, "extra": tick | None}; ``None`` while Max is off."""
    on, until = support_window(data, now)
    if not on:
        return None
    from . import caps, controls
    from . import support_budget as sb
    quiet = owner_quiet(data)
    spans = [(to_utc(s), to_utc(e)) for s, e in known_busy(conn, now)]
    reminders_on = _follow(conn, now).get("no_reply_followup", True)
    first, rem = [], []
    for f in conn.execute("SELECT * FROM followups WHERE state IN ('agreed','deferred','sent') ORDER BY due_at, id"):
        if f["id"] == exclude or to_utc(now) >= to_utc(_dt(f["expires_at"])) or _stopped(data, f["agreed_at"]):
            continue
        if f["state"] == "sent":
            if reminders_on:
                rem.append((f["id"], to_utc(_dt(f["sent_at"]) + reminder_after(conn, now)), to_utc(_dt(f["expires_at"]))))
        else:
            first.append((f["id"], to_utc(_dt(f["due_at"])), to_utc(_dt(f["expires_at"]))))
    sends = {k: None for k, _, _ in first + rem}
    if extra_due is not None:
        first.append(("extra", to_utc(extra_due), to_utc(extra_due) + TTL))
        first.sort(key=lambda e: e[1])                 # stable: an equal due keeps the stored rows first
        sends["extra"] = None
    horizon = to_utc(until) if until is not None else to_utc(now) + timedelta(days=8)
    _, busy_until = controls.for_conn(conn, now)
    known = caps._iso(now)                             # sends recorded up to now (nothing is reserved)
    sim: list = []
    tick = to_utc(_ceil_grid(now))
    step_ = timedelta(minutes=GRID_MIN)
    while tick < horizon and (first or rem):
        first = [e for e in first if tick < e[2]]
        rem = [e for e in rem if tick < e[2]]
        cand = next((e for e in first if e[1] <= tick), None) or next((e for e in rem if e[1] <= tick), None)
        if cand is None or quiet_at(tick, quiet) or any(s <= tick < e for s, e in spans):
            tick += step_
            continue
        eff = controls.effective(Path(data), tick)
        if eff.dnd_active or (eff.busy_suppression and busy_until is not None and tick < to_utc(busy_until)):
            tick += step_
            continue
        day = to_local(tick).date().isoformat()
        on_day = [x for x in sim if to_local(x).date().isoformat() == day]
        today, params = store.on_day(tick)
        n_ck = conn.execute(f"SELECT count(*) FROM send_ledger WHERE {today} AND kind = 'checkin' AND "
                            "counted = 1 AND at <= ?", (*params, known)).fetchone()[0] + len(on_day)
        n_day = conn.execute(f"SELECT count(*) FROM send_ledger WHERE {today} AND counted = 1 AND at <= ?",
                             (*params, known)).fetchone()[0] + len(on_day)
        u = caps.global_used(conn, tick)               # the caps in force at that tick (boost until expiry)
        if n_ck >= sb.KIND_LIMITS["checkin"]["day"] or n_day >= u["day_cap"]:
            nxt = datetime.combine(to_local(tick).date() + timedelta(days=1), time(0, 0), tzinfo=current_zone())
            tick = to_utc(nxt)                         # nothing more today (a boost never spans midnight)
            continue
        n_hour = conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1 AND at > ? AND at <= ?",
                              (caps._iso(tick - caps.HOUR), min(caps._iso(tick), known))).fetchone()[0]
        if n_hour + sum(1 for x in sim if tick - caps.HOUR < x <= tick) >= u["hour_cap"]:
            tick += step_
            continue
        sends[cand[0]] = to_local(tick)
        sim.append(tick)
        (first if cand in first else rem).remove(cand)
        tick += step_
    return {"until": until, "sends": sends, "extra": sends.get("extra")}


def promise_tick(conn, data, now: datetime, want: datetime, *, exclude=None) -> datetime | None:
    """The tick the real scheduler would send a check-back agreed now for ``want`` (stored with that tick as its due
    time: fixed point, so the promise, the status view and the send agree). ``None`` = it would not be sent."""
    due = want
    for _ in range(12):
        fc = forecast(conn, data, now, extra_due=due, exclude=exclude)
        when = None if fc is None else fc["extra"]
        if when is None or to_utc(when) == to_utc(due):
            return when
        due = when
    return None


def no_promise(conn, data, now: datetime, want: datetime) -> tuple[str, str]:
    """-> (code, confirm) when :func:`promise_tick` found no tick: Max ends first, or limits / quiet leave none."""
    on, until = support_window(data, now)
    t0 = next_tick(want, known_busy(conn, now), owner_quiet(data)) if on else None
    if not on or (t0 is not None and until is not None and to_utc(t0) >= to_utc(until)):
        return "max_off", off_confirm(until)
    return "no_slot", CONFIRM["no_slot"]


def status_view(conn, data, now: datetime) -> dict:
    """The frozen behavior view (``support_budget.normalize_behavior``): the actual next check-in (the tick the real
    scheduler would use, :func:`forecast`), open promises and the last suppression / deferral codes. No text, no
    titles. Read-only."""
    if conn is None:
        return {}
    fc = forecast(conn, data, now)
    if fc is None:
        return _parked_view(conn, data, now)
    items = []
    for f in conn.execute("SELECT * FROM followups WHERE state IN ('agreed','deferred','sent') ORDER BY due_at, id"):
        if to_utc(now) >= to_utc(_dt(f["expires_at"])) or _stopped(data, f["agreed_at"]):
            continue
        when = fc["sends"].get(f["id"])
        at = when.isoformat(timespec="seconds") if when is not None else None
        if f["state"] == "sent":
            items.append({"due_at": to_local(_dt(f["sent_at"]) + reminder_after(conn, now)).isoformat(timespec="seconds"),
                          "will_send_at": at, "kind": "reminder", "state": "sent" if at else "deferred"})
            continue
        due = _dt(f["due_at"])
        st = "deferred" if f["state"] == "deferred" or at is None else (
            "due" if to_utc(due) <= to_utc(now) else "agreed")
        items.append({"due_at": to_local(due).isoformat(timespec="seconds"), "will_send_at": at, "kind": "checkin",
                      "state": st})
    sched = sorted((i for i in items if i["will_send_at"]), key=lambda i: to_utc(_dt(i["will_send_at"])))
    if sched:
        nxt = {"state": "scheduled", "at": sched[0]["will_send_at"], "due_at": sched[0]["due_at"],
               "kind": sched[0]["kind"]}
    elif items:                        # open promises, none of which the scheduler would send while Max is on
        nxt = {"state": "unknown", "at": None, "due_at": None, "kind": None}
    else:
        nxt = {"state": "none", "at": None, "due_at": None, "kind": None}
    return {"next_checkin": nxt, "promises": {"state": "ok", "open": len(items), "items": items[:10]},
            "suppression": {"state": "ok", "last": _last_events(conn)}}


def _last_events(conn) -> list:
    return [{"at": to_local(_dt(r["at"])).isoformat(timespec="seconds"), "kind": r["kind"], "reason": r["reason"]}
            for r in conn.execute("SELECT at, kind, reason FROM support_events ORDER BY id DESC LIMIT 10")]


def _parked_view(conn, data, now: datetime) -> dict:
    """behavior-r2: Max is off. Promises still open (not expired / stopped) are shown ``deferred`` with no send time
    (they are not sent while Max is off; a new boost within their TTL resumes them); the next check-in is
    ``unknown``. No open promise at all = the plain unknown view (default users are unchanged)."""
    items = []
    for f in conn.execute("SELECT * FROM followups WHERE state IN ('agreed','deferred','sent') ORDER BY due_at, id"):
        if to_utc(now) >= to_utc(_dt(f["expires_at"])) or _stopped(data, f["agreed_at"]):
            continue
        sent = f["state"] == "sent"
        due = _dt(f["sent_at"]) + reminder_after(conn, now) if sent else _dt(f["due_at"])
        items.append({"due_at": to_local(due).isoformat(timespec="seconds"), "will_send_at": None,
                      "kind": "reminder" if sent else "checkin", "state": "deferred"})
    if not items:
        return {}
    return {"next_checkin": {"state": "unknown", "at": None, "due_at": None, "kind": None},
            "promises": {"state": "ok", "open": len(items), "items": items[:10]},
            "suppression": {"state": "ok", "last": _last_events(conn)}}
