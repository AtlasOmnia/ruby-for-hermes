# Ruby Controls contract addendum `ruby-controls/v5-prep` (review of the overnight ideas)

An addendum to `ruby-controls/v5`, which stays frozen and digest-identical; `status` is unchanged. It covers one read and
one write: showing the ideas of Ruby's overnight pass, and keeping whether each was useful. Nothing in it sends, offers,
prepares or schedules anything, and no answer turns anything on.

## Bridge (`scripts/ruby_controls_goals.py`)

- `describe` adds `prep_contract` `{schema: "ruby-controls/v5-prep", sha256}` (this file).
- `prep_state` -> `prep`. `{on: false}` when the overnight pass is off (`controls/prep.json` absent or `mode: off`), with
  `code: "prep_config"` when that file cannot be read. Otherwise `on: true` and:
  - `ideas: [{id, text, day}]`: accepted ideas of the last 14 nights (up to last night) without an answer, newest first.
    `text` is the exact sentence Ruby could offer: the item's own title and time and fixed words, never the model's.
    `day` is the morning it would have been said.
  - `nights` (14), `looked` (nights completed in them), `quiet` (of those, nights with nothing coming up), `found` (ideas
    accepted in them, every kind), `later` (ideas whose title Ruby has not read yet), `missed` (ideas never answered that
    can no longer be shown, of any age).
  - `reviewed`, `useful`, `span` (days from the first to the last reviewed night), `bar`
    `{reviews: 20, share: 70, days: 14}` and `met`. All answers ever given count.
- Left out: work-lane and local-only items, also when any record Ruby still has marks them so later; items found in
  conversations, whose title the model wrote; a full title that looks like a credential or echoes a protected work
  phrase; and what started before 8:00 that morning. The text of an idea is never stored.
- `prep_review {id, answer}` -> `kind: "prep"`, `saved: true`, `id`, `answer`, `reviewed`, `useful`, `span`, `bar`, `met`.
  Only a listed idea, or one that already has an answer, can be answered (`not_found`); a later answer replaces the
  earlier one. Refusals: `invalid:field`, `prep_off`, `prep_config`, `not_found`, `store_busy`, `store_version`,
  `no_store`.

## Backend (plugin)

`GET /prep/state` and `POST /prep/review {target_profile, id, answer}`: one press, no nonce, like `/notices`. Exactly
these fields. Ruby must name this addendum by its digest, or the answer is `contract_mismatch` (`needs_prep` when it
names none).
