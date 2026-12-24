"""Changes are not executed until a separate read confirms the resulting state."""
from copy import deepcopy

from ruby.calendar import protocol as p
from .calendar_fakes import NOW, RUBY_CAL, bid, create_block, request, t


def test_create_requires_a_separate_read(env):
    env.svc.fail[("get", 1)] = 503
    result = env.process(request(p.CREATE, [create_block(1)]), NOW)
    assert result["status"] != "executed"
    assert any(op == "get" for op, _ in env.svc.calls)


def test_move_requires_a_separate_read(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)["status"] == "executed"
    env.svc.fail[("get", env.svc.op_counts.get("get", 0) + 2)] = 503
    result = env.process(request(p.MOVE, [{"block_id": bid(1), "start": t(2), "end": t(2, 30)}]), NOW)
    assert result["status"] != "executed"


def test_delete_requires_a_separate_read(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW)["status"] == "executed"
    env.svc.fail[("get", env.svc.op_counts.get("get", 0) + 2)] = 503
    result = env.process(request(p.REMOVE, [{"block_id": bid(1)}]), NOW)
    assert result["status"] != "executed"


def test_undo_requires_readback(env):
    result = env.process(request(p.CREATE, [create_block(1)]), NOW)
    env.svc.fail[("get", env.svc.op_counts.get("get", 0) + 2)] = 503
    undone = env.process(p.build_undo(result["undo_token"], request_id="undo-0001", now=NOW), NOW)
    assert undone["status"] != "undone"


def test_wrong_calendar_cannot_be_written(env):
    doc = request(p.CREATE, [create_block(1)], calendar_id="other@group.calendar.google.com")
    assert env.process(doc, NOW)["code"] == "never:other_calendar"
    assert not env.svc.writes()


def test_no_grant_means_no_go_and_no_write(env):
    assert env.process(request(p.CREATE, [create_block(1)]), NOW, grant=False)["code"] == "no_grant"
    assert not env.svc.writes()


def test_old_shape_without_optional_keys_still_works(env):
    doc = request(p.CREATE, [create_block(1)])
    assert "evidence_sources" not in doc and "taint" not in doc
    assert env.process(doc, NOW)["status"] == "executed"
    assert all(kw["calendarId"] == RUBY_CAL for _, kw in env.svc.writes())
