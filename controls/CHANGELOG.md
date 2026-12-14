# Changelog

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
