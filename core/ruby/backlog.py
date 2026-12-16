"""S18 Max support FR03-FR06: backlog / capacity assessment and ONE consolidated reset/help conversation.

Assessment (:func:`assess`, pure). Evidence is Todoist task data from a source that reported OK in this tick:

- overdue (``overdue`` flag or a due date before today), due today, repeatedly deferred (``item_history.deferrals``
  >= :data:`TRIGGER` ``deferrals``) and capacity (demand minutes vs free minutes left in the work day, after busy
  calendar events);
- one task = one ref: a Ruby calendar block (calendar ``Ruby``) is never a second task and never busy time; its
  duration is only the task's estimate;
- a failed Todoist collection proves nothing: the assessment is ``unknown`` (no trigger, no unfinished claim);
- a block whose end has passed is not evidence of unfinished work: only the task source is;
- WORK-lane / ``local_only`` tasks are counted (``protected_n``) and never named.

Reset (:func:`maybe_reset`, one per local day, kind ``reset``): when the trigger is met with a fresh, successful
Todoist read, the calendar known and not busy, after the morning plan, and before :data:`RESET_UNTIL`. It offers
numbered choices: ``1`` = exact frozen ``ruby.reschedule`` options (move the most urgent task's Ruby block earlier
today; re-date low-urgency date-only tasks to tomorrow; never past a deadline, never a task twice), ``2`` = a fixed
3-step starting checklist (supported help, no invented capability), ``3`` = leave it. Without an exact option ``1``
becomes the checklist and ``2`` a follow-up in about two hours.

Reply (:func:`on_reply`): only a threaded reply to the reset's own confirmed message, from the authenticated user,
once, before expiry, not under HOLD, not before / after a STOP. Choice ``1`` re-checks every precondition against the
last successful observation (``check_current``) and prepares one exact grant per request (``issuer.prepare``;
frozen ``params_sha256``) before anything is published. The confirmation never claims an outcome; :func:`observe` reads the executor
responses and the read-back on later ticks (``reschedule.verify``) and the agreed check-back reports the verdict.

behavior-r1: the whole reply is ONE ``BEGIN IMMEDIATE`` transaction: claim, precondition re-check, every request
built, Ruby's own daily action budget (``proposals`` / ``actions.BUDGETS``, the same budget as acting and the Day
Driver; Todoist re-dates are recorded there as ``kind = 'reset'`` proposals) admitted for the WHOLE choice, then
all grant rows. Any refusal or failure rolls everything back (no partial grant). Confirmations carry no task title and pass the unchanged validator. A check-back is promised only
when Max support (the user's Controls boost) will still be on to keep it.

behavior-r2 (crash safety): the reply transaction writes NO file. The complete grant and request documents
(deterministic request ids) are the transactional outbox in ``support_resets.requests``; :func:`publish_pending`
writes grant file then request file only after COMMIT, idempotently, on the reply, on a replayed reply and on every
non-held pilot tick, so a hard exit at any point leaves either nothing an executor can see (rolled back) or a
committed choice that is published exactly once. A STOP at / after the reply or an expired grant voids an unpublished
request (``failed``), and partial external execution is reported as partial. A batch is not remotely atomic: what an
executor already did stays done and is reported, never "rolled back".
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import store
from .schedule import current_zone, to_local, to_utc
from . import hours as _h

DEFAULT_EST_MIN = 30
TRIGGER = {"overdue": 2, "deferrals": 3, "ratio": 1.5, "min_demand": 120}
DAY_END = _h.RESET_DAY_END
RESET_FROM, RESET_UNTIL = _h.RESET_WINDOW
PLAN_LEAD = timedelta(minutes=30)          # the morning plan gets its own answer first
MAX_DATE_OPTIONS = 2
CHECKBACK_LATER = timedelta(hours=2)
RUBY_CALENDAR = "Ruby"
CHOICES = ("1", "2", "3")


def _dt(v) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo is not None else d.replace(tzinfo=current_zone())


def _protected(r: dict) -> bool:
    return r.get("lane") == "work" or bool(r.get("local_only")) or bool(r.get("pointer_only"))


def _deadline(r: dict) -> tuple[str, str | None]:
    from . import reschedule
    try:
        return reschedule.deadline_of(r)
    except reschedule.ProposalError:
        return "unknown", None


def busy_spans(records: list) -> list:
    """Busy timed events on every calendar except Ruby's own (Ruby blocks are tasks, not busy time)."""
    out = []
    for r in records:
        if not isinstance(r, dict) or r.get("source") != "calendar" or not r.get("busy") or r.get("all_day"):
            continue
        if r.get("calendar") == RUBY_CALENDAR:
            continue
        s, e = _dt(r.get("start")), _dt(r.get("end"))
        if s and e and e > s:
            out.append((s, e))
    return out


def _free_minutes(now: datetime, busy: list) -> int:
    loc = to_local(now)
    start = max(loc, datetime.combine(loc.date(), RESET_FROM, tzinfo=current_zone()))
    end = datetime.combine(loc.date(), DAY_END, tzinfo=current_zone())
    if end <= start:
        return 0
    spans = sorted((max(to_utc(s), to_utc(start)), min(to_utc(e), to_utc(end))) for s, e in busy)
    used, cur = 0.0, None
    for s, e in spans:
        if e <= s:
            continue
        if cur is None or s > cur[1]:
            if cur:
                used += (cur[1] - cur[0]).total_seconds()
            cur = [s, e]
        else:
            cur[1] = max(cur[1], e)
    if cur:
        used += (cur[1] - cur[0]).total_seconds()
    return max(0, int(((to_utc(end) - to_utc(start)).total_seconds() - used) // 60))


def assess(records: list, coverage: list, *, now: datetime, deferrals: dict | None = None, blocks=(),
           est: dict | None = None) -> dict:
    """Deterministic, text-free backlog / capacity assessment (see the module doc)."""
    deferrals = deferrals or {}
    ok = {c.get("source") for c in coverage or [] if isinstance(c, dict) and c.get("ok")}
    base = {"state": "unknown", "reason": None, "trigger": False, "reasons": [], "overdue": 0, "due_today": 0,
            "deferred": [], "demand_min": None, "free_min": None, "ratio": None, "protected_n": 0, "tasks": [],
            "unknown_refs": []}
    if "todoist" not in ok:
        base.update(reason="todoist_unavailable",
                    unknown_refs=sorted({b.get("ref") for b in blocks if isinstance(b, dict) and b.get("ref")}))
        return base
    today = to_local(now).date().isoformat()
    minutes: dict = {}
    for b in blocks:
        if isinstance(b, dict) and b.get("ref") and b.get("state") in (None, "planned"):
            s, e = _dt(b.get("start")), _dt(b.get("end"))
            if s and e and e > s:
                minutes[b["ref"]] = minutes.get(b["ref"], 0) + int((e - s).total_seconds() // 60)
    tasks: dict = {}
    for r in records or []:
        if not isinstance(r, dict) or r.get("source") != "todoist" or not isinstance(r.get("ref"), str):
            continue
        due = r.get("due")[:10] if isinstance(r.get("due"), str) else None
        overdue = bool(r.get("overdue")) or (due is not None and due < today)
        if not (overdue or due == today) or r["ref"] in tasks:
            continue
        state, dl = _deadline(r)
        tasks[r["ref"]] = {"ref": r["ref"], "lane": r.get("lane"), "protected": _protected(r), "overdue": overdue,
                           "due": due, "deadline_state": state, "deadline": dl,
                           "deferrals": int(deferrals.get(r["ref"], 0) or 0),
                           "est": minutes.get(r["ref"]) or int((est or {}).get(r["ref"]) or DEFAULT_EST_MIN)}
    rows = sorted(tasks.values(), key=urgency)
    busy = busy_spans(records) if "calendar" in ok else None
    free = None if busy is None else _free_minutes(now, busy)
    demand = sum(t["est"] for t in rows)
    ratio = None if free is None else (round(demand / free, 2) if free > 0 else (99.0 if demand else 0.0))
    reasons = []
    n_over = sum(1 for t in rows if t["overdue"])
    deferred = [t["ref"] for t in rows if t["deferrals"] >= TRIGGER["deferrals"]]
    if n_over >= TRIGGER["overdue"]:
        reasons.append("overdue")
    if deferred:
        reasons.append("deferred")
    if ratio is not None and ratio >= TRIGGER["ratio"] and demand >= TRIGGER["min_demand"]:
        reasons.append("capacity")
    base.update(state="ok", trigger=bool(reasons), reasons=reasons, overdue=n_over,
                due_today=sum(1 for t in rows if t["due"] == today and not t["overdue"]), deferred=deferred,
                demand_min=demand, free_min=free, ratio=ratio, protected_n=sum(1 for t in rows if t["protected"]),
                tasks=rows, calendar_ok=busy is not None)
    return base


def urgency(t: dict) -> tuple:
    """Most urgent first: a known deadline soonest, most deferrals, overdue, earliest due."""
    return (t["deadline"] if t.get("deadline_state") == "date" and t.get("deadline") else "9999-12-31",
            -int(t.get("deferrals") or 0), not t.get("overdue"), t.get("due") or "9999-12-31", t["ref"])


def focus(assessment: dict) -> dict | None:
    return next((t for t in assessment.get("tasks") or [] if not t["protected"]), None)


# ---------- rendering ----------

def _hours(minutes: int) -> str:
    h = round(minutes / 60 * 2) / 2
    return f"{h:g}h"


def _span(o) -> str:
    from .followups import fmt
    b = o.params["blocks"][0]
    return f"{fmt(_dt(b['start']))}-{fmt(_dt(b['end']))}"


def _weekday(day: str) -> str:
    return date.fromisoformat(day).strftime("%a")


def headline(a: dict) -> str:
    # protected_n spans BOTH buckets; bind each pointer-only count to its own category.
    over_p = sum(1 for t in a["tasks"] if t["protected"] and t["overdue"])
    due_p = a["protected_n"] - over_p
    def protected(n):
        return f" ({n} of them protected work item{'s' if n != 1 else ''})" if n else ""
    parts = [f"{a['overdue']} overdue" + protected(over_p),
             f"{a['due_today']} due today" + protected(due_p)]
    if a["deferred"]:
        parts.append(f"{len(a['deferred'])} put off {TRIGGER['deferrals']}+ times")
    text = "Today looks like more than fits: " + ", ".join(parts)
    if a.get("ratio") is not None and a["free_min"] is not None:
        text += f", about {_hours(a['demand_min'])} of to-dos for {_hours(a['free_min'])} free"
    return text + "."


def describe(o, titles: dict, *, first_for_focus: bool) -> str:
    title = titles.get(o.ref) or "a to-do"
    if o.kind == "calendar_block":
        dl = o.precondition.get("deadline")
        note = f" (deadline {_weekday(dl)})" if dl else ""
        return f"move {title}{note} to {_span(o)} today"
    return f"move {title} to tomorrow in Todoist"


def reset_text(a: dict, options: list, titles: dict, focus_ref: str | None, *, degrade: bool = False) -> str:
    if degrade:
        titles = {k: "a to-do" for k in titles}
    head = headline(a)
    named = {o.ref for o in options}
    ftitle = titles.get(focus_ref) or "a to-do"
    if options:
        one = "; ".join(describe(o, titles, first_for_focus=True) for o in options)
        two = "a 3-step start on that one" if focus_ref in named else f"a 3-step start on {ftitle}"
        body = f" 1) {one}. 2) {two} instead. 3) Leave today as is."
    else:
        body = (f" 1) A 3-step start on {ftitle}. 2) A follow-up from me in about 2 hours. "
                f"3) Leave today as is.")
    return head + body + " Reply 1, 2 or 3."


# ---------- runtime: options, send, observe ----------

def _today_blocks(conn, now: datetime) -> list:
    plan = conn.execute("SELECT * FROM day_plans WHERE local_date = ? AND outcome = 'planned' ORDER BY id DESC "
                        "LIMIT 1", (to_local(now).date().isoformat(),)).fetchone()
    if plan is None:
        return []
    return conn.execute("SELECT * FROM day_blocks WHERE plan_id = ? ORDER BY start", (plan["plan_id"],)).fetchall()


def block_dict(b) -> dict:
    """The ``ruby.reschedule`` block projection of a ``day_blocks`` row (``on`` = planned and on the calendar)."""
    return {"block_id": b["block_id"], "ref": b["ref"], "start": b["start"], "end": b["end"], "lane": b["lane"],
            "state": "on" if b["state"] == "planned" and b["cal"] == "on" else "off"}


def build_options(a: dict, records: list, blocks: list, *, now: datetime, calendar_id,
                  promised=frozenset()) -> tuple[list, list]:
    """-> (options, refusals). Exact, frozen, deadline-safe; one task at most once. A task the user already gave
    a time for today (an open commitment / follow-up: ``promised``) is never offered for tomorrow."""
    from . import reschedule
    recs = {r.get("ref"): r for r in records if isinstance(r, dict) and r.get("source") == "todoist"}
    options, refusals = [], []
    f = focus(a)
    planned = {b["ref"] for b in blocks if b["state"] == "planned"}
    if f is not None and calendar_id:
        b = next((x for x in blocks if x["ref"] == f["ref"] and x["state"] == "planned" and x["cal"] == "on"), None)
        if b is not None:
            busy = busy_spans(records) + [(_dt(x["start"]), _dt(x["end"])) for x in blocks
                                          if x["state"] == "planned" and x["block_id"] != b["block_id"]]
            o = reschedule.propose_block_move(block_dict(b), recs.get(f["ref"]), now=now, calendar_id=calendar_id,
                                              busy=busy, timezone_name=current_zone().key)
            if isinstance(o, reschedule.Option) and _dt(o.params["blocks"][0]["start"]) < _dt(b["start"]):
                options.append(o)
            else:
                refusals.append({"ref": f["ref"], "code": getattr(o, "code", "not_earlier")})
    tomorrow = to_local(now).date() + timedelta(days=1)
    for t in reversed(a.get("tasks") or []):            # least urgent first
        if len(options) >= 1 + MAX_DATE_OPTIONS or t["protected"] or (f and t["ref"] == f["ref"]):
            continue
        if t["ref"] in planned or t["deferrals"] >= TRIGGER["deferrals"] or t["ref"] in promised:
            continue
        o = reschedule.propose_todoist_date(recs.get(t["ref"]) or {}, tomorrow, now=now, timezone_name=current_zone().key)
        if isinstance(o, reschedule.Option):
            options.append(o)
        else:
            refusals.append({"ref": t["ref"], "code": o.code})
    if options:
        bundle = reschedule.bundle(options)
        if not isinstance(bundle, dict):
            return [], refusals + [{"ref": getattr(bundle, "ref", None), "code": bundle.code}]
    return options, refusals


def _promised(conn) -> set:
    """Refs with an open promise: a live open commitment or a follow-up still to be sent / answered."""
    refs = {r["item_ref"] for r in conn.execute("SELECT item_ref FROM commitments WHERE shadow = 0 AND state = 'open' "
                                                "AND item_ref IS NOT NULL")}
    refs |= {r["ref"] for r in conn.execute("SELECT ref FROM followups WHERE ref IS NOT NULL AND state IN "
                                            "('agreed','deferred','sent','reminded','blocked')")}
    return refs


def _deferrals(conn) -> dict:
    return {r["ref"]: r["deferrals"] for r in conn.execute("SELECT ref, deferrals FROM item_history")}


def _plan_gate(conn, now: datetime) -> str | None:
    """The morning plan goes first: no reset before the plan message has had ``PLAN_LEAD`` to be answered."""
    row = conn.execute("SELECT min(at) FROM day_events WHERE local_date = ? AND ping_kind = 'plan_offer' AND "
                       "outcome IN ('sent','unconfirmed','send_claimed')",
                       (to_local(now).date().isoformat(),)).fetchone()
    if row and row[0] and to_utc(now) - to_utc(_dt(row[0])) < PLAN_LEAD:
        return "plan_first"
    return None


def _one_thing(conn, now: datetime) -> str | None:
    """Ruby Controls "one thing at a time": no reset while another unsolicited counted text went out within the
    controls window (agreed check-ins / conversation replies do not count as unsolicited)."""
    from . import controls, followups
    ft = followups._follow(conn, now)
    if not ft.get("one_thing"):
        return None
    since = store.iso(to_utc(now) - controls.one_thing_window(ft))
    row = conn.execute("SELECT 1 FROM send_ledger WHERE counted = 1 AND at >= ? AND kind NOT IN ('checkin', "
                       "'conversation') LIMIT 1", (since,)).fetchone()
    return "controls_one_thing" if row else None


def maybe_reset(conn, *, data, cfg, dcfg: dict | None, snap: dict, now: datetime, transport, label: str) -> dict:
    """At most one consolidated reset per local day (see the module doc). -> {outcome, reason}."""
    from . import followups, support_budget as sb, google_brief
    if google_brief.covers_calendar(data):
        return {"outcome": "none", "reason": "private_calendar"}
    day = to_local(now).date().isoformat()
    if conn.execute("SELECT 1 FROM support_resets WHERE local_date = ? AND state IN ('send_claimed','sent',"
                    "'unconfirmed','answered','expired') LIMIT 1", (day,)).fetchone():
        return {"outcome": "none", "reason": "already_today"}
    loc = to_local(now).time()
    if not (RESET_FROM <= loc < RESET_UNTIL):
        return {"outcome": "none", "reason": "window"}
    records = [r for r in snap.get("records") or [] if isinstance(r, dict)]
    blocks = _today_blocks(conn, now)
    a = assess(records, snap.get("coverage"), now=now, deferrals=_deferrals(conn),
               blocks=[dict(b) for b in blocks])
    if a["state"] != "ok":
        return {"outcome": "none", "reason": a["reason"]}           # never a claim from a failed source
    if not a["trigger"]:
        return {"outcome": "none", "reason": "no_trigger"}
    why = None
    if not a.get("calendar_ok"):
        why = "busy_unknown"
    elif any(to_utc(s) <= to_utc(now) < to_utc(e) for s, e in busy_spans(records)):
        why = "busy"
    elif sb.in_support_quiet(now, followups.owner_quiet(data)):   # S18 repair r1: + owner quiet (union)
        why = "quiet"
    else:
        why = _plan_gate(conn, now) or _one_thing(conn, now)
    if why:
        followups.event(conn, now, "reset", None, why)
        return {"outcome": "deferred", "reason": why}
    options, refusals = build_options(a, records, blocks, now=now, calendar_id=(dcfg or {}).get("calendar_id"),
                                      promised=_promised(conn))
    f = focus(a)
    recs = {r.get("ref"): r for r in records if r.get("source") == "todoist"}
    titles = {ref: recs[ref].get("title") for ref in ({o.ref for o in options} | ({f["ref"]} if f else set()))
              if ref in recs and not _protected(recs[ref]) and recs[ref].get("title")}
    item = recs.get(f["ref"]) if f else None
    sent, used_degrade = None, False
    for degrade in (False, True):
        used_degrade = degrade
        text = reset_text(a, options, titles, f["ref"] if f else None, degrade=degrade)
        sent = followups.send_support(conn, data=data, cfg=cfg, transport=transport, text=text, kind="reset",
                                      ref=f"reset:{day}", now=now, item=item, records=records, label=label)
        if sent["outcome"] != "refused" or sent["reason"] != "validator":
            break
    from . import reschedule
    expires = min([_dt(o.expires_at) for o in options] or [to_utc(now) + CHECKBACK_LATER])
    summary = {k: a[k] for k in ("reasons", "overdue", "due_today", "deferred", "demand_min", "free_min", "ratio",
                                 "protected_n")}
    summary["refusals"] = refusals
    observed = {o.ref: recs.get(o.ref) for o in options}
    row = {"local_date": day, "created_at": store.iso(now), "assessment": json.dumps(summary, sort_keys=True),
           "options": json.dumps([o.to_json() for o in options], sort_keys=True),
           "choice_sha": reschedule.bundle(options)["choice_sha256"] if options else None,
           "focus_ref": f["ref"] if f else None, "focus_lane": f["lane"] if f else None,
           "focus_title": titles.get(f["ref"]) if f and not used_degrade else None, "expires_at": store.iso(expires),
           "observed": json.dumps({"ok": True, "records": observed}, sort_keys=True), "observed_at": store.iso(now)}
    if sent["outcome"] in ("sent", "unconfirmed"):
        row.update(state=sent["outcome"], chat_id=sent.get("chat_id"), message_id=sent.get("message_id"),
                   sent_at=store.iso(now))
        cols = list(row)
        conn.execute(f"INSERT INTO support_resets({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     list(row.values()))
        if sent["outcome"] == "unconfirmed":
            followups.event(conn, now, "reset", None, "send_unconfirmed")
        return {"outcome": sent["outcome"], "reason": sent.get("reason")}
    followups.event(conn, now, "reset", None, sent["reason"] or sent["outcome"])
    return {"outcome": "deferred", "reason": sent["reason"]}


def observe(conn, *, data, snap: dict, now: datetime) -> dict:
    """Every tick: refresh the precondition observation of today's open reset, then read executor responses and
    the read-back for requested options (``reschedule.verify``). A failed block move is put back in ``day_blocks``."""
    from . import acting, reschedule
    from .dayplan import calq
    from .hands import queue as hqueue
    records = [r for r in snap.get("records") or [] if isinstance(r, dict)]
    ok = {c.get("source") for c in snap.get("coverage") or [] if isinstance(c, dict) and c.get("ok")}
    counts = {"verified": 0, "failed": 0, "pending": 0}
    day = to_local(now).date().isoformat()
    for r in conn.execute("SELECT * FROM support_resets WHERE local_date = ? AND state IN ('sent','answered')",
                          (day,)).fetchall():
        opts = json.loads(r["options"] or "[]")
        if r["state"] == "sent":
            recs = {x.get("ref"): x for x in records if x.get("source") == "todoist"}
            conn.execute("UPDATE support_resets SET observed = ?, observed_at = ? WHERE id = ?",
                         (json.dumps({"ok": "todoist" in ok, "records": {o["ref"]: recs.get(o["ref"]) for o in opts}},
                                     sort_keys=True), store.iso(now), r["id"]))
            continue
        reqs = json.loads(r["requests"] or "{}")
        outs = json.loads(r["outcomes"] or "{}")
        changed = False
        for doc in opts:
            oid = doc["option_id"]
            req = reqs.get(oid)
            if not req or outs.get(oid, {}).get("status") in ("verified", "failed"):
                continue
            try:
                o = reschedule.load_option(doc)
            except reschedule.ProposalError:
                outs[oid] = {"status": "failed", "code": "tampered"}
                changed = True
                continue
            if o.kind == "calendar_block":
                resp = calq.read_response(Path(data), req["request_id"])
                b = o.params["blocks"][0]
                rb = next((x for x in records if x.get("source") == "calendar" and x.get("calendar") == RUBY_CALENDAR
                           and _dt(x.get("start")) and _dt(x.get("end"))
                           and to_utc(_dt(x["start"])) == to_utc(_dt(b["start"]))
                           and to_utc(_dt(x["end"])) == to_utc(_dt(b["end"]))), None)
                readback = None if rb is None else {"block_id": b["block_id"], "state": "on", "start": rb["start"],
                                                    "end": rb["end"]}
                v = reschedule.verify(o, request=req["doc"], response=resp, readback=readback,
                                      readback_ok="calendar" in ok)
            else:
                root = acting.queue_root(Path(data))
                resp = hqueue.read_response(root, req["request_id"]) if root.is_dir() else None
                rb = next((x for x in records if x.get("source") == "todoist" and x.get("ref") == o.ref), None)
                v = reschedule.verify(o, request=req["doc"], response=resp, readback=rb, readback_ok="todoist" in ok)
            if outs.get(oid) != {"status": v.status, "code": v.code}:
                outs[oid] = {"status": v.status, "code": v.code}
                changed = True
            counts[v.status if v.status in counts else "pending"] += 1
            if v.status == "failed" and o.kind == "calendar_block":     # nothing moved: the plan keeps the old slot
                pre = o.precondition
                conn.execute("UPDATE day_blocks SET start = ?, end = ?, updated_at = ? WHERE block_id = ? AND start = ?",
                             (store.iso(_dt(pre["block_start"])), store.iso(_dt(pre["block_end"])), store.iso(now),
                              pre["block_id"], store.iso(_dt(b["start"]))))
        if changed:
            conn.execute("UPDATE support_resets SET outcomes = ? WHERE id = ?",
                         (json.dumps(outs, sort_keys=True), r["id"]))
    return counts


def publish_pending(conn, *, data, now: datetime, reset_id=None) -> dict:
    """behavior-r2 outbox publisher: for every COMMITTED, not yet published reset request write the grant file, then
    the request file, then mark it published (autocommit). Idempotent: grant presence (unused / used / voided) and
    ``enqueue``'s request-id check make a crashed or replayed publication write each file at most once under the
    same ids. A request whose consent is void (a STOP at or after the reply) or whose grant has expired is never
    published; it is recorded ``failed`` (``stopped`` / ``grant_expired``) so the check-back reports it honestly.
    HOLD: nothing is published while Ruby is held (the next non-held tick does it, the grant permitting)."""
    from . import acting, issuer, paths, phone
    from .dayplan import calq
    from .hands import authority, queue as hqueue
    data = Path(data)
    counts = {"published": 0, "voided": 0, "pending": 0}
    sql = "SELECT id, replied_at, requests, outcomes FROM support_resets WHERE state = 'answered' AND requests IS NOT NULL"
    rows = conn.execute(sql + (" AND id = ?" if reset_id is not None else ""),
                        (reset_id,) if reset_id is not None else ()).fetchall()
    held = paths.hold_path(data).exists()
    for r in rows:
        reqs = json.loads(r["requests"] or "{}")
        outs = json.loads(r["outcomes"] or "{}")
        for oid in sorted(reqs):
            rq = reqs[oid]
            if not isinstance(rq, dict) or not rq.get("grant") or rq.get("published") or rq.get("voided"):
                continue                     # pre-r2 rows (published inside their transaction) carry no grant
            code = None
            if phone.before_stop(data, r["replied_at"]):
                code = "stopped"
            elif to_utc(now) >= to_utc(authority.parse_ts(rq["grant"]["expires_at"])):
                code = "grant_expired"
            if code is None and held:
                counts["pending"] += 1
                continue
            if code is not None:
                rq["voided"] = code
                outs[oid] = {"status": "failed", "code": code}
                conn.execute("UPDATE proposals SET status = 'failed', code = ?, updated_at = ? WHERE request_id = ? "
                             "AND status = 'requested'", (code, store.iso(now), rq["request_id"]))
                counts["voided"] += 1
            else:
                root = calq.queue_root(data) if rq["queue"] == "calendar" else acting.queue_root(data)
                try:
                    issuer.publish(root, rq["grant"])          # the grant first: never a request without it
                    hqueue.enqueue(root, rq["doc"])
                except (issuer.IssueError, hqueue.QueueUnavailable, OSError, ValueError):
                    counts["pending"] += 1
                    from . import followups
                    followups.event(conn, now, "reset", r["id"], "publish_pending")
                    continue
                rq["published"] = True
                counts["published"] += 1
            conn.execute("UPDATE support_resets SET requests = ?, outcomes = ? WHERE id = ?",
                         (json.dumps(reqs, sort_keys=True), json.dumps(outs, sort_keys=True), r["id"]))
    return counts


def outcome_line(conn, reset_id: int) -> str | None:
    """The verified outcome of the reset's requests, for the check-back (never claims more than was read back)."""
    r = conn.execute("SELECT options, requests, outcomes FROM support_resets WHERE id = ?", (reset_id,)).fetchone()
    if r is None or not r["requests"]:
        return None
    reqs, outs = json.loads(r["requests"] or "{}"), json.loads(r["outcomes"] or "{}")
    n = len(reqs)
    good = sum(1 for k in reqs if outs.get(k, {}).get("status") == "verified")
    bad = sum(1 for k in reqs if outs.get(k, {}).get("status") == "failed")
    if good == n:
        return f"the {'change' if n == 1 else f'{n} changes'} you picked went through (read back)."
    if bad and good:      # behavior-r2: partial external execution is stated as partial, never as rolled back
        return (f"{good} of the {n} changes you picked went through (read back); {bad} did not go through and "
                f"{'is' if bad == 1 else 'are'} unchanged.")
    if bad:
        return f"{bad} of the {n} changes did not go through, so {'it is' if bad == 1 else 'they are'} unchanged."
    return f"the {'change' if n == 1 else 'changes'} you picked {'is' if n == 1 else 'are'} not confirmed yet."


# ---------- the reply ----------

CONFIRM = {
    "already": "That reset was already answered; nothing new was requested.",
    "expired": "Those options have expired, so nothing was changed. That was today's reset; you can still move "
               "things yourself.",
    "held": "Ruby is on hold, so nothing was changed.",
    "stopped": "Ruby was stopped since then, so nothing was changed.",
    "off": "Max support is not on any more, so nothing was changed.",
    "changed": "Things changed since I offered that ({code}), so nothing was requested.",
    "blocked": "I couldn't request that ({code}); nothing was changed.",
    "leave": "OK, leaving today as is.",
    "requested": "OK, I requested it. I'll report what actually went through.",
}
CHECKLIST = "A 3-step start: 1) gather what it needs, 2) work on it for just 10 minutes, 3) write down the next step."


class _Abort(Exception):
    """Admission / grant preparation failed: the whole reply transaction is rolled back (no grant row, no outbox
    entry, no budget; no file was ever written inside it)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _agree_checkback(conn, r, *, now: datetime, after: datetime, data: Path) -> str:
    """Agree the check-back only for a tick the real scheduler would send it (``followups.promise_tick``: quiet incl.
    the user's hours, busy, one per tick, sub-cap, day / hour caps, Max still on); -> the promise sentence."""
    from . import followups
    when = followups.promise_tick(conn, data, now, after)
    if when is None:
        return followups.no_promise(conn, data, now, after)[1]
    followups.agree(conn, kind="reset", reset_id=r["id"], ref=r["focus_ref"], lane=r["focus_lane"],
                    title=r["focus_title"], due_at=when, now=now)
    return f"I'll check back around {followups.fmt(when)}."


def _safe(text: str, fallback: str, records: list) -> str:
    """S18 behavior-r1: every reset confirmation passes the unchanged output validator (it carries no task title by
    construction); if it ever did not, a fixed, title-free fallback is used."""
    from . import validate
    for cand in (text, fallback):
        if validate.validate(cand, kind="offer", item={"lane": "personal", "source": "support"},
                             records=records).ok:
            return cand
    return CONFIRM["requested"]


def on_reply(conn, *, chat_id, message_id, text, now: datetime, source: dict | None) -> dict | None:
    """A reply to today's reset message (exact chat + message id of a confirmed send). ``None`` = not ours.

    The claim, the precondition re-check, the action-budget admission, every grant row and the outbox happen in ONE
    ``BEGIN IMMEDIATE`` transaction (concurrent / replayed replies serialise on it): either the whole choice is
    committed or nothing is (rolled back, the reset stays answerable). Files are published only after COMMIT."""
    if chat_id is None or message_id is None:
        return None
    word = " ".join(str(text or "").lower().split()).strip(" .!?…)")
    if word not in CHOICES:
        return None
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute("SAVEPOINT reset_reply")
    try:
        res = _on_reply(conn, chat_id=chat_id, message_id=message_id, word=word, now=now, source=source)
    except (_Abort, OSError) as exc:
        code = exc.code if isinstance(exc, _Abort) else type(exc).__name__[:40]
        conn.execute("ROLLBACK TO SAVEPOINT reset_reply")
        conn.execute("RELEASE SAVEPOINT reset_reply")
        if own:
            conn.execute("COMMIT")
        r = conn.execute("SELECT id FROM support_resets WHERE chat_id = ? AND message_id = ? ORDER BY id DESC "
                         "LIMIT 1", (str(chat_id), str(message_id))).fetchone()
        return {"target": "reset", "reset": r["id"] if r else None, "choice": word, "requested": 0,
                "reason": code, "confirm": CONFIRM["blocked"].format(code=code)}
    except BaseException:
        conn.execute("ROLLBACK TO SAVEPOINT reset_reply")
        conn.execute("RELEASE SAVEPOINT reset_reply")
        if own:
            conn.execute("ROLLBACK")
        raise
    conn.execute("RELEASE SAVEPOINT reset_reply")
    if own:
        conn.execute("COMMIT")
        if res and res.get("reset") is not None:
            # behavior-r2: only now (committed) may an executor see anything; a replayed reply re-publishes too
            from . import followups
            try:
                publish_pending(conn, data=followups._data_of(conn), now=now, reset_id=res["reset"])
            except Exception:  # noqa: BLE001 — committed and recorded: the next tick's recovery publishes it
                followups.event(conn, now, "reset", res["reset"], "publish_error")
    return res


def _on_reply(conn, *, chat_id, message_id, word: str, now: datetime, source: dict | None) -> dict | None:
    r = conn.execute("SELECT * FROM support_resets WHERE chat_id = ? AND message_id = ? ORDER BY id DESC LIMIT 1",
                     (str(chat_id), str(message_id))).fetchone()
    if r is None:
        return None
    out = {"target": "reset", "reset": r["id"], "choice": word, "requested": 0}
    if source is None:
        return {**out, "reason": "not_authorized"}
    from . import followups, paths, phone
    data = followups._data_of(conn)
    if r["state"] != "sent":
        return {**out, "reason": "already", "confirm": CONFIRM["already"]}
    if phone.before_stop(data, r["sent_at"]) or phone.before_stop(data, now):
        return {**out, "reason": "stopped", "confirm": CONFIRM["stopped"]}
    if paths.hold_path(data).exists():
        return {**out, "reason": "held", "confirm": CONFIRM["held"]}
    if to_utc(now) >= to_utc(_dt(r["expires_at"])) or to_local(now).date().isoformat() != r["local_date"]:
        conn.execute("UPDATE support_resets SET state = 'expired' WHERE id = ? AND state = 'sent'", (r["id"],))
        return {**out, "reason": "expired", "confirm": CONFIRM["expired"]}
    if not followups.active(data, now):
        return {**out, "reason": "max_off", "confirm": CONFIRM["off"]}
    at = store.iso(now)
    claimed = conn.execute("UPDATE support_resets SET state = 'answered', reply = ?, replied_at = ?, reply_user = ?, "
                           "reply_message_id = ? WHERE id = ? AND state = 'sent'",
                           (word, at, source.get("user_id"), source.get("message_id"), r["id"])).rowcount
    if not claimed:                                   # a concurrent / replayed reply lost the race
        return {**out, "reason": "already", "confirm": CONFIRM["already"]}
    opts = json.loads(r["options"] or "[]")
    if word == "3":
        return {**out, "confirm": CONFIRM["leave"]}
    if not opts and word == "2":
        return {**out, "confirm": _agree_checkback(conn, r, now=now, after=to_utc(now) + CHECKBACK_LATER,
                                                   data=data).replace("I'll check back", "OK, I'll check back")}
    if word == "2" or not opts:                       # the fixed checklist (supported help only)
        promise = _agree_checkback(conn, r, now=now, after=to_utc(now) + CHECKBACK_LATER, data=data)
        return {**out, "confirm": f"{CHECKLIST} {promise}"}
    from .google_brief import covers_calendar
    if covers_calendar(data):
        return {**out, 'reason': 'private_calendar', 'confirm': 'No change. Private calendar coverage is unavailable.'}
    return _apply_choice(conn, r, opts, now=now, source=source, out=out, data=data)


def _apply_choice(conn, r, opts: list, *, now: datetime, source: dict, out: dict, data: Path) -> dict:
    from . import acting, actions, issuer, reschedule
    from .dayplan import calq, driver
    observed = json.loads(r["observed"] or "{}")
    try:
        options = [reschedule.load_option(d) for d in opts]
        bundle = reschedule.bundle(options)
        if not isinstance(bundle, dict) or bundle["choice_sha256"] != r["choice_sha"]:
            raise reschedule.ProposalError("tampered")
    except reschedule.ProposalError as exc:
        return {**out, "reason": exc.code, "confirm": CONFIRM["blocked"].format(code=exc.code)}
    used = set(json.loads(r["used"] or "[]"))
    blocks = {b["block_id"]: b for b in _today_blocks(conn, now)}
    for o in options:                                  # precondition re-check: ALL must hold before ANY write
        cur_block = blocks.get(o.precondition.get("block_id")) if o.kind == "calendar_block" else None
        code = reschedule.check_current(o, now=now, current=(observed.get("records") or {}).get(o.ref),
                                        current_block=block_dict(cur_block) if cur_block is not None else None,
                                        source_ok=bool(observed.get("ok")), used=used)
        if code != "ok":
            conn.execute("UPDATE support_resets SET outcomes = ? WHERE id = ?",
                         (json.dumps({"precondition": code}), r["id"]))
            return {**out, "reason": code, "confirm": CONFIRM["changed"].format(code=code)}
    # 1) every request is built and every queue checked first (no I/O): one refusal refuses the whole choice
    staged = []
    for n, o in enumerate(options):
        try:
            doc = reschedule.to_request(o, now=now, seq=r["id"] * 10 + n)
        except reschedule.ProposalError as exc:
            raise _Abort(exc.code) from None
        if o.kind == "calendar_block":
            root, queue = calq.queue_root(data), "calendar"
            if calq.queue_health(data) != "ok":
                raise _Abort("queue_unavailable")
        else:
            root, queue = acting.queue_root(data), "hands"
            if not root.is_dir():
                raise _Abort("queue_unavailable")
        staged.append((o, doc, root, queue))
    # 2) Ruby's own daily action budget (``proposals``, the budget acting / the Day Driver use; the executors keep
    #    their own caps on top): admitted for the WHOLE choice or not at all
    need: dict = {}
    for o, doc, _root, _queue in staged:
        if doc["action_type"] in actions.BUDGETS:
            nr, nt = need.get(doc["action_type"], (0, 0))
            need[doc["action_type"]] = (nr + 1, nt + len(doc["params"].get("tasks") or []))
    for at_, (nr, nt) in need.items():
        used_b, cap = acting.budget_used(conn, at_, now), actions.BUDGETS[at_]
        if used_b["requests"] + nr > cap["requests_per_day"] or used_b["tasks"] + nt > cap["tasks_per_day"]:
            raise _Abort("budget")
    # 3) the transactional outbox (behavior-r2): the budget reservation, every grant row and the COMPLETE grant +
    #    request documents (deterministic request ids) are committed together in this transaction; NO file is
    #    written here. ``publish_pending`` writes grant then request files only after COMMIT (and again on replay /
    #    every tick until published), so a hard exit can never leave an executor-visible action Ruby did not commit.
    #    Admission is explicit per kind: Todoist re-dates take Ruby's own daily action budget; calendar block moves
    #    have no Ruby budget type and stay under the calendar executor's own policy (nothing broader is granted).
    outbox: dict = {}
    try:
        for o, doc, root, queue in staged:
            admission = "calendar_executor_policy"
            if doc["action_type"] in actions.BUDGETS:
                admission = "ruby_action_budget"
                pid = acting.create_proposal(conn, kind="reset", action_type=doc["action_type"], level="ask",
                                             plan=doc["params"]["tasks"], origin_lane=doc["origin_lane"],
                                             offer_id=None, now=now, reason_ref=f"reset:{r['id']}",
                                             evidence_sources=doc.get("evidence_sources"))
                conn.execute("UPDATE proposals SET status = 'requested', request_id = ?, updated_at = ? WHERE id = ?",
                             (doc["request_id"], store.iso(now), pid))
            grant = issuer.prepare(conn, doc, source=source, now=now, queue=queue)
            outbox[o.option_id] = {"grant": grant, "admission": admission, "published": False}
    except (issuer.IssueError, acting.ActingError, ValueError) as exc:
        raise _Abort(str(getattr(exc, "code", None) or exc or type(exc).__name__)[:40]) from None
    requests, moves, dates, last_end = {}, [], 0, None
    plan = conn.execute("SELECT * FROM day_plans WHERE local_date = ? AND outcome = 'planned' ORDER BY id DESC "
                        "LIMIT 1", (r["local_date"],)).fetchone()
    for o, doc, root, queue in staged:
        used.add(o.option_id)
        requests[o.option_id] = {"request_id": doc["request_id"], "queue": queue, "doc": doc, **outbox[o.option_id]}
        if o.kind == "calendar_block":
            b = blocks[o.precondition["block_id"]]
            nb = o.params["blocks"][0]
            if plan is not None:
                driver._event(conn, plan, kind="request", now=now, block=b, action="calendar.block.move",
                              reason="reset", calendar=driver.RUBY_CALENDAR, target=b["block_id"],
                              start=store.iso(_dt(nb["start"])), end=store.iso(_dt(nb["end"])),
                              outcome="requested", request_id=doc["request_id"],
                              title_policy=driver.schema.TITLE_TASK)
            conn.execute("UPDATE day_blocks SET start = ?, end = ?, moves = moves + 1, nudged_at = NULL, "
                         "checked_at = NULL, check_event_id = NULL, check_kind = NULL, updated_at = ? "
                         "WHERE block_id = ?", (store.iso(_dt(nb["start"])), store.iso(_dt(nb["end"])),
                                                store.iso(now), b["block_id"]))
            last_end = max(filter(None, [last_end, to_utc(_dt(nb["end"]))]))
            moves.append(f"move the calendar block to {_span(o)}")
        else:
            dates += 1
    if dates:
        moves.append(f"move {dates} Todoist date{'s' if dates != 1 else ''} to tomorrow")
    conn.execute("UPDATE support_resets SET used = ?, requests = ? WHERE id = ?",
                 (json.dumps(sorted(used)), json.dumps(requests, sort_keys=True), r["id"]))
    out["requested"] = len(requests)
    promise = _agree_checkback(conn, r, now=now, after=last_end or (to_utc(now) + CHECKBACK_LATER), data=data)
    text = f"OK, requested: {'; '.join(moves)}. I'll report what actually went through. {promise}"
    records = [x for x in (observed.get("records") or {}).values() if isinstance(x, dict)]
    return {**out, "confirm": _safe(text, f"{CONFIRM['requested']} {promise}", records)}
