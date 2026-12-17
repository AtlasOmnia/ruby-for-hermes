"""Offline hotel comparison. A match is a review candidate, never authority to send or book.

Callers supply verified, normalized rates for the same party. Terms must encode all
remaining constraints (occupancy, room class, payment, perks and cancellation fees).
Missing or ambiguous evidence must not be normalized into a shared placeholder.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

MAX_AGE = timedelta(minutes=15)


@dataclass(frozen=True)
class Rate:
    property_id: str
    arrive: date
    depart: date
    guests: int
    beds: str
    terms: str
    currency: str
    total_minor: int
    all_in: bool
    cancel_by: datetime | None  # exclusive end of free cancellation
    source: str

    def stay(self):
        return self.property_id, self.arrive, self.depart, self.guests, self.beds, self.terms, self.currency

    def complete(self) -> bool:
        return (
            self.all_in is True and type(self.total_minor) is int and self.total_minor > 0
            and type(self.guests) is int and self.guests > 0
            and type(self.arrive) is date and type(self.depart) is date and self.arrive < self.depart
            and all(type(s) is str and s and s == s.strip() and s.isprintable()
                    for s in (self.property_id, self.beds, self.terms, self.currency, self.source))
            and len(self.currency) == 3 and self.currency.isascii()
            and self.currency.isalpha() and self.currency.isupper()
            and _aware(self.cancel_by)
        )


@dataclass(frozen=True)
class Comparison:
    savings_minor: int
    currency: str
    decide_by: datetime
    sources: tuple[str, str]


def _aware(value) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def compare(booked: Rate, offer: Rate, *, now: datetime, checked_at: datetime,
            valid_until: datetime, handled: bool, minimum_minor: int) -> Comparison | None:
    """Compare one quote using the observation time and expiry bound to that quote."""
    if handled is not False or type(minimum_minor) is not int or minimum_minor < 0:
        return None
    if not booked.complete() or not offer.complete() or booked.stay() != offer.stay():
        return None
    if booked.source == offer.source or not all(map(_aware, (now, checked_at, valid_until))):
        return None
    if booked.cancel_by is None or offer.cancel_by is None:
        return None
    # Rate cutoffs use property-local time. Exclude stays already in progress.
    if booked.cancel_by.date() > booked.arrive or offer.cancel_by.date() > offer.arrive:
        return None
    # Compare instants, including across a repeated local hour.
    current, seen, expires, original, replacement = (
        t.astimezone(timezone.utc) for t in (now, checked_at, valid_until, booked.cancel_by, offer.cancel_by)
    )
    if replacement < original or not timedelta(0) <= current - seen < MAX_AGE:
        return None
    savings = booked.total_minor - offer.total_minor
    deadline = min(original, expires)
    if current >= deadline or savings < max(1, minimum_minor):
        return None
    return Comparison(savings, booked.currency, deadline, (booked.source, offer.source))
