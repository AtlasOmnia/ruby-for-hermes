"""Elapsed Dream suggestions must leave the live view, including legacy rows."""
from contextlib import closing
from conftest import et
from ruby import judge_tick, store
from test_community_schedule import world, setup


def test_evening_cutoff(world):
    data, _, refs, _ = world
    with closing(store.open_store(data)) as conn:
        def visible(at):
            return {r["ref"] for r in judge_tick.candidate_records(conn, at)[0]} & set(refs)

        assert visible(et(2026, 11, 27, 18, 59)) == set(refs)
        assert not visible(et(2026, 11, 27, 19))
        conn.execute("UPDATE candidates SET expires_at = NULL WHERE source = 'dream_connect'")
        assert not visible(et(2026, 11, 28, 9))
        assert not visible(et(2026, 11, 27, 19, 1))
