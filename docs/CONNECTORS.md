# Hosted readers (experimental)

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
Provider payloads and sign-in have not been validated with live accounts. Offline tests use synthetic replies
and a loopback gateway.
