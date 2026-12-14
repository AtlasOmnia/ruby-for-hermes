"""S3 router client: loopback-only, schema-constrained, pinned sampler, wait-for-busy (spec §6, §8)."""
from __future__ import annotations

import socket

import pytest

from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router

MODEL = "daily/test-model"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3,
                                   "items": {"type": "object", "additionalProperties": False,
                                             "required": ["kind", "confidence"],
                                             "properties": {"kind": {"enum": ["want", "deadline"]},
                                                            "confidence": {"type": "number", "minimum": 0,
                                                                           "maximum": 1},
                                                            "due": {"type": ["string", "null"]}}}}}}
MSGS = [{"role": "user", "content": "invented"}]


def cfg(**over):
    base = {"base_url": "http://127.0.0.1:18080", "model": MODEL, "poll_interval_s": 30}
    base.update(over)
    return base


def client(script, clock=None, gpu_lease=lambda: False, **over):
    clock = clock or FakeClock()
    t = FakeTransport(script, clock)
    return router.Router(cfg(**over), transport=t, clock=clock.monotonic, sleep=clock.sleep, gpu_lease=gpu_lease), t, clock


READY = {"GET /models": [(200, models_doc([(MODEL, "loaded"), ("other/model", "unloaded")]))],
         "GET /slots": [(200, slots_doc([False]))]}


# ---------- host refusal ----------

@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "http://openrouter.ai", "http://example.com:18080",
                                 "http://8.8.8.8:18080", "http://user:pw@127.0.0.1:18080", "ftp://127.0.0.1",
                                 "http://10.20.30.40:8080"])
def test_refuses_cloud_or_unconfigured_host(url):
    t = FakeTransport(READY)
    with pytest.raises(router.ConfigError):
        router.Router(cfg(base_url=url), transport=t)
    assert t.calls == []


@pytest.mark.parametrize("url", ["http://127.0.0.1:18080", "http://localhost:18080", "http://[::1]:18080"])
def test_loopback_allowed(url):
    router.Router(cfg(base_url=url), transport=FakeTransport(READY))


def test_private_host_only_when_explicitly_allowed():
    router.Router(cfg(base_url="http://10.20.30.40:8080", allowed_hosts=["10.20.30.40"]), transport=FakeTransport(READY))
    with pytest.raises(router.ConfigError):  # a public address can never be allow-listed
        router.parse_config(cfg(base_url="http://8.8.8.8", allowed_hosts=["8.8.8.8"]))
    with pytest.raises(router.ConfigError):  # DNS names (other than localhost) are refused
        router.parse_config(cfg(base_url="http://router.example", allowed_hosts=["router.example"]))


def test_requires_model_and_low_temperature():
    with pytest.raises(router.ConfigError):
        router.parse_config({"base_url": "http://127.0.0.1:18080"})
    with pytest.raises(router.ConfigError):
        router.parse_config(cfg(temperature=1.0))
    with pytest.raises(router.ConfigError):
        router.parse_config(cfg(max_tokens=100000))


# ---------- request shape + schema ----------

def test_success_pins_sampler_and_schema_and_records_usage():
    good = {"items": [{"kind": "want", "confidence": 0.8, "due": None}]}
    c, t, clock = client({**READY, "POST /v1/chat/completions": [(200, completion_doc(good, model=MODEL))]})
    res = c.complete(MSGS, SCHEMA, schema_name="extract", deadline_s=600)
    assert res.outcome == "ok" and res.data == good
    assert res.tokens_in == 120 and res.tokens_out == 30 and res.model == MODEL
    assert res.wait_ms == 0 and res.latency_ms is not None
    (_, url, body, connect_t, total_t), = t.posts()
    assert url == "http://127.0.0.1:18080/v1/chat/completions"
    assert body["model"] == MODEL and body["stream"] is False
    assert body["temperature"] <= 0.3 and body["max_tokens"] <= 4096   # preset temperature 1 overridden
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["chat_template_kwargs"]["enable_thinking"] is False      # reasoning bounded
    assert connect_t == c.cfg["connect_timeout_s"] and 0 < total_t <= c.cfg["total_timeout_s"]
    assert res.sampler["temperature"] == body["temperature"]


@pytest.mark.parametrize("content", ["not json", '{"items": [{"kind": "bogus", "confidence": 0.5}]}',
                                     '{"items": [{"kind": "want", "confidence": 3}]}',
                                     '{"items": [], "extra": 1}', '{"nope": []}',
                                     '{"items": [{"kind": "want", "confidence": 0.5, "due": 7}]}'])
def test_schema_violations_are_invalid_output(content):
    c, _, _ = client({**READY, "POST /v1/chat/completions": [(200, completion_doc(content))]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "invalid_output" and res.data is None and res.error


def test_think_block_is_stripped_before_parse():
    content = '<think>reasoning</think>\n{"items": []}'
    c, _, _ = client({**READY, "POST /v1/chat/completions": [(200, completion_doc(content))]})
    assert c.complete(MSGS, SCHEMA, deadline_s=600).outcome == "ok"


def test_validator_unit():
    assert router.validate({"items": []}, SCHEMA) == []
    assert router.validate({"items": [{"kind": "want"}]}, SCHEMA)            # missing required
    assert router.validate({"items": [{}] * 4}, SCHEMA)                       # maxItems
    assert router.validate(True, {"type": "number"})                          # bool is not a number


# ---------- wait-for-busy ----------

def test_busy_then_free_waits_then_succeeds():
    good = {"items": []}
    script = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
              "GET /slots": [(200, slots_doc([True])), (200, slots_doc([True])), (200, slots_doc([False]))],
              "POST /v1/chat/completions": [(200, completion_doc(good))]}
    c, t, clock = client(script)
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok"
    assert clock.sleeps == [30, 30] and res.wait_ms == 60_000 and res.polls == 3
    assert len(t.posts()) == 1


def test_busy_until_deadline_is_busy_timeout_without_post():
    script = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([True]))]}
    c, t, clock = client(script)
    res = c.complete(MSGS, SCHEMA, deadline_s=100)
    assert res.outcome == "busy_timeout" and res.wait_reason == "slots_busy"
    assert t.posts() == [] and sum(clock.sleeps) <= 100 and res.wait_ms >= 90_000


def test_gpu_lease_waits_like_busy():
    held = iter([True, True, False])
    good = {"items": []}
    c, t, clock = client({**READY, "POST /v1/chat/completions": [(200, completion_doc(good))]},
                         gpu_lease=lambda: next(held))
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and clock.sleeps == [30, 30]


def test_gpu_lease_until_deadline():
    c, t, _ = client(READY, gpu_lease=lambda: True)
    res = c.complete(MSGS, SCHEMA, deadline_s=45)
    assert res.outcome == "busy_timeout" and res.wait_reason == "gpu_lease" and t.posts() == []


def test_different_model_loaded_never_triggers_load():
    script = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("chargeback/other", "loaded")]))]}
    c, t, _ = client(script)
    res = c.complete(MSGS, SCHEMA, deadline_s=200)
    assert res.outcome == "busy_timeout" and res.wait_reason == "other_model"
    assert t.posts() == []
    assert all("load" not in url.split("?")[0].rsplit("/", 1)[-1] for _, url, *_ in t.calls)
    assert {m for m, *_ in t.calls} == {"GET"}


def test_other_model_unloads_then_ours_loads():
    good = {"items": []}
    script = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("x/other", "loaded")])),
                              (200, models_doc([(MODEL, "loading")])),
                              (200, models_doc([(MODEL, "loaded")]))],
              "GET /slots": [(200, slots_doc([False]))],
              "POST /v1/chat/completions": [(200, completion_doc(good))]}
    c, t, clock = client(script)
    assert c.complete(MSGS, SCHEMA, deadline_s=600).outcome == "ok" and len(clock.sleeps) == 2


def test_idle_router_may_load_only_when_allowed():
    good = {"items": []}
    idle = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("x/other", "unloaded")]))],
            "POST /v1/chat/completions": [(200, completion_doc(good))]}
    c, t, _ = client(idle)
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "ok"          # nothing evicted
    c, t, _ = client(idle, allow_load_when_idle=False)
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "busy_timeout" and res.wait_reason == "idle" and t.posts() == []


def test_model_missing_is_not_waited_on():
    c, t, clock = client({"GET /models": [(200, models_doc([("x/other", "loaded")]))]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "model_missing" and clock.sleeps == [] and t.posts() == []


def test_alias_matches_configured_model():
    good = {"items": []}
    script = {"GET /models": [(200, models_doc([("daily/alias-name", "loaded")]))],
              "GET /slots": [(200, slots_doc([False]))],
              "POST /v1/chat/completions": [(200, completion_doc(good, model="daily/alias-name"))]}
    c, _, _ = client(script, aliases=["daily/alias-name"])
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and res.model == "daily/alias-name"


def test_single_server_without_status_field_is_ready():
    good = {"items": []}
    script = {"GET /models": [(200, {"data": [{"id": MODEL}]})],
              "POST /v1/chat/completions": [(200, completion_doc(good))]}
    c, _, _ = client(script)
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "ok"


# ---------- offline / errors never raise ----------

@pytest.mark.parametrize("exc", [ConnectionRefusedError(), socket.timeout(), OSError("no route")])
def test_offline_preflight(exc):
    # S14.3: offline is transient — re-polled with bounded backoff until the deadline, then ``offline``; never a POST.
    c, t, clock = client({"GET /models": [exc]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "offline" and abs(sum(clock.sleeps) - 600) < 1e-6 and t.posts() == []
    c, t, clock = client({"GET /models": [exc]})
    res = c.complete(MSGS, SCHEMA, deadline_s=600, offline_grace_s=0)  # the pre-S14.3 one-shot
    assert res.outcome == "offline" and clock.sleeps == [] and t.posts() == []


def test_offline_during_wait():
    script = {"GET /models": [(200, models_doc([(MODEL, "loaded")])), ConnectionRefusedError()],
              "GET /slots": [(200, slots_doc([True]))]}
    c, t, _ = client(script)
    assert c.complete(MSGS, SCHEMA, deadline_s=600).outcome == "offline"


def test_completion_timeout_and_http_error():
    c, _, _ = client({**READY, "POST /v1/chat/completions": [socket.timeout()]})
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "timeout"
    c, _, _ = client({**READY, "POST /v1/chat/completions": [(500, None)]})
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "http_error" and res.error == "http_500"
    c, _, _ = client({**READY, "POST /v1/chat/completions": [ConnectionResetError()]})
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "offline"


def test_unexpected_transport_bug_never_raises():
    c, _, _ = client({**READY, "POST /v1/chat/completions": [RuntimeError("boom")]})
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "error" and res.error == "RuntimeError"


def test_result_record_is_content_free():
    c, _, _ = client({**READY, "POST /v1/chat/completions": [(200, completion_doc({"items": []}))]})
    rec = c.complete(MSGS, SCHEMA, deadline_s=60).record()
    assert set(rec) >= {"outcome", "model", "tokens_in", "tokens_out", "latency_ms", "wait_ms", "wait_reason"}
    assert "data" not in rec and "invented" not in str(rec)
