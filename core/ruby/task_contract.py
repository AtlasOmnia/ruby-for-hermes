"""Task-list seam v1. Declarations and pure checks only; nothing is wired to a provider.

Trusted adapters supply capabilities, source/account-scoped identity, and read outcomes.
Registration is not permission. Existing collector records/refs and Hands requests stay
unchanged; adapters translate at the edge rather than pretending another list is Todoist.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date, datetime
from typing import Literal, Protocol, runtime_checkable

CONTRACT = "ruby-task-contract/v1"
ReadState = Literal["complete", "partial", "failed"]


def _flags(value) -> None:
    if any(type(getattr(value, f.name)) is not bool for f in fields(value)):
        raise ValueError("capabilities require booleans")


@dataclass(frozen=True)
class TaskCapabilities:
    """Minimum first, optional extras second. All default off; never imply consent.

    complete_open_set means the adapter can return ALL open tasks for exactly one
    source/account, not merely today's window. finished_status is positive evidence;
    neither a capped result nor a window may vouch for a missing task.
    """
    read_open: bool = False
    stable_ids: bool = False
    titles: bool = False
    privacy: bool = False
    read_outcome: bool = False
    due_dates: bool = False
    priorities: bool = False
    complete_open_set: bool = False
    finished_status: bool = False
    reread: bool = False
    change_day_only: bool = False
    verify_change: bool = False
    undo_24h: bool = False
    deadline_state: bool = False

    def __post_init__(self):
        _flags(self)


def task_reason(capabilities: TaskCapabilities) -> str | None:
    """Minimum missing capability, or None. A selected but refused source never falls back."""
    for name in ("read_open", "stable_ids", "titles", "privacy", "read_outcome"):
        if not getattr(capabilities, name):
            return "task:" + name + "_required"
    return None


def change_reason(capabilities: TaskCapabilities, *, permitted: bool, user_replied: bool) -> str | None:
    """Capability/choice preflight only, NOT an execution grant or a drift/deadline check."""
    if permitted is not True:
        return "task:change_not_permitted"
    if user_replied is not True:
        return "task:reply_required"
    why = task_reason(capabilities)
    if why:
        return why
    if not all(getattr(capabilities, name) for name in
               ("reread", "change_day_only", "verify_change", "undo_24h", "deadline_state")):
        return "task:change_unsupported"
    return None


@dataclass(frozen=True)
class Task:
    """A stable id within TaskRead.source. Titles/privacy come from the reader, never a model.

    due=None needs the user's day-scoped selection, not an invented due date. revision is
    the adapter's opaque re-read comparison token. Unknown deadline state refuses moves;
    'none' is positive evidence of no deadline, not a missing provider field.
    """
    id: str
    title: str
    lane: Literal["personal", "business", "work"]
    local_only: bool = False
    due: date | datetime | None = None
    priority: Literal["p1", "p2", "p3", "p4"] | None = None
    finished: bool | None = None
    revision: str | None = None
    deadline_state: Literal["unknown", "none", "date"] = "unknown"
    deadline: date | None = None

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip() or not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("task id and title required")
        if self.lane not in ("personal", "business", "work") or type(self.local_only) is not bool:
            raise ValueError("task privacy required")
        if self.due is not None and not isinstance(self.due, date):
            raise ValueError("invalid due")
        if isinstance(self.due, datetime) and self.due.utcoffset() is None:
            raise ValueError("aware due required")
        if self.priority not in (None, "p1", "p2", "p3", "p4") or (self.finished is not None and type(self.finished) is not bool):
            raise ValueError("invalid optional task field")
        if self.revision is not None and (not isinstance(self.revision, str) or not self.revision):
            raise ValueError("invalid revision")
        if self.deadline_state not in ("unknown", "none", "date"):
            raise ValueError("invalid deadline state")
        if (type(self.deadline) is date) != (self.deadline_state == "date") or (
                self.deadline_state != "date" and self.deadline is not None):
            raise ValueError("invalid deadline")


@dataclass(frozen=True)
class TaskRead:
    """complete empty != failed. Partial items may be displayed, never treated as completion.

    source is a stable, account-scoped identifier (reuse existing source/ref namespaces).
    complete describes this read's declared scope; windowed=True is positive evidence
    only even when that window was fully read. No failed result carries usable items.
    """
    source: str
    state: ReadState
    items: tuple[Task, ...]
    windowed: bool = False

    def __post_init__(self):
        if not isinstance(self.source, str) or not self.source or self.state not in ("complete", "partial", "failed"):
            raise ValueError("invalid task read")
        if type(self.windowed) is not bool or not isinstance(self.items, tuple) or not all(isinstance(i, Task) for i in self.items):
            raise ValueError("invalid task read items")
        if len({i.id for i in self.items}) != len(self.items) or (self.state == "failed" and self.items):
            raise ValueError("ambiguous task read")

    def can_infer_absence(self, capabilities: TaskCapabilities, *, source: str) -> bool:
        """Only this exact source's complete open set can vouch for absence, never another list's."""
        return (self.state == "complete" and not self.windowed and capabilities.complete_open_set
                and task_reason(capabilities) is None and self.source == source)


@runtime_checkable
class TaskReader(Protocol):
    source: str
    capabilities: TaskCapabilities

    def read_open(self, *, now: datetime) -> TaskRead:
        """Return bounded open tasks plus an explicit outcome; no implicit writer permission."""
        ...


@dataclass(frozen=True)
class ChangeResult:
    """Only 'verified' may be described as changed. Unknown is never blindly retried.

    A verified result must carry the durable undo reference and its expiry; the adapter
    guarantees a 24-hour undo window and checks drift again at undo time.
    """
    state: Literal["verified", "refused", "failed", "unknown"]
    undo_ref: str | None = None
    undo_until: datetime | None = None

    def __post_init__(self):
        if self.state not in ("verified", "refused", "failed", "unknown"):
            raise ValueError("invalid change state")
        if self.state == "verified" and (not isinstance(self.undo_ref, str) or not self.undo_ref
                or not isinstance(self.undo_until, datetime) or self.undo_until.utcoffset() is None):
            raise ValueError("verified change needs undo")


@runtime_checkable
class TaskChanger(Protocol):
    """Separate optional interface, implemented only by the permission-scoped executor.

    change_day re-reads and compares expected_revision immediately before writing, checks
    the known deadline, changes ONLY the day, and reads back before returning verified.
    grant is an existing issuer/Hands grant from the verified user's reply, never a model
    boolean. Connecting a reader, having a capability, or passing preflight grants nothing.
    Work/local-only write prohibitions, budgets, hold, taint and rollback rules still apply.
    """
    def reread(self, task_id: str, *, now: datetime) -> Task | None:
        """Raise on read failure; None means positively absent, never couldn't read."""
        ...

    def change_day(self, task_id: str, *, day: date, expected_revision: str, grant: object,
                   now: datetime) -> ChangeResult:
        ...

    def undo(self, undo_ref: str, *, grant: object, now: datetime) -> Literal["verified", "refused", "failed", "unknown"]:
        ...
