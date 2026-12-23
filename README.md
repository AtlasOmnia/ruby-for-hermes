# Ruby for Hermes

Ruby is a personal assistant that checks in **without waiting for you to ask**. It runs on your computer in its own Hermes profile. You choose what it can see, when it can interrupt you and where messages go.

You need Hermes to install Ruby, but not to try the demo. A new installation starts in practice mode with scheduled checks paused.

Here’s the morning brief from the [offline demo](demo/README.md):

> **Morning brief**
> - Your library card renewal is due today.
> - The water bill is due today and is not on autopay.

Ruby hasn't paid the bill. It’s telling you what needs attention. If you want help planning your day, Ruby can offer a separate plan for you to review. You can also ask it to [prepare a checklist](docs/MISSIONS.md) before a deadline.

**Start here:** [Try the demo](#try-ruby-without-connecting-anything) · [Choose connections](#what-can-i-connect) · [Install Ruby](docs/QUICKSTART.md) · [Browse the wiki](https://github.com/AtlasOmnia/ruby-for-hermes/wiki)

**Tried Ruby?** [Leave quick feedback](https://github.com/AtlasOmnia/ruby-for-hermes/issues/new?template=1-quick-feedback.yml). It takes about a minute, every field is optional, and good or bad both help.

**Beta 11.9 source preview — levels, suggestions and web lookups.** The level you pick now changes what Ruby looks for, not only how often it may text. From Active up, Ruby can suggest a new day for a task, and with an optional extra profile it can look up event dates on the web. [What changed and how to update](docs/USER-GUIDE.md#levels-suggestions-and-web-lookups). Beta 11.2 worked through the open community issues: [what changed](docs/USER-GUIDE.md#beta-112-changes). Beta 11.3 adds an [optional check](docs/USER-GUIDE.md#beta-113-changes) for people whose Ruby writes in another language. Beta 11.4 makes [Max calmer](docs/USER-GUIDE.md#beta-114-changes). Beta 11.5 adds an optional [alert when Ruby's scheduled checks stop](docs/USER-GUIDE.md#get-an-alert-when-checks-stop). Beta 11.6 adds an optional [search for bills you've already opened](docs/USER-GUIDE.md#find-bills-youve-already-opened) in Apple Mail. Beta 11.7 helps a new user [give Ruby a first goal and topics](docs/USER-GUIDE.md#give-ruby-a-starting-point). Beta 11.8 lets you [review Ruby's overnight ideas](docs/USER-GUIDE.md#review-rubys-overnight-ideas). Beta 11.9 keeps a [deadline written only in a short note](docs/USER-GUIDE.md#beta-119-changes) in her message. Use Ruby and feedback plugin 0.21.9 with Controls 0.11.9.

**Beta 10.5 — community updates.** [What to check after updating](docs/USER-GUIDE.md#beta-105-community-updates): Hermes compatibility warnings, missed Day Driver prompts, scheduling suggestions and Hands failures.

The [host relay](docs/HOST-RELAY.md) lets a trusted assistant deliver Ruby messages in an existing private chat. It’s opt-in and off by default. Use it only with a trusted host that checks the destination before every delivery.

Thanks to [@Thaeland](https://github.com/Thaeland) for pull requests [#6](https://github.com/AtlasOmnia/ruby-for-hermes/pull/6), [#7](https://github.com/AtlasOmnia/ruby-for-hermes/pull/7), [#8](https://github.com/AtlasOmnia/ruby-for-hermes/pull/8) and [#9](https://github.com/AtlasOmnia/ruby-for-hermes/pull/9), and [@phoebsie](https://github.com/phoebsie) for pull request [#11](https://github.com/AtlasOmnia/ruby-for-hermes/pull/11).

Thanks to [@rpmalouin](https://github.com/rpmalouin) for reporting issues [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1) and [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2), and [@judah-hermes-agent](https://github.com/judah-hermes-agent) for reporting issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10).

**TickTick (since Beta 10.4).** [Connect TickTick through Hermes](docs/TICKTICK.md) to read today’s unfinished tasks without exporting a file. [Connect your services](docs/INTEGRATIONS.md) and [rate suggestions](#rating-rubys-suggestions) without a command. Use the source on `main`; the Beta 5 download does not include these changes.

**Earlier previews:** [Try grouped briefings and delivery recovery](#try-follow-through-in-beta-102) or [practise a hotel change](#try-the-beta-9-simulator) with fictional reservations. Use the current source below. The [Beta 5 download](https://github.com/AtlasOmnia/ruby-for-hermes/releases/tag/v0.1.0-beta.5) predates both the simulator and [Beta 8 meeting briefs](docs/BETA8.md).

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

## Upgrading

Run these from the new source folder, in this order, with `HERMES_PY` set as in the
[quickstart](docs/QUICKSTART.md#before-you-start):

```sh
"$HERMES_PY" core/rubyctl.py upgrade --dry-run
"$HERMES_PY" core/rubyctl.py upgrade
"$HERMES_PY" core/handsctl.py upgrade      # only if you installed ruby-hands
"$HERMES_PY" core/prepctl.py upgrade       # only if you installed ruby-prep
```

Each `upgrade` copies the new files and then runs `verify` for its profile. `verify` expects that profile to hold only
the cron jobs it had when you installed, plus Ruby’s own. If you added jobs to it later, `upgrade` still installs the
files but ends with `VERIFY FAILED: profile job count N != expected M` and exit code 1. `--dry-run` doesn’t check
this. Remove those jobs or move them to another profile, then run `verify`; you don’t need to upgrade again.
[If verify fails after an upgrade](docs/USER-GUIDE.md#if-verify-fails-after-an-upgrade)

Ruby Controls has no in-place upgrade: move `~/.hermes/profiles/ruby/plugins/ruby-controls` out of `plugins/`, then
install the new package. Restart the Hermes gateway for the `ruby` profile, then check with
`"$HERMES_PY" core/rubyctl.py verify` and `status`. [Full upgrade steps](docs/USER-GUIDE.md#upgrading)

## Try follow-through in Beta 10.2

A vendor moves a deadline forward. Ruby flags the change, puts the most urgent task first and leaves a snoozed task out of the briefing. In a second example, a fictional calendar confirms an orchard visit. A chat message claiming the key was handed over is only a report, not proof.

From the extracted current source on **macOS or Linux**, with Python 3.11 or newer:

```sh
(
  cd core || exit 1
  python3 -B -m examples.followthrough_scope_demo &&
  python3 -B -m examples.followthrough_trial_demo
)
```

Look for the changed deadline at tick 7, a deadline alert at tick 8 and one grouped briefing at tick 10. Ticks are simulated time. The second demo starts with consent off, opts into a temporary practice workspace and retries after a lost acknowledgement. The receipt ID should stay the same and the count should be one. The demo revokes practice consent and discards the workspace on exit.

These are **experimental source examples**, not background features of installed Ruby. The commands above need no model or connected account. They use invented records and a simulated recipient. They do not read your inbox, change your calendar, send a message or confirm real-world delivery.

## Try the Beta 9 simulator

Imagine you’ve booked a hotel for **$1,047** and find the same stay for **$861**. Would you cancel the first booking before you knew the second was confirmed?

The walkthrough shows the price and cancellation terms for each booking. Ruby refuses to cancel the original until the replacement is confirmed. Booking and cancellation each need **separate approval**. The simulated saving is **$186**. You’ll also see how Ruby checks an order after a lost reply instead of placing it twice.

**Nothing is booked, bought or sent.** The walkthrough supplies its own answers and uses fictional data. It runs from source, separately from Ruby Controls and your installed profile. You don’t need a model, an account or a connection to a booking site.

From the extracted source folder on **Mac or Linux** with Python 3.11 or newer:

```sh
(
  cd core || exit 1
  SIM=$(mktemp -d "$HOME/ruby-practice.XXXXXX") || exit 1
  printf 'Practice folder: %s\n' "$SIM"
  python3 -B -m rubysim --sim-dir "$SIM" init &&
  python3 -B -m rubysim --sim-dir "$SIM" demo
)
```

The command creates a private folder in your home directory and prints its location. Delete just that folder when you’re finished. To make your own decisions, follow the [step-by-step guide](core/docs/design/beta9-simulation.md) to preview a task, approve it, or stop the simulation. The Windows briefing demo above is separate; the simulator needs Unix account information.

## Rating Ruby’s suggestions

If Ruby reminds you to return a library book, react to the message or reply “That was helpful” on a supported channel. If the channel only sends a generic alert, open **Ruby Controls → Home → Feedback → Review outputs**. Choose **Useful** or **Not useful** beside the item. You can change your rating later. [How feedback works](docs/INTEGRATIONS.md#was-a-suggestion-helpful).

![Feedback in Ruby Controls with fictional suggestions](docs/images/feedback-preview.png)

## What can I connect?

[Connection guide](docs/INTEGRATIONS.md): choose a Hermes destination, including WhatsApp or WhatsApp Cloud, and set up Gmail or Todoist. For a parent assistant that carries Ruby’s text in its own private conversation, see the opt-in [host-mediated relay](docs/HOST-RELAY.md). [TickTick](docs/TICKTICK.md) supports an optional read-only connection or a manual CSV review. The optional iPhone skill checks Reminders on demand; it does not add native feedback to iOS push notifications.

We tested the connection choices in Ruby Controls with fictional data. These tests did not send live messages. See the [connector notes](docs/CONNECTORS.md) for separate read-only checks.

Start with one source, such as your tasks. Then decide whether you want Ruby to use a model and whether you want messages. **Connecting a task list doesn’t give Ruby permission to change it.**

| I want Ruby to… | My options | What to know |
| --- | --- | --- |
| See my tasks | [Hermes Kanban](docs/PROVIDERS.md), [Todoist](docs/CONNECTORS.md), Apple Reminders | Kanban is read-only. Its cards count as work and stay out of Telegram, home-channel alerts and the Hermes model. Choosing it switches off existing Todoist and Reminders task sources. |
| Plan around my calendar | Google Calendar or Apple Calendar | [Google access](docs/CONNECTORS.md) is experimental and read-only. Some Google accounts connected through Hermes mark every result no-training, and then the ordinary readers refuse every read ([what to do](docs/CONNECTORS.md#if-google-reads-fail-with-data_use_restricted)). Apple Calendar, Reminders and travel times use [Almanac](https://github.com/AtlasOmnia/almanac), a separate Mac app. Travel estimates can send locations to Apple Maps. |
| Check email | Apple Mail on Mac or [Gmail through Hermes](docs/CONNECTORS.md) | The ordinary Gmail reader sees unread inbox subjects, not bodies. Google Calendar can include titles and locations. The privacy category applies to the whole account: choose `work` for mixed or sensitive accounts to keep that text out of Telegram and the Hermes model. The optional Google brief shows counts in a private terminal, not email contents in chat. |
| Decide what’s worth mentioning | [Local model](docs/LOCAL-INFERENCE.md) or [Hermes model](docs/HERMES-MODEL.md) | The default uses llama.cpp. The optional OpenAI-compatible local client (Ollama, LM Studio) runs regular check-ins, and the overnight dream’s model stage only if you [allow it](docs/LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server). Hermes model requests need separate sharing approval and limits. Work and local-only content stay out. |
| Look up event dates on the web | The optional [prep worker](#connect-a-web-search-provider) with a web search provider and a page-text provider you choose in Hermes | Off unless you install it. You read the exact search words before anything is sent. Results are marked “From the web, not verified”. Never for work, local-only or recognised health items. |
| Prepare for a personal meeting | [Meeting briefs](docs/BETA8.md) | A local model and a scheduled check are required. Read the preview in a private terminal, not in chat. |
| Send me a personal reminder | [Telegram or iMessage](docs/USER-GUIDE.md#connect-your-phone) | You can use Telegram on your phone with Ruby hosted on a Mac. iMessage needs a separate Mac integration. Work reminders require iMessage; they don’t fall back to Telegram. |
| Alert me without posting the suggestion | [Hermes home channel](docs/PROVIDERS.md#inbox-notifications-through-hermes), such as an eligible Discord channel | This replaces other proactive messages, including the digest. Anyone in the channel can see the generic alert. Review locally; replies there can’t approve actions. |

### How to choose a connection

**Before you save:** Choosing a task source or model here stops the morning brief and other Daily Rhythm messages, day planning (Day Driver), Max support and the overnight dream in this preview. Keep your current setup if you rely on those features.

Open **Ruby Controls → Setup → Connections**. Find **To-do list**, **Ruby’s thinking**, **Where Ruby texts you** or **Alert when a suggestion is waiting**. Select **Change**, pick an available option, then **Review choice → Confirm**.

Only compatible options already available to Ruby appear here. An empty list doesn’t mean you should paste a password into chat. Some services need [separate setup](docs/CONNECTORS.md). **Where Ruby texts you** always has no choices in this build. [Set up Telegram or iMessage separately](docs/USER-GUIDE.md#connect-your-phone). Disconnecting a choice stops Ruby using it; it doesn’t silently restore an older one.

![Ruby Controls Setup showing status checks and connection choices](docs/images/controls-setup.png)

[Which connection should I use?](https://github.com/AtlasOmnia/ruby-for-hermes/wiki/Connections) · [Detailed setup and commands](docs/PROVIDERS.md)

### Connect a web search provider

Ruby can look up the dates of a public event named in one of your tasks, for example “Velvet Meridian, Riverton”. A
separate Hermes profile, `ruby-prep`, does the lookup. It has no Hermes agent and no tools. Ruby has no search
provider of its own: the prep worker uses the providers you choose for that profile in Hermes.

1. From the repository root, install the profile. Its job starts **paused**:

   ```sh
   "$HERMES_PY" core/prepctl.py install --dry-run
   "$HERMES_PY" core/prepctl.py install
   ```

2. Choose the providers with Hermes’ own tool setup for that profile:

   ```sh
   hermes -p ruby-prep tools
   ```

   Pick a web search provider and a page-text (extract) provider. Hermes saves the choice in
   `~/.hermes/profiles/ruby-prep/config.yaml` as `web.search_backend` and `web.extract_backend` (or `web.backend` for
   both) and asks for any API key the provider needs. Ruby never reads or prints that key. To stop Hermes retrying a
   failed call on its free keyless providers, set `web.keyless_rescue` and `web.keyless_fallback` to `false` in the
   same file. `tools` is interactive; `hermes -p ruby-prep config set web.search_backend <provider>` (and the same
   for the other keys) sets them without the menu.
3. Tell the worker whose `go` replies count and which local model reads the pages. See
   [Install the prep profile](docs/USER-GUIDE.md#install-the-prep-profile-paused) for `prep.json`.
4. Check, then resume the job when you are ready. `install` prints the exact resume line with the job id:

   ```sh
   "$HERMES_PY" core/prepctl.py verify
   HERMES_HOME=~/.hermes/profiles/ruby-prep hermes cron resume <job id>
   ```

Lookups appear only at the Active, Close and Max levels, only while Todoist changes are at `ask`, and only while the
worker is running. The search words and page addresses go to the providers you chose; their terms apply. A local
model doesn’t make a lookup private. [Exactly what goes where](SECURITY.md#optional-web-lookups-ruby-prep)

## Using Ruby Controls

![Ruby Controls Home with a daily timeline and suggestions](docs/images/controls-home.png)

| Go here | To do this |
| --- | --- |
| **Home** | See today’s timeline, review suggestions, pause Ruby or make a temporary change. |
| **Schedule** | Choose active hours and how much Ruby speaks up. [Change the level](#change-how-much-ruby-speaks-up). Try **Quiet** if you’re getting too many interruptions. |
| **Goals & routines** | Set a goal, create a routine or review prep work. |
| **Style** | [Choose tone and detail](docs/USER-GUIDE.md#choose-tone-and-detail). Try **Brief** for shorter messages without changing how often they arrive. |
| **Setup** | Check what’s working and manage connections. |

[See all five screens and examples](docs/USER-GUIDE.md#using-ruby-controls) · [How morning plans and private titles work](docs/morning-plans.md)

## Change how much Ruby speaks up

1. Open **Ruby Controls → Schedule**.
2. Under **How closely should Ruby keep up with you?**, pick a card. **Balanced** is a good start.
3. Press **Save** in the bar at the bottom. Ruby uses the new level from its next check.

| Level | What Ruby looks for | Questions a day | Can suggest a new day |
| --- | --- | --- | --- |
| Quiet | Only something time-sensitive or a decision needed today | 1 | No |
| Balanced | Something that clearly needs you soon | 1 | No |
| Active | A few days ahead, including things you keep putting off | 2 | Yes |
| Close | One open item to move forward on most checks | 3 | Yes |
| Max | The most useful thing to ask about or offer, whenever there is a reason to | 3 | Yes |

- To use Max only at some hours, keep a calmer level and add a Max time under **Busier or calmer times**. To use it
  for a while, choose **Stay close** on **Home**.
- No level gives Ruby a new permission, turns on live messages or overrides a pause. In live (pilot) mode, offers and
  questions from Ruby’s model are at least an hour apart unless an event starts within the hour or it is time to
  leave.
- A suggested day appears only when Todoist changes are at `ask`. Check with `"$HERMES_PY" core/rubyctl.py level`.
  Reply `go` to the message to accept it.

[What each level does](docs/USER-GUIDE.md#what-each-level-does) · [Day suggestions](docs/USER-GUIDE.md#day-suggestions)

## Personal meeting briefs in Beta 8

Suppose your garden club meets tomorrow to choose a planting date. Here’s an example of a preview you could review on your computer:

> **Garden club · Tomorrow**
>
> Bring the volunteer list. Before you pick a planting date, check which Saturdays people can help.

Ruby hasn’t contacted the volunteers or put a date on your calendar. **Meeting briefs are off by default.** In Ruby Controls 0.8.0 or later you can give Ruby permission for **7 days** to look up to **72 hours** ahead at personal meetings and prepare up to **3 new previews per day**. Work meetings are excluded.

You’ll need a [separately configured local model](docs/BETA8.md#configure-the-local-model) and Ruby Missions turned on and its [separate schedule](docs/MISSIONS.md#running-on-a-schedule) running during your active hours. Approving briefs doesn’t start the schedule. Turning briefs off deletes the local previews but leaves Missions alone. [How to set up and stop meeting briefs](docs/BETA8.md)

## Morning plans and practice watches from Beta 7

Routine reminders can wait for the morning brief. A separate day plan leaves time for approval. Work task titles stay hidden by default, and calendar titles have their own setting.

**Practice watches** let you try hotel cancellation, purchase return and subscription renewal deadlines with fictional records. Ruby checks what it would have mentioned, when it should stay quiet and how it would handle a correction. This preview **doesn’t monitor your real inbox**, send reminders or change bookings. These tests require a full Git clone, not the demo ZIP. [See the practice watch tests](docs/BETA7.md) · [How the offline mail test works](docs/BETA7-LOOP.md)

## Where Ruby runs

| Host | What works | Why the rest doesn’t |
| --- | --- | --- |
| macOS | The full beta, including Apple Calendar, Reminders, Notes and Mail. | — |
| Linux or Docker | Ruby, tested on Debian 13 inside the Hermes Docker container. [Linux guide](docs/LINUX.md). | Apple Notes runs `osascript`, Calendar and Reminders need the Almanac Mac app, and Apple Mail’s index exists only on a Mac. Calendar, Reminders and Notes report `unsupported_platform`. The conversation scan needs Linux 6.2 or newer with Landlock and Python 3.11 to 3.14; elsewhere it refuses. It has not been tried inside the Hermes container. |
| Windows 11 | **Practice preview:** setup, recovery, Controls backend and simulated Telegram routing. [Windows guide](docs/WINDOWS.md). | The same Apple-only parts. The Beta 9 simulator reads Unix account data (`pwd`). The private Google brief needs `fcntl`. Live delivery and the desktop page are not verified. |

Ruby’s new level rules, day suggestions and profile names are plain Python with no platform-specific code. The prep
worker reuses Ruby’s queue code, which has both a POSIX and a Windows lock. These new parts were tested on macOS only.
On Windows, the prep worker needs Python 3.13 or newer for its heartbeat file; with an older Python, Ruby offers no
lookups.

## What Ruby needs, and what is optional

| Part | Needed for | Included here? |
| --- | --- | --- |
| Hermes and Python 3.11 or newer | Installing and running Ruby | No, install Hermes first |
| PyYAML from Hermes | `rubyctl.py` and look-up questions to other profiles | Comes with Hermes |
| A local model server (llama.cpp, or an OpenAI-compatible one) | Ruby’s check-ins and the prep worker’s page reading | No |
| Telegram bot | Personal messages | No, [create a bot](docs/USER-GUIDE.md#telegram-start-with-a-private-chat) |
| `ruby_imsg` Hermes plugin and `imsg` | iMessage and work messages | No |
| [Almanac](https://github.com/AtlasOmnia/almanac) | Apple Calendar, Reminders and travel times | No, separate Mac app |
| Routing plugin for other profiles | Look-up questions to your other Hermes profiles | No |
| `ruby-hands` executor | Todoist changes, including accepted day suggestions | Yes, separate profile (`rubyctl.py hands install`) |
| `ruby-prep` worker | Web lookups | Yes, separate profile (`core/prepctl.py`) |
| A web search provider and a page-text provider | Web lookups | No, you choose them in Hermes; they may need an API key |
| Ruby Controls | The settings page in Hermes Desktop | Yes, [installed separately](controls/README.md#install--rollback) |
| `tzdata` | The Windows demo | No, `pip install tzdata` |
| psutil | A more exact check that an earlier routine run has stopped; without it Ruby uses a simpler check | Optional, from Hermes |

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
