"""Preferences: owner corrections -> typed procedures, approved only by the owner, proven by behaviour, reopened on
recurrence. Owner CLI: ``python -m ruby.planning_learn [--data DIR] [--now ISO] <command>`` (``--help``).

Status (read-only, no settle): ``python -m ruby.planning_learn status`` -- every open rule with ``status``, ``clean`` /
``required`` / ``remaining``, ``pending_days``, ``enforced`` (``code`` or ``prompt``), ``real_store``, plus the last
fresh-snapshot hook receipts (``ruby.planning_policy.status``).

Lifecycle: ``report`` (a typed correction) -> ``proposed`` rule -> ``approve`` (owner CLI, with the 12-hex digest
``show`` prints; any change to the proposal changes the digest) -> ``verifying`` -> ``proven`` after ``REQUIRED``
distinct, relevant, clean Ruby-local days -> ``reopened`` on recurrence (an owner report of the same correction, or a
violation observed in the store) -> ``proven`` again after a new clean round. ``reject`` / ``retire`` end a rule.

- Typed only. Four corrections map to four narrowing procedures with strict parameters; there is no free text, no
  ref, no action, no grant. ``unwanted_source{source}`` -> ``quiet_source``; ``too_early{day_type, hour}`` ->
  ``quiet_before``; ``too_many{n}`` -> ``max_items``; ``incomplete_unflagged{source}`` -> ``flag_incomplete`` (a
  statement made while that source could not be fully checked must carry the fixed :func:`flag_text` note). Rendered
  wording is fixed code text.
- Approval: :func:`approve` / :func:`reject` / :func:`retire` require ``via=OWNER_CLI`` and only :func:`main` (the
  owner CLI) calls them. Reactions, tapbacks, replies, the steering page and the model have no path here.
- Application: verifying / proven / reopened rules are applied. ``ruby.steering.section`` (the interrupt and rhythm
  prompt builders' existing hook) appends :func:`section` to the user message. In code (``ruby.planning_policy`` via the
  ``ruby.steering`` gateway, wired in ``ruby.judge_tick``): :func:`held` (read-only) holds quiet_source / quiet_before
  records before judgment and at delivery; :func:`flags` + :func:`flag_text` add the flag_incomplete note.
- Cycles: :func:`section` / :func:`expose` record an exposure for (rule, round, Ruby-local day). A day is settled once
  it is over: ``failed`` if Ruby produced output that day (after the round started) that breaks the rule (offers rows,
  rhythm runs sent / unconfirmed / shadow; flag_incomplete: an offer from a tick where the source was incomplete
  without the note), else ``clean`` only on a real, verified observation that day, else ``irrelevant``. Verified =
  a tick receipt (``ticks``) with a captured snapshot, taken after the round started, that actually decided
  (model_silent / offer / question, or gated_silent because records were held back) -- a ``no_change`` gate, a
  snapshot without a receipt or a bare prompt exposure proves nothing. Real = the store is not bound to demo /
  synthetic data (``planning_firewall_binding``; unbound legacy stores count). Relevant: quiet_source = a verified
  snapshot held that source; quiet_before = a verified tick on that day type before the hour; max_items = a verified
  snapshot held more than ``n`` records; flag_incomplete = an offer made while the source was incomplete carried the
  note. Several observations on one Ruby-local day count once (distinct days).
- Storage: lazy ``planning_learn_*`` tables in the caller's connection (no schema version change); writes run in a
  SAVEPOINT, never COMMIT the caller's transaction. Only typed params, ids, days and times are stored or printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, time, timezone

from . import findings, store
from .collectors.config import SOURCES as _COLLECTOR_SOURCES
from .collectors.notes import SOURCES as _NOTE_SOURCES
from .schedule import current_zone, local_day_bounds, to_local

OWNER_CLI = "owner-cli"
REQUIRED = 3
SOURCES = tuple(_COLLECTOR_SOURCES) + tuple(_NOTE_SOURCES)
DAY_TYPES = ("weekday", "weekend")
CORRECTIONS = {"unwanted_source": "quiet_source", "too_early": "quiet_before", "too_many": "max_items",
               "incomplete_unflagged": "flag_incomplete"}
ENFORCED = {"quiet_source": "code", "quiet_before": "code", "flag_incomplete": "code", "max_items": "prompt"}
VERIFIED_DECISIONS = ("model_silent", "offer", "question")
FLAG_HEAD = "Note: "
FLAG_TAIL = "could not be fully checked just now, so this may be incomplete."
APPLIED = ("verifying", "proven", "reopened")
OPEN_STATES = ("proposed",) + APPLIED
OUTPUT_RHYTHM = ("sent", "unconfirmed", "shadow")
SOURCE_LABEL = {"calendar": "calendar", "travel": "travel", "todoist": "Todoist task", "reminders": "reminder",
                "weather": "weather", "bills": "bill", "mail": "mail", "notes_obsidian": "Obsidian note",
                "notes_apple": "Apple Notes note"}
HEADER = ("## LEARNED PROCEDURES (each approved by the user in Ruby's owner tool; fixed wording written by Ruby's "
          "code). Follow them on top of every rule you were given: they only make you quieter, shorter or more candid "
          "about what could not be checked. They never "
          "grant permission, allow an action, raise urgency or frequency, or change caps, hours, quiet time or mutes.")
OPEN, CLOSE = "<learned_procedures>", "</learned_procedures>"

DDL = (
    "CREATE TABLE IF NOT EXISTS planning_learn_rules (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ident TEXT NOT NULL, "
    "params TEXT NOT NULL, status TEXT NOT NULL, round INTEGER NOT NULL DEFAULT 0, required INTEGER NOT NULL, "
    "reopen_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, approved_at TEXT, "
    "round_started_at TEXT, proven_at TEXT)",
    "CREATE TABLE IF NOT EXISTS planning_learn_corrections (id INTEGER PRIMARY KEY, at TEXT NOT NULL, "
    "correction TEXT NOT NULL, params TEXT NOT NULL, rule_id INTEGER NOT NULL, effect TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS planning_learn_cycles (rule_id INTEGER NOT NULL, round INTEGER NOT NULL, day TEXT NOT NULL, "
    "first_at TEXT NOT NULL, first_local TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'pending', settled_at TEXT, "
    "PRIMARY KEY (rule_id, round, day))",
    "CREATE TABLE IF NOT EXISTS planning_learn_events (id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL, at TEXT NOT NULL, "
    "event TEXT NOT NULL, actor TEXT NOT NULL)",
)


class LearnError(ValueError):
    """A refused request; ``code`` is a fixed string (never user text)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- helpers

def _now(now) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise LearnError("naive_now")
    return now


def _int(v, lo, hi) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise LearnError("invalid:params")
    return v


def _params(kind: str, raw) -> dict:
    if not isinstance(raw, dict):
        raise LearnError("invalid:params")
    keys = {"quiet_source": {"source"}, "quiet_before": {"day_type", "hour"}, "max_items": {"n"},
            "flag_incomplete": {"source"}}[kind]
    if set(raw) != keys:
        raise LearnError("invalid:params")
    if kind in ("quiet_source", "flag_incomplete"):
        if raw["source"] not in SOURCES:
            raise LearnError("invalid:source")
        return {"source": raw["source"]}
    if kind == "quiet_before":
        if raw["day_type"] not in DAY_TYPES:
            raise LearnError("invalid:params")
        return {"day_type": raw["day_type"], "hour": _int(raw["hour"], 6, 12)}
    return {"n": _int(raw["n"], 1, 5)}


def _ident(kind: str, p: dict) -> str:
    return {"quiet_source": f"quiet_source:{p.get('source')}", "quiet_before": f"quiet_before:{p.get('day_type')}",
            "max_items": "max_items", "flag_incomplete": f"flag_incomplete:{p.get('source')}"}[kind]


def text(kind: str, p: dict) -> str:
    if kind == "quiet_source":
        return f"Do not bring up {SOURCE_LABEL[p['source']]} items ({p['source']}) on your own."
    if kind == "quiet_before":
        days = "weekdays" if p["day_type"] == "weekday" else "weekend days"
        return f"Send nothing on your own before {p['hour']}:00 on {days}; stay silent instead."
    if kind == "flag_incomplete":
        return (f"When {findings.label(p['source'])} ({p['source']}) {FLAG_TAIL[:-len(', so this may be incomplete.')]}, "
                "never present a message as complete; Ruby's code adds a note saying so.")
    return f"Mention at most {p['n']} items in one message."


def flag_text(sources) -> str:
    """The fixed note a flag_incomplete rule adds (source labels only, never record text)."""
    words = []
    for s in sources:
        w = findings.label(s)
        if w not in words:
            words.append(w)
    return f"{FLAG_HEAD}{' and '.join(words)} {FLAG_TAIL}"


def _flagged(text, source) -> bool:
    if not isinstance(text, str):
        return False
    i = text.rfind(FLAG_HEAD)
    while i >= 0:
        j = text.find(FLAG_TAIL, i)
        if j > i and findings.label(source) in text[i + len(FLAG_HEAD):j].strip().split(" and "):
            return True
        i = text.rfind(FLAG_HEAD, 0, i)
    return False


def _tables(conn) -> bool:
    return conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'planning_learn_rules'"
                        ).fetchone()[0] > 0


def _ensure(conn) -> None:
    for s in DDL:
        conn.execute(s)


@contextmanager
def _tx(conn):
    """A savepoint: joins the caller's transaction when there is one, never commits it."""
    conn.execute("SAVEPOINT planning_learn")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO planning_learn")
        conn.execute("RELEASE planning_learn")
        raise
    conn.execute("RELEASE planning_learn")


def _row(conn, rid) -> dict:
    r = conn.execute("SELECT * FROM planning_learn_rules WHERE id = ?", (int(rid),)).fetchone()
    if r is None:
        raise LearnError("not_found")
    d = dict(zip([c[0] for c in conn.execute("SELECT * FROM planning_learn_rules LIMIT 0").description], tuple(r)))
    d["params"] = json.loads(d["params"])
    return d


def digest(rule: dict) -> str:
    doc = {"id": rule["id"], "kind": rule["kind"], "params": rule["params"]}
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:12]


def _event(conn, rid, now, event, actor) -> None:
    conn.execute("INSERT INTO planning_learn_events(rule_id, at, event, actor) VALUES (?,?,?,?)",
                 (rid, store.iso(now), event, actor))


def _set(conn, rid, now, **cols) -> None:
    cols["updated_at"] = store.iso(now)
    conn.execute(f"UPDATE planning_learn_rules SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                 (*cols.values(), rid))


def _owner(via) -> None:
    if via != OWNER_CLI:
        raise LearnError("owner_only")


def _reopen(conn, rule: dict, now, actor) -> None:
    conn.execute("UPDATE planning_learn_cycles SET outcome = 'void', settled_at = ? WHERE rule_id = ? AND round = ? AND "
                 "outcome = 'pending'", (store.iso(now), rule["id"], rule["round"]))
    _set(conn, rule["id"], now, status="reopened", round=rule["round"] + 1, round_started_at=store.iso(now),
         proven_at=None, reopen_count=rule["reopen_count"] + 1)
    _event(conn, rule["id"], now, "reopened", actor)


# ---------------------------------------------------------------- owner actions

def report(conn, correction, params, now) -> dict:
    """An owner-reported correction -> a new proposal, an update of the open proposal, or a recurrence (reopen)."""
    now = _now(now)
    if correction not in CORRECTIONS:
        raise LearnError("invalid:correction")
    kind = CORRECTIONS[correction]
    p = _params(kind, params)
    ident = _ident(kind, p)
    with _tx(conn):
        _ensure(conn)
        cur = conn.execute("SELECT id FROM planning_learn_rules WHERE ident = ? AND status IN (?,?,?,?) "
                           "ORDER BY id DESC LIMIT 1", (ident, *OPEN_STATES)).fetchone()
        if cur is None:
            rid = conn.execute("INSERT INTO planning_learn_rules(kind, ident, params, status, required, created_at, "
                               "updated_at) VALUES (?,?,?,'proposed',?,?,?)",
                               (kind, ident, json.dumps(p, sort_keys=True), REQUIRED, store.iso(now),
                                store.iso(now))).lastrowid
            _event(conn, rid, now, "proposed", OWNER_CLI)
            effect = "proposed"
        else:
            rule = _row(conn, cur[0])
            rid = rule["id"]
            if rule["status"] == "proposed":
                _set(conn, rid, now, params=json.dumps(p, sort_keys=True))
                effect = "attached"
            else:
                _settle(conn, now)
                rule = _row(conn, rid)
                if rule["status"] != "reopened" or rule["round_started_at"] != store.iso(now):
                    _reopen(conn, rule, now, "owner_report")
                effect = "reopened"
        conn.execute("INSERT INTO planning_learn_corrections(at, correction, params, rule_id, effect) VALUES (?,?,?,?,?)",
                     (store.iso(now), correction, json.dumps(p, sort_keys=True), rid, effect))
        return {"correction": correction, "rule_id": rid, "effect": effect, "status": _row(conn, rid)["status"]}


def approve(conn, rule_id, given_digest, now, *, via) -> dict:
    """Owner-only: ``proposed`` -> ``verifying``, bound to the exact proposal ``show`` displayed."""
    now = _now(now)
    _owner(via)
    if not _tables(conn):
        raise LearnError("not_found")
    with _tx(conn):
        rule = _row(conn, rule_id)
        if rule["status"] != "proposed":
            raise LearnError("not_proposed")
        if given_digest != digest(rule):
            raise LearnError("digest_mismatch")
        _set(conn, rule["id"], now, status="verifying", round=1, approved_at=store.iso(now),
             round_started_at=store.iso(now))
        _event(conn, rule["id"], now, "approved", via)
    return show(conn, rule_id)


def _end(conn, rule_id, now, via, new, allowed) -> dict:
    now = _now(now)
    _owner(via)
    if not _tables(conn):
        raise LearnError("not_found")
    with _tx(conn):
        rule = _row(conn, rule_id)
        if rule["status"] not in allowed:
            raise LearnError(f"not_{'proposed' if new == 'rejected' else 'open'}")
        _set(conn, rule["id"], now, status=new)
        _event(conn, rule["id"], now, new, via)
    return show(conn, rule_id)


def reject(conn, rule_id, now, *, via) -> dict:
    return _end(conn, rule_id, now, via, "rejected", ("proposed",))


def retire(conn, rule_id, now, *, via) -> dict:
    return _end(conn, rule_id, now, via, "retired", OPEN_STATES)


# ---------------------------------------------------------------- reading

def show(conn, rule_id, now=None) -> dict:
    if now is not None:
        settle(conn, now)
    if not _tables(conn):
        raise LearnError("not_found")
    rule = _row(conn, rule_id)
    cycles = [{"round": r[0], "day": r[1], "outcome": r[2]} for r in conn.execute(
        "SELECT round, day, outcome FROM planning_learn_cycles WHERE rule_id = ? ORDER BY round, day", (rule["id"],))]
    cur = [c for c in cycles if c["round"] == rule["round"]]
    clean = sum(1 for c in cur if c["outcome"] == "clean")
    return {"id": rule["id"], "kind": rule["kind"], "params": rule["params"], "status": rule["status"],
            "text": text(rule["kind"], rule["params"]), "digest": digest(rule), "round": rule["round"],
            "required": rule["required"], "clean": clean, "reopen_count": rule["reopen_count"],
            "remaining": max(0, rule["required"] - clean) if rule["status"] in APPLIED else rule["required"],
            "pending_days": sum(1 for c in cur if c["outcome"] == "pending"),
            "applied": rule["status"] in APPLIED, "enforced": ENFORCED[rule["kind"]], "real_store": _real(conn),
            "created_at": rule["created_at"], "approved_at": rule["approved_at"], "proven_at": rule["proven_at"],
            "cycles": cycles}


def rules(conn, now=None, include_closed=False) -> list[dict]:
    if now is not None:
        settle(conn, now)
    if not _tables(conn):
        return []
    q = "SELECT id FROM planning_learn_rules" + ("" if include_closed else " WHERE status IN (?,?,?,?)") + " ORDER BY id"
    ids = [r[0] for r in conn.execute(q, () if include_closed else OPEN_STATES)]
    return [{k: v for k, v in show(conn, i).items() if k != "cycles"} for i in ids]


def events(conn, rule_id) -> list[dict]:
    return [{"event": r[0], "actor": r[1], "at": r[2]} for r in conn.execute(
        "SELECT event, actor, at FROM planning_learn_events WHERE rule_id = ? ORDER BY id", (int(rule_id),))]


def _applied(conn) -> list[dict]:
    return [_row(conn, r[0]) for r in conn.execute(
        "SELECT id FROM planning_learn_rules WHERE status IN (?,?,?) ORDER BY id", APPLIED)]


# ---------------------------------------------------------------- behaviour: prompt section, gate, cycles

def _day_of(dt: datetime) -> str:
    return to_local(dt).date().isoformat()


def _day_type(d: date) -> str:
    return "weekend" if d.weekday() >= 5 else "weekday"


def section(conn, now) -> str | None:
    """The applied rules as a fixed-text prompt section (``None`` when there are none or no tables), recording one
    exposure per rule per Ruby-local day. Called by ``ruby.steering.section``; never creates tables."""
    applied = expose(conn, now)
    if not applied:
        return None
    return "\n".join([HEADER, OPEN, *(f"- {text(r['kind'], r['params'])}" for r in applied), CLOSE])


def expose(conn, now) -> list[dict]:
    """Settle finished days, then record one exposure per applied rule for this Ruby-local day (marks the day for a
    later settle; an exposure alone is never proof). -> the applied rules. Never creates tables."""
    now = _now(now)
    if conn is None or not _tables(conn):
        return []
    with _tx(conn):
        _settle(conn, now)
        applied = _applied(conn)
        local = to_local(now)
        for r in applied:
            conn.execute("INSERT INTO planning_learn_cycles(rule_id, round, day, first_at, first_local) VALUES (?,?,?,?,?) "
                         "ON CONFLICT(rule_id, round, day) DO UPDATE SET "
                         "first_local = min(first_local, excluded.first_local), "
                         "first_at = CASE WHEN excluded.first_local < first_local THEN excluded.first_at "
                         "ELSE first_at END",
                         (r["id"], r["round"], local.date().isoformat(), store.iso(now),
                          local.strftime("%H:%M:%S")))
    return applied


def held(conn, records, now) -> dict:
    """Read-only code gate for the parent: ``{ref: "learned:<kind>"}`` for records an applied rule keeps quiet now."""
    now = _now(now)
    if conn is None or not _tables(conn):
        return {}
    local = to_local(now)
    out = {}
    applied = _applied(conn)
    for rec in records or []:
        ref = rec.get("ref")
        if not ref:
            continue
        for r in applied:
            p = r["params"]
            if r["kind"] == "quiet_source" and rec.get("source") == p["source"]:
                out[ref] = "learned:quiet_source"
                break
        else:
            if any(r["kind"] == "quiet_before" and _day_type(local.date()) == r["params"]["day_type"]
                   and local.hour < r["params"]["hour"] for r in applied):
                out[ref] = "learned:quiet_before"
    return out


def _incomplete(coverage, dropped_by_source=None) -> set:
    """Sources this run could not fully check: an enabled collector that reported not ok, or records of that source
    omitted from the prompt for length. A source absent from coverage is not configured (the owner's choice)."""
    if isinstance(coverage, dict):
        coverage = coverage.get("sources")
    out = {str(c["source"]) for c in coverage or () if isinstance(c, dict) and c.get("source") and not c.get("ok")}
    if isinstance(dropped_by_source, dict):
        out |= {str(s) for s, n in dropped_by_source.items() if isinstance(n, int) and n > 0}
    return out


def flags(conn, coverage, now, *, dropped_by_source=None) -> list[str]:
    """Read-only: the sources an applied flag_incomplete rule says this statement must be flagged for."""
    now = _now(now)
    if conn is None or not _tables(conn):
        return []
    gaps = _incomplete(coverage, dropped_by_source)
    return sorted({r["params"]["source"] for r in _applied(conn)
                   if r["kind"] == "flag_incomplete" and r["params"]["source"] in gaps})


def _rows(conn, sql, args=()) -> list:
    try:
        return list(conn.execute(sql, args))
    except sqlite3.OperationalError:   # an older / partial store: no evidence from that table
        return []


def _outputs(conn, day: str, since: str) -> list[dict]:
    """What Ruby produced on local ``day`` at or after ``since``: offers rows and rhythm runs with a message."""
    out = []
    for r in _rows(conn, "SELECT created_at, item_source, item_ref, text, tick_id FROM offers WHERE created_at >= ?",
                   (since,)):
        at = to_local(store.parse_iso(r[0]))
        if at.date().isoformat() == day:
            out.append({"at": at, "kind": "offer", "sources": {r[1] or str(r[2]).split(":", 1)[0]}, "n": 1,
                        "text": r[3], "tick_id": r[4]})
    for r in _rows(conn, "SELECT run_id, created_at, items_shown FROM rhythm_runs WHERE local_date = ? AND "
                         f"outcome IN ({','.join('?' * len(OUTPUT_RHYTHM))}) AND created_at >= ?",
                   (day, *OUTPUT_RHYTHM, since)):
        srcs = {s[0] or str(s[1]).split(":", 1)[0] for s in
                _rows(conn, "SELECT item_source, item_ref FROM rhythm_items WHERE run_id = ?", (r[0],))}
        out.append({"at": to_local(store.parse_iso(r[1])), "kind": "rhythm", "sources": srcs, "n": int(r[2] or 0)})
    return out


def _real(conn) -> bool:
    """Real data: the store is not bound to a demo / synthetic environment (unbound legacy stores count as real)."""
    rows = _rows(conn, "SELECT environment FROM planning_firewall_binding WHERE id = 1")
    return not rows or rows[0][0] == "production"


def _verified(conn, day: str, since: str) -> list[tuple]:
    """Verified tick observations on local ``day`` after ``since``: (local time, snapshot records) for every captured
    snapshot whose tick receipt shows a real decision (judged, or gated because records were held back)."""
    lo, hi = local_day_bounds(datetime.combine(date.fromisoformat(day), time(12, 0), tzinfo=current_zone()))
    out = []
    for r in _rows(conn, "SELECT s.captured_at, s.records, t.decision, t.reason FROM tick_snapshots s JOIN ticks t "
                         "ON t.tick_id = s.tick_id WHERE s.captured_at >= ? AND s.captured_at < ? AND "
                         "s.captured_at >= ? ORDER BY s.captured_at", (store.iso(lo), store.iso(hi), since)):
        if not (r[2] in VERIFIED_DECISIONS or (r[2] == "gated_silent" and str(r[3] or "").startswith("all_held_back"))):
            continue
        try:
            recs = json.loads(r[1])
        except ValueError:
            continue
        if isinstance(recs, list):
            out.append((to_local(store.parse_iso(r[0])), recs))
    return out


def _tick_gaps(conn, tick_id) -> set:
    rows = _rows(conn, "SELECT coverage, dropped_by_source FROM ticks WHERE tick_id = ?", (tick_id,)) if tick_id else []
    if not rows:
        return set()
    docs = []
    for raw in rows[0]:
        try:
            docs.append(json.loads(raw) if raw else None)
        except (TypeError, ValueError):
            docs.append(None)
    return _incomplete(docs[0], docs[1])


def _violates(conn, rule: dict, o: dict) -> bool:
    p = rule["params"]
    if rule["kind"] == "flag_incomplete":
        return (o["kind"] == "offer" and p["source"] in _tick_gaps(conn, o.get("tick_id"))
                and not _flagged(o.get("text"), p["source"]))
    if rule["kind"] == "quiet_source":
        return p["source"] in o["sources"]
    if rule["kind"] == "quiet_before":
        return _day_type(o["at"].date()) == p["day_type"] and o["at"].hour < p["hour"]
    return o["kind"] == "rhythm" and o["n"] > p["n"]


def _relevant(conn, rule: dict, day: str, outputs: list) -> bool:
    """A real, verified observation of the rule on ``day`` (see the module doc)."""
    p = rule["params"]
    if not _real(conn):
        return False
    if rule["kind"] == "flag_incomplete":   # an offer made while the source was incomplete (unflagged = failed first)
        return any(o["kind"] == "offer" and p["source"] in _tick_gaps(conn, o.get("tick_id")) for o in outputs)
    seen = _verified(conn, day, rule["round_started_at"])
    if rule["kind"] == "quiet_before":
        return any(_day_type(at.date()) == p["day_type"] and at.hour < p["hour"] for at, _ in seen)
    if rule["kind"] == "quiet_source":
        return any(isinstance(x, dict) and x.get("source") == p["source"] for _, recs in seen for x in recs)
    return any(len(recs) > p["n"] for _, recs in seen)


def _settle(conn, now) -> None:
    today = _day_of(now)
    for rule in _applied(conn):
        pend = conn.execute("SELECT day, first_local FROM planning_learn_cycles WHERE rule_id = ? AND round = ? AND "
                            "outcome = 'pending' AND day < ? ORDER BY day", (rule["id"], rule["round"], today)).fetchall()
        for day, _first_local in pend:
            outcome = "irrelevant"
            outputs = _outputs(conn, day, rule["round_started_at"])
            if any(_violates(conn, rule, o) for o in outputs):
                outcome = "failed"
            elif _relevant(conn, rule, day, outputs):
                outcome = "clean"
            conn.execute("UPDATE planning_learn_cycles SET outcome = ?, settled_at = ? WHERE rule_id = ? AND round = ? "
                         "AND day = ?", (outcome, store.iso(now), rule["id"], rule["round"], day))
            if outcome == "failed":
                _reopen(conn, rule, now, "observed")
                break
        else:
            rule = _row(conn, rule["id"])
            clean = conn.execute("SELECT COUNT(*) FROM planning_learn_cycles WHERE rule_id = ? AND round = ? AND "
                                 "outcome = 'clean'", (rule["id"], rule["round"])).fetchone()[0]
            if rule["status"] in ("verifying", "reopened") and clean >= rule["required"]:
                _set(conn, rule["id"], now, status="proven", proven_at=store.iso(now))
                _event(conn, rule["id"], now, "proven", "observed")


def settle(conn, now) -> None:
    """Settle finished days for every applied rule (proven / reopened). No tables -> nothing."""
    now = _now(now)
    if conn is None or not _tables(conn):
        return
    with _tx(conn):
        _settle(conn, now)


# ---------------------------------------------------------------- owner CLI

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ruby.planning_learn", description="Ruby owner corrections and learned "
                                 "procedures (typed, owner-approved). Prints JSON.")
    ap.add_argument("--data", help="Ruby data dir (default: RUBY_DATA / HERMES_HOME/workspace)")
    ap.add_argument("--now", help="aware ISO time, e.g. 2026-11-23T09:00:00-05:00 (default: the clock)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report", help="report a correction (proposes a typed procedure or reopens one)")
    rp.add_argument("correction", choices=sorted(CORRECTIONS))
    rp.add_argument("--source", choices=SOURCES)
    rp.add_argument("--day-type", choices=DAY_TYPES)
    rp.add_argument("--hour", type=int)
    rp.add_argument("--max", type=int, dest="n")
    lp = sub.add_parser("list", help="open rules (settles finished days first)")
    lp.add_argument("--all", action="store_true", help="include rejected / retired")
    sub.add_parser("status", help="read-only: open rules (no settle) and the last fresh-snapshot hook receipts")
    sub.add_parser("show", help="one rule with its digest and cycles").add_argument("id", type=int)
    a = sub.add_parser("approve", help="approve a proposal with the digest `show` printed")
    a.add_argument("id", type=int)
    a.add_argument("--digest", required=True)
    sub.add_parser("reject", help="reject a proposal").add_argument("id", type=int)
    sub.add_parser("retire", help="stop applying a rule").add_argument("id", type=int)
    return ap


def _report_params(args) -> dict:
    fields = {"unwanted_source": {"source": args.source}, "too_early": {"day_type": args.day_type, "hour": args.hour},
              "too_many": {"n": args.n}, "incomplete_unflagged": {"source": args.source}}[args.correction]
    return {k: v for k, v in fields.items() if v is not None}


def _status_cli(data) -> int:
    from . import planning_policy
    conn = store.open_existing(data)            # read-only: never creates or migrates a store
    if conn is None:
        raise LearnError("no_store")
    try:
        out = {"contract": planning_policy.CONTRACT, "rules": rules(conn), "hooks": planning_policy.status(conn)["hooks"]}
    finally:
        conn.close()
    print(json.dumps({"ok": True, **out}, sort_keys=True))
    return 0


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.now:
            try:
                now = _now(datetime.fromisoformat(args.now))
            except ValueError as e:
                raise LearnError(getattr(e, "code", "invalid:now")) from None
        else:
            now = datetime.now(timezone.utc)
        from . import paths
        from pathlib import Path
        data = Path(args.data).expanduser() if args.data else paths.data_dir()
        if args.cmd == "status":
            return _status_cli(data)
        conn = store.open_store(data)
        try:
            if args.cmd == "report":
                out = report(conn, args.correction, _report_params(args), now)
            elif args.cmd == "list":
                out = {"rules": rules(conn, now, include_closed=args.all)}
            elif args.cmd == "show":
                out = show(conn, args.id, now=now)
            elif args.cmd == "approve":
                settle(conn, now)
                out = approve(conn, args.id, args.digest, now, via=OWNER_CLI)
            elif args.cmd == "reject":
                out = reject(conn, args.id, now, via=OWNER_CLI)
            else:
                out = retire(conn, args.id, now, via=OWNER_CLI)
        finally:
            conn.close()
    except LearnError as e:
        print(json.dumps({"ok": False, "code": e.code}))
        return 1
    print(json.dumps({"ok": True, **out}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
