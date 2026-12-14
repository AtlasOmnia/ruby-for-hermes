# Ruby Controls wire contract — `ruby-controls/v1` (frozen 2026-12-01)

One authority: Ruby's `ruby/controls.py` validates, normalizes, digests, saves (CAS) and enforces these settings.
The Ruby Controls desktop plugin never writes Ruby files itself; it calls Ruby's installed entry script
`<ruby profile home>/scripts/ruby_controls.py` (JSON on stdin, one JSON object on stdout). A byte-identical copy of
this file ships in the plugin repository (`contract/controls-contract-v1.md`) and both test suites pin its SHA-256.

## 1. Files (inside the Ruby profile workspace `<home>/workspace/controls/`)

| File | Writer | Meaning |
|---|---|---|
| `settings.json` | `ruby_controls.py save` only (human UI Save, CAS) | the user's saved preferences |
| `effective.json` | Ruby tick only (`controls.acknowledge`) | what the runtime actually loaded and used |
| `.lock` | both writers | `flock` serializing CAS saves and acknowledgements |

The `controls` directory and both files must be real (no symlinks); a symlinked or oversized (> 8192 bytes) file is
`invalid`. Writes are `O_EXCL` temp file + `fsync` + `os.replace` (atomic). Nothing else in the workspace is touched
by `save`.

## 2. `settings.json` (schema `ruby-controls/v1`)

```json
{"schema": "ruby-controls/v1", "profile": "ruby", "revision": 3,
 "saved_at": "2026-12-01T15:00:00-05:00", "saved_via": "controls-ui",
 "support": {"preset": "balanced", "checks": "balanced", "nudges": "balanced"},
 "override": {"level": "quiet", "set_at": "...", "expires_at": "..."} ,
 "dnd": {"enabled": true, "timezone": "America/New_York",
         "weekday": {"start": "21:30", "end": "07:30"}, "weekend": null},
 "busy_suppression": true,
 "follow_through": {"one_thing": true, "starting_help": true, "transition_reminders": true,
                    "no_reply_followup": false, "dismissed_stay_dismissed": true, "tone": "gentle"}}
```

Strict allowlist: unknown keys anywhere are refused (`unknown_field`). `profile` must equal the profile directory name
of the workspace (`wrong_profile`). `revision` starts at 1; a save must name `base_revision` = the current revision
(`0` when no file exists) or it is refused with `stale_revision` and the current revision.

* `support.preset` ∈ `current | quiet | balanced | active | close | custom`. `checks` / `nudges` ∈
  `current | quiet | balanced | active | close`. A named preset sets both dimensions to its own name; `custom` lets them
  differ; `current` = both `current` (the installed behaviour, unchanged).
* `override` (optional, nullable): `level` ∈ `quiet | balanced | active | close`, `expires_at` 15 min – 24 h after
  `set_at`. After `expires_at` the runtime uses `support` again (deterministic, survives restarts: expiry is evaluated
  against the clock, nothing has to fire).
* `dnd.timezone`: an IANA zone name. Windows `HH:MM`–`HH:MM`, `start != end`; `start > end` crosses midnight. A window
  belongs to the local day it **starts** in that zone (Mon–Fri start → `weekday`, Sat/Sun start → `weekend`); `null`
  = no window that day type. DST: wall-clock comparison in the zone (a window spanning a skipped/repeated hour simply
  follows the wall clock).
* `follow_through.tone` ∈ `default | brief | direct | gentle`.

Missing file, missing block or missing key = the **current** installed behaviour (§4 defaults). No preset is ever
selected implicitly; the UI shows "Current (installed)" until a human chooses and saves.

## 3. Levels (code constants in `ruby/controls.py`; the plugin reads them from `describe`)

Checks = minutes between lightweight checks per band (on the existing `*/30 8-22` cron grid; each check runs the
deterministic wake gate, the local model only when it wakes; no cloud fallback):

| level | weekday | evening | weekend |
|---|---|---|---|
| current | 30 | 60 | 90 |
| quiet | 90 | 120 | 180 |
| balanced | 60 | 60 | 90 |
| active | 30 | 60 | 60 |
| close | 30 | 30 | 30 |

Nudges = counted proactive texts across every surface (S17 global budget) and the minimum gap between counted texts:

| level | weekday/day | weekend/day | per rolling hour | min gap |
|---|---|---|---|---|
| current | 12 | 6 | 3 | 30 min |
| quiet | 4 | 2 | 1 | 120 min |
| balanced | 8 | 4 | 2 | 60 min |
| active | 12 | 6 | 3 | 30 min |
| close | 12 | 6 | 3 | 30 min |

Envelope (hard, asserted in code and tests): day caps ≤ 12 weekday / 6 weekend, ≤ 3 per hour, gap ≥ 30 min. The
reserved first brief / plan / digest per day stay uncounted exactly as in S17; command confirmations unchanged.
No level changes overnight silence, bands, executor levels, toolsets, grants, source permissions, learned facts, the
never-list, HOLD ownership, STOP invalidation, taint/privacy (pointer-only) policy or command authorization.

## 4. Runtime semantics (enforced by Ruby code)

| Setting | Mechanism | Current default |
|---|---|---|
| checks | `schedule.slot_at(now, interval)` slot due check in `tick.run`; slot key `<date>/<band>/<i>` (current) or `<date>/<band>@<min>/<i>` | current |
| nudges | `caps.global_claim` day/hour caps + min gap for counted kinds; `caps.send_decision` min spacing | current |
| dnd | tick records `gated_off_band` / reason `controls_dnd` (no judgment, slot not consumed); `caps.global_claim` refuses every proactive kind (`controls_dnd`); confirmations exempt | off |
| busy_suppression | a busy, non-all-day calendar event covering now in the tick snapshot sets `busy_until` and the tick records `gated_off_band` / `controls_busy` before judgment; `global_claim` refuses proactive kinds until it ends (`controls_busy`) | off |
| one_thing | interrupt offer refused while the latest live offer from the last 3 h has no feedback (`controls_one_thing`) | off |
| no_reply_followup=false | follow-up interrupt offers refused (`controls_no_followup`) | true (allowed) |
| dismissed_stay_dismissed | 👎 / not-useful mute lasts 3650 days instead of the judge `mute_days` | off |
| transition_reminders=false | Day Driver `ping` kind refused at `global_claim` (`controls_transitions`) + judge guidance | true |
| starting_help, tone | guidance lines in the local judge prompt (`USER PREFERENCES` section; absent when all current) | off / default |
| override | replaces checks+nudges until `expires_at` | none |

Invalid / unreadable / wrong-profile settings fail closed to the **current** behaviour (never more permissive than
the installed release) and `effective.json` reports `source_state: "invalid"` with a fixed code.

## 5. `effective.json` (schema `ruby-controls-effective/v1`, written only by the Ruby tick)

`{schema, profile, revision, settings_digest, source_state (absent|ok|invalid), code, observed_at, tick_id,
ruby_version, applied: {checks, nudges, checks_level, nudges_level, dnd, busy_suppression, follow_through,
override, override_expired}, busy_until}`. `revision`/`settings_digest` are exactly those of the settings the tick
used. The UI may say **Loaded** only when `effective.revision == settings.revision` and the digests match; a
successful save alone is **Saved – waiting for Ruby**. Under HOLD the tick acknowledges nothing (HOLD rule).

## 6. `ruby_controls.py` commands (stdin JSON → stdout JSON; exit 0; `{"ok": false, "code": ...}` on refusal)

* `describe` → levels, envelope, enums, defaults (no state read).
* `status` → `{settings, settings_state, effective, pending, hold, counters, next_check, permissions, now}`.
* `preview {settings}` → `{normalized, digest, effects}`; writes nothing.
* `save {settings, base_revision, digest}` → `{revision, digest}`; refuses `stale_revision`, `digest_mismatch`,
  `invalid:<field>`, `wrong_profile`, `unsafe_path`, `too_large`.
* `control {action: pause_1h | stop_today | resume}` → user HOLD by `ui` (1 h / until next 04:00 + STOP marker +
  void pending asks) or lift a user (`ui` / `phone`) HOLD only; a CLI / auto-stop HOLD is `refused`.

Fixed error codes only; no paths, stack traces or settings text in errors.
