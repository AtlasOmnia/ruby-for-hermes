# Changelog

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
