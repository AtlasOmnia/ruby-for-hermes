# Ruby Controls contract addendum `ruby-controls/v5-prep-offers` (sending one overnight idea a day)

An addendum to `ruby-controls/v5-prep`, which stays frozen and digest-identical, as does `ruby-controls/v5`. It covers one
value and one write: the user's on/off choice for letting at most one overnight idea a day become an ordinary offer.
Controls sends nothing itself.

## Bridge (`scripts/ruby_controls_goals.py`)

- `describe` adds `prep_offers_contract` `{schema: "ruby-controls/v5-prep-offers", sha256}` (this file).
- `prep_state` adds `offers` `{on, practice, held}` beside `prep` while the overnight pass is on. `on` is the user's choice,
  `false` until they turn it on. While `prep.met` is `false` nothing is sent, also when `on` is `true`. `practice` is `true`
  in practice mode: an idea is then written down, not sent. `held` says why Ruby held back an idea at a check in the past 24
  hours, or `null`: `work` (that night's model call saw work items, so its ideas go by iMessage only, and iMessage is not
  in use) or `source` (a connected source could not be read). It is `null` while `on` or `met` is `false`, and is cleared by a
  change of the choice, by a send, and by a check that finds neither reason.
- `prep_offers {on: true | false}` -> `kind: "prep_offers"`, `saved: true`, `on`, `reviewed`, `useful`, `span`, `bar`, `met`.
  `on: true` is refused with `prep_bar`, and nothing is written, while the bar is not met. `on: false` is always taken.
  Other refusals: `invalid:field`, `prep_off`, `prep_config`, `store_busy`, `store_version`, `no_store`.
- Only this command changes the choice. No answer, and no count, turns it on.

## Ruby (`ruby/prep_offers.py`)

Ruby checks the choice and the bar again before each send. Where a host relay collects the text later, she checks the
overnight pass, the choice, the bar and the topics below again when it is collected. The text is the sentence `prep_state` shows. It goes out as an
ordinary offer, through every check, limit and quiet hour a check-in's offer has, at most once a local day.

An idea that touches a topic the user listed under "Never tell me about" (the steering page) is left out, whether or not
the page is shown to the model. Ruby compares words in code; no model reads the page for this. The page can only take an
idea away. If it is there but cannot be read, nothing is sent. Nothing from it is stored, logged, sent or reported to
Controls: `prep_state` and `prep_offers` do not say that a topic held an idea back.

## Backend (plugin)

`GET /prep/state` passes `offers` on, and `POST /prep/offers {target_profile, on}` (one press, no nonce, exactly these
fields) is taken, only when Ruby names this addendum by its digest. Otherwise `offers` is left out, the review works as
before, and the write answers `needs_prep_offers` (none named) or `contract_mismatch`.
