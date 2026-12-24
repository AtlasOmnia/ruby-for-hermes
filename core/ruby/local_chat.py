"""Local-only OpenAI-compatible chat codec (Beta 6 T3). Pure: no IO, no network, no tools.

``build_request`` encodes a bounded, non-streaming plain chat for the fixed loopback endpoint
``http://127.0.0.1:{port}/v1/chat/completions``. ``parse_response`` returns only bounded assistant text and rejects
anything that looks like a tool or function call, a streamed or truncated answer, or an ambiguous document. Transport
is owned by the caller. Every ``ValueError`` names a category only and never echoes input content. A clean assistant
reply that stopped at the length limit (``finish_reason`` ``length``) is refused by ``parse_response`` as
:data:`CUT_OFF` (issue #33), so the caller can tell a cut-off apart from any other refusal. ``parse_reply`` runs the
same checks and returns such a reply's text with a cut-off flag instead, so the router can accept a whole answer that
happened to end at the limit (as the llama.cpp client does) and read nothing from a partial one.
"""
from __future__ import annotations

import json
import re

MAX_TOKENS = 1024
MAX_TOKENS_CEILING = 4096  # = router.MAX_TOKENS_CEILING
MAX_MESSAGES = 64
MAX_MESSAGE_CHARS = 32_768
MAX_REQUEST_BYTES = 262_144
MAX_MODEL_CHARS = 128
MAX_RESPONSE_BYTES = 262_144
MAX_REPLY_CHARS = 16_384

ROLES = ("system", "user", "assistant")
CUT_OFF = "local_chat: cut off at the length limit"
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
_SCHEMA_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TOOL_MARKUP_RE = re.compile(r"<\|?/?\s*(tool_call|tool_calls|function_call|function=|function>)", re.IGNORECASE)
# Message keys an OpenAI-compatible server may send; the ones in _MUST_BE_EMPTY must be null/absent/empty.
_MESSAGE_KEYS = frozenset({"role", "content", "tool_calls", "function_call", "refusal", "audio", "annotations",
                           "reasoning_content", "reasoning"})
_MUST_BE_EMPTY = ("tool_calls", "function_call", "refusal", "audio", "annotations")
_CHOICE_KEYS = frozenset({"index", "message", "finish_reason", "logprobs"})
# vLLM adds these to every choice (0.35.0, issue #19). Ruby asks for none of them, so they must be empty; only ``stop_reason``
# may hold a token id, which vLLM reports for a model with more than one end token.
_VLLM_CHOICE_KEYS = frozenset({"stop_reason", "token_ids", "routed_experts", "weight_versions"})


def _fail(category: str) -> ValueError:
    return ValueError(f"local_chat: {category}")


def _plain_text(value, limit: int) -> bool:
    if not isinstance(value, str) or len(value) > limit or _CONTROL_RE.search(value):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _sampler(max_tokens, temperature, top_p) -> dict:
    if type(max_tokens) is not int or not 1 <= max_tokens <= MAX_TOKENS_CEILING:
        raise _fail("invalid max_tokens")
    extra = {}
    for key, value, lo, hi in (("temperature", temperature, 0.0, 2.0), ("top_p", top_p, 0.0, 1.0)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi \
                or (key == "top_p" and value == 0):
            raise _fail(f"invalid {key}")
        extra[key] = value
    return extra


def build_request(*, port: int, model: str, messages: list, max_tokens: int = MAX_TOKENS,
                  temperature: float | None = None, top_p: float | None = None, schema: dict | None = None,
                  schema_name: str | None = None) -> tuple[str, bytes]:
    """Return ``(url, body)`` for a bounded non-streaming plain chat on loopback ``port``. The optional sampler
    (``max_tokens`` up to ``MAX_TOKENS_CEILING``, ``temperature``, ``top_p``) is added only when given, so the
    default body is unchanged. ``schema`` (with ``schema_name``) is sent as ``response_format`` so the server knows which
    JSON is expected; it is guidance only, and the caller still validates the reply."""
    sampler = _sampler(max_tokens, temperature, top_p)
    if type(port) is not int or not 1 <= port <= 65535:
        raise _fail("invalid port")
    if (not isinstance(model, str) or len(model) > MAX_MODEL_CHARS or not _MODEL_RE.fullmatch(model)
            or "//" in model or ".." in model):
        raise _fail("invalid model")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise _fail("invalid messages")
    out = []
    for m in messages:
        if not isinstance(m, dict) or set(m) != {"role", "content"}:
            raise _fail("invalid message shape")
        if m["role"] not in ROLES:
            raise _fail("invalid message role")
        if not _plain_text(m["content"], MAX_MESSAGE_CHARS):
            raise _fail("invalid message content")
        out.append({"role": m["role"], "content": m["content"]})
    if out[-1]["role"] != "user":
        raise _fail("last message must be user")
    fmt = {}
    if schema is not None:
        if type(schema) is not dict or type(schema_name) is not str or not _SCHEMA_NAME_RE.fullmatch(schema_name):
            raise _fail("invalid schema")
        fmt["response_format"] = {"type": "json_schema",
                                  "json_schema": {"name": schema_name, "strict": True, "schema": schema}}
    try:
        body = json.dumps({"model": model, "messages": out, "stream": False, "max_tokens": max_tokens, **sampler, **fmt},
                          ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise _fail("invalid schema") from None
    if len(body) > MAX_REQUEST_BYTES:
        raise _fail("request too large")
    return f"http://127.0.0.1:{port}/v1/chat/completions", body


def _no_duplicates(pairs):
    doc = {}
    for k, v in pairs:
        if k in doc:
            raise _fail("duplicate key")
        doc[k] = v
    return doc


def _no_constant(_name):
    raise _fail("non-finite number")


def _empty(value) -> bool:
    return value is None or value == [] or value == {}


def parse_response(raw: bytes) -> str:
    """Return the assistant text of one complete, tool-free, non-streamed chat completion."""
    text, cut = parse_reply(raw)
    if cut:
        raise ValueError(CUT_OFF)
    return text


def parse_reply(raw: bytes) -> tuple[str, bool]:
    """Like :func:`parse_response`, but a reply that stopped at the length limit is returned as ``(text, True)``
    (``""`` when it has no content) after every other check, so the caller can tell whether it still holds a whole
    answer (issue #33). Any other reply is ``(text, False)``."""
    if type(raw) is not bytes:
        raise _fail("response not bytes")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise _fail("response too large")
    try:
        text = raw.decode("utf-8")
        doc = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except ValueError as exc:  # UnicodeDecodeError and JSONDecodeError are ValueErrors
        if str(exc).startswith("local_chat:"):
            raise
        raise _fail("response not json") from None
    if not isinstance(doc, dict):
        raise _fail("response not object")
    if "error" in doc:
        raise _fail("server error")
    if doc.get("object", "chat.completion") != "chat.completion":
        raise _fail("not a chat completion")
    choices = doc.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise _fail("expected one choice")
    choice = choices[0]
    if not isinstance(choice, dict) or not set(choice) <= _CHOICE_KEYS | _VLLM_CHOICE_KEYS:
        raise _fail("invalid choice")
    if any(choice.get(k) is not None and not (k == "stop_reason" and type(choice[k]) is int) for k in _VLLM_CHOICE_KEYS):
        raise _fail("invalid choice")
    if choice.get("index", 0) != 0 or type(choice.get("index", 0)) is not int:
        raise _fail("invalid choice index")
    finish = choice.get("finish_reason")
    if finish not in ("stop", "length"):
        raise _fail("incomplete or tool finish")
    message = choice.get("message")
    if not isinstance(message, dict) or not set(message) <= _MESSAGE_KEYS:
        raise _fail("invalid message")
    if message.get("role") != "assistant":
        raise _fail("not assistant")
    for key in _MUST_BE_EMPTY:
        if not _empty(message.get(key)):
            raise _fail("tool or non-text output")
    content = message.get("content")
    if finish == "length":   # every check above still applies; empty content (all reasoning) is a cut-off too
        if content is not None and not _plain_text(content, MAX_REPLY_CHARS):
            raise _fail("invalid assistant text")
        if content is not None and _TOOL_MARKUP_RE.search(content):
            raise _fail("tool markup in text")
        return content or "", True
    if not _plain_text(content, MAX_REPLY_CHARS) or not content.strip():
        raise _fail("invalid assistant text")
    if _TOOL_MARKUP_RE.search(content):
        raise _fail("tool markup in text")
    return content, False
