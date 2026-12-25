"""One scheduled step of one started quote comparison (docs/design/assignments-v1.md). No model, network, file or message.

Ruby's mission job calls :func:`step` at each fire. A step is first recorded as claimed, which uses up one check, then
worked out, then saved only if nothing has changed: the claim, the revision the person started, HOLD, STOP, hours and
the stop date. A killed step is taken again after its lease and costs another check. A step is taken only when the
checks left can still end in a result. Nothing here decides by elapsed time how many checks are left, so a clock change
gives none back.
"""
from __future__ import annotations

from contextlib import closing
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

from . import lifecycle

LEASE = timedelta(minutes=9)        # less than the job's 10 minutes: the next fire takes a killed step up again


def _checkpoint(name):
    """Test seam: the claim is saved, the result is not."""


def _closed(data, now):
    """Why Ruby may not work now (a fixed code), or None. The same HOLD, STOP file and hours rules as prep work."""
    from ruby import controls
    from ruby.missions import configuration
    return configuration.control_code(data, now) or (None if controls.tick_gate(data, now) else "outside_hours")


def _stopped_at(data):
    """The last STOP as store time, or ``""``. A Start or answer from before it no longer counts."""
    from ruby.hands import authority
    stop = authority.read_stop(data)
    return lifecycle._iso(stop["at"]) if stop else ""


def _claim(conn, data, now):
    at = lifecycle._iso(now)
    conn.execute("UPDATE assignments SET state = 'paused', next_wake = NULL, updated_at = ? "
                 "WHERE state = 'active' AND consent_at <= ?", (at, _stopped_at(data)))
    # ``next_wake`` is the place in the queue, not a time to wait for: a clock set back must not strand the work.
    for row in conn.execute("SELECT * FROM assignments WHERE state = 'active' ORDER BY next_wake, id").fetchall():
        needed = lifecycle.steps_left(row["step"], lifecycle.needs(row, json.loads(row["quotes"])))
        if lifecycle.past_stop(row, now) or lifecycle.checks_used(conn, row["id"]) + needed > row["max_checks"]:
            continue
        if conn.execute("SELECT 1 FROM assignment_steps WHERE assignment_id = ? AND revision = ? AND state = 'claimed' "
                        "AND claimed_at <= ? AND lease_until > ?", (row["id"], row["revision"], at, at)).fetchone():
            continue
        conn.execute("UPDATE assignment_steps SET state = 'lost' WHERE assignment_id = ? AND state = 'claimed'",
                     (row["id"],))
        key = conn.execute("INSERT INTO assignment_steps(assignment_id, revision, step, state, claimed_at, lease_until) "
                           "VALUES (?,?,?,'claimed',?,?)",
                           (row["id"], row["revision"], row["step"], at, lifecycle._iso(now + LEASE))).lastrowid
        conn.execute("UPDATE assignments SET next_wake = ? WHERE id = ?", (at, row["id"]))
        return row, key
    return None


def _before(conn, row):
    """What the last finished step of this comparison found, or an empty record."""
    last = conn.execute("SELECT output FROM assignment_steps WHERE assignment_id = ? AND state = 'done' "
                        "ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    return json.loads(last[0]) if last else {"sources": {}, "checked": {}}


def _work(row, before, at):
    """``(state, next step, output)`` from the stored quotes alone. What an earlier step found for the same version of a
    quote is kept with its time; only a new version is worked out again."""
    quotes = json.loads(row["quotes"])
    needs = lifecycle.needs(row, quotes)
    out = {"sources": {q["id"]: {"revision": q["revision"], "as_of": q["as_of"]} for q in quotes}, "needs": needs,
           "totals": {}, "excluded": {}, "checked": {}}
    for q in quotes:
        key = q["id"]
        if any(n["quote"] == key for n in needs):
            continue
        if key in before["checked"] and before["sources"][key]["revision"] == q["revision"]:
            total, why, when = before["totals"][key], before["excluded"].get(key), before["checked"][key]
        else:
            total, when = str(sum(Decimal(q[k]) for k in lifecycle.AMOUNTS)), at
            why = (["over_budget"] if Decimal(total) > Decimal(row["budget"]) else []) \
                + (["late"] if q["delivers_by"] > row["deadline"] else [])
        out["totals"][key], out["checked"][key] = total, when
        if why:
            out["excluded"][key] = why
    if needs:
        return "waiting", "terms", out
    if row["step"] == "terms":
        return "active", "compare", out
    ranked = sorted((Decimal(out["totals"][q["id"]]), q["delivers_by"], q["id"]) for q in quotes
                    if q["id"] not in out["excluded"])
    return "compared", "compare", {**out, "ranking": [r[2] for r in ranked]}


def _save(conn, data, now, row, key, result):
    state, step, out = result
    claim = conn.execute("SELECT state FROM assignment_steps WHERE id = ?", (key,)).fetchone()
    live = lifecycle.get(conn, row["id"])
    good = (claim["state"] == "claimed" and live["revision"] == row["revision"] and _closed(data, now) is None
            and live["consent_at"] > _stopped_at(data) and not lifecycle.past_stop(live, now))
    at = lifecycle._iso(now)
    conn.execute("UPDATE assignment_steps SET state = ?, finished_at = ?, output = ? WHERE id = ? AND state = 'claimed'",
                 ("done" if good else "dropped", at, json.dumps(out) if good else None, key))
    if good:
        conn.execute("UPDATE assignments SET state = ?, step = ?, next_wake = ?, updated_at = ? WHERE id = ?",
                     (state, step, at if state == "active" else None, at, row["id"]))
    return "done" if good else "dropped"


def step(data, clock):
    """At most one step. ``done``, ``dropped``, ``idle``, ``busy`` or why Ruby is closed; ``clock()`` is the time now."""
    if not (Path(data) / "ruby.db").exists():
        return "idle"
    try:
        with closing(lifecycle.connect(data)) as conn:
            if not (lifecycle._present(conn, "assignments")
                    and conn.execute("SELECT 1 FROM assignments WHERE state = 'active'").fetchone()):
                return "idle"
            code = _closed(data, clock())
            if code:
                return code
            conn.execute("BEGIN IMMEDIATE")
            now = clock()
            taken = _claim(conn, data, now)
            conn.execute("COMMIT")
            if taken is None:
                return "idle"
            _checkpoint("claimed")
            result = _work(taken[0], _before(conn, taken[0]), lifecycle._iso(now))
            conn.execute("BEGIN IMMEDIATE")
            said = _save(conn, data, clock(), *taken, result)
            conn.execute("COMMIT")
            return said
    except sqlite3.OperationalError as exc:
        if lifecycle.is_busy(exc):
            return "busy"
        raise
