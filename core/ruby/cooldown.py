"""Per-topic cooldown and feedback mutes (spec §7, S13.1). Generic: no source, need or behaviour is special-cased.

**Topic.** The refs an offer cites (:func:`topic_keys`): the judged record's ``ref``, a travel record's ``event_ref``
(the event it is about) and a candidate's ``cited_refs`` (a dream-connect candidate's payload refs, a cited session
candidate resolved to its own ref). With no ref at all, the normalised trigger slug (``need:<slug>``) is the key.
Two offers share a topic when they share any key.

**Recording.** :func:`record` writes one ``offer_topics`` row per key for every offer that reached the user (live:
the send was claimed, confirmed or unconfirmed; shadow: a prepared shadow offer; act: a requested hands action), with
the cited record's text-free state at that moment: ``h`` = its 16-hex decision hash (``wake.record_hash`` over
``snapshot.DECISION_FIELDS``; candidates: lane / due / kind / intake deadline) and ``b`` = its deadline buckets
(``wake.annotate``). Live and shadow rows never mix: a shadow offer the user never saw starts no live cooldown.

**Gate** (:func:`block_reason`, run in the tick's delivery gates after the band / expiry / question checks and before
caps, in shadow and pilot alike):

- ``muted`` — an offer sharing a key got 👎 (or any ``not_useful`` label, e.g. a "too much" reply) within
  ``mute_days`` (default 14) of now. A material change does not lift a mute; only time does.
- ``cooldown`` — an offer sharing a key was made within ``cooldown_days`` (default 3) and nothing material changed
  since it: no shared cited record has a different decision hash or a deadline bucket it did not have then, and the
  new offer cites no ref the earlier one did not (new evidence). A candidate's own synthetic ref never counts as
  new evidence when it cites other refs.

- ``acknowledged`` (S14.2) — an offer sharing a key got 👍 (``useful``) within ``ack_days`` (default 7, at most 14) of
  now. The user has it: clock-derived fields (``overdue``) and far deadline buckets do **not** lift this (S14.4: only
  the nearer-deadline buckets below allow one follow-up each), and neither
  does a sibling ref (new cited evidence). S14.4 replaced the S14.2 lift rule (a non-clock decision-field change no
  longer lifts it; see *Acknowledged ≠ resolved* below). With ``ack_due_nudge`` (default on) entering a due-today
  bucket is one of the nearer-deadline buckets that allow one follow-up.

**Related refs** (S14.2): an offer's validated ``related_refs`` (judge schema; refs of other records shown that are
about the same matter) are part of its topic, exactly like a dream-connect candidate's ``cited_refs``, so a sibling
item of the same need shares the topic. The free-text ``trigger`` is never a key while any ref exists.

**Acknowledged ≠ resolved** (S14.4, replaces the S14.2 lift rule): after 👍 on an item that is still open, the user's
own edits do **not** lift the window — priority, labels, project, title, or a due date moved *later*. It lifts (a
follow-up is allowed) only when (a) a commitment time the user gave has passed with the item still open
(``ruby.commitments``: while such a check-in is owed, neither the acknowledged nor the cooldown window blocks the
topic), (b) a shared cited record is in a nearer deadline bucket than at the *latest* offer on the topic
(``ESCALATION``: due within 3 h ``due_3h`` (state ``e``), overdue, an event within the hour, leave-by; plus the
due-today buckets with ``ack_due_nudge``) — once per bucket, (c) a shared cited item was reopened (gone from a source
that reported successfully, then back; ``thread_items``) after the 👍, or (d) its due / start time moved *earlier*
(state ``f``: text-free decision-field values, also the thread block's "since" diff). Completion closes the thread
silently (the item is no longer shown, so nothing is offered).

**Daily follow-up cap** (S14.4, ``max_followups`` = ``judge.json`` ``max_followups_per_day``, default 2): an offer on
a topic that already had an offer within ``thread_days`` is a follow-up; at most that many follow-ups per topic per
local day (reason ``followup_cap``), whatever lifted the windows.

Suppression is silent: the tick records ``reason = cooldown | muted | acknowledged | followup_cap`` (outcome
``dropped``), no offer row and no send. ``0`` disables any window. A hands action report (``acting``) is not an offer on a topic and is
not gated.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta

from . import snapshot, store, wake
from .schedule import current_zone, to_utc

DEFAULT_COOLDOWN_DAYS = 3
DEFAULT_MUTE_DAYS = 14
DEFAULT_ACK_DAYS = 7
MAX_ACK_DAYS = 14
CLOCK_FIELDS = ("overdue",)          # decision fields the clock alone changes (derived from the due date and now)
DUE_DAY_BUCKETS = ("task_due_today", "bill_due_today")
CANDIDATE_FIELDS = ("lane", "due", "kind", "intake_deadline")
# S14.4: text-free decision-field values kept with each topic row (the thread "since" diff; nearer-time lift). Text
# fields are kept only as an 8-hex hash, so the row stays text-free; the clock-derived ``overdue`` is left out.
DIFF_FIELDS = ("due", "priority", "start", "end", "all_day", "next_due", "amount", "status", "depart_by", "minutes",
               "unread", "flagged", "needs_reply", "eligible", "matches", "mail_check")
HASHED_FIELDS = ("title", "project", "payee", "location", "subject")
TIME_FIELDS = ("due", "start", "next_due", "depart_by")
ESCALATION = ("due_3h", "task_overdue", "bill_overdue", "event_60m", "leave_by")
DUE_SOON_MIN = 180
DEFAULT_THREAD_DAYS = 7
MAX_KEYS = 12
FIND_DAYS = 90    # issue #28: the longest search window (``collectors.config.WIDER_BOUNDS``)
_SLUG = re.compile(r"[^a-z0-9_-]+")


def _keys(item: dict, related=None) -> list[str]:
    out = []
    for v in [item.get("ref"), item.get("event_ref"), *(item.get("cited_refs") or []), *(related or [])]:
        if isinstance(v, str) and v.strip() and v.strip() not in out:
            out.append(v.strip()[:200])
    return out[:MAX_KEYS]


def topic_keys(item: dict | None, trigger: str | None = None, related=None) -> list[str]:
    keys = _keys(item or {}, related)
    if keys:
        return keys
    slug = _SLUG.sub("-", str(trigger or "").casefold()).strip("-")[:40]
    return [f"need:{slug}"] if slug else []


def fingerprint(rec: dict) -> str:
    fam = snapshot.FAMILY.get(str(rec.get("source")), str(rec.get("source")))
    if fam in snapshot.DECISION_FIELDS:
        return wake.record_hash(rec)
    core = {k: rec.get(k) for k in CANDIDATE_FIELDS}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:16]


def stable_fingerprint(rec: dict) -> str:
    """The decision hash without clock-derived fields: changes only when the item itself changed."""
    return fingerprint({k: v for k, v in rec.items() if k not in CLOCK_FIELDS})


def diff_fields(rec: dict | None) -> dict | None:
    """The record's text-free decision values (``DIFF_FIELDS`` as-is when scalar; ``HASHED_FIELDS`` as 8-hex)."""
    if not isinstance(rec, dict):
        return None
    out = {}
    for k in DIFF_FIELDS:
        v = rec.get(k)
        if k in rec and (v is None or isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 40)):
            out[k] = v
    for k in HASHED_FIELDS:
        if rec.get(k) not in (None, ""):
            out[k] = hashlib.sha256(str(rec[k]).encode()).hexdigest()[:8]
    return out


def extra_buckets(rec: dict | None, by_ref: dict, now: datetime) -> list[str]:
    """S14.4 code-computed nearness the wake buckets lack: a task due within ``DUE_SOON_MIN`` minutes."""
    if not isinstance(rec, dict) or rec.get("source") not in wake.TASK_SOURCES:
        return []
    t = wake.item_time(rec, by_ref)
    if t is None:
        return []
    m = (to_utc(t) - to_utc(now)).total_seconds() / 60
    return ["due_3h"] if 0 < m <= DUE_SOON_MIN else []


def current_state(keys: list[str], records: list, now: datetime) -> dict:
    """key -> {"h": hash, "n": clock-free hash, "b": [buckets], "e": [nearness], "f": {values}} for the records in
    this tick (None / empty: not here)."""
    by_ref = {r.get("ref"): r for r in records or [] if isinstance(r, dict)}
    ann = wake.annotate(list(by_ref.values()), now) if any(k in by_ref for k in keys) else {}
    out = {}
    for k in keys:
        r = by_ref.get(k)
        out[k] = {"h": fingerprint(r) if r is not None else None,
                  "n": stable_fingerprint(r) if r is not None else None,
                  "b": sorted((ann.get(k) or {}).get("buckets") or []),
                  "e": extra_buckets(r, by_ref, now),
                  "f": diff_fields(r)}
    return out


def _json(text) -> dict:
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _material(prior_keys: set, prior_state: dict, keys: list[str], own: str | None, cur: dict) -> bool:
    evidence = [k for k in keys if not (own and k == own and len(keys) > 1)]
    if any(k not in prior_keys for k in evidence):
        return True  # new cited evidence
    for k in keys:
        if k not in prior_keys:
            continue
        then, now_ = prior_state.get(k) or {}, cur.get(k) or {}
        if then.get("h") and now_.get("h") and then["h"] != now_["h"]:
            return True  # a decision field changed on a cited record
    before = {b for s in prior_state.values() for b in (s.get("b") or [])}
    after = {b for k in keys for b in ((cur.get(k) or {}).get("b") or [])}
    return bool(after - before)  # deadline escalation: a bucket none of the cited records was in


def _when(value):
    dt, d = wake.parse_when(value)
    if dt is not None:
        return to_utc(dt)
    if d is not None:  # a date-only value counts as the end of that local day
        return to_utc(datetime.combine(d, datetime.max.time(), tzinfo=current_zone()))
    return None


def _moved_nearer(prior_keys: set, prior_state: dict, keys: list[str], cur: dict) -> bool:
    """A shared cited record's due / start time moved earlier than at the acknowledged offer (state ``f``)."""
    for k in keys:
        if k not in prior_keys:
            continue
        then, now_ = (prior_state.get(k) or {}).get("f"), (cur.get(k) or {}).get("f")
        if not isinstance(then, dict) or not isinstance(now_, dict):
            continue
        for f in TIME_FIELDS:
            a, b = _when(then.get(f)), _when(now_.get(f))
            if a is not None and b is not None and b < a:
                return True
    return False


def _reopened(conn, keys: list[str], prior_keys: set, ack_at: str) -> bool:
    shared = [k for k in keys if k in prior_keys]
    if not shared:
        return False
    return conn.execute(f"SELECT 1 FROM thread_items WHERE ref IN ({','.join('?' * len(shared))}) AND reopened_at "
                        f"IS NOT NULL AND reopened_at > ? LIMIT 1", (*shared, ack_at)).fetchone() is not None


def _bucket_set(state: dict) -> set:
    return set(state.get("b") or []) | set(state.get("e") or [])


def _escalated(conn, keys: list[str], marks: str, shadow: bool, cur: dict, due_nudge: bool) -> bool:
    """A cited record is in a nearer deadline bucket than at the latest offer on the topic (once per bucket)."""
    row = conn.execute(f"SELECT tick_id FROM offer_topics WHERE topic IN ({marks}) AND shadow = ? "
                       f"ORDER BY created_at DESC, id DESC LIMIT 1", (*keys, int(shadow))).fetchone()
    if row is None:
        return False
    before: set = set()
    for r in conn.execute("SELECT state FROM offer_topics WHERE tick_id = ?", (row[0],)):
        before |= _bucket_set(_json(r["state"]))
    after: set = set()
    for k in keys:
        after |= _bucket_set(cur.get(k) or {})
    esc = set(ESCALATION) | (set(DUE_DAY_BUCKETS) if due_nudge else set())
    return bool((after - before) & esc)


def wake_times(conn, records: list, now: datetime, shadow: bool, days: float = DEFAULT_THREAD_DAYS) -> list:
    """S14.4: the instants a recently offered timed task enters ``due_3h`` (due − 3 h), handed to the wake gate with
    the deferred candidate times so the nearer-deadline follow-up can be judged when it becomes allowed."""
    by_ref = {r.get("ref"): r for r in records or [] if isinstance(r, dict) and r.get("source") in wake.TASK_SOURCES}
    if not by_ref or not days or days <= 0:
        return []
    since = store.iso(to_utc(now) - timedelta(days=float(days)))
    refs = list(by_ref)[:500]
    hot = {r[0] for r in conn.execute(f"SELECT DISTINCT topic FROM offer_topics WHERE shadow = ? AND created_at >= ? "
                                      f"AND topic IN ({','.join('?' * len(refs))})", (int(shadow), since, *refs))}
    out = []
    for ref in sorted(hot):
        t = wake.item_time(by_ref[ref], by_ref)
        if t is not None:
            out.append(to_utc(t) - timedelta(minutes=DUE_SOON_MIN))
    return out


def is_followup(conn, keys: list[str], now: datetime, shadow: bool, days: float = DEFAULT_THREAD_DAYS) -> bool:
    """An offer on these keys within ``days`` exists, so a new one is a follow-up."""
    if not keys or not days or days <= 0:
        return False
    since = store.iso(to_utc(now) - timedelta(days=float(days)))
    return conn.execute(f"SELECT 1 FROM offer_topics WHERE topic IN ({','.join('?' * len(keys))}) AND shadow = ? "
                        f"AND created_at >= ? LIMIT 1", (*keys, int(shadow), since)).fetchone() is not None


def _followups_today(conn, keys: list[str], marks: str, now: datetime, shadow: bool, days: float) -> int:
    lo, hi = store.counted_day(conn, now)
    today = conn.execute(f"SELECT count(DISTINCT tick_id) FROM offer_topics WHERE topic IN ({marks}) AND shadow = ? "
                         f"AND created_at >= ? AND created_at < ?",
                         (*keys, int(shadow), store.iso(lo), store.iso(hi))).fetchone()[0]
    if not today:
        return 0
    since = store.iso(to_utc(now) - timedelta(days=float(days)))
    earlier = conn.execute(f"SELECT 1 FROM offer_topics WHERE topic IN ({marks}) AND shadow = ? AND created_at >= ? "
                           f"AND created_at < ? LIMIT 1", (*keys, int(shadow), since, store.iso(lo))).fetchone()
    return today - (0 if earlier is not None else 1)


def _acknowledged(conn, keys: list[str], marks: str, cur_fn, now: datetime, shadow: bool, ack_days: float,
                  due_nudge: bool) -> bool:
    since = store.iso(to_utc(now) - timedelta(days=float(ack_days)))
    acks = conn.execute(
        f"SELECT t.tick_id, max(f.recorded_at) AS at FROM offer_topics t JOIN feedback f ON f.offer_id = t.offer_id "
        f"WHERE t.topic IN ({marks}) AND t.shadow = ? AND f.label = 'useful' AND f.recorded_at >= ? "
        f"GROUP BY t.tick_id ORDER BY t.tick_id", (*keys, int(shadow), since)).fetchall()
    if not acks:
        return False
    cur = cur_fn()
    if _escalated(conn, keys, marks, shadow, cur, due_nudge):
        return False  # a nearer deadline than at the latest offer: one follow-up per bucket
    for tid, ack_at in acks:
        rows = conn.execute("SELECT topic, state FROM offer_topics WHERE tick_id = ?", (tid,)).fetchall()
        prior_keys = {r["topic"] for r in rows}
        prior_state = {r["topic"]: _json(r["state"]) for r in rows}
        if _reopened(conn, keys, prior_keys, ack_at) or _moved_nearer(prior_keys, prior_state, keys, cur):
            continue
        return True
    return False


def finds_today(conn, now: datetime, shadow: bool) -> int:
    """How many wider-search finds (not counts) were raised in the counted local day."""
    start = store.iso(to_utc(store.counted_day(conn, now)[0]))
    rows = conn.execute("SELECT topic, state FROM offer_topics WHERE shadow = ? AND created_at >= ? "
                        "AND topic LIKE 'mail:%'", (int(shadow), start)).fetchall()
    return len({r[0] for r in rows if (_json(r[1]).get("f") or {}).get("mail_check") in ("bill", "renewal", "deadline")})


def find_held(conn, item: dict | None, now: datetime, shadow: bool) -> bool:
    """Issue #28: a wider-search find stays in view for weeks and Ruby can't tell when it is dealt with, so it is raised
    once, whatever changes on the record. A spam or failed-check count comes back after a week, and only when it grew
    or the last mention is older than the search window. Mail that turns ordinary again (marked unread) stays held.
    Not held: one the user put off and is owed a check-in on."""
    if not isinstance(item, dict) or item.get("source") != "mail":
        return False
    row = conn.execute("SELECT created_at, state FROM offer_topics WHERE topic = ? AND shadow = ? "
                       "ORDER BY created_at DESC, id DESC LIMIT 1", (item.get("ref"), int(shadow))).fetchone()
    was = (_json(row[1]).get("f") or {}).get("mail_check") if row is not None else None
    if row is None or not (item.get("mail_check") or was):
        return False
    from . import commitments
    if commitments.due_open(conn, [item.get("ref")], now, shadow):
        return False
    age = to_utc(now) - to_utc(store.parse_iso(row[0]))
    if "matches" not in item:
        return age < timedelta(days=FIND_DAYS)
    last = (_json(row[1]).get("f") or {}).get("matches")
    grew = not isinstance(last, int) or item["matches"] > last
    return age < timedelta(days=7) or (age < timedelta(days=30) and not grew)


def block_reason(conn, *, item: dict, trigger: str | None, records: list, now: datetime, shadow: bool,
                 cooldown_days: float, mute_days: float, ack_days: float = 0, ack_due_nudge: bool = True,
                 related=None, max_followups: int = 0, thread_days: float = DEFAULT_THREAD_DAYS) -> str | None:
    keys = topic_keys(item, trigger, related)
    if not keys:
        return None
    marks = ",".join("?" * len(keys))
    if mute_days > 0:
        since = store.iso(to_utc(now) - timedelta(days=float(mute_days)))
        hit = conn.execute(
            f"SELECT 1 FROM offer_topics t JOIN feedback f ON f.offer_id = t.offer_id WHERE t.topic IN ({marks}) "
            f"AND t.shadow = ? AND f.label = 'not_useful' AND f.recorded_at >= ? LIMIT 1",
            (*keys, int(shadow), since)).fetchone()
        if hit is not None:
            return "muted"
    memo: dict = {}

    def cur_fn() -> dict:
        if "cur" not in memo:
            memo["cur"] = current_state(keys, records, now)
        return memo["cur"]

    def cap() -> str | None:  # S14.4: at most ``max_followups`` follow-ups per topic per local day (0 = off)
        days = thread_days if thread_days and thread_days > 0 else DEFAULT_THREAD_DAYS
        if max_followups and max_followups > 0 and \
                _followups_today(conn, keys, marks, now, shadow, days) >= int(max_followups):
            return "followup_cap"
        return None

    from . import commitments  # S14.4: an owed check-in (passed commitment, item still open) is not cooled down
    if commitments.due_open(conn, keys, now, shadow):
        return cap()
    if find_held(conn, item, now, shadow):
        return "cooldown"
    if ack_days > 0 and _acknowledged(conn, keys, marks, cur_fn, now, shadow, min(float(ack_days), MAX_ACK_DAYS),
                                      bool(ack_due_nudge)):
        return "acknowledged"
    if cooldown_days <= 0:
        return cap()
    since = store.iso(to_utc(now) - timedelta(days=float(cooldown_days)))
    ticks = [(r[0], r[1]) for r in conn.execute(
        f"SELECT tick_id, max(created_at) FROM offer_topics WHERE topic IN ({marks}) AND shadow = ? AND created_at >= ? "
        f"GROUP BY tick_id", (*keys, int(shadow), since))]
    if not ticks:
        return cap()
    cur = cur_fn()
    own = (item or {}).get("ref")
    for tid, at in ticks:
        rows = conn.execute("SELECT topic, state FROM offer_topics WHERE tick_id = ?", (tid,)).fetchall()
        prior_keys = {r["topic"] for r in rows}
        prior_state = {r["topic"]: _json(r["state"]) for r in rows}
        if _reopened(conn, keys, prior_keys, at):  # S14.4: the item came back after that offer
            continue
        if not _material(prior_keys, prior_state, keys, own, cur):
            return "cooldown"
    return cap()


def record(conn, *, tick_id: str, offer_id: int | None, item: dict, trigger: str | None, records: list,
           now: datetime, shadow: bool, related=None, work_taint: bool | None = None) -> int:
    """Remember the topic of an offer that reached the user (idempotent per tick + key).

    ``work_taint`` (R6 r4, review R3 finding 1, owner decision 3): whether the model call that wrote the
    offer's text saw WORK content; stored in each row's state as ``"u": 0 | 1`` (no schema change) so a later prompt
    that replays this text (``threads``) or a later reader (``sender.offer_taint``) knows it. None = not stored; a row
    without ``"u"`` is read as WORK (unknown = WORK)."""
    keys = topic_keys(item, trigger, related)
    cur = current_state(keys, records, now)
    n = 0
    for k in keys:
        state = dict(cur[k], u=int(bool(work_taint))) if work_taint is not None else cur[k]
        n += conn.execute("INSERT OR IGNORE INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) "
                          "VALUES (?,?,?,?,?,?)", (str(tick_id), offer_id, k, json.dumps(state, sort_keys=True),
                                                   int(shadow), store.iso(now))).rowcount
    return n


def offer_work(conn, offer_id) -> bool:
    """R6 r4: was this earlier offer's text written from WORK content? Its lane is ``work``, or the taint stored with its
    topic rows (``"u"``, :func:`record`) says so; no offer, no row with ``"u"`` (an offer from before R6 r4) or any
    error -> True (unknown = WORK, fail closed)."""
    try:
        if offer_id is None:
            return True
        row = conn.execute("SELECT lane FROM offers WHERE id = ?", (offer_id,)).fetchone()
        if row is None or row[0] == "work":
            return True
        marks = [_json(r[0]).get("u") for r in conn.execute("SELECT state FROM offer_topics WHERE offer_id = ?",
                                                           (offer_id,))]
        marks = [m for m in marks if m is not None]
        return not marks or any(bool(m) for m in marks)
    except Exception:  # noqa: BLE001
        return True
