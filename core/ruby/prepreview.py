"""Issue #27: the local review of the overnight pass's ideas (``ruby.anticipate``, table ``prep_needs``).

For each accepted idea this builds the one sentence Ruby could offer, and keeps the user's answer, ``useful`` or
``not_useful``. **Nothing here sends, offers, prepares or schedules anything.** The opt-in sending step is
``ruby.prep_offers``, which uses this module's sentence, rules and count.

The sentence (owner decision 2026-12-22) is the item's own title and time plus fixed words, never the model's. No title
or sentence is stored: the title is read again from Ruby's recent records (``tick_snapshots``, kept 14 days). The pass
looks 48 hours ahead but a snapshot usually only one day, so an event's title can turn up after the night (``later``).

Left out: work-lane and local-only items, by the lane the pass saw and by EVERY record of the item Ruby still has, so an
item marked as work afterwards goes too; items found in conversations (``scan_*``), whose title the model wrote; and
whatever the caller withholds (``withhold`` gets the full title: secrets, protected phrases).

``prep_reviews`` holds the need's row id and creation time, the answer and when it was given. It is created by the first
answer, inside that answer's transaction; the store's ``user_version`` is unchanged and older code ignores the table.

The bar for that step: at least ``REVIEWS`` reviews, over nights spanning at least
``SPAN_DAYS`` days, at least ``SHARE`` percent marked useful. Meeting it turns nothing on.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from . import prepstore, store, validate
from .schedule import current_zone, to_local, to_utc

TABLE = "prep_reviews"
ANSWERS = ("useful", "not_useful")
REVIEWS, SHARE, SPAN_DAYS = 20, 70, 14
NIGHTS = 14                                 # how far back an idea can be reviewed (= the snapshots' retention)
MORNING = 8                                 # the hour Ruby would have said it; what starts before that is left out
LANES = ("personal", "business")
TITLE_MAX = 120
SOURCES = {"meeting": "calendar", "task": "todoist", "reply": "mail"}
SUGGESTS = {
    "checklist": "A short checklist might help.",
    "materials_index": "A list of what you already have for it might help.",
    "one_page_brief": "A one-page summary might help.",
    "deck_outline": "A presentation outline might help.",
    "time_block": "Setting aside time to get ready might help.",
    "hand_off": "One of your other assistants might be able to help.",
}
ENDING = "I haven\u2019t prepared anything."

DDL = """CREATE TABLE IF NOT EXISTS prep_reviews (
    need_id INTEGER PRIMARY KEY,
    need_created_at TEXT NOT NULL,
    answer TEXT NOT NULL CHECK (answer IN ('useful','not_useful')),
    at TEXT NOT NULL
)"""


def _clock(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _day(d: date, said: date) -> str | None:
    n = (d - said).days
    if n < 0:
        return None                         # already over in the morning: Ruby would not have said it
    return ("today", "tomorrow")[n] if n < 2 else f"on {d.strftime('%A, %B')} {d.day}"


def sentence(kind: str, capability: str, title: str, start: datetime | None, timed: bool, said: date) -> str | None:
    """The exact offer text, as said on the morning ``said``; ``None`` when there is nothing true to say."""
    if capability not in SUGGESTS or not title:
        return None
    if kind == "reply":
        first = f"You may still owe a reply to \u201c{title}\u201d."
    else:
        day = _day(start.date(), said) if start else None
        if day is None:
            return None
        due = "" if kind == "meeting" else "due "
        first = f"\u201c{title}\u201d is {due}{day}{' at ' + _clock(start) if timed else ''}."
    return f"{first} {SUGGESTS[capability]} {ENDING}"


def _title(text) -> str:
    """One line, labelled places withheld (as every prompt of the pass)."""
    return " ".join(validate.strip_body_places(str(text or "")).split())


def _cut(t: str) -> str:
    return t if len(t) <= TITLE_MAX else t[:TITLE_MAX - 1].rstrip() + "\u2026"


_DUE_DAY = re.compile(r"^\S+ due \S+ (\d{4}-\d{2}-\d{2}) ")   # ``anticipate._descriptor`` of an item with a date only


def _start(row: dict) -> tuple[datetime | None, bool]:
    """``(start, timed)`` as the pass saw it that night. A date-only item keeps its date in any time zone."""
    m = _DUE_DAY.match(row["descriptor"] or "")
    if m:
        return datetime.combine(date.fromisoformat(m.group(1)), datetime.min.time(), tzinfo=current_zone()), False
    raw = row["commitment_start"]
    return (datetime.fromisoformat(raw).astimezone(current_zone()), True) if raw else (None, False)


def _records(conn, refs: set[str], since: datetime) -> dict[str, list]:
    """``{ref: [(captured_at, record), ...]}`` from every snapshot since then, in one pass."""
    out: dict[str, list] = {}
    if not refs:
        return out
    needle = re.compile("|".join(re.escape(json.dumps(r, ensure_ascii=False)) for r in sorted(refs)))
    for captured, raw in conn.execute("SELECT captured_at, records FROM tick_snapshots WHERE captured_at >= ?",
                                      (store.iso(since),)):
        if not needle.search(raw):
            continue
        try:
            recs = json.loads(raw)
        except (TypeError, ValueError):
            continue
        for rec in recs if isinstance(recs, list) else ():
            if isinstance(rec, dict) and isinstance(rec.get("ref"), str) and rec["ref"] in refs:
                out.setdefault(rec["ref"], []).append((captured, rec))
    return out


def _text(row: dict, seen: list, now: datetime, withhold) -> tuple[str | None, str | None]:
    """``(sentence, None)``, or ``(None, why)``: ``later`` (Ruby may still read the title), ``gone`` (it can no longer be
    shown) or ``left_out``."""
    start, timed = _start(row)
    if any(rec.get("lane") not in LANES or rec.get("local_only") for _, rec in seen):
        return None, "left_out"
    kind = row["commitment_type"]
    named = [(c, r) for c, r in seen if r.get("source") == SOURCES[kind]]
    if not named:
        return None, "later" if start and to_utc(start) > to_utc(now) else "gone"
    at = to_utc(store.parse_iso(row["created_at"]))
    rec = min(named, key=lambda x: abs((to_utc(store.parse_iso(x[0])) - at).total_seconds()))[1]
    title = _title(rec.get("subject") if kind == "reply" else rec.get("title"))
    said = date.fromisoformat(row["night"]) + timedelta(days=1)
    if not title or (withhold and withhold(title)) or \
            (timed and start.date() == said and start.hour < MORNING):
        return None, "left_out"
    text = sentence(kind, row["capability"], _cut(title), start, timed, said)
    return text, None if text else "left_out"


def withholder(conn, data, now: datetime):
    """The callers' ``withhold``: secrets and protected work phrases, checked on the full title. One context: its phrases
    are read once, from every stored snapshot, because an idea can be reviewed for as long as those are kept."""
    from zoneinfo import ZoneInfo

    from . import goals, secrets
    ctx = None if conn is None else goals.Ctx(conn=conn, data=data, now=now, actor="controls", writable=False,
                                              tz=ZoneInfo("UTC"), scan=-1)

    def withhold(title: str) -> bool:
        if secrets.contains(title):
            return True
        try:
            goals.check_work_text(ctx, title)
        except goals.GoalError:
            return True
        return False
    return withhold


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _answers(conn) -> dict:
    if not _has(conn, TABLE):
        return {}
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT need_id, need_created_at, answer FROM prep_reviews")}


def _reviewable(r: dict) -> bool:
    return r["row_kind"] == "need" and r["status"] == "accepted" and r["lane"] in LANES \
        and r["commitment_type"] in SOURCES and isinstance(r["commitment_key"], str)


def count(conn) -> dict:
    """The reviews so far, whatever their age, and the bar."""
    out = {"reviewed": 0, "useful": 0, "span": 0, "met": False,
           "bar": {"reviews": REVIEWS, "share": SHARE, "days": SPAN_DAYS}}
    if conn is None or not prepstore.present(conn):
        return out
    answers = _answers(conn)
    got = [(date.fromisoformat(r["night"]), answers[(r["id"], r["created_at"])]) for r in prepstore.read(conn)
           if _reviewable(r) and (r["id"], r["created_at"]) in answers]
    if got:
        nights = [n for n, _ in got]
        out.update(reviewed=len(got), useful=sum(a == "useful" for _, a in got), span=(max(nights) - min(nights)).days + 1)
    out["met"] = out["reviewed"] >= REVIEWS and out["span"] >= SPAN_DAYS and out["useful"] * 100 >= out["reviewed"] * SHARE
    return out


def view(conn, now: datetime, withhold=None) -> dict:
    """Read-only: the ideas that wait for an answer (newest first) and the count so far. Call it inside the user's zone
    (``controls.zone_scope``). ``conn`` may be ``None`` (no store yet)."""
    out = {"on": True, "nights": NIGHTS, "looked": 0, "quiet": 0, "found": 0, "later": 0, "missed": 0, "ideas": [],
           **count(conn)}
    if conn is None or not prepstore.present(conn):
        return out
    today = to_local(now).date()
    first, last = (today - timedelta(days=NIGHTS)).isoformat(), (today - timedelta(days=1)).isoformat()
    answers, waiting = _answers(conn), []
    for r in prepstore.read(conn):
        if r["night"] > last:
            continue                        # tonight's run: said tomorrow morning at the earliest
        recent = r["night"] >= first
        if r["row_kind"] == "night":        # a quiet night (nothing coming up) is a completed one, as in the pass's report
            quiet = (r["status"], r["reason"]) == ("skipped", "no_commitments")
            out["looked"] += recent and (quiet or r["status"] == "done")
            out["quiet"] += recent and quiet
            continue
        out["found"] += recent and r["status"] == "accepted"
        if _reviewable(r) and (r["id"], r["created_at"]) not in answers:
            if recent:
                waiting.append(r)
            else:
                out["missed"] += 1
    seen = _records(conn, {r["commitment_key"] for r in waiting}, to_utc(now) - timedelta(days=NIGHTS + 1))
    for r in waiting[::-1]:
        text, why = _text(r, seen.get(r["commitment_key"], []), now, withhold)
        if text:
            said = date.fromisoformat(r["night"]) + timedelta(days=1)
            out["ideas"].append({"id": r["id"], "text": text, "day": said.isoformat()})
        elif why in ("later", "gone"):
            out["later" if why == "later" else "missed"] += 1
    return out


def can_answer(conn, need_id: int, now: datetime, withhold=None) -> bool:
    """Is it an idea the user has been shown: one that has an answer already (to change it), or one listed now?"""
    if conn is None or not prepstore.present(conn):
        return False
    r = next((r for r in prepstore.read(conn) if r["id"] == need_id and _reviewable(r)), None)
    if r is None:
        return False
    if (r["id"], r["created_at"]) in _answers(conn):
        return True
    today = to_local(now).date()
    if not (today - timedelta(days=NIGHTS)).isoformat() <= r["night"] < today.isoformat():
        return False
    seen = _records(conn, {r["commitment_key"]}, to_utc(now) - timedelta(days=NIGHTS + 1))
    return _text(r, seen.get(r["commitment_key"], []), now, withhold)[0] is not None


def save(conn, need_id: int, answer: str, now: datetime) -> bool:
    """Keep one answer (a later one replaces it). False when that accepted idea is not in the store."""
    if answer not in ANSWERS:
        raise ValueError("answer")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT created_at FROM prep_needs WHERE id = ? AND row_kind = 'need' AND status = 'accepted'",
                           (need_id,)).fetchone() if prepstore.present(conn) else None
        if row is not None:
            conn.execute(DDL)
            conn.execute("INSERT OR REPLACE INTO prep_reviews (need_id, need_created_at, answer, at) VALUES (?, ?, ?, ?)",
                         (need_id, row[0], answer, store.iso(now)))
        conn.execute("COMMIT")
        return row is not None
    except BaseException:
        conn.execute("ROLLBACK")
        raise
