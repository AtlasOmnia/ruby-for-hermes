"""S14.3 transient-offline resilience: router wait keeps polling an offline router with bounded backoff until the
caller's deadline (or an optional offline grace), one transport retry before any response, tick offline grace +
telemetry, dream model stages re-gate and retry once. Invented data only; FakeTransport + FakeClock, no network.
"""
from __future__ import annotations

import http.client
import json

import pytest

from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import judge, router, store, tick

import test_dream as td
import test_tick_judge as ttj

SCHEMA = {"type": "object", "required": ["items"], "additionalProperties": False,
          "properties": {"items": {"type": "array"}}}
MSGS = [{"role": "user", "content": "x"}]
READY_MODELS = (200, models_doc([(MODEL, "loaded")]))
FREE_SLOTS = [(200, slots_doc([False]))]
OK_DOC = (200, completion_doc({"items": []}))


def client(script, **over):
    clock = FakeClock()
    t = FakeTransport(script, clock=clock)
    c = router.Router({"model": MODEL, "poll_interval_s": 30, **over}, transport=t, clock=clock.monotonic,
                      sleep=clock.sleep)
    return c, t, clock


def after_response(exc):
    exc.ruby_phase = "response"
    return exc


# ---------- router.wait_ready ----------

def test_offline_then_ready_within_deadline_is_ok():
    c, t, clock = client({"GET /models": [OSError("connect"), OSError("connect"), READY_MODELS],
                          "GET /slots": FREE_SLOTS})
    res = c.wait_ready(600)
    assert res.outcome == "ok" and res.polls == 3 and res.offline_retries == 2
    assert res.wait_ms == int(sum(clock.sleeps) * 1000) > 0
    assert res.last_error == "connect"


def test_offline_past_deadline_is_offline():
    c, t, clock = client({"GET /models": [OSError("connect")]})
    res = c.wait_ready(60)
    assert res.outcome == "offline" and res.error == "connect"
    assert res.polls > 2 and res.offline_retries == res.polls - 1
    assert abs(sum(clock.sleeps) - 60) < 1e-6 and res.wait_ms == 60000


def test_offline_backoff_is_bounded():
    c, t, clock = client({"GET /models": [OSError("connect")]})
    c.wait_ready(600)
    assert clock.sleeps[0] <= 2 and max(clock.sleeps) <= router.OFFLINE_BACKOFF_MAX_S <= 30
    assert clock.sleeps == sorted(clock.sleeps[:-1]) + clock.sleeps[-1:]  # non-decreasing until the last (capped)


def test_backoff_never_exceeds_poll_interval():
    c, t, clock = client({"GET /models": [OSError("connect")]}, poll_interval_s=1)
    c.wait_ready(20)
    assert max(clock.sleeps) <= 1


def test_non_200_models_is_transient_offline():
    c, t, clock = client({"GET /models": [(503, None), READY_MODELS], "GET /slots": FREE_SLOTS})
    res = c.wait_ready(60)
    assert res.outcome == "ok" and res.offline_retries == 1 and res.last_error == "models_http_503"


def test_remote_disconnected_poll_is_transient():
    c, t, clock = client({"GET /models": [http.client.RemoteDisconnected("closed"), READY_MODELS],
                          "GET /slots": FREE_SLOTS})
    assert c.wait_ready(60).outcome == "ok"


def test_offline_grace_caps_the_offline_part_of_the_wait():
    c, t, clock = client({"GET /models": [OSError("connect")]})
    res = c.wait_ready(1500, offline_grace_s=90)
    assert res.outcome == "offline" and 0 < sum(clock.sleeps) <= 90


def test_offline_grace_zero_is_one_shot():
    c, t, clock = client({"GET /models": [OSError("connect")]})
    res = c.wait_ready(1500, offline_grace_s=0)
    assert res.outcome == "offline" and res.polls == 1 and clock.sleeps == []


def test_model_missing_is_unchanged():
    c, t, clock = client({"GET /models": [(200, models_doc([("other/model", "loaded")]))]})
    res = c.wait_ready(600)
    assert res.outcome == "model_missing" and res.polls == 1 and clock.sleeps == []


def test_busy_wait_still_uses_poll_interval_after_offline_recovers():
    c, t, clock = client({"GET /models": [OSError("connect"), READY_MODELS],
                          "GET /slots": [(200, slots_doc([True])), (200, slots_doc([False]))]})
    res = c.wait_ready(600)
    assert res.outcome == "ok" and clock.sleeps[1] == 30


# ---------- one transport retry ----------

def test_transport_error_retried_once_before_response():
    c, t, _ = client({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [http.client.RemoteDisconnected("closed"), OK_DOC]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1)
    assert res.outcome == "ok" and len(t.posts()) == 2 and res.transport_retries == 1


def test_transport_retry_is_opt_in():
    c, t, _ = client({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [ConnectionResetError(), OK_DOC]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "offline" and len(t.posts()) == 1 and res.transport_retries == 0


def test_transport_error_retried_at_most_once():
    c, t, _ = client({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [ConnectionResetError(), ConnectionResetError(), OK_DOC]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1)
    assert res.outcome == "offline" and len(t.posts()) == 2


def test_timeout_before_first_byte_is_retried():
    import socket
    c, t, _ = client({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [socket.timeout("connect"), OK_DOC]})
    assert c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1).outcome == "ok"


@pytest.mark.parametrize("resp", [after_response(ConnectionResetError()), (500, None),
                                  (200, completion_doc("not json"))])
def test_never_retried_after_a_response(resp):
    c, t, _ = client({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [resp, OK_DOC]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1)
    assert res.outcome != "ok" and len(t.posts()) == 1 and res.transport_retries == 0


def test_no_retry_when_the_deadline_is_spent():
    clock = FakeClock()
    t = FakeTransport({"GET /models": [READY_MODELS], "GET /slots": FREE_SLOTS,
                       "POST /v1/chat/completions": [ConnectionResetError(), OK_DOC]}, clock=clock, cost_s=20)
    c = router.Router({"model": MODEL}, transport=t, clock=clock.monotonic, sleep=clock.sleep)
    res = c.complete(MSGS, SCHEMA, deadline_s=30, transport_retries=1)
    assert res.outcome == "offline" and len(t.posts()) == 1


def test_retry_waits_for_readiness_again():
    c, t, clock = client({"GET /models": [READY_MODELS, OSError("connect"), READY_MODELS],
                          "GET /slots": FREE_SLOTS,
                          "POST /v1/chat/completions": [ConnectionResetError(), OK_DOC]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1)
    assert res.outcome == "ok" and res.offline_retries == 1 and res.polls == 3


class _Resp:
    status = 200

    def __init__(self, exc):
        self.exc = exc

    def read(self, n):
        raise self.exc


class _Conn:
    mode = "body"

    def __init__(self, host, port, timeout):
        self.sock = type("S", (), {"settimeout": lambda self, t: None})()

    def connect(self):
        pass

    def request(self, *a, **k):
        pass

    def getresponse(self):
        if _Conn.mode == "headers":
            raise http.client.RemoteDisconnected("closed")
        return _Resp(ConnectionResetError())

    def close(self):
        pass


def test_http_transport_marks_errors_after_a_response(monkeypatch):
    monkeypatch.setattr(http.client, "HTTPConnection", _Conn)
    _Conn.mode = "body"
    with pytest.raises(ConnectionResetError) as e:
        router.http_transport("POST", "http://127.0.0.1:1/v1/chat/completions", {}, 1, 5)
    assert getattr(e.value, "ruby_phase", None) == "response"
    _Conn.mode = "headers"
    with pytest.raises(http.client.RemoteDisconnected) as e:
        router.http_transport("POST", "http://127.0.0.1:1/v1/chat/completions", {}, 1, 5)
    assert getattr(e.value, "ruby_phase", None) != "response"


def test_result_record_carries_resilience_telemetry():
    c, _, _ = client({"GET /models": [OSError("connect"), READY_MODELS], "GET /slots": FREE_SLOTS,
                      "POST /v1/chat/completions": [ConnectionResetError(), OK_DOC]})
    rec = c.complete(MSGS, SCHEMA, deadline_s=600, transport_retries=1).record()
    assert rec["offline_retries"] == 1 and rec["transport_retries"] == 1
    assert rec["last_error"] == "ConnectionResetError"  # the last error seen, even though the outcome is ok
    assert rec["outcome"] == "ok" and "data" not in rec


# ---------- judge config ----------

def test_judge_offline_grace_default_and_range():
    assert judge.parse_config({})["offline_grace_s"] == 90
    for ok in (0, 300, 45.5):
        assert judge.parse_config({"offline_grace_s": ok})["offline_grace_s"] == ok
    for bad in (-1, 301, True, "90"):
        with pytest.raises(judge.ConfigError):
            judge.parse_config({"offline_grace_s": bad})


# ---------- tick ----------

T0 = ttj.T0
TASK = ttj.TASK


def tick_run(script, clock=None):
    r, t, c = make_router(script, clock)
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK]}), judge_router=r, clock=c.monotonic)
    return rec, t, c


def tick_rows(data_dir):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM ticks ORDER BY rowid")]
    finally:
        conn.close()


@pytest.fixture
def setup(data_dir):
    def _setup(judge_cfg=None):
        (data_dir / "collectors.json").write_text(json.dumps(ttj.CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
        from ruby import paths
        paths.set_mode(data_dir, "shadow", by="test", now=T0)
        if judge_cfg is not None:
            (data_dir / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **judge_cfg}))
        return data_dir
    return _setup


def test_tick_offline_then_ready_judges(setup):
    data = setup()
    script = ready_script(decision("silent"))
    script["GET /models"] = [OSError("connect"), OSError("connect")] + script["GET /models"]
    rec, t, _ = tick_run(script)
    assert rec["decision"] == "model_silent" and rec["offline_retries"] == 2 and len(t.posts()) == 1
    row = tick_rows(data)[-1]
    assert row["offline_retries"] == 2 and row["transport_retries"] == 0


def test_tick_offline_grace_default_bounds_the_wait(setup):
    setup()
    rec, t, c = tick_run({"GET /models": [OSError("connect")]})
    assert rec["decision"] == "skipped_offline" and 0 < sum(c.sleeps) <= 90
    assert rec["offline_retries"] >= 1 and t.posts() == []


def test_tick_offline_grace_is_configurable(setup):
    setup({"offline_grace_s": 0})
    rec, t, c = tick_run({"GET /models": [OSError("connect")]})
    assert rec["decision"] == "skipped_offline" and c.sleeps == [] and rec["offline_retries"] == 0


def test_tick_offline_grace_never_past_slot_deadline(setup):
    setup({"offline_grace_s": 300, "deadlines_s": {"weekday": 40}})
    rec, t, c = tick_run({"GET /models": [OSError("connect")]})
    assert rec["decision"] == "skipped_offline" and sum(c.sleeps) <= 40


def test_tick_transport_error_retried_once(setup):
    data = setup()
    script = ready_script(decision("silent"))
    script["POST /v1/chat/completions"] = [http.client.RemoteDisconnected("closed")] + \
        script["POST /v1/chat/completions"]
    rec, t, _ = tick_run(script)
    assert rec["decision"] == "model_silent" and len(t.posts()) == 2 and rec["transport_retries"] == 1
    assert tick_rows(data)[-1]["transport_retries"] == 1


def test_tick_transport_error_twice_is_skipped_offline(setup):
    setup()
    script = ready_script()
    script["POST /v1/chat/completions"] = [ConnectionResetError()]
    rec, t, _ = tick_run(script)
    assert rec["decision"] == "skipped_offline" and len(t.posts()) == 2


def test_tick_never_retries_after_a_response(setup):
    setup()
    script = ready_script()
    script["POST /v1/chat/completions"] = [after_response(ConnectionResetError()),
                                           (200, completion_doc(decision("silent")))]
    rec, t, _ = tick_run(script)
    assert len(t.posts()) == 1 and rec["decision"] == "skipped_offline" and rec["transport_retries"] == 0
    setup()
    script = ready_script((200, completion_doc("not json")), decision("silent"))
    rec, t, _ = tick_run(script)
    assert len(t.posts()) == 1 and rec["decision"] == "failed"


def test_store_has_resilience_columns(data_dir):
    conn = store.open_store(data_dir)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ticks)")}
    finally:
        conn.close()
    assert {"offline_retries", "transport_retries"} <= cols
    assert {"offline_retries", "transport_retries"} <= set(store.TICK_COLUMNS)


# ---------- dream ----------

def dream_setup(data_dir):
    conn = td.conn_(data_dir)
    td.fact(conn, "Likes trying new taco places", topic="food")
    td.cand(conn, "Book a table for Friday dinner")
    conn.commit()
    return conn


DOC = td.connect_doc(td.proposal("Friday is free: a good evening to try a new taco place.", ["F1", "C1"]))


def test_dream_stage_survives_a_single_connect_failure(data_dir):
    conn = dream_setup(data_dir)
    script = ready_script(DOC)
    script["GET /models"] = [OSError("connect")] + script["GET /models"]
    r, t, clock = make_router(script)
    out = td.run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done" and st["connect"]["status"] == "done", st["connect"]
    assert td.counts(conn, "candidates") == 2


def test_dream_model_stage_regates_after_start_gate_offline(data_dir):
    conn = dream_setup(data_dir)
    script = ready_script(DOC)
    script["GET /models"] = [OSError("connect")] * 14 + script["GET /models"]  # > the 90 s start-gate grace
    r, t, clock = make_router(script)
    out = td.run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done" and st["connect"]["status"] == "done", st["connect"]
    assert st["replay"]["status"] == st["consolidate"]["status"] == "done"
    assert td.counts(conn, "candidates") == 2
    assert td.counts(conn, "dream_stages") == len(td.dream.STAGES)  # each stage once; done stages not redone
    regate = json.loads(st["connect"]["counts"] or "{}").get("regate") or \
        json.loads(st["learn"]["counts"] or "{}").get("regate")
    assert regate and regate["outcome"] == "ok" and regate["offline_retries"] >= 1


def test_dream_mid_stage_transport_failure_retried_once(data_dir):
    conn = dream_setup(data_dir)
    script = ready_script(DOC)
    script["POST /v1/chat/completions"] = [ConnectionResetError()] + script["POST /v1/chat/completions"]
    r, t, clock = make_router(script)
    out = td.run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = td.stage_rows(conn)
    assert out["outcome"] == "done" and st["connect"]["status"] == "done"
    assert len(td.posts(t)) == 2 and td.counts(conn, "candidates") == 2


def test_dream_offline_all_night_still_runs_db_stages_and_skips_offline(data_dir):
    conn = dream_setup(data_dir)
    r, t, clock = make_router({"GET /models": [OSError("connect")]})
    out = td.run(data_dir, router=r, clock=clock.monotonic, sleep=clock.sleep)
    st = td.stage_rows(conn)
    # recorded pin edit (G1): the offline model stage leaves the night 'waiting' for an hourly retry, not 'done'
    assert out["outcome"] == "waiting" and st["connect"]["status"] == "skipped" and st["connect"]["reason"] == "offline"
    assert st["prepare"]["status"] == "done" and td.posts(t) == []
    assert not json.loads(st["connect"]["counts"] or "{}").get("over_time")


def test_s14_3_ships_in_version():
    import ruby
    assert tuple(map(int, ruby.__version__.split("."))) >= (0, 14, 3)  # S14.4+ keep S14.3
