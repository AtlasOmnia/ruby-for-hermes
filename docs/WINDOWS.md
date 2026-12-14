# Windows: offline smoke test

Ruby is a macOS beta. **Windows is not supported.** This page shows how to run one offline smoke test on native
Windows, and lists the Windows gaps known so far. Passing the smoke test does not mean Ruby works on Windows. It
means only that the code paths listed under [What the smoke test covers](#what-the-smoke-test-covers) ran there
with invented data.

At the time of writing, the smoke test is expected to stop with `SMOKE BLOCKED` on Windows, because Ruby's core
imports `fcntl`, a module that exists only on Unix (see [Known Windows gaps](#known-windows-gaps)).

## What you need

- A Windows checkout of this repository (the directory that contains `core\` and `demo\`).
- CPython 3.11 or newer. The commands below use the Python launcher's `py -3.14`; with no launcher, use the full
  path to `python.exe` instead.
- The `tzdata` package in that Python. Windows has no system time-zone database, and Ruby's clock is fixed to
  `America/New_York`. Check it with:

  ```
  py -3.14 -c "import zoneinfo; print(zoneinfo.ZoneInfo('America/New_York'))"
  ```

  It prints `America/New_York`. A `ZoneInfoNotFoundError` means `tzdata` is missing.
- Nothing else. The smoke test uses only the standard library and Ruby's own code. It reports whether PyYAML and
  pytest are importable, but it does not need them.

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

Every `BLOCKER` line names the missing piece and the Ruby file and line that needs it, for example:

```
BLOCKER ruby.controls: ModuleNotFoundError: No module named 'fcntl' at core/ruby/controls.py:32 (import fcntl)
```

The same results, with every check, are written to `smoke-report.json` in the work directory (UTF-8).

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
   - b. *pilot mode, WORK-lane task:* the tick reports `send_refused:held_work_imessage_only`, and nothing reaches
     the transport (Ruby sends WORK-lane text by iMessage only, never by Telegram);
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
the dream cycle, collectors, the session scanner, and Ruby's own test suite. It is one smoke test, not a port.

## Ruby's own tests on Windows

The test suite is documented in [`core/README.md`](../core/README.md#tests). It needs pytest. In PowerShell, with a
disposable home:

```
$t = Join-Path $env:TEMP ("ruby-tests-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path "$t\home", "$t\hermes", "$t\tmp" | Out-Null
$env:RUBY_NO_NETWORK = "1"; $env:USERPROFILE = "$t\home"; $env:HOME = "$t\home"
$env:HERMES_HOME = "$t\hermes"; $env:TEMP = "$t\tmp"; $env:TMP = "$t\tmp"
cd core
py -3.14 -m pytest -q
```

Run this in a new PowerShell window and close the window afterwards, because the variables stay set for that
session. Then delete `$t`. Until the gaps below are fixed, expect many tests to fail on Windows, starting with
`ModuleNotFoundError: No module named 'fcntl'`.

## Known Windows gaps

Each gap below was found in one of three ways, as marked: **seen on Windows**; **reproduced on a Mac** with
Unix-only modules and `os` / `signal` names hidden from Python (an approximation of Windows, not proof); or **found
by reading the code**. None of these are fixed here.

1. **`fcntl` import.** `core/ruby/controls.py:32` and `core/ruby/ideas.py:29` import `fcntl` for file locking.
   `ruby.tick`, `ruby.rhythm` and the sample briefing all import `ruby.controls`. *Seen on Windows (the briefing
   demo); reproduced on a Mac.*
2. **`os.O_NOFOLLOW` / `os.O_DIRECTORY` used unconditionally** in the same two files (`controls.py` lines 365, 394
   and 422; `ideas.py` lines 210, 229, 243, 388, 438, 602 and 1231). Windows' Python has neither name. With `fcntl`
   stubbed out, the next failure in the Mac approximation is `AttributeError` at `controls.py:422`, in the lock that
   every tick takes (`controls.begin_tick`). *Reproduced on a Mac.* Other modules already use the
   `getattr(os, "O_NOFOLLOW", 0)` form.
3. **Symlink refusal and locking are lost by a simple fallback.** Where Ruby already uses
   `getattr(os, "O_NOFOLLOW", 0)` (`core/ruby/intake.py`, `core/ruby/hands/executor.py`, `core/ruby/hands/queue.py`,
   `core/ruby/hands/authority.py`), the flag is 0 on Windows, so a symbolic link is opened instead of refused. In the
   Mac approximation (flag set to 0, `fcntl.flock` replaced by a no-op), the full test suite had 9 failures. Judging
   by their names and assertions, they cover three properties:
   - symlink refusal: `test_hands_config_env_and_database_files_reject_symlinks`,
     `test_rejects_work_oversize_missing_expiry_and_symlink`, `test_symlinked_controls_dir_or_file_refused`,
     `test_cron_link_never_opened_even_by_activity_reader`,
     `test_a_link_swapped_in_after_the_lstat_fence_is_still_refused`;
   - lock exclusion: `test_concurrent_saves_one_winner`, `test_concurrent_boost_saves_one_winner`,
     `test_removal_uses_real_hermes_flock`;
   - the dream timeout's `signal.SIGKILL` (gap 5).

   A Windows fix that only makes the imports succeed would lose the first two properties. *Reproduced on a Mac
   (approximation).*
4. **Controls goals bridge** (`core/ruby_controls_goals.py`): `dir_fd=` opens and stats (lines 249, 276, 285, 289,
   792 and 794), unconditional `os.O_DIRECTORY` / `os.O_NOFOLLOW` / `os.O_NONBLOCK` (lines 216, 285, 289, 792 and
   794), and a private-directory check that calls `os.geteuid()` and requires `st_mode & 0o077 == 0` (line 316).
   Windows has no `os.geteuid`, `dir_fd` is not supported there, and Windows permission bits do not mean the same
   thing. *Found by reading the code.*
5. **Dream cycle stage timeout** (`core/ruby/dream.py`, lines 1033–1042): `start_new_session=True`, `os.killpg` and
   `signal.SIGKILL`. Windows has no `os.killpg` and no `signal.SIGKILL`, so a stage that times out would raise
   `AttributeError` instead of being stopped. *Found by reading the code; the `signal.SIGKILL` failure was
   reproduced on a Mac (`test_external_stages_isolated_and_record_exit_code_and_duration_only`).*
6. **File permissions are not private on Windows.** `chmod(0o600)` / `chmod(0o700)` (for example
   `core/ruby/hands/queue.py:42`, `core/ruby/hands/log.py:77` and the `0o600` modes in `os.open` calls) only set
   or clear the read-only flag on Windows. Files that Ruby treats as private get the folder's normal access rules.
   *Found by reading the code.*
7. **macOS-only features.** The Apple Notes collector (`osascript`), the almanac launcher (`/usr/bin/open`), the
   SQLite observer (`/usr/bin/sandbox-exec`; it checks for `darwin`), and the iMessage channel (`ruby/imsgcore`)
   have no Windows counterpart. *Found by reading the code.*
8. **Hard links.** `core/ruby/hands/authority.py` (lines 193 and 345) and `core/ruby/hands/queue.py:94` use
   `os.link`. NTFS supports hard links, but FAT/exFAT volumes do not. *Found by reading the code; not tested.*
9. **Not examined yet:** `rubyctl.py` / `handsctl.py` installation and the Hermes cron integration on Windows, the
   Controls desktop plugin, and file-sharing errors on Windows (a file that another process holds open cannot be
   renamed or deleted).

The fixed `America/New_York` clock applies on Windows too (see [`core/README.md`](../core/README.md)). It needs
`tzdata`, as described above.
