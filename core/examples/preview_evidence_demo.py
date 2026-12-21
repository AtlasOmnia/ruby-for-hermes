"""Fictional, fixed-clock demonstration. Run from core with -m examples.preview_evidence_demo."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
import sqlite3

from ruby import extract, judge_tick, personal, store
from ruby.preview_cycle import Grant, Record
from ruby.preview_evidence import Binding, Block, Selection, Snapshot, project


def main():
    at = datetime(2027, 1, 6, 14, tzinfo=timezone.utc)
    now = int(at.timestamp())
    grant = Grant("ruby", "demo", 1, ("native", "calendar"))
    # Independently scheduled by the fictional user, not an item annotation.
    calendar = (Block(grant, "explicit_user", now - 900, now + 1800, "family"),)
    scan = dict(kind="commitment", lane="personal", text="Review checklist", due=None,
                source_profile="ruby", session_ref="sample", message_ref="one", confidence=.93, local_only=True)
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as pool:
        pool.row_factory = sqlite3.Row
        store.migrate(pool)
        extract._commit(pool, "ruby", [scan], None, at, "sample", 7)
        row, = judge_tick.candidate_records(pool, at)[0]
    native = dict(id="task", topic="work", observed=now, due=None, cents=None,
                  verified=True, routine=True, status="ready")
    record = Record("ruby", "demo", 2, None, native=native)
    binding = Binding(grant, row.copy(), "task", 2, now, now + 300, record, True)
    current = Snapshot(grant, (binding,), calendar)
    plan = Selection(grant, lambda: current, lambda: now)
    assert plan.eligible(row)
    with closing(sqlite3.connect(":memory:")) as db:
        personal.confirm(db, grant.profile, now, personal.propose("Defer routine work during family time"))
        timing = personal.decide(db, grant.profile, now, plan.lookup(row))["timing"]
        assert timing == "defer"
        print("Active user block, verified routine, confirmed no deadline:", timing)
    assert project(row, replace(current, blocks=()), now).item is None
    assert not project(row, replace(current, entries=(replace(binding, absence_confirmed=False),)), now).eligible
    print("Missing context: no advice; unconfirmed deadline absence: withheld")
    done = replace(record, native=dict(native, status="resolved"), revision=3)
    current = replace(current, entries=(replace(binding, record=done, revision=3),))
    assert plan.grant() is None
    assert not Selection(grant, lambda: current, lambda: now).eligible(row)
    print("Resolution: previous selection invalidated; new selection excluded")


if __name__ == "__main__":
    main()
