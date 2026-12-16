# Ruby Controls contract v4 (`ruby-controls/v4`)

Status: built 2026-12-04 (design decisions 2026-12-04).
v1, v2 and v3 stay frozen, readable and digest-identical. Ruby is still the only writer of `controls/settings.json`;
every save is previewed, digest-bound when anything is above Close, and revision-checked (CAS).

## 1. Document
```
{ "schema": "ruby-controls/v4", "profile": "ruby",
  "intensity": { "default": LEVEL|"current"|"custom", "schedule": [RULE...], "custom": {checks, nudges}|null },
  "override":  { "level": LEVEL, "set_at": ISO, "expires_at": ISO } | null,
  "hours": { "timezone": IANA, "days": { mon..sun: {"start": HH:MM, "end": HH:MM|"24:00"} | "off" },
             "evening_from": HH:MM, "quiet_extra": [ {"days": [..], "start", "end"} ], "busy_suppression": bool },
  "follow_through": { one_thing, starting_help, transition_reminders, no_reply_followup, dismissed_stay_dismissed,
                      tone, "timings": { "one_thing_window_min": 30..720 step 30, "reminder_after_min": 15..240 step 15 } } }
LEVEL = quiet | balanced | active | close | max            RULE = {days, start, end, level: off | LEVEL}
```
Stored files add `revision`, `saved_at`, `saved_via`. Unknown fields are refused. The machine-readable schema is
`ruby/schema/controls-v4.schema.json` (hash pinned in tests).

## 2. Meaning
- One slider, five stops. Max = 16 / 8 per day, 4 per hour, 20 min gap (hard ceiling 18 / 9 / 4 / 20 unchanged),
  Day Driver 14 / 6 / 3, follow-through features on; v4 Max looks every 30 min.
- `schedule` rules give a level for times of the week (the hour strip compiles to them). `off` = quiet for that time.
- One `override` (Just for now), any level including Max; ends by itself; 15 min to 24 h; starts now.
- Precedence: hours floor > STOP / HOLD / Pause > hours and `off` rules > quiet_extra / busy > override > schedule >
  default. HOLD voids Max; a STOP voids an override Max set before it and any schedule / default Max for the rest of
  that local day; a void Max falls through to the next source (never above Close).
- Hours: one end time per day; Ruby is fully quiet outside the hours. Enforced twice and independently: the tick gate
  (early exit before lease / store / tick row) and the send floor in `caps.global_claim` (fails closed).
  Confirmation replies to the user's own commands are not blocked (unchanged since v1).
- `hours.timezone` must be an installed IANA zone such as `Asia/Kathmandu`. The default remains `America/New_York`. Save hours, then run `rubyctl.py reschedule --dry-run` and `rubyctl.py reschedule` to align existing jobs; saving alone does not move jobs.
- Rules must sit inside each listed day's hours; configured rhythm / digest times must sit inside the hours; both are
  refused, never clipped (`invalid:intensity_outside_hours`, `invalid:hours_conflict`).
- Stop for today (Controls) ends at the next day's start. The dream runs only while the hours are closed and skips a
  gap shorter than 2 h.

## 3. Refusal codes
`invalid:intensity`, `invalid:intensity_schedule`, `invalid:intensity_outside_hours`, `invalid:hours`,
`invalid:hours_timezone`, `invalid:hours_conflict` (+`conflicts`), `invalid:override`, `invalid:follow_through`,
`unknown_field`, `wrong_profile`, `digest_required`, `digest_mismatch`, `stale_revision`, `schema_downgrade`
(+`stored_schema`), `invalid:allow_downgrade`, `invalid:hours` (control `pause`).

## 4. Downgrade guard (changes a rule of the frozen v1-v3 contracts; design decision 2026-12-04)
A save whose schema is older than the stored one is refused with `schema_downgrade` unless the request carries
`"allow_downgrade": true`. An older page can therefore no longer silently drop newer fields.

## 5. Older code reading v4
Ruby at v3 or earlier treats a v4 file as invalid and falls back to installed behaviour (frozen v1-v3 promise).

## 6. Commands (`ruby_controls.py`)
`describe {"contract": "ruby-controls/v4"}` -> levels, level table, hours default, bounds, precedence.
`status` adds `v4` (level, source, until, hours today, next start, today's plan) for v4 files only; v1-v3 bytes unchanged.
`status {"contract": "ruby-controls/v4"}` also adds, for a v1-v3 (or absent) file, `v4_upgrade` (the v4 document Ruby's own
`to_v4` makes of it: DND windows, a running override or boost) and `v4_upgrade_refused` (code, or null). A page saves that
document, never its own mapping; when `v4_upgrade_refused` is set it saves nothing and points to the installer. `status`
without that payload is unchanged.
`preview` returns `effects.week` (plain-language plan per day, e.g. "5–7 pm: Balanced").
`save` accepts `allow_downgrade`. `control` adds `{"action": "pause", "hours": 1..24}`.
