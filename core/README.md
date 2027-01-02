# Ruby

A local-first, generic proactive assistant for Hermes (Beta 16.1 source preview, Ruby 0.26.1: beta on macOS and Linux, practice preview on Windows). On a schedule, deterministic
code builds a situation snapshot (calendar, tasks, reminders, weather, travel time, bills, recent conversations with
the user's other, optional assistants); a local model decides whether one short offer is worth sending now; Ruby
sends it on its own Telegram bot (or iMessage, when bound) and learns from the user's emoji reactions.

Profile id: `ruby`. `requires-python >= 3.11`.

**Dependencies.** The tick, digest, dream, collectors, validator and sender need no third-party package; a few of
them import Hermes modules where noted below.
A few parts need what Hermes' own Python provides, so run Ruby under that interpreter:

- PyYAML or `ruamel.yaml`: `rubyctl.py` (it reads the profile's `config.yaml`); look-up-only questions to other profiles
  (`ruby/asks.py`; with neither, every ask is refused); and the Telegram home-chat fallback in `ruby/questions.py`,
  which reads `config.yaml` only when `.env` has no `TELEGRAM_HOME_CHANNEL` (with neither, there is no fallback).
- Hermes modules: the cron store API (`cron`) for `rubyctl.py` and the Ideas engine (`ruby/ideas.py`, which also
  uses `hermes_constants` and Hermes' `pm` dependency environment), and `hermes_constants` for the `ruby_feedback`
  plugin. Imported only where used: `hermes_cli`, `agent` and `tools` for the in-process host binding
  (`ruby/hermes_host.py`) and hosted connector reads (`ruby/collectors/hosted_read.py`), `gateway` for native
  delivery targets (`ruby/native_targets.py`), and Hermes' web tools for the look-up worker (`ruby/prep/adapters.py`).
- `psutil`, optional: the Ideas engine uses it when present to detect a finished process, and otherwise falls back to
  `os.kill(pid, 0)`.
- The optional TickTick connection (`ruby/ticktick_mcp.py`): Hermes' MCP client packages (`mcp`, `httpx2`),
  Hermes' `tools.mcp` module, and PyYAML or `ruamel.yaml`. Without them the TickTick source reports itself unavailable.

## Safe by default: fresh install is practice mode

A fresh `rubyctl.py install` changes nothing that runs on its own:

- `config.json` is written with mode **`shadow`** (practice): offers are prepared and stored, **never sent**.
- Every Ruby job is created **paused** in the `ruby` profile's cron store. Nothing is scheduled, so no tick, scan,
  model call, collector request or message happens until you opt in.
- No model endpoint, chat, calendar or other source is configured by the installer; each needs its own config file
  in the data dir (`config/*.example.json` lists every key).

Opt in explicitly, when ready:

```
python rubyctl.py install                 # practice mode, jobs paused (default)
python rubyctl.py install --activate      # practice mode, jobs active (still sends nothing)
python rubyctl.py install --live          # live: pilot at the week-1 ramp, jobs active
```

On an existing install: `hermes cron resume <job id>` (job ids are printed by `rubyctl.py status`) and
`rubyctl.py mode pilot|shadow`. A pre-seeded `config.json` is kept as-is, and **upgrade never changes an existing
install's mode**; with no `config.json` at all Ruby runs in shadow.

The optional executor `handsctl.py install` (profile `ruby-hands`) follows the same rule: its poll job is created
paused unless `--activate` is given, and Ruby's actions stay at level `practice` until `rubyctl.py level set`.

## Live mode safety

- **Stricter at the start:** at most **2 live texts on install day** (all bands together), then the week-1 caps
  (weekday 4 / evening 1 / weekend 2, 30 min spacing, 0 overnight). The very first live text also carries a one-time
  line explaining how to react (👍 / 👎 / reply "too much"); it is part of that text, never an extra message.
- **Automatic safety:** a lane/privacy violation at the send gate, a send into the wrong chat, a duplicate send, or
  a HOLD violation puts Ruby on **HOLD and back to shadow**. Rolling precision below 50 % over at least 15 labelled
  live texts steps Ruby **down to shadow** (no HOLD). Both show in `rubyctl.py status` / `mode` and under `safety` in
  `metrics/daily.json`. Resume with `rubyctl.py unhold` and `rubyctl.py mode pilot`. With iMessage bound, an
  SMS/RCS/downgraded row also writes `workspace/imsg/SERVICE_STOP`; **`unhold` does not clear it**, and while it
  exists every send is refused unsent on every channel; what it held back is listed in
  `workspace/imsg/SERVICE_STOP.refused.jsonl`.
- **Outbound secret gate:** `ruby/secrets.py` (API keys, tokens, JWTs, auth headers, `password=`-style values, PEM
  keys, long high-entropy tokens, base32 seeds) blocks any offer, question or digest line carrying one; learned facts
  never store one. Counts only (`findings.secrets_blocked`). A base32 seed shorter than 32 characters is recognised
  only near a word such as 2FA, authenticator, setup key, secret or seed, or when written in groups of four; a bare
  16-character code passes, because it looks like any order or booking reference.
  `python tests/secret_rates.py` measures what is caught and what ordinary text is stopped.
- **Shadow calibration:** in shadow mode the evening digest (and `rubyctl.py digest` on demand) shows what Ruby would
  have sent.

## Lanes

Every snapshot item carries a lane: `personal`, `business`, `work` or `ruby`. `work` is the **protected work lane**
(WORK in labels): the strictest lane, isolated from the others. Work-lane text is never written to another lane's
stores, `extra_stores` may only add `personal`/`business` sources (never `work`/`ruby`/a built-in), unmapped notes
fall to `work`, and an optional organisation-specific display label for the lane (`lane_labels.work`) is itself
treated as a deny term so it never appears in a learned pattern.

## Components

- `ruby/` (package), `ruby_tick.py`, `ruby_digest.py`, `ruby_dream.py` (cron entries), `rubyctl.py`
  (install/upgrade/reschedule/status/verify/hold/unhold/mode/uninstall into profile `ruby`), `jobs/jobs.json`.
- `ruby/router.py`: loopback/private-network-only llama.cpp router client (JSON-schema output, pinned sampler,
  wait-for-busy, optional local fallback chain). No cloud fallback exists. Endpoints: "Setup: model router" below.
- `ruby/scanner.py` + `ruby/extract.py`: read-only session scan of the configured profiles (refs + extracted text
  only; WAL stores only through the SQLite observer, see `SQLITE-OBSERVER.md`); `ruby/learned.py`: memory
  ingestion (`rubyctl.py facts list|show|forget`). Enabled by `scan.json` + `router.json` in the data dir.
- Judgment: `ruby/wake.py`, `ruby/prompt.py`, `ruby/judge.py`; lane output policy enforced in code by
  `ruby/validate.py` before any cap or send. Judgment bench: `rubyctl.py bench` on your own labelled JSONL set.
- External sidecar intake is opt-in (`intake.json` in the data dir; absent = off). Read-only integration uses the
  versioned `export_v1_*` SQLite views; see `SQLITE-OBSERVER.md`.
- Dream cycle (`ruby_dream.py`): once per night inside 23:30–07:00 when the local router is idle (an
  `openai-local` server needs `idle_policy`, see `docs/LOCAL-INFERENCE.md`); replays the day,
  consolidates learned facts and ranks tomorrow's queue. **It sends nothing.** Options: `config/dream.example.json` on POSIX or `config/dream.windows.example.json` on Windows. Use a fully qualified executable path.
- Check monitor (`ruby_monitor.py`, `ruby/check_monitor.py`, `monitorctl.py`): opt-in, started by launchd, systemd or
  your own scheduler, never by Hermes. It reads Ruby's store and sends one fixed alert per outage through `hermes send`.
- Spaces (`ruby_spaces.py`, `ruby/spaces/`): opt-in local trackers and Tech News, available through local Desktop first-use confirmation or operator enablement. Its
  commands and its bridge for Ruby Controls share one entry. Operator commands (`enable`, `owner`, `grant`, `links` and
  `news-run`) exist only in the terminal. Chat cannot read saved entries or apply edits. `ruby/spaces/bot.py`
  builds a preview from the message. With links configured, the handoff checks authorization metadata in the store
  and can save a temporary proposal for review on the signed-in page. The `ruby_feedback` plugin registers
  the `/spaces` command, the local `ruby_spaces_draft` tool and the optional `ruby_spaces` handoff tool. Nothing schedules `news-run`. Guides:
  [Spaces](../docs/SPACES.md), [chat links](../docs/SPACES-MOBILE.md), [news worker](../docs/NEWS-WORKER.md).
- Conversation Memory (`ruby/conversation_memory.py`): the helper Ruby Controls runs to read and change three Hermes
  settings of the `ruby` profile. [Guide](../docs/USER-GUIDE.md#conversation-memory).
- Controls contract: `docs/design/controls-contract-v*.md` (mirrored by the Ruby Controls plugin).

Cron grid (created paused): `[ruby] Tick` `*/30 * * * *`, `[ruby] Digest`, `[ruby] Dream`, all no-agent, local
delivery, `catch_up=false`; `ruby/schedule.py` decides the band, so missed fires are never replayed.

## Time zone

Ruby's clock follows the zone in its settings (`hours.timezone`), whatever the computer's own time zone is. The
default is **`America/New_York`** (US Eastern, DST-aware). Any IANA zone the tz database lists is accepted, such as
`Europe/London`; anything else is refused with `invalid:hours_timezone` (`ruby/hours.py`). Ruby's hours, quiet hours
and check-ins follow that zone. Each job's schedule carries its own `timezone` (`jobs/jobs.json`), and each Ideas
routine names its zone in its record (none means `America/New_York`; `ruby/ideas.py` `routine_zone()`). Saving a new
zone doesn't move existing jobs or routines, `rubyctl reschedule` does. Stored local dates are never rewritten; daily
limits count them as described in `ruby/store.py` (`on_day()`, `counted_day()`). To change the zone, follow [Change Ruby's time zone](../docs/USER-GUIDE.md#change-rubys-time-zone).

## Setup: model router (optional)

Without `router.json` in the data dir there is no model: the tick keeps its no-model behaviour (with no sources it
records `ran_noop|s1_skeleton`), nothing is judged or sent, and practice mode, the demo and Ruby Controls still work.
That is the supported way to run without a router.

With `router.json` (start from `config/router.example.json`), `ruby/router.py` talks to one local server at
`base_url` (loopback, or a private IP literal listed in `allowed_hosts`) and makes exactly these calls:

| Call | Used for | If it fails |
|---|---|---|
| `GET <models_path>` (default `/models`) | The server must answer 200 with `{"data": [{"id": ...}]}` listing `model` (or one of `aliases`). A llama.cpp router's per-model `status` tells Ruby whether the model is loaded, loading or another model is active; entries without a `status` are treated as loaded. | Not 200 or no `data` list: `offline`. Model not listed: `model_missing`. |
| `GET <slots_path>?model=<id>` (default `/slots`) | Wait-for-busy: if every slot reports `is_processing`, Ruby waits (`poll_interval_s`) up to the job's deadline. | A connection error, a non-200 answer or a body that is not a list counts as "not busy", and the request is sent. |
| `POST /v1/chat/completions` | The request: non-streaming, `response_format` `json_schema` (strict), `temperature`, `top_p`, `top_k`, `max_tokens` and `chat_template_kwargs.enable_thinking`. | The outcome is recorded (`timeout`, `http_error`, `invalid_output`, ...); nothing is sent. |

Ruby never calls a load or unload endpoint. `models_path` and `slots_path` can be changed to other absolute paths;
neither can be switched off.

**Ollama, LM Studio and other OpenAI-compatible servers on the same machine work only through the opt-in
`openai-local` client (`"client": "openai-local"` in `router.json`; see
[LOCAL-INFERENCE.md](../docs/LOCAL-INFERENCE.md)). It was run by hand against real Ollama, LM Studio and vLLM servers with
invented data; [what was run](../docs/LOCAL-INFERENCE.md#what-was-run-against-real-servers) lists the limits.** The rest of this section is about the default `llama.cpp` client. Its
defaults expect a llama.cpp router (`/models` and `/slots`); an OpenAI-compatible server usually lists its models at
`/v1/models` instead, so with the defaults Ruby records `offline`. A synthetic probe of the client alone (no real
server) showed that with `"models_path": "/v1/models"` and no `/slots` endpoint the client reports `ready` and sends
the request. That does not show that a given runtime accepts the request body above, returns the expected answer
shape, or follows `top_k` and `enable_thinking`. Without `/slots` Ruby also cannot see that the server is busy and
leaves queueing to the server. Treat such a setup as unverified and keep Ruby in practice mode while you check it.

## Setup: dream source groups (optional)

Overnight, the dream's connect step only keeps an idea that rests on at least two kinds of input (learned facts, open
follow-ups, Todoist tasks, calendar). One invoice can still reach Ruby several ways and look like several inputs. List
the sources that repeat each other in `connect.source_groups` in `dream.json`, and each group counts as one source.
Without the setting, or with an empty list, nothing changes.

This example treats two intake sources and Todoist as one source. Save it as `dream.json` in the data dir:

```json
{
  "schema": "ruby-dream/v1",
  "connect": {"source_groups": [["ext:mailroom", "ext:finance", "todoist"]]}
}
```

It needs both intake sources in `intake.json` (if you already have that file, use your own source names instead):

```json
{
  "schema": "ruby-intake/v1",
  "sources": {
    "mailroom": {"max_per_day": 5, "live": "never", "counts_toward_precision": false, "mute_namespace": "mailroom"},
    "finance": {"max_per_day": 5, "live": "never", "counts_toward_precision": false, "mute_namespace": "finance"}
  }
}
```

Check it with `rubyctl.py dream run --dry-run`, which prints the reason if the file is refused and writes nothing.

**Names you can use:** `todoist`, `calendar` (events and the free evenings worked out from them), `session_scan`
(follow-ups found in your conversations) and `ext:<name>` for a source in `intake.json`. The connect step reads no
mail, reminders or bills directly, so those names are refused.

**With groups set**, an idea needs two inputs of different kinds from separate sources:

- Inputs from one group never back each other up. A source in no group stays its own source.
- A learned fact records how Ruby read it (a memory file, a conversation, another profile), not which system it came
  from. It might repeat a grouped source, so it never backs up a grouped source. It can still back up a source in no
  group, except the conversation follow-ups when the fact came, or may have come, from a conversation.
- A check-in on something you said you would do repeats an item Ruby already saw, so it follows the same rule as a
  learned fact. A learned fact and a check-in don't back each other up either.
- Your own answer to one of Ruby's questions is a separate source.

A name may appear once across all groups. An unknown name, a repeated name, an empty group or a wrong type makes
`dream.json` invalid, and so does naming an intake source that `intake.json` does not list. As with any other bad value
in that file, the whole dream is then skipped for that night (`config_invalid` in `rubyctl.py dream status`). The
separate preparation pass (`prep.json`) has its own evidence rule and does not use these groups.

## Setup: Calendar, Reminders and travel time (Almanac)

The `calendar` and `reminders` collectors, and the primary travel-time source, need **Almanac**, a separate macOS
companion app. **It is not part of this repository and is not distributed with Ruby.** It has its own public
repository, where you [build it from source](https://github.com/AtlasOmnia/almanac#build-and-try-it) (see also
[../DEPENDENCIES.md](../DEPENDENCIES.md), section 6). Without it, those features are unavailable.

What the code does, so you can check an Almanac you already have:

- It looks for `Almanac.app` with an executable `Contents/MacOS/Almanac` at `almanac.app` in `collectors.json`, then
  `~/Applications/Almanac.app`, then `/Applications/Almanac.app`.
- For each request it writes a JSON file (mode 0600) into `~/Library/Application Support/Almanac/HermesBridge/`
  (mode 0700; `almanac.bridge_dir` overrides it), runs `open -g -n -W -a <Almanac.app> --args --hermes-command=<file>`
  and reads `<file>.result.json`. Both files are removed afterwards. Ruby's collectors send only the read-only
  operations `find`, `reminders` and `travel`; any operation outside the runner's read-only list is refused before
  the app is started.
- **Permissions:** the Calendar and Reminders permissions (System Settings → Privacy & Security) belong to Almanac,
  not to Ruby or to Hermes' Python. Ruby itself asks for neither. Which prompts Almanac shows was not checked for this
  beta. For travel time Almanac resolves "home" itself, so Ruby sends Almanac no home address.

**Skip path when you don't have Almanac:** leave the `calendar` and `reminders` sections out of `collectors.json`,
or set `"enabled": false` in them. Copying `config/collectors.example.json` unchanged is not enough: a configured
calendar that cannot be read reports `not_installed`, and because the calendar is first-class every tick is then
recorded as `skipped_source|calendar_partial` (checked with a synthetic probe; reminders report `not_installed` and
travel `calendar_unavailable`). Travel time only covers calendar events, so remove `travel` too, or keep it only if
you want the OSRM/Nominatim estimate once a calendar source works. `almanac.json_dir` (an absolute path) reads
prepared `find.json`, `reminders.json` and `travel.json` files instead of starting any app; it is for synthetic tests.

## Optional hosted readers and local alternatives

[Hermes connectors](../docs/CONNECTORS.md) can supply Gmail unread inbox metadata, Google Calendar and
Todoist tasks in a named profile. These experimental reads do not add a Google sign-in to Ruby.

- **Local mail (Mac)** uses Apple Mail's index and `.emlx` files. Google accounts in Apple Mail were not tested. An opt-in
  [deeper search](../docs/USER-GUIDE.md#find-bills-youve-already-opened) also looks for bills in read mail and other folders.
- **Local calendar (Mac)** uses Almanac. Google calendars in Apple Calendar were not tested.
- **Contacts:** there is no contacts collector.
- The Day Driver's optional `calendar_id` (`<id>@group.calendar.google.com`) is handed to a separate calendar
  executor that is not part of this repository; Ruby only drops text-free requests into its queue.

Hosted Google reads have been tested with synthetic responses only.

## Setup: Notes (optional)

Add a `notes` section to `collectors.json` (see `config/collectors.example.json`):

- **Obsidian:** `notes.obsidian.vault` = the vault root; `folders` maps vault-relative folders to lanes
  (`personal` | `business` | `work` | `ignore`; longest prefix wins). Anything unmapped falls to `unmapped_lane`
  (default `work`, the strictest output policy). Read-only; symlinks out of the vault are never followed.
- **Apple Notes:** `notes.apple.folders` maps a folder name (or `Account/Folder`) to a lane, read through the Notes
  scripting interface (JXA), never the database file. macOS Automation permission is required; until allowed,
  coverage shows `notes_apple` with error `automation_denied`. Locked notes are skipped.
- Bodies are capped, marked untrusted, used for one tick in memory and never stored.
- **Notion / Evernote** (issue #40): `notes.notion` / `notes.evernote` with `server` = the Hermes MCP server for
  `https://mcp.notion.com/mcp` / `https://mcp.evernote.com/mcp` (`auth: oauth`, signed in with `hermes -p ruby mcp
  login <server>`). Only the read tools are allowed (Notion `notion-search`, `notion-fetch`; Evernote `search_notes`,
  `get_note`); every other tool is refused before anything is sent. `limit` is at most 25.
- **Google Keep** (issue #40): `notes.keep.export_dir` = an unzipped Google Takeout folder (or its `Keep` folder).
  Labels are folders; every record carries `exported` (the copy's date).
- **Google Keep for Google Workspace** (issue #40): `notes.keepworkspace.key_file` = the absolute path of the service-account
  key file a Workspace super administrator gave you (domain-wide delegation for `keep.readonly` only; the file must be
  private to you), `notes.keepworkspace.mailbox` = the one address to read. Read live and read-only in a separate
  worker (`ruby/collectors/notes_keep_workspace.py`); every note counts as work (the API has no labels).
- **Any other app** follows the notes contract (`ruby/collectors/notes_contract.py`): a reader registered with
  `notes_contract.register(kind, factory)` and a section `notes.<kind>` with `"contract": "ruby-notes/v1"`. Its records
  are `notes_<kind>` and get every notes rule above. A note without a folder counts as work. OneNote is refused with
  the reason (docs/NOTES.md).

## Setup: Telegram (only for live mode)

1. Ruby's profile `.env` holds `TELEGRAM_BOT_TOKEN`, `TELEGRAM_HOME_CHANNEL` and `TELEGRAM_ALLOWED_USERS`. The token
   is never printed or logged; rubyctl never copies credentials.
2. If the home chat is a group, make Ruby's bot a group administrator (Telegram only delivers `message_reaction`
   updates to admin bots). `rubyctl.py status` / `verify` check this read-only and print a WARNING, never a failure.
3. In a group home chat only a reply from an allowed user to the exact message that carried Ruby's question counts.
4. Some replies are handled by Ruby's code, not by the model (`ruby_feedback`, `pre_gateway_dispatch`). From the
   allowed user in the home chat: `stop`, `stop today`, `pause Nh` and `resume`; and, as a reply to one exact Ruby
   message, `go` / `do it`, the check-in and plan words (`done`, `+30`, `later`, `skip`, `tomorrow`, and short
   answers such as `finished`) and follow-up choices. Ruby applies them, skips that chat turn and sends one fixed
   confirmation. A one-word check-in answer (`done`, `+30`, `later`, `skip`, or `tomorrow` on an accepted plan) is applied without a confirmation and
   still reaches the chat. Some replies are recorded and still reach the chat: `undo` to a message that carries an executed
   action queues an undo, `on it` or `done` to an offer marks it handled, and `too much` labels that text
   `not_useful`. Everything else reaches Ruby's chat as usual. See `plugins/ruby_feedback/__init__.py`.

## Tests

Offline, synthetic fixtures only. Run the suites from the `core/` directory under Hermes' own Python, in a
disposable environment (`HOME`, `TMPDIR`, `HERMES_HOME` and the other Hermes state directories inside a new
directory, `HERMES_AGENT_DIR` pointing at the Hermes checkout). The exact command is in
[../CONTRIBUTING.md](../CONTRIBUTING.md#running-the-tests). Don't run `pytest` straight from your normal shell, where
`HOME` and `HERMES_HOME` point at your real Hermes. The tests never contact a model, chat or network service.

The Ruby Controls backend suite takes this `core/` directory as its Ruby candidate; see
[../controls/README.md](../controls/README.md#tests).

## License

Ruby's first-party code and documentation in this directory are released under the MIT License. See
[LICENSE](LICENSE), a byte copy of the repository's root `LICENSE`.

Two paths were copied from separate projects. They keep their upstream licensing, and the MIT statement above does
not relicense them. Their upstream rights holder and licence are not yet confirmed (see
[../DEPENDENCIES.md](../DEPENDENCIES.md)):

- `ruby/imsgcore/`: shared byte-identically with a separate `ruby_imsg` iMessage platform plugin (pinned by
  `ruby/imsgcore/SHA256SUMS`).
- `tests/fixtures/calendar_executor/protocol.py`: a test-only copy of a separate calendar executor's request
  validator. It is not shipped or imported at runtime.

Hermes Agent and the packages Ruby uses from the host environment (PyYAML, psutil, pytest for the tests) are separate
works under their own licences. They are not distributed with Ruby.
