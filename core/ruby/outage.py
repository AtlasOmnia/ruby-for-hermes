"""Sustained model-outage visibility (not server administration).

Ruby goes quiet when her local model is unreachable; without this the user cannot tell "nothing needs you" from
"Ruby's model is down". This module turns the interrupt tick's own router outcome into one small, persistent health
record and, when a failure is *sustained*, at most one terse generic notice.

- Evidence (:func:`classify`): only a tick whose judgment actually tried the model counts. ``fail`` = the model could
  not serve (offline / timeout / refused 5xx-401-403 / model missing / router error); ``ok`` = the model answered
  (any decision, or an invalid / refused-by-validator answer: the model is reachable). Everything else — idle /
  busy / GPU-lease contention (``skipped_busy``), tick-lease contention, quiet and gated ticks, HOLD, closed hours,
  collector / intake bugs — is *neutral*: it neither starts nor clears an outage.
- Sustained: at least :data:`FAIL_TICKS` failing checks in a row (neutral ticks in between do not break the run)
  spanning at least :data:`SUSTAIN`. A failure more than :data:`STALE` after the previous one starts a fresh count
  (e.g. overnight) only while the record is still ``failing``; once ``degraded`` (verified), a gap with no checks is
  not recovery (goals-ideas-v1 §7.1): the episode, first failure and notice carry on until an ``ok`` check.
- Recovery: the first ``ok`` check closes the episode (state ``ok``, ``recovered_at``); no "back again" text.
- Notice: one per episode and at most one per local day (the shared ``send_ledger`` is the record), only through the
  existing gates in order: pilot and no HOLD (``dayplan.driver.live_ok``), no STOP since the outage began, an open
  slot (the tick's band / DND), the lane validator, iMessage credentials (a Telegram-only profile gets no notice: the
  status still shows it), then ``caps.global_claim`` (Controls send floor / DND / busy, day + hour caps, min gap) and
  one journaled ``sender.send_text(..., imessage_only=True)``. A refused gate is retried on a later failing tick; an
  attempted send (confirmed or ambiguous) is final — never re-sent.
- Status: :func:`view` (read-only; ``controls.status`` -> ``model_health``) shows fixed vocabulary only — state,
  times, count, a cause category from :data:`CAUSES` and a fixed summary sentence. No raw error text ever leaves.

The record lives in one lazily created single-row table ``model_outage`` in ``ruby.db`` (no migration).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from . import store
from .schedule import to_local

SURFACE = "outage"
KIND = "outage"
FAIL_TICKS = 3
SUSTAIN = timedelta(minutes=30)
STALE = timedelta(hours=12)
NOTICE = "Heads up: I can't reach my local model right now, so I'm quiet for now. I'll pick back up when it's back."
CAUSES = ("unreachable", "timeout", "refused", "model_missing", "error")
SUMMARY = {
    "ok": "Model reachable.",
    "failing": "Model checks are failing; watching before calling it an outage.",
    "degraded": "Ruby can't reach her local model, so she is quiet until it is back.",
}
FINAL_NOTICES = ("sent", "unconfirmed", "skipped")

_SCHEMA = """CREATE TABLE IF NOT EXISTS model_outage (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    episode INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'ok',
    since TEXT, last_failure_at TEXT, failures INTEGER NOT NULL DEFAULT 0, cause TEXT,
    last_ok_at TEXT, recovered_at TEXT,
    notice TEXT, notice_reason TEXT, notice_at TEXT,
    updated_at TEXT)"""
_FAIL_OUTCOMES = {"offline": "unreachable", "timeout": "timeout", "http_error": "refused",
                  "model_missing": "model_missing", "error": "error"}


def _cause(rec: dict) -> str | None:
    decision, reason = rec.get("decision"), str(rec.get("reason") or "")
    if decision == "skipped_offline":
        return "unreachable"
    if reason.startswith("router:error:refused:"):   # a Hermes policy refusal (scope, privacy, budget): not an outage
        return None
    if decision == "failed" and reason.startswith("router:"):
        head = reason.split(":")[1] if reason.count(":") >= 1 else ""
        return _FAIL_OUTCOMES.get(head, "error")
    return None


def classify(rec: dict) -> str | None:
    """``fail`` | ``ok`` | ``None`` (neutral) for one finished interrupt tick record."""
    if _cause(rec) is not None:
        return "fail"
    if rec.get("judge_outcome") in ("ok", "invalid"):
        return "ok"
    if rec.get("decision") in ("model_silent", "offer", "question"):
        return "ok"
    return None


def ensure(conn) -> None:
    conn.execute(_SCHEMA)


def _row(conn) -> dict | None:
    try:
        r = conn.execute("SELECT * FROM model_outage WHERE id = 1").fetchone()
    except Exception:  # noqa: BLE001 — no table yet
        return None
    if r is None:
        return None
    return dict(r) if hasattr(r, "keys") else None


def _dt(v):
    return store.parse_iso(v) if v else None


def observe(conn, rec: dict, now: datetime) -> dict:
    """Fold one tick's evidence into the record; returns the row. Neutral ticks only touch nothing."""
    kind = classify(rec)
    ensure(conn)
    row = _row(conn)
    if row is None:
        conn.execute("INSERT INTO model_outage(id, state, updated_at) VALUES (1, 'ok', ?)", (store.iso(now),))
        row = _row(conn)
    if kind is None:
        return row
    at = store.iso(now)
    if kind == "ok":
        recovered = at if row["failures"] else row["recovered_at"]
        conn.execute("UPDATE model_outage SET state='ok', since=NULL, failures=0, cause=NULL, last_ok_at=?, "
                     "recovered_at=?, notice=NULL, notice_reason=NULL, notice_at=NULL, updated_at=? WHERE id=1",
                     (at, recovered, at))
        conn.commit()
        return _row(conn)
    last = _dt(row["last_failure_at"])
    # goals-ideas-v1 §7.1: a gap with no checks is not recovery -- a verified (degraded) outage keeps its episode, first
    # failure and notice until an ``ok`` check; only an unverified ``failing`` count restarts after STALE
    fresh = row["failures"] == 0 or last is None or (now - last > STALE and row["state"] != "degraded")
    if fresh:
        failures, since, episode = 1, at, row["episode"] + 1
        notice = notice_reason = notice_at = None
    else:
        failures, since, episode = row["failures"] + 1, row["since"], row["episode"]
        notice, notice_reason, notice_at = row["notice"], row["notice_reason"], row["notice_at"]
    sustained = failures >= FAIL_TICKS and now - _dt(since) >= SUSTAIN
    conn.execute("UPDATE model_outage SET episode=?, state=?, since=?, last_failure_at=?, failures=?, cause=?, "
                 "notice=?, notice_reason=?, notice_at=?, updated_at=? WHERE id=1",
                 (episode, "degraded" if sustained else "failing", since, at, failures, _cause(rec), notice,
                  notice_reason, notice_at, at))
    conn.commit()
    return _row(conn)


def _set_notice(conn, notice: str, reason: str | None, now: datetime) -> str:
    conn.execute("UPDATE model_outage SET notice=?, notice_reason=?, notice_at=?, updated_at=? WHERE id=1",
                 (notice, None if reason is None else str(reason)[:40], store.iso(now), store.iso(now)))
    conn.commit()
    return notice if reason is None else f"{notice}:{reason}"


def maybe_notify(conn, *, data, cfg: dict, now: datetime, transport, open_slot: bool) -> str | None:
    """At most one notice per degraded episode, only through the existing gates. -> what happened (or None)."""
    from . import caps, paths, phone, sender, validate
    from .dayplan import driver
    row = _row(conn)
    if row is None or row["state"] != "degraded" or row["notice"] in FINAL_NOTICES:
        return None
    data = Path(data)
    if not driver.live_ok(data, cfg):
        return _set_notice(conn, "suppressed", "held" if paths.hold_path(data).exists() else "not_live", now)
    try:
        if phone.before_stop(data, row["since"]):
            return _set_notice(conn, "skipped", "stopped", now)
    except Exception:  # noqa: BLE001 — an unreadable STOP marker: fail closed
        return _set_notice(conn, "skipped", "stopped", now)
    if not open_slot:
        return _set_notice(conn, "suppressed", "closed_hours", now)
    day = to_local(now).date().isoformat()
    if conn.execute("SELECT 1 FROM send_ledger WHERE surface = ? AND local_date = ? LIMIT 1",
                    (SURFACE, day)).fetchone() is not None:
        return _set_notice(conn, "skipped", "already_today", now)
    if not validate.validate(NOTICE, kind="offer", item={"lane": "personal", "source": SURFACE}, records=[]).ok:
        return _set_notice(conn, "skipped", "validator", now)
    try:
        creds = sender.load_credentials(paths.profile_home(data))
    except sender.CredentialsError:
        return _set_notice(conn, "suppressed", "no_credentials", now)
    if creds.channel != "imessage":
        return _set_notice(conn, "skipped", "no_imessage", now)
    ref = f"outage:{row['episode']}:{day}"
    why = caps.global_claim(conn, now, surface=SURFACE, kind=KIND, ref=ref, channel="imessage")
    if why is not None:
        return _set_notice(conn, "suppressed", why, now)
    res = sender.send_text(creds, NOTICE, transport or sender.urllib_transport, now=now, data=data, ref=ref,
                           conn=conn, imessage_only=True)
    if res.state == "held":                    # known not sent (HOLD after the claim / no iMessage): slot given back
        caps.release_unsent(conn, surface=SURFACE, ref=ref, now=now)
        return _set_notice(conn, "skipped", "not_sent", now)
    return _set_notice(conn, "sent" if res.confirmed else "unconfirmed", None, now)


def step(conn, rec: dict, *, data, cfg: dict, now: datetime, transport, open_slot: bool) -> None:
    """The tick hook: observe this tick's evidence, then maybe one notice. Never raises, never changes ``rec``."""
    try:
        observe(conn, rec, now)
        maybe_notify(conn, data=data, cfg=cfg, now=now, transport=transport, open_slot=open_slot)
    except Exception:  # noqa: BLE001 — outage bookkeeping never fails a tick
        try:
            if conn.in_transaction:
                conn.rollback()
        except Exception:  # noqa: BLE001
            pass


def view(conn, now: datetime) -> dict:
    """Read-only, user-facing: fixed vocabulary only (no raw errors). A missing record = ``ok``."""
    row = _row(conn) if conn is not None else None
    if row is None:
        return {"state": "ok", "summary": SUMMARY["ok"], "since": None, "last_failure_at": None, "failed_checks": 0,
                "cause": None, "notice": None, "recovered_at": None, "last_ok_at": None}
    state = row["state"] if row["state"] in SUMMARY else "ok"
    last = _dt(row["last_failure_at"])
    if state == "failing" and last is not None and now - last > STALE:
        state = "ok"   # an unverified blip with no fresh evidence for STALE is not shown as current; a degraded
        #                outage stays open until an ``ok`` check (§7.1: a missed check is not recovery)
    cause = row["cause"] if row["cause"] in CAUSES else (None if state == "ok" else "error")
    notice = row["notice"] if row["notice"] in FINAL_NOTICES + ("suppressed",) else None
    return {"state": state, "summary": SUMMARY[state], "since": row["since"] if state != "ok" else None,
            "last_failure_at": row["last_failure_at"], "failed_checks": row["failures"] if state != "ok" else 0,
            "cause": cause if state != "ok" else None, "notice": notice if state != "ok" else None,
            "recovered_at": row["recovered_at"], "last_ok_at": row["last_ok_at"]}
