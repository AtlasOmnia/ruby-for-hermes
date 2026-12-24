# Task adapters (provider-neutral, read-only)

Status: **wired, read-only.** `ruby.task_sources` and `ruby.collectors.task_adapter` run in the tick. The saved `tasks`
choice (Ruby Controls or `rubyctl`) becomes one `task_sources.TaskBinding` (`ruby.provider_runtime`). It joins the
snapshot (`snapshot.build(task_binding=...)`, `snapshot._task_job`). Its items then reach the dates ledger
(`task_sources.sync_snapshot`, called in `judge_tick._Snap.collect` after `planning_policy.fresh_snapshot`). The
reviewed mappings are TickTick Today (`ruby.ticktick_setup`, its own setup card) and Hermes' Kanban board
(`HERMES_KANBAN_LIST`, the `kanban_list` tool). The day plan reads the same records (#37, below). Todoist keeps its
own collectors (`todoist`, `connector_tasks`). No real TickTick account or Kanban board was used in these tests.

## What it does

A task manager that the current Hermes profile already has can feed Ruby's planning without Ruby treating it as
Todoist:

1. **Resolve.** The host gives a `provider_choices.discover(...)` inventory. The collector calls
   `provider_choices.resolve(inventory, role="tasks", key=<alias>, feature="read")`. If the alias is unavailable,
   unreviewed or lacks `read`, Ruby reads nothing. It never falls back to another adapter.
2. **Read once.** The host also supplies a reviewed `TaskMapping` whose `binding` must equal the resolved adapter's
   binding, plus an explicit `read(binding, arguments, *, account, timeout) -> dict` callable. The collector calls
   `read` once with the mapping's fixed arguments. The exact profile account is passed only as `account`.
3. **Normalize** (`task_sources.normalize`). The whole answer fails closed if any of these hold:
   - the completeness flag is missing or doesn't have the reviewed value;
   - it has more than 200 items;
   - an id is missing, duplicated or malformed (`[A-Za-z0-9_.-]{1,64}`);
   - a title is empty;
   - a due is naive or unreadable;
   - a completion value is not one of the reviewed values (the match is type-exact, so `1` is not `True`);
   - a priority is unmapped;
   - the answer's account echo differs from the account Ruby asked for.

   Each record carries:
   - a title: NFC-normalized, control and format characters removed, at most 200 characters;
   - a due: either `YYYY-MM-DD` or an aware time shown in local time with `due_has_time`;
   - `overdue`;
   - a priority `p1`..`p4` (WORK lane: none);
   - a lane: the reviewed source lane, or a reviewed per-item map where unmapped values become `work`;
   - `provider` (the alias), `account_ref` (a 12-hex digest, never the account itself), `item_id` and
     `task_contract`.

   Completed items are dropped, and their absence is how the next step sees completion. No description, notes, labels
   or ids other than the item id are kept.
4. **Refs.** Each record's ref is `task_<16 hex>:<item id>`. The prefix is a digest of (alias, exact account), so two
   providers or two accounts never share a ref. The prefix is also the record's and coverage entry's `source`, so the
   existing `snapshot.ok_ref_prefixes` lets a source vouch only for its own absences.
5. **Plan** (`task_sources.sync(conn, result, now)`). A complete, OK result is written into the
   `ruby.planning_dates` ledger:
   - Open dated items are upserted as `owner` / `task` items. A title is kept only while the item is due within
     `TITLE_DAYS`. Protected records keep no title.
   - An item is closed as `done` / `gone` only when every live link has left this exact source and the owner never
     told Ruby about it. If the item comes back, it reopens.
   - A failed or partial result only records `planning_dates_sources` health (an error code) and changes no item.
   - After this, the existing outlook, `entries`, `due_reminders` and `readiness` consumers see the items like any
     others.
   - `commitments.observe` (unchanged) closes an "I'll do it by 7pm" commitment on such an item when the item's own
     source reports it gone: `kept` when on time, `done` when late.

## What it cannot do

- **No writes of any kind.** Edit, complete, undo and read-back rights are separate `provider_choices` features, and
  none of them is implemented here.
- **Todoist write paths refuse these records.** The records have no `fp` and no `todoist` source or ref, so
  `actions.check` returns `params:not_a_task` and `reschedule._task_pre` returns `malformed:source`.
- **Todoist cannot create or close these items.** `planning_dates.observe` handles only Todoist, Reminders, calendar
  and bills. A Todoist, Todoist-connector or Reminders coverage entry also cannot vouch for a `task_…` prefix.
- **No configuration-defined tools.** A dict, a callable or an expression in place of the mapping is refused.
  `TaskMapping` accepts only JSON scalars, field-name paths and fixed pairs.

## Day plans, day suggestions and picks (issue #37)

- **The day plan reads one task list** through the same records: a chosen adapter, Todoist or Apple Reminders. A list
  that meets the minimum (open tasks, titles, stable IDs, a privacy setting, and a read outcome that tells "no tasks"
  from "couldn't read") works without day-plan code of its own (`ruby.dayplan.tasklist`). A failed or partial read
  never closes a block. For other lists a windowed read doesn't either: a missing task counts as finished only after a
  complete read of a list that says so. Todoist keeps its earlier rule (`tasklist.absence_closes`): an error-free
  Todoist read, which covers a window of due dates, may close a block whose task is missing.
- **Undated tasks wait for a pick** (`rubyctl.py dayplan pick`, or Ruby Controls → Today's tasks). Ruby remembers the
  undated open tasks of the last read that worked; a pick lasts for that local day.
- **Day suggestions** for a dated task of such a list are a code sentence that names the day and says Ruby won't change
  it (`suggestions.sentence_only`); no action rides on them. They are off until `rubyctl.py suggestions on`.
- **Still no writes here.** The only other app that can change a date is Apple Reminders, through `ruby-hands`
  (`reminders.reschedule`, its own permission). Adapter lists stay read-only.

## How it is wired

```python
# ruby.provider_runtime: the saved "tasks" choice -> task_sources.bind(...) -> rt.task_binding
snap = snapshot.build(ccfg, now, collectors=..., task_binding=rt.task_binding)   # snapshot._task_job runs the collector
planning_policy.fresh_snapshot(conn, snap, now, ccfg=ccfg)
task_sources.sync_snapshot(conn, snap, now)      # judge_tick._Snap.collect; own SAVEPOINT per source, never raises
```

Still true of this wiring:

- **`planning_dates` treats these sources as non-dated in `_verified`, `readiness` and `_prune`**
  (`planning_dates.DATED_SOURCES` is Todoist, Reminders, calendar and bills). So an item is never marked "not
  re-checked since", `stale:<source>` is never a blocker, and if a source stops running its stored titles stay until
  the item closes or expires. Only `sync` itself scrubs a far-out title.
- **Reads are bounded.** One read returns at most `MAX_ITEMS` (200) open items. A windowed read (TickTick Today)
  updates only the tasks it returned and never treats a missing task as finished.
- **No writes.** Edit, complete and undo stay separate `provider_choices` features that no adapter has. The only other
  app that can change a task's date is Apple Reminders, through `ruby-hands` (above).
- **Other adapters** need their own reviewed `TaskMapping` before they can be chosen. A configuration-defined mapping
  is refused.
