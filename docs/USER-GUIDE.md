# Ruby for Hermes: detailed user guide

[Back to the overview](../README.md) · [Connection choices](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections)

Ruby is a local-first, proactive assistant that runs as its own Hermes profile (`ruby`). It helps you plan
your day and follow through. On a schedule, deterministic code gathers a small snapshot of your day (tasks, calendar,
bills and other sources you choose to connect). Your chosen model helps decide whether to check in. Ruby applies
quiet hours, privacy and delivery rules before sending a message.

A fresh install is **practice mode** with every scheduled job paused: Ruby prepares messages and stores them instead of
sending them. Choosing Max does not turn on live messages.

**Beta 10.5 source preview.** Start with the [community updates](#beta-105-community-updates). [Try the follow-through demos](../README.md#try-follow-through-in-beta-102) to see grouped checks and simulated delivery recovery. The [offline action simulator](../README.md#try-the-beta-9-simulator) runs from source, not from your installed Ruby profile. This guide also covers features from Betas 6 through 8.
For the earlier tagged prerelease, see [Beta 5](https://github.com/AtlasOmnia/ruby-for-hermes/releases/tag/v0.1.0-beta.5).
Platforms: macOS beta, [Linux and Docker](LINUX.md), and native Windows
practice preview. See [CHANGELOG.md](../CHANGELOG.md). License: [MIT](../LICENSE).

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
    such as LM Studio, Ollama or vLLM. It can't prove the server is idle, so regular check-ins, the overnight dream
    and scan recovery do no model work with it;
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
  `rubyctl.py context`. They stay on this computer, carry no permissions, and conversation summaries don't feed
  prompts or messages. Back up the **whole** `context/` folder, including `.tombstone-key`.
  [Local context](CONTEXT.md)

**Known limits with provider choices.** While a task, model or messaging choice is saved, Daily Rhythm (including the morning
brief), Day Driver and Max support don't run, and a model or task choice also holds the overnight dream. Day plans and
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
- This branch includes [Beta 10.5 community updates](#beta-105-community-updates), [Beta 10.4 TickTick support](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Beta-10.4-Preview), [Beta 10.3 integrations and feedback](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Beta-10.3-Preview), the [Beta 10.2 practice examples](../README.md#try-follow-through-in-beta-102), the [Beta 9 simulator](../core/docs/design/beta9-simulation.md), the [Beta 8 preview](#beta-8-preview), the [Beta 7 preview](#beta-7-preview) and [Beta 6 features](#beta-6-features-on-this-branch). Beta 5 added Missions.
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
  "chat_guid": "iMessage;-;+120****0123",
  "chat_rowid": 42,
  "allowed_sender": "+120****0123",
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

![Home in Ruby Controls: what Ruby is doing now, the Pause Ruby button, the two "right now" choices, today's timeline, and the For you and How it's going cards](images/controls-home.png)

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

These are ceilings, not targets. On Max, Ruby reserves four weekday messages (two on weekends) for your plan and
check-ins. Startup limits can be lower. To see Ruby's own numbers for a level, open **Show the exact numbers**.

![Schedule in Ruby Controls: the five level cards from Quiet to Max, the hours Ruby is on for weekdays and weekends, the list of busier or calmer times, and a picture of the week](images/controls-schedule.png)

You can use Max in three ways:

- **Max all day.** Pick the **Max** card as your everyday level, then **Save**. Ruby stays on Max for all the hours it
  is on.
- **Max only at certain hours.** Keep a calmer everyday level, such as **Balanced**, and add a Max time under
  [Busier or calmer times](#busier-or-calmer-times).
- **Max for a while.** On **Home**, choose **Stay close**. See [Change something just for now](#change-something-just-for-now).

Max changes how often Ruby follows up. It does not turn on live messages, and it never overrides a pause or the hours
you set.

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

![Setup in Ruby Controls: the Is everything working? card with a status word on each line, and the Connections card with one row per connection](images/controls-setup.png)

Screenshots show the plugin in an isolated demo with fictional data.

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

Until you reschedule, reminders and overnight jobs can miss their window. Ruby accepts only zone names that the
computer's time zone database lists. If a zone is refused, choose its current `Area/City` name instead of an old alias
such as `US/Eastern`. The Hermes model's daily limits still count UTC days. Beta 5 accepts only `America/New_York`.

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
  regular check-ins do no model work with it. It was tested with synthetic fixtures only. Without any model Ruby still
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
