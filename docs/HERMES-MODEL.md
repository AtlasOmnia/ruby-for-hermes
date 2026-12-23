# Hermes model route: an explicit model choice (Beta 6, candidate)

Ruby can send its judgment requests to a model the user has already set up in Hermes, instead of a llama.cpp or
local OpenAI-compatible server. The user picks one route and one model, and confirms who receives the data (the
Hermes provider and endpoint), what is shared and what it costs. Ruby never sees a key or token, and nothing falls
back to another model, provider or endpoint.

Status: candidate code. The scheduled path is connected (model8, below): the `[ruby] Tick` cron job reaches the
real Hermes plugin LLM facade through the opt-in `ruby_model` plugin. `rubyctl` installs, upgrades, verifies and
removes the plugin with Ruby (pack9), but never enables it. It is proven offline against the installed Hermes with a
synthetic loopback model endpoint only; no live provider has been used. The overnight dream can use the route only with
[its own permission](#the-overnight-dream-off-by-default). Scan and the other callers still name no scope and stay
closed.

## Scheduled host: the `ruby_model` plugin (model8)

Hermes only hands out `ctx.llm` inside a plugin's `PluginContext`; a no-agent cron script has none. Ruby therefore
ships a small plugin, `core/plugins/ruby_model/`, whose only registration is the CLI command `hermes ruby-model`, with
the actions `tick` and `dream`.

1. The `[ruby] Tick` job runs `ruby_tick.py` → `ruby.hermes_host.main()`.
2. With no saved model choice nothing changes (Hermes' CLI is not imported).
3. With a saved model choice, `main()` runs Hermes' own CLI entry point in the same process
   (`hermes_cli.main.main` with `ruby-model tick`, the `hermes` console script). Hermes discovers plugins with its
   normal gates. Only an **enabled** `ruby_model` plugin, loaded **in-process**, registers the command.
4. The command calls `ruby.hermes_host.serve(ctx.llm, profile=ctx.profile_name)`. `serve` accepts only the exact
   facade Hermes issues to this plugin: `agent.plugin_llm.PluginLlm` itself, plugin id `ruby_model`, Hermes' own trust
   policy loader and no injected caller. The plugin's profile must be the verified profile of the process home.
5. The tick then runs as before: `provider_runtime` → `model_binding.router_factory` → `HermesModel`, with the same
   disclosure hash, consent grant, budget ledger, stale-route and attribution checks.

If the plugin is not enabled, fails to load, or `plugins.isolation: host` is set (Hermes then skips
`register_cli_command`), the command does not exist. The tick then runs without a model capability and holds as
`provider:model:host_capability_missing`. Nothing falls back to the legacy router or another provider.

What the user enables in Hermes for the `ruby` profile (Ruby never writes it). First turn the plugin on for that
profile only:

```sh
hermes -p ruby plugins enable ruby_model                          # Hermes root ~/.hermes
HERMES_HOME=~/.hermes/profiles/ruby hermes plugins enable ruby_model   # any root; the form `rubyctl status` prints
```

A bare `hermes plugins enable ruby_model` acts on the active profile (the root profile unless you ran
`hermes profile use ruby`). The root profile has no copy of the plugin, so there it is not found. Then add the trust
settings to `~/.hermes/profiles/ruby/config.yaml`:

```yaml
plugins:
  enabled: [ruby_model]
  entries:
    ruby_model:
      llm:
        allow_provider_override: true
        allowed_providers: [custom]          # the chosen route's binding
        allow_model_override: true
        allowed_models: [example-model-id]   # the chosen model
```

`allow_profile_override` is not needed (privacy10): Ruby never passes `profile=`, so no auth-profile alias is sent.

Without these trust settings Hermes raises `PluginLlmTrustError` and the tick records
`router:error:refused:host_denied`. No request is sent. `rubyctl status` shows which step is missing:
`plugin ruby_model (opt-in): installed, NOT enabled …` or `enabled by you; trust settings MISSING …`.

What was checked (pack9, `core/tests/test_pack9.py`): `hermes -p ruby plugins list` and the `HERMES_HOME=` form both
list the installed `ruby_model` as a `user` plugin that is `not enabled`. A bare `hermes plugins list` does not list
it, and a bare `hermes ruby-model tick` is not a command. The enable command itself was not run. On a fresh home,
Hermes' plugin CLI first sets up its package runtime over the network, and the tests deny network access. The tests
write `plugins.enabled` into the synthetic `config.yaml` instead, and the real loader reads it.

## The overnight dream (off by default)

**Overnight content may leave this computer if you turn this on.** Ruby cannot prove that a model reached through
Hermes runs locally, so it treats every Hermes route as remote, including one on `127.0.0.1`.

A saved model choice holds the overnight dream. The permission for check-ins never covers the dream, not even one
granted with `--scope dream`. To let the dream use the same model, first
[permit the model for check-ins](PROVIDERS.md#model-permission), then run (with the same label and model):

```
python rubyctl.py providers permit dream <key> --label L --model M --daily-requests N --daily-tokens N \
    --daily-cost-usd C --reserve-usd R
```

This prints the warning, what is sent, the limits and a confirmation code, and writes nothing. Repeat it with
`--confirm-permission CODE` to agree. `providers revoke dream` ends it. The `ruby_model` plugin and its trust settings
(above) are needed as for check-ins.

**What the two model steps send**

| Step | Sent | Never sent |
| --- | --- | --- |
| `learn` | general patterns of when a message helped (a need type, a list or category name and counts) and the known patterns | any pattern with a WORK part, or with words Ruby recognises as a secret |
| `connect` | the day's learned facts, open follow-ups found in your conversations or handed to Ruby by other tools, open tasks, the coming days' calendar events, free evenings, pattern hints | WORK, local-only and pointer-only items, items without a lane, items in which Ruby recognises a password, key or other secret, follow-ups from a source not on Ruby's list, hints based on any of these |

The opt-in [local context](CONTEXT.md) store is not an input of either step. If a hidden event exists, no free evenings
are sent, because their timing would show it. Ruby goes by the lane label and its secret check: an item wrongly labelled personal, or a secret
in a form Ruby does not recognise, is sent.

**Rules**

- The permission is its own file, `hermes-dream-consent.json`, bound to the exact provider, endpoint, model, label,
  profile and limits. It ends for good when you revoke it, disconnect the model, revoke the model permission or roll
  back the router. If the provider, endpoint or model changes in Hermes, requests are refused. Both are checked before
  and after every request, so a change between the start of the night and a request stops that request. A HOLD that
  stops the dream (a plain Controls pause does not) and a saved task choice are checked at the same points. The step
  then ends as `model:refused:revoked` for that night.
- If the permission file is damaged or other users can read it, the dream does not use the model. Revoking or
  disconnecting the model still withdraws the check-in permission, then reports `consent_unreadable` or
  `consent_unsafe`. Delete `hermes-dream-consent.json` to clear the error.
- Nothing is used instead: no other Hermes route and no local server.
- The limits are for the dream alone and come on top of the check-in limits. Ruby normally sends one request per
  step and does not repeat one that failed. If Ruby is stopped during a request (a crash or restart), its next run that
  night can send the same content again. Each of these sends counts toward the limits. Hermes or the provider can also
  retry inside a request; such retries are not counted.
- Ruby cannot tell whether the model is busy and never reports it as idle.
- External dream stages do not run on these nights (`hermes_route`).
- A saved **task** choice still holds the dream. Its steps read stored Todoist and Reminders tasks, which the chosen
  task manager has replaced.

`rubyctl dream status` shows why the model did not finish, for example `model:refused:quota_requests`,
`model:refused:quota_tokens`, `model:refused:quota_cost`, `model:refused:revoked`, `model:refused:secret_detected` or
`model:provider:model:host_capability_missing` (plugin not enabled). The steps that need no model still run.

Ruby Controls does not offer this permission yet; use the command line.

## Install, upgrade, verify and uninstall (pack9)

`rubyctl install` copies `core/plugins/ruby_model/` (`__init__.py`, `plugin.yaml`) to
`<root>/profiles/ruby/plugins/ruby_model/`, beside `ruby_feedback`. It is never copied to the root profile.

- **Never enabled by Ruby.** rubyctl enables only `ruby_feedback`. It has no code path that enables `ruby_model`
  (`plugin_cli` raises on that) and it never writes `plugins.entries.ruby_model`. If its own Hermes call for
  `ruby_feedback` leaves `ruby_model` enabled, install and upgrade disable it again and say so.
- **Refusals before anything is written** (install and upgrade; verify reports the same):
  - `ruby_model` is on `plugins.enabled` while its files are missing. Copying them would turn on an old entry without a
    new step from the user. Remove the entry, or run `rubyctl uninstall`, which disables it through Hermes' CLI.
  - The profile's `config.yaml` has an explicit `_config_version` below 21 and no `plugins.enabled` list. Hermes'
    migration to opt-in plugins (schema 21) would then add every plugin in `plugins/` to `plugins.enabled`. This was
    checked with the real `migrate_config`: `ruby_model` was enabled at version 20, but not for a config with no
    version. Add an explicit `plugins.enabled` list first.
  - A `ruby_model` directory exists in the root `plugins/`, where the root profile would load it.
  - A link anywhere on a target path, or a manifest entry outside `scripts/`, `plugins/ruby_feedback/` or
    `plugins/ruby_model/`. These are the existing containment checks, now covering the new directory.
- **Manifest, edit protection, rollback.** The plugin files are manifest entries like every other file. Verify
  hash-checks them. Upgrade refuses a file edited since install unless `--force` is given. With `--force` it backs
  the edit up to `workspace/upgrade-backups/<ts>/plugins/ruby_model/`. Uninstall keeps edited copies under
  `ruby-archive/removed-<ts>/modified-files/plugins/`.
- **Legacy installs.** A pre-pack9 install has no `ruby_model` files. `rubyctl status` fails with
  `installed file set differs … missing [...ruby_model...]`. `rubyctl upgrade --dry-run` lists the copy and
  `plugin ruby_model: NOT enabled; left off`, and `upgrade` adds the files without enabling them. A user who
  already enabled the plugin keeps that choice through upgrades.
- **Uninstall.** If `ruby_model` is on `plugins.enabled`, uninstall disables it through `hermes plugins disable`
  before removing its files. A stale entry with no manifest is cleaned up the same way. The user's trust block is
  left in place and named in the output.
- **Rolling back to an older rubyctl.** A pre-pack9 `rubyctl` refuses a pack9 manifest
  (`manifest file entry outside the Ruby profile`) and changes nothing. To roll back, run `rubyctl uninstall` with
  the pack9 copy first, then install the older version.

Model routes offered in setup (`hermes_host.reviewed_models`) come from the profile's main Hermes model:

| `model.provider` | Offered |
| --- | --- |
| any fixed provider id, including `custom` on `127.0.0.1` / `localhost` | `hermes-cloud`, "treated as remote" (cloud: cost cap, cloud confirmation, WORK / local-only privacy rule) |
| `auto` / unset | nothing |
| a route whose endpoint is unsafe or ambiguous (see below) | nothing (an issue code only) |

privacy10 (review9 F1): `hermes-local` is gone. An address never proves where a server computes: a loopback server
may forward requests (Ollama `*-cloud` models, LiteLLM-style proxies). `model_binding.classify` grants `local` only to
a `ReviewedRoute(..., "local", endpoint=<exact loopback URL>)`, an explicit reviewed assurance of one endpoint, and
only while the profile still configures exactly that endpoint, unproxied. Ruby ships no such assurance for Hermes
routes. Because Hermes Kanban is a WORK-lane source, its cards are never sent on a `hermes-cloud` route. Since Beta
11.10 (issue #3) the check-in (judge tick) and the Daily Rhythm (morning brief, midday check, wrap-up) leave such
items out before building the request and check the rest; `privacy_excluded` remains the refusal for any request that
would still carry them, and `secret_detected` for any request in which Ruby still recognises a secret.
Both use one rule (`judge_tick._may_leave`): an item may be sent only with an explicit
personal or business lane, not local-only, not pointer-only, and with no password, key or other secret Ruby recognises
in any of its fields. Opaque identifiers at the top level of an item (`ref`, `event_id`, `event_ref`, `occurrence`,
`candidate_id`, `fp`, `subject_hash`, `title_hash`) are not searched for secrets, because a repeating Google Calendar
event's id looks like a token. The dream's `connect` stage leaves out the same lanes and pointer-only items, but looks
for secrets only in `text`, `title`, `category` and `due`, so a check-in can leave out more. The Daily Rhythm runs on a
Hermes model only through the [host relay](HOST-RELAY.md): with a saved Hermes model choice and no relay, it does not
run.

**Endpoint provenance and binding** (`model_binding.route_endpoint`, F3/F4). Each offered adapter carries
`endpoint`, read from the profile config on every inventory (setup, every tick and before and after every request):

| Binding | Endpoint descriptor | Refused |
| --- | --- | --- |
| `custom` | `model.base_url` | `OPENAI_BASE_URL` set to another URL: `endpoint_ambiguous`; no `base_url`: `route_missing` |
| `custom:<name>` | that custom provider's single `base_url` | several different URLs: `route_ambiguous` |
| hosted id (`openrouter`, `anthropic`, ...) | `hermes:<id>` (the built-in endpoint only) | any `model.base_url` or nonempty `*_BASE_URL` environment override, even an unrelated one, is refused |

A URL is named as `scheme://host[:port]/path`. User info, a query, a fragment, another scheme, whitespace or a bad port
is `endpoint_unsafe` (it may carry a credential), and the route is not offered. The endpoint is part of the adapter's
equality, of the `providers.json` binding digest, of the cloud confirmation code and of the consent record, so a moved
endpoint is `changed` / `stale` and refused (`route_unavailable`) until the user confirms again.

## Files

| File | Role |
| --- | --- |
| `core/ruby/hermes_model.py` | `Consent`, `Limits`, the data-sharing and cost `disclosure`, budget ledgers (`FileLedger`, `MemoryLedger`) and `HermesModel`, the capability the host injects |
| `core/ruby/router.py` | `"client": "hermes"`: strict config, `Router(cfg, hermes=HermesModel(...))`, availability, the idle gate and `complete` |
| `core/ruby/judge_tick.py` | The normal judge tick uses `wait_available`, passes `purpose="judge"` and the prompt's WORK / local-only taint, and records refusal codes |
| `core/tests/test_model4.py` | Synthetic proof: Router and the real `tick.run` → `judge_tick` → `judge` → `Router` path, using a fake Hermes host |
| `core/ruby/hermes_host.py` | model8: offers the profile's reviewed model route (privacy10: always `hermes-cloud`); `main` hands a tick with a saved model choice to the plugin; `serve` verifies the host-issued facade |
| `core/tests/test_privacy10.py` | privacy10: offline proof of the endpoint provenance, disclosure, label, binding, per-request re-check and v1 invalidation |
| `core/plugins/ruby_model/` | model8: the opt-in Hermes plugin; registers only `hermes ruby-model` (`tick`, `dream`) |
| `core/tests/test_model8.py` | model8: the installed Hermes cron, plugin loader, CLI, `ctx.llm` and `call_llm` against a loopback endpoint, with every refusal |
| `core/rubyctl.py` | pack9: installs, upgrades, verifies and uninstalls `plugins/ruby_model/` with Ruby; never enables it |
| `core/tests/test_pack9.py` | pack9: the install lifecycle and its refusals, and the `rubyctl`-installed copy serving a cron tick through the real loader only after the user's enable |

## `router.json`

```json
{
  "schema": "ruby-router/v1",
  "client": "hermes",
  "model": "example-model-id",
  "hermes": {"route": "assistant", "account": "my-label"},
  "temperature": 0.2,
  "max_tokens": 1024,
  "total_timeout_s": 300
}
```

`route` is the reviewed alias and `account` is the user's label for the choice (kept in Ruby; never sent, never a
credential or account selector). `base_url`, `allowed_hosts`, `fallbacks`, `aliases`,
`api_key_env`, `context_limit_tokens`, `gpu_lease_path`, the llama.cpp-only settings (`top_k`, `enable_thinking`,
`models_path`, `slots_path`) and `allow_load_when_idle: true` are all refused. A `hermes` block on the `llama.cpp` or
`openai-local` client is refused, and those clients refuse a `hermes=` binding. An existing loopback client can never
be turned into a remote one.

## What the host injects

`HermesModel(consent=, profile=, llm=, inventory=, choice_current=, ledger=)`. All of these are objects in code;
nothing is looked up from a configuration string.

- `llm` must have the shape of Hermes' `agent.plugin_llm.PluginLlm.complete` (that is, `ctx.llm`). Ruby calls
  `complete(messages, provider=<route binding>, model=<model>, temperature=, max_tokens=, timeout=,
  purpose="ruby:<scope>")`. No `profile=` (privacy10). It reads `text`, `provider`, `model` and `usage.input_tokens`,
  `usage.output_tokens` and `usage.cost_usd`. A test runs the real `PluginLlm` with an injected caller, when
  `HERMES_AGENT_DIR` is set.
- `inventory()` returns the profile's current `provider_choices.discover(...)` result. Ruby re-reads it before and
  after every request, using `provider_choices.resolve(..., feature="chat", cloud_consent=<the consented
  Adapter>)`.
- `choice_current()` returns `True` only while the user's saved Ruby model choice is still this consent.
- `ledger` holds the daily request, token and cost budget. `FileLedger(path)` is a 0600 JSON file under
  `flock` on POSIX or native file locking with owner-only permissions on Windows. It is atomic, keeps the last
  3 UTC days, and refuses to run when the file is unreadable.
- `profile` must equal `consent.profile`.

## Consent, data sharing and cost

`Consent(route, account, model, profile, scopes, limits, disclosure_sha256)`:

- `route` is the exact `provider_choices.Adapter`, including its `local` / `cloud` location and its `endpoint`
  (required, privacy10). `account` is the user's label.
- `scopes` is a subset of `{"judge", "dream"}`, or exactly `{"overnight"}` for the dream's own permission. The older
  `dream` scope opens nothing in the overnight dream.
- `disclosure_sha256` must be the hash of `hermes_model.disclosure(...)`. That is the text that explains where the
  data is processed, what is sent and what it costs. It names the Hermes provider id and the endpoint, and says the
  label is not sent. Changing the route (provider or endpoint), label, model, profile, scopes or limits changes the
  text, so the user has to confirm again.
- **Beta 11.10 text change.** For a route treated as remote, the sentence about what is sent now reads: "Left out:
  items marked WORK or local-only, work mail and notes Ruby may only point to, items without a lane, patterns learned
  from WORK, and items in which Ruby recognises a password, key or other secret. Ruby's earlier messages about an item,
  with your replies and what changed since, are left out when they may hold work content or such a secret. The rest is
  sent. Ruby cannot recognise every secret. A request that would still hold WORK-lane or local-only content is
  refused." (before: "Only snapshots without WORK-lane or local-only content are sent; any request containing them is
  refused."). A check-in permission confirmed before 11.10 for such a route no longer matches its hash: `load`
  refuses `consent_stale`, Controls and `providers status` show `stale`, and the tick holds
  (`provider:model:consent_stale`) with no model request until the user runs `providers permit model` once more
  (preview, then `--confirm-permission CODE`). The text for a reviewed local route and the overnight permission
  (`hermes-dream-consent.json`) did not change, so those permissions stay valid. The final secret check
  (`secret_detected`, below) needed no text change: the text already says "Ruby cannot recognise every secret", so
  nobody is asked to confirm again for it.
- **Consent file** `hermes-model-consent.json` is `ruby-hermes-consent/v2`: the route record adds `endpoint` (a
  descriptor as above, never a key). A v1 file (before privacy10) is never current: `load` refuses
  `consent_outdated` (Controls / `providers status`: `stale`), and the next grant or revoke records its grant id as
  ended and writes v2. A build from before privacy10 refuses a v2 file (`consent_unreadable`); to roll back, revoke
  first (or delete the file).
- `Limits` sets the requests and tokens allowed per UTC day.
  - A cloud route also needs a daily USD cap and a per-request reserve. The reserve is charged up front and then
    trued up to the cost Hermes reports. If no cost is reported, the reserve is kept.
  - A local route must have zero cost.

## Checks on every request (no host call unless all pass)

| Check | Refusal (`error` / `refused:<code>`) |
| --- | --- |
| Caller named a scope | `scope_missing` (direct callers such as extraction or asks pass none today) |
| Scope is in the consent | `scope` |
| Cloud route and the caller did not declare `restricted=False` | `privacy_excluded` (WORK-lane and local-only content never leaves; the judge tick passes `Prompt.work_taint`) |
| Plain bounded chat messages (system/user/assistant, ≤ 64 messages, ≤ 256 KiB) | `messages_invalid` |
| Cloud route: Ruby recognises no secret (`secrets.contains`) in the full content of any message or of all messages joined, exactly as it would be sent (a shown record's own id is not read) | `secret_detected`. Nothing of the match is kept: not in the result, logs, records or counts. Covers every caller of the Hermes route |
| `RUBY_NO_NETWORK=1` | `no_network` (local and cloud routes alike: the host may use the network for either) |
| Saved choice still current | `revoked` |
| Route still in the Hermes inventory with the same binding, location and endpoint | `route_unavailable` (a consent never follows its alias to another provider, endpoint or location) |
| Budget | `quota_requests`, `quota_tokens`, `quota_cost`, `ledger_unreadable` |
| After the call: choice and inventory still current | `revoked_during_call`. The answer is discarded. |
| After the call: answer attributed to the chosen provider and model | `attribution_mismatch`. A host-side fallback answer is never used. |
| Host refused (`PermissionError`, for example `PluginLlmTrustError`) | `host_denied` |

Host errors are final and are never re-sent, because the host may already have delivered the request. A timeout is
`timeout` / `host_timeout`, and other errors are `error` / `host:<ExceptionName>`. Output that cannot be parsed, fails
the schema or is over 256 K characters is `invalid_output`. Records contain only aliases, the location and codes:
never the label, the binding, the endpoint, prompts or replies.

## GPU, slots and idle

- A **cloud** route ignores Ruby's GPU lease and never polls `/models` or `/slots`.
- A **local** route waits on the injected GPU lease, as the local clients do.
- No route can prove a free slot. `Router.wait_ready`, the idle gate used by the dream start and scan recovery,
  returns `busy_timeout` / `idle_unprovable` unless the consent explicitly includes `dream`.
- The judge tick, and the dream with its own permission, use `wait_available`, which needs no idle claim.

## Parent integration (not done here)

Done in model8: the setup catalog and `model_routes` (`hermes_host.setup_inventory`), the capability (the
`ruby_model` plugin and `hermes_host.serve`), and the tick router (`provider_runtime` → `router_factory`, unchanged).
Done in pack9: install wiring (above). Still open:

1. **Controls copy.** Controls should show the one missing step (plugin not enabled, trust settings missing) instead
   of a generic `host_capability_missing`. `rubyctl status` already prints it.
2. **Scan.** `scan_tick.maybe_run` still builds `Router(rcfg)` from `router.json` alone and its job has no plugin
   path; it keeps failing closed with `ConfigError`.
3. **Other callers.** Dayplan, extraction, asks, mail triage and anticipate share the
   router but name no scope, so they are refused. Each needs its own scope decision and an honest `restricted`
   flag before it can be enabled.

## Known limits

- **Retries and fallback.** Use the exact main provider and default model for this profile. Before each request,
  Ruby checks the model Hermes would use for recovery. If the main model or provider differs, or the check is
  unavailable, Ruby refuses the request. Limits apply to calls made by Ruby, not internal retries or total billing.
  Providers can route requests internally. Ruby cannot inspect a provider's own routing.
- **Budget scope.** Budgets are per consent and per UTC day, not per the user's local day. `FileLedger` uses native locks on POSIX and Windows.
- **Privacy granularity.** Since Beta 11.10 the check-in and the Daily Rhythm leave out, item by item, what may not
  be sent (WORK, local-only, pointer-only and no-lane items, items holding a recognised secret, WORK patterns), and the
  check-in also leaves out earlier-message threads that are WORK or hold a recognised secret. It records only how
  many (`work_excluded:<n>` gate note, `dropped.work_excluded`). Left-out items count as unreviewed. Leaving out a
  whole thread also removes Ruby's record of what she already said and what you answered, so the model may suggest
  something again; Ruby's own cooldowns and handled markers still apply.
  After building a hosted request (the check-in's first judge, stale re-judge and refocus, and the Daily Rhythm),
  Ruby checks the whole rendered request for a secret. If one is found, she builds it again without earlier-message
  threads and what changed since, then without the records and facts whose rendered text holds it, then without the
  learned profile, steering, preferences and prep note. This also catches a secret split across two fields, which the
  check on each value misses. If a secret is still found, the router refuses the request (`secret_detected`) and
  nothing is sent. What was left out is counted as above, numbers only, and `secret_rebuild:<1|2|3>` says how far the
  rebuild went. The Daily Rhythm carries no threads, so its rebuild starts at the records and facts. The router's check
  does not read a shown record's own id (an id that looks like a key, such as a Google Calendar instance id). Replies
  and collected titles have recognised secrets replaced with `[redacted secret]` on the full text before they are cut
  to the stored length, on every route, so a cut piece of a secret is never kept; an inferred learned fact holding one
  is not stored. Text stored before Beta 11.10 was not cleaned.
  When records were left out, the prompt gets one fixed note that some items are not shown (no count, no names), and
  a "nothing else" claim gets the same phrase check as when records are cut for length. The check is a phrase list,
  so an unusual wording can still pass. A request that would still carry WORK or local-only content is refused
  whole (`privacy_excluded`). The dream's `connect` stage also limits follow-ups to the sources it lists; the check-in
  and the Daily Rhythm do not use that list.
- **Reserve on failure.** Once the budget is charged, the request is handed to the host straight away. A host
  error or denial keeps the full reservation, which is conservative. An answer that is then discarded (revoked
  during the call, attribution mismatch) is still charged what Hermes reported. Tokens or cost that Hermes does
  not report keep the reservation.
- **Label.** Fixed in privacy10: Ruby no longer passes `profile=`, so Hermes sends no `metadata.auth_profile`
  (test_model8 checks the request body). The label never selected a Hermes account; Hermes uses the provider's
  configured credentials.
- **Endpoint provenance limits.** Ruby reads the endpoint from the profile config and the environment of the process
  that asks (no credential is read). Hermes may still resolve a hosted provider's URL from a credential pool or OAuth
  state Ruby does not read; `hermes:<id>` names that built-in route without a URL. `BASE_URL_VARS` mirrors Hermes
  759a620's non-standard override names. Hermes reads the config again at call time, so a change in the instant
  between Ruby's pre-request check and Hermes' read is caught only by the post-call check (the answer is discarded).
- **Controls discovery environment.** Controls' discovery child sees no proxy and no base-URL override variables. With
  every Hermes route treated as remote, a proxy no longer changes what is offered (F6). A base-URL override that only
  the tick process sees makes the tick refuse (`endpoint_ambiguous`) a route Controls offered: fail closed.
- **Facade check reads private fields.** `serve` checks `PluginLlm`'s `_plugin_id`, `_policy_loader`,
  `_sync_caller` and `_async_caller`. Hermes publishes no read-only "host-issued for plugin X" property; if those
  names change, the check refuses (`llm_unverified`) rather than accepting. Code already running inside the Hermes
  process could still build a matching `PluginLlm(plugin_id="ruby_model")`; Ruby's production code never does.
- **Startup work.** The delegated tick runs Hermes' full CLI start (`hermes_cli.main.main`): the same start-up checks
  as any `hermes` command, plus plugin discovery for the profile.
- **Project plugins and lazy installs.** `hermes_host.main` removes `HERMES_ENABLE_PROJECT_PLUGINS` and sets
  `HERMES_DISABLE_LAZY_INSTALLS=1` for the delegated CLI start and restores both afterwards (review9 F5; test_model8 no
  longer sets the variable in its harness). Hermes' boot home maintenance (`installs/<id>/bootstrap/<profile>.json`)
  still runs once per installed Hermes revision, as for any `hermes` command.
- **Grandfathering rule.** The refusal for pre-opt-in configs follows the migration in Hermes 759a620 (schema 21). If
  a later Hermes enables plugins on another path, verify cannot detect it ahead of time. It still reports
  `enabled by you` once the plugin is on the list.
- **Testing.** No live provider, live profile, GPU or installed-state change was used. The proof runs the installed
  Hermes code against a synthetic profile and a loopback endpoint (core/tests/test_model8.py, core/tests/test_pack9.py).
