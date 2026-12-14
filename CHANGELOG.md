# Changelog

All notable changes to Ruby for Hermes are listed here. Releases cover both components in this repository; each
component also keeps its own version.

## Unreleased — Controls 0.5.1

- Require confirmation for quick controls, preserve drafts during failed refreshes and withdraw outdated approvals.
- Check contracts before writes, bound JSON parsing and refuse cross-worker intent redemption. Use one dashboard worker.
- Ruby and feedback 0.18.3: support both scheduler signatures, reject stale check-ins, enforce service stop and restrict outbound requests.
- Harden installer paths, queue handling, secret filtering, vault isolation, workspace modes and Windows file writes.
- WAL sources require a usable macOS observer and live sidecars; unavailable sources are refused. See `core/SQLITE-OBSERVER.md`.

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
