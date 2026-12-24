# Ruby Controls contract addendum `ruby-controls/v5-dayplan-picks` (choosing today's tasks from a list without due dates)

An addendum to `ruby-controls/v5`, which stays frozen and digest-identical. It covers one read and one write: the
undated open tasks the day plan may use today, and the user's choice of which of them belong in today's plan. Controls
reads no task list itself and changes nothing in one.

## Bridge (`scripts/ruby_controls_goals.py`)

- `describe` adds `dayplan_picks_contract` `{schema: "ruby-controls/v5-dayplan-picks", sha256}` (this file).
- `dayplan_picks` (no payload) -> `kind: "dayplan_picks"`, `date` (today, local `YYYY-MM-DD`), `max` (20) and `tasks`: a list
  of `{ref, title, lane, picked}` for the undated open tasks Ruby saw at its last check of the chosen task list. Nothing is
  read from the list for this. `title` is the list's own title (at most 200 characters); a WORK task is not listed. (No
  connected task list marks a task outside WORK as pointer-only or local-only, so the lane is the whole rule.) `picked` is `true` for today's picks. An empty list means Ruby has not seen undated tasks; it never means the
  list was read and found empty.
- `dayplan_pick {refs: [ref, ...]}` -> `kind: "dayplan_picks"`, `saved: true`, `date`, `picked` (the count). Today's picks
  become exactly `refs` (`[]` clears them). A pick lasts until the end of the local day. Refusals: `invalid:field`
  (anything but a list of at most 20 strings), `not_found` (a ref that is not listed), `no_store`, `store_busy`.
- Dated tasks are planned without a pick; this choice adds undated tasks to the same plan. It turns nothing on: the day
  plan's own mode decides whether a plan is made.

## Backend (plugin)

`GET /dayplan/picks` passes the read on, and `POST /dayplan/picks {target_profile, refs}` (exactly these fields) is taken,
only when Ruby names this addendum by its digest. Otherwise the page leaves the card out and the write answers
`needs_dayplan_picks` (none named) or `contract_mismatch`.
