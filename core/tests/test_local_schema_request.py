"""The openai-local client tells the server which JSON it expects (``response_format``), as the llama.cpp client does.
Offline: the loopback transport is scripted."""
import json

import pytest

from ruby import local_chat, local_transport, router

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
MSGS = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def make(reply):
    sent = []

    def transport(method, port, path, body, *a, **k):
        sent.append((method, None if body is None else json.loads(body)))
        if method == "GET":
            return 200, json.dumps({"object": "list", "data": [{"id": "m:4b"}]}).encode()
        return reply

    cfg = router.parse_config({"schema": "ruby-router/v1", "client": "openai-local", "base_url": "http://127.0.0.1:11434",
                               "model": "m:4b"})
    return cfg, transport, sent


def answer(text):
    return 200, json.dumps({"object": "chat.completion", "model": "m:4b", "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}).encode()


def run(monkeypatch, reply):
    cfg, transport, sent = make(reply)
    monkeypatch.setattr(local_transport, "request", transport)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)
    res = router.Router(cfg).complete(MSGS, SCHEMA, "ruby_probe", 30)
    return res, [b for m, b in sent if m == "POST"]


def test_the_request_carries_the_schema_and_its_name(monkeypatch):
    res, posts = run(monkeypatch, answer('{"ok": true}'))
    assert res.outcome == "ok" and res.data == {"ok": True}
    assert posts[0]["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "ruby_probe", "strict": True, "schema": SCHEMA}}
    assert posts[0]["messages"] == MSGS and "tools" not in posts[0]


def test_a_reply_outside_the_schema_is_still_refused_by_ruby(monkeypatch):
    res, _ = run(monkeypatch, answer('{"other": 1}'))
    assert res.outcome == "invalid_output" and res.error.startswith("schema:") and res.data is None


def test_a_server_that_refuses_the_schema_is_reported_and_not_asked_again(monkeypatch):
    res, posts = run(monkeypatch, (400, b"{}"))
    assert (res.outcome, res.error) == ("http_error", "http_400") and len(posts) == 1


def test_without_a_schema_the_body_is_unchanged():
    _, body = local_chat.build_request(port=1, model="m", messages=MSGS)
    assert "response_format" not in json.loads(body)


@pytest.mark.parametrize("schema, name", [([], "n"), ("x", "n"), ({}, ""), ({}, "a b"), ({}, "n" * 65), ({}, None),
                                          ({"x": float("nan")}, "n"), ({"x": object()}, "n")])
def test_a_bad_schema_or_name_is_refused(schema, name):
    with pytest.raises(ValueError, match="local_chat: "):
        local_chat.build_request(port=1, model="m", messages=MSGS, schema=schema, schema_name=name)


def test_the_schema_counts_toward_the_request_size():
    with pytest.raises(ValueError, match="request too large"):
        local_chat.build_request(port=1, model="m", messages=MSGS, schema_name="n",
                                 schema={"description": "x" * local_chat.MAX_REQUEST_BYTES})
