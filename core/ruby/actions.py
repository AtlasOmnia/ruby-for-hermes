"""Generic proposed actions (spec §15.4): the allowlisted action catalogue and the deterministic checks every
model-proposed action passes before it can become a proposal. Pure: no store, no I/O, no model.

Ruby has no behaviour-specific acting code. The judge (``prompt.SCHEMA``) and the dream ``connect`` stage may attach an
optional ``proposed_action`` ``{action_type, params, reason_ref}`` to an offer; :func:`check` validates it, in this
order (first failure wins, the code is counted, the offer itself is unaffected):

1. shape (``schema``): an object with exactly ``action_type``, ``params`` and optionally ``reason_ref``;
2. the hard-coded never-list (``never:<category>``, ``protocol.never_reason``) and the allowlist (``not_allowlisted``);
3. ``reason_ref`` (``unknown_reason_ref``): a ref rendered in this prompt, default the offered item;
4. lane (``lane:work`` / ``lane:local_only``): the offered item, the reason record and every referenced record must be in
   a personal/business lane and not ``local_only`` / ``pointer_only`` — WORK-lane content never reaches hands;
5. the per-type param schema (``params:<rule>``): a non-empty list of ``tasks`` (<= ``protocol.MAX_BATCH``), each one a
   rendered Todoist record that carries a drift fingerprint, plus exactly the per-type value;
6. the brain-side budget (``budget``): today's proposals / tasks per type (``BUDGETS``, the same numbers hands
   enforces again on its side).

The result's ``plan`` is text-free: task ids, the fingerprint Ruby saw and the new value only. The per-type level
(practice / ask / act) is applied by ``acting.check_proposed``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .hands import protocol

MAX_AHEAD_DAYS = 90
PRIORITY_API = {"p1": 4, "p2": 3, "p3": 2, "p4": 1}  # Todoist API value per displayed priority
PRIORITY_SHOWN = {v: k for k, v in PRIORITY_API.items()}
BUDGETS = protocol.DEFAULT_BUDGETS
KEYS = frozenset({"action_type", "params", "reason_ref"})
RESTRICTED_LANES = ("work",)

# What each allowlisted action can do — the only action text the judge sees. Generic: no behaviour, no examples.
SPECS = {
    "todoist.reschedule": {
        "does": "move one or more of the user's Todoist tasks to a new due date (a recurring task keeps its rule)",
        "value": "due_date",
        "value_doc": '"YYYY-MM-DD" (today or later)',
    },
    "todoist.set_priority": {
        "does": "change the priority of one or more of the user's Todoist tasks",
        "value": "priority",
        "value_doc": '"p1" (highest) to "p4" (lowest)',
    },
}
assert set(SPECS) == set(protocol.ALLOWLIST), "every allowlisted type needs a spec"

PARAMS_SCHEMA = {"type": "object"}  # shape is checked here in code, so a bad action never fails the whole judgment
SCHEMA = {
    "type": ["object", "null"],
    "properties": {
        "action_type": {"type": "string", "maxLength": 60},
        "params": PARAMS_SCHEMA,
        "reason_ref": {"type": ["string", "null"], "maxLength": 120},
    },
}


@dataclass
class Checked:
    ok: bool
    code: str
    action_type: str | None = None
    plan: list = field(default_factory=list)
    origin_lane: str | None = None
    reason_ref: str | None = None
    level: str | None = None  # set by acting.check_proposed
    evidence_sources: list | None = None  # S17: set by acting.check_proposed (provenance -> taint)


def prompt_lines(ref_doc: str = "ref of a todoist record shown") -> str:
    """One line per allowlisted action for a prompt (judgment, dream connect)."""
    return "\n".join(f'- "{t}": {s["does"]}. params: {{"tasks": [{{"ref": "<{ref_doc}>", '
                     f'"{s["value"]}": {s["value_doc"]}}}]}}' for t, s in SPECS.items())


def _fail(code: str, action_type=None) -> Checked:
    return Checked(False, code, action_type=action_type if isinstance(action_type, str) else None)


def lane_code(rec: dict | None) -> str | None:
    """``lane:work`` / ``lane:local_only`` when a record may not originate an action, else None."""
    rec = rec or {}
    if rec.get("lane") in RESTRICTED_LANES or rec.get("lane") not in protocol.ORIGIN_LANES:
        return "lane:work"
    if rec.get("local_only") or rec.get("pointer_only"):
        return "lane:local_only"
    return None


def check(pa, *, refs: dict, item: dict, today: date, used: dict | None = None) -> Checked:
    """Validate one proposed action against the records rendered for this judgment (``refs``: ref -> record)."""
    if not isinstance(pa, dict) or not {"action_type", "params"} <= set(pa) or set(pa) - KEYS:
        return _fail("schema")
    at = pa.get("action_type")
    if not isinstance(at, str):
        return _fail("schema")
    never = protocol.never_reason(at)
    if never:
        return _fail(f"never:{never}", at)
    if at not in protocol.ALLOWLIST:
        return _fail("not_allowlisted", at)
    reason_ref = pa.get("reason_ref") or item.get("ref")
    if not isinstance(reason_ref, str) or reason_ref not in refs:
        return _fail("unknown_reason_ref", at)
    for r in (item, refs[reason_ref]):
        code = lane_code(r)
        if code:
            return _fail(code, at)
    params = pa.get("params")
    if not isinstance(params, dict) or set(params) != {"tasks"}:
        return _fail("params:keys", at)
    tasks = params["tasks"]
    if not isinstance(tasks, list) or not tasks:
        return _fail("params:tasks", at)
    if len(tasks) > protocol.MAX_BATCH:
        return _fail("params:batch_too_large", at)
    value = SPECS[at]["value"]
    plan, lanes, seen_ids = [], set(), set()
    for t in tasks:
        if not isinstance(t, dict) or set(t) != {"ref", value}:
            return _fail("params:task_keys", at)
        ref = t["ref"]
        if not isinstance(ref, str) or ref not in refs:
            return _fail("params:unknown_ref", at)
        r = refs[ref]
        tid = ref.partition("todoist:")[2]
        if r.get("source") != "todoist" or not ref.startswith("todoist:") or not protocol.TASK_ID_RE.fullmatch(tid):
            return _fail("params:not_a_task", at)
        code = lane_code(r)
        if code:
            return _fail(code, at)
        fp = r.get("fp")
        if not isinstance(fp, str) or not protocol.FP_RE.fullmatch(fp):
            return _fail("params:no_fingerprint", at)
        if tid in seen_ids:
            return _fail("params:duplicate_task", at)
        seen_ids.add(tid)
        v = t[value]
        if value == "due_date":
            if not protocol._valid_date(v):
                return _fail("params:due_date", at)
            d = date.fromisoformat(v)
            if d < today:
                return _fail("params:due_date_past", at)
            if d > today + timedelta(days=MAX_AHEAD_DAYS):
                return _fail("params:due_date_far", at)
            plan.append({"id": tid, "seen": fp, "due_date": v})
        else:
            if not isinstance(v, str) or v not in PRIORITY_API:
                return _fail("params:priority", at)
            plan.append({"id": tid, "seen": fp, "priority": PRIORITY_API[v]})
        lanes.add(r["lane"])
    b = BUDGETS[at]
    u = used or {}
    if int(u.get("requests", 0)) + 1 > b["requests_per_day"] or int(u.get("tasks", 0)) + len(plan) > b["tasks_per_day"]:
        return _fail("budget", at)
    return Checked(True, "ok", action_type=at, plan=plan, reason_ref=reason_ref,
                   origin_lane="business" if lanes == {"business"} else "personal")


# ---------- generic wording (counts and dates only, never task text) ----------

def _day(d: str) -> str:
    day = date.fromisoformat(d)
    return f"{day.strftime('%a %b')} {day.day}"  # no "%-d": the Windows CRT rejects the "-" flag


def _span(plan: list) -> str:
    dates = sorted({t["due_date"] for t in plan if t.get("due_date")})
    if not dates:
        return "new dates"
    return _day(dates[0]) if len(dates) == 1 else f"{_day(dates[0])}–{_day(dates[-1])}"


def _tasks(n: int) -> str:
    return f"{n} Todoist task{'s' if n != 1 else ''}"


def _prios(plan: list) -> str:
    shown = sorted({PRIORITY_SHOWN.get(t.get("priority"), "?") for t in plan})
    return "/".join(shown)


def describe(action_type: str, plan: list) -> str:
    """What the action does, as a verb phrase: ``move 2 Todoist tasks to Mon Nov 30–Tue Dec 1``."""
    n = len(plan)
    if action_type == "todoist.reschedule":
        return f"move {_tasks(n)} to {_span(plan)}"
    if action_type == "todoist.set_priority":
        return f"set {_tasks(n)} to {_prios(plan)}"
    return f"run {action_type} on {_tasks(n)}"


def applied(action_type: str, plan: list, n: int | None = None) -> str:
    """The act-level report's state line: ``2 Todoist tasks now due Mon Nov 30``."""
    n = len(plan) if n is None else n
    if action_type == "todoist.reschedule":
        return f"{_tasks(n)} now due {_span(plan)}"
    if action_type == "todoist.set_priority":
        return f"{_tasks(n)} now {_prios(plan)}"
    return f"{_tasks(n)} updated"


def practice_line(action_type: str, plan: list) -> str:
    return f"(Practice: I would {describe(action_type, plan)}; nothing changes.)"


def ask_line(action_type: str, plan: list) -> str:
    return f"Reply go and I'll {describe(action_type, plan)} (undo within 24 h)."


# S14.4: how a plan value reads on the record it targets (per value kind, not per behaviour)
_CURRENT = {"due_date": lambda rec: str(rec.get("due") or "")[:10] or None,
            "priority": lambda rec: PRIORITY_API.get(rec.get("priority"))}


def already_applied(action_type: str, plan: list, refs: dict) -> bool:
    """Every task in ``plan`` already has the value the action would set (generic: compares the plan value with the
    rendered record's current value for that action's value kind). An empty or unknown plan is never 'applied'."""
    spec = SPECS.get(action_type)
    if not spec or not plan:
        return False
    value, read = spec["value"], _CURRENT.get(spec["value"])
    if read is None:
        return False
    for t in plan:
        rec = refs.get(f"todoist:{t.get('id')}")
        if not isinstance(rec, dict) or value not in t or read(rec) != t[value]:
            return False
    return True


_WS = re.compile(r"\s+")


def with_line(text: str, line: str) -> str:
    return _WS.sub(" ", f"{text.rstrip()} {line}").strip()
