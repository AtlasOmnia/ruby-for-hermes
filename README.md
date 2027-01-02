# Ruby for Hermes

**Ruby checks in before you have to ask.** She looks at the tasks, dates and notes you connect, then decides whether something needs your attention or can wait. You choose her hours and where she can reach you.

Here’s a [sample morning brief](#try-ruby-without-connecting-anything):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

Ruby points out which bill needs you. She doesn’t pay it.

[Try the offline demo](#try-ruby-without-connecting-anything) · [Install or update](#install-or-update) · [User guide](docs/USER-GUIDE.md) · [Wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki)

<a name="new-in-beta-3"></a>

## What’s new in Beta 16.1

**[Spaces](docs/SPACES.md): ask Ruby for a tracker from your phone or start on your Mac.** Try “Track subscriptions with name, monthly cost and renewal date.” Ruby can also suggest a tracker in conversation.

- **From your phone:** Ask Ruby in chat. With [private chat links](docs/SPACES-MOBILE.md) set up, open Ruby’s link in the phone browser where you’re signed in to your Ruby dashboard. Review the layout and tap **Create space**. The link works once and expires after 15 minutes. Without links, Ruby can draft the layout in chat. Copy the description into **Ruby Controls → Spaces** on your Mac.
- **From your Mac:** Open **Ruby Controls → Spaces** on the Mac running Ruby. Pick a template or type or paste a description. Review the layout and select **Create Space**. On a new setup, [your first tracker](docs/SPACES.md#turn-it-on) needs no terminal command.

Chat alone can’t save a Space or read your entries. The layout builder works without an AI model. You can undo the latest edit or share a template with your title, field names and choices but no entries. Review and confirm each manual entry.

**[Tech News](docs/SPACES.md#tech-news): follow topics in one Space.** Run or schedule the [news worker](docs/NEWS-WORKER.md) to get headlines. Pick topics, save bookmarks locally or try the AI filter (some stories may be off topic). The optional morning brief stays in the Space and needs the worker’s `--inbox` option. **Refresh** queues a request for up to an hour. The worker can then fetch feeds and optional images even if daily updates and the brief are off.

**[Conversation Memory](docs/USER-GUIDE.md#conversation-memory): see how full Ruby’s chat is.** In Hermes Desktop, open **Ruby Controls → Setup** to choose how much of the conversation stays in view before Hermes summarizes older messages. This setting isn’t available in a browser. Checking model limits can load provider code.

Spaces is a Mac-hosted preview. Creating a tracker doesn’t turn on browser access, feeds or automatic updates. The [mobile link setup](docs/SPACES-MOBILE.md#before-you-start) uses Hermes 1.1.2, a dedicated Ruby dashboard, private HTTPS and an approved sign-in.

## Let your AI assistant help set up Ruby

Copy this into your assistant. It can start with a plan even if it can’t inspect your computer.

```text
Help me set up Ruby for Hermes from https://github.com/AtlasOmnia/ruby-for-hermes.
Read AGENTS.md there first. Ask what I want Ruby to do and which apps I use.
With my permission, check which connections are available to Ruby without reading my private records.
Recommend a practice setup and explain what it can read, change or send.
Wait for my approval before installing or changing anything. Start new installs with jobs paused.
If Ruby is already installed, preserve my settings and schedule.
Ask separately before accessing real data, spending money or sending a message.
```

[Read the setup instructions for assistants](AGENTS.md) · [Connect your own services](docs/INTEGRATIONS.md)

## What Ruby can do

| When you’re thinking… | How Ruby helps | What to set up |
| --- | --- | --- |
| “What needs me today?” | Get a morning brief, a midday update and a weekday wrap-up. Include due dates from a [bills file](docs/USER-GUIDE.md#keep-a-bills-file). | [Daily messages](docs/USER-GUIDE.md#daily-messages-and-the-day-plan) start off. Enable them in a terminal. Sending needs live mode, a model, a connected source, a compatible channel and the Tick job running. |
| “Can this wait until tomorrow?” | Ruby can [suggest a new due day](docs/USER-GUIDE.md#day-suggestions) for a Todoist task. She doesn’t know how busy that day is. With Hands set up, reply `go` to move it and `undo` within 24 hours to reverse it. | Choose Active or higher. Todoist rescheduling starts at `practice`. Once eligible, choose `ask`. Practice mode stores suggestions without sending them. |
| “What should I have ready for this meeting?” | Get a checklist or [meeting packet](docs/MISSIONS.md) from material you choose. | Turn on prep work and review the result on Ruby’s computer. |
| “Am I making progress?” | Break a goal into steps or schedule a [routine](docs/USER-GUIDE.md#goals-and-routines) like a weekly bill check. | Add a goal or routine. Routine results appear in Controls. |
| “When is that event?” | Review the [exact search words](docs/USER-GUIDE.md#web-lookups-for-events-optional-ruby-prep-profile) before approving a lookup. Ruby labels web results as unverified. | Choose Active or higher, run the optional Prep profile with a local model and web providers, and turn on lookups. |

<a name="compare-quotes"></a>

**Which quote actually fits?** Say you need chairs by March 20. The cheapest supplier can’t deliver until March 28, and another left out tax. Start a comparison in Ruby Controls with the quotes, budget and deadline. Ruby asks for the missing tax rather than guessing, then lists the offers that fit, cheapest first. This needs an optional scheduled job. She doesn’t contact suppliers or place an order.

## Using Ruby Controls

![Ruby Controls Home with a daily timeline and suggestions](docs/images/controls-home.png)

<a name="change-rubys-time-zone"></a>
<a name="change-how-much-ruby-speaks-up"></a>

**Choose how often Ruby speaks up.** In **Schedule**, start with **Balanced** or choose **Quiet** for time-sensitive items and decisions needed today. Save your choice. You can pause Ruby from **Home** or send `stop` in her chat.

<a name="rating-rubys-suggestions"></a>

**Tell her what helped.** In **Home → Feedback → Review outputs**, mark a suggestion **Useful** or **Not useful**. The latter quiets that topic for 14 days. A rating never approves an action.

<details>
<summary>See how to rate a suggestion</summary>

![Feedback in Ruby Controls with fictional suggestions](docs/images/feedback-preview.png)

</details>

<a name="how-to-choose-a-connection"></a>

## What can I connect?

Start with one source. **Reading a task list doesn’t give Ruby permission to change it.**

| Source | What Ruby can use |
| --- | --- |
| Tasks | Choose one: [Todoist](docs/INTEGRATIONS.md#gmail-and-todoist), [TickTick](docs/TICKTICK.md), [Hermes Kanban](docs/PROVIDERS.md) or Apple Reminders on Mac. TickTick and Kanban are read-only. Kanban cards count as work. |
| Calendar and mail | [Google Calendar](docs/CONNECTORS.md) reads are experimental. Gmail supplies unread inbox subjects, not bodies. On Mac, Apple Calendar and Apple Mail are options. Apple Mail also reads message text unless you turn that off. |
| Notes and weather | Use Markdown files, an Obsidian vault or Apple Notes on Mac. Add [local weather](docs/WEATHER-BILLS.md) from Open-Meteo. |
| Messages | [Telegram, Discord, Matrix or iMessage (Mac only for iMessage)](docs/USER-GUIDE.md#work-messages-on-private-channels). Work details need an approved private destination. |

<details>
<summary>See the connection settings and which choices can disable features</summary>

> **Before you choose a Hermes model or alerts alone:** those choices can stop the morning brief and other daily messages, day planning and Max support. A fixed alert beside a qualifying full-text channel no longer stops what that channel supports. With a Hermes model, the daily messages can still run through the [host relay](docs/HOST-RELAY.md). Kanban and a Hermes model also stop the overnight run, though you can [allow the model separately](docs/HERMES-MODEL.md#the-overnight-dream-off-by-default). A Hermes model also stops Ruby reading your other assistants’ conversations. Keep your current setup if you rely on those features.

![Ruby Controls Setup showing status checks and connection choices](docs/images/controls-setup.png)

</details>

## Try Ruby without connecting anything

[Download the source](https://github.com/AtlasOmnia/ruby-for-hermes/archive/refs/heads/main.zip) and unzip it. On Mac or Linux, open a terminal in the folder containing `demo`. With Python 3.11 or newer, run:

```sh
python3 -B demo/sample_briefing.py --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
```

Look for `DEMO OK` and `messages sent: 0`. The demo uses fictional data and needs neither Hermes nor a model account. <a name="try-ruby-on-windows-11"></a> [Windows instructions](docs/WINDOWS.md)

<a name="more-offline-examples"></a>
<a name="try-the-beta-9-simulator"></a>
<a name="try-follow-through-in-beta-102"></a>

<details>
<summary>More offline demos: approvals and follow-through (Mac or Linux)</summary>

These run from the source folder on **Mac or Linux**, separately from an installed Ruby. They use invented records and send, book and buy nothing.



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



**See how Ruby follows up.** In the first example a deadline moves forward, so Ruby flags the change and puts that task first. In the second, a chat message claiming a key was handed over counts as a report, not proof. It also loses a delivery receipt, tries again and still records one delivery.

```sh
(
  cd core || exit 1
  python3 -B -m examples.followthrough_scope_demo &&
  python3 -B -m examples.followthrough_trial_demo
)
```

</details>

<a name="where-ruby-runs"></a>
<a name="what-you-need"></a>

## Install or update

**Beta 16.1 source preview:** use Ruby and the feedback plugin **0.26.1** with Controls **0.16.1** from [main](https://github.com/AtlasOmnia/ruby-for-hermes/tree/main). The packages under Releases are older and no longer get fixes. [Release history](CHANGELOG.md)

1. **Choose your guide:** [Mac](docs/QUICKSTART.md) · [Linux or Docker](docs/LINUX.md) · [Windows 11 practice preview](docs/WINDOWS.md). Ruby needs Hermes 1.0 or newer and Python 3.11 or newer. She runs in her own profile. For check-ins, connect a [local model](docs/LOCAL-INFERENCE.md) or a [Hermes model](docs/HERMES-MODEL.md).
2. **Start in practice mode.** New installs have scheduled jobs paused. Install [Ruby Controls](controls/README.md#install--rollback) separately for settings in Hermes Desktop. Controls alone doesn’t run Ruby.
3. **Already using Ruby?** Follow the [upgrade steps](docs/USER-GUIDE.md#upgrading), including reinstalling Controls and restarting Ruby’s gateway. Your settings, mode and paused jobs carry over.

## Privacy and permissions

- **For a no-send trial**, keep jobs paused and Telegram unconfigured. Practice mode can still read connected sources and its evening digest can post to Telegram.
- **Check which chats Ruby reads.** On supported systems she can read [conversations and memory notes in other Hermes profiles](docs/USER-GUIDE.md#what-ruby-reads-from-your-chats). Review the defaults before connecting work accounts.
- **Know what leaves your computer.** Hosted models, messaging, searches, travel estimates, weather and news can send data to other services. When you chat with Ruby, your chat model sees recent open messages, including work items. With Space links, your chat service and model see your dashboard address. Keep the sign-in private: it also grants access to other Hermes pages. [Network details](SECURITY.md#network-access) · [Plugin permissions](docs/PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup)
- **Choose what Ruby can change.** [Optional actions](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Opt-In-Autonomy) have separate permissions. After you accept a [day plan](docs/CALENDAR.md), an unanswered check-in can move a calendar block later that day. [Pause or roll back](docs/RECOVERY.md)

## What has been tested

The [Spaces browser tests](docs/SPACES-MOBILE.md#what-was-checked) used phone-sized Chromium on a Mac, not a physical phone. The tests didn’t follow a link from a real chat all the way through to saving a change. A standard-user Windows installation remains unverified. Offline tests don’t establish that your accounts or live delivery will work.

## More help

[Dependencies](DEPENDENCIES.md) · [Troubleshooting](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Troubleshooting) · [Give feedback](https://github.com/AtlasOmnia/ruby-for-hermes/issues/new?template=1-quick-feedback.yml) · [Report a security issue](SECURITY.md#reporting-a-vulnerability) · [Contribute](CONTRIBUTING.md)

[MIT license](LICENSE) · [Test fixture licensing note](core/tests/fixtures/calendar_executor/README.md)

Thanks to [@Thaeland](https://github.com/Thaeland), [@phoebsie](https://github.com/phoebsie), [@coffeetoddler](https://github.com/coffeetoddler) and [@hasid111](https://github.com/hasid111) for code, and to [@rpmalouin](https://github.com/rpmalouin), [@judah-hermes-agent](https://github.com/judah-hermes-agent) and [@Mimo314](https://github.com/Mimo314) for reports. The [changelog](CHANGELOG.md) credits each contribution.