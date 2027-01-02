# Provider runtime: saved choices in a real tick

On `main`, the three saved provider choices (tasks, model and messages, saved in
`providers.json` by `rubyctl providers` / Controls, see [PROVIDERS.md](PROVIDERS.md)) reach an actual
`ruby.tick.run` as described below. These runtime checks used synthetic,
offline hosts. No live provider, account or gateway was used.

## Which plugins can run during setup?

Checking availability can run code even when you haven't selected a model. When Ruby asks Hermes which
connections it can offer, Hermes can load model providers installed in the Ruby profile. Checking Kanban
availability can also load enabled plugins to resolve platform settings, even if Kanban turns out to be off.
The same applies to scheduled runs with saved Hermes choices. Conversation Memory reads Hermes model
information, which can also load provider code.

Only install plugins you trust in the Ruby profile. Plugin code runs with the process's permissions.
Checking availability doesn't grant Ruby permission to use a connection. Ruby still checks the saved choice
and the host's current permissions before a read. See [Hermes request #181568](https://github.com/NousResearch/hermes-agent/issues/181568).

## Entry point

### Scheduled: the `[ruby] Tick` cron job (host7)

The installed no-agent job runs `ruby_tick.py`, which calls `ruby.hermes_host.main()`:

1. Nothing saved in `providers.json` → `tick.run(host=None)`. This is the standalone tick, exactly as before. Hermes is
   not even imported.
2. A saved model choice → Ruby asks the `ruby_model` plugin to run the tick in the same process. Without that plugin, the host can still supply tasks but cannot serve the model. Other saved choices use the scheduled host directly.
3. No verifiable host (Hermes not importable, unverifiable profile, workspace outside the profile) → `host=None`.
   Every saved role is then refused with `no_host`.

What `build_host` supplies:

| role | host capability |
|---|---|
| tasks | **Hermes Kanban** (`kanban_list`). It is offered only while the live `tools.registry.registry` holds the tool as a Hermes built-in in the `kanban` toolset and its own `check_fn` is callable and passes. A missing, failing or false check hides the tool even if the toolset is configured. Reads go through `registry.dispatch` with the reviewed mapping's fixed arguments, after the same check. The account is the verified profile name, and it is the only account accepted. |
| model | A reviewed route for this profile’s main Hermes model may appear in setup. To use it, the enabled `ruby_model` plugin must supply its own verified `ctx.llm`. See [Hermes model setup](HERMES-MODEL.md). |
| messages | **none.** There is no reviewed Hermes send / membership bridge (see below). No platform is offered, and a choice saved earlier is refused (`unavailable`). |

**Profile identity.** A home is served only when Hermes verifies it:
- it is the process's own `get_hermes_home()`;
- `profile_name_for_home` names it;
- `hermes_cli.profiles.profile_exists(name)` holds;
- `get_profile_dir(name)` resolves to it.

A `profiles/<x>` directory with no identity marker is refused, and so is another profile's home. A `HERMES_HOME`
outside any `profiles/` directory is its own Hermes root, and Hermes names it `default`.

Setup reads the profile’s model configuration and the built-in Kanban registry. Listing a model does not grant permission to use it.

### Controls setup: `hermes_host.setup_inventory(home)`

This is the `fn(home)` for `controls/dashboard/plugin_api.set_provider_host`. It returns
the verified profile, registry, `gateway: None`, model routes and adapters for Kanban and eligible models. The tick checks availability again. An
unverifiable home raises `HostUnavailable`, and Controls then offers nothing (`host: error`). The caller's process
home must be `home`, because the registry gate and the board read that home's configuration.

### In process (any trusted host)

```python
from ruby import tick, provider_runtime as pr

tick.run(host=pr.RuntimeHost(
    inventory=lambda: provider_choices.discover(registry=..., gateway=..., model_routes=..., adapters=REVIEWED),
    model=model_binding.HermesHost(...),                       # optional
    tasks=pr.TaskHost(read=..., accounts={alias: account}, mappings={tool: TaskMapping}),   # optional
    channels=pr.ChannelHost(gateway=channel_adapter.HostGateway(...), bindings={alias: channel_adapter.Binding}),
))
```

`host` is a trusted in-process object. Ruby never reads it from a file, the environment or a message. `inventory` is
called again on every run and on every re-check.

## What a run does

The Controls tick gate, mission sync, the HOLD expiry and the HOLD check all run before anything provider-related. An
off-hours fire or a HOLD makes no host call at all. Once configuration has loaded, the tick calls
`provider_runtime.resolve`. For each role, the outcome depends on what is saved:

| saved for the role | result |
|---|---|
| nothing | **Legacy, unchanged.** `collectors.json` task collectors, the `router.json` router, and the profile's Telegram / iMessage credentials. No host is needed, and a supplied host is not consulted. |
| a choice that is available exactly as chosen | **Ruby uses only the chosen provider for that role.** Discovery can still load other plugins (see above). |
| a choice that cannot be used now | **Refused.** The legacy provider never runs in its place, and no other option is picked. |

Unreadable or unsafe `providers.json` holds the tick with `held` / `providers_invalid`.

### Selected roles

**tasks**
- `task_sources.bind(...)` is built from the host's account for the alias and the reviewed `TaskMapping` for its tool.
- The binding goes into `snapshot.build(task_binding=)`. After `planning_policy.fresh_snapshot`,
  `task_sources.sync_snapshot` writes the items to the dates ledger.
- The legacy `todoist` and `reminders` collectors are switched off for the run. `collectors.json` itself is not
  modified.
- Neutral `task_<16 hex>` records get the `task_due_today` / `task_overdue` wake buckets (`wake.is_task_source`).

**model**
- `router.json` must name the Hermes client. A legacy client is `router_not_hermes`, and the legacy router is never
  built.
- The stored consent must be for exactly the selected route descriptor (`consent_mismatch` otherwise).
  `model_binding.unavailable` must also return nothing.
- The router comes from `model_binding.router_factory` on a copy of the host whose `selected` re-reads the saved choice
  against a fresh inventory before every request. Disconnecting the model in Ruby mid-tick therefore refuses the next
  request.
- `Router` itself still checks that the consent's route, account and model match `router.json`.
- A router injected by the caller is refused (`injected_router`) while a model choice is saved.

**messages**
- The host's reviewed `Binding` for the alias must match:
  - the alias;
  - the inventory platform;
  - the gateway profile;
  - the bot account.
- The resulting `ChannelRoute` uses an inventory view that re-reads the host and the saved choice at every send.
  Revoking the choice in Hermes, or disconnecting it in Ruby, between judgment and dispatch refuses the send.
- The route is passed to `sender.deliver_offer(channel_binding=)`. All existing sender gates still apply, and private
  membership is required (see [CHANNEL-ADAPTERS.md](CHANNEL-ADAPTERS.md)).

### Refusals

A refusal holds the judgment as `held` / `provider:<role>:<code>`. A held tick does not consume the slot. The order of
precedence is:

1. model;
2. tasks;
3. messages, in pilot only, since shadow sends nothing.

The codes are content-free:

| group | codes |
|---|---|
| host | `no_host`, `host_capability_missing`, `inventory_unreadable`, `inventory_invalid` |
| setup state | `unavailable`, `changed`, `needs_confirmation` |
| tasks | `account_missing`, `mapping_missing`, `mapping_mismatch`, `binding_invalid` |
| model router | `router_missing`, `router_config`, `router_not_hermes`, `injected_router` |
| model consent | `consent_mismatch`, `consent_unreadable`, plus any `model_binding.unavailable` code (`no_choice`, `route_changed` ...) |
| messages | `binding_missing`, `binding_mismatch`, `account_mismatch` |

`tick.run` also returns `rec["providers"]`, a content-free `{role: legacy | selected | refused:<code>}`. It is not a
`ticks` column.

## Paths that are fenced, not wired

These paths build their own snapshots, routers or sends. They are not connected to the choices yet, so they are refused
rather than allowed to fall back:

- **Rhythm, Day Driver and Max support** are decided per surface (`Runtime.fence`: the task, then the channel, then the
  model reason). A chosen task list that meets the task contract's minimum no longer stops them. A saved model choice
  keeps Day Driver and Max support off a Hermes model; Rhythm runs on it only through a host relay. A saved messages
  choice lets them run only on a route that carries them (the host relay, or a private full-text channel); the alert
  alone carries none.
- **The session scan** does not run while a model choice is saved. It would otherwise build the legacy `router.json`
  router.
- **With a saved messages choice:**
  - the outage notice is not sent (its status is still recorded);
  - due Hands act-level reports are recorded as shadow offers, not sent;
  - `tick.mission_sync` stays deny-only (`provider_messages`). Revocations still flush, and nothing is published or
    delivered.

## Host operations still required (not done by Ruby, not verified live)

1. **Scheduled model.** With a saved model choice, the cron entry calls `hermes ruby-model tick` in-process. Hermes must load the plugin and allow the request. Ruby never constructs `PluginLlm` itself.
2. **Gateway bridge.** Hermes needs a reviewed synchronous send bridge for `HostGateway.send` and a membership read for
   `HostGateway.members`. Neither exists in Hermes today (see [CHANNEL-ADAPTERS.md](CHANNEL-ADAPTERS.md)). Without
   them, every channel send refuses.
3. **Reviewed catalog and bindings.** The host must supply:
   - the adapter catalog;
   - the `TaskMapping` per task tool;
   - the exact task account per alias;
   - the private `Binding` per messaging alias (owner id, DM id, bot account).

   Ruby ships only the Hermes Kanban mapping.
4. **Model setup.** A compatible host must supply `ctx.llm` and route-specific plugin permissions. The CLI then
   supports preview, explicit grants and reversible router switching. The scheduled host does not supply this yet.
5. **Separate jobs.** Digest delivery and legacy feedback are fenced while a message choice is saved or disconnected.
   A task choice holds the legacy dream job. A model choice holds it too, unless the user gave the dream
   [its own permission](HERMES-MODEL.md#the-overnight-dream-off-by-default). STOP remains available. State archives include channel state,
   model consent, budget records and the router rollback record.
6. **Other remaining gaps.****
   - Day-plan and outcomes tracking are Todoist-only.
   - Actions on neutral tasks are refused.
   - Rhythm and Day Driver do not see neutral tasks.
