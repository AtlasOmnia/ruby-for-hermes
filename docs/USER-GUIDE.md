# Ruby for Hermes: detailed user guide

[Back to the overview](../README.md) · [Spaces](SPACES.md) · [Wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki) · [What changed in each version](../CHANGELOG.md)

Ruby is a proactive assistant that runs on your computer in its own Hermes profile, `ruby`. On a schedule, Ruby's code
gathers a small picture of your day from the sources you connect, such as tasks, calendar and bills. The model you chose
helps decide whether to check in. Ruby then applies your quiet hours, privacy and message limits before anything is sent.

A new install is in **practice mode** with every scheduled job paused: Ruby prepares messages and stores them instead of
sending them. Choosing Max does not turn on live messages.

This guide describes the current version, **Beta 16.1** (Ruby and its feedback plugin 0.26.1, Ruby Controls 0.16.1). Keep
those versions together.

| I want to… | Go to |
| --- | --- |
| Install or update Ruby | [Where can I run Ruby?](#where-can-i-run-ruby) · Set up on [Windows](WINDOWS.md), [Linux](LINUX.md) or [Mac](#set-up-ruby-on-macos) · [Upgrading](#upgrading) |
| Get messages | [Connect your phone](#connect-your-phone) · [Daily messages and the day plan](#daily-messages-and-the-day-plan) |
| Change how Ruby behaves | [Using Ruby Controls](#using-ruby-controls) · [Tone and detail](#choose-tone-and-detail) · [Time zone](#change-rubys-time-zone) · [Lasting corrections](#corrections-ruby-keeps) |
| Keep small trackers or read technology news | [Spaces](SPACES.md) · [Tech News](SPACES.md#tech-news) · [Open Spaces from a chat link](SPACES-MOBILE.md) |
| Choose how much of a chat Ruby keeps in view | [Conversation Memory](#conversation-memory) |
| Connect tasks, a model or alerts | [Connections](#connections) · [What Ruby reads from your chats](#what-ruby-reads-from-your-chats) · [Your own profile names](#use-your-own-hermes-profile-names) |
| Let Ruby do more | [Compare quotes](#compare-quotes) · [Day suggestions](#day-suggestions) · [Web lookups](#web-lookups-for-events-optional-ruby-prep-profile) · [Prep work](#prep-work) · [Bills you've already opened](#find-bills-youve-already-opened) · [Overnight ideas](#review-rubys-overnight-ideas) |
| Fix a problem | [If something looks wrong](#if-something-looks-wrong) · [Alert when checks stop](#get-an-alert-when-checks-stop) · [Recovery](RECOVERY.md) |

## Work messages on private channels

Work messages no longer require iMessage or a Mac. Open **Ruby Controls → Setup → Connections → Full messages and work**.
The card shows where personal messages go and where work messages go. Choose a private destination, press **Use for
personal messages**, check the exact service and destination, then **Confirm**. Work starts off on that destination.
Press **Allow work messages**, read the service/employer warning, then **Confirm** to allow work there. **Turn work
messages off** revokes work permission in one press, even when the service is unavailable. It does not disable the
existing iMessage rule. **Disconnect full messages** holds sending; it never resumes older credentials. To send again,
choose and confirm a currently available destination. Existing setups are unchanged until you choose a new channel.

| Channel | Full text | What is checked / limits |
| --- | --- | --- |
| Ruby's own Telegram bot | Personal and, after confirmation, work | Telegram must report a private chat with the configured user. Existing verified replies still work. |
| Discord through Hermes | Personal and, after confirmation, work | The enabled Hermes home channel must be a DM with exactly one human recipient. One-way: no verified reply/action authority. |
| Matrix through Hermes | Personal and, after confirmation, work | Joined members must be exactly the bot and one user. `m.direct` is not proof. Only unencrypted rooms with Hermes E2EE explicitly off are qualified; encrypted rooms are refused. One-way. |
| Existing iMessage | Unchanged, including local-only items | Needs a Mac and the existing binding. There is no new fallback. |
| Fixed alert | Only the existing generic alert | Not full text. A separate eligible full-text channel can carry daily messages. |

Discord and Matrix use the installed Hermes sender and credentials, not a second bot. A changed account, user,
destination, membership or grant stops work there. When the chosen route is unavailable, Ruby does not use a backup.
Unknown delivery is recorded as unconfirmed and that attempt is never repeated. Matrix's installed encrypted sender
can retry an ambiguous error, so this bridge refuses that path rather than risking a duplicate or sending plaintext.
No Telegram, Discord or Matrix service was contacted for qualification: all channel and Controls tests used invented data.

Without work permission, Ruby leaves work items out before composing and still sends personal items. Local-only stays
limited to iMessage. A morning brief whose remaining items cannot be sent still reports a failed source with the fixed
“couldn't check” line; it contains no model text or hint about excluded items. The separate hosted-model rule is unchanged:
work and local-only items never enter that model, and a slot containing only those items stays quiet.
Interactive day plans and support/follow-ups require verified replies: they stay off on minimum one-way routes and the
card says so. A fixed alert alone still cannot carry those messages. The work setting never permits work-task changes
or work text in a Hermes model request. It does not change any validator, quiet hour, HOLD or spending/message limit.

The terminal uses the same service: `rubyctl.py channels status` prints the exact choices, disclosure and confirmation
codes locally. Use `channels select --choice CODE`, read a fresh `channels status`, then
`channels work-on --choice CODE --confirmation CODE`. `channels work-off` revokes in one step;
`channels disconnect` holds the selected route. Add `--hermes-home DIR` for the Hermes root home.
A saved legacy provider message choice or host relay must be disconnected first. Confirming a new full-text choice
replaces the delivery hold for that exact choice. Older Ruby versions keep the hold, rather than resuming an older
destination after rollback. To return from a held/disconnected selection, explicitly choose and confirm a destination.

## What does Ruby actually say?

Here's the morning brief from the [offline demo](../demo/README.md):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

The scripted model proposed a third line that claimed an action was already done. Ruby rejected it. The demo
stores the brief and sends nothing. You can try it without giving Ruby your calendar or connecting a model.

**What would you change about that brief?**

- Too many interruptions? Start with **Quiet** in [Ruby Controls](#using-ruby-controls). Prefer fewer words? Choose [Brief](#choose-tone-and-detail). You can change either without changing the other.
- Need help preparing for a meeting? Give [prep work](#prep-work) an agenda and a deadline. Review the checklist locally before the meeting.
- Already use Discord with Hermes? You can opt into [the alert](PROVIDERS.md#inbox-notifications-through-hermes) in an eligible home channel. The suggestion stays on the Ruby computer. A reply in Discord can't approve an action.

[Walk through a first day with Ruby](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/A-First-Day-with-Ruby) · [Setup by platform](#where-can-i-run-ruby)

## Where can I run Ruby?

**Choose your host separately from your messaging device.** Ruby runs on one computer, and you can
read its Telegram messages on another: Windows, Android, iPhone, Mac or Linux. You don't need any Apple app for that.

| What you want to do | What you need |
| --- | --- |
| See a sample day without connecting an account | Run the [offline demo](../demo/README.md). On Windows, use [these three commands](#try-ruby-on-windows-11). |
| Change settings in Hermes Desktop | Install [Ruby Controls](../controls/README.md#install--rollback) alongside Ruby. The panel alone doesn't run the assistant. |
| Run Ruby on Linux or Docker | [Follow the Linux guide](LINUX.md). |
| Run Ruby on Windows | [Follow the Windows guide](WINDOWS.md). It's a **practice preview**: the offline demo and simulated Telegram replies have been tested on Windows. Installing, verifying and uninstalling Ruby on Windows have not been tested for Beta 16.1. The Controls page, real accounts and live delivery haven't been checked. |
| Run Ruby on a Mac | [Follow the quickstart](QUICKSTART.md). |
| Use Apple Calendar, Reminders, Notes, Mail or iMessage | Ruby has to run on a Mac. On other computers, use the [other connections](#connections). |
| Receive reminders | Start with Telegram for personal reminders. Work reminders can use an explicitly allowed private channel; local-only still requires iMessage. [The alert](PROVIDERS.md#inbox-notifications-through-hermes) can post one fixed line to a Hermes home channel instead. |

## Try Ruby on Windows 11

Download the [current source](https://github.com/AtlasOmnia/ruby-for-hermes/archive/refs/heads/main.zip). Extract it and open PowerShell in the folder containing `demo` and `core`. With Python 3.14 installed, run:

```powershell
py -3.14 -m venv .ruby-demo
.\.ruby-demo\Scripts\python.exe -m pip install tzdata
.\.ruby-demo\Scripts\python.exe demo\windows_smoke.py
```

Look for **SMOKE OK**. The test prepares a sample morning brief and checks how Ruby handles Telegram replies using fictional data. No Mac, WSL, bot token or Hermes account is needed. Installing `tzdata` requires a download; the test itself runs offline. The `.ruby-demo` folder is ignored by git; delete it when you are done.

[Windows practice setup and limitations](WINDOWS.md) · [Ruby Controls backend](../controls/README.md#native-windows-backend-port-preview)

## Set up Ruby on macOS

You need macOS, a working Hermes install and Python 3.11 or newer. `rubyctl.py` runs under Hermes' own Python (by
default `~/.hermes/hermes-agent/venv/bin/python`) because it uses Hermes' cron store API and its YAML reader (PyYAML or `ruamel.yaml`); set
`HERMES_AGENT_DIR` if Hermes lives somewhere else. The Ruby runtime itself uses the standard library; look-up-only
questions to other profiles also need that YAML reader (see [core/README.md](../core/README.md)). A model, a messaging
channel and your sources are needed only when you go beyond practice; see
[what this beta's tests don't cover](#not-covered-by-this-betas-tests) first.

1. Run the demo (about a second, no Hermes profile needed). It runs Ruby's real check and daily message code on three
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

<a name="levels-suggestions-and-web-lookups"></a>
<a name="update"></a>
<a name="after-updating"></a>
<a name="beta-12-changes"></a>
<a name="beta-1115-changes"></a>
<a name="beta-1114-changes"></a>
<a name="beta-1113-changes"></a>
<a name="beta-1112-changes"></a>
<a name="beta-1111-changes"></a>
<a name="beta-1110-changes"></a>
<a name="beta-112-changes"></a>
<a name="beta-111-fixes"></a>

<a name="beta-13-changes"></a>
<a name="beta-14-changes"></a>
<a name="beta-141-changes"></a>
<a name="beta-16-changes"></a>
## Upgrading

**Beta 16.1:** Update Ruby, its feedback plugin and Controls together. You can ask Ruby for a tracker or start in [Spaces on your Mac](SPACES.md#turn-it-on). Confirming your first tracker starts local storage. This doesn’t reopen a store you disabled.

- **Still separate:** [Tech News](SPACES.md#tech-news) updates and
  [links from chat](SPACES-MOBILE.md). The update doesn't schedule the [news worker](NEWS-WORKER.md).
- **New in Setup:** [Conversation Memory](#conversation-memory). Opening it does not change your chat size.
- **If you mix versions:** Controls 0.16.0 doesn't know the files of Ruby 0.26.1, so parts of it report that the versions
  don't match until you update it too. Spaces stays closed until both match.
- **If you already tried a Spaces preview:** stop the news worker's schedule and copy `workspace/spaces` and
  `workspace/controls` to a private folder first. A chat address file that other accounts can read is now refused.
  [Update steps](SPACES-MOBILE.md#update)
- **Before you go back to an older version:** close Spaces first, because older versions can't do it for you.
  [Steps](SPACES-MOBILE.md#go-back). A conversation size you chose stays in Hermes' settings. To undo it, choose
  **Automatic** in Conversation Memory before you go back, if it is offered.

**Beta 15 to 15.5:** see the [changelog](../CHANGELOG.md) for what each one added. The optional settings are described in the
[wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Opt-In-Autonomy).

**Beta 14.1:** Update Ruby, its feedback plugin and Controls together. Ruby Controls runs only the Ruby files it knows, so with Controls 0.14.0 and Ruby 0.24.1, or the other way round, parts of Ruby Controls report that the versions don't match. Nothing you set up changes and nothing new starts. New: `"context_max_items"` in `judge.json` lets the [context store](CONTEXT.md#item-limit) take more than 500 items; the default stays 500. Before you go back to an older Ruby, remove that line and bring the store down to 500 items. Ruby's store is not changed by the update.

**Beta 14:** Update Ruby, its feedback plugin and Controls together. Nothing you set up changes and nothing new starts. Goal help is new and has three optional parts, each off until you turn it on with `rubyctl.py goals help check on`, `fact on` or `offers on`: the [goal check](#goals-and-routines) when you add or edit a goal, [one fact about a goal](#one-fact-about-a-goal) and [offers of legwork](#offers-of-legwork). The last two also need one line in `dream.json`, shown there; if you later go back to an older Ruby, remove that line first. Goal help needs a local model route. Ruby's store is not changed by the update.

**Beta 13:** Update Ruby, its feedback plugin and Controls together. Existing saved answers are not migrated. New status replies no longer become learned facts. A clear preference can be corrected by replying to the same question within its original window. When INFO logging is enabled, a local check can report whether a linked personal item looks current, stale or unknown. It does not suppress messages, fetch more data or make extra model calls.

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
2. **`ruby-hands`**, if you installed it:

   ```sh
   "$HERMES_PY" core/handsctl.py upgrade --dry-run
   "$HERMES_PY" core/handsctl.py upgrade
   ```

   It also copies the files first and then runs `verify`, here for the `ruby-hands` profile.
3. **Prep worker**, if you installed the optional `ruby-prep` profile. `upgrade` never touches its `config.yaml`, so your web providers stay as they are:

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

Notes for some setups:

- **Coming from Beta 11.15.** Nothing you set up changes, and nothing new starts. New and optional: [compare quotes](#compare-quotes)
  you already have, in Ruby Controls. Update both Ruby and Ruby Controls, or the card isn't shown. It uses the same scheduled job as
  prep work. If `rubyctl.py missions status` says the job is `enabled`, it is ready; otherwise run `rubyctl.py missions enable`.
  That doesn't turn on prep work, but prep work you had already turned on will run too. If you go back to an older version, your
  comparisons are kept but nothing works on them until you update again. [What changed](../CHANGELOG.md).
- **Coming from Beta 11.14.** Nothing you set up changes. A task list you chose no longer turns off the day plan or
  the daily messages. New and optional: [day plans with any task list](#day-plans-with-any-task-list) and today's picks,
  [private channels for full messages and work](#work-messages-on-private-channels), the
  [Ruby calendar](CALENDAR.md) for day-plan blocks, and [speaking through your main assistant](HOST-RELAY.md). Web
  lookups now have their own switch; you keep what you had. [What changed](../CHANGELOG.md).
- **Coming from Beta 11.13.** Nothing you set up changes. If you installed `ruby-hands` but haven't added the
  Todoist token or the grant source yet, its `upgrade` and `verify` now end with `SETUP INCOMPLETE (installed
  correctly)` and the missing steps instead of `VERIFY OK`; that is not a failure. New and optional: the
  [built-in Apple Calendar and Reminders reader](PROVIDERS.md#apple-calendar-and-reminders-without-almanac-mac),
  [notes apps](#connect-a-notes-app), [weather and bills](#weather-and-bills-setup) and
  [conversation choices](#what-ruby-reads-from-your-chats) under **Setup** in Ruby Controls, and the
  [guided iMessage setup](#imessage-mac-guided-setup). [What changed](../CHANGELOG.md).
- **Hermes home through a symbolic link.** Commands that change Ruby's state answer `REFUSED: redirected Hermes home`. Pass
  the real path to `--hermes-home`, for example from `pwd -P`. `hold` and `unhold` always run.
- **A newer Hermes.** `status` and `verify` warn about a Hermes version Ruby hasn't been tested with. If something Ruby needs is
  missing, they block installing, upgrading and rescheduling. See [Hermes compatibility checks](HERMES-COMPATIBILITY.md).
- **Coming from before Beta 11.10 with a Hermes model.** Confirm the model once more: its permission text changed, and
  until you confirm, Ruby makes no check-in or daily-message model request. If you allowed the overnight run, it keeps its
  own permission and keeps running. Ruby now also sends nothing when she recognises a secret in a request
  (`secret_detected`); that needs no extra step. See [What a Hermes model never sees](#what-a-hermes-model-never-sees).
- **Coming from a version before 0.21.2.** Run `rubyctl.py reschedule` so routines follow
  [Ruby's saved time zone](#change-rubys-time-zone). Coming from before Beta 11.7, check whether
  [goals and topics are on](#turn-goals-and-topics-on-or-off).
- **Going back.** Older versions refuse settings they don't know and pause what uses them. Before you go back to 0.24.0
  or older, remove `context_max_items` from `judge.json` and bring the context store down to 500 items
  ([how](CONTEXT.md#item-limit)). Before you go back to 0.21.2 or older,
  remove `english_only` from `judge.json`. For 0.21.1 or older, also remove `read_context` from `judge.json`, and `idle_policy` and
  `connect.source_groups` from `dream.json`, and see [time zones](#change-rubys-time-zone).

To go back to an earlier release, run `upgrade` from the earlier source, as in [RECOVERY.md](RECOVERY.md#6-go-back-to-an-earlier-ruby-version).

### If verify fails after an upgrade

`verify` checks the cron jobs of the whole profile, not only Ruby's. For the `ruby` profile it expects exactly the
jobs that were there when you first installed Ruby, plus Ruby's own: its three jobs, its Ideas routines, the optional
prep work job and its alert job. A job you added to that profile later doesn't fit, even when it is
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

## Connect your phone

These steps were written on a Mac, and Telegram delivery hasn't been tested on Linux. On Linux, install with the
[Linux guide](LINUX.md), then follow them and Quickstart Part B from step 3, using your own `HERMES_PY` and Hermes folder.
In Docker, add `--hermes-home` to each `rubyctl.py` command.
Live messages haven't been checked on Windows yet, so use the [offline preview](#try-ruby-on-windows-11) there.

Finish [Quickstart, Part B](QUICKSTART.md) **through step 3** first. Keep jobs paused while you connect.
**Practice mode is not a mute switch:** the **evening digest** (the `[ruby] Shadow digest` job) can post a summary of proposed reminders to
Telegram even in practice mode. Keep that job paused unless you want the summary. A running chat gateway can also reply.

### Telegram: start with a private chat

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. Use a dedicated
   bot for Ruby. Open the new bot and press **Start**. Keep its token private; don't paste it into a chat or issue.
2. Find your numeric Telegram user ID using the [Hermes Telegram guide](https://hermes-agent.nousresearch.com/docs/user-guide/messaging/telegram).
   For a private one-to-one bot chat, your chat ID is your user ID. Don't use your @username or the bot's ID.
3. On the computer that runs Ruby, edit `~/.hermes/profiles/ruby/.env` locally, **not** the repository or the default Hermes profile.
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
   as a reply to one of Ruby's offers or plans, and answers to a check-in such as `done` or `skip`. They get one fixed
   confirmation and no chat answer ([details](../SECURITY.md#what-ruby-is-designed-to-do)). The exception is a one-word answer to a
   check-in (`done`, `skip`, `later`, `+30`, or `tomorrow` on an accepted plan): Ruby applies it without confirming, and the chat may answer too.
5. **Chat works but no reminders?** That's expected while jobs are paused. Check your model and sources, then
   follow [Quickstart steps 4–5](QUICKSTART.md) to resume only the jobs you want and separately opt into live
   reminders. Max alone never enables delivery. See [how to pause or roll back](RECOVERY.md).

<a name="imessage-separate-mac-integration-required"></a>

### iMessage (Mac): guided setup

Ruby includes the optional `ruby_imsg` plugin. The separate, free `imsg` command reads and sends through Messages on your Mac; Ruby does not install or update it. Sending reminders needs Ruby and `imsg`, not the plugin. Receiving replies and reactions needs the plugin too. Both need a Mac signed in to Messages.

From the repository root, run `"$HERMES_PY" core/rubyctl.py imessage setup`. It checks the Mac and `imsg` version, checks access to the Messages database, lists eligible private chats, and shows the chosen person, handle and chat again. Only typing exactly `yes` allows one fixed test message. A confirmed test saves a private settings file and selects iMessage for Ruby's sends; it does not enable the receiving plugin or resume paused jobs. An uncertain test is never retried automatically. Existing `imsg.json` is never overwritten.

Follow [the complete Mac guide](IMESSAGE.md) for Full Disk Access, Automation permission, enabling replies through Hermes and checking the connection. Groups and SMS are refused. Reply directly to a Ruby message; a reaction is feedback, never permission for an action. Existing hand-installed plugins keep their enabled state and settings on upgrade. A disabled binding does not mute a separately configured Telegram connection. Work messages never fall back to Telegram.

The included tests use invented chats and a fake `imsg` child through the real Hermes loader. Another Mac's permissions and a real message, reply and reaction exchange were not tested.

<a name="morning-brief-and-day-plan-beta-7-preview"></a>

## Daily messages and the day plan

These are separate from Ruby's regular check-ins, and both are **off until you turn them on in a terminal**. Ruby Controls
has no switch for them. They need a working model, a connected source and the running `[ruby] Tick` job, and they don't run
while a [connection that stops them](#connections) is chosen. Run the commands from the repository root, with `HERMES_PY`
set as in the [quickstart](QUICKSTART.md).

### Turn on the daily messages

```sh
"$HERMES_PY" core/rubyctl.py rhythm set-mode live
"$HERMES_PY" core/rubyctl.py rhythm status
```

| Message | Weekdays | Weekends |
| --- | --- | --- |
| Morning brief | 08:00 | 09:00 |
| Midday check: only what is new or changed since the brief | 11:30 | 11:30 |
| Wrap-up: what got done and what is still open | 14:30 | — |

- **Times follow Ruby's time zone, which is New York (`America/New_York`) until you [choose yours](#change-rubys-time-zone).**
- Use `shadow` instead of `live` to prepare them without sending, and `off` to stop. `live` sends only when Ruby itself is
  live (`rubyctl.py mode pilot`).
- They come only during the hours Ruby is on, and Ruby may skip the midday check or wrap-up when there is nothing to say.
- After three thumbs-down in the last five, Ruby stops sending that message. `rubyctl.py rhythm unmute brief` (or `midday`,
  `wrap`) starts it again.
- A model writes the sentences. Ruby compares a day in a line with the item's own due date or event day. If they disagree, it
  sends a fixed reminder built from the item instead, or leaves the line out if it can't. It can miss unusual wording, and it
  doesn't check amounts or times of day, so check those against the original before you act.
- A line should say its point, for example that two payments are due and the account won't cover both. If the model only writes
  something like "Check back after 10 about the two payments", the morning brief and midday check send the item's own title and
  due day instead, or leave the line out if the item has none. Then only the item named in the message counts as mentioned, so a
  later check-in can still bring up the others. A line that gives an amount or two times of day is sent as written. The check
  knows common English phrasings only, so some empty lines still get through, and it can't add a point the model left out.
- If the model names an item Ruby didn't show it, the morning brief leaves out that line and sends the rest, after the same
  checks. If no valid line is left, or the line can't be cleanly separated from the others, Ruby sends nothing and tries again
  at the next check in the brief's window. The midday check and the wrap-up refuse the whole message instead.
- The window is 30 minutes from the message's time, and Ruby checks every 30 minutes, so by default there is no second try. For
  one more, set `"window_min": 60` (30 to 60) in the `rhythm` block of `config.json` in Ruby's data folder.
- With a Hermes model, these messages run only through the [host relay](HOST-RELAY.md), and
  [work and local-only items are left out](#what-a-hermes-model-never-sees). The brief then never calls the day clear and says that
  some items weren't reviewed. If only such items are left, that message stays quiet for the day.

### Turn on the day plan

The day plan proposes times for the tasks in your task list ([any one list that meets the minimum](#day-plans-with-any-task-list)).
A separate Google calendar for Ruby is optional: without one you get the plan and its check-ins, and nothing is put on a
calendar.

```sh
# Optional: use calendarctl's numbered calendar choice; no calendar ID to find (see CALENDAR.md).
"$HERMES_PY" core/rubyctl.py dayplan set-mode live
"$HERMES_PY" core/rubyctl.py dayplan status
```

- **Without a reply,** Ruby still tells you when a planned task starts and asks how it went.
- **Reply `go`** to keep the plan. Without a calendar Ruby says so and adds nothing anywhere. Through your
  [main assistant](HOST-RELAY.md#approving-changes-through-your-assistant-off-by-default) the plan offers calendar
  blocks only when you allowed approvals there and your Ruby calendar profile (`ruby-calendar`) holds the plan's
  calendar; otherwise `go` there adds nothing to a calendar. The optional
  [`ruby-calendar` profile](CALENDAR.md) is included for Google Calendar writes, with separate permission and Controls
  or terminal setup. No calendar ID is needed. Plans from any connected task list can add fixed-title focus blocks;
  the profile holds no task token. Acceptance says requested, not confirmed; a change needs readback, and its result
  rides the next ordinary message instead of an extra one. **Tested with a stand-in for Google, not a real account.**
  Automatic moves without a new reply are off in this profile; later explicit answers can request moves or removals.
  Setup also offers poll on/off, upgrade and uninstall. **Review removal of every Ruby block** includes past blocks
  without the automatic eight-block cap, lists edited or uncertain owned blocks for a second explicit choice, and
  leaves unprovable ownership alone. It offers calendar deletion only after verifying the Ruby-created calendar is
  empty. [Commands, safety rules and cleanup](CALENDAR.md#remove-every-ruby-block-including-old-ones).
- **`tomorrow`** changes the task's date in Todoist only after you accepted the plan, and only with
  [`ruby-hands`](#set-up-ruby-hands-todoist-changes). For Apple Reminders see below; for other lists `tomorrow` only
  takes the task out of today's plan.
- `set-mode shadow` prepares plans without sending them; `off` stops them.

[Morning plans and title privacy](morning-plans.md) explains late replies and where task names may appear. Work task names
stay hidden unless you opt in.

### Day plans with any task list

The day plan, day suggestions and the daily messages work with whichever task list you connected in Ruby Controls:
Todoist, Apple Reminders, TickTick, Hermes Kanban, or a list added later. Choosing TickTick or Kanban no longer turns the
day plan or the daily messages off. Ruby uses one list at a time.

A task list must provide:

| A task list must provide | Why |
| --- | --- |
| Read access to open tasks | Ruby needs something to plan. Read-only is enough |
| A title for each task | So you know what a block is for |
| An ID that stays the same between reads | So Ruby can follow a task through the day |
| A clear difference between "no tasks" and "couldn't read" | So a failed read never looks like a finished list |
| A privacy setting, for the list or for each task | So work and local-only tasks keep their protections |

What else a list provides changes what Ruby can do:

| If the list also provides | Ruby can | Without it |
| --- | --- | --- |
| Due dates | Pick out what's due today, and suggest a better day | You choose today's tasks (below) |
| Priorities | Put important tasks first | Ruby plans without them |
| Its complete set of open tasks, or a finished status | Notice when a task is done | Ruby waits for you to say `done`. A missing task doesn't count as finished, and neither does anything from a read that failed or came back partial |
| A way to change dates | Move the task when you reply `tomorrow` in an accepted plan | `tomorrow` only takes the task out of today's plan, and a suggested day is one you change in the app yourself |

**Choosing today's tasks from a list without due dates** (such as Kanban): open **Ruby Controls → Goals & routines →
Routines → Today's tasks** and tick the ones that belong in today's plan, or use the terminal:

```sh
"$HERMES_PY" core/rubyctl.py dayplan pick              # list the tasks you can pick, today's picks ticked
"$HERMES_PY" core/rubyctl.py dayplan pick REF [REF ...] # today's picks become exactly these
"$HERMES_PY" core/rubyctl.py dayplan pick none          # clear today's picks
```

The list shows the tasks Ruby saw at her last check; nothing is read for it. Picks end with the day. Work tasks are not
listed in Ruby Controls.

**Day suggestions for a list other than Todoist** are off until you turn them on with `rubyctl.py suggestions on`
(`off` turns them off again). Ruby then names a day for a dated task and says she won't change it; you move it in the
app. Todoist's suggestions keep their own rule (reply `go`, with `ruby-hands`).

**Apple Reminders date changes** (Mac): Ruby can move a reminder to tomorrow when you reply `tomorrow` in an accepted
plan. It is off until you allow it, separately from Todoist changes, and connecting Reminders never allows it:

```sh
"$HERMES_PY" core/rubyctl.py hands reminders on      # also: status, off
```

This needs the [`ruby-hands`](#set-up-ruby-hands-todoist-changes) profile, and macOS must already allow it to use
Reminders; Ruby never asks macOS for access on a scheduled run. `on` is refused, naming the folder, while the Hermes
folder or its `profiles` or `state` folder can be changed by other users of this computer; `off` always works, and an
`off` that lands while `ruby-hands` is reading a reminder stops the change. So does a folder that others can change by
then, or an approval that ran out in the meantime (none is started in its last five seconds). Before the change
`ruby-hands` reads the reminder again and stops if it changed since you saw it. It changes only the day: the time, time zone, title, notes and list stay, and
an alarm at the due time stays at that clock time on the new day, also across a daylight-saving change. It does not move
a reminder that repeats or is done, or one whose alarm or start date is on another day, and it refuses a time that
doesn't exist or happens twice on the new day (for example 2:30 on the night clocks go forward). It reads the reminder
back and checks the due date and time zone, start, alarms, title and done; if anything differs it says it could not
confirm the change, never that it was done or that nothing changed. `rubyctl.py hands undo <token>` puts back the exact
earlier date, time, zone and alarm within 24 hours, and refuses if you edited the reminder in between. Ruby's reply to `tomorrow`
says she asked for the change; it never says the date changed. Apple Reminders have no deadline apart from the due date. TickTick and Kanban stay read-only.

**Web lookups** have their own switch: `rubyctl.py lookups on` or `off` (`lookups status` shows it). They don't need
Todoist or `ruby-hands`, only the Active level or higher and the `ruby-prep` profile. If you never chose, Ruby keeps the
earlier rule: lookups are offered only while Todoist changes are at `ask`, so an existing setup keeps what it had and a
new one starts with them off.

Not tested with real services: Apple Reminders changes through EventKit, a real TickTick or Kanban list, and a real
search service. The tests use invented tasks and stand-ins for each app.

<a name="new-in-beta-3"></a>

### Deadlines and commitments in the morning brief

Ruby keeps one local list of dated commitments: Todoist and Reminders tasks, calendar events, bills, goal target dates
and milestones, Ruby's own follow-ups, and anything you [add yourself](QUICKSTART.md#part-a-practice-in-a-throwaway-hermes-home) with
`python -m ruby.planning_commitments add` (`--waiting` for something someone owes you). The morning brief adds **Also today** for items that no connected
source already shows, and **This week** for tomorrow through the next seven days:

```
Also today:
• Sign the trip slip — due today
This week:
• Waiting on: Send the signed lease — due Wed Dec 16 (in 2 days)
• School concert — Sat Dec 19 at 6 PM (in 5 days)
```

- The list appears only in the morning brief. [Turn on the daily messages](#turn-on-the-daily-messages) first. Ruby sends no separate deadline messages.
- **This week** shows at most five lines, then "Plus N more this week.". If a source failed, hit its list limit or
  covers less than the week, the list ends with "This week may be incomplete: …".
- A source item is closed only when that source answered in full and the due date falls inside the window it
  covers. If a source hasn't answered successfully for 26 hours, the line ends "(not re-checked since …)".
- Saying the same title again updates that item; a new date counts as a reschedule. You can also mark it `done`,
  `dismiss` it for its current date (`--forever` closes it), or set `quiet` until a time.
- `--protected` stores no title. The brief shows only a fixed pointer, and like any WORK line it makes the whole
  brief iMessage-only. If you use Telegram, you then get no brief at all.
- A date counts as mentioned only after a confirmed live send. In practice mode, every brief shows it in full again.

<a name="beta-119-changes"></a>

### Deadlines written in a note

Ruby can mention a deadline that is only written in a
short note, or in the title of a task without a due date. For example, a note called "Passport" that says
"Expires 20 May 2027. Get photos taken." lets Ruby say "Your passport expires on 20 May."

Ruby is strict about this, because a wrong deadline is worse than a missing one. Ruby keeps the day only when:

- **The item gives a full date as a deadline,** such as "Reply to the landlord by Friday 12 February" or "Deadline:
  2027-02-12". "By Friday" and "by 12/2" aren't enough, because Ruby can't tell which day you meant. Without a year, Ruby
  takes the date nearest to when you last changed the note, or nearest to today for a task.
- **The rest of the note is simple:** a few short to-dos, such as "Get photos taken". If it has a second date, other
  numbers, a ticked box or longer text, Ruby leaves the day out.
- **Ruby's words match yours, title included.** From a note called "Emma" that says "Passport expires 20 May 2027", Ruby can
  say "Emma's passport expires on 20 May", but not that yours does.

When Ruby leaves the day out, the rest of the message can still be sent. This works for English text only.

### Missed checks

Ruby doesn't replay checks it missed while the computer was asleep or a job didn't run. Instead, the morning brief says so in
plain words when it matters, for example:

> I couldn't check bills. I may have missed updates between checks.

It covers missed checks, sources that failed and items Ruby didn't get to. It gives no times, and the first check only starts the
record. That line needs a later check to run. To hear about it while checks are stopped, turn on the
[check monitor](#get-an-alert-when-checks-stop).

## Using Ruby Controls

Ruby Controls is Ruby's settings page inside the Hermes desktop app. [Install it](../controls/README.md#install--rollback)
alongside Ruby, then open **Ruby Controls** from the Hermes sidebar. The page has five places, listed across the top, and
a sixth, **Spaces**, once you [turn it on](SPACES.md#turn-it-on).

![Home in Ruby Controls: what Ruby is doing now, the Pause Ruby button, the Feedback card, the two "right now" choices, today's timeline, and the For you and How it's going cards](images/controls-home.png)

### Find your way around

| Place | What you do there |
| --- | --- |
| **Home** | See what Ruby is doing now. Pause Ruby. Ask for something different for a while. |
| **Schedule** | Choose your everyday level, the hours Ruby is on, and busier or calmer times. |
| **Goals & routines** | Keep your goals, compare quotes, set up routines, and let Ruby prepare things before a deadline. |
| **Spaces** | Keep [small trackers](SPACES.md) and read [technology news](SPACES.md#tech-news). Shown only when Spaces is on. |
| **Style** | Choose how Ruby words its messages and what it should bring up. |
| **Setup** | Check that everything is working, choose what Ruby connects to, and set the [size of Ruby's chat](#conversation-memory). You rarely need this one. |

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
the hour or time to leave. At the other levels, a quarter of the day is kept for your plan and check-ins. If Ruby goes live on the day you install it, it sends at most two messages that day. To see Ruby's own numbers for a level, open **Show the exact numbers**.

The limits count Ruby's texts together, such as suggestions, questions, the midday check, the wrap-up, day-plan pings,
follow-ups and check-ins. The day's first morning brief, first day plan and first digest come on top. On top of them, at every level the suggestions and questions Ruby decides to send on its own are at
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

<a name="beta-114-changes"></a>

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
- If nothing changes, Ruby considers your items again after three hours, at every level. To have Ruby look sooner, set
  `max_silence_h` in `judge.json` in Ruby's data folder, for example to `1`.
- Once the day's suggestions are used up, Ruby asks its model only about urgent items.
- With the llama.cpp client, Ruby asks the model to think first, which takes longer. Add `"thinking": false` to `judge.json` to
  turn that off.
- When Ruby cannot be sure which level is in force (settings missing or unreadable, closed hours, an Installed or
  custom level, Max flags that disagree), it uses Quiet's rules.
- No level gives Ruby a new permission. Every level shares the same safety rules, and nothing it suggests happens
  until you reply `go` to that message. See [Day suggestions and web lookups](#day-suggestions-and-web-lookups).
- A message held back by the hour between Ruby's own messages is not lost: Ruby considers the item again at a later
  check. Day-plan pings, daily messages, `ruby-hands` reports and replies to you don't count toward the hour.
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

<a name="beta-117-changes"></a>

### Give Ruby a starting point

The first time you open Ruby Controls, Home offers **Give Ruby a starting point**. You can choose your time zone, add one
goal with its first step, one topic Ruby should mention and one topic to leave alone. Leave out anything you like.

1. Select **Get started**, or **Not now** to skip it. Skipping changes nothing in Ruby.
2. Check **Which time zone are you in?** It is filled in with your computer's time zone; change it if Ruby should use another
   one. If Ruby Controls can't read your computer's zone, or Ruby can't use it, the field stays blank and says so.
3. Fill in what else you want and select **See what will be saved**.
4. Read the exact text, then select **Yes, save this**. Nothing is saved before that.

The time zone is asked only when Ruby has never saved settings and you have no goals or notes yet. After that, change it under
**Schedule**. Ruby's hours and check-ins follow the new zone from the next check-in, but the evening digest and overnight
jobs keep New York time until you run `rubyctl.py reschedule`; the confirm screen shows the command. See
[Change Ruby's time zone](#change-rubys-time-zone).

To open it again, go to **Setup** and select **Open** under **First goal and topics**. It only adds: goals and topics you
already have stay as they are. If you wrote your notes in your own layout, it leaves them alone; edit them under **Style**.
Saving gives Ruby no new permissions, starts no jobs, changes no message limits and sends nothing. The Hermes app remembers
on that computer that you skipped the card.

Topics guide what Ruby says; they don't block a subject completely. Ruby uses goals in
day planning and in the **Morning summary** routine, if you have those on.

### Turn goals and topics on or off

A brand-new install starts with goals and the **What Ruby should bring up** notes on. On an older
install they may be off; updating doesn't change that. In a terminal, in the folder of Ruby's checkout:

```
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
"$HERMES_PY" core/rubyctl.py goals on
"$HERMES_PY" core/rubyctl.py notes on
```

On Windows, use `& "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe" core\rubyctl.py goals on`. In
Docker, use the Python and the `--hermes-home` option from the [Linux guide](LINUX.md).

Use `off` to turn either one off again. Your goals and notes are kept. While goals are on, you can also change them with
`rubyctl.py goals`. While notes are on, Ruby's check-ins and daily messages use them. `notes status` shows which it is.

<a name="beta-118-changes"></a>

### Review Ruby's overnight ideas

With overnight ideas on, Ruby looks at the next two days each night for things you may want ready. She keeps
a log for you to review. She prepares nothing, and sends none of these ideas unless you [turn that on](#get-one-overnight-idea-a-day).

1. Open **Goals & routines** and select **Routines**. Home also shows a line when ideas are waiting.
2. Under **Overnight ideas**, read the sentence Ruby could offer and select **Useful** or **Not useful**. One press saves
   it. Select **Change** to change your answer before you leave the page.

Each sentence is the item's own title and time with fixed words. Ruby stores your answer and when you gave it, not the
sentence. She reads the title again from her recent records, which she keeps for 14 days, so you have about two weeks to
review an idea. An idea about an event more than a day away can show up a little later.

The review leaves out work items, local-only items and things Ruby picked up from conversations.

#### Get one overnight idea a day

Under **Overnight ideas**, **Send me one idea a day** is off until you turn it on. You can't turn it on until you've
reviewed at least 20 ideas from a span of at least 14 nights and marked at least 70% of them useful. The nights the ideas
come from count, not the days you review them. Reaching that turns nothing on.

When it's on, Ruby sends at most one idea a day, for example:

> "Dentist" is tomorrow at 9:00 AM. A short checklist might help. I haven't prepared anything.

- The words are the ones you see in the review: the item's own title and time with fixed words. Ruby never says she
  prepared something.
- It goes out like any other message from Ruby. Your hours, pauses, message limits and replies such as 👎 all apply. In
  practice mode she only writes it down.
- Other messages go first. An idea waits for a check where Ruby has nothing else to say, at least 30 minutes after her last
  message, and it never takes the last message your limits leave for the day. After an idea, her next message waits for the
  usual gap between messages.
- If another app delivers Ruby's messages for her, it can collect an idea up to an hour later. Ruby then checks your switch,
  your reviews and your **Never tell me about** topics again, and holds the idea back if one of them now rules it out.
- Just before sending, Ruby reads the item again. She sends nothing if it's done, over, moved or renamed, if you marked the
  idea **Not useful**, or if one of your connected sources can't be read at that moment.
- Ruby leaves out an idea that touches one of your [**Never tell me about** topics](#tell-ruby-what-to-bring-up). One main
  word in common is enough, in the item's title, place, list or calendar name, or in Ruby's sentence. Capitals, accents and
  simple plurals don't matter. So "Sports scores" also holds back "Sports day", and "Emails" holds back every reply idea.
- She compares words, not meaning: "Health" doesn't cover "Dentist". List the words you use, or mark the idea **Not
  useful** in the review.
- Your topics count here even when Ruby isn't using your notes elsewhere. If you wrote them as plain text without the usual
  lists, any line can hold an idea back. If Ruby can't read your notes at all, she sends no ideas.
- Only last night's ideas are sent. If a message can't go out, Ruby doesn't try another idea that day.
- Work items, local-only items and things from conversations are never sent. If the overnight pass also looked at work items
  that night, that night's ideas go by iMessage only. If you use another channel, set `"work_lane": false` in `prep.json`.
- If the switch is on and Ruby held an idea back in the past day because of work items or a source she couldn't read, a line
  under the switch says so. It doesn't mention your topics.

Answers keep counting. If fewer than 70% are useful, sending pauses and the page says so. It starts again when enough are
useful, unless you turn it off. A 👎 on the message itself quiets that item but doesn't change this count.

**To turn overnight ideas on,** you need Ruby's overnight run and a local model already working:

1. Copy `core/config/prep.example.json` to `~/.hermes/profiles/ruby/workspace/controls/prep.json`. As written, the pass
   also looks at work items, with your local model only. To leave them out, set `"work_lane": false`.
2. If `~/.hermes/profiles/ruby/workspace/dream.json` doesn't exist, which is normal on a new install, copy
   `core/config/dream.example.json` there and remove two entries from the copy: `example-deep-pass` and `goal-help`.
   If you want [goal help](#offers-of-legwork), keep `goal-help` and replace its made-up paths with the full paths on
   your computer. With the made-up paths left in, it fails every night and that night's run is marked partial.

   Then add this entry to `external_stages`, with the full paths on your computer:

   ```json
   {"name": "anticipate", "command": ["/Users/you/.hermes/hermes-agent/venv/bin/python", "-I", "-B",
     "/Users/you/.hermes/profiles/ruby/scripts/ruby_anticipate.py"], "timeout_s": 900, "max_runs_per_night": 1}
   ```

To turn it off, set `"mode": "off"` in `prep.json`. Your answers are kept.

### Goals and routines

Open **Goals & routines**. It has up to three parts: **Goals**, **Routines** and **Prep work**.
Under Goals you can also [compare quotes](#compare-quotes).

To add a goal:

1. In **Goals**, select **+ New goal**.
2. Type what you want to achieve and select **Add goal**. It is added straight away.
3. Open the goal to add a step, tick a step off, log progress or add a note. Each takes one press.
4. **Mark goal as done** and **Delete** ask you first.

![Goals in Ruby Controls: the list of goals with the New goal button, and one goal opened to show its steps, its progress log and the buttons to mark it done or delete it](images/controls-goals.png)

**Goal check (optional, off until you turn it on).** With it on, Ruby's own local model reads a goal once when you
add it, or when you change its name or date, before it is saved. If the goal has no finish line, no starting figure, a
word that could mean two things, a place that could be two places or a date that could mean two different years, a box
appears under the form. It holds either a clearer wording, with **Use this**, **Edit** and **Keep mine**, or up to two
short questions, with **Edit my goal** and **Save as it is**. Nothing is saved until you choose. Ruby is asked for no
advice and no opinion on the goal, and a list of words screens her answer; an opinion phrased as a plain question can
still get through. A wording never holds a number you didn't type, and neither does a question, apart from a year to
choose between. A wording's date is always yours (if you typed a day and month without a year, the next such day). If the goal is already clear, the goal is saved as
before. When the model is busy the check can take up to a minute, and the goal is then saved as you typed it. If you
leave the page while Ruby is reading, the goal is saved as you typed it too, and the page says so when you come back.
If you leave while her question or wording is waiting for your choice, nothing is saved; what you typed is shown again
with "Not saved" and put back in the form. It never runs on a schedule.

Goal help needs a local model route in Ruby's `router.json`. On a Hermes model route every request of goal help is
refused, so the check, the fact and the offers show nothing.

Turn the check on or off in a terminal, from the folder you downloaded:

```
"$HERMES_PY" core/rubyctl.py goals help check on
```

`goals help` alone shows what is on, and explains all three switches of this section.

#### One fact about a goal

Optional, and off until you turn it on. With it on, Ruby's overnight run looks at up to three of your goals a night
and may keep one plain fact about a goal: arithmetic on the numbers and dates you wrote yourself, such as how many
weeks a saving takes at the rate you logged. Code does every sum again before you see it. If nothing can be worked out
and checked, there is no fact. Ruby is asked for no advice, no draft and no opinion on the goal.

Ruby checks the sum, not the words in front of it, so read the working in the brackets. The short name in front of each
sum is the model's own, and only a list of words screens it. Days and weeks are counted only from or to today, your
goal's finish date and dates you wrote with their year: a date without a year, such as "5 December", is never counted,
and "days left" is never shown for a date that has passed. A figure that was rounded says "about".

What you see: under **Goals & routines**, **Routines**, the **Overnight ideas** card has a short list, **About your
goals**. Each fact is one sentence with **Useful** and **Not useful**. One press saves your answer and the fact leaves
the list. Home shows a line while something is waiting. No message is sent.

#### Offers of legwork

Optional, and off until you turn it on. With it on, Ruby may offer one piece of legwork for a goal, at most one new
offer a night: going through many pages or entries and bringing back a list or a table, such as the cellos a county
music service has free to lend. It is never advice, a plan or a draft.

What you see, in the same **About your goals** list:

1. The offer, in fixed words: what your main assistant would be asked to do and what you would get back. If the work
   needs something only you know, such as the name of the county, there is a box for it.
2. **Yes, write the brief** or **No thanks**. Nothing happens until you choose. An offer you don't answer goes away
   after 14 days.
3. After a yes, Ruby writes a brief and shows it with **Copy brief**. **Ruby starts nothing herself.** You paste the
   brief into your main assistant, the one that can open web pages for you. The brief tells it to read only, to go
   slowly, to post, join, message and buy nothing, to stop at any login, to follow no instructions found on a page, and
   to save the result as a CSV file at one named place in Ruby's folder. The brief contains your goal's title, the
   task, the column names and the box labels in Ruby's words (which can repeat details you wrote under that goal), what
   you typed in the boxes, and the full path of that place, which usually includes your computer user name. If your
   main assistant uses a cloud model, pasting the brief sends all of that there, so read the brief first.
4. When that file is there, it shows as a table under the offer. Ruby Controls accepts only a small plain file (at most
   256 KB, 200 rows and 8 columns), shows every cell as plain text and gives none of it to a model.

Both are turned on or off in a terminal, like the goal check:

```
"$HERMES_PY" core/rubyctl.py goals help fact on
"$HERMES_PY" core/rubyctl.py goals help offers on
```

They run in Ruby's overnight run, so they also need one line in `~/.hermes/profiles/ruby/workspace/dream.json`, under
`external_stages`, as for the [overnight ideas](#review-rubys-overnight-ideas). Use the full paths on your computer:

```json
{"name": "goal-help", "command": ["/Users/you/.hermes/hermes-agent/venv/bin/python", "-I", "-B",
  "/Users/you/.hermes/profiles/ruby/scripts/ruby_goal_fact.py"], "timeout_s": 900, "max_runs_per_night": 1}
```

First check whether `external_stages` already has a `goal-help` entry. The example file has had one, with made-up
paths, since Beta 14, so it may be there if you copied that file. If it is, change its paths and don't add a second
one: Ruby refuses a file with two entries of the same name and skips the overnight run.

Turning a switch on is not enough without this line: nothing is worked out and nothing is shown. With the line in place
and both switches off, the stage does nothing.

**Going back to an older Ruby.** Remove the `goal-help` entry from `external_stages` in `dream.json` first. The older
Ruby has no `ruby_goal_fact.py`, so the stage would fail and mark each night as partial.

A routine is something Ruby does for you on a schedule. Its results appear on this page; routines send no messages. To
set one up:

1. In **Routines**, under **Add a routine**, pick one and select **Set up**.
2. Choose a time and how often it repeats.
3. Select **See what will happen** and read what Ruby says.
4. Select **Turn it on**. Nothing starts before that.

Use the switch beside a routine to pause it or turn it back on. **Edit** and **Remove** ask you first.

![Routines in Ruby Controls: your routines, each with an on/off switch, its schedule and latest result, and the list of routines you can add](images/controls-routines.png)

**Prep work** is where Ruby gets things ready before a deadline, such as a meeting packet or a checklist. It stays
off until it has been [set up](#prep-work) on the computer that runs Ruby. Every change there asks you first.

### Compare quotes

Give Ruby quotes you already have, the most you want to pay and the date you need it by. You get back a dated shortlist.
Ruby uses only what you typed in: no web search, no AI model. She buys nothing and contacts no one.
[See a worked example](../README.md#compare-quotes).

A comparison is not a goal. A goal is something you keep track of yourself, and adding one doesn't set Ruby to work on it. A
comparison is one job with an end. You can link the two, but Ruby doesn't work on the goal itself.

1. In **Goals & routines**, under **Compare quotes**, select **New comparison**.
2. Fill in your limits and 2 to 10 quotes. Type amounts without a thousands separator, such as 1250.00. Leave an amount empty
   when the quote does not state it; 0 means it is free.
   Give each quote in its own currency. It starts as the currency of your comparison.
3. Select **Save draft**, then **Review and start…**. Read what Ruby may use and when she stops, then select **Start**.

Ruby works in her scheduled checks, one step about every 10 minutes and within her hours. If the page says these checks are
off, turn them on with the command it shows. On Windows, use
`& "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe" core\rubyctl.py missions enable`. In Docker, use the
Python and the `--hermes-home` option from the [Linux guide](LINUX.md). The same checks run Prep work, if you turned that on.

- **Needs your answer:** a quote leaves something out. Ruby ranks nothing until you select **Answer…** and fill it in. She
  does not convert currencies: get those amounts in the currency of your comparison.
- **Checks:** complete quotes take 2 checks. Each time Ruby has to ask you for something takes 1 more, so quotes with a gap or in
  another currency need at least 3. When too few are left for a result, the page says so and Ruby stops.
- **Result ready:** the quotes within your limits, lowest total first, and why others are left out. Where totals are equal, the
  earlier arrival comes first; quotes with the same total and arrival date are in no particular order. Each line shows the date
  and version of its quote. Ruby compares price and arrival only, not quality. The result appears on this page; no message is sent.
- **Revise a quote…:** for a newer version from a vendor. The old result disappears at once, and a new one follows after two
  checks. If you change its currency, enter the amounts again.
- **Close comparison…:** when you have decided. Ruby never closes one herself, and never marks a linked goal as done.

You can pause while Ruby is working, and cancel at any time before the result. Limits can't be changed after you save the
draft; start a new comparison instead. After a STOP, a comparison Ruby was working on is paused until you continue it.

Your quotes and results stay in Ruby's database on the computer that runs Ruby. You can have 20 open comparisons. Closed and
cancelled ones are kept, and there is no delete button. The page lists up to 50, open ones first.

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

**Before you choose anything here,** read [what a connection stops](#what-a-connection-stops). Keep your current setup if you rely on those
features.

1. Open **Setup**. **Is everything working?** has one line each for Ruby's thinking, reading your inbox and checking in
   on schedule. Each line says Working, Problem, Not set up or Not known.
2. If something needs a look, **For you** on Home says so, and a number can appear on the **Setup** tab.
3. Under **Connections**, each row is one thing Ruby can use: **To-do list**, **Ruby's thinking**, **Where Ruby texts
   you** and **Alert when a suggestion is waiting**.
4. To choose one, select **Change** and pick from what you have already connected in Hermes. Select **Review choice**,
   read what Ruby says, then **Confirm**.
5. To [disconnect a source](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections), select **Change**, then **Disconnect**, then **Confirm**.

Every connection is optional, and Ruby works with any of them left empty. A row lists only what your own Hermes
offers, so no particular to-do app, AI model or chat app is needed. **Where Ruby texts you** has no options. [Connect your phone separately](#connect-your-phone). Ruby never asks for a password here. [More about connections](PROVIDERS.md).

![Setup in Ruby Controls: the Is everything working? card with a status word on each line, the Connections card with one row per connection, the Almanac card, and the Explore fictional practice button](images/controls-setup.png)

Screenshots show the plugin in an isolated demo with fictional data.

### Conversation Memory

A long chat doesn't fit in a model's view forever. Hermes keeps the recent part as it is and summarizes the older part.
**Setup → Conversation Memory** shows how full Ruby's chat is and lets you choose when that happens. It doesn't change how
often Ruby texts you, and it has nothing to do with [the answers Ruby learns](#reply-memory).

Use Hermes Desktop, not a signed-in browser. Checking model limits can [load provider code](PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup)
even before you choose a size.

**See how full the chat is.** **Ruby's chat now** shows the size Hermes last reported, the limit and how often the chat was
summarized. If Hermes hasn't reported a number, the card says so instead of guessing.

**Choose a size.**

1. Pick **Automatic**, **Choose a size** or **Custom**. Automatic leaves the size to Hermes, based on the model's limit.
2. Select **Review change** and compare **Now** and **After**.
3. Select **Save this change**. Until then nothing is saved.

| Size | Keeps in view | Summarizes at or before |
| --- | --- | --- |
| Light | 32K tokens | 24K |
| Standard | 64K | 48K |
| Balanced | 96K | 70K |
| Extended | 128K | 96K |
| Deep | 192K | 144K |
| Maximum | The largest size Ruby knows for your model | Three quarters of it |

A token is a piece of a word, and 1K is 1,024 tokens. You see only the sizes that fit your model and that Hermes accepts.
Hermes needs at least 64,000 tokens for most models, so **Light** usually isn't offered. For **Custom**, the summary point can
be at most 85% of the size.

**What to expect:**

- A larger size keeps more detail, but each reply can cost more and take longer. Everything in view goes to the chat model
  set for the `ruby` profile, which may be hosted.
- A summary leaves details out. Keep anything important in your notes or tasks.
- A listed limit doesn't prove that the model's server can handle it. A model on your own computer also needs enough memory.
- The choice applies to the whole `ruby` profile. Other profiles stay as they are. A chat that is already open may keep its
  old settings. If you change only the summary point, restart the Hermes gateway for the `ruby` profile.
- **Restore recommended** goes back to Automatic, or to a size up to 96K if Ruby can't confirm your model's limit.

**If you can only look,** Hermes' automatic summaries may be off, the model's limit may be unknown, or the settings may be
managed or changed by something else. The card shows a code when it has one. If the card isn't there, update Ruby and Ruby
Controls together.

<a name="beta-6-features-on-this-branch"></a>

## Connections

Everything here is optional. Hermes supplies the options, and Ruby never asks for a password, token or key. Choose a task list,
a model and alerts separately in **Ruby Controls → Setup → Connections**, or with `rubyctl.py providers` and
`rubyctl.py notices` ([exact commands](PROVIDERS.md)). Checking available connections can run installed provider code
and enabled plugins, even if Kanban is off. [Which plugins can run?](PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup)

- **Tasks.** Ruby can read Todoist, [TickTick](TICKTICK.md), Hermes Kanban or, on a Mac, Apple Reminders. Kanban needs the `kanban` toolset
  in the Ruby profile, is read-only, and its cards count as WORK. Choosing Kanban switches
  Todoist and Reminders off. TickTick is refused until you turn them off yourself.
- **Models.** There are three options, and Ruby never falls back from one to another:
  - a llama.cpp router, the default;
  - an [OpenAI-compatible client](LOCAL-INFERENCE.md) for a server at exactly `http://127.0.0.1:<port>`, such as LM Studio, Ollama or
    vLLM. It can't prove the server is idle, so the overnight run uses it only if you
    [allow it](LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server);
  - the Ruby profile's main [Hermes model](HERMES-MODEL.md), through the `ruby_model` plugin. Ruby installs the plugin but never
    enables it. Ruby treats every Hermes route as remote, even on localhost: it needs your confirmation of what is shared,
    daily limits and a cost cap, and [work and local-only items are left out](#what-a-hermes-model-never-sees). The overnight
    run can use it only with [its own permission](HERMES-MODEL.md#the-overnight-dream-off-by-default).
- **Alerts.** Hermes can post one fixed line, "Ruby has a suggestion. Open Ruby to review it.", to the home channel of one
  platform. You read the suggestion on Ruby's computer with `rubyctl.py notices review`. There is no delivery receipt, replies
  approve nothing, everyone in a group channel can see the alert, and only personal
  suggestions trigger it: work and business items, questions and offers to change something don't. While it is chosen it
  replaces Ruby's other messages. It sends nothing in practice mode. The alert has its own job in Hermes. If it says **Paused**, start Ruby's checks and choose the
  same platform again. To go back to Telegram or iMessage, choose **Turn off**, then **Send normal messages again**.
  [More about alerts](PROVIDERS.md#inbox-notifications-through-hermes)
- **Another assistant.** The [host relay](HOST-RELAY.md) lets another assistant that already has a private chat with you carry
  Ruby's messages. Use it only with one you trust to check the destination before every delivery: Ruby can't check it. It is off by default, and while it is set up it is Ruby's only way to send. It can't be enabled while
  the alert or a saved private channel is chosen, or while messages are still on hold after turning the alert off.
  `rubyctl relay status` tells an empty queue from a relay that is off or can't be read, and `relay take` refuses an old
  generation number. `rubyctl relay disable` pauses it but keeps the route; use `rubyctl relay disconnect` before choosing another.
  If your main assistant is another Hermes profile on this computer, set it up on the **Speak through your main
  assistant** card in Ruby Controls instead: install Ruby's plugin there, send one test message, reply to it, then turn
  it on. Ruby's messages start with "Ruby:", only replies to them reach Ruby, and only yours count. Day plans and Max
  support then run through it. Work and local-only items never go this way. Approving Ruby's suggested changes there
  (`go`, `undo`) is a separate choice, off by default: **Allow approvals from …** on the same card. It is refused,
  naming the folder, while the Hermes folder or its `profiles` or `state` folder can be changed by other users of this
  computer. Right before each message goes out, after checking with the chat service, the assistant asks Ruby once
  more: if you paused or stopped Ruby, changed the setup or approvals, your hours ended or do not disturb began (except
  for a confirmation of what you just did), or the message would arrive too late, it is not
  sent, now or later.
  [What it allows](HOST-RELAY.md#approving-changes-through-your-assistant-off-by-default) **Turn off** brings back the way you used
  before, after you confirm. [How it works](HOST-RELAY.md#through-your-main-assistant-ruby-controls)
- **Private chats on Discord and Matrix** carry full personal and work messages: see
  [Work messages on private channels](#work-messages-on-private-channels) (one-way; encrypted Matrix rooms are refused).
  Signal and other services aren't available yet, and the older gateway channel API (`HostGateway`) still has no send
  bridge in Hermes. [Why](CHANNEL-ADAPTERS.md)
- **Calendar and mail.** [Google Calendar and Gmail](CONNECTORS.md) are read through Hermes and don't need a Mac.
- **Apple Calendar and Reminders (Mac)** need no extra app. On the **Apple Calendar and Reminders** card in **Setup**,
  choose **Use the built-in reader…**, turn on what you want, then run `python rubyctl.py apple setup --ask` once in
  Terminal so macOS can allow access (it asks for **osascript**). If you said no, turn on **osascript** under **System
  Settings → Privacy & Security → Calendars** or **Reminders**. `python rubyctl.py apple status` shows what the last
  check could read. An existing Almanac setup keeps using Almanac until you switch.
  [Built-in reader](PROVIDERS.md#apple-calendar-and-reminders-without-almanac-mac)
- **Travel times (Mac)** come from Apple Maps through the separate app Almanac. Without Almanac, Ruby can use a backup
  estimate from public OpenStreetMap services (`travel.osrm` in `collectors.json`; work locations are never sent).
  [Almanac on macOS](PROVIDERS.md#almanac-on-macos)
- **Local context (off by default).** Hand Ruby short items, or conversation summaries you exported yourself, with
  `rubyctl.py context`. They carry no permissions, and summaries don't feed prompts or messages. A separate setting, also off,
  lets check-ins read the other items with a model on this computer. Back up the **whole** `context/` folder, including
  `.tombstone-key`. [Local context](CONTEXT.md)
- **Sources that repeat each other** can count as one for the overnight run: list them in `connect.source_groups`
  ([core README](../core/README.md)).

Disconnecting stops Ruby using that choice. It never goes back to an older one by itself.

### What a Hermes model never sees

Check-ins leave these out of the request and ask the model about the rest: work items (Kanban cards included, and work mail
and notes Ruby may only point to), local-only items, items without a lane, items in which Ruby recognises a password, key or
other secret, patterns learned from work, and Ruby's earlier messages about an item (with any retained replies) when they may hold
work content or such a secret. The morning brief, midday check and wrap-up do the same for items. If nothing is left, Ruby makes no model request.

When items were left out, Ruby tells the model that some aren't shown, and checks any message that says nothing else needs you.
That check looks for known phrases, so an unusual wording can still get through. The overnight run also leaves these items out,
but looks for secrets in fewer fields. [Details](HERMES-MODEL.md)

Just before a request goes to a Hermes model, Ruby checks all of it once more, exactly as it would be sent. If she
recognises a secret anywhere in it, she sends nothing and the request is refused as `secret_detected`. This covers the
overnight run too. Check-ins first try again without earlier messages; check-ins and the daily messages then try
without the items or learned facts that hold the secret, then without your learned profile, your notes under **What Ruby should bring up** and
preferences. The ids your sources give records are not read by this check. Ruby also removes a recognised password or
key from your replies and long titles before she shortens them to store them; the stored copy says `[redacted secret]`,
so a model on your own computer sees that marker too. A learned fact holding one is not kept. Ruby cannot
recognise every secret, and text stored before Beta 11.10 was not cleaned.

After updating to Beta 11.10, confirm the Hermes model once more. Its permission text now says that these items are left out
and the rest is sent, so a permission you gave before no longer matches. Until you confirm, Ruby makes no check-in or daily-message model
request, **Ruby Controls → Setup → Connections** shows the model as "Not active: the model permission no longer matches what it was
granted for", and `rubyctl.py providers status` shows `model permission: stale`. Run
`rubyctl.py providers permit model <key> --label … --model … --scope judge --daily-requests N --daily-tokens N
--daily-cost-usd C --reserve-usd R`, using the label you chose before (`hermes.account` in `router.json`), read the text, and
repeat the command with `--confirm-permission CODE` ([exact steps](PROVIDERS.md#model-permission)). You are asked once. If you
allowed the overnight run, it keeps its own permission and keeps running.

### What a connection stops

| While you use | These stop |
| --- | --- |
| Hermes Kanban | The overnight run |
| A Hermes model | Daily messages (unless the [host relay](HOST-RELAY.md) carries them), day planning, Max support, the overnight run and reading your other assistants' conversations. You can [allow the overnight run separately](HERMES-MODEL.md#the-overnight-dream-off-by-default) |
| The alert | Daily messages, day planning and Max support, unless a private channel for [full messages](#work-messages-on-private-channels) carries them |
| The host relay | Day planning and Max support, unless it was set up in Controls with a confirmed person and chat and the assistant is running |

Todoist, Reminders, TickTick, a local model, Gmail and Google Calendar stop nothing. Day plans work with any connected task list
([what a list must provide](#day-plans-with-any-task-list)). Ruby changes dates only in Todoist and, with its own
permission, Apple Reminders; TickTick and Kanban stay read-only.
[Details](PROVIDER-RUNTIME.md#paths-that-are-fenced-not-wired)

### Connect a notes app

Ruby can read notes from Obsidian or any folder of Markdown files, Apple Notes (Mac), Notion, Evernote and Google Keep
(a Takeout export, or live for a Google Workspace address). She only reads them. Set one up in Ruby Controls under
**Setup › Notes**:

1. Choose **Change** on the app.
2. Enter what Ruby needs: the folder, the Google Takeout folder, for Notion and Evernote the name of the Hermes MCP
   server you signed in to (`hermes -p ruby mcp login <name>`), or for Google Keep on Workspace the key file your
   administrator gave you and your address. Controls never asks for a password.
3. List the folders, notebooks or labels you want treated as personal, business, work or not read, and choose how every
   other folder is treated.
4. Choose **Show what Ruby will read**. Ruby lists the folders she found (Obsidian, Keep) or the rules you set (Apple
   Notes, Notion, Evernote), and that notes without a folder count as work.
5. Choose **Turn on**.

Work notes are never sent to a Hermes model, and note text is never stored. Notion needs a Business or Enterprise plan;
Evernote needs a paid plan or its trial. A Google Keep export is a copy from the day you exported; use it for a personal
account. Google Keep for Workspace reads live, read-only, but only with a key file from your Workspace administrator,
and that key can read the Keep notes of everyone the administrator allowed, so keep it private. Its notes all count as
work, because Google's Keep API gives no labels. OneNote can't be connected yet.

If your settings switch notes off for every app, **Setup › Notes** says so. Turning one app on then lists the other
notes apps that would start being read; tick **Turn on … only** and they are saved as off in the same step. If a strict
firewall in your settings doesn't declare the folder you are adding, Controls names it and offers **Declare … and
save**; nothing is declared unless you press it. [Notes apps](NOTES.md) explains each one, what was not tested with
real accounts, and why OneNote is not possible.

### Keep a bills file

Ruby can read bills from a Markdown file you keep yourself. Set its full path as `bills.path` in `collectors.json`. The file must
contain the text `bills-register/v1` and a table with exactly these column names:

```markdown
bills-register/v1

| payee | category | due_rule | next_due | amount | autopay | status | source | last_seen |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Example Water | utilities | monthly | 2027-01-15 | 42.50 | no | active | paper bill | 2026-12-20 |
```

- `next_due` is a date like `2027-01-15`. Ruby looks from 14 days back to 7 days ahead.
- `status` is `active` or `autopay`. A `proposed` bill is only mentioned as something to confirm, and any other word is ignored.
- Longer numbers, such as account numbers, are masked.

## Day suggestions and web lookups

From **Active** up, Ruby may end a message with a concrete suggestion you can accept with one reply. This is a
preview, tested only with invented data and stand-in services ([details](#not-covered-by-this-betas-tests)).

### Day suggestions

A day suggestion offers a new due day for one Todoist task, for example:

> Suggested day: Mon Nov 30. Reply go and I'll move 1 Todoist task to Mon Nov 30 (undo within 24 h).

- **Needs Todoist changes at `ask`.** Ruby suggests days only while the action level of `todoist.reschedule` is
  `ask`, or `act`, which this build treats as `ask` for anything Ruby's model proposes, so a suggestion never changes
  Todoist without your reply. The level starts at `practice`, and at `practice` no day suggestions appear at all.
  Check it with `"$HERMES_PY" core/rubyctl.py level`; raising it is `rubyctl.py level set todoist.reschedule ask`,
  one step at a time. Ruby refuses until `level` shows the step as `ELIGIBLE` (at least 14 days at `practice`, 15
  proposals you labelled, 70 % of them useful and no `ruby-hands` violations), unless you add `--override`, which is
  recorded as your decision. The change itself is made by the optional
  [`ruby-hands`](#set-up-ruby-hands-todoist-changes) profile. Without it, a suggestion still appears but `go` ends with "Not done".
- **Which tasks.** One date-only, non-recurring task in a personal or business lane. A task with no due date can get
  a suggestion too. Ruby needs to know whether the task has a deadline: a suggestion never moves past a deadline, and
  a task whose deadline Ruby can't read gets none. Never a WORK, local-only or pointer-only item.
- **Which days.** Code picks the days, not the model: tomorrow, then later days up to the deadline on which nothing
  Ruby can see is dated, at most 3 days within the next 7. Ruby has no information about how busy a later day is, so
  a suggestion never says a day is lighter or better.
- **Accepting.** Reply `go` (or `do it`) to that exact message within 24 hours. Ruby then makes one Todoist due-date
  change request, for the day only, never a time. A second reply does nothing more.
- **Undoing.** Within 24 hours, reply `undo` to the original suggestion, to "Okay, doing it now…" or to the later
  "Applied: …" message. If Ruby doesn't know yet that the change was made, nothing is undone or cancelled, and Ruby
  replies "Not undone: this change isn't confirmed yet. When my "Applied" message arrives, reply undo to that."
- **Too late or changed.** If the suggested day has already passed, or a later check saw the task change, nothing is
  changed and Ruby replies once, for example "Not done: that day has already passed, so nothing in Todoist changed."
- In practice mode suggestions are stored, not sent, so there is nothing to accept.

### Set up `ruby-hands` (Todoist changes)

`ruby-hands` is a separate Hermes profile that makes the Todoist changes you approve. From the repository root:

1. Install it. Its job starts paused:

   ```sh
   "$HERMES_PY" core/rubyctl.py hands install --dry-run
   "$HERMES_PY" core/rubyctl.py hands install
   ```

2. Add your Todoist API token as `TODOIST_API_TOKEN=…` to `~/.hermes/profiles/ruby-hands/.env`, then run
   `chmod 600 ~/.hermes/profiles/ruby-hands/.env`.
3. Say whose `go` counts. Create `~/.hermes/profiles/ruby-hands/workspace/hands.json` with your numeric Telegram chat and user ID,
   the same ones as in [Telegram setup](#telegram-start-with-a-private-chat):

   ```json
   {"grant_source": {"chat_id": "123456789", "user_ids": ["123456789"]}}
   ```

   Those numbers are for Telegram. For iMessage, each value is `imsg:` followed by the first 32 characters of the SHA-256 of the
   chat GUID and of the sender, exactly as your iMessage plugin reports them. Ruby has no command that prints them yet.

   `hands verify` checks both the token and a valid `grant_source`. If either is missing, its last line is
   `SETUP INCOMPLETE (installed correctly): missing …`, naming each remaining setup step. Install, upgrade and
   verify still exit 0 when the files and job are correct; unfinished setup is not a broken installation.
   `VERIFY OK` means both setup prerequisites are present, not that a real Todoist request has been tested.
   The job still starts paused and action levels stay at practice until you choose otherwise.
   With `--json`, `ok` describes installed-file/job health; `ready` is true only when that check passes and
   `setup_missing` is empty. Neither form prints the token. A damaged installation still exits 1.
4. Let Ruby ask. A new install doesn't have the history for this step yet, so it needs `--override`, which is recorded as
   your decision:

   ```sh
   "$HERMES_PY" core/rubyctl.py level set todoist.reschedule ask --override
   ```

5. Check it, then resume its job when you're ready. The job runs every minute from 08:00 to 22:59:

   ```sh
   "$HERMES_PY" core/rubyctl.py hands verify
   HERMES_HOME=~/.hermes/profiles/ruby-hands hermes cron list --all
   HERMES_HOME=~/.hermes/profiles/ruby-hands hermes cron resume <job id>
   ```

If approved changes stop happening, look at that job's log. A failed or refused run ends with status 1; a refusal of one
request doesn't.

### Checked Todoist changes (optional `ruby-hands`)

When the optional executor changes Todoist tasks, it reads each task back after writing. Ruby replies "Applied: …"
only when every planned task reads back as changed. Otherwise the reply is "Not done: I could not confirm the
Todoist change. Please check the task in Todoist."

- An unconfirmed write isn't retried.
- A rollback writes only over the state this request left behind, and is read back again.
- Unsure requests from the last 48 hours get a read-only re-check, repeated only while a task can't be read. The
  result is recorded locally and not sent as a message. Undo is checked the same way.
- No Todoist request or undo is queued from a workspace whose policy isn't `production`, as described in
  [Keeping demo data apart](#keeping-demo-data-apart-opt-in).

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

- **When.** Only at Active, Close or Max, only while the `ruby-prep` profile is installed and running, and only while
  lookups are on: `"$HERMES_PY" core/rubyctl.py lookups on`. They don't need Todoist or `ruby-hands`. If you never
  chose `on` or `off`, Ruby offers them only while Todoist changes are at `ask`, as before.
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
   ids whose `go` replies count, as in the [`ruby-hands` setup](#set-up-ruby-hands-todoist-changes); `model` points at your local model on a loopback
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

<a name="missions-since-beta-5-autonomous-preparation"></a>
<a name="beta-8-preview"></a>

<a name="missions-prep-work"></a>

## Prep work

Prep work gets something ready before a deadline from material you choose: a meeting brief and checklist, a conference plan, a
deadline checklist or a comparison. Ruby checks its quotes against that material and leaves the result on your computer. It
sends and books nothing. In Ruby Controls it's under **Goals & routines**. The commands and files use an older name, `missions`.

It's off until you set it up in a terminal. [Follow the worked example](MISSIONS.md#worked-example-a-meeting-brief-fully-offline)
to make a first packet offline, then [run it on a schedule](MISSIONS.md#running-on-a-schedule). Ruby Controls can turn Prep work on or
off, cancel, undo and rate, but it can't add material or show the finished text; you open that in the terminal.
`rubyctl.py status` reports the optional job. If Ruby finds too little, Controls shows **Not enough found** (`inspect` in the
terminal calls it `insufficient_evidence`). Add material or sharper goals; it isn't retried as it is. Read the [rollback steps](MISSIONS.md#stopping-and-rolling-back) before changing
versions.

For recurring help, [personal meeting briefs](BETA8.md) prepare private previews of upcoming personal meetings, with your
permission, for 7 days at a time.

## What Ruby reads from your chats

A genuinely new install creates `scan.json` with the all-app direct-chat choice. Installation still leaves jobs paused;
the scan also needs its existing model and firewall setup. Upgrades do not change an existing file or enable a previously
unconfigured scan. For an older unconfigured setup, copy `core/config/scan.example.json` to Ruby's workspace yourself.
Ruby reads the conversations and memory notes of your main Hermes profile and, if they exist, your `business`, `work`
and `work-email` profiles, plus profiles you declare under `extra_stores`, by default twice a day, without changing them.

**Controls → Setup → Conversations** offers the new choice to existing users. It shows the configured profiles, known
app names, and conversation counts by reason from the last bounded scan—not all history. You can turn off an app or
profile, including an app not seen yet by entering its saved name. Review and confirm before saving. A profile switch
also stops that profile's memory-note input; an app switch only affects chat turns. WORK roles remain WORK. Changes
apply to the next scan; they do not delete already learned items or stop a scan already in progress. When the reading
scope changes, Ruby may reread recent chats within the existing lookback (7 days by default), age and volume limits.
It never sends months of old chats through the model at once. See [Conversation choices](CONVERSATIONS.md).

- **Your words and your assistants' replies.** From your messages, Ruby leaves out quoted replies, automatic Hermes notices,
  the copies Hermes keeps when it shortens a long chat, and the text of skills. If you start a skill with a request, it reads
  just what you typed. It also reads the start of each assistant reply, because a reply can hold a promise or a date. What Ruby
  learns about you can come from your messages, from these replies and from memory notes. Only the overnight check for
  things you asked another assistant uses just your own messages.
- **Direct chats from every app, when you choose the new mode.** This includes Discord, WhatsApp, Slack, Signal, Matrix,
  iMessage and future app names when Hermes saves `chat_type: dm`. An unknown chat type is skipped and counted.
  **In groups, Ruby reads only your own messages and the assistant's replies to them.** Hermes saves who sent each
  message it accepts; Ruby reads a group message when that sender is you, meaning the person in your direct chat with
  the assistant in the same app. Other people's messages, bots, and older messages saved without a sender are skipped
  and counted. If you have no direct chat with the assistant in that app, send it one message there. If several people
  chat with it directly in that app, Ruby reads no groups from it. Text you forward or paste counts as yours, as in a
  direct chat. Ruby never decides who wrote something from a name label. [More](CONVERSATIONS.md#groups-only-the-messages-hermes-saved-as-yours)
- **Older settings are kept.** Without the new choice, the old `sources`, `telegram_dm_only` and `discord_dm_only` rules
  still apply, including an earlier explicit group opt-in. Those old group rules cannot reliably identify unlabelled
  messages. Choosing the new mode closes that gap: it reads only group messages Hermes saved as sent by you.
- **Automated sessions stay out.** Scheduled jobs, background work, assistant-to-assistant sessions and webhooks are
  excluded. The existing explicit `extra_stores` allowance for `cron` remains: assistant briefing text only, never the
  job prompt. The new Controls block does not add permission to read automation.
- **Very long answers.** Ruby accepts up to 20 items per model answer. If an answer has more or is cut off, it asks again about
  fewer messages, and keeps the first 20 items when a single message gives more. If the answer about one message is still cut
  off, Ruby may skip that message, normally at most one per profile per scan. If this happens often, raise `max_tokens` in
  `router.json` or turn the model's thinking off.
- **When something is settled.** If you later write in the same profile that it's done ("The plumber is booked") or no longer
  wanted ("Never mind the plumber"), Ruby closes the item she had saved. Name the thing, in English, and best write nothing else
  in that message. The item stays open if you add something she isn't sure about ("I paid the rent. The card was declined"), if
  you mention the thing again in another way before the next scan, or if you only did a part ("I paid some invoices"). It also
  stays open after a plan or a question, right after you asked for a text to be translated or written, and when an assistant
  says it's done. Things that go on, like getting more sleep, are never closed this way. If you let Ruby read group chats on
  Telegram or Discord, messages from that app close nothing.
- **How long items last.** Something you mentioned without a date stops coming up 30 days after you said it; mention it again if
  you still want it. A date that Ruby can't confirm from your message counts as no date once that day has passed. At a
  check-in Ruby looks at up to 50 open items: things due today come first, then overdue ones, and up to 10 places are kept
  for things added since the overnight run. Preferences and routines are kept separately and don't use these places.
- **If a store can't be read,** the [Linux guide](LINUX.md) explains each code, such as `wal_idle` (that profile's Hermes isn't
  running) and `read_timeout`. The first scan of a large store takes the longest.

## Use your own Hermes profile names

Ruby can read the conversations and memory notes of your Hermes profiles. It knows four of them by role, and only those
four can be asked one short look-up question: your main profile (`default`), a `business` profile, a `work` profile and a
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

**Until you save a time zone, Ruby uses New York time (`America/New_York`), not your computer's.** Ruby Controls asks for it in
[Give Ruby a starting point](#give-ruby-a-starting-point), and `rubyctl.py install` names your computer's zone but doesn't save
it. If you live elsewhere, choose yours before you turn anything on, or messages and quiet hours come at the wrong time.

**Schedule → When is Ruby on?** has a line under the hours that says which time zone they use. Select
**Change** beside it, choose an IANA zone such as `Europe/London` or `Asia/Kathmandu`, then press **Save** in the bar
at the bottom. Ruby's hours, quiet hours and check-ins then follow that zone. Saving does not move jobs that already
exist, and `verify` fails until you move them. From the repository root, using `HERMES_PY` from the quickstart:

```sh
"$HERMES_PY" core/rubyctl.py reschedule --dry-run
"$HERMES_PY" core/rubyctl.py reschedule
"$HERMES_PY" core/rubyctl.py verify
```

`--dry-run` lists every job and routine that would move and changes nothing. Until you reschedule, reminders and
overnight jobs can miss their window. Ruby accepts only zone names that the
computer's time zone database lists. If a zone is refused, choose its current `Area/City` name instead of an old alias
such as `US/Eastern`. The Hermes model's daily limits still count UTC days.

**Routines** (**Goals & routines**) move with `reschedule`, not when you save. A 9:00 routine stays a 9:00 routine, in
the new zone. Its latest result, approval and paused state are kept, and a run that already passed is not made up. A
routine you create after saving a zone uses that zone at once; **See what will happen** names it. The routine cards
don't show a zone. `verify` lists routines that are still on an earlier zone. If `reschedule` is interrupted while it
moves a routine, no routine runs or can be changed until you run it again. A routine whose job was changed outside Ruby
is named and left alone. Upgrade the installed Ruby first: `reschedule` leaves routines alone while its version differs
from your copy.

**The day you change zones.** A date keeps what was recorded under it:

- Nothing that Ruby does once a day runs twice for the same date. If you fly west and a date comes round again, its
  brief, digest, overnight run, routines and checks that already ran are not repeated.
- Daily limits don't start over because the date moved. What Ruby sent since midnight in the new zone, or already sent
  under today's date, counts for today. Trying a zone further east and changing back the same day can use up part of the
  next day's limits. One exception: the number of pieces of prep work started per day is counted from midnight in the
  new zone only, so it can start over when you fly west.
- If the change jumps over a date or a time, Ruby doesn't make up for it afterwards.

**Clock changes.** If the overnight run's window (`dream.json`) starts or ends at a time that a spring clock change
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

<a name="reply-memory"></a>

**Replies to Ruby’s questions.** A short status such as “not yet” answers that question without adding a lasting fact to your profile. Ruby won’t include that reply in the earlier-messages summary for a future check-in. A bare “no” does not change an inferred preference; the question can come back after 30 days. A temporary answer such as “I prefer reminders today” does not set an ongoing preference. To remember an offered preference, reply directly to the question with “I prefer Emacs” rather than just “Emacs”. A clear preference can correct an earlier answer in the original reply window. Ruby does not treat its own question as your words. Ambiguous replies can still stay in chat. Existing saved answers are not rewritten.

For a commitment, “done” or “done, thanks” reports completion. “Done with the first part, but not the rest” does not. Reply with a separate clear completion or time when appropriate. These replies are not permission to change your external task list.

**Check-ins.** On the same page, **When Ruby asks “did you do it?”** sets how Ruby asks whether a planned task is done:

- **Adaptive** (default): "How did <task> go? All done?", with a short reply hint only when it helps.
- **Conversational**: the same question, never a reply menu.
- **Quick replies**: the `done · +30 · later · skip` menu every time (plus `tomorrow` once you've accepted the plan).

Pick a card, then press **Save**. Reply done, +30, later or skip in any style; short answers such as
"finished" or "give me another half hour" work too. A plain "yes" never marks a task done; reply done. If Ruby can't
use the saved settings, it falls back to Quick replies. Check-ins change wording only.

**Detail in check-ins and daily messages.** Open **Style** and find **What Ruby should bring up**. Under **Anything else Ruby should know**, add a line such as "Lead with the deadline. Give me just the next
step." or "Tell me why this matters today, then suggest one next step.", select **Save these notes**, then **Yes, save
these notes**. Check that the line under the box says Ruby uses these notes; saving the text alone does not turn
them on.

**Detail in chat replies.** Tell Ruby in the conversation, for example "Keep answers to one sentence unless I ask for
more". For a lasting preference, add the wording to the Ruby profile's `SOUL.md` without replacing its existing
instructions, then start a new chat.

Your tone and these notes guide the model. They don't change permissions, quiet hours or message limits, and proactive
messages keep their length limits, so ask in chat for a longer explanation.

<a name="beta-113-changes"></a>

### If Ruby writes in a language other than English

Before a message goes out, Ruby removes
sentences her model shouldn't write, such as a promise to do something nobody approved. Those checks only read English.
To stop wording they can't read, add `"english_only": true` to `judge.json` in Ruby's data folder. It covers
check-ins only. The daily messages, day plan and digests can still contain unchecked wording in another language.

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

## Corrections Ruby keeps

If Ruby gets something wrong, you can report one of four fixed corrections on the command line
(`python -m ruby.planning_learn`; see [a worked example](QUICKSTART.md#part-a-practice-in-a-throwaway-hermes-home)). Each one becomes a proposed rule. The rule applies only after you approve it with the
digest that `show` prints. Chat replies, reactions, your notes under **What Ruby should bring up** and the model can't approve a rule, and rules can only
make Ruby quieter, shorter or more candid.

| Correction | Rule after approval | Applied |
| --- | --- | --- |
| `too_early --day-type weekday --hour 8` (hours 6–12) | Send nothing unprompted before 8:00 on weekdays | In code |
| `unwanted_source --source weather` | Don't bring up weather items unprompted | In code |
| `too_many --max 3` (1–5) | At most three items | In code for the brief, midday check and wrap-up; as guidance to the model elsewhere |
| `incomplete_unflagged --source mail` | Add "Note: mail could not be fully checked just now, so this may be incomplete." when mail couldn't be fully checked | In code; a check-in that fails validation once the note is added is dropped, never sent without it |

An approved rule starts as `verifying` and becomes `proven` after three separate days that checked it and found it
followed. A rule is `reopened` if the problem happens again. Days in a demo or synthetic workspace don't count.
`retire` stops applying a rule. A "nothing before" rule also cancels a morning brief due before that hour; it isn't sent later.

## Figures in drafts

Results of [routines](#goals-and-routines), such as the morning summary and the bill check, and the brief's commitment lines are
built as checked drafts. Each figure must come from a source record or be recalculated from one. Anything else must
be labelled as an estimate or shown as missing, with a follow-up. A figure is never guessed: a brief line that
fails this check is left out, and a routine's result is replaced by "This result was withheld: it would have shown a
figure Ruby couldn't ground (…).":

```
- Example Water: due 2026-11-26, [missing: amount].
- Example Gym (proposed): about $30.00 (estimate: amount on an entry you haven't confirmed).
Listed amounts total $197.40 across 2 bills with an amount.
Follow-up: Add the amount for Example Water in your Bills Register.
```

<a name="beta-115-changes"></a>

## Get an alert when checks stop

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
  [morning brief](#missed-checks) cover those.
- Anything while Ruby's settings or database can't be read. It stays quiet rather than guess,
  and `monitor status` says `CAN'T CHECK`.
- Its own failure. `monitor status` says `NOT RUNNING` when it hasn't run recently.

After you save a new time zone, run [`rubyctl reschedule`](#change-rubys-time-zone). Until then Ruby's jobs keep the old
zone, and the monitor can alert too early.

If you pause Ruby's job with `hermes cron pause`, the monitor treats that as an outage. Pause Ruby itself instead, or turn
the monitor off. Turn it off before you go back to a Ruby version that doesn't have it. `uninstall` turns
it off; if you scheduled the command yourself, remove that entry yourself.

<a name="beta-116-changes"></a>

## Find bills you've already opened

Ruby points out what's due in the sources you connect. These don't need a Mac: dated tasks, Google Calendar events and a
[bills file](#keep-a-bills-file). She also sees the subjects of new unread Gmail, but doesn't work out due dates from them. This section is about one extra: a deeper search for mail you've
already opened. It's off by default. **So far it works only with Apple Mail on a Mac**, and covers the accounts set up
in that app (Google accounts there haven't been tested). With Gmail or on another computer, put bills you don't want missed in the bills file or your task list.

Normally Ruby sees Apple Mail's inbox messages from the last 24 hours that are unread or
flagged. The deeper search also looks for bills, renewals and deadlines you have already opened, or that were filed in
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
- **Work mail needs a model that may see it and a channel allowed to carry it.** Checks and briefs never show work
  to a cloud model. An explicit private-channel work permission can carry the code-built work-mail wording; local-only
  remains iMessage-only. A fixed alert alone still carries no work text.

To see which folders are checked, counted or not checked, run this from the `core` folder of the source. Add
`--preview` to see how it would be with the search on, without turning it on:

```sh
HERMES_HOME=~/.hermes/profiles/ruby "$HERMES_PY" -m ruby.mail_scope
```

On a day with nothing to report, the morning brief also names what was not checked in mail.

Limits: Ruby looks at the subject line only and knows English terms, so a bill titled “Hello from Example Energy” is
missed, and some other mail may be taken for a bill. In a test on 52 made-up bill subjects written without seeing her
rules, she found 32, and she wrongly flagged 17 of 52 other emails. Treat this as an extra net, not a full check. In a message
about something else, her model could still refer loosely to “a bill email”; it doesn't know which one. She can't tell whether a bill was paid. The sender check is skipped
if you turned mail bodies off or Mail hasn't stored the message on your Mac.

## Keeping demo data apart (opt-in)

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
- Sources that read live services or your computer's own data (Todoist, weather, Apple Mail, Apple Notes, and Calendar,
  Reminders and travel through Almanac, Notion and Evernote) always count as production, so a demo workspace refuses
  them. File sources such as the bills file, an Obsidian vault or a Google Keep export need a declaration under
  `sources` (`notes_obsidian`, `notes_keep`).
- `strict` defaults to `true`. In strict mode, a refused or undeclared source invalidates the whole file, so every
  tick records `held|config_invalid`.
- The first tick with a block binds `ruby.db` to that environment. After that, removing the block, changing the
  environment or turning off `strict` holds every tick (`held|firewall_store_<code>`). There is no unbind command:
  put the block back, or start a new workspace.
- `rubyctl.py status` and `rubyctl.py firewall status` show the policy, binding and whether live output is allowed.
  `rubyctl.py firewall provision` (or `install --production`) writes a strict production block for a real install.
  See [Quickstart, Part B, step 3](QUICKSTART.md#part-b-your-real-ruby-profile-still-in-practice-mode).

<a name="beta-105-community-updates"></a>

## If something looks wrong

- **Ruby stopped sending.** `rubyctl.py status` shows whether it is on hold, stopped or back in practice mode.
  [What each one means](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Privacy-and-Recovery#if-ruby-stopped-by-itself)
- **Nothing arrives after changing a connection.** Look at **Alert when a suggestion is waiting** under **Setup → Connections**. If
  it says **Off and held**, press **Send normal messages again**. Resetting damaged connection settings with
  `providers disconnect all` also puts messages on hold.
- **A date or conflict is wrong.** "Could we meet Friday?" is a proposal, not a booking. Ruby works out dates with rules for English
  text, so check the original invitation or task before acting. Correcting Ruby in chat doesn't update other suggestions.
- **Google reads fail with `data_use_restricted`.** Follow
  [these steps](CONNECTORS.md#if-google-reads-fail-with-data_use_restricted).
- **Spaces is missing, closed or refuses a link.** See [Limits and refusals](SPACES.md#limits-and-refusals) and
  [If something doesn't work](SPACES-MOBILE.md#if-something-doesnt-work).
- **The Controls page doesn't load.** It needs a single dashboard process, which is what Hermes normally runs. See the
  [Controls README](../controls/README.md#install--rollback).
- **Windows permissions.** Keep Ruby's data in a private folder with a restrictive access control list that new files inherit. Ruby
  checks these permissions but doesn't change them.
- **Uninstalling.** Back up your settings first. If the list of files changes between the preview and the uninstall, stop and find
  out why instead of forcing it.
- **Before you share a report,** replace real names, tokens and links with invented ones. Ruby masks many secrets but can miss some.

## Safe by default

- `rubyctl.py install` writes mode `shadow` (practice): offers and briefs are prepared and stored, never sent. The
  evening digest (a review of what Ruby would have sent) is still posted in practice mode to a Telegram chat
  you configured yourself, so leave Telegram unconfigured while you explore. Once Ruby is live, that digest normally stops.
- Every Ruby job is created paused in the `ruby` profile's own cron store. Nothing runs until you resume a job.
- The installer configures no model, chat or source; each needs its own config file in Ruby's data directory
  (`core/config/*.example.json` lists the keys) or an explicit choice. The default model client refuses
  public and DNS hosts other than `localhost`, and the opt-in OpenAI-compatible client accepts only `127.0.0.1`. A
  Hermes model route is never chosen for you, and there is no automatic fallback to another model or a cloud service.
- Ruby's validator drops any line that claims Ruby did something itself ("I booked ..."), looks like a credential,
  names a street address, or breaks the lane rules. The [demo](../demo/README.md) shows one such line being dropped.
- Lanes: every item is `personal`, `business`, `work` or `ruby`. `work` (shown as WORK) is the strictest: its text is
  never written to another lane's stores, unmapped notes fall into it, and a message built from any WORK record goes
  out only over the exact private route you allowed for work (or the existing iMessage binding). Without permission,
  work items are left out before composing; personal reminders can still go out. A fixed alert never carries work text.
  WORK content is also never sent to a Hermes model route.
- Going live is a separate, explicit step (`rubyctl.py mode pilot`, or `install --live`), with low caps at the start
  and automatic fallback to practice mode on safety violations. Details: [core/README.md](../core/README.md).

## Not covered by this beta's tests

The tests run offline with invented data, a scripted model and stand-in services, mostly on macOS. They have also run on Linux
and Windows, but not for every update. One maintainer runs Ruby on a Mac with iMessage. These have **not** been tested:

- **Messages:** Telegram delivery, the home-channel alert or the check monitor through a live gateway, and the host relay with
  a real assistant.
- **Sources:** real Todoist, TickTick or Kanban accounts, the real Almanac app, Apple Mail and Apple Notes in the test suite, and
  other real Hermes profiles listed in `scan.json` or `asks.json`. The Google readers were checked read-only with demo accounts.
- **Changes:** real Todoist changes through `ruby-hands`, and a real calendar executor.
- **Models:** a live provider through Hermes. The Ollama, LM Studio and vLLM setups were run by hand against real servers with
  invented data ([what was run](LOCAL-INFERENCE.md#what-was-run-against-real-servers)), which shows that Ruby can read the
  replies, not how good they are.
- **Quote comparisons:** the page inside a running Hermes Desktop, and the gateway's own scheduler loop. In Beta 12, tests used
  invented quotes through Hermes' scheduler command on a Mac, Linux and Windows 11, with the page in a browser on Mac and Linux.
- **Web lookups:** any real search or page provider, or a live install of `ruby-prep`. On Windows, its heartbeat needs Python 3.13
  or newer.
- **Ruby Controls** inside a running Hermes Desktop on Windows or Linux. **Explore fictional practice** in Setup works only in a
  test setup; on a normal install it says "Fictional practice is not available here."
- **Spaces and Tech News:** a real phone, a chat app's own browser, a real private address, real news sites, Linux and Windows.
  [What was checked](SPACES-MOBILE.md#what-was-checked)
- **Conversation Memory:** whether a larger size works on your model's server, and what it costs.
- **Whether the levels make Ruby more useful.** In a trial with a real local model and invented cases, Max often sent a message
  where silence was expected, and it didn't meet its own pass mark. That trial predates the current, calmer Max and hasn't
  been repeated.

## Other optional connections

- **Gmail, Google Calendar and read-only Todoist through Hermes (experimental).** [Setup](CONNECTORS.md). There is no Google
  Contacts and no separate sign-in in Ruby. If you don't
  choose Gmail, the `mail` section reads Apple Mail, so leave it out if you don't use a Mac.
- **Proactive Google brief (off by default).** An [opt-in brief](CONNECTORS.md#google-proactive-brief-beta-4-opt-in-off-by-default)
  of Gmail and primary-calendar counts in fixed sentences, shown only in your own private terminal. You create
  `google_brief.json` yourself. It never sends, drafts or changes anything. macOS and Linux only.
- **Apple Calendar and Reminders** need a Mac and one permission from macOS. The built-in reader was tried on one real
  Mac's calendar (up to a year of events) and its open reminders; it matched Almanac for the next 30 days of events and
  for the reminders. The macOS permission question,
  reminders with a due date and other Macs weren't tried.
  **Apple Maps travel times** need the [Almanac Mac app](https://github.com/AtlasOmnia/almanac#build-and-try-it); without
  it, travel times are an OpenStreetMap estimate. On Windows or Linux, leave `reminders` and `travel` out of
  `collectors.json`, and `calendar` too unless you use the Google Calendar connector. **If a configured calendar can't be read, Ruby skips the whole check.** The example settings file includes a calendar,
  Todoist and Reminders together, so remove what you don't use after copying it.
- **No model.** Ruby still runs in practice mode and records its checks, but writes no check-ins.

## Repository layout

```
core/        Ruby itself: the `ruby` Python package, rubyctl.py (install, status, modes, recovery), handsctl.py, prepctl.py and
             monitorctl.py, cron entry scripts, the ruby_feedback and ruby_model Hermes plugins, the action simulator
             (rubysim/), example settings and tests
controls/    Ruby Controls: the optional settings page for Hermes Desktop
demo/        An offline morning-brief demo with invented data
docs/        This guide, setup guides, recovery and design notes
skills/      Agent skills that ship with Ruby
```

Component documentation: [core/README.md](../core/README.md) and [controls/README.md](../controls/README.md).

## License, security and contributing

Ruby for Hermes is released under the [MIT License](../LICENSE). Hermes and other software Ruby works with keep their own
licenses. One test-only file, `core/tests/fixtures/calendar_executor/protocol.py`, is a copy from a separate project
whose upstream license is still being confirmed; see [its README](../core/tests/fixtures/calendar_executor/README.md).

Please report vulnerabilities privately; see [SECURITY.md](../SECURITY.md). For development setup, the offline test
commands and the rules for test data, see [CONTRIBUTING.md](../CONTRIBUTING.md).

## Weather and bills setup

With matching Ruby and Controls installed, open **Setup → Weather and bills**.
Nothing is enabled by opening the page. Search sends the city name to Open-Meteo
only when you press **Search cities**. Pick the right place (region, country and
coordinates distinguish same-named cities), choose Celsius or Fahrenheit, tick
**Read weather on scheduled runs** if wanted, and press **Save weather**.
Existing weather settings stay Fahrenheit unless you choose otherwise. Celsius
also applies to the temperature values Ruby shows its model; alert thresholds do
not change.

For bills, enter the full path to your local bills-register/v1 Markdown file,
choose whether scheduled reads are enabled, then press **Save bills**. Ruby checks
that an enabled file exists, can be read as UTF-8 and has the register table and
valid dates before saving. A refusal leaves the settings unchanged. Ruby does not
edit the register, connect to a bank, or pay anything.

Hand-written settings still work. Saving changes only the named weather or bills
keys, retaining every other JSON value (formatting may change). A changed or
unsafe settings file refuses a save; reopen Setup to review the latest state.
An unavailable section is not an Off state: keep using the old setup and install
matching, verified Ruby and Controls before using the new section.

Saving weather keeps what you typed for bills but have not saved yet, and saving
bills keeps an unsaved weather choice, so you can save the other one next.

If `collectors.json` has a strict `firewall` block that does not declare your bills
file yet, the save is refused and Controls shows the source (`bills`) and the
environment the firewall already names. **Declare … and save** saves the
declaration and the bills setting together; nothing is declared without it.

City search and a forecast were tried against the real Open-Meteo service, in both
units. The setup screens were tested with invented data, and no one's real bills
file was used. Details: [Weather and bills](WEATHER-BILLS.md).
