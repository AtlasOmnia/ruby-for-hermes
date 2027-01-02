# Changelog

All notable changes to Ruby for Hermes are listed here. Releases cover both components in this repository; each
component also keeps its own version.

## Beta 16.1 source preview — Your first Space without a terminal

Use Ruby and the feedback plugin 0.26.1 with Controls 0.16.1 from the same source.

- Ask Ruby to draft a tracker or start in [Ruby Controls on your Mac](docs/SPACES.md#turn-it-on). Review the layout before creating it. Chat suggestions don’t create or edit saved Spaces.
- A previously disabled store stays off. Browser enrollment, private links, data connections and scheduled news remain separate.

## Beta 16 source preview — Spaces, Tech News and Conversation Memory

Use Ruby and the feedback plugin 0.26.0 with Controls 0.16.0, both from the same source.
[Update instructions](docs/USER-GUIDE.md#beta-16-changes).

Nothing new starts by itself. Spaces, chat links, Tech News updates and the news worker's schedule are all off until you
turn them on, and your chat's conversation size stays as it is.

- **Spaces** ([guide](docs/SPACES.md)). Describe a small tracker in a sentence, such as subscriptions, clients or a packing
  list, and fill it in. Use it in Ruby Controls, in the terminal or on a signed-in browser page. Review and confirm
  Space edits and manual entries. You can undo the latest edit and share a layout without its entries. A Space can also show a
  read-only list of your goals or research. Spaces uses no AI model.
- **Tech News** ([guide](docs/SPACES.md#tech-news)). A Space with public technology headlines, bookmarks, AI-only coverage,
  topics you choose, and an optional morning brief that stays in the Space. Review and confirm news settings.
  Saving or removing a bookmark is local and takes one press. **Refresh** queues a request for up to an hour
  in one press. A [worker](docs/NEWS-WORKER.md) you run or schedule can fetch feeds and optional pictures from publishers even
  with daily updates and the morning brief off. Refresh turns neither on.
- **Ask in chat.** `/spaces` drafts a layout. With extra setup, Ruby can answer a request in ordinary words with a
  [link to your own signed-in page](docs/SPACES-MOBILE.md), where you check the change and confirm it. A change link works
  once, for 15 minutes. Chat can't see or change what you saved.
- **New commands:** `ruby_spaces.py links status`, `links set` and `links remove` manage the address for those links.
- **Conversation Memory** ([guide](docs/USER-GUIDE.md#conversation-memory)). A card under **Setup** in Ruby Controls shows how
  full Ruby's chat is and lets you choose how much of it Hermes keeps in view before summarizing the older part.
- **Plugin trust:** Hermes can load provider code during setup, Conversation Memory checks and scheduled runs
  with saved connections. A Kanban availability check can also load enabled plugins, even when Kanban is off.
  [Review what you install in the Ruby profile](docs/PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup).
- **TickTick:** Ruby now reads more of the answer formats that TickTick's server sends
  ([#50](https://github.com/AtlasOmnia/ruby-for-hermes/issues/50)).

What to know before you use it:

- **Chat links need one exact setup:** Hermes 1.1.2, one dashboard for the `ruby` profile alone, username and password
  sign-in, and your own private HTTPS address. Nothing else has been checked.
- **Keep the dashboard sign-in private.** It also gives access to Hermes pages and other Controls features.
  Conversation Memory rejects browser sessions.
- **Your host name becomes visible** to your chat service and your chat model once you turn links on.
- **Not supported yet:** Spaces and chat links on Linux and Windows. The page hasn't been checked on a real phone, and there
  is no phone version of Ruby Controls. The browser checks used Chromium on a Mac, not Safari on an iPhone.
- **Windows practice preview:** Focused Windows tests passed. Installing, verifying and uninstalling Beta 16 on
  Windows remain untested, including under a standard user account. See the [Windows guide](docs/WINDOWS.md).
- **If you tried an earlier Spaces preview,** its chat address file is now refused when other accounts on the computer can
  read it. Run `links status` for the reason. [How to fix it](docs/SPACES-MOBILE.md#an-address-from-an-earlier-preview)
- **Going back to an older version is a manual job.** A backup also brings back old permissions, so clear them before
  anything runs. [Steps](docs/SPACES-MOBILE.md#go-back)
- Update Ruby and Ruby Controls together. Controls 0.15.5 doesn't know Ruby 0.26.0's files, and parts of it then report that
  the versions don't match.

## Beta 15.5 source preview — hardened autonomy, Hands v2, research caps & upgrade safety

Use Ruby and the feedback plugin 0.25.5 with Controls 0.15.5.

- **Hands v2 protocol & honest action lifecycle (`core/ruby/autonomy_engine.py`, `core/ruby/autonomy_adapters.py`, `core/ruby/autonomy_loop.py`, `core/rubyctl.py`):**
  - `tasks_calendar` now builds and validates real `ruby.hands.protocol` v2 requests (`(True, "ok")`, integer priority `1–4`), requires an actual `hands/incoming` queue, records `'dispatched'` rather than `'executed'`, and refuses undo unless Hands issued a real token (`no_hands_undo_token`).
  - Adds a trusted `approved` column (stripping caller-supplied `_`-prefixed payload keys), secret redaction (`[REDACTED:secret]`) on blocked rows, non-blocking `run_ready_actions`, `rubyctl autonomy approve|undo <id>`, atomic `BEGIN IMMEDIATE` migration from Beta 15.0–15.4 tables, and schema-independent cleanup of legacy Ruby-minted `tasks_calendar` undo tokens.
- **Verified-channel chat commands (`core/ruby/chat_controls.py`, `core/plugins/ruby_feedback/__init__.py`, `core/ruby/feedback.py`):** Delivers `chat_controls` replies on Telegram and iMessage (including standalone verified home-chat commands), binds previews to `(channel, sender_id)` with atomic single-use claim, passes ordinary messages (unknown section/key or empty-state `confirm`/`cancel`) through as `None`, enforces `goals.load_switch(data) == "on"`, and writes via canonical `ruby.goals.create`/`delete`.
- **Background research safety & atomic caps (`core/ruby/research_worker.py`):** Switches to valid Hermes CLI flags (`hermes chat -q ... -Q -t web`), enforces daily run & nominal spend caps (`MIN_RUN_COST_USD = 0.25`) on execution local day inside atomic `BEGIN IMMEDIATE` transactions, enforces one job per accepted offer via partial unique index with atomic pre-index upgrade deduplication preserving history and spend, scans CSV headers, dict/list/tuple rows, URLs, and reports for secrets, and rechecks `goal_offers` acceptance before execution.
- **Overnight opportunity scans & adaptive goals (`core/ruby/dream.py`, `core/ruby/autonomy_mode.py`, `core/ruby/adaptive_goals.py`, `core/ruby/judge_tick.py`):** Uses `collectors.config.load()` in `dream.py` so planning firewall & disconnect holds are enforced; tracks bill history in `opportunity_bill_history` while skipping `due_rule == "once"` and proposed/ineligible bills; narrows `SCAN_CATEGORIES` to implemented `("bills_renewals", "price_watch")` (migrating legacy configs safely); injects `ACTIVE ROUTINE EXCEPTIONS` into `judge_tick.py`, fixes inclusive `N`-day expiry, refuses approving expired proposals, and adds `rubyctl adaptive-goals approve|decline|revert <id>`.
- **GLiDE 9B triage hardening (`core/ruby/glide_triage.py`, `controls/desktop/plugin.js`):** Computes real relative due/start times (`due in N minutes` / `due in N days`), scrubs restricted & recognized-secret titles from `task` and `companion_task`, escalates rather than silencing when restricted or >12 overflow records are present, and adds the `0.25` threshold button to **Ruby Controls (`0.15.5`)** along with updated trusted Ruby file digests (`mission_trust.json` and `*_TRUST`).

## Beta 15.4 source preview — context store eviction (#46) & preview-confirm chat commands

Use Ruby and the feedback plugin 0.25.4 with Controls 0.15.4.

- **Context store "room for what matters" eviction (`core/ruby/context_store.py`, closes #46):** When the store reaches `context_max_items` after purging expired items, `import_payload()` now makes room deterministically without writing deletion tombstones:
  1. Items marked `done` (first) or `not_useful` (second) yield first (oldest `observed_at` first).
  2. If still full and the incoming item has higher priority (`commitment` > `preference` > `conversation`/`development`), evicts the oldest unprotected (`useful == 0`) lower-priority item from whichever source currently holds the most slots.
  3. Active `useful`-marked items and active `commitment`s are protected; `store_full` still triggers when the store is genuinely full of equal-or-higher-priority active items.
- **Verified-channel preview → confirm chat commands (`core/ruby/chat_controls.py`, `core/ruby/feedback.py`):** Allows the verified owner on a bound communication channel (Telegram, iMessage, Nous iOS app, Discord DM) to edit opt-in settings (`set checkins|research|adaptive_goals|autonomy|triage <key> <value>`) and manage goals (`add goal <title>`, `list goals`, `remove goal <id>`) through a 2-step preview (10-minute TTL) + explicit `confirm <id>` / `cancel <id>` flow. Unverified senders and invalid/forbidden values are refused.
- **Ruby Controls (`0.15.4`):** Updates trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.4.

## Beta 15.3 source preview — per-task GLiDE 9B selector

Use Ruby and the feedback plugin 0.25.3 with Controls 0.15.3. Stays **off by default** unless you opt into `triage_mode`.

- **Per-task GLiDE 9B selection (`core/ruby/glide_triage.py`, `core/ruby/judge_tick.py`):** Sends per-task `{ref, task, companion_task}` payloads to the local GLiDE 9B worker, short-circuits quiet checks when `best_p < threshold`, and passes the winning `selected_ref` to the main writer model when escalating (while keeping all hard privacy/safety rules intact).
- **Ruby Controls (`0.15.3`):** Updates trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.3.

## Beta 15.2 source preview — opt-in local GLiDE 9B triage tier

Use Ruby and the feedback plugin 0.25.2 with Controls 0.15.2. Starts **off by default** so existing installations behave identically until opted in.

- **Local GLiDE 9B triage tier (`core/ruby/triage_mode.py`, `core/ruby/glide_triage.py`, `rubyctl triage`):** Opt-in first-stage local decision gate (`mode`: `off` default / `glide9_triage`) in `judge_tick.py` that scores visible items on a local GLiDE 9B (8-bit) worker before calling the main/cloud judge model. Short-circuits quiet checks (`p_escalate < threshold`, default `0.20`) to `gated_silent`, reducing cloud calls and false interruptions while `fail_open` (`on` by default) falls through to the main judge if the worker is unreachable.
- **Ruby Controls (`0.15.2`):** Adds **Setup → Local GLiDE 9B triage tier** (`GET`/`POST /triage-mode`) and updates trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.2.

## Beta 15.1 source preview — runtime loop hooks & live execution adapters

Use Ruby and the feedback plugin 0.25.1 with Controls 0.15.1. All opt-in autonomy settings remain **off / strict by default**; with defaults unchanged, ticks, dreams, and replies run with zero extra collector or model calls.

- **Live execution adapters (`core/ruby/autonomy_adapters.py`):**
  - **Drafts:** Writes atomic local draft files under `workspace/drafts/<action_id>.md` (`DRAFT ONLY — not sent`), blocks send operations/secrets/symlinks, and removes the draft cleanly on `undo_action`.
  - **Tasks & calendar:** Dispatches reversible requests into Ruby's `ruby-hands` `incoming/` queue (plus a structured receipt in `workspace/handoffs/<action_id>/action.json`) and enqueues a `ruby.hands.protocol` undo token on `undo_action`.
  - **Browser / Sidecar legwork:** Strictly read-only (`browser.read`), backed by bounded Hermes read-only web extraction, writing cited `browser_notes.md` atomically.
- **Inbound reply overload hook (`core/ruby/adaptive_goals.py`, `core/ruby/feedback.py`):** When `adaptive_goals` is opted in, natural-language overload cues in replies (e.g. *"work has been overwhelming this week"*) automatically propose or apply bounded temporary routine exceptions.
- **Scheduled runtime loop (`core/ruby/autonomy_loop.py` wired into `tick.py` and `dream.py`):** When opted in, automatically queues accepted `goal_offers` into `research_worker.run_pending()`, runs `scan_opportunities()`, sweeps expired temporary goal exceptions back to base schedules, and runs staged adapter actions via `run_ready_actions()`.
- Update Ruby and Ruby Controls together: Controls 0.15.1 updates the trusted Ruby file digests (`mission_trust.json` and `*_TRUST`) for Ruby 0.25.1.

## Beta 15 source preview — opt-in autonomy & model-first check-ins

Use Ruby and the feedback plugin 0.25.0 with Controls 0.15.0. Every new capability starts **off / strict by default** so existing installations behave identically until you opt in through Ruby Controls or `rubyctl`.

- **Model-first check-ins (`controls/checkin_mode.json`, `rubyctl checkins`):** Opt-in `prose_mode` (`strict` default / `model_first`), configurable message length (`320` / `600` / `800` chars), and optional related second item (`multi_item`). In `model_first` mode, Ruby skips sentence-level pressure stripping and generic reminder rewrites for nameable personal items and allows natural-language phrasing on verified deadlines (`schedule_evidence.refusal_model_first`), while keeping privacy, work-lane, `pointer_only`, secret, street-address, employee-name, completed-action claim, and unverified-booking guards always on.
- **Autonomous background research & deliverables (`controls/research_mode.json`, `rubyctl research`):** Opt-in read-only background research worker (`off` / `offer_only` / `auto_prepare`) with source allowlist (`web`, `local_docs`, `mail`), daily run cap (`1..10`), and daily spend cap (`$0.25..$10.00`). Writes formula-safe `result.csv` + cited `report.md` atomically and automatically transitions linked accepted `goal_offers` rows to `result_in`. Blocks external actions and secrets in code.
- **Adaptive goals & living routines (`controls/adaptive_goals.json`, `rubyctl adaptive-goals`):** Opt-in overload/slippage adaptation (`off` / `suggest` / `auto_adjust_temp`) that proposes or applies bounded temporary routine exceptions (`1..14` days) and lighter restart steps while preserving the base schedule (auto-expiring after `expires_on`, with immediate `revert` undo) and optionally spawning read-only background prep when research is also enabled.
- **Scoped execution & opportunity discovery (`controls/autonomy_mode.json`, `rubyctl autonomy`):** Opt-in per-capability tiers for `drafts` (`off` / `ask` / `auto_draft`), `tasks_calendar` (`off` / `ask` / `act_with_undo`), and `browser_legwork` (`off` / `read_only` / `ask_interactive`), backed by a pre-action risk reviewer, undo ledger, and hard blocks on auto-sending external messages, payments, secrets, and work-lane records. Includes opt-in background opportunity scanners (`bills_renewals`, `price_watch`, `business_leads`, `meeting_prep`) that surface concrete findings (such as bill spikes and upcoming non-autopay renewals) and suppress noise.
- Update Ruby and Ruby Controls together: Controls 0.15.0 updates the trusted Ruby file digests for Ruby 0.25.0 and adds settings cards under **Style** and **Setup**.

## Beta 14.1 source preview — a higher limit for the context store

Use Ruby and the feedback plugin 0.24.1 with Controls 0.14.1. [Update instructions](docs/USER-GUIDE.md#beta-141-changes).

- New: `"context_max_items"` in `judge.json` (500 to 2000, default 500) sets how many items the [context store](docs/CONTEXT.md#item-limit) takes. `context status` shows the limit. Before you go back to an older version, remove that line from `judge.json`, or Ruby’s check-ins stop without saying so, and bring the store down to 500 items ([how](docs/CONTEXT.md#item-limit)). Contributed by @phoebsie ([#48](https://github.com/AtlasOmnia/ruby-for-hermes/pull/48)).
- The default is unchanged, so nothing changes unless you set it. A full store still refuses every new item, whatever it is ([#46](https://github.com/AtlasOmnia/ruby-for-hermes/issues/46) stays open for that).
- `context status` and the imports now read `judge.json`, so a `judge.json` that can’t be read stops them (`invalid_settings`).
- Update Ruby and Ruby Controls together: Controls 0.14.0 doesn’t know Ruby 0.24.1’s files, and parts of it then report that the versions don’t match.

## Beta 14 source preview — goal help

Use Ruby and the feedback plugin 0.24.0 with Controls 0.14.0. [Update instructions](docs/USER-GUIDE.md#beta-14-changes).

- Goal help (all three parts off until switched on with `rubyctl goals help ... on`): a goal check when you add or edit a goal (up to two short questions or a clearer wording; never on a run); one fact about a goal from your own numbers, with the sum recomputed by code and no advice; an offer of legwork that waits for your yes and gives you a brief to paste into your main assistant, with the result shown as a table. Ruby starts nothing herself.
- The fact and the offer are worked out in Ruby’s overnight run and shown in Ruby Controls under **Overnight ideas**. Turning them on is not enough: they also need one more `external_stages` line in `dream.json`; [the guide shows it](docs/USER-GUIDE.md#offers-of-legwork). No message is sent, and nothing you already set up changes.
- What to know before you turn a part on:
  - Ruby checks the sum, not the words in front of it, so read the working in the brackets. The short name in front of each sum is the model’s, and a word list is all that screens it.
  - A fact counts only from or to today, your goal’s finish date and dates you wrote with their year. A date without a year is never counted.
  - The goal check can take up to a minute when the model is busy. The goal is then saved as you typed it, also if you leave the page meanwhile.
  - Goal help needs a local model route. On a Hermes model route every request is refused, so nothing is shown.
  - The brief contains your goal’s title, the task, the column names and the box labels in Ruby’s words (which can repeat details you wrote under that goal), what you typed, and a folder path that usually includes your computer user name. If you paste it into an assistant that uses a cloud model, all of that is sent there, so read the brief first.
  - Going back to an older Ruby: remove the goal-help line from `dream.json` first, or the missing script marks each night partial.
- Corrected on 29 December 2026, wording only: the guide, this list, `rubyctl goals help` and Ruby Controls first named only your goal’s title and what you typed as the contents of a brief. The guide now also says what a new install should do with the `goal-help` entry in the example `dream.json`, and the example files say what happens if it is left as it is. `rubyctl goals help` now says to add that entry only if there is none yet. Nothing Ruby does has changed, and the version numbers stay the same.

## Beta 13 source preview — replies and commitments

Use Ruby and the feedback plugin 0.23.0 with Controls 0.13.0. [Update instructions](docs/USER-GUIDE.md#beta-13-changes).

- A short status or a bare choice answers a question without creating a lasting profile fact. Ruby no longer includes these replies in its earlier-messages summary. A bare “no” does not replace inferred preferences. For a recognized preference, Ruby saves your scrubbed reply, not the wording of its question. Earlier saved facts are unchanged.
- An answer can be corrected within the original reply window. Closed linked items cannot teach Ruby a new preference. A lead reaching its expiration date does not by itself close the question.
- “Done with part of it” no longer closes a commitment. “I’ll get it done by tomorrow” still sets a check-in time. Ambiguous replies may stay in chat.
- Before sending an offer Ruby can log a local freshness result for a linked personal item. This is observation only, not a check of your calendar or inbox. No new model calls, permissions or automatic actions.

## Beta 12 source preview — compare quotes you already have

Use Ruby and the feedback plugin 0.22.0 with Controls 0.12.0. See the [update guide](docs/USER-GUIDE.md#beta-12-changes). For existing setups nothing changes until you start a comparison.

- **Compare quotes**, in **Ruby Controls → Goals & routines → Goals**: enter 2 to 10 quotes you already have, the most you want to pay and the date you need it by. Ruby adds up goods, delivery and tax, leaves out what is over budget or late, and lists the rest with the lowest total first. The result shows the date and version of each quote it used. [How to use it](docs/USER-GUIDE.md#compare-quotes).
  - **You start it.** A draft does nothing until you review it and select **Start**. The review says what Ruby may use, the stop date and the most checks she may make.
  - **Nothing is guessed.** When an amount or arrival date is missing, or a quote is in another currency, Ruby ranks nothing and asks you. She doesn't convert currencies.
  - **You can change your mind.** Pause, continue, cancel, or enter a newer version of a quote; the old result is then taken back and all quotes are ranked again. Only you close a comparison.
  - **It is one small job, not general work on your goals.** Ruby uses only the quotes you typed in: no web search, no AI model and no other files. She buys nothing, contacts no one and sends no message. A comparison can be linked to a goal, but never changes it.
  - **It needs the optional scheduled job** that prep work also uses (`rubyctl.py missions enable`). Turning that job on doesn't turn on prep work, and starting a comparison doesn't turn on the job. If it is already on, there is nothing more to do.
  - Limits: 20 open comparisons, and 2 to 100 checks for each. You can't change a comparison's limits after saving the draft. Closed and cancelled ones stay in Ruby's store on your computer.
- **Try Ruby on Windows:** `demo/windows_smoke.py` no longer ends with `SMOKE FAILED`. The demo still expected an older reason for not sending a work task by Telegram. Ruby itself was not affected.
- Tested with invented quotes, in new and updated throwaway profiles, through Hermes' scheduler command on a Mac, Linux (arm64) and Windows 11. The page was checked in a browser on Mac and Linux. Not tested: the page inside Hermes Desktop, or the gateway's own scheduler loop.

## Beta 11.15 source preview — any task list, private channels for full messages, a Ruby calendar, and your main assistant

Use Ruby and the feedback plugin 0.21.15 with Controls 0.11.15. See the [update guide](docs/USER-GUIDE.md#beta-1115-changes). For existing setups nothing changes until you choose it: a saved task list, a private channel, the Ruby calendar and the relay through your assistant are all off or as before.

- Issue [#37](https://github.com/AtlasOmnia/ruby-for-hermes/issues/37): the day plan works with any one task list: Todoist, Apple Reminders, TickTick, Hermes Kanban, or another list that meets the [minimum](docs/TASK-ADAPTERS.md). Choosing a task list no longer turns off the day plan or the daily messages. Tasks without a due date wait until you pick them for today in Ruby Controls or with `rubyctl.py dayplan pick`; with the built-in Apple reader, undated open reminders can now be picked too. Plans and check-ins work without a calendar. A failed or partial read never marks a task done. Day suggestions work with any connected list whose tasks have due dates; for lists Ruby can't change, the suggestion is a sentence only. With `ruby-hands`, a `tomorrow` reply in an accepted plan can move an Apple Reminders task to the next day, with its own permission and undo within 24 hours: an alarm at the due time keeps its clock time across a daylight-saving change, a time that doesn't exist or happens twice on the new day is refused, and the change is checked field by field before Ruby calls it done. Turning it on is refused while a shared Hermes folder can be changed by other users; turning it off while a reminder is being read stops the change, and so does an approval that runs out, or a shared folder that others can change, by then. Web lookups have their own switch (`rubyctl.py lookups`), off for new installs; existing setups keep what they had. Todoist plans are unchanged. A real reminder was never read or changed through `ruby-hands` in these tests. [Day plans with any task list](docs/USER-GUIDE.md#day-plans-with-any-task-list).
- Issue [#38](https://github.com/AtlasOmnia/ruby-for-hermes/issues/38): in **Ruby Controls → Setup → Connections → Full messages and work**, you can choose a private Telegram chat, Discord DM or Matrix room for Ruby's personal messages, and separately allow work messages there after a warning about the service and your employer's rules. Turning work off takes one press. Ruby checks the destination and the work permission again before each send. Opening the page asks Telegram, Discord and Matrix nothing; **Check my channels** asks them which private destinations you can choose. Matrix works only in unencrypted rooms; encrypted ones are refused. A long Discord message that Hermes splits into parts counts as unknown, never as not sent, if a later part fails. Existing iMessage setups are unchanged. The same choices are in `rubyctl.py channels`. Not tested with a real Telegram, Discord or Matrix account or message. [Work messages on private channels](docs/USER-GUIDE.md#work-messages-on-private-channels).
- Issue [#45](https://github.com/AtlasOmnia/ruby-for-hermes/issues/45): an optional `ruby-calendar` profile adds an accepted day plan's blocks to a separate Google calendar that Ruby creates. Set it up in Ruby Controls or with `calendarctl.py`. Replying `go` says Ruby requested the blocks; the next ordinary message says how many changes were confirmed, how many could not be confirmed, and, separately, how many the calendar refused, so nothing changed for them. Removing every Ruby block, old ones included, is one confirmed step. Calendar writes are refused on Windows. Setup accepts Hermes' own shared folders as Hermes makes them (readable by others, never changed by Ruby); one that other users can change is refused and named in Controls, by the same check that guards the relay's approvals. If the relay's entry is removed while a Google call runs, or the approval runs out or a shared folder becomes changeable by others in the meantime, the next write is refused and Ruby's earlier writes of that request are taken back. Requests to a calendar tool you run yourself keep their old format. Tested with a stand-in for Google, not a real account. [Ruby calendar](docs/CALENDAR.md).
- Issue [#43](https://github.com/AtlasOmnia/ruby-for-hermes/issues/43): Ruby can speak through your main assistant. In **Ruby Controls → Setup → Connections → Speak through your main assistant**, install the small `ruby_relay` plugin in that assistant's profile (only when you press the button), send a test message and answer it, then turn it on. Ruby's messages start with "Ruby:"; replies to them from you in that private chat go to Ruby. Approvals there are off until you allow them: Ruby then adds one entry for exactly that chat and person to `ruby-hands`, and, with the Ruby calendar set up, one to the `ruby-calendar` profile, so a day plan you accept there can add its blocks. **Stop approvals** or **Turn off** removes those entries again; if Turn off couldn't remove one, Controls says what is left and **Remove Ruby's leftover entries** tries again. Before every message, the test message included, the plugin asks the chat service with the assistant's own account whether the chat is still private with you; if not, or if it can't tell, nothing is sent and Controls says why. Only Telegram, Discord and unencrypted Matrix private chats work; encrypted Matrix and other services are refused. Each message gets at most one attempt on the service. Right after that check and before the send, the plugin asks Ruby once more: a pause, a stop, a changed setup, mode or approvals, your hours ending or do not disturb (confirmations excepted), or too little time left means the message is not sent, now or later (a change that lands once the send has started comes too late for that one message). Allowing approvals is refused while a shared Hermes folder can be changed by other users. A relay set up in a terminal behaves as before. Any program running as the same computer user can start the relay's local entry and send Ruby what looks like your reply; keep approvals off if one of your assistants may run terminal commands. Not tested with a real assistant and a real chat. [How it works](docs/HOST-RELAY.md).
- Weather and bills setup: a firewall declaration is offered only when the checks would accept it. Before, Controls offered to declare weather at a test address as production, which can never be saved.
- Tested with invented data, stand-in services and throwaway profiles.

## Beta 11.14 source preview — Apple Calendar without Almanac, notes apps, iMessage setup and group chats

Use Ruby and the feedback plugin 0.21.14 with Controls 0.11.14. See the [update guide](docs/USER-GUIDE.md#beta-1114-changes). For existing setups, everything new is off or unchanged until you choose it, except the Hands check below.

- Issue [#44](https://github.com/AtlasOmnia/ruby-for-hermes/issues/44): `handsctl.py verify` (and `install`, `upgrade` and `rubyctl.py hands verify`) no longer ends with `VERIFY OK` while the Todoist token or the grant source is missing. It ends with `SETUP INCOMPLETE (installed correctly): missing …`, naming what is left, and still exits 0. `VERIFY OK` now means both are set. An empty token line counts as missing. In `--json`, `ok` still means the installation is sound, and `ready` and `setup_missing` are new. The check doesn't test the token with Todoist.
- Issue [#42](https://github.com/AtlasOmnia/ruby-for-hermes/issues/42): the iMessage plugin for replies and reactions (`ruby_imsg`) is now included. It stays off until you turn it on. `rubyctl.py imessage setup` checks `imsg` and its access, lists your one-person iMessage chats, shows the person and chat you choose, and sends one test message only after you type `yes`; Ruby then sends by iMessage. It never overwrites an existing setup. Upgrades keep an existing plugin and its settings as they are. Needs a Mac and `imsg` 0.20.0. Setup on another Mac and a real message, reply and reaction were not tested. [Set up iMessage](docs/IMESSAGE.md).
- Issue [#40](https://github.com/AtlasOmnia/ruby-for-hermes/issues/40): notes, weather and bills can be set up in Ruby Controls under **Setup**, without editing a file. Saving one leaves the rest of `collectors.json` as it was, and existing settings keep working.
  - **Weather:** search a city (only the name goes to Open-Meteo, and only when you press Search), pick the right match, and choose Celsius or Fahrenheit. Existing setups stay in Fahrenheit.
  - **Bills:** choose a bills-register/v1 file. Ruby checks it before saving and never changes it.
  - **Notes:** Obsidian or any folder of Markdown files, Apple Notes, Notion and Evernote (read-only, through their own servers and a Hermes sign-in), and Google Keep: from a Google Takeout export for any account, read as a dated copy, or live and read-only for a Google Workspace address with a key file from the Workspace administrator (Google allows its Keep API only that way). Before you turn one on, Controls shows which folders Ruby will read and how each is treated; for Keep on Workspace it says what the administrator's key allows. Google's Keep API gives no labels, so those notes all count as work. Notion needs a Business or Enterprise plan. OneNote can't be connected yet; the [notes guide](docs/NOTES.md) says why. A notes app that meets the notes contract works the same way.
  - If `collectors.json` switches notes off for every app, Controls says so, and you can turn one app on: the preview lists the other notes apps that would start being read, and after you confirm, one save turns notes on for your app only and saves those others as off.
  - With a strict `firewall` block in `collectors.json` that doesn't declare the notes folder, Keep export or bills file you are saving, Controls shows the source and the environment the block already names and offers to declare it. Only after you confirm are the declaration and the setting saved together, through the same checks. Ruby never declares a source on its own.
  - Saving weather keeps a bills path you typed but haven't saved, and the other way round.
  - City search and forecasts were checked against the real Open-Meteo, in both units. Notion, Evernote, a real Keep export and Keep on a real Workspace account were not tested; Keep on Workspace was tested only against made-up Google answers.
- Issue [#41](https://github.com/AtlasOmnia/ruby-for-hermes/issues/41): Ruby can read your direct chats with your assistants in every app Hermes saves, and you choose apps and profiles under **Setup → Conversations**, with counts of what was skipped and why. New installs start with this; existing setups keep their settings until you choose it. In groups it reads only the messages Hermes saved as sent by you, matched with your direct chat with the assistant in the same app, and the assistant's replies to them. Other people's messages, bots and older messages Hermes saved without a sender are skipped. Forwarded or pasted text counts as yours. Finding your own group messages was checked on a real Hermes store; a scheduled scan with a model was not tested. [Conversation choices](docs/CONVERSATIONS.md).
- Issue [#39](https://github.com/AtlasOmnia/ruby-for-hermes/issues/39): on a Mac, Ruby can read Apple Calendar and Reminders herself, read-only, without Almanac or Xcode. Ruby Controls offers this reader first, and `rubyctl.py apple setup --ask` asks macOS once (the permission is shown for osascript). Existing Almanac setups stay on Almanac; switching keeps every event's and reminder's identity, so nothing looks new. Cancelled events are left out. Almanac is now needed only for Apple Maps travel times; without it, travel times are the OpenStreetMap estimate. Reading a real calendar and its open reminders on one Mac was checked, and the next 30 days of events and the reminders matched Almanac; the macOS permission question, reminders with a due date and another Mac were not tested. When access is missing, the help now names `rubyctl.py apple setup --ask`, the command that asks. [Set it up](docs/PROVIDERS.md#apple-calendar-and-reminders-without-almanac-mac).
- Tested with invented data in throwaway profiles, plus the live checks named above.

## Beta 11.13 source preview — TickTick on Windows, and finding Hermes

Use Ruby and the feedback plugin 0.21.13 with Controls 0.11.13. See the [update guide](docs/USER-GUIDE.md#beta-1113-changes).

- **TickTick on Windows:** scheduled checks can now read it. Before, its reader looked for Hermes only in `~/.hermes/hermes-agent` and couldn't load Hermes' packages when the scheduler started it, so TickTick always showed as unavailable. It needs Hermes 1.0.0 or later.
- **Turning TickTick on in Ruby Controls** now works when the Hermes dashboard runs on a Python without Hermes' packages, as current Hermes installs do. Before, Controls answered that TickTick was unavailable, on a Mac too.
- **Finding Hermes:** TickTick, routines and the Gmail, Google Calendar and Todoist readers that go through Hermes now also look in the standard Windows folder (`%LOCALAPPDATA%\hermes`) and, on Linux, around the running Python, as in the Hermes container. `HERMES_AGENT_DIR` still comes first. The usual Mac and Linux install works as before.
- **TickTick without PyYAML:** newer Hermes installs may not include PyYAML, and Ruby then showed TickTick as not set up. It now also reads the settings with `ruamel.yaml`, which Hermes includes.
- **`handsctl.py`** now uses the same default Hermes folder as `rubyctl.py`, so its commands work without `--hermes-home` on Windows and in the container.
- Checked on a Windows 11 PC, started the way Hermes' scheduler starts Ruby: turning TickTick on and off in the Controls backend, and a whole TickTick read against a pretend server. No real account was used on Windows, and the container layout was checked only with made-up folders.

## Beta 11.12 source preview — open items, overnight ideas and more platforms

Use Ruby and the feedback plugin 0.21.12 with Controls 0.11.12. See the [update guide](docs/USER-GUIDE.md#beta-1112-changes).

- Issue [#34](https://github.com/AtlasOmnia/ruby-for-hermes/issues/34): preferences, routines, facts about people and energy notes no longer use up the 50 places for open items. They stay in what Ruby has learned about you.
- Issue [#35](https://github.com/AtlasOmnia/ruby-for-hermes/issues/35): a full overnight queue leaves room. When there are more than 50 open items, those due today come first, then overdue ones, and up to 10 places are kept for items added since the queue was made.
- Issue [#36](https://github.com/AtlasOmnia/ruby-for-hermes/issues/36): an item found in your conversations that has no due date is no longer brought up 30 days after you said it. Check-ins and the daily messages see the day you said it. If you later write plainly that it's done or no longer wanted ("The plumber is booked"), the conversation scan closes it. The model suggests that and code checks it. The check is strict: it recognises only short, plain English statements, so many items you've finished stay open until you answer a check-in or the 30 days end. Scan prompt version `extract-v5`.
- Issue [#27](https://github.com/AtlasOmnia/ruby-for-hermes/issues/27): Ruby can send you at most one overnight idea a day. It's off by default, and you can't turn it on until you've reviewed at least 20 ideas from a span of at least 14 nights and marked at least 70% useful. Your **Never tell me about** topics apply. If your reviews drop below that, sending pauses.
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3): the morning brief and midday check are asked to state their point, such as two payments due and not enough money for both. A line that only says "check back later" in one of the wordings Ruby knows is replaced by the item and its due day, or left out, and items it didn't name no longer count as mentioned. Ruby Controls says **Not enough found**, with what to do, when a Mission didn't find enough material.
- Issue [#19](https://github.com/AtlasOmnia/ruby-for-hermes/issues/19): Ruby can now read replies from vLLM; before, it refused every one. The local model recipes were run against real Ollama, LM Studio and vLLM servers, including regular check-ins and the overnight dream, and there is a recipe for vLLM. See [what was run](docs/LOCAL-INFERENCE.md#what-was-run-against-real-servers).
- Issue [#18](https://github.com/AtlasOmnia/ruby-for-hermes/issues/18): the test suite now runs outside a sandbox on macOS, x64 Linux and Windows 11 with a Hermes checkout. The [contributor guide](CONTRIBUTING.md) says what the test environment needs.
- Tested with invented data in throwaway profiles.

## Beta 11.11 source preview — undo and due days

Use Ruby and the feedback plugin 0.21.11 with Controls 0.11.11. See the [update guide](docs/USER-GUIDE.md#beta-1111-changes).

- Replying `undo` to "Okay, doing it now…" now puts the task back, on Telegram and iMessage. Before, only the original suggestion and the "Applied" message took it. If Ruby doesn't know yet that the change was made, it says so and changes nothing; reply `undo` to the "Applied" message then.
- The morning brief, midday check, wrap-up and check-ins compare a due day in the model's sentence with the item's own date. If they disagree, Ruby sends a fixed reminder built from the item instead, or leaves the line out. Unusual wording and questions can still slip through, and amounts and times of day aren't checked.
- After an install, the time zone note names the Setup step as Ruby Controls does: **First goal and topics**.
- Tested with invented data and stand-in services.

## Beta 11.10 source preview — fixes for reported issues

Use Ruby and the feedback plugin 0.21.10 with Controls 0.11.10. See the [update guide](docs/USER-GUIDE.md#beta-1110-changes).

- Issue [#32](https://github.com/AtlasOmnia/ruby-for-hermes/issues/32): in the person's messages, the conversation scan keeps only their own words, and so does the overnight check for things the person asked another assistant; the scan still reads the start of the assistants' replies. Quoted replies, automatic Hermes notices, skill text (the person's own request in a skill command is kept), copies left by chat compression, channel history and group messages that start with another speaker's name are left out. Daily metrics count each rule (`productivity.scan_skipped`). New setting `discord_dm_only`, on by default, as for Telegram.
- Issue [#33](https://github.com/AtlasOmnia/ruby-for-hermes/issues/33): the scan prompt states the 20-item limit. An answer with too many items, or one cut off at the model's length limit, is asked again in smaller groups; a single message keeps its first 20 items. llama.cpp and openai-local both report cut-offs, and openai-local now reads a whole answer that ends right at the limit, as llama.cpp does. If a single message's answer is still cut off, Ruby skips that message without saving anything from it, at most one per chat store per scan time. She skips it at once only when the model has already saved something from that store (earlier in the scan, or in the last scan that got an answer for that store, with the same model), and otherwise only on the scan's last try, which then shows as partial (`cut_off_skipped`) unless something else in that scan fails too. A scan stopped partway can skip one more. A cut-off group with no answer text is split as well. Skips are counted as `truncated_skipped`. Scan prompt version `extract-v4`; openai-local check-ins record a cut-off as `truncated` (was `invalid:schema`).
- Issue [#21](https://github.com/AtlasOmnia/ruby-for-hermes/issues/21): after the first scan, the two store-wide checks look only at new messages (patch by @phoebsie). The first scan gets more time. New refusal codes `wal_idle` and `read_timeout`.
- Issue [#31](https://github.com/AtlasOmnia/ruby-for-hermes/issues/31): `rubyctl relay take` with an old generation refuses with `generation_mismatch` (exit 1) instead of an empty list; `--limit` outside 1 to 8 refuses with `invalid_limit`; `rubyctl relay status` says `invalid` when Ruby can't open its relay ledger, so an empty `relay take` is not mistaken for "nothing to send".
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3): a morning brief with one wrong item line sends the rest; with a Hermes model, check-ins and the morning, midday and wrap-up messages leave work, local-only, no-lane and secret-holding items, work mail and notes Ruby may only point to, patterns learned from work, and earlier messages about an item (with the person's replies) that may hold work content or a recognised secret, out instead of refusing (one shared rule; repeating calendar events are not mistaken for secrets). When items were left out, the model is told that some items aren't shown, and a "nothing else" claim gets the same phrase check as when items are cut for length. A brief line that joins a shown item's reference to another is refused whole. A Mission that found too little ends with `insufficient_evidence`. Setup asks for the time zone, and `rubyctl install` names the computer's zone as Ruby Controls fills it in (old names and links such as `US/Eastern` by their current zone; zones Controls doesn't offer, such as `Etc/GMT+5`, not at all).
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3), secrets: with a Hermes model, Ruby checks every request once more just before it is sent. If she recognises a secret anywhere in it, nothing is sent and the request is refused as `secret_detected`. This covers check-ins, the daily messages and the overnight run. Before that, check-ins first try again without earlier messages; check-ins and the daily messages then try without the items or facts that hold the secret, then without the learned profile, steering page and preferences. Record ids from your sources are not read by this check. Replies and long titles have recognised secrets replaced with `[redacted secret]` before they are shortened and stored, on every route, and a learned fact holding one is not kept; text stored before 11.10 was not cleaned. The permission text did not change for this.
- With a Hermes model, the permission text now says what is left out and that the rest is sent. A permission given before is asked again once: until you confirm it with `rubyctl.py providers permit model`, Ruby makes no check-in or daily-message model request and Ruby Controls shows the model as not active. The overnight run keeps its own permission and keeps running.
- After turning the home-channel alert off, normal messages can start again. Before, Ruby stayed on hold with no way back. **Setup → Connections** now has **Send normal messages again**, and the terminal has `rubyctl.py notices resume --revision REV`. It ends that hold only: practice mode, a pause, your hours and your limits still apply. If the alert's own scheduled job is paused, Controls and `notices status` now say `paused` and how to start it, instead of saying the platform isn't offered.
- The README, wiki and user guide now describe what Ruby does today, by task. The user guide gains the setup steps for the daily messages, the day plan and `ruby-hands`, and no longer repeats this changelog.
- Tested with invented data in throwaway profiles.

## Beta 11.9 source preview — deadlines written in your notes

Use Ruby and the feedback plugin 0.21.9 with Controls 0.11.9. See the [update guide](docs/USER-GUIDE.md#beta-119-changes).

- Issue [#30](https://github.com/AtlasOmnia/ruby-for-hermes/issues/30): when a note, or a task without a due date, states a deadline with a full date, Ruby keeps it in her message. Before, her wording check removed it, because it only trusted a date field. "Your passport expires on 20 May. Could you get the photos taken?" was sent as "Could you get the photos taken?".
- The check is strict on purpose: it works for short, simple notes, and Ruby's words have to match the note's. It still removes other days, wrong weekdays, passed deadlines, and deadlines from another item or for another person. A note with a second date, a number she can't place or more than simple to-dos keeps the old behaviour, and so does one that only says "by Friday". Emails and work items are treated as before.
- Tested with invented notes and tasks.

## Beta 11.8 source preview — review Ruby's overnight ideas

Use Ruby and the feedback plugin 0.21.8 with Controls 0.11.8. See the [update guide](docs/USER-GUIDE.md#beta-118-changes).

- Issue [#27](https://github.com/AtlasOmnia/ruby-for-hermes/issues/27), first step: if Ruby's optional overnight pass is on, Ruby Controls shows the ideas it accepted, and you mark each one useful or not useful. Each idea is the exact sentence Ruby could offer: the item's own title and time with fixed words. Neither the sentence nor the model's words are stored. Ruby still sends none of these ideas.
- The bar for sending later is set: at least 20 reviews over at least two weeks, with at least 70% marked useful. Reaching it turns nothing on. Sending isn't built yet, and it will be off by default.
- Work items, local-only items and things Ruby picked up from conversations are left out of the review.
- The overnight instructions now say what the model should write and what its ratings mean. Before, it copied the menu text, which Ruby's checks reject, and rated everything 1 out of 5. On 24 invented nights, each run four times with one local model, it went from finding 0 to 24 of 64 clear needs, with no idea for items that needed nothing. The checks themselves are unchanged.

## Beta 11.7 source preview — a first goal and topics

Use Ruby and the feedback plugin 0.21.7 with Controls 0.11.7. See the [update guide](docs/USER-GUIDE.md#beta-117-changes).

- Issue [#26](https://github.com/AtlasOmnia/ruby-for-hermes/issues/26): Ruby Controls offers a new user a short step for one goal and its first step, one topic Ruby should mention and one she should leave alone. It shows the exact text and saves it only after you confirm. You can skip it, and open it again from Setup. It grants no permission, starts no job, changes no message limit and sends nothing.
- A brand-new install now starts with Goals and the “What Ruby should bring up” notes on, and with an empty Ruby database so a goal can be saved before the first check. Before, both were off and nothing said how to turn them on. Upgrading changes neither, and neither does installing where an earlier install left Ruby's database, goals, notes or Controls settings. New commands: `rubyctl.py goals on|off` and `rubyctl.py notes status|on|off`.
- A goal or step that is one word starting with a hyphen (“-5kg”) can now be saved in Ruby Controls.
- On a new install, until Ruby's first check, Ruby Controls says it doesn't know yet how her AI model is doing, instead of reporting a problem.
- Tested with invented goals in throwaway profiles.

## Beta 11.6 source preview — bills you've already opened

Use Ruby and the feedback plugin 0.21.6 with Controls 0.11.6. See the [update guide](docs/USER-GUIDE.md#beta-116-changes).

- Issue [#28](https://github.com/AtlasOmnia/ruby-for-hermes/issues/28): New, off by default: `"wider": {"enabled": true}` in the `mail` section of `collectors.json`. Ruby then also looks for bills, renewals and deadlines in Apple Mail that you already opened or that were filed in another folder, for the last 30 days. Spam is only counted, and mail that failed its sender check is normally treated the same way. Bills in work mail are raised only if Ruby texts by iMessage, without a Telegram fallback, and uses a local model. `python -m ruby.mail_scope` lists which folders are checked and which are not. See [the guide](docs/USER-GUIDE.md#find-bills-youve-already-opened). Tested with invented mail only, not with a real mailbox.

## Beta 11.5 source preview — an alert when checks stop

Use Ruby and the feedback plugin 0.21.5 with Controls 0.11.5. See the [update guide](docs/USER-GUIDE.md#beta-115-changes).

- Issue [#25](https://github.com/AtlasOmnia/ruby-for-hermes/issues/25): New, off by default: `rubyctl.py monitor enable --to PLATFORM` turns on a check monitor. The computer's own scheduler runs it every 10 minutes, without Hermes' scheduler or a model. When Ruby's scheduled checks have stopped, it sends one fixed message per outage to the Hermes home channel you name. It stays quiet outside Ruby's hours, while she is paused or stopped, and in practice mode. macOS and Linux are set up for you; on Windows and in containers it prints a command to schedule yourself. It can't report the computer being off, asleep or offline: see [what it can't detect](docs/USER-GUIDE.md#get-an-alert-when-checks-stop).
- Tested with invented data and stand-ins for the schedulers and `hermes send`. No alert has been sent through a real channel, and the monitor has not been run by a real launchd or systemd.

## Beta 11.4 source preview — a calmer Max

Use Ruby and the feedback plugin 0.21.4 with Controls 0.11.4. See the [update guide](docs/USER-GUIDE.md#beta-114-changes).

- Issue [#24](https://github.com/AtlasOmnia/ruby-for-hermes/issues/24): At Max, Ruby still checks every 30 minutes but asks her model only for a reason: a new or changed task, event or bill, mail that is flagged or looks like it needs a reply, a commitment with a due date, something within the hour, a new part of the day, a source that works again, or three hours without a look. Routine mail, notes and weather no longer count. Other levels are unchanged.
- Issue [#24](https://github.com/AtlasOmnia/ruby-for-hermes/issues/24): At Max, the last 3 of 16 weekday texts (1 of 8 on a weekend day) are only for something that starts within the hour or time to leave. Suggestions still stop at 12 (6). Your plan and check-ins now stop at 13 (7); before, they could use all 16 (8). Once the day’s suggestions are used up, Ruby asks her model only about urgent items.
- Pull request [#29](https://github.com/AtlasOmnia/ruby-for-hermes/pull/29): A message such as “Nothing urgent; the garage shelves can wait” is no longer sent, and an unchanged item that must stay on this computer is not judged again after such an answer.
- The rule for Max was tested with invented data and a scripted model. The evaluation with a real model was not rerun.

Thanks to [@coffeetoddler](https://github.com/coffeetoddler) for pull request [#29](https://github.com/AtlasOmnia/ruby-for-hermes/pull/29).

## Beta 11.3 source preview — optional check for other languages

Use Ruby and the feedback plugin 0.21.3 with Controls 0.11.3. See the [update guide](docs/USER-GUIDE.md#beta-113-changes).

- Issue [#22](https://github.com/AtlasOmnia/ruby-for-hermes/issues/22): New, off by default: `"english_only": true` in `judge.json`. Ruby's checks on what her model writes read only English. With the setting on, check-in wording that isn't recognised as English is not sent: you usually get a short English reminder built from the item itself, and a question isn't asked. Without it, nothing changes. Daily briefs, the day plan and digests are not covered, and short sentences in another language can still pass.

## Beta 11.2 source preview — open community issues

Use Ruby and the feedback plugin 0.21.2 with Controls 0.11.2. See the [update guide](docs/USER-GUIDE.md#beta-112-changes).

- Issue [#23](https://github.com/AtlasOmnia/ruby-for-hermes/issues/23): A message whose model text says only that nothing is urgent or needs attention is no longer turned into a reminder and sent. The same goes for a message that is only a model-written practice note or reply line. A message that says more about an item is almost always still sent (“Rent today, nothing else urgent”), and so is anything about an event within the hour or time to leave. After such a silence Ruby asks her model again when something changes or after three hours. She keeps asking at every check while a task she showed the model has a set time later that day, and always at Max. Some wordings are not recognised and still become a reminder.
- Issue [#16](https://github.com/AtlasOmnia/ruby-for-hermes/issues/16): Routines follow the saved time zone. `rubyctl.py reschedule` moves them at the same clock time and keeps their results, approval and paused state; `--dry-run` lists them first. Changing the time zone no longer starts daily limits over or repeats a routine for the same date, and a dream window that starts or ends in a skipped or repeated hour opens and closes once, at a real time. Before you go back to 0.21.1, move routines back to `America/New_York`: see [the steps](docs/USER-GUIDE.md#change-rubys-time-zone).
- Issue [#20](https://github.com/AtlasOmnia/ruby-for-hermes/issues/20): Regular check-ins and scan recovery now use the model with the opt-in `openai-local` client (Ollama, LM Studio). Ruby waits until the model is available and checks again just before it sends. It cannot see whether the server is busy, so a request may queue behind another app’s. A check-in snapshot too long for one message is shortened. The overnight dream can use such a server too if you set `"idle_policy": "available"` in `dream.json` (off by default).
- Issue [#19](https://github.com/AtlasOmnia/ruby-for-hermes/issues/19): With `openai-local`, Ruby now sends the server the JSON format it expects. In a run against a real Ollama server with small models, extraction, memory, look-up questions and anticipation were refused every time without it. With it, 24 of 25 replies from a small model were accepted; a 50-message mail batch was too long for Ollama’s default context. The [recipes](docs/LOCAL-INFERENCE.md#recipes-for-ollama-and-lm-studio) are corrected from that run. LM Studio has not been run.
- Issue [#15](https://github.com/AtlasOmnia/ruby-for-hermes/issues/15): The overnight dream can use the model you picked in Hermes, with its own permission (`providers permit dream`). Off by default. Overnight content may then leave your computer; items marked work or local-only, and items with a recognised secret, are never sent. A permission for check-ins does not cover the dream.
- Issue [#14](https://github.com/AtlasOmnia/ruby-for-hermes/issues/14): New, off by default: `"read_context": true` in `judge.json` lets check-ins read your live [context items](docs/CONTEXT.md) with a model on this computer. Hosted and Hermes models, private-network fallbacks, the dream, exports and chat never get them, and conversation summaries are always left out. When the model has seen context, Ruby writes the message itself from the task, event or bill, so no context text is stored or sent.
- Issue [#17](https://github.com/AtlasOmnia/ruby-for-hermes/issues/17): `connect.source_groups` in `dream.json` lets you list sources that repeat each other, so one invoice seen in several places no longer supports itself. Off by default.
- Issue [#21](https://github.com/AtlasOmnia/ruby-for-hermes/issues/21): Linux: the conversation scan can read live Hermes session stores. The reader is confined with Landlock and seccomp, so it cannot write files or use the network. It needs Linux 6.2 or newer with Landlock and Python 3.11 to 3.14; otherwise Ruby refuses as before. Tested in arm64 containers on 3.11 to 3.14 and on x86_64 with 3.11 and 3.12; the Python 3.14 build inside the Hermes container has not been tried.
- Issue [#12](https://github.com/AtlasOmnia/ruby-for-hermes/issues/12): The secret gate now catches short base32 seeds next to words such as 2FA, authenticator, setup key or secret, or written in groups of four, and long keys made only of letters. A bare 16-character code without such context still passes.
- Issue [#13](https://github.com/AtlasOmnia/ruby-for-hermes/issues/13): Windows: more of Ruby’s file writers wait briefly when another program holds the file open, instead of failing at once. Tested on Windows 11 with a real second reader. A test lists every direct rename left in the runtime code with the reason it stays.
- Issue [#18](https://github.com/AtlasOmnia/ruby-for-hermes/issues/18): Several tests that failed only on Linux, on Windows or on Python 3.13 and newer because of the test itself are fixed. A few on Windows remain.
- Source preview, not a new installer. Tested with invented data: the test suite runs offline with scripted models on macOS, Linux and Windows, and one run used a real Ollama server. Not tested with a live Google account, a hosted model or LM Studio.

Thanks to [@phoebsie](https://github.com/phoebsie) for the proposal behind issue [#17](https://github.com/AtlasOmnia/ruby-for-hermes/issues/17).

## Beta 11.1 source preview — fixes from community reports

Use Ruby and the feedback plugin 0.21.1 with Controls 0.11.1. See the [update guide](docs/USER-GUIDE.md#beta-111-fixes).

- Issue [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1): The confirmation Ruby sends after a phone command such as `stop` or `pause 2h` now checks the service stop of the profile it answers for. Before, when one Hermes gateway served several profiles, Ruby looked for the stop in the gateway’s own home, so a confirmation could go out while Ruby’s profile had a service stop.
- Issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2): Every `rubyctl.py`, `handsctl.py` and `prepctl.py` command that changes Ruby’s state now refuses a Hermes home reached through a symbolic link (`REFUSED: redirected Hermes home`). Before, some followed the link, among them `mode pilot`, `level set`, `firewall provision`, and `handsctl.py` and `prepctl.py` when run directly. `hold` and `unhold` always run. Read-only forms such as `mode` and `level` run as before, and a `rubyctl.py` command given `--data-dir` isn’t refused. Pass the real path, for example from `pwd -P`.
- Issue [#5](https://github.com/AtlasOmnia/ruby-for-hermes/issues/5): The overnight dream no longer works out free evenings around calendar events it hides. Work and local-only events were already kept out of its `connect` step, but the list of free evenings was built from every event, so it could show which evening a hidden event was on. Free evenings now come from the shown events only, and are left out when a hidden event would change any of them.
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3): `python -m ruby.integrations` explains refused Google reads. Some Google accounts connected through Hermes mark every result no-training. Ruby’s ordinary Gmail and Google Calendar readers refuse those by design (`data_use_restricted`), and a refused calendar holds every scheduled check. The status output now says so and what to do, the new `disable calendar` turns off a Google Calendar reader you added by hand, and the connector guide lists [the steps](docs/CONNECTORS.md#if-google-reads-fail-with-data_use_restricted). Such an account can still be read as counts only.
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3): [Recipes for Ollama and LM Studio](docs/LOCAL-INFERENCE.md#recipes-for-ollama-and-lm-studio) with the opt-in `openai-local` client. A test loads each example with Ruby’s own config loader. Ruby’s regular check-ins, the dream’s model stage and scan recovery don’t use the model in this mode.
- Issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2): [DEPENDENCIES.md](DEPENDENCIES.md) and the core README list every Hermes module and Python package Ruby’s runtime imports, including those for the optional TickTick connection. A test fails when an import isn’t listed.
- Issue [#5](https://github.com/AtlasOmnia/ruby-for-hermes/issues/5): [CONTRIBUTING.md](CONTRIBUTING.md) and the [Linux guide](docs/LINUX.md#running-the-offline-test-suite) say to run the tests with `umask 022` or stricter, and explain a hosted-read test that fails against a Hermes git checkout on Linux. One test that expects no default Hermes checkout no longer finds the running one on Linux. The Linux guide also says that the conversation scan can’t read Hermes session stores in WAL mode on Linux, and corrects which model hosts are accepted (issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3)).
- Issue [#5](https://github.com/AtlasOmnia/ruby-for-hermes/issues/5): The user guide says that routines keep the `America/New_York` clock after you [change Ruby’s time zone](docs/USER-GUIDE.md#change-rubys-time-zone).
- Issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3): Almanac, the separate Mac app for Apple Calendar, Reminders and travel times, has its own [public repository](https://github.com/AtlasOmnia/almanac). The core README and DEPENDENCIES.md no longer call it unavailable, and the [provider guide](docs/PROVIDERS.md#almanac-on-macos) names the macOS permissions it uses.
- Issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2): The Controls README says that Controls needs a single dashboard process. See [controls/CHANGELOG.md](controls/CHANGELOG.md).
- A direct iMessage reply to one of Ruby’s questions stays tied to that question, also after the question is resolved. A request for clarification is no longer stored as an answer.
- Source preview, not a new installer. Tested offline on macOS with synthetic data. Not tested with a live Google account, not run on Linux or Windows, and the recipes were not run against a real Ollama or LM Studio server.

Thanks to [@rpmalouin](https://github.com/rpmalouin) for the reports behind issues [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1) and [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2), [@Mimo314](https://github.com/Mimo314) for the Google field report in issue [#3](https://github.com/AtlasOmnia/ruby-for-hermes/issues/3), and [@phoebsie](https://github.com/phoebsie) for the patch behind the dream change and the Linux findings in issue [#5](https://github.com/AtlasOmnia/ruby-for-hermes/issues/5).

## Beta 11 source preview — levels, suggestions and web lookups

Use Ruby and the feedback plugin 0.21.0 with Controls 0.11.0. See the [update guide](docs/USER-GUIDE.md#levels-suggestions-and-web-lookups).

- Each level in Ruby Controls now changes the rules Ruby’s model decides with, not only the numbers. Quiet keeps the original rules. Questions a day: 1 at Quiet and Balanced, 2 at Active, 3 at Close and Max. Schedule shows what the chosen level does in one sentence. See [what each level does](docs/USER-GUIDE.md#what-each-level-does).
- At Max, Ruby asks its model on every 30-minute check, even when nothing changed. In pilot mode, offers and questions from its model are at least an hour apart unless an event starts within the hour or it is time to leave. Practice mode is not spaced.
- From Active up, Ruby can suggest a new due day for one Todoist task while Todoist changes are at `ask`. Code picks the day. Reply `go` to accept. See [day suggestions](docs/USER-GUIDE.md#day-suggestions).
- Opt into [web lookups for event dates](docs/USER-GUIDE.md#web-lookups-for-events-optional-ruby-prep-profile) through a separate `ruby-prep` profile, installed paused. It uses the web search and page-text providers you choose for that profile in Hermes. You read the exact words before anything is sent, and answers are labelled “From the web, not verified”. No lookups for work, local-only, pointer-only or recognised health items. See [what goes where](SECURITY.md#optional-web-lookups-ruby-prep).
- If your Hermes profiles have their own names, set `profile_names` in `scan.json`. A profile that fills a work role is always treated as work. See [your own profile names](docs/USER-GUIDE.md#use-your-own-hermes-profile-names).
- Fewer garbled messages: before an offer goes out, Ruby removes sentences its model wrote that promise an action nothing approved, offer a web lookup that isn’t set up, or claim urgency the item’s own dates don’t support, and it turns stacked questions into a plain reminder. It also removes practice notes, reply lines and leading labels its model writes, and names a task or bill again when a wording check removed its name; when it can’t name the item, it sends nothing. From Balanced up, it doesn’t send a message whose only question or offer was removed. Neither silence applies to a time-critical item (an event starts within the hour, or it is time to leave): its checked message is still sent. These checks catch recognised English phrasings only and don’t certify the date wording of a Todoist task in pilot mode.
- With the default llama.cpp client, Ruby’s judge now asks its model to think before it answers, so each check that asks the model takes longer. Add `"thinking": false` to `judge.json` in Ruby’s data folder to turn it off. Above Quiet, Ruby also judges once more on its first check after updating, because the rules changed.
- Developers can try offline [personal preferences](docs/PERSONAL.md) and [community watches](docs/COMMUNITY.md) with fictional data. Installed Ruby doesn’t run them.
- Source preview, not a new installer. Tested offline on macOS with synthetic fixtures, a scripted model and fake web services. Not tested with a real web provider, live delivery or real Todoist changes, and not run on Linux or Windows. Apart from the tests, it has been installed and run in one maintainer's profile on macOS. An evaluation with a real local model on fictional cases did not meet its own pass rule: at Max the model often sent a message where the case expected silence. A rerun with the hourly spacing in place gave the same result.

## Beta 10.5 source preview — community updates

Use Ruby and the feedback plugin 0.20.1 with Controls 0.10.1. See the [update guide](docs/USER-GUIDE.md#beta-105-community-updates).

- Issue [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1): Redact more bearer tokens, signed URL parameters and private share links.
- Issue [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2): Check incoming Controls request chunks before adding them to the buffer. Uninstall uses the validated file list; it does not guarantee rollback.
- Issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10): Check that a date belongs to the cited obligation, distinguish proposed times from confirmed conflicts and recheck refreshed evidence before delivery. These English-language checks can miss context.
- Thanks to [@Thaeland](https://github.com/Thaeland): Hands reports failed or refused runs through its exit status (PR [#6](https://github.com/AtlasOmnia/ruby-for-hermes/pull/6)), Ruby checks Hermes compatibility (PR [#7](https://github.com/AtlasOmnia/ruby-for-hermes/pull/7)), Day Driver keeps suppressed prompts pending (PR [#8](https://github.com/AtlasOmnia/ruby-for-hermes/pull/8)), and mission tests use a synthetic home (PR [#9](https://github.com/AtlasOmnia/ruby-for-hermes/pull/9)).
- Thanks to [@phoebsie](https://github.com/phoebsie) for the opt-in [host relay](docs/HOST-RELAY.md) for private delivery, replies and Rhythm feedback (PR [#11](https://github.com/AtlasOmnia/ruby-for-hermes/pull/11)). Off by default; pickup requires the current destination generation. Use it only with a trusted host that checks the destination before every delivery.
- Source preview, not a new installer. Tested offline with synthetic fixtures; no live host, account or message delivery.
- **Windows:** Use a private Ruby data folder with a restrictive access control list (ACL) that new files inherit. Ruby checks these permissions but does not change them automatically.

Thanks to [@rpmalouin](https://github.com/rpmalouin) for reporting issues [#1](https://github.com/AtlasOmnia/ruby-for-hermes/issues/1) and [#2](https://github.com/AtlasOmnia/ruby-for-hermes/issues/2), and [@judah-hermes-agent](https://github.com/judah-hermes-agent) for reporting issue [#10](https://github.com/AtlasOmnia/ruby-for-hermes/issues/10).

## Beta 10.4 source preview — TickTick

- Opt into [TickTick](docs/TICKTICK.md) in Ruby Controls. Ruby uses the official MCP server through Hermes for today’s unfinished tasks. No task writes, automatic sign-in or automatic migration from CSV.
- The CSV review remains offline. Use matching Ruby and feedback plugin 0.20.0 and Controls 0.10.0.
- Tested with synthetic tasks, not a signed-in TickTick account. This is a source preview, not a new installer.

## Beta 10.3 source preview — Integrations & Feedback

- [Rate a suggestion](docs/INTEGRATIONS.md#was-a-suggestion-helpful) by supported reaction, short reply, keyboard emoji or the new Controls history. No feedback command. Unknown delivery stays neutral; confirmed silence gives limited positive credit, never approval.
- Choose a supported Hermes home destination, including WhatsApp, WhatsApp Cloud and Matrix. Generic notices never include suggestion text. They do not support direct ratings in chat.
- Preview and confirm existing Gmail and Todoist readers, review a TickTick backup offline, or opt into an on-demand iPhone Reminders skill. No live TickTick sync or native iOS push feedback.
- Ruby and its feedback plugin are 0.19.0; Controls is 0.9.0. Use matching sources. No automatic live activation.

## Beta 10.2 source preview

- **Beta 10.2:** [Run a fictional delivery trial](README.md#try-follow-through-in-beta-102) with email, chat and calendar records. Retry a lost acknowledgement without duplicating the simulated receipt.
- **Beta 10.1:** Group due checks into one briefing. Verified schedule changes can bring deadlines forward. Unverified reports cannot change them.
- **Beta 10:** Track responsibilities across restarts, distinguish reports from completion evidence and follow up on reversals. These experiments run separately from installed Ruby. No live delivery or account access is enabled.

### Beta 9 simulator

- Try [13 simulated actions](core/docs/design/beta9-simulation.md) from the source folder, including drafting email, organising documents and tracking returns. The simulator uses fictional data and does not enable live actions or change Ruby Controls.
- The [guided demo](README.md#try-the-beta-9-simulator) shows separate approvals for a replacement hotel booking and cancellation, and how to check a purchase after a lost reply without ordering twice.

### Beta 8 features carried forward

- Ruby core and Controls 0.8.0 add [personal meeting briefs](docs/BETA8.md), off by default. Opt in for 7 days and Ruby can prepare up to 3 new local previews a day for personal meetings in the next 72 hours. Ruby doesn’t send a message, change your calendar or approve an action.
- Review first-time setup, turning on Missions and resuming after a stop before you confirm. The [Missions schedule](docs/MISSIONS.md#running-on-a-schedule) is a separate step. Turning briefs off deletes the previews without turning off Missions.

### Beta 7 features carried forward

- Keep the [morning brief and day plan](docs/morning-plans.md) separate. Routine reminders can wait for the
  brief. A late approval applies only to unchanged blocks that haven't started. Message and calendar titles have
  separate privacy settings; work titles in messages remain protected by default.
- Add [hotel](docs/BETA7.md) and [mail](docs/BETA7-LOOP.md) replays. These shadow-only checks use fictional
  evidence and record local previews, not real alerts, deliveries or transactions. Setup adds Practice watches
  for strict synthetic shadow profiles. Opting in does not start a feed.
- Rebuild the Ruby Controls page for people who are not technical. Five places (Home, Schedule, Goals & routines,
  Style, Setup) replace the earlier tabs, level cards replace the slider, and one Save bar replaces "Review changes"
  then "Confirm" for settings. Small additions apply in one press; anything destructive still asks first. The redesign
  preserves Ruby's rules and limits. See
  [Using Ruby Controls](README.md#using-ruby-controls) and [controls/CHANGELOG.md](controls/CHANGELOG.md).

### Beta 6 features carried forward (untagged)

- Add IANA time zones and explicit job rescheduling, plus opt-in summary import and commitment feedback.
- Add [provider choices](docs/PROVIDERS.md), including read-only Hermes Kanban, opt-in model routes and fixed
  inbox notifications to a Hermes home channel. These alerts do not support private replies or approvals.
  Disconnecting a chosen channel holds delivery instead of resuming an older destination.
- Context stores migrate on first access. Back up the **entire** `context/` directory including `.tombstone-key`;
  earlier development builds cannot read the migrated store. See [context retention](docs/CONTEXT.md).

## v0.1.0-beta.5 — Autonomous Execution

- Opt-in Missions prepare cited conference, meeting, comparison and deadline packets from approved sources.
- Separate preparation permissions, recovery, verification, local undo and reviewable feedback. No automatic sends.
- Ruby Controls 0.6.0 adds Missions activity and consent. Optional Todoist actions require separate Hands setup
  and an exact authenticated Telegram reply. Read [Missions and rollback](docs/MISSIONS.md) first.
- Includes the reviewed Beta 4 connector and scheduling changes. Protected signals remain outside mission inputs.

## v0.1.0-beta.4 — Connectors and Linux Support

- Add experimental read-only Hermes connections for Todoist, Gmail and Google Calendar. Connect each account explicitly. Switching Todoist readers does not mark the previous reader’s tasks complete.
- Get preparation tips and conflict warnings from Gmail signals and primary calendar events in an optional private terminal brief on macOS and Linux. No message bodies, automatic replies or calendar edits. Protected calendar coverage pauses automatic time placement.
- Add Linux and Docker setup support, contributed by [@hasid111](https://github.com/hasid111) in [#4](https://github.com/AtlasOmnia/ruby-for-hermes/pull/4). Harden file handling and optional YAML parsing.
- Keep practice mode and paused jobs on fresh installs. Google briefings and optional model ranking are off by default.

## v0.1.0-beta.3 — Proactive Intelligence & Reliability

- Require confirmation for quick controls, preserve drafts during failed refreshes and withdraw outdated approvals.
- Check contracts before writes, bound JSON parsing and refuse cross-worker intent redemption. Use one dashboard worker.
- Ruby and feedback 0.18.3: support both scheduler signatures, reject stale check-ins, enforce service stop and restrict outbound requests.
- Harden installer paths, queue handling, secret filtering, vault isolation, workspace modes and Windows file writes.
- WAL sources require a usable macOS observer and live sidecars; unavailable sources are refused. See `core/SQLITE-OBSERVER.md`.
- Deadlines and commitments: one local list of dated tasks, events, bills, goal dates, follow-ups and owner-told items
  (`python -m ruby.planning_commitments`). The morning brief gets "Also today" and "This week" lines (at most five, with
  a caveat when the week couldn't be fully read). No separate deadline messages are sent.
- Checked drafts: every figure in Ideas results and the brief's commitment lines comes from a source, is recalculated,
  or is labelled as an estimate or missing; a figure that can't be traced is withheld.
- Corrections: four typed corrections (`python -m ruby.planning_learn`) become rules only after owner approval with a
  digest; they can only make Ruby quieter, shorter or more candid.
- Checked Todoist changes: the optional `ruby-hands` executor reads every write back; Ruby reports "Applied" only when
  all of them read back as changed, never retries an unconfirmed write, and re-checks unsure requests read-only.
- Demo isolation (opt-in): a `firewall` block in `collectors.json` with `rubyctl.py firewall status | provision` and
  `install --production`. Only `production` sends or writes outside Ruby, and a bound store holds every tick on a
  removed or changed policy. Without the block, behaviour is unchanged.
- Missed checks are not replayed; the morning brief gets one "Gaps:" line for missed checks, failing sources and a
  model outage in the last 24 hours.
- Deadlines, checked drafts, corrections, checked Todoist changes, demo isolation and missed-check reporting were
  tested with synthetic fixtures only.

## v0.1.0-beta.2

- Native Windows practice preview: file locking, setup and recovery, Controls backend, and a synthetic Telegram and briefing test.
- Added Windows instructions and clarified Telegram and iMessage setup. Live Windows delivery and Desktop UI are not verified.

## v0.1.0-beta.1

First public pre-release, macOS only.

Components in this release:

| Component | Directory | Version |
|---|---|---|
| Ruby (runtime package `ruby`, `rubyctl.py`, cron entries) | `core/` | package metadata 0.1.0; runtime 0.18.2 |
| `ruby_feedback` Hermes plugin | `core/plugins/ruby_feedback/` | 0.18.2 |
| Ruby Controls desktop plugin | `controls/` | 0.5.0 (see [controls/CHANGELOG.md](controls/CHANGELOG.md)) |

Highlights:

- Practice mode by default: a fresh install writes mode `shadow` and creates every job paused. Live sending is an
  explicit opt-in.
- Proactive check-ins judged by a local model on loopback (or an allow-listed private address); no cloud fallback.
- Daily Rhythm (morning brief, midday check, wrap-up), the Day Driver, the overnight dream cycle and learned
  need-patterns. The Daily Rhythm and the Day Driver ship off, practice mode sends no offers or briefs, and the
  dream cycle never sends.
- Lanes `personal`, `business`, `work` and `ruby`, with `work` as the protected work lane (WORK in labels).
- Output validator, outbound secret gate, HOLD, automatic step-down to practice mode, and the iMessage service stop.
- Ruby Controls: settings board, Goals, Steering, Ideas and Activity, with preview -> Confirm saves.
- Day Driver check-in styles (Today → Advanced → Follow-through style → Check-ins): Adaptive (default), Conversational
  or Quick replies. Settings that cannot be used fall back to Quick replies, the legacy wording. Wording only: no
  change to when Ruby sends, limits, quiet hours, HOLD, approvals or permissions.
- Short everyday replies to Day Driver check-ins ("finished", "give me another half hour", "skip this one") run the
  matching reply word. Unclear times and durations get a clarifying question with no change. A plain "yes" never
  marks a task done, nothing natural ever applies a plan (only `go` does), and replies to an earlier day's check-in
  change nothing.
- Offline test suites on synthetic fixtures, a synthetic morning-brief demo (`demo/`), and quickstart and recovery
  guides (`docs/`).

Known limitations:

- The schedule clock is fixed to `America/New_York`.
- macOS only. Live Telegram and iMessage delivery, real source collectors and Ruby Controls in a running desktop app
  are not covered by the beta's automated tests.
- Calendar, Reminders and part of travel time need a separate macOS helper app, and look-up-only questions to other
  profiles need a separate routing plugin; neither is part of this repository.
- Ruby for Hermes is distributed under the [MIT License](LICENSE).
