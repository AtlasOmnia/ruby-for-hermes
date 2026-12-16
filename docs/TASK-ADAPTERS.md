# Task adapters (provider-neutral, read-only)

Status: **unshipped seam**. `ruby.task_sources` and `ruby.collectors.task_adapter` exist and are tested offline with
two synthetic adapters (`core/tests/test_tasks4.py`). Nothing in setup, the snapshot builder or `rubyctl` calls them
yet. The parent owns that wiring (see *Wiring seam* below). Todoist keeps its existing collectors (`todoist`,
`connector_tasks`), which this change does not touch.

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

## Wiring seam (parent-owned)

```python
from ruby import provider_choices, task_sources
from ruby.collectors import task_adapter

inventory = provider_choices.discover(registry=..., gateway=..., model_routes=..., adapters=REVIEWED_CATALOG)
res = task_adapter.collect({"adapter": alias, "account": exact_profile_account, "timeout_s": 20}, now,
                           inventory=inventory, mapping=REVIEWED_MAPPINGS[alias], read=host_read)
# snapshot: res.records / res.coverage join the snapshot like any collector result (source = res.coverage["source"])
# after commitments.observe and planning_policy.fresh_snapshot in judge_tick._Snap.collect:
task_sources.sync(conn, res, now)        # own SAVEPOINT; raises SourceError("not_a_task_source") on a forged result
```

Missing before this can ship:

- **Host catalog.** Reviewed `TaskMapping`s per real adapter, plus the host `read` that dispatches only the resolved
  binding for the selected account. No real adapter has been mapped or exercised.
- **Snapshot and config.** A `snapshot.build` entry (the sources are dynamic `task_…` names), firewall admission for
  the section, and coverage summary/freshness for dynamic source names.
- **`planning_dates` treats these sources as non-dated in `_verified`, `readiness` and `_prune`.** As a result:
  - an item is never marked "not re-checked since";
  - `stale:<source>` is never a blocker;
  - a far-out title is scrubbed only by `sync` itself, so if a source stops running, its stored titles stay until the
    item closes or expires.

  The fix is to promote a public `sync_source` into `planning_dates` with dated-source treatment.
- **No paging.** One read must return every open item of the account (`MAX_ITEMS` = 200). A windowed or filtered read
  is not supported, because absence would then be wrongly treated as completion.
- **Judge and prompt.** These records have a `source` the prompt and validators have not seen before. Check
  `prompt`, `validate`, `cooldown`, `changes` and `dream` rendering before exposing them to the judge.
- **Setup UI** (A5). Selecting the adapter, preview, and change/disconnect controls.
- **Separate rights** (A2). Edit, complete and undo for neutral tasks, with read-back through the same provider.
