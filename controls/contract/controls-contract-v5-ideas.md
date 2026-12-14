# Ruby Controls contract addendum `ruby-controls/v5-ideas` (Ideas routines, engine v1)

An addendum to `ruby-controls/v5`, which stays frozen and digest-identical. It applies only when Ruby's package
carries the routine engine `ruby/ideas.py`; without it every v5 answer is exactly as in v5 (Ideas read only,
`engine: "none"`).

## Engine (Ruby)

`ruby/ideas.py` exports exactly three functions; `home` is the Ruby profile's `HERMES_HOME`:

- `view(home) -> dict`: `engine: "v1"`, `revision` (string), `routines`, `capabilities`. Read only.
- `preview(home, op, base_revision) -> dict`: `{ok: true, digest, effects: [strings]}` or `{ok: false, code}`.
  Writes nothing.
- `commit(home, op, base_revision, digest) -> dict`: `{ok: true}` or `{ok: false, code}`.

The engine owns ids, recipes, scheduling, its revision and its digest. A stale `base_revision`, a digest that does
not match the op and base, or a replayed commit fail closed (`stale_revision`, `digest_mismatch`).

## Bridge (`scripts/ruby_controls_goals.py`)

- The engine is imported lazily. Missing: status unchanged (`engine: "none"`), `ideas_preview` / `ideas_save` refuse
  `needs_ideas_engine`. Fails to import, lacks a function, raises or answers out of shape: `engine: "unavailable"`
  with `engine_code` (`engine_import`, `engine_shape`, `engine_error`) and writes refuse `engine_error`. Every other
  command is unaffected. Engine output to stdout / stderr is discarded.
- `describe` with the engine: `kinds` adds `ideas`, `read_only` is `[activity]`, `ideas_contract`
  `{schema: "ruby-controls/v5-ideas", sha256}` (this file), `ideas` bounds.
- `status.ideas` keeps `catalog` and `installed` and adds `engine: "v1"`, `revision`, `routines:
  [{id, recipe, title, description, time, days, enabled, last_result?, last_run?}]` and `capabilities:
  {recipeId: short description of the actual result}` (may include `custom`). Only catalog cards named in
  `capabilities` get `availability: "routine"` and `capability`; the rest stay `chat_only`. Unknown routine keys are
  dropped; `last_result` is capped at 4,000 characters, control characters removed, and withheld
  (`last_result: null`, `last_result_withheld: "secret"`) when it looks like a credential.
- `ideas_preview {op, base_revision}` -> `kind: "ideas"`, `ideas_contract_sha256`, `normalized` (the op, unchanged),
  `base_revision`, `digest`, `effects`. `ideas_save {op, base_revision, digest}` -> `kind: "ideas"`,
  `ideas_contract_sha256`, `saved: true`. A preview without a digest or
  without plain non-empty effects is `engine_error`: there is never a bare approval.

## Op

- Local wall time `time` `HH:MM` (00:00-23:59); `days` `daily`, `weekdays` or `weekly:<mon|tue|wed|thu|fri|sat|sun>`.
- `{action: "create", recipe, title, description, time, days}`; `{action: "edit", id, recipe, title, description,
  time, days}` (all fields); `{action: "pause" | "resume" | "remove", id}`. No other field is accepted
  (`invalid:op`, `invalid:field` with `field`). `recipe` is a catalog id or `custom`; `id`
  `[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}`; `title` 1-200 characters, `description` 0-2,000, no control characters except
  newline and tab in the description. `base_revision` is a string of 1-128 `[A-Za-z0-9_.:-]`.
- A custom routine's description is data for a recurring personal prompt or check-in, never executable
  instructions; it is stored and shown, not run. Title or description refused with a secret (`ideas_secret`) or
  with protected work text (`work_content`).

## Backend (plugin)

- `POST /ideas/preview` body `{target_profile: "ruby", base_revision, op}` -> `{ok: true, intent, digest,
  expires_in_s, effects}`. The single-use intent (120 s) is bound to `kind: "ideas"`, the profile home, the target
  profile, `base_revision`, the digest and the sha256 of the op.
- `POST /ideas/commit` the same body plus `intent`, `digest` -> `{ok: true}`; the page then reloads `/v5/state`.
- Errors `{ok: false, code}`. Invalid, stale, mismatched, expired, other-kind or replayed intents fail closed
  (`intent_invalid`, `intent_expired`); a Ruby bridge without the Ideas commands is `needs_ideas`. Browsing
  (`GET /v5/state`) never activates, schedules or writes anything.
- With a Ruby that names a different `ideas_contract` sha the plugin reports `engine: "unavailable"`,
  `engine_code: "contract_mismatch"` (no routines, every card `chat_only`) and refuses Ideas previews with
  `contract_mismatch`.
