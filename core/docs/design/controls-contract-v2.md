# Ruby Controls wire contract — `ruby-controls/v2` (S18 Max support; frozen 2026-12-01)

`ruby-controls/v2` is `ruby-controls/v1` (`controls-contract-v1.md`, unchanged and still pinned) plus **one optional,
temporary, bounded support boost** and **additive read-only status fields**. Everything in v1 §1–§6 still holds
unless this file says otherwise. The numbers in §3 are a **staged recommendation**: nothing becomes live until a
human previews and commits a boost; no default changes.

## 1. Compatibility

* Ruby accepts both `"schema": "ruby-controls/v1"` and `"schema": "ruby-controls/v2"` settings. A v1 document keeps
  its exact v1 normalization, digest, `effective.json` acknowledgement and preview `effects` keys.
* `describe` with no payload (what a v1 plugin sends) returns the v1 description unchanged (`contract_sha256` = the
  v1 hash). `describe {"contract": "ruby-controls/v2"}` returns the v2 description (`schema`, `contract_sha256` = the
  v2 hash, `schemas`, `support_budget` policy, `behavior_schema`). Any other contract value is `unknown_contract`.
* A v1 save over a v2 file with a boost drops the boost (the v1 schema cannot carry it). That can only lower caps.
* Rollback: a v1-only Ruby reads a v2 file as `invalid` and fails closed to the **current** behaviour.
* A saved level never raises caps. `close` stays 12 / 6 / 3 / 30 min, exactly as in v1.

## 2. `settings.json` additions (schema `ruby-controls/v2` only)

```json
{"schema": "ruby-controls/v2", "profile": "ruby", "revision": 4, "support": {"preset": "close", "checks": "close",
 "nudges": "close"}, "override": null,
 "support_boost": {"level": "max", "set_at": "2026-11-23T09:00:00-05:00", "expires_at": "2026-11-23T13:00:00-05:00"},
 "dnd": {...}, "busy_suppression": false, "follow_through": {...}}
```

* `support_boost` is nullable and absent means `null`. When it is set, it must have exactly the keys `level`,
  `set_at` and `expires_at`, and `level` must be `max`.
* Timestamps carry a UTC offset. The duration must be **15 min to 8 h**. The window must stay inside one local day
  (bands timezone) and `expires_at` may be **no later than 22:00 local**.
* A boost and an `override` cannot both be non-null. Breaking any of these rules gives `invalid:support_boost`.
* `support_boost` in a v1 document is `unknown_field`. Unknown keys inside the boost give `invalid:support_boost`.
* **Explicit commit:** a save that carries a boost must include the `digest` from `preview`; otherwise it is
  refused with `digest_required`. At save time, `set_at` must not be more than 2 min in the future, `expires_at` must
  be after now and at most 8 h from now (`invalid:support_boost`). The CAS, flock and atomic write are as in v1.
* The digest covers `support_boost` for v2 documents only.

## 3. Policy (`ruby/support_budget.py`, asserted at import)

| Knob | Saved levels (v1, unchanged) | Boost `max` (temporary) | Hard ceiling |
|---|---|---|---|
| counted texts weekday / weekend per day | ≤ 12 / 6 | 16 / 8 | 18 / 9 |
| counted texts per rolling hour | ≤ 3 | 4 | 4 |
| gap between unsolicited counted texts | none at 30, else level gap | 20 min | ≥ 20 min |
| Day Driver pings weekday / weekend / hour (only caps still at the default are raised; spacing and quiet never move) | 10 / 4 / 2 | 14 / 6 / 3 | 14 / 6 / 3 |
| `reset` (one consolidated reset/help text) | 2 / day, ≥ 3 h apart | same | — |
| `checkin` (agreed / promised check-in or its reminder) | 4 / day | same | — |
| `conversation` (reply inside a user conversation) | only ≤ 20 min after the user's bound reply; 3 / h, 8 / day | same | — |
| duration | — | 15 min – 8 h, one local day, ends ≤ 22:00 | 8 h |

**One aggregate budget.** Every counted kind shares the day and hour caps (above, `min` with the hard ceiling) on
every channel (`telegram`, `imessage`; any other channel is `unknown_channel`). That includes unsolicited interrupt
offers, Day Driver pings, rhythm, digest items, `reset`, `checkin` and `conversation`. There is no unbounded exemption.

* Support kinds are always counted and never reserved.
* Agreed kinds (`checkin`, `conversation`) skip only the unsolicited gap.
* Support kinds are also refused during support quiet hours 22:30–08:00 local (`quiet`) and under any HOLD (`held`).
* They are also subject to DND (`controls_dnd`), busy suppression (`controls_busy`) and their sub-limits
  (`reset_day_cap`, `reset_gap`, `checkin_day_cap`, `conversation_window`, `conversation_hour_cap`,
  `conversation_day_cap`).
* The reserved first brief, plan and digest, and command confirmations, are unchanged from v1 / S17.

**Never changed by support intensity:** checks cadence, interrupt ramp (`RAMP_CAPS`) and 30 min interrupt spacing,
quiet hours, bands, DND, busy suppression, HOLD / STOP, grants, executor and action levels, sources, taint and privacy
(pointer-only) policy, and command authorization. `permissions_change`, `quiet_override` and `checks_change` are
always `false`.

## 4. Effective state, expiry and restore (clock-evaluated; nothing has to fire)

`support_budget.state` is one of the following. Only `active` raises caps.

* `none`: no boost saved.
* `active`
* `expired`: now ≥ `expires_at`. `restored_at` = `expires_at`.
* `stopped`: a STOP was written at or after `set_at`, so the boost is void for good. `restored_at` = the STOP time.
* `held`: any HOLD in force (an operator, CLI or unreadable HOLD always counts; a user HOLD counts until its
  expiry). The boost resumes only if it is still in its window when the HOLD lifts.
* `superseded`: an override is active.

The tick re-evaluates the boost on every budget check (it is never cached across a tick). `effective.json`
`applied` adds `support_budget: {state, level, expires_at}` only when the settings carry a boost, and `applied.nudges`
is what was actually used.

## 5. `status` additions (read-only; additive keys only)

* `support_budget` (schema `ruby-support-budget/v1`):
  `{schema, state, saved: {level, set_at, expires_at} | null, effective: {level, nudges, active}, expires_at,
  restored_at, restores_to: {nudges_level, nudges} | null, hard_ceiling, permissions_change: false,
  quiet_override: false, checks_change: false}`.
* `counters` adds `support: {reset, checkin, conversation}` (counted today) and `boost` (bool). `day_cap` and
  `hour_cap` are the caps actually in force.
* `behavior`: the frozen optional view, schema `ruby-controls-behavior/v1`:

```json
{"schema": "ruby-controls-behavior/v1",
 "next_checkin": {"state": "scheduled|none|unknown", "at": "<iso>|null", "due_at": "<iso>|null",
                  "kind": "checkin|reminder|null"},
 "promises": {"state": "ok|unknown", "open": "<int>|null",
              "items": [{"due_at": "<iso>", "will_send_at": "<iso>|null", "kind": "checkin|reminder",
                         "state": "agreed|due|sent|deferred"}]},
 "suppression": {"state": "ok|unknown", "last": [{"at": "<iso>", "kind": "<code>", "reason": "<code>"}]},
 "code": "no_provider|invalid_provider|provider_error (only when something is unknown)"}
```

* The data comes from the optional runtime provider `ruby.followups.status_view(conn, data, now)`.
* **Absent data is `unknown`, never `none`.** A missing provider, a missing section, invalid provider output or a
  provider error all give `unknown`.
* Provider output is strict: exact keys, aware ISO timestamps, at most 10 items, and `kind` / `reason` fixed codes
  matching `[a-z][a-z0-9_:]{0,39}`. Free text (titles, message bodies) can therefore never appear. An invalid
  section is dropped whole, never passed through in part.
* `next_checkin` (top level) is the ISO time from `behavior.next_checkin.at` only when its state is `scheduled`,
  else `null`. `next_checkin_state` repeats the state, so a UI can tell `none` from `unknown`. The v1 `next_check`
  is still the next **slot**, not a promise.

## 6. Commands (as v1 §6, plus)

* `describe {"contract": "ruby-controls/v2"}` returns the v2 description (see §1).
* `preview {settings}`: for a v2 document, `effects` adds `support_budget`, either `null` or
  `{level, nudges, dayplan, kind_limits, set_at, expires_at, restores_to, hard_ceiling, permissions_change: false,
  quiet_override: false, checks_change: false, unchanged}`.
* `save` adds the refusal codes `digest_required` and `invalid:support_boost`.

Fixed error codes only; no paths, stack traces or settings text in errors.
