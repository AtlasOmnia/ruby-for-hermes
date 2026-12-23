"""Issue #33, review round 2: cut-off scan answers (review2-scan F1', N5, L1).

F1': a single message whose answer is still cut off is skipped (and marked read) ONLY when the model has shown it
can answer this store: an ok batch for this store earlier in the same scan, or a saved batch in the store's last
recorded scan in which the model replied. Otherwise it is a counted failure that keeps the watermark, so a model that
cuts off every answer drains nothing, over any number of attempts and scans (reviewer probes
``test_r2_scan_items.py::test_red_N1`` / ``test_red_N2``, ported here).
N5: a cut-off batch with no answer text and more than one message is still split; only a single message with no
answer text fails.
L1: on openai-local, a reply that stopped at ``finish_reason`` ``length`` is parsed first; a complete valid answer is
accepted as the llama.cpp client accepts it, and only an unparseable one is ``truncated``.

Every model double sits UNDER the real ``router.Router`` (the doubles of ``test_extract_cutoff_routes``): the
llama.cpp double answers like a llama.cpp server, the openai-local double answers raw bytes like an Ollama / LM
Studio server. The router and ``local_chat`` build every result shape themselves.
"""
from __future__ import annotations

import json

from test_extract import NOW, cfg, env, seed, wm  # noqa: F401  (env is a fixture)
from test_extract_cutoff_routes import (_no_sockets, ask, items_for, llama_router, local_router,  # noqa: F401
                                        more, refs, saved, shape)
from ruby import local_chat, scan_tick

# DeepSeek-R1-distill style: the chat template puts "<think>\n" in the PROMPT, so the reply has no opening tag;
# cut off while still reasoning, the content is plain prose (reviewer probe N1).
R1_REASONING = "Okay, so the user wants me to pull out wants and commitments. Let me look at the first message. It"
PARTIAL = '{"items": [{"kind": "want", "text": "Renew the pa'          # small max_tokens (reviewer probe N2)


def attempts(conn, root, fn, n, make=llama_router):
    """``n`` scan attempts with a fresh router each: (outcome, watermark, truncated_skipped, calls)."""
    out = []
    for _ in range(n):
        r, m = make(fn)
        s = scan_tick.run_scan(conn, cfg(root), r, NOW)
        out.append((s["outcome"], wm(conn, "default"), s["stores"]["default"]["truncated_skipped"], len(m.payloads)))
    return out


def good(p):
    return items_for(p, per=1)


def cut_all(p):
    return ("content", PARTIAL)


# ---------- F1': no evidence that the model answers -> the cut-off single message is a failure ----------

def test_red_N1_reasoning_model_cut_off_every_time_drains_nothing_over_attempts(env):
    root, conn = env
    seed(root, "default", n=6, text="Pick up the dry cleaning Thursday and call Ana about the deposit")
    runs = attempts(conn, root, lambda p: ("content", R1_REASONING), 6)
    assert all(o == "failed" and w is None and t == 0 for o, w, t, _ in runs), runs
    assert saved(conn) == set()


def test_red_N2_small_max_tokens_partial_json_drains_nothing_over_attempts(env):
    root, conn = env
    seed(root, "default", n=4, text="Renew the passport before March and book the vet for Luna")
    runs = attempts(conn, root, cut_all, 4)
    assert all(o == "failed" and w is None and t == 0 for o, w, t, _ in runs), runs
    rows = conn.execute("SELECT outcome, invalid_outputs, failures FROM scans").fetchall()
    assert [tuple(r) for r in rows] == [("failed", 1, 1)] * 4


def test_red_N2_openai_local_partial_json_drains_nothing_over_attempts(env):
    root, conn = env
    seed(root, "default", n=4)
    fn = lambda p: ("doc", lambda d: d["choices"][0]["message"].update(content=PARTIAL))   # noqa: E731
    runs = attempts(conn, root, fn, 4, make=local_router)
    assert all(o == "failed" and w is None and t == 0 for o, w, t, _ in runs), runs


def test_a_lone_cut_off_message_on_a_fresh_store_is_a_failure_not_a_skip(env):
    root, conn = env
    seed(root, "default", n=1)
    r, m = llama_router(lambda p: items_for(p, per=40))
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = s["stores"]["default"]
    assert len(m.payloads) == 1 and s["outcome"] == "failed" and s["invalid_outputs"] == 1 and s["failures"] == 1
    assert wm(conn, "default") is None and st["truncated_skipped"] == 0 and st["batches_failed"] == 1


def test_guard_N3_all_thinking_answer_never_moves_the_watermark_over_attempts(env):
    root, conn = env
    seed(root, "default", n=5)
    runs = attempts(conn, root, lambda p: ("content", "<think>Let me consider each message carefully"), 4)
    assert all(w is None and o == "failed" for o, w, _, _ in runs), runs


# ---------- F1': evidence in the same scan ----------

def test_guard_N4_one_cut_off_message_among_good_ones_is_skipped_once_and_the_rest_saved(env):
    root, conn = env
    ids = seed(root, "default", n=5)
    bad = f"default:{ids[2]}"
    r, m = llama_router(lambda p: cut_all(p) if bad in refs(p) else good(p))
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = s["stores"]["default"]
    # [5] cut -> [2] ok -> [3] cut -> [1] cut: an ok batch came first, so it is skipped -> [2] ok
    assert [len(p["messages"]) for p in m.payloads] == [5, 2, 3, 1, 2]
    assert s["outcome"] == "ok" and wm(conn, "default") == ids[-1] and st["truncated_skipped"] == 1
    assert saved(conn) == {f"default:{i}" for i in ids} - {bad}


def test_an_ok_batch_of_another_store_is_not_evidence_for_this_one(env):
    root, conn = env
    seed(root, "work", n=2)
    r, _ = llama_router(good)
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["stores"]["work"]["batches_ok"] == 1
    seed(root, "default", n=1)
    r, m = llama_router(cut_all)
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert s["outcome"] == "failed" and wm(conn, "default") is None
    assert s["stores"]["default"]["truncated_skipped"] == 0


# ---------- F1': evidence from the store's last recorded scan ----------

def test_a_lone_cut_off_message_is_skipped_once_after_a_scan_that_saved_a_batch_then_fails(env):
    root, conn = env
    ids = seed(root, "default", n=2)
    r, _ = llama_router(good)
    assert scan_tick.run_scan(conn, cfg(root), r, NOW)["outcome"] == "ok" and wm(conn, "default") == ids[-1]
    first = more(root)
    r, m = llama_router(cut_all)
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert s["outcome"] == "ok" and s["stores"]["default"]["truncated_skipped"] == 1 and len(m.payloads) == 1
    assert wm(conn, "default") == first[0] and saved(conn) == {f"default:{i}" for i in ids}
    # that scan saved nothing: the next cut-off message has no evidence left and fails, over every attempt
    more(root)
    runs = attempts(conn, root, cut_all, 3)
    assert all(o == "failed" and w == first[0] and t == 0 for o, w, t, _ in runs), runs


def test_a_model_that_stops_answering_drains_at_most_one_message_over_many_scans(env):
    root, conn = env
    ids = seed(root, "default", n=1)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)
    new = more(root, n=4)
    runs = attempts(conn, root, cut_all, 6)
    assert [w for _, w, _, _ in runs] == [new[0]] * 6, runs
    assert sum(t for _, _, t, _ in runs) == 1 and saved(conn) == {f"default:{ids[0]}"}


def test_a_scan_that_never_asked_the_model_for_this_store_is_passed_over(env):
    root, conn = env
    seed(root, "default", n=2)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)
    r, m = llama_router(good)
    idle = scan_tick.run_scan(conn, cfg(root), r, NOW)                  # nothing new: no model call for the store
    assert idle["outcome"] == "ok" and idle["stores"]["default"]["batches"] == 0 and m.payloads == []
    new = more(root)
    r, m = llama_router(cut_all)
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert s["outcome"] == "ok" and wm(conn, "default") == new[0] and s["stores"]["default"]["truncated_skipped"] == 1


def test_a_failed_scan_that_saved_a_batch_still_shows_the_model_answers(env):
    root, conn = env
    ids = seed(root, "default", n=3)
    bad = {f"default:{ids[1]}", f"default:{ids[2]}"}
    fn = lambda p: cut_all(p) if bad & set(refs(p)) else good(p)   # noqa: E731
    r, _ = llama_router(fn)
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    # [3] cut -> [1] ok -> [2] cut -> [1] skipped -> [1] cut: a second skip is refused, the watermark stays
    assert s["outcome"] == "failed" and wm(conn, "default") == ids[1] and s["stores"]["default"]["batches_ok"] == 1
    r, m = llama_router(fn)
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)                     # the last scan saved a batch: skip once
    assert s["outcome"] == "ok" and wm(conn, "default") == ids[2] and len(m.payloads) == 1
    assert saved(conn) == {f"default:{ids[0]}"}


# ---------- N5: an empty cut-off of several messages is still split ----------

def test_red_N5_empty_cut_off_group_is_split_and_every_message_read(env):
    root, conn = env
    ids = seed(root, "default", n=6)
    r, m = llama_router(lambda p: ("think",) if len(p["messages"]) > 1 else good(p))
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    st = s["stores"]["default"]
    assert s["outcome"] == "ok" and wm(conn, "default") == ids[-1] and saved(conn) == {f"default:{i}" for i in ids}
    assert st["truncated_split"] == 5 and st["truncated_skipped"] == 0 and s["invalid_outputs"] == 0


def test_red_N5_openai_local_empty_cut_off_group_is_split(env):
    root, conn = env
    ids = seed(root, "default", n=4)
    r, m = local_router(lambda p: ("think",) if len(p["messages"]) > 1 else good(p))
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert s["outcome"] == "ok" and saved(conn) == {f"default:{i}" for i in ids} and wm(conn, "default") == ids[-1]


def test_single_message_with_no_answer_text_fails_even_after_a_saved_batch(env):
    root, conn = env
    seed(root, "default", n=2)
    r, _ = llama_router(good)
    scan_tick.run_scan(conn, cfg(root), r, NOW)
    before = wm(conn, "default")
    more(root)
    for reply in (("think",), ("content", "<think>The person wants a gift, so"), ("content", "  \n")):
        r, m = llama_router(lambda p, reply=reply: reply)
        s = scan_tick.run_scan(conn, cfg(root), r, NOW)
        assert s["outcome"] == "failed" and wm(conn, "default") == before, reply
        assert s["stores"]["default"]["truncated_skipped"] == 0


# ---------- L1: openai-local parses a length reply first, like llama.cpp ----------

def _complete(p):
    return json.dumps({"items": good(p)})


def test_red_L1_openai_local_accepts_a_complete_answer_that_stopped_at_length():
    full = '{"items": [{"kind": "want", "text": "book the vet", "due": null, "message_ref": "default:1", ' \
           '"confidence": 0.6}]}'
    r, m = local_router(lambda p: ("doc", lambda d: d["choices"][0]["message"].update(content=full)))
    local = ask(r)
    r, m = llama_router(lambda p: ("content", full))
    llama = ask(r)
    assert shape(local) == shape(llama) == ("ok", None, json.loads(full), False)


def test_L1_openai_local_length_reply_is_judged_like_llama_cpp(env):
    cases = ['{"items": [{"kind": "nope"}]}',                            # complete but not the schema
             "<think>plan</think>" + '{"items": []}',                     # complete after thinking
             '{"items": [', "", "<think>still going", R1_REASONING]       # not a whole answer
    for content in cases:
        r, _ = local_router(lambda p, c=content: ("doc", lambda d: d["choices"][0]["message"].update(content=c)))
        local = ask(r)
        r, _ = llama_router(lambda p, c=content: ("content", c))
        assert shape(local) == shape(ask(r)), content
    assert shape(local)[:2] == ("invalid_output", "truncated")


def test_L1_scan_keeps_a_complete_answer_that_stopped_at_length_on_openai_local(env):
    root, conn = env
    ids = seed(root, "default", n=3)
    r, m = local_router(lambda p: ("doc", lambda d, c=_complete(p): d["choices"][0]["message"].update(content=c)))
    s = scan_tick.run_scan(conn, cfg(root), r, NOW)
    assert len(m.payloads) == 1 and s["outcome"] == "ok" and s["stores"]["default"]["truncated_split"] == 0
    assert saved(conn) == {f"default:{i}" for i in ids} and wm(conn, "default") == ids[-1]


def test_L1_local_chat_still_refuses_tools_and_never_returns_text_from_parse_response():
    doc = {"object": "chat.completion", "choices": [{"index": 0, "finish_reason": "length",
                                                     "message": {"role": "assistant", "content": '{"items": []}'}}]}
    raw = json.dumps(doc).encode()
    assert local_chat.parse_reply(raw) == ('{"items": []}', True)
    try:
        local_chat.parse_response(raw)
    except ValueError as exc:
        assert str(exc) == local_chat.CUT_OFF
    else:
        raise AssertionError("parse_response returned a length reply")
    doc["choices"][0]["message"]["content"] = '<tool_call>{"name": "send"'
    try:
        local_chat.parse_reply(json.dumps(doc).encode())
    except ValueError as exc:
        assert str(exc) == "local_chat: tool markup in text"
    else:
        raise AssertionError("tool markup accepted")
    doc["choices"][0]["message"].pop("content")
    assert local_chat.parse_reply(json.dumps(doc).encode()) == ("", True)
    doc["choices"][0].update(finish_reason="stop", message={"role": "assistant", "content": "{}"})
    assert local_chat.parse_reply(json.dumps(doc).encode()) == ("{}", False)
