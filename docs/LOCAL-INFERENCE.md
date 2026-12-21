# Local inference: the opt-in `openai-local` client

Ruby sends model requests through one client, `core/ruby/router.py`. By default it talks to **llama.cpp**
(`llama-server`, single-model or router mode), as it always has. Beta 6 adds a second, **opt-in** client for other
OpenAI-compatible servers running on the same machine. Examples are LM Studio, Ollama's `/v1` API, vLLM, or a plain
`llama-server` that should be treated as a generic server.

Nothing changes unless `router.json` says `"client": "openai-local"`.

## Turning it on

Example `router.json` in the Ruby data directory (synthetic port and model id):

```json
{
  "schema": "ruby-router/v1",
  "client": "openai-local",
  "base_url": "http://127.0.0.1:1234",
  "model": "qwen3-8b-instruct",
  "aliases": [],
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 1024,
  "connect_timeout_s": 5,
  "total_timeout_s": 300
}
```

To go back, remove `client` or set it to `"llama.cpp"`.

## Recipes for Ollama and LM Studio

Both servers offer the OpenAI-compatible `/v1` API this client uses. Run the server on the same machine as Ruby,
listening on `127.0.0.1`. Then ask it which model ids it lists, and copy one id exactly into `model`:

```sh
curl -s http://127.0.0.1:11434/v1/models    # Ollama
curl -s http://127.0.0.1:1234/v1/models     # LM Studio
```

Put the file in the Ruby data directory as `router.json`, then run Ruby in practice mode while you check it. These
recipes pass Ruby's own config loader (`core/tests/test_local_inference_recipes.py`). They have not been run against
a real Ollama or LM Studio server, so a reply shape this client refuses would show up as `invalid_output` (see
[Known gaps and limitations](#known-gaps-and-limitations)).

### Ollama

Ollama listens on port 11434 by default. Model ids carry a tag, for example `qwen3:8b`. Pull the model first, then use
the id exactly as `/v1/models` lists it:

```json
{
  "schema": "ruby-router/v1",
  "client": "openai-local",
  "base_url": "http://127.0.0.1:11434",
  "model": "qwen3:8b",
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 1024,
  "connect_timeout_s": 5,
  "total_timeout_s": 300
}
```

### LM Studio

Start the local server in LM Studio (port 1234 by default) and load the model you want Ruby to use. Use the id that
`/v1/models` lists:

```json
{
  "schema": "ruby-router/v1",
  "client": "openai-local",
  "base_url": "http://127.0.0.1:1234",
  "model": "qwen3-8b",
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 1024,
  "connect_timeout_s": 5,
  "total_timeout_s": 300
}
```

### What you get with either recipe

Extraction, memory, asks (look-up questions), mail triage and anticipation send their requests to this server. Ruby's
regular check-ins (judge ticks), the dream's model stage and scan recovery do **not** use the model in this mode,
because a generic server cannot show that it is idle. For those, use llama.cpp with the default client. A server
on another machine, a remote provider and any API key are refused by this client. A remote model needs the
separate, explicitly approved [Hermes model route](HERMES-MODEL.md).

## What the client enforces

| Area | Rule |
| --- | --- |
| Endpoint | `base_url` must be exactly `http://127.0.0.1:<port>` (port 1–65535). `localhost`, `::1`, `127.0.0.2`, short forms such as `127.1`, any other address, `https`, a path, a query and userinfo are all refused. |
| Fallback | None of any kind. `fallbacks` and `allowed_hosts` must be empty. If the local server is offline, times out or fails, that is the final outcome. |
| Credentials | None. `api_key_env` must be null. The transport has no header parameter, so no `Authorization`, cookie or proxy header is sent. |
| Proxies and redirects | The client opens one direct `http.client` connection to `127.0.0.1`. `HTTP(S)_PROXY` and `ALL_PROXY` are not read, and no tunnel is used. A 3xx response is returned as `http_error` / `http_3xx` and never followed. |
| Paths | Only `GET /v1/models` and `POST /v1/chat/completions`. `/slots`, `/models`, load and unload endpoints are never called. |
| Request | Plain non-streaming chat built by `core/ruby/local_chat.py`: `{model, messages, stream: false, max_tokens, temperature, top_p}`. Messages may only use the roles system, user and assistant, and each `content` must be bounded plain text. The body is at most 256 KiB. No `tools`, `response_format` or thinking switch is sent. |
| Response | Read with `Accept-Encoding: identity`, and a compressed reply is refused. At most 256 KiB is read, checked against `Content-Length` and while reading. Strict UTF-8 JSON with no duplicate keys. Exactly one choice, `finish_reason: "stop"`, and an assistant message with no tool calls, function calls, refusal or tool markup. Reasoning fields are dropped. After that, the same JSON-schema validation as the llama.cpp client runs on Ruby's side. |
| Timeouts | A separate connect timeout, then one total deadline that also covers a slowly dripped body. Bounds are the same as for the llama.cpp client: connect 0.1–60 s, total 1–3600 s. The model-list poll uses `min(2 × connect, total)`. |
| `RUBY_NO_NETWORK=1` | Every request is refused before any socket is created. The result is `offline` / `no_network`. |
| Unused llama.cpp knobs | `top_k`, `enable_thinking`, `models_path`, `slots_path` and `context_limit_tokens` must stay unset or at their defaults, because they are not sent. `allow_load_when_idle` must be unset or `false`. |

Every failure is reported as one of the existing router outcomes: `offline`, `timeout`, `http_error`,
`invalid_output`, `model_missing`, `busy_timeout` or `error`. Error codes are fixed categories and never include
prompt or reply text.

## Availability and idle

`GET /v1/models` must list the configured model or one of its aliases. If the server reports llama.cpp
router-mode status, the client uses it:

- `loaded`: available.
- `loading`: wait.
- another model loaded: `other_model`, wait.
- `unloaded`: `idle`, wait. This client never causes a model load or a model swap.

Ruby's GPU lease is still honoured.

A generic server does not report whether a slot is free, so this client **cannot prove the server is idle**. For
that reason it **fails closed** on idle-dependent gates:

- `Router.wait_ready(...)` returns `busy_timeout` with reason `idle_unprovable` straight away. This is the gate
  used by the judge tick's §8 wait-for-busy, the dream start gate and scan recovery's zero-deadline check. As a
  result, those features **do not run model work** while `openai-local` is selected. They record busy or skipped,
  and nothing is sent.
- `Router.complete(...)` and the new `Router.wait_available(...)` need availability only. Callers that call
  `complete` directly (extraction, memory, asks, mail triage, anticipate) do send requests. Learn runs inside the dream, so it stays
  behind the dream's gate. The server queues
  them itself.
- With the llama.cpp client, `wait_available` is exactly `wait_ready`, so nothing changes there.

## Known gaps and limitations

- **Idle-gated features are off in this mode.** That covers judge ticks, the dream model stage and scan recovery.
  Scan recovery injects a llama.cpp-shaped transport wrapper, which the `openai-local` client refuses at
  construction. Its reserved row then ends as `error` / `ConfigError` and nothing is sent.
  Enabling any of them needs a separate decision and parent wiring. One option is a judge gate that uses
  `wait_available`, plus an explicit idle policy for dreaming. This client does not guess.
- **No constrained decoding.** The schema is not sent to the server, so replies are checked only after they arrive.
  A weaker model may produce more `invalid_output` results than llama.cpp with `response_format`.
- **Strict reply allowlist.** Extra keys in a choice or message are rejected as `invalid_output`. One example is
  vLLM's `stop_reason`. Replies longer than 16,384 characters, and truncated replies (`finish_reason: "length"`), are
  also rejected. These rules were tested only with synthetic fixtures. No real LM Studio, Ollama, vLLM or llama.cpp
  output has been captured yet.
- **Deadline overrun.** The total deadline is checked between body reads. A single blocked read can therefore run
  past it by up to one socket timeout. That timeout is never longer than the time that was left when the request was
  sent.
- **llama.cpp client unchanged.** The default client keeps its own rules, including its accepted hosts. Its
  `http_transport` does not check `RUBY_NO_NETWORK`. Isolation for that client comes from the test and smoke
  harnesses.
- **Tested environment.** Offline on macOS with an injected fake transport and a fake `http.client` connection. No
  real socket was opened.
