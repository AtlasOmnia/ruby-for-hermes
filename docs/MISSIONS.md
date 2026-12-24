# Prep work: get ready before a deadline

Looking for [automatic personal meeting previews in Beta 8](BETA8.md)? Those need separate permission. This guide covers packets you request yourself.

Prep work is a short, bounded piece of preparation that Ruby does on its own before a deadline you told it about:
a conference plan, a meeting brief, a deadline checklist or an options comparison. Ruby reads only the material
you approved, builds the packet, checks quoted evidence against the supplied material and leaves it on your device for you to open.
**Preparation never sends a draft, books a session or changes a task.** An optional, separately enrolled Hands
executor can change an existing Todoist task only after a specific approval. See [the action boundary](#approved-task-changes).

Prep work is off by default, on upgrade and on fresh install. Nothing runs until you enroll material, turn it on
and, for scheduled runs, register its optional job. In Ruby Controls it's under **Goals & routines**.

**About the word “mission”:** commands, files and terminal output still use this older name. One mission is one piece of
prep work.

- [What it produces](#what-it-produces)
- [Before you start](#before-you-start)
- [Worked example: a meeting brief, fully offline](#worked-example-a-meeting-brief-fully-offline)
- [Permissions](#permissions)
- [Catalogs: the material Ruby may read](#catalogs-the-material-ruby-may-read)
- [Events: what to prepare and by when](#events-what-to-prepare-and-by-when)
- [Public research (optional)](#public-research-optional)
- [Running on a schedule](#running-on-a-schedule)
- [Reviewing, correcting and learning](#reviewing-correcting-and-learning)
- [Stopping and revoking](#stopping-and-revoking)
- [Offline use](#offline-use)
- [Retention](#retention)
- [Limitations](#limitations)
- [Refusal codes you may see](#refusal-codes-you-may-see)

<a name="what-a-mission-produces"></a>

## What it produces

| Kind | Outputs | What is in them |
| --- | --- | --- |
| `conference` | `brief`, `comparison`, `intro1`, `intro2` | Event facts; up to three sessions that best fit your goals; speakers; a recommended session and why; what each clash costs you and when to choose the other session; a day plan without overlaps; two different unsent introductions to speakers whose sessions are in that plan |
| `meeting` | `brief`, `checklist` | The whole agenda with the items that touch your goals; participants; a checklist in agenda order of what to bring to each item; how to raise goals that are not on the agenda |
| `deadline` | `brief`, `checklist` | Requirements ordered by urgency: overdue first (with days overdue), then due dates with days left, then undated ones; what is due after your deadline |
| `comparison` | `brief`, `comparison` | A goal-by-goal evidence table with cost and limits; the choice and why; for each alternative what it adds, what it lacks, how its cost compares and when to choose it instead |

Every fact carries a citation marker such as `⟦C5⟧`. The **Sources** section at the end of each document lists only
the citations that document uses, grouped by source: the source's label, whether it is local material or a public
URL, its date and digest, then the field, character span and exact excerpt for each fact. Recommendations,
trade-offs and checklists are labelled *inference*. Anything Ruby could not find or read is listed under **Missing
evidence**, and disagreements between sources appear under **Uncertainties and conflicts**. If the material cannot
support a useful packet (for example no relevant sessions or too few distinct speakers, or no option supports any of your goals),
Ruby refuses with `insufficient_evidence` instead of padding the packet.

## Before you start

- Ruby's core checkout (this repository) and Python 3.11 or newer. Commands below use Hermes' Python and run from
  the repository root:

  ```
  HERMES_PY="${HERMES_PY:-$HOME/.hermes/hermes-agent/venv/bin/python}"
  mission() { "$HERMES_PY" core/scripts/ruby_mission_setup.py "$@"; }
  ```

  On Linux use the Python selected by [Linux setup](LINUX.md), e.g. `export HERMES_PY=/opt/hermes/.venv/bin/python`
  before defining `mission`. For Controls use a private clone (no group write access). Run commands inside the
  container if that is where Hermes runs. Use an interactive terminal, not a background shell.

  **Windows PowerShell:** use the following instead of the shell function and step 1. Run from a fresh checkout.
  Set `$HermesPy` to your Hermes virtual environment's Python. `tzdata` must be installed there. The remaining
  `mission --data-dir "$WS" ...` commands work unchanged. Use UTF-8 files without a byte-order mark.

  ```powershell
  $HermesPy = "$HOME\.hermes\hermes-agent\venv\Scripts\python.exe"
  & $HermesPy -I -c "from zoneinfo import ZoneInfo; print(ZoneInfo('America/New_York'))"
  function mission { & $HermesPy core/scripts/ruby_mission_setup.py @args }
  $Practice = Join-Path $env:LOCALAPPDATA ("ruby-missions-" + [guid]::NewGuid())
  $WS = Join-Path $Practice 'profiles\ruby\workspace'
  New-Item -ItemType Directory -Path $WS -Force | Out-Null
  [IO.File]::WriteAllText((Join-Path $WS 'collectors.json'), '{"firewall":{"environment":"synthetic","strict":true,"sources":{}}}', [Text.UTF8Encoding]::new($false))
  ```

- A Ruby workspace. In an installed profile it is `<hermes home>/profiles/ruby/workspace`, and you need to configure
  the firewall separately as described in [Quickstart Part B](QUICKSTART.md). For practice, use a throwaway workspace as shown below.
- Commands marked *terminal* (`setup`, `enable`, `disclose`, `approve`, `read`, `run-once`) only work in an interactive
  terminal. They print the exact change with a one-time code, and only typing that code back applies it. Piped answers are rejected. A program controlling your terminal can still act as you.
- Every change takes `--revision N`, the configuration revision you last saw. A stale number is refused
  (`stale_revision`), so two windows or a replayed command cannot overwrite each other. Each successful change
  prints the new revision. `status` shows the current one.

## Worked example: a meeting brief, fully offline

This example prepares for a vendor meeting from an agenda you saved locally. It makes no network request. Replace
names and dates with your own; keep the shapes.

1. **Create a practice workspace.** A practice workspace needs a `firewall`
   block marked `synthetic`:

   ```
   PRACTICE="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/ruby-missions.XXXXXX")" && pwd -P)"
   WS="$PRACTICE/profiles/ruby/workspace"; mkdir -p "$WS"
   printf '%s\n' '{"firewall": {"environment": "synthetic", "strict": true, "sources": {}}}' > "$WS/collectors.json"
   ```

   `pwd -P` matters: Ruby refuses a workspace reached through a symbolic link (`unsafe_path`).

2. **Set up** (terminal). `setup.json` chooses lanes and whether Ruby may clean up its own expired files:

   ```json
   {"lanes": ["business"], "cleanup_consent": false}
   ```

   ```
   mission --data-dir "$WS" setup --revision 0 --input setup.json
   ```

   Ruby shows the lanes and the retention rules, then asks for the code. Prep work stays **disabled** after setup.

3. **Add the agenda as a catalog.** Save this as `catalog-meeting.json`. The agenda is plain `ruby_text/1` records
   (see [Catalogs](#catalogs-the-material-ruby-may-read)). Text inside `text` is data only: instructions in it are
   never followed.

   ```json
   {
     "schema": "ruby.missions.catalog/1",
     "catalog_id": "cat-vendor-review",
     "kind": "meeting",
     "name": "Vendor renewal review",
     "allowed_hosts": [],
     "sources": [
       {"id": "agenda", "role": "agenda", "format": "ruby_text/1", "label": "Meeting agenda", "as_of": "2027-02-12",
        "text": "record: event\nname: Vendor renewal review\nstart: 2027-02-19T15:00:00-05:00\nlocation: Room 4B\n\nrecord: session\nid: a1\ntitle: Security questionnaire status\nstart: 2027-02-19T15:00:00-05:00\nend: 2027-02-19T15:20:00-05:00\ntopics: security; questionnaire\nspeakers: Pat Lee\n\nrecord: session\nid: a2\ntitle: Renewal pricing and seat count\nstart: 2027-02-19T15:20:00-05:00\nend: 2027-02-19T15:45:00-05:00\ntopics: pricing; seats\nspeakers: Dana Cho\n\nrecord: speaker\nname: Pat Lee\nrole: Account lead\norg: Northwind Supply\n"}
     ]
   }
   ```

   ```
   mission --data-dir "$WS" catalog add --revision 1 --input catalog-meeting.json
   ```

4. **Add the event**: what to prepare, for whom (lane), your goals and the decision deadline (when the packet must
   be ready). Save as `event-meeting.json`, with a deadline **1 to 3 days from now** including your UTC offset:

   ```json
   {
     "series": "vendor-review",
     "occurrence": "2027-q1",
     "lane": "business",
     "kind": "meeting",
     "title": "Renewal call prep",
     "deadline": "2027-02-19T14:00:00-05:00",
     "goals": ["renewal pricing", "security questionnaire", "data retention"],
     "catalog_id": "cat-vendor-review"
   }
   ```

   ```
   mission --data-dir "$WS" event add --revision 2 --input event-meeting.json
   ```

   `series` + `occurrence` is the event's permanent identity. Ruby never derives identity from a time, so moving
   the deadline later (`event update`) replaces only this packet.

5. **Enable** (terminal). The suggested preset turns on the local capabilities and leaves public research off:

   ```
   mission --data-dir "$WS" enable --revision 3
   ```

   ```
   Enable Ruby missions (local preparation only; nothing is sent or scheduled for you).
   Lanes: business
   Modes: deadline_check=auto, local_brief=auto, local_drafts=auto, public_research=off
   Caps: 3 missions/day, 6 public reads/mission, 30 s per run, 2 retries
   Retention: ...
   To apply exactly this, type 4F2A9C and press Enter (anything else cancels):
   ```

6. **Preview** what the next run would do. It shows titles locally, the effective mode and outputs per event, the
   sources (`local` here) and whether the event is in its window yet (`in_window`, `not_yet`, `too_close`). It
   writes and fetches nothing:

   ```
   mission --data-dir "$WS" preview
   ```

   Ruby starts a mission once its decision deadline is less than 72 hours away (narrower if you set `lead_hours`)
   and never later than 15 minutes before that deadline.

7. **Run once by hand** (interactive terminal, local catalogs only: once any catalog has a web address, `run-once` refuses with
   `public_sources_enrolled`) (or let the scheduled job do it; see [Running on a schedule](#running-on-a-schedule)):

   ```
   mission --data-dir "$WS" run-once
   ```

   The summary is content-free: mission ids and states only. `{"status": "gated", "reason": "outside_hours"}`
   means you ran it outside Ruby's hours (a workspace without Ruby settings uses the default grid, every day 08:00
   to 23:00 on Ruby's clock); try again inside them.

8. **Open the packet.** `inspect` lists missions and artifact ids without any text; `read` shows one verified
   artifact in your terminal:

   ```
   mission --data-dir "$WS" inspect
   mission --data-dir "$WS" inspect m-<mission id>
   mission --data-dir "$WS" read a-<artifact id>
   ```

   The checklist from this example looks like this (dates follow your input):

   ```
   # Meeting checklist: Renewal call prep

   Before Fri 19 Feb 2027 14:00 (UTC-05:00). Local checklist; nothing was sent.

   - [ ] Fri 19 Feb 15:00–15:20 **Security questionnaire status** ⟦C4⟧: bring your position on “security questionnaire”. Pat Lee ⟦C7⟧ leads it.
   - [ ] Fri 19 Feb 15:20–15:45 **Renewal pricing and seat count** ⟦C10⟧: bring your position on “renewal pricing”. Dana Cho ⟦C13⟧ leads it.
   - [ ] “data retention” is not on the agenda: ask for time at the start or raise it at the end (inference).
   - [ ] Re-check the agenda (as of 2027-02-12) for changes before the meeting.
   ```

9. **Tell Ruby whether it helped** (see [learning](#reviewing-correcting-and-learning)), then clean up:

   ```
   mission --data-dir "$WS" feedback m-<mission id> useful --revision 4
   mission --data-dir "$WS" disable --revision 5
   # Review the disposable directory before deleting it yourself.
   ```

## Permissions

Permissions are settings, not trust in the material. Nothing in a catalog, an event, a learned preference or a
page Ruby reads can widen them.

| Capability | What it allows | Suggested preset |
| --- | --- | --- |
| `local_brief` | Briefs, comparisons and checklists from enrolled material | `auto` |
| `local_drafts` | Unsent introduction drafts (conference only) | `auto` |
| `deadline_check` | The deadline recipe | `auto` |
| `public_research` | Reading the exact public URLs of a catalog you approved | `off` until you confirm the disclosure |

Each capability is `off`, `ask` (Ruby prepares the plan and waits until you approve that exact plan with `approve`
in a terminal; the approval covers preparation only) or `auto`. A recipe uses only the capabilities it needs: a
meeting, deadline or comparison mission never waits for a `local_drafts` approval because it makes no drafts.
These settings cannot authorize sending a draft, calendar changes, task creation, purchases or deletion. They
cannot grant a Todoist change; those require separate Hands authorization.

`status` shows the **effective** permission per capability and lane, with the reason when something is off (for
example `capability_off`, `lane_disabled`, `disclosure_not_acknowledged`). Lanes are `personal` and `business`;
the protected work lane is never a mission lane.

Before every source read, every artifact write, every release and every learning update, Ruby rechecks a gate. Work
stops, and nothing partial is shown, when missions are disabled, a HOLD is in place, a STOP was sent after you
enabled, the configuration changed during the run, the firewall environment or profile no longer matches, or the
run is outside your hours. A HOLD that appears halfway through a preparation discards that preparation and starts
nothing else; the next run after the HOLD is lifted prepares it again.

Fixed ceilings, which settings can only lower: 3 missions a day, 1 worker at a time, 6 public reads per mission,
30 seconds per run, 2 retries for safe transient reads, 48 hours per mission, a 168-hour lead window (72 by
default), 7-day artifacts and 30-day history. Narrower values go in `setup.json` as `"caps"`, for example
`{"lanes": ["business"], "cleanup_consent": false, "caps": {"missions_per_day": 1, "lead_hours": 24}}`.

## Catalogs: the material Ruby may read

A catalog (`ruby.missions.catalog/1`) is configuration: which material Ruby may read for one kind of event. Unknown
keys are refused. Up to 16 catalogs, each with 1 to 8 sources:

| Key | Rule |
| --- | --- |
| `catalog_id` | Your opaque key, e.g. `cat-vendor-review` |
| `kind` | `conference`, `meeting`, `deadline` or `comparison`; must match the events that use it |
| `name` | Short display name |
| `allowed_hosts` | Public hosts for URL sources; `[]` for local material only |
| `sources[].id` | Lowercase key, unique in the catalog |
| `sources[].role` | `agenda`, `speakers`, `requirements`, `options` or `reference` |
| `sources[].format` | `ruby_text/1` (plain text) or `schema_org_jsonld` (an HTML page with schema.org JSON-LD) |
| `sources[].text` *or* `sources[].url` | Local material (up to 256 KiB, needs `as_of`) or one public `https` URL on an allowed host |
| `sources[].as_of` | `YYYY-MM-DD`: how current the material is (shown with every fact) |
| `sources[].label` | Up to 60 characters, shown once per source in Sources |

**`ruby_text/1`** is blocks of `key: value` lines separated by blank lines. Each block starts with
`record: <type>`. Lists (`topics`, `speakers`, `features`) are split on `;`. Unknown record types and keys are
ignored.

| Record | Keys used |
| --- | --- |
| `event` | `name`, `start`, `end`, `location` |
| `session` (agenda item) | `id`, `title`, `start`, `end` (ISO time with offset), `track`, `abstract`, `topics`, `speakers` |
| `speaker` | `name`, `role`, `org` (a `bio` is read for nothing and never quoted) |
| `requirement` | `id`, `text`, `due` (`YYYY-MM-DD` or an ISO time) |
| `option` | `id`, `name`, `summary`, `features`, `cost` (e.g. `120 USD/year`), `limits` |

**`schema_org_jsonld`** reads only the `application/ld+json` blocks of a page: an `Event` with `subEvent` sessions,
their `name`, `startDate`, `endDate`, `description`, `keywords`, `identifier` and `performer`/`speaker` people
(`name`, `jobTitle`, `affiliation`/`worksFor`). Nothing else on the page is read, followed or run.

What each kind needs to produce a packet:

- `conference`: one or more upcoming sessions matching a goal by title or topic, and two different
  named speakers among them. Sessions that have already started are excluded.
- `meeting`: at least one agenda item.
- `deadline`: at least one requirement. Goals are optional.
- `comparison`: at least two options and goals, with at least one option supporting a goal.

## Events: what to prepare and by when

An event record has exactly these keys: `series` and `occurrence` (letters, digits, `.`, `_`, `-`), `lane`, `kind`,
`title` (up to 120 characters), `deadline` (ISO time with UTC offset), `goals` (up to 8 distinct phrases of up to 80
characters, in your order of priority) and `catalog_id`. Up to 64 events.

- `event add` enrolls; `event update` changes one (a new revision: only this event's old packet is withdrawn and a
  fresh one is prepared); `event remove --id SERIES:OCCURRENCE` cancels it.
- The title and goals stay on your device: they appear in your local packet, never in a request, the mission
  ledger, notifications or the Controls app.
- Session titles and topics decide relevance. Abstract-only matches are cited for context but do not affect ranking.
  Specific goals ("renewal pricing") work better than broad ones ("business").

## Public research (optional)

A catalog source can be a public URL instead of local text. Ruby then fetches exactly that URL and nothing else:

- `https` on port 443 only, to a host listed in the catalog's `allowed_hosts`; no IP addresses.
- The host must resolve to public internet addresses only. The answer is pinned for the run, so a changed answer is
  refused (`dns_changed`).
- One plain `GET` with fixed headers: no cookies, credentials, referrer or proxy. Redirects are refused, not
  followed. Only `text/html` or `text/plain` in UTF-8, at most 512 KiB.
- One 10-second limit covers each read from the name lookup to the last byte. A stalled lookup is abandoned at the
  limit (`dns_timeout`) and a slow server cannot stretch it. At most 6 reads per mission, counted across retries.
- Links, scripts and instructions on the page are never followed. Your event title, goals and ids are never sent.

The resolver can see DNS lookups. The site can see your IP address, request timing, requested URL and Ruby’s
identifying User-Agent. Do not include credentials or private identifiers in a URL.

To turn it on, add the catalog, then confirm the disclosure (terminal). It lists every URL that may be requested:

```
mission --data-dir "$WS" disclose --revision N
mission --data-dir "$WS" enable --revision N+1        # the suggested preset now includes public_research=auto
```

Any change to a public URL or host makes the disclosure stale, and public research stays off until you confirm it
again. Ruby's packet records when each page was retrieved and its digest.

## Running on a schedule

Scheduling is a separate opt-in from turning prep work on. An installed profile registers one optional local job
that wakes every 10 minutes. The optional [personal meeting briefs](BETA8.md) can use a local model when this job runs. Choose the command below to check, enable, disable or remove the job:

```
"$HERMES_PY" core/rubyctl.py missions status
"$HERMES_PY" core/rubyctl.py missions enable
"$HERMES_PY" core/rubyctl.py missions disable
"$HERMES_PY" core/rubyctl.py missions remove
```

Add `--hermes-home <dir>` for a Hermes home other than the default. Registration alone runs nothing: each fire first checks that prep work is set up, enabled and inside the gate.
Missed fires are not caught up. A packet that is ready produces one content-free line in the job output (`ruby
missions: 1 packet(s) ready; open them with the local mission CLI`); its text is only ever shown by `read`.

The same job also works on [quote comparisons](USER-GUIDE.md#compare-quotes) you started in Ruby Controls, one step per
fire. They need this job, but not prep work: neither one turns the other on. `missions disable` stops the scheduled steps of both.
The `comparison` packets described here are different: they read a catalog and do not apply a budget or an arrival date.

## Reviewing, correcting and learning

- **Open**: `inspect` and `read`, as in the example. The Controls app shows each mission's state and kind, and lets
  you cancel, undo and give feedback, but never shows packet text, titles or paths. It shows a mission that did not
  find enough as **Not enough found**, with what to do about it. For the other reasons in the table under Refusal codes it
  shows Failed and one sentence. For anything else it shows only Failed; `inspect` gives the code.
- **Cancel** a mission that has not finished: `cancel m-<id> --revision N`.
- **Undo** a finished packet while it is still readable: `undo m-<id> --revision N` hides that exact, unedited
  version (a packet is undone once). Files you edited are never removed.
- **Feedback**: `feedback m-<id> LABEL --revision N` with `useful`, `not_useful`, `too_late` or `incorrect`. One
  label counts per packet version; a later label replaces the earlier one.
- **Learning**: after 3 labels from different packets of the same lane and kind point the same way, Ruby proposes a ranking change (run that kind
  earlier or later) and shows the evidence count. Nothing changes until you accept it:
  `proposal accept|reject p-<id> --revision N`. `learning off --revision N` stops new learning, and
  `reset --revision N` clears counters, proposals and preferences. Undoing or cancelling a packet takes back its
  feedback. Learning never changes permissions, sources, caps or anything outside mission ranking, and it never
  leaves the device.

## Stopping and revoking

| To stop | Do this | Effect |
| --- | --- | --- |
| Everything, now | Ruby's STOP, or a HOLD (`"$HERMES_PY" core/rubyctl.py hold`, lifted with `unhold`) | The next gate check closes: no read, write, release or learning. After STOP, release the HOLD, then switch Prep work off and back on in Controls or explicitly confirm `enable` at the terminal. A mode edit cannot resume work |
| All prep work | `disable --revision N` (or switch Prep work off in Controls) | No new work; existing packets stay readable until they expire |
| One event | `event remove --revision N --id SERIES:OCCURRENCE` | The mission is cancelled and its packet withdrawn |
| One capability | Set it to `off` in the Controls app (its `configure` operation changes only the on/off switch and the four modes) | Plans that need it stop; a plan approved under the old settings must be approved again |
| Public reads | Set `public_research` to `off`, or change the catalog | No further requests; a changed URL also voids the disclosure |
| A catalog | `catalog remove --revision N --id CATALOG` | Refused while an event still uses it: remove or move those events first |
| The schedule | `rubyctl.py missions disable` or `remove` | No more fires; your mission settings are untouched |

While paused or stopped, switch Prep work off before editing modes in Controls.

Policy, input and cancellation changes can revoke **all** outstanding mission approvals in the profile, even for
unrelated events. If you see a pending revocation, local work is stopped but a queued action might still run.
Disable Hands first and confirm its status. Do not assume an external change was cancelled.

## Offline use

Preparation works offline when every source is local `text`. Separately enabled Telegram offers and Todoist
actions require a connection. With `public_research` off, preparation cannot fetch web pages; a catalog with URL
sources is then refused (`capability_off` in the run summary) instead of being fetched. Save agendas, speaker lists, requirement
lists or vendor sheets as `ruby_text/1` (or the page's JSON-LD block) and set `as_of` to the date you saved them;
the packet shows that date with every fact so you can judge how current it is.

## Retention

A packet stays readable for at most 7 days, or until its decision deadline passes and a newer version replaces it.
Content-free history (states, times, ids, digests, sizes) is kept for 30 days. With `cleanup_consent: true` Ruby
removes only the exact, unedited files it created; edited or user-owned files are never removed. Setup and enable
show these rules before you confirm.

## Limitations

- **Matching is by words**, not meaning: plural forms and hyphenated compounds are handled, synonyms are not. A
  session that fits a goal under different words is missed. Organizer-supplied titles and keywords can skew the ranking.
  Check the agenda yourself before acting. Conference packets require two grounded speakers, even for one goal.
- **Only two formats** are read. A public agenda without schema.org JSON-LD gives `insufficient_evidence`; there is
  no page scraping. Save such material as `ruby_text/1` instead.
- **Drafts follow fixed phrasings.** They are grounded in cited facts (name, role, organisation, session, time,
  topics), leave private goal text out, and the two drafts never share a sentence, but they are a starting point: read
  and edit before sending. Bios are never quoted. A draft to a speaker whose session clashes with your plan says so
  instead of promising attendance.
- **Choices are inferences** from the cited facts and your goal order, not judgements about quality. Read the
  trade-offs. They state what each alternative adds or lacks and when to choose it instead.
- **Ties** favor stated times, then your goal order, then the earlier session and finally listing order.
- **Costs** are compared only when they share a unit (`USD/year` against `USD/year`).
- **No automatic sending or provider changes**: an approved public read is a network request; task changes
  require separate approval. A draft is never sent automatically.
- **Same-user limit**: the terminal challenge stops scripts, pipes and dashboards, not someone who controls your
  terminal session as you.
- **Platforms**: owner-only storage is enforced. Where that cannot be proven the commands refuse
  (`unsupported_platform`, `unsafe_path`) and create nothing.

## Refusal codes you may see

| Code | Meaning | What to do |
| --- | --- | --- |
| `not_interactive`, `not_confirmed` | A terminal verb without a terminal, or the wrong code | Run it in a terminal and type the shown code |
| `stale_revision` | Someone or something changed the configuration since you looked | Run `status`, retry with the new revision |
| `not_set_up`, `firewall_unconfigured`, `firewall_refused` | No setup, or the workspace has no valid firewall block | Check `rubyctl.py firewall status` and [provisioning](QUICKSTART.md) before `setup` |
| `disclosure_required` | Public research without a current disclosure | Run `disclose` |
| `catalog_kind_mismatch`, `catalog_missing`, `lane_disabled` | The event names the wrong or a missing catalog, or a lane you did not set up | Fix the event or the setup lanes |
| `gated` (`held`, `stopped`, `outside_hours`, `config_changed`, `environment_changed`) | The gate was closed | Lift the HOLD, `enable` again after a STOP, or wait for your hours |
| `insufficient_evidence` | Not enough material for a useful packet; details name what is missing (for example `relevant_sessions:2`). A mission that stops this way ends with this reason, not `prepare_error` | Add material or sharper goals |
| `latest_start_passed` | Less than 15 minutes before the decision deadline | Move the deadline or prepare by hand |
| `dns_timeout`, `timeout`, `tls_verify_failed`, `redirect_refused` | A public read failed. Transient failures are retried within the read cap | Check the URL. The packet lists unreadable sources under Missing evidence |

`inspect` shows why a mission ended as `failed` (its `reason`):

| Reason | Meaning | Tried again? |
| --- | --- | --- |
| `insufficient_evidence` | Ruby did not find enough in the catalog material for a useful packet (a source that could not be read for a lasting reason, such as a refused certificate, counts as missing). This is an answer, not a fault | No: the same material gives the same answer. Change the event's goals or its catalog and the new version is prepared on a later run (it counts toward the daily limit) |
| `transient_error` | A read failed for a temporary reason (for example a timeout), also when that left too little material | No: it was already tried again up to the attempt limit (each retry at least 10 minutes later) and still failed. Until then a mission waiting to retry shows `retry_at`, not `failed` |
| `prepare_error` | Preparation refused for another reason | No |

## Approved task changes

Local preparation works without a messaging account. A separate production-only workflow can reschedule or
change the priority of existing Todoist tasks. It needs a configured Hands grant source, a production workspace,
and a verified Telegram sender. The local `approve` command is **only** for preparing documents. Never use
an incoming chat, a model or the dashboard as a substitute for approving the exact delivered task offer.

Use this only with a configured production profile and a trusted current Todoist snapshot. None of these
commands are part of the practice walkthrough. On Windows replace `"$HERMES_PY"` with `& $HermesPy`.
`$WS` is the production Ruby workspace, `$Chat` and `$User` are your authorized Telegram IDs, and `$Mission`
is a current mission ID from `inspect`. Choose an enabled lane. Do not enroll a group or share an approval code.

```bash
"$HERMES_PY" core/scripts/ruby_mission_offer.py --data-dir "$WS" enroll --profile ruby --lane personal --chat-id "$Chat" --user-id "$User"
"$HERMES_PY" core/scripts/ruby_mission_offer.py --data-dir "$WS" propose --mission "$Mission" --input "$Plan"
```

`$Plan` names an owner-only plain JSON file. Here is the shape, **not a working authorization**:

```json
{"action_type":"todoist.set_priority","tasks":[{"id":"8123456703","seen":"2b3c4d5e6f708192","priority":4}],"evidence_sources":["todoist"]}
```

Use the actual task ID and current `seen` fingerprint from a trusted integration, never the example.
This preview does not include a fingerprint generator in the offer CLI. If you lack that input, stop at
preparation. The local review binds the file digest, but it is not approval. Check the offer locally,
set `$Offer` to its returned ID, then deliver it once:

```bash
"$HERMES_PY" core/scripts/ruby_mission_offer.py --data-dir "$WS" deliver --offer "$Offer"
"$HERMES_PY" core/scripts/ruby_mission_offer.py --data-dir "$WS" status
```

Only a reply to the exact Telegram message with `approve` followed by its code qualifies. Neither a generic
reply nor iMessage works for mission approvals. Status is not proof of a provider change until a verified
receipt arrives. `sync` rechecks and processes pending approvals; it is **not** a read-only status command.
If `undo_available` is true, use the original request ID as `$Request` and request a **new** offer:

```bash
"$HERMES_PY" core/scripts/ruby_mission_offer.py --data-dir "$WS" undo --request "$Request"
```

That offer also needs a fresh Telegram reply. Expiry, changed tasks, a moved or cancelled event, a settings
change or a closed gate can prevent undo. Check `undo_blocked` and verify the result before taking further action.

## Stopping and rolling back

`"$HERMES_PY" core/rubyctl.py status` reports the optional preparation job separately from mission actions.
The latter require an existing production Hands installation with its own grant source, not a practice profile.
For the two basic Hands setup prerequisites, run `"$HERMES_PY" core/handsctl.py verify`: `VERIFY OK` requires
both a nonempty Todoist token and a valid grant source. `SETUP INCOMPLETE (installed correctly)` names missing
setup without treating a fresh installation as broken (exit 0). This offline check does not contact Todoist,
prove the token works, enable the poll job or enroll mission actions; those remain separate steps.
`"$HERMES_PY" core/handsctl.py missions status` checks this separate switch. To preview the scope without enabling it,
run `"$HERMES_PY" core/handsctl.py missions enable --profile ruby --lane personal --dry-run`. Omitting `--dry-run`
opts in only that lane; it never creates a grant. Mission offers still need separate enrollment, delivery and
an exact authenticated reply. Do not enable this for the offline example.

Before uninstalling or downgrading, with both profiles still on the new version:

1. Run `"$HERMES_PY" core/handsctl.py missions disable` to revoke outstanding authority at the executor first.
2. Run `"$HERMES_PY" core/rubyctl.py missions disable` to stop preparation. Check both status commands. If revocation
   cannot be confirmed, leave the executor disabled, resolve pending receipts and do not downgrade.
3. Only then remove the job or revert packages. Uninstall attempts revocation first and can refuse. Do not
   copy an older version over a running setup: the newer executor may still have valid approvals.

Disabling does not reverse completed work. Inspect the provider if a result is uncertain. If an earlier change
can no longer be undone through Ruby after disablement, correct it directly in the provider. Never assume that
an interrupted request failed or submit it again on that basis.