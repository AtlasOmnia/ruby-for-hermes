# Changelog

All notable changes to Ruby for Hermes are listed here. Releases cover both components in this repository; each
component also keeps its own version.

## Beta 11 source preview — levels, suggestions and web lookups

Use Ruby and the feedback plugin 0.21.0 with Controls 0.11.0. See the [update guide](docs/USER-GUIDE.md#levels-suggestions-and-web-lookups).

- Each level in Ruby Controls now changes the rules Ruby’s model decides with, not only the numbers. Quiet keeps the original rules. Questions a day: 1 at Quiet and Balanced, 2 at Active, 3 at Close and Max. Schedule shows what the chosen level does in one sentence. See [what each level does](docs/USER-GUIDE.md#what-each-level-does).
- At Max, Ruby asks its model on every 30-minute check, even when nothing changed. In pilot mode, offers and questions from its model are at least an hour apart unless an event starts within the hour or it is time to leave. Practice mode is not spaced.
- From Active up, Ruby can suggest a new due day for one Todoist task while Todoist changes are at `ask`. Code picks the day. Reply `go` to accept. See [day suggestions](docs/USER-GUIDE.md#day-suggestions).
- Opt into [web lookups for event dates](docs/USER-GUIDE.md#web-lookups-for-events-optional-ruby-prep-profile) through a separate `ruby-prep` profile, installed paused. It uses the web search and page-text providers you choose for that profile in Hermes. You read the exact words before anything is sent, and answers are labelled “From the web, not verified”. No lookups for work, local-only, pointer-only or recognised health items. See [what goes where](SECURITY.md#optional-web-lookups-ruby-prep).
- If your Hermes profiles have their own names, set `profile_names` in `scan.json`. A profile that fills a work role is always treated as work. See [your own profile names](docs/USER-GUIDE.md#use-your-own-hermes-profile-names).
- Fewer garbled messages: before an offer goes out, Ruby removes sentences its model wrote that promise an action nothing approved, offer a web lookup that isn’t set up, or claim urgency the item’s own dates don’t support, and it turns stacked questions into a plain reminder. It also removes practice notes, reply lines and leading labels its model writes, and names a task or bill again when a wording check removed its name; when it can’t name the item, it sends nothing. From Balanced up, it doesn’t send a message whose only question or offer was removed. Neither silence applies to a time-critical item (an event starts within the hour, or it is time to leave): its checked message is still sent. These checks catch recognised English phrasings only and don’t certify the date wording of a Todoist task in pilot mode.
- With the default llama.cpp client, Ruby’s judge now asks its model to think before it answers, so each check that asks the model takes longer. Add `"thinking": false` to `judge.json` in Ruby’s data folder to turn it off. Above Quiet, Ruby also judges once more on its first check after updating, because the rules changed.
- Developers can try offline [personal preferences](docs/PERSONAL.md) and [community watches](docs/COMMUNITY.md) with fictional data. Installed Ruby doesn’t run them.
- Source preview, not a new installer. Tested offline on macOS with synthetic fixtures, a scripted model and fake web services. Not tested with a real web provider, live delivery or real Todoist changes, and not run on Linux or Windows. Apart from the tests, it has been installed and run in one maintainer's profile on macOS. An evaluation with a real local model on fictional cases did not meet its own pass rule: at Max the model often sent a message where the case expected silence. A rerun with the hourly spacing in place gave the same result.

## Beta 10.5 source preview — community updates

Use Ruby and the feedback plugin 0.20.1 with Controls 0.10.1. See the [update guide](docs/USER-GUIDE.md#beta-105-community-updates).

- Issue [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1): Redact more bearer tokens, signed URL parameters and private share links.
- Issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2): Check incoming Controls request chunks before adding them to the buffer. Uninstall uses the validated file list; it does not guarantee rollback.
- Issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10): Check that a date belongs to the cited obligation, distinguish proposed times from confirmed conflicts and recheck refreshed evidence before delivery. These English-language checks can miss context.
- Thanks to [@Thaeland](https://github.com/Thaeland): Hands reports failed or refused runs through its exit status (PR [#6](https://github.com/AtlasOmnia/ruby-for-hermes/pull/6)), Ruby checks Hermes compatibility (PR [#7](https://github.com/AtlasOmnia/ruby-for-hermes/pull/7)), Day Driver keeps suppressed prompts pending (PR [#8](https://github.com/AtlasOmnia/ruby-for-hermes/pull/8)), and mission tests use a synthetic home (PR [#9](https://github.com/AtlasOmnia/ruby-for-hermes/pull/9)).
- Thanks to [@phoebsie](https://github.com/phoebsie) for the opt-in [host relay](docs/HOST-RELAY.md) for private delivery, replies and Rhythm feedback (PR [#11](https://github.com/AtlasOmnia/ruby-for-hermes/pull/11)). Off by default; pickup requires the current destination generation. Use it only with a trusted host that checks the destination before every delivery.
- Source preview, not a new installer. Tested offline with synthetic fixtures; no live host, account or message delivery.
- **Windows:** Use a private Ruby data folder with a restrictive access control list (ACL) that new files inherit. Ruby checks these permissions but does not change them automatically.

Thanks to [@rpmalouin](https://github.com/rpmalouin) for reporting issues [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1) and [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2), and [@judah-hermes-agent](https://github.com/judah-hermes-agent) for reporting issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10).

## Beta 10.4 source preview — TickTick

- Opt into [TickTick](docs/TICKTICK.md) in Ruby Controls. Ruby uses the official MCP server through Hermes for today’s unfinished tasks. No task writes, automatic sign-in or automatic migration from CSV.
- The CSV review remains offline. Use matching Ruby and feedback plugin 0.20.0 and Controls 0.10.0.
- Tested with synthetic tasks, not a signed-in TickTick account. This is a source preview, not a new installer.

## Beta 10.3 source preview — Integrations & Feedback

- [Rate a suggestion](docs/INTEGRATIONS.md#was-a-suggestion-helpful) by supported reaction, short reply, keyboard emoji or the new Controls history. No feedback command. Unknown delivery stays neutral; confirmed silence gives limited positive credit, never approval.
- Choose a supported Hermes home destination, including WhatsApp, WhatsApp Cloud and Matrix. Generic notices never include suggestion text. They do not support direct ratings in chat.
- Preview and confirm existing Gmail and Todoist readers, review a TickTick backup offline, or opt into an on-demand iPhone Reminders skill. No live TickTick sync or native iOS push feedback.
- Ruby and its feedback plugin are 0.19.0; Controls is 0.9.0. Use matching sources. No automatic live activation.

## Beta 10.2 source preview

- **Beta 10.2:** [Run a fictional delivery trial](README.md#try-follow-through-in-beta-102) with email, chat and calendar records. Retry a lost acknowledgement without duplicating the simulated receipt.
- **Beta 10.1:** Group due checks into one briefing. Verified schedule changes can bring deadlines forward. Unverified reports cannot change them.
- **Beta 10:** Track responsibilities across restarts, distinguish reports from completion evidence and follow up on reversals. These experiments run separately from installed Ruby. No live delivery or account access is enabled.

### Beta 9 simulator

- Try [13 simulated actions](core/docs/design/beta9-simulation.md) from the source folder, including drafting email, organising documents and tracking returns. The simulator uses fictional data and does not enable live actions or change Ruby Controls.
- The [guided demo](README.md#try-the-beta-9-simulator) shows separate approvals for a replacement hotel booking and cancellation, and how to check a purchase after a lost reply without ordering twice.

### Beta 8 features carried forward

- Ruby core and Controls 0.8.0 add [personal meeting briefs](docs/BETA8.md), off by default. Opt in for 7 days and Ruby can prepare up to 3 new local previews a day for personal meetings in the next 72 hours. Ruby doesn’t send a message, change your calendar or approve an action.
- Review first-time setup, turning on Missions and resuming after a stop before you confirm. The [Missions schedule](docs/MISSIONS.md#running-on-a-schedule) is a separate step. Turning briefs off deletes the previews without turning off Missions.

### Beta 7 features carried forward

- Keep the [morning brief and day plan](docs/morning-plans.md) separate. Routine reminders can wait for the
  brief. A late approval applies only to unchanged blocks that haven't started. Message and calendar titles have
  separate privacy settings; work titles in messages remain protected by default.
- Add [hotel](docs/BETA7.md) and [mail](docs/BETA7-LOOP.md) replays. These shadow-only checks use fictional
  evidence and record local previews, not real alerts, deliveries or transactions. Setup adds Practice watches
  for strict synthetic shadow profiles. Opting in does not start a feed.
- Rebuild the Ruby Controls page for people who are not technical. Five places (Home, Schedule, Goals & routines,
  Style, Setup) replace the earlier tabs, level cards replace the slider, and one Save bar replaces "Review changes"
  then "Confirm" for settings. Small additions apply in one press; anything destructive still asks first. The redesign
  preserves Ruby's rules and limits. See
  [Using Ruby Controls](README.md#using-ruby-controls) and [controls/CHANGELOG.md](controls/CHANGELOG.md).

### Beta 6 features carried forward (untagged)

- Add IANA time zones and explicit job rescheduling, plus opt-in summary import and commitment feedback.
- Add [provider choices](docs/PROVIDERS.md), including read-only Hermes Kanban, opt-in model routes and fixed
  inbox notifications to a Hermes home channel. These alerts do not support private replies or approvals.
  Disconnecting a chosen channel holds delivery instead of resuming an older destination.
- Context stores migrate on first access. Back up the **entire** `context/` directory including `.tombstone-key`;
  earlier development builds cannot read the migrated store. See [context retention](docs/CONTEXT.md).

## v0.1.0-beta.5 — Autonomous Execution

- Opt-in Missions prepare cited conference, meeting, comparison and deadline packets from approved sources.
- Separate preparation permissions, recovery, verification, local undo and reviewable feedback. No automatic sends.
- Ruby Controls 0.6.0 adds Missions activity and consent. Optional Todoist actions require separate Hands setup
  and an exact authenticated Telegram reply. Read [Missions and rollback](docs/MISSIONS.md) first.
- Includes the reviewed Beta 4 connector and scheduling changes. Protected signals remain outside mission inputs.

## v0.1.0-beta.4 — Connectors and Linux Support

- Add experimental read-only Hermes connections for Todoist, Gmail and Google Calendar. Connect each account explicitly. Switching Todoist readers does not mark the previous reader’s tasks complete.
- Get preparation tips and conflict warnings from Gmail signals and primary calendar events in an optional private terminal brief on macOS and Linux. No message bodies, automatic replies or calendar edits. Protected calendar coverage pauses automatic time placement.
- Add Linux and Docker setup support, contributed by [@hasid111](https://github.com/hasid111) in [#4](https://github.com/AtlasOmnia/ruby-for-hermes/pull/4). Harden file handling and optional YAML parsing.
- Keep practice mode and paused jobs on fresh installs. Google briefings and optional model ranking are off by default.

## v0.1.0-beta.3 — Proactive Intelligence & Reliability

- Require confirmation for quick controls, preserve drafts during failed refreshes and withdraw outdated approvals.
- Check contracts before writes, bound JSON parsing and refuse cross-worker intent redemption. Use one dashboard worker.
- Ruby and feedback 0.18.3: support both scheduler signatures, reject stale check-ins, enforce service stop and restrict outbound requests.
- Harden installer paths, queue handling, secret filtering, vault isolation, workspace modes and Windows file writes.
- WAL sources require a usable macOS observer and live sidecars; unavailable sources are refused. See `core/SQLITE-OBSERVER.md`.
- Deadlines and commitments: one local list of dated tasks, events, bills, goal dates, follow-ups and owner-told items
  (`python -m ruby.planning_commitments`). The morning brief gets "Also today" and "This week" lines (at most five, with
  a caveat when the week couldn't be fully read). No separate deadline messages are sent.
- Checked drafts: every figure in Ideas results and the brief's commitment lines comes from a source, is recalculated,
  or is labelled as an estimate or missing; a figure that can't be traced is withheld.
- Corrections: four typed corrections (`python -m ruby.planning_learn`) become rules only after owner approval with a
  digest; they can only make Ruby quieter, shorter or more candid.
- Checked Todoist changes: the optional `ruby-hands` executor reads every write back; Ruby reports "Applied" only when
  all of them read back as changed, never retries an unconfirmed write, and re-checks unsure requests read-only.
- Demo isolation (opt-in): a `firewall` block in `collectors.json` with `rubyctl.py firewall status | provision` and
  `install --production`. Only `production` sends or writes outside Ruby, and a bound store holds every tick on a
  removed or changed policy. Without the block, behaviour is unchanged.
- Missed checks are not replayed; the morning brief gets one "Gaps:" line for missed checks, failing sources and a
  model outage in the last 24 hours.
- Deadlines, checked drafts, corrections, checked Todoist changes, demo isolation and missed-check reporting were
  tested with synthetic fixtures only.

## v0.1.0-beta.2

- Native Windows practice preview: file locking, setup and recovery, Controls backend, and a synthetic Telegram and briefing test.
- Added Windows instructions and clarified Telegram and iMessage setup. Live Windows delivery and Desktop UI are not verified.

## v0.1.0-beta.1

First public pre-release, macOS only.

Components in this release:

| Component | Directory | Version |
|---|---|---|
| Ruby (runtime package `ruby`, `rubyctl.py`, cron entries) | `core/` | package metadata 0.1.0; runtime 0.18.2 |
| `ruby_feedback` Hermes plugin | `core/plugins/ruby_feedback/` | 0.18.2 |
| Ruby Controls desktop plugin | `controls/` | 0.5.0 (see [controls/CHANGELOG.md](controls/CHANGELOG.md)) |

Highlights:

- Practice mode by default: a fresh install writes mode `shadow` and creates every job paused. Live sending is an
  explicit opt-in.
- Proactive check-ins judged by a local model on loopback (or an allow-listed private address); no cloud fallback.
- Daily Rhythm (morning brief, midday check, wrap-up), the Day Driver, the overnight dream cycle and learned
  need-patterns. The Daily Rhythm and the Day Driver ship off, practice mode sends no offers or briefs, and the
  dream cycle never sends.
- Lanes `personal`, `business`, `work` and `ruby`, with `work` as the protected work lane (WORK in labels).
- Output validator, outbound secret gate, HOLD, automatic step-down to practice mode, and the iMessage service stop.
- Ruby Controls: settings board, Goals, Steering, Ideas and Activity, with preview -> Confirm saves.
- Day Driver check-in styles (Today → Advanced → Follow-through style → Check-ins): Adaptive (default), Conversational
  or Quick replies. Settings that cannot be used fall back to Quick replies, the legacy wording. Wording only: no
  change to when Ruby sends, limits, quiet hours, HOLD, approvals or permissions.
- Short everyday replies to Day Driver check-ins ("finished", "give me another half hour", "skip this one") run the
  matching reply word. Unclear times and durations get a clarifying question with no change. A plain "yes" never
  marks a task done, nothing natural ever applies a plan (only `go` does), and replies to an earlier day's check-in
  change nothing.
- Offline test suites on synthetic fixtures, a synthetic morning-brief demo (`demo/`), and quickstart and recovery
  guides (`docs/`).

Known limitations:

- The schedule clock is fixed to `America/New_York`.
- macOS only. Live Telegram and iMessage delivery, real source collectors and Ruby Controls in a running desktop app
  are not covered by the beta's automated tests.
- Calendar, Reminders and part of travel time need a separate macOS helper app, and look-up-only questions to other
  profiles need a separate routing plugin; neither is part of this repository.
- Ruby for Hermes is distributed under the [MIT License](LICENSE).
