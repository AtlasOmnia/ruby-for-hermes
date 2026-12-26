"""Commitments (spec §7, S14.4): "when do you think you'll get to it?" and one check-in when that time passes.

Generic: no item, source or behaviour is special-cased.

- **Asking.** The judge may set ``ask_when: true`` on an offer; code then ends the text with :data:`ASK_LINE` (never for
  a WORK-lane, ``local_only`` or ``pointer_only`` record, never when the item already has a live commitment). Once the
  offer reached the user a ``commitments`` row is written in state ``asked``.
- **Answer capture** (:func:`record_reply`, called from ``questions.record_reply`` after its identity checks — the same
  home-chat / non-bot / the-user / reply-to-the-exact-message rule): the reply is classified locally and
  deterministically (:func:`classify`): a WHOLE reply that is a clear completion ("done", "done, thanks") → ``done``;
  any other mention of completion — qualified ("done with part but not the rest"), negated, a question ("done?"),
  quoted or conflicting ("done? not yet", "finished half, rest tomorrow") — is ``unparsed``: it neither closes nor
  reschedules; "later" / "not yet" → now + :data:`LATER_DELAY`; a
  time (:func:`parse_time`: "7pm", "by 7:30", "in 2 hours", "tonight", "tomorrow morning", a weekday …) → ``open``
  with ``due_at``; anything else ("after dinner") → ``unparsed`` (kept, shown to the judge in the thread block; no
  model call, no guess). "too much" / "undo" fall through to ``feedback`` untouched. A WORK-lane reply is never stored
  as text.
- **Check-in.** An ``open`` commitment owns one ``commitment`` candidate (ref ``commitment:<id>``, cited ref = the
  item, ``not_before = due_at``), so the wake gate wakes at ``due_at`` (``not_before_reached``) and the judge sees the
  passed commitment next to the item. While a due commitment is open on a topic, the acknowledged / cooldown windows
  do not block that topic (mutes and the daily follow-up cap still do). The first offer on the topic that reaches the
  user after ``due_at`` is the check-in: state ``missed``, ``checkin_offer_id``; then normal rules. A reply to the
  check-in: "done" closes it; "later" or a new time reschedules it **once**.
- **Closing silently** (:func:`observe`, every collected tick): when the item is no longer in a source that reported
  successfully (completed or removed) the commitment closes without a message — ``kept`` when that happened by
  ``due_at``, else ``done`` — and its candidate closes. An ``asked`` / ``unparsed`` row with no usable answer
  expires after :data:`ANSWER_WINDOW` (72 h). ``thread_items`` records when a cited item left / came back
  (a reopen lifts an acknowledgement, ``cooldown``). An item of the conversation scan is in no source: the scan that marks
  it done or given up closes its commitments (:func:`close_for`).
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta

from . import secrets, store
from .schedule import current_zone, to_local, to_utc

ASK_LINE = "When do you think you'll get to it?"
LATER_DELAY = timedelta(hours=2)
ANSWER_WINDOW = timedelta(hours=72)  # = questions.ANSWER_WINDOW: an ask / unparsed reply then expires
CHECKIN_TTL = timedelta(hours=12)
HORIZON = timedelta(days=8)
TRACK_DAYS = 14
REPLY_MAX = 160
LIVE_STATES = ("asked", "open", "unparsed", "missed")
OPEN_STATES = ("asked", "open", "unparsed")
SOURCE = "commitment"

_DONE = ("done", "did it", "already done", "all done", "finished", "completed", "done already", "its done",
         "it's done", "yes done", "took care of it", "already did it", "already did", "handled", "sorted", "i did it",
         "i already did it")
# A completion mention must match a whole completion or a whole future promise.
_COMPLETION = re.compile(r"\b(done|did it|already did|i did|finish\w*|complet\w*|handled|sorted|took care)\b")
_ASKS = ("?", "\uff1f", "\u00bf")
_LATER = ("later", "not yet", "later today", "maybe later", "soon", "in a bit", "in a while", "not now")
_PASS = ("too much", "too many", "too often", "too much ruby", "undo", "undo it", "undo that")
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1, "a couple of": 2, "a couple": 2, "a few": 3}
_PARTS = {"morning": time(9, 0), "afternoon": time(15, 0), "evening": time(18, 0), "tonight": time(20, 0),
          "night": time(20, 0), "end of day": time(17, 0), "eod": time(17, 0)}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_REL = re.compile(r"\bin\s+(half an hour|(\d+(?:\.\d+)?|a couple of|a couple|a few|an|a|one|two|three|four|five|six|"
                  r"seven|eight|nine|ten|eleven|twelve)\s*(hours?|hrs?|h|minutes?|mins?|m)\b)")
_CLOCK = re.compile(r"(?:(?<=\s)|^)(?:(at|by|around|about|before|until|til|till|~)\s+)?(\d{1,2})(?::(\d{2}))?"
                    r"\s*(am|pm|a m|p m)?(?=\s|$)")


def _norm(text) -> str:
    t = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in str(text or ""))
    t = t.lower().replace("’", "'").replace(".", " ").replace(",", " ").replace("!", " ").replace("?", " ")
    return " ".join(t.split())


def _local(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=current_zone())


def parse_time(text, now: datetime) -> datetime | None:
    """A deterministic local time for a short reply, or None (no guess). Always in the future, within 8 days."""
    t = _norm(text)
    if not t:
        return None
    now_l = to_local(now)
    out = None
    m = _REL.search(t)
    if m:
        if m.group(1) == "half an hour":
            delta = timedelta(minutes=30)
        else:
            raw = m.group(2)
            n = float(raw) if raw[0].isdigit() else float(_WORDNUM[raw])
            delta = timedelta(hours=n) if m.group(3).startswith("h") else timedelta(minutes=n)
        out = now_l + delta
    else:
        today = now_l.date()
        day, explicit_day = today, False
        if re.search(r"\btomorrow\b|\btmrw\b|\btmr\b", t):
            day, explicit_day = today + timedelta(days=1), True
        else:
            for i, name in enumerate(_WEEKDAYS):
                if re.search(rf"\b{name}\b", t):
                    ahead = (i - today.weekday()) % 7 or 7
                    day, explicit_day = today + timedelta(days=ahead), True
                    break
        clock = None
        if re.search(r"\bnoon\b|\bmidday\b", t):
            clock = (time(12, 0), True)
        elif re.search(r"\bmidnight\b", t):
            out_day = day if explicit_day else today + timedelta(days=1)
            out = _local(out_day, time(0, 0))
        else:
            for cm in _CLOCK.finditer(t):
                h, mi, ap = int(cm.group(2)), int(cm.group(3) or 0), (cm.group(4) or "").replace(" ", "")
                if mi > 59 or h > 23:
                    continue
                if not (ap or cm.group(3) or cm.group(1) or t == cm.group(0).strip()):
                    continue  # a bare number inside other words is not a time
                if ap:
                    if not 1 <= h <= 12:
                        continue
                    h = h % 12 + (12 if ap == "pm" else 0)
                    clock = (time(h, mi), True)
                elif h >= 13 or h == 0:
                    clock = (time(h, mi), True)
                else:
                    clock = (time(h, mi), False)  # 1–12 without am/pm: resolved below
                break
        if out is None and clock is not None:
            at, exact = clock
            if exact:
                out = _local(day, at)
                if out <= now_l and not explicit_day:
                    out = _local(day + timedelta(days=1), at)
            elif explicit_day:
                out = _local(day, at if at.hour >= 7 else time(at.hour + 12, at.minute))
            else:
                opts = [_local(today, at), _local(today, time(at.hour % 12 + 12, at.minute)),
                        _local(today + timedelta(days=1), at)]
                out = next((o for o in opts if o > now_l), None)
        elif out is None:
            part = next((v for k, v in _PARTS.items() if re.search(rf"\b{k}\b", t)), None)
            if part is not None:
                out = _local(day, part)
            elif explicit_day:
                out = _local(day, time(9, 0))
    if out is None or to_utc(out) <= to_utc(now) or to_utc(out) - to_utc(now) > HORIZON:
        return None
    return out


def _clear_done(raw, t: str) -> bool:
    """The whole reply is a completed phrase, optionally followed by a thank-you, and asks nothing."""
    if any(q in str(raw or "") for q in _ASKS):
        return False
    t = re.sub(r" (?:thanks|thank you|thx|ty)$", "", t)
    t = re.sub(r" (?:yesterday|this morning|last night|earlier today)$", "", t)
    return t in _DONE


_DAY = r"(?:(?:by )?(?:tomorrow|tmrw|tmr)|(?:on |by )?(?:" + "|".join(_WEEKDAYS) + r"))"
_WHEN = r"(?:" + "|".join((*_PARTS, "noon", "midday", "midnight")) + r")"
_AT = r"(?:(?:0?[1-9]|1[0-2])(?::[0-5]\d)? ?(?:am|pm)|(?:[01]?\d|2[0-3]):[0-5]\d)"
_PROMISE_TIME = re.compile(rf"(?:{_DAY}|(?:{_DAY} )?(?:by |at |around |before )?(?:{_WHEN}|{_AT}))")


def _promise_due(text, now):
    """Validate the whole remainder before using the ordinary time parser.

    Scanning the reply for any time would also schedule partial or hedged work.
    """
    match = re.fullmatch(r"(?:i'll|i will|will) (?:get it done|finish it|complete it|have it completed|have it done) "
                         r"(.+?)(?: (?:thanks|thank you|thx|ty))?", text)
    if not match:
        return None
    when = match[1]
    if len(when) > 48 or not (_REL.fullmatch(when) or _PROMISE_TIME.fullmatch(when)):
        return None
    try:
        return parse_time(when, now)
    except (OverflowError, ValueError):
        return None


def classify(text, now: datetime) -> tuple[str, datetime | None]:
    """-> ("done" | "later" | "time" | "unparsed" | "pass", due). ``pass``: leave the reply to ``feedback``.
    ``done`` only for a whole clear completion; an explicit timed future promise is a time."""
    t = _norm(text)
    if not t or t in _PASS:
        return "pass", None
    if _clear_done(text, t):
        return "done", None
    if _COMPLETION.search(t):
        # Only a whole, unqualified future promise can schedule. A mere
        # completion word with a time (“done by 7”) is still ambiguous.
        due = None if any(mark in str(text) for mark in _ASKS) else _promise_due(t, now)
        return ("time", due) if due is not None else ("unparsed", None)
    if t in _LATER:
        return "later", None
    due = parse_time(t, now)
    return ("time", due) if due is not None else ("unparsed", None)


# ---------- store ----------

def live_for(conn, item_ref: str, shadow: bool) -> bool:
    """The item already has a live (not closed) commitment: never ask again."""
    return conn.execute(f"SELECT 1 FROM commitments WHERE item_ref = ? AND shadow = ? AND state IN "
                        f"({','.join('?' * len(LIVE_STATES))}) LIMIT 1",
                        (item_ref, int(shadow), *LIVE_STATES)).fetchone() is not None


def record_asked(conn, *, offer_id: int, item_ref: str, lane: str, shadow: bool, now: datetime) -> int:
    at = store.iso(now)
    return conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, shadow, state, asked_at, updated_at) "
                        "VALUES (?,?,?,?,'asked',?,?)", (offer_id, item_ref, lane, int(shadow), at, at)).lastrowid


def _close_candidate(conn, cid, now: datetime, status: str = "closed") -> None:
    if cid:
        conn.execute("UPDATE candidates SET status = ? WHERE id = ? AND status = 'open'", (status, cid))


def _new_candidate(conn, row, due: datetime, reply: str | None, now: datetime) -> int:
    when = to_local(due).strftime("%H:%M on %a %Y-%m-%d")
    said = f' (their reply: "{reply}")' if reply else ""
    text = (f"Check-in: the user said they would get to {row['item_ref']} by {when}{said}; that time has passed and "
            f"the item is still open.")
    payload = {"refs": [row["item_ref"]], "commitment_id": row["id"]}
    return conn.execute(
        "INSERT INTO candidates(item_ref, lane, source, status, not_before, expires_at, payload, created_at, kind, text, "
        "due, local_only) VALUES (?,?,?,'open',?,?,?,?,?,?,?,?)",
        (f"{SOURCE}:{row['id']}", row["lane"], SOURCE, store.iso(due), store.iso(to_utc(due) + CHECKIN_TTL),
         json.dumps(payload, sort_keys=True), store.iso(now), "check_in", text, store.iso(due),
         int(row["lane"] == "work"))).lastrowid


def _stored_reply(text) -> str | None:
    """The reply as stored: recognised secrets replaced by the marker on the whole text, then cut to
    :data:`REPLY_MAX`; nothing when a secret is still recognised after the scrub."""
    clean = secrets.scrub(" ".join(str(text).split()))
    return None if secrets.contains(clean) else clean[:REPLY_MAX]


def record_reply(conn, *, chat_id, reply_to_message_id, text, now: datetime) -> dict | None:
    """The user's reply to an offer that asked when, or to a check-in. Identity is checked by the caller
    (``questions.record_reply``). -> {commitment_id, state} or None (not a commitment message / pass through)."""
    d = conn.execute("SELECT offer_id FROM deliveries WHERE chat_id = ? AND message_ref = ? AND status = 'confirmed' "
                     "ORDER BY id DESC LIMIT 1", (str(chat_id), str(reply_to_message_id))).fetchone()
    if d is None:
        return None
    oid = d["offer_id"]
    row = conn.execute("SELECT * FROM commitments WHERE offer_id = ? OR checkin_offer_id = ? ORDER BY id DESC LIMIT 1",
                       (oid, oid)).fetchone()
    if row is None:
        return None
    kind, due = classify(text, now)
    if kind == "pass":
        return None
    out = {"commitment_id": row["id"], "state": row["state"]}
    if row["state"] in ("kept", "done"):
        return out
    # review 10: the whole reply is scrubbed BEFORE the cut, so a cut never keeps an unrecognisable piece of a secret;
    # the meaning was read above (``classify``) on the original text
    reply = None if row["lane"] == "work" else _stored_reply(text)
    at = store.iso(now)
    if kind == "done":
        conn.execute("UPDATE commitments SET state = 'done', reply = coalesce(?, reply), replied_at = ?, closed_at = ?, "
                     "updated_at = ? WHERE id = ?", (reply, at, at, at, row["id"]))
        _close_candidate(conn, row["candidate_id"], now)
        out["state"] = "done"
        return out
    if kind in ("time", "later"):
        due = due if kind == "time" else to_local(now) + LATER_DELAY
        again = row["state"] in ("open", "missed")
        if again and row["rescheduled"] >= 1:
            return out  # a reschedule happens once; then normal rules
        _close_candidate(conn, row["candidate_id"], now)
        conn.execute("UPDATE commitments SET state = 'open', due_at = ?, reply = ?, replied_at = ?, rescheduled = ?, "
                     "updated_at = ? WHERE id = ?",
                     (store.iso(due), reply, at, row["rescheduled"] + int(again), at, row["id"]))
        fresh = conn.execute("SELECT * FROM commitments WHERE id = ?", (row["id"],)).fetchone()
        cid = _new_candidate(conn, fresh, due, reply, now)
        conn.execute("UPDATE commitments SET candidate_id = ? WHERE id = ?", (cid, row["id"]))
        out["state"] = "open"
        return out
    if row["state"] == "asked":  # unparsed: keep the reply for the thread block; no guess, no model
        conn.execute("UPDATE commitments SET state = 'unparsed', reply = ?, replied_at = ?, updated_at = ? WHERE id = ?",
                     (reply, at, at, row["id"]))
        out["state"] = "unparsed"
    return out


def _key_rows(conn, keys, shadow: bool, states) -> list:
    keys = [k for k in keys or [] if isinstance(k, str)]
    if not keys:
        return []
    ids = [int(k.split(":", 1)[1]) for k in keys if k.startswith(SOURCE + ":") and k.split(":", 1)[1].isdigit()]
    km, sm = ",".join("?" * len(keys)), ",".join("?" * len(states))
    id_clause = f" OR id IN ({','.join('?' * len(ids))})" if ids else ""
    return conn.execute(f"SELECT * FROM commitments WHERE shadow = ? AND state IN ({sm}) AND (item_ref IN ({km})"
                        f"{id_clause}) ORDER BY id", (int(shadow), *states, *keys, *ids)).fetchall()


def due_open(conn, keys, now: datetime, shadow: bool) -> list:
    """Open commitments on these topic keys whose time has passed (a check-in is owed)."""
    return [r for r in _key_rows(conn, keys, shadow, ("open",))
            if r["due_at"] and to_utc(datetime.fromisoformat(r["due_at"])) <= to_utc(now)]


def on_reached(conn, *, offer_id, keys, now: datetime, shadow: bool) -> int:
    """An offer on these keys reached the user: any owed check-in is now done (``missed``) — one per commitment."""
    n = 0
    at = store.iso(now)
    for r in due_open(conn, keys, now, shadow):
        n += conn.execute("UPDATE commitments SET state = 'missed', checkin_offer_id = ?, updated_at = ? "
                          "WHERE id = ? AND state = 'open'", (offer_id, at, r["id"])).rowcount
        _close_candidate(conn, r["candidate_id"], now, "done")
    return n


def close_for(conn, item_ref: str, now: datetime) -> int:
    """The item is settled: no check-in about it is owed any more, live or practice, asked or agreed. Runs inside the
    caller's transaction; touches this item's rows only."""
    at = store.iso(now)
    rows = conn.execute(f"SELECT id, candidate_id FROM commitments WHERE item_ref = ? AND state IN "
                        f"({','.join('?' * len(LIVE_STATES))})", (item_ref, *LIVE_STATES)).fetchall()
    for r in rows:
        conn.execute("UPDATE commitments SET state = 'done', closed_at = ?, updated_at = ? WHERE id = ?", (at, at, r["id"]))
        _close_candidate(conn, r["candidate_id"], now)
    return len(rows)


def _prefix(ref: str) -> str:
    return str(ref).split(":", 1)[0]


def observe(conn, records: list, coverage, now: datetime, shadow: bool) -> dict:
    """Track cited items leaving / coming back to a source that reported successfully, and close the commitments of
    items that are gone (silently). Refs of sources that failed or are not collected are left alone, and so are the
    refs of a Todoist reader that did not run (``snapshot.ok_ref_prefixes``: a reader switch closes nothing)."""
    from . import snapshot
    ok = snapshot.ok_ref_prefixes(coverage)
    present = {r.get("ref") for r in records or [] if isinstance(r, dict)}
    since = store.iso(to_utc(now) - timedelta(days=TRACK_DAYS))
    tracked = {r[0] for r in conn.execute("SELECT DISTINCT topic FROM offer_topics WHERE shadow = ? AND created_at >= ?",
                                          (int(shadow), since))}
    tracked |= {r[0] for r in conn.execute(
        f"SELECT item_ref FROM commitments WHERE shadow = ? AND state IN ({','.join('?' * len(LIVE_STATES))})",
        (int(shadow), *LIVE_STATES))}
    at = store.iso(now)
    counts = {"gone": 0, "reopened": 0, "closed": 0, "expired": 0}
    stale = store.iso(to_utc(now) - ANSWER_WINDOW)  # an ask nobody answered usably stops blocking a new ask
    counts["expired"] = conn.execute("UPDATE commitments SET state = 'expired', closed_at = ?, updated_at = ? "
                                     "WHERE shadow = ? AND state IN ('asked', 'unparsed') AND asked_at < ?",
                                     (at, at, int(shadow), stale)).rowcount
    for ref in sorted(tracked):
        if _prefix(ref) not in ok:
            continue
        row = conn.execute("SELECT * FROM thread_items WHERE ref = ?", (ref,)).fetchone()
        if ref in present:
            if row is not None and row["gone_at"]:
                conn.execute("UPDATE thread_items SET gone_at = NULL, reopened_at = ?, last_seen = ? WHERE ref = ?",
                             (at, at, ref))
                counts["reopened"] += 1
            else:
                conn.execute("INSERT INTO thread_items(ref, last_seen) VALUES (?, ?) ON CONFLICT(ref) DO UPDATE SET "
                             "last_seen = excluded.last_seen", (ref, at))
        elif row is None or not row["gone_at"]:
            conn.execute("INSERT INTO thread_items(ref, gone_at) VALUES (?, ?) ON CONFLICT(ref) DO UPDATE SET "
                         "gone_at = excluded.gone_at", (ref, at))
            counts["gone"] += 1
    for r in conn.execute(f"SELECT * FROM commitments WHERE shadow = ? AND state IN "
                          f"({','.join('?' * len(LIVE_STATES))})", (int(shadow), *LIVE_STATES)).fetchall():
        if _prefix(r["item_ref"]) not in ok or r["item_ref"] in present:
            continue
        due = datetime.fromisoformat(r["due_at"]) if r["due_at"] else None
        state = "kept" if r["state"] in OPEN_STATES and (due is None or to_utc(now) <= to_utc(due)) else "done"
        conn.execute("UPDATE commitments SET state = ?, closed_at = ?, updated_at = ? WHERE id = ?",
                     (state, at, at, r["id"]))
        _close_candidate(conn, r["candidate_id"], now)
        counts["closed"] += 1
    return counts


def view(conn, item_ref: str, now: datetime, shadow: bool, since: str) -> dict | None:
    """The latest commitment on an item for the thread block (text: the user's own short reply only)."""
    r = conn.execute("SELECT * FROM commitments WHERE item_ref = ? AND shadow = ? AND asked_at >= ? "
                     "ORDER BY id DESC LIMIT 1", (item_ref, int(shadow), since)).fetchone()
    if r is None:
        return None
    due = datetime.fromisoformat(r["due_at"]) if r["due_at"] else None
    return {"asked_when": True, "state": r["state"], "reply": r["reply"],
            "by": to_local(due).strftime("%Y-%m-%d %H:%M") if due else None,
            "passed": bool(due is not None and to_utc(due) <= to_utc(now)),
            "rescheduled": bool(r["rescheduled"])}


def counts(conn, shadow: bool = False) -> dict:
    out = {"open": 0, "kept": 0, "missed": 0, "done": 0, "expired": 0}
    for state, n in conn.execute("SELECT state, count(*) FROM commitments WHERE shadow = ? GROUP BY state",
                                 (int(shadow),)):
        key = "open" if state in OPEN_STATES else state
        out[key] = out.get(key, 0) + n
    return out
