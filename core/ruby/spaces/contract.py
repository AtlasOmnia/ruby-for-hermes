"""Trusted adapter context, never decoded from user-supplied JSON."""
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

CONTRACT = "ruby-spaces/v1"


@dataclass(frozen=True, slots=True)
class Context:
    data: Path
    actor: str
    caller: str
    session: str
    event: str
    clock: Callable[[], int]
    # Set by the service alone while it works on a used-up ticket: the review binding the ticket was accepted under.
    admitted: str | None = field(default=None, repr=False)
    # Only the authenticated Controls parent can attach a consumed, process-local first review.
    first_review: dict | None = field(default=None, repr=False)
