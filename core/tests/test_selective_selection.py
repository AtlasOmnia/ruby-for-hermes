"""Selection lane: ``ruby.selective_selection.select`` on synthetic, already-validated, pre-matched records only."""
from __future__ import annotations

import pytest

from ruby.selective_selection import MAX_EVIDENCE, select

NOW = 1_800_000_000


def rec(source="todoist", status="open", at=NOW + 3600, observed=NOW - 60, revision=1, **over):
    r = {"source": source, "lane": "personal", "account": "own_a", "entity": "ent_1", "occurrence": "occ_1",
         "status": status, "at": at, "observed": observed, "revision": revision, "coverage": "complete",
         "origin": "synthetic"}
    r.update(over)
    return r


TARGET = rec(source="calendar", status="confirmed")


def test_no_matches_is_empty_tuple():
    assert select(TARGET, []) == ()
    assert select(TARGET, ()) == ()


def test_single_match_returns_same_reference():
    e = rec()
    out = select(TARGET, [e])
    assert out == (e,) and out[0] is e and isinstance(out, tuple)


def test_latest_revision_per_source_in_lexical_source_order():
    t1, t2 = rec("todoist", revision=1, observed=NOW - 300), rec("todoist", revision=2, observed=NOW - 100)
    r1 = rec("reminders", revision=5, observed=NOW - 50)
    out = select(TARGET, [t2, r1, t1])
    assert out == (r1, t2) and out[0] is r1 and out[1] is t2


def test_moved_occurrence_higher_revision_new_at_wins():
    old, moved = rec(at=NOW + 3600, revision=1, observed=NOW - 400), rec(at=NOW + 7200, revision=2, observed=NOW - 10)
    assert select(TARGET, [moved, old]) == (moved,)


def test_identical_repeat_uses_latest_observation():
    a, b = rec(observed=NOW - 300), rec(observed=NOW - 20)
    out = select(TARGET, [b, a])
    assert out[0] is b
    out = select(TARGET, [a, b])
    assert out[0] is b


def test_exact_duplicate_returns_first_reference():
    a, b = rec(), rec()
    assert select(TARGET, [a, b])[0] is a


def test_equal_observed_higher_revision_allowed():
    lo, hi = rec(revision=1, observed=NOW - 5), rec(revision=2, observed=NOW - 5, status="done")
    assert select(TARGET, [lo, hi]) == (hi,)


@pytest.mark.parametrize("change", [{"status": "cancelled"}, {"at": NOW + 1}, {"entity": "ent_2"}])
def test_same_revision_conflict_is_ambiguous(change):
    assert select(TARGET, [rec(), rec(observed=NOW - 10, **change)]) is None


def test_higher_revision_observed_earlier_is_ambiguous():
    newer_rev_older_obs = rec(revision=3, observed=NOW - 500)
    older_rev_newer_obs = rec(revision=2, observed=NOW - 100)
    assert select(TARGET, [newer_rev_older_obs, older_rev_newer_obs]) is None


def test_mixed_latest_statuses_across_sources_is_ambiguous():
    assert select(TARGET, [rec("todoist", status="open"), rec("reminders", status="done")]) is None


def test_stale_lower_revision_status_does_not_count_as_mixed():
    old = rec("todoist", status="done", revision=1, observed=NOW - 300)
    new = rec("todoist", status="open", revision=2, observed=NOW - 100)
    rem = rec("reminders", status="open")
    assert select(TARGET, [old, new, rem]) == (rem, new)


def test_target_status_is_not_compared():
    e = rec("todoist", status="cancelled")
    assert select(rec(source="calendar", status="confirmed"), [e]) == (e,)


def test_limit_enforced():
    ok = [rec(observed=NOW - 900 + i) for i in range(MAX_EVIDENCE)]
    assert MAX_EVIDENCE == 32
    assert select(TARGET, ok)[0] is ok[-1]
    assert select(TARGET, ok + [rec()]) is None


@pytest.mark.parametrize("bad", [None, "x", {"a": 1}, [None], [["todoist"]], [rec(source="mail")],
                                 [rec(revision=True)], [rec(observed="1")], [rec(revision=0)], [{"source": "todoist"}]])
def test_malformed_evidence_rejected(bad):
    assert select(TARGET, bad) is None


def test_does_not_mutate_inputs():
    ev = [rec(revision=2, observed=NOW - 1), rec(revision=1, observed=NOW - 9)]
    snap = [dict(x) for x in ev]
    select(TARGET, ev)
    assert ev == snap
