"""Phase A outcomes (plan review, Area 1, option C): one derived outcome per delivered nudge, computed on read.

Nothing here writes: no table, no column, no lazily created table (the schema stays at user_version 24). The rules
can change without a migration, so history is re-derived each time (Phase B stores it).

Nudges: every delivered (``confirmed`` / ``unconfirmed`` delivery) non-shadow offer (kinds offer and question) and
every live, confirmed Daily Rhythm message (brief, midday, wrap). Day-plan pings, follow-ups and resets are Phase B.

Evidence (owner decision D2, Phase A part: only what Ruby's own store already holds; no sent mail, no other profiles'
sessions, no weak links). Every piece is strong, text-free and named by a pointer ``<table>:<id>``:

| Evidence | Outcome |
|---|---|
| latest feedback label useful / not_useful / tune (reaction, tapback, "too much", Controls) | useful / dismissed / unsure |
| proposal for the offer ``requested`` / ``executed`` (go, or done by Ruby at act level) | acted |
| proposal ``declined`` / ``undo_requested`` / ``undone`` | dismissed |
| handling marker ``doing`` / ``done`` on the item, set within 24 h of the send | acted |
| handling marker ``later`` within 24 h | replied |
| question answered | replied |
| recurring task whose due date advanced within 24 h (a completed recurring task gets its next date), no Ruby execution on that item in the window | acted |
| due / priority / project changed within 24 h (offer snapshot vs a later snapshot showing the item), and no Ruby execution on that item in the window | edited |
| R5: nothing else, after expiry, but the task item (Todoist, Reminders) left its source within 24 h (``thread_items.gone_at``) | unknown (no signal: done, postponed past the collector's horizon, deleted or moved to an ignored project look the same; Ruby's store holds no completion evidence) |
| nothing, after expiry, on a channel that carries feedback (Telegram, iMessage) | ignored |
| nothing, before expiry | pending |

R5 (item leaving its source, per source): an item leaving its source is never ``acted`` by itself. Todoist / Reminders:
the collectors list open tasks due within ``horizon_h`` (48 h) only, so a task also leaves when it is postponed past the
horizon, deleted, loses its due date or moves to an ignored project -- with no completion evidence the nudge closes
``unknown`` (not ``ignored``: something did happen to the item). Calendar (``cal:``), travel, weather, bills, mail and
notes leave their source by time or by filters, so their leaving is no evidence at all (``ignored`` after expiry, as
since F1). Completion stays ``acted`` only through strong evidence: the user's handling marker, Ruby's own executed /
requested proposal, or a recurring task whose due date advanced (F3).

Precedence when several apply: dismissed > acted > edited > useful > replied > unsure > ignored > pending (explicit
negative feedback first, then what the user did, then what the user said). Exactly one outcome per nudge.

Item-level evidence (handling marker, item gone, snapshot change) is credited to ONE nudge only: the latest delivered
nudge on that item sent at or before the evidence time. An earlier nudge on the same item keeps its own outcome.
A postponed recurring task also advances its due date, so it reads as acted, not edited (both count as accepted).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from .schedule import to_local, to_utc

SCHEMA = "ruby-acceptance/v1"
OUTCOMES = ("dismissed", "acted", "edited", "useful", "replied", "unsure", "ignored", "pending", "unknown")
LABEL_OUTCOME = {"useful": "useful", "not_useful": "dismissed", "tune": "unsure"}
PROPOSAL_OUTCOME = {"requested": "acted", "executed": "acted", "declined": "dismissed",
                    "undo_requested": "dismissed", "undone": "dismissed"}
RUBY_EXECUTED = ("executed", "undo_requested", "undone", "undo_refused")
HANDLING_OUTCOME = {"doing": "acted", "done": "acted", "later": "replied"}
EDIT_FIELDS = ("due", "priority", "project")
TASK_SOURCES = ("todoist:", "todoist_mcp:", "reminder:")    # R5: ref prefixes whose disappearance closes a nudge ``unknown`` (never acted)
GONE = "_gone"                               # R5: internal evidence key (not an outcome)
FEEDBACK_CHANNELS = ("telegram", "imessage")
WINDOW = timedelta(hours=24)
MIN_FOR_RATE = 10
ACCEPTED = ("useful", "acted", "edited")


def _t(raw) -> datetime | None:
    try:
        return to_utc(datetime.fromisoformat(str(raw)))
    except (TypeError, ValueError):
        return None


def _table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _channel_of_chat(chat_id) -> str:
    chat = str(chat_id or "")
    if chat.startswith(("iMessage;", "any;", "SMS;")):
        return "imessage"
    return "telegram" if chat.lstrip("-").isdigit() else "unknown"


def _offers(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT o.id, o.tag, o.kind, o.lane, o.item_ref, o.tick_id, o.created_at, o.expires_at, "
        "min(d.attempted_at) AS sent_at, min(d.transport) AS transport FROM offers o "
        "JOIN deliveries d ON d.offer_id = o.id AND d.status IN ('confirmed', 'unconfirmed') "
        "WHERE o.shadow = 0 GROUP BY o.id ORDER BY o.id").fetchall()
    return [dict(r) for r in rows]


def _rhythm(conn) -> list[dict]:
    if not _table(conn, "rhythm_runs"):
        return []
    rows = conn.execute("SELECT id, slot, local_date, chat_id, label, created_at, finished_at FROM rhythm_runs "
                        "WHERE mode = 'live' AND state IN ('confirmed', 'unconfirmed') ORDER BY id").fetchall()
    return [dict(r) for r in rows]


class _Snaps:
    """Tick snapshots read once per derivation; only the refs asked for are kept (fields in EDIT_FIELDS)."""

    def __init__(self, conn, refs: set, since: datetime | None, until: datetime | None):
        self.by_tick: dict = {}
        self.series: dict = {}
        if not refs or since is None:
            return
        q = "SELECT tick_id, captured_at, records FROM tick_snapshots WHERE captured_at >= ? AND captured_at <= ? " \
            "ORDER BY captured_at"
        lo, hi = (since - WINDOW).isoformat(), (until + WINDOW).isoformat()
        for r in conn.execute(q, (lo, hi)).fetchall():
            try:
                recs = json.loads(r["records"])
            except (TypeError, ValueError):
                continue
            at = _t(r["captured_at"])
            seen = {}
            for rec in recs if isinstance(recs, list) else []:
                if isinstance(rec, dict) and rec.get("ref") in refs:
                    seen[rec["ref"]] = {**{k: rec.get(k) for k in EDIT_FIELDS}, "recurring": rec.get("recurring")}
            self.by_tick[r["tick_id"]] = seen
            for ref, fields in seen.items():
                self.series.setdefault(ref, []).append((at, r["tick_id"], fields))

    def edited(self, tick_id, ref, start: datetime, end: datetime, owns=lambda at: True):
        """-> (outcome, pointer) for the first later snapshot that differs in EDIT_FIELDS and whose time this nudge
        owns: ``acted`` when a recurring task's due date advanced (completed -> next date), else ``edited``."""
        base = (self.by_tick.get(tick_id) or {}).get(ref)
        if base is None:
            return None
        for at, tick, fields in self.series.get(ref, []):
            if at is None or not (start < at <= end) or tick == tick_id or not owns(at):
                continue
            if any(fields.get(k) != base.get(k) for k in EDIT_FIELDS):
                old, new = _due_day(base.get("due")), _due_day(fields.get("due"))
                advanced = bool(base.get("recurring")) and old is not None and new is not None and new > old
                return ("acted" if advanced else "edited"), f"snapshot:{tick}"
        return None


def _due_day(v):
    """F3: the calendar day of a snapshot ``due`` (``YYYY-MM-DD`` or a local ISO time); compared as dates, so a time
    added on the same day is not "moved later". Reminders carry no ``recurring`` field (Almanac does not report it),
    so a completed recurring reminder whose date advances still reads ``edited`` (documented limit)."""
    if not isinstance(v, str):
        return None
    try:
        return date.fromisoformat(v[:10])
    except ValueError:
        return None


def _owner_map(offers: list[dict]) -> dict:
    """item ref -> [(sent, offer id)] sorted by send time (delivered nudges only)."""
    by_ref: dict = {}
    for o in offers:
        sent = _t(o["sent_at"]) or _t(o["created_at"])
        if o["item_ref"] and sent is not None:
            by_ref.setdefault(o["item_ref"], []).append((sent, o["id"]))
    for v in by_ref.values():
        v.sort()
    return by_ref


def _owns(owners: dict, ref, oid):
    """-> predicate(at): is ``oid`` the latest delivered nudge on ``ref`` sent at or before ``at``?"""
    series = owners.get(ref) or []

    def check(at) -> bool:
        latest = None
        for sent, x in series:
            if sent <= at:
                latest = x
        return latest == oid
    return check


def _offer_evidence(conn, o: dict, snaps: _Snaps, has_handling: bool, owners: dict | None = None) -> dict:
    """outcome -> evidence pointer for one offer (all strong)."""
    ev: dict = {}
    sent = _t(o["sent_at"]) or _t(o["created_at"])
    end = sent + WINDOW
    f = conn.execute("SELECT id, label FROM feedback WHERE offer_id = ? AND label != 'no_reaction' "
                     "ORDER BY recorded_at DESC, id DESC LIMIT 1", (o["id"],)).fetchone()
    if f is not None and f["label"] in LABEL_OUTCOME:
        ev.setdefault(LABEL_OUTCOME[f["label"]], f"feedback:{f['id']}")
    for p in conn.execute("SELECT id, status FROM proposals WHERE offer_id = ? ORDER BY id", (o["id"],)).fetchall():
        if p["status"] in PROPOSAL_OUTCOME:
            ev.setdefault(PROPOSAL_OUTCOME[p["status"]], f"proposal:{p['id']}")
    if o["kind"] == "question":
        q = conn.execute("SELECT id FROM questions WHERE offer_id = ? AND state = 'answered'", (o["id"],)).fetchone()
        if q is not None:
            ev.setdefault("replied", f"question:{q['id']}")
    ref = o["item_ref"]
    owns = _owns(owners, ref, o["id"]) if owners is not None else (lambda at: True)
    if has_handling and ref:
        for h in conn.execute("SELECT id, state, set_at FROM handling WHERE item_ref = ? ORDER BY set_at, id",
                              (ref,)).fetchall():
            at = _t(h["set_at"])
            if at is not None and sent <= at <= end and h["state"] in HANDLING_OUTCOME and owns(at):
                ev.setdefault(HANDLING_OUTCOME[h["state"]], f"handling:{h['id']}")
    if ref:
        g = conn.execute("SELECT gone_at FROM thread_items WHERE ref = ?", (ref,)).fetchone()
        gone = _t(g["gone_at"]) if g is not None and g["gone_at"] else None
        if gone is not None and sent <= gone <= end and str(ref).startswith(TASK_SOURCES) and owns(gone):
            ev.setdefault(GONE, "thread_items:gone")    # R5: no signal by itself (see the module doc)
        by_ruby = conn.execute(
            "SELECT 1 FROM proposals p JOIN offers x ON x.id = p.offer_id WHERE x.item_ref = ? AND p.status IN "
            f"({','.join('?' * len(RUBY_EXECUTED))}) AND p.executed_at >= ? AND p.executed_at <= ?",
            (ref, *RUBY_EXECUTED, sent.isoformat(), end.isoformat())).fetchone()
        if by_ruby is None:
            changed = snaps.edited(o["tick_id"], ref, sent, end, owns)
            if changed:
                ev.setdefault(*changed)
    return ev


def _pick(ev: dict, expired: bool, channel: str) -> tuple[str, str | None, str | None]:
    for name in OUTCOMES[:6]:
        if name in ev:
            return name, "strong", ev[name]
    if not expired:
        return "pending", None, None
    if GONE in ev:      # R5: the task left its source without completion evidence: no signal, not acted
        return "unknown", None, ev[GONE]
    return ("ignored", None, None) if channel in FEEDBACK_CHANNELS else ("unknown", None, None)


def derive(conn, now: datetime) -> list[dict]:
    """One row per delivered nudge: ``nudge_kind`` (offer | rhythm), ``nudge_id``, ``tag``, ``kind``, ``lane``,
    ``channel``, ``sent_at``, ``outcome``, ``strength``, ``evidence``. No text, no item ref. Read only."""
    now = to_utc(now)
    out = []
    offers = _offers(conn)
    sents = [t for t in (_t(o["sent_at"]) for o in offers) if t is not None]
    snaps = _Snaps(conn, {o["item_ref"] for o in offers if o["item_ref"]}, min(sents, default=None),
                   max(sents, default=None))
    has_handling = _table(conn, "handling")
    owners = _owner_map(offers)
    for o in offers:
        sent = _t(o["sent_at"]) or _t(o["created_at"])
        expires = _t(o["expires_at"]) or sent + WINDOW
        channel = o["transport"] if o["transport"] in FEEDBACK_CHANNELS else "unknown"
        outcome, strength, evidence = _pick(_offer_evidence(conn, o, snaps, has_handling, owners), now >= expires, channel)
        out.append({"nudge_kind": "offer", "nudge_id": o["id"], "tag": o["tag"], "kind": o["kind"],
                    "lane": o["lane"], "channel": channel, "sent_at": sent.isoformat(), "outcome": outcome,
                    "strength": strength, "evidence": evidence})
    for r in _rhythm(conn):
        sent = _t(r["finished_at"]) or _t(r["created_at"])
        day_end = to_utc(datetime.combine(datetime.fromisoformat(r["local_date"]).date() + timedelta(days=1),
                                          datetime.min.time(), tzinfo=to_local(sent).tzinfo))
        ev = {LABEL_OUTCOME[r["label"]]: f"rhythm_runs:{r['id']}"} if r["label"] in LABEL_OUTCOME else {}
        outcome, strength, evidence = _pick(ev, now >= day_end, _channel_of_chat(r["chat_id"]))
        out.append({"nudge_kind": "rhythm", "nudge_id": r["id"], "tag": None, "kind": r["slot"], "lane": "personal",
                    "channel": _channel_of_chat(r["chat_id"]), "sent_at": sent.isoformat(), "outcome": outcome,
                    "strength": strength, "evidence": evidence})
    return out


def _bucket(rows: list[dict]) -> dict:
    counts = {k: 0 for k in OUTCOMES}
    for r in rows:
        counts[r["outcome"]] += 1
    n = len(rows)
    closed = n - counts["pending"]
    rates = None
    if closed >= MIN_FOR_RATE:
        pct = lambda x: round(100.0 * x / closed, 1)  # noqa: E731
        rates = {"accepted_pct": pct(sum(counts[k] for k in ACCEPTED)),
                 "false_alarm_min_pct": pct(counts["dismissed"]),
                 "false_alarm_max_pct": pct(counts["dismissed"] + counts["ignored"])}
    return {"nudges": n, "closed": closed, "counts": counts, "enough": closed >= MIN_FOR_RATE, "rates": rates}


def summary(conn, now: datetime, days: int = 7) -> dict:
    """``ruby-acceptance/v1``: counts per outcome for the nudges sent in the last ``days`` days (offers; Daily
    Rhythm messages apart). Below 10 closed nudges there is no rate (``enough`` false, ``rates`` None)."""
    now = to_utc(now)
    since = now - timedelta(days=days)
    rows = [r for r in derive(conn, now) if _t(r["sent_at"]) >= since]
    head = _bucket([r for r in rows if r["nudge_kind"] == "offer"])
    rhythm = _bucket([r for r in rows if r["nudge_kind"] == "rhythm"])
    return {"schema": SCHEMA, "window_days": days, "since": since.isoformat(timespec="seconds"),
            "computed_at": now.isoformat(timespec="seconds"), "evidence": "strong_only", **head,
            "rhythm": {k: rhythm[k] for k in ("nudges", "closed", "counts")}}
