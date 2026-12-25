"""Create, review, start, answer, revise, pause, close and cancel a quote comparison, and show its result. Stdlib only:
no model, network, job or goal write.

Two side tables in ``ruby.db``, made by the first create (the store version is unchanged, so an older Ruby still opens
the store and ignores them). Reading never creates them. ``start`` is the person's consent to exactly the reviewed
revision; pause and cancel need no revision, so a late press is never refused because something else moved. The
scheduled steps are in ``worker.py``.
"""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

OPEN_MAX = 20       # comparisons that are not over
LIST_MAX = 50
QUOTES = (2, 10)
CHECKS = (2, 100)   # one scheduled step each; ``steps_left`` says how many a result still takes
BUSY_S = 5
OVER = ("closed", "cancelled")
DDL = """CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, state TEXT NOT NULL, title TEXT NOT NULL, goal_id INTEGER,
    currency TEXT NOT NULL, budget TEXT NOT NULL, deadline TEXT NOT NULL, stop_on TEXT NOT NULL,
    max_checks INTEGER NOT NULL, quotes TEXT NOT NULL, step TEXT NOT NULL DEFAULT 'terms', consent_at TEXT,
    next_wake TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
STEPS_DDL = """CREATE TABLE IF NOT EXISTS assignment_steps (
    id INTEGER PRIMARY KEY, assignment_id INTEGER NOT NULL, revision INTEGER NOT NULL, step TEXT NOT NULL,
    state TEXT NOT NULL, claimed_at TEXT NOT NULL, lease_until TEXT NOT NULL, finished_at TEXT, output TEXT)"""
AMOUNTS = ("goods", "delivery_fee", "tax")
QUOTE_KEYS = {"id", "vendor", "revision", "as_of", "currency", "goods", "delivery_fee", "tax", "delivers_by"}
FIELDS = {"list": set(), "pause": {"id"}, "cancel": {"id"}, "start": {"id", "revision"},
          "answer": {"id", "revision", "quotes"}, "revise": {"id", "revision", "quotes"}, "close": {"id", "revision"},
          "create": {"title", "goal_id", "currency", "budget", "deadline", "stop_on", "max_checks", "quotes"}}
FROM = {"start": ("draft", "paused"), "answer": ("waiting",), "revise": ("active", "waiting", "compared")}
_MONEY = re.compile(r"(0|[1-9][0-9]{0,8})(?:\.([0-9]{1,2}))?")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Refused(ValueError):
    """``args[0]`` is a fixed code; nothing was changed."""


def _need(ok, field):
    if not ok:
        raise Refused(f"invalid:{field}")


def _text(value, field, limit):
    _need(isinstance(value, str) and value.isprintable() and 1 <= len(value.strip()) <= limit, field)
    return value.strip()


def _count(value, field, low, high):
    _need(type(value) is int and low <= value <= high, field)
    return value


def _currency(value):
    _need(isinstance(value, str) and re.fullmatch(r"[A-Z]{3}", value), "currency")
    return value


def _date(value, field):
    _need(isinstance(value, str) and _DATE.fullmatch(value), field)
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise Refused(f"invalid:{field}") from None


def _money(value, field):
    """A decimal string with two places. Never a float, and never a guess at ``1,335.60``."""
    m = _MONEY.fullmatch(value) if isinstance(value, str) else None
    _need(m, field)
    return f"{m[1]}.{(m[2] or '').ljust(2, '0')}"


def quote(q):
    """One checked quote. ``None`` for an amount or the delivery date means not stated."""
    _need(isinstance(q, dict) and set(q) == QUOTE_KEYS, "quotes")
    _need(isinstance(q["id"], str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", q["id"]), "quotes")
    return {"id": q["id"], "vendor": _text(q["vendor"], "vendor", 80),
            "revision": _count(q["revision"], "revision", 1, 9999), "as_of": _date(q["as_of"], "as_of"),
            "currency": _currency(q["currency"]),
            **{k: None if q[k] is None else _money(q[k], k) for k in AMOUNTS},
            "delivers_by": None if q["delivers_by"] is None else _date(q["delivers_by"], "delivers_by")}


def _today(now):
    return now.astimezone().date().isoformat()      # this computer's day, as the person read it on the page


def past_stop(row, now):
    """The stop date is the last day Ruby may work on it."""
    return _today(now) > row["stop_on"]


def _iso(now):
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")


def connect(data):
    """The existing store; never creates it."""
    conn = sqlite3.connect((Path(data) / "ruby.db").as_uri() + "?mode=rw", uri=True, timeout=BUSY_S,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def is_busy(exc):
    return exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def scheduled(data):
    """Whether Ruby's registered mission job is on. Without it nothing works on a started comparison."""
    try:
        return json.loads((Path(data) / "mission_job" / "job.json").read_text(encoding="utf-8"))["state"] == "enabled"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def needs(row, quotes):
    """What the person must still find out before the quotes can be compared, in the order they were entered."""
    return [{"quote": q["id"], "field": k} for q in quotes
            for k in ([] if q["currency"] == row["currency"] else ["currency"])
            + [k for k in (*AMOUNTS, "delivers_by") if q[k] is None]]


def steps_left(step, missing):
    """The fewest checks that can still end in a result. Comparing is one, reading the quotes before it another. When
    something is missing, Ruby reads twice: once to ask for it and once with the answer."""
    return 1 if step == "compare" else 3 if missing else 2


def checks_used(conn, key):
    """Counted from the record of steps: a total, so no date or clock change gives any back."""
    return conn.execute("SELECT count(*) FROM assignment_steps WHERE assignment_id = ?", (key,)).fetchone()[0]


def _result(conn, row):
    """The one current result, or None. A revised quote takes it back at once: nothing shows an earlier one."""
    if row["state"] not in ("compared", "closed"):
        return None
    at, out = conn.execute("SELECT finished_at, output FROM assignment_steps WHERE assignment_id = ? AND step = 'compare' "
                           "AND state = 'done' ORDER BY id DESC LIMIT 1", (row["id"],)).fetchone()
    out = json.loads(out)
    return {"at": at, "decision": "choose" if out["ranking"] else "no_match",
            **{k: out[k] for k in ("ranking", "totals", "excluded", "sources", "checked")}}


def _present(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()


def _goal_exists(conn, goal_id):
    """Only whether it is there: a goal's title, reason and notes are never read or copied."""
    return bool(_present(conn, "goals") and conn.execute(
        "SELECT 1 FROM goals WHERE id = ? AND status != 'deleted'", (goal_id,)).fetchone())


def get(conn, key):
    row = conn.execute("SELECT * FROM assignments WHERE id = ?", (key,)).fetchone() \
        if _present(conn, "assignments") else None
    if row is None:
        raise Refused("not_found")
    return row


def items(conn, now):
    """What Controls shows: comparisons that are not over first, newest first."""
    if not _present(conn, "assignments"):
        return []
    over = ",".join("?" * len(OVER))
    rows = conn.execute(f"SELECT * FROM assignments ORDER BY state IN ({over}), id DESC LIMIT ?", (*OVER, LIST_MAX))
    out = []
    for r in rows:
        quotes = json.loads(r["quotes"])
        out.append({
            **{k: r[k] for k in ("id", "revision", "state", "title", "currency", "budget", "deadline", "stop_on",
                                 "max_checks", "created_at", "updated_at")},
            "quotes": quotes, "past_stop": past_stop(r, now), "checks_used": checks_used(conn, r["id"]),
            "checks_needed": steps_left(r["step"], r["state"] != "waiting" and needs(r, quotes)),
            "needs": needs(r, quotes) if r["state"] == "waiting" else [], "result": _result(conn, r),
            "goal": None if r["goal_id"] is None else {
                "id": r["goal_id"], "state": "linked" if _goal_exists(conn, r["goal_id"]) else "missing"}})
    return out


def _create(conn, now, f):
    title = _text(f["title"], "title", 120)
    currency, budget = _currency(f["currency"]), _money(f["budget"], "budget")
    _need(budget != "0.00", "budget")
    deadline, stop_on = _date(f["deadline"], "deadline"), _date(f["stop_on"], "stop_on")
    _need(deadline >= _today(now), "deadline")
    _need(stop_on >= _today(now), "stop_on")
    checks = _count(f["max_checks"], "max_checks", *CHECKS)
    _need(isinstance(f["quotes"], list) and QUOTES[0] <= len(f["quotes"]) <= QUOTES[1], "quotes")
    quotes = [quote(q) for q in f["quotes"]]
    _need(len({q["id"] for q in quotes}) == len(quotes), "quotes")
    _need(checks >= steps_left("terms", needs({"currency": currency}, quotes)), "max_checks")
    if f["goal_id"] is not None:
        _count(f["goal_id"], "goal_id", 1, 2**63 - 1)
        if not _goal_exists(conn, f["goal_id"]):
            raise Refused("goal_not_found")
    conn.execute(DDL)
    conn.execute(STEPS_DDL)
    over = ",".join("?" * len(OVER))
    if conn.execute(f"SELECT count(*) FROM assignments WHERE state NOT IN ({over})", OVER).fetchone()[0] >= OPEN_MAX:
        raise Refused("too_many")
    conn.execute("INSERT INTO assignments(revision, state, title, goal_id, currency, budget, deadline, stop_on, "
                 "max_checks, quotes, created_at, updated_at) VALUES (1,'draft',?,?,?,?,?,?,?,?,?,?)",
                 (title, f["goal_id"], currency, budget, deadline, stop_on, checks, json.dumps(quotes), _iso(now),
                  _iso(now)))


def _open_to_work(row, now, f):
    """What Start, an answer and a revised quote need first: the version the person saw and a stop date ahead."""
    if row["revision"] != _count(f["revision"], "revision", 1, 2**63 - 1):
        raise Refused("stale_revision")
    if row["state"] not in FROM[f["op"]]:
        raise Refused("bad_state")
    if past_stop(row, now):
        raise Refused("past_stop")


def _answered(row, given):
    """The stored quotes with newer versions of some of them. Only quotes of the reviewed vendors."""
    quotes = {q["id"]: q for q in json.loads(row["quotes"])}
    _need(isinstance(given, list) and given, "quotes")
    given = [quote(q) for q in given]
    _need(len({q["id"] for q in given}) == len(given) and all(q["id"] in quotes for q in given), "quotes")
    for q in given:
        _need(q["vendor"] == quotes[q["id"]]["vendor"], "vendor")
        if q["revision"] <= quotes[q["id"]]["revision"]:
            raise Refused("stale_quote")
        quotes[q["id"]] = q
    return json.dumps(list(quotes.values()))


def _move(conn, now, op, f):
    row = get(conn, _count(f["id"], "id", 1, 2**63 - 1))
    if op in FROM:
        _open_to_work(row, now, f)
        quotes, step = (row["quotes"], row["step"]) if op == "start" else (_answered(row, f["quotes"]), "terms")
        # Never start work that cannot end in a result, nor take back a result that Ruby could not replace.
        if checks_used(conn, row["id"]) + steps_left(step, needs(row, json.loads(quotes))) > row["max_checks"]:
            raise Refused("limit_reached")
        conn.execute("UPDATE assignments SET state = 'active', revision = revision + 1, quotes = ?, step = ?, "
                     "consent_at = ?, next_wake = ?, updated_at = ? WHERE id = ?",
                     (quotes, step, _iso(now), _iso(now), _iso(now), row["id"]))
        return
    target, only = {"pause": ("paused", "active"), "close": ("closed", "compared"), "cancel": ("cancelled", None)}[op]
    if row["state"] == target:
        return
    if op == "close" and row["revision"] != _count(f["revision"], "revision", 1, 2**63 - 1):
        raise Refused("stale_revision")
    if row["state"] in OVER or (only and row["state"] != only):
        raise Refused("bad_state")
    conn.execute("UPDATE assignments SET state = ?, revision = revision + 1, next_wake = NULL, updated_at = ? "
                 "WHERE id = ?", (target, _iso(now), row["id"]))


def command(data, req, now=None):
    """The one entry Controls uses. ``{"ok": True, "items": [...], "scheduled": bool}`` or a fixed code:
    ``{"ok": False, "code": ...}``."""
    now = now or datetime.now(timezone.utc)
    try:
        op = req.get("op")
        _need(isinstance(op, str) and op in FIELDS, "op")
        _need(set(req) == FIELDS[op] | {"op"}, "payload")
        if not (Path(data) / "ruby.db").exists():
            if op == "list":
                return {"ok": True, "items": [], "scheduled": scheduled(data)}
            raise Refused("no_store")
        with closing(connect(data)) as conn:
            if op == "list":
                conn.execute("PRAGMA query_only = ON")
                return {"ok": True, "items": items(conn, now), "scheduled": scheduled(data)}
            conn.execute("BEGIN IMMEDIATE")      # closing without COMMIT rolls back
            if op == "create":
                _create(conn, now, req)
            else:
                _move(conn, now, op, req)
            reply = items(conn, now)
            conn.execute("COMMIT")
            return {"ok": True, "items": reply, "scheduled": scheduled(data)}
    except Refused as exc:
        return {"ok": False, "code": exc.args[0]}
    except sqlite3.OperationalError as exc:
        if is_busy(exc):
            return {"ok": False, "code": "store_busy"}
        raise
