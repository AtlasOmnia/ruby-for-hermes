"""PLAN-R3 T4: day suggestions (``day_suggestion``): candidate days and the code-built sentence. Pure: no store, no
I/O, no model.

A day suggestion RIDES ON the existing proposed action ``todoist.reschedule`` (RC8): :func:`proposed_action` turns
the model's structured answer ``{item_ref, day}`` into that action and ``acting.check_proposed`` stays its validator
(allowlist, lane, fingerprint, budget, per-type level). No new store table. It is offered only at the Active, Close and
Max levels and only while ``todoist.reschedule`` is at ``ask`` (``act`` is handled as ``ask``, RC9/RC10); the tick
decides that once per tick (``judge_tick``).

Candidate days, computed here and never by the model (:func:`candidate_days`):
- Data source (N3 finding): no source Ruby collects covers how heavy a later day is. The tick's calendar is collected
  24 h ahead and Todoist about two days (``planning_dates.WINDOWS``); the day-plan placer works on today only; the
  7-day planning ledger is filled only by the morning brief's lookahead and records no complete per-day view. So the
  N3 stop rule applies: candidates are tomorrow, then later days up to the deadline on which no record shown to this
  tick is dated ("free" as far as Ruby can see), at most :data:`MAX_CANDIDATES`, within :data:`HORIZON_DAYS`. The
  sentence never says a day is lighter.
- Only one date-only, non-recurring Todoist task in a personal / business lane, not ``local_only`` or
  ``pointer_only``, with a known deadline state: the exact rule of ``ruby.reschedule.propose_todoist_date`` (a known
  deadline is never crossed, the deadline day itself is allowed; an unknown deadline gives no days). WORK-lane,
  local-only and pointer-only items never get candidate days, so they cannot be suggested about.

The sentence (:func:`sentence`) is code text with the day and the fixed ask-level reply line (``actions.ask_line``);
it never claims anything was done.

#37: any connected list whose tasks have due dates. ``lists`` names the lists a tick may suggest about (default: only
Todoist, exactly as before). A dated task of Apple Reminders, TickTick or another reviewed list gets candidate days by
the same free-day rule (tomorrow, then later days no shown record is dated on, within :data:`HORIZON_DAYS`), and a
code sentence that says Ruby does not change that list (:func:`sentence_only`): no proposed action rides on it, and a
reply changes nothing. Undated tasks of those lists get no day (they wait for the user's pick). The tick adds it after the model text's date correction, through the wording guard's
bound-suggestion case (``offer_text.review(suggestion=...)``), and only when the whole message fits ``MAX_TEXT``.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import re

from . import actions, validate
from .schedule import to_local

ACTION_TYPE = "todoist.reschedule"
FIELD = "suggest_days"          # the code-computed candidate days shown on an eligible record
KEYS = frozenset({"item_ref", "day"})
MAX_CANDIDATES = 3
HORIZON_DAYS = 7
_DATE_FIELDS = ("due", "next_due", "start")
_LONGEST_DAY = "Wed Sep 30"     # ``actions._day`` is "%a %b D": every value is at most this long
_TASK_SOURCE = re.compile(r"task_[0-9a-f]{16}")   # a provider-neutral list (``ruby.task_sources.PREFIX_RE``)


def list_of(item) -> str | None:
    """#37: the task list a record belongs to (``todoist`` / ``reminders`` / a ``task_<16 hex>`` source), or None."""
    if not isinstance(item, dict):
        return None
    src, ref = item.get("source"), item.get("ref")
    if not isinstance(src, str) or not isinstance(ref, str):
        return None
    if src == "todoist" and ref.startswith("todoist:"):
        return "todoist"
    if src == "reminders" and ref.startswith("reminder:"):
        return "reminders"
    if _TASK_SOURCE.fullmatch(src) and ref.startswith(src + ":"):
        return src
    return None


def _refusal(item, lists=("todoist",)) -> str | None:
    """Why this item cannot get a day suggestion, or None."""
    if not isinstance(item, dict):
        return "not_a_task"
    if item.get("lane") == "work":
        return "lane:work"
    if item.get("local_only"):
        return "lane:local_only"
    if item.get("pointer_only") or validate.pointer_only(item):
        return "lane:pointer_only"
    if actions.lane_code(item):
        return actions.lane_code(item)
    which = list_of(item)
    if which is None or (which not in lists and not (which != "todoist" and "other" in lists)):
        return "not_a_task"
    if which != "todoist" and not _day_of(item.get("due")):
        return "undated"
    return None


def _day_of(value) -> str | None:
    text = str(value or "")
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _busy(records, item) -> set:
    """Local days on which any other record shown is dated (due / next due / start)."""
    out = set()
    for r in records or []:
        if not isinstance(r, dict) or r.get("ref") == item.get("ref"):
            continue
        for k in _DATE_FIELDS:
            d = _day_of(r.get(k))
            if d:
                out.add(d)
    return out


def candidate_days(item, records, now: datetime, lists=("todoist",)) -> list[str]:
    """The days a suggestion for ``item`` may name (ISO dates, ascending); [] when it cannot be suggested about."""
    if _refusal(item, lists):
        return []
    if list_of(item) != "todoist":
        return _free_days(item, records, now)
    from . import reschedule   # lazy: reschedule imports the day-plan package, which imports the judge path
    today = to_local(now).date()
    busy = _busy(records, item)
    probe = item
    if "due" in item and item["due"] is None:
        # F8: an undated task (``due: null``; every chore in the first real-model run) is checked as if dated the day
        # before today. ``propose_todoist_date`` refuses a null due, and the only rule that reads the current due is
        # ``no_change``, which can never apply to a task that has none; every other rule (timed, recurring, deadline,
        # lane, fingerprint) is applied to the record unchanged.
        probe = {**item, "due": (today - timedelta(days=1)).isoformat()}
    out = []
    for n in range(1, HORIZON_DAYS + 1):
        day = (today + timedelta(days=n)).isoformat()
        if n > 1 and day in busy:
            continue
        if isinstance(reschedule.propose_todoist_date(probe, day, now=now), reschedule.Option):
            out.append(day)
        if len(out) == MAX_CANDIDATES:
            break
    return out


def _free_days(item, records, now: datetime) -> list[str]:
    """#37: tomorrow, then later days no other shown record is dated on, never the task's own due day."""
    today = to_local(now).date()
    busy, own = _busy(records, item), _day_of(item.get("due"))
    out = []
    for n in range(1, HORIZON_DAYS + 1):
        day = (today + timedelta(days=n)).isoformat()
        if day == own or (n > 1 and day in busy):
            continue
        out.append(day)
        if len(out) == MAX_CANDIDATES:
            break
    return out


def annotate(records, now: datetime, lists=("todoist",)) -> list:
    """A copy of ``records`` where each eligible record carries ``suggest_days``. A value of that key arriving from a
    source is removed first, so only code sets it."""
    clean = [{k: v for k, v in r.items() if k != FIELD} if isinstance(r, dict) and FIELD in r else r
             for r in records or []]
    out = []
    for r in clean:
        days = candidate_days(r, clean, now, lists) if isinstance(r, dict) else []
        out.append({**r, FIELD: days} if days else r)
    return out


def check(sugg, *, item, item_ref: str, records, now: datetime, text, lists=("todoist",)
          ) -> tuple[str | None, str | None]:
    """-> (refusal code, None) or (None, day). The candidate days are recomputed here at ``now``; the day the record
    showed is never trusted."""
    if not isinstance(sugg, dict) or set(sugg) != KEYS or not all(isinstance(sugg[k], str) for k in KEYS):
        return "schema", None
    if sugg["item_ref"] != item_ref:
        return "item_mismatch", None
    code = _refusal(item, lists)
    if code:
        return code, None
    if validate.CLAIM_RE.search(str(text or "")):
        return "done_claim", None
    plain = [{k: v for k, v in r.items() if k != FIELD} if isinstance(r, dict) else r for r in records or []]
    if sugg["day"] not in candidate_days({k: v for k, v in item.items() if k != FIELD}, plain, now, lists):
        return "day_not_offered", None
    return None, sugg["day"]


def proposed_action(item_ref: str, day: str) -> dict:
    """The existing proposed action the suggestion rides on (validated by ``acting.check_proposed``)."""
    return {"action_type": ACTION_TYPE, "params": {"tasks": [{"ref": item_ref, "due_date": day}]},
            "reason_ref": item_ref}


def sentence(plan: list) -> str:
    """The code-built sentence: the day, then the fixed ask-level reply line."""
    day = actions._day(plan[0]["due_date"])
    return f"Suggested day: {day}. {actions.ask_line(ACTION_TYPE, plan)}"


ONLY_TAIL = "Move it in your list if that works; Ruby won't change it."


def sentence_only(day: str) -> str:
    """#37: the sentence for a list Ruby does not change: the day, and plainly that nothing was or will be changed."""
    return f"Suggested day: {actions._day(day)}. {ONLY_TAIL}"


SENTENCE_MAX = len(f"Suggested day: {_LONGEST_DAY}. ") + len(actions.ask_line(
    ACTION_TYPE, [{"due_date": "2026-09-30"}]))


# ---------------------------------------------------------------- #37: which lists, and the sentence-only offer

def lists(todoist_ok: bool, level, data) -> tuple:
    """The task lists day suggestions may cover this tick: ``todoist`` under its existing rule (``todoist_ok``, the
    judge's ``_suggest``), and ``other`` (the connected Apple Reminders or reviewed list with due dates; one list at a
    time) only when the user turned day suggestions on for other lists (``rubyctl suggestions on``) at an Active /
    Close / Max level. Read once per tick; any doubt means none."""
    from . import prompt
    out = ["todoist"] if todoist_ok is True else []
    if level not in prompt.SUGGESTION_LEVELS or data is None:
        return tuple(out)
    try:
        from . import task_changes
        if task_changes.suggestions_on(data):
            out.append("other")
    except Exception:  # noqa: BLE001
        pass
    return tuple(out)


def offer_only(rec: dict, j, item: dict, records: list, offered: bool, *, now: datetime, lists) -> dict | None:
    """A ``day_suggestion`` about a list Ruby does not change from a suggestion: the checked day and its code sentence
    that says so, never an action (``rec["suggestion"] = offered_only`` / ``rejected:<code>``). Todoist items keep the
    judge's ``_suggested``."""
    if j.decision != "offer" or not offered or list_of(item) in (None, "todoist"):
        rec["suggestion"] = "rejected:not_offered"
        return None
    if j.proposed_action is not None:
        rec["suggestion"] = "rejected:with_action"
        return None
    code, day = check(j.day_suggestion, item=item, item_ref=j.item_ref, records=records, now=now, text=j.text,
                      lists=tuple(lists))
    if code:
        rec["suggestion"] = f"rejected:{code}"
        return None
    rec["suggestion"] = "offered_only"
    return {"day": day, "sentence": sentence_only(day)}
