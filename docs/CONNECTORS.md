# Hosted readers (experimental)

See [Connect your own services](INTEGRATIONS.md) to preview, confirm or disable a Gmail or Todoist reader without manually editing JSON. For restricted Google accounts use the foreground option below instead.

## If Google reads fail with `data_use_restricted`

Hermes can mark a connector result with a data-use requirement. `no_training` means the model that receives the
result must not train on it. The [ordinary readers](#ordinary-readers-unrestricted-responses-only) refuse every
result that carries any requirement, `no_training` included: what they read goes into Ruby's records, snapshots and
learned facts, and from there it can reach a model or a message channel. Ruby has no way to carry the requirement
along, so it reads nothing instead. This is deliberate, and no Ruby setting changes it.

Users have reported Google accounts connected through Hermes Connections where every Gmail and Calendar result
carried exactly `no_training`. With such an account, neither ordinary Google reader can work, whatever the alias,
lane or platform. Ruby records `data_use_restricted` for the source and collects nothing. A refused calendar also
holds the entire scheduled check, so notes, weather and tasks stop too.

What to do:

1. Turn the ordinary Google readers off. From `core/`, with the profile's `HERMES_HOME` and Hermes Python, preview
   each command, then repeat it with the `--confirm` code it prints:

   ```sh
   python -m ruby.integrations disable gmail
   python -m ruby.integrations disable calendar
   ```

   You can also delete the `mail` and `calendar` sections from `collectors.json`. Scheduled checks resume on the
   next tick.
2. For Google counts, use the [private foreground check](#google-private-foreground-check) or the
   [proactive brief](#google-proactive-brief-beta-4-opt-in-off-by-default). They accept exactly `no_training`
   and nothing stricter. They show counts and fixed sentences only, never subjects or event titles.
3. On a Mac, a Google calendar that you sync into Apple Calendar can be read through
   [Almanac](PROVIDERS.md#almanac-on-macos) instead. That reads Apple Calendar on your Mac, not the Hermes
   connector. On Linux or Windows, put dates you don't want missed in your task list or the
   [bills file](USER-GUIDE.md#keep-a-bills-file).

`python -m ruby.integrations` (status) prints these steps whenever an ordinary Google reader is enabled. The
offline test `core/tests/test_hosted_google_no_training.py` reproduces the refusal with the real Hermes dispatch and a
simulated gateway. It has not been checked against a live Google account.

## Google: private foreground check

For Google accounts with a no-training requirement, **omit mail and calendar from the scheduled configuration**.
The normal reader refuses restricted data. A configured but unavailable calendar holds the entire scheduled check.
Use a private, trusted terminal in `core/` with the named profile's HERMES_HOME and Hermes Python instead:

```sh
python -B -m ruby.private_watch --mail my-mail --calendar my-calendar
```

Use your aliases, omit either option to check one service, or add `--watch` for a foreground refresh every
15 minutes until Ctrl-C or failure. This explicitly requests live reads, even in practice. Keep the terminal
private: scrollback or a recording can retain counts. Do not run via an agent, screen logger or cron.

Gmail requests IDs only, excluding drafts, spam and trash. It counts unread inbox messages and separately
starred mail across folders using calendar-day filters spanning yesterday and today (UTC date strings; provider
boundaries may differ). Calendar counts timed busy events in the next 24 hours including ongoing ones and
shows minutes to the next start, excluding all-day, cancelled and self-declined events. This is not a free/busy
guarantee. No Google text or counts go to Ruby snapshots, training, models, routine briefs, memory or delivery
through this command. Ruby refuses zero-retention, mixed or unknown requirements. Hermes and installed hooks
can observe connector calls and results; use only a trusted profile. The scanner excludes sessions with marked
restricted messages where metadata is present; this cannot retroactively remove copies or detect unmarked text.

## Google: proactive brief (Beta 4, opt-in, off by default)

Installing or upgrading Ruby does not turn this on, and Ruby never turns it on by itself. Nothing reads Gmail
or Google Calendar for it until you create `google_brief.json` yourself with `"enabled": true`. It is a separate
path from `collectors.json`: leave restricted Google accounts out of `collectors.json`, where the normal reader
keeps refusing them.

What it shows: a short brief built from fixed sentences filled in with counts only. For example: how many
unread, urgent, reply-needed and important messages; how many timed events your primary calendar has in the next
24 hours, minutes to the next one, overlaps, and a preparation checklist for the next meeting, review, interview,
travel or presentation. Counts at the reader's ceiling are shown as "500+". It never shows a subject, sender,
event title, time, date, link or ID, and it never sends,
drafts, marks as read, changes or schedules anything for you.

1. Use a private, trusted named profile (absolute `HERMES_HOME`, Ruby data in its `workspace`). Connect the
   Google accounts in Hermes Connections and give each an alias. An alias may not be a profile name.
2. Create `<workspace>/google_brief.json` and make it readable by you only (`chmod 600`):

   ```json
   {"enabled": true, "mail": "my-mail", "calendar": "my-calendar", "lane": "personal",
    "inference": false, "delivery": false}
   ```

   - `mail` / `calendar`: your aliases. Leave one out to use only the other; at least one is required.
   - `lane`: required, `personal`, `business` or `work`. A missing or unknown lane is refused, never guessed.
     `work` and `business` show scheduled lines only in Ruby's weekday band.
   - `enabled`, `inference`, `delivery`: true or false. Each is false when left out.
   - Any other key, a group- or world-readable file, a symlink, or an alias that names a profile is refused.
3. Check it once in a private terminal, from `core/`, with that profile's Hermes Python:

   ```sh
   python -B -m ruby.private_watch --brief
   ```

4. Scheduled lines (optional): set `"delivery": true` and keep a second private terminal open with

   ```sh
   python -B -m ruby.private_watch --companion
   ```

   Ruby's existing tick then shows the morning brief, midday and wrap-up at your rhythm times, plus at most
   one time-sensitive nudge per 30 minutes, in that terminal only. The brief, midday and wrap-up are each tried
   once a day and never count against the nudge limit. Ruby must be in pilot mode, and its jobs must
   be running. Nothing is shown during quiet hours, do-not-disturb, a pause, HOLD or STOP. No cron, service or
   sender change is needed. If no companion is open, nothing is read.

To turn it off, set `"enabled": false` or delete the file. You can also delete `<workspace>/google_private/`.
It holds only the names of the slots tried today.

Limits:
- Every Google page must carry no data-use requirement or exactly `no_training`; anything else stops the whole
  brief. When a configured account fails, the brief is not shown at all. A missing calendar is never reported as
  free time, and the ordinary morning brief then says it couldn't check everything instead of "clear day".
- Only the primary calendar for the next 24 hours is read. Focus-time and prep-block hints say other calendars
  were not checked. All-day events are not counted, so the brief says "no timed events", never "no events". A
  focus window is suggested only when the single event in the next 24 hours is the next one, so a meeting that is
  already under way is never called free time. Minutes to the next event are measured when the calendar is read,
  after Ruby's ordinary brief has finished. Day Driver placement and replies pause with this calendar enabled because its busy times stay private.
- Gmail is read as message IDs only (unread inbox, drafts, spam and trash excluded), using Gmail search on its
  own side for stars, importance, categories and fixed subject phrases. Counts are estimates of attention, not
  a guarantee. Event titles of non-private events are sorted into fixed prep kinds in memory and then dropped.
- Output goes only to you: your terminal, never Telegram, iMessage, Ruby's database, snapshots, model prompts,
  logs, feedback or learning. Terminal scrollback or screen recording can keep it. Any process running as your
  user could read the companion pipe. A line handed to the companion is not proof you saw it, and a missed line
  is never retried. The same urgent mail can be nudged again in a later 30-minute window (at most 30 nudge
  windows a day, which covers Ruby's default 08:00-23:00 hours; with longer custom hours the latest windows of the
  day are skipped once 30 are used). The brief and the companion need macOS or Linux. On Windows Ruby cannot
  check that `google_brief.json` is readable by you alone, so `--brief`, `--companion` and the scheduled lines
  are refused there and nothing is read; the ordinary brief keeps running and does not call the day clear while
  the file exists.
- Do not run these commands through an agent, a screen logger or cron. Hermes and its hooks can observe
  connector calls.
- `inference: true` lets a model reorder the suggested actions; it never writes text you see. It is never used
  for the `work` lane. The request carries only fixed action names, with no counts or Google text, goes only to
  the Nous Portal with no-training and zero-retention required, is tried once, and falls back to the fixed
  order on any failure. To opt in, set `RUBY_GOOGLE_RANK_MODEL` to your supported Nous model ID and
  store the dedicated token in the named profile's `google-rank.token` file (POSIX owner only, mode 0600,
  outside the workspace). Never put it in the environment or JSON. Without both values the order stays fixed.
  Hosted inference can incur charges. The private calendar also pauses Max resets and free-evening claims.
  Check `rubyctl.py dayplan status` for the pause reason.
- Read-only checks with connected demo accounts verified Gmail, Calendar and combined brief composition.
  Scheduled delivery and optional model ranking were tested offline only.

## Ordinary readers (unrestricted responses only)

Use an existing Hermes connection instead of installing Almanac for Google Calendar. No source is enabled by
this change. Start with a separate practice profile, jobs paused, and no live action grants. In Hermes Connections,
connect only the accounts you intend that profile to use and give each an explicit alias. Verify the alias and
profile before enabling scheduled reads. A hosted read sends a query through the Hermes connector service;
practice mode prevents delivery, not reads. Provider limits and charges may apply. Never put tokens in this file.

In the Ruby data directory, merge only the sections you need into `collectors.json`. Replace each example alias
with your own. Keep existing workspace protections. Use one provider per section; do not mix in local paths,
project mappings, API keys or travel settings. Leave a source out if you do not want to use it.

```json
{
  "mail": {"provider":"hermes", "account":"my-mail", "connector_lane":"work"},
  "calendar": {"provider":"hermes", "account":"my-calendar", "connector_lane":"work"},
  "todoist": {"provider":"hermes", "account":"my-tasks", "connector_lane":"work"},
  "timeouts_s": {"mail":30, "calendar":35, "todoist":30}
}
```

The lane applies to the entire account. Choose `work` for mixed or sensitive data (no Telegram fallback),
`personal` or `business` only if appropriate for every item. Use aliases of 1–32 lowercase letters, digits or
hyphens starting with a letter or digit. Hosted sources count as production inputs, not demo fixtures.

- Gmail reads unread inbox metadata including subjects, not bodies, attachments or drafts. The provider may omit
  individual messages; absence is not proof an inbox is empty. No label or read-state changes.
- Google Calendar reads the primary calendar including recurring occurrences. There is no Apple location scan or
  travel lookup. Private event titles and locations are omitted. Incomplete calendar coverage skips the tick;
  missing events must not be interpreted as free time.
- Todoist reads tasks in the configured time window. Connector tasks cannot be rescheduled through the direct API.
  Existing API setups remain separate. Changing a reader does not revoke existing grants or cancel pending actions.

Reads require a compatible Hermes host with connections enabled, the correct HERMES_HOME and an already connected
alias. A missing alias or lane, or an invalid configuration, stops the entire scheduled check before collection.
For a valid configuration, a missing host, wrong account, restricted data-use requirements or a timeout mean
unavailable coverage for that source. Calendar failure also holds the entire check.
There is no automatic sign-in, account switch or fallback to a different reader. Check coverage before relying on
briefs. To revert, restore the prior sections or remove the new ones; disconnect separately in Hermes if desired.
Use a named profile with an absolute `HERMES_HOME` (not the default root) and its own `workspace`.
Blank or ambiguous homes are refused (`profile_unbound`); a different data directory gives `profile_mismatch`.
Each tool has its own slot. A timed-out request may keep that slot until Hermes finishes; a second request to
that tool may report `transport_busy`. Other tools can proceed independently.

Google Calendar drops invitations marked declined by you. Ruby checks only the attendee self flag and response,
not addresses. Privacy filtering follows the event's explicit visibility, not calendar-wide defaults: default
visibility can include titles and locations. Choose the lane accordingly. Local mail triage refuses hosted mail
(`mail_reader_hosted`). Switching between direct and hosted Todoist does not prove old tasks completed;
the inactive reader's commitments, follow-ups, markers and planned blocks stay open rather than being
marked complete by the switch. Removing a reader does not erase previously stored records.
A read-only Todoist check used an existing connection. Fresh sign-in was not tested. Offline tests use synthetic replies
and a loopback gateway.
