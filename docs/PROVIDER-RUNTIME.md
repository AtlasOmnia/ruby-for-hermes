# Provider runtime: saved choices in a real tick

Beta 6 runtime6. This page covers how the three saved provider choices (tasks, model and messages, saved in
`providers.json` by `rubyctl providers` / Controls, see [PROVIDERS.md](PROVIDERS.md)) reach an actual
`ruby.tick.run`. It also lists what the host still has to provide. Everything below was verified only with synthetic,
offline hosts. No live provider, account or gateway was used.

## Entry point

### Scheduled: the `[ruby] Tick` cron job (host7)

The installed no-agent job runs `ruby_tick.py`, which calls `ruby.hermes_host.main()`:

1. Nothing saved in `providers.json` → `tick.run(host=None)`. This is the standalone tick, exactly as before. Hermes is
   not even imported.
2. A saved choice → `hermes_host.build_host(<HERMES_HOME>/workspace)`. That host is built from the installed Hermes
   that Hermes' own cron runner puts on the script's path. Nothing comes from a file, the environment, a message or
   an argument.
3. No verifiable host (Hermes not importable, unverifiable profile, workspace outside the profile) → `host=None`.
   Every saved role is then refused with `no_host`.

What `build_host` supplies:

| role | host capability |
|---|---|
| tasks | **Hermes Kanban** (`kanban_list`). It is offered only while the live `tools.registry.registry` holds the tool as a Hermes built-in in the `kanban` toolset and its own `check_fn` passes, i.e. the profile has the Kanban toolset on. Reads go through `registry.dispatch` with the reviewed mapping's fixed arguments, after the same check. The account is the verified profile name, and it is the only account accepted. |
| model | **none.** A no-agent cron script runs in its own process, without the plugin context that owns `ctx.llm`. Hermes builds a `PluginLlm` only in `PluginContext`, which binds the plugin's identity and trust policy. The inventory offers no model route, so nothing can be selected and a model choice saved earlier is refused (`unavailable`). |
| messages | **none.** There is no reviewed Hermes send / membership bridge (see below). No platform is offered, and a choice saved earlier is refused (`unavailable`). |

**Profile identity.** A home is served only when Hermes verifies it:
- it is the process's own `get_hermes_home()`;
- `profile_name_for_home` names it;
- `hermes_cli.profiles.profile_exists(name)` holds;
- `get_profile_dir(name)` resolves to it.

A `profiles/<x>` directory with no identity marker is refused, and so is another profile's home. A `HERMES_HOME`
outside any `profiles/` directory is its own Hermes root, and Hermes names it `default`.

Only `tools.registry` and the built-in `tools.kanban_tools` are imported. There is no tool discovery, no plugin
loader and no toolset assembly.

### Controls setup: `hermes_host.setup_inventory(home)`

This is the `fn(home)` for `controls/dashboard/plugin_api.set_provider_host`. It returns
`{"registry", "gateway": None, "model_routes": {}, "adapters": [HERMES_KANBAN_ADAPTER], "profile": <verified name>}`.
It is the same reduced inventory the tick resolves, so a choice saved in Controls is `selected` in the tick. An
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
| a choice that is available exactly as chosen | **Only the chosen provider runs** (see below). |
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

- **Rhythm, Day Driver and Max support** do not run while any choice is saved.
- **The session scan** does not run while a model choice is saved. It would otherwise build the legacy `router.json`
  router.
- **With a saved messages choice:**
  - the outage notice is not sent (its status is still recorded);
  - due Hands act-level reports are recorded as shadow offers, not sent;
  - `tick.mission_sync` stays deny-only (`provider_messages`). Revocations still flush, and nothing is published or
    delivered.

## Host operations still required (not done by Ruby, not verified live)

1. **Model in the scheduled tick.**
   - The cron entry now builds the host for tasks only (see above).
   - A scheduled model needs an admitted plugin's `ctx.llm` in the process that runs the tick. The Ruby plugin has
     two ways to get there:
     - run the tick in-process;
     - get a Hermes API that lends `ctx.llm` to the plugin's own cron script.
   - `ctx.register_idle_task` is the only in-process scheduler today. It runs at most hourly and only after
     `min_idle_hours` without activity, so it cannot drive a 30-minute tick.
   - Ruby never constructs `PluginLlm` itself.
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
   A model or task choice holds the legacy dream job. STOP remains available. State archives include channel state,
   model consent, budget records and the router rollback record.
6. **Other remaining gaps.****
   - Day-plan and outcomes tracking are Todoist-only.
   - Actions on neutral tasks are refused.
   - Rhythm and Day Driver do not see neutral tasks.
