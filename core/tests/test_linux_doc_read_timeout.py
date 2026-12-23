"""docs/LINUX.md, the scan's ``read_timeout`` row, matches the observer's limits (review 'rest' F6).

One worker process serves the whole read of a store: its wall clock, CPU limit and SQLite step counter cover every
query of that read together, and the first read of a store gets three times each. The row used to say "per question".
"""
from __future__ import annotations

from conftest import REPO
from ruby import sqlite_observer as so

DOC = REPO.parent / "docs" / "LINUX.md"


def test_the_read_timeout_row_says_the_limits_cover_each_read_of_a_store():
    [row] = [line for line in DOC.read_text(encoding="utf-8").splitlines() if line.startswith("| `read_timeout` |")]
    assert ("five seconds, three CPU seconds and twenty million SQLite steps for each read of a store, three times "
            "that for the first read") in row, row
    assert "per question" not in row


def test_the_numbers_in_the_row_are_the_workers_own():
    src = so.__loader__.get_source(so.__name__)
    assert "signal.alarm(5 * SCALE)" in src
    assert "resource.setrlimit(resource.RLIMIT_CPU, (3 * SCALE, 3 * SCALE))" in src
    assert "steps > 20000 * SCALE" in src and "set_progress_handler(bound, 1000)" in src
    assert so._LONG == 3
