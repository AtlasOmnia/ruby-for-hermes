# Ruby Controls wire contract — `ruby-controls/v3` (daily Max hours; frozen 2026-12-04)

`ruby-controls/v3` is `ruby-controls/v2` (`controls-contract-v2.md`, unchanged and still pinned) plus **one optional
daily Max support schedule** and **additive read-only status / preview fields**. Everything in v2 §1–§6 (and v1)
still holds unless this file says otherwise.

Design decision (2026-12-04): Max support hours are set once in Ruby Controls as a **daily
schedule** that repeats every local day (for example 08:00–22:00), and **quiet hours are kept**: Max never messages between
22:00 and 08:00.

## 1. Compatibility

* Ruby accepts `ruby-controls/v1`, `/v2` and `/v3` settings. v1 and v2 documents keep their exact normalization,
  digest, acknowledgement and preview `effects` keys.
* `describe` with no payload returns the v1 description; `{"contract": "ruby-controls/v2"}` the v2 description,
  byte-identical to before; `{"contract": "ruby-controls/v3"}` the v3 description (`schema`, `contract_sha256` = the v3
  hash, `schemas` = v1, v2, v3, `support_budget`, `support_schedule` policy, `behavior_schema`). Any other value is
  `unknown_contract`. A v3 plugin asks for v3, then v2, then v1.
* A v1 or v2 save over a v3 file drops the schedule (those schemas cannot carry it). That can only lower caps.
* Rollback: a v2-only Ruby reads a v3 file as `invalid` and fails closed to the **current** behaviour.
* The one-off `support_boost` is unchanged (15 min–8 h, starts now, one local day, ends by 22:00). A v3 document may
  carry both; Max is on while either is in force.
* Migration: an existing v2 `settings.json` (with or without `support_boost`) needs no rewrite and reads exactly as
  before. Saving a schedule writes a v3 document that keeps every other saved choice; a one-off boost is carried only
  if it is still savable at that moment (v2 §4 clock rules), otherwise it is dropped (it has already ended).

## 2. `settings.json` additions (schema `ruby-controls/v3` only)

```json
{"schema": "ruby-controls/v3", "profile": "ruby", "revision": 5, "support": {...}, "override": null,
 "support_boost": null,
 "support_schedule": {"level": "max", "start": "08:00", "end": "22:00"},
 "dnd": {...}, "busy_suppression": false, "follow_through": {...}}
```

* `support_schedule` is `null` (off) or exactly `{level, start, end}`: `level` = `"max"`, `start` / `end` =
  `HH:MM` local wall time in `America/New_York` (the bands timezone).
* Rules, each refused with `invalid:support_schedule` (never silently clamped):
  * `start` >= `08:00` and `end` <= `22:00`, so the window can never reach quiet hours (22:00–08:00). Support kinds
    also keep the v2 quiet window `SUPPORT_QUIET` 22:30–08:00 and the user's Day Driver quiet window.
  * `start` < `end` and at least 15 min long. No overnight window.
* A save carrying a non-null schedule needs the previewed `digest` (`digest_required` otherwise), like a boost.
* No 8 h limit and no "must start now" rule on this path; those stay for `support_boost` only.

## 3. Policy

Same Max numbers as v2 §3 while the window is in force: 16 per weekday / 8 per weekend day / 4 per rolling hour,
20 min gap between unsolicited texts, hard ceiling 18 / 9 / 4 / 20, Day Driver 14 / 6 / 3, kind limits unchanged.
No permission, grant, source, check-cadence, quiet-hour or command-authorization change.

## 4. Effective state (clock-evaluated every check; nothing has to fire)

Evaluated against the local clock (`America/New_York`, DST-safe: each day's window is built from that day's wall
time). Schedule states, first match wins:

| state | when |
|---|---|
| `none` | no schedule saved |
| `off_hours` | now is outside today's `[start, end)` |
| `stopped` | a STOP happened on this local day; Max stays off until the next day's window |
| `held` | any HOLD in force (user pause, stop-for-today, operator / CLI HOLD, unreadable HOLD) |
| `superseded` | a temporary override is active |
| `active` | otherwise; only this raises caps |

STOP / HOLD / pause therefore always win. Caps use the Max budget while the boost **or** the schedule is `active`.

## 5. `status` / preview additions (additive keys only)

* `status.support_budget.state` is `active` while either source is in force (then `expires_at` = when that Max budget
  ends); otherwise the one-off boost's own v2 state. New keys, present only for a v3 file with a schedule:
  `source` (`boost` | `schedule` | `null`) and `schedule`:
  `{saved, state, active_now, until, today: {start, end}, next_start, timezone, repeats: "daily"}`.
  `until` is today's end while active ("Max on now until 22:00"); `next_start` is the next window start strictly after
  now ("next starts 08:00").
* `preview` `effects.support_schedule` (v3 documents with a schedule): `{level, start, end, repeats, nudges, dayplan,
  kind_limits, restores_to, window, allowed: ["08:00", "22:00"], hard_ceiling, permissions_change: false,
  quiet_override: false, checks_change: false, unchanged}`.
* `effective.json` `applied.support_schedule` = `{state, level, start, end}` (v3 files with a schedule only).

## 6. Commands

As v2 §6. `preview` evaluates `window` against Ruby's clock (`RUBY_NOW` in synthetic harnesses only).
