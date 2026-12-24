# Quote comparisons (assignments) v1

A person enters quotes in Controls, reviews what Ruby may use and when she stops, and starts the comparison. This part
keeps it: `ruby/assignments/lifecycle.py`. It uses no model, network, scheduled job or other file, and writes no goal.

**Store.** One side table, `assignments`, in `ruby.db`, made by the first create. The store version does not change, so
an older Ruby opens the store and ignores the table. Reading never makes it: after an upgrade there is nothing to start.

**Row.** `id`, `revision` (goes up by one on every change), `state`, `title`, `goal_id`, `currency`, `budget`,
`deadline`, `stop_on`, `max_checks`, `quotes` (JSON), `next_wake`, `created_at`, `updated_at`.
A quote is `id, vendor, revision, as_of, currency, goods, delivery_fee, tax, delivers_by`. Amounts are decimal strings
with two places. `null` means the quote does not state it; it is never zero.

| op | from | to | fields |
|---|---|---|---|
| `create` | | `draft` | all the request fields |
| `start` | `draft`, `paused` | `active` | `id`, `revision` (the one reviewed) |
| `pause` | `active` | `paused` | `id` |
| `cancel` | any | `cancelled`, final | `id` |

- `next_wake` is set only by `start` (due at once) and cleared by `pause` and `cancel`.
- `stop_on` is the last day Ruby may work on it, by this computer's date. After it, `start` is refused (`past_stop`).
- `max_checks` is a total for the whole comparison, not a daily allowance.
- Pausing twice or cancelling twice changes nothing. A pause or cancel is never refused for an old revision.
- At most 20 comparisons that are not over.

**Goal link.** `goal_id` must name an existing goal at create. Later only `linked` or `missing` is reported. Titles,
reasons and notes are never read or copied, so a deleted goal reveals nothing and the comparison goes on. The goals
switch has no effect.

**Controls.** `GET /assignments` and `POST /assignments` (`target_profile`, `op` and the fields above) both answer
`{ok, items}`, or `{ok: false, code}`. Ruby runs from the bytes pinned in `ASSIGNMENTS_TRUST`. `needs_assignments` is an
older Ruby and hides the card. `assignments_unavailable` after a POST means the outcome is not known: read again.
