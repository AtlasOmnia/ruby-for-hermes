# Optional Ruby calendar writer

`ruby-calendar` comes with Ruby. It is a separate, optional no-agent profile, not part of `ruby-hands`,
and holds no task-manager token. It adds fixed-title focus blocks to a separate Google calendar that this
profile created. Installing or upgrading Ruby never turns it on. **Tests used a stand-in for Google,
not a real Google account.** Real sign-in, Google writes and real chat-to-Google delivery have not been tested.

Existing private queue executors are not replaced. Stop the old consumer before choosing this one;
never run two consumers on the same queue. Existing Todoist-format v1 requests keep their exact shape.
Other task-list references use the additive v2 format, which an older executor refuses instead of guessing.
Apple Calendar writes are not implemented.

## Google access, separately allowed

Connecting a calendar reader does not grant write access. The writer reuses Hermes' Google Workspace
sign-in and client with only `https://www.googleapis.com/auth/calendar.app.created` requested.
**This scope lets Ruby make her own calendars and change events only on those. It is not a grant for
other calendars.** It is not a Google-side restriction to one calendar: Ruby additionally requires this
profile's creation record, the calendar's marker, its own block journal and each live event's marker.
There is no fallback to broad Calendar or Workspace scopes. A token with any other scope is refused.
Do not copy a token from another profile; use a separate OAuth client if you need client-level separation too.

Google sign-in, client secrets, authorization URLs and returned codes stay in your local terminal and browser,
never in Ruby Controls or chat. Hermes owns dependencies, refresh and credential storage in `ruby-calendar`.
The Google dependencies must already be available in the Hermes Python environment. A missing or mismatched
interpreter/dependency environment is refused rather than silently installing packages or widening access.

## Ruby Controls

Open **Setup → Ruby calendar**:

1. **Install optional calendar profile → Confirm calendar change.** The poll job starts off, with no agent
   and no toolsets. No service, gateway or launchd job is started.
2. Set `GOOGLE_CLIENT_SECRET` in a terminal to your Google desktop-client JSON path. Run the exact command
   shown by Controls. Then use the terminal sign-in steps below. Check that Google asks only for app-created
   calendar access. If it asks for more, stop. Press **Check Google sign-in**, review, and confirm to check the result.
3. Set the calendar time zone, **Make Ruby calendar**, review the access disclosure, and confirm. Ruby makes
   a separate calendar named **Ruby** and reads it back.
4. **List Ruby calendars by name**, then **Choose Ruby**, review and confirm. Only this profile's verified,
   app-created calendar is offered. A renamed one is listed under its current name. No calendar ID is needed.
   The approval identity comes from Ruby's existing private Telegram or iMessage reply binding, never the page.
5. **Turn poll job on**, review and confirm. This enables the existing Hermes scheduler's minute poll, not
   a new service. Polling retains the original 08:00–22:59 window in the Hermes scheduler's zone; the calendar time-zone
   field does not move that job's hours. Every new block still requires your exact authenticated `go` reply. Turn it off the same way.

The card also offers upgrade, complete block removal and uninstall. An older Ruby does not name this
contract addendum: newer Controls hides only this card and refuses its writes. Older Controls continues
working with newer Ruby and never installs or enables the calendar profile.

## Terminal setup

Run with Hermes' Python. These examples use a disposable Hermes home and an already configured test Ruby profile
with a private reply binding. They do not authorize touching a real profile.

Folder permissions: the Hermes home and its shared `profiles` and `state` folders belong to Hermes, which makes
`profiles` and `state` readable by others (0755). Ruby accepts that and never changes their mode; it only requires
that nobody else can change them and that they are real folders, not links. A shared folder that other users can
change (group- or world-writable) is refused, and Ruby Controls names it. The same check guards the relay's
**Allow approvals** (its entries in `ruby-hands` and here) and `rubyctl.py hands reminders on`; removing them always
works. If the relay's entry is removed here while the worker is in the middle of a Google call, its next write is
refused and Ruby takes back its own earlier writes of that request. The same happens when one of those shared folders
becomes changeable by others, or when your approval runs out, while a Google call runs: Ruby checks both before it uses
your approval and again before every write, and starts none in an approval's last five seconds. Everything Ruby makes for the calendar (the
`ruby-calendar` profile, its workspace and scripts, the journal, the `state/ruby-requests` queue and
`calendar-archive`) is created owner-only (folders 0700, files 0600) and must stay that way.

```sh
export HERMES_AGENT_DIR="/path/to/hermes-agent"
export TEST_HOME="/path/to/disposable-hermes-home"
"$HERMES_PY" core/rubyctl.py calendar --home "$TEST_HOME" install
"$HERMES_PY" core/rubyctl.py calendar --home "$TEST_HOME" verify
export GOOGLE_CLIENT_SECRET="/path/to/test-desktop-client.json"
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" oauth -- --client-secret "$GOOGLE_CLIENT_SECRET"
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" oauth -- --auth-url
# Complete browser authorization yourself; only app-created calendar access is allowed.
# Supply the returned redirect only in this local terminal, never chat or Controls.
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" oauth -- --auth-code "$OAUTH_REDIRECT"
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" check-google
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" create --zone UTC --allow-google-calendar-write
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" list
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" select 1 --zone UTC --allow-google-calendar-write
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" on
```

`rubyctl.py calendar` reaches the same commands as `calendarctl.py`. The home option goes before the
calendarctl subcommand. For a synthetic local-owner probe without a messaging setup, `select` also accepts
explicit `--chat-id` and `--user-id` reply-grant identities. These are not calendar IDs and do not themselves
create any grant. Never substitute invented probe identities for a real authenticated reply binding.

Selection does not enable day planning or change practice mode. It allows exact reply grants only; the
optional same-day automatic-move policy stays off. Calendar titles are fixed: **Ruby — focus block**, or
**WORK — focus block** for protected work. This worker never looks up task titles or shares task tokens.
Plans from Reminders, TickTick, Kanban and any other list meeting Ruby's minimum use the same private titles.
A protected-calendar privacy setting retains its existing preview-only refusal; it is not silently relaxed.

## Requests, readback and later answers

Nothing is added before `go`. Acceptance says **“I requested 1 block on your Ruby calendar. The changes are not
confirmed yet.”** (or the plural). A request is not a successful write. Create, move, completion and removal,
and 24-hour undo, all need a separate readback before the worker returns `executed` or `undone`.
Unknown writes are journalled, never blindly recreated. The next ordinary Ruby message carries a plain
calendar-result sentence when one is available; it does not create an extra message or bypass any sending gate.
A known no-send leaves that sentence for the next ordinary message. No title is included in the sentence.

Later explicit answers can request moves or removals. Automatic runs keep every existing grant, HOLD/STOP,
lane, taint, time, drift and rolling-budget restriction. Use `undo TOKEN` within its 24-hour window; undo still
refuses drift. `run` performs one manual poll without enabling a service.

## Remove every Ruby block, including old ones

In Controls, **Review removal of every Ruby block** re-reads the whole creation journal, past and future,
and shows the count. **Confirm calendar change** removes only the unchanged owned blocks. Edited or uncertain
blocks that are still provably Ruby's are listed by opaque block ID; **Review removing edited Ruby blocks too**
is a separate explicit choice with a fresh review and confirmation. Blocks whose ownership cannot be proved
are left alone and counted. Unreadable results are counted separately, never called removed.

In a terminal:

```sh
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" remove-all
# Review the count, changed-block list and revision printed above. Use those exact values:
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" remove-all \
  --confirm-remove-ruby-blocks --confirm-count "$COUNT" --revision "$REVISION"
# A second explicit choice includes the edited/uncertain-but-owned blocks in that review:
"$HERMES_PY" core/calendarctl.py --home "$TEST_HOME" remove-all --include-edited-ruby-blocks
# Review its fresh count/revision, then repeat that command with all three confirmation options.
```

This explicit owner command has no eight-block rolling cap and can read back as many batches as needed.
The automatic remove cap remains eight. Before each deletion Ruby re-reads ownership and the event revision,
uses Google's conditional delete, and verifies absence. Interrupted cleanup can be run again: it re-reads
unknown results and finishes, without blindly replaying a write. A changed review must be reviewed again.
It never removes unrelated events or changes another calendar. Foreign events on Ruby's calendar
are left untouched.

Only after a fresh read proves that Ruby created the calendar **and it is empty of every event** does Controls
offer deletion. Deletion is separate and rechecks those facts. It pauses the poll job, shares the worker's lock, and clears Ruby's
selection only if it still names that exact calendar. The terminal command is
`delete-calendar --confirm-empty-ruby-calendar`; it refuses a nonempty or unowned calendar and verifies absence.

## Upgrade, turn off and uninstall

`upgrade` replaces only installed worker code, preserving settings, calendar choice, OAuth files, journal and
poll state. It refuses edited installed code rather than overwriting it. `verify` checks the installed code and
no-agent poll job; `status` gives plain setup state. `off` pauses that job and does not change Google events.
`uninstall` removes the job and code, never the Google calendar. It keeps the creation journal and other recovery
files in an owner-only `calendar-archive` directory without opening credentials. Remove blocks first if you no
longer want them. The shared queue and other optional profiles are left alone.

The worker and control script import on every platform. Windows commands refuse plainly:
**“Ruby calendar writes are not supported on Windows; use macOS or Linux.”** Google writes on Linux have not been
real-account tested; offline tests exercise the service interface and permissions. No Windows write support is claimed.

## Apple Calendar

Not implemented. It would require a separate EventKit write grant, an app-created dedicated calendar, stable
block identity, exact-reply authority, readback and undo/cleanup. A calendar-reader grant or a Terminal permission
does not qualify scheduled writes. No EventKit write or permission prompt was tested here.
