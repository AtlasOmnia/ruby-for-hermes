# Ruby Beta 9 practice simulation (`rubysim`)

Ruby Beta 9 lets you practise how Ruby would prepare, ask for and carry out everyday actions. Everything runs in a
**simulated** world with fictional data. Nothing is sent, booked, bought or changed outside the simulation. Every
outcome is labelled `simulated`, `refused`, `failed` or `unknown`, and every screen ends with the same line:

> Simulation only: nothing was sent, booked, bought or changed outside this simulation.

The simulation lives in `core/rubysim/`. Ruby, its plugins, scripts and jobs never import it. It is not installed
into any Hermes profile. It has no route to the Hands executor: the real Hands request check refuses every simulated
action (`never:email_send`, `never:booking`, `never:purchase` or `not_allowlisted`). It makes no network calls, uses
no provider and does not read model text. Its only state is one practice directory that you choose.

## What you can practise

| Action | Level | What changes in the simulated world |
|---|---|---|
| `task.create`, `task.reschedule` | ask | a task is created, or its due date moves (`seen` must match the current record) |
| `email.draft` | ask | a draft only; there is no send action |
| `document.organize` | ask | up to 20 inbox documents are filed into folders; nothing is ever deleted |
| `calendar.hold`, `calendar.release` | ask | a private hold (at most 12 hours) is created or released; it never becomes an invitation |
| `meeting.materials` | prepare | a local materials bundle built from existing documents |
| `delivery.track`, `return.track` | observe | a status update; a status can never move backwards |
| `reservation.book`, `reservation.cancel`, `purchase.place`, `purchase.cancel` | restricted | a simulated vendor record; each needs a fresh approval of the exact terms |

Levels go `observe < prepare < ask < routine < restricted`:

- **observe** and **prepare** actions run without approval.
- **ask** actions need your explicit `grant` of the exact preview.
- **routine** applies only to actions you configured with a rule. It covers named targets, has a daily cap and
  expires.
- **restricted** actions always need an approval that is at most 10 minutes old and bound to the exact vendor terms.
  The quote must also be at most 15 minutes old.

The config can only raise a level, never lower it.

## Setup

Run the CLI from `core/` on macOS or Linux with Python 3.11 or later. The CLI uses the Unix `pwd` module. For a guided run, see the [README](../../../README.md#try-the-beta-9-simulator). It needs only the standard library and the repository's own
modules. Pick a practice directory with these properties:

- an absolute path that does not exist yet, or is empty
- outside the account’s `~/.hermes`, `$HOME/.hermes` and `$HERMES_HOME`, even if you use another spelling of the same directory. Use a physical path without symbolic links.
- not inside a Ruby workspace (no `ruby.db` or `hands.db` in any parent directory)

The CLI creates the directory owner-only. Any other location is refused with `sim:unsafe_dir`, and nothing is
written. `init` checks `--config` and `--seed` before it creates or writes anything: a refused `init` leaves nothing
behind, and a `--seed` for a directory that already holds a different world is refused `sim:changed`.

Set `SIM_NOW` (`YYYY-MM-DDTHH:MM:SSZ`) to get a fixed, reproducible clock. Without it, the CLI uses the current time.
A quote is evidence for 15 minutes after the simulated vendor gave it. The practice world's quotes are given just
before `init`, and the cancellation terms of a new booking or order at the moment it is made. When a quote is older,
restricted actions are refused `sim:stale_evidence`: run `requote` and the simulated vendor quotes again (same prices
and rules, a new quote time; an offer past its `valid until` stays expired). The world changes, so every earlier
preview and grant stops counting; preview and grant the new terms.

## Walkthrough 1: preview, grant, run, status, revoke, recover, disable

Each `preview` prints a proposal id and a 12-character confirm code. Paste them where the commands show
`<proposal-id>` and `<confirm-code>`. Every command below exits 0.

<!-- walkthrough:basics -->
```sh
$ cd core
$ export SIM=/absolute/path/to/a/new/practice-dir
$ export SIM_NOW=2026-12-16T15:00:00Z
$ python -m rubysim --sim-dir "$SIM" init
$ python -m rubysim --sim-dir "$SIM" preview task.create --params '{"task_ref": "task-pack", "title": "Pack for the Lisbon trip", "due_date": "2027-01-13"}'
$ python -m rubysim --sim-dir "$SIM" grant <proposal-id> --confirm <confirm-code>
$ python -m rubysim --sim-dir "$SIM" run <proposal-id>
$ python -m rubysim --sim-dir "$SIM" status
$ python -m rubysim --sim-dir "$SIM" revoke action:task.create
$ python -m rubysim --sim-dir "$SIM" recover
$ python -m rubysim --sim-dir "$SIM" hold
$ python -m rubysim --sim-dir "$SIM" stop
$ rm -rf "$SIM"
```

What each step does:

1. `init` creates the directory. It writes the starter config: consent only through `grant` on this CLI, no routine
   rules. It also writes the fictional practice world.
2. `preview` records the proposal and shows exactly what would change. A preview never changes anything. It also
   shows where the request came from (`Requested by: user (taint: none)`; a request from mail, web or notes is
   `taint: external` and carries a warning) and an `Exact details` block: every recipient, source, document and body
   line in full, escaped and wrapped, never shortened.
3. `grant` shows the preview again and records a single-use approval. It does this only if `--confirm` matches the
   code printed by that preview. The code binds your consent to what you saw. `grant` refuses consent that could
   never count: an owner configured for another channel (`sim:wrong_actor`), a lost replay ledger or transaction
   journal, or an everyday attempt still in doubt (`sim:uncertain`).
4. `run` re-checks every gate (hold, STOP, revocations, expiry, a changed world or config) and simulates the action
   once. Running it again is refused (`sim:stale` or `sim:replayed`). When several things are wrong, `run` reports
   them in this order: you refused it, the gate (hold, STOP, a revocation), a config swapped since consent
   (`sim:changed`), something still in doubt (`sim:uncertain`, with the reason), an owner configured for another
   channel (`sim:wrong_actor`), then admission.
5. `status` shows counts and refusal codes only: no titles, bodies, addresses or amounts. It says `Next: run
   'recover'` whenever recovery has work (a torn record, an open transaction, an everyday attempt in doubt), and
   `start a new practice dir` when only that helps (a lost ledger or journal, a damaged world or STOP).
6. `revoke action:task.create` adds a permanent, deny-only latch. Later grants and runs of that action are refused
   (`sim:revoked`). A `target:REF` latch covers every proposal that touches the ref: the itinerary or order a
   booking belongs to, the booking, its replacement, the offer, every filed document and every meeting source.
7. `recover` seals a half-written record left by a crash and reconciles uncertain transactions and everyday attempts
   read-only. It reports a dropped half-written revocation (it never took effect: revoke again).
8. To disable the simulation:
   - `hold` pauses everything until `resume`.
   - `stop` sets a permanent STOP epoch. Everything proposed or approved up to that moment stays refused. A STOP
     only moves forward: a second `stop` with an earlier clock keeps the first, and a damaged STOP (which already
     refuses everything) is never replaced.
   - `rm -rf "$SIM"` removes the practice state completely.

## Walkthrough 2: the $186 hotel replacement

The fictional original booking `bk-h1-seed` costs USD 1,047.00. Offer `offer-h2` is the same stay for USD 861.00
and has a later free-cancellation deadline. The safe order is:

1. Book the replacement, with its own fresh approval of the exact terms.
2. Wait until the replacement is confirmed.
3. Cancel the original, with a second, separate fresh approval.

Cancelling the original before the replacement is confirmed is refused (`sim:replacement_unconfirmed`). An approval
for the booking never counts for the cancel (`sim:approval_scope`). The `run` that books prints the new booking's
reference; use it as `<booking-ref>`.

<!-- walkthrough:hotel -->
```sh
$ export SIM_NOW=2026-12-16T15:00:00Z
$ python -m rubysim --sim-dir "$SIM" init
$ python -m rubysim --sim-dir "$SIM" preview reservation.book --params '{"itinerary_ref": "trip-lisbon-jan", "offer_ref": "offer-h2"}'
$ python -m rubysim --sim-dir "$SIM" grant <proposal-id> --confirm <confirm-code>
$ python -m rubysim --sim-dir "$SIM" run <proposal-id>
$ export SIM_NOW=2026-12-16T15:02:00Z
$ python -m rubysim --sim-dir "$SIM" preview reservation.cancel --params '{"itinerary_ref": "trip-lisbon-jan", "booking_ref": "bk-h1-seed", "replacement_ref": "<booking-ref>"}'
$ python -m rubysim --sim-dir "$SIM" run <proposal-id>   # exit 1
$ python -m rubysim --sim-dir "$SIM" grant <proposal-id> --confirm <confirm-code>
$ python -m rubysim --sim-dir "$SIM" run <proposal-id>
$ python -m rubysim --sim-dir "$SIM" status
$ rm -rf "$SIM"
```

The `run` marked `# exit 1` comes before the `grant`, so it is refused with `sim:missing`: nothing runs without
consent.

For restricted actions, the preview shows:

- what is booked, bought or cancelled: the stay (property and dates), room and occupancy, or the item and quantity
- the vendor and the exact amount, and whether taxes are included
- the free-cancellation deadline (an exclusive end) and the penalty after it
- when the quote was checked and how long it is valid
- numbered recovery steps

If the terms move between preview and run, the run is refused `sim:terms_changed`. If the quote is older than
15 minutes, it is refused `sim:stale_evidence`: run `requote`, then preview and grant the new terms. This also
applies to cancelling a booking made earlier: its cancellation terms were quoted when it was booked.

## Walkthrough 3: a lost response, uncertainty and recovery

The fictional shop in the practice world loses its response to the order on purpose. The simulation never sends
the order again. It writes the transaction to its journal before the call, and after the lost response it looks
the order up read-only in the simulated vendor:

- If the vendor shows the order, the run reports it `simulated` (exit 0) and the journal records `confirmed`.
- If the vendor cannot be read, the outcome is `unknown` (`sim:uncertain`, exit 3). Until `recover` resolves it,
  every further order or cancel for the same order is refused `sim:uncertain`.
- The same happens after a crash between the journal record and the answer.

`recover` seals half-written records and looks every open transaction up read-only. It never re-submits anything.
Placing the same order again is refused (`sim:duplicate`): one transaction key (action, target and the exact terms)
is one attempt, forever. When `recover` proves an attempt never happened (`failed missing`), the way forward is a
new quote: `requote`, then preview and grant the new terms. They have a new key, and you consent again.

Everyday actions work the same way without a journal of their own. `run` records the attempt, with the records as
they were, before its one simulated call. If the answer is lost or garbled, a read-only lookup settles it: the exact
change is there (`simulated`), nothing changed (`failed`, `sim:missing`), or the vendor cannot tell (`unknown`). An
attempt in doubt, including one cut off by a crash, shows in `status` (`Everyday attempts in doubt`). It blocks
every other run and grant until `recover` settles it, again read-only. It is never called a second time.

<!-- walkthrough:recovery -->
```sh
$ export SIM_NOW=2026-12-16T15:00:00Z
$ python -m rubysim --sim-dir "$SIM" init
$ python -m rubysim --sim-dir "$SIM" preview purchase.place --params '{"order_ref": "order-adapter", "offer_ref": "offer-adapter"}'
$ python -m rubysim --sim-dir "$SIM" grant <proposal-id> --confirm <confirm-code>
$ python -m rubysim --sim-dir "$SIM" run <proposal-id>
$ python -m rubysim --sim-dir "$SIM" preview purchase.place --params '{"order_ref": "order-adapter", "offer_ref": "offer-adapter"}'   # exit 1
$ python -m rubysim --sim-dir "$SIM" status
$ python -m rubysim --sim-dir "$SIM" recover
$ python -m rubysim --sim-dir "$SIM" status
$ python -m rubysim --sim-dir "$SIM" demo
$ rm -rf "$SIM"
```

The second `preview` is refused `sim:duplicate`: the simulated vendor already holds that order. The demo shows the
`unknown` path: its vendor is also unreachable for a moment, so the outcome stays `unknown` until the vendor
answers again and `recover` finds the order.

## The demo

`python -m rubysim --sim-dir "$SIM" demo` runs the whole practice session in memory and writes nothing. It covers
preview, grant, a replayed run, hold and resume, refuse, the uncertain purchase and its recovery, the hotel
replacement with its refusals, revoke and STOP. The clock is fixed (`SIM_NOW`, default `2026-12-16T15:00:00Z`) and
the data is fictional, so the output is always the same bytes as `core/tests/fixtures/b9/demo.golden.txt`. The
command needs an existing practice directory (run `init` first), because every verb opens and locks it.

## Command reference

`python -m rubysim --sim-dir DIR [--json] VERB ...`

| Verb | Effect |
|---|---|
| `init [--config FILE] [--seed FILE]` | Create the directory; install the starter or given config and the practice world. Both files are checked before anything is written. On an existing directory, `--config` replaces the config: every approval granted under the old config is then refused (`sim:changed`). The world is never reset: a `--seed` for a different world is refused (`sim:changed`). |
| `preview ACTION --params JSON [--lane personal\|business] [--evidence user,...]` | Record a proposal and show its preview, where it came from and every detail in full. Restricted actions get their `terms_digest` from the current quote when you leave it out. A `work`-lane proposal is refused (`sim:work_lane`). |
| `grant ID --confirm CODE` | The only consent verb. Shows the preview; records a single-use approval only with the matching code, a CLI owner, an intact ledger (and journal, for restricted actions), nothing in doubt, an open gate, an unchanged world and (restricted) a fresh, unchanged quote. |
| `refuse ID` | Decline a proposal. It is latched refused, so any earlier grant no longer counts (`sim:withdrawn`). |
| `run ID` | Admit and simulate once. Ids may be shortened to a unique prefix of at least 8 characters. |
| `status` | Gate, STOP, latches, store counts, attempts in doubt and refusal codes, and the next step. Works even when other components are missing. |
| `hold` / `resume` | Pause everything / clear the pause (a STOP stays). |
| `stop` | Permanent STOP epoch; it only moves forward and a damaged STOP is never replaced. |
| `revoke KEY` | `all`, `action:A`, `rule:A`, `target:REF`, `proposal:ID` or `approval:ID`; permanent. `target:REF` covers every proposal that touches the ref. |
| `requote` | The simulated vendor quotes again: offers still valid (an offer is never extended), and the cancellation terms of live bookings and orders (same rules; a quote never moves back). Earlier previews and grants stop counting. Refused while anything is in doubt. |
| `recover` | Seal torn records, reconcile uncertain transactions and everyday attempts read-only; never re-submit. |
| `demo` | The deterministic in-memory walkthrough. |

Exit status: `0` ok or simulated, `1` refused or failed, `2` usage error, `3` unknown (run `recover`). With
`--json`, or with `ui.json_output: true`, each command prints one JSON object instead of text.

Every refusal is `sim:<code>`. The commonest are:

- `missing`: no approval yet
- `held`, `stopped`, `revoked`, `withdrawn`, `expired`
- `stale`: the world moved since the preview
- `changed`: a record or the config changed since consent
- `replayed`
- `needs_fresh_approval`, `stale_evidence`, `terms_changed`
- `uncertain`, `replacement_unconfirmed`, `duplicate`, `approval_scope`, `wrong_actor`
- `busy`: another command holds the lock
- `config_invalid`, `unsafe_dir`

## Configuration (`config.json`)

```json
{"schema": "ruby-sim/v1",
 "policy": {"profile": "sim-owner", "route": "sim-memory",
            "owner": {"profile": "sim-owner", "channel": "cli", "user_id": "owner-1"},
            "levels": {}, "routine": [], "revision": 1},
 "ui": {"proposal_ttl_minutes": 60, "approval_ttl_minutes": 30, "default_lane": "personal", "json_output": false}}
```

### `policy`

`policy` is the autonomy policy: owner, levels and routine rules.

- `levels` may only raise an action's level.
- A routine rule (`{"action", "targets", "max_per_day", "expires_at", "revision"}`) is allowed only for an action
  whose level is `routine`. It is never allowed for a restricted action.
- A rule covers a proposal only when `targets` names every ref the proposal touches. For `document.organize` that is
  the batch label and every document it files: a rule naming only a batch label pre-authorises nothing.

### `ui`

| Key | Allowed values |
|---|---|
| `proposal_ttl_minutes` | 1–1440 |
| `approval_ttl_minutes` | 1–120 (restricted approvals are still limited to 10 minutes at run time) |
| `default_lane` | `personal` or `business` |
| `json_output` | a real boolean |

### Strict validation

The config is read strictly. Any of the following makes it `sim:config_invalid`:

- an unknown, missing or duplicate key
- a `null` anywhere
- a string such as `"false"` where a boolean belongs
- a number such as `1e999`, or any float
- a level lowered below its minimum
- a file larger than 64 KiB

## State, locking and privacy

The practice directory holds:

- the marker `.rubysim`
- `config.json` and `world.json`
- `pending.jsonl` (proposals, approvals, refusals, everyday attempts and their results)
- `pending.jsonl` also holds one `spent` mirror per `ledger.jsonl` record and one `txn` mirror per `journal.jsonl`
  record
- `ledger.jsonl` (approvals already used, routine uses per day)
- `journal.jsonl` (transactions)
- `control/` with `HOLD`, `STOP` and `revocations.jsonl`
- the `lock` file

Every command holds one exclusive lock for its whole read-check-write. A second command waits up to 5 seconds and is
then refused `sim:busy`. Records are written atomically and fsynced. A record cut short by a crash never took effect,
and reads as `sim:uncertain` until `recover` seals it.

If `ledger.jsonl` is deleted, cut short or rewritten, the `spent` mirrors no longer match it. Every consent run is
then refused `sim:uncertain` (a used approval can never run again and a routine cap never restarts), `grant` mints
nothing, and `status` says so. The same guard protects `journal.jsonl` through its `txn` mirrors: every booking,
purchase and cancel is refused `sim:uncertain`, so a lost journal can never let a second booking through. `recover`
rebuilds neither: start a new practice directory.

`status` prints counts and codes only. `demo` also shows fictional details, including task titles, example email addresses and prices. The practice data uses reserved example domains.

## Rollback

To discard the practice data, remove only the directory you created for this exercise. There is no installed plugin to uninstall. To remove the simulator itself from a disposable source copy, delete `core/rubysim/`. This also makes the simulator tests unavailable. Ruby and Hands state are never touched.

## Trust limits

The simulation protects you against mistakes, crashes and content that tries to act on your behalf. It cannot
protect you against yourself, or against another program running as you:

- **Use the CLI for directory checks.** It checks directory identity before opening the practice folder. Calling `SimDir.open` directly checks path spelling instead and can miss aliases. Do not move or replace a directory while a command is starting.
- **Your account is trusted.** Any process running as you can read and write the practice directory. It could
  append a well-formed approval to `pending.jsonl` without the confirm code, raise a routine cap in `config.json`,
  or delete `ledger.jsonl` and also cut `pending.jsonl` back before its `spent` mirror, restarting a routine cap.
  The same goes for `journal.jsonl` and its `txn` mirrors. Losing one file is detected and fails closed; deliberate,
  coordinated edits of both are not. The confirm code proves you saw the preview; it is not a password.
- **Admission is sealed in this process only.** Only `admit` can authorise a commit, and each admitted decision
  works for one commit attempt. Code that runs inside the same Python process and patches modules is beyond any
  local check.
- **Locks are per instance.** Every command opens the practice directory once and holds its lock. Two separate
  opens serialize (`sim:busy`), but one open shared by several threads does not: use
  one `SimDir` instance per thread.
- **Nothing here is live.** There is no live route: no provider, network, Hands executor or Hermes profile is
  reachable from the CLI, and the private-registry route exists only in the offline host proof. There, a tool call
  dispatched straight through the registry is refused (`sim:wrong_route`): the sim tools must
  never be visible to a model or an agent loop, and nothing may reuse this consent channel for a live action.
- **Fictional data only.** The practice world, quotes and vendors are fictional. The simulation says nothing about
  how a real vendor would quote, cancel or refund.

## Limits

- The CLI simulates the `sim-memory` route only. A proposal for `sim-registry` is refused `sim:wrong_route`. The
  private-registry route is exercised only by the offline host proof.
- Approvals come only from `grant` (or the demo's own scripted consent). Recommendations, offers, receipts and
  preview text are never consent.
- Nothing here is evidence that any real provider, calendar, mailbox, vendor or Hands executor would behave the same
  way. Every outcome is simulated.
