"""PLAN-R3 T7 / RC13 / J6 / F3: the prep worker's three provider adapters, and fakes for tests.

Worker-only (``ruby-prep`` profile): never imported by Ruby and never installed into Ruby's profile
(``rubyctl.PREP_ONLY``).

Interfaces (each a small object; the worker calls nothing else):
- search: ``search(query, max_results, timeout_s) -> [url, ...]``; only the result URLs are used (titles and snippets
  are never passed on). Real: :class:`HermesSearch`, Hermes' own ``web_search_tool``.
- page text: ``text(url, timeout_s, max_chars) -> str``. Real: :class:`HermesPages`, Hermes' own ``web_extract_tool``
  (page text, no LLM), one URL per call.
- model: ``complete(messages, schema, timeout_s) -> str`` (the raw reply content) and ``thinking`` (whether the call
  asks for thinking). Real: :class:`LocalModel` (local Qwen on loopback; thinking on with the llama.cpp client, J6;
  the openai-local client has no thinking switch, RC5). Tool-less: the request carries messages and a JSON schema only.
  A busy model raises :class:`Busy` (retry at the next poll).

F3: Ruby codes no web provider itself. The search and page-text providers are the ones the user chose in Hermes for
the ``ruby-prep`` profile (``config.yaml`` ``web.search_backend`` / ``web.extract_backend``, else ``web.backend``;
:func:`web_providers`). Hermes' tools are imported LAZILY, inside the real adapters' methods only, so importing this
module (or the worker) never needs Hermes. The job is a Hermes no-agent script: on a managed install Hermes runs it
with its own dependency venv and puts the Hermes checkout on ``sys.path`` right after the script's folder
(``cron/scheduler_script.py`` ``_posix_cron_script_argv``), with ``HERMES_HOME`` set to the profile, so
``tools.web_tools`` and ``hermes_cli.config`` resolve to that profile's choices and keys. When the profile names no
search or no page-text provider, nothing is sent (:class:`NotConfigured`); Hermes' autodetect and keyless free tier
never count as a choice. The real adapters are never called by any test; a live smoke needs the owner's approval.
"""
from __future__ import annotations

import asyncio
import json
import threading
from urllib.parse import urlsplit

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
MODEL_CLIENTS = ("llama.cpp", "openai-local")
GATEWAY = "nous"                  # Hermes' managed Tool Gateway selection (``web.use_gateway``)
_TRUE = (True, "true", "yes", "on", "1")


class AdapterError(RuntimeError):
    """A provider failed; the message is never shown or stored."""


class Busy(AdapterError):
    """The local model is busy: the worker retries at the next poll, within the request's expiry."""


class NotConfigured(AdapterError):
    """The ``ruby-prep`` profile names no web search or no page-text provider in Hermes: nothing was sent."""


# ---------------------------------------------------------------- the user's Hermes web providers

def web_providers(web) -> dict:
    """``{"search": name | None, "extract": name | None}`` from a Hermes ``web:`` config section, by Hermes' own
    selection keys (``tools/web_tools.py`` ``_get_search_backend`` / ``_get_extract_backend``;
    ``tools/tool_backend_helpers.py`` ``read_selection``): search = ``web.search_backend``, else ``web.backend``;
    page text = ``web.extract_backend``, else ``web.backend``; ``web.use_gateway`` true = Hermes' managed gateway.
    Only an explicit choice counts. Names are read, never printed."""
    if not isinstance(web, dict):
        return {"search": None, "extract": None}

    def name(key):
        value = web.get(key)
        return value.strip().lower() if isinstance(value, str) and value.strip() else None

    shared = name("backend") or (GATEWAY if web.get("use_gateway") in _TRUE else None)
    return {"search": name("search_backend") or shared, "extract": name("extract_backend") or shared}


def _profile_web_section():
    """The profile's ``web:`` section through Hermes' own loader (``$HERMES_HOME/config.yaml``)."""
    from hermes_cli.config import load_config      # lazy: Hermes, ruby-prep job only
    return (load_config() or {}).get("web")


def _require_providers() -> None:
    try:
        web = _profile_web_section()
    except Exception as exc:  # noqa: BLE001 -- Hermes or its config unusable: one content-free code
        raise AdapterError("hermes") from exc
    found = web_providers(web)
    if not (found["search"] and found["extract"]):
        raise NotConfigured("not_configured")


def _bounded(call, timeout_s: float, code: str):
    """``call()`` within ``timeout_s`` seconds of wall time. Hermes' tools take no timeout, so the call runs on a
    daemon thread and is abandoned at the limit (its late result is ignored; the cron job's own timeout ends it)."""
    box: dict = {}

    def run():
        try:
            box["value"] = call()
        except BaseException as exc:  # noqa: BLE001 -- reported below as one content-free code
            box["error"] = exc

    thread = threading.Thread(target=run, name="ruby-prep-web", daemon=True)
    thread.start()
    thread.join(max(0.0, float(timeout_s)))
    if thread.is_alive() or "value" not in box:
        raise AdapterError(code)
    return box["value"]


def _json_object(raw, code: str) -> dict:
    try:
        doc = json.loads(raw) if isinstance(raw, str) else None
    except ValueError as exc:
        raise AdapterError(code) from exc
    if not isinstance(doc, dict):
        raise AdapterError(code)
    return doc


# ---------------------------------------------------------------- real adapters (lazy Hermes imports)

class HermesSearch:
    """Web search through Hermes' ``web_search_tool`` with the profile's configured search provider."""

    def search(self, query: str, max_results: int, timeout_s: float) -> list[str]:
        _require_providers()                       # both capabilities chosen, or nothing is sent
        from tools.web_tools import web_search_tool    # lazy: Hermes, ruby-prep job only
        doc = _json_object(_bounded(lambda: web_search_tool(query, max_results), timeout_s, "search"), "search")
        data = doc.get("data")
        rows = data.get("web") if doc.get("success") is True and isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise AdapterError("search")
        return [r["url"] for r in rows if isinstance(r, dict) and isinstance(r.get("url"), str)][:max_results]


class HermesPages:
    """Page text through Hermes' ``web_extract_tool`` (no LLM) with the profile's configured page-text provider:
    one URL per call, ``char_limit`` passed and the text cut again here."""

    def text(self, url: str, timeout_s: float, max_chars: int) -> str:
        _require_providers()
        from tools.web_tools import web_extract_tool   # lazy: Hermes, ruby-prep job only
        raw = _bounded(lambda: asyncio.run(web_extract_tool([url], "markdown", char_limit=max_chars)), timeout_s,
                       "fetch")
        results = _json_object(raw, "fetch").get("results")
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise AdapterError("fetch")
        entry = results[0]
        text = entry.get("content")
        if entry.get("error") or not isinstance(text, str) or not text.strip():
            raise AdapterError("fetch")
        return text[:max_chars]


def local_model_body(model: str, messages: list, schema: dict, *, thinking: bool, max_tokens: int) -> dict:
    """The one chat request: messages and a strict JSON schema, no tools. ``thinking`` adds the llama.cpp switch."""
    body = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": max_tokens, "stream": False}
    if thinking:
        body["response_format"] = {"type": "json_schema",
                                   "json_schema": {"name": "prep_extract", "strict": True, "schema": schema}}
        body["chat_template_kwargs"] = {"enable_thinking": True}
    return body


class LocalModel:
    """Local Qwen on a loopback OpenAI-compatible endpoint. ``client`` = ``llama.cpp`` (thinking on, schema-
    constrained) or ``openai-local`` (no thinking switch; the schema is enforced by the worker's code only)."""

    def __init__(self, base_url: str, model: str, client: str = "llama.cpp", max_tokens: int = 2048):
        parts = urlsplit(base_url) if isinstance(base_url, str) else None
        if (parts is None or parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or parts.username
                or parts.path not in ("", "/") or parts.query):
            raise ValueError("model base_url must be http://127.0.0.1:<port> (loopback only)")
        if not isinstance(model, str) or not model or client not in MODEL_CLIENTS:
            raise ValueError("model and client required")
        self.host, self.port = parts.hostname, parts.port or 80
        self.model, self.client, self.max_tokens = model, client, max_tokens
        self.thinking = client == "llama.cpp"

    def complete(self, messages: list, schema: dict, timeout_s: float) -> str:
        import http.client
        body = local_model_body(self.model, messages, schema, thinking=self.thinking, max_tokens=self.max_tokens)
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout_s)
        try:
            conn.request("POST", "/v1/chat/completions", body=json.dumps(body).encode("utf-8"),
                         headers={"Content-Type": "application/json"})
            res = conn.getresponse()
            raw = res.read(1024 * 1024)
        except OSError as exc:
            raise AdapterError("model") from exc
        finally:
            conn.close()
        if res.status in (429, 503):
            raise Busy("busy")
        if res.status != 200:
            raise AdapterError("model")
        try:
            return json.loads(raw.decode("utf-8"))["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AdapterError("model") from exc


# ---------------------------------------------------------------- fakes (tests and offline qualification)

class FakeSearch:
    """Returns fixed URLs (or raises a given exception); records every query and limit."""

    def __init__(self, urls):
        self.urls = urls
        self.queries: list[str] = []
        self.limits: list[int] = []

    def search(self, query: str, max_results: int, timeout_s: float) -> list[str]:
        self.queries.append(query)
        self.limits.append(max_results)
        if isinstance(self.urls, BaseException):
            raise self.urls
        return list(self.urls)


class FakePages:
    """Returns fixed text per URL (unknown URL = a fetch failure); records every fetch and its timeout."""

    def __init__(self, texts: dict, on_fetch=None):
        self.texts = dict(texts)
        self.on_fetch = on_fetch
        self.fetched: list[str] = []
        self.timeouts: list[float] = []

    def text(self, url: str, timeout_s: float, max_chars: int) -> str:
        self.fetched.append(url)
        self.timeouts.append(timeout_s)
        if self.on_fetch:
            self.on_fetch(url)
        if url not in self.texts:
            raise AdapterError("fetch")
        return self.texts[url]


class FakeModel:
    """``reply(messages, schema)`` -> a dict (sent as JSON) or a string; may raise :class:`Busy`. Records requests."""

    def __init__(self, reply, thinking: bool = True):
        self.reply = reply
        self.thinking = thinking
        self.requests: list[dict] = []

    def complete(self, messages: list, schema: dict, timeout_s: float) -> str:
        self.requests.append({"messages": json.loads(json.dumps(messages)), "schema": schema})
        out = self.reply(messages, schema)
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
