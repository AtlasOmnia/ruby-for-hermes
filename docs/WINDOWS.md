# Native Windows practice preview

Focused tests ran on Windows 11 with Python 3.14.2. The tests below cover Beta 16, not Beta 16.1. We have not tested installing, verifying or uninstalling Beta 16.1 on Windows with either a standard or an administrator account.

Start with the [three-command demo](../README.md#try-ruby-on-windows-11). The demo does not install Ruby.

## What you need

- A Windows checkout of this repository (the directory that contains `core\` and `demo\`).
- CPython 3.11 or newer. The commands below use the Python launcher's `py -3.14`; with no launcher, use the full
  path to `python.exe` instead.
- The `tzdata` package in that Python. Windows has no system time-zone database, and Ruby defaults to
  `America/New_York`. On `main`, [other time zones](USER-GUIDE.md#change-rubys-time-zone) are selectable in Ruby Controls. Changing zones has not been tested on Windows; the smoke test checks the default. Check it with:

  ```
  py -3.14 -c "import zoneinfo; print(zoneinfo.ZoneInfo('America/New_York'))"
  ```

  It prints `America/New_York`. A `ZoneInfoNotFoundError` means `tzdata` is missing.
- Nothing else. The smoke test uses only the standard library and Ruby's own code. It reports whether PyYAML and
  pytest are importable, but it does not need them. The README's `.ruby-demo` virtual environment sits inside the
  checkout and is ignored by git; delete the folder when you no longer need it.

The smoke test drops every `PYTHON*` variable from the environment of the Python processes it starts (`PYTHONPATH`
too). `tzdata` must therefore be installed in that interpreter's own `site-packages` or in its default per-user
`site-packages`.

## Run it

PowerShell, from the repository root:

```
py -3.14 demo\windows_smoke.py
$LASTEXITCODE
```

To keep the work directory for inspection, give a new directory yourself:

```
$w = Join-Path $env:TEMP ("ruby-winsmoke-" + [guid]::NewGuid().ToString("N"))
py -3.14 demo\windows_smoke.py --workdir $w --keep
$LASTEXITCODE
Get-Content (Join-Path $w "smoke-report.json") -Encoding UTF8
Remove-Item -Recurse -Force $w
```

`--workdir` must be a new or empty directory. Otherwise the smoke test prints `REFUSED` and exits 2. Without
`--workdir` it creates a `ruby-winsmoke-*` folder under the system temp directory (`%TEMP%`) and deletes that folder
after a passing run. `--keep` keeps it. A failing or blocked run always keeps its work directory.

The last line of the output is the result:

| Last line | Exit code | Meaning |
|---|---|---|
| `SMOKE OK` | 0 | every check passed |
| `SMOKE FAILED (...)` | 1 | a check failed, a step crashed, or the guard refused an operation |
| `REFUSED: ...` or a usage message | 2 | a non-empty `--workdir`, no Ruby core next to `demo\`, or bad arguments |
| `SMOKE BLOCKED (...)` | 3 | Ruby code needs a module (for example `fcntl`) or an `os` / `signal` feature (for example `os.O_NOFOLLOW`) that this Python does not provide |

## Practice setup with Hermes (optional)

**These setup steps are unverified for Beta 16.** Use a disposable Hermes environment without accounts or active jobs. These commands assume the standard Windows layout and a fresh `ruby` profile. Do not reuse an existing Ruby installation. Use the release ZIP or check out with LF endings so contract checksums match.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'hermes'
$python = Join-Path $root 'hermes-agent\venv\Scripts\python.exe'
& $python -I -c "import ruamel.yaml, sqlite3, tzdata; print('Dependencies ready')"
```

If the path or dependencies are missing, stop here. The demo environment is not the Hermes interpreter. If the check succeeds, run each step separately from the repository root and stop on any error:

```powershell
hermes profile create ruby
& $python core\rubyctl.py install --dry-run
& $python core\rubyctl.py install
& $python core\rubyctl.py status
& $python core\rubyctl.py verify
```

Check for shadow (practice) mode and three paused jobs. Leave them paused. The installer can invoke Hermes plugin management, which may download dependencies. [Controls setup and offline checks](../controls/README.md#native-windows-backend-port-preview) are optional.

To remove this practice install, keep the jobs paused, close anything using its database and run `& $python core\rubyctl.py uninstall`. Do not delete the profile or its data as a troubleshooting step.

## Running the offline tests

Use a disposable Python 3.14 environment with pytest, PyYAML and tzdata available to isolated children (not only the user site). The synthetic iMessage tests also use the distlib launcher bundled with pip; no real iMessage account is involved. This is a test dependency, not a requirement for the demo.

Keep Hands control and queue folders on a private local drive, outside synced folders. Windows reparse points (including some cloud placeholders) can cause Ruby to refuse the folder.

Use a private, local test directory outside your real Hermes profile. Redirect HOME, USERPROFILE, LOCALAPPDATA, APPDATA, TEMP, TMP and the Hermes paths. Do not put the live Hermes CLI on PATH. A missing host checkout limits scheduler coverage. The Windows Controls backend tests do not verify the desktop UI.

Windows does not implement the macOS SQLite sandbox. WAL sources that require it remain unavailable; the Windows tests check refusal without modifying those sources. Legacy POSIX rollback tests do not establish Windows rollback support. Protect the workspace with a private parent directory: the broad-group permission checks in the tests do not certify every named account's permissions.

## What was tested

For Beta 16, the offline demo and focused tests ran in an administrator session. The tests covered the Controls
backend, selected Spaces behavior, news recovery and retrying a failed brief. Of 1,230 tests, 1,192 passed and
38 were skipped. This was not the full suite. Neither Ruby nor Controls was installed on Windows for this check.
These results do not establish support for Spaces on Windows.

Beta 3 was tested on Windows 11 with Python 3.14 in a disposable environment using fictional data. The core suite passed 5,451 tests (179 skipped), the setup and file-handling checks passed 115 (2 skipped), and the Windows Controls backend passed 53 (14 skipped). The offline smoke test passed. These suites overlap. Tests requiring a separate Hermes checkout or platform-specific facilities were not all available. The real plugin-management CLI was excluded.

This is not a verified live installation. Windows desktop rendering, real messages, background scheduling and real accounts have not been validated. Apple integrations require a Mac. Work reminders are held without iMessage, not redirected to Telegram.

Platform limits on Windows, from the code: the SQLite observer that guards reads of other programs' databases runs on macOS and Linux only, so Ruby refuses every WAL-mode source store on Windows (Hermes session stores for the session scan, and Apple Mail's index) instead of reading it. Calendar, Reminders and Apple Maps travel times need the separate macOS Almanac app; leave those sections out of `collectors.json` (see [core/README.md](../core/README.md)).

TickTick needs Hermes 1.0.0 or later, and was tested on Windows only with a pretend TickTick server. Gmail, Google Calendar and Todoist through Hermes load in a scheduled check. None of these has been tested with a real account on Windows.

## What the smoke test covers

It runs three steps, each in a separate child process of the same Python:

1. **Preflight.** Checks the Python version, the `America/New_York` zone (expected offset −5 h on 2026-11-23) and
   `sqlite3`, then imports the Ruby modules the next two steps use. A failed import is a `BLOCKER`.
2. **Sample briefing.** Runs the unchanged [`demo/sample_briefing.py`](../demo/README.md) and compares its output,
   line by line, with [`demo/expected-output.txt`](../demo/expected-output.txt). The output is read as UTF-8
   bytes, and line endings are normalized, so the code page of the console does not matter.
3. **Telegram routing.** Runs Ruby's real tick, sender and `ruby_feedback` gateway hook with invented records, an
   invented bot token and chat id, and a capture-only Telegram transport. The capture transport records what Ruby
   hands it, answers the way the Bot API would, and opens no connection. Four scenarios:
   - a. *pilot (live) mode, personal task:* the tick reports `sent`, and exactly one `sendMessage` for the
     invented home chat reaches the capture transport;
   - b. *pilot mode, WORK-lane task:* the tick reports `all_work_excluded` and does not ask the model. A WORK
     offer given straight to the sender is refused with `refused:held_work_imessage_only`. Nothing reaches the
     transport (Ruby sends WORK-lane text by iMessage only, never by Telegram);
   - c. *practice (shadow) mode, personal task:* the tick reports `shadow_prepared`, the offer is stored as a shadow
     offer, and nothing reaches the transport;
   - d. *inbound messages, through the gateway hook:* a stranger's `stop` from another chat and a plain message are
     passed through unchanged; a `too much` reply from the allowed user labels Ruby's message from scenario a
     `not_useful`; the allowed user's `stop` is handled in code (HOLD, plus one fixed confirmation that the capture
     transport records); a tick after that HOLD hands nothing to the transport.

The model is scripted, at the same seam as in the sample briefing. No real model, account, device or chat is used.

### Isolation

- Each child process gets `HOME`, `USERPROFILE`, `HERMES_HOME`, `TEMP`, `TMP` and `TMPDIR` inside the work
  directory, and `RUBY_NO_NETWORK=1`. `RUBY_*`, `HERMES_*`, `TELEGRAM_*`, `PYTHON*` and proxy variables from your
  shell are not passed on (`NO_PROXY` is set to `*`). `APPDATA` is kept, so Python can find packages in the
  per-user `site-packages`.
- A Python audit hook in each child process refuses, by raising an error, all of the following: socket creation,
  connects, binds, DNS lookups, `urllib` requests, starting any other program (`subprocess`, `os.system`, exec,
  spawn, `os.startfile`), and any file write, SQLite database, rename, delete, mkdir, chmod or link outside the work
  directory. The Telegram step is limited further, to its own `telegram\` subfolder. Any refusal fails the run, and
  `smoke-report.json` lists it. Reads are not restricted.
- The audit hook sees what Python code does. It does not see what native code does on its own, such as SQLite's
  journal files next to a database that the hook already allowed.

### What it does not cover

Installing Ruby (`rubyctl.py`), Hermes itself, cron jobs, real Telegram or iMessage delivery, the Controls plugin,
the dream cycle, collectors, the session scanner, and Ruby's own test suite. These checks are separate from the installer and backend tests.
<a name="optional-missions"></a>

## Optional prep work

See [prep work in PowerShell](MISSIONS.md#before-you-start). Use a fresh clone on local NTFS, outside the
profile. The checkout must belong to you and not allow other users to write. Keep the repository's LF endings:
Git applies `.gitattributes` on fresh checkouts. If a previous copy has CRLF, use a new clean checkout of the
matching version rather than editing the trust manifest. Make sure `tzdata` is available in the interpreter's
**environment**, not just the user site: isolated scripts ignore the user site. Use a real interactive terminal.
