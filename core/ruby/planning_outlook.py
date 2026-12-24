"""Outlook: the morning brief's commitments, This week and coverage section (``ruby-planning-outlook/v1``).

Called by ``ruby.rhythm`` for the ``brief`` slot only; it sends nothing and calls no model. One section of code-built
lines that ride inside the brief's single message (same validator, caps claim, channel choice and sender):

- **Ledger** (``ruby.planning_dates``): the brief's own snapshot and a dedicated 7-day **lookahead** (:func:`lookahead`:
  the same collectors, the same parsed sections -- firewall stamps, lane maps, ``ignore``, limits, timeouts -- only
  the dated sources, a 7-day horizon; Todoist's through the end of local day 7, so its server filter asks for all
  seven days) are observed into the ledger; goals and Ruby's follow-ups are synced. The lookahead never writes an
  item due today, never reaches the model and never closes from a capped, paged-out or short view.
- **No double mention**: a commitment linked to a record the brief itself already shows is left out.
- **Also today**: items due today / overdue that no collected source carries (told, goals, waiting-on, Ruby's
  check-backs); source-backed items for today stay with the brief's normal pathway (no spill into today).
- **This week**: tomorrow through 7 days. A new or changed date gets a full line; a date mentioned before unchanged
  stays explicit in a compact line ("Title — Mon Dec 21"), never folded into a count. At most :data:`MAX_ITEMS` item
  lines (fewer under an approved ``max_items`` rule, counting the brief's own items), then "Plus N more this week."
  A non-empty week ends with one caveat naming what the lookahead could not cover (failed, capped or paged-out
  sources; a Todoist filter shorter than the week).
- **Gaps**: ``ruby.planning_gaps.fault_line`` (missed checks, failing sources, model outage) as the last line.
- **Band rule** (S14.1, in code): outside the weekday band no business / WORK-lane item is shown, from any source
  (the brief's snapshot, the lookahead, told commitments, goals, follow-ups) -- no title, pointer, count or
  iMessage-only taint, and it is not marked, so a weekday brief still names it.
- **Respect**: approved learned rules (read through ``ruby.steering``, the learn store's only importer) drop
  items; ``dismiss`` / ``quiet`` hold them (``entries``);
  protected items show only the fixed pointer template; WORK-lane / protected lines make the message iMessage-only.
- **Grounding**: every line is a ``ruby.planning_drafts.Draft`` -- titles and dates read from the ledger row, day counts
  recomputed from the clock, counts calculated, templates digit-free; a line that fails (or fails the outbound
  validator) is withheld and counted, never guessed.
- **Marking**: :func:`mark` consumes the shown stages only after a confirmed live send (outcome ``sent``); shadow,
  unconfirmed, refused or held deliveries mark nothing.
Telemetry is counts and codes only.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from . import findings, planning_dates, planning_drafts, planning_gaps, snapshot, validate
from .collectors import config as _ccfg
from .collectors import todoist as _todoist
from .schedule import WEEKDAY_LANES, current_zone, to_local, to_utc, weekday_lane_ok

CONTRACT = "ruby-planning-outlook/v1"
SOURCES = planning_dates.DATED_SOURCES
MAX_ITEMS = 5
NO_CLOSE = (0, -48.0)   # a planning_dates window no due date can fall inside: update items, close none
WEEK = ("d1", "d3", "d7")
TODAY = ("today", "overdue")
HEAD_TODAY, HEAD_WEEK = "Also today:", "This week:"
WHO = {"other": "Waiting on: ", "ruby": "Ruby check-back: "}
# Digit-free templates (``{fact}`` slots only; ``@who`` / ``@at`` / ``@stale`` / ``@when`` / ``@where`` / ``@parts``
# are fixed code pieces filled before rendering). Any figure must come from a fact.
TEMPLATES = {
    "task": "• @who{title} — due {day}@at (in {n} day{n?s})@stale",
    "task_tomorrow": "• @who{title} — due tomorrow@at ({day})@stale",
    "task_today": "• @who{title} — due today@at@stale",
    "overdue": "• @who{title} — overdue since {day}@stale",
    "event": "• @who{title} — {day}@at (in {n} day{n?s})@stale",
    "event_tomorrow": "• @who{title} — tomorrow@at ({day})@stale",
    "event_today": "• @who{title} — today@at@stale",
    "compact": "• @who{title} — {day}@stale",
    "pointer": "A {label} item needs you @when — check {label} @where.",
    "more": "Plus {more} more this week.",
    "caveat": "This week may be incomplete: @parts.",
}


def cancellation_notice(title: object) -> bool:
    """Filter display only. A subject cannot release busy time or close an entry."""
    if not isinstance(title, str):
        return False
    prefix, separator, _ = title.partition(":")
    return separator == ":" and prefix.strip().casefold() in ("canceled", "cancelled")


def week_end_h(now: datetime) -> float:
    """Hours from ``now`` to the last second of local day :data:`planning_dates.HORIZON_DAYS` (DST-aware)."""
    day = to_local(now).date() + timedelta(days=planning_dates.HORIZON_DAYS + 1)
    end = datetime.combine(day, time(0), tzinfo=current_zone()) - timedelta(seconds=1)
    return (to_utc(end) - to_utc(now)).total_seconds() / 3600


def lookahead_config(ccfg: dict, *, now: datetime | None = None) -> dict:
    """The lookahead's collectors config: the same parsed sections (shallow copies, so each keeps its parse-time
    firewall stamp, lane map, limit and timeout) of the enabled dated sources only, with a 7-day horizon (with
    ``now``: Todoist's runs to the end of local day 7, so a timed task late on day 7 is collected too)."""
    out = {k: v for k, v in (ccfg or {}).items() if k not in _ccfg.DEFAULTS}
    for s in SOURCES:
        if _ccfg.enabled(ccfg or {}, s):
            sec = dict(ccfg[s])
            if s == "bills":
                sec["horizon_days"] = planning_dates.HORIZON_DAYS
            elif now is not None:
                sec["horizon_h"] = max(float(planning_dates.LOOKAHEAD_H), week_end_h(now))
            else:
                sec["horizon_h"] = planning_dates.LOOKAHEAD_H
            out[s] = sec
    return out


def partial_windows(coverage) -> dict:
    """``{source: NO_CLOSE}`` for dated sources whose list came back OK but incomplete (an OK coverage carrying an
    error code, e.g. Todoist's ``incomplete_pages``): their records count, their absences close nothing."""
    return {c["source"]: NO_CLOSE for c in coverage or () if isinstance(c, dict) and c.get("source") in SOURCES
            and c.get("ok") and c.get("error")}


def lookahead(conn, ccfg: dict, now: datetime, *, collectors=None) -> dict:
    """Collect the 7-day view with the existing collectors and observe it into the ledger. -> codes and counts:
    ``{ok: bool, failed: [source], capped: [source], seen: int, sources, todoist_days}``; ``capped`` also names an OK
    list cut off before its end (paged out). Never raises; nothing here is kept but the ledger."""
    cfg = lookahead_config(ccfg, now=now)
    tdays = _todoist.server_days(now, cfg["todoist"]["horizon_h"]) if "todoist" in cfg else None
    if not any(s in cfg for s in SOURCES):
        return {"ok": True, "failed": [], "capped": [], "seen": 0, "sources": [], "todoist_days": tdays}
    try:
        snap = snapshot.build(cfg, now, collectors=collectors)
        counts = planning_dates.observe(conn, snap, now, ccfg=cfg, lookahead=True,
                                    windows=partial_windows(snap["coverage"]))
    except Exception as exc:  # noqa: BLE001 — a lookahead failure is a caveat, never a broken brief
        return {"ok": False, "failed": [s for s in SOURCES if s in cfg], "capped": [], "seen": 0,
                "sources": [s for s in SOURCES if s in cfg], "todoist_days": tdays, "error": type(exc).__name__}
    lim = planning_dates.limits_for(cfg)
    cov = {c["source"]: c for c in snap["coverage"] if isinstance(c, dict)}
    failed = sorted(s for s in SOURCES if s in cfg and not (cov.get(s) or {}).get("ok"))
    capped = sorted(s for s, c in cov.items() if s in lim and c.get("ok")
                    and (c.get("error") or (lim[s] and int(c.get("n") or 0) >= lim[s])))
    return {"ok": not failed, "failed": failed, "capped": capped, "seen": counts.get("seen", 0),
            "sources": [s for s in SOURCES if s in cfg], "todoist_days": tdays}


def _kind(it: dict, stage: str) -> str:
    quiet = it["kind"] in planning_dates.QUIET_KINDS
    if stage == "overdue":
        return "overdue"
    if it["days"] == 0:
        return "event_today" if quiet else "task_today"
    if it["days"] == 1:
        return "event_tomorrow" if quiet else "task_tomorrow"
    return "event" if quiet else "task"


def _draft(now: datetime, it: dict, label: str, compact: bool) -> str:
    """One grounded line for one ledger item (raises ``planning_drafts.DraftError``)."""
    d = planning_drafts.Draft("morning-outlook", now)
    d.source("item", {"title": it["title"], "due_date": it["due_date"], "due_at": it["due_at"], "since": it["since"]})
    if it["protected"]:
        d.source("lane", {"label": label})
        d.verified("label", "lane", "label")
        when = "today" if it["stage"] in TODAY else "tomorrow" if it["days"] == 1 else "soon"
        d.line(TEMPLATES["pointer"].replace("@when", when).replace("@where", it["surface"]))
        return d.render()
    if it["title"]:
        d.verified("title", "item", "title")
    else:
        d.source("fixed", {"title": "Ruby check-back" if it["owner"] == "ruby" else "A to-do"})
        d.verified("title", "fixed", "title")
    who = "" if it["owner"] == "ruby" and not it["title"] else WHO.get(it["owner"], "")
    d.verified("day", "item", "due_date", "wday")
    d.verified("today", "clock", "now", "date")
    d.verified("due", "item", "due_date", "date")
    d.calculated("n", "days_between", ["today", "due"])
    at = ""
    if it["due_at"] and not compact:
        d.verified("clock", "item", "due_at", "clock")
        at = " at {clock}"
    stale = ""
    if it["since"]:
        d.verified("since", "item", "since", "wday")
        stale = " (not re-checked since {since})"
    t = TEMPLATES["compact" if compact else _kind(it, it["stage"])]
    d.line(t.replace("@who", who).replace("@at", at).replace("@stale", stale))
    return d.render()


def _count_line(now: datetime, keys: list) -> str:
    d = planning_drafts.Draft("morning-outlook", now)
    for k in keys:
        d.source(k, {"key": k})
    d.calculated("more", "count", keys)
    d.line(TEMPLATES["more"])
    return d.render()


def _caveat(now: datetime, look: dict) -> str | None:
    parts, d = [], planning_drafts.Draft("morning-outlook", now)
    failed = look.get("failed") or ()
    capped = [source for source in look.get("capped") or () if source not in failed]
    d.source("look", {"failed": findings.dated_list(failed), "capped": findings.dated_list(capped)})
    if failed:
        d.verified("failed", "look", "failed")
        parts.append("I couldn't check {failed}")
    if capped:
        d.verified("capped", "look", "capped")
        parts.append("some {capped} may be missing")
    tdays = look.get("todoist_days")
    if "todoist" in (look.get("sources") or ()) and "todoist" not in (look.get("failed") or ()) and \
            tdays is not None and tdays < planning_dates.HORIZON_DAYS:
        parts.append("tasks later in the week may be missing")
    if not parts:
        return None
    d.line(TEMPLATES["caveat"].replace("@parts", "; ".join(parts)))
    return d.render()


def build(conn, now: datetime, *, ccfg: dict, held_items, item_cap, band: str | None, snap: dict | None = None,
          collectors=None, label: str | None = None, brief_items: int = 0, brief_records=(), records=(),
          home_addresses=(), employee_names=(), carry=None) -> dict:
    """The brief's outlook section. ``band``: the brief's band name (required; off the weekday band -- or unknown --
    business / WORK-lane items are left out before anything is drafted, held, capped, counted or marked);
    ``snap``: the brief's own (unfiltered) snapshot, observed with ``ccfg``'s
    windows; ``brief_items``: items the brief already shows (counted against a learned ``max_items``);
    ``brief_records``: the records behind them (and their related refs) -- never repeated here; ``records``: the
    validator's records. ``carry`` (#38, a ``work_channels.Carry``): the brief's route; items it may not carry (WORK
    lane, protected) are left out per item before anything is drafted, like the band rule. None: as before.
    -> ``{contract, lines, gaps, work, items, shown, codes}``; ``shown`` feeds :func:`mark`."""
    label = label or validate.DEFAULT_LANE_LABEL
    codes = {"items": 0, "compact": 0, "held": 0, "ungrounded": 0, "validator": 0, "overflow": 0, "off_band": 0,
             "errors": []}
    for name, step in (("snapshot", lambda: snap is not None and planning_dates.observe(
                            conn, snap, now, ccfg=ccfg, windows=partial_windows(snap.get("coverage")))),
                       ("goals", lambda: planning_dates.sync_goals(conn, now)),
                       ("followups", lambda: planning_dates.sync_followups(conn, now))):
        try:
            step()
        except Exception:  # noqa: BLE001 — ledger upkeep never breaks the brief; the error is counted
            codes["errors"].append(name)
    look = lookahead(conn, ccfg, now, collectors=collectors)
    codes["lookahead"] = {k: look[k] for k in ("ok", "failed", "capped", "seen")}
    try:
        items = planning_dates.entries(conn, now)
    except Exception:  # noqa: BLE001
        codes["errors"].append("entries")
        items = []
    if not weekday_lane_ok(band):   # S14.1 band rule, in code (as ``rhythm``'s inputs): no work lanes off the band
        codes["off_band"] = sum(1 for it in items if it["lane"] in WEEKDAY_LANES)
        items = [it for it in items if it["lane"] not in WEEKDAY_LANES]
    if carry is not None and not carry.legacy:
        items = [it for it in items if carry.keeps({"lane": it["lane"], "local_only": bool(it["protected"])})]
    said = {planning_dates.link_ref(r) for r in brief_records if isinstance(r, dict)}
    codes["already_in_brief"] = sum(1 for it in items if said & set(it["refs"]))
    items = [it for it in items if not said & set(it["refs"])
             and (it["stage"] in WEEK or (it["stage"] in TODAY and not it["sources"]))]
    items = [it for it in items if not (it["kind"] == "event" and "calendar" in it["sources"]
                                       and cancellation_notice(it["title"]))]
    held = held_items(conn, items, now)
    codes["held"] = sum(1 for it in items if it["key"] in held)
    items = [it for it in items if it["key"] not in held]
    cap = item_cap
    limit = MAX_ITEMS if cap is None else max(0, min(MAX_ITEMS, cap - int(brief_items)))
    today_lines, week_lines, shown, seen_text, work, rest = [], [], [], set(), False, []
    for it in items:
        compact = it["stage"] in WEEK and it["mentions"] > 0
        if len(shown) >= limit:
            rest.append(it)
            continue
        try:
            text = _draft(now, it, label, compact)
        except planning_drafts.DraftError:
            codes["ungrounded"] += 1
            continue
        item = {"lane": it["lane"], "local_only": bool(it["protected"])}
        if not validate.validate(text, kind="offer", item=item, records=list(records), home_addresses=home_addresses,
                                 employee_names=employee_names, lane_label=label).ok:
            codes["validator"] += 1
            continue
        shown.append({"item_id": it["id"], "stage": it["stage"], "due_date": it["due_date"], "sig": it["sig"]})
        work = work or it["imessage_only"]
        codes["compact"] += compact
        if text in seen_text:          # identical pointer lines: one line, every item still counted as shown
            continue
        seen_text.add(text)
        (today_lines if it["stage"] in TODAY else week_lines).append(text)
    lines = ([HEAD_TODAY, *today_lines] if today_lines else [])
    more = [it for it in rest if it["stage"] in WEEK]
    if week_lines or more:
        lines += [HEAD_WEEK, *week_lines]
        if more:
            try:
                lines.append(_count_line(now, [it["key"] for it in more]))
                codes["overflow"] = len(more)
            except planning_drafts.DraftError:
                codes["ungrounded"] += 1
        try:
            caveat = _caveat(now, look)
        except planning_drafts.DraftError:
            caveat, codes["ungrounded"] = None, codes["ungrounded"] + 1
        if caveat:
            lines.append(caveat)
    try:
        covered = {r["source"] for r in (snap or {}).get("coverage", ()) if r.get("source")}
        gaps = planning_gaps.fault_line(conn, now, covered=covered)
    except Exception:  # noqa: BLE001
        gaps = None
        codes["errors"].append("gaps")
    codes["items"] = len(shown)
    return {"contract": CONTRACT, "lines": lines, "gaps": gaps, "work": work, "items": len(shown), "shown": shown,
            "codes": codes}


def mark(conn, section: dict | None, now: datetime, outcome: str) -> int:
    """After the brief's delivery: consume the shown stages only for a confirmed live send (``sent``)."""
    if not section or outcome != "sent" or not section.get("shown"):
        return 0
    return planning_dates.mark_shown(conn, {"shown": section["shown"]}, now)
