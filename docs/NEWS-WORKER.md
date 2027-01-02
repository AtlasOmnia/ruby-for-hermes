# The Tech News worker

A Tech News [Space](SPACES.md) never fetches by itself. **Refresh** queues a request without a second confirmation. It permits a
fetch even with both daily updates and the morning brief off, but does not turn them on. A small worker does the fetching,
and it runs only if you start or schedule it. Ruby doesn't install a schedule for it.

The commands use the `spaces` helper from [Turn it on](SPACES.md#turn-it-on).

## Run it once

```bash
spaces news-run
```

One run:

- checks for a pending Refresh less than an hour old per Space; repeated clicks can replace a pending request;
- fetches the daily update for Spaces with daily updates or the morning brief on, once it is 07:00 in the Space's time zone;
- checks permission before each request and cancels waiting refreshes when it observes a HOLD. A request already sent cannot be recalled. A pause that starts and ends between checks may leave a refresh queued. A queued refresh cannot confirm a Space change.

An interrupted permission check can cancel waiting refreshes. If storage fails, fix the storage problem first.
If the installed worker already includes interrupted-check recovery, it cleans up on the next authorized check.
If an older installation cannot upgrade or uninstall, use [the recovery procedure below](#recover-an-interrupted-news-check).
Do not delete check files by hand.

It reads a [fixed list of public news feeds](SPACES.md#tech-news), and small pictures from the same publishers if Pillow
is installed. They see your internet address, as any website does, but not your topics, bookmarks or Spaces. The answer
has counters only:

| Counter | Meaning |
| --- | --- |
| `fetched`, `failed` | Updates that worked or didn't. The Space shows the reason, and automatic updates try again later |
| `discarded`, `cancelled` | Work dropped because the Space, its settings or your access changed, or because of a HOLD |
| `briefs`, `briefs_failed` | Morning briefs kept, or not kept |
| `briefs_unconfigured` | Briefs that were due in a run without `--inbox` |

Exit code 0 means the run finished, even if a feed failed. 1 is a refusal with a code, and 2 is a mistyped command.

## Recover an interrupted news check

Use this only for a known interrupted check on an otherwise verified Ruby workspace. An older installed worker
may leave a private staging file behind or refuse a partial `.hold-check`. Running a throwaway profile cannot fix it.
If provenance is uncertain, stay stopped and follow [Recovery](RECOVERY.md). Never delete or rename unknown files.

1. Stop the dashboard, gateway, schedulers and all other consumers. Keep them stopped. Fix storage capacity and
   take a consistent private backup. Keep an **indefinite HOLD** in effect; a timed pause is not enough.
2. Use the verified Beta 16 source containing interrupted-check recovery, from the directory containing `core/`.
   Set `HERMES_PY` to the absolute path of the compatible Hermes Python interpreter and `ROOT` to the absolute
   physical Hermes home containing the **existing** `profiles/ruby` directory, not the profile itself.
   Verify the paths and profile before continuing. Run one command at a time; stop on any failure.

   ```bash
   RUBY_HOME="${ROOT:?}/profiles/ruby"
   "${HERMES_PY:?}" -B core/rubyctl.py status --hermes-home "$ROOT"
   ```

3. Confirm `hold: ON`. That line alone only means a file exists. Confirm that the operator issued
   `rubyctl.py hold` for this profile and that `$RUBY_HOME/workspace/HOLD` still contains its single
   timestamp, not a timed pause record. If you cannot verify the indefinite stop, do not run the worker.
   Use the **fixed checkout**, not the old `spaces` helper:

   ```bash
   HERMES_HOME="$RUBY_HOME" "$HERMES_PY" -ISB core/ruby_spaces.py news-run
   ```

   The held check cancels waiting refreshes. A partial published marker also causes conservative cancellation.
   Require success (`ok: true`), zero fetches, failures and briefs, and no leftover `.hold-check` or `.hold-<16 hex digits>`
   files in `$RUBY_HOME/workspace/spaces/news/` (include hidden files when checking). On any doubt,
   leave the installation stopped. Do not edit the files or relax permissions.
4. Check HOLD again and run the dry run for the intended action only:

   ```bash
   "$HERMES_PY" -B core/rubyctl.py status --hermes-home "$ROOT"
   "$HERMES_PY" -B core/rubyctl.py upgrade --hermes-home "$ROOT" --dry-run
   # For removal, replace the preceding upgrade command with:
   # "$HERMES_PY" -B core/rubyctl.py uninstall --hermes-home "$ROOT" --dry-run
   ```

   Only after a clean dry run should you retry that operation. Leave HOLD on through verification. Request a
   new Refresh only after an intentional return to service, never as part of an uninstall.

## The morning brief

The brief is up to five headlines from that morning. It needs two choices: the brief turned on in the Space, and a
worker that runs with `--inbox`:

```bash
spaces news-run --inbox
```

**The brief is not sent to your phone or chat.** It is kept on this computer, one per Space, until the next one
replaces it. Read it with the Space's ID from `spaces list`:

```bash
spaces news-run read --id SPACE_ID
```

`"brief": null` means none is available. A brief is made between 07:00 and noon in the Space's time zone, once a day,
and only from headlines fetched since 07:00. The brief also requests a 07:00 refresh when daily updates are off. It stays in the Space, not in chat.

- **Where it is:** `workspace/spaces/briefs/` in the `ruby` profile, readable only by your account on the computer. It is
  not encrypted.
- **Who can read it:** whoever can open the Space. Turning Spaces off or changing the approved browser account hides
  the kept brief for good. HOLD hides it until you lift the HOLD.
- **Turning the brief off** stops new ones. The last one stays readable.

### Why it isn't a message

Ruby can already message a private chat, but that path isn't safe to reuse here yet:

- The brief choice in a Space names no chat, and nothing ties the account approved for Spaces to the person in Ruby's
  chat.
- Ruby's daily message limit and quiet hours have no place for news. A 07:00 brief would fall in the default quiet
  hours or use up a message meant for something urgent.

## Schedule it

Nothing installs or starts a schedule for you, and updating Ruby doesn't either. Stop the schedule before you update Ruby
or go back to an earlier version, and start it again when everything works.

Run it every five minutes, so a Refresh doesn't wait long. Runs with nothing due make no network request, and two runs
at once don't fetch or keep anything twice. Replace `YOU` with your account name. The profile path must not contain
symbolic links.

### macOS

Save this as `~/Library/LaunchAgents/local.ruby.news.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.ruby.news</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/YOU/.hermes/hermes-agent/venv/bin/python</string>
    <string>/Users/YOU/.hermes/profiles/ruby/scripts/ruby_spaces.py</string>
    <string>news-run</string>
    <string>--inbox</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>HERMES_HOME</key><string>/Users/YOU/.hermes/profiles/ruby</string>
  </dict>
  <key>StartInterval</key><integer>300</integer>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.ruby.news.plist    # start
launchctl print gui/$(id -u)/local.ruby.news                                     # last exit code
launchctl bootout gui/$(id -u)/local.ruby.news                                   # stop
```

It runs while you are logged in. After sleep, it runs once on waking.

### Linux

Spaces hasn't been checked on Linux yet, so treat this as a starting point.

Add one line with `crontab -e`:

```text
*/5 * * * * HERMES_HOME=/home/YOU/.hermes/profiles/ruby /home/YOU/.hermes/hermes-agent/venv/bin/python /home/YOU/.hermes/profiles/ruby/scripts/ruby_spaces.py news-run --inbox >/dev/null
```

Leave out `--inbox` in either example if you don't want briefs. Remove the schedule to stop future scheduled runs.
To stop automatic updates for one Space, turn off its daily updates and brief. Turning those two options off alone does not cancel
a queued manual Refresh. Until it expires (up to an hour after the press), a worker can still contact publishers for feeds and pictures.

## What was checked

Automated tests take both examples from this page, put in a throwaway profile and run the exact command with
invented headlines and no network. Not checked: `launchd` or `cron` starting it, a real feed, and Windows.
