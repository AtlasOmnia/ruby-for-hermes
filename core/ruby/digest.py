"""Shadow digest (spec §9.3): the daily review of what Ruby *would* have sent, on Ruby's own bot.

Each would-send shadow offer or question since the last 24 h becomes its own message::

    [shadow] [H7] weekday 09:00 · trigger due_today · Your library card renewal is due today.

plus a small sample (≤ 3) of model-silent and gate-silent ticks as code-built one-line summaries (counts and wake
reasons only, never record content)::

    [shadow] silent sample · weekday 10:30 · model silent · woke on time_bucket · 14 records

Rules (code):
- Shadow mode only, never under HOLD. The scheduled run fires once per local day at ``digest.json`` ``time``
  (default 21:00; must lie inside the 19:00–23:00 evening band); ``rubyctl digest`` runs it on demand.
- Every message passes the S4 lane validator first: offer text against the tick's saved snapshot (item + records;
  a missing snapshot falls back to the offer's lane), summaries and the overflow line with no records. A model
  ``trigger`` is shown only if it is a short plain label, validates, and the item is not pointer-only (WORK /
  local-only); otherwise the code wake reason is shown.
- Volume cap: ≤ ``max_messages`` (default and hard maximum 15) per local day across all runs. Silent samples are
  reserved first; when offers overflow, the last offer slot becomes ``[shadow] +N more would-send items not shown``.
- Claim before send: the ``digest_items`` row is committed as ``send_claimed`` before the HTTP call (no row, no
  send); then ``confirmed`` with the Telegram message id (reactions label it) or ``unconfirmed`` (never retried).
  Items are never re-posted.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta
from pathlib import Path

from . import paths, sender, store, validate
from .schedule import to_local, to_utc
from . import hours as _h

FILE_NAME = "digest.json"
SCHEMA = "ruby-digest/v1"
HARD_MAX_MESSAGES = 15
MAX_SAMPLES = 3
BAND_START, BAND_END = _h.DIGEST_BAND
DEFAULTS = {"schema": SCHEMA, "time": _h.DIGEST_TIME, "max_messages": HARD_MAX_MESSAGES, "silent_samples": MAX_SAMPLES,
            "capture_snapshots": True, "lookback_h": 24}
SENT_STATES = ("send_claimed", "confirmed", "unconfirmed")
_TRIGGER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ -]{0,39}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class ConfigError(ValueError):
    pass


def parse_config(doc: dict) -> dict:
    if not isinstance(doc, dict) or doc.get("schema", SCHEMA) != SCHEMA:
        raise ConfigError(f"digest.json must be an object with schema {SCHEMA}")
    unknown = set(doc) - set(DEFAULTS)
    if unknown:
        raise ConfigError(f"digest.json unknown keys: {sorted(unknown)}")
    cfg = {**DEFAULTS, **doc}
    m = _TIME_RE.match(str(cfg["time"]))
    if not m or not (BAND_START <= time(int(m[1]), int(m[2])) < BAND_END):
        raise ConfigError("digest time must be HH:MM inside 19:00-23:00")
    for key, lo, hi in (("max_messages", 1, HARD_MAX_MESSAGES), ("silent_samples", 0, MAX_SAMPLES),
                        ("lookback_h", 1, 48)):
        v = cfg[key]
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ConfigError(f"digest {key} must be an integer in {lo}..{hi}")
    if not isinstance(cfg["capture_snapshots"], bool):
        raise ConfigError("digest capture_snapshots must be true or false")
    return cfg


def load_config(data: Path) -> dict:
    path = Path(data) / FILE_NAME
    if not path.exists():
        return dict(DEFAULTS)
    try:
        doc = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"digest.json unreadable: {type(exc).__name__}") from exc
    return parse_config(doc)


def _digest_time(cfg: dict) -> time:
    h, m = str(cfg["time"]).split(":")
    return time(int(h), int(m))


def due(conn, now: datetime, cfg: dict) -> bool:
    """Scheduled digest: local time within [time, 23:00) and no scheduled run yet today (the user's zone). Never due
    while the stored v4 settings are invalid (safety4: no New York evening in place of the user's)."""
    from . import controls
    if controls.settings_fail_closed(conn, now):
        return False
    with controls.conn_zone_scope(conn, now):
        return _due(conn, now, cfg)


def _due(conn, now: datetime, cfg: dict) -> bool:
    local = to_local(now)
    if not (_digest_time(cfg) <= local.time() < BAND_END):
        return False
    return conn.execute("SELECT 1 FROM digest_runs WHERE local_date = ? AND trigger = 'scheduled'",
                        (local.date().isoformat(),)).fetchone() is None


def _hhmm(iso_text: str) -> str:
    return to_local(datetime.fromisoformat(iso_text)).strftime("%H:%M")


def _sent_today(conn, now: datetime) -> int:
    lo, hi = store.counted_day(conn, now)
    marks = ",".join("?" * len(SENT_STATES))
    return conn.execute(f"SELECT count(*) FROM digest_items WHERE state IN ({marks}) AND created_at >= ? "
                        "AND created_at < ?", (*SENT_STATES, store.iso(lo), store.iso(hi))).fetchone()[0]


def _spread(rows: list, k: int) -> list:
    if k <= 0 or not rows:
        return []
    if len(rows) <= k:
        return list(rows)
    if k == 1:
        return [rows[len(rows) // 2]]
    idx = sorted({round(i * (len(rows) - 1) / (k - 1)) for i in range(k)})
    return [rows[i] for i in idx]


def _silent_candidates(conn, since: str, k: int) -> list:
    rows = conn.execute(
        "SELECT t.tick_id, t.started_at, t.band, t.decision, t.gate_reason, t.coverage FROM ticks t "
        "WHERE t.decision IN ('model_silent','gated_silent') AND t.started_at >= ? AND NOT EXISTS "
        "(SELECT 1 FROM digest_items d WHERE d.tick_id = t.tick_id AND d.offer_id IS NULL) ORDER BY t.started_at, t.id",
        (since,)).fetchall()
    model = [r for r in rows if r["decision"] == "model_silent"]
    gated = [r for r in rows if r["decision"] == "gated_silent"]
    take_model = min(len(model), max(k - min(len(gated), k // 2), (k + 1) // 2))
    picked = _spread(model, take_model) + _spread(gated, k - take_model)
    return sorted(picked, key=lambda r: r["started_at"])[:k]


def _record_total(coverage) -> int | None:
    try:
        cov = json.loads(coverage) if isinstance(coverage, str) else coverage
        return int(cov.get("total")) if isinstance(cov, dict) and cov.get("total") is not None else None
    except (TypeError, ValueError):
        return None


def silent_line(row) -> str:
    kind = "model silent" if row["decision"] == "model_silent" else "gate silent"
    reasons = [r for r in str(row["gate_reason"] or "").split(",") if r]
    why = ("woke on " + " + ".join(reasons[:3])) if reasons else "no change since last judgment"
    total = _record_total(row["coverage"])
    parts = ["[shadow] silent sample", f"{row['band'] or '-'} {_hhmm(row['started_at'])}", kind, why]
    if total is not None:
        parts.append(f"{total} records")
    return " · ".join(parts)


def _offer_context(conn, offer) -> tuple[dict, list]:
    snap = store.get_snapshot(conn, offer["tick_id"])
    records = [r for r in (snap["records"] if snap else []) if r.get("withheld") is not True]   # #38: as rendered
    item = next((r for r in records if r.get("ref") == offer["item_ref"]), None) or {"lane": offer["lane"]}
    return item, records


def _trigger_label(conn, offer, item: dict, records: list) -> str:
    trig = (offer["trigger"] or "").strip()
    if trig and _TRIGGER_RE.match(trig) and not validate.pointer_only(item) \
            and validate.validate(trig, kind="offer", item=item, records=records).ok:
        return trig
    row = conn.execute("SELECT gate_reason FROM ticks WHERE tick_id = ?", (offer["tick_id"],)).fetchone() \
        if offer["tick_id"] else None
    reasons = [r for r in str(row["gate_reason"] if row else "").split(",") if r]
    return reasons[0] if reasons else "-"


def offer_line(conn, offer, item: dict, records: list) -> str:
    parts = [f"[shadow] [{offer['tag']}] {offer['band'] or '-'} {_hhmm(offer['created_at'])}"]
    if offer["kind"] == "question":
        parts.append("question")
    parts.append(f"trigger {_trigger_label(conn, offer, item, records)}")
    parts.append(offer["text"])
    return " · ".join(parts)


def _ok_line(text: str) -> bool:
    return "\n" not in text and "\r" not in text and len(text) <= sender.MAX_TEXT


def compose(conn, now: datetime, cfg: dict, silent_samples: int | None = None, *, rhythm_only: bool = False,
            keep=None) -> dict:
    """-> {"items": [(kind, offer_id, tick_id, tag, text, rhythm_run_id)], "skipped_validator": n, "not_shown": n,
    "budget": n}. S15a: shadow Daily Rhythm runs are one line each (kind ``rhythm``), placed with the would-send
    offers; ``rhythm_only`` (Ruby in pilot) composes just those. S16b: shadow Day Driver plans add one line each
    (kind ``dayplan``) in both cases."""
    from . import rhythm
    since = store.iso(to_utc(now) - timedelta(hours=int(cfg["lookback_h"])))
    budget = max(0, int(cfg["max_messages"]) - _sent_today(conn, now))
    k = 0 if rhythm_only else int(cfg["silent_samples"] if silent_samples is None else silent_samples)
    skipped = 0
    offers = []
    rlines, rskipped = rhythm.digest_lines(conn, since)
    skipped += rskipped
    offers += [("rhythm", None, None, tag, line, rid) for rid, tag, line in rlines]
    from .dayplan import driver as dayplan_driver  # S16b: one shadow day-plan line per plan (6th field = plan pk)
    dlines, dskipped = dayplan_driver.digest_lines(conn, since)
    skipped += dskipped
    offers += [("dayplan", None, None, tag, line, pid) for pid, tag, line in dlines]
    for o in ([] if rhythm_only else conn.execute(
            "SELECT o.* FROM offers o WHERE o.shadow = 1 AND o.created_at >= ? AND NOT EXISTS "
            "(SELECT 1 FROM digest_items d WHERE d.offer_id = o.id) ORDER BY o.created_at, o.id", (since,)).fetchall()):
        item, records = _offer_context(conn, o)
        v = validate.validate(o["text"], kind=o["kind"], item=item, records=records)
        line = offer_line(conn, o, item, records)
        if not v.ok or not _ok_line(line):
            skipped += 1
            continue
        offers.append((o["kind"], o["id"], o["tick_id"], o["tag"], line, None))
    if keep is not None:   # #38: lines the digest's route may not carry are left out before the budget is shared
        offers = [o for o in offers if keep(o[0], o[1], o[5])]
    samples = []
    for row in _silent_candidates(conn, since, k) if k > 0 else []:
        line = silent_line(row)
        if not validate.validate(line, kind="offer", item=None, records=[]).ok or not _ok_line(line):
            skipped += 1
            continue
        samples.append((row["decision"], None, row["tick_id"], "silent", line, None))
    samples = samples[:min(len(samples), budget)]
    room = budget - len(samples)
    not_shown = 0
    if len(offers) > room:
        shown = max(0, room - 1)
        not_shown = len(offers) - shown
        offers = offers[:shown]
        if room >= 1:
            over = f"[shadow] +{not_shown} more would-send items not shown (digest cap {cfg['max_messages']})"
            if validate.validate(over, kind="offer", item=None, records=[]).ok:
                offers.append(("overflow", None, None, "overflow", over, None))
    return {"items": offers + samples, "skipped_validator": skipped, "not_shown": not_shown, "budget": budget}


def _work_line(conn, kind, offer_id, pk) -> bool:
    """R6 r2/r3, owner decision 3: iMessage only for this digest line? From stored provenance only, never the text.
    R6 r3 (review R2 finding 2): decided by what the model SAW, not only by the item a line is about --
    an offer line: its lane or any WORK-lane / local_only record or fact in its tick snapshot (``sender.offer_taint``);
    a rhythm line: any shown item's lane, or any WORK record / fact in the run's saved prompt snapshot (runs before
    ``rhythm-v2`` saved no facts: treated as WORK); a day-plan line: a WORK block that carries a title (as
    ``dayplan.driver._work_derived``; day-plan lines are code-built from titles and times, no model text). Unknown
    provenance (no row, no snapshot, an error) = WORK (fail closed). Summary / overflow lines are fixed texts."""
    try:
        if offer_id is not None:
            return sender.offer_taint(conn, offer_id)
        if kind == "rhythm" and pk is not None:
            row = conn.execute("SELECT run_id, items, prompt_version, clear_day FROM rhythm_runs WHERE id = ?",
                               (pk,)).fetchone()
            if row is None:
                return True
            items = json.loads(row["items"]) if row["items"] else []
            if any(isinstance(i, dict) and i.get("lane") == "work" for i in items):
                return True
            if row["clear_day"] and not items:
                return False                       # the fixed clear-day line: no model or record text
            if row["prompt_version"] in (None, "rhythm-v1"):
                return True                        # saved before the shown facts were kept: unknown
            snap = store.get_snapshot(conn, f"rhythm-{row['run_id']}")
            return snap is None or validate.work_tainted(snap.get("records") or [], snap.get("facts") or [])
        if kind == "dayplan" and pk is not None:    # as dayplan.driver._work_derived: a WORK block that carries a title
            return conn.execute("SELECT 1 FROM day_plans p JOIN day_blocks b ON b.plan_id = p.plan_id WHERE p.id = ? "
                                "AND b.lane = 'work' AND b.pointer_only = 0 LIMIT 1", (pk,)).fetchone() is not None
    except Exception:  # noqa: BLE001 — unknown provenance: treat as WORK (iMessage only)
        return True
    return False


def _local_line(conn, kind, offer_id, pk) -> bool:
    """#38: does this line derive from a ``local_only`` record or fact (kept on iMessage whatever the WORK setting)?
    From stored provenance only; an earlier message of unknown taint, no snapshot or an error = yes (fail closed).
    Day-plan lines are code-built from block titles, where a local-only block is a pointer."""
    try:
        if offer_id is not None:
            row = conn.execute("SELECT lane, tick_id FROM offers WHERE id = ?", (offer_id,)).fetchone()
            if row is None or not row["tick_id"]:
                return True
            for (state,) in conn.execute("SELECT state FROM offer_topics WHERE offer_id = ?", (offer_id,)):
                if json.loads(state or "{}").get("u"):
                    return True
            snap = store.get_snapshot(conn, row["tick_id"])
        elif kind == "rhythm" and pk is not None:
            row = conn.execute("SELECT run_id, items, clear_day FROM rhythm_runs WHERE id = ?", (pk,)).fetchone()
            if row is None:
                return True
            if row["clear_day"] and not (json.loads(row["items"]) if row["items"] else []):
                return False
            snap = store.get_snapshot(conn, f"rhythm-{row['run_id']}")
        else:
            return False
        if snap is None:
            return True
        return any(isinstance(x, dict) and x.get("local_only") and x.get("withheld") is not True   # #38: never shown
                   for x in list(snap.get("records") or []) + list(snap.get("facts") or []))
    except Exception:  # noqa: BLE001
        return True


def _claim(conn, kind, offer_id, tick_id, text, now: datetime, rhythm_run_id=None) -> int:
    """``rhythm_run_id`` is the compose item's 6th field: the rhythm run pk, or the day-plan pk for kind ``dayplan``."""
    nowiso = store.iso(now)
    day_plan_id = rhythm_run_id if kind == "dayplan" else None
    rhythm_run_id = None if kind == "dayplan" else rhythm_run_id
    return conn.execute(
        "INSERT INTO digest_items(local_date, kind, offer_id, tick_id, text, state, created_at, updated_at, "
        "rhythm_run_id, day_plan_id) VALUES (?,?,?,?,?,'send_claimed',?,?,?,?)",
        (to_local(now).date().isoformat(), kind, offer_id, tick_id, text, nowiso, nowiso, rhythm_run_id,
         day_plan_id)).lastrowid


def run(conn, data: Path, now: datetime, *, trigger: str, transport, creds=None, report=None, cfg: dict | None = None,
        silent_samples: int | None = None, timeout: float = sender.DEFAULT_TIMEOUT_S) -> dict:
    """Compose and post the digest. Returns counts only (never message text). Runs on the user's day shape zone."""
    if trigger not in ("scheduled", "manual"):
        raise ValueError("trigger must be scheduled|manual")
    data = Path(data)
    from . import controls
    from . import provider_runtime
    if provider_runtime.surface_reason(data, "digest"):   # #38: the one setting (Runtime.channel_reason)
        return {"outcome": "held", "posted": 0, "unconfirmed": 0, "skipped_validator": 0, "not_shown": 0}
    if controls.effective(data, now).fail_closed:     # safety4: invalid v4 settings -> nothing composed or posted
        return {"outcome": "settings_invalid", "posted": 0, "unconfirmed": 0, "skipped_validator": 0, "not_shown": 0}
    with controls.zone_scope(data, now):
        return _run(conn, data, now, trigger=trigger, transport=transport, creds=creds, report=report, cfg=cfg,
                    silent_samples=silent_samples, timeout=timeout)


def _run(conn, data: Path, now: datetime, *, trigger, transport, creds, report, cfg, silent_samples, timeout) -> dict:
    out = {"outcome": None, "posted": 0, "unconfirmed": 0, "skipped_validator": 0, "not_shown": 0}
    if paths.hold_path(data).exists():
        return {**out, "outcome": "held"}
    try:
        mode = paths.load_config(data)["mode"]
        cfg = cfg or load_config(data)
    except (paths.ConfigError, ConfigError):
        return {**out, "outcome": "config_invalid"}
    from . import work_channels
    carry = work_channels.carry(data, conn=conn, transport=transport) if creds is None else work_channels.Carry(
        legacy=True)   # an injected creds object is the caller's own channel (as before)

    def keep(kind, offer_id, pk) -> bool:
        if carry.legacy or not _work_line(conn, kind, offer_id, pk):
            return True
        return carry.work and not _local_line(conn, kind, offer_id, pk)
    keep = None if carry.legacy else keep
    if mode != "shadow":  # S15a: in pilot only shadow Daily Rhythm lines are reviewed here
        plan = compose(conn, now, cfg, silent_samples, rhythm_only=True, keep=keep)
        if not plan["items"]:
            return {**out, "outcome": "not_shadow"}
        report = report or sender.default_reporter(conn, now)
    else:
        report = report or sender.default_reporter(conn, now)
        sender.sweep(conn, now, report=report)
        plan = compose(conn, now, cfg, silent_samples, keep=keep)
    out.update(skipped_validator=plan["skipped_validator"], not_shown=plan["not_shown"])
    if plan["items"] and creds is None:
        try:
            creds = (work_channels.route_credentials(carry.route) if carry.only_route
                     else sender.load_credentials(paths.profile_home(data)))
        except sender.CredentialsError:
            report("digest", "no_credentials")
            out["outcome"] = "no_credentials"
            _record_run(conn, now, trigger, out)
            return out
    from . import caps
    reserved = None
    for kind, offer_id, tick_id, tag, text, rhythm_run_id in plan["items"]:
        # S17 global budget: the first digest run of the day is one reserved slot for all its lines; any later run
        # counts each line like any other text. R6 r3 (finding 6): each claim carries a ref, so a held line gives its
        # slot back (``caps.release_unsent``)
        claim_ref, own_claim = f"digest:{tag}", False
        if reserved is None:
            why = caps.global_claim(conn, now, surface="digest", kind="digest", ref=claim_ref)
            if why is None:
                own_claim = True
                row = conn.execute("SELECT counted FROM send_ledger ORDER BY id DESC LIMIT 1").fetchone()
                reserved = row is not None and row[0] == 0
        else:
            why = None if reserved else caps.global_claim(conn, now, surface="digest", kind="digest_item",
                                                          ref=claim_ref)
            own_claim = why is None and not reserved
        if why is not None:
            out["not_shown"] += 1
            continue
        try:
            iid = _claim(conn, kind, offer_id, tick_id, text, now, rhythm_run_id)
        except Exception:  # noqa: BLE001 — no durable claim, no send
            report(f"digest:{tag}", "claim_failed")
            continue
        work = _work_line(conn, kind, offer_id, rhythm_run_id)
        via = carry.via(work)     # #38: a WORK line on the route that may carry it (grant read again there)
        if via is not None:
            res = sender.send_on_route(via, text, transport, timeout, work=work, now=now, data=data,
                                       ref=f"digest:{iid}", conn=conn)
        else:
            res = sender.send_text(creds, text, transport, timeout, now=now, data=data, conn=conn,
                                   imessage_only=work)
        if res.state == "held":    # R6 r2, owner decision 3: a WORK line iMessage could not take -- known unsent: drop the
            conn.execute("DELETE FROM digest_items WHERE id = ?", (iid,))   # claim so a later digest may show it
            if own_claim:          # R6 r3 (finding 6): and give its budget slot back; when that was the run's reserved
                caps.release_unsent(conn, surface="digest", ref=claim_ref, now=now)   # slot, the next line claims
                if reserved:       # it again (a run whose every line is held uses no slot)
                    reserved = None
            out["not_shown"] += 1
            report(f"digest:{tag}", sender.HELD_WORK)
            continue
        state = "confirmed" if res.confirmed else "unconfirmed"
        conn.execute("UPDATE digest_items SET state = ?, state_reason = ?, chat_id = ?, message_id = ?, updated_at = ? "
                     "WHERE id = ?", (state, res.reason, res.chat_id or creds.chat_id, res.message_id, store.iso(now), iid))
        if res.confirmed:
            out["posted"] += 1
        else:
            out["unconfirmed"] += 1
            report(f"digest:{tag}", res.reason or "unknown")
    if out["posted"] or out["unconfirmed"]:
        out["outcome"] = "ok" if not out["unconfirmed"] else "partial"
    elif plan["budget"] == 0:
        out["outcome"] = "capped"
    else:
        out["outcome"] = "empty"
    _record_run(conn, now, trigger, out)
    return out


def _record_run(conn, now: datetime, trigger: str, out: dict) -> None:
    conn.execute("INSERT INTO digest_runs(local_date, trigger, started_at, finished_at, outcome, posted, unconfirmed, "
                 "skipped_validator, not_shown) VALUES (?,?,?,?,?,?,?,?,?)",
                 (to_local(now).date().isoformat(), trigger, store.iso(now), store.iso(now), out["outcome"],
                  out["posted"], out["unconfirmed"], out["skipped_validator"], out["not_shown"]))
