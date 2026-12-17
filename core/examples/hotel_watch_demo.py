"""Run from core with python -m examples.hotel_watch_demo. No network or user data."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from ruby.hotel_watch import Rate, compare


def main():
    now = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)
    booked = Rate("demo-hotel", date(2027, 1, 9), date(2027, 1, 12), 4, "2 queens",
                  "standard-breakfast-pay-at-property", "USD", 90000, True,
                  now + timedelta(days=2), "demo-confirmation")
    quote = replace(booked, total_minor=71400, source="demo-quote")
    print("Fictional hotel comparison | practice only")
    for label, rate, handled in [
        ("Nonrefundable", replace(quote, cancel_by=None), False),
        ("One bed", replace(quote, beds="1 king"), False),
        ("Equivalent", quote, False),
        ("Already handled", quote, True),
    ]:
        result = compare(booked, rate, now=now, checked_at=now, valid_until=now + timedelta(minutes=15),
                         handled=handled, minimum_minor=2500)
        if result is None:
            print(f"{label}: no suggestion")
        else:
            dollars, cents = divmod(result.savings_minor, 100)
            print(f"{label}: save {result.currency} {dollars}.{cents:02d} including taxes and fees. "
                  f"Review before {result.decide_by.isoformat()}. Sources: {', '.join(result.sources)}")


if __name__ == "__main__":
    main()
