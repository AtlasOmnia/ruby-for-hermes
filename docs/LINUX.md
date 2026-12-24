# Linux and Hermes Docker container setup

Ruby for Hermes runs on Linux (tested on Debian 13 inside the Hermes Docker container).

## Prerequisites

- **Hermes root home** (for example `/opt/data` in the container, where profiles live at `/opt/data/profiles/<name>/`, or `~/.hermes` on a standard host install).
  - `rubyctl.py` resolves the Linux root home in order: `$HERMES_ROOT_HOME` if set; else `$HERMES_HOME` when `<it>/profiles` exists; else `~/.hermes`.
- **Hermes venv Python** (so `rubyctl.py` can import Hermes' `cron.jobs` store API):

  ```bash
  export HERMES_PY=/opt/hermes/.venv/bin/python
  export HERMES_ROOT=/opt/data
  ```

- **Agent checkout fallback**: if `<root>/hermes-agent` does not exist (as in the container layout where the checkout is `/opt/hermes` and the venv is `/opt/hermes/.venv`), `rubyctl.py` checks `$HERMES_AGENT_DIR` and then falls back to the running interpreter's `sys.prefix` parent or `cron` package location.
- **Gmail, Google Calendar and TickTick**: Ruby's readers find the same Hermes by themselves, including the container layout. If yours is somewhere unusual, set `HERMES_AGENT_DIR` to its folder in the environment that runs Ruby's jobs. This hasn't been tested in a real container.
- **Conversation scan and look-up questions**: both look for Hermes profiles in `~/.hermes`. In the container, set `hermes_root` in `scan.json` and `asks.json` to `/opt/data`. If `collectors.json` has a strict `firewall` block, also declare each `scan:<profile>` store there as `production`, or it is refused.
- **YAML availability**: `rubyctl.py` and Ruby's YAML readers try PyYAML (`import yaml`) first and fall back to `ruamel.yaml` (`YAML(typ="safe")`) when PyYAML is absent from the venv. Verify one of them is importable:

  ```bash
  "$HERMES_PY" -c "import sqlite3, zoneinfo; zoneinfo.ZoneInfo('America/New_York')"
  "$HERMES_PY" -c "import yaml" 2>/dev/null || "$HERMES_PY" -c "from ruamel.yaml import YAML; print('ruamel.yaml ok')"
  ```

  If PyYAML is installed in a user site-packages directory outside the venv (for example `/opt/data/home/.local/lib/python3.14/site-packages`), you can also pass `PYTHONPATH` when running tools that need it (such as `pytest`).

## Install and verify

Create a `ruby` profile if one does not exist yet, then dry-run and install:

```bash
git clone <repo-url> ruby-for-hermes
cd ruby-for-hermes

hermes profile create ruby   # if not already created
"$HERMES_PY" core/rubyctl.py install --dry-run --hermes-home "$HERMES_ROOT"
"$HERMES_PY" core/rubyctl.py install --hermes-home "$HERMES_ROOT"
```

> **Note on plugin enablement:** On the first run in a container, `hermes plugins enable ruby_feedback` may hit the initial 120s timeout due to uid-drop shim cold start. `rubyctl.py` catches `subprocess.TimeoutExpired` and automatically retries once with a 300s timeout.

Check status and verify the install (expects shadow mode and 3 paused cron jobs):

```bash
"$HERMES_PY" core/rubyctl.py status --hermes-home "$HERMES_ROOT"
"$HERMES_PY" core/rubyctl.py verify --hermes-home "$HERMES_ROOT"
```

## Manual tick, hold/unhold, and uninstall

Run one manual tick in shadow mode, then test `hold` / `unhold`:

```bash
HERMES_HOME="$HERMES_ROOT/profiles/ruby" "$HERMES_PY" "$HERMES_ROOT/profiles/ruby/scripts/ruby_tick.py"

"$HERMES_PY" core/rubyctl.py hold --hermes-home "$HERMES_ROOT"
"$HERMES_PY" core/rubyctl.py unhold --hermes-home "$HERMES_ROOT"
```

To remove Ruby from the profile (disables the plugin, removes Ruby's cron jobs and manifest-tracked files, and archives state):

```bash
"$HERMES_PY" core/rubyctl.py uninstall --hermes-home "$HERMES_ROOT"
```

## Running the offline test suite

```bash
cd core
umask 022
RUBY_NO_NETWORK=1 PYTHONPATH=/opt/data/home/.local/lib/python3.14/site-packages \
  "$HERMES_PY" -m pytest -q
```

- Keep `umask 022` (or stricter): Mission storage refuses group-writable folders, so a umask such as `002` makes
  many `tests/missions` tests fail.
- `tests/test_hosted_read.py` checks that a hosted read starts no process, including while Hermes is imported. A
  Hermes **git checkout** runs `git` once to work out its own version. The tests let it do that first, so they pass
  with a git checkout and with a copy without its `.git` folder.
- The tests of the confined reader (`tests/test_sqlite_observer_linux.py` and others) skip where the requirements under
  [Conversation scan and live stores](#conversation-scan-and-live-stores) are not met.

## What does not work on Linux

- **Apple-only collectors & channels**:
  - **iMessage (`imsgcore`)**: the real `imsg` tool is macOS-only. Ruby spawns whatever `imsg_bin` the binding names, so reconciliation is unaffected by the host OS — it is a no-op when no iMessage binding exists. Use Telegram for delivery.
  - **Apple Notes (`notes_apple`)**: relies on JXA (`osascript -l JavaScript`). On non-`darwin` it collects nothing and reports coverage error `unsupported_platform`. Use Obsidian (`notes_obsidian`) instead.
  - **Calendar / Reminders helper app (`almanac`)**: the native `Almanac.app` bridge uses `/usr/bin/open` on macOS. On non-`darwin` (unless `almanac.json_dir` is configured for local JSON fixtures) it collects nothing and reports `unsupported_platform`. Remove `reminders` and `travel` from `collectors.json`, and `calendar` too unless it uses Google. A calendar that can't be read, or `travel` next to Google Calendar, stops every check.
- **Clock**: `America/New_York` is the default. On `main`, [choose a time zone and reschedule existing jobs](USER-GUIDE.md#change-rubys-time-zone). Use the Linux interpreter `"$HERMES_PY"` above and append `--hermes-home "$HERMES_ROOT"` to each `rubyctl.py` command.
- **Local model only**: the default llama.cpp client accepts loopback URLs (`127.0.0.1`, `::1`, `localhost`) and private IP literals that you list in `allowed_hosts`, never a DNS name or a public address. The opt-in [`openai-local` client](LOCAL-INFERENCE.md) accepts `http://127.0.0.1:<port>` only.

Everything that isn't Apple-only can be set up on Linux, including Todoist, Obsidian notes (`notes_obsidian`), a bills file, weather, Telegram and a local model. We did not test live delivery or mail access on Linux. The Apple Mail index requires a Mac. See [connector notes](CONNECTORS.md).

## Conversation scan and live stores

Hermes keeps its session stores in SQLite WAL mode. Ruby reads such a store only in a separate process that the kernel
stops from writing files and using the network ([design](../core/SQLITE-OBSERVER.md#linux)). On Linux this needs:

- Linux 6.2 or newer with **Landlock** enabled (ABI 3 or newer) and seccomp. No root and no extra package. In a
  container, the host's kernel counts, and the container's seccomp profile must allow the Landlock calls (Docker's
  current default does).
- x86_64 or aarch64.
- CPython 3.11, 3.12, 3.13 or 3.14 as the interpreter that runs Ruby. Other versions are refused.

What was tested, with synthetic stores:

- aarch64, Linux 7.2: Docker's `python` images 3.11.18, 3.12.16, 3.13.18 and 3.14.11.
- x86_64, Linux 6.6 (Ubuntu 24.04 in WSL2, Landlock ABI 3): Ubuntu's Python 3.12.3, and a standalone 3.11.15 build
  installed by `uv`.
- Not tested: a standalone 3.14 build on Linux, such as the one in the Hermes container, Python 3.13 or 3.14 on x86_64,
  and a real Hermes store.
- Reported working by a user ([issue #21](https://github.com/AtlasOmnia/ruby-for-hermes/issues/21)), not tested here:
  the Hermes container (Debian 13, Python 3.14.9, SQLite 3.53.1) on x86_64, Linux 7.0, Landlock ABI 8, reading a live
  Hermes store.

Check the kernel and the interpreter (prints the Landlock ABI, or `-1` when it is missing):

```bash
"$HERMES_PY" -c "import ctypes, sys; print(sys.version.split()[0], 'Landlock ABI', ctypes.CDLL(None).syscall(444, None, 0, 1))"
```

Without these, Ruby refuses the store and reads no conversations; everything else works. A missing or too old Landlock is
`observer_confinement_unavailable`, an interpreter outside the list is `observer_unavailable`, and the scan reports
`db_error`.

What the scan reports for a store it could not read (the `error` of that store in the scan's record):

| Code | What it means | What to do |
| --- | --- | --- |
| `missing` | There is no `state.db` for that profile. | Nothing, unless the profile should exist. |
| `wal_idle` | Nothing has the store open: its Hermes gateway or app is not running, so the `-shm` file SQLite needs is not there. Ruby never creates it. Same on every platform. | Start that profile's Hermes again; the next scan reads it. |
| `read_timeout` | The read ran past the reader's limits: five seconds, three CPU seconds and twenty million SQLite steps for each read of a store, three times that for the first read. Nothing was read or changed. | Usually a very large store or a busy machine. The next scan tries again. If the first read keeps stopping here, please open an issue with the store's size. |
| `cut_off_skipped` | The store was read. One message's answer was cut off on every try of this scan, so it was skipped on the last try and nothing was saved from it. The scan shows as partial, unless something else in that scan failed too. | Raise `max_tokens` in `router.json` or turn the model's thinking off. |
| `schema_mismatch` | The store is not shaped like a Hermes session store. | Check the path in `scan.json`. |
| `db_error` | Any other refusal or read error, including the reader not being available (above) and a `-wal` file with content but no `-shm` (a copy, or a writer that crashed). | Check the requirements above. |

After the first read, each scan looks only at messages added since the last one, so later reads stay small on a large
store. A session with restricted content is still left out as a whole, even when the restricted message is older.

From your own messages, the scan reads only what you wrote, on every platform. It also reads the start of each assistant
reply. It leaves out what Hermes added to your message, and each kind
is counted per store in the scan's record and per day under `productivity.scan_skipped` in `metrics/daily.json`:

| Count | What was left out |
| --- | --- |
| `notice_skipped` | An automatic notice from Hermes (for example a background process report, or any message ending with Hermes' "INTERNAL NOTIFICATION" line), or a skill turn with nothing you typed. When you start a skill with a request (`/skill do this`) or Hermes loads a skill for a chat, only your request is read, never the skill's text. |
| `quote_only` | A reply that holds only the quoted message, with nothing of your own. |
| `repeated` | A copy Hermes left behind when it shortened a long chat. |
| `speaker_unclear` | In a group chat you opted into (`telegram_dm_only` / `discord_dm_only` set to false): a message with someone's name label (`[Name] ...`) at the start of a paragraph, or with the channel's recent messages in it. The store does not show whether a group chat is shared or one per person, so your own `[tag]` at the start of a paragraph in a group chat is left out too. |
| `over_limit_dropped` | Items past the first 20 of one message's answer. |
| `truncated_skipped` | A single message whose answer was still cut off at the model's length limit, skipped without saving anything from it (at most one per store per scan time). |

The Ideas engine uses the same reader to check a routine while Ruby's own store is in use. Where the reader is
unavailable it refuses the preview: retry when the store is idle, and never delete database sidecars. The Controls
dashboard can still show committed records via its private snapshot.

<a name="optional-missions"></a>

## Optional prep work

See the [offline preparation walkthrough](MISSIONS.md#before-you-start). Use the same `HERMES_PY` as below.
Ruby Controls requires a checkout you own, not writable by other users or groups. On hosts using umask `002`,
create a **new private clone** inside an owner-controlled directory with `umask 077` before cloning. Do not
recursively change an existing shared checkout. Keep the profile and the checkout on separate physical paths.
