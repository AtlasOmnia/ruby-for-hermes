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
recipes pass Ruby's own config loader (`core/tests/test_local_inference_recipes.py`). The Ollama recipe was run
against Ollama 0.30.5 on Windows, CPU only, with a small 4B model and invented data. Ruby accepted 24 of 25 replies
across extraction, memory, look-up questions, mail triage and anticipation. The other request, a mail triage with 50
messages, got HTTP 400 from Ollama. Regular check-ins and the dream were not part of that run, and it says nothing
about how good the answers are. The LM Studio recipe has not been run against a real server.

Choose a model that answers **without a thinking step**. Ruby sends no thinking switch to these servers, and a thinking
model can spend all of `max_tokens` on its reasoning. Ruby then reads nothing from the cut-off reply: a check-in counts it as `truncated`, and the conversation scan asks again about fewer messages and, if one message alone is still cut off, skips it as described in [What Ruby reads from your chats](USER-GUIDE.md#what-ruby-reads-from-your-chats).

### Ollama

Ollama listens on port 11434 by default. Model ids carry a tag, for example `your-model:8b`. Pull the model first, then
use the id exactly as `/v1/models` lists it. The list shows every model on disk, and Ollama loads the model at Ruby's
first request.

Without a GPU, Ollama 0.30.5 uses a context of 4,096 tokens, which is too small for Ruby's larger requests: Ollama
answers HTTP 400 or cuts the prompt or the reply. Set `OLLAMA_CONTEXT_LENGTH=16384` for the server before you start it
(this needs more memory).

```json
{
  "schema": "ruby-router/v1",
  "client": "openai-local",
  "base_url": "http://127.0.0.1:11434",
  "model": "your-model:8b",
  "temperature": 0.2,
  "top_p": 0.9,
  "max_tokens": 1024,
  "connect_timeout_s": 5,
  "total_timeout_s": 300
}
```

### LM Studio

Start the local server in LM Studio (port 1234 by default) and load the model you want Ruby to use, with a context
length of 16,384 tokens if your memory allows it. Leave "Serve on Local Network" off, because Ruby connects to
`127.0.0.1` only. If another program already uses port 1234, choose a free port in LM Studio and in `base_url`. Use the
id that `/v1/models` lists:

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

Ruby's regular check-ins, extraction, memory, asks (look-up questions), mail triage, anticipation and scan recovery
send their requests to this server. They need the model to be available, not idle: if the server is busy with another
app, it queues Ruby's request. To keep Ruby away while something else uses the GPU, use Ruby's
[GPU lease](#availability-and-idle). The dream's model stage does not use the model in this mode unless you
[allow it](#let-the-overnight-dream-use-this-server), because a generic server cannot show that it is idle.

This client has no thinking switch. A model that reasons before it answers spends part of `max_tokens` on that. A
reply that stops at the limit is still read if it holds a whole answer. Otherwise it is recorded as `truncated`. If
that happens often, raise `max_tokens` (at most 4096) or turn reasoning off in the server.

A server on another machine, a remote provider and any API key are refused by this client. A remote model needs the
separate, explicitly approved [Hermes model route](HERMES-MODEL.md).

### Let the overnight dream use this server

This is off by default. Add one line to `dream.json` in the Ruby data directory (create the file if there is none):

```
{"schema": "ruby-dream/v1", "idle_policy": "available"}
```

Ruby cannot tell whether an OpenAI-compatible server is busy. With this setting you accept that an overnight request
may queue behind, or slow down, other work on that server. Ruby then waits only until the server lists the model and
Ruby's own GPU lease is free. It never reports the server as idle. The dream window, stage deadlines and hourly
retries are the same as with llama.cpp, and there is still no fallback to another server.

The default, `"proven"`, uses the model overnight only when llama.cpp shows a free slot. Choosing the `openai-local`
client does not turn this on by itself, because that choice was made while the dream did no model work with it. The
setting changes nothing for the llama.cpp client. A Ruby version without the setting refuses a `dream.json` that has
it (`config_invalid`), so remove the line before you go back to one.

## What the client enforces

| Area | Rule |
| --- | --- |
| Endpoint | `base_url` must be exactly `http://127.0.0.1:<port>` (port 1–65535). `localhost`, `::1`, `127.0.0.2`, short forms such as `127.1`, any other address, `https`, a path, a query and userinfo are all refused. |
| Fallback | None of any kind. `fallbacks` and `allowed_hosts` must be empty. If the local server is offline, times out or fails, that is the final outcome. |
| Credentials | None. `api_key_env` must be null. The transport has no header parameter, so no `Authorization`, cookie or proxy header is sent. |
| Proxies and redirects | The client opens one direct `http.client` connection to `127.0.0.1`. `HTTP(S)_PROXY` and `ALL_PROXY` are not read, and no tunnel is used. A 3xx response is returned as `http_error` / `http_3xx` and never followed. |
| Paths | Only `GET /v1/models` and `POST /v1/chat/completions`. `/slots`, `/models`, load and unload endpoints are never called. |
| Request | Plain non-streaming chat built by `core/ruby/local_chat.py`: `{model, messages, stream: false, max_tokens, temperature, top_p, response_format}`. Messages may only use the roles system, user and assistant, and each `content` must be bounded plain text. The body is at most 256 KiB. `response_format` carries the expected JSON schema. No `tools` or thinking switch is sent. |
| Response | Read with `Accept-Encoding: identity`, and a compressed reply is refused. At most 256 KiB is read, checked against `Content-Length` and while reading. Strict UTF-8 JSON with no duplicate keys. Exactly one choice, `finish_reason` `"stop"` (or `"length"` if the reply still holds a whole answer), and an assistant message with no tool calls, function calls, refusal or tool markup. Reasoning fields are dropped. After that, the same JSON-schema validation as the llama.cpp client runs on Ruby's side. |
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
- `unloaded`: `idle`, wait. With a llama.cpp router this client never causes a model load or a model swap.

A server that reports no status, such as Ollama, counts as available as soon as it lists the model. It may then load
the model, or replace another one, when Ruby's request arrives.

Ruby's GPU lease is still honoured.

A generic server does not report whether a slot is free, so this client **cannot prove the server is idle**, and
Ruby never records that it was. There are two gates:

- `Router.wait_available(...)` and `Router.complete(...)` need availability only. The server queues the requests
  itself.
  - A regular check-in waits here up to its usual deadline, then checks availability again just before it sends. A
    held GPU lease, a loading model or another loaded model is waited on (`skipped_busy` at the deadline). An offline
    server is polled again for `offline_grace_s` (90 s by default), then the check ends `skipped_offline`. A model that
    isn't listed ends the check as `router:model_missing`. After a wait of more than 5 minutes Ruby reads your sources
    again before it asks the model.
  - Scan recovery checks once, without waiting, before each session store.
  - Extraction, memory, asks, mail triage and anticipation call `complete` directly.
- `Router.wait_ready(...)` returns `busy_timeout` with reason `idle_unprovable` straight away. The dream uses this
  gate by default, so its model stage, including learn, does no model work while `openai-local` is selected, unless you
  [allow it](#let-the-overnight-dream-use-this-server). It then records busy or skipped, and nothing is sent.
- With the llama.cpp client, `wait_available` is exactly `wait_ready`, so nothing changes there.

## Known gaps and limitations

- **The dream's model stage is off in this mode unless you [allow it](#let-the-overnight-dream-use-this-server).** By
  default it waits for an idle server, which this client cannot prove and does not guess.
- **A check-in can compete with other apps.** Ruby cannot see that the server is busy, so a check-in may queue behind
  another app's request, or that app behind Ruby's. A request that gets no reply within `total_timeout_s` is recorded
  as `router:timeout`.
- **Long snapshots are cut earlier.** One message to this client holds at most 32,768 characters. When a check-in's
  snapshot is longer, Ruby leaves out more records than with llama.cpp (up to 48,000 characters) and counts them as
  omitted.
- **The morning brief can fail on a very full day.** It is not shortened for this client. In a test with 140 tasks its
  message was over the 32,768-character limit, so nothing was sent to the model and the brief ended as `failed`.
- **The schema is a request, not a guarantee.** Ruby sends the expected JSON schema as `response_format`, as it does with
  llama.cpp. A server or model that ignores it can still answer in another shape. Ruby checks every reply after it
  arrives and refuses a wrong one as `invalid_output`. A server that does not accept `response_format` answers with an
  error, which Ruby records as `http_error`.
- **Strict reply allowlist.** Extra keys in a choice or message are rejected as `invalid_output`. One example is
  vLLM's `stop_reason`. Replies longer than 16,384 characters, and replies cut off before a whole answer
  (`finish_reason: "length"`), are also rejected. Ollama 0.30.5 replies pass these rules (a `reasoning` field is dropped). No real LM Studio or vLLM
  output has been captured yet.
- **Deadline overrun.** The total deadline is checked between body reads. A single blocked read can therefore run
  past it by up to one socket timeout. That timeout is never longer than the time that was left when the request was
  sent.
- **llama.cpp client unchanged.** The default client keeps its own rules, including its accepted hosts. Its
  `http_transport` does not check `RUBY_NO_NETWORK`. Isolation for that client comes from the test and smoke
  harnesses.
- **Tested environment.** The test suite runs offline with an injected fake transport and a fake `http.client`
  connection. One manual run used a real Ollama 0.30.5 server on Windows with invented data.
