"""Automatic safety for a live install (v0.11, spec §9). Live is the shareable default, so the gates that used to be
a human go-live decision now run in code, all the time:

- **Stop conditions** -> HOLD + drop to shadow (:func:`stop`). Codes (``STOP_CONDITIONS``):
  ``lane_violation``  the lane validator rejected a text at the final send gate (``sender.deliver_offer``), after it
                      had already passed judgment-time validation — something is inconsistent; nothing is sent;
  ``wrong_recipient`` Telegram confirmed a send into a chat other than Ruby's configured home chat;
  ``duplicate_send``  the same text reached the user twice today (found right after a send; the pre-send dedupe
                      refusal is prevention, not an incident);
  ``hold_violation``  a HOLD appeared after a send was claimed but before the HTTP call (nothing is sent);
  ``hands_violation`` S10: a never-list or WORK-lane action was requested or answered as such (``ruby.acting``; every
                      action type is also reset to ``practice``);
  ``relay_late``      a host relay reported delivering a handoff after its ``deliver_by`` (``ruby.host_relay``): the
                      send-time gates (quiet hours, expiry) were checked at the take, not at the late delivery.
  HOLD is written if absent; R6 r3: it replaces a user's own (phone / Controls) pause or stop so it outlives that
  pause; an operator's / CLI HOLD file is never overwritten; the mode switch goes through
  :func:`paths.set_mode` (``mode_set_by: auto-stop:<condition>``, mode-history line); one ``safety_events`` row.
  Resuming is the owner's call: ``rubyctl unhold`` then ``rubyctl mode pilot``.
- **Automatic step-down** -> shadow, no HOLD (:func:`check_precision`, every non-held tick in pilot): rolling
  precision over the most recent ``WINDOW`` labelled live offers of the *current* pilot period (offers created at or
  after ``mode_set_at``; precision-counting sources only; useful / not-useful labels only, latest label per offer).
  ``n >= MIN_LABELS`` (15) and precision ``< STEP_DOWN_BELOW`` (50 %) -> step down (``auto-step-down:precision``).
  ``n < 15`` is inconclusive; 50 % and up keeps the current ramp (stepping up to the ceilings stays a manual
  ``ramp`` change after a week at >= 70 %, spec §10).
Counts only: events carry fixed codes and numbers, never message text.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
from datetime import datetime
from pathlib import Path

from . import paths, store
from .schedule import local_day_bounds

log = logging.getLogger("ruby.safety")

STOP_CONDITIONS = ("lane_violation", "wrong_recipient", "duplicate_send", "hold_violation", "hands_violation",
                   "relay_late")
MIN_LABELS = 15
STEP_DOWN_BELOW = 50.0
WINDOW = 30


def _event(conn, kind: str, condition: str, now: datetime, ref=None, detail: dict | None = None) -> int:
    cur = conn.execute("INSERT INTO safety_events(at, kind, condition, ref, detail) VALUES (?,?,?,?,?)",
                       (store.iso(now), kind, condition, None if ref is None else str(ref)[:64],
                        json.dumps(detail, sort_keys=True) if detail is not None else None))
    return cur.lastrowid


def stop(conn, data: Path, condition: str, now: datetime, ref=None) -> dict:
    """A stop condition fired: HOLD (unless already on) + mode shadow + one event row. Never raises for the mode
    write once HOLD is on (HOLD alone already stops every send)."""
    if condition not in STOP_CONDITIONS:
        raise ValueError(f"unknown stop condition {condition!r}")
    data = Path(data)
    hold = paths.hold_path(data)
    if not hold.exists():
        data.mkdir(parents=True, exist_ok=True)
        hold.write_text(f"auto-stop:{condition} {store.iso(now)}\n")
    elif _user_hold(hold):
        # R6 r3 (review R2 finding 4): a user's own pause / stop (phone or Controls) is on: the safety stop
        # takes its place, so it does not end when that pause runs out or the user replies resume (an auto-stop needs
        # ``rubyctl unhold``). An operator / CLI / earlier auto-stop HOLD is never overwritten.
        from . import host_relay
        _replace(hold, f"auto-stop:{condition} {store.iso(host_relay.hold_since(data, now))}\n")
    try:
        paths.set_mode(data, "shadow", by=f"auto-stop:{condition}", now=now)
    except Exception as exc:  # noqa: BLE001 — HOLD is already on; record and continue
        log.warning("ruby auto-stop mode switch failed: %s", type(exc).__name__)
    eid = None
    try:
        eid = _event(conn, "stop", condition, now, ref=ref)
    except Exception as exc:  # noqa: BLE001
        log.warning("ruby auto-stop event not recorded: %s", type(exc).__name__)
    log.warning("ruby auto-stop condition=%s ref=%s: HOLD on, mode shadow", condition, ref)
    return {"condition": condition, "event_id": eid}


def _user_hold(hold: Path) -> bool:
    """The HOLD file is a user's own (``by`` phone / ui, ``v`` 1) HOLD document."""
    try:
        doc = json.loads(hold.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(doc, dict) and doc.get("v") == 1 and doc.get("by") in ("phone", "ui")


def _replace(path: Path, text: str) -> None:
    tmp = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _since(cfg: dict) -> str | None:
    at = cfg.get("mode_set_at")
    if not at:
        return None
    try:
        return store.iso(datetime.fromisoformat(at))
    except (TypeError, ValueError):
        return None


def rolling_precision(conn, cfg: dict, window: int = WINDOW) -> dict:
    """``{"useful", "n", "precision"}`` over the latest ``window`` labelled live offers of the current pilot period."""
    since = _since(cfg)
    if since is None:
        return {"useful": 0, "n": 0, "precision": None}
    rows = conn.execute(
        "SELECT o.id, (SELECT f.label FROM feedback f WHERE f.offer_id = o.id AND f.label IN ('useful','not_useful') "
        "ORDER BY f.recorded_at DESC, f.id DESC LIMIT 1) AS label FROM offers o "
        "LEFT JOIN candidates c ON c.id = o.candidate_id "
        "WHERE o.shadow = 0 AND o.created_at >= ? AND coalesce(c.counts_toward_precision, 1) = 1 "
        "AND EXISTS (SELECT 1 FROM feedback f WHERE f.offer_id = o.id AND f.label IN ('useful','not_useful')) "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT ?", (since, int(window))).fetchall()
    n = len(rows)
    useful = sum(1 for r in rows if r["label"] == "useful")
    return {"useful": useful, "n": n, "precision": round(100.0 * useful / n, 1) if n else None}


def verdict(useful: int, n: int) -> str:
    """Pre-registered thresholds (spec §9): ``inconclusive`` below 15 labels; ``step_down`` below 50 %; else ``keep``."""
    if n < MIN_LABELS:
        return "inconclusive"
    return "step_down" if 100.0 * useful / n < STEP_DOWN_BELOW else "keep"


def check_precision(conn, data: Path, cfg: dict, now: datetime) -> dict:
    """Run in pilot on every non-held tick. Steps down to shadow (no HOLD) when the verdict is ``step_down``."""
    if cfg.get("mode") != "pilot":
        return {"action": "not_pilot"}
    p = rolling_precision(conn, cfg)
    action = verdict(p["useful"], p["n"])
    if action == "step_down":
        paths.set_mode(Path(data), "shadow", by="auto-step-down:precision", now=now)
        _event(conn, "step_down", "precision", now, detail=p)
        log.warning("ruby auto-step-down: precision %s%% over %s labels -> shadow", p["precision"], p["n"])
    return {"action": action, **p}


def summary(conn, cfg: dict, now: datetime) -> dict:
    """Rollup section (counts only)."""
    from . import controls
    with controls.conn_zone_scope(conn, now):
        lo, hi = local_day_bounds(now)
    counts = {r["kind"]: r["n"] for r in conn.execute(
        "SELECT kind, count(*) n FROM safety_events WHERE at >= ? AND at < ? GROUP BY kind",
        (store.iso(lo), store.iso(hi)))}
    last = conn.execute("SELECT at, kind, condition FROM safety_events ORDER BY id DESC LIMIT 1").fetchone()
    from .caps import FIRST_DAY_CAP
    return {"stops_today": counts.get("stop", 0), "step_downs_today": counts.get("step_down", 0),
            "last_event": dict(last) if last else None, "rolling_precision": rolling_precision(conn, cfg),
            "first_day_cap": FIRST_DAY_CAP, "installed_on": cfg.get("installed_on"),
            "thresholds": {"min_labels": MIN_LABELS, "step_down_below_pct": STEP_DOWN_BELOW, "window": WINDOW}}
