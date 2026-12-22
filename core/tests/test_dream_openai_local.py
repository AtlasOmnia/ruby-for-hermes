"""The overnight model stages with the ``openai-local`` client (Ollama, LM Studio, ...).

Such a server cannot show that it is idle, so the dream uses it only when ``dream.json`` says
``"idle_policy": "available"``. Everything is synthetic: a scripted loopback transport, injected time, no sockets.
"""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import MODEL, make_router, ready_script
from ruby import dream, learn, local_chat
from test_dream import (NIGHT, _connect_fixture, conn_, connect_doc, fact, posts, proposal, run, run_row, stage_rows,
                        write_cfg)
from test_local3 import client, models_raw, reply_raw

GET, POST = "GET /v1/models", "POST /v1/chat/completions"
UP = (200, models_raw(MODEL))


def _answer(f, c):
    return connect_doc(proposal("Wednesday evening is free: a jazz outing for the book club would fit.",
                                [f"F{f}", f"C{c}", "V1"]))


def _ready(doc):
    return {GET: [UP], POST: [(200, reply_raw(json.dumps(doc)))]}


def _sent(transport):
    return [json.loads(c[3]) for c in transport.calls if c[0] == "POST"]


def _fire(data_dir, bundle, hh=0, mm=30):
    r, _, clock = bundle
    return run(data_dir, now=et(2026, 11, 23 if hh >= 12 else 24, hh, mm), router=r, clock=clock.monotonic,
               sleep=clock.sleep)


def test_without_the_setting_an_openai_local_night_still_waits_and_sends_nothing(data_dir):
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    bundle = client(_ready(_answer(f, c)))
    out = _fire(data_dir, bundle)
    assert out["outcome"] == "waiting" and out["reason"] == "idle_unprovable"
    assert _sent(bundle[1]) == [] and stage_rows(conn) == {}


def test_with_the_setting_the_model_stage_runs_and_no_idle_claim_is_recorded(data_dir, monkeypatch):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    bundle = client(_ready(_answer(f, c)))
    seen = []
    real = dream._set_run
    monkeypatch.setattr(dream, "_set_run", lambda *a, **k: seen.append((k["status"], k.get("reason"))) or real(*a, **k))
    assert _fire(data_dir, bundle)["outcome"] == "done"
    st = stage_rows(conn)["connect"]
    assert st["status"] == "done" and json.loads(st["counts"])["stored"] == 1
    assert len(_sent(bundle[1])) == 1
    assert ("running", "available") in seen                    # reachable, never "ready"


def test_the_prompt_names_the_top_level_key_because_this_server_may_ignore_the_schema(data_dir):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    bundle = client(_ready(_answer(f, c)))
    _fire(data_dir, bundle)
    (body,) = _sent(bundle[1])
    system = body["messages"][0]["content"]
    assert system.startswith(dream.CONNECT_SYSTEM) and 'top-level key is "candidates"' in system
    assert body["response_format"]["json_schema"]["name"] == "ruby_dream_connect" and "Zephyrine" not in json.dumps(body)


def test_the_llama_cpp_prompt_and_idle_gate_are_unchanged_by_the_setting(data_dir, monkeypatch):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    r, t, clock = make_router(ready_script(_answer(f, c)))
    monkeypatch.setattr(r, "wait_available", lambda *a, **k: pytest.fail("the idle gate was skipped"))
    assert _fire(data_dir, (r, t, clock))["outcome"] == "done"
    assert posts(t)[0][2]["messages"][0]["content"] == dream.CONNECT_SYSTEM
    assert any("/slots" in call[1] for call in t.calls)


def test_a_held_gpu_lease_is_waited_on_and_nothing_is_sent(data_dir):
    write_cfg(data_dir, {"idle_policy": "available", "start_wait_s": 60})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    bundle = client(_ready(_answer(f, c)), gpu_lease=lambda: True)
    out = _fire(data_dir, bundle)
    assert out["outcome"] == "waiting" and out["reason"] == "gpu_lease" and _sent(bundle[1]) == []
    assert sum(bundle[2].sleeps) <= 60


def test_an_offline_server_is_retried_an_hour_later_within_the_window(data_dir):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    down = client({GET: [ConnectionRefusedError()]})
    out = _fire(data_dir, down, 23, 30)
    assert out["outcome"] == "waiting" and "connect=offline" in out["reason"]
    assert _fire(data_dir, down, 0, 0)["outcome"] == "retry_later"
    up = client(_ready(_answer(f, c)))
    assert _fire(data_dir, up, 0, 30)["outcome"] == "done" and len(_sent(up[1])) == 1


def test_a_server_that_returns_within_the_stage_deadline_is_used_in_the_same_fire(data_dir):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    script = _ready(_answer(f, c))
    script[GET] = [ConnectionRefusedError()] * 30 + [UP]       # past the start gate's grace
    bundle = client(script)
    assert _fire(data_dir, bundle)["outcome"] == "done"
    counts = [json.loads(s["counts"] or "{}") for s in stage_rows(conn).values()]
    assert any(k.get("regate", {}).get("outcome") == "ok" for k in counts) and len(_sent(bundle[1])) == 1


def test_offline_until_the_window_closes_ends_partial(data_dir):
    write_cfg(data_dir, {"idle_policy": "available"})
    conn = conn_(data_dir)
    _connect_fixture(conn)
    down = client({GET: [ConnectionRefusedError()]})
    _fire(data_dir, down, 6, 30)
    assert _fire(data_dir, down, 7, 0)["outcome"] == "partial"
    assert run_row(conn, NIGHT)["reason"].startswith("window_closed:")


def test_a_full_night_is_cut_to_the_longest_message_this_client_sends(data_dir):
    write_cfg(data_dir, {"idle_policy": "available", "stages": {"connect": {"tokens": 60_000}},
                         "connect": {"max_inputs": 200}})
    conn = conn_(data_dir)
    f, c, _, _ = _connect_fixture(conn)
    for i in range(120):
        fact(conn, f"Synthetic note {i} " + f"word{i} " * 60, topic=f"t{i}")
    bundle = client(_ready(_answer(f, c)))
    _fire(data_dir, bundle)
    (body,) = _sent(bundle[1])
    assert 30_000 < len(body["messages"][1]["content"]) <= local_chat.MAX_MESSAGE_CHARS
    assert json.loads(stage_rows(conn)["connect"]["counts"])["inputs"]["dropped_budget"] > 0


def test_the_message_cap_applies_to_this_client_only():
    r, _, _ = make_router({})
    assert learn.message_budget(r, 90_000) == 90_000
    assert learn.message_budget(client({})[0], 90_000) == local_chat.MAX_MESSAGE_CHARS


@pytest.mark.parametrize("bad", ["idle", "", None, True, ["available"]])
def test_an_unknown_idle_policy_is_refused(bad):
    with pytest.raises(dream.ConfigError, match="idle_policy"):
        dream.parse_config({"idle_policy": bad})
    assert dream.parse_config({})["idle_policy"] == "proven"
