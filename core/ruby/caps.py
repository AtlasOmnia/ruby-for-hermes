"""Ramp caps and spacing (spec §7, §10). Ceilings, not targets.

- shadow: no cap and no spacing; every would-send is logged so volume is visible first.
- pilot: ramp ``week1`` = 4 weekday daytime / 1 evening / 2 weekend daytime; ``ceiling`` = 10 / 2 / 5.
- Overnight (no band) is always 0.
- v0.11 first-day guard: on a fresh live install's install day at most 2 live texts in total (``first_day_block``).
- Minimum 30 minutes between texts (real elapsed time) unless time-critical; time-critical never
  bypasses a cap.
- S17 (v0.18.0) **one global send budget** across every surface (interrupt offers and hands reports, Daily Rhythm,
  mute notices, Day Driver, digest): weekday <= 12 / day, weekend <= 6 / day, <= 3 per rolling 60 minutes
  (owner decision, 2026-12-01). Reserved, uncounted: the first morning ``brief``, the first Day Driver ``plan`` message and
  the first ``digest`` run of each local day; a second one of the same kind counts like any other text, and an
  unknown kind is always counted. Command ``confirm`` replies are uncounted but limited to ``CONFIRM_PER_HOUR``.
  :func:`global_claim` checks and records in one write transaction (``send_ledger``), before the send is claimed.
  The per-surface caps above (and the Rhythm / Day Driver cadences) still apply on top.
- S18 (contract ``docs/design/controls-contract-v2.md``): only an explicit, unexpired Controls ``support_boost``
  raises the day / hour caps (``ruby.support_budget.NUDGES`` 16 / 8 / 4, 20 min unsolicited gap), never past
  ``support_budget.HARD_CEILING`` (18 / 9 / 4; ``GLOBAL`` and every level are asserted inside it at import, the
  boost path is also clamped at runtime). The support kinds
  ``reset`` / ``checkin`` / ``conversation`` are always counted in this one budget on every channel and add their
  sub-limits, quiet hours and HOLD (:func:`_support_block`). ``RAMP_CAPS`` / ``MIN_SPACING`` are unchanged.
- R6 (design decision 2026-12-05: the level picked in Controls governs): while valid Controls settings
  are loaded and the level in force is not the installed one (``nudges_level != "current"`` or Max on), the Controls
  numbers are the ONLY day / hour / gap limits for pilot interrupt offers and hands reports (:func:`offer_limits`):
  the offer cap is the Controls day cap for that local day (weekday or weekend), counted over the whole local day
  (every band, the evening included: Controls has one daily end time, so there is no separate evening sub-cap), and
  the spacing is the Controls gap (Max 20 min). The legacy ramp (``RAMP_CAPS`` per band, ``Band.ceiling``,
  ``MIN_SPACING``) applies only as the fallback: no data dir, no / invalid / wrong-profile settings, the
  "Installed" level, and legacy v1-v3 settings files. The one global budget already uses the same numbers
  (:func:`global_used`: Max 16 / 8 / 4, every other level its own, unchanged code); every number is clamped
  to ``support_budget.HARD_CEILING`` (18 weekday / 9 weekend / 4 per hour / >= 20 min gap), asserted at import over
  every level. Unchanged: per-hour cap, quiet hours, busy, DND, HOLD / STOP, first-day guard, validator, reserved
  brief / plan / digest, confirm limit, support sub-limits, shadow (uncapped).
- Issue #24 (owner decision 2026-12-22), Max only: the last 3 of a weekday's 16 texts (1 of a weekend day's 8) are
  for urgent offers (a leave-by or an event within the hour, by the code's own measure). Everything else counted,
  day-plan nudges and agreed check-ins included, stops at 13 / 7; other offers still stop at 12 / 6. An urgent offer
  may use the whole day cap. The hour cap and the gap apply to it as before.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import store
from .paths import MODES, RAMPS
from .schedule import Band, to_local, to_utc

MIN_SPACING = timedelta(minutes=30)
RAMP_CAPS = {
    "week1": {"weekday": 4, "evening": 1, "weekend": 2},
    "ceiling": {"weekday": 10, "evening": 2, "weekend": 5},
}
FIRST_DAY_CAP = 2  # v0.11: live texts on the install day (all bands together; the onboarding line rides in one)


def first_day_block(cfg: dict, now: datetime, sent_today: int) -> str | None:
    """First-day guard for a fresh live install: on the local date in ``cfg['installed_on']`` at most
    :data:`FIRST_DAY_CAP` live texts in total. Shadow mode and installs without ``installed_on`` are unaffected."""
    if cfg.get("mode") != "pilot" or not cfg.get("installed_on"):
        return None
    if to_local(now).date().isoformat() != cfg["installed_on"]:
        return None
    return "first_day_cap" if sent_today >= FIRST_DAY_CAP else None


def _check(mode: str, ramp: str) -> None:
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    if ramp not in RAMPS:
        raise ValueError(f"unknown ramp {ramp!r}")


def cap_for(band: Band | None, mode: str, ramp: str) -> int | None:
    """Texts allowed in ``band`` today; ``None`` means uncapped (shadow)."""
    _check(mode, ramp)
    if band is None:
        return 0
    if mode == "shadow":
        return None
    return min(RAMP_CAPS[ramp][band.name], band.ceiling)


def spacing_ok(now: datetime, last_sent_at: datetime | None, time_critical: bool) -> bool:
    if time_critical or last_sent_at is None:
        return True
    return to_utc(now) - to_utc(last_sent_at) >= MIN_SPACING  # UTC: real elapsed time, DST-safe


def send_decision(now: datetime, band: Band | None, sent_in_band: int, last_sent_at: datetime | None,
                  mode: str, ramp: str, time_critical: bool, limits: dict | None = None) -> tuple[bool, str]:
    """R6: ``limits`` (from :func:`offer_limits`) replaces the ramp cap and the 30 min spacing when its source is
    ``controls``; then ``sent_in_band`` is the live offers of the whole local day (see :func:`offer_limits`)."""
    cap = cap_for(band, mode, ramp)
    if band is None:
        return False, "off_band"
    if mode == "shadow":
        return True, "ok"
    spacing = MIN_SPACING
    if limits is not None and limits.get("source") == "controls":
        cap, spacing = limits["cap"], timedelta(minutes=limits["spacing_min"])
        if time_critical and limits.get("urgent"):   # issue #24: an urgent offer may use the whole day cap at Max
            cap = limits["day_cap"]
    if cap is not None and sent_in_band >= cap:
        return False, "cap_reached"
    if not (time_critical or last_sent_at is None or to_utc(now) - to_utc(last_sent_at) >= spacing):
        return False, "spacing"
    return True, "ok"


# ---------- R6: the Controls level is the single source of the nudge limits ----------

def _hard(n: dict) -> dict:
    from . import support_budget as _s
    return _s.clamp(n)


# R6 r2 (owner, 2026-12-05): while the Controls level governs, a share of the day's texts is kept for day-plan nudges
# and agreed check-ins. Tick offers (and hands reports) may use at most day cap - reserve, and so may every other
# counted kind except RESERVE_KINDS; the reserved brief / plan / digest slots (RESERVED, uncounted) are unchanged.
# Max: 16 a weekday -> 12 for ticks; 8 a weekend day -> 6 for ticks (what they leave: URGENT_SHARE). Every level: 25 %, rounded down
# (0 below a cap of 4). One constant; 0 turns it off. The legacy ramp fallback keeps no reserve.
RESERVE_SHARE = 0.25
RESERVE_KINDS = ("ping", "checkin", "conversation")    # day-plan nudges (kind ``ping``) + agreed check-ins


def reserve_for(cap) -> int:
    return int(cap * RESERVE_SHARE) if isinstance(cap, int) and cap >= 4 else 0


URGENT_SHARE = 3 / 16     # issue #24, Max only: 3 of 16 on a weekday, 1 of 8 on a weekend day


def urgent_for(cap, max_on) -> int:
    """How many of the day's ``cap`` texts only an urgent offer may use."""
    return int(cap * URGENT_SHARE) if max_on is True and isinstance(cap, int) else 0


def _reserve_now(conn, now: datetime, cap: int) -> int:
    """The reserve of ``cap`` while the Controls level governs (else 0; any doubt: 0, as before R6 r2)."""
    try:
        from . import controls
        eff, _ = controls.for_conn(conn, now)
    except Exception:  # noqa: BLE001
        return 0
    return reserve_for(cap) if controls_authoritative(eff) else 0


def _urgent_now(conn, now: datetime, cap: int) -> int:
    """:func:`urgent_for` while the Controls level governs (any doubt: 0)."""
    try:
        from . import controls
        eff, _ = controls.for_conn(conn, now)
    except Exception:  # noqa: BLE001
        return 0
    return urgent_for(cap, eff.max_on) if controls_authoritative(eff) else 0


def controls_authoritative(eff) -> bool:
    """True when valid Controls v4 settings are loaded and the level in force is a chosen one (not "Installed").
    Legacy v1-v3 files (frozen, byte-identical status; ``tests/test_controls_v4_sameness.py``) keep the ramp."""
    return bool(eff is not None and getattr(eff, "source_state", None) == "ok" and getattr(eff, "v4", False)
                and (eff.max_on or eff.nudges_level != "current"))


def limits_for(eff, now: datetime, band: Band | None, mode: str | None, ramp: str | None) -> dict:
    """The day / hour / gap numbers in force for pilot offers at ``now`` and where they come from (pure).

    ``source``: ``controls`` (the Controls level governs; offers counted over the whole local day), ``ramp`` (legacy
    fallback; offers counted per band) or ``shadow`` (uncapped). Every Controls number is clamped to the hard
    ceiling. R6 r2: under Controls ``cap`` is the tick offers' share (``day_cap`` - ``reserve``, :data:`RESERVE_SHARE`).
    """
    weekend = _weekend(now)
    day_key = "weekend" if weekend else "weekday"
    if controls_authoritative(eff):
        n = _hard(eff.nudges)
        r = reserve_for(n[day_key])     # R6 r2: kept for day-plan nudges and agreed check-ins, never for tick offers
        lim = {"source": "controls", "level": "max" if eff.max_on else eff.nudges_level, "scope": "day",
               "cap": n[day_key] - r, "day_cap": n[day_key], "reserve": r, "reserve_kinds": list(RESERVE_KINDS),
               "hour_cap": n["hour"], "spacing_min": n["gap_min"]}
        if eff.max_on:      # issue #24: part of what offers leave is for urgent offers only, the rest for the plan
            lim["urgent"] = urgent_for(n[day_key], True)
            lim["reserve"] = max(0, r - lim["urgent"])
    else:
        cap = None
        if mode in MODES and ramp in RAMPS:
            cap = cap_for(band, mode, ramp) if band is not None else 0
        lim = {"source": "shadow" if mode == "shadow" else "ramp", "level": "current", "scope": "band",
               "cap": cap, "hour_cap": GLOBAL["per_hour"], "spacing_min": int(MIN_SPACING.total_seconds() // 60),
               "ramp": ramp}
    lim.update(weekend=weekend, band=band.name if band is not None else None)
    return lim


def _scope(conn, now: datetime):
    """W2 zones: every local day / weekend / quiet test of the send boundary runs on the zone of the data dir owning
    ``conn`` (``controls.conn_zone_scope``), inside or outside a tick."""
    from . import controls
    return controls.conn_zone_scope(conn, now)


def offer_limits(conn, cfg: dict, band: Band | None, now: datetime) -> dict:
    with _scope(conn, now):
        return _offer_limits(conn, cfg, band, now)


def _offer_limits(conn, cfg: dict, band: Band | None, now: datetime) -> dict:
    """:func:`limits_for` for the data dir owning ``conn``; any controls problem = the legacy ramp (fail safe: the
    ramp numbers are never above the Controls ones' hard ceiling)."""
    eff = None
    try:
        from . import controls
        eff, _ = controls.for_conn(conn, now)
    except Exception:  # noqa: BLE001 — unreadable controls: the installed ramp
        eff = None
    return limits_for(eff, now, band, cfg.get("mode"), cfg.get("ramp"))


# ---------- S17: global send budget ----------

GLOBAL = {"weekday": 12, "weekend": 6, "per_hour": 3}
from . import support_budget as _sb  # noqa: E402  (S18 hard ceiling: the installed budget is asserted inside it)
assert GLOBAL["weekday"] <= _sb.HARD_CEILING["weekday"] and GLOBAL["weekend"] <= _sb.HARD_CEILING["weekend"]
assert GLOBAL["per_hour"] <= _sb.HARD_CEILING["per_hour"]
RESERVED = {"brief": 1, "plan": 1, "digest": 1}
CONFIRM_PER_HOUR = 10
HOUR = timedelta(minutes=60)


def _iso(dt: datetime) -> str:
    return to_utc(dt).isoformat(timespec="seconds")


def _weekend(now: datetime) -> bool:
    return to_local(now).weekday() >= 5


def global_used(conn, now: datetime) -> dict:
    with _scope(conn, now):
        return _global_used(conn, now)


def _global_used(conn, now: datetime) -> dict:
    today, day = store.on_day(now)
    counted = conn.execute(f"SELECT count(*) FROM send_ledger WHERE {today} AND counted = 1", day).fetchone()[0]
    hour = conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1 AND at > ? AND at <= ?",
                        (_iso(now - HOUR), _iso(now))).fetchone()[0]
    reserved = {r[0]: r[1] for r in conn.execute(
        f"SELECT kind, count(*) FROM send_ledger WHERE {today} AND counted = 0 AND kind != 'confirm' "
        "GROUP BY kind", day)}
    cap = GLOBAL["weekend"] if _weekend(now) else GLOBAL["weekday"]
    hour_cap = GLOBAL["per_hour"]
    from . import controls  # Controls v0.1: a saved nudges level may only lower these caps (never raise them)
    from . import support_budget as sb
    eff, _ = controls.for_conn(conn, now)
    boost = bool(eff is not None and eff.boost_active)
    if boost:  # S18: only an explicit, unexpired, previewed boost raises the budget, never past the hard ceiling
        n = sb.clamp(sb.NUDGES)
        cap = min(n["weekend"] if _weekend(now) else n["weekday"],
                  sb.HARD_CEILING["weekend"] if _weekend(now) else sb.HARD_CEILING["weekday"])
        hour_cap = min(n["hour"], sb.HARD_CEILING["per_hour"])
    elif eff is not None and eff.nudges_level != "current":  # current = exactly the installed GLOBAL budget
        cap = min(cap, eff.nudges["weekend"] if _weekend(now) else eff.nudges["weekday"])
        hour_cap = min(hour_cap, eff.nudges["hour"])
    support = {k: 0 for k in sb.SUPPORT_KINDS}
    for k, n_ in conn.execute(f"SELECT kind, count(*) FROM send_ledger WHERE {today} AND counted = 1 AND kind IN "
                              "(?,?,?) GROUP BY kind", (*day, *sb.SUPPORT_KINDS)):
        support[k] = n_
    return {"counted_today": counted, "counted_hour": hour, "reserved_today": reserved, "day_cap": cap,
            "hour_cap": hour_cap, "support": support, "boost": boost}


def _support_block(conn, now: datetime, kind: str, reply_at) -> str | None:
    """S18 sub-limits for the support kinds (all levels): quiet hours, HOLD, reset 2/day >= 3 h apart, checkin 4/day,
    conversation only <= 20 min after the user's bound reply and 3/h, 8/day. Checked inside the claim transaction."""
    from . import controls, followups
    from . import support_budget as sb
    data = controls._data_of(conn)     # S18 repair r1: + the user's configured Day Driver quiet hours (union)
    if sb.in_support_quiet(now, None if data is None else followups.owner_quiet(data)):
        return "quiet"
    if controls.held_for_conn(conn, now):
        return "held"
    lim = sb.KIND_LIMITS[kind]
    today, day = store.on_day(now)
    if kind == "conversation":
        if not isinstance(reply_at, datetime) or reply_at.tzinfo is None:
            return "conversation_window"
        age = to_utc(now) - to_utc(reply_at)
        if age < timedelta(0) or age > timedelta(minutes=lim["window_min"]):
            return "conversation_window"
    n_day = conn.execute(f"SELECT count(*) FROM send_ledger WHERE {today} AND kind = ? AND counted = 1",
                         (*day, kind)).fetchone()[0]
    if n_day >= lim["day"]:
        return f"{kind}_day_cap"
    if "hour" in lim:
        n_hour = conn.execute("SELECT count(*) FROM send_ledger WHERE kind = ? AND counted = 1 AND at > ? AND at <= ?",
                              (kind, _iso(now - HOUR), _iso(now))).fetchone()[0]
        if n_hour >= lim["hour"]:
            return f"{kind}_hour_cap"
    if "min_gap_min" in lim:
        row = conn.execute("SELECT max(at) FROM send_ledger WHERE kind = ? AND counted = 1", (kind,)).fetchone()
        if row and row[0] and to_utc(now) - to_utc(datetime.fromisoformat(row[0])) < timedelta(
                minutes=lim["min_gap_min"]):
            return f"{kind}_gap"
    return None


def release_unsent(conn, *, surface: str, ref, now: datetime) -> bool:
    """R6 r2: give back the budget slot of a text KNOWN not to have been sent (``sender.HELD_WORK``): delete the latest
    ledger row of that surface + ref today. ``False`` when there is none (nothing to give back)."""
    if ref is None:
        return False
    with _scope(conn, now):
        day = to_local(now).date().isoformat()
    row = conn.execute("SELECT max(id) FROM send_ledger WHERE local_date = ? AND surface = ? AND ref = ?",
                       (day, str(surface)[:24], str(ref)[:64])).fetchone()
    if not row or row[0] is None:
        return False
    conn.execute("DELETE FROM send_ledger WHERE id = ?", (row[0],))
    return True


def offers_spent(conn, now: datetime, urgent: bool = False) -> bool:
    """Issue #24: at Max, has today used up every text an offer (an urgent one: the whole day cap) may take? Read
    only."""
    with _scope(conn, now):
        used = _global_used(conn, now)
        cap = used["day_cap"]
        kept = _urgent_now(conn, now, cap)
        return bool(kept) and used["counted_today"] >= cap - (0 if urgent else
                                                             max(kept, _reserve_now(conn, now, cap)))


def global_claim(conn, now: datetime, *, surface: str, kind: str, ref=None, channel: str | None = None,
                 reply_at: datetime | None = None, urgent: bool = False) -> str | None:
    """Check the global budget and record the send in the same write transaction. ``None`` = allowed (a ledger row
    now exists); otherwise the refusal reason (``global_day_cap`` | ``global_hour_cap`` | ``confirm_cap`` | ...).

    S18: ``channel`` (``telegram`` | ``imessage``; ``None`` = the installed Telegram path) never changes the budget:
    every channel claims from this one ledger. Support kinds (``reset`` / ``checkin`` / ``conversation``) are always
    counted, add their sub-limits (:func:`_support_block`), and ``conversation`` needs the user's bound ``reply_at``.
    ``urgent`` (issue #24): the code's own time-critical measure of a stored offer; at Max it may use the whole day cap."""
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    with _scope(conn, now):
        return _global_claim(conn, now, surface=surface, kind=kind, ref=ref, channel=channel, reply_at=reply_at,
                             urgent=urgent)


def _global_claim(conn, now: datetime, *, surface: str, kind: str, ref, channel, reply_at,
                  urgent: bool = False) -> str | None:
    from . import support_budget as sb
    if channel is not None and channel not in sb.CHANNELS:
        return "unknown_channel"
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        day = to_local(now).date().isoformat()
        counted = 1
        from . import controls  # Controls v0.1: DND / busy meeting / transition reminders, every surface but confirm
        blocked = controls.send_block(conn, now, surface=surface, kind=kind)
        if not blocked and kind in sb.SUPPORT_KINDS:
            blocked = _support_block(conn, now, kind, reply_at)
        if blocked:
            if own:
                conn.execute("ROLLBACK")
            return blocked
        if kind == "confirm":
            n = conn.execute("SELECT count(*) FROM send_ledger WHERE kind = 'confirm' AND at > ? AND at <= ?",
                             (_iso(now - HOUR), _iso(now))).fetchone()[0]
            if n >= CONFIRM_PER_HOUR:
                if own:
                    conn.execute("ROLLBACK")
                return "confirm_cap"
            counted = 0
        else:
            if kind in RESERVED:
                today, params = store.on_day(now)
                used = conn.execute(f"SELECT count(*) FROM send_ledger WHERE {today} AND kind = ? AND "
                                    "counted = 0", (*params, kind)).fetchone()[0]
                if used < RESERVED[kind]:
                    counted = 0
            if counted:
                u = global_used(conn, now)
                kept = _urgent_now(conn, now, u["day_cap"])
                cap = u["day_cap"] - (0 if urgent and kept else kept if kind in RESERVE_KINDS else
                                      max(kept, _reserve_now(conn, now, u["day_cap"])))
                why = ("global_day_cap" if u["counted_today"] >= cap else
                       "global_hour_cap" if u["counted_hour"] >= u["hour_cap"] else
                       controls.gap_block(conn, now, kind=kind))
                if why:
                    if own:
                        conn.execute("ROLLBACK")
                    return why
        conn.execute("INSERT INTO send_ledger(at, local_date, surface, kind, counted, ref) VALUES (?,?,?,?,?,?)",
                     (_iso(now), day, str(surface)[:24], str(kind)[:24], counted,
                      None if ref is None else str(ref)[:64]))
        if own:
            conn.execute("COMMIT")
        return None
    except Exception:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
