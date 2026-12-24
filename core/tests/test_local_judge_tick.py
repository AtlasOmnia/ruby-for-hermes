"""Regular check-ins with the opt-in ``openai-local`` client: the real tick over a fake OpenAI-compatible server.

The only double is the raw-bytes loopback transport (``local_transport.request``'s contract); tick, wake gate, prompt,
judge, Router and store are the real ones. The server can show that a model is available, never that it is idle, so no
tick row may claim a free slot. Synthetic records and a fake clock; every socket entry point raises.
"""
from __future__ import annotations

import http.client
import json
import socket
from datetime import timedelta

import pytest

import test_tick_judge as ttj
from judge_helpers import MODEL, collectors, decision, task
from router_helpers import FakeClock
from ruby import local_chat, local_transport, outage, router as router_mod, steering, tick
from test_local3 import FakeLocal, local_cfg, models_raw, raw, reply_raw

T0, TASK, OFFER = ttj.T0, ttj.TASK, ttj.OFFER
GET, POST = "GET /v1/models", "POST /v1/chat/completions"
UP = (200, models_raw(MODEL))
setup = ttj.setup   # the shadow / pilot workspace fixture


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def said(doc, **extra):
    return 200, reply_raw(json.dumps(doc), **extra)


def server(*replies, models=(UP,)):
    return {GET: list(models), POST: [r if isinstance(r, (tuple, BaseException)) else said(r) for r in replies]}


def run(now, recs, script, *, clock=None, gpu_lease=lambda: False, calls=None, transport=None):
    clock = clock or FakeClock()
    t = transport or FakeLocal(script, clock)
    r = router_mod.Router(local_cfg(poll_interval_s=30), local_transport=t, clock=clock.monotonic,
                          sleep=clock.sleep, gpu_lease=gpu_lease)
    rec = tick.run(now=now, collectors=collectors(recs, calls), judge_router=r, clock=clock.monotonic)
    return rec, t


def posts(t):
    return [c for c in t.calls if c[0] == "POST"]


def saved(data):
    """The last tick row as stored; whatever happened, it claims nothing about an idle server or a free slot."""
    row = ttj.rows(data, "SELECT * FROM ticks ORDER BY id DESC LIMIT 1")[0]
    told = json.dumps([row[k] for k in ("decision", "reason", "outcome", "gate_reason", "sampler", "judge_outcome")])
    assert not any(word in told for word in ("idle", "slots", "ready"))
    return row


# ---------- available ----------

def test_available_server_judges_and_prepares_the_offer(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("offer", "shadow_prepared", "prepared")
    assert [(c[0], c[2]) for c in t.calls] == [("GET", "/v1/models"), ("GET", "/v1/models"),
                                               ("POST", "/v1/chat/completions")]   # availability is checked twice
    row = saved(data)
    assert (row["wait_ms"], row["polls"], row["rejudged"], row["judge_outcome"]) == (0, 2, 0, "ok")
    assert (row["tokens_in"], row["tokens_out"], row["model_artifact"]) == (50, 9, MODEL)
    assert json.loads(row["sampler"]) == {"client": "openai-local", "temperature": 0.2, "top_p": 0.9,
                                          "max_tokens": 1024, "thinking": "unavailable"}
    body = json.loads(posts(t)[0][3])
    assert set(body) == {"model", "messages", "stream", "max_tokens", "temperature", "top_p", "response_format"}
    assert "Renew library card" in body["messages"][-1]["content"]
    assert [o["text"] for o in ttj.rows(data, "SELECT text FROM offers")] == [OFFER["text"]]


def test_the_configured_client_is_used_without_an_injected_router(setup, monkeypatch):
    data = setup()
    (data / "router.json").write_text(json.dumps(local_cfg()))
    t = FakeLocal(server(OFFER))
    monkeypatch.setattr(local_transport, "request", t)
    rec = tick.run(now=T0, collectors=collectors({"todoist": [TASK]}))
    assert (rec["decision"], rec["reason"]) == ("offer", "shadow_prepared") and len(posts(t)) == 1
    saved(data)


def test_unchanged_snapshot_sends_nothing_at_all(setup):
    setup()
    assert run(T0, {"todoist": [TASK]}, server(decision("silent")))[0]["decision"] == "model_silent"
    rec, t = run(T0 + timedelta(minutes=30), {"todoist": [TASK]}, server(OFFER))
    assert (rec["decision"], rec["reason"]) == ("gated_silent", "no_change") and t.calls == []


# ---------- not available ----------

def test_model_missing_is_a_failure_without_a_request(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER, models=[(200, models_raw("other-model"))]))
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("failed", "router:model_missing", "failed")
    assert posts(t) == [] and outage.classify(saved(data)) == "fail"


def test_offline_within_the_grace_then_back_is_judged_in_the_same_tick(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER, models=[OSError("down"), OSError("down"), UP]))
    assert rec["decision"] == "offer" and rec["offline_retries"] == 2 and rec["wait_ms"] == 6000
    assert len(posts(t)) == 1 and saved(data)["offline_retries"] == 2


def test_offline_past_the_grace_is_skipped_and_the_slot_can_be_retried(setup):
    data = setup()
    clock = FakeClock()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER, models=[OSError("down")]), clock=clock)
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("skipped_offline", "connect", "skipped")
    assert sum(clock.sleeps) == pytest.approx(90) and posts(t) == []
    assert outage.classify(saved(data)) == "fail"
    rec, _ = run(T0 + timedelta(minutes=10), {"todoist": [TASK]}, server(OFFER))   # the server is back, same slot
    assert rec["decision"] == "offer" and outage.classify(saved(data)) == "ok"


@pytest.mark.parametrize("status,reason", [("loading", "loading"), ("unloaded", "idle")])
def test_a_model_that_is_not_loaded_is_waited_on_and_never_loaded(setup, status, reason):
    # reason "idle" is the existing word for "the server says this model is not loaded"; it ends in a skip
    setup(judge_cfg={"deadlines_s": {"weekday": 120}})
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER, models=[(200, models_raw(MODEL, status=[status]))]))
    assert (rec["decision"], rec["reason"]) == ("skipped_busy", reason)
    assert rec["wait_ms"] == 120_000 and posts(t) == []


# ---------- request failures and retries ----------

def test_timeout_is_retried_once_then_recorded(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(TimeoutError("slow")))
    assert (rec["decision"], rec["reason"]) == ("failed", "router:timeout")
    assert len(posts(t)) == 2 and saved(data)["transport_retries"] == 1
    assert ttj.rows(data, "SELECT id FROM offers") == []


def test_a_dropped_connection_before_any_answer_is_sent_again_once(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(http.client.RemoteDisconnected("closed"), OFFER))
    assert rec["decision"] == "offer" and len(posts(t)) == 2 and saved(data)["transport_retries"] == 1


def test_an_error_after_the_answer_started_is_never_sent_again(setup):
    setup()
    exc = ConnectionResetError("cut")
    exc.ruby_phase = "response"
    rec, t = run(T0, {"todoist": [TASK]}, server(exc, OFFER))
    assert rec["decision"] == "skipped_offline" and rec["transport_retries"] == 0 and len(posts(t)) == 1


def test_http_error_is_a_failure(setup):
    setup()
    rec, t = run(T0, {"todoist": [TASK]}, server((500, b"")))
    assert (rec["decision"], rec["reason"]) == ("failed", "router:http_error") and len(posts(t)) == 1


# ---------- replies ----------

@pytest.mark.parametrize("reply", [
    (200, reply_raw("Sure! I would send a reminder.")),                      # the text is not JSON
    (200, b"<html>not json</html>"),                                         # the reply is not JSON
    said({**OFFER, "send_now": True}),                                       # a field the schema does not have
    said(OFFER, tool_calls=[{"id": "x", "function": {"name": "send"}}]),     # a tool call beside the answer
    (200, raw({"choices": [{"index": 0, "finish_reason": "stop", "vendor_note": None,   # an unknown field
                            "message": {"role": "assistant", "content": json.dumps(OFFER)}}]})),
    (200, raw({"choices": [{"index": 0, "finish_reason": "length",
                            "message": {"role": "assistant", "content": "", "reasoning": "still thinking"}}]})),
], ids=["prose", "html", "schema-extra", "tool-call", "choice-extra", "cut-off"])
def test_unusable_replies_are_invalid_and_do_not_consume_the_slot(setup, reply, request):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(reply))
    reason = "truncated" if request.node.callspec.id == "cut-off" else "invalid:schema"   # #33: named as on llama.cpp
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("failed", reason, "failed")
    assert len(posts(t)) == 1 and ttj.rows(data, "SELECT id FROM offers") == []
    assert outage.classify(saved(data)) == "ok"   # the server answered: not an outage
    assert run(T0 + timedelta(minutes=10), {"todoist": [TASK]}, server(OFFER))[0]["decision"] == "offer"


def test_reasoning_and_unknown_top_level_fields_are_dropped(setup):
    data = setup()
    doc = json.loads(reply_raw(json.dumps(OFFER), reasoning="private scratch text"))
    doc.update(system_fingerprint="fp_test", stats={"speed": 1})
    rec, _ = run(T0, {"todoist": [TASK]}, server((200, raw(doc))))
    assert rec["decision"] == "offer" and "private scratch text" not in json.dumps(saved(data), default=str)


# ---------- waiting, then a fresh snapshot ----------

def test_long_wait_collects_again_and_judges_the_fresh_snapshot(setup):
    data = setup()
    calls, held = [], [True] * 12
    fresh = task(2, "2026-11-23", title="Return the drill")
    rec, t = run(T0, {"todoist": lambda n: [TASK] if n == 0 else [TASK, fresh]},
                 server(decision("offer", "todoist:2", "Return the drill today.")),
                 gpu_lease=lambda: bool(held) and held.pop(), calls=calls)
    assert (rec["decision"], rec["item_ref"], rec["rejudged"]) == ("offer", "todoist:2", 1)
    assert rec["wait_ms"] == 360_000 and len(posts(t)) == 1 and sum(s == "todoist" for s, _ in calls) == 2
    assert saved(data)["polls"] == 14


def test_long_wait_inside_the_judgment_judges_once_more(setup):
    setup()
    lease = iter([False] + [True] * 12)
    rec, t = run(T0, {"todoist": [TASK]}, server(decision("silent")), gpu_lease=lambda: next(lease, False))
    assert rec["rejudged"] == 1 and len(posts(t)) == 2 and rec["decision"] == "model_silent"


def test_gpu_lease_is_waited_on_to_the_band_deadline(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER), gpu_lease=lambda: True)
    assert (rec["decision"], rec["reason"]) == ("skipped_busy", "gpu_lease")
    assert rec["wait_ms"] == 1_500_000 and posts(t) == [] and outage.classify(saved(data)) is None


# ---------- something is withdrawn between the wait and the request ----------

def test_lease_taken_between_wait_and_send_blocks_the_request(setup):
    data = setup()
    lease = iter([False])
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER), gpu_lease=lambda: next(lease, True))
    assert (rec["decision"], rec["reason"]) == ("skipped_busy", "gpu_lease") and posts(t) == []
    saved(data)


def test_model_removed_between_wait_and_send_blocks_the_request(setup):
    data = setup()
    rec, t = run(T0, {"todoist": [TASK]}, server(OFFER, models=[UP, (200, models_raw("other-model"))]))
    assert (rec["decision"], rec["reason"]) == ("failed", "router:model_missing")
    assert len(t.calls) == 2 and posts(t) == []
    saved(data)


def test_network_switched_off_between_wait_and_send_blocks_the_request(setup, monkeypatch):
    setup()
    real, polled = local_transport.request, []

    def transport(method, *a):
        if not polled:
            polled.append(method)
            monkeypatch.setenv("RUBY_NO_NETWORK", "1")
            return UP
        return real(method, *a)   # refuses before any socket exists
    rec, _ = run(T0, {"todoist": [TASK]}, None, transport=transport)
    assert (rec["decision"], rec["reason"]) == ("skipped_offline", "no_network") and polled == ["GET"]


def test_hold_placed_during_the_request_keeps_the_offer_undelivered(setup):
    data = setup(mode="pilot")
    t = FakeLocal(server(OFFER))

    def transport(method, *a):
        if method == "POST":
            (data / "HOLD").write_text("on")
        return t(method, *a)
    rec, _ = run(T0, {"todoist": [TASK]}, None, transport=transport)
    assert len(posts(t)) == 1 and (rec["reason"], rec["outcome"]) == ("held", "dropped")
    assert ttj.rows(data, "SELECT id FROM deliveries") == []


# ---------- the client's message limit ----------

@pytest.mark.parametrize("n", [130, 400])
def test_a_large_snapshot_is_cut_to_what_the_client_can_send(setup, n):
    data = setup()
    recs = [task(i, "2026-11-23", title=f"Invented errand {i} " + "x" * 60) for i in range(n)]
    rec, t = run(T0, {"todoist": recs}, server(decision("silent")))
    assert rec["decision"] == "model_silent"
    user = json.loads(posts(t)[0][3])["messages"][-1]["content"]
    assert local_chat.MAX_MESSAGE_CHARS * 0.9 < len(user) <= local_chat.MAX_MESSAGE_CHARS
    shown = user.count("<record ref=")
    assert shown and rec["records_shown"] == shown and rec["prompt_dropped"] == n - shown
    saved(data)


def test_the_cut_snapshot_keeps_the_steering_page(setup, monkeypatch):
    data = setup()
    page = "## STEERING\n" + "s" * 5900
    monkeypatch.setattr(steering, "section", lambda *a, **k: page)
    recs = [task(i, "2026-11-23", title=f"Invented errand {i} " + "x" * 60) for i in range(400)]
    rec, t = run(T0, {"todoist": recs}, server(decision("silent")))
    user = json.loads(posts(t)[0][3])["messages"][-1]["content"]
    assert rec["decision"] == "model_silent" and page in user
    assert local_chat.MAX_MESSAGE_CHARS * 0.9 < len(user) <= local_chat.MAX_MESSAGE_CHARS
    saved(data)


def test_a_snapshot_that_fits_is_not_cut(setup):
    setup()
    rec, _ = run(T0, {"todoist": [TASK]}, server(decision("silent")))
    assert rec["records_shown"] == 1 and rec["prompt_dropped"] == 0


# ---------- the default client keeps its gate ----------

def test_llama_cpp_still_waits_for_a_free_slot(setup, monkeypatch):
    setup()
    monkeypatch.setattr(router_mod.Router, "wait_available", lambda *a, **k: pytest.fail("not this client's gate"))
    rec, t = ttj.run(T0, {"todoist": [TASK]}, ttj.ready_script(OFFER, slots=ttj.busy_slots(3)))
    assert rec["decision"] == "offer" and rec["wait_ms"] == 90_000
    assert [u.split("18080")[1].split("?")[0] for _, u, *_ in t.calls][-3:] == ["/models", "/slots",
                                                                              "/v1/chat/completions"]
