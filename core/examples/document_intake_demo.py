"""Run with python -m examples.document_intake_demo. No file or network inputs."""
from datetime import datetime, timezone
from ruby.document_intake import inspect_document


def main():
    now = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
    cases = [
        ("late section", "Background information. " * 300 + "Your hotel reservation is confirmed. "
         "Total including taxes and fees: USD 900.00. Cancel for free until January 4, 2027 at 5:00 PM -05:00."),
        ("return", "Order confirmed. Return by January 3, 2027."),
        ("subscription", "Your subscription will renew on 2027-01-05 for USD 19.00."),
        ("commitment", "I will submit the forms by December 28, 2026."),
        ("tentative", "Maybe I will submit the forms by December 28, 2026."),
        ("conflicting", "Order confirmed. Return by January 3, 2027. Return by January 5, 2027."),
    ]
    for name, text in cases:
        finding = inspect_document(text, now=now, lane="personal", protected=False, consent=True)
        print(name, finding.state, finding.kind, finding.instant or finding.day, finding.usd_minor)


if __name__ == "__main__":
    main()
