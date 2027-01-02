# Provider choices

Ruby can use three optional providers. Each is chosen from what your Hermes profile already has connected:

| Role | What it is | What Ruby may do with it |
|---|---|---|
| Task manager (`tasks`) | A reviewed task tool in this Hermes profile | read, and if the adapter declares it, edit or complete tasks |
| Model (`model`) | A reviewed Hermes model route: "treated as remote" (cloud rules), or local only with a reviewed assurance | answer prompts (and give structured answers) |
| Private messages (`messages`) | A reviewed Hermes gateway platform | send you private messages, and read your replies as feedback |

Every role is optional and independent. Ruby works with any of them left unchosen.

**Trust the plugins you install.** During setup and scheduled runs with saved choices, Hermes can load model providers.
Checking Kanban availability can also run enabled plugins even if Kanban is off. This is
[normal Hermes discovery](PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup), not permission to use a connection.

## Inbox notifications through Hermes

In **Ruby Controls → Setup → Connections**, find the row **Alert when a suggestion is waiting** (inbox notifications). Select **Change**, pick one connected platform's Hermes home channel, select **Review choice** and confirm it. No extra plugin, bot token or Hermes patch is required. If no option appears, check that the Ruby profile has a connected platform with a home channel. Ruby only lists destinations Hermes can resolve to one explicit channel. Threads, named destinations, relays and Bot Chat aren't offered. A home channel can be a group: anyone there may see that you received a notice.

For eligible personal suggestions, Hermes delivers only **“Ruby has a suggestion. Open Ruby to review it.”** Run `python rubyctl.py notices review` from `core/` in the Ruby profile to read the actual suggestion locally. Replies and reactions don't approve anything. This isn't a private chat connection or a delivery receipt. Work suggestions and action proposals are excluded. While selected, this replaces earlier message delivery, including other proactive messages such as digests. Don't enable it if you rely on those messages.

A changed home channel needs a new selection. Turning the alert off holds delivery rather than switching back to an earlier channel. To get your usual Telegram or iMessage messages back, press **Send normal messages again** in the same row, or run `python rubyctl.py notices status` and then the `notices resume --revision …` line it prints. That ends the hold and nothing else: practice mode, a pause, your hours and your limits still apply. If Telegram is set up and the evening digest job is running, the digest can post there again, even in practice mode. A notice already handed to Hermes may still arrive at the previous destination. The alert has its own scheduled job. If you chose the alert while Ruby's jobs were paused, that job is paused too and the row says **Paused**: start Ruby's checks, then choose the same platform again. Until you do, Ruby sends nothing. Use `python rubyctl.py notices status` to check the current choice. The separate notification job stores the pinned destination in the profile's Hermes cron store. Ruby never puts suggestion text into that job's output.

For a parent assistant that already owns a trusted private conversation with the owner, the opt-in [host-mediated relay](HOST-RELAY.md) lets the host carry the message text, report delivery receipts and return authenticated replies through `rubyctl relay`. It is off unless explicitly enabled and leaves existing standalone delivery unchanged when not configured. Disabling the relay pauses handoffs but reserves the route until you disconnect it.

## What a choice is, and what it is not

- **Hermes supplies the options.** Ruby never signs in, asks for a password, token or account, or stores a
  credential. An option appears only when this Hermes profile has it connected and it is in the reviewed catalog.
- **Ruby shows availability, not guesses.** Without the information from Hermes, a saved choice is shown as
  "cannot be checked here". It is never shown as working.
- **Choosing is not permission.** Ruby checks the account, recipient, cost and content again every time it uses a
  choice.
- **No silent switching.** If a choice disappears from Hermes (`unavailable`) or changes behind the same name
  (`changed`: what it connects to, where it runs, or what it may do), Ruby stops using it and says so. It never picks
  another option on its own.
- **Cloud models need their disclosure confirmed.** The disclosure is shown with a confirmation code. The code covers
  the exact route and disclosure version, so a changed route needs a new confirmation.
- **A model also needs its model permission.** Choosing a model does not let Ruby use it. Ruby uses a model only
  when its model permission (Hermes auth profile, model, scopes and daily limits; see
  [HERMES-MODEL.md](HERMES-MODEL.md)) covers that exact route. Only `rubyctl providers permit` grants it, and only
  after you confirm the exact disclosure it showed (see [Model permission](#model-permission)). Controls shows the
  state and the command, and never grants it.
- **Disconnecting does not require an available provider.** It removes Ruby’s choice, not the Hermes connection. Disconnecting the
  model also withdraws Ruby's model permission. Disconnecting a channel holds delivery until you
  [resume your usual messages](#inbox-notifications-through-hermes) or explicitly select another channel; it does not reactivate an older Telegram account. Disconnecting tasks holds older task settings off.

## Apple Calendar and Reminders without Almanac (Mac)

Ruby can read Apple Calendar and Apple Reminders on the Mac that runs it, with no extra app and no Xcode. It uses
Apple's own calendar framework (EventKit) through `/usr/bin/osascript`, which every Mac has. It only reads: the
script it runs contains no call that saves, removes or changes anything, and a test checks that.

**Who gets it.** A setup that already uses Almanac stays on Almanac until you switch. For a new setup, the card in
**Ruby Controls → Setup** (now titled **Apple Calendar and Reminders**) first offers **Use the built-in reader…**.
After you confirm it, **Turn on…** works for Calendar and Reminders without Almanac. You can switch back with **Use
Almanac instead…** when Almanac is installed. Without Controls, add `"apple_reader": "builtin"` to `collectors.json`
(`"almanac"` or no line at all means Almanac, as before). A custom Almanac setup (app path, bridge folder or JSON
fixtures) is never switched by the card.

**Permission, once.** macOS must allow access before Ruby can read anything. In Terminal, run:

```
python rubyctl.py apple setup               # explains what will happen; asks nothing
python rubyctl.py apple setup --ask         # asks macOS now (add calendar or reminders to ask for only one)
```

macOS shows its question for **osascript**. That is the Apple program Hermes runs its background service under on a
Mac, and macOS keeps the permission for that program, so the answer also covers Ruby's scheduled checks. Ruby asks
through a one-off background job started the same way (`launchctl`), waits for your answer and removes the job. If
you already answered, macOS does not ask again: to change it, open **System Settings → Privacy & Security →
Calendars** (or **Reminders**) and turn on full access for **osascript**. Scheduled checks never ask; they only check
whether access is allowed.

**After an update.** Updating Python doesn't change the permission, because macOS records it for osascript, not
for Python. A Hermes update keeps it as long as Hermes keeps starting its background service under osascript, as
Hermes 1.0 does. If your Hermes service was set up another way (for example started directly with Python), macOS
records the permission for that program instead, and a Python update may make macOS ask again: run
`apple setup --ask` once more. This comes from reading Hermes' service setup and one status check on a test Mac; a
real permission question was not shown during testing.

**If access is missing.** Ruby never treats that as an empty day. The check records `no_access` for Calendar or
Reminders (a calendar Ruby can't read skips the check, as before), and `python rubyctl.py apple status` shows what the
last scheduled check got and where to turn access on.

**What Ruby reads.** The same fields as through Almanac:

| Source | What Ruby reads |
|---|---|
| Calendar | Event IDs, titles, start and end, calendar and account names, whether it repeats, and locations, for the check's window. Every date of a repeating event is listed. A moved date appears at its new time; a date removed from a series is left out. An event whose status is cancelled is left out (Almanac lists it). All-day events keep their days, and times are given in this Mac's time zone, so an event set in another zone shows at its real time. One read covers at most four years. |
| Reminders | Open reminders: IDs, titles, list names and due dates. Notes are not read. Check-ins use overdue and upcoming dated reminders, as before. |

Each read has a time limit (`timeouts_s`, 35 seconds by default for each of Calendar and Reminders). Events and
reminders keep the IDs Almanac gives them, so switching readers in either direction doesn't make anything look new.

**Travel times.** The built-in reader has no Apple Maps. If Almanac is installed, Travel still asks Almanac for Apple
Maps times. Without Almanac, travel uses the backup estimate from public OpenStreetMap services when `travel.osrm` is
on in `collectors.json`: the event's location is looked up with Nominatim and a route is estimated with OSRM. Only
personal and business locations are sent (never work), and a home starting point exists only if you set
`osrm.home_coords`, rounded to about 1 km. These are estimates, marked as such.

**For day plans.** `ruby.collectors.apple_events.read_open_reminders` returns every open reminder, with or without a
due date, and says whether the list is complete, cut off at its limit, or failed. Check-ins don't use it.

**What was tested.** Tests use invented events and a stand-in for osascript. The built-in reader was also run on one
real Mac's calendar (one day, 30 days and a year of events) and its open reminders. Compared with Almanac over one day
and 30 days, it returned the same events, and the same open reminders. That Mac's reminders had no due dates, so reminders with a due date were not tried on real data.
The macOS permission question, another Mac, and a scheduled read by an installed Ruby were not tested.

## Almanac on macOS

Almanac is still supported, and it is the only way to get Apple Maps travel times. If you don't need those, the
[built-in reader](#apple-calendar-and-reminders-without-almanac-mac) needs no extra app.

Open **Ruby Controls → Setup** in the Ruby profile and find the **Almanac** card, below **Connections**. This optional integration uses a separate
`Almanac.app` on the Mac that runs Ruby, not the device displaying Controls. Ruby does not include or install it.
[Build Almanac from source](https://github.com/AtlasOmnia/almanac#build-and-try-it). Ruby does not require the optional Hermes Calendar plugin.
The check looks for an executable in `~/Applications/Almanac.app` or `/Applications/Almanac.app`. It does not
open Almanac, check permissions, read events or reminders, or contact Maps. **Detected** is not proof of access,
compatibility or app identity. Use only an app you trust. Almanac runs only on a Mac. On Windows or Linux, use
[Google Calendar through Hermes](CONNECTORS.md) and another task list.

**macOS permissions.** They belong to Almanac, not to Ruby or Hermes' Python, and are listed under **System Settings
→ Privacy & Security**: **Calendars** for the Calendar and Travel sources, **Reminders** for the Reminders source.
Ruby asks for neither. Which prompts Almanac shows, and whether its travel estimates also ask for Location Services,
were not checked for this beta.

Select **Turn on…** for a source, read the effects, then **Confirm**. Repeat only for the sources you want. Nothing here starts
jobs or grants access. On subsequent reads Ruby can open Almanac in the background. These are read-only requests:

| Source | What happens when Ruby reads it |
|---|---|
| Calendar | Apple Calendar event IDs, titles, times, calendar/account labels, recurrence and locations. This can include synced Google and work calendars. The normal window starts at local midnight and ends 24 hours ahead by default. Planning and place checks can read wider windows. |
| Reminders | Up to 200 open Apple reminders, including IDs, lists, titles and due dates. The bridge can return note previews; Ruby discards them. Ruby uses overdue and upcoming dated items (48 hours ahead by default). No Calendar access is needed. |
| Travel | Requires Almanac Calendar. Almanac may send locations, including a previous stop or saved home, to Apple Maps for estimates. Its window request can cover events even on calendars filtered out later by Ruby. Ruby uses minutes and departure times. New setups made on this card disable external OSRM fallback. |

These are production sources, not demo data. Unmapped items default to WORK. Existing lane mappings, privacy,
model and delivery rules still apply: read-only does not mean the results never leave the Mac. On access denial,
check Almanac under **System Settings → Privacy & Security → Calendars** or **Reminders**. A failed calendar read
skips the tick and travel; a failed reminders read leaves a coverage gap. Ruby does not substitute a new provider.

**Avoid duplicates.** For Google Calendar alone, use the [Hermes reader](CONNECTORS.md) instead. The Almanac card won't
replace even a disabled Hermes calendar configuration, or add Reminders beside enabled Todoist or a saved Hermes
task choice. Hermes Kanban is a separate task option, not Apple Reminders. A saved Hermes task choice suppresses
older task collectors. Disconnecting it holds each one separately without changing `collectors.json`. To release
just one, turn on Reminders on the Almanac card, or run `python rubyctl.py providers resume-collector todoist` or
`python rubyctl.py providers resume-collector reminders` for an already configured source. Resume refuses if
another task source is active. It does not check permissions or sign you in. Independent tools such as the Google brief are unchanged.

Turn a source off here (**Turn off…**, then **Confirm**), even if the app is gone. Disconnecting Calendar also turns off travel; turning
Calendar back on does not resume travel. Disconnecting Travel leaves Calendar on. Saved history, reads already
underway and macOS permissions are not removed. `providers disconnect all` concerns the three Hermes roles,
not these collector switches. Manual app overrides, bridge directories, JSON fixtures and older travel fallback
settings are not converted automatically. Review those in `collectors.json`; a previously configured OSRM fallback
can still contact public geocoding and routing services until disabled.

## Where to choose

### Ruby Controls: Setup → Connections

Provider choices are the **Connections** card on the page's **Setup** place (this was the Choices tab before the page
was rebuilt). The card appears when the Controls backend has the `/providers` routes. It has one row per role:
**To-do list** (`tasks`), **Ruby's thinking** (`model`) and **Where Ruby texts you** (`messages`). Each row shows:

- the current state;
- behind **Change**, the options Hermes has connected, in plain words, with what each may do. The row's "Technical
  details" lists each option by its key; there a model option also names its actual Hermes provider id and endpoint
  (`provider custom at http://127.0.0.1:8080/v1`, or "Hermes' built-in endpoint for provider X"), and a Hermes route
  is labelled "treated as remote";
- a review step before anything is saved (**Review choice**, or **Review change** when something else is already
  chosen), then one **Confirm**, shown in the same row;
- for a cloud model, the provider and endpoint, the treated-as-remote rule (work and local-only items are never sent),
  the disclosure and a tick box. **Review choice** stays disabled until it is ticked. The tick belongs to that disclosure's
  confirmation code, so a moved endpoint (new code) is never pre-ticked;
- for a chosen model, whether Ruby's model permission covers it: granted, missing, stale, `outdated` (a permission
  from before Ruby bound the provider and endpoint), for another route (another provider or endpoint), or cannot be
  checked. Without a covering permission the model is shown as "not active", with the exact `permit` command
  (`--label`, plus the cost flags for a cloud route) under "Show the command";
- when Hermes cannot supply the connections, the terminal commands that choose a task manager or a model instead
  (under "Show the command");
- earlier settings it found (see below), under "More about this".

The page sends only the role, the option name and, for a cloud model, the confirmation code it showed. The backend
re-reads Ruby's state and the host inventory before saving. If anything changed since the review (including the
endpoint behind the same option), the review is refused (`intent_invalid`) and nothing is saved.

### Command line

```
python rubyctl.py providers status
python rubyctl.py providers select <role> <key> [--confirm-cloud CODE]
python rubyctl.py providers permit model <key> --label L --model M --scope judge [--scope dream] \
    --daily-requests N --daily-tokens N [--daily-cost-usd C --reserve-usd R] [--confirm-permission CODE] [--switch-router]
python rubyctl.py providers permit dream <key> --label L --model M --daily-requests N --daily-tokens N \
    --daily-cost-usd C --reserve-usd R [--confirm-permission CODE]
python rubyctl.py providers revoke <model|dream>
python rubyctl.py providers rollback router
python rubyctl.py providers disconnect <tasks|model|messages|all>
python rubyctl.py providers resume-collector <todoist|reminders>
```

The command gets this profile's connections from Ruby's own Hermes binding, `ruby.hermes_host.setup_inventory(home)`,
when the checkout has it (`home` is the Ruby profile home). That binding asks the Hermes of this process, so run it from
Ruby's checkout with the Python that runs Hermes, Hermes' checkout on `PYTHONPATH` and `HERMES_HOME` set to the Ruby
profile. For the default install (this is the form Connections shows when it cannot ask Hermes itself):

```
HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python \
    rubyctl.py providers status
HERMES_HOME=~/.hermes/profiles/ruby PYTHONPATH=~/.hermes/hermes-agent ~/.hermes/hermes-agent/venv/bin/python \
    rubyctl.py providers select tasks hermes_kanban
```

For another Hermes root, use its paths and add `--hermes-home <root>`. Without `PYTHONPATH` the installed Hermes
package cannot import its tool registry (`hermes_yaml` is not on the editable install's path), and with `HERMES_HOME`
unset or naming another profile Hermes does not verify the Ruby profile: in both cases nothing is offered and `select`
is refused `host_unavailable`. A checkout without that module has no host: it can show,
disconnect, revoke and roll back, but not select or grant (`host_unavailable`). A module that fails is `host_error`,
never treated as "no host", and offers nothing.

## Model permission

One flow, from the owner's terminal, with nothing to hand-edit:

1. **Choose the model.** `providers select model <key>` (a cloud model also needs `--confirm-cloud CODE`). Status
   then shows `model permission: missing`.
2. **Preview.** `providers permit model <key> --label L --model M --scope judge --daily-requests N
   --daily-tokens N` (a cloud route also needs `--daily-cost-usd` and `--reserve-usd`). It prints, and writes nothing:
   - the exact data-sharing and cost text Ruby's model permission is granted for (`hermes_model.disclosure`);
   - what happens to `router.json`: **create** (none yet), **keep** (already names exactly this route, label and
     model) or **switch** (it names another client);
   - a 16-character confirmation code. It covers the profile, the route descriptor, the disclosure, the router plan
     and the current `router.json` bytes.
3. **Confirm.** Repeat the same command with `--confirm-permission CODE` (and `--switch-router` when the preview said
   switch). Ruby re-reads everything under the workspace lock. If anything changed since the preview (including the
   provider or endpoint), or the code, limits, scopes, label or Hermes profile differ, nothing is granted
   (`permission_mismatch`, or `select_first` when the chosen route itself changed). Then Ruby saves
   the grant with `ConsentStore.grant` and writes `router.json` for the Hermes client
   (`{"schema", "client": "hermes", "model", "hermes": {"route", "account"}}`).
4. **Use.** The tick's `provider_runtime` builds the Hermes router from that grant. Every request still re-checks the
   route, the choice, the budget and `RUBY_NO_NETWORK`.

This permission does not cover the overnight dream, which stays off while a model is chosen. `permit dream` is a
separate, optional permission, and **overnight content may then leave this computer**. Read
[what it sends](HERMES-MODEL.md#the-overnight-dream-off-by-default) first.

`--label` is your own name for this model choice. It is kept in Ruby only (`router.json`'s `hermes.account` field and
the budget key), it is never sent to Hermes or the provider, and it does not choose an account: Hermes uses the
credentials it already has for that provider in the Ruby profile. `--auth-profile` is still accepted as the old
spelling of `--label`; earlier versions passed it to Hermes as `profile=`, which Hermes only forwarded to the endpoint
as request metadata. The Hermes plugin trust settings (`plugins.entries.ruby_model.llm`) decide whether Hermes accepts
that provider and model (`allow_profile_override` is no longer needed). If they do not, Hermes refuses and Ruby records
`host_denied`.

**Before confirming:** use the exact main model and provider in this profile. A different fallback model would
receive the same data, so a mismatch holds the scheduled tick. For a named hosted provider, leave `model.base_url`
unset and avoid `*_BASE_URL` environment overrides. Use a custom route for an explicit endpoint.

**Who receives the data.** Both confirmations, the cloud choice (`--confirm-cloud`) and the permission preview, name the
Hermes provider id and the endpoint: the URL the profile configures (`model.base_url` or the custom provider's
`base_url`, shown as `scheme://host[:port]/path`), or "Hermes' built-in endpoint for provider X" when none is
configured. The endpoint is part of the saved choice and of the permission: if it changes, the choice shows
`changed` and every request is refused until you choose and confirm again. A URL with user info, a query or a
fragment (it may carry a credential), a non-http(s) URL, or a base-URL override in the environment that the config
does not match (`OPENAI_BASE_URL`, `<PROVIDER>_BASE_URL`, ...) is not offered.

**Local or remote.** Ruby cannot tell where a server computes: a model server on this computer may forward requests
(for example Ollama `*-cloud` models or a LiteLLM-style proxy). Every Hermes model route is therefore offered as
`hermes-cloud`, "treated as remote", even on `127.0.0.1`: it needs the cloud confirmation, a daily cost cap and
per-request reserve, and WORK-lane or local-only content is never sent (`privacy_excluded`). A request in which Ruby
recognises a secret is not sent either (`secret_detected`). Hermes Kanban is a
WORK-lane source, so its cards are never sent on such a route. A local route needs an explicit reviewed assurance for
one exact loopback endpoint; Ruby ships none for Hermes routes in this version.

**Existing router.** An existing `router.json` that names another client (or another Hermes route) is replaced only
with `--switch-router`. Before replacing or creating it, Ruby saves the exact earlier bytes (or "there was none") in
`<workspace>/router-switch.json` (owner-only). `providers rollback router` then:

- withdraws the model permission;
- removes the model choice;
- restores those exact bytes, or removes the file Ruby created.

Rollback is refused (`router_changed`) if `router.json` was edited after the switch. A new switch is refused
(`router_record_stale`) in that case too: Ruby never guesses which router to keep. The restored file is owner-only
(`0600`).

**Revoke.** `providers revoke model`, and `providers disconnect model` or `all`, withdraw the permission. No host is
needed. `router.json` stays on the Hermes client, so every request is refused and nothing falls back to the earlier
router. To go back to it, use `providers rollback router`.

## Earlier settings (upgrades)

Discovery does not edit earlier settings. Confirming an Almanac change updates `collectors.json` atomically,
preserving unrelated settings but not necessarily formatting. The model permission and rollback commands can
also change `router.json` as described above:

- `collectors.json`. Controls notes a configured Todoist or Reminders collector. It never reads their credentials.
- `router.json`. Controls notes the configured model client (`llama.cpp`, `openai-local` or `hermes`).
- Telegram and iMessage delivery settings. These live outside the workspace, and Controls never reads them.

The choices live separately, in `<workspace>/providers.json`. Which of the two Ruby's runtime uses for a role is
decided by the runtime, not by this screen.

## Settings file

`<workspace>/providers.json` (`ruby-providers/v1`):

- **Contents.** Metadata only, per role: the option name, a digest of what it is bound to, the processing location,
  the rights and the time it was chosen. For a cloud model it also holds the confirmation code. No account IDs,
  tokens, URLs, tool names or platform names are stored. A model route's endpoint enters its binding digest only.
- **Safety.** The file is owner-only and replaced atomically.
- **Damage.** If the file is damaged or not private, Ruby uses none of the choices, and Controls shows the refusal.
  `rubyctl.py providers disconnect all` resets it. It also puts Ruby's messages and any older Todoist or Reminders source on
  hold. Afterwards run [`notices resume`](#inbox-notifications-through-hermes) and `providers resume-collector`.

## How Controls runs Ruby's code (for reviewers)

**Inventory.** It never comes from the browser. It comes from a trusted in-process host that calls
`dashboard/plugin_api.py:set_provider_host(fn)` when one is installed, and otherwise from Ruby's own profile host
(below).

- `fn(home)` returns the profile's initialized `ToolRegistry`, loaded `GatewayConfig`, reviewed model route locations,
  reviewed adapter catalog and the Hermes profile alias.
- The backend keeps only the tools, platforms and routes the catalog names.

**Pinned code.** Ruby's `provider_setup` service and its import closure are pinned by SHA-256 in `PROVIDER_TRUST`:

- `provider_setup`, `provider_choices`, `model_binding`, `hermes_model`, `win_io`, `missions.permissions` and the
  package `__init__` files.
- They are read from the trusted checkout named by the install manifest, with the same rules as Missions.
- A drifted, CRLF or group-writable checkout is refused.
- They run from a private snapshot in a child process with a minimal environment.

**Replies.** Only an allowlisted view reaches the page. It contains no tool or platform IDs, and none of Ruby's free
text except the cloud disclosure. A model option adds `provider` (the Hermes provider id) and `endpoint` (the
descriptor), taken from the host inventory the view was read with, never from Ruby's reply or the request; the view is
refused (`provider_bad_reply`) if Ruby offers a model the host did not supply, or if a cloud disclosure names any
other provider or endpoint.

**Endpoints.** A model adapter must carry `endpoint`: `hermes:<provider id>` or an ASCII
`http(s)://host[:port][/path]` without user info, query or fragment (Ruby's `provider_choices.ENDPOINT`, at most 300
characters). A model adapter without one, with an unsafe one, or any other adapter with one, makes the whole host
answer unusable (`host: error`, nothing offered). Both host paths carry it: the in-process `set_provider_host` answer
and Ruby's profile host child. The pinned provider child builds Ruby's `Adapter` with it, so the saved binding digest,
the cloud confirmation code and the permission all name the endpoint the runtime reads from `config.yaml`. Moving
the endpoint makes the saved model `changed`; choosing it again needs the new code, and an older permission then
shows `other_route` until it is granted for the new endpoint.

**Ruby's profile host (no `set_provider_host` needed).** Without an in-process host, the backend runs
`ruby.hermes_host.setup_inventory(home)`, the same binding `rubyctl providers` and the scheduled tick use:

- The Ruby files listed in `HOST_TRUST` in `plugin_api.py` are pinned by SHA-256 and read from the
  trusted checkout with the Missions rules. A drifted, CRLF or group-writable file is refused (`host: error`), and a
  Ruby without `ruby/hermes_host.py` has no host (`host: unavailable`).
- It runs from a private snapshot, in a child process started with the dashboard's own interpreter (`-I -B`), a
  minimal environment (`HERMES_HOME` = the request's scoped Ruby profile home, `PATH`, `LANG`, the account `HOME`,
  `HERMES_DISABLE_LAZY_INSTALLS=1`) and the Hermes checkout that `hermes_constants` comes from on its path. The
  dashboard package itself still imports only `hermes_constants`.
- Hermes verifies the profile (`hermes_cli.profiles`) and reports which reviewed tools its own registry gates expose
  to it. Today that is Hermes Kanban (`kanban_list`), which must be a built-in in the `kanban`
  toolset with a callable `check_fn` that passes. Ruby repeats this check before dispatch. The child's answer is accepted
  only in the exact expected shape and for this profile's own name; anything else offers nothing. It enables, grants, selects and writes nothing in Ruby.
- It runs on every read and again before every write, so the review is bound to what Hermes exposed then.

**Status reads.** A status read creates no Ruby file: no settings file, and no consent lock. Hermes itself may write
its own last-known-good copy of the profile's `config.yaml` (`<profile>/backups/config/config.yaml.good.<time>`, at
most 5, skipped when unchanged). Any Hermes process that loads a changed `config.yaml` for that profile does this,
including the dashboard and Ruby's profile host.

## In-process hook options (for the parent integration)

These surfaces have different levels of integration:

- **Controls backend.** Hermes imports the Controls `dashboard/plugin_api.py` as the module
  `hermes_dashboard_plugin_<name>` (`hermes_cli/web_server_dashboard.py`, `import_user_code`). Only after the
  `plugins.enabled` allow-list admits it, and only from bundled or user sources. Hermes-side code in that dashboard
  process may call its `set_provider_host(fn)` to supply more than Ruby's profile host does (model routes, gateway
  platforms); without it the backend uses Ruby's profile host. Hermes has no public API for one plugin to install a
  host into another plugin's module. The shipped Controls package may import only `hermes_constants`.
- **Ruby's own CLI.** `rubyctl.py providers` calls `ruby.hermes_host.setup_inventory(<profile home>)` in its
  own process. No browser is involved and nothing is imported from a request.
- **A Hermes plugin.** `ctx.register_cli_command` (`hermes <name> ...`) and `ctx.register_command` (slash command)
  can call `rubyctl.providers_cmd(workspace, argv, host=...)` in process with the same host.

No UI activation is added. The authenticated Controls host supplies no auth profile, model or limits, and a browser
must not claim them. Connections therefore shows the permission state and the exact `permit` command.

## Current limits

- **Ruby Controls offers Hermes Kanban and the profile's main Hermes model.** No Hermes component calls
  `set_provider_host`, so Connections uses Ruby's profile host. It offers Hermes Kanban (read only) only when the
  built-in tool passes the availability check above, and `hermes-cloud` ("treated as remote") for the profile's configured
  `model.provider` and endpoint. It offers no messaging route. When no host can answer, the card shows the
  command-line form above.
- A base-URL override in the environment of the scheduled tick (`OPENAI_BASE_URL`, ...) is not visible to the
  Controls child, which runs with a minimal environment. Such a route can be offered and chosen here and then be
  refused `endpoint_ambiguous` at the tick (fail closed).
- The model permission is granted only with `rubyctl providers permit`, never on the page.
- **Platforms.** Verified offline on macOS only, with real Hermes registry and gateway classes and synthetic data.
  Not verified against a live profile, account, gateway or model.
