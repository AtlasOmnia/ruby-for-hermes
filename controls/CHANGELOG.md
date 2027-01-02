# Changelog

## Beta 16.1 source preview (0.16.1)

- On a new Mac setup, open Spaces, describe a tracker or choose a template, then review and confirm to create your first Space. No terminal required. Pair with Ruby 0.26.1.

## Beta 16 source preview (0.16.0)

- **Spaces:** a new place between **Goals & routines** and **Style**, shown once Spaces is turned on in Ruby. Ask in plain
  words, start from a template or build a Space by hand. Review and confirm Space edits, manual entries and **News settings**.
  In Tech News, one press saves or removes a local bookmark. One press of **Refresh** queues a request for up to an hour.
  A separately run worker can fetch feeds and optional pictures from publishers even with daily updates and the morning brief off. [Guide](../docs/SPACES.md)
- **Spaces in a browser:** a signed-in page laid out for small screens, for one account you approve in the terminal. If
  access is refused, open forms are cleared. It refuses an address that names another profile. It covers Spaces only, not
  the other settings, and hasn't been checked on a real phone. [Setup](../docs/SPACES-MOBILE.md)
- **Setup → Conversation Memory:** see how full Ruby's chat is and choose its size and summary point, with a review before
  saving. Opening the card does not change your size, but Hermes can load provider code to check model limits.
  Routes `GET /conversation-memory`, `POST /conversation-memory/preview` and
  `POST /conversation-memory/confirm`.
- Routes `GET /spaces/status`, `POST /spaces/request`, `GET /spaces/mobile` and `GET /spaces/mobile.js`.
- The backend's lists of trusted Ruby files match Ruby 0.26.0. Use with Ruby and feedback plugin 0.26.0.

## Beta 15.5 source preview (0.15.5)

- Adds the `0.25` threshold preset to **Setup → Local GLiDE 9B triage tier** (`TriageModeCard`), removes unimplemented `"leads"` copy from `AutonomyModeCard`, and updates trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.5 (hardened autonomy, Hands v2, research caps, and upgrade safety). Use with Ruby and feedback plugin 0.25.5.

## Beta 15.4 source preview (0.15.4)

- Updates the backend's trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.4 (context store eviction #46 and verified-channel preview-confirm chat commands). No UI layout change; use with Ruby and feedback plugin 0.25.4.

## Beta 15.3 source preview (0.15.3)

- Updates the backend's trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.3 (per-task GLiDE 9B selection in `glide_triage.py` / `judge_tick.py`). No UI layout change; use with Ruby and feedback plugin 0.25.3.

## Beta 15.2 source preview (0.15.2)

- **Setup → Local GLiDE 9B triage tier:** Opt-in controls for triage mode (`Off` default / `GLiDE 9B triage`), escalation threshold (`0.15` / `0.20` / `0.30`), and fail-open behavior (`GET`/`POST /triage-mode`).
- Updates the backend's trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.2. Use with Ruby and feedback plugin 0.25.2.

## Beta 15.1 source preview (0.15.1)

- Updates the backend's trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.1 (runtime loop hooks in `tick.py`/`dream.py` and live execution adapters). No UI layout change; use with Ruby and feedback plugin 0.25.1.

## Beta 15 source preview (0.15.0)

- **Style → Proactive check-in prose:** Opt-in controls for `prose_mode` (`Strict` default / `Model-first`), check-in length (`320` / `600` / `800` chars), and allowing a related second item (`GET`/`POST /checkin-mode`).
- **Setup → Background research & deliverables:** Opt-in read-only research worker mode (`Off` default / `Run on my yes` / `Auto-prepare`), daily run cap, daily spend cap, source allowlist, and completion notice toggle (`GET`/`POST /research-mode`).
- **Setup → Adaptive goals & living routines:** Opt-in overload adaptation mode (`Off` default / `Suggest first` / `Auto-adjust (temp)`), max temporary exception days, lighter restart steps, and background prep spawning (`GET`/`POST /adaptive-goals`).
- **Setup → Scoped execution & opportunity discovery:** Opt-in per-capability tiers for Drafts, Tasks & calendar, and Browser/Sidecar legwork, background opportunity scan categories, and pre-action risk review (`GET`/`POST /autonomy-mode`).
- Updates the backend's trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.0. Use with Ruby and feedback plugin 0.25.0.

## Beta 14.1 source preview (0.14.1)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.24.1. The new `context_max_items` setting has
  no control on the page; edit `judge.json`. Use with Ruby and feedback plugin 0.24.1.

## Beta 14 source preview (0.14.0)

- **Goals & routines → Goals**: while Ruby's goal check is on, **Add goal** and **Save changes to this goal** first show up to two short questions or a clearer wording; nothing is saved until you choose. Route `POST /goals/check`.
- **Goals & routines → Routines → Overnight ideas → About your goals**: one fact about a goal with **Useful** / **Not useful**; an offer of legwork with a box for what only you can supply, **Yes, write the brief** / **No thanks**, the brief with **Copy brief**, and the result as a table of plain text. Home counts what waits. Routes `GET /goal-notes`, `POST /goal-notes/review`, `POST /goal-offers/decline`, `POST /goal-offers/preview`, `POST /goal-offers/accept`, `GET /goal-offers/brief`, `GET /goal-offers/result`.
- While the goal check is on and Ruby is still reading (up to a minute on a busy model), leaving **Goals** keeps what you typed: the goal is saved as you typed it, and the page says so when you come back. If Ruby would not save it without you, or her question was still waiting for your choice, what you typed is shown again with "Not saved" and put back in the form.
- All three parts are off until switched on in Ruby with `rubyctl goals help ... on`; Controls sets none of them, and with all off every page is as before. Updates the trusted Ruby files for Ruby 0.24.0. Use matching versions when upgrading.
- Corrected on 29 December 2026, wording only: the note under a brief used to name only your goal’s title and what you typed. It now also names the task, the column names and the box labels in Ruby’s words, and a folder path that usually includes your computer user name. Nothing the page does has changed.

## Beta 13 source preview (0.13.0)

- Updates the trusted Ruby files for Ruby 0.23.0. No new settings or permissions. Use matching versions when upgrading.

## Beta 12 source preview (0.12.0)

- **Goals & routines → Goals → Compare quotes**: enter quotes, review and start a comparison, answer what a quote leaves out, enter a newer version of a quote, pause, cancel and close, and see the dated result. The page says when Ruby's scheduled checks are off and shows the command that turns them on; it can't turn them on itself. Routes `GET`/`POST /assignments` ([contract](../core/docs/design/assignments-v1.md)). With an older Ruby the card is not shown.
- The backend's lists of trusted Ruby files match Ruby 0.22.0 and include the files for quote comparisons. Use with Ruby and feedback plugin 0.22.0.

## Beta 11.15 source preview (0.11.15)

- **Setup → Connections → Full messages and work** (issue [#38](https://github.com/AtlasOmnia/ruby-for-hermes/issues/38)): choose a private Telegram, Discord or Matrix destination for personal messages, allow work messages there after a second confirmation, and turn work off in one press. Routes `GET`/`POST /work-channels` (addendum `ruby-work-channels/v1`). Opening the page reads only what is saved on this computer; **Check my channels** (`op: check`) asks the services. The page never sends a raw chat or account id.
- **Setup → Connections → Speak through your main assistant** (issue [#43](https://github.com/AtlasOmnia/ruby-for-hermes/issues/43)): install the `ruby_relay` plugin in another Hermes profile, pair with a test message, turn on and off, and allow or stop approvals. When the Ruby calendar is set up, the approvals confirmation names it, and the card says which part is on if only one entry could be written; **Stop approvals** can be pressed again. The card names the supported chats (Telegram, Discord, unencrypted Matrix), says in plain words why the assistant sent nothing (`relay.refused`, `pairing.reason`, now also `late` and `check_failed`), says which Hermes folder others can change when approvals are refused for it (`relay:unsafe_folder:<home|profiles|state>`), and after a Turn off that left an entry shows it with **Remove Ruby's leftover entries** (`relay.cleanup`). Routes `GET`/`POST /relay` (addendum `ruby-relay-assistant/v1`).
- **Setup → Ruby calendar** (issue [#45](https://github.com/AtlasOmnia/ruby-for-hermes/issues/45)): install the profile, check the Google sign-in you made in the terminal, create and choose the Ruby calendar, turn polling on or off, and remove every Ruby block after a count and confirmation. Routes under `/calendar/` (addendum `ruby-controls/v5-calendar`).
- **Day plan → today's picks** (issue [#37](https://github.com/AtlasOmnia/ruby-for-hermes/issues/37)): pick undated tasks for today's plan. Routes `GET`/`POST /dayplan/picks` (addendum `ruby-controls/v5-dayplan-picks`).
- Weather and bills: a firewall declaration is offered only when the checks would accept it.
- The backend's lists of trusted Ruby files match Ruby 0.21.15. Use with Ruby and feedback plugin 0.21.15.

## Beta 11.14 source preview (0.11.14)

- **Setup → Notes** (issue [#40](https://github.com/AtlasOmnia/ruby-for-hermes/issues/40)): set up Obsidian or a Markdown folder, Apple Notes, Notion, Evernote, a Google Keep export or Google Keep for a Google Workspace address (the key file's path and one address; the key itself is never shown or copied), see which folders Ruby will read before turning one on, and turn it off again. Routes `GET`/`POST /notes-setup`. It never asks for a password; sign-ins stay in Hermes. When notes are switched off for every app, the block says so, and turning one app on lists the other apps that stay off and needs your confirmation (`confirm_off`).
- **Setup → Weather and bills** (issue #40): search a city, pick a match and Celsius or Fahrenheit; choose a bills file, checked before saving. Saving one keeps the other's unsaved choice. Routes `GET`/`POST /collectors-setup` (addendum `ruby-collectors-setup/v1`). Opening either block changes nothing. With an older Ruby both say they are unavailable, never Off.
- Both blocks: when a strict firewall in `collectors.json` refuses a save only because the source isn't declared, they show the source and environment and a separate **Declare … and save** button (`declare`); nothing is declared without it.
- **Setup → Conversations** (issue [#41](https://github.com/AtlasOmnia/ruby-for-hermes/issues/41)): choose which apps and profiles Ruby reads, and see how many messages were skipped and why, including the group reasons (addendum `ruby-controls/v5-conversations`).
- **Setup → Connections** (issue [#39](https://github.com/AtlasOmnia/ruby-for-hermes/issues/39)): the Apple card offers Ruby's built-in Calendar and Reminders reader first, and Almanac instead. An older Ruby shows the old Almanac card.
- The backend's list of trusted Ruby files matches Ruby 0.21.14 and now includes the files the Notes and Weather and bills blocks run. Use with Ruby and feedback plugin 0.21.14.

## Beta 11.13 source preview (0.11.13)

- TickTick can be turned on when the Hermes dashboard runs on a Python without Hermes' packages. No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.13. Use with Ruby and feedback plugin 0.21.13.

## Beta 11.12 source preview (0.11.12)

- **Overnight ideas** has a switch, **Send me one idea a day** (issue [#27](https://github.com/AtlasOmnia/ruby-for-hermes/issues/27)). It's off, and it stays locked until your reviews meet the bar. New route `POST /prep/offers` (addendum `ruby-controls/v5-prep-offers`).
- A Mission that didn't find enough material says **Not enough found** and what to do, instead of **Failed** (issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3)).
- The backend's list of trusted Ruby files matches Ruby 0.21.12. Use with Ruby and feedback plugin 0.21.12.

## Beta 11.11 source preview (0.11.11)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.11. Use with Ruby and feedback plugin 0.21.11.

## Beta 11.10 source preview (0.11.10)

- A Hermes model permission given before 11.10 shows as **Not active** under **Setup → Connections** until you confirm it again, because Ruby's permission text changed.
- The first-run step **Give Ruby a starting point** asks for the time zone, filled in with the computer's own zone (issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3)). It is saved through the Schedule card's existing path, only after you confirm. It is asked only when Ruby has never saved settings and you have no goals or notes yet. Nine more old zone names and GMT are filled in under their current names. The backend's list of trusted Ruby files matches Ruby 0.21.10. Use with Ruby and feedback plugin 0.21.10.
- **Setup → Connections → Alert when a suggestion is waiting** has **Send normal messages again**, which ends the hold left by turning the alert off. The row says **Paused** when the alert's own job is paused.

## Beta 11.9 source preview (0.11.9)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.9. Use with Ruby and feedback plugin 0.21.9.

## Beta 11.8 source preview (0.11.8)

- New: **Overnight ideas** under **Goals & routines → Routines**, and a line on Home when some are waiting. Shown only while
  Ruby's overnight pass is on. New routes `GET /prep/state` and `POST /prep/review` (addendum `ruby-controls/v5-prep`) show the ideas and keep one
  answer per idea; this sends nothing and turns nothing on. Use with Ruby and feedback plugin 0.21.8.

## Beta 11.7 source preview (0.11.7)

- New: **Give Ruby a starting point**, a short step for a new user: one goal with its first step, one topic to mention and
  one to leave alone. Home offers it only to someone who has never had a goal or a notes page; **First goal and topics**
  under Setup opens it at any time. It uses the goals and notes routes that were already there and saves after one confirm
  that shows the exact text. Skipping changes nothing in Ruby. Use with Ruby and feedback plugin 0.21.7.

## Beta 11.6 source preview (0.11.6)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.6. The wider mail search has no control
  on the page; turn it on in `collectors.json`. Use with Ruby and feedback plugin 0.21.6.

## Beta 11.5 source preview (0.11.5)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.5. The new check monitor has no control
  on the page; use the command line. Use with Ruby and feedback plugin 0.21.5.

## Beta 11.4 source preview (0.11.4)

- **Schedule** shows how many of Max's texts are only for urgent items. The backend's list of trusted Ruby files matches
  Ruby 0.21.4. Use with Ruby and feedback plugin 0.21.4.

## Beta 11.3 source preview (0.11.3)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.3. The new `english_only` setting has
  no control on the page; edit `judge.json`. Use with Ruby and feedback plugin 0.21.3.

## Beta 11.2 source preview (0.11.2)

- No change to the page. The backend's list of trusted Ruby files matches Ruby 0.21.2. The dream's separate model
  permission and the context setting have no controls on the page yet; use the command line. Use with Ruby and feedback
  plugin 0.21.2.

## Beta 11.1 source preview (0.11.1)

- No change to the page or to what the backend does. The README now says that Controls needs a single dashboard
  process (#2): a save is only accepted by the process that showed its review. With more than one worker, or after a
  restart between the two steps, the page says the review was made by a different dashboard process and changes
  nothing; reload and review again. Stock Hermes runs one dashboard process. Use with Ruby and feedback plugin 0.21.1.

## Beta 11 source preview (0.11.0)

- Schedule shows, under the level cards, a plain sentence on what the chosen level does (Ruby's `level_does`), above
  the numbers line. Shown as text only. A Ruby core without it shows the numbers line only, as before.
- Setup has an **Explore fictional practice** button. It opens fictional personal-preference and community-watch
  practice only in a synthetic offline test root; on a normal install it says “Fictional practice is not available
  here.” Use with Ruby and feedback plugin 0.21.0.

## Beta 10.5 source preview (0.10.1)

- Controls checks the 16,384-byte request limit before buffering each chunk (#2). If a submission is too large, shorten it before retrying. Use with Ruby and feedback plugin 0.20.1.

## Beta 10.4 source preview (0.10.0)

- Choose the TickTick reader in Connections. Sign-in stays in Hermes; enabling or disabling the reader does not modify tasks.

## Beta 10.3 source preview (0.9.0)

- Home → Feedback opens retained outputs only on request. Rate an item, revise it or browse older entries. Unverified and protected text stays hidden. Requires the matching Ruby core.
- Phone and desktop ratings share existing learning rules for daily briefs. Historical check-ins retain ratings when rescheduled.

## Beta 8 development (0.8.0)

- Review, enable or revoke personal meeting briefs in Prep work. Keep STOP and HOLD in place, report incomplete cleanup and reject hosted plugin access without a verifiable caller.

## Beta 7 development

- Add **Setup → Practice watches** and the `/practice` route for strict synthetic shadow profiles. Opt in,
  pause, resume or revoke checks, and correct or forget a fictional watch. These controls don't connect an
  account, start a scheduler, send messages or change bookings.

- Rebuild the page for people who are not technical. Five places replace the earlier tabs: **Home** (what Ruby is
  doing now, Pause Ruby, "Need something different right now?", today's timeline, "For you", "How it's going"),
  **Schedule**, **Goals & routines**, **Style** and **Setup**. The redesign preserves Ruby's existing rules and limits.
- Where things moved: Today is now Home and Schedule; Ideas is **Routines** and Missions is **Prep work**, both under
  Goals & routines beside Goals; Steering is "What Ruby should bring up" under Style; Activity is "Is everything
  working?" and Choices is **Connections**, both under Setup. What was under Advanced is now on Style (follow-through)
  and Setup (limits, permissions).
- Replace the level slider with five cards (Quiet, Balanced, Active, Close, Max), each with one plain line. Max is
  still a level, and hours are still set by the user.
- Replace the hour-by-hour strip with "Busier or calmer times" and a picture of the week. Hours get an on/off switch
  per row, and times are shown in 12-hour form (the values sent to Ruby are unchanged).
- Replace "Review changes" then "Confirm" for settings with one Save bar shared by Home, Schedule and Style. Ruby
  checks the draft by itself, the bar shows the result, and one press on **Save** commits exactly what Ruby checked.
  **Undo changes** drops the draft.
- Pause Ruby asks how long; "Rest of today" still asks first. "Give me space" and "Stay close" set a temporary level.
- Small additions apply in one press: a new goal, a step, a step marked done, logged progress, a note, an edit to a
  goal's details, pausing or resuming a routine. Everything else still asks first, now next to the control that
  started it: completing or deleting a goal, turning on, editing or removing a routine, saving the notes, every Prep
  work setting and action, and every Connections change.
- Keep revision numbers, digests, job names and codes off the main screens; they are under "Technical details".
- With a Ruby that describes only v1–v3, the earlier settings page is shown under Home, unchanged.

## 0.6.0 — Missions (Ruby for Hermes Beta 5)

- Add a separate Missions tab and the `/missions/state`, `/missions/intent` and `/missions/commit` routes for Ruby's
  mission adapter: settings, activity by state, cancel, undo, feedback, learning suggestions, reset, restrictions
  and empty states. Use single-use intents bound to op, revision and exact payload. Show no mission text, titles or
  paths, and never approve from this page.
- The adapter runs only from the install manifest's core checkout, and only from a private snapshot of bytes that
  match `dashboard/mission_trust.json`: the adapter and every module it can import are pinned (generated by
  `scripts/pin_missions.py`, drift-tested). Edited, missing or linked modules are refused; planted package dirs,
  `__pycache__` and unlisted modules never run.
- Windows: the manifest and checkout are checked for owner and DACL (not only links and reparse points).
- Not set up, HOLD and STOP are shown as such. Enabling is refused while a HOLD is on record, explained while a STOP
  is on record, and a STOP or HOLD after the review voids it. Opening the Missions tab re-reads Ruby at once.
- `scripts/offline_check.py` checks the trust manifest and reports the Missions summary (counts only).
- Ruby's actual gate decides (an expired Pause no longer reads as paused or refuses enabling; Ruby's
  own hold codes always refuse). Resuming after a STOP is Off (saved), then On (saved) with the STOP named; a save
  with Missions on during a STOP is refused (`missions_stopped`). Reviews say Hands approvals are withdrawn first, and
  an unconfirmed withdrawal (`revocations_pending`) is shown, never a remote cancellation. Missions of the same kind
  get short labels; finished packets are shown at the top and on the tab with local viewer guidance. Locked controls
  look disabled and say why. `crlf_checkout` and `checkout_group_writable` diagnostics. No test clock reaches the
  mission adapter, and the Missions poll never stacks a second read on a slow host.
- The tab bar lays out any number of sections in one row.

## v0.1.0-beta.3 — Controls 0.5.1

- Require confirmation for quick controls, preserve drafts during failed refreshes and withdraw outdated approvals.
- Check contracts before writes, bound JSON parsing and refuse cross-worker intent redemption. Use one dashboard worker.

## v0.1.0-beta.2 — native Windows backend port (preview)

* Backend on Windows: reparse points (junctions, mount points) are refused like symlinks in the scope check and in
  Ruby's v5 bridge; Ruby's entries get a minimal Windows environment (`SYSTEMROOT` / `WINDIR`, system `PATH`, the
  user's own `TEMP` / `TMP`) and run `-I -B -X utf8` with no console window; a host without a usable system root or
  temp dir fails closed (`ruby_unavailable`). POSIX behaviour, routes, codes and contract texts are unchanged.
* Source-only tools: `scripts/install_package.py`, `scripts/offline_check.py`, `scripts/run_windows_backend_tests.py`
  and the isolated suite `tests_windows/` (no host app needed). The install package file list is unchanged.

## 0.5.0 — Ruby for Hermes macOS beta v0.1.0-beta.1 (first public release)

Ruby Controls as shipped in the first public beta. Contracts `ruby-controls/v1` to `ruby-controls/v5` and the Ideas
addendum `ruby-controls/v5-ideas` (see `contract/`).

* Settings board: support intensity with a five-stop slider (Quiet, Balanced, Active, Close, Max), weekly hours,
  a day-by-hour schedule, "Just for now", temporary and daily Max support, quiet hours, busy-meeting hold,
  follow-through preferences, Pause / Stop for today / Resume.
* Follow-through style → **Check-ins** (shown only when Ruby describes `check_in_styles`): Adaptive (Ruby's default
  for a file without the field), Conversational or Quick replies, saved through preview → Confirm. A save never
  fills in or drops the field silently (`field_drop`).
* Goals, Steering, Ideas (routines through Ruby's own engine, explicit approval only) and a read-only Activity view.
* Every write is preview → single-use intent → explicit Confirm, revision- and digest-checked by Ruby.
* Protected work text is refused with `work_content` (renamed from an earlier internal code; no stored data is
  migrated).
* No network access, no telemetry, no model-facing tool, hook or command.
* Licensed under the MIT License (`license: MIT` in `plugin.yaml`); `LICENSE` is part of the install package.
