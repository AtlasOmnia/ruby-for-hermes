"""Coverage: missed scheduled checks, per-source coverage and one compact fault line.

Ruby only ever evaluates the *current* slot (``ruby.tick``), so a laptop asleep / powered off / a cron that did not fire
leaves silent holes. This module finds them *after the fact* and never replays them: it only reads ``ticks`` and writes
its own lazy ``planning_gaps_*`` tables; it never writes a tick row, never calls judgment and never sends.

- Expected slots (:func:`scan`): every real 30-minute cron grid point (UTC arithmetic, so a spring-forward hour has no
  points and a fall-back hour's two passes share one slot key) is mapped through the controls in force at that
  instant (``policy(at)`` -> an object shaped like :class:`ruby.controls.Effective`; default
  ``controls.effective(data, at)``): closed hours and off-band points (overnight, weekend 08:00) are not expected; an
  ``off`` rule (checks disabled) or an extra quiet window (DND) is an intentional skip. Points are grouped by the same
  slot key the tick would write (``schedule.slot_in``), so a slower checks level groups 90-minute slots.
- A slot is judged once, when its last fire has passed: ``ran`` (an evaluated tick, ``store.CONSUMED_DECISIONS`` or
  ``interval_not_due``), ``held`` / ``dnd`` (a HOLD / DND row), ``attempted`` (ticks ran but none evaluated:
  failed / lease / skipped, cause = that decision), ``off`` / ``dnd`` (no row, every point intentional) or ``missed``
  (no row at all, cause ``no_tick``). Judged slots never change; a watermark makes rescans idempotent; the scan looks
  back at most :data:`MAX_LOOKBACK`. The first scan only sets the watermark (no evidence of what came before).
- Verified recovery: a fault's ``recovered_at`` is the first *evaluated* tick after it ends; a stretch without checks is
  never recovery. Faults sharing a ``recovered_at`` (or all still open) form one coalesced gap.
- Sources (:func:`observe_sources`): per enabled source, from the tick's own snapshot coverage: ``ok``, ``failing``
  (cause from a fixed vocabulary; raw collector errors are never stored), ``missing`` (enabled but absent from a
  snapshot: no evidence is not ok), ``disabled`` (no longer enabled: closes without counting as recovered). A tick
  without a snapshot is neutral. Recovery is only an ``ok`` coverage entry after a bad episode.
- :func:`fault_line` / :func:`summary`: read-only, fixed vocabulary, Ruby local times, one line of at most
  :data:`LINE_MAX` characters coalescing gaps (last 24 h), open source faults and a verified model outage
  (``outage.view``).

Writes run inside a SAVEPOINT on the caller's connection: never ``commit()``; inside a caller transaction they stay
part of it. :func:`step` is the tick hook and never raises.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from . import hours as H
from . import outage, schedule, store

MAX_LOOKBACK = timedelta(days=7)
WINDOW = timedelta(hours=24)
GRID = timedelta(minutes=30)
REACH = timedelta(hours=3)            # longest checks interval (180 min): how far a slot can span
LINE_MAX = 200
FAULTS = ("missed", "attempted")
INTENTIONAL = ("held", "dnd", "off")
RAN = store.CONSUMED_DECISIONS + ("interval_not_due",)
ATTEMPT_CAUSES = ("failed", "lease", "skipped_source", "skipped_offline", "skipped_busy")
SOURCE_ORDER = ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail", "notes_obsidian",
                "notes_apple")
SOURCE_CAUSES = {"timeout": "timeout", "calendar_unavailable": "upstream", "bad_collector_result": "bad_result"}

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS planning_gaps_meta (id INTEGER PRIMARY KEY CHECK (id = 1), watermark TEXT NOT NULL, "
    "updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS planning_gaps_slots (slot_key TEXT PRIMARY KEY, start_at TEXT NOT NULL, "
    "end_at TEXT NOT NULL, status TEXT NOT NULL, cause TEXT, rows INTEGER NOT NULL DEFAULT 0, "
    "detected_at TEXT NOT NULL, recovered_at TEXT)",
    "CREATE TABLE IF NOT EXISTS planning_gaps_sources (source TEXT PRIMARY KEY, state TEXT NOT NULL, since TEXT, "
    "cause TEXT, bad_checks INTEGER NOT NULL DEFAULT 0, last_ok_at TEXT, last_bad_at TEXT, recovered_at TEXT, "
    "updated_at TEXT NOT NULL)",
)


def ensure(conn) -> None:
    for sql in _SCHEMA:
        conn.execute(sql)


class _Savepoint:
    """Atomic block on the caller's connection that never commits a caller transaction."""

    def __init__(self, conn, name: str):
        self.conn, self.name = conn, name

    def __enter__(self):
        self.conn.execute(f"SAVEPOINT {self.name}")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.conn.execute(f"ROLLBACK TO {self.name}")
        self.conn.execute(f"RELEASE {self.name}")
        return False


def _utc(dt: datetime) -> datetime:
    return schedule.to_utc(dt)


def _floor(dt: datetime) -> datetime:
    u = _utc(dt)
    return u.replace(minute=u.minute - u.minute % 30, second=0, microsecond=0)


def _rows(conn, sql: str, args=()) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    except Exception as exc:  # noqa: BLE001 — no table yet: nothing recorded
        if "no such table" in str(exc):
            return []
        raise


def default_policy(data):
    from . import controls
    return lambda at: controls.effective(data, at)


# ---------- expected slots ----------

def _point(eff, g: datetime):
    """(slot_key, kind) the tick would have produced at fire ``g``; ``None`` = no check expected (closed / off-band)."""
    if not H.is_open(eff.hours, g):
        return None
    shape = eff.hours if eff.v4 else None
    band = schedule.band_in(g, shape)
    if band is None:
        return None
    slot = schedule.slot_in(g, eff.interval(band.name), shape)
    return slot.key, "off" if eff.off_now else "dnd" if eff.dnd_active else "expected"


def _enumerate(policy, lo: datetime, hi: datetime) -> tuple[dict, dict]:
    slots, grid = {}, {}
    g = _floor(lo)
    if g < _utc(lo):
        g += GRID
    while g < hi:
        p = _point(policy(schedule.to_local(g)), g)
        if p is not None:
            key, kind = p
            s = slots.setdefault(key, {"first": g, "last": g, "kinds": set()})
            s["last"] = g
            s["kinds"].add(kind)
            grid[g] = key
        g += GRID
    return slots, grid


def _classify(rows: list[dict], kinds: set) -> tuple[str, str | None]:
    decisions = [r["decision"] for r in rows]
    if any(d in RAN for d in decisions):
        return "ran", None
    holds = [str(r["reason"] or "") for r in rows if r["decision"] == "held"]
    for reason in holds:
        if reason != "HOLD":
            return "attempted", "firewall" if reason.startswith("firewall_") else "config"
    if holds:
        return "held", "hold"
    if any(r["decision"] == "gated_off_band" and r["reason"] == "controls_dnd" for r in rows):
        return "dnd", "controls_dnd"
    fails = [d for d in decisions if d != "gated_off_band"]
    if fails:
        return "attempted", fails[-1] if fails[-1] in ATTEMPT_CAUSES else "other"
    if "expected" not in kinds:
        return ("off", "checks_off") if "off" in kinds else ("dnd", "quiet")
    return "missed", "no_tick"


def scan(conn, now: datetime, *, policy=None, data=None) -> list[dict]:
    """Judge every expected slot whose last fire passed since the watermark; returns the newly judged slots."""
    if policy is None:
        policy = default_policy(data)
    now_u = _utc(now)
    with _Savepoint(conn, "planning_gaps_scan"):
        ensure(conn)
        meta = conn.execute("SELECT watermark FROM planning_gaps_meta WHERE id = 1").fetchone()
        if meta is None:
            conn.execute("INSERT INTO planning_gaps_meta(id, watermark, updated_at) VALUES (1, ?, ?)",
                         (store.iso(now), store.iso(now)))
            return []
        wm = max(_utc(store.parse_iso(meta[0])), now_u - MAX_LOOKBACK)
        slots, grid = _enumerate(policy, wm - REACH, now_u + REACH)
        todo = {k: s for k, s in slots.items() if s["first"] >= wm and s["last"] + GRID <= now_u}
        done = []
        if todo:
            lo, hi = min(s["first"] for s in todo.values()), max(s["last"] for s in todo.values()) + GRID
            by_key: dict[str, list] = {}
            for r in conn.execute("SELECT slot_key, decision, reason, started_at FROM ticks WHERE started_at >= ? "
                                  "AND started_at < ? ORDER BY id", (store.iso(lo), store.iso(hi))):
                key = r["slot_key"] if r["slot_key"] in slots else grid.get(_floor(store.parse_iso(r["started_at"])))
                by_key.setdefault(key, []).append(dict(r))
            for key, s in sorted(todo.items(), key=lambda kv: kv[1]["first"]):
                rows = by_key.get(key, [])
                status, cause = _classify(rows, s["kinds"])
                cur = conn.execute("INSERT OR IGNORE INTO planning_gaps_slots(slot_key, start_at, end_at, status, cause, "
                                   "rows, detected_at) VALUES (?,?,?,?,?,?,?)",
                                   (key, store.iso(s["first"]), store.iso(s["last"] + GRID), status, cause, len(rows),
                                    store.iso(now)))
                if cur.rowcount:
                    done.append({"slot_key": key, "status": status, "cause": cause})
        pending = [s["first"] for s in slots.values() if s["first"] >= wm and s["last"] + GRID > now_u]
        conn.execute("UPDATE planning_gaps_meta SET watermark = ?, updated_at = ? WHERE id = 1",
                     (store.iso(min(pending + [now_u])), store.iso(now)))
        marks = ",".join("?" * len(store.CONSUMED_DECISIONS))
        conn.execute(f"UPDATE planning_gaps_slots SET recovered_at = (SELECT MIN(t.started_at) FROM ticks t WHERE "
                     f"t.decision IN ({marks}) AND t.started_at >= planning_gaps_slots.end_at AND t.started_at <= ?) "
                     f"WHERE status IN ('missed', 'attempted') AND recovered_at IS NULL",
                     (*store.CONSUMED_DECISIONS, store.iso(now)))
    return done


# ---------- sources ----------

def enabled_sources(ccfg: dict | None) -> tuple[str, ...]:
    from .collectors import config as collectors_config
    if not ccfg:
        return ()
    apps = sorted(s for s in ccfg if s not in SOURCE_ORDER and collectors_config.is_notes_source(s))  # issue #40
    return tuple(s for s in (*SOURCE_ORDER, *apps) if collectors_config.enabled(ccfg, s))


def _coverage(rec: dict) -> list | None:
    cov = rec.get("coverage")
    if isinstance(cov, str):
        try:
            cov = json.loads(cov)
        except ValueError:
            return None
    srcs = cov.get("sources") if isinstance(cov, dict) else None
    return srcs if isinstance(srcs, list) else None


def observe_sources(conn, rec: dict, now: datetime, *, expected) -> dict:
    """Fold one tick's snapshot coverage into per-source state. A tick without a snapshot changes nothing."""
    expected = tuple(expected)
    at = store.iso(now)
    with _Savepoint(conn, "planning_gaps_src"):
        ensure(conn)
        rows = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM planning_gaps_sources")}
        for name, row in rows.items():
            if name not in expected and row["state"] != "disabled":
                conn.execute("UPDATE planning_gaps_sources SET state='disabled', since=NULL, cause=NULL, bad_checks=0, "
                             "updated_at=? WHERE source=?", (at, name))
        srcs = _coverage(rec)
        if srcs is None:
            return {}
        seen = {c.get("source"): c for c in srcs if isinstance(c, dict)}
        out = {}
        for name in expected:
            row = rows.get(name)
            c = seen.get(name)
            if c is not None and c.get("ok") is True:
                bad = row is not None and row["state"] in ("failing", "missing")
                conn.execute("INSERT INTO planning_gaps_sources(source, state, last_ok_at, updated_at) "
                             "VALUES (?, 'ok', ?, ?) ON CONFLICT(source) DO UPDATE SET state='ok', since=NULL, "
                             "cause=NULL, bad_checks=0, last_ok_at=excluded.last_ok_at, updated_at=excluded.updated_at"
                             + (", recovered_at=excluded.last_ok_at" if bad else ""), (name, at, at))
                out[name] = "ok"
                continue
            state = "missing" if c is None else "failing"
            cause = "no_evidence" if c is None else SOURCE_CAUSES.get(str(c.get("error")), "error")
            open_ = row is not None and row["state"] in ("failing", "missing")
            conn.execute("INSERT INTO planning_gaps_sources(source, state, since, cause, bad_checks, last_bad_at, "
                         "updated_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET state=excluded.state, "
                         "since=excluded.since, cause=excluded.cause, bad_checks=excluded.bad_checks, "
                         "last_bad_at=excluded.last_bad_at, updated_at=excluded.updated_at",
                         (name, state, row["since"] if open_ else at, cause, (row["bad_checks"] if open_ else 0) + 1,
                          at, at))
            out[name] = state
    return out


# ---------- the tick hook ----------

def step(conn, rec: dict, *, data, ccfg: dict | None, now: datetime, policy=None) -> None:
    """Parent hook after ``store.record_tick``: judge passed slots, fold source coverage. Never raises."""
    for fn in (lambda: scan(conn, now, policy=policy, data=data),
               lambda: observe_sources(conn, rec, now, expected=enabled_sources(ccfg))):
        try:
            fn()
        except Exception:  # noqa: BLE001 — gap bookkeeping never fails a tick (its savepoint was rolled back)
            pass


# ---------- read-only views ----------

def _hm(iso_text: str, now: datetime, *, day: bool = True) -> str:
    t = schedule.to_local(store.parse_iso(iso_text))
    same = t.date() == schedule.to_local(now).date()
    return t.strftime("%H:%M") if same or not day else t.strftime("%a %H:%M")


def _gaps(conn, now: datetime) -> list[dict]:
    rows = _rows(conn, "SELECT * FROM planning_gaps_slots WHERE status IN ('missed', 'attempted') AND start_at >= ? "
                       "ORDER BY start_at", (store.iso(now - WINDOW),))
    gaps: list[dict] = []
    for r in rows:
        g = gaps[-1] if gaps and gaps[-1]["recovered_at"] == r["recovered_at"] else None
        if g is None:
            g = {"start": r["start_at"], "end": r["end_at"], "checks": 0, "kinds": set(),
                 "recovered_at": r["recovered_at"]}
            gaps.append(g)
        g["end"], g["checks"] = r["end_at"], g["checks"] + 1
        g["kinds"].add(r["status"])
    for g in gaps:
        kinds = g.pop("kinds")
        g["kind"] = "missed" if kinds == {"missed"} else "failed" if kinds == {"attempted"} else "missed/failed"
    return gaps


def _gap_kind(gs) -> str:
    return gs[0]["kind"] if len({g["kind"] for g in gs}) == 1 else "missed/failed"


def summary(conn, now: datetime) -> dict:
    """Read-only, content-free: slot coverage (last 24 h), coalesced gaps, per-source state, model state, line."""
    slots = _rows(conn, "SELECT status FROM planning_gaps_slots WHERE start_at >= ?", (store.iso(now - WINDOW),))
    n = {s: sum(r["status"] == s for r in slots) for s in ("ran", "missed", "attempted")}
    expected = sum(n.values())
    sources = {r.pop("source"): r for r in _rows(conn, "SELECT source, state, since, cause, bad_checks, last_ok_at, "
                                                       "recovered_at FROM planning_gaps_sources ORDER BY source")}
    return {"slots": {"expected": expected, **n, "intentional": sum(r["status"] in INTENTIONAL for r in slots),
                      "coverage": round(n["ran"] / expected, 3) if expected else None},
            "gaps": _gaps(conn, now), "sources": sources, "model": outage.view(conn, now)["state"],
            "line": fault_line(conn, now)}


def fault_line(conn, now: datetime, *, covered=()) -> str | None:
    """One compact coalesced line of current faults (``None`` when all is well); fixed vocabulary only."""
    parts = []
    gaps = _gaps(conn, now)
    if 0 < len(gaps) <= 2:
        for g in gaps:
            tail = f"back {_hm(g['recovered_at'], now)}" if g["recovered_at"] else "still out"
            parts.append(f"{g['kind']} {g['checks']} check{'s' if g['checks'] != 1 else ''} "
                         f"{_hm(g['start'], now)}-{_hm(g['end'], now, day=False)}, {tail}")
    elif gaps:
        last = gaps[-1]["recovered_at"]
        parts.append(f"{_gap_kind(gaps)} {sum(g['checks'] for g in gaps)} checks in {len(gaps)} gaps since "
                     f"{_hm(gaps[0]['start'], now)}, " + (f"back {_hm(last, now)}" if last else "still out"))
    srcs = _rows(conn, "SELECT source, state, since FROM planning_gaps_sources WHERE state IN ('failing', 'missing')")
    for state, label in (("failing", "failing"), ("missing", "no data")):
        group = sorted((r for r in srcs if r["state"] == state and r["source"] not in covered), key=lambda r: r["source"])
        if group:
            since = min((r["since"] for r in group if r["since"]), key=lambda s: _utc(store.parse_iso(s)))
            parts.append(f"{', '.join(r['source'] for r in group)} {label} since {_hm(since, now)}")
    model = outage.view(conn, now)
    if model["state"] == "degraded" and model["since"]:
        parts.append(f"model unreachable since {_hm(model['since'], now)}")
    if not parts:
        return None
    line = "Gaps: " + "; ".join(parts) + "."
    return line if len(line) <= LINE_MAX else line[:LINE_MAX - 1] + "…"


__all__ = ["scan", "observe_sources", "enabled_sources", "step", "summary", "fault_line", "ensure", "default_policy",
           "MAX_LOOKBACK", "LINE_MAX"]
