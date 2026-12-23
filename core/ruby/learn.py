"""The dream ``learn`` stage (S13, spec §16): turn the day's outcomes and missed needs into learned need-patterns.

Two phases, like ``connect``: :func:`collect` reads everything (and makes at most one local-model call) without
writing; the returned ``apply`` runs inside the stage transaction (``ruby.dream._run_stage``), so a crash rolls the
whole stage back and the next fire re-runs it. Every evidence row is keyed (``pattern_events`` is unique per pattern +
key), so learning the same day twice never double counts.

Inputs (counts only are logged; never text):

- **Outcomes** — the day's offers: 👍 -> ``useful``, 👎 / "too much" -> ``not_useful``, silence and 🤔 "tune" are skipped.
  Offers that used patterns (``offer_patterns``) feed those patterns; a useful offer
  that used none proposes a one-signal pattern derived from its record's *generic* features (tick snapshot).
- **Missed needs (live)** — things the user then did himself that matched open signals Ruby had:
  ``rescheduled``: >= ``bulk_min`` tasks of one list moved later between two snapshots of the day, none of which Ruby
  had offered on or moved through hands (S13.1: only records saying ``recurring: false``; recurring and
  recurrence-unknown records are skipped, and :func:`reaudit` removes false 0.13.0 evidence); ``asked_elsewhere``:
  a user message in another profile's session sharing
  >= ``ask_min_overlap`` distinctive words with a record Ruby already had (latest snapshot within ``ask_window_h``)
  that Ruby did not offer on. Message text is compared in memory only; only the record's generic features are kept.
- **Gym outcomes** (optional ``learn.gym_outcomes``: a ruby-gym ``outcomes.jsonl``) — train split only; any held-out /
  unlabelled row (or a scenario listed held-out in the sibling ``run.json``) refuses the whole file.
- **Local-model proposals** (optional, ``learn.model``) — the model sees only content-free summaries (need type,
  source kinds, generic features, outcome) and proposes generic patterns; each passes ``patterns.check_generic`` with the
  runtime deny list before it is stored as a ``candidate``. No router / offline -> the database work still runs.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

from . import local_chat, patterns, secrets, store, validate
from .schedule import to_utc

# A sweep or cleared reaction is absence of a rating, never a veto of another source.
# Upserts keep their original id, so use the rating time before the id tie-breaker.
RATING_SQL = """coalesce(
    (SELECT f.label FROM feedback f WHERE f.offer_id = o.id AND f.label != 'no_reaction'
     ORDER BY f.recorded_at DESC, f.id DESC LIMIT 1),
    (SELECT d.label FROM digest_items d WHERE d.offer_id = o.id AND d.label != 'no_reaction'))"""


def _json(text, default):
    try:
        v = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _t(text) -> datetime:
    return datetime.fromisoformat(str(text))


def _snap_record(conn, tick_id, ref):
    if not tick_id:
        return None
    row = conn.execute("SELECT records FROM tick_snapshots WHERE tick_id = ?", (tick_id,)).fetchone()
    for r in _json(row["records"], []) if row else []:
        if isinstance(r, dict) and r.get("ref") == ref:
            return r
    return None


def _latest_record(conn, ref, before: str):
    for row in conn.execute("SELECT records FROM tick_snapshots WHERE captured_at <= ? ORDER BY captured_at DESC "
                            "LIMIT 20", (before,)):
        for r in _json(row["records"], []):
            if isinstance(r, dict) and r.get("ref") == ref:
                return r
    return None


# ---------- outcomes ----------

def outcomes(conn, lo: str, hi: str, *, withdrawals=None) -> tuple[list, list]:
    """Explicit evidence and proposals for today's offers and older ones rated today."""
    evidence, proposals = [], []
    rows = conn.execute(
        f"""SELECT o.id, o.item_ref, o.tick_id, o.created_at, {RATING_SQL} AS label
            FROM offers o WHERE o.created_at < :hi AND (o.created_at >= :lo OR o.id IN (
                SELECT offer_id FROM feedback WHERE recorded_at >= :lo AND recorded_at < :hi
                UNION SELECT offer_id FROM digest_items WHERE labelled_at >= :lo AND labelled_at < :hi
            )) ORDER BY o.id""", {"lo": lo, "hi": hi}).fetchall()
    # A useful offer can have derived a pattern without an offer_patterns link.
    # Include that existing event on corrections, even after its snapshot expires.
    prior = {}
    keys = {f"offer:{r['id']}" for r in rows}
    if keys:
        for pid, key, old in conn.execute("SELECT pattern_id, evidence_key, label FROM pattern_events "
                                          "WHERE evidence_key LIKE 'offer:%'"):
            if key in keys:
                prior.setdefault(key, {})[pid] = old
    for r in rows:
        key = f"offer:{r['id']}"
        label = r["label"]
        previous = prior.get(key, {})
        if withdrawals is not None:
            withdrawals.extend((pid, key, old) for pid, old in previous.items() if old != label)
        if label not in ("useful", "not_useful"):
            continue
        pids = list(previous) or [x[0] for x in conn.execute(
            "SELECT pattern_id FROM offer_patterns WHERE offer_id = ?", (r["id"],))]
        if pids:
            evidence += [(pid, label, key) for pid in pids]
        elif label == "useful":
            rec = _snap_record(conn, r["tick_id"], r["item_ref"]) or _latest_record(conn, r["item_ref"],
                                                                                    r["created_at"])
            if rec is not None:
                proposals.append((patterns.derive_from_record(rec, _t(r["created_at"])), label, key))
    return evidence, proposals


# ---------- missed needs ----------

def _group(rec: dict) -> tuple[str, str]:
    return str(rec.get("lane")), str(rec.get("project") or rec.get("list") or "").casefold()


def _ruby_touched(conn, refs: set, since: str, until: str) -> bool:
    for (ref,) in conn.execute("SELECT item_ref FROM offers WHERE created_at >= ? AND created_at <= ?",
                               (since, until)):
        if ref in refs:
            return True
    for (plan,) in conn.execute("SELECT plan FROM proposals WHERE created_at >= ? AND created_at <= ?",
                                (since, until)):
        if any(ref in str(plan) for ref in refs):
            return True
    return False


def _known_non_recurring(rec: dict) -> bool:
    """S13.1 (F4): only a record that says ``recurring: false`` can show a reschedule. Completing a recurring task
    advances its due date, and WORK-lane Todoist records and Reminders carry no recurrence flag at all."""
    return rec.get("recurring") is False


def mine_reschedules(conn, lo: str, hi: str, bulk_min: int, *, known_recurrence_only: bool = True
                     ) -> list[tuple[dict, str]]:
    """Bulk reschedules the user did himself: >= ``bulk_min`` tasks of one list moved to a later due date between two
    snapshots, with the later snapshot inside [lo, hi), and none of them offered on / acted on by Ruby. Records whose
    recurrence is true or unknown are skipped (``known_recurrence_only=False`` reproduces 0.13.0 for :func:`reaudit`
    only; the dream never uses it)."""
    start = store.iso(_t(lo) - timedelta(hours=24))
    last: dict[str, dict] = {}
    moved: dict[tuple, dict] = {}
    for row in conn.execute("SELECT captured_at, records FROM tick_snapshots WHERE captured_at >= ? AND "
                            "captured_at < ? ORDER BY captured_at", (start, hi)):
        at = row["captured_at"]
        for r in _json(row["records"], []):
            if not isinstance(r, dict) or r.get("source") not in ("todoist", "reminders") or not r.get("ref"):
                continue
            prev = last.get(r["ref"])
            last[r["ref"]] = {**r, "_at": at}
            if prev is None or at < lo:
                continue
            if known_recurrence_only and not (_known_non_recurring(prev) and _known_non_recurring(r)):
                continue
            a, b = patterns._day(prev.get("due")), patterns._day(r.get("due"))
            if a and b and b > a:
                g = moved.setdefault(_group(prev), {"before": [], "refs": set(), "first": prev["_at"], "at": at})
                g["before"].append(prev)
                g["refs"].add(r["ref"])
                g["at"] = max(g["at"], at)
    out = []
    for (lane, project), g in sorted(moved.items()):
        if len(g["refs"]) < bulk_min:
            continue
        since = store.iso(_t(g["first"]) - timedelta(days=3))
        if _ruby_touched(conn, g["refs"], since, g["at"]):
            continue
        before = g["before"]
        overdue = sum(1 for r in before if r.get("overdue")) * 2 >= len(before)
        work = lane not in ("personal", "business") or any(r.get("local_only") or r.get("pointer_only") for r in before)
        src = before[0].get("source")
        where = {"overdue": True} if overdue else {"due_within_days": 7}
        sig = {"source": src, "where": where, "min_count": int(bulk_min)}
        if project and not work:
            sig["group_by"] = "project" if before[0].get("project") else "list"
        need = "overdue_pileup" if overdue else "deadline_risk"
        pat = {"signals": [sig], "need_type": need,
               "offer_shape": patterns.WORK_SHAPE if work else patterns.OFFER_SHAPES[need],
               "action_type": "todoist.reschedule" if src == "todoist" and not work
                              and not any(str(r.get("ref")).startswith("todoist_mcp:") for r in before) else None,
               "lane_scope": ["work"] if work else [lane]}
        day = lo[:10]
        key = "miss:resched:" + day + ":" + hashlib.sha256(f"{lane}|{project}".encode()).hexdigest()[:12]
        out.append((pat, key))
    return out


def mine_deferrals(conn, lo: str, hi: str, deferral_min: int) -> list[tuple[dict, str]]:
    """S14 (spec §17): an item that reached ``deferral_min`` deferrals (``item_history``, written by the ``observe``
    stage) with its latest deferral in [lo, hi), that Ruby had not offered on or moved through hands in the 3 days
    before -> one ``missed`` evidence (key per item, so it counts once) for the derived one-signal pattern. The
    pattern carries **no action**: moving the task again is not help."""
    out = []
    n = max(1, min(int(deferral_min), patterns.INT_FEATURES["deferrals_min"][1]))
    for r in conn.execute("SELECT ref, lane, last_deferred_at FROM item_history WHERE deferrals >= ? AND "
                          "last_deferred_at >= ? AND last_deferred_at < ? ORDER BY ref", (n, lo, hi)):
        since = store.iso(_t(r["last_deferred_at"]) - timedelta(days=3))
        if _ruby_touched(conn, {r["ref"]}, since, r["last_deferred_at"]):
            continue
        lane = r["lane"] if r["lane"] in ("personal", "business") else "personal"
        pat = {"signals": [{"source": "todoist", "where": {"deferrals_min": n}, "min_count": 1}],
               "need_type": "repeated_deferral", "offer_shape": patterns.OFFER_SHAPES["repeated_deferral"],
               "action_type": None, "lane_scope": [lane]}
        out.append((pat, "miss:deferral:" + hashlib.sha256(r["ref"].encode()).hexdigest()[:12]))
    return out


def _words(text) -> set[str]:
    return {w for w in validate.content_tokens(text) if len(w) >= 4 and not w.isdigit()}


TEXT_FIELDS = ("title", "subject", "payee", "text", "location")


def mine_asked(conn, lo: str, hi: str, messages: list, min_overlap: int, window_h: float) -> list[tuple[dict, str]]:
    """User messages in other profiles that asked about something Ruby already had in a recent snapshot and never
    offered on. Message text is only compared in memory."""
    out, seen = [], set()
    for m in messages or []:
        at = m.get("at")
        if isinstance(at, (int, float)):
            at = datetime.fromtimestamp(at).astimezone()
        if not isinstance(at, datetime):
            continue
        at_s = store.iso(at)
        if not (lo <= at_s < hi):
            continue
        words = _words(m.get("text"))
        if len(words) < min_overlap:
            continue
        snap = conn.execute("SELECT records FROM tick_snapshots WHERE captured_at <= ? AND captured_at >= ? "
                            "ORDER BY captured_at DESC LIMIT 1",
                            (at_s, store.iso(to_utc(at) - timedelta(hours=window_h)))).fetchone()
        best, best_n = None, 0
        for r in _json(snap["records"], []) if snap else []:
            if not isinstance(r, dict) or not r.get("ref"):
                continue
            rw = set().union(*(_words(r.get(k)) for k in TEXT_FIELDS if isinstance(r.get(k), str))) \
                if any(isinstance(r.get(k), str) for k in TEXT_FIELDS) else set()
            n = len(words & rw)
            if n >= min_overlap and n > best_n:
                best, best_n = r, n
        if best is None or best["ref"] in seen:
            continue
        since = store.iso(to_utc(at) - timedelta(hours=2 * window_h))
        if _ruby_touched(conn, {best["ref"]}, since, at_s):
            continue
        seen.add(best["ref"])
        key = f"miss:asked:{m.get('profile') or 'profile'}:{m.get('id') or hashlib.sha256(at_s.encode()).hexdigest()[:12]}"
        out.append((patterns.derive_from_record(best, at), key))
    return out


SESSION_ASKS = 500        # user messages read per store and window, oldest first
SESSION_TEXT_CHARS = 2000


def _store_asks(scanner, st: dict, cfg: dict, since: datetime, until: datetime) -> list[dict]:
    """The person's own user messages of one store in ``[since, until)``, read with the conversation scan's own rules
    (issue #32): ``scanner._rows`` selects (sources, Telegram/Discord DMs only, created sources, profile, Ruby and
    delegated sessions, restricted sessions, visible rows, repeated copies) and ``scanner._select`` keeps (Ruby's asks,
    cron prompts, notices, quotes, speaker labels), page by page above the last row read, until ``SESSION_ASKS`` are
    kept or the window is read. Only the scan's character caps differ: one message keeps ``SESSION_TEXT_CHARS``.
    The read starts a second early and the window is checked exactly on each row's own time. Raises on a read error."""
    path = Path(st["path"])
    if not path.is_file() or scanner._idle_wal(path):
        return []
    lo, hi = since.timestamp(), until.timestamp()
    caps = {**cfg["caps"], "max_messages_per_store": SESSION_ASKS, "user_chars": SESSION_TEXT_CHARS,
            "batch_chars": SESSION_TEXT_CHARS, "session_chars": 1 << 62, "store_chars": 1 << 62}
    window = {**cfg, "lookback_days": (until - since + timedelta(seconds=1)) / timedelta(days=1),
              "min_age_minutes": 0, "caps": caps}
    out: list[dict] = []
    watermark = None
    conn = scanner.connect_ro(path, cfg["busy_timeout_ms"])
    try:
        if not (scanner.REQUIRED_SESSION_COLS <= scanner._columns(conn, "sessions")
                and scanner.REQUIRED_MESSAGE_COLS <= scanner._columns(conn, "messages")):
            return []
        while len(out) < SESSION_ASKS:
            rows = scanner._rows(conn, st, watermark, until, window)
            kept = scanner._select(st, rows, window, None)
            at = {r["id"]: float(r["timestamp"]) for r in rows}
            out += [{"profile": st.get("profile"), "id": m["msg_id"], "at": at[m["msg_id"]], "text": m["text"]}
                    for m in kept["messages"] if m["role"] == "user" and lo <= at[m["msg_id"]] < hi]
            if len(rows) <= SESSION_ASKS or kept["high_water"] is None or kept["high_water"] <= (watermark or 0):
                break
            watermark = kept["high_water"]
    finally:
        conn.close()
    return out[:SESSION_ASKS]


def default_sessions(data: Path):
    """Read-only user messages from the scan's configured session stores (``scan.json``), or nothing. A message is
    the person's own only when the conversation scan would read it as theirs (:func:`_store_asks`)."""
    from . import scanner

    def fn(since: datetime, until: datetime) -> list[dict]:
        try:
            cfg = scanner.load(data)
        except Exception:  # noqa: BLE001
            return []
        if not cfg:
            return []
        out = []
        for st in cfg["stores"]:
            try:
                out += _store_asks(scanner, st, cfg, since, until)
            except Exception:  # noqa: BLE001 — a store that cannot be read gives nothing, never an error
                continue
        return out
    return fn


# ---------- the stage ----------

def may_leave(p: dict) -> bool:
    """May this pattern be shown to a Hermes route? Not when any part of it is about WORK, or its free words hold
    what Ruby recognises as a secret."""
    return bool(p["lane_scope"]) and "work" not in p["lane_scope"] and p["need_type"] != "work_pointer" and \
        all((s.get("where") or {}).get("lane") != "work" for s in p["signals"]) and \
        not any(secrets.contains(p[k]) for k in ("need_type", "offer_shape"))


def route_reason(res) -> str:
    """Why a Hermes request gave no answer (codes only): ``refused:<code>`` was never sent or never used."""
    return res.error if str(res.error).startswith("refused:") else f"router:{res.outcome}:{res.error}"[:80]


def message_budget(router, chars: int) -> int:
    """``chars``, within the longest message the openai-local client sends: it refuses a longer one whole."""
    return min(chars, local_chat.MAX_MESSAGE_CHARS) if getattr(router, "local", False) else chars


def reply_shape(router, key: str, schema: dict) -> str:
    """The answer's shape in words, for a client whose server may not enforce the schema: openai-local sends it but
    the server can ignore it, hermes does not send it. Empty for llama.cpp, whose prompt stays as it was."""
    if not getattr(router, "local", False) and getattr(router, "hermes", None) is None:
        return ""
    return f' The reply is one JSON object whose only top-level key is "{key}", matching this JSON schema: ' + \
        json.dumps(schema)


def collect(conn, night: str, cfg: dict, now: datetime, ctx: dict, lo: str, hi: str, data: Path) -> dict:
    """Reads + at most one router call here; ``apply`` writes. G1: with ``ctx["model_only"]`` (a later fire retrying a
    model call that could not reach the model) the same read-only summary is rebuilt for the prompt, but ``apply``
    stores only the model's proposals; the evidence / mined / gym writes of the first run are not repeated, and the
    first run's counts (``ctx["prev_counts"]``) are kept with the ``model`` part replaced."""
    model_only = bool(ctx.get("model_only"))
    k = cfg["learn"]
    withdrawals = []
    evidence, proposals = outcomes(conn, lo, hi, withdrawals=withdrawals)
    resched = mine_reschedules(conn, lo, hi, int(k["bulk_min"]))
    jcfg = ctx.get("jcfg") or {}
    deferred = mine_deferrals(conn, lo, hi, int(jcfg.get("deferral_min", 3)))
    sessions_fn = ctx.get("sessions_fn") or default_sessions(data)
    try:
        messages = sessions_fn(_t(lo), _t(hi))
    except Exception:  # noqa: BLE001 — a session-store problem never fails the stage
        messages = []
    asked = mine_asked(conn, lo, hi, messages, int(k["ask_min_overlap"]), float(k["ask_window_h"]))
    gym_rows, gym_refused = [], None
    if k.get("gym_outcomes"):
        try:
            gym_rows = patterns.read_gym_outcomes(Path(k["gym_outcomes"]))
        except patterns.HeldOut:
            gym_refused = "heldout"
        except (OSError, patterns.PackError):
            gym_refused = "unreadable"
    counts = {"evidence": dict.fromkeys(patterns.LABELS, 0), "missed": {"rescheduled": len(resched),
                                                                         "asked_elsewhere": len(asked),
                                                                         "deferral": len(deferred)},
              "proposed": 0, "rejected": {}, "gym": {"rows": len(gym_rows), "refused": gym_refused},
              "model": {},
              # S14.5: rejected ``deny_term`` proposals (mined and model) per deny source category — counts only
              "deny_term_by_source": dict.fromkeys(patterns.DENY_SOURCES, 0)}
    if model_only:
        counts = {**json.loads(json.dumps(ctx.get("prev_counts") or counts)), "model": {}}
        counts.setdefault("deny_term_by_source", dict.fromkeys(patterns.DENY_SOURCES, 0))
        counts.pop("retry", None)
        counts.pop("regate", None)
    seen = [(p, label) for pid, label, _ in evidence if (p := patterns.get(conn, pid))]
    seen += [(p, label) for p, label, _ in proposals]
    seen += [(p, "missed") for p, _ in resched + asked + deferred]
    known = None
    hosted = ctx.get("hosted")   # the purpose of an allowed Hermes route, which must never see a WORK pattern
    if hosted:
        active = patterns.active(conn)
        before = len(seen) + len(active)
        seen, known = [x for x in seen if may_leave(x[0])], [p for p in active if may_leave(p)]
        counts["model"]["work_excluded"] = before - len(seen) - len(known)
    summary = [patterns.summary_line(p, label) for p, label in seen]
    model_props, tokens = [], None
    router = ctx.get("router")
    if not k["model"] or int(k["max_proposals"]) <= 0:
        counts["model"]["skipped"] = "disabled"
    elif ctx.get("router_error"):
        counts["model"]["skipped"] = ctx["router_error"]
    elif router is None:
        counts["model"]["skipped"] = "no_router"
    elif not summary:   # nothing to ask: never pending a model retry
        counts["model"]["skipped"] = "no_inputs"
    elif ctx.get("gate") in ("offline", "model_missing"):
        counts["model"]["skipped"] = ctx["gate"]
    else:
        budget = message_budget(router, max(1000, int(cfg["stages"]["learn"]["tokens"]) * 3))
        body = {"observations": summary[:60],
                "known": [{"need_type": p["need_type"], "when": patterns.describe_signals(p["signals"])}
                          for p in (patterns.active(conn) if known is None else known)[:20]]}
        text = json.dumps(body, sort_keys=True)
        while len(text) > budget and body["observations"]:
            body["observations"].pop()
            text = json.dumps(body, sort_keys=True)
        schema = patterns.propose_schema()
        route = {"purpose": hosted, "restricted": not all(may_leave(p) for p in [x[0] for x in seen] + known)} \
            if hosted else {}
        res = router.complete([{"role": "system", "content": patterns.PROPOSE_SYSTEM
                                + reply_shape(router, "patterns", schema)},
                               {"role": "user", "content": text}], schema,
                              schema_name="ruby_learn", deadline_s=max(0.0, float(ctx["deadline_s"]())),
                              transport_retries=1, **route)  # S14.3: one re-send after a pre-response transport error
        tokens = (res.tokens_in or 0) + (res.tokens_out or 0)
        counts["model"].update(outcome=res.outcome, model=res.model, latency_ms=res.latency_ms)
        if hosted and res.outcome not in ("ok", "invalid_output"):
            counts["model"]["error"] = route_reason(res)
        if getattr(res, "endpoint", None):   # R7: which local chain entry answered (router.json ``fallbacks``)
            counts["model"]["endpoint"] = res.endpoint
        if getattr(res, "attempts", None):   # R7: every chain entry tried / passed over (labels, outcomes, codes)
            counts["model"]["attempts"] = res.attempts
        if res.outcome == "ok" and isinstance(res.data, dict):
            model_props = [p for p in res.data.get("patterns", []) if isinstance(p, dict)][: int(k["max_proposals"])]
    counts["model"].update(proposed=len(model_props), stored=0, duplicates=0, rejected={})

    def apply() -> dict:
        deny = patterns.deny_terms(data, conn, now)
        ev = counts["evidence"]

        def reject(bucket: dict, code: str, sources=()) -> None:
            bucket[code] = bucket.get(code, 0) + 1
            by = counts["deny_term_by_source"]
            for src in sources:
                if src in by:
                    by[src] += 1

        # Replace, rather than accumulate, a corrected offer's keyed evidence.
        for pid, key, old in ([] if model_only else withdrawals):
            if old not in ("useful", "not_useful", "ignored"):
                continue
            removed = conn.execute("DELETE FROM pattern_events WHERE pattern_id = ? AND evidence_key = ? AND label = ?",
                                   (pid, key, old))
            if removed.rowcount:
                conn.execute(f"UPDATE patterns SET {old} = max(0, {old} - 1) WHERE id = ?", (pid,))
                if old == "useful":
                    conn.execute("UPDATE patterns SET status = 'candidate' WHERE id = ? AND status = 'active' "
                                 "AND useful + missed < ?", (pid, patterns.MIN_POSITIVE))
                patterns._recompute(conn, pid, now)
        for pid, label, key in ([] if model_only else evidence):
            if patterns.add_evidence(conn, pid, label, key, now):
                ev[label] += 1
        for pat, label, key in ([] if model_only else
                                proposals + [(p, "missed", key) for p, key in resched + asked + deferred]):
            try:
                existed = patterns.get(conn, patterns.pattern_id(pat)) is not None
                pid = patterns.propose(conn, pat, origin="live", now=now, deny=deny)
            except patterns.NotGeneric as exc:
                reject(counts["rejected"], exc.code, exc.sources)
                continue
            counts["proposed"] += 0 if existed else 1
            if patterns.add_evidence(conn, pid, label, key, now):
                ev[label] += 1
        if gym_rows and not model_only:
            g = patterns.learn_gym_rows(conn, gym_rows, now)
            counts["gym"].update(evidence=g["evidence"], proposed=g["proposed"])
        m = counts["model"]
        for p in model_props:
            try:
                existed = patterns.get(conn, patterns.pattern_id(p)) is not None if \
                    patterns.check_generic({k2: p.get(k2) for k2 in patterns.PATTERN_KEYS})[0] else False
                patterns.propose(conn, p, origin="live", now=now, deny=deny)
            except patterns.NotGeneric as exc:
                reject(m["rejected"], exc.code, exc.sources)
                continue
            except (KeyError, TypeError, ValueError):
                reject(m["rejected"], "schema")
                continue
            m["duplicates" if existed else "stored"] += 1
        counts["patterns"] = {s: conn.execute("SELECT count(*) FROM patterns WHERE status = ?", (s,)).fetchone()[0]
                              for s in patterns.STATUSES}
        return {}

    return {"status": "done", "counts": counts, "tokens": tokens, "apply": apply}


# ---------- reaudit (S13.1, F4) ----------

RESCHED_PREFIX = "miss:resched:"


def reaudit(conn, now: datetime, *, bulk_min: int, apply: bool = False) -> dict:
    """Find ``missed`` evidence that 0.13.0 recorded from recurring / recurrence-unknown records and (``apply``) remove
    it. Generic and evidence-based: a reschedule miss key (``miss:resched:<day>:<group>``) is **false** when the 0.13.0
    miner still produces exactly that (pattern, key) from the retained tick snapshots of that day and the current miner
    does not; **kept** when the current miner produces it; **unverifiable** otherwise (the day's snapshots are past
    ``store.SNAPSHOT_RETENTION_DAYS`` or gone) — never removed. Applying deletes the false ``pattern_events`` rows,
    decrements ``missed`` and recomputes confidence / status (an ``active`` pattern left with fewer than
    ``patterns.MIN_POSITIVE`` positives returns to ``candidate``; retired stays retired). Forward-only and
    idempotent: a second run finds nothing. The caller owns the transaction."""
    from .dream import _day  # local import: dream imports this module

    rows = conn.execute("SELECT id, pattern_id, evidence_key FROM pattern_events WHERE label = 'missed' AND "
                        "evidence_key LIKE ? ORDER BY id", (RESCHED_PREFIX + "%",)).fetchall()
    retained = to_utc(now) - timedelta(days=store.SNAPSHOT_RETENTION_DAYS)
    verdicts: dict[str, tuple[set, set] | None] = {}
    false_rows, kept, unverifiable = [], 0, 0
    for r in rows:
        day = r["evidence_key"][len(RESCHED_PREFIX):len(RESCHED_PREFIX) + 10]
        if day not in verdicts:
            try:
                lo, hi = _day(day)
            except ValueError:
                verdicts[day] = None
            else:
                start = to_utc(_t(lo)) - timedelta(hours=24)
                has = conn.execute("SELECT 1 FROM tick_snapshots WHERE captured_at >= ? AND captured_at < ? LIMIT 1",
                                   (lo, hi)).fetchone()
                if start < retained or has is None:
                    verdicts[day] = None
                else:
                    def ids(found):
                        return {(patterns.pattern_id(p), k) for p, k in found}
                    verdicts[day] = (ids(mine_reschedules(conn, lo, hi, bulk_min, known_recurrence_only=False)),
                                     ids(mine_reschedules(conn, lo, hi, bulk_min)))
        v = verdicts[day]
        pair = (r["pattern_id"], r["evidence_key"])
        if v is not None and pair in v[1]:
            kept += 1
        elif v is not None and pair in v[0]:
            false_rows.append(r)
        else:
            unverifiable += 1
    per: dict[str, int] = {}
    for r in false_rows:
        per[r["pattern_id"]] = per.get(r["pattern_id"], 0) + 1
    if apply:
        for r in false_rows:
            conn.execute("DELETE FROM pattern_events WHERE id = ?", (r["id"],))
        for pid, n in per.items():
            conn.execute("UPDATE patterns SET missed = max(0, missed - ?) WHERE id = ?", (n, pid))
            row = patterns.get(conn, pid)
            if row is None:
                continue
            if row["status"] == "active" and row["useful"] + row["missed"] < patterns.MIN_POSITIVE:
                conn.execute("UPDATE patterns SET status = 'candidate' WHERE id = ?", (pid,))
            patterns._recompute(conn, pid, now)
    return {"checked": len(rows), "false": len(false_rows), "kept": kept, "unverifiable": unverifiable,
            "patterns": dict(sorted(per.items())), "applied": bool(apply)}
