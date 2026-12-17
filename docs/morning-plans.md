# Morning plans and title privacy

A morning brief answers “What needs attention?” A separate plan answers “When could I do it?” Keeping the plan separate lets a reply apply to one proposal. A routine interruption can wait when the brief goes out. Time-critical alerts and requests that need your approval can still arrive separately. If the brief fails, Ruby checks the supporting records again before sending a pending reminder.

## What you might see

Fictional example, with private titles enabled:

> Morning brief
> • Library card renewal is due today.
> • Welcome packet: a draft may already exist; confirm what still needs review.
> Some tasks may be missing.

> Plan for today — Reply go to put these blocks on your Ruby calendar: 09:10-09:40 “Sort violet binders” · 09:50-10:20 Buy apples

A request alone does not prove that work is unfinished. Ruby checks for preparation, review and revision language in the records already available to that message. It does not mark anything complete. This is a wording safeguard, not a reliable way to match every paraphrase. Dates paired with English weekdays are checked using the configured local date. An impossible date is not silently moved to a valid one.

Calendar subjects beginning with `Canceled:` or `Cancelled:` are left out of the morning briefing and weekly list. This does not free calendar time or delete an event. Incomplete checks are described in plain language; a partial list is not proof that the day is clear.

Ruby leaves at least 15 minutes at the decision to send a plan; device delivery can take longer. Reply directly to the plan with `go`. A late reply can authorize only unchanged blocks that have not started. If none remain, Ruby does not add them.

## Choose where names can appear

Run these from `core/` with your Ruby Python environment and the intended profile. Use `--data-dir PATH` to select a specific Ruby workspace. These settings do not enable live planning, configure a channel or authorize calendar access.

```sh
python rubyctl.py dayplan titles
python rubyctl.py dayplan titles messages private
python rubyctl.py dayplan titles calendar protected
```

- **Messages** (`dayplan.work_message_titles`): `protected` by default. Work blocks use generic labels. `private` allows an eligible Todoist task name in the plan, start reminder and completion check on a verified one-to-one iMessage route only. Keep this off on shared devices or if notification previews could expose names. A missing, stale, ambiguous or unsafe record keeps a generic label. A message containing a private work title is never retried on Telegram. This option does not add the separate iMessage platform plugin.
- **Calendar** (`dayplan.calendar_titles`): `standard` preserves existing behavior: approved personal and business blocks can use task names; work blocks always use generic labels. `protected` prevents new calendar entries with task names. The calendar executor supports generic labels only for work blocks. If a plan contains any other kind of block, it becomes a preview instead of silently scheduling only part of it. A work-only plan can still be approved with generic entries. This setting does not rename or remove existing events.

To restore the defaults:

```sh
python rubyctl.py dayplan titles messages protected
python rubyctl.py dayplan titles calendar standard
```

Changing these options does not grant an earlier preview permission to create calendar entries. Private message labels are rendered at send time, not copied into calendar requests or stored plan titles. The underlying task remains in its original source.
