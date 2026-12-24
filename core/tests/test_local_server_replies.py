"""Replies recorded from real servers, through the ``openai-local`` client's own checks (issue #19).

Recorded from vLLM 0.35.0 (CPU build, Qwen3-4B-Instruct-2507) and from LM Studio's headless server 0.1.6+1 (a 4B Qwen3
model). The requests held invented data only; the answer text and the ids are shortened here, every key is as received. vLLM
adds four fields of its own to the choice, so before this Ruby refused every vLLM reply. Offline: the transport is scripted.
"""
from __future__ import annotations

import copy
import json

import pytest

from ruby import local_chat, router
from test_local3 import FakeLocal, MODEL, MSGS, SCHEMA, GOOD, local_cfg, models_raw

ANSWER = json.dumps(GOOD)
VLLM = {
    "id": "chatcmpl-1", "object": "chat.completion", "created": 1798060492, "model": MODEL,
    "choices": [{"index": 0,
                 "message": {"role": "assistant", "content": ANSWER, "refusal": None, "audio": None, "function_call": None,
                             "reasoning": None},
                 "logprobs": None, "finish_reason": "stop", "stop_reason": None, "token_ids": None, "routed_experts": None,
                 "weight_versions": None}],
    "service_tier": None, "system_fingerprint": "vllm-0.35.0-0fa294bc",
    "usage": {"prompt_tokens": 1046, "total_tokens": 1347, "completion_tokens": 301, "completion_tokens_details": None},
    "prompt_logprobs": None, "prompt_token_ids": None, "prompt_text": None, "kv_transfer_params": None,
    "ec_transfer_params": None, "metrics": None}
LM_STUDIO = {
    "id": "chatcmpl-2", "object": "chat.completion", "created": 1798060470, "model": MODEL,
    "choices": [{"index": 0, "message": {"role": "assistant", "content": ANSWER, "reasoning_content": "", "tool_calls": []},
                 "logprobs": None, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 260, "completion_tokens": 130, "total_tokens": 390,
              "completion_tokens_details": {"reasoning_tokens": 0}},
    "stats": {}, "system_fingerprint": MODEL}


def ask(doc):
    t = FakeLocal({"GET /v1/models": [(200, models_raw(MODEL))],
                   "POST /v1/chat/completions": [(200, json.dumps(doc).encode())]})
    return router.Router(local_cfg(), local_transport=t, gpu_lease=lambda: False).complete(MSGS, SCHEMA, "ruby_x", 30)


def choice(doc=VLLM, **over):
    out = copy.deepcopy(doc)
    out["choices"][0].update(over)
    return out


@pytest.mark.parametrize("doc, tokens", [(VLLM, (1046, 301)), (LM_STUDIO, (260, 130))], ids=["vllm", "lm-studio"])
def test_a_recorded_reply_is_read(doc, tokens):
    res = ask(doc)
    assert (res.outcome, res.error, res.data) == ("ok", None, GOOD)
    assert (res.tokens_in, res.tokens_out, res.model) == (*tokens, MODEL)


def test_vllm_names_the_end_token_when_a_model_has_several():
    """Recorded: ``finish_reason`` "stop" with ``stop_reason`` 92, the id of the end token that was not the usual one."""
    assert ask(choice(stop_reason=92)).data == GOOD


def test_a_cut_off_vllm_reply_is_called_truncated():
    doc = choice(finish_reason="length")
    doc["choices"][0]["message"]["content"] = ANSWER[:9]
    res = ask(doc)
    assert (res.outcome, res.error, res.data) == ("invalid_output", "truncated", None)


@pytest.mark.parametrize("over", [
    {"stop_reason": "</answer>"}, {"stop_reason": True}, {"stop_reason": 1.5}, {"stop_reason": {"id": 92}}, {"stop_reason": []},
    {"token_ids": [1, 2]}, {"token_ids": 92}, {"routed_experts": "x"}, {"weight_versions": {"a": 1}}, {"weight_versions": False},
    {"delta": None}, {"vendor_note": None},
], ids=str)
def test_a_vllm_field_with_unexpected_content_or_an_unknown_field_is_still_refused(over):
    """Ruby asks for no stop text, token ids or routing details, so a reply that carries them is not the one it asked for."""
    res = ask(choice(**over))
    assert (res.outcome, res.error, res.data) == ("invalid_output", "local_chat: invalid choice", None)


def test_the_other_checks_still_apply_to_a_vllm_reply():
    doc = choice()
    doc["choices"][0]["message"]["tool_calls"] = [{"id": "x", "type": "function", "function": {"name": "send", "arguments": "{}"}}]
    assert ask(doc).error == "local_chat: tool or non-text output"
    assert ask(choice(finish_reason="tool_calls")).error == "local_chat: incomplete or tool finish"
    with pytest.raises(ValueError, match="expected one choice"):
        local_chat.parse_reply(json.dumps({**VLLM, "choices": VLLM["choices"] * 2}).encode())
