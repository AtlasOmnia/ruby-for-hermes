"""Issue #33 review fixes: cut-off scan answers on every route, without marking a backlog read.

Review-scan F1: a model that cuts off EVERY answer (a reasoning model, ``enable_thinking``, a small ``max_tokens``)
must not get the whole backlog marked read. At most one single message per store per scan is skipped as cut off,
and only when the model has shown it answers the store (round 2, F1': ``test_extract_cutoff_evidence``); any further
single-message cut-off, and a single message whose cut-off answer has no text at all, is a counted failure that
keeps the watermark, as before the split. Review-rest F2: the openai-local client reports a cut-off (``finish_reason``
``length``) as ``truncated`` the same way the llama.cpp client does, so the split works there too. The Hermes
route gives Ruby only the reply text (no finish reason), so it stays ``unparseable``; that premise is pinned below
against the real Hermes facade.

Every model double sits UNDER the real ``router.Router``: the llama.cpp double answers like a llama.cpp server
(``finish_reason`` ``length`` and ``completion_tokens = max_tokens`` when the allowance runs out), the openai-local
double answers raw bytes through the ``local_transport.request`` contract like an Ollama / LM Studio server. The
router and ``local_chat`` produce the cut-off result themselves; no result shape is written here.
"""
from __future__ import annotations

import dataclasses
import json
import os
import socket
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from test_extract import H, NOW, cfg, env, seed, wm  # noqa: F401  (env is a fixture)
from ruby import extract, local_chat, router as router_mod, scan_tick

MODEL = "daily/test-model"
PORT = 18080
ALLOWANCE = 1500   # characters of answer a double can write before it is cut off
PER = 4            # items per message: 4 messages -> about 2,100 characters (cut off), 2 messages -> about 1,050


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def items_for(payload, per=PER):
    return [{"kind": "want", "text": f"item {k} from {m['ref']} with a few more words", "due": None,
             "message_ref": m["ref"], "confidence": 0.6} for m in payload["messages"] for k in range(per)]


def refs(payload):
    return [m["ref"] for m in payload["messages"]]


def saved(conn):
    return {r[0] for r in conn.execute("SELECT message_ref FROM candidates")}


def more(root, n=1, text="one more thing to remember"):
    """Append ``n`` newer user messages to the default store's first session; returns their ids. Every text is
    distinct, so the scan's repeated-copy rule never folds two of them into one."""
    db = sqlite3.connect(str(root / "state.db"), isolation_level=None)
    base = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    ids = [db.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES ('s001','user',?,?)",
                      (f"{text} {base + k}", (NOW - H).timestamp())).lastrowid for k in range(n)]
    db.close()
    return ids


# ---------- model doubles (real server reply shapes) ----------

class LlamaModel:
    """llama.cpp-shaped server. ``fn(payload)`` -> items (cut off at the allowance), ``("think",)`` (the whole
    allowance went to reasoning: empty content, ``finish_reason`` length), or ``("content", text)`` (a cut-off reply
    whose content is ``text``, e.g. an unclosed ``<think>`` block)."""

    def __init__(self, fn, clock, allowance=ALLOWANCE):
        self.fn, self.clock, self.allowance = fn, clock, allowance
        self.payloads: list[dict] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = url.split("?", 1)[0]
        if path.endswith("/models"):
            return 200, models_doc([(MODEL, "loaded")])
        if path.endswith("/slots"):
            return 200, slots_doc([False])
        payload = json.loads(body["messages"][-1]["content"])
        self.payloads.append(payload)
        out = self.fn(payload)
        if isinstance(out, tuple):
            text, cut = ("" if out[0] == "think" else out[1]), True
        else:
            text = json.dumps({"items": out})
            cut = len(text) > self.allowance
            text = text[:self.allowance] if cut else text
        doc = completion_doc(text, model=MODEL, completion_tokens=body["max_tokens"] if cut else 30)
        if cut:
            doc["choices"][0]["finish_reason"] = "length"
        return 200, doc


def llama_router(fn, allowance=ALLOWANCE):
    clock = FakeClock()
    m = LlamaModel(fn, clock, allowance)
    r = router_mod.Router({"schema": "ruby-router/v1", "base_url": f"http://127.0.0.1:{PORT}", "model": MODEL,
                           "poll_interval_s": 30}, transport=m, clock=clock.monotonic, sleep=clock.sleep,
                          health=router_mod.HealthMemory())
    return r, m


class LocalModel:
    """openai-local server (Ollama / LM Studio OpenAI-compatible chat) behind the ``local_transport.request``
    contract: raw bytes in, ``(status, bytes)`` out. ``fn(payload)`` -> items (cut off at the allowance with
    ``finish_reason`` length), ``("think",)`` (empty content, the allowance spent in ``reasoning``), or
    ``("doc", mutate)`` to change the reply document before it is sent."""

    def __init__(self, fn, allowance=ALLOWANCE):
        self.fn, self.allowance = fn, allowance
        self.payloads: list[dict] = []

    def __call__(self, method, port, path, body, connect_timeout, total_timeout, **kw):
        assert not kw and port == PORT
        if method == "GET" and path == "/v1/models":
            return 200, json.dumps({"object": "list", "data": [{"id": MODEL, "object": "model"}]}).encode()
        if method != "POST" or path != "/v1/chat/completions":
            return 404, b""
        req = json.loads(body)
        payload = json.loads(req["messages"][-1]["content"])
        self.payloads.append(payload)
        out = self.fn(payload)
        message, finish, mutate = {"role": "assistant"}, "stop", None
        if isinstance(out, tuple) and out[0] == "think":
            message.update(content="", reasoning="Let me work through each message in turn")
            finish = "length"
        elif isinstance(out, tuple) and out[0] == "doc":
            message["content"], mutate = '{"items": [', out[1]
            finish = "length"
        else:
            text = json.dumps({"items": out})
            if len(text) > self.allowance:
                text, finish = text[:self.allowance], "length"
            message["content"] = text
        doc = {"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": MODEL,
               "system_fingerprint": "fp_local",
               "choices": [{"index": 0, "message": message, "finish_reason": finish}],
               "usage": {"prompt_tokens": 50, "completion_tokens": req["max_tokens"] if finish == "length" else 30,
                         "total_tokens": 0}}
        if mutate:
            mutate(doc)
        return 200, json.dumps(doc).encode()


def local_router(fn, allowance=ALLOWANCE):
    clock = FakeClock()
    m = LocalModel(fn, allowance)
    r = router_mod.Router({"schema": "ruby-router/v1", "client": "openai-local", "base_url": f"http://127.0.0.1:{PORT}",
                           "model": MODEL, "poll_interval_s": 5}, local_transport=m, clock=clock.monotonic,
                          sleep=clock.sleep, gpu_lease=lambda: False)
    return r, m


ONE = {"messages": [{"message_ref": "default:1", "session_ref": "s", "role": "user", "time": "t", "source": "tui",
                     "text": "x"}]}


def shape(res):
    return res.outcome, res.error, res.data, getattr(res, "cut_empty", None)


CUT_OFF = "local_chat: cut off at the length limit"


def ask(r):
    return r.complete(extract.build_messages(ONE, NOW), extract.SCHEMA, schema_name="ruby_extract", deadline_s=600)


# ---------- F1: a model that cuts off every answer never marks the backlog read ----------

def test_red_E1_model_that_always_runs_out_of_tokens_does_not_mark_the_backlog_read(env):
    """Reviewer probe test_rv_scan_items.py::test_red_E1, ported: every answer's whole allowance goes to thinking."""
    root, conn = env
    seed(root, "default", n=6, text="Buy a birthday gift for Ana before Friday and book the restaurant")
    r, m = llama_router(lambda p: ("think",))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    assert wm(conn, "default") is None, (summary["outcome"], st.get("truncated_skipped"), len(m.payloads))
    assert summary["outcome"] == "failed" and summary["invalid_outputs"] == 1 and summary["failures"] == 1
    # round 2 (N5): an empty cut-off of several messages is still split; the single message then fails
    assert [len(p["messages"]) for p in m.payloads] == [6, 3, 1]
    assert st["truncated_skipped"] == 0 and st["truncated_split"] == 2


def test_cut_off_with_no_answer_text_is_a_failure_even_for_one_message(env):
    root, conn = env
    seed(root, "default", n=1)
    for reply in (("think",), ("content", "<think>The person wants a gift, so"), ("content", "  \n")):
        r, m = llama_router(lambda p, reply=reply: reply)
        res = ask(r)
        assert shape(res) == ("invalid_output", "truncated", None, True), reply
        summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
        assert summary["outcome"] == "failed" and wm(conn, "default") is None, reply
        assert summary["stores"]["default"]["truncated_skipped"] == 0


def test_every_answer_cut_off_skips_at_most_one_message_per_scan(env):
    """A too-small max_tokens cuts every answer off part way: one message may be skipped (the last scan saved a
    batch, so the model answers this store), the next one may not."""
    root, conn = env
    first = seed(root, "default", n=1)
    scan_tick.run_scan(conn, cfg(root), llama_router(lambda p: items_for(p, per=1))[0], NOW)
    ids = more(root, n=6)
    r, m = llama_router(lambda p: items_for(p, per=40))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    # [6] cut -> [3] cut -> [1] cut: skipped -> [2] cut -> [1] cut: a second skip is refused
    assert [len(p["messages"]) for p in m.payloads] == [6, 3, 1, 2, 1]
    assert st["truncated_skipped"] == 1 and st["truncated_split"] == 3 and st["batches_failed"] == 1
    assert summary["outcome"] == "failed" and summary["invalid_outputs"] == 1 and summary["failures"] == 1
    assert wm(conn, "default") == ids[0] and saved(conn) == {f"default:{first[0]}"}


def test_two_cut_off_messages_one_is_skipped_per_scan_and_the_rest_is_saved(env):
    root, conn = env
    first = seed(root, "default", n=1)
    scan_tick.run_scan(conn, cfg(root), llama_router(lambda p: items_for(p, per=1))[0], NOW)   # a saved batch
    ids = more(root, n=4)
    bad = {f"default:{ids[0]}", f"default:{ids[2]}"}

    def fn(p):
        return items_for(p, per=40 if bad & set(refs(p)) else 1)

    r, m = llama_router(fn)
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    # [4] cut -> [1,2] cut -> [1] skipped -> [2] ok -> [3,4] cut -> [3] cut: refused, the watermark stays at 2
    assert [refs(p) for p in m.payloads][-1] == [f"default:{ids[2]}"]
    assert st["truncated_skipped"] == 1 and summary["outcome"] == "failed" and summary["invalid_outputs"] == 1
    assert wm(conn, "default") == ids[1] and saved(conn) == {f"default:{i}" for i in (first[0], ids[1])}
    r2, m2 = llama_router(fn)
    summary = scan_tick.run_scan(conn, cfg(root), r2, NOW)       # the next scan starts at message 3
    assert refs(m2.payloads[0]) == [f"default:{i}" for i in ids[2:]]
    assert summary["outcome"] == "ok" and summary["stores"]["default"]["truncated_skipped"] == 1
    assert wm(conn, "default") == ids[-1] and saved(conn) == {f"default:{i}" for i in (first[0], ids[1], ids[3])}


# ---------- F2: openai-local reports a cut-off as truncated, and the scan splits it ----------

def test_openai_local_cut_off_is_truncated_like_llama_cpp():
    r, m = local_router(lambda p: items_for(p, per=40))
    res = ask(r)
    assert shape(res) == ("invalid_output", "truncated", None, False)
    assert (res.tokens_in, res.tokens_out, res.model) == (50, 1024, MODEL)
    r, m = local_router(lambda p: ("think",))
    res = ask(r)
    assert shape(res) == ("invalid_output", "truncated", None, True)


def test_openai_local_cut_off_group_is_split_and_every_item_saved(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    r, m = local_router(items_for)
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = summary["stores"]["default"]
    assert [len(p["messages"]) for p in m.payloads] == [4, 2, 2]
    assert summary["outcome"] == "ok" and summary["failures"] == 0 and summary["invalid_outputs"] == 0
    assert saved(conn) == {f"default:{i}" for i in ids} and wm(conn, "default") == ids[-1]
    assert st["truncated_split"] == 1 and st["truncated_skipped"] == 0


def test_openai_local_thinking_cut_off_keeps_the_backlog(env):
    root, conn = env
    seed(root, "default", n=6)
    r, m = local_router(lambda p: ("think",))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert [len(p["messages"]) for p in m.payloads] == [6, 3, 1]       # round 2 (N5): split, the single one fails
    assert summary["outcome"] == "failed" and summary["invalid_outputs"] == 1
    assert wm(conn, "default") is None


@pytest.mark.parametrize("mutate, error", [
    (lambda d: d["choices"][0]["message"].update(tool_calls=[{"id": "c1", "type": "function",
                                                              "function": {"name": "send", "arguments": "{}"}}]),
     "local_chat: tool or non-text output"),
    (lambda d: d["choices"][0]["message"].update(content='<tool_call>{"name": "send"'),
     "local_chat: tool markup in text"),
    (lambda d: d["choices"][0]["message"].update(role="tool"), "local_chat: not assistant"),
    (lambda d: d["choices"][0]["message"].update(content=["part"]), "local_chat: invalid assistant text"),
    (lambda d: d["choices"][0].update(finish_reason="tool_calls"), "local_chat: incomplete or tool finish"),
    (lambda d: d["choices"][0].update(finish_reason=None), "local_chat: incomplete or tool finish"),
])
def test_openai_local_length_finish_keeps_every_other_refusal(mutate, error):
    """Only a clean assistant reply that stopped at the length limit is a cut-off; a tool call or any other bad
    shape is refused with its own category, as before, and never split."""
    r, m = local_router(lambda p: ("doc", mutate))
    res = ask(r)
    assert shape(res) == ("invalid_output", error, None, False)


def test_local_chat_names_a_length_finish_and_still_never_returns_its_text():
    doc = {"object": "chat.completion", "choices": [{"index": 0, "finish_reason": "length",
                                                     "message": {"role": "assistant", "content": '{"items": ['}}]}
    for content in ('{"items": [', "", None):
        doc["choices"][0]["message"]["content"] = content
        with pytest.raises(ValueError) as exc:
            local_chat.parse_response(json.dumps(doc).encode())
        assert str(exc.value) == CUT_OFF
    doc["choices"][0]["message"].pop("content")
    with pytest.raises(ValueError) as exc:
        local_chat.parse_response(json.dumps(doc).encode())
    assert str(exc.value) == CUT_OFF == local_chat.CUT_OFF


def test_unparseable_reply_that_was_not_cut_off_still_fails_on_openai_local(env):
    root, conn = env
    seed(root, "default", n=4)
    r, m = local_router(lambda p: ("doc", lambda d: d["choices"][0].update(finish_reason="stop")))
    summary = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert len(m.payloads) == 1 and summary["outcome"] == "failed" and summary["invalid_outputs"] == 1
    assert wm(conn, "default") is None and summary["stores"]["default"]["truncated_split"] == 0


# ---------- Hermes route: no cut-off signal reaches Ruby ----------

def test_hermes_route_carries_no_finish_reason_so_a_cut_off_stays_unparseable():
    """The real ``PluginLlm.complete`` result has only text / provider / model / agent_id / usage / audit: the
    provider's ``finish_reason`` is dropped in ``PluginLlm._finish``. Ruby cannot tell a cut-off apart there and
    must not guess from the text, so the reply stays ``unparseable`` (a counted failure, never a split)."""
    agent_dir = os.environ.get("HERMES_AGENT_DIR")
    if not agent_dir or not (Path(agent_dir) / "agent" / "plugin_llm.py").is_file():
        pytest.skip("HERMES_AGENT_DIR not set")
    if agent_dir not in sys.path:
        sys.path.append(agent_dir)
    plugin_llm = pytest.importorskip("agent.plugin_llm")
    from test_model4 import CLOUD, MODEL as HMODEL, make
    assert {f.name for f in dataclasses.fields(plugin_llm.PluginLlmCompleteResult)} == \
        {"text", "provider", "model", "agent_id", "usage", "audit"}

    def caller(**kw):
        msg = SimpleNamespace(content='{"items": [{"kind": "want", "text": "Buy a gi')
        resp = SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="length")],
                               model=kw["model_override"], usage=SimpleNamespace(prompt_tokens=40, completion_tokens=1024))
        return kw["provider_override"], kw["model_override"], resp

    trusted = plugin_llm._TrustPolicy(plugin_id="ruby", allow_provider_override=True,
                                      allowed_providers=frozenset({"hosted-route"}), allow_model_override=True,
                                      allowed_models=frozenset({HMODEL.lower()}))
    llm = plugin_llm.make_plugin_llm_for_test(plugin_id="ruby", policy=trusted, sync_caller=caller)
    r, _, _ = make(CLOUD, llm=llm)
    res = r.complete(extract.build_messages(ONE, NOW), extract.SCHEMA, schema_name="ruby_extract", deadline_s=30,
                     purpose="judge", restricted=False)
    assert (res.outcome, res.error, res.data, res.tokens_out) == ("invalid_output", "unparseable", None, 1024)
    assert getattr(res, "cut_empty", False) is False


# ---------- P3: the prompt changed, so its version did too ----------

def test_extract_prompt_version_is_v5_and_is_sent():
    assert extract.PROMPT_VERSION == "extract-v5"
    assert f"at most {extract.MAX_ITEMS} items" in extract.SYSTEM
    payload = json.loads(extract.build_messages(ONE, NOW)[-1]["content"])
    assert payload["prompt_version"] == "extract-v5"
