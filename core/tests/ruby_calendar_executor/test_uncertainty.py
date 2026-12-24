"""An uncertain write is never retried under a fresh request or free budget."""
from ruby.calendar import journal, protocol as p
from .calendar_fakes import NOW, bid, create_block, request
from datetime import timedelta


def test_unverified_insert_keeps_its_identity_and_spends_budget(env):
    env.svc.fail[("get", 1)] = 503
    first = env.process(request(p.CREATE, [create_block(1)]), NOW)
    assert first["status"] == "failed"
    assert journal.get_block(env.conn, bid(1)) is not None
    assert journal.budget_used(env.conn, p.CREATE, NOW - timedelta(hours=24)) == 1
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)["code"] == "duplicate_block"
    assert len([op for op, _ in env.svc.calls if op == "insert"]) == 1
