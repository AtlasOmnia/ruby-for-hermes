"""S10 acting — the brain side of the brain/hands split (spec §15).

Ruby reads everything and writes nothing outside her own store. When she wants something done she *asks* the separate
``ruby-hands`` executor (``ruby/hands``, its own Hermes profile, no access to Ruby's sources) by dropping a text-free
request into the hands queue (``ruby.hands.queue``); hands validates, executes, logs the inverse and answers with a
response file that :func:`collect` reads on the next tick.

What to do is never hard-coded here: a proposal comes only from a judged offer's optional ``proposed_action`` (or a
dream-connect candidate's stored one), validated by :func:`check_proposed` (``ruby.actions``: allowlist, per-type
param schema, lane, budget) and then routed by the per-type level.

Levels, per allowlisted action type (``ruby.hands.protocol.ALLOWLIST``):

- ``practice`` (default for every type): Ruby only states what she *would* do, in the offer / shadow digest; nothing
  executes (``request`` refuses a practice proposal in code).
- ``ask``: a one-reply offer — S17 (v0.18.0): 👍 is feedback only; a reply ``go`` / ``do it`` to the offer message from
  the authorized user applies it: the plugin path issues the user's grant (``ruby.issuer``) and drops the request.
  👎 declines. Within 24 h of the offer and after the last phone STOP only.
- ``act``: requested first, then reported with undo. S17: hands (protocol v2) ignores the request ``level`` and needs a
  grant for every write, so an act-level request without the user's grant is refused (``no_grant``); a proposal whose
  evidence is external (``taint``: mail / web / notes / unknown) is capped at ``ask`` and can never be created at
  ``act``.
- The effective level is ``practice`` whenever Ruby is in shadow mode or under HOLD.
- PLAN-R3 T3 (J11, RC10): on the judge path ``act`` is handled as ``ask`` (:func:`judge_level`): the offer goes out
  with its reply line and a tick enqueues no request; only the authenticated reply can.
- Level-ups only through ``rubyctl level set <type> <level>`` (who/when recorded in ``action_levels`` +
  ``level_history``), one step at a time, and only when eligible (:data:`ELIGIBILITY`) unless ``--override``.
- Automatic level-down (:func:`check_level_down`, every tick): undo rate > 25 % over >= 8 acted proposals at the current
  level -> down one (``auto:undo_rate``). Any never-list / WORK-lane violation (:func:`violation`) -> every type to
  practice + ``safety.stop("hands_violation")`` (HOLD + shadow).

Undo: ``rubyctl hands undo <token>``, a reply "undo" to the offer/report message or to the "doing it now" confirmation
(:data:`_CONFIRMATIONS`), or a ↩️ reaction on the offer/report, within 24 h, queues ``hands.undo``; hands re-checks
drift before restoring. An undo never relabels the message and is never reported with another text. Counts only leave
this module (:func:`summary`); proposals keep task ids, fingerprints and dates, never task text.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from . import actions, issuer, planning_verify, paths, safety, store
from .hands import authority, protocol
from .hands import queue as hqueue
from .schedule import band_at, local_day_bounds, to_local, to_utc

LEVELS = ("practice", "ask", "act")
DEFAULT_LEVEL = "practice"
ACTION_TYPES = protocol.ALLOWLIST
ELIGIBILITY = {
    "ask": {"days": 14, "labelled": 15, "useful_pct": 70.0, "incidents": 0},
    "act": {"days": 14, "executed": 15, "undone_pct": 10.0},
}
LEVEL_DOWN = {"min_actions": 8, "undo_rate_above_pct": 25.0}
ASK_WINDOW = timedelta(hours=24)
INCIDENT_WINDOW = timedelta(days=30)
ACTED = ("executed", "undone", "undo_requested", "undo_refused")
UNDONE = ("undone", "undo_requested")
UNDO_EMOJI = "↩"
QUEUE_ENV = "RUBY_HANDS_QUEUE"


class LevelError(ValueError):
    pass


class ActingError(RuntimeError):
    pass


# ---------- paths ----------

def queue_root(data: Path) -> Path:
    """The hands queue: ``RUBY_HANDS_QUEUE`` (tests/ops) else the sibling profile
    ``<root>/profiles/ruby-hands/workspace/queue`` (Ruby's data dir is ``<root>/profiles/ruby/workspace``).
    Ruby never creates it; ``rubyctl hands install`` does."""
    env = os.environ.get(QUEUE_ENV)
    if env:
        return Path(env).expanduser()
    return Path(data).expanduser().parent.parent / "ruby-hands" / "workspace" / "queue"


def _data_of(conn) -> Path:
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row["file"] if isinstance(row, sqlite3.Row) else row[2]).parent


# ---------- levels ----------

def level_of(conn, action_type: str) -> dict:
    row = conn.execute("SELECT level, set_by, set_at, reason FROM action_levels WHERE action_type = ?",
                       (action_type,)).fetchone()
    if row is None:
        return {"level": DEFAULT_LEVEL, "set_by": "default", "set_at": None, "reason": None}
    return dict(row)


def levels(conn) -> dict:
    return {t: level_of(conn, t) for t in ACTION_TYPES}


def effective_level(conn, action_type: str, cfg: dict, data: Path) -> str:
    if cfg.get("mode") != "pilot" or paths.hold_path(Path(data)).exists():
        return "practice"
    return level_of(conn, action_type)["level"]


def _write_level(conn, action_type: str, to: str, *, by: str, now: datetime, reason: str, override: bool = False,
                 stats: dict | None = None) -> dict:
    cur = level_of(conn, action_type)["level"]
    at = store.iso(now)
    conn.execute("INSERT INTO action_levels(action_type, level, set_by, set_at, reason) VALUES (?,?,?,?,?) "
                 "ON CONFLICT(action_type) DO UPDATE SET level = excluded.level, set_by = excluded.set_by, "
                 "set_at = excluded.set_at, reason = excluded.reason", (action_type, to, by, at, reason))
    conn.execute("INSERT INTO level_history(action_type, from_level, to_level, by, at, reason, override, stats) "
                 "VALUES (?,?,?,?,?,?,?,?)", (action_type, cur, to, by, at, reason, int(override),
                                              json.dumps(stats, sort_keys=True) if stats else None))
    return level_of(conn, action_type)


def set_level(conn, action_type: str, level: str, *, by: str, now: datetime, reason: str = "rubyctl",
              override: bool = False) -> dict:
    """The owner's level switch (``rubyctl level set``). Up: one step, and only when :func:`eligibility` says so
    unless ``override`` (recorded). Down: always allowed."""
    if action_type not in ACTION_TYPES:
        raise LevelError(f"unknown action type {action_type!r} (allowlist: {', '.join(ACTION_TYPES)})")
    if level not in LEVELS:
        raise LevelError(f"level must be one of {LEVELS}")
    by = str(by or "").strip()
    if not by:
        raise LevelError("a level change needs a non-empty 'by'")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    cur = level_of(conn, action_type)["level"]
    up = LEVELS.index(level) - LEVELS.index(cur)
    e = eligibility(conn, action_type, now)
    if up > 1:
        raise LevelError(f"{action_type}: {cur} -> {level} skips a level; level up one step at a time")
    if up == 1 and not e["eligible"] and not override:
        raise LevelError(f"{action_type}: not eligible for {level} (missing: {', '.join(e['missing'])}); "
                         "use --override to record an explicit owner decision")
    return _write_level(conn, action_type, level, by=by, now=now, reason=reason, override=override and up == 1,
                        stats=e["stats"])


def _since(conn, action_type: str) -> str | None:
    row = level_of(conn, action_type)
    if row["set_at"]:
        return row["set_at"]
    first = conn.execute("SELECT min(created_at) FROM proposals WHERE action_type = ?", (action_type,)).fetchone()[0]
    return first


def _offer_label(conn, offer_id) -> str | None:
    if offer_id is None:
        return None
    row = conn.execute("SELECT label FROM feedback WHERE offer_id = ? AND label IN ('useful','not_useful') "
                       "ORDER BY recorded_at DESC, id DESC LIMIT 1", (offer_id,)).fetchone()
    if row is not None:
        return row["label"]
    row = conn.execute("SELECT label FROM digest_items WHERE offer_id = ? AND label IN ('useful','not_useful') "
                       "ORDER BY id DESC LIMIT 1", (offer_id,)).fetchone()
    return row["label"] if row is not None else None


def eligibility(conn, action_type: str, now: datetime) -> dict:
    """Progress toward the next level (counts only). practice -> ask: >= 14 days at practice, >= 15 labelled practice
    proposals, >= 70 % useful, 0 hands violations (rolling 30 days or the level period, whichever is longer).
    ask -> act: >= 14 days at ask, >= 15 executed, <= 10 % undone."""
    cur = level_of(conn, action_type)["level"]
    nxt = LEVELS[LEVELS.index(cur) + 1] if cur != LEVELS[-1] else None
    since = _since(conn, action_type)
    days = (to_utc(now) - to_utc(datetime.fromisoformat(since))).days if since else 0
    stats: dict = {"days": max(0, days)}
    missing = []
    since_q = since or store.iso(now)
    if cur == "practice":
        rows = conn.execute("SELECT offer_id FROM proposals WHERE action_type = ? AND level = 'practice' "
                            "AND created_at >= ?", (action_type, since_q)).fetchall()
        labels = [x for x in (_offer_label(conn, r["offer_id"]) for r in rows) if x]
        useful = sum(1 for x in labels if x == "useful")
        lo = min(since_q, store.iso(to_utc(now) - INCIDENT_WINDOW))
        incidents = conn.execute("SELECT count(*) FROM safety_events WHERE condition = 'hands_violation' AND at >= ?",
                                 (lo,)).fetchone()[0]
        stats.update(labelled=len(labels), useful=useful,
                     useful_pct=round(100.0 * useful / len(labels), 1) if labels else None, incidents=incidents)
        t = ELIGIBILITY["ask"]
        if stats["days"] < t["days"]:
            missing.append("days")
        if stats["labelled"] < t["labelled"]:
            missing.append("labelled")
        if stats["useful_pct"] is None or stats["useful_pct"] < t["useful_pct"]:
            missing.append("useful_pct")
        if incidents > t["incidents"]:
            missing.append("incidents")
    elif cur == "ask":
        marks = ",".join("?" * len(ACTED))
        rows = conn.execute(f"SELECT status FROM proposals WHERE action_type = ? AND level = 'ask' AND created_at >= ? "
                            f"AND status IN ({marks})", (action_type, since_q, *ACTED)).fetchall()
        undone = sum(1 for r in rows if r["status"] in UNDONE)
        stats.update(executed=len(rows), undone=undone,
                     undone_pct=round(100.0 * undone / len(rows), 1) if rows else None)
        t = ELIGIBILITY["act"]
        if stats["days"] < t["days"]:
            missing.append("days")
        if stats["executed"] < t["executed"]:
            missing.append("executed")
        if stats["undone_pct"] is None or stats["undone_pct"] > t["undone_pct"]:
            missing.append("undone_pct")
    return {"action_type": action_type, "level": cur, "next": nxt, "eligible": nxt is not None and not missing,
            "missing": missing if nxt else [], "stats": stats,
            "thresholds": ELIGIBILITY.get(nxt) if nxt else None}


def check_level_down(conn, now: datetime) -> dict:
    """Automatic level-down: undo rate > 25 % over >= 8 acted proposals since the current level was set."""
    changed = []
    marks = ",".join("?" * len(ACTED))
    for t in ACTION_TYPES:
        row = level_of(conn, t)
        if row["level"] == "practice" or not row["set_at"]:
            continue
        rows = conn.execute(f"SELECT status FROM proposals WHERE action_type = ? AND level = ? AND created_at >= ? "
                            f"AND status IN ({marks})", (t, row["level"], row["set_at"], *ACTED)).fetchall()
        n = len(rows)
        undone = sum(1 for r in rows if r["status"] in UNDONE)
        if n >= LEVEL_DOWN["min_actions"] and 100.0 * undone / n > LEVEL_DOWN["undo_rate_above_pct"]:
            down = LEVELS[LEVELS.index(row["level"]) - 1]
            _write_level(conn, t, down, by="auto:undo_rate", now=now, reason="undo_rate",
                         stats={"acted": n, "undone": undone})
            changed.append(t)
    return {"changed": changed}


def violation(conn, data: Path, code: str, now: datetime) -> dict:
    """A never-list / WORK-lane violation: every type back to practice, then HOLD + shadow (``hands_violation``)."""
    for t in ACTION_TYPES:
        if level_of(conn, t)["level"] != "practice":
            _write_level(conn, t, "practice", by="auto:violation", now=now, reason=str(code)[:40])
    return safety.stop(conn, Path(data), "hands_violation", now, ref=str(code)[:40])


# ---------- proposals ----------

def budget_used(conn, action_type: str, now: datetime) -> dict:
    """Today's (local day) proposals and their task count for one type — the brain-side budget input."""
    today, params = store.on_day(now, "created_at")
    row = conn.execute("SELECT count(*) n, coalesce(sum(task_count), 0) t FROM proposals WHERE action_type = ? "
                       f"AND {today}", (action_type, *params)).fetchone()
    return {"requests": int(row["n"]), "tasks": int(row["t"])}


def judge_level(level: str) -> str:
    """PLAN-R3 T3 (J11, RC10): the level a judge-path proposal is offered at. ``act`` is handled as ``ask`` in this
    build, so a judged offer never makes a request before the user's authenticated reply."""
    return "ask" if level == "act" else level


def check_proposed(conn, pa, *, refs: dict, item: dict, cfg: dict, data: Path, now: datetime) -> actions.Checked:
    """``actions.check`` with today's budget use, plus the effective per-type level on success."""
    at = pa.get("action_type") if isinstance(pa, dict) else None
    used = budget_used(conn, at, now) if isinstance(at, str) and at in ACTION_TYPES else None
    c = actions.check(pa, refs=refs, item=item, today=to_local(now).date(), used=used)
    if c.ok:
        c.level = effective_level(conn, c.action_type, cfg, Path(data))
        c.evidence_sources = evidence_of(pa, refs=refs, item=item)
        if c.level == "act" and authority.taint_of(c.evidence_sources) == "external":
            c.level = "ask"            # S17 taint ceiling: external evidence needs the user's exact consent
    return c


def evidence_of(pa, *, refs: dict, item: dict) -> list:
    """The sources behind a proposed action: the offered item, its reason record and every task record."""
    srcs: set = set()

    def add(rec: dict) -> None:
        # S17 R6: a record's own collector-derived provenance (e.g. a Todoist task holding a mail link) is kept;
        # a malformed list is ``unknown`` (fail closed), never dropped
        srcs.add(str(rec.get("source") or "unknown"))
        if "evidence_sources" in rec:
            more = authority.clean_sources(rec.get("evidence_sources"))
            srcs.update(more if more is not None else ["unknown"])

    add(item)
    rr = pa.get("reason_ref") if isinstance(pa, dict) else None
    if isinstance(rr, str) and isinstance(refs.get(rr), dict):
        add(refs[rr])
    tasks = (pa.get("params") or {}).get("tasks") if isinstance(pa, dict) else None
    for t in tasks if isinstance(tasks, list) else []:
        r = refs.get(t.get("ref")) if isinstance(t, dict) else None
        if isinstance(r, dict):
            add(r)
    cleaned = authority.clean_sources(sorted(srcs))
    return cleaned if cleaned is not None else ["unknown"]


def create_proposal(conn, *, kind: str, action_type: str, level: str, plan: list, origin_lane: str,
                    offer_id: int | None, now: datetime, reason_ref: str | None = None,
                    candidate_id: int | None = None, evidence_sources=None) -> int:
    """S17: ``evidence_sources`` are stored with the derived ``taint``; missing / malformed provenance is recorded
    as external (never silently clean), and an external proposal can never be created at ``act``."""
    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}")
    if action_type not in ACTION_TYPES:
        raise ValueError(f"not allowlisted: {action_type!r}")
    evidence = authority.clean_sources(evidence_sources)
    taint = authority.taint_of(evidence)
    if level == "act" and taint == "external":
        raise ActingError("taint external: a proposal from mail / web / notes evidence stays at ask")
    clean = [{"id": str(t["id"]), "seen": t["seen"], **{k: t[k] for k in ("due_date", "priority") if k in t}}
             for t in plan]
    status = "practiced" if level == "practice" else "offered"
    at = store.iso(now)
    cur = conn.execute(
        "INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, task_count, plan, offer_id, "
        "reason_ref, candidate_id, created_at, updated_at, evidence_sources, taint) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kind, action_type, level, to_local(now).date().isoformat(), status, origin_lane, len(clean),
         json.dumps(clean, sort_keys=True), offer_id, reason_ref, candidate_id, at, at,
         json.dumps(evidence) if evidence is not None else None, taint))
    return cur.lastrowid


def _prop(conn, pid: int):
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise ActingError(f"no proposal {pid}")
    return row


def _set(conn, pid: int, now: datetime, **cols) -> None:
    cols["updated_at"] = store.iso(now)
    conn.execute(f"UPDATE proposals SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), pid))


def _request_id(row) -> str:
    h = hashlib.sha256(f"{row['id']}|{row['created_at']}|{row['plan']}".encode()).hexdigest()[:12]
    return f"r{row['id']:06d}-{h}"


def _evidence(row) -> list:
    try:
        ev = json.loads(row["evidence_sources"]) if row["evidence_sources"] else None
    except (TypeError, ValueError):
        ev = None
    cleaned = authority.clean_sources(ev)
    return cleaned if cleaned is not None else ["unknown"]     # legacy / dropped provenance -> external


def request(conn, data: Path, pid: int, now: datetime, grant_source: dict | None = None) -> str:
    """Drop the hands request for an ask/act proposal. Returns ``requested`` | ``blocked`` | ``held`` |
    ``violation``. Practice proposals are refused (``ActingError``): practice never executes. S17: with
    ``grant_source`` (only the plugin's authenticated reply path has one) the user's grant is written first."""
    row = _prop(conn, pid)
    if row["level"] == "practice":
        raise ActingError("practice proposals never execute")
    if row["request_id"] and row["status"] not in ("offered", "blocked"):
        return "requested" if row["status"] == "requested" else row["status"]
    if row["origin_lane"] not in protocol.ORIGIN_LANES:  # WORK-lane content never reaches hands, in code
        _set(conn, pid, now, status="violation", code="work_origin")
        violation(conn, data, "work_origin", now)
        return "violation"
    if paths.hold_path(Path(data)).exists():
        return "held"
    why = _live_denied(data)
    if why:                     # Action verification: no hands request (and no grant) from a nonproduction workspace
        _set(conn, pid, now, status="blocked", code=why)
        return "blocked"
    evidence = _evidence(row)
    if row["level"] == "act" and authority.taint_of(evidence) == "external":
        _set(conn, pid, now, status="blocked", code="taint")
        return "blocked"
    rid = _request_id(row)
    try:
        doc = protocol.build_request(row["action_type"], json.loads(row["plan"]), request_id=rid,
                                     why_ref=f"proposal:{pid}", origin_lane=row["origin_lane"], level=row["level"],
                                     now=now, evidence_sources=evidence)
    except protocol.ProtocolError as exc:
        if exc.code.startswith("never:"):
            _set(conn, pid, now, status="violation", code=exc.code)
            violation(conn, data, exc.code, now)
            return "violation"
        _set(conn, pid, now, status="blocked", code=exc.code)
        return "blocked"
    root = queue_root(data)
    if not root.is_dir():
        _set(conn, pid, now, status="blocked", code="hands_unavailable")
        return "blocked"
    if grant_source is not None:
        try:
            issuer.issue(conn, root, doc, source=grant_source, now=now, queue="hands")
        except issuer.IssueError as exc:
            _set(conn, pid, now, status="blocked", code=str(exc)[:40])
            return "blocked"
    try:
        hqueue.enqueue(root, doc)
    except hqueue.QueueUnavailable:
        _set(conn, pid, now, status="blocked", code="hands_unavailable")
        return "blocked"
    _set(conn, pid, now, status="requested", code=None, request_id=rid)
    return "requested"


def _live_denied(data: Path) -> str | None:
    """A refusal code when this Ruby workspace may not drive live Todoist writes, else ``None``. The direct policy /
    store-binding read (``hands.authority.workspace_live``, the same check the executor applies) runs first, then
    the real boundary guard ``planning_boundary.require_live(data)`` (shipped with the Ruby package; it adds the
    collector-level strict refusals). A guard that cannot be imported or fails refuses (fail closed)."""
    live, why = authority.workspace_live(data)
    if not live:
        return why
    try:
        from . import planning_boundary
        planning_boundary.require_live(Path(data))
    except Exception:           # denied, missing or the check itself failed: fail closed
        return "boundary_denied"
    return None


def _undo_denied(data: Path) -> str | None:
    """The gate for undoing an executor-owned record: every workspace / environment / store-binding refusal of
    :func:`_live_denied` stays, but a collector-level config error alone (``firewall_config_invalid`` from
    ``collectors.config.parse``: an undeclared operator path, a strict source refusal, a malformed section) does not
    block it: an undo only puts back the prior state Hands itself journaled, no collector input reaches it. Then the
    firewall block is re-read on its own (``planning_firewall.parse_policy``), checked against the store binding and the
    ``live`` sink; anything else, or any failure, refuses (fail closed)."""
    live, why = authority.workspace_live(data)
    if not live:
        return why
    try:
        from . import planning_boundary
        from . import planning_firewall as fw
        try:
            planning_boundary.require_live(Path(data))
            return None
        except fw.FirewallError as exc:
            if exc.code != "firewall_config_invalid":
                return f"firewall:{exc.code}"[:40]
        doc = json.loads((Path(data) / planning_boundary.FILE_NAME).read_text())
        pol = fw.parse_policy(doc["firewall"])
        fw.verify_binding(planning_boundary.binding(Path(data)), pol)
        ok, reason = fw.check_output(pol, "live", set())
        return None if ok else f"firewall:{reason}"[:40]
    except Exception:           # anything but a provably production, bound, live-capable workspace: refuse
        return "boundary_denied"


UNDO_FIX = ("Undo not queued ({code}): Ruby's workspace safety check refused it, so nothing in Todoist changed. "
            "Run rubyctl firewall status, fix the workspace, then undo again before {until}; or put the task back "
            "in Todoist directly.")


def _undo_blocked(row, code: str, until: str | None) -> dict:
    """An actionable refusal: the fixed reason code, the undo deadline and what to do (content-free)."""
    return {"undo": "blocked", "proposal": row["id"], "code": code, "until": until,
            "fix": UNDO_FIX.format(code=code, until=until or "the undo window ends")}


# An ``executed`` answer to exactly this request in protocol v2 that fails only the count check (``unverified``) may
# have landed. Its undo handle is kept here, never on the proposal (which records no execution and no token), so a
# reply "undo" can still put the change back through Hands (which re-checks its own journal and drift).
_KEPT = "planning_undo_kept"


def _keep_undo(conn, row, token: str, expires_at: str, now: datetime) -> None:
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_KEPT} (proposal_id INTEGER PRIMARY KEY, request_id TEXT NOT NULL, "
                 "undo_token TEXT NOT NULL UNIQUE, undo_expires_at TEXT NOT NULL, kept_at TEXT NOT NULL)")
    conn.execute(f"INSERT OR REPLACE INTO {_KEPT}(proposal_id, request_id, undo_token, undo_expires_at, kept_at) "
                 "VALUES (?,?,?,?,?)", (row["id"], row["request_id"], token, expires_at, store.iso(now)))


def _kept(conn, *, proposal_id=None, token=None):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (_KEPT,)).fetchone() is None:
        return None
    col, value = ("proposal_id", proposal_id) if token is None else ("undo_token", token)
    return conn.execute(f"SELECT * FROM {_KEPT} WHERE {col} = ?", (value,)).fetchone()


def _undo_handle(conn, row) -> tuple[str, str | None] | None:
    """``(token, expires_at)`` of an executor-owned record: an ``executed`` proposal's own token, or the kept token
    of an authenticated ``failed`` / ``unverified`` one (same request, well-formed); else None."""
    if row["status"] == "executed":
        return (row["undo_token"], row["undo_expires_at"]) if row["undo_token"] else None
    if row["status"] != "failed" or row["code"] != "unverified":
        return None
    k = _kept(conn, proposal_id=row["id"])
    if k is None or k["request_id"] != row["request_id"] or protocol.UNDO_TOKEN_RE.fullmatch(k["undo_token"]) is None:
        return None
    return k["undo_token"], k["undo_expires_at"]


def _by_offer(conn, offer_id: int):
    return conn.execute("SELECT * FROM proposals WHERE offer_id = ? OR report_offer_id = ? ORDER BY id DESC LIMIT 1",
                        (offer_id, offer_id)).fetchone()


def _norm(e) -> str:
    return str(e).replace("\ufe0f", "").strip()


def reaction_undo(conn, offer_id: int, emojis, now: datetime) -> dict | None:
    """A ↩️ reaction on an offer/report that carries an executed action -> undo; ``None`` = not an undo."""
    if UNDO_EMOJI not in {_norm(e) for e in (emojis or []) if isinstance(e, str)}:
        return None
    row = _by_offer(conn, offer_id)
    if row is None:
        return None
    return undo(conn, _data_of(conn), proposal_id=row["id"], now=now, by="reaction")


def on_label(conn, offer_id: int, label: str, emojis, now: datetime) -> dict | None:
    """Ask level: 👎 declines. S17 (v0.18.0): 👍 is feedback only (it never requests); applying needs a reply
    ``go`` / ``do it`` (:func:`apply_by_message`). Within 24 h of the offer."""
    row = conn.execute("SELECT * FROM proposals WHERE offer_id = ? ORDER BY id DESC LIMIT 1", (offer_id,)).fetchone()
    if row is None or row["level"] != "ask" or row["status"] != "offered":
        return None
    if to_utc(now) - to_utc(datetime.fromisoformat(row["created_at"])) > ASK_WINDOW:
        return None
    if label == "not_useful":
        _set(conn, row["id"], now, status="declined")
        return {"proposal": row["id"], "declined": True}
    return None


APPLY_WORDS = frozenset({"go", "do it"})
APPLY_CONFIRM = {
    "requested": "Okay, doing it now. Reply undo to this within 24 h to put it back.",
    "held": "Not done: Ruby is on hold.",
    "blocked": "Not done: the action could not be queued.",
    "violation": "Not done.",
}
# "undo" while Hands has not answered (or its answer is not collected yet): nothing is cancelled and nothing is undone
UNDO_EARLY = "Not undone: this change isn't confirmed yet. When my \"Applied\" message arrives, reply undo to that."
# PLAN-R3 T5: a reschedule offer (a day suggestion rides on one) expires when its day passes or the task changed
APPLY_STALE = {
    "day_passed": "Not done: that day has already passed, so nothing in Todoist changed.",
    "item_changed": "Not done: the task changed since I offered this, so nothing in Todoist changed.",
}


def stale(conn, row, now: datetime) -> str | None:
    """PLAN-R3 T5: why an offered ``todoist.reschedule`` proposal may no longer be applied, or None. The plan holds
    the day (a day suggestion is stored as that proposal, unmarked): ``day_passed`` once a planned day is before the
    user's local today; ``item_changed`` when the newest tick snapshot taken after the proposal that shows a planned
    task has another fingerprint than the one it was offered on. A task absent from later snapshots proves nothing
    here (Hands re-checks the fingerprint before any write)."""
    if row["action_type"] != "todoist.reschedule":
        return None
    try:
        plan = json.loads(row["plan"])
    except (TypeError, ValueError):
        return "item_changed"
    today = to_local(now).date().isoformat()
    if any(str(t.get("due_date") or "") < today for t in plan):
        return "day_passed"
    for t in plan:
        ref = f"todoist:{t['id']}"
        for snap in conn.execute("SELECT records FROM tick_snapshots WHERE captured_at > ? AND records LIKE ? "
                                 "ORDER BY captured_at DESC", (row["created_at"], f'%"{ref}"%')):
            seen = next((r.get("fp") for r in json.loads(snap["records"])
                         if isinstance(r, dict) and r.get("ref") == ref), None)
            if seen is not None:
                if seen != t["seen"]:
                    return "item_changed"
                break
    return None


def apply_by_message(conn, chat_id, message_id, now: datetime, source: dict | None) -> dict | None:
    """S17: a reply ``go`` / ``do it`` to the message of an ask-level offer applies exactly that proposal with the
    user's grant (``source`` from the authenticated update). ``None`` = nothing to apply (not an open ask offer, no
    usable source, outside the 24 h window or from before the last STOP). PLAN-R3 T5: a stale reschedule offer
    (:func:`stale`) is set ``expired`` with nothing written and answered once with a plain :data:`APPLY_STALE`
    notice."""
    from . import phone
    if issuer.valid_source(source) is None:
        return None
    d = conn.execute("SELECT offer_id FROM deliveries WHERE chat_id = ? AND message_ref = ? AND status = 'confirmed' "
                     "ORDER BY id DESC LIMIT 1", (str(chat_id), str(message_id))).fetchone()
    if d is None:
        return None
    row = conn.execute("SELECT * FROM proposals WHERE offer_id = ? ORDER BY id DESC LIMIT 1",
                       (d["offer_id"],)).fetchone()
    if row is None or row["level"] != "ask" or row["status"] != "offered":
        return None
    data = _data_of(conn)
    if phone.before_stop(data, row["created_at"]) or phone.before_stop(data, now):
        return None
    code = stale(conn, row, now)
    if code:
        _set(conn, row["id"], now, status="expired", code=code)
        return {"target": "offer", "offer_id": d["offer_id"], "proposal": row["id"], "request": "expired",
                "code": code, "confirm": APPLY_STALE[code]}
    if to_utc(now) - to_utc(datetime.fromisoformat(row["created_at"])) > ASK_WINDOW:
        return None
    out = request(conn, data, row["id"], now, grant_source=source)
    return {"target": "offer", "offer_id": d["offer_id"], "proposal": row["id"], "request": out,
            "confirm": APPLY_CONFIRM.get(out, APPLY_CONFIRM["blocked"]),
            **({"undo_of": row["id"]} if out == "requested" else {})}    # only this confirmation offers an undo


# Which proposal a sent "doing it now" confirmation is about. Kept apart from ``deliveries`` / ``offers`` (a
# confirmation is no offer: no caps, ratings or chat context). Created by the first link; ``user_version`` is unchanged,
# so an older Ruby still opens the store and ignores the table.
_CONFIRMATIONS = "acting_confirmations"


def link_confirmation(conn, proposal_id: int, *, transport: str, chat_id, message_ref, now: datetime) -> None:
    conn.execute(f"CREATE TABLE IF NOT EXISTS {_CONFIRMATIONS} (transport TEXT NOT NULL, chat_id TEXT NOT NULL, "
                 "message_ref TEXT NOT NULL, proposal_id INTEGER NOT NULL, sent_at TEXT NOT NULL, "
                 "PRIMARY KEY (transport, chat_id, message_ref))")
    conn.execute(f"INSERT OR REPLACE INTO {_CONFIRMATIONS}(transport, chat_id, message_ref, proposal_id, sent_at) "
                 "VALUES (?,?,?,?,?)", (transport, str(chat_id), str(message_ref), proposal_id, store.iso(now)))


def _by_confirmation(conn, chat_id, message_id, transport: str | None):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (_CONFIRMATIONS,)).fetchone() is None:
        return None
    return conn.execute(f"SELECT p.* FROM {_CONFIRMATIONS} c JOIN proposals p ON p.id = c.proposal_id "
                        "WHERE c.transport = ? AND c.chat_id = ? AND c.message_ref = ?",
                        (transport, str(chat_id), str(message_id))).fetchone()


def _undo_request_id(token: str) -> str:
    return "u" + hashlib.sha256(token.encode()).hexdigest()[:20]


def enqueue_undo_token(root: Path, token: str, now: datetime, why_ref: str = "rubyctl:undo") -> str:
    """No Ruby store needed (``rubyctl hands undo`` on a token from a report)."""
    rid = _undo_request_id(token)
    hqueue.enqueue(root, protocol.build_undo(token, request_id=rid, why_ref=why_ref, now=now))
    return rid


def undo(conn, data: Path, *, proposal_id: int | None = None, token: str | None = None, now: datetime,
         by: str = "rubyctl") -> dict:
    """Queue ``hands.undo`` for an executed proposal within its undo window. Returns ``{"undo": requested |
    already_requested | expired | not_undoable | unknown | blocked, ...}``. HOLD does not stop an undo; a workspace
    that may not drive live writes does (``blocked`` with its ``code``, the ``until`` deadline and a ``fix`` text,
    nothing queued): an undo is a write too. A collector-level config error alone does not (:func:`_undo_denied`).
    An authenticated but unverified ``executed`` answer whose token :func:`collect` kept (:func:`_undo_handle`) is
    undoable too."""
    if proposal_id is not None:
        row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM proposals WHERE undo_token = ?", (token,)).fetchone()
        k = _kept(conn, token=token) if row is None else None
        if k is not None:
            row = conn.execute("SELECT * FROM proposals WHERE id = ?", (k["proposal_id"],)).fetchone()
    if row is None:
        return {"undo": "unknown"}
    if row["status"] == "undo_requested":
        return {"undo": "already_requested", "proposal": row["id"]}
    handle = _undo_handle(conn, row)
    if handle is None:
        return {"undo": "not_undoable", "proposal": row["id"]}
    undo_token, until = handle
    if until and to_utc(now) > to_utc(datetime.fromisoformat(until)):
        return {"undo": "expired", "proposal": row["id"]}
    why = _undo_denied(data)
    if why:
        return _undo_blocked(row, why, until)
    try:
        rid = enqueue_undo_token(queue_root(data), undo_token, now, why_ref=f"proposal:{row['id']}")
    except (hqueue.QueueUnavailable, protocol.ProtocolError):
        return _undo_blocked(row, "hands_unavailable", until)
    _set(conn, row["id"], now, status="undo_requested", undo_request_id=rid, code=f"undo_by:{str(by)[:20]}")
    return {"undo": "requested", "proposal": row["id"], "request_id": rid}


def undo_by_message(conn, chat_id, message_id, now: datetime, transport: str | None = None) -> dict | None:
    """A reply "undo" to one of Ruby's confirmed messages that carries an executed action, or to the confirmation
    sent on ``transport`` for it (:data:`_CONFIRMATIONS`). Before Hands' answer is collected nothing is undone and the
    result carries the fixed :data:`UNDO_EARLY` notice as ``confirm``."""
    d = conn.execute("SELECT offer_id FROM deliveries WHERE chat_id = ? AND message_ref = ? AND status = 'confirmed' "
                     "ORDER BY id DESC LIMIT 1", (str(chat_id), str(message_id))).fetchone()
    row = _by_offer(conn, d["offer_id"]) if d is not None else _by_confirmation(conn, chat_id, message_id, transport)
    if row is None:
        return None
    out = {"offer_id": d["offer_id"] if d is not None else row["offer_id"],
           **undo(conn, _data_of(conn), proposal_id=row["id"], now=now, by="reply")}
    if out["undo"] == "not_undoable" and row["status"] == "requested":
        out["confirm"] = UNDO_EARLY
    return out


# ---------- delivery gate + reports ----------

def send_gate(conn, cfg: dict, now: datetime, band_name: str | None = None) -> str | None:
    """Quiet hours, caps, spacing and the first-day guard — the same gates as a judged offer (``judge_tick``)."""
    from . import caps
    from .judge_tick import _live_today, _pilot_counts

    band = band_at(now)
    if band is None:
        return "off_band"
    if band_name and band.name != band_name:
        return "band_changed"
    if cfg.get("mode") == "shadow":
        return None
    today = _live_today(conn, now)
    first = caps.first_day_block(cfg, now, today)
    if first:
        return first
    sent, last = _pilot_counts(conn, band.name, now)
    lim = caps.offer_limits(conn, cfg, band, now)    # R6: the same Controls-or-ramp limits as a judged offer
    if lim["source"] == "controls":
        sent = today
    ok, why = caps.send_decision(now, band, sent, last, cfg["mode"], cfg["ramp"], False, limits=lim)
    return None if ok else why


NOT_DONE = "Not done: the Todoist change was not made, so nothing changed."
# hands outcomes where a write may have landed and was not (or could not be) put back: never claim "nothing changed"
NOT_DONE_UNSURE_CODES = planning_verify.UNSURE_CODES    # + planning verify: unverified / response_mismatch
NOT_DONE_UNSURE = "Not done: I could not confirm the Todoist change. Please check the task in Todoist."


def report_text(row, counts: dict | None = None) -> str:
    """The outcome report: generic, counts and dates only (``actions.applied``). "Applied" only for a row hands
    executed; any other outcome (an approved ask the executor refused / rejected / failed) is a "Not done" line."""
    if row["status"] != "executed":
        return NOT_DONE_UNSURE if row["code"] in NOT_DONE_UNSURE_CODES else NOT_DONE
    plan = json.loads(row["plan"])
    n = int((counts or {}).get("tasks") or len(plan))
    return (f"Applied: {actions.applied(row['action_type'], plan, n)}. "
            "Reply \"undo\" to this message within 24 h to put it back.")


def _report(conn, data: Path, cfg: dict, row, now: datetime, transport) -> str:
    from . import sender, validate

    why = send_gate(conn, cfg, now)
    if why:
        return f"blocked:{why}"
    text = report_text(row)
    item = {"lane": "personal", "source": "hands", "ref": f"hands:{row['id']}"}
    if not validate.validate(text, kind="offer", item=item, records=[]).ok:
        return "blocked:validator"
    band = band_at(now)
    expires = min(to_utc(datetime.fromisoformat(row["undo_expires_at"])), to_utc(now) + timedelta(hours=24)) \
        if row["undo_expires_at"] else to_utc(now) + timedelta(hours=24)
    shadow = cfg.get("mode") == "shadow"
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=f"hands:{row['id']}",
                             text=text, now=now, band=band.name, expires_at=expires, kind="offer", shadow=shadow,
                             trigger="hands_report")
    _set(conn, row["id"], now, report_offer_id=oid, report_due=0)
    if shadow:
        return "shadow_prepared"
    route = _report_route(data)   # #43: approved through the main assistant -> reported back the same way
    return sender.deliver_offer(conn, oid, data=data, now=now, transport=transport or sender.urllib_transport,
                                revalidate=lambda t: validate.validate(t, kind="offer", item=item, records=[]),
                                work_taint=False,   # R6 r3: a fixed report (counts / dates), no model, no record text
                                **({"channel_binding": route} if route is not None else {}))


def _report_route(data: Path):
    """#43: while approvals through the user's main assistant are on (``ruby.relay_assistant.approvals_ready``), its
    relay route, so the outcome report (and its undo) reaches the chat the change was approved in; else None (the
    report goes as before)."""
    from . import host_relay, relay_assistant
    try:
        return host_relay.route(data) if relay_assistant.approvals_ready(data) is True else None
    except Exception:  # noqa: BLE001 — as before
        return None


def collect(conn, data: Path, cfg: dict, now: datetime, transport=None) -> dict:
    """Every tick (not under HOLD): read hands responses, record outcomes, send due act-level reports, expire stale ask
    offers, run the automatic level-down. Never raises for a missing queue."""
    counts = dict.fromkeys(("executed", "rejected", "refused", "failed", "undone", "undo_refused", "violations",
                            "reports", "expired"), 0)
    root = queue_root(data)
    for row in conn.execute("SELECT * FROM proposals WHERE status = 'requested' AND request_id IS NOT NULL").fetchall():
        resp = hqueue.read_response(root, row["request_id"]) if root.is_dir() else None
        if resp is None:
            continue
        status, code = resp.get("status"), resp.get("code")
        if isinstance(code, str) and code.startswith("never:"):
            _set(conn, row["id"], now, status="violation", code=code)
            violation(conn, data, code, now)
            counts["violations"] += 1
            continue
        # an ask offer the user approved by reply (``apply_by_message``) was told "doing it now": it gets exactly one
        # outcome report too, executed or not. Reset / Day Driver proposals (no offer) report through their own flow.
        approved = row["level"] == "ask" and row["offer_id"] is not None
        verified, why = planning_verify.response_verified(resp, row)
        kept = None
        if status == "executed" and not verified:   # planning verify: never record an unverified success
            token = resp.get("undo_token")
            # an answer to exactly this request in protocol v2 (``unverified``, never ``response_mismatch``) may
            # have landed: keep its well-formed undo token aside (:func:`_undo_handle`), never on the proposal
            if why == "unverified" and isinstance(token, str) and protocol.UNDO_TOKEN_RE.fullmatch(token):
                exp = authority.parse_ts(resp.get("undo_expires_at")) or \
                    to_utc(now) + timedelta(seconds=protocol.UNDO_WINDOW_S)
                kept = (token, store.iso(exp))
            status, code = "failed", why
        if status == "executed":
            exp = resp.get("undo_expires_at") or store.iso(to_utc(now) + timedelta(seconds=protocol.UNDO_WINDOW_S))
            _set(conn, row["id"], now, status="executed", code=None, undo_token=resp["undo_token"],
                 undo_expires_at=store.iso(datetime.fromisoformat(exp)), executed_at=store.iso(now),
                 report_due=1 if row["level"] == "act" or approved else 0)
            counts["executed"] += 1
        elif status in ("rejected", "refused", "failed"):
            _set(conn, row["id"], now, status=status, code=str(code)[:40] if code else None,
                 report_due=1 if approved else 0)
            if kept:
                _keep_undo(conn, row, *kept, now)
            counts[status] += 1
    for row in conn.execute("SELECT * FROM proposals WHERE status = 'undo_requested' AND undo_request_id IS NOT NULL"
                            ).fetchall():
        resp = hqueue.read_response(root, row["undo_request_id"]) if root.is_dir() else None
        if resp is None:
            continue
        verified, why = planning_verify.undo_verified(resp, row)
        if (resp.get("status") == "undone" or resp.get("code") == "undo_done") and verified:
            _set(conn, row["id"], now, status="undone", undone_at=store.iso(now), report_due=0)
            counts["undone"] += 1
        else:                   # planning verify: an incomplete "undone" receipt is never recorded as undone
            code = why if resp.get("status") == "undone" or resp.get("code") == "undo_done" else resp.get("code")
            _set(conn, row["id"], now, status="undo_refused", code=str(code or "")[:40] or None)
            counts["undo_refused"] += 1
    for row in conn.execute("SELECT * FROM proposals WHERE status IN ('executed','rejected','refused','failed') "
                            "AND report_due = 1 AND report_offer_id IS NULL").fetchall():
        if row["status"] != "executed":
            if to_utc(now) - to_utc(datetime.fromisoformat(row["updated_at"])) >= ASK_WINDOW:
                _set(conn, row["id"], now, report_due=0)
                continue
        elif row["undo_expires_at"] and to_utc(now) >= to_utc(datetime.fromisoformat(row["undo_expires_at"])):
            _set(conn, row["id"], now, report_due=0)
            continue
        out = _report(conn, data, cfg, row, now, transport)
        if not out.startswith("blocked"):
            counts["reports"] += 1
    stale = store.iso(to_utc(now) - ASK_WINDOW)
    counts["expired"] = conn.execute("UPDATE proposals SET status = 'expired', updated_at = ? WHERE status = 'offered' "
                                     "AND created_at < ?", (store.iso(now), stale)).rowcount
    counts["level_down"] = check_level_down(conn, now)["changed"]
    return counts


# ---------- rollup ----------

def summary(conn, now: datetime) -> dict:
    """Dashboard ``hands`` block (counts only): current levels, proposals created today by type and level
    (proposed / executed / undone), and what is waiting on hands."""
    lo, hi = local_day_bounds(now)
    by_type = {t: {lv: {"proposed": 0, "executed": 0, "undone": 0} for lv in LEVELS} for t in ACTION_TYPES}
    today = {"proposed": 0, "executed": 0, "undone": 0, "declined": 0, "failed": 0, "refused": 0, "rejected": 0,
             "blocked": 0, "violations": 0}
    for r in conn.execute("SELECT action_type, level, status FROM proposals WHERE created_at >= ? AND created_at < ?",
                          (store.iso(lo), store.iso(hi))):
        cell = by_type.setdefault(r["action_type"], {lv: {"proposed": 0, "executed": 0, "undone": 0}
                                                     for lv in LEVELS})[r["level"]]
        cell["proposed"] += 1
        today["proposed"] += 1
        if r["status"] in ACTED:
            cell["executed"] += 1
            today["executed"] += 1
        if r["status"] in UNDONE:
            cell["undone"] += 1
            today["undone"] += 1
        key = {"violation": "violations"}.get(r["status"], r["status"])
        if key in today and key not in ("proposed", "executed", "undone"):
            today[key] += 1
    pending = conn.execute("SELECT coalesce(sum(status = 'requested'), 0) requested, "
                           "coalesce(sum(status = 'undo_requested'), 0) undo_requested FROM proposals").fetchone()
    return {"levels": {t: level_of(conn, t)["level"] for t in ACTION_TYPES}, "today": today, "by_type": by_type,
            "pending": {"requested": pending["requested"], "undo_requested": pending["undo_requested"]}}
