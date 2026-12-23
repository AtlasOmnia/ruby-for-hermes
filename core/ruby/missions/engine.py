"""Bounded mission orchestrator and the inspect / cancel / approve / undo API (Beta 5 B, C, D, I, K core).

``run_once(data, settings, events, *, now, gate, prepare)`` is one short invocation:

1. Validate settings (disabled or invalid: return before touching disk), the fresh ``gate()``, and the *complete
   authoritative* event list (an untrustworthy list refuses the run; no cancellation is ever inferred from it).
2. Open the private ledger, take the single worker lease (fencing token), refuse stale settings or a clock that
   ran backwards.
3. Reconcile: an occurrence removed from the list is cancelled (tombstoned); a higher revision supersedes the old
   generation (its packet is unlisted, approvals die); expiry, policy changes and revocation re-plan, re-ask or
   block; work interrupted by a crash is recovered from the ledger and on-disk readback, never blindly redone.
4. Admit new occurrences (deadline inside the lead window, at least 15 minutes ahead, catalog approved, policy
   allows) in rank order under the daily cap, reserving budget before any work. The cap counts the user's local
   calendar day (``day_zone``; the worker passes Ruby's runtime zone), DST included, by reservation time.
5. Execute: claim the next ready mission in a short fenced transaction, call ``prepare(event, gate=, now=)``,
   validate the inert outputs, persist intent (artifact ids, digests, sizes), create files exclusively, read them
   back, verify, then list them. ``gate()`` is rechecked before claim, before ``prepare``, inside ``prepare`` (the
   wrapped gate), after it returns, before staging and before listing; a closed gate withholds late results.
6. Retention: expire artifacts after ``artifact_days``; remove only exact intact files and only with cleanup
   consent; drop terminal, unlisted metadata after ``metadata_days`` (with or without consent; with consent only
   once no file is still awaiting removal) and re-derive learning proposals from the feedback that remains.

The summary and every API result are content-free: identifiers, codes, counts and times only. Packet text is
returned only by :func:`read_artifact` (the authorized local viewer). There is no Hands, queue, grant, send or
provider route anywhere in this package.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any

from ruby.missions import artifacts, feedback, policy, store

_monotonic = time.monotonic                  # elapsed-time source (tests may substitute)
CLOCK_TOLERANCE = timedelta(minutes=5)
RETRY_BACKOFF = timedelta(minutes=10)
LEASE_MARGIN = timedelta(seconds=60)
MAX_LOOP = 200
# Research found too little material for a useful packet: a settled answer for this version, so it is recorded as
# its own reason and not retried (the same material gives the same answer; a changed event or catalog is a new
# version). After a temporary read failure it stays ``transient_error`` with the bounded retry.
INSUFFICIENT_EVIDENCE = "insufficient_evidence"

ACTIVE = ("proposed", "ready", "running", "verifying", "waiting_approval", "blocked", "retry_at", "needs_review")
TERMINAL = ("complete", "cancelled", "expired", "failed", "superseded", "undone")
_LIVE_ARTIFACT = ("staged", "verified", "listed")


def _checkpoint(name: str) -> None:
    """Crash seam for tests (kill after each commit); does nothing in production."""


def _gate_open(gate) -> bool:
    try:
        return gate() is True
    except Exception:
        return False


def _refused(code: str) -> dict:
    return {"status": "refused", "reason": code}


def _plan_digest(cfg, row_or_ids: dict, plan: policy.Plan, expires_at: str) -> str:
    return policy.digest({"profile": cfg.profile, "environment": cfg.environment, "policy_revision": cfg.revision,
                          "mission_id": row_or_ids["id"], "occurrence_id": row_or_ids["occurrence_id"],
                          "revision": row_or_ids["revision"], "generation": row_or_ids["generation"],
                          "input_digest": row_or_ids["input_digest"], "recipe": row_or_ids["recipe"],
                          "lane": row_or_ids["lane"], "catalog_id": row_or_ids["catalog_id"], "mode": plan.mode,
                          "capabilities": list(plan.capabilities), "outputs": list(plan.outputs),
                          "expires_at": expires_at})


class _Run:
    def __init__(self, data, conn, lease, cfg, now, gate, day_zone=None):
        self.data, self.conn, self.lease, self.cfg, self.gate = Path(data), conn, lease, cfg, gate
        self.day_zone = day_zone or now.tzinfo
        self.now0, self.t0 = now, _monotonic()
        self.budget = cfg.caps["invocation_seconds"]
        self.max_attempts = 1 + cfg.caps["retries"]
        self.summary: dict[str, Any] = {
            "status": "ran", "admitted": [], "completed": [], "waiting_approval": [], "cancelled": [],
            "superseded": [], "expired": [], "failed": [], "retry": [], "needs_review": [], "blocked": [],
            "deferred": {}, "refused": {}, "notify": []}

    def now(self) -> datetime:
        return self.now0 + timedelta(seconds=max(0.0, _monotonic() - self.t0))

    def within_budget(self) -> bool:
        return _monotonic() - self.t0 < self.budget

    def open(self) -> bool:
        return _gate_open(self.gate) and self.within_budget() and store.lease_current(self.conn, self.lease)

    def note(self, key: str, mission_id: str) -> None:
        if mission_id not in self.summary[key]:
            self.summary[key].append(mission_id)


# ---------------------------------------------------------------- shared state changes (inside a transaction)

def _orphan(conn, mission_id: str, now: datetime) -> None:
    conn.execute("UPDATE artifacts SET state = 'orphaned', updated_at = ? WHERE mission_id = ? AND "
                 "state IN ('staged', 'verified')", (store.ts(now), mission_id))


def _unlist(conn, mission_id: str, now: datetime) -> int:
    n = conn.execute("UPDATE artifacts SET state = 'unlisted', updated_at = ? WHERE mission_id = ? AND "
                     "state = 'listed'", (store.ts(now), mission_id)).rowcount
    conn.execute("UPDATE missions SET listed = 0 WHERE id = ?", (mission_id,))
    return n


def _end(conn, m, status: str, reason: str, now: datetime) -> None:
    """Terminal: invalidate descendants (artifacts unlisted or orphaned, approval cleared, feedback reversed)."""
    _orphan(conn, m["id"], now)
    _unlist(conn, m["id"], now)
    feedback.reverse_mission(conn, m["id"], now)
    store.transition(conn, m["id"], m["status"], status, reason, now, approved_digest=None, retry_at=None)


def _restart(run: _Run, m, reason: str) -> None:
    """Interrupted or unverifiable work: discard staged outputs; retry on this or a later fire if attempts remain."""
    now = run.now()
    _orphan(run.conn, m["id"], now)
    if m["attempts"] >= run.max_attempts:
        store.transition(run.conn, m["id"], m["status"], "failed", "attempts_exhausted", now)
        run.note("failed", m["id"])
    else:
        store.transition(run.conn, m["id"], m["status"], "ready", reason, now)


# ---------------------------------------------------------------- run_once

def run_once(data: Path, settings: dict, events: list, *, now: datetime, gate, prepare, day_zone=None) -> dict:
    """One bounded invocation; returns a content-free summary (see module docstring). ``day_zone`` (a tzinfo) is
    the user's zone for the daily cap; default: the zone of ``now``."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    if not callable(gate) or not callable(prepare):
        raise TypeError("gate and prepare must be callable")
    try:
        cfg = policy.load_settings(settings)
    except policy.SettingsError as exc:
        return _refused(exc.code)
    if not cfg.enabled:
        return {"status": "disabled"}
    if not _gate_open(gate):
        return {"status": "gated"}
    try:
        valid, refused = policy.parse_events(events)
    except policy.EventError as exc:
        return _refused(exc.code)
    try:
        conn = store.open_ledger(data, cfg.profile, cfg.environment)
    except store.LedgerError as exc:
        return _refused(exc.code)
    except (sqlite3.Error, OSError):
        return _refused("ledger_unavailable")
    try:
        lease = store.acquire_lease(conn, now, timedelta(seconds=cfg.caps["invocation_seconds"]) + LEASE_MARGIN)
        if lease is None:
            return {"status": "busy"}
        run = _Run(data, conn, lease, cfg, now, gate, day_zone)
        run.summary["refused"].update(refused)
        try:
            _checkpoint("lease")
            code = _check_settings_and_clock(run)
            if code:
                return _refused(code)
            _reconcile(run, valid)
            _checkpoint("reconciled")
            if run.open():
                _admit(run, valid)
            _checkpoint("admitted")
            _execute(run, valid, prepare)
            if run.open():
                _retain(run)
        except store.FenceLost:
            run.summary["status"] = "fence_lost"
        except sqlite3.Error:
            run.summary["status"] = "ledger_error"
        finally:
            store.release_lease(conn, lease)
        if not _gate_open(gate):
            run.summary["notify"] = []        # notification is gated too
        return run.summary
    finally:
        conn.close()


def _check_settings_and_clock(run: _Run) -> str | None:
    cfg, now = run.cfg, run.now()
    with store.fenced(run.conn, run.lease):
        seen = store.get_meta(run.conn, "settings_revision")
        if seen is not None:
            if cfg.revision < int(seen):
                return "stale_settings"
            if cfg.revision == int(seen) and store.get_meta(run.conn, "settings_digest") != cfg.digest:
                return "settings_conflict"
        last = store.get_meta(run.conn, "last_now")
        if last is not None and now < store.parse_ts(last) - CLOCK_TOLERANCE:
            return "clock_regressed"
        store.set_meta(run.conn, "settings_revision", str(cfg.revision))
        store.set_meta(run.conn, "settings_digest", cfg.digest)
        if last is None or store.ts(now) > last:
            store.set_meta(run.conn, "last_now", store.ts(now))
    return None


# ---------------------------------------------------------------- reconcile

def _reconcile(run: _Run, valid: dict) -> None:
    conn, refused = run.conn, run.summary["refused"]
    ids = [r["id"] for r in conn.execute(
        "SELECT id FROM missions WHERE status IN (%s) OR (status = 'complete' AND listed = 1) ORDER BY created_at, id"
        % ",".join("?" * len(ACTIVE)), ACTIVE)]
    for mid in ids:
        with store.fenced(conn, run.lease):
            m = store.mission(conn, mid)
            if m is None:
                continue
            active = m["status"] in ACTIVE
            if not active and not (m["status"] == "complete" and m["listed"]):
                continue
            occ, now = m["occurrence_id"], run.now()
            ev = valid.get(occ)
            if occ in refused and ev is None:
                if active and (m["status"] != "blocked" or m["reason"] != "invalid_event"):
                    _orphan(conn, mid, now)
                    store.transition(conn, mid, m["status"], "blocked", "invalid_event", now)
                if active:
                    run.note("blocked", mid)
                continue
            if ev is None:
                if not active and now >= store.parse_ts(m["deadline"]):
                    continue                  # settled packet after its deadline: dropping the event keeps it
                _end(conn, m, "cancelled", "removed", now)
                run.note("cancelled", mid)
                continue
            if ev.revision > m["revision"]:
                _end(conn, m, "superseded", "revised", now)
                run.note("superseded", mid)
                continue
            if ev.revision < m["revision"] or ev.digest != m["input_digest"]:
                code = "stale_revision" if ev.revision < m["revision"] else "conflicting_revision"
                refused[occ] = code
                valid.pop(occ, None)
                if active and m["status"] != "blocked":
                    _orphan(conn, mid, now)
                    store.transition(conn, mid, m["status"], "blocked", code, now)
                    run.note("blocked", mid)
                continue
            if not active:
                continue
            if now >= store.parse_ts(m["expires_at"]) or now > ev.deadline - policy.LATEST_START:
                _end(conn, m, "expired", "deadline", now)
                run.note("expired", mid)
                continue
            if m["status"] in ("running", "verifying"):
                _recover(run, m)
                m = store.mission(conn, mid)
                if m["status"] not in ACTIVE:
                    continue
            _replan(run, m, ev)


def _recover(run: _Run, m) -> None:
    """Previous worker died (we hold the only lease). Re-read the ledger and the files before any retry."""
    live = run.conn.execute("SELECT COUNT(*) FROM artifacts WHERE mission_id = ? AND state IN ('staged', 'verified')",
                            (m["id"],)).fetchone()[0]
    if m["status"] == "running" and m["output_count"] and live == m["output_count"]:
        store.transition(run.conn, m["id"], "running", "verifying", "recovered", run.now())
    elif m["status"] == "running":
        _restart(run, m, "interrupted")
    # verifying: the verify step re-reads every file before anything becomes visible


def _replan(run: _Run, m, ev: policy.Event) -> None:
    conn, cfg, now = run.conn, run.cfg, run.now()
    plan = policy.plan_for(cfg, ev, now=now)
    rank = _rank(conn, ev, plan, now)
    conn.execute("UPDATE missions SET rank = ? WHERE id = ?", (rank, m["id"]))
    if plan.mode == "off":
        if m["status"] != "blocked" or m["reason"] != plan.reason:
            _orphan(conn, m["id"], now)
            store.transition(conn, m["id"], m["status"], "blocked", plan.reason, now, approved_digest=None)
        run.note("blocked", m["id"])
        return
    pd = _plan_digest(cfg, m, plan, m["expires_at"])
    if pd != m["plan_digest"] or m["policy_revision"] != cfg.revision:
        fields = {"mode": plan.mode, "capabilities": json.dumps(plan.capabilities),
                  "outputs": json.dumps(plan.outputs), "required": json.dumps(plan.required),
                  "public": int(plan.public), "policy_revision": cfg.revision, "plan_digest": pd,
                  "approved_digest": None, "approved_at": None}
        if m["status"] in ("running", "verifying"):
            _orphan(conn, m["id"], now)       # outputs prepared under the old plan never become visible
        if plan.mode == "ask":
            store.transition(conn, m["id"], m["status"], "waiting_approval", "approval_required", now, **fields)
            run.note("waiting_approval", m["id"])
        else:
            store.transition(conn, m["id"], m["status"], "ready" if m["status"] != "retry_at" else "retry_at",
                             "replanned", now, **fields)
        return
    if m["status"] == "blocked":
        if plan.mode == "ask" and m["approved_digest"] != m["plan_digest"]:
            store.transition(conn, m["id"], "blocked", "waiting_approval", "approval_required", now)
            run.note("waiting_approval", m["id"])
        else:
            store.transition(conn, m["id"], "blocked", "ready", "unblocked", now)
    elif m["status"] == "waiting_approval":
        run.note("waiting_approval", m["id"])
    elif m["status"] == "needs_review":
        run.note("needs_review", m["id"])


def _rank(conn, ev: policy.Event, plan: policy.Plan, now: datetime) -> float:
    hours = (ev.deadline - now).total_seconds() / 3600.0
    return round(hours + feedback.rank_offset_hours(conn, ev.lane, ev.kind) + (1.0 if plan.public else 0.0), 6)


# ---------------------------------------------------------------- admit

def local_day(now: datetime, zone) -> tuple[str, str, str]:
    """``(YYYY-MM-DD, start, end)`` of the local calendar day containing ``now`` in ``zone``; start/end are ledger
    timestamps of local midnight and the next one (23 or 25 hours apart across a DST change)."""
    d = now.astimezone(zone).date()
    start = datetime.combine(d, dtime(0), tzinfo=zone)
    end = datetime.combine(d + timedelta(days=1), dtime(0), tzinfo=zone)
    return d.isoformat(), store.ts(start), store.ts(end)


def _admit(run: _Run, valid: dict) -> None:
    conn, cfg, refused, deferred = run.conn, run.cfg, run.summary["refused"], run.summary["deferred"]
    now = run.now()
    lead = timedelta(hours=cfg.caps["lead_hours"])
    candidates = []
    for ev in sorted(valid.values(), key=lambda e: e.id):
        rows = conn.execute("SELECT revision, status FROM missions WHERE occurrence_id = ?", (ev.id,)).fetchall()
        same = [r for r in rows if r["revision"] == ev.revision]
        if same:
            if same[0]["status"] in ("cancelled", "undone"):
                refused[ev.id] = "tombstoned"
            continue
        if any(r["revision"] > ev.revision for r in rows):
            refused[ev.id] = "stale_revision"
            continue
        if ev.deadline - now < policy.LATEST_START:
            refused[ev.id] = "deadline_too_close"
            continue
        if ev.deadline - now > lead:
            deferred[ev.id] = "not_yet"
            continue
        plan = policy.plan_for(cfg, ev, now=now)
        if plan.mode == "off":
            refused[ev.id] = plan.reason
            continue
        candidates.append((_rank(conn, ev, plan, now), ev.id, ev, plan))
    candidates.sort(key=lambda c: (c[0], c[1]))
    day, start, end = local_day(now, run.day_zone)
    for rank, _, ev, plan in candidates:
        with store.fenced(conn, run.lease):
            used = conn.execute("SELECT COUNT(*) FROM reservations WHERE kind = 'mission_slot' AND created_at >= ? "
                                "AND created_at < ?", (start, end)).fetchone()[0]
            if used >= cfg.caps["missions_per_day"]:
                deferred[ev.id] = "daily_cap"
                continue
            generation = conn.execute("SELECT COALESCE(MAX(generation), 0) + 1 FROM missions WHERE occurrence_id = ?",
                                      (ev.id,)).fetchone()[0]
            ids = {"id": "m-" + secrets.token_hex(12), "occurrence_id": ev.id, "revision": ev.revision,
                   "generation": generation, "input_digest": ev.digest, "recipe": ev.kind, "lane": ev.lane,
                   "catalog_id": ev.catalog_id}
            expires = store.ts(min(ev.deadline - policy.LATEST_START,
                                   now + timedelta(hours=cfg.caps["mission_hours"])))
            pd = _plan_digest(cfg, ids, plan, expires)
            conn.execute(
                "INSERT INTO missions (id, occurrence_id, lane, recipe, revision, generation, input_digest, catalog_id,"
                " status, reason, mode, capabilities, outputs, required, public, policy_revision, plan_digest,"
                " created_at, updated_at, deadline, expires_at, rank) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'proposed',"
                " 'admitted', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ids["id"], ev.id, ev.lane, ev.kind, ev.revision, generation, ev.digest, ev.catalog_id, plan.mode,
                 json.dumps(plan.capabilities), json.dumps(plan.outputs), json.dumps(plan.required),
                 int(plan.public), cfg.revision, pd, store.ts(now), store.ts(now), store.ts(ev.deadline), expires,
                 rank))
            conn.execute("INSERT INTO transitions (mission_id, from_status, to_status, reason, at) "
                         "VALUES (?, NULL, 'proposed', 'admitted', ?)", (ids["id"], store.ts(now)))
            conn.executemany("INSERT INTO steps (mission_id, name, status, updated_at) VALUES (?, ?, 'pending', ?)",
                             [(ids["id"], name, store.ts(now)) for name, _deps in policy.DAG])
            conn.execute("INSERT INTO reservations (mission_id, kind, amount, day, created_at) "
                         "VALUES (?, 'mission_slot', 1, ?, ?)", (ids["id"], day, store.ts(now)))
            if plan.public:
                conn.execute("INSERT INTO reservations (mission_id, kind, amount, day, created_at) "
                             "VALUES (?, 'public_reads', ?, ?, ?)",
                             (ids["id"], cfg.caps["public_reads_per_mission"], day, store.ts(now)))
            if plan.mode == "ask":
                store.transition(conn, ids["id"], "proposed", "waiting_approval", "approval_required", now)
                run.note("waiting_approval", ids["id"])
            else:
                store.transition(conn, ids["id"], "proposed", "ready", "admitted", now)
            run.note("admitted", ids["id"])


# ---------------------------------------------------------------- execute

def _execute(run: _Run, valid: dict, prepare) -> None:
    for _ in range(MAX_LOOP):
        if not run.open():
            return
        m = _claim(run, valid)
        if m is None:
            return
        if m["status"] == "verifying":
            _verify_publish(run, m)
        else:
            _prepare(run, m, valid[m["occurrence_id"]], prepare)


def _claim(run: _Run, valid: dict):
    conn = run.conn
    while True:
        with store.fenced(conn, run.lease):
            now = run.now()
            m = conn.execute(
                "SELECT * FROM missions WHERE status = 'verifying' OR status = 'ready' OR "
                "(status = 'retry_at' AND retry_at <= ?) ORDER BY status != 'verifying', rank, id LIMIT 1",
                (store.ts(now),)).fetchone()
            if m is None:
                return None
            mid = m["id"]
            if m["occurrence_id"] not in valid:
                _orphan(conn, mid, now)       # staged outputs of an unusable event never become visible
                store.transition(conn, mid, m["status"], "blocked", "invalid_event", now)
                continue
            if now >= store.parse_ts(m["expires_at"]):
                _end(conn, m, "expired", "deadline", now)
                run.note("expired", mid)
                continue
            if m["status"] == "verifying":
                return m
            if m["mode"] == "ask" and m["approved_digest"] != m["plan_digest"]:
                store.transition(conn, mid, m["status"], "waiting_approval", "approval_required", now)
                continue
            if m["attempts"] >= run.max_attempts:
                _end(conn, m, "failed", "attempts_exhausted", now)
                run.note("failed", mid)
                continue
            n = m["attempts"] + 1
            conn.execute("INSERT INTO attempts (mission_id, n, fence, started_at) VALUES (?, ?, ?, ?)",
                         (mid, n, run.lease.fence, store.ts(now)))
            conn.execute("UPDATE steps SET status = 'claimed', fence = ?, updated_at = ? WHERE mission_id = ? AND "
                         "name = 'prepare'", (run.lease.fence, store.ts(now), mid))
            store.transition(conn, mid, m["status"], "running", "claimed", now, attempts=n, retry_at=None)
            return store.mission(conn, mid)


def _attempt_outcome(conn, m, outcome: str) -> None:
    conn.execute("UPDATE attempts SET outcome = ? WHERE mission_id = ? AND n = ?", (outcome, m["id"], m["attempts"]))


def _fail_attempt(run: _Run, mid: str, reason: str, *, retryable: bool) -> None:
    with store.fenced(run.conn, run.lease):
        m = store.mission(run.conn, mid)
        if m is None or m["status"] not in ("running", "verifying"):
            return
        now = run.now()
        _orphan(run.conn, mid, now)
        _attempt_outcome(run.conn, m, reason)
        if retryable and m["attempts"] < run.max_attempts:
            store.transition(run.conn, mid, m["status"], "retry_at", reason, now,
                             retry_at=store.ts(now + RETRY_BACKOFF * m["attempts"]))
            run.note("retry", mid)
        else:
            _end(run.conn, m, "failed", reason, now)
            run.note("failed", mid)


def _prepare(run: _Run, m, ev: policy.Event, prepare) -> None:
    conn, mid = run.conn, m["id"]
    _checkpoint("claimed")

    def mission_gate() -> bool:
        if not run.open():
            return False
        try:
            row = conn.execute("SELECT status FROM missions WHERE id = ?", (mid,)).fetchone()
        except sqlite3.Error:
            return False
        return row is not None and row["status"] == "running"

    if not mission_gate():
        _withhold(run, mid)
        return
    try:
        result = prepare(ev.for_prepare(), gate=mission_gate, now=run.now())
    except Exception as exc:                  # KeyboardInterrupt / SystemExit propagate (the lease then expires)
        transient = isinstance(exc, (TimeoutError, ConnectionError)) or getattr(exc, "transient", False) is True
        reason = ("transient_error" if transient else
                  INSUFFICIENT_EVIDENCE if getattr(exc, "code", None) == INSUFFICIENT_EVIDENCE else "prepare_error")
        _fail_attempt(run, mid, reason, retryable=transient)
        return
    _checkpoint("prepared")
    if not mission_gate():
        _withhold(run, mid)                  # late result: never stored or shown
        return
    try:
        encoded, withheld = artifacts.validate_outputs(result, allowed=set(json.loads(m["outputs"])),
                                                       required=json.loads(m["required"]))
    except artifacts.OutputError as exc:
        _fail_attempt(run, mid, "invalid_output_" + exc.code, retryable=False)
        return

    staged = []
    expires = run.now() + timedelta(days=run.cfg.caps["artifact_days"])
    with store.fenced(conn, run.lease):
        cur = store.mission(conn, mid)
        proceed = cur is not None and cur["status"] == "running" and _gate_open(run.gate)
        now = run.now()
        for name in (sorted(encoded) if proceed else ()):
            aid, filename = artifacts.new_filename(name)
            data = encoded[name]
            staged.append((aid, filename, data))
            conn.execute("INSERT INTO artifacts (id, mission_id, generation, name, filename, digest, size, "
                         "source_revision, state, fence, created_at, expires_at, updated_at) VALUES "
                         "(?, ?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?, ?, ?)",
                         (aid, mid, cur["generation"], name, filename, artifacts.sha256(data), len(data),
                          cur["revision"], run.lease.fence, store.ts(now), store.ts(expires), store.ts(now)))
        if proceed:
            conn.execute("UPDATE missions SET output_count = ?, withheld = ? WHERE id = ?",
                         (len(staged), withheld, mid))
    if not proceed:
        _withhold(run, mid)
        return
    _checkpoint("staged")

    directory = store.artifacts_dir(run.data)
    for aid, filename, data in staged:
        try:
            artifacts.write_exclusive(directory, filename, data)
        except FileExistsError:
            with store.fenced(conn, run.lease):
                now = run.now()
                cur = store.mission(conn, mid)
                conn.execute("UPDATE artifacts SET state = 'conflict', updated_at = ? WHERE id = ?",
                             (store.ts(now), aid))
                _orphan(conn, mid, now)
                if cur is not None and cur["status"] == "running":
                    _attempt_outcome(conn, cur, "artifact_conflict")
                    store.transition(conn, mid, "running", "needs_review", "artifact_conflict", now)
                    run.note("needs_review", mid)
            return
        except OSError:
            _fail_attempt(run, mid, "local_write_error", retryable=True)
            return
        _checkpoint("written")

    with store.fenced(conn, run.lease):
        cur = store.mission(conn, mid)
        if cur is None or cur["status"] != "running":
            return
        now = run.now()
        conn.execute("UPDATE steps SET status = 'done', updated_at = ? WHERE mission_id = ? AND name = 'prepare'",
                     (store.ts(now), mid))
        _attempt_outcome(conn, cur, "written")
        store.transition(conn, mid, "running", "verifying", "written", now)
    if run.open():
        _verify_publish(run, store.mission(conn, mid))


def _withhold(run: _Run, mid: str) -> None:
    """Gate closed (or mission changed) around ``prepare``: discard results; the attempt stays counted."""
    try:
        with store.fenced(run.conn, run.lease):
            m = store.mission(run.conn, mid)
            if m is not None and m["status"] == "running":
                _orphan(run.conn, mid, run.now())
                _attempt_outcome(run.conn, m, "withheld")
                store.transition(run.conn, mid, "running", "ready", "withheld", run.now())
    except store.FenceLost:
        pass


def _verify_publish(run: _Run, m) -> None:
    conn, mid = run.conn, m["id"]
    rows = conn.execute("SELECT * FROM artifacts WHERE mission_id = ? AND state IN ('staged', 'verified')",
                        (mid,)).fetchall()
    required = set(json.loads(m["required"]))
    if not rows or len(rows) != m["output_count"] or not required <= {r["name"] for r in rows}:
        with store.fenced(conn, run.lease):
            cur = store.mission(conn, mid)
            if cur is not None and cur["status"] == "verifying":
                _restart(run, cur, "verify_incomplete")
        return
    directory = store.artifacts_dir(run.data)
    for r in rows:
        data, code = artifacts.read_verified(directory, r["filename"], r["digest"], r["size"])
        if data is None:
            with store.fenced(conn, run.lease):
                cur = store.mission(conn, mid)
                if cur is not None and cur["status"] == "verifying":
                    _restart(run, cur, "verify_" + code)
            return
    if not run.open():
        return
    with store.fenced(conn, run.lease):
        cur = store.mission(conn, mid)
        if cur is None or cur["status"] != "verifying":
            return
        now = run.now()
        conn.execute("UPDATE artifacts SET state = 'verified', updated_at = ? WHERE mission_id = ? AND state = 'staged'",
                     (store.ts(now), mid))
        conn.execute("UPDATE steps SET status = 'done', updated_at = ? WHERE mission_id = ? AND name = 'verify'",
                     (store.ts(now), mid))
    _checkpoint("verified")
    if not run.open():
        return
    with store.fenced(conn, run.lease):
        cur = store.mission(conn, mid)
        if cur is None or cur["status"] != "verifying" or not _gate_open(run.gate):
            return
        now = run.now()
        conn.execute("UPDATE artifacts SET state = 'listed', updated_at = ? WHERE mission_id = ? AND state = 'verified'",
                     (store.ts(now), mid))
        conn.execute("UPDATE steps SET status = 'done', updated_at = ? WHERE mission_id = ? AND name = 'publish'",
                     (store.ts(now), mid))
        store.transition(conn, mid, "verifying", "complete", "verified", now, listed=1)
    _checkpoint("listed")
    run.note("completed", mid)
    run.note("notify", mid)


# ---------------------------------------------------------------- retention

def _retain(run: _Run) -> None:
    conn, cfg, now = run.conn, run.cfg, run.now()
    directory = store.artifacts_dir(run.data)
    with store.fenced(conn, run.lease):
        for row in conn.execute("SELECT DISTINCT mission_id FROM artifacts WHERE state = 'listed' AND expires_at <= ?",
                                (store.ts(now),)).fetchall():
            conn.execute("UPDATE artifacts SET state = 'unlisted', updated_at = ? WHERE mission_id = ? AND "
                         "state = 'listed'", (store.ts(now), row["mission_id"]))
            conn.execute("UPDATE missions SET listed = 0, reason = 'artifact_expired', updated_at = ? WHERE id = ?",
                         (store.ts(now), row["mission_id"]))
    if cfg.cleanup_consent:
        rows = conn.execute("SELECT * FROM artifacts WHERE state IN ('unlisted', 'orphaned') AND expires_at <= ?",
                            (store.ts(now),)).fetchall()
        for r in rows:
            if not run.open():
                return
            code = artifacts.remove_if_intact(directory, r["filename"], r["digest"], r["size"])
            if code == "locked":
                continue                      # held open elsewhere (Windows sharing): retry on a later run
            state = "purged" if code in ("removed", "missing") else "retained_" + code
            with store.fenced(conn, run.lease):
                conn.execute("UPDATE artifacts SET state = ?, updated_at = ? WHERE id = ?", (state, store.ts(now),
                                                                                             r["id"]))
    cutoff = store.ts(now - timedelta(days=cfg.caps["metadata_days"]))
    waiting = ("staged", "verified", "listed") + (("unlisted", "orphaned") if cfg.cleanup_consent else ())
    with store.fenced(conn, run.lease):
        old = conn.execute(
            "SELECT id, lane, recipe FROM missions m WHERE status IN (%s) AND listed = 0 AND updated_at < ? AND NOT "
            "EXISTS (SELECT 1 FROM artifacts a WHERE a.mission_id = m.id AND a.state IN (%s))"
            % (",".join("?" * len(TERMINAL)), ",".join("?" * len(waiting))), (*TERMINAL, cutoff, *waiting)).fetchall()
        for row in old:
            conn.execute("DELETE FROM transitions WHERE mission_id = ?", (row["id"],))
            conn.execute("DELETE FROM missions WHERE id = ?", (row["id"],))     # cascades feedback and artifacts
        feedback.refresh_lanes(conn, [(r["lane"], r["recipe"]) for r in old], now)


# ---------------------------------------------------------------- inspection API (read-only, content-free)

_NEXT = {"proposed": "admission", "ready": "prepare_on_next_run", "retry_at": "retry_after",
         "running": "in_progress_or_interrupted", "verifying": "verify_on_next_run",
         "waiting_approval": "approve_exact_plan_or_cancel", "blocked": "blocked", "needs_review": "review_conflict",
         "complete": "open_packet", "cancelled": "none", "expired": "none", "failed": "none", "superseded": "none",
         "undone": "none"}


def _view(conn, m, *, detail: bool = False) -> dict:
    listed = bool(m["listed"])
    controls = []
    if m["status"] in ACTIVE:
        controls.append("cancel")
    if m["status"] == "waiting_approval":
        controls.append("approve_preparation")
    if m["status"] == "complete" and listed:
        controls += ["open", "undo", "feedback", "cancel"]
    costs = {r["kind"]: r["amount"] for r in conn.execute("SELECT kind, amount FROM reservations WHERE mission_id = ?",
                                                          (m["id"],))}
    view = {"mission_id": m["id"], "occurrence_id": m["occurrence_id"], "lane": m["lane"], "recipe": m["recipe"],
            "revision": m["revision"], "generation": m["generation"], "status": m["status"], "reason": m["reason"],
            "why": "deadline_within_lead_window", "mode": m["mode"],
            "capabilities": json.loads(m["capabilities"]), "outputs": json.loads(m["outputs"]),
            "deadline": m["deadline"], "expires_at": m["expires_at"], "attempts": m["attempts"],
            "retry_at": m["retry_at"], "next_step": _NEXT.get(m["status"], "none"),
            "reserved": {"mission_slot": costs.get("mission_slot", 0), "public_reads": costs.get("public_reads", 0)},
            "spent": {"prepare_attempts": m["attempts"]}, "listed": listed, "withheld_outputs": m["withheld"],
            "controls": controls}
    if detail:
        view["artifacts"] = [{"artifact_id": r["id"], "name": r["name"], "state": r["state"], "size": r["size"],
                              "sha256": r["digest"], "expires_at": r["expires_at"]}
                             for r in conn.execute("SELECT * FROM artifacts WHERE mission_id = ? ORDER BY created_at, "
                                                   "name", (m["id"],))]
        view["history"] = [{"from": r["from_status"], "to": r["to_status"], "reason": r["reason"], "at": r["at"]}
                           for r in conn.execute("SELECT * FROM transitions WHERE mission_id = ? ORDER BY seq",
                                                 (m["id"],))]
        view["steps"] = {r["name"]: r["status"] for r in conn.execute("SELECT name, status FROM steps WHERE "
                                                                      "mission_id = ?", (m["id"],))}
        view["plan_digest"] = m["plan_digest"]
    return view


def status(data) -> dict:
    """Every mission (content-free), lease state and learning counters. Never creates anything."""
    try:
        conn = store.open_existing(data)
    except store.LedgerError as exc:
        return {"ledger": "refused", "reason": exc.code}
    if conn is None:
        return {"ledger": "absent", "missions": []}
    try:
        lease = conn.execute("SELECT owner, fence, expires_at FROM worker_lease WHERE slot = 1").fetchone()
        missions = [_view(conn, m) for m in conn.execute("SELECT * FROM missions ORDER BY created_at, id")]
        lanes = sorted({(m["lane"], m["recipe"]) for m in missions})
        learning = {"enabled": feedback.learning_enabled(conn),
                    "counters": [{"lane": l, "recipe": r, "feedback": feedback.counts(conn, l, r),
                                  "reliability": feedback.reliability(conn, l, r),
                                  "rank_offset_hours": feedback.rank_offset_hours(conn, l, r)} for l, r in lanes]}
        return {"ledger": "present", "lease": {"held": lease["owner"] is not None, "fence": lease["fence"],
                                                "expires_at": lease["expires_at"]},
                "missions": missions, "learning": learning}
    finally:
        conn.close()


def inspect(data, mission_id: str) -> dict:
    try:
        conn = store.open_existing(data)
    except store.LedgerError as exc:
        return {"ok": False, "reason": exc.code}
    if conn is None:
        return {"ok": False, "reason": "no_ledger"}
    try:
        m = store.mission(conn, mission_id)
        if m is None:
            return {"ok": False, "reason": "not_found"}
        return {"ok": True, **_view(conn, m, detail=True)}
    finally:
        conn.close()


def pending_approvals(data) -> list:
    """Exact plans waiting for a one-use approval (content-free)."""
    st = status(data)
    return [{k: v for k, v in m.items() if k in ("mission_id", "occurrence_id", "lane", "recipe", "revision",
                                                 "generation", "capabilities", "outputs", "expires_at")}
            | {"plan_digest": inspect(data, m["mission_id"])["plan_digest"]}
            for m in st.get("missions", []) if m["status"] == "waiting_approval"]


# ---------------------------------------------------------------- control API (mutating, content-free receipts)

def _control(data, settings):
    try:
        cfg = policy.load_settings(settings)
    except policy.SettingsError as exc:
        return None, None, {"ok": False, "reason": exc.code}
    try:
        conn = store.open_existing(data, cfg.profile, cfg.environment)
    except store.LedgerError as exc:
        return None, None, {"ok": False, "reason": exc.code}
    if conn is None:
        return None, None, {"ok": False, "reason": "no_ledger"}
    return cfg, conn, None


def approve_preparation(data, settings, mission_id: str, *, plan_digest: str, now: datetime, gate) -> dict:
    """One-use approval of one exact preparation plan (``ask`` mode).

    Bound to profile/environment (ledger binding), the current settings revision, the mission's generation and
    expiry and the exact ``plan_digest`` shown by :func:`pending_approvals`. A replay, another digest, an older or
    newer unapplied settings revision, an expired or superseded mission and a closed gate are refused with no change.
    This is the local primitive only: the caller must deliver it from an authenticated channel."""
    if not isinstance(plan_digest, str):
        return {"ok": False, "reason": "digest_mismatch"}
    cfg, conn, refusal = _control(data, settings)
    if refusal:
        return refusal
    try:
        if not cfg.enabled:
            return {"ok": False, "reason": "missions_disabled"}
        if not _gate_open(gate):
            return {"ok": False, "reason": "gated"}
        with store.tx(conn):
            m = store.mission(conn, mission_id)
            if m is None:
                return {"ok": False, "reason": "not_found"}
            if m["status"] != "waiting_approval":
                return {"ok": False, "reason": "not_waiting"}
            seen = store.get_meta(conn, "settings_revision")
            if (seen is None or int(seen) != cfg.revision or m["policy_revision"] != cfg.revision
                    or store.get_meta(conn, "settings_digest") != cfg.digest):
                return {"ok": False, "reason": "stale_policy"}
            if not secrets.compare_digest(plan_digest, m["plan_digest"]):
                return {"ok": False, "reason": "digest_mismatch"}
            if now >= store.parse_ts(m["expires_at"]):
                return {"ok": False, "reason": "expired"}
            store.transition(conn, mission_id, "waiting_approval", "ready", "approved", now,
                             approved_digest=m["plan_digest"], approved_at=store.ts(now))
        return {"ok": True, "mission_id": mission_id, "generation": m["generation"], "plan_digest": m["plan_digest"]}
    finally:
        conn.close()


def cancel(data, settings, mission_id: str, *, now: datetime) -> dict:
    """User cancel: tombstones this occurrence revision; unlists its packet; reverses its feedback."""
    cfg, conn, refusal = _control(data, settings)
    if refusal:
        return refusal
    try:
        with store.tx(conn):
            m = store.mission(conn, mission_id)
            if m is None:
                return {"ok": False, "reason": "not_found"}
            if m["status"] not in ACTIVE and not (m["status"] == "complete" and m["listed"]):
                return {"ok": False, "reason": "already_final"}
            _end(conn, m, "cancelled", "user_cancelled", now)
        return {"ok": True, "mission_id": mission_id, "status": "cancelled"}
    finally:
        conn.close()


def undo(data, settings, mission_id: str, *, now: datetime) -> dict:
    """Unlist the exact intact packet of a complete mission. Refused (no change at all) when any listed file is
    missing, changed, replaced or past its undo window. Files are never deleted. A prior packet pointer is restored
    only if one is still valid; a superseded generation never is, so ``restored`` is normally ``None``."""
    cfg, conn, refusal = _control(data, settings)
    if refusal:
        return refusal
    try:
        m = store.mission(conn, mission_id)
        if m is None:
            return {"ok": False, "reason": "not_found"}
        if m["status"] != "complete" or not m["listed"]:
            return {"ok": False, "reason": "nothing_listed"}
        rows = conn.execute("SELECT * FROM artifacts WHERE mission_id = ? AND state = 'listed'",
                            (mission_id,)).fetchall()
        directory = store.artifacts_dir(data)
        for r in rows:
            if now >= store.parse_ts(r["expires_at"]):
                return {"ok": False, "reason": "undo_expired"}
            got, code = artifacts.read_verified(directory, r["filename"], r["digest"], r["size"])
            if got is None:
                return {"ok": False, "reason": "artifact_" + code}
        with store.tx(conn):
            cur = store.mission(conn, mission_id)
            if cur is None or cur["status"] != "complete" or not cur["listed"]:
                return {"ok": False, "reason": "nothing_listed"}
            n = _unlist(conn, mission_id, now)
            feedback.reverse_mission(conn, mission_id, now)
            store.transition(conn, mission_id, "complete", "undone", "user_undo", now)
        return {"ok": True, "mission_id": mission_id, "unlisted": n, "restored": None}
    finally:
        conn.close()


def read_artifact(data, settings, artifact_id: str, *, now: datetime) -> dict:
    """Authorized local viewer: the text of one listed, unexpired, intact artifact; otherwise a refusal code."""
    cfg, conn, refusal = _control(data, settings)
    if refusal:
        return refusal
    try:
        r = conn.execute("SELECT a.*, m.status AS mission_status, m.listed AS mission_listed FROM artifacts a "
                         "JOIN missions m ON m.id = a.mission_id WHERE a.id = ?", (artifact_id,)).fetchone()
        if r is None:
            return {"ok": False, "reason": "not_found"}
        if r["state"] != "listed" or r["mission_status"] != "complete" or not r["mission_listed"]:
            return {"ok": False, "reason": "not_listed"}
        if now >= store.parse_ts(r["expires_at"]):
            return {"ok": False, "reason": "expired"}
        data_bytes, code = artifacts.read_verified(store.artifacts_dir(data), r["filename"], r["digest"], r["size"])
        if data_bytes is None:
            return {"ok": False, "reason": "artifact_" + code}
        return {"ok": True, "artifact_id": artifact_id, "mission_id": r["mission_id"], "name": r["name"],
                "text": data_bytes.decode("utf-8")}
    finally:
        conn.close()
