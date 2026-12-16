# Ruby for Hermes

Ruby is a local-first, proactive assistant that runs as its own Hermes profile (`ruby`). It helps you plan
your day and follow through. On a schedule, deterministic code gathers a small snapshot of your day (tasks, calendar,
bills and other sources you choose to connect). Your chosen model helps decide whether to check in. Ruby applies
quiet hours, privacy and delivery rules before sending a message.

A fresh install is **practice mode** with every scheduled job paused: Ruby prepares messages and stores them instead of
sending them. Choosing Max does not turn on live messages.

Release: [v0.1.0-beta.5](https://github.com/AtlasOmnia/ruby-for-hermes/releases/tag/v0.1.0-beta.5) · macOS beta, [Linux and Docker](docs/LINUX.md), and native Windows practice preview. See [CHANGELOG.md](CHANGELOG.md). License:
[MIT](LICENSE).

## Try your own setup (unreleased development build)

Practice does not require a task service, chat account or model server. For live use, choose each service separately.
The new [provider guide](docs/PROVIDERS.md) explains which choices Hermes can supply and how to disconnect them.

- **Tasks:** In the Ruby profile, `python3 rubyctl.py providers status` from `core/` lists available adapters. The
  scheduled worker can read Hermes Kanban when the tool is enabled. Existing Todoist and Reminders setups still work.
  An agent can also share [context and conversation summaries](docs/CONTEXT.md) without giving Ruby write access.
- **Models:** The existing router and [local compatible client](docs/LOCAL-INFERENCE.md) are separate from the
  [opt-in Hermes model plugin](docs/HERMES-MODEL.md). For Hermes, choose your profile's default model and review
  its provider, endpoint and budget. Ruby treats these requests as potentially remote, even on localhost, and blocks
  work and local-only content. Hermes Kanban cards are work content. The scheduled plugin has been tested against
  a local test endpoint, not a live cloud provider.
- **Messages:** The Telegram and iMessage guides below cover existing delivery paths. [Additional private channels](docs/CHANNEL-ADAPTERS.md)
  require verified recipient membership and gateway access. A configured chat account alone is not enough.
- **Time zone:** After changing your hours in Controls, run `python3 rubyctl.py reschedule --dry-run`, then
  `python3 rubyctl.py reschedule` and `python3 rubyctl.py verify`. Otherwise reminders or overnight jobs can miss their window.

## Beta 5 preview: autonomous preparation

[Set up Missions](docs/MISSIONS.md) to prepare a conference brief, meeting checklist, deadline plan or comparison
from sources you select. Review drafts locally. Missions start off and have their own permissions, independent of
how often Ruby checks in. `rubyctl.py status` reports the optional job and mission actions separately. Read the
[rollback steps](docs/MISSIONS.md#stopping-and-rolling-back) before changing versions.

## Status of this beta

- [Host requirements](#where-can-i-run-ruby) · [Connect Telegram or iMessage](#connect-your-phone)
- Tested: the offline, synthetic test suites and the practice-mode commands in [docs/QUICKSTART.md](docs/QUICKSTART.md),
  run against a disposable Hermes home. Real accounts, real models and real messaging were not part of those runs.
- Time zone: Ruby's schedule clock is fixed to `America/New_York`, regardless of the host time zone. Hours, bands and
  job schedules are evaluated in that zone, and a different zone in the settings is refused.
- Beta 4 adds [optional Hermes connectors](docs/CONNECTORS.md) and [Linux setup](docs/LINUX.md).
- Beta 3 adds deadline tracking, owner-approved corrections, checked Todoist changes, demo
  isolation and missed-check reporting. See
  [New in Beta 3](#new-in-beta-3).

## Try Ruby on Windows 11

Download the **Source code (zip)** from the release above, extract it and open PowerShell in the folder containing `demo` and `core`. With Python 3.14 installed, run:

```powershell
py -3.14 -m venv .ruby-demo
.\.ruby-demo\Scripts\python.exe -m pip install tzdata
.\.ruby-demo\Scripts\python.exe demo\windows_smoke.py
```

Look for **SMOKE OK**. The test prepares a sample morning brief and checks how Ruby handles Telegram replies using fictional data. No Mac, WSL, bot token or Hermes account is needed. Installing `tzdata` requires a download; the test itself runs offline. The `.ruby-demo` folder is ignored by git; delete it when you are done.

[Windows practice setup and limitations](docs/WINDOWS.md) · [Ruby Controls backend](controls/README.md#native-windows-backend-port-preview)

## Set up Ruby on macOS

You need macOS, a working Hermes install and Python 3.11 or newer. `rubyctl.py` runs under Hermes' own Python (by
default `~/.hermes/hermes-agent/venv/bin/python`) because it uses Hermes' cron store API and PyYAML; set
`HERMES_AGENT_DIR` if Hermes lives somewhere else. The Ruby runtime itself uses the standard library; look-up-only
questions to other profiles also need that PyYAML (see [core/README.md](core/README.md)). A local llama.cpp model
router, a messaging channel and your sources are needed only when you go beyond practice; see
[what this beta does not connect to](#what-this-beta-does-not-connect-to) first.

1. Run the demo (about a second, no Hermes profile needed). It runs Ruby's real tick and Daily Rhythm code on three
   invented records with a scripted stand-in for the model; see [demo/README.md](demo/README.md).

   ```
   ~/.hermes/hermes-agent/venv/bin/python demo/sample_briefing.py \
     --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
   ```

2. Preview a practice install in a temporary profile. Installing the plugin can download dependencies and update Hermes even for a temporary profile. Read the setup notes first:
   [docs/QUICKSTART.md](docs/QUICKSTART.md).
3. Know how to stop it before you start it: [docs/RECOVERY.md](docs/RECOVERY.md).
4. Optional: install Ruby Controls, the desktop control board used below:
   [controls/README.md](controls/README.md#install--rollback).

## Where can I run Ruby?

**Choose your host separately from your messaging device.** You can use Telegram on Windows,
Android, iPhone or Mac to talk to a bot hosted on a Mac. You don't need Apple Messages for Telegram.

| What you want to do | What you need in this beta |
| --- | --- |
| See a sample day without connecting an account | Run the [offline demo](demo/README.md) on a Mac or the [Windows preview](docs/WINDOWS.md). |
| Change settings in Hermes Desktop | Install [Ruby Controls](controls/README.md#install--rollback) alongside Ruby. The panel alone doesn't run the assistant. |
| Run Ruby on Windows | **Practice preview:** native Windows 11 setup, recovery, Controls backend and simulated Telegram routing. The desktop UI and live delivery are unverified. |
| Receive reminders | Start with Telegram for personal reminders. Work reminders require iMessage and are held without it. |

## Connect your phone

These live setup instructions are for a **Mac host**. On Windows, use the offline preview above.

Finish [Quickstart, Part B](docs/QUICKSTART.md) **through step 3** first. Keep jobs paused while you connect.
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
   confirmation and no chat answer ([details](SECURITY.md#what-ruby-is-designed-to-do)).
5. **Chat works but no reminders?** That's expected while jobs are paused. Check your model and sources, then
   follow [Quickstart steps 4–5](docs/QUICKSTART.md) to resume only the jobs you want and separately opt into live
   reminders. Max alone never enables delivery. See [how to pause or roll back](docs/RECOVERY.md).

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
  "chat_guid": "iMessage;-;+12025550123",
  "chat_rowid": 42,
  "allowed_sender": "+12025550123",
  "plain_owner": false
}
```

Replace the three conversation values together. The sender must exactly match the handle in the GUID.
Only after verifying the recipient, set `enabled` to `true` and reload the Ruby gateway. Reply directly to a Ruby
message rather than sending a standalone command. An enabled binding makes iMessage primary; this example requests
no fallback. **Disabled does not mute Telegram** if Telegram is configured. Work messages never fall back to Telegram.
See the [binding rules](core/ruby/imsgcore/config.py). Neither channel was tested with real accounts for this beta.

## Choose how closely Ruby follows up

Open **Ruby Controls → Today**. Start with **Balanced**. Move the slider toward **Quiet** for fewer interruptions or
toward **Max** for closer follow-up.

![Today shows the current level, pause controls and support slider](docs/images/today-level-slider.png)

| Level | Best for | Weekday / weekend daily limit |
| --- | --- | --- |
| Quiet | Long stretches of focus | 4 / 2 |
| Balanced | Everyday reminders | 8 / 4 |
| Active | Busy days | 12 / 6 |
| Close | More frequent checks in the evening and on weekends | 12 / 6 |
| Max | Time blocks and agreed check-ins | 16 / 8 |

These are ceilings, not targets. On Max, Ruby reserves four weekday messages (two on weekends) for your plan and
check-ins. Startup limits can be lower.

### Try Max just during work hours

1. Under **When is Ruby on?**, choose your start and end times (New York time in this beta).
2. Leave the slider on **Balanced**. Under **Advanced → Day by hour**, use **+** to set weekday hours from 9 am to 5 pm
   to **Max**. Leave weekends alone.
3. Select **Review changes**, check the hours and limits, then select **Confirm**. Look for **Settings loaded** after
   Ruby checks again.

![Weekday and weekend start and end times](docs/images/when-is-ruby-on.png)

![Max on weekday working hours with Balanced elsewhere](docs/images/max-custom-hours.png)

![Schedule and limits ready for confirmation](docs/images/review-and-confirm.png)

Need a break? Choose a duration and **Pause**, or **Stop for today** until the next day's start. A higher level never
overrides a pause.

### Track a goal

Open **Goals**, enter a title and why it matters, then select **Review new goal** to check it before saving.

![Three example goals and the new goal form](docs/images/goals.png)

Screenshots show the plugin in an isolated demo with fictional data.

## Choose tone and detail

Max changes how often Ruby follows up, not how much she says. For frequent but short check-ins, choose **Max** and
**Brief**.

**Tone.** In **Today → Advanced → Follow-through style**, choose a **Tone**, then **Review changes** and **Confirm**.
Choose **Default** and save again to undo. Examples of the same reminder (not fixed scripts):

| Tone | Use it to | Example |
| --- | --- | --- |
| Default | Let Ruby choose the wording | "Your call starts in 10 minutes. Want to review your notes?" |
| Brief | Aim for one short sentence | "Call in 10 minutes." |
| Direct | Lead with the action | "Review your notes now. The call starts in 10 minutes." |
| Gentle | Keep it warm and low-pressure | "You've got 10 minutes before your call if you'd like a moment to prepare." |

**Check-ins.** In the same section, **Check-ins** sets how Ruby asks whether a planned task is done:

- **Adaptive** (default): "How did <task> go? All done?", with a short reply hint only when it helps.
- **Conversational**: the same question, never a reply menu.
- **Quick replies**: the `done · +30 · later · skip` menu every time (plus `tomorrow` once you've accepted the plan).

Select **Review changes**, then **Confirm**. Reply done, +30, later or skip in any style; short answers such as
"finished" or "give me another half hour" work too. A plain "yes" never marks a task done; reply done. If Ruby can't
use the saved settings, it falls back to Quick replies. Check-ins change wording only.

**Detail in check-ins and daily briefings.** Open **Steering**, add a line such as "Lead with the deadline. Give me
just the next step." or "Tell me why this matters today, then suggest one next step.", select **Review changes** and
confirm. Check that Steering is active; saving the text alone does not turn it on.

**Detail in chat replies.** Tell Ruby in the conversation, for example "Keep answers to one sentence unless I ask for
more". For a lasting preference, add the wording to the Ruby profile's `SOUL.md` without replacing its existing
instructions, then start a new chat.

Tone and Steering guide the model. They don't change permissions, quiet hours or message limits, and proactive
messages keep their length limits, so ask in chat for a longer explanation.

## New in Beta 3

These features were tested with the offline synthetic suites only; real accounts, real models and live delivery were not
part of those runs. You can try them in a throwaway home with
[Quickstart, Part A, steps 7–9](docs/QUICKSTART.md#part-a-practice-in-a-throwaway-hermes-home). All examples below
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

Ideas results in Ruby Controls (such as the morning summary and the bill check) and the brief's commitment lines are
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
  See [Quickstart, Part B, step 3](docs/QUICKSTART.md#part-b-your-real-ruby-profile-still-in-practice-mode).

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
  (`core/config/*.example.json` lists the keys). The model client refuses public and DNS hosts other than
  `localhost`; there is no cloud fallback.
- Ruby's validator drops any line that claims Ruby did something itself ("I booked ..."), looks like a credential,
  names a street address, or breaks the lane rules. The [demo](demo/README.md) shows one such line being dropped.
- Lanes: every item is `personal`, `business`, `work` or `ruby`. `work` (shown as WORK) is the strictest: its text is
  never written to another lane's stores, unmapped notes fall into it, and a message built from any WORK record goes
  out over iMessage only; without an iMessage binding it is held, never sent over Telegram.
- Going live is a separate, explicit step (`rubyctl.py mode pilot`, or `install --live`), with low caps at the start
  and automatic fallback to practice mode on safety violations. Details: [core/README.md](core/README.md).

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

## Optional connections and limitations

- **Hosted connectors (experimental).** [Optional setup](docs/CONNECTORS.md) for Gmail,
  Google Calendar and read-only Todoist through Hermes. No Google Contacts or separate sign-in in Ruby.
  The default mail reader still uses the Apple Mail index.
- **Proactive Google brief (Beta 4, off by default).** An [opt-in brief](docs/CONNECTORS.md#google-proactive-brief-beta-4-opt-in-off-by-default)
  of Gmail and primary-calendar counts in fixed sentences, shown only in your own private terminal. Installing
  Ruby does not enable it; you create `google_brief.json` yourself. It never sends, drafts or changes anything,
  and read-only demo checks verified combined brief composition. macOS and Linux only; on Windows it refuses and reads nothing.
- **Ollama, LM Studio and other OpenAI-compatible model servers.** Ruby's model client expects a llama.cpp router
  (`GET /models`, `GET /slots`, `POST /v1/chat/completions`). Other runtimes were not tested; with the default
  settings Ruby reports them `offline`. Without any model Ruby still runs in practice mode and records no-model
  ticks.
- **Apple Calendar, Reminders and Apple Maps travel times.** These need the separate [Almanac Mac app](https://github.com/AtlasOmnia/almanac#build-and-try-it),
  not distributed with Ruby. On Mac, choose each in [Controls → Choices → Almanac](docs/PROVIDERS.md#almanac-on-macos).
  Without it, omit `reminders` and `travel`, and omit `calendar` unless using
  the Google Calendar connector. An unavailable configured calendar skips the tick.

## Repository layout

```
core/        Ruby itself: the `ruby` Python package, rubyctl.py (install / status / modes / recovery),
             cron entry scripts, the ruby_feedback Hermes plugin, example configs, tests
controls/    Ruby Controls: an optional Hermes desktop plugin (control board + authenticated backend)
demo/        An offline, synthetic morning-brief demo (sends nothing)
docs/        QUICKSTART.md, RECOVERY.md, WINDOWS.md and the screenshots above
```

Component documentation: [core/README.md](core/README.md) and [controls/README.md](controls/README.md).

## License, security and contributing

Ruby for Hermes is released under the [MIT License](LICENSE). Hermes and other software Ruby works with keep their own
licenses. One test-only file, `core/tests/fixtures/calendar_executor/protocol.py`, is a copy from a separate project
whose upstream license is still being confirmed; see [its README](core/tests/fixtures/calendar_executor/README.md).

Please report vulnerabilities privately; see [SECURITY.md](SECURITY.md). For development setup, the offline test
commands and the rules for test data, see [CONTRIBUTING.md](CONTRIBUTING.md).