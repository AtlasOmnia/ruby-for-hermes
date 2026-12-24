"""Terminal setup and removal acceptance; no account or credential fixture."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from ruby.calendar import apply, protocol as p
from .calendar_fakes import NOW, RUBY_CAL, bid, create_block, request


def test_remove_all_leaves_foreign_events_and_other_calendars(env):
    from ruby.calendar.setup import remove_all
    env.process(request(p.CREATE, [create_block(1)]), NOW)
    env.svc.seed(RUBY_CAL, {"id": "foreign", "summary": "Other event"})
    env.svc.seed("other@group.calendar.google.com", {"id": "other", "summary": "Other calendar"})
    assert remove_all(env.conn, env.ctx, now=NOW) == {"removed": 1, "unconfirmed": 0, "refused": 0}
    assert set(env.svc.live()) == {"foreign"}
    assert env.svc.live("other@group.calendar.google.com")


def test_remove_all_refuses_event_that_lost_ownership(env):
    from ruby.calendar.setup import remove_all
    env.process(request(p.CREATE, [create_block(1)]), NOW)
    eid = next(iter(env.svc.live()))
    env.svc.external_edit(RUBY_CAL, eid, extendedProperties={})
    assert remove_all(env.conn, env.ctx, now=NOW)["refused"] == 1
    assert env.svc.live()


def test_remove_all_does_not_claim_an_unverified_delete(env):
    from ruby.calendar.setup import remove_all
    env.process(request(p.CREATE, [create_block(1)]), NOW)
    env.svc.fail[("get", env.svc.op_counts.get("get", 0) + 2)] = 503
    assert remove_all(env.conn, env.ctx, now=NOW)["unconfirmed"] == 1


def test_create_calendar_needs_explicit_separate_permission(tmp_path):
    from ruby.calendar.setup import create
    calls = []
    svc = SimpleNamespace(calendars=lambda: SimpleNamespace(insert=lambda **kw: calls.append(kw)))
    with pytest.raises(ValueError, match="write_permission_required"):
        create(tmp_path, svc, zone="UTC", allow=False)
    assert not calls


def test_not_set_up_is_plain(tmp_path):
    from ruby.calendar.setup import status
    assert status(tmp_path) == {"state": "not_set_up", "message": "No Ruby calendar is set up; nothing will be added."}
