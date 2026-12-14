"""End-check reply handling → next placement decision (spec docs/design/s16-day-driver.md §3 steps 3-5, §11a.4).

Pure: returns a ``Decision`` with text-free action intents only (ids, refs, times, dates, a title policy) — never a
title, task text or message. Executors (optional assistant's calendar apply job, ``ruby-hands``) and wording are later slices.

Replies (``REPLIES``) and outcomes:

- ``done``      → ``close``: ``calendar.block.complete`` (executor renames "✓ …"); no slip.
- ``skip``      → ``drop``: ``calendar.block.remove``; Todoist untouched; no slip.
- ``+30``       → ``extend``: same block, end = max(end, now↑) + 30 when that stretch is free (no slip);
                  else a 30-min ``move`` to the next free slot today (a slip) or ``ask_tomorrow``.
- ``later``     → ``move`` to the next free slot today, same duration (a slip); none left → ``ask_tomorrow``
                  (no Todoist push without an explicit ``tomorrow``).
- ``tomorrow``  → ``push_tomorrow``: ``calendar.block.remove`` + ``todoist.reschedule`` due = day + 1 (a slip).
- no reply      → ``move`` to the next free slot today only (a slip); none → ``leave`` (no intents; never a
                  Todoist push — §11a.4).

Escalation (§3.5): a block already moved ``SLIP_LIMIT`` (3) times never gets a 4th move — any outcome that would
move it returns ``ask_shape`` (drop / shrink / fixed time) with no intents. ``done``/``skip`` and a contiguous
``+30`` extension are not moves and are always honoured.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from .placer import Busy, PlacerConfig, is_free, next_free_slot, round_up
from .schema import TITLE_POINTER_ONLY, TITLE_TASK, require_aware

REPLIES = ("done", "+30", "later", "tomorrow", "skip", None)
ACTIONS = ("calendar.block.complete", "calendar.block.move", "calendar.block.remove", "todoist.reschedule")
KINDS = ("close", "drop", "extend", "move", "push_tomorrow", "ask_tomorrow", "leave", "ask_shape")
SLIP_LIMIT = 3
EXTEND_MINUTES = 30


@dataclass(frozen=True)
class PlannedBlock:
    block_id: str
    ref: str
    start: datetime
    end: datetime
    slips: int = 0
    pointer_only: bool = False


@dataclass(frozen=True)
class DayContext:
    day: date
    tz: tzinfo
    events: tuple[Busy, ...] = ()        # calendar events (busy/free), travel buffers applied by the placer
    other_blocks: tuple[Busy, ...] = ()  # Ruby's other blocks today (pass buffer_minutes=config.min_gap_minutes)
    config: PlacerConfig = PlacerConfig()


@dataclass(frozen=True)
class Intent:
    action: str
    ref: str
    block_id: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    due: date | None = None
    title_policy: str = TITLE_TASK


@dataclass(frozen=True)
class Decision:
    kind: str
    slips: int
    intents: tuple[Intent, ...] = ()


def end_check_kind(block: PlannedBlock) -> str:
    """Which question the end check asks: the normal quick replies, or the shape question after 3 moves."""
    return "ask_shape" if block.slips >= SLIP_LIMIT else "end_check"


def _policy(block: PlannedBlock) -> str:
    return TITLE_POINTER_ONLY if block.pointer_only else TITLE_TASK


def _intent(block: PlannedBlock, action: str, **kw) -> Intent:
    return Intent(action=action, ref=block.ref, block_id=None if action == "todoist.reschedule" else block.block_id,
                  title_policy=_policy(block), **kw)


def _move(block: PlannedBlock, minutes: int, now: datetime, ctx: DayContext, none_kind: str) -> Decision:
    if block.slips >= SLIP_LIMIT:
        return Decision("ask_shape", block.slips)
    slot = next_free_slot(minutes, day=ctx.day, tz=ctx.tz, events=ctx.events + ctx.other_blocks, now=now,
                          config=ctx.config)
    if slot is None:
        return Decision(none_kind, block.slips)
    return Decision("move", block.slips + 1, (_intent(block, "calendar.block.move", start=slot[0], end=slot[1]),))


def decide(block: PlannedBlock, reply: str | None, *, now: datetime, ctx: DayContext) -> Decision:
    """Next placement decision for ``block`` after its end check got ``reply`` (None = no reply)."""
    if reply not in REPLIES:
        raise ValueError(f"unknown end-check reply: {reply!r}")
    require_aware(now, "now")
    require_aware(block.start, "block start")
    require_aware(block.end, "block end")
    if reply == "done":
        return Decision("close", block.slips, (_intent(block, "calendar.block.complete"),))
    if reply == "skip":
        return Decision("drop", block.slips, (_intent(block, "calendar.block.remove"),))
    if reply == "tomorrow":
        if block.slips >= SLIP_LIMIT:
            return Decision("ask_shape", block.slips)
        return Decision("push_tomorrow", block.slips + 1,
                        (_intent(block, "calendar.block.remove"),
                         _intent(block, "todoist.reschedule", due=ctx.day + timedelta(days=1))))
    if reply == "+30":
        from_ = max(block.end, round_up(now, day=ctx.day, tz=ctx.tz, config=ctx.config))
        new_end = from_ + timedelta(minutes=EXTEND_MINUTES)
        if is_free(block.end, new_end, day=ctx.day, tz=ctx.tz, events=ctx.events + ctx.other_blocks,
                   config=ctx.config):
            return Decision("extend", block.slips,
                            (_intent(block, "calendar.block.move", start=block.start, end=new_end),))
        return _move(block, EXTEND_MINUTES, now, ctx, "ask_tomorrow")
    minutes = max(1, int((block.end - block.start).total_seconds() // 60))
    if reply == "later":
        return _move(block, minutes, now, ctx, "ask_tomorrow")
    return _move(block, minutes, now, ctx, "leave")  # no reply: today only, never a Todoist push
