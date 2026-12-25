# Quote comparisons (assignments) v1

A person enters quotes in Controls, reviews what Ruby may use and when she stops, and starts the comparison. This part
keeps it (`ruby/assignments/lifecycle.py`) and works on it in scheduled steps (`ruby/assignments/worker.py`). It uses no
model, network or file of the person's, and writes no goal.

**Store.** Two side tables in `ruby.db`, `assignments` and `assignment_steps`, made by the first create. The store
version does not change, so an older Ruby opens the store and ignores them. Reading never makes them: after an upgrade
there is nothing to start.

**Row.** `id`, `revision` (goes up by one on every press, never by a scheduled step), `state`, `title`, `goal_id`,
`currency`, `budget`, `deadline`, `stop_on`, `max_checks`, `quotes` (JSON, only the newest version of each), `step`,
`consent_at` (the last start, answer or revised quote), `next_wake`, `created_at`, `updated_at`.
A quote is `id, vendor, revision, as_of, currency, goods, delivery_fee, tax, delivers_by`. Amounts are decimal strings
with two places. `null` means the quote does not state it; it is never zero. Each quote has its own `currency`, as the
person entered it. Ruby never changes it; only an `answer` or `revise` with a new version does.

| op | from | to | fields |
|---|---|---|---|
| `create` | | `draft` | all the request fields |
| `start` | `draft`, `paused` | `active` | `id`, `revision` (the one reviewed) |
| `answer` | `waiting` | `active` | `id`, `revision` (the one shown), `quotes` (newer versions, same id and vendor) |
| `revise` | `active`, `waiting`, `compared` | `active` | as `answer` |
| `pause` | `active` | `paused` | `id` |
| `close` | `compared` | `closed`, final | `id`, `revision` (the result shown) |
| `cancel` | any but `closed` | `cancelled`, final | `id` |

- `next_wake` is the place in the queue of active comparisons, not a time to wait for. It is empty in every other state.
- `stop_on` is the last day Ruby may work on it, by this computer's date. After it, `start`, `answer` and
  `revise` are refused (`past_stop`).
- `max_checks` (2 to 100) is a total for the whole comparison, not a daily allowance. A check is one scheduled step, also
  one that was killed or whose result was dropped.
- A result takes 1 more check when `step` is `compare`, 2 when it is `terms`, and 3 when it is `terms` and the quotes leave
  something to ask for (`steps_left`): Ruby reads them, asks, reads the answer and compares. With fewer left, `start`,
  `answer` and `revise` are refused (`limit_reached`), judged on the quotes as they would be saved, and no scheduled step
  is taken. So a partial answer needs 3 and a complete one 2. `create` refuses a lower `max_checks` (`invalid:max_checks`).
- A comparison saved earlier with too low a limit stays readable. It can be cancelled, and while active also revised.
- Pausing, closing or cancelling twice changes nothing. A pause or cancel is never refused for an old revision.
- At most 20 comparisons that are not over (`closed`, `cancelled`).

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

**Result.** What the `compare` step saved is the result: `at`, `decision` (`choose`, or `no_match` when none is within the
limits), `ranking`, `totals`, `excluded`, and per quote its `sources` (revision and quote date) and `checked` (when Ruby
worked it out).

- A missing term or another currency is `waiting` and has no result. Ruby never converts a currency.
- Items show it only while `compared` or `closed`. `revise` takes it back in the same transaction, so there is never more
  than one, and never one from an older quote. The step rows keep the earlier outputs; no reader shows them.
- After `revise`, Ruby works out only the revised quote again and ranks all. The other quotes keep their `checked` time.
- Delivered means shown in Controls; no message is sent. The person may still revise until they press Close.
- Ruby never closes a comparison. `close` records no choice and changes no goal. HOLD, the stop date and the check limit
  do not block it.

**Goal link.** `goal_id` must name an existing goal at create. Later only `linked` or `missing` is reported. Titles,
reasons and notes are never read or copied, so a deleted goal reveals nothing and the comparison goes on. The goals
switch has no effect.

**Controls.** `GET /assignments` and `POST /assignments` (`target_profile`, `op` and the fields above) both answer
`{ok, items, scheduled}`, or `{ok: false, code}`. `scheduled` says whether the mission job is registered as on. Items add
`past_stop`, `checks_used`, `checks_needed` (the fewest further checks until a result; when waiting, after a complete
answer; no meaning once compared or over), `result` (or null) and, while waiting, `needs` (`quote`, `field`). Ruby runs from the bytes pinned in `ASSIGNMENTS_TRUST`. `needs_assignments` is an
older Ruby and hides the card. `assignments_unavailable` after a POST means the outcome is not known: read again.
