# Ruby for Hermes: detailed user guide

[Back to the overview](../README.md) · [Connection choices](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections)

Ruby is a local-first, proactive assistant that runs as its own Hermes profile (`ruby`). It helps you plan
your day and follow through. On a schedule, deterministic code gathers a small snapshot of your day (tasks, calendar,
bills and other sources you choose to connect). Your chosen model helps decide whether to check in. Ruby applies
quiet hours, privacy and delivery rules before sending a message.

A fresh install is **practice mode** with every scheduled job paused: Ruby prepares messages and stores them instead of
sending them. Choosing Max does not turn on live messages.

**Beta 11.9 source preview.** Start with the [Beta 11.9 changes](#beta-119-changes), the [Beta 11.8 changes](#beta-118-changes), the [Beta 11.7 changes](#beta-117-changes), the [Beta 11.6 changes](#beta-116-changes), the [Beta 11.5 changes](#beta-115-changes), the [Beta 11.4 changes](#beta-114-changes), the [Beta 11.3 changes](#beta-113-changes), the [Beta 11.2 changes](#beta-112-changes), the [Beta 11.1 fixes](#beta-111-fixes) and [levels, suggestions and web lookups](#levels-suggestions-and-web-lookups), then the [Beta 10.5 community updates](#beta-105-community-updates). [Try the follow-through demos](../README.md#try-follow-through-in-beta-102) to see grouped checks and simulated delivery recovery. The [offline action simulator](../README.md#try-the-beta-9-simulator) runs from source, not from your installed Ruby profile. This guide also covers features from Betas 6 through 8.
For the earlier tagged prerelease, see [Beta 5](https://github.com/AtlasOmnia/ruby-for-hermes/releases/tag/v0.1.0-beta.5).
Platforms: macOS beta, [Linux and Docker](LINUX.md), and native Windows
practice preview. See [CHANGELOG.md](../CHANGELOG.md). License: [MIT](../LICENSE).

## Levels, suggestions and web lookups

Keep Ruby and its feedback plugin at 0.21.9 together with Controls 0.11.9. This preview includes the Beta 10.4 and
10.5 changes below.

### Beta 11.9 changes

Update as in [Update](#update). There is nothing to turn on. Ruby can now mention a deadline that is only written in a
short note, or in the title of a task without a due date
(issue [#30](https://github.com/AtlasOmnia/ruby-for-hermes/issues/30)). For example, a note called "Passport" that says
"Expires 20 May 2027. Get photos taken." lets her say "Your passport expires on 20 May."

She is strict about this, because a wrong deadline is worse than a missing one. She keeps the day only when:

- **The item gives a full date as a deadline,** such as "Reply to the landlord by Friday 12 February" or "Deadline:
  2027-02-12". "By Friday" and "by 12/2" aren't enough, because she can't tell which day you meant. Without a year, she
  takes the date nearest to when you last changed the note, or nearest to today for a task.
- **The rest of the note is simple:** a few short to-dos, such as "Get photos taken". If it has a second date, other
  numbers, a ticked box or longer text, she leaves the day out.
- **Her words match yours, title included.** From a note called "Emma" that says "Passport expires 20 May 2027", she can
  say "Emma's passport expires on 20 May", but not that yours does.

When she leaves the day out, the rest of the message can still be sent, as before. This works for English text only.
Emails and work items are treated as before.

### Beta 11.8 changes

Update as in [Update](#update). If Ruby's overnight pass is on, you can now
[review her overnight ideas](#review-rubys-overnight-ideas) in Ruby Controls
(issue [#27](https://github.com/AtlasOmnia/ruby-for-hermes/issues/27)). If it is off, nothing changes. Updating doesn't
turn it on.

### Beta 11.7 changes

Update as in [Update](#update). Your goals, your notes and whether they are on stay as they are. Ruby Controls has a short
step to [give Ruby a starting point](#give-ruby-a-starting-point)
(issue [#26](https://github.com/AtlasOmnia/ruby-for-hermes/issues/26)): new users see it on Home, and everyone can open
it from **Setup**. If it says that goals or topics are turned off, see
[Turn goals and topics on or off](#turn-goals-and-topics-on-or-off). A brand-new install starts with both on.

### Beta 11.6 changes

Update as in [Update](#update). Nothing changes until you turn it on: Ruby can now
[look for bills you've already opened](#find-bills-youve-already-opened) in Apple Mail
(issue [#28](https://github.com/AtlasOmnia/ruby-for-hermes/issues/28)).

### Beta 11.5 changes

Update as in [Update](#update). Nothing changes until you turn it on: Ruby can now
[alert you when her scheduled checks stop](#get-an-alert-when-checks-stop)
(issue [#25](https://github.com/AtlasOmnia/ruby-for-hermes/issues/25)).

### Beta 11.4 changes

Update as in [Update](#update). There is nothing to turn on. If you use Max, Ruby behaves differently after the update
(issue [#24](https://github.com/AtlasOmnia/ruby-for-hermes/issues/24)):

- **Max needs a reason.** Ruby still checks every 30 minutes, but asks her model only when there is
  [a reason to](#what-each-level-does). Routine mail, notes and weather no longer count. If nothing changes, she
  considers your items again after three hours.
- **Room for urgent items.** At Max, the last 3 of the 16 texts on a weekday (1 of 8 on a weekend day) are only for
  an event that starts within the hour or time to leave. A task due within the hour doesn't count as urgent, but it is a
  reason to ask. Suggestions still stop at 12 (6 on a weekend day), and your
  plan and check-ins now stop at 13 (7). Before, those could use all 16.
- **No wasted requests.** Once the day's suggestions are used up, Ruby asks her model only about urgent items.
- **More messages that say nothing stay unsent** (pull request [#29](https://github.com/AtlasOmnia/ruby-for-hermes/pull/29)), at every level: for example "Nothing
  urgent; the garage shelves can wait."

Max can be much quieter than before on a day when little changes: if two new tasks arrive together, Ruby may bring up the
second one three hours later. To have her look again sooner, set `max_silence_h` in `judge.json`, for example to `1`.
The setting applies to every level.

### Beta 11.3 changes

Update as in [Update](#update). Beta 11.3 adds one setting, and it is off until you turn it on.

**If Ruby writes to you in a language other than English** (issue [#22](https://github.com/AtlasOmnia/ruby-for-hermes/issues/22)). Before a message goes out, Ruby removes
sentences her model shouldn't write, such as a promise to do something nobody approved. Those checks only read English.
To stop wording they can't read, add `"english_only": true` to `judge.json` in Ruby's data folder. It covers
check-ins only. The daily briefs, day plan and digests can still contain unchecked wording in another language.

With the setting on:

- You usually get a short English reminder built from the task, bill or event itself, instead of the model's wording. An
  item that can't be named safely, such as a mail or a task with a street address in its title, gets no message.
- Questions in another language aren't asked. An event within the hour, or time to leave, is almost always still
  sent as a reminder, if need be without its title. A health question isn't.
- Titles can stay in any language. Messages written in English rarely change; now and then a short one made of unusual
  words is replaced too.
- It isn't complete. Short sentences in another language can still pass. A message that says "nothing urgent" in
  another language can become a reminder, because Ruby can't read it.
- On a day with a task set for a later time, Ruby may ask her model more often.

Remove `english_only` from `judge.json` before you go back to 0.21.2 or older. Those versions refuse the setting and
pause their check-ins.

### Beta 11.2 changes

Update as in [Update](#update). Everything you can turn on here is off until you do.

- **Time zone.** Routines follow [Ruby's saved time zone](#change-rubys-time-zone) once you run `rubyctl.py reschedule`.
  Before 0.21.2 they stayed on `America/New_York` time. Move them back before you return to an older version.
- **Ollama or LM Studio.** Regular check-ins now use the model, and Ruby tells the server which JSON it expects. You can
  also [let the overnight dream use this server](LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server).
- **Overnight dream with a Hermes model.** Needs its own permission, because overnight content may leave your computer.
  See [Hermes model](HERMES-MODEL.md).
- **Your own context in check-ins.** Local models only. See [Context](CONTEXT.md).
- **Sources that repeat each other.** List them in `connect.source_groups` so they count as one source for the dream. See
  the [core README](../core/README.md).
- **Linux.** The conversation scan can read live session stores on [supported systems](LINUX.md).
- **Older versions refuse the new settings.** Remove `read_context` from `judge.json`, and `idle_policy` and
  `connect.source_groups` from `dream.json`, before you go back to 0.21.1.

### Beta 11.1 fixes

Beta 11.1 changes no setting and adds no feature to turn on. Update as in [Update](#update), then check what applies
to you:

- **Hermes home through a symbolic link.** `rubyctl.py`, `handsctl.py` and `prepctl.py` commands that change Ruby's
  state now answer `REFUSED: redirected Hermes home`. Pass the real path to `--hermes-home`, for example from
  `pwd -P`. `hold` and `unhold` always run.
- **Google through Hermes.** If checks report `data_use_restricted`, run `python -m ruby.integrations` from `core/`
  and follow [these steps](CONNECTORS.md#if-google-reads-fail-with-data_use_restricted).
- **Ollama or LM Studio.** See the [recipes](LOCAL-INFERENCE.md#recipes-for-ollama-and-lm-studio). They were not run
  against a real server in 0.21.1.
- **Several profiles on one gateway.** A phone-command confirmation is no longer sent while Ruby's profile has a
  [service stop](RECOVERY.md#3-imessage-service-stop).
- **Controls** needs a single dashboard process. Stock Hermes runs one. See the
  [Controls README](../controls/README.md#install--rollback).

The full list and credits are in [CHANGELOG.md](../CHANGELOG.md).

### What changed

- **Levels change Ruby's rules.** Quiet keeps Ruby's original rules. Balanced, Active, Close and Max each tell Ruby's
  model what is worth a message at that level. Questions a day go from 1 to 3. See
  [What each level does](#what-each-level-does).
- **Max looks most often.** Until Beta 11.4, Ruby asked its model on every 30-minute check at Max. Now it needs
  [a reason](#beta-114-changes).
- **One message an hour from Ruby's model.** In pilot mode, offers and questions from Ruby's model are at least an
  hour apart at every level, unless an event starts within 60 minutes or it is time to leave.
- **Day suggestions** from Active up. See [Day suggestions](#day-suggestions).
- **Web lookups for event dates**, optional. See
  [Web lookups for events](#web-lookups-for-events-optional-ruby-prep-profile).
- **Your own profile names.** See [Use your own Hermes profile names](#use-your-own-hermes-profile-names).
- **Cleaner messages.** Ruby removes practice notes, reply lines and leading labels its model wrote, and names a task
  or bill again when a wording check removed its name. From Balanced up, it doesn't send a message whose only
  question or offer was removed.

### Update

Follow [Upgrading](#upgrading). Upgrading Ruby doesn't install the optional prep worker.

### After updating

- `"$HERMES_PY" core/rubyctl.py status` shows the same mode as before.
- On **Schedule**, pick one of the five level cards. A sentence on what that level does appears under the cards.
- Above Quiet, Ruby judges once more on its first check, because the rules changed.
- In practice mode at Max, Ruby may prepare more messages than it would send. Practice mode applies neither the hourly spacing
  nor the daily caps, so it doesn't show how often pilot mode would text you. Question limits still apply.
- If you use the llama.cpp client, Ruby's judge now asks for thinking. Calls take longer. Add `"thinking": false` to
  `judge.json` in Ruby's data folder to turn it off.

## Beta 10.5 community updates

Keep Ruby and its feedback plugin at 0.20.1 together with Controls 0.10.1. You don’t need a relay to use these updates.

### After a Hermes update

- **Compatibility (PR [#7](https://github.com/AtlasOmnia/ruby-for-hermes/pull/7)).** From the repository root, run `"$HERMES_PY" core/rubyctl.py status` or `"$HERMES_PY" core/rubyctl.py verify` with `HERMES_PY` set to your Hermes Python interpreter. A newer, untested Hermes version can trigger a warning. If required hooks are missing, Ruby blocks installation, upgrades or rescheduling. Resolve the mismatch before retrying. See [Hermes compatibility checks](HERMES-COMPATIBILITY.md).
- **Hands (PR [#6](https://github.com/AtlasOmnia/ruby-for-hermes/pull/6)).** If approved changes stop moving, check the Hermes job log. A failed or refused run exits with status 1. Check the Hands configuration and data directory before retrying. A refusal for one request is not a failure of the whole run.
- **For contributors (PR [#9](https://github.com/AtlasOmnia/ruby-for-hermes/pull/9)).** Keep mission tests in a synthetic home. Use invented records, never a copy of your real profile.

### If a reminder looks wrong

- **Day Driver (PR [#8](https://github.com/AtlasOmnia/ruby-for-hermes/pull/8)).** A suppressed start nudge or end check can return on a later check. Ruby should not treat an unsent question as one you ignored.
- **Dates and conflicts (issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10)).** “Could we meet Friday?” is a proposal, not a booking. Ruby checks which obligation a date belongs to, filters expired evening slots and rechecks conflicts when records refresh. These are English-language heuristics. Check the original invitation or task before acting; don’t assume a correction in chat updates other suggestions.

### Sharing reports and changing settings

- **Privacy (issue [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1)).** Ruby masks more bearer tokens, signatures and share links, but redaction can miss secrets. Replace real values with fictional examples before sharing a report.
- **Controls and uninstall (issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2)).** Shorten oversized submissions. Back up your settings before uninstalling. If the file list changes, stop and investigate rather than forcing removal. Validation is not a rollback guarantee.
- **Host relay (PR [#11](https://github.com/AtlasOmnia/ruby-for-hermes/pull/11)).** Off by default. Use it only with a trusted host that checks the destination before every delivery. The [opt-in relay](HOST-RELAY.md) gives a trusted host responsibility for private delivery and returning receipts and replies. It can't be enabled while native notices or a saved private channel are selected; disconnect those first. While a relay is configured, it is Ruby's only message route. If already configured, `rubyctl relay disable` pauses handoffs but reserves the route. Use `rubyctl relay disconnect` before choosing another route.

**Windows:** Use a private Ruby data folder with a restrictive access control list (ACL) that new files inherit. Ruby checks these permissions but does not change them automatically.

Thanks to [@Thaeland](https://github.com/Thaeland) for pull requests [#6](https://github.com/AtlasOmnia/ruby-for-hermes/pull/6), [#7](https://github.com/AtlasOmnia/ruby-for-hermes/pull/7), [#8](https://github.com/AtlasOmnia/ruby-for-hermes/pull/8) and [#9](https://github.com/AtlasOmnia/ruby-for-hermes/pull/9), and [@phoebsie](https://github.com/phoebsie) for pull request [#11](https://github.com/AtlasOmnia/ruby-for-hermes/pull/11).

Thanks to [@rpmalouin](https://github.com/rpmalouin) for reporting issues [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1) and [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2), and [@judah-hermes-agent](https://github.com/judah-hermes-agent) for reporting issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10).

## What does Ruby actually say?

Here's the morning brief from the [offline demo](../demo/README.md):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

The scripted model proposed a third line that claimed an action was already done. Ruby rejected it. The demo
stores the brief and sends nothing. You can try it without giving Ruby your calendar or connecting a model.

**What would you change about that brief?**

- Too many interruptions? Start with **Quiet** in [Ruby Controls](#using-ruby-controls). Prefer fewer words? Choose [Brief](#choose-tone-and-detail). You can change either without changing the other.
- Need help preparing for a meeting? Give a [Mission](MISSIONS.md) an agenda and a deadline. Review the checklist locally before the meeting.
- Already use Discord with Hermes? On this branch, you can opt into a generic alert in an eligible home channel. The suggestion stays on the Ruby computer. A reply in Discord can't approve an action.

[Walk through a first day with Ruby](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/A-First-Day-with-Ruby) · [Setup by platform](#where-can-i-run-ruby)

## Beta 8 preview

For recurring help rather than a one-off packet, try [personal meeting briefs](BETA8.md). With your permission, Ruby can prepare local previews for 7 days. The Missions schedule must run separately. You don’t need to turn on messaging.

## Beta 7 preview

- [Ruby Controls](#using-ruby-controls) now has five sections, level cards instead of a slider and a shared Save bar.
- [Morning plans](#morning-brief-and-day-plan-beta-7-preview) keep the brief separate from a plan you can approve.
- See the tests (full Git history required) for a [hotel price watch](BETA7.md) or [mail deadline replay](BETA7-LOOP.md) with fictional data.
  These shadow-only examples record what Ruby would show. They don't read an inbox, send alerts or change bookings.
  **Setup → Practice watches** manages fictional watches in a strict synthetic shadow profile. Opting in doesn't
  connect a source or schedule checks.

## Beta 6 features on this branch

Beta 6 lets Ruby use parts of the Hermes setup you already have. Every item below is opt-in, and practice still needs
no task service, chat account or model server. These features were tested offline with synthetic data, not with live
accounts, live model providers or live message delivery. If you need a tagged version, use the Beta 5 prerelease.

- **Connections.** Choose a task manager, a model and inbox notifications separately in **Ruby Controls → Setup →
  Connections**, or with `rubyctl.py providers` and `rubyctl.py notices`. Each is optional. Hermes supplies the options; Ruby never asks
  for a password, token or key. Disconnecting holds that role. It never switches back to an older setting on its own.
  See the [provider guide](PROVIDERS.md) for the exact commands, including the environment `providers` needs.
- **Tasks.** Ruby can read Hermes Kanban (read-only) when the Ruby profile has the `kanban` toolset. Kanban cards count
  as WORK. Existing Todoist and Reminders setups keep working until you save a task choice, which switches them off.
- **Models.** There are three options, and Ruby never falls back from one to another:
  - the default llama.cpp router, as in Beta 5;
  - an opt-in [OpenAI-compatible client](LOCAL-INFERENCE.md) for a server at exactly `http://127.0.0.1:<port>`,
    such as LM Studio, Ollama or vLLM. Regular check-ins and scan recovery use it when the
    model is available. It can't prove the server is idle, so the overnight dream uses it only if you
    [allow it](LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server);
  - the Ruby profile's main [Hermes model](HERMES-MODEL.md), through the opt-in `ruby_model` plugin. Ruby
    installs the plugin but never enables it. Ruby treats every Hermes route as remote, even on localhost: it needs
    your confirmation of what is shared, daily limits and a cost cap, and WORK or local-only content is never sent.
    Because Kanban cards are WORK, a check-in that includes them makes no model request. Only regular check-ins use
    this route. It was tested against a synthetic local endpoint, not a live provider.
- **Inbox notifications.** Hermes can post one fixed alert, "Ruby has a suggestion. Open Ruby to review it.", to the
  home channel of one platform connected to the Ruby profile. Read the suggestion itself on the Ruby computer with
  `rubyctl.py notices review`. This is not a private chat: there is no delivery receipt, replies and reactions approve
  nothing, members of a group home channel can see the alert, and WORK suggestions are excluded. While it is selected,
  it replaces Ruby's other proactive messages, including the digest. Nothing is handed over in practice mode or while
  Ruby's jobs are paused. [Inbox notifications](PROVIDERS.md#inbox-notifications-through-hermes)
- **Private chat channels** such as Discord, Matrix or Signal are not available yet. Hermes doesn't yet let Ruby's
  scheduled check send through a gateway or confirm that a chat is one-to-one, so Controls offers no private messaging
  choice. Telegram and iMessage work as before. [Why](CHANNEL-ADAPTERS.md)
- **Time zone.** Choose an IANA zone, such as `Europe/London`, under **Schedule → When is Ruby on?** in Controls.
  `America/New_York` remains the default. Saving doesn't move existing jobs; see
  [Change Ruby's time zone](#change-rubys-time-zone).
- **Almanac (optional, Mac only).** If you use the separate Almanac app, choose Calendar, Reminders and travel times
  individually on the **Almanac** card in **Controls → Setup**. Ruby doesn't include Almanac and works without it.
  [Almanac on macOS](PROVIDERS.md#almanac-on-macos)
- **Local context (off by default).** Hand Ruby short items, or conversation summaries you exported yourself, with
  `rubyctl.py context`. They carry no permissions, and conversation summaries don't feed prompts or messages. A
  separate setting, also off, lets check-ins read the other items with a model on this computer. Back up the **whole** `context/` folder, including `.tombstone-key`.
  [Local context](CONTEXT.md)

**Known limits with provider choices.** While a task, model or messaging choice is saved, Daily Rhythm (including the morning
brief), Day Driver and Max support don't run, and a model or task choice also holds the overnight dream (for a
model choice you can [allow it separately](HERMES-MODEL.md#the-overnight-dream-off-by-default)). Day plans and
task actions remain Todoist-only. Provider choices were checked offline on macOS only. See
[what is still missing](PROVIDER-RUNTIME.md#paths-that-are-fenced-not-wired).

## Missions (since Beta 5): autonomous preparation

[Set up Missions](MISSIONS.md) to prepare a conference brief, meeting checklist, deadline plan or comparison
from sources you select. Review drafts locally. Missions start off and have their own permissions, independent of
how often Ruby checks in. `rubyctl.py status` reports the optional job and mission actions separately. Read the
[rollback steps](MISSIONS.md#stopping-and-rolling-back) before changing versions.

## Status of this beta

- [Host requirements](#where-can-i-run-ruby) · [Connect Telegram or iMessage](#connect-your-phone)
- Tested: the offline, synthetic test suites and the practice-mode commands in [docs/QUICKSTART.md](QUICKSTART.md),
  run against a disposable Hermes home. Real accounts, real models and real messaging were not part of those runs.
- Time zone: Ruby's schedule follows the zone saved in Ruby's settings, not the host's time zone. In Beta 5 and on a
  fresh install that is `America/New_York`. On this branch you can choose another zone; see
  [Change Ruby's time zone](#change-rubys-time-zone).
- This branch includes the [Beta 11.9 changes](#beta-119-changes), the [Beta 11.8 changes](#beta-118-changes), the [Beta 11.7 changes](#beta-117-changes), the [Beta 11.6 changes](#beta-116-changes), the [Beta 11.5 changes](#beta-115-changes), the [Beta 11.4 changes](#beta-114-changes), the [Beta 11.3 changes](#beta-113-changes), the [Beta 11.2 changes](#beta-112-changes), the [Beta 11.1 fixes](#beta-111-fixes), [Beta 11 levels, suggestions and web lookups](#levels-suggestions-and-web-lookups), [Beta 10.5 community updates](#beta-105-community-updates), [Beta 10.4 TickTick support](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Beta-10.4-Preview), [Beta 10.3 integrations and feedback](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Beta-10.3-Preview), the [Beta 10.2 practice examples](../README.md#try-follow-through-in-beta-102), the [Beta 9 simulator](../core/docs/design/beta9-simulation.md), the [Beta 8 preview](#beta-8-preview), the [Beta 7 preview](#beta-7-preview) and [Beta 6 features](#beta-6-features-on-this-branch). Beta 5 added Missions.
- Beta 4 adds [optional Hermes connectors](CONNECTORS.md) and [Linux setup](LINUX.md).
- Beta 3 adds deadline tracking, owner-approved corrections, checked Todoist changes, demo
  isolation and missed-check reporting. See
  [New in Beta 3](#new-in-beta-3).

## Try Ruby on Windows 11

Download the **Source code (zip)** from the Beta 5 release above, or use **Code → Download ZIP** on this branch for the newer Windows briefing demo. Extract it and open PowerShell in the folder containing `demo` and `core`. With Python 3.14 installed, run:

```powershell
py -3.14 -m venv .ruby-demo
.\.ruby-demo\Scripts\python.exe -m pip install tzdata
.\.ruby-demo\Scripts\python.exe demo\windows_smoke.py
```

Look for **SMOKE OK**. The test prepares a sample morning brief and checks how Ruby handles Telegram replies using fictional data. No Mac, WSL, bot token or Hermes account is needed. Installing `tzdata` requires a download; the test itself runs offline. The `.ruby-demo` folder is ignored by git; delete it when you are done.

[Windows practice setup and limitations](WINDOWS.md) · [Ruby Controls backend](../controls/README.md#native-windows-backend-port-preview)

## Set up Ruby on macOS

You need macOS, a working Hermes install and Python 3.11 or newer. `rubyctl.py` runs under Hermes' own Python (by
default `~/.hermes/hermes-agent/venv/bin/python`) because it uses Hermes' cron store API and PyYAML; set
`HERMES_AGENT_DIR` if Hermes lives somewhere else. The Ruby runtime itself uses the standard library; look-up-only
questions to other profiles also need that PyYAML (see [core/README.md](../core/README.md)). A model, a messaging
channel and your sources are needed only when you go beyond practice; see
[what this beta's tests don't cover](#not-covered-by-this-betas-tests) first.

1. Run the demo (about a second, no Hermes profile needed). It runs Ruby's real tick and Daily Rhythm code on three
   invented records with a scripted stand-in for the model; see [demo/README.md](../demo/README.md).

   ```
   python3 -B demo/sample_briefing.py \
     --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
   ```

2. Preview a practice install in a temporary profile. Installing the plugin can download dependencies and update Hermes even for a temporary profile. Read the setup notes first:
   [docs/QUICKSTART.md](QUICKSTART.md).
3. Know how to stop it before you start it: [docs/RECOVERY.md](RECOVERY.md).
4. Optional: install Ruby Controls, the desktop control board used below:
   [controls/README.md](../controls/README.md#install--rollback).

## Upgrading

Upgrade every part from the same new source, in this order. Run each command from the folder of the new source (the
one that contains `core/` and `controls/`), with `HERMES_PY` set as in the [quickstart](QUICKSTART.md):

```sh
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
```

1. **Ruby.** Preview, then upgrade:

   ```sh
   "$HERMES_PY" core/rubyctl.py upgrade --dry-run
   "$HERMES_PY" core/rubyctl.py upgrade
   ```

   The dry run writes nothing and lists each installed file as `keep`, `replace`, `copy` or `retire`. A `retire`
   line is a file of your installed release that the new source doesn't ship; the upgrade removes it. `upgrade`
   backs up every file it replaces under `~/.hermes/profiles/ruby/workspace/upgrade-backups/<time>/`, snapshots the
   profile's cron store and keeps your mode (`mode kept: ...`), job ids and paused or running jobs. After copying the
   files it runs `verify`, which should end with `VERIFY OK`. If it ends with `VERIFY FAILED` and exit code 1, the
   files are already installed; see [If verify fails after an upgrade](#if-verify-fails-after-an-upgrade). The dry
   run doesn't run `verify`. `upgrade` refuses when an installed file was edited by hand; `--force` backs such files
   up and replaces them. It doesn't compare version numbers, so make sure you run it from the new source.
2. **Hands**, if you installed the optional `ruby-hands` executor:

   ```sh
   "$HERMES_PY" core/handsctl.py upgrade --dry-run
   "$HERMES_PY" core/handsctl.py upgrade
   ```

   It also copies the files first and then runs `verify`, here for the `ruby-hands` profile.
3. **Prep worker**, if you installed the optional `ruby-prep` profile (new in Beta 11, so not when you come from an
   earlier release). `upgrade` never touches its `config.yaml`, so your web providers stay as they are:

   ```sh
   "$HERMES_PY" core/prepctl.py upgrade --dry-run
   "$HERMES_PY" core/prepctl.py upgrade
   ```

   It also copies the files first and then runs `verify`, here for the `ruby-prep` profile.
4. **Ruby Controls**, if you installed it. There is no in-place upgrade: `install_package.py` refuses while
   `plugins/ruby-controls` exists (`target_exists`). Move the old folder out of `plugins/` (renaming it inside
   `plugins/` would leave a second plugin there), then install the new package and check it:

   ```sh
   mv ~/.hermes/profiles/ruby/plugins/ruby-controls ~/.hermes/profiles/ruby/ruby-controls-before-upgrade
   "$HERMES_PY" controls/scripts/install_package.py --profile-home "$HOME/.hermes/profiles/ruby"
   "$HERMES_PY" controls/scripts/offline_check.py --profile-home "$HOME/.hermes/profiles/ruby" \
     --hermes-agent-dir "$HOME/.hermes/hermes-agent"
   ```

   `ruby-controls` stays in the profile's `plugins.enabled`, and your saved settings in `workspace/controls/` are
   not touched. Keep the moved folder until you are happy with the new page; to go back, move the new folder out
   and the old one back. When the check passes, delete the old folder yourself.
5. **Restart the Hermes gateway** for the `ruby` profile only, so the chat side loads the new reply handling. If you
   run it in a terminal, stop it and run `hermes -p ruby gateway run` again. Don't start a second copy. If you
   reinstalled Controls, also restart the process serving the Ruby profile's plugin routes and rescan plugins in
   Hermes Desktop, as in [Install / rollback](../controls/README.md#install--rollback).
6. **Check:**

   ```sh
   "$HERMES_PY" core/rubyctl.py verify
   "$HERMES_PY" core/rubyctl.py status
   ```

   Both should show `VERIFY OK`, and `status` the same mode and paused jobs as before. If you installed them, also
   run `"$HERMES_PY" core/handsctl.py verify` and `"$HERMES_PY" core/prepctl.py verify`.

To go back to an earlier release, run `upgrade` from the earlier source, as in [RECOVERY.md](RECOVERY.md#6-go-back-to-an-earlier-ruby-version).

### If verify fails after an upgrade

`verify` checks the cron jobs of the whole profile, not only Ruby's. For the `ruby` profile it expects exactly the
jobs that were there when you first installed Ruby, plus Ruby's own: its three jobs, its Ideas routines, the optional
Missions job and its inbox notification job. A job you added to that profile later doesn't fit, even when it is
paused. `upgrade` then still copies the new files, and its last lines are:

```
VERIFY FAILED:
  profile job IDs differ from baseline, manifest and verified Ideas and mission ownership
  profile job count 5 != expected 3
```

The numbers are examples. The exit code is 1. The files of the new release are installed and Ruby's own jobs are
kept, so don't run `upgrade` again. `upgrade --dry-run` doesn't count the jobs, so it can't warn you.

1. List the jobs in the profile and find the ones that aren't Ruby's:

   ```sh
   HERMES_HOME=~/.hermes/profiles/ruby hermes cron list --all
   ```

2. Note the settings of each job you added. Remove it from this profile, or set it up again in another profile and
   then remove it here.
3. Run `verify` again and carry on with the remaining upgrade steps:

   ```sh
   "$HERMES_PY" core/rubyctl.py verify
   ```

`handsctl.py upgrade` and `prepctl.py upgrade` apply the same rule to the `ruby-hands` and `ruby-prep` profiles and
print `profile job count N != expected M` under `VERIFY FAILED`. Use `ruby-hands` or `ruby-prep` in the list command
above, then run `"$HERMES_PY" core/handsctl.py verify` or `"$HERMES_PY" core/prepctl.py verify`.

## Where can I run Ruby?

**Choose your host separately from your messaging device.** You can use Telegram on Windows,
Android, iPhone or Mac to talk to a bot hosted on a Mac. You don't need Apple Messages for Telegram.

| What you want to do | What you need in this beta |
| --- | --- |
| See a sample day without connecting an account | Run the [offline demo](../demo/README.md) on macOS or Linux, or try the [Windows preview](WINDOWS.md). |
| Change settings in Hermes Desktop | Install [Ruby Controls](../controls/README.md#install--rollback) alongside Ruby. The panel alone doesn't run the assistant. |
| Run Ruby on Linux or Docker | [Follow the Linux guide](LINUX.md). Apple integrations require a Mac. |
| Run Ruby on Windows | **Practice preview:** native Windows 11 setup, recovery, Controls backend and simulated Telegram routing. The desktop UI and live delivery are unverified. |
| Receive reminders | Start with Telegram for personal reminders. Work reminders require iMessage and are held without it. On this branch, [inbox notifications](PROVIDERS.md#inbox-notifications-through-hermes) can post a fixed alert to a Hermes home channel instead. |

## Connect your phone

These live setup instructions are for a **Mac host**. On Windows, use the offline preview above.

Finish [Quickstart, Part B](QUICKSTART.md) **through step 3** first. Keep jobs paused while you connect.
**Practice mode is not a mute switch:** the evening **shadow digest** can post a summary of proposed reminders to
Telegram even in practice mode. Keep that job paused unless you want the summary. A running chat gateway can also reply.

### Telegram: start with a private chat

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. Use a dedicated
   bot for Ruby. Open the new bot and press **Start**. Keep its token private; don't paste it into a chat or issue.
2. Find your numeric Telegram user ID using the [Hermes Telegram guide](https://hermes-agent.nousresearch.com/docs/user-guide/messaging/telegram).
   For a private one-to-one bot chat, your chat ID is your user ID. Don't use your @username or the bot's ID.
3. On the Mac, edit `~/.hermes/profiles/ruby/.env` locally, **not** the repository or the default Hermes profile.
   Add or update these entries, replacing the example values. The home channel is **where Ruby sends**;
   allowed users are **who can reply**. Keep both limited to you.

   ```dotenv
   TELEGRAM_BOT_TOKEN=REPLACE_WITH_BOTFATHER_TOKEN
   TELEGRAM_HOME_CHANNEL=123456789
   TELEGRAM_ALLOWED_USERS=123456789
   ```

4. From the repository root, using `HERMES_PY` from the quickstart, run:

   ```sh
   "$HERMES_PY" core/rubyctl.py status
   hermes -p ruby gateway status
   ```

   Check the profile, mode and paused jobs. If no gateway is running for Ruby, run `hermes -p ruby gateway run`
   in a terminal and leave it open. If one is already running, reload its settings by restarting **only that profile**
   rather than starting a second copy. Send `/help` to your bot. A reply confirms chat, not scheduled delivery.
   A few replies are handled by Ruby's code instead of the chat: `stop`, `stop today`, `pause 2h`, `resume`, `go`
   as a reply to one of Ruby's offers or plans, and `done` or `skip` as a reply to a check-in. They get one fixed
   confirmation and no chat answer ([details](../SECURITY.md#what-ruby-is-designed-to-do)).
5. **Chat works but no reminders?** That's expected while jobs are paused. Check your model and sources, then
   follow [Quickstart steps 4–5](QUICKSTART.md) to resume only the jobs you want and separately opt into live
   reminders. Max alone never enables delivery. See [how to pause or roll back](RECOVERY.md).

### iMessage: separate Mac integration required

**The beta doesn't include the `ruby_imsg` Hermes platform plugin.** If you don't already have that integration,
use Telegram or stay in practice mode. Installing Controls or signing into Messages alone won't connect Ruby.

If you have the compatible plugin, follow its installation and permissions instructions on the Mac running Ruby.
Sign in to Messages, confirm the intended one-to-one conversation uses iMessage, and make sure the `imsg` command is
available to the Ruby process. Run `imsg chats --limit 20 --json` locally to identify the conversation. Don't share
the output. Verify the exact chat GUID, row ID and sender with the plugin before enabling anything; don't guess them.

Create `~/.hermes/profiles/ruby/imsg.json` (next to `.env`, not in `workspace`). This fictional example starts disabled:

```json
{
  "enabled": false,
  "owner": "ruby",
  "prefix": "RUBY",
  "chat_guid": "iMessage;-;+15550100123",
  "chat_rowid": 42,
  "allowed_sender": "+15550100123",
  "plain_owner": false
}
```

Replace the three conversation values together. The sender must exactly match the handle in the GUID.
Only after verifying the recipient, set `enabled` to `true` and reload the Ruby gateway. Reply directly to a Ruby
message rather than sending a standalone command. An enabled binding makes iMessage primary; this example requests
no fallback. **Disabled does not mute Telegram** if Telegram is configured. Work messages never fall back to Telegram.
See the [binding rules](../core/ruby/imsgcore/config.py). Neither channel was tested with real accounts for this beta.

### Morning brief and day plan (Beta 7 preview)

[Morning plans and title privacy](morning-plans.md) explains which reminders can wait for the brief, how late approvals work, and how to choose separate message and calendar settings. Work task names stay hidden in day-plan messages unless you opt in on a supported private route.

## Using Ruby Controls

Ruby Controls is Ruby's settings page inside the Hermes desktop app. [Install it](../controls/README.md#install--rollback)
alongside Ruby, then open **Ruby Controls** from the Hermes sidebar. The page has five places, listed across the top.

![Home in Ruby Controls: what Ruby is doing now, the Pause Ruby button, the Feedback card, the two "right now" choices, today's timeline, and the For you and How it's going cards](images/controls-home.png)

### Find your way around

| Place | What you do there |
| --- | --- |
| **Home** | See what Ruby is doing now. Pause Ruby. Ask for something different for a while. |
| **Schedule** | Choose your everyday level, the hours Ruby is on, and busier or calmer times. |
| **Goals & routines** | Keep your goals, set up routines, and let Ruby prepare things before a deadline. |
| **Style** | Choose how Ruby words its messages and what it should bring up. |
| **Setup** | Check that everything is working and choose what Ruby connects to. You rarely need this one. |

A place appears only when your Ruby supports it. The page follows your Hermes theme, light or dark, and fits a narrow
window.

![The same Home screen in the dark theme](images/controls-home-dark.png)

![The same Home screen in a phone-width window, with the cards stacked in one column](images/controls-home-phone.png)

### Pause Ruby

1. Open **Home** and select **Pause Ruby**.
2. Under **Pause for how long?**, choose a length, for example 1 hour. Ruby pauses straight away.
3. To stop until tomorrow instead, choose **Rest of today**. Ruby asks first, because this also cancels the questions
   it is waiting on you for. Select **Yes, stop for today**.
4. To start again early, select **Resume now**.

A pause always wins. No level, not even Max, sends anything while Ruby is paused.

### Choose how closely Ruby follows up

1. Open **Schedule**.
2. Under **How closely should Ruby keep up with you?**, pick one of the five cards. **Balanced** is a good start.
3. Press **Save** in the bar at the bottom. See [Save your changes](#save-your-changes).

| Level | What the page says | Most texts on a weekday / weekend day |
| --- | --- | --- |
| Quiet | Only the essentials | 4 / 2 |
| Balanced | A steady, light rhythm | 8 / 4 |
| Active | Regular nudges through the day | 12 / 6 |
| Close | Keeps up evenings and weekends too | 12 / 6 |
| Max | Right alongside you all day | 16 / 8 |

These are ceilings, not targets. On Max, suggestions can use up to 12 on a weekday (6 on a weekend day). One
more is kept for your plan and check-ins, and the last 3 (1 on a weekend day) are only for something that starts within
the hour or time to leave. At the other levels, a quarter of the day is kept for your plan and check-ins. Startup limits can be lower. To see Ruby's own numbers for a level, open **Show the exact numbers**.

The limits count Ruby's texts together, such as suggestions, questions, rhythm briefs, day-plan pings, follow-ups
and check-ins. On top of them, at every level the suggestions and questions Ruby decides to send on its own are at
least an hour apart, unless an event starts within the hour or it is time to leave. So on Max, 4 an hour is room for
all kinds of texts together, not a rate of suggestions.

**Practice mode applies neither these limits nor the hourly spacing.** A practice run therefore shows more prepared
messages than Ruby would send live. The questions-a-day limits below still apply in practice mode.

![Schedule in Ruby Controls: the five level cards from Quiet to Max with what the chosen level does, the hours Ruby is on for weekdays and weekends, the list of busier or calmer times, and a picture of the week](images/controls-schedule.png)

You can use Max in three ways:

- **Max all day.** Pick the **Max** card as your everyday level, then **Save**. Ruby stays on Max for all the hours it
  is on.
- **Max only at certain hours.** Keep a calmer everyday level, such as **Balanced**, and add a Max time under
  [Busier or calmer times](#busier-or-calmer-times).
- **Max for a while.** On **Home**, choose **Stay close**. See [Change something just for now](#change-something-just-for-now).

Max changes how often and how readily Ruby follows up ([what each level does](#what-each-level-does)). It does not
turn on live messages, and it never overrides a pause or the hours you set.

### What each level does

Besides the numbers above, the level changes the rules Ruby's model decides with on each check:

| Level | How Ruby decides | Questions a day | Can suggest a new day |
| --- | --- | --- | --- |
| Quiet | Ruby's original rules: a message only when something is time-sensitive or needs a decision today. Most checks stay silent. | 1 | No |
| Balanced | A message when something clearly needs you soon, such as an item due today or tomorrow that still needs your step. | 1 | No |
| Active | Looks a few days ahead, including items you keep putting off, and sends a message when one would clearly help. | 2 | Yes |
| Close | Expects to send a message on most checks, to help move one open item forward. | 3 | Yes |
| Max | When there is a reason to, looks for the most useful thing to ask about or offer for one item, and stays silent only when there is truly nothing. | 3 | Yes |

- Ruby asks its model only when a check sees a reason. Below Max, almost any change counts, including new mail. At Max,
  these count: a new or changed task, event or bill; mail that is flagged or looks like it needs a reply; a noted
  commitment with a due date; something within the hour or time to leave; a new part of the day; a source that works
  again; and three hours without a look. Other changes wait until the next time it asks, including weather alerts,
  finished tasks and cancelled events.
- At Max, each judgment is given at most 25 minutes.
- When Ruby cannot be sure which level is in force (settings missing or unreadable, closed hours, an Installed or
  custom level, Max flags that disagree), it uses Quiet's rules.
- No level gives Ruby a new permission. Every level shares the same safety rules, and nothing it suggests happens
  until you reply `go` to that message. See [Day suggestions and web lookups](#day-suggestions-and-web-lookups).
- A message held back by the hour between Ruby's own messages is not lost: Ruby considers the item again at a later
  check. Day-plan pings, Daily Rhythm briefs, Hands reports and replies to you don't count toward the hour.
- `rubyctl.py status` shows today's questions against the limit of the level in force, for example `questions 1/2`
  at Active. When Ruby cannot be sure of the level, it shows the limit of 1.

### Set the hours Ruby is on

1. Open **Schedule** and find **When is Ruby on?**
2. For **Weekdays** and for **Weekends**, choose a start time and an end time.
3. To keep Ruby off on weekdays or on weekends, turn off the switch on that row.
4. For different hours on each day, select **Use different hours for each day**.
5. Press **Save**.

Outside these hours Ruby is completely quiet. Turn on **Stay quiet while my calendar shows I'm busy** if texts should
wait until a meeting is over. The line under the hours says which time zone they use. To change it, see
[Change Ruby's time zone](#change-rubys-time-zone).

### Busier or calmer times

Use this when you want more help at some hours and less at others.

1. Open **Schedule** and find **Busier or calmer times**.
2. Fill in the line: the days, a start time, an end time and a level. For Max during working hours, choose Weekdays,
   9 am, 5 pm and Max.
3. Select **Add this time**. It joins the list and shows in **Your week at a glance**.
4. Press **Save**.

To take a time away, select the × beside it, then **Save**. Choose the level Off for a time when Ruby should stay quiet
inside its hours.

### Change something just for now

1. Open **Home** and find **Need something different right now?**
2. Choose **Give me space** for only the essentials, or **Stay close** for more check-ins.
3. Choose how long: from 1 to 4 hours, or **The rest of today**.
4. Press **Save**. It starts when you save.

It ends by itself, and your schedule takes over again. To end it early, select **End it now**, then **Save**. For any
other level, open **Another level**.

### Save your changes

Changes on Home, Schedule and Style do not apply straight away. They collect in one bar at the bottom of the page.

1. Make your changes. The bar appears and says **Not saved yet**.
2. Wait a moment. Ruby checks the changes by itself. The bar says **Checking with Ruby…**, then **Ruby checked these
   changes**.
3. Select **See what will change** to read the list and the week Ruby will follow.
4. Press **Save**. Ruby applies exactly what it checked. To drop the changes instead, select **Undo changes**.

If Ruby cannot accept a change, the bar says why, and **Save** stays off until you change something. After a save,
the page says "Saved. Ruby follows this from its next check-in."

![The Save bar at the bottom of the page: "Not saved yet", a short list of what changed, Ruby's answer, and the Undo changes and Save buttons](images/controls-save-bar.png)

Not everything uses the bar. Small additions, such as a new goal, a step or a note, apply with one press. Anything
that is hard to undo asks you first, right next to the button you pressed. Deleting a goal, turning on a routine and
changing a connection all work that way.

### Give Ruby a starting point

The first time you open Ruby Controls, Home offers **Give Ruby a starting point**. You can add one goal with its first
step, one topic Ruby should mention and one topic she should leave alone. Leave out anything you like.

1. Select **Get started**, or **Not now** to skip it. Skipping changes nothing in Ruby.
2. Fill in what you want and select **See what will be saved**.
3. Read the exact text, then select **Yes, save this**. Nothing is saved before that.

To open it again, go to **Setup** and select **Open** under **First goal and topics**. It only adds: goals and topics you
already have stay as they are. If you wrote your notes in your own layout, it leaves them alone; edit them under **Style**.
Saving gives Ruby no new permissions, starts no jobs, changes no message limits and sends nothing. The Hermes app remembers
on that computer that you skipped the card.

Topics guide what Ruby says; they don't block a subject completely. Ruby uses goals in
day planning and in the **Morning summary** routine, if you have those on.

### Turn goals and topics on or off

A brand-new install starts with goals and the **What Ruby should bring up** notes on. If you installed Ruby before
Beta 11.7, they may be off; updating doesn't change that. In a terminal, in the folder of Ruby's checkout:

```
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
"$HERMES_PY" core/rubyctl.py goals on
"$HERMES_PY" core/rubyctl.py notes on
```

On Windows, use `& "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe" core\rubyctl.py goals on`. In
Docker, use the Python and the `--hermes-home` option from the [Linux guide](LINUX.md).

Use `off` to turn either one off again. Your goals and notes are kept. While goals are on, you can also change them with
`rubyctl.py goals`. While notes are on, Ruby's check-ins and daily messages use them. `notes status` shows which it is.

### Review Ruby's overnight ideas

With the optional overnight pass on, Ruby looks at the next two days each night for things you may want ready. She only
keeps a log: she doesn't send these ideas or prepare anything.

1. Open **Goals & routines** and select **Routines**. Home also shows a line when ideas are waiting.
2. Under **Overnight ideas**, read the sentence Ruby could offer and select **Useful** or **Not useful**. One press saves
   it. Select **Change** to change your answer before you leave the page.

Each sentence is the item's own title and time with fixed words. Ruby stores your answer and when you gave it, not the
sentence. She reads the title again from her recent records, which she keeps for 14 days, so you have about two weeks to
review an idea. An idea about an event more than a day away can show up a little later.

The review leaves out work items, local-only items and things Ruby picked up from conversations.

Sending isn't available yet. It needs at least 20 reviews over at least two weeks, with at least 70% marked useful, and
even then it will be a separate choice that is off by default.

**To turn the overnight pass on,** you need Ruby's overnight run and a local model already working:

1. Copy `core/config/prep.example.json` to `~/.hermes/profiles/ruby/workspace/controls/prep.json`. As written, the pass
   also looks at work items, with your local model only. To leave them out, set `"work_lane": false`.
2. In `~/.hermes/profiles/ruby/workspace/dream.json`, add this to `external_stages`. Use the full paths on your computer:

   ```json
   {"name": "anticipate", "command": ["/Users/you/.hermes/hermes-agent/venv/bin/python", "-I", "-B",
     "/Users/you/.hermes/profiles/ruby/scripts/ruby_anticipate.py"], "timeout_s": 900, "max_runs_per_night": 1}
   ```

To turn it off, set `"mode": "off"` in `prep.json`. Your answers are kept.

### Goals and routines

Open **Goals & routines**. It has up to three parts: **Goals**, **Routines** and **Prep work**.

To add a goal:

1. In **Goals**, select **+ New goal**.
2. Type what you want to achieve and select **Add goal**. It is added straight away.
3. Open the goal to add a step, tick a step off, log progress or add a note. Each takes one press.
4. **Mark goal as done** and **Delete** ask you first.

![Goals in Ruby Controls: the list of goals with the New goal button, and one goal opened to show its steps, its progress log and the buttons to mark it done or delete it](images/controls-goals.png)

A routine is something Ruby does for you on a schedule. Its results appear on this page; routines send no messages. To
set one up:

1. In **Routines**, under **Add a routine**, pick one and select **Set up**.
2. Choose a time and how often it repeats.
3. Select **See what will happen** and read what Ruby says.
4. Select **Turn it on**. Nothing starts before that.

Use the switch beside a routine to pause it or turn it back on. **Edit** and **Remove** ask you first.

![Routines in Ruby Controls: your routines, each with an on/off switch, its schedule and latest result, and the list of routines you can add](images/controls-routines.png)

**Prep work** is where Ruby gets things ready before a deadline, such as a meeting packet or a checklist. It stays
off until it has been [set up](MISSIONS.md) on the computer that runs Ruby. Every change there asks you first.

### Tell Ruby what to bring up

1. Open **Style** and find **What Ruby should bring up**.
2. Under **Tell me about**, type a topic and select **Add**. Do the same under **Never tell me about**.
3. Use **Anything else Ruby should know** for anything longer, in your own words.
4. Select **Save these notes**, then **Yes, save these notes**.

The line under the box says whether Ruby is using your notes. If your notes were written somewhere else, you may see
one plain text box instead of the lists. It works the same way. These notes guide what Ruby says. They do not change
what Ruby is allowed to do. Style also holds the tone and the check-in wording; see
[Choose tone and detail](#choose-tone-and-detail).

![Style in Ruby Controls: the tone cards with example messages, the check-in wording cards, the follow-through switches, and What Ruby should bring up](images/controls-style.png)

### Check that everything is working, and choose connections

**Before you save:** Choosing a task source or model here stops the morning brief and other Daily Rhythm messages, day planning (Day Driver), Max support and the overnight dream in this preview. Keep your current setup if you rely on those features.

1. Open **Setup**. **Is everything working?** has one line each for Ruby's thinking, reading your inbox and checking in
   on schedule. Each line says Working, Problem, Not set up or Not known.
2. If something needs a look, **For you** on Home says so, and a number can appear on the **Setup** tab.
3. Under **Connections**, each row is one thing Ruby can use: **To-do list**, **Ruby's thinking**, **Where Ruby texts
   you** and **Alert when a suggestion is waiting**.
4. To choose one, select **Change** and pick from what you have already connected in Hermes. Select **Review choice**,
   read what Ruby says, then **Confirm**.
5. To [disconnect a source](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections), select **Change**, then **Disconnect**, then **Confirm**.

Every connection is optional, and Ruby works with any of them left empty. A row lists only what your own Hermes
offers, so no particular to-do app, AI model or chat app is needed. **Where Ruby texts you** has no options in this build. [Connect your phone separately](#connect-your-phone). Ruby never asks for a password here. [More about connections](PROVIDERS.md).

![Setup in Ruby Controls: the Is everything working? card with a status word on each line, the Connections card with one row per connection, the Almanac card, and the Explore fictional practice button](images/controls-setup.png)

Screenshots show the plugin in an isolated demo with fictional data.

## Day suggestions and web lookups

From **Active** up, Ruby may end a message with a concrete suggestion you can accept with one reply. This is a
preview. Its tests are offline: they use only fictional data, a scripted model and fake services, never a live
model, live delivery, real Todoist writes or the real search and page services. Apart from the tests, this release
has been installed and run in one maintainer's `ruby` profile on macOS, where messages Ruby delivered over iMessage
were observed. Web lookups and the `ruby-prep` worker were not turned on there, and it has not been installed on any
other platform.

### Day suggestions

A day suggestion offers a new due day for one Todoist task, for example:

> Suggested day: Mon Nov 30. Reply go and I'll move 1 Todoist task to Mon Nov 30 (undo within 24 h).

- **Needs Todoist changes at `ask`.** Ruby suggests days only while the action level of `todoist.reschedule` is
  `ask`, or `act`, which this build treats as `ask` for anything Ruby's model proposes, so a suggestion never changes
  Todoist without your reply. The level starts at `practice`, and at `practice` no day suggestions appear at all.
  Check it with `"$HERMES_PY" core/rubyctl.py level`; raising it is `rubyctl.py level set todoist.reschedule ask`,
  one step at a time. Ruby refuses until `level` shows the step as `ELIGIBLE` (at least 14 days at `practice`, 15
  proposals you labelled, 70 % of them useful and no Hands violations), unless you add `--override`, which is
  recorded as your decision. The change itself is made by the optional `ruby-hands` executor, which needs its own
  setup.
- **Which tasks.** One date-only, non-recurring task in a personal or business lane. A task with no due date can get
  a suggestion too. Ruby needs to know whether the task has a deadline: a suggestion never moves past a deadline, and
  a task whose deadline Ruby can't read gets none. Never a WORK, local-only or pointer-only item.
- **Which days.** Code picks the days, not the model: tomorrow, then later days up to the deadline on which nothing
  Ruby can see is dated, at most 3 days within the next 7. Ruby has no information about how busy a later day is, so
  a suggestion never says a day is lighter or better.
- **Accepting.** Reply `go` (or `do it`) to that exact message within 24 hours. Ruby then makes one Todoist due-date
  change request, for the day only, never a time. A second reply does nothing more.
- **Too late or changed.** If the suggested day has already passed, or a later check saw the task change, nothing is
  changed and Ruby replies once, for example "Not done: that day has already passed, so nothing in Todoist changed."
- In practice mode suggestions are stored, not sent, so there is nothing to accept.

### Web lookups for events (optional `ruby-prep` profile)

If an item's title (for an email, its subject) names a public event or performer and a city, Ruby may offer to look
up its dates:

> Look up event dates on the web? Exactly these words go to a search service: "Velvet Meridian" "Riverton". Reply
> "go" to this message to send them.

**What you read is what is sent.** The two quoted parts are the only thing that leaves your computer for the search,
as the query `"Velvet Meridian" "Riverton"`. Both must be copied from the item's own title, or, for a personal or
business email, from its subject; the city may also be your own lookup city (below). Nothing is sent unless you
reply `go` to that message within 24 hours. The answer comes back as one message, for example:

> From the web, not verified: "Velvet Meridian" in Riverton: 2027-05-14, Lantern Hall. Source: events.invalid

**An email's subject is written by whoever sent it.** So anyone who can email you can choose the words such an
offer would use. Ruby shows you those exact words, sends nothing until you reply `go`, never uses work mail, refuses
a subject with a recognised health word, and shows the answer only as fixed fields (dates, venue, source) labelled
"From the web, not verified". Treat a lookup offer for an email from someone you don't know with care.

- **When.** Only at Active, Close or Max, only while day suggestions are on (Todoist changes at `ask`), and only once
  the `ruby-prep` profile is installed.
- **Never for** WORK, local-only or pointer-only items, or anything that looks health-related: an item whose
  category is `health`; an item with a `health` question, goal or learned fact linked to it (a question or answer
  about that item); or any of about 60 listed words anywhere in the item, such as "clinic", "doctor", "Dr",
  "dentist", "therapy", "hospital", "pharmacy", "appointment", "fertility", "IVF" or "support group". Ruby checks
  again when you reply `go`. The list also blocks ordinary uses of those words, such as a band called "Therapy
  Lanterns". A word list cannot catch every health topic: a health item without any listed word is not caught, so
  read the quoted words before you reply. A health fact Ruby knows about you in general does not block lookups for
  unrelated items; only word matches and records linked to the item do.
- **Limits.** At most 3 lookups a day. A lookup that gets no answer within 2 hours ends with "did not complete". The
  worker reads at most 3 pages, 8000 characters each, within 60 seconds.
- **Dates are not checked for you.** Code checks that the date is a real date and that the city matches, but it
  does not refuse a past or cancelled event; treat the answer as a lead and check the source site.
- The web search and page-text providers you chose for the `ruby-prep` profile in Hermes receive the words and page
  addresses. See [SECURITY.md](../SECURITY.md#network-access) for exactly what goes where.

#### Set your lookup city

To let Ruby use one city that is not in the item's title, create `~/.hermes/profiles/ruby/workspace/prep_lookup.json`
(Ruby's data directory) yourself:

```json
{"schema": "ruby-prep-lookup/v1", "city": "Riverton"}
```

It must have exactly these two keys and be a plain file (not a link) of at most 1 KB, and the city must be 2-32
characters of letters, digits, spaces and `' ’ & . -`. Otherwise Ruby ignores it. Ruby's own model sees this city.
Delete the file to stop using it. Nothing else writes this file.

#### Connect a web search provider

The prep worker has no search service of its own. It calls Hermes' own web tools with the providers chosen for the
`ruby-prep` profile:

| Setting in `~/.hermes/profiles/ruby-prep/config.yaml` | Used for |
| --- | --- |
| `web.search_backend`, else `web.backend` | The web search |
| `web.extract_backend`, else `web.backend` | Reading the text of each result page |
| `web.use_gateway: true` | Hermes' managed tool gateway, when neither of the above is set |
| `web.keyless_rescue`, `web.keyless_fallback` | Set both to `false` to stop Hermes retrying a failed call on its free keyless providers |

Set them with `hermes -p ruby-prep tools` (interactive), or one by one with
`hermes -p ruby-prep config set web.search_backend <provider>` and the same for the other keys. `tools` asks for
any key the provider needs and keeps it in that profile.
Hermes' automatic choice and its free keyless tier don't count: with no provider named, the worker sends nothing and
the lookup ends with "did not complete". `"$HERMES_PY" core/prepctl.py verify` says whether both are set, without
printing names or keys. It doesn't test that they work.

#### Install the prep profile (paused)

From the repository root:

```sh
"$HERMES_PY" core/prepctl.py install --dry-run
"$HERMES_PY" core/prepctl.py install
```

This creates the `ruby-prep` profile with a no-agent config (`toolsets: []`, no model, no MCP) if it has none yet,
copies the worker files, creates its queue folders (mode 0700) and adds one job, `[ruby-prep] Poll` (every minute
from 08:00 to 22:59), **paused**. Then, yourself:

1. Pick the web providers with Hermes' own setup for that profile: run `hermes -p ruby-prep tools` and choose a web
   search provider and a page-text provider. Hermes stores the choice in the profile's `config.yaml`
   (`web.search_backend` and `web.extract_backend`, or `web.backend` for both) and asks for any key the provider
   needs. The `web:` section is yours: `prepctl.py install` keeps an existing `config.yaml`, `upgrade` never touches
   it, and `prepctl.py` never reads or prints a key. Ruby has no provider of its own; with none chosen, every lookup
   ends with "did not complete". To keep Hermes from retrying a failed call on its keyless free-tier providers, set
   `web.keyless_rescue` and `web.keyless_fallback` to `false` in that profile. `tools` is interactive; without a
   terminal menu, set the same keys with Hermes' `config set`:

   ```sh
   hermes -p ruby-prep config set web.search_backend <provider>
   hermes -p ruby-prep config set web.extract_backend <provider>
   hermes -p ruby-prep config set web.keyless_rescue false
   hermes -p ruby-prep config set web.keyless_fallback false
   ```

   A provider that needs a key still needs it in that profile; `config set` doesn't ask for one.
2. Write `~/.hermes/profiles/ruby-prep/workspace/prep.json`. `grant_source` is required and lists the chat and user
   ids whose `go` replies count, as in the `ruby-hands` setup; `model` points at your local model on a loopback
   address. Without a valid file the worker does nothing.

   ```json
   {"grant_source": {"chat_id": "123456789", "user_ids": ["123456789"]},
    "model": {"base_url": "http://127.0.0.1:8080", "model": "<model id>", "client": "llama.cpp"}}
   ```

   `client` is `llama.cpp` (the model is asked to think) or `openai-local` (no thinking).
   This file is not the older `config/prep.example.json`, which belongs to a different, earlier feature.
3. Run `"$HERMES_PY" core/prepctl.py verify`. It checks the files, the job (no-agent, no toolsets) and the queue, and
   says whether a web search provider and a page-text provider are configured for the profile, without printing any
   name or key; if one is missing it fails and tells you to run `hermes -p ruby-prep tools`. It does not check
   `prep.json`, or that the chosen providers work.
4. When you are ready, resume the job: `HERMES_HOME=~/.hermes/profiles/ruby-prep hermes cron resume <job id>`.
   `install` prints this line with the job id; `HERMES_HOME=~/.hermes/profiles/ruby-prep hermes cron list --all`
   lists it too. (`install --activate` creates it active instead.)

Ruby offers lookups only while the worker is actually polling: the worker leaves a small heartbeat on each poll, and
Ruby needs one from the last 10 minutes. While the job is paused, or its `prep.json` is missing or names no model,
Ruby offers no lookups. If you reply `go` to an older offer after the worker stopped, you get "Not sent: the lookup
could not be started."

No Ruby command reports the heartbeat yet. To see whether the worker is polling, check the job and the heartbeat file:

```sh
HERMES_HOME=~/.hermes/profiles/ruby-prep hermes cron list --all
cat ~/.hermes/profiles/ruby-prep/workspace/queue/worker-heartbeat
```

The file holds the time of the last poll in UTC. If it is missing or more than 10 minutes old, Ruby offers no
lookups: the job is paused or outside its 08:00 to 22:59 schedule, or its `prep.json` is missing or names no model.

#### Remove the prep profile

```sh
"$HERMES_PY" core/prepctl.py uninstall --dry-run
"$HERMES_PY" core/prepctl.py uninstall
```

This removes the job, the installed files and the config `prepctl.py` wrote (if you changed it, for example with
your `web:` section, a copy is kept in the archive under `modified-files/`), and moves the rest of the prep workspace
(queue, manifest, `prep.json`, logs) to `~/.hermes/profiles/ruby-prep/prep-archive/removed-<time>/`. From Ruby's next
check on, no lookups are offered; a lookup still open ends with "did not complete". It leaves the profile's `.env`:
delete any provider key there yourself. Ruby keeps its own record of past lookups in its store, and your `prep_lookup.json` stays
until you delete it. The `ruby-prep` profile itself also stays: Hermes still lists it, with the files Hermes keeps in
every profile (such as `SOUL.md`, `cron/`, `logs/` and `backups/`). Remove the profile with Hermes if you want it gone.

## Use your own Hermes profile names

Ruby can read the conversations and memory notes of up to four of your Hermes profiles, and ask them one short
look-up question. It knows them by role: your main profile (`default`), a `business` profile, a `work` profile and a
`work-email` profile. If your profiles have other names, tell Ruby which one fills which role. Add `profile_names` to
`~/.hermes/profiles/ruby/workspace/scan.json`. In this fictional example the profiles are called `acme`, `dayjob` and
`dayjob-mail`:

```json
"profile_names": {"business": "acme", "work": "dayjob", "work-email": "dayjob-mail"}
```

- List only the roles you need. A role you leave out keeps its built-in name. Without `profile_names` nothing changes.
- The role decides how Ruby treats the profile, not the name. Whatever fills `work` or `work-email` is treated as
  work, with every work rule in this guide, and no setting in `scan.json` can give that role the personal or business
  lane. `work-email` is the one Ruby treats as running a local model.
- Each profile is read from its own folder only. Ruby refuses the whole file when a profile folder it would read
  (a mapped role, a built-in role or an extra store) is a symlink, or is the same folder as another one it reads, or
  lies inside it. It also refuses a `path`, `memories_dir` or `memory.mnemosyne` path that points into another
  profile's folder (for any profile but `default`, that includes the Hermes folder outside `profiles/`), or that is
  also, contains or lies inside a path another profile reads. Ruby checks the paths you set, not where your files
  came from: a work note you copy into a personal profile's folder yourself is read as personal.
- Everywhere else in `scan.json` and `asks.json` use the real profile name: under `stores`, under
  `memory.mnemosyne` and in `targets`. Ruby also records the real name, so its history stays valid if you add this
  setting later.
- Ruby refuses the whole file, and scans and asks nothing, when a role is unknown, a name is not a valid profile
  name, two roles name the same profile, a name is `default`, `ruby` or the built-in name of another role, or the
  same profile is also listed under `extra_stores`. `default` always means your main profile.
- A named profile that does not exist yet is skipped, the same as a missing built-in profile.
- Look-up questions still need the separate routing plugin, and it must list the real profile names.

## Change Ruby's time zone

On this branch, **Schedule → When is Ruby on?** has a line under the hours that says which time zone they use. Select
**Change** beside it, choose an IANA zone such as `Europe/London` or `Asia/Kathmandu`, then press **Save** in the bar
at the bottom. Ruby's hours, quiet hours and check-ins then follow that zone. Saving does not move jobs that already
exist. From the repository root, using `HERMES_PY` from the quickstart:

```sh
"$HERMES_PY" core/rubyctl.py reschedule --dry-run
"$HERMES_PY" core/rubyctl.py reschedule
"$HERMES_PY" core/rubyctl.py verify
```

`--dry-run` lists every job and routine that would move and changes nothing. Until you reschedule, reminders and
overnight jobs can miss their window. Ruby accepts only zone names that the
computer's time zone database lists. If a zone is refused, choose its current `Area/City` name instead of an old alias
such as `US/Eastern`. The Hermes model's daily limits still count UTC days. Beta 5 accepts only `America/New_York`.

**Routines** (**Goals & routines**) move with `reschedule`, not when you save. A 9:00 routine stays a 9:00 routine, in
the new zone. Its latest result, approval and paused state are kept, and a run that already passed is not made up. A
routine you create after saving a zone uses that zone at once; **See what will happen** names it. The routine cards
don't show a zone. `verify` lists routines that are still on an earlier zone. If `reschedule` is interrupted while it
moves a routine, no routine runs or can be changed until you run it again. A routine whose job was changed outside Ruby
is named and left alone. Upgrade the installed Ruby first: `reschedule` leaves routines alone while its version differs
from your copy.

**The day you change zones.** A date keeps what was recorded under it:

- Nothing that Ruby does once a day runs twice for the same date. If you fly west and a date comes round again, its
  brief, digest, overnight dream, routines and checks that already ran are not repeated.
- Daily limits don't start over because the date moved. What Ruby sent since midnight in the new zone, or already sent
  under today's date, counts for today. Trying a zone further east and changing back the same day can use up part of the
  next day's limits. One exception: the number of Missions per day is counted from midnight in the
  new zone only, so it can start over when you fly west.
- If the change jumps over a date or a time, Ruby doesn't make up for it afterwards.

**Clock changes.** If the overnight dream window (`dream.json`) starts or ends at a time that a spring clock change
skips, Ruby uses the first minute after the gap. If an autumn change repeats that time, Ruby uses the first of the two,
and the window doesn't open again.

**Going back to 0.21.1.** That version runs routines only on `America/New_York`. Before you go back, choose
`America/New_York` in Ruby Controls, save, and run `reschedule`. Then install 0.21.1 and choose your zone again. If you
skip this, 0.21.1 keeps your settings and routines but shows the moved routines as off, doesn't run them and fails
`verify`. Removing one there leaves its job behind. Installing the newer version again brings them back.

## Choose tone and detail

Max changes how often Ruby follows up, not how much she says. For frequent but short check-ins, choose **Max** and
**Brief**.

**Tone.** Open **Style**. Under **Tone**, pick a card, then press **Save** in the bar at the bottom. Choose **Default**
and save again to undo. Examples of the same reminder (not fixed scripts):

| Tone | Use it to | Example |
| --- | --- | --- |
| Default | Let Ruby choose the wording | "Your call starts in 10 minutes. Want to review your notes?" |
| Brief | Aim for one short sentence | "Call in 10 minutes." |
| Direct | Lead with the action | "Review your notes now. The call starts in 10 minutes." |
| Gentle | Keep it warm and low-pressure | "You've got 10 minutes before your call if you'd like a moment to prepare." |

**Check-ins.** On the same page, **When Ruby asks “did you do it?”** sets how Ruby asks whether a planned task is done:

- **Adaptive** (default): "How did <task> go? All done?", with a short reply hint only when it helps.
- **Conversational**: the same question, never a reply menu.
- **Quick replies**: the `done · +30 · later · skip` menu every time (plus `tomorrow` once you've accepted the plan).

Pick a card, then press **Save**. Reply done, +30, later or skip in any style; short answers such as
"finished" or "give me another half hour" work too. A plain "yes" never marks a task done; reply done. If Ruby can't
use the saved settings, it falls back to Quick replies. Check-ins change wording only.

**Detail in check-ins and daily briefings.** Open **Style** and find **What Ruby should bring up** (Ruby's Steering
page). Under **Anything else Ruby should know**, add a line such as "Lead with the deadline. Give me just the next
step." or "Tell me why this matters today, then suggest one next step.", select **Save these notes**, then **Yes, save
these notes**. Check that the line under the box says Ruby uses these notes; saving the text alone does not turn
Steering on.

**Detail in chat replies.** Tell Ruby in the conversation, for example "Keep answers to one sentence unless I ask for
more". For a lasting preference, add the wording to the Ruby profile's `SOUL.md` without replacing its existing
instructions, then start a new chat.

Tone and Steering guide the model. They don't change permissions, quiet hours or message limits, and proactive
messages keep their length limits, so ask in chat for a longer explanation.

## New in Beta 3

These features were tested with the offline synthetic suites only; real accounts, real models and live delivery were not
part of those runs. You can try them in a throwaway home with
[Quickstart, Part A, steps 7–9](QUICKSTART.md#part-a-practice-in-a-throwaway-hermes-home). All examples below
use fictional data.

### Deadlines and commitments in the morning brief

Ruby keeps one local list of dated commitments: Todoist and Reminders tasks, calendar events, bills, goal target dates
and milestones, Ruby's own follow-ups, and anything you add yourself with `python -m ruby.planning_commitments add`
(also `--waiting` for something someone owes you). The morning brief adds **Also today** for items that no connected
source already shows, and **This week** for tomorrow through the next seven days:

```
Also today:
• Sign the trip slip — due today
This week:
• Waiting on: Send the signed lease — due Wed Dec 16 (in 2 days)
• School concert — Sat Dec 19 at 6 PM (in 5 days)
```

- The list appears only in the morning brief. The Daily Rhythm ships off and also needs `collectors.json` and a
  model router. Ruby sends no separate deadline messages.
- **This week** shows at most five lines, then "Plus N more this week.". If a source failed, hit its list limit or
  covers less than the week, the list ends with "This week may be incomplete: …".
- A source item is closed only when that source answered in full and the due date falls inside the window it
  covers. If a source hasn't answered successfully for 26 hours, the line ends "(not re-checked since …)".
- Saying the same title again updates that item; a new date counts as a reschedule. You can also mark it `done`,
  `dismiss` it for its current date (`--forever` closes it), or set `quiet` until a time.
- `--protected` stores no title. The brief shows only a fixed pointer, and like any WORK line it makes the whole
  brief iMessage-only.
- A date counts as mentioned only after a confirmed live send. In practice mode, every brief shows it in full again.

### Figures in drafts

Ideas results in Ruby Controls (shown there as **Routines**, such as the morning summary and the bill check) and the
brief's commitment lines are
built as checked drafts. Each figure must come from a source record or be recalculated from one. Anything else must
be labelled as an estimate or shown as missing, with a follow-up. A figure is never guessed: a brief line that
fails this check is left out, and an Ideas result is replaced by "This result was withheld: it would have shown a
figure Ruby couldn't ground (…).":

```
- Example Water: due 2026-11-26, [missing: amount].
- Example Gym (proposed): about $30.00 (estimate: amount on an entry you haven't confirmed).
Listed amounts total $197.40 across 2 bills with an amount.
Follow-up: Add the amount for Example Water in your Bills Register.
```

### Corrections Ruby keeps

If Ruby gets something wrong, you can report one of four fixed corrections on the command line
(`python -m ruby.planning_learn`). Each one becomes a proposed rule. The rule applies only after you approve it with the
digest that `show` prints. Chat replies, reactions, Steering and the model can't approve a rule, and rules can only
make Ruby quieter, shorter or more candid.

| Correction | Rule after approval | Applied |
| --- | --- | --- |
| `too_early --day-type weekday --hour 8` (hours 6–12) | Send nothing unprompted before 8:00 on weekdays | In code |
| `unwanted_source --source weather` | Don't bring up weather items unprompted | In code |
| `too_many --max 3` (1–5) | At most three items | In code for the brief, midday check and wrap-up; as guidance to the model elsewhere |
| `incomplete_unflagged --source mail` | Add "Note: mail could not be fully checked just now, so this may be incomplete." when mail couldn't be fully checked | In code; a check-in that fails validation once the note is added is dropped, never sent without it |

An approved rule starts as `verifying` and becomes `proven` after three separate days that checked it and found it
followed. A rule is `reopened` if the problem happens again. Days in a demo or synthetic workspace don't count.
`retire` stops applying a rule.

### Checked Todoist changes (optional `ruby-hands`)

When the optional executor changes Todoist tasks, it reads each task back after writing. Ruby replies "Applied: …"
only when every planned task reads back as changed. Otherwise the reply is "Not done: I could not confirm the
Todoist change. Please check the task in Todoist."

- An unconfirmed write isn't retried.
- A rollback writes only over the state this request left behind, and is read back again.
- Unsure requests from the last 48 hours get a read-only re-check, repeated only while a task can't be read. The
  result is recorded locally and not sent as a message. Undo is checked the same way.
- No Todoist request or undo is queued from a workspace whose policy isn't `production`, as described in the next
  section.

### Keeping demo data apart (opt-in)

An optional `firewall` block in `collectors.json` marks a workspace as `production`, `demo` or `synthetic`. Without
the block, nothing changes. This fictional demo workspace reads only a declared demo bills file:

```json
{
  "schema": "ruby-collectors/v1",
  "bills": {"path": "/Users/example/ruby-demo/bills.md"},
  "firewall": {"schema": "ruby-firewall/v1", "environment": "demo", "strict": true,
               "sources": {"bills": "demo"}}
}
```

- Only `production` sends messages or writes outside Ruby. In `demo` or `synthetic`, every send is held
  (`firewall:non_production_environment`), day plans run as practice and external dream stages are skipped.
- Sources that read live services or your Mac's own data (Todoist, weather, Apple Mail, Apple Notes, and Calendar,
  Reminders and travel through Almanac) always count as production, so a demo workspace refuses them. File sources
  such as the bills file or an Obsidian vault need a declaration under `sources`.
- `strict` defaults to `true`. In strict mode, a refused or undeclared source invalidates the whole file, so every
  tick records `held|config_invalid`.
- The first tick with a block binds `ruby.db` to that environment. After that, removing the block, changing the
  environment or turning off `strict` holds every tick (`held|firewall_store_<code>`). There is no unbind command:
  put the block back, or start a new workspace.
- `rubyctl.py status` and `rubyctl.py firewall status` show the policy, binding and whether live output is allowed.
  `rubyctl.py firewall provision` (or `install --production`) writes a strict production block for a real install.
  See [Quickstart, Part B, step 3](QUICKSTART.md#part-b-your-real-ruby-profile-still-in-practice-mode).

### Missed checks

Ruby doesn't replay checks it missed while the Mac was asleep or a job didn't run. Instead, the morning brief
includes one line about the last 24 hours. It covers missed checks, failing sources and a model that can't be reached,
for example:

```
Gaps: missed 3 checks 09:00-10:30, back 10:30.
Gaps: mail failing since 09:00; weather no data since 09:00.
```

"Back" is the first check that actually ran afterwards. Ruby looks back at most seven days, and the first run only
starts the record.

That line needs a later check to run. To hear about it while checks are stopped, turn on the check monitor.

### Get an alert when checks stop

The check monitor is optional and off by default. Your computer's own scheduler starts it every 10 minutes, so it
works while Hermes' scheduler is down, and it uses no model. When Ruby's checks have stopped, it sends one fixed message
to the Hermes home channel you choose:

> Ruby's scheduled checks have stopped running. Until they start again, silence doesn't mean that nothing needs you.
> Check that Hermes is running on Ruby's computer.

Turn it on with the platform's name, then send yourself a test:

```
"$HERMES_PY" core/rubyctl.py monitor enable --to telegram
"$HERMES_PY" core/rubyctl.py monitor test
"$HERMES_PY" core/rubyctl.py monitor status
"$HERMES_PY" core/rubyctl.py monitor disable
```

The home channel must be set up for the `ruby` profile. The message goes out through `hermes send`, which works without a
running gateway on platforms such as Telegram, Discord, Slack and Signal. A platform that needs the gateway can't
deliver the alert while the gateway is down. The monitor's channel is its own choice: disconnecting Ruby's messages
doesn't turn the monitor off.

- **When it alerts.** After one whole check interval plus one more half-hour check is missed: about 40 minutes after the
  first missed check with 30-minute checks, and longer if you chose slower checks. After the computer wakes or
  restarts, or you save Ruby's settings, Ruby gets the same time to come back first.
- **When it stays quiet.** Outside Ruby's hours, in quiet windows, while Ruby is paused or stopped, and in practice mode.
  An outage that begins late in the evening is reported the next time Ruby should be active, if it is still going on.
- **Once per outage.** The next finished check ends the outage. If Hermes can't confirm that the alert went out, it is
  not sent again; `monitor status` shows `unconfirmed`.
- **macOS and Linux.** `enable` adds a LaunchAgent on macOS or a systemd user timer on Linux. On Linux, user timers stop
  when you log out unless you run `loginctl enable-linger`.
- **Windows, containers and other schedulers.** `enable` prints a command instead. Have Task Scheduler, cron or your
  container host run it every 10 minutes. Add `--own-scheduler` to get the command on macOS or Linux too.

**What it can't detect:**

- The computer being off, asleep or offline. A monitor on the same computer can't report that. For that you need a
  check from another device.
- Checks that run but fail, for example because the model or a source can't be reached. The model notice and the
  `Gaps:` line cover those.
- Anything while Ruby's settings or database can't be read. It stays quiet rather than guess,
  and `monitor status` says `CAN'T CHECK`.
- Its own failure. `monitor status` says `NOT RUNNING` when it hasn't run recently.

After you save a new time zone, run [`rubyctl reschedule`](#change-rubys-time-zone). Until then Ruby's jobs keep the old
zone, and the monitor can alert too early.

If you pause Ruby's job with `hermes cron pause`, the monitor treats that as an outage. Pause Ruby itself instead, or turn
the monitor off. Turn it off before you go back to a Ruby version that doesn't have it. `uninstall` turns
it off; if you scheduled the command yourself, remove that entry yourself.

### Find bills you've already opened

Off by default, Apple Mail on a Mac only. Normally Ruby sees inbox mail from the last 24 hours that is unread or
flagged. The wider search also looks for bills, renewals and deadlines you have already opened, or that were filed in
another folder. To turn it on, add `wider` to the `mail` section of `collectors.json`:

```json
"mail": {"wider": {"enabled": true}}
```

Keep the settings already in your `mail` section. Set `enabled` to `false`, or remove `wider`, to turn it off.

| Setting | Default | What it does |
|---|---|---|
| `days` | 30 | How far back to look, 1 to 90 days, read or unread |
| `limit` | 15 | Most emails to consider at a time per privacy category (personal, business, work), 1 to 50 |
| `skip_folders` | none | Folder names never to search |
| `spam_folders` | none | Extra folder names to treat as spam |

- **Folders:** every folder except Sent, Drafts, Outbox and Trash, in every account not set to `ignore`.
- **Spam is only a number.** Ruby may say that two messages in spam look like bills. She never says who sent them or
  what they say, and her model gets only the count. Common spam folder names are recognised in several languages, but not
  every name. **Before you turn this on, run the command below with `--preview`** and look for your spam folder under “Counted only”. If
  it isn't there, add it to `spam_folders`.
- **Nothing found is presented as genuine.** The message about an email Ruby found is a fixed wording, not her model's.
  It says the sender isn't verified and the bill may already be handled. Her model learns that a possible bill came in
  and when, not its subject, sender or folder. If you then chat with Ruby, the message she sent is part of that chat, as
  with any of her messages. Mail with a failed sender check is normally only counted, like spam. A convincing
  fake can still pass that check.
- **Links are disarmed.** Web addresses and phone numbers are removed from the quoted subject, and the sender is shown
  like `citypower[.]example`, so your phone doesn't turn it into a link.
- **Each email is raised once,** and at most three a day. A text about one never uses up the day's last
  text if your limit is two or more. A spam count returns after a week at the earliest, and only if it has grown or a month
  has passed.
- **Read-only.** Nothing is marked, moved or changed.
- **Work mail needs iMessage and a local model.** Ruby sends anything about work only by iMessage, and her checks and
  briefs never show it to a cloud model. Without both, or if you set Telegram as the fallback for iMessage, bills found in work mail, or in an account you haven't given a category, are not raised. If Ruby delivers to
  Hermes inbox notifications, only bills in personal mail are.

To see which folders are checked, counted or not checked, run this from Ruby's folder with her profile set. Add
`--preview` to see how it would be with the search on, without turning it on:

```bash
python -m ruby.mail_scope
```

On a day with nothing to report, the morning brief also names what was not checked in mail.

Limits: Ruby looks at the subject line only and knows English terms, so a bill titled “Hello from Example Energy” is
missed, and some other mail may be taken for a bill. In a test on 52 made-up bill subjects written without seeing her
rules, she found 32, and she wrongly flagged 17 of 52 other emails. Treat this as an extra net, not a full check. In a message
about something else, her model could still refer loosely to “a bill email”; it doesn't know which one. She can't tell whether a bill was paid. The sender check is skipped
if you turned mail bodies off or Mail hasn't stored the message on your Mac.

## Safe by default

- `rubyctl.py install` writes mode `shadow` (practice): offers and briefs are prepared and stored, never sent. The
  evening shadow digest (a review of what Ruby would have sent) is still posted in practice mode to a Telegram chat
  you configured yourself, so leave Telegram unconfigured while you explore.
- Every Ruby job is created paused in the `ruby` profile's own cron store. Nothing runs until you resume a job.
- The installer configures no model, chat or source; each needs its own config file in Ruby's data directory
  (`core/config/*.example.json` lists the keys) or, on this branch, an explicit choice. The default model client refuses
  public and DNS hosts other than `localhost`, and the opt-in OpenAI-compatible client accepts only `127.0.0.1`. A
  Hermes model route is never chosen for you, and there is no automatic fallback to another model or a cloud service.
- Ruby's validator drops any line that claims Ruby did something itself ("I booked ..."), looks like a credential,
  names a street address, or breaks the lane rules. The [demo](../demo/README.md) shows one such line being dropped.
- Lanes: every item is `personal`, `business`, `work` or `ruby`. `work` (shown as WORK) is the strictest: its text is
  never written to another lane's stores, unmapped notes fall into it, and a message built from any WORK record goes
  out over iMessage only; without an iMessage binding it is held, never sent over Telegram or as an inbox notification.
  WORK content is also never sent to a Hermes model route.
- Going live is a separate, explicit step (`rubyctl.py mode pilot`, or `install --live`), with low caps at the start
  and automatic fallback to practice mode on safety violations. Details: [core/README.md](../core/README.md).

## Not covered by this beta's tests

- Live delivery over Telegram, and iMessage delivery (needs a separate platform plugin, not in this repository).
- Traditional source collectors (Calendar, Reminders, Apple Notes, Obsidian, mail, Todoist, weather, travel time); they are
  exercised only with synthetic fixtures. Calendar, Reminders and part of travel time use a separate macOS helper app.
- Scanning other assistant profiles you configure in `scan.json`, and look-up-only questions to them (`asks.json`),
  which also need a separate routing plugin.
- The optional executor profile `ruby-hands` (`core/handsctl.py`), and Ruby Controls inside a running Hermes desktop
  app.
- The [new features in Beta 3](#new-in-beta-3) with real sources, a real model, live
  delivery or real Todoist writes; they were run only on synthetic fixtures.
- Beta 6 features with a live Hermes Kanban board, a live model provider through Hermes, a real
  OpenAI-compatible server, a live gateway for inbox notifications, or the real Almanac app.
- [Day suggestions and web lookups](#day-suggestions-and-web-lookups) with a live model, live delivery or real
  Todoist writes; the `ruby-prep` worker (`core/prepctl.py`) with any real web provider configured in Hermes, a real
  local model or a live install. The tests use a scripted model and fakes in place of Hermes' web tools only; no real
  provider was called.
- The level rules, day suggestions, web lookups and profile names on Linux or Windows. They were tested on macOS
  only. On Windows, the prep worker's heartbeat needs Python 3.13 or newer.
- Whether the level rules make Ruby more useful. An evaluation with a real local model on fictional cases did not meet
  its own pass rule: at Max the model often sent a message where the case expected silence. A rerun with the hourly
  spacing in place gave the same result.
- The **Explore fictional practice** button in Setup outside a synthetic test root. On a normal install it says
  "Fictional practice is not available here."
- The host relay with a real parent assistant or chat platform.

## Optional connections and limitations

- **Hosted connectors (experimental).** [Optional setup](CONNECTORS.md) for Gmail,
  Google Calendar and read-only Todoist through Hermes. No Google Contacts or separate sign-in in Ruby.
  The default mail reader still uses the Apple Mail index.
- **Proactive Google brief (Beta 4, off by default).** An [opt-in brief](CONNECTORS.md#google-proactive-brief-beta-4-opt-in-off-by-default)
  of Gmail and primary-calendar counts in fixed sentences, shown only in your own private terminal. Installing
  Ruby does not enable it; you create `google_brief.json` yourself. It never sends, drafts or changes anything,
  and separate read-only checks used connected Google demo accounts to verify the combined brief. macOS and Linux only; on Windows it refuses and reads nothing.
- **Ollama, LM Studio and other OpenAI-compatible model servers.** Ruby's default model client expects a llama.cpp
  router (`GET /models`, `GET /slots`, `POST /v1/chat/completions`) and reports other servers `offline`. On this branch,
  the opt-in [OpenAI-compatible client](LOCAL-INFERENCE.md) talks to a server at `http://127.0.0.1:<port>`, but
  the overnight dream does no model work with it unless you [allow it](LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server). Without any model Ruby still
  runs in practice mode and records no-model ticks.
- **Apple Calendar, Reminders and Apple Maps travel times.** These need the separate [Almanac Mac app](https://github.com/AtlasOmnia/almanac#build-and-try-it),
  not distributed with Ruby. On this branch, choose each on the [Almanac card in Controls → Setup](PROVIDERS.md#almanac-on-macos).
  Detection only looks for the app; it doesn't open it or check access. Without it, omit `reminders` and `travel`,
  and omit `calendar` unless using the Google Calendar connector. An unavailable configured calendar skips the tick.
  Windows and Linux don't need Almanac.

## Repository layout

```
core/        Ruby itself: the `ruby` Python package, rubyctl.py (install / status / modes / recovery),
             cron entry scripts, the ruby_feedback Hermes plugin, the opt-in ruby_model plugin, example configs, tests
controls/    Ruby Controls: an optional Hermes desktop plugin (control board + authenticated backend)
demo/        An offline, synthetic morning-brief demo (sends nothing)
docs/        QUICKSTART.md, RECOVERY.md, WINDOWS.md, LINUX.md, MISSIONS.md, CONNECTORS.md, provider and preview guides
             (PROVIDERS.md, CONTEXT.md, HERMES-MODEL.md, LOCAL-INFERENCE.md and design notes) and the screenshots above
```

Component documentation: [core/README.md](../core/README.md) and [controls/README.md](../controls/README.md).

## License, security and contributing

Ruby for Hermes is released under the [MIT License](../LICENSE). Hermes and other software Ruby works with keep their own
licenses. One test-only file, `core/tests/fixtures/calendar_executor/protocol.py`, is a copy from a separate project
whose upstream license is still being confirmed; see [its README](../core/tests/fixtures/calendar_executor/README.md).

Please report vulnerabilities privately; see [SECURITY.md](../SECURITY.md). For development setup, the offline test
commands and the rules for test data, see [CONTRIBUTING.md](../CONTRIBUTING.md).
