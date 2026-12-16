"""T3 local chat codec: pure OpenAI-compatible request building and response parsing. No IO, no network."""
from __future__ import annotations

import ast
import json
import socket
from pathlib import Path

import pytest

from ruby import local_chat
from ruby.local_chat import build_request, parse_response

SECRET = "synthetic-private-phrase-7731"
MSGS = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say hi."}]


@pytest.fixture(autouse=True)
def _no_sockets(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network attempted")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def ok_doc(content="Hi there.", **msg_extra):
    message = {"role": "assistant", "content": content, **msg_extra}
    return {"id": "chatcmpl-1", "object": "chat.completion", "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2}}


def raw(doc) -> bytes:
    return json.dumps(doc).encode()


def assert_content_free(exc_info):
    assert SECRET not in str(exc_info.value)


# ---- build_request ---------------------------------------------------------------------------------------------

def test_build_request_fixed_loopback_url_and_plain_nonstreaming_body():
    url, body = build_request(port=18080, model="qwen-local", messages=MSGS)
    assert url == "http://127.0.0.1:18080/v1/chat/completions"
    assert isinstance(body, bytes)
    doc = json.loads(body.decode("utf-8"))
    assert doc == {"model": "qwen-local", "messages": MSGS, "stream": False,
                   "max_tokens": local_chat.MAX_TOKENS}
    assert 16 <= local_chat.MAX_TOKENS <= 4096
    for key in ("tools", "tool_choice", "functions", "function_call", "response_format", "stream_options"):
        assert key not in doc


def test_build_request_is_deterministic_and_copies_input():
    msgs = [dict(m) for m in MSGS]
    a = build_request(port=1, model="m", messages=msgs)
    b = build_request(port=1, model="m", messages=msgs)
    assert a == b
    assert msgs == MSGS


def test_build_request_keeps_unicode_text():
    url, body = build_request(port=65535, model="m", messages=[{"role": "user", "content": "café ☕ 東京"}])
    assert url.endswith(":65535/v1/chat/completions")
    assert json.loads(body)["messages"][0]["content"] == "café ☕ 東京"


@pytest.mark.parametrize("port", [0, -1, 65536, True, False, 18080.0, "18080", None])
def test_build_request_rejects_bad_port(port):
    with pytest.raises(ValueError):
        build_request(port=port, model="m", messages=MSGS)


@pytest.mark.parametrize("model", ["", " ", "m" * 129, "a b", "m\n", "m\x00", "http://evil/x", "m/../x?y", 7, None,
                                   "m@host", "m#frag"])
def test_build_request_rejects_bad_model(model):
    with pytest.raises(ValueError):
        build_request(port=18080, model=model, messages=MSGS)


@pytest.mark.parametrize("model", ["qwen3-8b", "Qwen/Qwen3-8B-GGUF:Q4_K_M", "llama-3.1_8b.instruct"])
def test_build_request_accepts_normal_model_names(model):
    _, body = build_request(port=18080, model=model, messages=MSGS)
    assert json.loads(body)["model"] == model


@pytest.mark.parametrize("messages", [
    [],
    "hello",
    None,
    ({"role": "user", "content": "x"},),
    [["user", "x"]],
    [{"role": "tool", "content": "x", "tool_call_id": "1"}],
    [{"role": "user", "content": "q"}, {"role": "tool", "content": "x"}, {"role": "user", "content": "q"}],
    [{"role": "function", "content": "x"}, {"role": "user", "content": "q"}],
    [{"role": "function", "content": "x", "name": "f"}],
    [{"role": "developer", "content": "x"}],
    [{"role": "user"}],
    [{"content": "x"}],
    [{"role": "user", "content": None}],
    [{"role": "user", "content": [{"type": "text", "text": "x"}]}],
    [{"role": "user", "content": "x", "name": "bob"}],
    [{"role": "assistant", "content": "x", "tool_calls": []}],
    [{"role": "user", "content": "x", "extra": 1}],
    [{"role": "user", "content": "\ud800"}],
    [{"role": "user", "content": "a\x00b"}],
    [{"role": "assistant", "content": "only assistant"}],
])
def test_build_request_rejects_non_plain_messages(messages):
    with pytest.raises(ValueError):
        build_request(port=18080, model="m", messages=messages)


def test_build_request_bounds_count_and_size():
    too_many = [{"role": "user", "content": "x"}] * (local_chat.MAX_MESSAGES + 1)
    with pytest.raises(ValueError):
        build_request(port=18080, model="m", messages=too_many)
    big = [{"role": "user", "content": "x" * (local_chat.MAX_MESSAGE_CHARS + 1)}]
    with pytest.raises(ValueError):
        build_request(port=18080, model="m", messages=big)
    each = local_chat.MAX_MESSAGE_CHARS
    n = local_chat.MAX_REQUEST_BYTES // each + 1
    assert n <= local_chat.MAX_MESSAGES
    total = [{"role": "user", "content": "y" * each}] * n
    with pytest.raises(ValueError):
        build_request(port=18080, model="m", messages=total)
    _, body = build_request(port=18080, model="m", messages=[{"role": "user", "content": "x" * each}])
    assert len(body) <= local_chat.MAX_REQUEST_BYTES


def test_build_request_errors_are_content_free():
    with pytest.raises(ValueError) as e:
        build_request(port=18080, model="m", messages=[{"role": "tool", "content": SECRET}])
    assert_content_free(e)
    with pytest.raises(ValueError) as e:
        build_request(port=18080, model=SECRET + " x", messages=MSGS)
    assert_content_free(e)


def test_build_request_is_keyword_only():
    with pytest.raises(TypeError):
        build_request(18080, "m", MSGS)  # type: ignore[misc]


# ---- parse_response --------------------------------------------------------------------------------------------

def test_parse_response_returns_assistant_text():
    assert parse_response(raw(ok_doc("Hello, Alex.\nSecond line."))) == "Hello, Alex.\nSecond line."


def test_parse_response_tolerates_null_tool_fields_and_reasoning():
    doc = ok_doc("Plain answer.", tool_calls=None, function_call=None, refusal=None, reasoning_content="thought")
    assert parse_response(raw(doc)) == "Plain answer."
    doc = ok_doc("Plain answer.", tool_calls=[])
    assert parse_response(raw(doc)) == "Plain answer."


@pytest.mark.parametrize("mutate", [
    # misleading tool responses (review focus T3)
    lambda d: d["choices"][0]["message"].update(tool_calls=[{"id": "c1", "type": "function",
                                                             "function": {"name": "send", "arguments": "{}"}}]),
    lambda d: d["choices"][0]["message"].update(function_call={"name": "send", "arguments": "{}"}),
    lambda d: d["choices"][0].update(finish_reason="tool_calls"),
    lambda d: d["choices"][0].update(finish_reason="function_call"),
    lambda d: d["choices"][0]["message"].update(content='<tool_call>{"name": "send"}</tool_call>'),
    lambda d: d["choices"][0]["message"].update(content="ok </tool_call>"),
    lambda d: d["choices"][0]["message"].update(content="<|tool_call|>send"),
    lambda d: d["choices"][0]["message"].update(content="<function=send>{}</function>"),
    lambda d: d["choices"][0]["message"].update(content=None, tool_calls=[{"id": "c1"}]),
    lambda d: d["choices"][0]["message"].update(role="tool"),
    lambda d: d["choices"][0]["message"].update(refusal="I can't."),
    lambda d: d["choices"][0]["message"].update(audio={"id": "a"}),
    # streaming / truncated / partial
    lambda d: d.update(object="chat.completion.chunk"),
    lambda d: d["choices"][0].update(delta={"content": "x"}),
    lambda d: d["choices"][0].update(finish_reason="length"),
    lambda d: d["choices"][0].update(finish_reason=None),
    lambda d: d["choices"][0].pop("finish_reason"),
    # shape
    lambda d: d.update(choices=[]),
    lambda d: d.update(choices=[d["choices"][0], d["choices"][0]]),
    lambda d: d.update(choices={"0": d["choices"][0]}),
    lambda d: d.pop("choices"),
    lambda d: d["choices"][0].pop("message"),
    lambda d: d["choices"][0].update(message="hi"),
    lambda d: d["choices"][0]["message"].pop("role"),
    lambda d: d["choices"][0]["message"].pop("content"),
    lambda d: d["choices"][0]["message"].update(content=""),
    lambda d: d["choices"][0]["message"].update(content="   \n"),
    lambda d: d["choices"][0]["message"].update(content=["Hi"]),
    lambda d: d["choices"][0]["message"].update(content=[{"type": "text", "text": "Hi"}]),
    lambda d: d["choices"][0]["message"].update(content=5),
    lambda d: d["choices"][0]["message"].update(content="a\x00b"),
    lambda d: d["choices"][0]["message"].update(content="x" * (local_chat.MAX_REPLY_CHARS + 1)),
    lambda d: d.update(error={"message": "boom"}),
])
def test_parse_response_rejects(mutate):
    doc = ok_doc()
    mutate(doc)
    with pytest.raises(ValueError):
        parse_response(raw(doc))


@pytest.mark.parametrize("blob", [
    b"",
    b"null",
    b"[]",
    b'"Hi"',
    b"\xff\xfe{}",
    b"\xef\xbb\xbf" + raw(ok_doc()),
    b"not json",
    raw(ok_doc())[:-1],
    raw(ok_doc()) + b" trailing",
    b'{"object": "chat.completion", "object": "chat.completion",' + raw(ok_doc())[1:],
    raw(ok_doc()).replace(b'"index": 0', b'"index": NaN'),
    b"data: " + raw(ok_doc()) + b"\n\ndata: [DONE]\n",
])
def test_parse_response_rejects_bad_bytes(blob):
    with pytest.raises(ValueError):
        parse_response(blob)


def test_parse_response_rejects_duplicate_content_key():
    blob = (b'{"object":"chat.completion","choices":[{"index":0,"finish_reason":"stop","message":'
            b'{"role":"assistant","content":"safe","content":"<tool_call>x</tool_call>"}}]}')
    with pytest.raises(ValueError):
        parse_response(blob)


def test_parse_response_bounds_raw_size_before_decoding():
    pad = " " * (local_chat.MAX_RESPONSE_BYTES + 1)
    with pytest.raises(ValueError):
        parse_response(raw(ok_doc()) + pad.encode())
    exact = raw(ok_doc("x" * local_chat.MAX_REPLY_CHARS))
    assert len(exact) <= local_chat.MAX_RESPONSE_BYTES
    assert parse_response(exact) == "x" * local_chat.MAX_REPLY_CHARS


@pytest.mark.parametrize("blob", ["{}", bytearray(b"{}"), memoryview(b"{}"), None])
def test_parse_response_requires_bytes(blob):
    with pytest.raises(ValueError):
        parse_response(blob)


def test_parse_response_errors_are_content_free():
    doc = ok_doc(SECRET, tool_calls=[{"id": "c1", "type": "function", "function": {"name": SECRET}}])
    with pytest.raises(ValueError) as e:
        parse_response(raw(doc))
    assert_content_free(e)
    with pytest.raises(ValueError) as e:
        parse_response(SECRET.encode())
    assert_content_free(e)
    for content in (SECRET + "\x00", f"<tool_call>{SECRET}</tool_call>", SECRET * 2000):
        with pytest.raises(ValueError) as e:
            parse_response(raw(ok_doc(content)))
        assert_content_free(e)


def test_round_trip_with_synthetic_server_reply():
    url, body = build_request(port=18080, model="m", messages=MSGS)
    sent = json.loads(body)
    reply = ok_doc(f"Echo: {sent['messages'][-1]['content']}")
    assert parse_response(raw(reply)) == "Echo: Say hi."
    assert url.startswith("http://127.0.0.1:")


# ---- purity ----------------------------------------------------------------------------------------------------

def test_module_imports_no_io_or_network():
    tree = ast.parse(Path(local_chat.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
            assert node.level == 0, "no relative (cross-module) imports"
    assert names <= {"__future__", "json", "re"}, names
    src = Path(local_chat.__file__).read_text(encoding="utf-8")
    for word in ("open(", "urlopen", "socket", "subprocess", "os.environ", "requests"):
        assert word not in src
