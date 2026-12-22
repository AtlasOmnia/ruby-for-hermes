"""Explicit one-shot SESSION-ONLY recovery; no memory pass, asks or tick execution.

The existing scans table's unique scan_id is the durable reservation. No migration,
reset or deletion: even process death leaves the slot consumed. This is an operator
CLI, not a model tool; installation/operation require the user's approval.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import extract, local_transport, router as router_mod, scan_tick, scanner, store
from .hands import authority
from .schedule import to_utc

MAX_SECONDS = 1200
MAX_COMPLETIONS = 64  # includes the existing bounded paraphrase retry
PREFIX = "session-recovery:"


class Refused(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _environment_ok():
    # Explicit target makes RUBY_DATA/HERMES_HOME irrelevant; never accept fake time
    # or an environment override of the configured GPU-lease gate.
    return not any(os.environ.get(k) for k in ("RUBY_NOW", "RUBY_GPU_LEASE"))


def _eligibility(conn, cfg, slot):
    if conn.execute("SELECT 1 FROM scans WHERE scan_id=?", (PREFIX + slot,)).fetchone():
        return "already_recovered"
    rows = conn.execute("SELECT outcome FROM scans WHERE slot_key=?", (slot,)).fetchall()
    if len(rows) != cfg["max_attempts_per_slot"] or any(r["outcome"] != "offline" for r in rows):
        return "not_offline_exhausted"
    return None


def recover_sessions(conn, data_dir: Path, *, slot: str, router=None) -> dict:
    """One session-only recovery. ``router`` is an internal synthetic-test seam.

    Real time only: there is no now/date override. All guards re-read real time.
    Returns text-free counts/reason, never excerpts or candidate/fact contents.
    """
    data_dir = Path(data_dir)
    def refused(reason):
        return {"scope": "session-only", "outcome": "refused", "reason": reason}
    if not _environment_ok():
        return refused("environment_override")
    held, reason = authority.hold_state(data_dir, _now())
    if held:
        return refused(reason)
    epoch = authority.read_stop(data_dir)
    try:
        cfg = scanner.load(data_dir)  # do not load memory/notes collectors
        if cfg is None or not cfg["enabled"]:
            return refused("disabled")
        if scan_tick.current_slot(cfg, _now()) != slot:
            return refused("window")
        rcfg = router_mod.load_config(data_dir) if router is None else None
    except (scanner.ConfigError, router_mod.ConfigError):
        return refused("config_invalid")

    end = time.monotonic() + min(MAX_SECONDS, cfg["wait_deadline_s"])
    holder = "session-recovery:" + uuid.uuid4().hex
    acquired = False
    rec = None
    gpu_held = router_mod.file_gpu_lease(
        (rcfg.get("gpu_lease_path") if rcfg else None) or data_dir / "GPU_LEASE")

    def guard():
        now = _now()
        held, reason = authority.hold_state(data_dir, now)
        if held:
            raise Refused(reason)
        if authority.read_stop(data_dir) != epoch:
            raise Refused("stopped")
        if time.monotonic() >= end:
            raise Refused("deadline")
        if scan_tick.current_slot(cfg, now) != slot:
            raise Refused("window")
        if gpu_held():
            raise Refused("gpu_lease")
        if acquired:
            row = conn.execute("SELECT holder, expires_at FROM leases WHERE name=?",
                               (scan_tick.LEASE_NAME,)).fetchone()
            if row is None or row["holder"] != holder or to_utc(store.parse_iso(row["expires_at"])) <= to_utc(now):
                raise Refused("lease_lost")

    def transport(method, url, body, connect_timeout, total_timeout, **kw):
        guard()  # also runs immediately before each actual POST, after router readiness
        left = end - time.monotonic()
        result = router_mod.http_transport(method, url, body, min(connect_timeout, left), min(total_timeout, left),
                                           **kw)   # R7: kw = only the Authorization header of a keyed endpoint
        guard()
        return result

    def loopback(method, port, path, body, connect_timeout, total_timeout):
        # The openai-local client's own transport contract, inside the same guards and time left as ``transport``.
        guard()
        left = end - time.monotonic()
        result = local_transport.request(method, port, path, body, min(connect_timeout, left),
                                         min(total_timeout, left))
        guard()
        return result

    class GuardedRouter:
        calls = 0
        failed = False
        def complete(self, messages, schema, schema_name="", deadline_s=0):
            guard()
            if self.calls >= MAX_COMPLETIONS:
                raise Refused("completion_budget")
            self.calls += 1
            # Recovery does not poll/retry an unavailable model. Every request retains
            # the configured model/sampler and local validation; transport is bounded above.
            assert router is not None
            result = router.complete(messages, schema, schema_name=schema_name, deadline_s=0)
            self.failed = self.failed or result.outcome != "ok"
            guard()
            return result

    try:
        guard()
        if not store.acquire_lease(conn, scan_tick.LEASE_NAME, holder, MAX_SECONDS + 60, _now()):
            return refused("lease_busy")
        acquired = True
        # Reservation and final eligibility are under the SQLite write lock. The unique
        # scan_id survives errors/crashes, independent of scanner lease expiry.
        conn.execute("BEGIN IMMEDIATE")
        try:
            guard()
            reason = _eligibility(conn, cfg, slot)
            if reason:
                conn.execute("ROLLBACK")
                return refused(reason)
            rec = scan_tick._base(_now(), slot)
            rec.update(scan_id=PREFIX + slot, outcome="running", error="session_only",
                       memory={"outcome": "excluded_session_only"})
            store.record_scan(conn, rec)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

        if router is None:
            assert rcfg is not None
            if rcfg["client"] == router_mod.LOCAL_CLIENT:
                router = router_mod.Router(rcfg, local_transport=loopback, gpu_lease=gpu_held)
            else:
                router = router_mod.Router(rcfg, transport=transport, gpu_lease=gpu_held)
        # An openai-local server can show that the model is available, never that it is idle.
        local = isinstance(router, router_mod.Router) and router.local
        check = router.wait_available if local else router.wait_ready
        guarded = GuardedRouter()

        def extraction_guard():
            guard()
            if guarded.failed:
                raise Refused("inference_failed")

        budget = scanner.Budget(cfg["caps"]["scan_chars"])
        rec["stores"] = {}
        rec["outcome"] = "ok"
        for source in cfg["stores"]:
            guard()
            ready = check(0)
            guard()
            if ready.outcome != "ok":
                rec["outcome"] = ready.outcome
                rec["failures"] += 1
                break
            summary, results = extract.run_store(
                conn, source, cfg, guarded, _now(), remaining_s=lambda: end - time.monotonic(),
                budget=budget, scan_id=rec["scan_id"], guard=extraction_guard)
            rec["stores"][source["profile"]] = summary
            scan_tick._account(rec, results)
            for key in ("candidates_added", "facts_added", "invalid_outputs"):
                rec[key] += summary[key]
            if summary["router_outcome"]:
                rec["failures"] += 1
                rec["outcome"] = summary["router_outcome"]
                break
            if summary.get("error") not in (None, "missing"):
                rec["outcome"] = "partial"
        guard()
    except Refused as exc:
        if rec is None:
            return refused(str(exc))
        rec.update(outcome="refused", error=str(exc))
    except Exception as exc:
        if rec is None:
            return refused("error")
        rec.update(outcome="error", error=type(exc).__name__)
    except BaseException:
        if rec is not None:
            rec.update(outcome="interrupted", error="interrupted")
        raise
    finally:
        try:
            if rec is not None:
                # Update this reservation only; never replace/delete history or watermarks.
                rec["finished_at"] = store.iso(_now())
                cols = [c for c in store.SCAN_COLUMNS if c != "scan_id"]
                values = [json.dumps(rec.get(c), sort_keys=True) if isinstance(rec.get(c), (dict, list))
                          else rec.get(c) for c in cols]
                conn.execute("UPDATE scans SET " + ",".join(c + "=?" for c in cols) + " WHERE scan_id=?",
                             (*values, rec["scan_id"]))
        finally:
            if acquired:
                store.release_lease(conn, scan_tick.LEASE_NAME, holder)
    assert rec is not None
    return {"scope": "session-only", "slot": slot, "outcome": rec["outcome"],
            "reason": rec["error"], "candidates_added": rec["candidates_added"], "facts_added": rec["facts_added"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", type=Path, required=True, help="explicit existing Ruby workspace (writes its DB)")
    ap.add_argument("--slot", required=True, help="exact CURRENT local scan slot YYYY-MM-DDTHH:MM")
    ap.add_argument("--session-only", action="store_true", required=True, help="exclude memory/notes ingestion")
    ap.add_argument("--apply", action="store_true", required=True, help="consume this slot's single recovery attempt")
    args = ap.parse_args(argv)
    if not args.data_dir.is_absolute() or not args.data_dir.is_dir() or args.data_dir.is_symlink():
        ap.error("--data-dir must be an absolute existing non-symlink workspace")
    if not _environment_ok():
        ap.error("RUBY_NOW and RUBY_GPU_LEASE overrides are forbidden")
    held, reason = authority.hold_state(args.data_dir, _now())
    if held:
        print(json.dumps({"scope": "session-only", "outcome": "refused", "reason": reason}))
        return 2
    conn = store.open_existing(args.data_dir)  # no create or schema migration
    if conn is None:
        ap.error("existing current-schema Ruby database required")
    try:
        result = recover_sessions(conn, args.data_dir, slot=args.slot)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["outcome"] in ("ok", "partial") else 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
