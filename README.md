# Ruby for Hermes

Ruby is a personal assistant that checks in **without waiting for you to ask**. It runs on your computer in its own Hermes profile. You choose what it can see, when it can interrupt you and where messages go.

You need Hermes to install Ruby, but not to try the demo. A new installation starts in practice mode with scheduled checks paused.

Here’s the morning brief from the [offline demo](demo/README.md):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

Ruby hasn't paid the bill. It’s telling you what needs attention. If you want help planning your day, Ruby can offer a separate plan for you to review. You can also ask it to [prepare a checklist](docs/MISSIONS.md) before a deadline.

**Start here:** [Try the demo](#try-ruby-without-connecting-anything) · [Choose connections](#what-can-i-connect) · [Install Ruby](docs/QUICKSTART.md) · [Browse the wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki)

This page describes the **Beta 8 development preview**. [Personal meeting briefs](docs/BETA8.md), the new layout and the newer connection choices aren’t in the [Beta 5 download](https://github.com/AtlasOmnia/ruby-for-hermes/releases/tag/v0.1.0-beta.5).

## Try Ruby without connecting anything

Download and extract the [current source](https://github.com/AtlasOmnia/ruby-for-hermes/archive/refs/heads/main.zip). Open a terminal in the folder containing `demo` and `core`. The demo uses fictional data, sends nothing and needs no accounts, model or Hermes profile.

**Mac or Linux** with Python 3.11 or newer:

```sh
python3 -B demo/sample_briefing.py --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
```

### Try Ruby on Windows 11

In PowerShell with Python 3.14 installed:

```powershell
py -3.14 -m venv .ruby-demo
.\.ruby-demo\Scripts\python.exe -m pip install tzdata
.\.ruby-demo\Scripts\python.exe demo\windows_smoke.py
```

Installing time-zone data needs internet access. The test runs offline. Look for `SMOKE OK`.

**Ready to set it up?** Follow the guide for [macOS](docs/QUICKSTART.md), [Linux or Docker](docs/LINUX.md), or [Windows 11](docs/WINDOWS.md). Windows is a practice preview, not a verified live messaging setup. Installing the [Controls panel](controls/README.md#install--rollback) alone doesn’t run Ruby.

## What can I connect?

We tested the connection choices in Ruby Controls with fictional data. These tests did not send live messages. See the [connector notes](docs/CONNECTORS.md) for separate read-only checks.

Start with one source, such as your tasks. Then decide whether you want Ruby to use a model and whether you want messages. **Connecting a task list doesn’t give Ruby permission to change it.**

| I want Ruby to… | My options | What to know |
| --- | --- | --- |
| See my tasks | [Hermes Kanban](docs/PROVIDERS.md), [Todoist](docs/CONNECTORS.md), Apple Reminders | Kanban is read-only. Its cards count as work and stay out of Telegram, home-channel alerts and the Hermes model. Choosing it switches off existing Todoist and Reminders task sources. |
| Plan around my calendar | Google Calendar or Apple Calendar | [Google access](docs/CONNECTORS.md) is experimental and read-only. Apple Calendar, Reminders and travel times use [Almanac](https://github.com/AtlasOmnia/almanac), a separate Mac app. Travel estimates can send locations to Apple Maps. |
| Check email | Apple Mail on Mac or [Gmail through Hermes](docs/CONNECTORS.md) | The ordinary Gmail reader sees unread inbox subjects, not bodies. Google Calendar can include titles and locations. The privacy category applies to the whole account: choose `work` for mixed or sensitive accounts to keep that text out of Telegram and the Hermes model. The optional Google brief shows counts in a private terminal, not email contents in chat. |
| Decide what’s worth mentioning | [Local model](docs/LOCAL-INFERENCE.md) or [Hermes model](docs/HERMES-MODEL.md) | The default uses llama.cpp. The optional OpenAI-compatible local client doesn’t run regular model check-ins. Hermes model requests need separate sharing approval and limits. Work and local-only content stay out. |
| Prepare for a personal meeting | [Meeting briefs](docs/BETA8.md) | A local model and a scheduled check are required. Read the preview in a private terminal, not in chat. |
| Send me a personal reminder | [Telegram or iMessage](docs/USER-GUIDE.md#connect-your-phone) | You can use Telegram on your phone with Ruby hosted on a Mac. iMessage needs a separate Mac integration. Work reminders require iMessage; they don’t fall back to Telegram. |
| Alert me without posting the suggestion | [Hermes home channel](docs/PROVIDERS.md#inbox-notifications-through-hermes), such as an eligible Discord channel | This replaces other proactive messages, including the digest. Anyone in the channel can see the generic alert. Review locally; replies there can’t approve actions. |

### How to choose a connection

**Before you save:** Choosing a task source or model here stops the morning brief and other Daily Rhythm messages, day planning (Day Driver), Max support and the overnight dream in this preview. Keep your current setup if you rely on those features.

Open **Ruby Controls → Setup → Connections**. Find **To-do list**, **Ruby’s thinking**, **Where Ruby texts you** or **Alert when a suggestion is waiting**. Select **Change**, pick an available option, then **Review choice → Confirm**.

Only compatible options already available to Ruby appear here. An empty list doesn’t mean you should paste a password into chat. Some services need [separate setup](docs/CONNECTORS.md). **Where Ruby texts you** always has no choices in this build. [Set up Telegram or iMessage separately](docs/USER-GUIDE.md#connect-your-phone). Disconnecting a choice stops Ruby using it; it doesn’t silently restore an older one.

![Ruby Controls Setup showing status checks and connection choices](docs/images/controls-setup.png)

[Which connection should I use?](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections) · [Detailed setup and commands](docs/PROVIDERS.md)

## Using Ruby Controls

![Ruby Controls Home with a daily timeline and suggestions](docs/images/controls-home.png)

| Go here | To do this |
| --- | --- |
| **Home** | See today’s timeline, review suggestions, pause Ruby or make a temporary change. |
| **Schedule** | Choose active hours and how often Ruby checks in. Try **Quiet** if you’re getting too many interruptions. |
| **Goals & routines** | Set a goal, create a routine or review prep work. |
| **Style** | [Choose tone and detail](docs/USER-GUIDE.md#choose-tone-and-detail). Try **Brief** for shorter messages without changing how often they arrive. |
| **Setup** | Check what’s working and manage connections. |

[See all five screens and examples](docs/USER-GUIDE.md#using-ruby-controls) · [How morning plans and private titles work](docs/morning-plans.md)

## Personal meeting briefs in Beta 8

Suppose your garden club meets tomorrow to choose a planting date. Here’s an example of a preview you could review on your computer:

> **Garden club · Tomorrow**
>
> Bring the volunteer list. Before you pick a planting date, check which Saturdays people can help.

Ruby hasn’t contacted the volunteers or put a date on your calendar. **Meeting briefs are off by default.** In Ruby Controls 0.8.0 you can give Ruby permission for **7 days** to look up to **72 hours** ahead at personal meetings and prepare up to **3 new previews per day**. Work meetings are excluded.

You’ll need a [separately configured local model](docs/BETA8.md#configure-the-local-model) and Ruby Missions turned on and its [separate schedule](docs/MISSIONS.md#running-on-a-schedule) running during your active hours. Approving briefs doesn’t start the schedule. Turning briefs off deletes the local previews but leaves Missions alone. [How to set up and stop meeting briefs](docs/BETA8.md)

## Morning plans and practice watches from Beta 7

Routine reminders can wait for the morning brief. A separate day plan leaves time for approval. Work task titles stay hidden by default, and calendar titles have their own setting.

**Practice watches** let you try hotel cancellation, purchase return and subscription renewal deadlines with fictional records. Ruby checks what it would have mentioned, when it should stay quiet and how it would handle a correction. This preview **doesn’t monitor your real inbox**, send reminders or change bookings. These tests require a full Git clone, not the demo ZIP. [See the practice watch tests](docs/BETA7.md) · [How the offline mail test works](docs/BETA7-LOOP.md)

## Privacy and permissions

**For a no-send trial, leave Telegram unconfigured and jobs paused.** Practice mode can still read connected sources. Unlike the offline demo, an installed Ruby can post an evening digest to a configured Telegram chat even in practice mode. A model or messaging service can receive data when you enable it. Read the [sharing rules](docs/HERMES-MODEL.md) first. Optional actions such as [Todoist changes](docs/USER-GUIDE.md#checked-todoist-changes-optional-ruby-hands) require separate setup.

[Safety defaults](docs/USER-GUIDE.md#safe-by-default) · [Testing limits](docs/USER-GUIDE.md#not-covered-by-this-betas-tests) · [Report a security issue](SECURITY.md)

## More help

- [Complete user guide](docs/USER-GUIDE.md) · [Troubleshooting](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Troubleshooting)
- [Core commands](core/README.md) · [Controls installation and rollback](controls/README.md) · [Change log](CHANGELOG.md)
- [Dependencies](DEPENDENCIES.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE) · [Test fixture licensing note](core/tests/fixtures/calendar_executor/README.md)

### Change Ruby's time zone

Saving a new time zone doesn’t move existing scheduled jobs. [See how to reschedule them](docs/USER-GUIDE.md#change-rubys-time-zone).

### New in Beta 3

[Earlier features and examples](docs/USER-GUIDE.md#new-in-beta-3) cover deadlines, corrections, draft checks and optional actions.