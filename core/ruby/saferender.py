"""S18 FR02: pointer-safe rendering for Day Driver texts (plan message, block pings, conflict question).

The outbound validator (``ruby.validate``) is the only gate and is not changed here. A Day Driver text is validated
as a ``personal`` / ``dayplan`` item, so any distinctive word it shares with a WORK record — the lane label in the
pointer title, a frame word such as "calendar" or a personal title that happens to share a word — refuses the whole
text. This module only offers less specific wordings, in a fixed order, and the caller sends the first one the
same validator accepts:

1. ``legacy``             the existing text, unchanged (kept whenever it already passes);
2. ``safe_frame``         a frame with no content tokens; pointer-only blocks become ``POINTER_PLACEHOLDER``;
3. ``degrade_colliding``  as 2, with each personal title that fails on its own replaced by ``TASK_PLACEHOLDER``;
4. ``degrade_all``        as 2, with every title replaced.

If no step passes, nothing is sent (the caller journals ``refused`` / ``validator``). No step adds content, claims
or capabilities: only times, the two placeholders and the fixed reply vocabulary appear.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

POINTER_PLACEHOLDER = "work item"   # validate.content_tokens(...) == set(): cannot overlap a WORK record
TASK_PLACEHOLDER = "to-do"          # same: both tokens are shorter than 3 characters
STEPS = ("legacy", "safe_frame", "degrade_colliding", "degrade_all")


@dataclass(frozen=True)
class Entry:
    span: str                 # "HH:MM-HH:MM", local time
    title: str | None         # personal title (ignored for pointer-only blocks)
    pointer: bool = False


@dataclass(frozen=True)
class Rendered:
    text: str | None          # None: no candidate passed, send nothing
    step: str | None


def name(e: Entry, *, keep: bool) -> str:
    if e.pointer:
        return f"{e.span} {POINTER_PLACEHOLDER}"
    return f"{e.span} {e.title if keep and e.title else TASK_PLACEHOLDER}"


def plan_frame(items: list[str]) -> str:
    return f"Today: {' · '.join(items)}. Reply go to set them up."


def start_frame(label: str, minutes: int) -> str:
    return f"{label} starts now, {minutes} minutes"


def end_frame(label: str, soft: bool = False, style: str | None = None, hint: bool = False) -> str:
    """R5 ``soft`` (Day Driver plan not accepted): ``tomorrow`` is not offered (no Todoist change from a soft plan).

    Check-in style (``ruby.checkin_style``): ``None`` / ``quick_replies`` = the frame above, unchanged; ``adaptive`` /
    ``conversational`` = a short question with no menu, plus the fixed reply hint only for ``adaptive`` with ``hint``.
    The conversational fallbacks never gain a menu; no style adds content, a claim or ``tomorrow`` to a soft plan."""
    from . import checkin_style as cs
    if style in (cs.ADAPTIVE, cs.CONVERSATIONAL):
        q = f"{label}: all done?"
        return f"{q} {cs.HINT}" if style == cs.ADAPTIVE and hint else q
    if soft:
        return f"{label}: done? Reply done · +30 · later · skip"
    return f"{label}: done? Reply done · +30 · later · tomorrow · skip"


def shape_frame(label: str, slips: int) -> str:
    return f"{label} has moved {slips} times. Drop it, shrink it, or pick a fixed time?"


def conflict_frame(items: list[str]) -> str:
    one = len(items) == 1
    it = "it" if one else "them"
    return (f"{' · '.join(items)} now {'overlaps' if one else 'overlap'} an event and no free time is left today. "
            f"Reply remove to take {it} off, or keep to leave {it}.")


def _ladder(entries: list[Entry], frame: Callable[[list[str]], str], legacy: str | None,
            ok_title: Callable[[str], bool] | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if legacy:
        out.append(("legacy", legacy))
    out.append(("safe_frame", frame([name(e, keep=True) for e in entries])))
    if ok_title is not None:
        keep = [e.pointer or not e.title or ok_title(frame([name(e, keep=True)])) for e in entries]
        out.append(("degrade_colliding", frame([name(e, keep=k) for e, k in zip(entries, keep)])))
    out.append(("degrade_all", frame([name(e, keep=False) for e in entries])))
    seen: set[str] = set()
    return [(s, x) for s, x in out if not (x in seen or seen.add(x))]


def plan_ladder(entries: list[Entry], *, legacy: str | None, ok_title=None) -> list[tuple[str, str]]:
    return _ladder(entries, plan_frame, legacy, ok_title)


def conflict_ladder(entries: list[Entry], *, legacy: str | None, ok_title=None) -> list[tuple[str, str]]:
    return _ladder(entries, conflict_frame, legacy, ok_title)


def ping_ladder(e: Entry, ping_kind: str, *, legacy: str | None, minutes: int = 0, slips: int = 0,
                ok_title=None, soft: bool = False, style: str | None = None,
                hint: bool = False) -> list[tuple[str, str]]:
    """``legacy`` is the caller's first-choice text (for an end check: already in the check-in ``style``); the
    fallback frames follow the same style (``style`` / ``hint`` matter for end checks only)."""
    if ping_kind == "start_nudge":
        frame = lambda items: start_frame(items[0], minutes)   # noqa: E731
    elif ping_kind == "ask_shape":
        frame = lambda items: shape_frame(items[0], slips)     # noqa: E731
    else:
        frame = lambda items: end_frame(items[0], soft, style, hint)   # noqa: E731
    return _ladder([e], frame, legacy, ok_title)


def choose(candidates: Iterable[tuple[str, str]], ok: Callable[[str], bool]) -> Rendered:
    """The first candidate ``ok`` (the caller's unchanged validator check) accepts, else ``Rendered(None, None)``."""
    for step, text in candidates:
        if text and ok(text):
            return Rendered(text, step)
    return Rendered(None, None)


# ---------- R6: interrupt offers about WORK-lane items (tick fallback) ----------
# the 2026-12-04 design decision (work details may appear in Ruby's messages) + R6 approval (confirmed 2026-12-05): a
# WORK-lane item may be nudged in normal wording; when the model's wording fails the (unchanged) validator, the tick
# falls back to these deterministic wordings instead of dropping the nudge. They use only the record's own ``title`` and
# its due / start time (never a location or any other field), the lane label and fixed words; then the fixed pointer
# template (no content at all), in a few fixed variants (R6 r2) so two fallbacks on one day need not be the same text
# (the sender refuses a text already delivered that day). Each candidate still goes through the same validator; none
# passing = the tick fails ``validator:<rule>`` exactly as before.
OFFER_STEPS = ("title_due", "pointer", "pointer_alt")
_WHERE = {"mail": "mail", "calendar": "calendar", "todoist": "tasks", "reminders": "tasks", "notes_obsidian": "notes",
          "notes_apple": "notes"}


def _clock(h: int, m: int) -> str:
    return f"{h % 12 or 12}{':%02d' % m if m else ''} {'AM' if h < 12 else 'PM'}"


def _when(item: dict, now) -> tuple[str | None, str]:
    """``(phrase for the title frame or None, pointer-template phrase)`` from the record's own due / start."""
    from datetime import date, datetime
    from .schedule import to_local
    raw = item.get("start") if item.get("source") == "calendar" else item.get("due")
    if not isinstance(raw, str) or not raw:
        return None, "soon"
    today = to_local(now).date()
    try:
        if "T" in raw:
            dt = to_local(datetime.fromisoformat(raw))
            d, at = dt.date(), (None if item.get("all_day") else _clock(dt.hour, dt.minute))
        else:
            d, at = date.fromisoformat(raw[:10]), None
    except ValueError:
        return None, "soon"
    if d < today:
        return "overdue", "today"
    if d == today:
        return (f"today at {at}" if at else "due today"), (f"at {at}" if at else "today")
    if (d - today).days == 1:
        return (f"tomorrow at {at}" if at else "due tomorrow"), "tomorrow"
    return f"due {d.strftime('%a %b')} {d.day}", "soon"


def offer_ladder(item: dict, label: str, now) -> list[tuple[str, str]]:
    """The deterministic wordings for a WORK-lane interrupt offer, most specific first: ``title_due`` (the record's own
    title + due / start phrase), then the pointer template with the record's time phrase, then fixed pointer variants
    ("needs attention", "soon") so a second fallback on one day is not a duplicate."""
    phrase, pp = _when(item, now)
    title = item.get("title")
    out: list[tuple[str, str]] = []
    if isinstance(title, str) and " ".join(title.split()):
        t = " ".join(title.split())[:120]
        out.append(("title_due", f"{t} — {phrase}." if phrase else f"Reminder: {t}."))
    src = str(item.get("source") or "")
    where = _WHERE.get(src) or ("notes" if re.fullmatch(r"notes_[a-z][a-z0-9]{1,23}", src, re.ASCII)
                                else "mail/calendar")   # issue #40: any notes app
    seen = set()
    for i, (who, when) in enumerate(((w, p) for p in dict.fromkeys((pp, "soon")) for w in ("you", "attention"))):
        text = f"A {label} item needs {who} {when} — check {label} {where}."
        if text not in seen:
            seen.add(text)
            out.append(("pointer" if i == 0 else "pointer_alt", text))
    return out
