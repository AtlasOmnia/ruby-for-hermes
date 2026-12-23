# Beta 8 preview: personal meeting briefs

Ruby can prepare a short note before a personal meeting without you asking each time. You review it on the computer running Ruby. **This is optional and off by default.**

For example, suppose tomorrow’s garden club agenda says “Choose a planting date” and asks members to bring the volunteer list. A preview might suggest checking who can help on Saturdays. That’s a suggestion, not a confirmed date. Ruby doesn’t message the group, edit the calendar or change a task.

## Before you turn it on

- Use the current versions of Ruby and Ruby Controls together. The panel alone can’t run checks. Start with [macOS setup](QUICKSTART.md) or [Linux and Docker](LINUX.md). [Windows 11](WINDOWS.md) is a practice preview.
- Ruby looks at a recent snapshot of personal calendar entries and dated tasks. It skips work and local-only records. Related task titles and mail subjects may be included in the local request. Approving briefs doesn’t connect an account or grant access to new sources.
- Checks can use up to **12 local model requests per scheduled run**. Briefs don’t search the web or send your preview to a messaging service. You don’t need to connect a phone.

## Check your data sources

Installation alone does not set up Ruby’s data firewall. Follow Part B of the [quickstart](QUICKSTART.md) to configure your sources and review the production firewall before using real data. Check it with `"$HERMES_PY" core/rubyctl.py firewall status`. If you see `firewall_unconfigured`, review the provisioning steps there. Never mark practice data as production. Timed commitments use elapsed hours; tasks without a time use calendar dates.

## Configure the local model

This preview needs a separate local model setting, even if you already use a model for chat. Use a server on the Ruby host that accepts OpenAI-compatible JSON chat requests at `http://127.0.0.1:PORT/v1/chat/completions` without credentials. Verify that it processes requests locally and **does not forward them**. Ruby cannot verify that for you. It will not switch to a cloud model.

On macOS or Linux, from the repository root, use the [Hermes Python and `mission` helper](MISSIONS.md#before-you-start). Set `WS` to the absolute path of your **installed** Ruby workspace, not the practice directory. For a default install:

```sh
WS="$HOME/.hermes/profiles/ruby/workspace"
```

Create `proactive-model.json` there as an owner-only file (mode `0600`). Replace both example values with the model name and listening port reported by your server. Only set `local_only` to true after checking the server. Do not include a password or API key.

```json
{"model":"example-local","port":19431,"local_only":true}
```

A missing, invalid or changed file blocks preparation. If you change models, turn off the old approval and review the new one. You can still turn briefs off without a model. Windows meeting briefs have not been qualified.

## Turn on meeting briefs

1. In Ruby Controls, open **Goals & routines → Prep work → Personal meeting briefs** and review the choice to enable **personal meeting briefs**. One approval lasts **7 days**. Ruby looks up to **72 hours** ahead on each check and prepares at most **3 new previews per day**. It won’t renew automatically.
2. Review any separate prep work choices before confirming. First-time setup is personal only, with all other preparation modes and automatic packet cleanup off. If prep work is off, you must also agree to turn it on. If you previously stopped Ruby, check what would resume before agreeing. Existing automatic modes may run again, and pending task-change approvals may no longer be valid.
3. Check the [prep work schedule](MISSIONS.md#running-on-a-schedule) on the computer running Ruby. Check its status first and enable it separately if needed. **Approving briefs does not register the job or create a preview immediately.**

If nothing appears, check that the approval hasn’t expired, prep work is on and the job has run during your active hours. A meeting outside the next 72 hours won’t be considered yet. The daily limit is a maximum, not a promise of three briefs.

## Read a preview

Use a private interactive terminal. From the repository root, with `WS` and `mission` set as above:

```sh
mission --data-dir "$WS" proactive status
mission --data-dir "$WS" proactive show
```

A saved approval is not proof that the model is running. The scheduled check needs recent data. Running prep work manually does not create these briefs. Check suggestions against your own calendar before acting.

If your Hermes host cannot verify approval through Controls, use [prep work setup](MISSIONS.md#before-you-start) first and then `mission --data-dir "$WS" proactive enable` in the terminal. Read the disclosure before confirming. This public preview does not add approval by chat or require a modified gateway.

## Turn it off

Review and confirm turning off personal meeting briefs in Ruby Controls, or run `mission --data-dir "$WS" proactive disable`. This stops new briefs and deletes the local previews for that approval. If deletion is incomplete, retry cleanup. **Prep work and its schedule stay as they were.** To stop other preparation too, see [Stopping and revoking](MISSIONS.md#stopping-and-revoking).

Want to try Ruby without connecting anything? The [offline demo](../README.md#try-ruby-without-connecting-anything) shows a morning brief, not a scheduled meeting preview.
