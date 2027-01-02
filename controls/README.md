# Ruby Controls (plugin 0.16.1, Ruby for Hermes Beta 16.1 source preview)

**Conversation Memory:** Open **Setup → Conversation Memory** in the Ruby profile on Hermes Desktop. This controls the working context for that profile, including Bot Chat. It does not change proactivity, saved memories, Spaces, or the model server. Opening the card does not opt you into a new size. Checking model limits can [load provider code](../docs/PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup). Install the matching Ruby core and Controls builds together. Without the matching config helper the card stays hidden.

- **Choose a size** shows supported presets. In thousands of 1,024 tokens, the window / summary point pairs are Light 32/24, Standard 64/48, Balanced 96/70, Extended 128/96 and Deep 192/144. Maximum uses the known ceiling with a 75% summary point. Duplicate or unsupported sizes are omitted. Most Hermes providers require at least 64,000 tokens; Light is only available on a compatible route such as LM Studio.
- **Custom** takes whole tokens. The summary point must be at least 4,096 and at most 85% of the window. Output reservations and model policy can narrow that range. Hermes can summarize earlier. More context may use more memory or increase latency and cost; a listed limit is not a hardware test.
- **Automatic** removes the three manual overrides (`model.context_length`, `compression.threshold`, `compression.threshold_tokens`) when Hermes can pick a safe size. **Restore recommended settings** proposes Automatic or a supported preset up to 96K. Check the before and after values. To return to your exact old custom choice, re-enter its two numbers. When the only evidence of capacity is an explicit size, Controls can remember that ceiling for the same model connection in its plugin settings. The server must still support it.
- Changes require **Review change → Save this change**. Reviews expire after two minutes and cannot be reused. If an answer is lost, check current settings before retrying. A threshold-only change may require restarting the Ruby runtime; reopening Bot Chat alone may not reload it. This card never restarts Hermes. Managed settings, disabled compression, unsupported hosts and unknown limits can make it read-only.
- The meter uses the last reported prompt size, not lifetime token usage. A configured denominator is labelled when the runtime limit is unknown. Compression counts can exist without dated history. Missing data, including unsupported Windows usage telemetry, is not zero. Only numerical metadata is returned, not chat text.

**Spaces:** small trackers and Tech News, in their own place between **Goals & routines** and **Style**. On a new setup, open Spaces in local Ruby Controls on your Mac to describe and review your first tracker. Confirm to save it locally. An explicitly disabled store stays disabled. [Guide](../docs/SPACES.md)

- Review Space and entry edits and Tech News settings, then confirm within two minutes in the same session.
  A chat proposal can be opened by trusted Desktop or the approved signed-in browser. It never confirms an edit.
- On both surfaces, `refresh`, `save` and `unsave` are single presses. Ruby checks access and the current feed version
  without a review token. Bookmarks change locally. Refresh queues a request for up to an hour. A separately run
  worker can fetch public feeds and optional pictures even with daily updates and the morning brief off. Refresh turns neither on.
- Turning Spaces on, approving a browser account, connecting goals or research, and setting up chat links happen only in the
  terminal. This page has no route for them.
- There is also a signed-in browser page for Spaces, at `/api/plugins/ruby-controls/spaces/mobile`. It is not a phone
  version of Ruby Controls, and hasn't been checked on a real phone. **A signed-in browser can reach other Ruby Controls
  features and Hermes pages.** Conversation Memory rejects browser sessions. Spaces approval protects only Spaces.
  [Setup and limits](../docs/SPACES-MOBILE.md)
- Spaces opens in Hermes Desktop on the computer that runs Ruby. On a dashboard that requires sign-in, the shared session
  token isn't accepted for Spaces, because it doesn't say who is asking.

**TickTick:** [Connect the official server](../docs/TICKTICK.md) through Hermes, then use **Setup → Connections** to opt in to today’s unfinished tasks. Ruby does not edit them.

**Personal meeting briefs** are opt-in under **Goals & routines → Prep work**. Review the effects before granting seven days of local previews. Setup or resuming prep work and a recorded STOP require separate acknowledgements. A HOLD blocks enabling, not revocation. Turning briefs off does not clear STOP or HOLD; if cleanup is incomplete, retry it from the same panel.

Use the Ruby profile directly in Hermes with a dashboard session, a verified profile-owner Desktop ticket or the local dashboard session token. Hosted plugin isolation and API-token access do not support this panel. Use a matching Ruby core and Controls build. Approval does not schedule a worker or guarantee any phone or chat delivery.

A Hermes unified plugin: a desktop settings page for the **Ruby** profile and an authenticated backend. The page has
five places, plus **Spaces** if you turn it on: **Home** (what Ruby is doing now, Pause and Resume, a temporary change), **Schedule** (everyday level,
hours, busier or calmer times), **Goals & routines** (Goals, Compare quotes, Routines, Prep work), **Style** (tone, check-in wording,
follow-through, what Ruby should bring up) and **Setup** (health, Connections, limits and permissions). See
[The page](#the-page). Settings are validated, saved and enforced by Ruby's own runtime
(`ruby/controls.py`, `scripts/ruby_controls.py` and `scripts/ruby_controls_goals.py` in the Ruby profile). The wire
contracts in `contract/` mirror Ruby's documentation. The package checks SHA-256 for the texts listed in
`CONTRACT_PINS` in `scripts/rc_package.py`. Spaces uses the `ruby-spaces/v1` schema and checks Ruby files against
`dashboard/spaces_trust.json`. The mirrored `controls-spaces-v1.md` is documentation, not a pinned text digest.

**Development preview — Connections (provider choices).** On **Setup**, review task, model and private messaging
options separately. A trusted Hermes host must supply the options for this profile. If it cannot, the page can still
disconnect saved choices. It never asks
for provider keys. [Almanac](../docs/PROVIDERS.md#almanac-on-macos) is a separate optional Mac source for
Apple Calendar, Reminders and Apple Maps travel times. Detection does not start the app or check access. See [availability and consent](../docs/PROVIDERS.md).

* `plugin.yaml` / `__init__.py` — agent half; registers **no** tool, hook or command (no model mutation path).
* `dashboard/plugin_api.py` — routes under `/api/plugins/ruby-controls/`: `GET /state`, `POST /preview`,
  `POST /commit`, `POST /control/intent`, `POST /control`, and for v5 `GET /v5/state`, `POST /goals/show`,
  `POST /goals/preview|commit`, `POST /steering/preview|commit`, `POST /ideas/preview|commit`, `GET /prep/state` and `POST /prep/review` (one press, no intent: whether an overnight idea was useful), `POST /prep/offers` (one press, no intent: the on/off choice for sending one idea a day, refused by Ruby below the usefulness bar), and for Missions
  (Beta 5) `GET /missions/state`, `POST /missions/intent`, `POST /missions/commit`, and for quote comparisons `GET /assignments`,
  `POST /assignments` ([contract](../core/docs/design/assignments-v1.md)), for Conversation Memory
  `GET /conversation-memory` and `POST /conversation-memory/preview|confirm`, and for Spaces `GET /spaces/status`,
  `POST /spaces/request`, `GET /spaces/mobile` and `GET /spaces/mobile.js` ([contract](contract/controls-spaces-v1.md)). Auth: the host's
  documented mandatory plugin-route gate (401 before the route runs); no private Hermes import. Scope: the host's
  per-request profile home must be `profiles/ruby`; writes go through Ruby's installed entry scripts.
  Where used, single-use 120 s intents bind a reviewed write to profile home, target, base revision and digest (or action).
* `desktop/plugin.js` — disk ESM plugin (route `/ruby-controls`, sidebar row, command palette entry).

## The page

For step-by-step instructions in plain words, see
[Using Ruby Controls](../README.md#using-ruby-controls) in the repository README. This section maps the page to Ruby's
own names, which the rest of this document and the command-line tools use.

| Place | What it holds | Ruby's name for it |
|---|---|---|
| **Home** | One sentence on what Ruby is doing now, **Pause Ruby** and **Resume now**, "Need something different right now?", today's timeline, "For you", "How it's going" | status, HOLD / STOP, the temporary override ("Just for now"), the acceptance summary |
| **Schedule** | The everyday level as five cards (Quiet, Balanced, Active, Close, Max) with what the chosen level does, "When is Ruby on?", "Busier or calmer times", a picture of the week | support intensity, weekly hours, the intensity schedule |
| **Goals & routines** | Sub-sections **Goals** (with **Compare quotes** below it), **Routines** and **Prep work** | Goals, assignments, Ideas, Missions |
| **Style** | Tone, check-in wording, follow-through, "What Ruby should bring up" | follow-through preferences, Steering |
| **Spaces** | Shown only when Spaces is on: your trackers and Tech News | Spaces (`ruby-spaces/v1`) |
| **Setup** | "Is everything working?", **Conversation Memory**, **Connections**, Almanac, "Limits that never change", "Permissions and sources (read-only)" | Activity, provider choices (Choices), the hard ceiling |

A place is offered only when Ruby supports it: Schedule needs a Ruby that describes v4, Goals and Routines need v5,
Prep work needs the Missions routes, Connections needs the providers route. With a Ruby that describes only v1–v3,
the earlier settings page is shown under Home, unchanged.

How a change is saved depends on what it is. Ruby's backend, rules and limits are the same in every case:

* **Settings on Home, Schedule and Style** share one draft and one Save bar at the bottom of the page ("Not saved
  yet"). Shortly after the last edit the page asks Ruby to check the draft (`POST /preview`), and the bar shows Ruby's
  answer under "See what will change". **Save** sends `POST /commit` with that preview's intent and exactly the
  settings Ruby checked. A check older than its 120 s life is repeated first, and committed only if Ruby's digest is
  unchanged. A refusal is shown in the bar and Save stays disabled until the draft changes. **Undo changes** drops the
  draft.
* **Pause Ruby** asks how long. Choosing a number of hours is the confirmation. **Rest of today** keeps its own
  confirm, because it also cancels the questions Ruby is waiting on. **Resume now** is one press.
* **Small additions apply in one press** (preview, then commit at once): a new goal, a new step, a step marked done,
  logged progress, a note, an edit to a goal's details, and pausing or resuming a routine. If Ruby's preview is
  refused, or is anything other than a plain acceptance, nothing is committed and the result is shown instead.
* **These changes ask first**, next to the control that started it, with Ruby's own preview words: marking a goal
  done or deleting it, turning on, editing or removing a routine, saving the "What Ruby should bring up" notes, every
  Prep work setting and action, and every Connections, Almanac and alert change.

Revision numbers, digests, job names and codes are kept off the main screens. Where they help, they are under a
closed "Technical details".

## Feedback

On **Home**, open **Feedback → Review outputs** to browse stored Ruby messages and rate them **Useful** or **Not useful**. See [coverage and privacy](../docs/INTEGRATIONS.md#was-a-suggestion-helpful). Output history is requested only on opening, changing pages or saving a rating. The authenticated Ruby profile can display eligible personal text; unverified or protected content stays hidden. Ruby writes the selected rating in its own database, including a separate `output_ratings` table for records without an existing rating field. No third-party account is changed.

## Privacy

| Label | Ruby Controls |
|---|---|
| Data collected by the plugin authors | None |
| Tracking, analytics, telemetry | None |
| Network access | None. The page talks only to its own authenticated host routes; the backend opens no listener and makes no outbound request. |
| Data shown | Ruby's own local status: saved settings, levels, counts, fixed codes and times, goal titles and notes, the steering text, routine titles, latest routine results and explicitly opened output history. Visible to the authenticated client. |
| Data written | Ruby stores ratings when you press a rating button, and quote comparisons (the quotes and limits you typed in) in her own `ruby.db` when you press **Save draft** or a later button there. For other changes, Ruby's own entry writes `workspace/controls/settings.json`, goal records, `workspace/PROACTIVE_PREFERENCES.md` or its routine list only after Ruby has checked the change in a preview and you press the button that applies it: **Save**, a one-press addition, or the confirm next to the control (see [The page](#the-page)). |
| Protected work | Text that repeats a protected work record is refused (`work_content`); work details are never echoed back. |
| Secrets | Steering or routine text that looks like a credential is refused (`steering_secret`, `ideas_secret`); a routine result that looks like one is withheld. |
| Model access | None. No model-facing tool, hook or command can read or change these settings. |

Errors are fixed codes only: no paths, stack traces or settings text.

## Semantics
Missing settings = Ruby's installed behaviour (Home says Ruby is using its starting settings); nothing is selected
implicitly. Levels below Max never
exceed 12 weekday / 6 weekend / 3 per hour counted texts (gap >= 30 min); Max uses 16 / 8 / 4 per hour (gap >= 20
min) inside the hard ceiling of 18 / 9 / 4; reserved brief/plan/digest unchanged;
overnight silence, bands, grants, sources, action levels, never-list, HOLD ownership, STOP invalidation and privacy
are untouched. After a save, Home says "Ruby picks up your latest saved changes at its next check-in." until Ruby's
tick has written `effective.json` with the saved revision+digest.

## Contracts
`/state` asks Ruby for `describe {"contract": "ruby-controls/v4"}`, then v3, then v2, then without a payload (v1),
and accepts only the pinned hashes; anything else is `contract_mismatch` and the page saves nothing. `/v5/state`
does the same for `ruby-controls/v5` and the Ideas addendum `ruby-controls/v5-ideas`; a Ruby without the v5 entry
answers `needs_v5` and the page leaves out Goals, Routines, "What Ruby should bring up" and "Is everything working?".

## What each level does

Under the level cards, Schedule shows one plain sentence on what the chosen level does, taken as text from Ruby's
v4 describe (`level_does`), and the numbers line below it. A Ruby core that sends no `level_does` gets the numbers
line only, as before. The sentence is for reading only; it changes nothing Ruby does.

The numbers line is the limit for all of Ruby's texts together. In live mode Ruby also keeps the suggestions and
questions it sends on its own at least an hour apart at every level, unless an event starts within the hour or it is
time to leave; the sentence from Ruby says so. Practice mode applies neither the limits nor this spacing, so a
practice run shows more prepared messages than live would send.

## Max support hours (contract v3)

* This is the earlier settings page, shown under Home when Ruby describes v3 but not v4. With a v4 Ruby, Max is one
  of the level cards and a "Busier or calmer times" entry on Schedule.
* With a v3 Ruby the page shows **Max support hours**: on/off plus From / To (default 08:00–22:00, only inside
  08:00–22:00; quiet hours never change). It saves through that page's own **Review changes**, then **Confirm save**,
  as a `ruby-controls/v3` document with `support_schedule`. The line at the top of the card comes from Ruby's status:
  "Max on now until 22:00." or "Max off now — next starts 08:00 [tomorrow]." Pause / Stop always win.
* UI fixtures: `scripts/make_ui_fixtures_v3.sh <v3-ruby> <new-root>`.

## Max support (contract v2)
* This too is the earlier settings page (a Ruby that describes v2 or v3 but not v4). With a v4 Ruby, a temporary Max
  is "Stay close" on Home.
* The boost is **off unless the user ticks "Turn on temporary Max support"** and confirms a save. Durations: 30 min,
  1/2/4/8 h or until 22:00, limited to describe's 15 min–8 h and to 22:00 in the bands timezone. A boost and a
  temporary change are mutually exclusive. The Confirm button appears only if Ruby's preview returned the support
  budget (numbers, expiry, restore target, `permissions_change`/`quiet_override` false); the commit carries the
  previewed digest (Ruby refuses `digest_required` otherwise).
* Without a boost the page still saves an exact `ruby-controls/v1` document, so v1 digests and rollback hold;
  "End Max support now" is a v1 save, which drops the boost.
* Saved vs effective: "Saved: …" is the settings file; the state line is Ruby's clock-evaluated
  `support_budget` (active / suspended by a hold / ended by Stop / ended at expiry / not in use / unknown), and only
  after Ruby's tick acknowledged the saved revision (before that: "not yet loaded by Ruby").
* Runtime: the next check **slot** (`next_check`) is labelled as not a promised text; the next **promised** check-in,
  open promises and recently held-back texts come from the frozen `behavior` view. Missing or invalid data is shown as
  `Unknown (<code>)`, never as "none".

## Safe onboarding: start in practice mode

Try Ruby and this page first with nothing sent on your behalf. These steps touch only the `ruby` profile.

1. Install Ruby with its default (see Ruby's own README): `rubyctl.py install`. A fresh install is **practice
   mode** (`shadow`) with every Ruby job created **paused**: Ruby prepares offers but does not text them, and nothing
   runs on a schedule until you resume the jobs; `rubyctl.py mode` shows `shadow`. Its evening digest of what it
   would have sent can only reach a messaging channel you configured, so leave messaging unconfigured while you
   explore.
2. Install this package (below) and open **Ruby Controls**. With no saved settings Home says Ruby is using its
   starting settings, and nothing is selected for you.
3. On **Schedule**, try a made-up plan, for example *weekdays on from 8 am to 9:30 pm, Balanced as the everyday level,
   Max from 9 am to 5 pm*. The changes collect in the Save bar at the bottom ("Not saved yet"). Ruby checks them by
   itself, the bar shows the effects in plain words under "See what will change", and nothing is saved until you press
   **Save**. **Undo changes** drops them. A check that has expired (120 s) is repeated before anything is saved.
4. On **Home**, **Pause Ruby** (choose how long) and **Resume now** take effect at once, and Pause / Stop win over
   every level. **Rest of today** asks first and ends at the next day's start.
5. Goals, Routines (Ruby's Ideas) and "What Ruby should bring up" (Ruby's Steering page) are checked by Ruby in the
   same way before anything is written. Small additions, such as a new goal or a step, apply in one press; the rest
   asks first (see [The page](#the-page)). Goals stay read-only until Ruby's goals switch is on (Controls never
   turns it on; a new install starts with it on, and `rubyctl.py goals on` does it for an existing one). A new user is
   offered **Give Ruby a starting point** on Home: a time zone (if Ruby has never saved settings), one goal with its first step, one
   topic to mention and one to leave alone, saved the same way after one confirm. It can be skipped, and **First goal and topics** under Setup opens it
   again. A routine never installs, schedules or runs anything until you press **Turn it on** for the named
   schedule; a custom routine's words are stored and shown, never run.
6. When you are ready, leave practice mode only through Ruby's own named opt-ins: `rubyctl.py install --live` on a
   fresh install, or `rubyctl.py mode pilot` plus resuming Ruby's paused jobs on an existing one. This page never
   changes Ruby's mode, permissions, sources or grants.

<a name="missions-beta-5"></a>

## Prep work

**Prep work** is a sub-section of **Goals & routines** (offered when the backend has the `/missions` routes). The code,
routes and codes below use its older name, missions. Ruby prepares a finite piece of work
(a conference or meeting packet, a deadline checklist, an options comparison) before a deadline. The page shows and
changes only what Ruby's mission adapter reports in its summary: on/off, the mode of each capability (`local_brief`,
`local_drafts`, `deadline_check`, `public_research`: Off / Ask me first / Automatic), mission ids with their state
and kind, one of three fixed codes for why a mission failed (optional; an older Ruby sends none), and learning suggestions. Mission text, titles and paths are never read or shown. Nothing here approves
prepared work; approval is Ruby's local tool with an interactive check.

* Adapter: `python <core>/scripts/ruby_mission_control.py --data-dir <profile>/workspace`, one JSON
  `{"op", "payload"}` on stdin, one JSON object on stdout (exit 0 = success, non-zero = denial). Ops used:
  `summary`, `configure`, `cancel`, `undo`, `feedback`, `decide`, `reset`. Each mutation payload has exactly its fields
  plus `revision`; anything else is refused before Ruby runs.
* Which checkout: only `repo` in Ruby's install manifest `workspace/manifest.json` (written by `rubyctl.py install`),
  never a request path. The manifest and the repo directories must be physical (no link, junction or other reparse
  point), outside the profile, owned by you and writable by nobody else: on POSIX the uid and mode bits, on Windows
  the owner SID and the DACL (only you, SYSTEM and Administrators may hold a write right; a NULL DACL is refused).
* What runs: never the checkout itself. `dashboard/mission_trust.json` pins the SHA-256 of the adapter **and of every
  module of the checkout it can import** (the static import closure, bounded: at most 400 files, 1 MiB each, 16 MiB
  in all). Each listed file is read once (single link, owned, not writable by others), hashed, and the verified bytes
  are written to a fresh private directory in your temp dir; the adapter runs from there with `-I -B` and the
  directory is removed afterwards. An edited, missing or linked pinned module is `contract_mismatch` /
  `unsafe_path`; a planted package directory, `__pycache__` or unlisted module in the checkout is never copied, so
  it cannot run. A missing or invalid trust manifest is `missions_unpinned`.
* Repin after any change to Ruby's core (the adapter or anything it imports): run
  `python controls/scripts/pin_missions.py core` from the repository root, then the backend suite (its drift test runs
  `pin_missions.py core --check`, which prints every drifted file and exits 1).
* Not set up (Ruby's summary revision 0): the page says so and offers no change; every write is refused at intent
  (`not_set_up`). Missions are set up only with Ruby's local mission CLI.
* HOLD and STOP: only turning Missions on (Off to On) is Ruby's fresh consent; a STOP sent before it no longer
  pauses Missions. `held` in the state (Ruby's `gate` reports `held` / `stop_invalid` / `control_unavailable`, or the
  HOLD / STOP markers hold by Ruby's own rule: an expired Pause does not, an operator, malformed or unreadable marker
  does) means the page can turn Missions off or cancel a mission but never turn them on (`missions_held`). An expired
  Pause whose marker is still on record is said, not shown as paused. While a STOP pauses Missions that are on
  (`gate: stopped`, or a STOP on record and no gate reported) any save with them on is refused (`missions_stopped`):
  the user turns Missions off and saves, then turns them on and saves, and that second review names the STOP on
  record. A STOP or HOLD that appears or changes after the review voids the confirmation.
* Hands approvals: every configure, cancel and undo review says that Ruby first withdraws the mission approvals it
  handed to Hands. When Ruby reports that withdrawal as not yet confirmed (optional `revocations_pending: true` in its
  summary or in an op's reply) the page and the commit reply say so; nothing outside this computer is ever reported
  as cancelled.
* Missions list: each mission shows a short label (`#` and the shortest unique start of its random id), so missions
  of the same kind can be told apart. Finished packets are counted at the top of Prep work, on its sub-section button
  and on the **Goals & routines** tab, and
  each one names the local viewer commands (`ruby_mission_setup.py ... inspect <mission id>`, `read a-<file id>`).
* Checkout diagnostics (Missions stay refused): `crlf_checkout` when the pinned files only differ by CRLF line endings
  (a Git for Windows `autocrlf` clone: re-clone with LF or use the release ZIP); `checkout_group_writable` when the
  checkout is otherwise sound but group or other writable (make a fresh private clone with `umask 077`). On Windows
  any owner or DACL problem stays `unsafe_path`. The adapter never receives a test clock.
* Writes: `POST /missions/intent` checks the revision against Ruby's current summary, returns plain effects and a
  single-use 120 s intent bound to the op, revision and exact payload. `POST /missions/commit` with the same op and
  payload confirms. Ruby's own compare-and-swap refuses a stale second tab (`stale_revision`).
* Restrictions are listed on the page. Purchases and deletion are never delegated. Sending, calendar changes and
  task creation are unavailable. Todoist changes go only through Ruby's exact approval. Automatic public research
  needs Ruby's separate local source setup and disclosure.

## Time zone
Every time on this page is a wall-clock time in Ruby's saved time zone (`hours.timezone`; `America/New_York` unless
you changed it), whatever the computer's own zone is. With a v4 Ruby, times are shown in 12-hour form, **Schedule →
"When is Ruby on?"** says which zone the hours use, and **Change** beside that line offers the IANA zones Ruby accepts.
Ruby refuses a zone its time zone database does not list (`invalid:hours_timezone`). Saving a new zone does not move
jobs or routines that already exist (`rubyctl.py reschedule` does); see [Change Ruby's time zone](../docs/USER-GUIDE.md#change-rubys-time-zone). The earlier settings page
(a Ruby that describes only v1–v3: Max support hours, quiet hours, boosts "until 22:00", Stop for today) uses
`America/New_York` only.

## Tests
All suites use synthetic data only and run offline (`RUBY_NO_NETWORK=1`).

* `scripts/run_backend_tests.sh <ruby-candidate> <new-synthetic-root>` — real host app, real route/guard/mount, Ruby
  entry + real tick, two launch profiles (`ruby` and a non-Ruby profile named `assistant`). HOME, TMPDIR,
  HERMES_HOME, the kanban home, the gateway lock dir and the runtime dir all live inside the synthetic root.
  `HERMES_CORE` = the Hermes checkout (default `~/.hermes/hermes-agent`), `HERMES_TEST_PY` = an interpreter with its
  test dependencies (default its venv). `RC_RUBY_WORKTREE=1` takes the Ruby entries from the candidate's working
  tree instead of its git `HEAD`.
  - `<ruby-candidate>` is Ruby's `core/` directory (it holds `ruby/`, `ruby_tick.py` and `ruby_controls.py`), not
    the repository root. Given the root, the copy prints `tar: ruby: Cannot stat`, the run carries on with an empty
    Ruby profile and the `ruby` launch profile fails.
  - Without `RC_RUBY_WORKTREE=1` the entries come from the candidate's committed `HEAD`, so uncommitted changes are
    not tested.
  - `<new-synthetic-root>` must not exist yet, must be outside `~/.hermes` and must be a physical path: no symbolic
    link anywhere in it. The backend refuses a Ruby profile home under a linked directory (`unsafe_path`), which is
    the intended scope check. On macOS `/tmp` and `/var` (and so the default `$TMPDIR`) are links into `/private`, so
    a root there fails most tests with `unsafe_path`. Resolve the directory with `pwd -P` first.
  - From the repository root, with a new root next to the checkout (remove it afterwards):

    ```
    ROOT="$(cd .. && pwd -P)/ruby-controls-backend.$$"
    RC_RUBY_WORKTREE=1 sh controls/scripts/run_backend_tests.sh "$PWD/core" "$ROOT"
    ```

    The script exits 0 only when both launch profiles pass. Each test runs in one of them and is skipped in the
    other (`needs launch profile ...`), so many skips are expected: almost every test runs under `ruby` and is
    skipped under `assistant`, and the few `assistant` tests are skipped under `ruby`. Judge the run by the exit
    status and the absence of failures and errors, not by matching pass or skip counts.
* `scripts/run_ui_tests.sh` — node:test + jsdom + the host Desktop's React 19 (read only from `HERMES_CORE`);
  fixtures from the real Ruby entry (`scripts/make_ui_fixtures*.sh`).
* `scripts/harness/` and `tests/ui/render/` — disposable real-host smoke and render harnesses (not shipped),
  including `run_plugin_host_probe.sh <ruby-candidate> <install-package> <new-root>`: a non-Ruby launch profile
  serving `?profile=ruby` through the Ruby profile's real plugin host child process.

## Install package vs source
The install package is ONLY the files in `scripts/package_files.txt`, built from a clean git HEAD by
`scripts/make_package.sh <out.tar.gz>` (top-level `ruby-controls/`). Tests, harnesses and `scripts/` are
source-only. `RC_PACKAGE=<tar.gz> scripts/run_backend_tests.sh …` runs the backend suite against that exact package.

## Install / rollback
Install requires BOTH: (1) a Ruby release that ships `scripts/ruby_controls.py` + `ruby/controls.py` (and, for
Goals, Routines, "What Ruby should bring up" and "Is everything working?" (Ruby's Goals / Ideas / Steering /
Activity), `scripts/ruby_controls_goals.py`), installed with Ruby's `rubyctl.py`, and
(2) copying this package to `<HERMES_HOME>/profiles/ruby/plugins/ruby-controls` and adding `ruby-controls` to that
profile's `plugins.enabled`, then Desktop Capabilities → Plugins → Rescan/enable, and a restart of the process
serving the Ruby profile's plugin routes. Without a saved settings file Ruby behaves exactly as before. Rollback:
remove `workspace/controls/settings.json` (Ruby returns to installed behaviour at its next tick), disable/remove the
plugin, and use Ruby's `rubyctl.py` to return to the previous release.

Controls needs a single dashboard process. For changes using dashboard-held review intents, only the process
that showed the review can accept the save. If the dashboard runs more than one worker, or restarts between
the two steps, the page says the review was made by a different dashboard process and changes nothing (the backend
answers `unsupported_topology`); reload the page and review again. Stock Hermes runs the dashboard as one process, so
a normal install needs no setting for this.

There is no in-place upgrade: `scripts/install_package.py` refuses while `plugins/ruby-controls` exists
(`target_exists`). To upgrade, move that folder out of `plugins/` (a renamed copy left inside `plugins/` would be a
second plugin), install the new package, run `scripts/offline_check.py`, then restart as above. `plugins.enabled` and
`workspace/controls/settings.json` stay as they are. The full order, Ruby first, is in
[Upgrading](../docs/USER-GUIDE.md#upgrading).

## Native Windows (backend port, preview)
The backend runs the same code on Windows with Windows rules where POSIX ones do not apply: a junction, mount point
or any other reparse point counts as a link everywhere a symlink is refused; Ruby's entries get a minimal Windows
environment (`SYSTEMROOT` / `WINDIR`, the system `PATH`, the host user's own `TEMP` / `TMP`, never a dir inside the
profile) and run as `python.exe -I -B -X utf8` without a console window; the v5 store snapshot is taken into the
user's temp dir and loaded into memory before that private copy is removed. Install and check without a shell:

* `python scripts\install_package.py --profile-home <HERMES_HOME>\profiles\ruby [--package <tar.gz>] [--dry-run]` —
  copies exactly `scripts/package_files.txt` byte for byte, refuses linked profile paths, an existing install and
  contract texts listed in `CONTRACT_PINS` that differ from their pins (for example a CRLF checkout: check out with LF).
* `python scripts\offline_check.py --profile-home <same>` — read-only, offline: package files, pins, enablement,
  scope, the child interpreter (`zoneinfo` / `tzdata`, `sqlite3`), Ruby's `describe` / `status` and v5 status.
* `python scripts\run_windows_backend_tests.py <new-root>` — the isolated backend tests (`tests_windows/`, no host
  app or FastAPI needed; Ruby's real entries as child processes). They also run on POSIX.

Windows file locking is included. See the [Windows guide](../docs/WINDOWS.md) for what was tested.

## License
Ruby Controls is released under the MIT License. See [LICENSE](LICENSE), a byte copy of the repository's root
`LICENSE`; it is part of the install package (`scripts/package_files.txt`). Hermes Agent, the host Desktop's React and
the Python packages the backend uses from the host (FastAPI, Starlette; Uvicorn for the harness) are separate works
under their own licences and are not part of the package. See [../DEPENDENCIES.md](../DEPENDENCIES.md).
