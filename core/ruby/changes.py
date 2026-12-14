"""Change observation and the deferral record feature (S14, spec §17). Generic: no source-specific action, no tick or
acting branch on a count, nothing derived from a count is ever written as a learned fact.

**Observe** (dream stage ``observe``, database stage, no model; :func:`observe`). Reads Ruby's own ``tick_snapshots``
captured after the stored watermark (``change_state``), in capture order, at most ``observe.max_snapshots`` per night
(the rest the next night), and compares each *tracked* item with the state last recorded for it in ``item_history``.
The dream runs the stage inside one transaction with its ``done`` row, so watermark and counters commit together: a
crash re-runs the stage and nothing is counted twice; a skipped night is caught up by the next one.

*Tracked:* ``todoist`` records in lane personal / business that say ``recurring: false``. *Not tracked* (distinct refs
tallied in ``skipped``): WORK-lane, ``local_only`` and ``pointer_only`` records, Reminders, calendar events, recurring
and recurrence-unknown tasks.

A **deferral** = the item's due day is later than the due day last recorded for it, and that recorded day was no
later than ``grace_days`` after the local date Ruby last saw the item (a same-day push of a due / overdue task, a push
the evening before, a push beyond the collector window that comes back later — not early replanning). Not a deferral:
a move Ruby's hands executed or undid between the two observations (``ruby_moves``); a **sweep** (>= ``sweep_min``
items deferred in one observation interval -> one ``sweeps`` count, no per-item count).

``item_history`` is text-free: refs, dates, counts, a priority enum and a 12-hex hash of the project name.
``self_changes`` (counts only; read by a later weekly audit) gets, per local date x change kind x lane x actor, the
observation intervals with such a change (``events``) and the item changes (``items``) for the four kinds in
``CHANGE_KINDS``. Actor ``ruby`` = executed through hands; ``outside`` = anything else.

**Annotate** (:func:`annotate`, read-only, called by the tick). ``judge.json`` ``deferrals``: ``observe`` (default)
leaves the records untouched; ``hint`` adds ``deferrals: N`` to a tracked record when N >= ``deferral_min`` and its
last deferral is within ``deferral_recent_days`` — unless the generic per-topic cooldown / feedback mute
(``ruby.cooldown``, spec §7) would hold an offer on that item right now. ``deferrals`` is not a decision field.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta

from . import cooldown, patterns, store
from .schedule import to_local, to_utc

SOURCE = "todoist"
TRACKED_LANES = ("personal", "business")
MODES = ("observe", "hint")
FIELD = "deferrals"
CHANGE_KINDS = ("todoist.due_later", "todoist.due_earlier", "todoist.priority_changed", "todoist.project_changed")
ACTORS = ("outside", "ruby")
DEFAULTS = {"max_snapshots": 2000, "grace_days": 1, "sweep_min": 10, "forget_days": 90}
RANGES = {"max_snapshots": (10, 20000), "grace_days": (0, 7), "sweep_min": (2, 100), "forget_days": (14, 365)}
HISTORY_COLUMNS = ("ref", "source", "lane", "first_seen", "last_seen", "last_due", "last_priority", "last_group",
                   "deferrals", "last_deferred_at", "ruby_moves")
SELF_CHANGE_COLUMNS = ("local_date", "change_kind", "detail", "lane", "actor", "events", "items")
MAX_VALUE_CHARS = 40
SKIP_REASONS = ("work", "local_only", "pointer_only", "lane", "reminders", "calendar", "recurring",
                "recurrence_unknown", "bad_ref")


def is_count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def skip_reason(rec) -> str | None:
    """None = tracked; else why not (only todoist / reminders / calendar records are tallied at all)."""
    if not isinstance(rec, dict):
        return "bad_ref"
    src = rec.get("source")
    if src == "reminders":
        return "reminders"
    if src == "calendar":
        return "calendar"
    if src != SOURCE:
        return "other"
    ref = rec.get("ref")
    if not isinstance(ref, str) or not ref or len(ref) > MAX_VALUE_CHARS:
        return "bad_ref"
    if rec.get("lane") == "work":
        return "work"
    if rec.get("local_only"):
        return "local_only"
    if rec.get("pointer_only"):
        return "pointer_only"
    if rec.get("lane") not in TRACKED_LANES:
        return "lane"
    if rec.get("recurring") is True:
        return "recurring"
    if rec.get("recurring") is not False:
        return "recurrence_unknown"
    return None


def group_hash(project) -> str | None:
    p = str(project or "").strip().casefold()
    return hashlib.sha256(p.encode()).hexdigest()[:12] if p else None


def _priority(v) -> str | None:
    return v if isinstance(v, str) and len(v) <= 4 else None


def _local_date(at: str) -> date:
    return to_local(datetime.fromisoformat(at)).date()


def _watermark(conn) -> tuple[str, str] | None:
    row = conn.execute("SELECT watermark FROM change_state WHERE id = 1").fetchone()
    if row is None or not row["watermark"]:
        return None
    at, _, tick_id = str(row["watermark"]).partition("|")
    return at, tick_id


def _hands_moves(conn) -> dict[str, list[str]]:
    """task id -> [executed_at / undone_at timestamps] of hands actions (text-free plans)."""
    out: dict[str, list[str]] = {}
    for r in conn.execute("SELECT plan, executed_at, undone_at FROM proposals WHERE executed_at IS NOT NULL "
                          "OR undone_at IS NOT NULL"):
        try:
            plan = json.loads(r["plan"])
        except (TypeError, ValueError):
            continue
        for t in plan if isinstance(plan, list) else []:
            if isinstance(t, dict) and t.get("id") is not None:
                out.setdefault(str(t["id"]), []).extend(x for x in (r["executed_at"], r["undone_at"]) if x)
    return out


def _ruby_moved(moves: dict, ref: str, since: str, until: str) -> bool:
    tid = ref.partition(":")[2]
    lo, hi = to_utc(datetime.fromisoformat(since)), to_utc(datetime.fromisoformat(until))
    return any(lo < to_utc(datetime.fromisoformat(t)) <= hi for t in moves.get(tid, ()))


def observe(conn, cfg: dict, now: datetime) -> dict:
    """One observe pass. The caller (``dream._run_stage``) owns the transaction. -> counts (text-free)."""
    c = {**DEFAULTS, **(cfg or {})}
    counts = {"snapshots": 0, "deferrals": 0, "sweeps": 0, "ruby_moves": 0, "new_items": 0, "forgotten": 0,
              "changes": dict.fromkeys(CHANGE_KINDS, 0), "skipped": {}, "remaining": False}
    wm = _watermark(conn)
    q = "SELECT tick_id, captured_at, records FROM tick_snapshots WHERE captured_at <= ?"
    args: list = [store.iso(now)]
    if wm is not None:
        q += " AND (captured_at > ? OR (captured_at = ? AND tick_id > ?))"
        args += [wm[0], wm[0], wm[1]]
    rows = conn.execute(q + " ORDER BY captured_at, tick_id LIMIT ?", (*args, int(c["max_snapshots"]) + 1)).fetchall()
    if len(rows) > int(c["max_snapshots"]):
        rows, counts["remaining"] = rows[: int(c["max_snapshots"])], True
    if not rows and conn.execute("SELECT 1 FROM tick_snapshots LIMIT 1").fetchone() is None:
        counts["no_snapshots"] = True
    hist = {r["ref"]: dict(r) for r in conn.execute("SELECT * FROM item_history")}
    dirty: set[str] = set()
    moves = _hands_moves(conn) if rows else {}
    skipped: dict[str, set] = {}
    grace, sweep_min = int(c["grace_days"]), int(c["sweep_min"])
    for snap in rows:
        at = snap["captured_at"]
        counts["snapshots"] += 1
        try:
            recs = json.loads(snap["records"])
        except (TypeError, ValueError):
            recs = []
        seen: set[str] = set()
        deferred: list[dict] = []
        changes: dict[tuple, int] = {}
        for rec in recs if isinstance(recs, list) else []:
            why = skip_reason(rec)
            if why is not None:
                if why != "other":
                    skipped.setdefault(why, set()).add(str(rec.get("ref")) if isinstance(rec, dict) else "?")
                continue
            ref = rec["ref"]
            if ref in seen:
                continue
            seen.add(ref)
            due = patterns._day(rec.get("due"))
            pri, grp, lane = _priority(rec.get("priority")), group_hash(rec.get("project")), rec["lane"]
            row = hist.get(ref)
            if row is None:
                hist[ref] = {"ref": ref, "source": SOURCE, "lane": lane, "first_seen": at, "last_seen": at,
                             "last_due": due.isoformat() if due else None, "last_priority": pri, "last_group": grp,
                             "deferrals": 0, "last_deferred_at": None, "ruby_moves": 0}
                dirty.add(ref)
                counts["new_items"] += 1
                continue
            prev = date.fromisoformat(row["last_due"]) if row["last_due"] else None
            ruby = _ruby_moved(moves, ref, row["last_seen"], at)
            actor = "ruby" if ruby else "outside"
            if prev and due and due != prev:
                kind = "todoist.due_later" if due > prev else "todoist.due_earlier"
                changes[(kind, lane, actor)] = changes.get((kind, lane, actor), 0) + 1
                if due > prev and ruby:
                    row["ruby_moves"] += 1
                    counts["ruby_moves"] += 1
                elif due > prev and prev <= _local_date(row["last_seen"]) + timedelta(days=grace):
                    deferred.append(row)
            if pri and row["last_priority"] and pri != row["last_priority"]:
                k = ("todoist.priority_changed", lane, actor)
                changes[k] = changes.get(k, 0) + 1
            if grp and row["last_group"] and grp != row["last_group"]:
                k = ("todoist.project_changed", lane, actor)
                changes[k] = changes.get(k, 0) + 1
            row.update(last_seen=at, lane=lane, last_due=due.isoformat() if due else row["last_due"],
                       last_priority=pri or row["last_priority"], last_group=grp or row["last_group"])
            dirty.add(ref)
        if len(deferred) >= sweep_min:
            counts["sweeps"] += 1
        else:
            for row in deferred:
                row["deferrals"] += 1
                row["last_deferred_at"] = at
                counts["deferrals"] += 1
        day = _local_date(at).isoformat()
        for (kind, lane, actor), n in sorted(changes.items()):
            counts["changes"][kind] += n
            conn.execute("INSERT INTO self_changes(local_date, change_kind, detail, lane, actor, events, items) "
                         "VALUES (?,?,'',?,?,1,?) ON CONFLICT(local_date, change_kind, detail, lane, actor) DO UPDATE "
                         "SET events = events + 1, items = items + excluded.items", (day, kind, lane, actor, n))
    for ref in sorted(dirty):
        r = hist[ref]
        conn.execute(f"INSERT OR REPLACE INTO item_history({', '.join(HISTORY_COLUMNS)}) VALUES "
                     f"({','.join('?' * len(HISTORY_COLUMNS))})", tuple(r[k] for k in HISTORY_COLUMNS))
    cutoff = store.iso(to_utc(now) - timedelta(days=int(c["forget_days"])))
    counts["forgotten"] = conn.execute("DELETE FROM item_history WHERE last_seen < ?", (cutoff,)).rowcount
    if rows:
        last = rows[-1]
        conn.execute("INSERT INTO change_state(id, watermark, updated_at) VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE "
                     "SET watermark = excluded.watermark, updated_at = excluded.updated_at",
                     (f"{last['captured_at']}|{last['tick_id']}", store.iso(now)))
    counts["skipped"] = {k: len(v) for k, v in sorted(skipped.items())}
    counts["tracked"] = conn.execute("SELECT count(*) FROM item_history").fetchone()[0]
    return counts


# ---------- the record feature (read-only) ----------

def _recent(row, now: datetime, days: float) -> bool:
    if not row["last_deferred_at"]:
        return False
    return to_utc(datetime.fromisoformat(row["last_deferred_at"])) >= to_utc(now) - timedelta(days=float(days))


def annotate(conn, records: list, jcfg: dict, now: datetime, *, shadow: bool) -> list:
    """``hint`` mode: a copy of ``records`` with ``deferrals: N`` on the qualifying tracked records; ``observe``:
    ``records`` itself. Reads only ``item_history`` and the generic cooldown tables."""
    if (jcfg or {}).get("deferrals", "observe") != "hint" or not records:
        return records
    refs = [r["ref"] for r in records if skip_reason(r) is None]
    if not refs:
        return records
    marks = ",".join("?" * len(refs))
    rows = {r["ref"]: r for r in conn.execute(f"SELECT * FROM item_history WHERE ref IN ({marks}) AND deferrals >= ?",
                                              (*refs, int(jcfg["deferral_min"])))}
    out = []
    for r in records:
        row = rows.get(r.get("ref")) if isinstance(r, dict) and skip_reason(r) is None else None
        if row is not None and _recent(row, now, jcfg["deferral_recent_days"]) and cooldown.block_reason(
                conn, item=r, trigger=None, records=records, now=now, shadow=shadow,
                cooldown_days=float(jcfg["cooldown_days"]), mute_days=float(jcfg["mute_days"])) is None:
            r = {**r, FIELD: int(row["deferrals"])}
        out.append(r)
    return out


def muted(conn, ref: str, now: datetime, mute_days: float) -> bool:
    """The generic feedback mute (``ruby.cooldown``) on this item, live or shadow."""
    return any(cooldown.block_reason(conn, item={"ref": ref}, trigger=None, records=[], now=now, shadow=s,
                                     cooldown_days=0, mute_days=float(mute_days)) == "muted" for s in (False, True))


# ---------- read-out ----------

def _latest_titles(conn, refs: set) -> dict:
    out: dict = {}
    for s in conn.execute("SELECT records FROM tick_snapshots ORDER BY captured_at DESC LIMIT 1"):
        try:
            recs = json.loads(s["records"])
        except (TypeError, ValueError):
            recs = []
        for r in recs if isinstance(recs, list) else []:
            if isinstance(r, dict) and r.get("ref") in refs and r.get("title"):
                out[r["ref"]] = str(r["title"])
    return out


def listing(conn, now: datetime, jcfg: dict, *, titles: bool = False) -> dict:
    """Tracked items (most deferred first) + the latest observe counts — for ``rubyctl deferrals``."""
    dmin = int(jcfg.get("deferral_min", 3))
    items = []
    for r in conn.execute("SELECT * FROM item_history ORDER BY deferrals DESC, last_deferred_at DESC, ref"):
        items.append({"ref": r["ref"], "lane": r["lane"], "deferrals": r["deferrals"],
                      "last_deferred_at": r["last_deferred_at"], "ruby_moves": r["ruby_moves"],
                      "last_due": r["last_due"], "first_seen": r["first_seen"], "last_seen": r["last_seen"],
                      "at_or_above": r["deferrals"] >= dmin,
                      "muted": muted(conn, r["ref"], now, jcfg.get("mute_days", cooldown.DEFAULT_MUTE_DAYS))})
    if titles:
        names = _latest_titles(conn, {i["ref"] for i in items})
        for i in items:
            i["title"] = names.get(i["ref"])
    return {"mode": jcfg.get("deferrals", "observe"), "deferral_min": dmin, "tracked": len(items),
            "at_or_above": sum(1 for i in items if i["at_or_above"]), "last_observe": last_observe(conn),
            "items": items}


def last_observe(conn) -> dict | None:
    row = conn.execute("SELECT night, status, reason, counts FROM dream_stages WHERE stage = 'observe' "
                       "ORDER BY night DESC LIMIT 1").fetchone()
    if row is None:
        return None
    try:
        c = json.loads(row["counts"]) if row["counts"] else {}
    except (TypeError, ValueError):
        c = {}
    return {"night": row["night"], "status": row["status"], "reason": row["reason"],
            **{k: c.get(k) for k in ("snapshots", "deferrals", "sweeps", "ruby_moves", "skipped", "no_snapshots",
                                     "remaining")}}


def summary(conn, jcfg: dict) -> dict:
    """``metrics/daily.json`` ``changes`` (counts only)."""
    dmin = int(jcfg.get("deferral_min", 3))
    tracked = conn.execute("SELECT count(*) FROM item_history").fetchone()[0]
    above = conn.execute("SELECT count(*) FROM item_history WHERE deferrals >= ?", (dmin,)).fetchone()[0]
    last = last_observe(conn) or {}
    return {"mode": jcfg.get("deferrals", "observe"), "tracked": tracked, "at_or_above": above,
            "deferral_min": dmin, "night": last.get("night"), "status": last.get("status"),
            "deferrals": last.get("deferrals") or 0, "sweeps": last.get("sweeps") or 0,
            "ruby_moves": last.get("ruby_moves") or 0, "skipped": last.get("skipped") or {}}
