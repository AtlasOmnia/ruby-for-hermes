"""Fictional check-in inputs for the offline replay. Not a provider or a scheduled job.

The caller owns a disposable store and invokes tick.run for each synthetic slot.
A return is explicitly registered, never inferred from a message or a hotel quote.
"""
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256

from . import detection, interruptions, responsibilities as ledger


def hotel_feed(frame, now):
    item = detection.Confirmation("personal", False, 1, frame["body"])
    def read():
        if frame["event"] == "lost":
            raise OSError("synthetic coverage unavailable")
        return (item,)

    feed = detection.PracticeFeed(b"fiction!" * 4, "practice", 1, lambda: True, read)

    def snapshot(keys):
        booking = feed.extract(item, now)
        if not frame["quote"] or not booking or booking.signal.key not in keys:
            return {}
        signal = booking.signal
        fields = frame["quote"].copy()
        checked = now - timedelta(minutes=fields.pop("age_minutes", 0))
        handled = fields.pop("handled", False)
        quote = replace(booking.rate, source="synthetic-quote", **fields)
        proof = interruptions.Evidence(signal.key, signal.revision, signal.evidence, handled,
                                       95, quote, checked, now + timedelta(minutes=10))
        return {signal.key: proof}

    policy = interruptions.Policy(frame["confidence"], frame["minimum"])
    feed.review = interruptions.Review(policy, snapshot, lambda: now)
    return feed


def purchase_check(conn, frame, now):
    """Use the same durable shadow ledger for an explicit synthetic return window."""
    if not conn.in_transaction:
        raise RuntimeError("expected a disposable transaction")
    scope = sha256(b"fictional-return-account").hexdigest()
    key = ledger.Key(scope, sha256(frame["purchase"].encode()).hexdigest(), True)
    stamp = int(now.timestamp())
    deadline = int(datetime.fromisoformat(frame["cutoff"]).timestamp())
    evidence = sha256((frame["purchase"] + frame["cutoff"]).encode()).hexdigest()
    registered = False
    if frame["event"] == "register":
        check = int(datetime.fromisoformat(frame["next_check"]).timestamp())
        registered = ledger.observe(conn, ledger.Signal(key, 1, evidence, stamp, check, deadline), now=stamp)
    ledger.purge(conn, scope, shadow=True, now=stamp)
    if frame["event"] == "returned":
        for signal in ledger.due(conn, scope, shadow=True, now=stamp):
            if signal.key == key and signal.evidence == evidence:
                ledger.finish(conn, key, revision=signal.revision, reason="handled")
    return registered, len(ledger.due(conn, scope, shadow=True, now=stamp))
