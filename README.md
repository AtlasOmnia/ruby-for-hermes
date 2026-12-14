# Ruby for Hermes

Ruby is a local-first, proactive assistant that runs as its own Hermes profile (`ruby`) on a Mac. It helps you plan
your day and follow through. On a schedule, deterministic code gathers a small snapshot of your day (tasks, calendar,
bills and other sources you choose to connect), a local model decides whether one short message is worth sending, and
Ruby's own code checks every line before anything could leave the machine.

A fresh install is **practice mode** with every scheduled job paused: Ruby prepares messages and stores them instead of
sending them. Choosing Max does not turn on live messages.

Release: `v0.1.0-beta.1` (pre-release beta, macOS only). See [CHANGELOG.md](CHANGELOG.md). License:
[MIT](LICENSE).

## Status of this beta

- Platform: macOS with Hermes installed. Other platforms are not supported.
- Tested: the offline, synthetic test suites and the practice-mode commands in [docs/QUICKSTART.md](docs/QUICKSTART.md),
  run against a disposable Hermes home. Real accounts, real models and real messaging were not part of those runs.
- Time zone: Ruby's schedule clock is fixed to `America/New_York`, whatever the Mac's own time zone. Hours, bands and
  job schedules are evaluated in that zone, and a different zone in the settings is refused.

## Setup

You need macOS, a working Hermes install and Python 3.11 or newer. `rubyctl.py` runs under Hermes' own Python (by
default `~/.hermes/hermes-agent/venv/bin/python`) because it uses Hermes' cron store API and PyYAML; set
`HERMES_AGENT_DIR` if Hermes lives somewhere else. The Ruby runtime itself uses only the standard library. A local
llama.cpp-compatible model router, a Telegram bot and your sources are needed only when you go beyond practice.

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
- Real source collectors (Calendar, Reminders, Apple Notes, Obsidian, mail, Todoist, weather, travel time); they are
  exercised only with synthetic fixtures. Calendar, Reminders and part of travel time use a separate macOS helper app.
- Scanning other assistant profiles you configure in `scan.json`, and look-up-only questions to them (`asks.json`),
  which also need a separate routing plugin.
- The optional executor profile `ruby-hands` (`core/handsctl.py`), and Ruby Controls inside a running Hermes desktop
  app.

## Repository layout

```
core/        Ruby itself: the `ruby` Python package, rubyctl.py (install / status / modes / recovery),
             cron entry scripts, the ruby_feedback Hermes plugin, example configs, tests
controls/    Ruby Controls: an optional Hermes desktop plugin (control board + authenticated backend)
demo/        An offline, synthetic morning-brief demo (sends nothing)
docs/        QUICKSTART.md, RECOVERY.md and the screenshots above
```

Component documentation: [core/README.md](core/README.md) and [controls/README.md](controls/README.md).

## License, security and contributing

Ruby for Hermes is released under the [MIT License](LICENSE). Hermes and other software Ruby works with keep their own
licenses. One test-only file, `core/tests/fixtures/calendar_executor/protocol.py`, is a copy from a separate project
whose upstream license is still being confirmed; see [its README](core/tests/fixtures/calendar_executor/README.md).

Please report vulnerabilities privately; see [SECURITY.md](SECURITY.md). For development setup, the offline test
commands and the rules for test data, see [CONTRIBUTING.md](CONTRIBUTING.md).
