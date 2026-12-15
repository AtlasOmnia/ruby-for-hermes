"""Correctable learning from structured feedback (Beta 5 criterion K).

* Feedback is one label from :data:`LABELS` per mission generation (a later label for the same generation replaces
  the earlier one); never text. It is accepted only for a complete, listed (verified) packet.
* Counters are per profile (the ledger) / lane / recipe; nothing transfers across lanes. Completion counts measure
  reliability only (see :func:`reliability`), never preference.
* A ranking proposal is made only after :data:`THRESHOLD` explicit feedback records from distinct generations agree
  in direction, and is shown with its evidence count. It takes effect only when the user accepts it; it can be
  rejected, learning can be disabled, and counters/preferences can be reset. Undo, cancellation or removal of a
  packet reverses its contribution (and withdraws an open proposal that falls below the threshold).
* The only effect of an accepted preference is a bounded ranking offset (:func:`rank_offset_hours`): no access,
  capability, cap, grant, source or rule ever changes.
* Gates: recording feedback, accepting a proposal and turning learning back on need the caller's open ``gate``
  (no HOLD, no STOP since consent, Missions on); rejecting, reset and turning learning off are always allowed.
  When retention drops old mission metadata, :func:`refresh_lanes` re-derives open proposals from what remains.
"""
from __future__ import annotations

import secrets
from datetime import datetime

from ruby.missions import policy, store

LABELS = ("useful", "not_useful", "too_late", "incorrect")
THRESHOLD = 3
KINDS = {"raise_priority": -24.0, "lower_priority": 48.0}   # ranking offset in hours (lower rank runs first)
_UP, _DOWN = ("useful", "too_late"), ("not_useful", "incorrect")


def _refuse(code: str) -> dict:
    return {"ok": False, "reason": code}


def _open(data, settings):
    try:
        cfg = policy.load_settings(settings)
    except policy.SettingsError as exc:
        return None, None, _refuse(exc.code)
    try:
        conn = store.open_existing(data, cfg.profile, cfg.environment)
    except store.LedgerError as exc:
        return None, None, _refuse(exc.code)
    if conn is None:
        return None, None, _refuse("no_ledger")
    return cfg, conn, None


def learning_enabled(conn) -> bool:
    return store.get_meta(conn, "learning", "on") == "on"


def counts(conn, lane: str, recipe: str) -> dict:
    out = dict.fromkeys(LABELS, 0)
    for row in conn.execute("SELECT label, COUNT(*) AS n FROM feedback WHERE lane = ? AND recipe = ? AND reversed = 0 "
                            "GROUP BY label", (lane, recipe)):
        out[row["label"]] = row["n"]
    return out


def _direction(c: dict) -> tuple[str | None, int]:
    up, down = sum(c[l] for l in _UP), sum(c[l] for l in _DOWN)
    if up >= THRESHOLD and up > down:
        return "raise_priority", up
    if down >= THRESHOLD and down > up:
        return "lower_priority", down
    return None, max(up, down)


def refresh(conn, lane: str, recipe: str, now: datetime) -> None:
    """Open, keep or withdraw the proposal for one lane/recipe (inside the caller's transaction)."""
    current = conn.execute("SELECT * FROM proposals WHERE lane = ? AND recipe = ? AND status = 'open'",
                           (lane, recipe)).fetchone()
    kind, evidence = _direction(counts(conn, lane, recipe)) if learning_enabled(conn) else (None, 0)
    if current is not None and current["kind"] != kind:
        conn.execute("UPDATE proposals SET status = 'withdrawn', decided_at = ? WHERE id = ?",
                     (store.ts(now), current["id"]))
        current = None
    if kind is None:
        return
    if current is not None:
        conn.execute("UPDATE proposals SET evidence = ? WHERE id = ?", (evidence, current["id"]))
        return
    pref = conn.execute("SELECT kind FROM preferences WHERE lane = ? AND recipe = ?", (lane, recipe)).fetchone()
    if pref is not None and pref["kind"] == kind:
        return                                # already in effect
    last = conn.execute("SELECT evidence FROM proposals WHERE lane = ? AND recipe = ? AND kind = ? AND "
                        "status = 'rejected' ORDER BY decided_at DESC LIMIT 1", (lane, recipe, kind)).fetchone()
    if last is not None and evidence < last["evidence"] + THRESHOLD:
        return                                # a rejection needs THRESHOLD more agreeing records to re-propose
    conn.execute("INSERT INTO proposals (id, lane, recipe, kind, status, evidence, created_at) "
                 "VALUES (?, ?, ?, ?, 'open', ?, ?)", ("p-" + secrets.token_hex(8), lane, recipe, kind, evidence,
                                                       store.ts(now)))


def refresh_lanes(conn, pairs, now: datetime) -> None:
    """Re-derive the proposals of every ``(lane, recipe)`` in ``pairs`` (after feedback rows disappeared)."""
    for lane, recipe in sorted(set(pairs)):
        refresh(conn, lane, recipe, now)


def _gate_closed(gate) -> bool:
    if gate is None:
        return False
    try:
        return gate() is not True
    except Exception:  # noqa: BLE001
        return True


def reverse_mission(conn, mission_id: str, now: datetime) -> None:
    """Undo/cancel/removal: reverse this generation's contribution (inside the caller's transaction)."""
    row = conn.execute("SELECT lane, recipe FROM feedback WHERE mission_id = ? AND reversed = 0",
                       (mission_id,)).fetchone()
    if row is None:
        return
    conn.execute("UPDATE feedback SET reversed = 1 WHERE mission_id = ?", (mission_id,))
    refresh(conn, row["lane"], row["recipe"], now)


def rank_offset_hours(conn, lane: str, recipe: str) -> float:
    if not learning_enabled(conn):
        return 0.0
    row = conn.execute("SELECT kind FROM preferences WHERE lane = ? AND recipe = ?", (lane, recipe)).fetchone()
    return KINDS.get(row["kind"], 0.0) if row else 0.0


def reliability(conn, lane: str, recipe: str) -> dict:
    out = {"complete": 0, "failed": 0, "expired": 0}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM missions WHERE lane = ? AND recipe = ? AND status IN "
                            "('complete', 'failed', 'expired') GROUP BY status", (lane, recipe)):
        out[row["status"]] = row["n"]
    return out


# ---------------------------------------------------------------- public API

def record_feedback(data, settings, mission_id: str, label: str, *, now: datetime, gate) -> dict:
    """Record one structured label for a verified packet. Content-free receipt."""
    if label not in LABELS:
        return _refuse("bad_label")
    try:
        open_ = bool(gate())
    except Exception:
        open_ = False
    if not open_:
        return _refuse("gated")
    cfg, conn, refusal = _open(data, settings)
    if refusal:
        return refusal
    try:
        with store.tx(conn):
            m = store.mission(conn, mission_id)
            if m is None:
                return _refuse("not_found")
            if m["status"] != "complete" or not m["listed"]:
                return _refuse("not_verified_packet")
            if not learning_enabled(conn):
                return _refuse("learning_disabled")
            conn.execute("INSERT INTO feedback (mission_id, lane, recipe, generation, label, reversed, at) "
                         "VALUES (?, ?, ?, ?, ?, 0, ?) ON CONFLICT(mission_id) DO UPDATE SET label = excluded.label, "
                         "reversed = 0, at = excluded.at",
                         (mission_id, m["lane"], m["recipe"], m["generation"], label, store.ts(now)))
            refresh(conn, m["lane"], m["recipe"], now)
        return {"ok": True, "mission_id": mission_id, "label": label}
    finally:
        conn.close()


def proposals(data) -> list:
    """Open proposals with evidence counts (read-only; empty when there is no ledger)."""
    conn = store.open_existing(data)
    if conn is None:
        return []
    try:
        return [{"id": r["id"], "lane": r["lane"], "recipe": r["recipe"], "kind": r["kind"],
                 "evidence": r["evidence"], "counts": counts(conn, r["lane"], r["recipe"])}
                for r in conn.execute("SELECT * FROM proposals WHERE status = 'open' ORDER BY created_at, id")]
    finally:
        conn.close()


def decide_proposal(data, settings, proposal_id: str, *, accept: bool, now: datetime, gate=None) -> dict:
    """User accepts or rejects one open proposal. Accepting replaces the lane/recipe preference and needs an open
    ``gate`` when one is given; rejecting never does."""
    if accept and _gate_closed(gate):
        return _refuse("gated")
    cfg, conn, refusal = _open(data, settings)
    if refusal:
        return refusal
    try:
        with store.tx(conn):
            p = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
            if p is None or p["status"] != "open":
                return _refuse("not_open")
            status = "accepted" if accept else "rejected"
            conn.execute("UPDATE proposals SET status = ?, decided_at = ? WHERE id = ?",
                         (status, store.ts(now), proposal_id))
            if accept:
                conn.execute("INSERT INTO preferences (lane, recipe, kind, proposal_id, evidence, accepted_at) "
                             "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(lane, recipe) DO UPDATE SET kind = excluded.kind, "
                             "proposal_id = excluded.proposal_id, evidence = excluded.evidence, "
                             "accepted_at = excluded.accepted_at",
                             (p["lane"], p["recipe"], p["kind"], proposal_id, p["evidence"], store.ts(now)))
        return {"ok": True, "proposal_id": proposal_id, "status": status}
    finally:
        conn.close()


def set_learning(data, settings, enabled: bool, *, now: datetime, gate=None) -> dict:
    """Disable (or re-enable) learning: when off nothing is counted, proposed or applied to ranking. Turning it on
    needs an open ``gate`` when one is given."""
    if not isinstance(enabled, bool):
        return _refuse("bad_value")
    if enabled and _gate_closed(gate):
        return _refuse("gated")
    cfg, conn, refusal = _open(data, settings)
    if refusal:
        return refusal
    try:
        with store.tx(conn):
            store.set_meta(conn, "learning", "on" if enabled else "off")
            for row in conn.execute("SELECT DISTINCT lane, recipe FROM proposals WHERE status = 'open'").fetchall():
                refresh(conn, row["lane"], row["recipe"], now)
        return {"ok": True, "learning": "on" if enabled else "off"}
    finally:
        conn.close()


def reset(data, settings, *, now: datetime, lane: str | None = None, recipe: str | None = None) -> dict:
    """Forget feedback, proposals and preferences (all, or one lane and/or recipe)."""
    if lane is not None and lane not in policy.LANES or recipe is not None and recipe not in policy.KINDS:
        return _refuse("bad_scope")
    cfg, conn, refusal = _open(data, settings)
    if refusal:
        return refusal
    where, args = [], []
    if lane is not None:
        where.append("lane = ?")
        args.append(lane)
    if recipe is not None:
        where.append("recipe = ?")
        args.append(recipe)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    try:
        with store.tx(conn):
            n = conn.execute(f"DELETE FROM feedback{clause}", args).rowcount
            conn.execute(f"DELETE FROM proposals{clause}", args)
            conn.execute(f"DELETE FROM preferences{clause}", args)
        return {"ok": True, "cleared_feedback": n}
    finally:
        conn.close()
