# Quote comparisons (assignments) v1

A person enters quotes in Controls, reviews what Ruby may use and when she stops, and starts the comparison. This part
keeps it (`ruby/assignments/lifecycle.py`) and works on it in scheduled steps (`ruby/assignments/worker.py`). It uses no
model, network or file of the person's, and writes no goal.

**Store.** Two side tables in `ruby.db`, `assignments` and `assignment_steps`, made by the first create. The store
version does not change, so an older Ruby opens the store and ignores them. Reading never makes them: after an upgrade
there is nothing to start.

**Row.** `id`, `revision` (goes up by one on every press, never by a scheduled step), `state`, `title`, `goal_id`,
`currency`, `budget`, `deadline`, `stop_on`, `max_checks`, `quotes` (JSON, only the newest version of each), `step`,
`consent_at` (the last start or answer), `next_wake`, `created_at`, `updated_at`.
A quote is `id, vendor, revision, as_of, currency, goods, delivery_fee, tax, delivers_by`. Amounts are decimal strings
with two places. `null` means the quote does not state it; it is never zero.

| op | from | to | fields |
|---|---|---|---|
| `create` | | `draft` | all the request fields |
| `start` | `draft`, `paused` | `active` | `id`, `revision` (the one reviewed) |
| `answer` | `waiting` | `active` | `id`, `revision` (the one shown), `quotes` (newer versions, same id and vendor) |
| `pause` | `active` | `paused` | `id` |
| `cancel` | any | `cancelled`, final | `id` |

- `next_wake` is the place in the queue of active comparisons, not a time to wait for. It is empty in every other state.
- `stop_on` is the last day Ruby may work on it, by this computer's date. After it, `start` and `answer` are refused
  (`past_stop`).
- `max_checks` (2 to 100) is a total for the whole comparison, not a daily allowance. A check is one scheduled step, also
  one that was killed or whose result was dropped. At the limit, `start` and `answer` are refused (`limit_reached`).
- Pausing twice or cancelling twice changes nothing. A pause or cancel is never refused for an old revision.
- At most 20 comparisons that are not over.

**Scheduled steps.** Ruby's mission job (`[ruby-missions m...]`, every 10 minutes) does at most one step per fire, after
its prep work. The job is still turned on only with `rubyctl missions enable`: a start does not create, enable or resume
it. An enabled job works on no comparison before its start, and a start allows no prep work. The longest-waiting active
comparison goes first, so they take turns. With none active, a fire changes nothing.

| step | result | next |
|---|---|---|
| `terms` | an amount or arrival date is not stated, or a currency differs | `waiting`, until an `answer`; no checks are used |
| `terms` | everything is stated | `active`, `compare` |
| `compare` | totals, ranking and exclusions | `compared` |

- Total = goods + delivery fee + tax. Out: `over_budget`, `late`; both limits are inclusive. Ranked by total, then
  arrival, then id.
- Each step is a row in `assignment_steps`: `claimed`, then `done` (with its `output`), `dropped` (something changed
  meanwhile, nothing was used) or `lost` (killed, taken again by a later fire). Its number of rows is `checks_used`.
- A claim lasts 9 minutes. A result is saved only if the claim, `revision`, HOLD, STOP, hours and stop date still allow it.
- HOLD and closed hours leave the comparison as it is. After a STOP, active comparisons become `paused` at the next
  fire that is allowed to work, and need a new start.

**Goal link.** `goal_id` must name an existing goal at create. Later only `linked` or `missing` is reported. Titles,
reasons and notes are never read or copied, so a deleted goal reveals nothing and the comparison goes on. The goals
switch has no effect.

**Controls.** `GET /assignments` and `POST /assignments` (`target_profile`, `op` and the fields above) both answer
`{ok, items, scheduled}`, or `{ok: false, code}`. `scheduled` says whether the mission job is registered as on. Items add
`past_stop`, `checks_used` and, while waiting, `needs` (`quote`, `field`). Ruby runs from the bytes pinned in `ASSIGNMENTS_TRUST`. `needs_assignments` is an
older Ruby and hides the card. `assignments_unavailable` after a POST means the outcome is not known: read again.
