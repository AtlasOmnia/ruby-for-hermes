"""Durable private work for one reviewed plan: explicit Start, two local steps, waiting and recovery.

Stdlib only. No model, network, message, subprocess or caller-supplied code; the only file touched is the private
SQLite file given to :func:`open_db`. Texts in a binding are inert data and are copied, never interpreted.

A trusted parent binds a plan with :func:`propose`: selected strategy digest, goal id/revision, owner, deadline, a cap on
checks (attempts), the required completion checks, one declared numeric need and the worksheet inputs (rows with a
value or ``None``, and options that require some amount of the need and refer to rows). Nothing runs until the owner
calls :func:`start` with ``reviewed=True`` on the current revision.

:func:`run_step` does at most one step for one plan. It claims the step in one transaction (the attempt row is both
the lease and the charge), computes outside any transaction, then saves only if the clock has not gone back, HOLD and
STOP are clear, the claim is still its own, and the plan's revision, Start, answer and deadline all still match.
Otherwise the result is dropped and the charge stays. Step ``worksheet`` lists supplied and missing values and then
waits for the typed answer; step ``compare`` uses that answer and the saved worksheet to prepare a comparison brief.
Values are never guessed. A brief is ``prepared`` only if every required check holds, else ``partial``; neither
completes the owner's goal. Only ``end(..., "met_by_owner")`` records that.

Every function returns a JSON-able dict: ``{"ok": True, "plan": view}`` or ``{"ok": False, "error": code}``; a refusal
changes nothing. Times are integer seconds from the caller's clock; a time behind the last one seen is refused, and
nothing is refunded. Count caps hold over the surviving ledger only, not against restoring an old copy of the file.
"""
from __future__ import annotations

from contextlib import contextmanager
import functools
import json
import math
import os
from pathlib import Path
import re
import sqlite3

LEASE = 60                     # seconds a claim stays live; after that another worker may take the step again
CHECKS = ("worksheet_saved", "answer_bound", "every_option_assessed", "gaps_disclosed", "one_feasible")
ENDS = ("cancelled", "revoked", "met_by_owner", "abandoned")
TERMINAL = ENDS + ("expired", "superseded")
BINDING = {"plan_id", "origin", "lane", "owner", "strategy_digest", "goal_id", "goal_revision", "deadline",
           "max_checks", "checks", "need", "inputs"}
EDITABLE = {"deadline", "max_checks", "checks", "need", "inputs"}
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_DIGEST = re.compile(r"[A-Za-z0-9:_.-]{8,160}")

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS controls(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
INSERT OR IGNORE INTO controls VALUES ('hold', 0), ('stop', 0), ('stop_gen', 0), ('last_seen', 0);
CREATE TABLE IF NOT EXISTS goal_heads(owner TEXT, goal TEXT, revision INTEGER NOT NULL,
  status TEXT NOT NULL, PRIMARY KEY(owner,goal));
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, binding TEXT NOT NULL, revision INTEGER NOT NULL,
  state TEXT NOT NULL, started_revision INTEGER, started_gen INTEGER, answer TEXT, answer_seq INTEGER NOT NULL,
  updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tombstones(id TEXT PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT NOT NULL,
  revision INTEGER NOT NULL, step TEXT NOT NULL, worker TEXT NOT NULL, answer_seq INTEGER NOT NULL,
  state TEXT NOT NULL, claimed_at INTEGER NOT NULL, lease_until INTEGER NOT NULL, finished_at INTEGER, output TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_claim ON attempts(plan_id) WHERE state = 'claimed';
CREATE UNIQUE INDEX IF NOT EXISTS one_winner ON attempts(plan_id, revision, step) WHERE state = 'done';
COMMIT;
"""


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


# ---- store ---------------------------------------------------------------------------------------------------------

def open_db(path):
    """Open (creating, mode 0600) the private disposable ``*.sqlite`` file. One connection per thread or process."""
    path = Path(path)
    if path.suffix != ".sqlite":
        raise ValueError("the private store must be a dedicated *.sqlite file")
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def reset(path):
    """Remove the whole store and its sidecars (close every connection first). Not forensic erasure."""
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)


def loads(text):
    """Strict JSON for bindings arriving as text: duplicate keys and NaN/Infinity raise ValueError."""
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(items)

    def constant(name):
        raise ValueError(f"non-finite {name}")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


@contextmanager
def _tx(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _api(fn):
    @functools.wraps(fn)
    def run(conn, *args):
        try:
            with _tx(conn):
                fn(conn, *args)
                return {"ok": True, "plan": _view(conn, args[0])}
        except _Refused as no:
            return {"ok": False, "error": no.code}
    return run


def _controls(conn):
    return {r["name"]: r["value"] for r in conn.execute("SELECT name, value FROM controls")}


def _observe(conn, now):
    """Refuse a clock behind the last time seen; otherwise remember it."""
    if not _int(now) or now < _controls(conn)["last_seen"]:
        raise _Refused("clock_behind")
    conn.execute("UPDATE controls SET value = ? WHERE name = 'last_seen'", (now,))


def _set(conn, pid, now, **cols):
    sets = ", ".join(f"{k} = ?" for k in cols)
    conn.execute(f"UPDATE plans SET {sets}, updated_at = ? WHERE id = ?", (*cols.values(), now, pid))


# ---- validation ----------------------------------------------------------------------------------------------------

def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _text(v, limit=240):
    return isinstance(v, str) and 0 < len(v) <= limit and v.isprintable()


def _exact(d, keys):
    return isinstance(d, dict) and set(d) == keys


def _validate(b):
    """Refuse anything but the exact binding shape; unknown keys (send, tools, report...) reject the whole record."""
    ok = (_exact(b, BINDING) and isinstance(b["plan_id"], str) and _ID.fullmatch(b["plan_id"])
          and b["origin"] == "synthetic" and b["lane"] == "personal" and _text(b["owner"], 64)
          and isinstance(b["strategy_digest"], str) and _DIGEST.fullmatch(b["strategy_digest"])
          and _text(b["goal_id"], 64) and _int(b["goal_revision"]) and b["goal_revision"] >= 1
          and _int(b["deadline"]) and b["deadline"] > 0 and _int(b["max_checks"]) and 2 <= b["max_checks"] <= 50
          and isinstance(b["checks"], list) and b["checks"] and all(isinstance(c, str) for c in b["checks"])
          and len(set(b["checks"])) == len(b["checks"]) and set(b["checks"]) <= set(CHECKS))
    if not ok:
        raise _Refused("bad_binding")
    n = b["need"]
    if not (_exact(n, {"name", "prompt", "unit", "min", "max"}) and isinstance(n["name"], str)
            and _ID.fullmatch(n["name"]) and _text(n["prompt"]) and _text(n["unit"], 40)
            and _num(n["min"]) and _num(n["max"]) and n["min"] <= n["max"]):
        raise _Refused("bad_need")
    i = b["inputs"]
    rows = i.get("rows") if isinstance(i, dict) else None
    options = i.get("options") if isinstance(i, dict) else None
    ok = (_exact(i, {"title", "rows", "options"}) and _text(i["title"])
          and isinstance(rows, list) and 1 <= len(rows) <= 50 and isinstance(options, list) and 1 <= len(options) <= 20
          and all(_exact(r, {"id", "label", "value", "unit"}) and isinstance(r["id"], str) and _ID.fullmatch(r["id"])
                  and _text(r["label"]) and (r["value"] is None or _num(r["value"])) and _text(r["unit"], 40)
                  for r in rows))
    ids = {r["id"] for r in rows} if ok else set()
    ok = ok and len(ids) == len(rows) and all(
        _exact(o, {"id", "label", "requires", "rows"}) and isinstance(o["id"], str) and _ID.fullmatch(o["id"])
        and _text(o["label"]) and _num(o["requires"]) and isinstance(o["rows"], list)
        and all(isinstance(r, str) and r in ids for r in o["rows"]) and len(set(o["rows"])) == len(o["rows"])
        for o in options)
    if not ok or len({o["id"] for o in options}) != len(options):
        raise _Refused("bad_inputs")


# ---- domain-independent steps --------------------------------------------------------------------------------------

def _total(values):
    s = math.fsum(values)
    return int(s) if all(_int(v) for v in values) else round(s, 6)


def _sums(rows):
    units = {}
    for r in rows:
        if r["value"] is not None:
            units.setdefault(r["unit"], []).append(r["value"])
    return {u: _total(v) for u, v in sorted(units.items())}


def _worksheet(b):
    """Step one: the supplied rows, which values are missing, known totals per unit and the question to ask."""
    rows = [{**r, "status": "missing" if r["value"] is None else "supplied"} for r in b["inputs"]["rows"]]
    return {"step": "worksheet", "title": b["inputs"]["title"], "rows": rows, "known_totals": _sums(rows),
            "missing": [r["id"] for r in rows if r["value"] is None], "question": dict(b["need"])}


def _compare(b, sheet, sheet_attempt, answer):
    """Step two: each option against the answered amount, with the known and unknown worksheet values it touches.

    Rows come from the saved worksheet, not re-read from inputs. ``order`` lists feasible options by fewest unknown
    values, then smallest requirement: a mechanical ordering, not a recommendation."""
    have, unit = answer["value"], b["need"]["unit"]
    rows = {r["id"]: r for r in sheet["rows"]}
    options = []
    for o in b["inputs"]["options"]:
        touched = [rows[r] for r in o["rows"]]
        options.append({"id": o["id"], "label": o["label"], "requires": o["requires"],
                        "feasible": o["requires"] <= have, "spare": _total([have, -o["requires"]]),
                        "known": _sums(touched), "unknown": [r["id"] for r in touched if r["value"] is None]})
    feasible = sorted((o for o in options if o["feasible"]), key=lambda o: (len(o["unknown"]), o["requires"], o["id"]))
    limits = [f"No value was supplied for {rows[r]['label']} ({r})." for r in sheet["missing"]]
    limits += [f"{o['label']} needs {o['requires']} {unit}; {have} available." for o in options if not o["feasible"]]
    return {"step": "compare", "basis": {"worksheet_attempt": sheet_attempt, "answer": answer},
            "available": {"name": answer["name"], "value": have, "unit": unit}, "options": options,
            "order": [o["id"] for o in feasible], "excluded": [o["id"] for o in options if not o["feasible"]],
            "limits": limits,
            "note": "Prepared locally from supplied values only; nothing was sent, bought, cancelled or changed."}


def _checks(b, sheet, brief):
    got = {"worksheet_saved": sheet is not None, "answer_bound": brief["basis"]["answer"]["seq"] > 0,
           "every_option_assessed": [o["id"] for o in brief["options"]] == [o["id"] for o in b["inputs"]["options"]],
           "gaps_disclosed": all(any(f"({r})" in line for line in brief["limits"]) for r in sheet["missing"]),
           "one_feasible": bool(brief["order"])}
    return {c: got[c] for c in b["checks"]}


# ---- plan controls (owner) -----------------------------------------------------------------------------------------

def _owned(conn, pid, actor):
    row = conn.execute("SELECT * FROM plans WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise _Refused("unavailable")
    if json.loads(row["binding"])["owner"] != actor:
        raise _Refused("not_owner")
    return row


def _done(conn, pid, revision):
    return {r["step"]: r for r in conn.execute(
        "SELECT * FROM attempts WHERE plan_id = ? AND revision = ? AND state = 'done'", (pid, revision))}


def _settled(conn, row):
    """``waiting`` when the worksheet is saved but the answer is not yet bound, else ``active``."""
    return "waiting" if "worksheet" in _done(conn, row["id"], row["revision"]) and row["answer"] is None else "active"


def _current(conn, binding):
    head = conn.execute('SELECT revision,status FROM goal_heads WHERE owner=? AND goal=?',
                        (binding['owner'],binding['goal_id'])).fetchone()
    return head is not None and tuple(head) == (binding['goal_revision'], 'active')


def sync_goal(conn, owner, goal_id, revision, status, now):
    """Trusted fixture host publishes every revision, including lifecycle changes.

    A proposal cannot advance this head. Never infer a change from an untrusted hint.
    A revision invalidates its old plans and derived outputs in the same transaction.
    """
    if not (_text(owner,64) and _text(goal_id,64) and _int(revision) and revision > 0
            and status in ('active','suspended','abandoned','completed','deleted')):
        return {'ok':False,'error':'bad_goal'}
    try:
        with _tx(conn):
            _observe(conn, now)
            old = conn.execute('SELECT revision,status FROM goal_heads WHERE owner=? AND goal=?',
                               (owner,goal_id)).fetchone()
            if old and tuple(old) == (revision,status):
                return {'ok':True}
            if old and (revision <= old['revision'] or old['status'] == 'deleted' or
                        (old['status'] in ('abandoned','completed') and status != 'deleted')):
                raise _Refused('stale_goal')
            conn.execute('INSERT OR REPLACE INTO goal_heads VALUES (?,?,?,?)', (owner,goal_id,revision,status))
            for row in conn.execute('SELECT id,binding,state FROM plans').fetchall():
                b = json.loads(row['binding'])
                if (b['owner'],b['goal_id']) != (owner,goal_id) or _current(conn,b):
                    continue
                pid = row['id']
                conn.execute("UPDATE attempts SET output=NULL, state=CASE WHEN state='claimed' "
                             "THEN 'dropped' ELSE state END WHERE plan_id=?", (pid,))
                if status == 'deleted':
                    conn.execute('DELETE FROM plans WHERE id=?',(pid,))
                    conn.execute('INSERT INTO tombstones VALUES (?,?)',(pid,now))
                else:
                    state = row['state'] if row['state'] in TERMINAL else 'superseded'
                    _set(conn,pid,now,state=state,answer=None,started_gen=None,started_revision=None)
            return {'ok':True}
    except _Refused as no:
        return {'ok':False,'error':no.code}


def propose(conn, binding, now):
    """Record a parent-bound plan as revision 1, state ``proposed``. Starts nothing."""
    try:
        with _tx(conn):
            _observe(conn, now)
            _validate(binding)
            pid = binding["plan_id"]
            if conn.execute("SELECT 1 FROM plans WHERE id = ? UNION SELECT 1 FROM tombstones WHERE id = ?",
                            (pid, pid)).fetchone():
                raise _Refused("id_taken")
            head = conn.execute('SELECT 1 FROM goal_heads WHERE owner=? AND goal=?',
                                (binding['owner'],binding['goal_id'])).fetchone()
            if head and not _current(conn,binding):
                raise _Refused('stale_goal')
            conn.execute("INSERT INTO plans(id, binding, revision, state, answer_seq, updated_at) "
                         "VALUES (?,?,1,'proposed',0,?)", (pid, json.dumps(binding, sort_keys=True), now))
            return {"ok": True, "plan": _view(conn, pid)}
    except _Refused as no:
        return {"ok": False, "error": no.code}


@_api
def start(conn, plan_id, actor, revision, reviewed, now):
    """Explicit reviewed Start of the current revision. Needs ``reviewed is True``; refused under STOP."""
    _observe(conn, now)
    row = _owned(conn, plan_id, actor)
    if reviewed is not True:
        raise _Refused("not_reviewed")
    c = _controls(conn)
    if c["stop"]:
        raise _Refused("stopped")
    if row["state"] not in ("proposed", "stopped"):
        raise _Refused("not_startable")
    if not _int(revision) or revision != row["revision"]:
        raise _Refused("stale_revision")
    if not _current(conn, json.loads(row['binding'])):
        raise _Refused('stale_goal')
    if now >= json.loads(row["binding"])["deadline"]:
        raise _Refused("deadline")
    conn.execute("UPDATE attempts SET state='dropped',finished_at=? WHERE plan_id=? AND state='claimed'",
                 (now, plan_id))
    _set(conn, plan_id, now, started_revision=revision, started_gen=c["stop_gen"])
    _set(conn, plan_id, now, state=_settled(conn, conn.execute("SELECT * FROM plans WHERE id = ?",
                                                               (plan_id,)).fetchone()))


@_api
def answer(conn, plan_id, actor, revision, name, value, now):
    """Bind the typed answer to the declared need of the current revision while ``waiting``; work resumes."""
    _observe(conn, now)
    row = _owned(conn, plan_id, actor)
    if not _int(revision) or revision != row["revision"]:
        raise _Refused("stale_revision")
    if row["state"] != "waiting":
        raise _Refused("not_waiting")
    need = json.loads(row["binding"])["need"]
    if name != need["name"]:
        raise _Refused("unknown_input")
    if not (_num(value) and need["min"] <= value <= need["max"]):
        raise _Refused("bad_answer")
    seq = row["answer_seq"] + 1
    _set(conn, plan_id, now, answer=json.dumps({"name": name, "value": value, "seq": seq}), answer_seq=seq,
         state="active")


@_api
def edit(conn, plan_id, actor, expected_revision, changes, now):
    """Change plan semantics: new revision, back to ``proposed``, answer cleared; needs a new reviewed Start."""
    _observe(conn, now)
    row = _owned(conn, plan_id, actor)
    if not (isinstance(changes, dict) and changes and set(changes) <= EDITABLE):
        raise _Refused("bad_edit")
    if row["state"] in TERMINAL:
        raise _Refused("not_editable")
    if not _int(expected_revision) or expected_revision != row["revision"]:
        raise _Refused("stale_revision")
    merged = {**json.loads(row["binding"]), **changes}
    _validate(merged)
    _set(conn, plan_id, now, binding=json.dumps(merged, sort_keys=True), revision=row["revision"] + 1,
         state="proposed", started_revision=None, started_gen=None, answer=None)


@_api
def pause(conn, plan_id, actor, now):
    """Stop new work and late commits for this plan until :func:`resume`."""
    _observe(conn, now)
    if _owned(conn, plan_id, actor)["state"] not in ("active", "waiting"):
        raise _Refused("not_running")
    _set(conn, plan_id, now, state="paused")


@_api
def resume(conn, plan_id, actor, revision, now):
    """Resume a paused plan on its current revision (the Start must still be valid: STOP turns pause into stopped)."""
    _observe(conn, now)
    row = _owned(conn, plan_id, actor)
    if row["state"] != "paused":
        raise _Refused("not_paused")
    if not _int(revision) or revision != row["revision"]:
        raise _Refused("stale_revision")
    conn.execute("UPDATE attempts SET state='dropped',finished_at=? WHERE plan_id=? AND state='claimed'",
                 (now, plan_id))
    _set(conn, plan_id, now, state=_settled(conn, row))


@_api
def end(conn, plan_id, actor, how, now):
    """Terminal owner decision: ``cancelled``, ``revoked``, ``met_by_owner`` (goal reached) or ``abandoned``."""
    _observe(conn, now)
    if how not in ENDS:
        raise _Refused("bad_end")
    if _owned(conn, plan_id, actor)["state"] in TERMINAL:
        raise _Refused("not_running")
    _set(conn, plan_id, now, state=how)


def delete(conn, plan_id, actor, now):
    """Remove the plan and every saved output; keep content-free attempt accounting and a tombstone against reuse."""
    try:
        with _tx(conn):
            _observe(conn, now)
            _owned(conn, plan_id, actor)
            conn.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
            conn.execute("INSERT INTO tombstones VALUES (?, ?)", (plan_id, now))
            conn.execute("UPDATE attempts SET output = NULL, state = CASE state WHEN 'claimed' THEN 'dropped' "
                         "ELSE state END WHERE plan_id = ?", (plan_id,))
            return {"ok": True, "plan": None}
    except _Refused as no:
        return {"ok": False, "error": no.code}


# ---- global controls (trusted host) --------------------------------------------------------------------------------

def _global(fn):
    @functools.wraps(fn)
    def run(conn, *args):
        try:
            with _tx(conn):
                fn(conn, *args)
                return {"ok": True, "controls": _controls(conn)}
        except _Refused as no:
            return {"ok": False, "error": no.code}
    return run


@_global
def hold(conn, on, now):
    """HOLD on/off: no new claims and no late commits while on. Starts survive."""
    _observe(conn, now)
    if on is False and _controls(conn)['hold']:
        conn.execute("UPDATE attempts SET state='dropped',finished_at=? WHERE state='claimed'", (now,))
    if type(on) is not bool:
        raise _Refused("bad_hold")
    conn.execute("UPDATE controls SET value = ? WHERE name = 'hold'", (1 if on is True else 0,))


@_global
def stop(conn, now):
    """STOP: no work, no Start, and every earlier Start is invalid even after :func:`clear_stop`."""
    _observe(conn, now)
    conn.execute("UPDATE controls SET value = CASE name WHEN 'stop' THEN 1 ELSE value + 1 END "
                 "WHERE name IN ('stop', 'stop_gen')")
    conn.execute("UPDATE plans SET state = 'stopped', updated_at = ? WHERE state IN ('active', 'waiting', 'paused')",
                 (now,))


@_global
def clear_stop(conn, now):
    """Clear STOP. Revives nothing: stopped plans need a new reviewed Start."""
    _observe(conn, now)
    conn.execute("UPDATE controls SET value = 0 WHERE name = 'stop'")


# ---- worker --------------------------------------------------------------------------------------------------------

def _claim(conn, worker, now, lease):
    c = _controls(conn)
    if not _int(now) or now < c["last_seen"]:
        return {"outcome": "clock_behind"}
    conn.execute("UPDATE controls SET value = ? WHERE name = 'last_seen'", (now,))
    if c["stop"]:
        return {"outcome": "stopped"}
    if c["hold"]:
        return {"outcome": "held"}
    leased = False
    for p in conn.execute("SELECT * FROM plans WHERE state = 'active' ORDER BY id").fetchall():
        b = json.loads(p["binding"])
        if p["started_gen"] != c["stop_gen"] or p["started_revision"] != p["revision"]:
            _set(conn, p["id"], now, state="stopped")
            continue
        if not _current(conn,b):
            _set(conn,p['id'],now,state='superseded')
            continue
        if now >= b["deadline"]:
            _set(conn, p["id"], now, state="expired")
            continue
        live = conn.execute("SELECT * FROM attempts WHERE plan_id = ? AND state = 'claimed'", (p["id"],)).fetchone()
        if live and live["lease_until"] > now:
            leased = True
            continue
        if live:
            conn.execute("UPDATE attempts SET state = 'lost' WHERE id = ?", (live["id"],))
        done = _done(conn, p["id"], p["revision"])
        if "worksheet" not in done:
            step = "worksheet"
        elif p["answer"] is None:
            _set(conn, p["id"], now, state="waiting")
            continue
        elif "compare" not in done:
            step = "compare"
        else:
            continue
        charged = conn.execute("SELECT COUNT(*) FROM attempts WHERE plan_id = ?", (p["id"],)).fetchone()[0]
        if charged + (2 if step == "worksheet" else 1) > b["max_checks"]:
            _set(conn, p["id"], now, state="exhausted")
            continue
        aid = conn.execute("INSERT INTO attempts(plan_id, revision, step, worker, answer_seq, state, claimed_at, "
                           "lease_until) VALUES (?,?,?,?,?,'claimed',?,?)",
                           (p["id"], p["revision"], step, worker, p["answer_seq"], now, now + lease)).lastrowid
        sheet = done.get("worksheet")
        return {"outcome": "claimed", "plan_id": p["id"], "step": step, "attempt": aid, "binding": b,
                "revision": p["revision"], "answer_seq": p["answer_seq"],
                "answer": json.loads(p["answer"]) if p["answer"] else None,
                "sheet": (json.loads(sheet["output"]), sheet["id"]) if sheet else None}
    return {"outcome": "leased" if leased else "idle"}


def _why_not(conn, claim, worker, now):
    """Reason the claimed result may not be saved now, or None."""
    c = _controls(conn)
    if not _int(now) or now < c["last_seen"]:
        return "clock_behind"
    conn.execute("UPDATE controls SET value = ? WHERE name = 'last_seen'", (now,))
    if c["stop"]:
        return "stopped"
    if c["hold"]:
        return "held"
    p = conn.execute("SELECT * FROM plans WHERE id = ?", (claim["plan_id"],)).fetchone()
    a = conn.execute("SELECT * FROM attempts WHERE id = ?", (claim["attempt"],)).fetchone()
    if p is None:
        return "deleted"
    if a["state"] != "claimed" or a["worker"] != worker:
        return "fenced"
    if p["revision"] != claim["revision"]:
        return "stale_revision"
    if p["state"] != "active":
        return "plan_" + p["state"]
    if p["started_gen"] != c["stop_gen"] or p["started_revision"] != p["revision"]:
        return "stale_start"
    if p["answer_seq"] != claim["answer_seq"]:
        return "stale_answer"
    if not _current(conn,json.loads(p['binding'])):
        return 'stale_goal'
    if now >= json.loads(p["binding"])["deadline"]:
        return "deadline"
    if now >= a["lease_until"]:
        return "lease_expired"
    return None


def _save(conn, claim, worker, out, now):
    why = _why_not(conn, claim, worker, now)
    if why is None:
        try:
            conn.execute("UPDATE attempts SET state = 'done', finished_at = ?, output = ? WHERE id = ?",
                         (now, json.dumps(out, sort_keys=True), claim["attempt"]))
        except sqlite3.IntegrityError:
            why = "duplicate"
    if why:
        conn.execute("UPDATE attempts SET state = 'dropped', finished_at = ? WHERE id = ? AND state = 'claimed'",
                     (now if _int(now) else None, claim["attempt"]))
        return why
    if claim["step"] == "worksheet":
        _set(conn, claim["plan_id"], now, state="waiting")
    else:
        _set(conn, claim["plan_id"], now, state="prepared" if all(out["checks"].values()) else "partial")
    return None


def run_step(conn, worker, clock, lease=LEASE, hook=None):
    """Do at most one step of one active plan; ``clock()`` gives integer seconds and is read at claim and at save.

    Returns ``{"outcome": ...}``: ``done`` or ``dropped`` (with ``reason``, plus ``plan_id``, ``step``, ``attempt``),
    ``idle``, ``leased`` (a live claim elsewhere), ``held``, ``stopped``, ``clock_behind`` or ``busy``. ``hook(name,
    info)`` is a test seam called at ``claimed``, ``computed`` and ``saved``; it is not a way to supply work."""
    hook = hook or (lambda name, info: None)
    try:
        with _tx(conn):
            claim = _claim(conn, worker, clock(), lease)
        if claim["outcome"] != "claimed":
            return claim
        info = {k: claim[k] for k in ("plan_id", "step", "attempt")}
        hook("claimed", info)
        b = claim["binding"]
        if claim["step"] == "worksheet":
            out = _worksheet(b)
        else:
            sheet, sheet_id = claim["sheet"]
            out = _compare(b, sheet, sheet_id, claim["answer"])
            out["checks"] = _checks(b, sheet, out)
        hook("computed", info)
        with _tx(conn):
            why = _save(conn, claim, worker, out, clock())
        hook("saved", info)
        return {"outcome": "dropped", "reason": why, **info} if why else {"outcome": "done", **info}
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            return {"outcome": "busy"}
        raise


# ---- local pull view -----------------------------------------------------------------------------------------------

def _output(row):
    return {**json.loads(row["output"]), "attempt": row["id"], "worker": row["worker"]} if row else None


def _view(conn, pid):
    p = conn.execute("SELECT * FROM plans WHERE id = ?", (pid,)).fetchone()
    if p is None:
        return None
    b = json.loads(p["binding"])
    counts = {s: 0 for s in ("claimed", "done", "dropped", "lost")}
    for r in conn.execute("SELECT state, COUNT(*) n FROM attempts WHERE plan_id = ? GROUP BY state", (pid,)):
        counts[r["state"]] = r["n"]
    last = conn.execute("SELECT MAX(claimed_at), MAX(finished_at) FROM attempts WHERE plan_id = ?", (pid,)).fetchone()
    done = _done(conn, pid, p["revision"])
    if not _current(conn,b):
        done = {}
    brief = _output(done.get("compare"))
    return {"id": pid, "revision": p["revision"], "state": p["state"], "owner": b["owner"],
            "goal": {"id": b["goal_id"], "revision": b["goal_revision"]}, "strategy_digest": b["strategy_digest"],
            "deadline": b["deadline"], "max_checks": b["max_checks"], "charged": sum(counts.values()),
            "attempts": counts, "waiting_for": b["need"] if p["state"] == "waiting" else None,
            "answer": json.loads(p["answer"]) if p["answer"] else None, "worksheet": _output(done.get("worksheet")),
            "brief": brief, "checks": brief["checks"] if brief else None,
            "goal_completed": p["state"] == "met_by_owner", "last_attempted": last[0], "last_finished": last[1]}


def view(conn, plan_id):
    """Current local state of one plan, or ``unavailable``. Read-only."""
    v = _view(conn, plan_id)
    return {"ok": True, "plan": v} if v else {"ok": False, "error": "unavailable"}


def brief(conn, plan_id, expected_revision):
    """The current inert brief of a prepared/partial plan at exactly ``expected_revision``, or ``unavailable``."""
    v = _view(conn, plan_id)
    if not v or not _int(expected_revision) or v["revision"] != expected_revision or v["state"] not in ("prepared", "partial") or not v["brief"]:
        return {"ok": False, "error": "unavailable"}
    return {"ok": True, "state": v["state"], "brief": v["brief"]}
