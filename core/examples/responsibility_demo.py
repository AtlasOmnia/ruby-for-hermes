"""Fictional watch lifecycle; run from core: python -m examples.responsibility_demo."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ruby import responsibilities as watches, store


def main():
    key = watches.Key("a" * 64, "b" * 64, shadow=True)
    booking = watches.Signal(key, 1, "c" * 64, 100, 120, 200)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "practice.db"
        with closing(store.connect(path)) as db:
            store.migrate(db)
            print("Watch created:", watches.observe(db, booking, now=100))
            print("Duplicate accepted:", watches.observe(db, booking, now=101))
        with closing(store.connect(path)) as db:
            print("Due after reopening:", len(watches.due(db, key.scope, shadow=True, now=120)))
            updated = replace(booking, revision=2, checked_at=120, next_check=140)
            print("Updated:", watches.observe(db, updated, now=120))
            print("Stale closure accepted:", watches.finish(db, key, revision=1, reason="handled"))
            print("Current closure accepted:", watches.finish(db, key, revision=2, reason="handled"))
            print("Reopened by replay:", watches.observe(db, booking, now=135))
            print("Remaining due:", len(watches.due(db, key.scope, shadow=True, now=140)))


if __name__ == "__main__":
    main()
