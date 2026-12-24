"""The real Ruby queue builder and executor worker agree without changing queue v1."""
from datetime import timedelta
from ruby.calendar import worker, queue, protocol as p
from ruby.dayplan import calq
from .calendar_fakes import NOW, RUBY_CAL, bid, grant_for


def test_real_queue_builder_through_worker_create_move_remove(env):
    cfg = {"calendar_id": RUBY_CAL, "queue_root": env.qroot, "data_dir": env.data,
           "budgets": dict(worker.apply.DEFAULT_BUDGETS), "hold_file": env.hold, "stop_file": env.stop,
           "grant_sources": env.authority.sources, "standing_policies": frozenset(),
           "time_zone": env.authority.time_zone}
    block = {"block_id": bid(1), "start": NOW + timedelta(hours=1), "end": NOW + timedelta(hours=1, minutes=30),
             "title_ref": "todoist:T100", "title_policy": "task"}
    for seq, action, body in [(1, p.CREATE, block),
                              (2, p.MOVE, {"block_id": bid(1), "start": NOW + timedelta(hours=2),
                                           "end": NOW + timedelta(hours=2, minutes=30)}),
                              (3, p.REMOVE, {"block_id": bid(1)})]:
        doc = calq.build(action, [body], calendar_id=RUBY_CAL, origin_lane="personal", now=NOW, seq=seq,
                         evidence_sources=["dayplan", "todoist"])
        queue.enqueue(env.qroot, doc)
        # No go/grant: the request must not be run. The earlier tests prove refusal;
        # this journey supplies the exact separately issued reply grant.
        grant_for(env.qroot, doc)
        result = worker.drain(cfg, now=NOW, service_factory=lambda c: env.svc, resolver_factory=lambda c: None)
        assert result == {"executed": 1}
        response = queue.load(env.qroot / "responses" / (doc["request_id"] + ".json"))
        assert response["status"] == "executed" and response["ok"] is True
        if action == p.CREATE:
            assert next(iter(env.svc.live().values()))["summary"] == "Ruby — focus block"
    assert not env.svc.live()
