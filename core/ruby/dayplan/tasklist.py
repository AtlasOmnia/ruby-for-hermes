"""Issue #37: which task list the day plan uses, and what one read of it may prove (``ruby.task_contract``).

The day plan reads exactly ONE task list per tick, from the snapshot it already builds:

* a host-selected provider-neutral list (``ruby.task_sources``: TickTick, Hermes Kanban, any reviewed adapter,
  coverage marked ``task_contract``) when one is in the snapshot;
* else the legacy ``todoist`` collector when it is configured (so a Todoist user's plan is unchanged, even with
  Reminders also switched on);
* else the legacy ``reminders`` collector.

Nothing here is specific to one app beyond those three legacy names: any list whose records carry a ref, a title and
a lane, and whose coverage says whether the read worked, meets the minimum (:func:`read`).

Which tasks the model sees: every open task with a due date (as before), plus undated tasks the user picked for
TODAY in Ruby Controls or ``rubyctl dayplan pick`` (:func:`pick`). A pick is valid for that local day only.

What a read proves (:func:`absence_closes`): a planned task missing from the list counts as done only when that list's
read could vouch for it. A provider-neutral list must have returned its complete open set (``TaskRead.can_infer_
absence``: complete, not windowed, the exact same source). Todoist keeps its existing rule (an error-free read of
the window it always read) so Todoist plans work as before; Reminders and windowed lists never close a task by its
absence -- the user replies ``done``. A failed or partial read never marks a task done.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .. import store
from ..task_contract import Task, TaskCapabilities, TaskRead

LEGACY = ("todoist", "reminders")      # the collectors.json task lists, in the order the plan prefers them
TABLE = "dayplan_tasks"                # lazily created by its writers (see :func:`_ensure`); no store migration
KEEP_DAYS = 2                          # undated tasks not seen for this long are forgotten
MAX_PICKS = 20
_MINIMUM = dict(read_open=True, stable_ids=True, titles=True, privacy=True, read_outcome=True)


def _coverage(snap: dict) -> list:
    return [c for c in (snap.get("coverage") or ()) if isinstance(c, dict) and isinstance(c.get("source"), str)]


def selected(snap: dict) -> str | None:
    """The one task list (its record / coverage ``source``) the plan uses this tick, or None."""
    from ..task_sources import CONTRACT
    cov = _coverage(snap)
    contract = sorted({c["source"] for c in cov if c.get("task_contract") == CONTRACT})
    if contract:
        return contract[0] if len(contract) == 1 else None     # more than one list at a time is not supported
    for source in LEGACY:
        if any(c["source"] == source for c in cov):
            return source
    return None


def _row(snap: dict, source: str | None) -> dict | None:
    rows = [c for c in _coverage(snap) if c["source"] == source]
    return rows[0] if len(rows) == 1 else None


def records(snap: dict, source: str | None) -> list:
    return [r for r in (snap.get("records") or ()) if isinstance(r, dict) and source and r.get("source") == source]


def capabilities(snap: dict, source: str | None) -> TaskCapabilities:
    """What this read of the list can show. Legacy lists and provider-neutral lists both meet the minimum; only a
    complete, unwindowed provider-neutral read declares its whole open set."""
    from ..task_sources import CONTRACT
    cov = _row(snap, source)
    if cov is None:
        return TaskCapabilities()
    contract = cov.get("task_contract") == CONTRACT
    dated = any(r.get("due") for r in records(snap, source))
    return TaskCapabilities(**_MINIMUM, due_dates=source in LEGACY or dated,
                            priorities=source == "todoist" or (contract and any(r.get("priority") for r in
                                                                                records(snap, source))),
                            complete_open_set=contract and cov.get("windowed") is not True)


def _due(value):
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.utcoffset() is not None else None
    except ValueError:
        return None


def read(snap: dict, source: str | None) -> TaskRead:
    """The list's read in the task contract's terms. ``failed``: no coverage row or not OK (no items);
    ``partial``: OK with an error (cut pages) or a provider-neutral answer that is not complete;
    ``complete``: the rest. Legacy lists always read a window of due dates (``windowed``)."""
    from ..task_sources import CONTRACT
    cov = _row(snap, source)
    if cov is None or cov.get("ok") is not True:
        return TaskRead(source=source or "none", state="failed", items=())
    contract = cov.get("task_contract") == CONTRACT
    windowed = (not contract) or cov.get("windowed") is True
    partial = bool(cov.get("error")) or (contract and cov.get("complete") is not True and not windowed)
    items, seen = [], set()
    for r in records(snap, source):
        ref, title, lane = r.get("ref"), r.get("title"), r.get("lane")
        if (not isinstance(ref, str) or ref in seen or not isinstance(title, str) or not title.strip()
                or lane not in ("personal", "business", "work")):
            partial = True             # an item below the minimum is left out; the read no longer vouches for all
            continue
        seen.add(ref)
        items.append(Task(id=ref, title=title, lane=lane, local_only=r.get("local_only") is True,
                          due=_due(r.get("due"))))
    return TaskRead(source=source, state="partial" if partial else "complete", items=tuple(items),
                    windowed=windowed)


def absence_closes(snap: dict, source: str | None) -> bool:
    """May a planned task that is missing from this read be closed as done?"""
    cov = _row(snap, source)
    if source == "todoist":            # the existing Todoist rule, now only on an error-free read
        return cov is not None and cov.get("ok") is True and not cov.get("error")
    got = read(snap, source)
    return got.can_infer_absence(capabilities(snap, source), source=source)


def open_reader(ccfg: dict | None, collectors):
    """The whole-open-set reader that feeds the Reminders list's undated reminders (issue #39's
    ``collectors.apple_events.read_open_reminders``), or None. Injected collectors (tests, harnesses) bring their own
    ``reminders_open``; otherwise only the built-in Apple reader (``"apple_reader": "builtin"``, no Almanac test
    folder) has one. Almanac's reader keeps today's dated-only list."""
    if collectors is not None:
        return collectors.get("reminders_open")
    from ..collectors import apple_events
    alm = (ccfg or {}).get("almanac") or {}
    if (ccfg or {}).get("apple_reader") != apple_events.READER or alm.get("json_dir") is not None:
        return None
    return apple_events.read_open_reminders


def with_open_reminders(snap: dict, ccfg: dict | None, now: datetime, read) -> dict:
    """The snapshot with the Reminders list's UNDATED open reminders added, so they can be picked for today (dated
    ones stay exactly as the window collector read them). Only when Reminders is the plan's list and its window read
    worked; a failed open read adds nothing, and a partial one adds what it returned. Coverage is never changed, so
    no read here can close a task by its absence (Reminders never does). Same refs, lanes and clipping as the
    collector; an ignored list stays out (``read_open_reminders`` drops it)."""
    from ..collectors import base
    if read is None or selected(snap) != "reminders":
        return snap
    cov = _row(snap, "reminders")
    if cov is None or cov.get("ok") is not True:
        return snap
    section = dict((ccfg or {}).get("reminders") or {})
    try:
        base.admit(section)
        got = read(section)
    except Exception:  # noqa: BLE001 — the pick list is a convenience; the plan never depends on it
        return snap
    if not isinstance(got, dict) or got.get("state") not in ("complete", "partial"):
        return snap
    have = {r.get("ref") for r in records(snap, "reminders")}
    fetched, added = base.stamp(now), []
    for it in got.get("items") or ():
        if not isinstance(it, dict) or it.get("due") is not None or not isinstance(it.get("id"), str) or not it["id"]:
            continue
        ref, lane, title = f"reminder:{it['id']}", it.get("lane"), base.clip(it.get("title"))
        if ref in have or lane not in ("personal", "business", "work") or not title:
            continue
        fields = {"title": title, "due": None, "due_has_time": False, "overdue": False}
        if lane != "work":
            fields["list"] = base.clip(it.get("list"), 80)
        added.append(base.record(lane, "reminders", ref, fetched, **fields))
        have.add(ref)
    if not added:
        return snap
    from .. import snapshot
    recs = sorted([*snap["records"], *added], key=lambda r: (str(r.get("source")), str(r.get("ref"))))
    by_lane = dict.fromkeys(base.LANES, 0)
    for r in recs:
        by_lane[r["lane"]] = by_lane.get(r["lane"], 0) + 1
    return {**snap, "records": recs, "total": len(recs), "by_lane": by_lane, "hash": snapshot.decision_hash(recs)}


def plan_records(conn, snap: dict, source: str | None, local_date: str) -> list:
    """The task records the model may plan today: every dated open task, and undated ones picked for today."""
    recs = records(snap, source)
    undated = [r for r in recs if not r.get("due")]
    if not undated:
        return recs
    chosen = picked(conn, local_date)
    return [r for r in recs if r.get("due") or r.get("ref") in chosen]


# ---------- undated tasks and today's picks (Ruby Controls / rubyctl dayplan pick) ----------

def _ensure(conn) -> None:
    conn.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (ref TEXT PRIMARY KEY, source TEXT NOT NULL, "
                 "title TEXT NOT NULL, lane TEXT NOT NULL, seen_at TEXT NOT NULL, picked_on TEXT, picked_at TEXT)")


def _present(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone() \
        is not None


def remember(conn, snap: dict, source: str | None, now: datetime) -> int:
    """Keep the list's undated open tasks (ref, title, lane) so the user can pick from them without Ruby reading
    the list again. Only a read that worked updates it; a task is forgotten after :data:`KEEP_DAYS` unseen."""
    got = read(snap, source)
    if got.state == "failed":
        return 0
    undated = [t for t in got.items if t.due is None]
    if not undated and not _present(conn):
        return 0
    _ensure(conn)
    at = store.iso(now)
    for t in undated:
        conn.execute(f"INSERT INTO {TABLE}(ref, source, title, lane, seen_at) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(ref) DO UPDATE SET source = excluded.source, title = excluded.title, "
                     "lane = excluded.lane, seen_at = excluded.seen_at", (t.id, got.source, t.title[:200], t.lane, at))
    cutoff = store.iso(now - timedelta(days=KEEP_DAYS))
    conn.execute(f"DELETE FROM {TABLE} WHERE seen_at < ? OR source != ?", (cutoff, got.source))
    return len(undated)


def choices(conn) -> list[dict]:
    """The undated tasks the user can pick from: ``[{ref, title, lane, picked_on}]``, by title."""
    if not _present(conn):
        return []
    return [dict(r) for r in conn.execute(f"SELECT ref, title, lane, picked_on FROM {TABLE} ORDER BY title, ref")]


def picked(conn, local_date: str) -> set:
    if not _present(conn):
        return set()
    return {r[0] for r in conn.execute(f"SELECT ref FROM {TABLE} WHERE picked_on = ?", (local_date,))}


class PickError(ValueError):
    pass


def pick(conn, refs, *, local_date: str, now: datetime) -> list:
    """Replace today's picks with ``refs`` (each one a remembered undated task). ``[]`` clears them. A pick is for
    ``local_date`` only. Raises :class:`PickError` for an unknown ref or too many."""
    refs = list(dict.fromkeys(str(r) for r in refs))
    if len(refs) > MAX_PICKS:
        raise PickError(f"at most {MAX_PICKS} tasks a day")
    known = {c["ref"] for c in choices(conn)}
    unknown = [r for r in refs if r not in known]
    if unknown:
        raise PickError("not a task Ruby can offer today: " + ", ".join(unknown[:3]))
    if not refs and not _present(conn):
        return []
    _ensure(conn)
    at = store.iso(now)
    conn.execute(f"UPDATE {TABLE} SET picked_on = NULL, picked_at = NULL WHERE picked_on = ?", (local_date,))
    for r in refs:
        conn.execute(f"UPDATE {TABLE} SET picked_on = ?, picked_at = ? WHERE ref = ?", (local_date, at, r))
    return refs


def picks_newer_than(conn, local_date: str, since: str | None) -> bool:
    """A pick for ``local_date`` saved after ``since`` (an ISO time; None = any pick)."""
    if not _present(conn):
        return False
    row = conn.execute(f"SELECT max(picked_at) FROM {TABLE} WHERE picked_on = ?", (local_date,)).fetchone()
    latest = row[0] if row else None
    return latest is not None and (since is None or store.parse_iso(latest) > store.parse_iso(since))
