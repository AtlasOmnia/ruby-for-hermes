# Ruby for Hermes

Ruby is a personal assistant that checks in **without waiting for you to ask**. It runs on your computer in its own Hermes profile. You choose what it can see, when it can interrupt you and where messages go.

Here’s the morning brief from the [offline demo](demo/README.md):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

Ruby hasn’t paid the bill. It’s telling you what needs attention. A new installation starts in practice mode with scheduled checks paused, and you don’t need Hermes to try the demo.

**Start here:** [Try the demo](#try-ruby-without-connecting-anything) · [Install Ruby](#install-or-update) · [Choose connections](#what-can-i-connect) · [Browse the wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki)

**Tried Ruby?** [Leave quick feedback](https://github.com/AtlasOmnia/ruby-for-hermes/issues/new?template=1-quick-feedback.yml). It takes about a minute, every field is optional, and good or bad both help.

**Current version: Beta 15.5 source preview.** Use Ruby and feedback plugin 0.25.5 with Controls 0.15.5, all from [`main`](https://github.com/AtlasOmnia/ruby-for-hermes/archive/refs/heads/main.zip). The files under Releases are older and no longer get fixes. [What changed in each version](CHANGELOG.md)

**New in Beta 15.5:** Critic-hardened reliability & safety release across the Beta 15 autonomy stack — wires real **Hands v2** protocol validation and honest `staged -> dispatched/executed/failed` action lifecycles with trusted approval & upgrade-safe SQLite migration (`autonomy_engine.py`, `autonomy_adapters.py`), fixes Hermes CLI `-q` flags and atomic local-day run/spend caps + full CSV secret scanning (`research_worker.py`), enforces `collectors.config.load()` planning firewall on overnight scans and real bill history/renewal filters (`dream.py`), delivers verified-channel `(channel, sender_id)`-bound chat commands through canonical `ruby.goals` (`chat_controls.py`, `ruby_feedback`), and hardens GLiDE 9B relative due/start times, restricted-item scrubbing & escalation, and Controls `0.25` threshold option (`glide_triage.py`, `plugin.js`). [What changed](CHANGELOG.md).

**New in Beta 15.4:** Adds **3-tier context store eviction** ("room for what matters", closing #46 — `done`/`not_useful` items yield first, and high-priority `commitment`s can evict unprotected low-priority items from the busiest source without writing deletion tombstones) and **verified-channel preview → confirm chat commands** (`core/ruby/chat_controls.py`) for editing Ruby settings and goals directly from Telegram, iMessage, or the Nous iOS app. [What changed](CHANGELOG.md).

**New in Beta 15.3:** Upgrades the opt-in **Local GLiDE 9B triage tier** (`glide_triage.py`, `judge_tick.py`) to **per-task selection**: scores each visible item individually with companion context and passes the winning `selected_ref` to the writer model when escalating (still off by default). [What changed](CHANGELOG.md).

**New in Beta 15.2:** Opt-in **Local GLiDE 9B triage tier** (`controls/triage_mode.json`, `rubyctl triage`, and **Setup → Local GLiDE 9B triage tier** in Ruby Controls) — off by default. Scores visible check-in items locally (~230 ms on RTX 5070 Ti) and short-circuits quiet checks before calling your main/cloud model, with configurable threshold (default `0.20`) and `fail_open` safety fallback. [What changed](CHANGELOG.md).

**New in Beta 15.1:** Wires the Beta 15 opt-in engines into Ruby's live runtime loop (`tick.py` and `dream.py`), adds inbound natural-language overload adaptation on replies (`feedback.py`), and adds live execution adapters (`autonomy_adapters.py`) for local drafts (never auto-sends), `ruby-hands` tasks/calendar dispatch with undo, and read-only browser legwork. Everything remains off by default. [What changed](CHANGELOG.md).

**New in Beta 15:** Four opt-in autonomy settings — all off by default until you switch each one on in Ruby Controls (or via `rubyctl`): **Model-first check-ins** (stop sentence-stripping on personal items, configurable 320/600/800-char length, optional related second item), **Background research & deliverables** (read-only research worker with daily run/spend caps that writes cited `report.md` + `result.csv` directly), **Adaptive goals & living routines** (bounded temporary routine exceptions and lighter restart steps that automatically restore your base schedule), and **Scoped execution & opportunity discovery** (per-capability permission tiers with pre-action risk review, undo ledger, and background scanners for bill spikes, renewals, and price targets). Hard privacy, work-lane, secret, and no-auto-send boundaries always stay on in code. [What changed](CHANGELOG.md).

**New in Beta 14.1:** The [context store](docs/CONTEXT.md#item-limit) can take more than 500 items if you raise its limit; the default is unchanged. [How to update](docs/USER-GUIDE.md#beta-141-changes).

**New in Beta 14:** Goal help, in three optional parts that stay off until you turn each one on: a check when you add or edit a goal, one fact about a goal from your own numbers, and an offer of legwork that waits for your yes. Ruby starts nothing herself. [How it works](docs/USER-GUIDE.md#goals-and-routines) · [How to update](docs/USER-GUIDE.md#beta-14-changes).

<a name="new-in-beta-3"></a>

## What Ruby can do

| Ruby can… | How it works | To start |
| --- | --- | --- |
| **Check in when something needs you** | Looks at your tasks, calendar, bills and other sources during the hours you set, then decides whether one message is worth it. It checks every 30 to 90 minutes on weekdays, less often on some evenings and weekends, depending on [the level you pick](#change-how-much-ruby-speaks-up). | Connect a source and a model, then resume the paused jobs |
| **Send daily messages** | A morning brief, a midday check and a wrap-up. The brief also lists dated commitments for [today and the week ahead](docs/USER-GUIDE.md#deadlines-and-commitments-in-the-morning-brief). A [separate day plan](docs/USER-GUIDE.md#turn-on-the-day-plan) proposes times, checks in on them, and adds them to a calendar only if you reply `go`. | Off. [Turn them on](docs/USER-GUIDE.md#daily-messages-and-the-day-plan) in a terminal. The day plan works with [any one task list that meets the minimum](docs/USER-GUIDE.md#day-plans-with-any-task-list); a calendar is optional. The optional [`ruby-calendar` profile](docs/CALENDAR.md) is included for Google writes; set it up in Controls or a terminal. Tested with a stand-in for Google, not a real account |
| **Move a task to a better day** | [Suggests a new due day](docs/USER-GUIDE.md#day-suggestions) for a task. Reply `go` to accept, and undo within 24 hours. | Any connected list whose tasks have due dates, at the Active level or higher. Ruby changes the date only in Todoist, with the optional [`ruby-hands` profile](docs/USER-GUIDE.md#set-up-ruby-hands-todoist-changes); for other lists she names the day and you change it there |
| **Look up event dates on the web** | You read the [exact search words](docs/USER-GUIDE.md#web-lookups-for-events-optional-ruby-prep-profile) before anything is sent. Answers are marked “From the web, not verified”. | Active level or higher, the optional `ruby-prep` profile, and [their own switch](docs/USER-GUIDE.md#day-plans-with-any-task-list) (`rubyctl.py lookups on`) |
| **Prepare for a deadline or meeting** | [Prep work](docs/MISSIONS.md) builds a checklist, comparison or meeting packet from material you choose. It can also write [short briefs](docs/BETA8.md) before your personal meetings. You read the result on Ruby’s computer. | Off until you turn it on |
| **Compare quotes you already have** | You enter the quotes, your budget and the date you need it. Ruby adds up each total, asks for anything missing and lists what fits, cheapest first. [See an example](#compare-quotes) | Ruby Controls and one optional scheduled job. Nothing starts until you select **Start** |
| **Keep goals and routines** | Track a goal and its steps, or schedule a [routine](docs/USER-GUIDE.md#goals-and-routines) such as a bill check. Routine results appear in Ruby Controls, not as messages. | Goals are on in a new install. You add routines yourself |
| **Catch bills and deadlines** | Watches due dates in your task list, your calendar and a [bills file](docs/USER-GUIDE.md#keep-a-bills-file) you can keep yourself. It also sees new mail, and may mention a bill it spots there. An optional [deeper mail search](docs/USER-GUIDE.md#find-bills-youve-already-opened) looks for bills and renewals you’ve already opened or filed. | Connect any one of these, and a model. The deeper search is off by default and works only with Apple Mail (Mac) so far |
| **Think ahead overnight** | Sorts what it learned that day and ranks tomorrow’s items. Optional overnight ideas list things you may want ready, and you [mark each one useful or not](docs/USER-GUIDE.md#review-rubys-overnight-ideas). Ruby doesn’t send these ideas. | Needs a model. Overnight ideas are a separate setup |
| **Learn from your reactions** | [Rate a message](#rating-rubys-suggestions) with an emoji, a short reply or a button. You can also set [lasting corrections](docs/USER-GUIDE.md#corrections-ruby-keeps) from the terminal, such as nothing before 8 on weekdays. | Works on supported channels and in Ruby Controls |
| **Tell you when it has stopped** | The [check monitor](docs/USER-GUIDE.md#get-an-alert-when-checks-stop) sends one alert if Ruby’s scheduled checks stop running. | Off until you turn it on |

Ruby doesn’t buy, book, pay or reply to anyone for you. It changes a task or puts a plan on your calendar only after you reply. Once you accept a day plan, your check-in answers move its calendar blocks, and one you don’t answer can move later that day.

## Try Ruby without connecting anything

Download and extract the [current source](https://github.com/AtlasOmnia/ruby-for-hermes/archive/refs/heads/main.zip). Open a terminal in the folder containing `demo` and `core`. The demo uses fictional data, sends nothing and needs no accounts, model or Hermes profile.

**Mac or Linux** with Python 3.11 or newer. Check with `python3 --version`: the one that comes with your system can be older, and the demo then ends with `DEMO FAILED`.

```sh
python3 -B demo/sample_briefing.py --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
```

Look for `DEMO OK` and `messages sent: 0`.

### Try Ruby on Windows 11

In PowerShell with Python 3.14 installed:

```powershell
py -3.14 -m venv .ruby-demo
.\.ruby-demo\Scripts\python.exe -m pip install tzdata
.\.ruby-demo\Scripts\python.exe demo\windows_smoke.py
```

Installing time-zone data needs internet access. The test runs offline. Look for `SMOKE OK`.

### More offline examples

These run from the source folder on **Mac or Linux**, separately from an installed Ruby. They use invented records and send, book and buy nothing.

<a name="try-the-beta-9-simulator"></a>

**Practise approving an action.** You’ve booked a hotel for $1,047 and find the same stay for $861. Ruby refuses to cancel the first booking until the second is confirmed, and each step needs its own approval. The walkthrough also shows how Ruby checks an order after a lost reply instead of placing it twice. [Make the decisions yourself](core/docs/design/beta9-simulation.md)

```sh
(
  cd core || exit 1
  SIM=$(mktemp -d "$HOME/ruby-practice.XXXXXX") || exit 1
  printf 'Practice folder: %s\n' "$SIM"
  python3 -B -m rubysim --sim-dir "$SIM" init &&
  python3 -B -m rubysim --sim-dir "$SIM" demo
)
```

Delete the practice folder it prints when you’re finished.

<a name="try-follow-through-in-beta-102"></a>

**See how Ruby follows up.** In the first example a deadline moves forward, so Ruby flags the change and puts that task first. In the second, a chat message claiming a key was handed over counts as a report, not proof. It also loses a delivery receipt, tries again and still records one delivery.

```sh
(
  cd core || exit 1
  python3 -B -m examples.followthrough_scope_demo &&
  python3 -B -m examples.followthrough_trial_demo
)
```

## Install or update

| Computer | Guide |
| --- | --- |
| Windows 11 | [Windows guide](docs/WINDOWS.md), a practice preview |
| Linux or Docker | [Linux guide](docs/LINUX.md) |
| Mac | [Quickstart](docs/QUICKSTART.md) |

[Ruby Controls](controls/README.md#install--rollback) is the settings page in Hermes Desktop. You install it separately, and it doesn’t run Ruby by itself. Going live is a separate step you take when practice looks right.

**To update**, run these from the new source folder, in this order, with `HERMES_PY` set as in the [quickstart](docs/QUICKSTART.md#before-you-start):

```sh
"$HERMES_PY" core/rubyctl.py upgrade --dry-run
"$HERMES_PY" core/rubyctl.py upgrade
"$HERMES_PY" core/handsctl.py upgrade      # only if you installed ruby-hands
"$HERMES_PY" core/prepctl.py upgrade       # only if you installed ruby-prep
```

Then reinstall Ruby Controls, which has no in-place upgrade, and restart the Hermes gateway for the `ruby` profile. An update keeps your mode, settings and paused jobs. [Full steps](docs/USER-GUIDE.md#upgrading) · [If it ends with `VERIFY FAILED`](docs/USER-GUIDE.md#if-verify-fails-after-an-upgrade)

<a name="change-rubys-time-zone"></a>

## Using Ruby Controls

![Ruby Controls Home with a daily timeline and suggestions](docs/images/controls-home.png)

| Go here | To do this |
| --- | --- |
| **Home** | See today’s timeline, rate messages, pause Ruby or make a temporary change. New users can [choose a time zone, a first goal and topics](docs/USER-GUIDE.md#give-ruby-a-starting-point). |
| **Schedule** | Choose active hours, your [time zone](docs/USER-GUIDE.md#change-rubys-time-zone) and how much Ruby speaks up. |
| **Goals & routines** | Set a goal, [compare quotes](#compare-quotes), create a routine, review overnight ideas or prep work. |
| **Style** | [Choose tone and detail](docs/USER-GUIDE.md#choose-tone-and-detail), and tell Ruby what to bring up or leave alone. |
| **Setup** | Check what’s working and manage connections. |

[See all five screens and examples](docs/USER-GUIDE.md#using-ruby-controls)

## Compare quotes

Say you need twelve task chairs by March 20 and can spend up to $1500. You already have three quotes. Type them into Ruby Controls:

| Vendor | Goods | Delivery | Tax | Arrives |
| --- | --- | --- | --- | --- |
| Alder Supply | 1250.00 | 60.00 | 104.80 | March 12 |
| Birch Works | 1180.00 | 95.00 | *not stated* | March 18 |
| Cedar & Co | 1050.00 | 0 | 84.00 | March 28 |

Ruby doesn’t guess the missing tax. The comparison shows **Needs your answer** and waits. You ask Birch Works, enter 98.50, and get this result:

> 1. **Birch Works:** 1373.50 USD in total, arrives March 18
> 2. **Alder Supply:** 1414.80 USD in total, arrives March 12
>
> Left out: **Cedar & Co**, 1134.00 USD in total. It arrives too late.

Each line also shows the date of the quote it came from. If a vendor sends a new price, choose **Revise a quote…** and Ruby ranks them again. You decide which one to take, if any.

**To start one**

1. In Hermes Desktop, open **Ruby Controls → Goals & routines → Goals**. Under your goals, find **Compare quotes** and select **New comparison**.
2. Enter your limits and 2 to 10 quotes, then select **Save draft**.
3. Select **Review and start…**, read what Ruby may use and when it stops, then select **Start**.
4. If the page says Ruby’s scheduled checks are off, turn them on once. Run this in the source folder, with `HERMES_PY` set as in the [quickstart](docs/QUICKSTART.md#before-you-start). On Windows or in Docker, use the [command in the guide](docs/USER-GUIDE.md#compare-quotes).

   ```sh
   "$HERMES_PY" core/rubyctl.py missions enable
   ```

Ruby takes one step about every 10 minutes, during the hours you set. The example above takes three steps, plus the time you need to answer. It also works in practice mode, and it needs no AI model.

**Good to know**

- **It isn’t a goal.** A goal is something you keep track of yourself, with steps and notes. Ruby can use it when planning your day, but adding one doesn’t set Ruby to work on it. A comparison is one small job with an end: Ruby works only on the quotes you typed in, until there’s a result, your stop date passes or the number of checks you allowed is used up. You can link a comparison to a goal, but Ruby never changes the goal or marks it done.
- **It’s this one job, not a general assistant that works on its own.** Ruby doesn’t search for vendors, read quote files or emails, negotiate or order. It compares total price and arrival date, not quality, and it doesn’t convert currencies.
- **Your quotes stay with Ruby.** Comparing uses no web search and no AI model, and Ruby sends no message about it. The quotes are saved in Ruby’s own database, on the computer that runs Ruby. Closed and cancelled comparisons stay there; the page has no delete button.
- **If you already use Ruby,** updating starts nothing and changes none of your goals or settings. The scheduled job is the one [prep work](docs/MISSIONS.md#running-on-a-schedule) uses: if yours is already on, skip step 4. Turning the job on doesn’t turn on prep work, but prep work you had already turned on will run too. `missions disable` stops the scheduled steps of both.

[Full steps and what each status means](docs/USER-GUIDE.md#compare-quotes)

## Change how much Ruby speaks up

1. Open **Ruby Controls → Schedule**.
2. Under **How closely should Ruby keep up with you?**, pick a card. **Balanced** is a good start.
3. Press **Save** in the bar at the bottom. Ruby uses the new level from its next check.

| Level | What Ruby looks for | Most texts, weekday / weekend day | Questions a day | Day suggestions |
| --- | --- | --- | --- | --- |
| Quiet | Only something time-sensitive or a decision needed today | 4 / 2 | 1 | No |
| Balanced | Something that clearly needs you soon | 8 / 4 | 1 | No |
| Active | A few days ahead, including things you keep putting off | 12 / 6 | 2 | Yes |
| Close | One open item to move forward on most checks | 12 / 6 | 3 | Yes |
| Max | The most useful thing to ask about or offer, whenever there is a reason to | 16 / 8 | 3 | Yes |

- These are ceilings, not targets. The day’s first morning brief, first day plan and first digest come on top, and about a quarter of the limit is kept for check-ins and urgent events. If Ruby goes live on the day you install it, it sends at most two messages that day.
- Its own suggestions and questions are at least an hour apart unless an event starts within the hour or it is time to leave.
- To use Max only at some hours, add a Max time under **Busier or calmer times**. To use it for a while, choose **Stay close** on **Home**.
- No level gives Ruby a new permission, turns on live messages or overrides a pause.

[What each level does](docs/USER-GUIDE.md#what-each-level-does)

## Rating Ruby’s suggestions

If Ruby reminds you to return a library book, react to the message or reply “That was helpful” on a supported channel. If the channel only sends the alert, open **Ruby Controls → Home → Feedback → Review outputs** and choose **Useful** or **Not useful**. You can change your rating later, and a rating never approves an action. **Not useful** also keeps that topic quiet for 14 days. In practice mode only posted digests are added, because nothing else is sent. [How feedback works](docs/INTEGRATIONS.md#was-a-suggestion-helpful)

![Feedback in Ruby Controls with fictional suggestions](docs/images/feedback-preview.png)

## What can I connect?

Start with one source, such as your tasks. Then decide whether you want Ruby to use a model and whether you want messages. **Connecting a task list doesn’t give Ruby permission to change it.**

You don’t need a Mac or an Apple app for personal, business or work messages. Work on a new private channel needs your explicit service/destination confirmation in [Ruby Controls](docs/USER-GUIDE.md#work-messages-on-private-channels); local-only items still require iMessage. Options that need a Mac are marked **(Mac)**. [What works on your computer](#where-ruby-runs)

| I want Ruby to… | My options | What to know |
| --- | --- | --- |
| See my tasks | [Todoist](docs/INTEGRATIONS.md#gmail-and-todoist), [TickTick](docs/TICKTICK.md), [Hermes Kanban](docs/PROVIDERS.md) or Apple Reminders (Mac) | Use one at a time, and remove the others if you copy the example settings file. TickTick and Kanban are read-only. Kanban cards count as work; allow work on the exact private destination to receive their text. Without permission Ruby leaves them out, not your personal reminders. Day plans work with any one of them ([what a list must provide](docs/USER-GUIDE.md#day-plans-with-any-task-list)). Ruby changes dates only in Todoist and, with its own permission, Apple Reminders. |
| Plan around my calendar | [Google Calendar](docs/CONNECTORS.md) or Apple Calendar (Mac) | Google access is experimental and read-only, and [some accounts refuse every read](docs/CONNECTORS.md#if-google-reads-fail-with-data_use_restricted). Apple Calendar and Reminders need a Mac; Ruby reads them [itself](docs/PROVIDERS.md#apple-calendar-and-reminders-without-almanac-mac), with no extra app. [Almanac](https://github.com/AtlasOmnia/almanac), a separate app, is needed only for Apple Maps travel times, which can send locations to Apple Maps. Without it, travel times are a backup estimate from public OpenStreetMap services. |
| Check email | [Gmail](docs/INTEGRATIONS.md#gmail-and-todoist) or Apple Mail (Mac) | The Gmail reader sees unread inbox subjects, not bodies. Its privacy category covers the whole account, so choose `work` for a mixed one. The Apple Mail reader covers the accounts set up in that app (Google accounts there haven’t been tested), and also reads message text unless you turn that off. |
| Read notes | Any folder of Markdown files, including an Obsidian vault; Apple Notes (Mac); Notion and Evernote, read-only through a Hermes sign-in; a Google Keep export, or Google Keep live for a Google Workspace address with a key from its administrator | Notes in folders you don’t map count as work. OneNote can’t be connected yet. See [notes setup](docs/NOTES.md). |
| Read bills | A local bills-register/v1 Markdown file | Choose and check the file in Controls → Setup. [How to write the bills file](docs/USER-GUIDE.md#keep-a-bills-file) |
| Read weather | Open-Meteo, worldwide, no account | Controls → Setup: search a city, choose a match and Celsius or Fahrenheit. [Weather and bills setup](docs/WEATHER-BILLS.md) |
| Know what I’ve told my other assistants | Your other Hermes profiles: the main, `business`, `work` and `work-email` ones are read if they exist, and more can be added in a [local file](core/config/scan.example.json) | Works on a Mac or Linux. Ruby reads their conversations and memory notes, read-only. New setups include direct assistant chats from every app; existing settings stay unchanged until you choose the new mode in Controls → Setup → Conversations. In groups that mode reads only the messages Hermes saved as sent by you, and the replies to them. [What it reads](docs/USER-GUIDE.md#what-ruby-reads-from-your-chats). [Name the profile that holds your work](docs/USER-GUIDE.md#use-your-own-hermes-profile-names) so Ruby treats it as work. |
| Decide what’s worth mentioning | A [local model](docs/LOCAL-INFERENCE.md) (llama.cpp, Ollama, LM Studio, vLLM) or your [Hermes model](docs/HERMES-MODEL.md) | Ruby never switches models by itself. A Hermes model needs your sharing approval and spending limits, and check-ins never send it work or local-only items. |
| Send me personal or work messages | [Telegram, Discord, Matrix or iMessage (Mac)](docs/USER-GUIDE.md#work-messages-on-private-channels) | Work on a new private destination is off until you confirm the service/employer warning. Discord/Matrix are one-way; Matrix encrypted rooms are refused. No real-service qualification was run. iMessage is unchanged: sending uses the separate `imsg` command; replies and reactions use the included, opt-in `ruby_imsg` plugin. Both need a Mac. [Set up iMessage](docs/IMESSAGE.md). |
| Alert me without the details | A [Hermes home channel](docs/PROVIDERS.md#inbox-notifications-through-hermes), such as Discord, Matrix or WhatsApp | One fixed alert for personal suggestions, which you read on Ruby’s computer. Everyone in a group channel can see it. |
| Speak through another assistant | The [host relay](docs/HOST-RELAY.md) | For a trusted assistant that already has a private chat with you. Off by default. While it’s set up, it is Ruby’s only way to send messages. Set up in Ruby Controls with a confirmed person and chat (Telegram, Discord or unencrypted Matrix), it also carries day plans and Max support; a relay set up only in a terminal stops them. |

### How to choose a connection

Open **Ruby Controls → Setup → Connections**, select **Change**, pick an option, then **Review choice → Confirm**. TickTick has its own short form there. Ruby lists only what your Hermes profile already offers and never asks for a password. The **Full messages and work** card shows the destinations and permission separately. Telegram’s bot is still set up outside this page; Discord/Matrix use the enabled Hermes profile home channel. Gmail and Todoist are set up outside this page.

> **Before you choose a Hermes model or alerts alone:** those choices can stop the morning brief and other daily messages, day planning and Max support. A fixed alert beside a qualifying full-text channel no longer stops what that channel supports. With a Hermes model, the daily messages can still run through the [host relay](docs/HOST-RELAY.md). Kanban and a Hermes model also stop the overnight run, though you can [allow the model separately](docs/HERMES-MODEL.md#the-overnight-dream-off-by-default). A Hermes model also stops Ruby reading your other assistants’ conversations. Keep your current setup if you rely on those features.
>
> **Going back to Telegram or iMessage after the alerts** takes two steps in the alert’s row: **Turn off**, then **Send normal messages again**.

Disconnecting stops Ruby using that choice. It never goes back to an older one by itself.

![Ruby Controls Setup showing status checks and connection choices](docs/images/controls-setup.png)

[Which connection should I use?](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections) · [Connect your services](docs/INTEGRATIONS.md) · [Detailed setup and commands](docs/PROVIDERS.md)

## Where Ruby runs

| Computer | What you can use | What to know |
| --- | --- | --- |
| Windows 11 | **Practice preview.** See a sample brief and simulated Telegram replies in the demo, and install Ruby in practice mode. | Live messages, real accounts and the Controls page haven’t been checked on Windows yet. Reading Hermes conversations, the action simulator and the private Google brief don’t work there. |
| Linux or Docker | Every option under [What can I connect?](#what-can-i-connect) that isn’t marked (Mac). Reading your Hermes conversations needs [Linux 6.2 or newer](docs/LINUX.md#conversation-scan-and-live-stores). | Mail access and live messages haven’t been tested on Linux. In the Hermes container, reading your conversations and look-up questions need [one extra setting each](docs/LINUX.md#prerequisites). |
| Mac | Everything in this README. | This is where Ruby gets the most use. See [what has been tested](#what-has-been-tested). |

Apple Calendar, Reminders, Notes and Mail, travel times and iMessage need Ruby to run on a Mac. Everywhere else, use the other options under [What can I connect?](#what-can-i-connect)

**If you copy the example settings file on Windows or Linux,** remove `reminders`, `travel` and the `apple` part of `notes`. Remove `calendar` and `mail` too, or replace each whole section with its [Google version](docs/CONNECTORS.md#ordinary-readers-unrestricted-responses-only). A calendar Ruby can’t read stops every check.

## What you need

| Part | Needed for | Included here? |
| --- | --- | --- |
| Hermes 1.0 or newer, and Python 3.11 or newer | Installing and running Ruby | No, install Hermes first |
| A local model server or a Hermes model | Deciding what to say. Without one, Ruby runs but doesn’t write check-ins | No |
| A Telegram bot, a qualifying Hermes Discord/Matrix private home channel, or `imsg` with the included `ruby_imsg` plugin for replies (Mac) | Personal messages; work needs exact-destination permission on new channels | No, [create a bot](docs/USER-GUIDE.md#telegram-start-with-a-private-chat) |
| [Almanac](https://github.com/AtlasOmnia/almanac) | Only for Apple Maps travel times (Mac). Ruby reads Apple Calendar and Reminders itself; without Almanac, travel times are an OpenStreetMap estimate | No, separate app |
| `ruby-hands` profile | Todoist changes you accept, and Apple Reminders day changes if you allow them | Yes, installed separately (`rubyctl.py hands install`) |
| `ruby-calendar` profile | Adding an accepted day plan to a separate Google calendar | Yes, optional [Controls or terminal setup](docs/CALENDAR.md), with complete owner-confirmed removal. Tested with a stand-in for Google, not a real account |
| `ruby-prep` profile and two web providers | [Web lookups](docs/USER-GUIDE.md#connect-a-web-search-provider) | The profile, yes. You choose the providers in Hermes, and they may need a key. It also needs a local model |
| Ruby Controls | The settings page in Hermes Desktop | Yes, [installed separately](controls/README.md#install--rollback) |

[All dependencies](DEPENDENCIES.md)

## Privacy and permissions

- **For a no-send trial, leave Telegram unconfigured and jobs paused.** Practice mode still reads the sources you connect, and its evening digest can post to a Telegram chat you set up.
- **Data can leave your computer** when you chat with Ruby through a hosted model, or choose a Hermes model for check-ins, a messaging service, a hosted account, weather, travel estimates or web lookups. [Exactly what goes where](SECURITY.md#network-access)
- **Work items stay strict.** Their text goes only to an explicitly allowed private destination (existing iMessage is unchanged), and check-ins never send it to a Hermes model: they leave work items out and check the rest. When the morning, midday and wrap-up messages run with a Hermes model (only through the host relay), they leave work items out too. If you chat with Ruby, the chat model you set in Hermes does see its recent open messages, including work ones.
- **You can stop Ruby at any time** with **Pause Ruby** on Home, or `stop` in its chat. [Stopping and rolling back](docs/RECOVERY.md)

[Safety defaults](docs/USER-GUIDE.md#safe-by-default) · [Report a security issue](SECURITY.md#reporting-a-vulnerability)

## What has been tested

Ruby is a beta. Its tests run offline with invented data and a scripted model, mostly on macOS. They have also run on Linux and Windows, but not for every update. One maintainer runs Ruby on a Mac, with messages over iMessage.

Quote comparisons were also run with invented quotes through Hermes’ own scheduler command on a Mac, Linux and Windows 11, in new and updated throwaway profiles. The page was checked in a browser on Mac and Linux, not inside Hermes Desktop.

The tests don’t cover real services: Telegram delivery, Todoist changes, home-channel alerts, Hermes Kanban, Almanac, web lookups, a signed-in TickTick account, a Hermes model from a live provider, the check monitor’s alert or the host relay. In a trial with a real local model and invented cases, Max often sent a message when silence was expected. That trial predates the current, calmer Max and hasn’t been repeated. [Testing limits](docs/USER-GUIDE.md#not-covered-by-this-betas-tests)

## More help

- [Wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki) · [Complete user guide](docs/USER-GUIDE.md) · [Troubleshooting](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Troubleshooting)
- [Core commands](core/README.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)
- [MIT license](LICENSE) · [Test fixture licensing note](core/tests/fixtures/calendar_executor/README.md)

Thanks to [@Thaeland](https://github.com/Thaeland), [@phoebsie](https://github.com/phoebsie), [@coffeetoddler](https://github.com/coffeetoddler) and [@hasid111](https://github.com/hasid111) for code, and to [@rpmalouin](https://github.com/rpmalouin), [@judah-hermes-agent](https://github.com/judah-hermes-agent) and [@Mimo314](https://github.com/Mimo314) for reports. The [changelog](CHANGELOG.md) credits each contribution.
