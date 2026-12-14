# Ruby Controls contract `ruby-controls/v5` (Goals, Ideas, Steering, Activity)

Frozen with the first v5 build. v1-v4 stay frozen and digest-identical; v5 is a separate document kind served by a
separate Ruby entry, `scripts/ruby_controls_goals.py`, so the v4 settings document, its revision, its downgrade
guard and `ruby_controls.py` are unchanged.

## Entry

`python ruby_controls_goals.py <command>`, one JSON object on stdin and stdout, exit 0. Refusal:
`{"ok": false, "code": <fixed code>, ...detail}`. The data dir is `$HERMES_HOME/workspace` of the profile named
`ruby`; the caller never passes a path.

| Command | Payload | Answer |
|---|---|---|
| `describe` | none | `schema`, `contract_sha256`, `kinds` (writable: goals, steering), `read_only` (ideas, activity), `mechanism` labels, `goals` bounds and ops, `steering` bounds, refusal `codes` |
| `status` | none | `goals` (switch, writable, revision, list), `steering` (text, sha, mutes), `ideas` (catalog, installed P0 jobs), `activity` (cron jobs, recent ticks, inbox, model health, alerts) |
| `goals_show` | `goal` (slug or id) | one goal with milestones, subgoals, latest 20 entries, notes page (capped) |
| `goals_preview` | `op` | `normalized`, `digest`, `revision`, `effects` (plain sentences) |
| `goals_save` | `op`, `digest`, `base_revision` | `saved`, new `revision`, Ruby's `line` |
| `steering_preview` | `text` | `normalized`, `digest`, `base_sha`, `effects` |
| `steering_save` | `text`, `digest`, `base_sha` | `saved`, `sha`, `chars` |

## Goals

- Ops: `create {title, category, why?, target?, parent?}`, `update {goal, title?, why?, target?, category?,
  momentum?}`, `progress {goal, text}`, `note {goal, text}`, `milestone_add {goal, title, due?}`,
  `milestone_done {goal, milestone}`, `complete {goal}`, `delete {goal}`. No other field is accepted.
- The write is Ruby's Goals Slice 1 code with actor `controls` and provenance `told`; the goals switch
  `workspace/controls/goals.json` must be `on` (`goals_off` otherwise; Controls never turns it on).
- Revision = newest `goal_events.id` + newest `goal_entries.id` (0 when none; both only grow). A save whose `base_revision` differs is `stale_revision` with
  `current_revision`; a digest that does not match the normalized op is `digest_mismatch`.
- No reopen, no goal-owned jobs (Ruby has none yet), no GOAL.md full edit (append-only dated note).

## Steering

- File `workspace/PROACTIVE_PREFERENCES.md`, at most 4,000 characters, UTF-8, no control characters except newline
  and tab. Refused: `steering_secret` (Ruby's secret detector), `work_content` (echo of a protected record phrase),
  `invalid:steering`, `unsafe_path` (symlink or not a regular file). CAS by the sha256 of the file bytes
  (`absent` when missing).
- Mechanism: guidance to Ruby's chat agent. No Ruby code reads this file in v5. Mutes and rhythm mutes are shown
  read-only (kind, source, date; never the muted item).

## Ideas and Activity (read only)

- Ideas: the design's seed recipes, each `availability: chat_only`, with reads, creates, never-without-yes gates
  and a set-up phrase to send Ruby in chat. Nothing is installed, scheduled or activated through Controls.
  "Installed" lists only Hermes cron jobs of this profile whose names start with `[ruby-p0]`.
- Activity: this profile's Hermes cron jobs (name, state, last status code, failure streak, last/next run; never
  `last_error` text), the 12 most recent ticks (time, decision, outcome codes), the mail source as the ticks saw it
  (state ok / failed / dark when no good scan in 2 h / not_configured, item count, code), and `model_health` from
  Ruby's outage record. `alerts` counts failing jobs plus a degraded model and a failed or dark inbox.

## Backend (plugin)

`GET /v5/state`, `POST /goals/show`, `POST /goals/preview` -> nonce, `POST /goals/commit`,
`POST /steering/preview` -> nonce, `POST /steering/commit`. The nonce binding carries `kind` (`goals` /
`steering`), the profile home, the target profile, the base revision or sha and the digest; a goals nonce cannot
commit steering. A Ruby without the v5 entry answers `needs_v5` and the page shows only the v4 page.
