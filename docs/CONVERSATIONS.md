# Conversation choices

Ruby reads only saved conversations involving a Hermes assistant. It never changes the source conversations.

## Choose what is read

In Ruby Controls, open **Setup → Conversations**. The all-app direct-chat mode is on for genuinely new installs.
Existing `scan.json` files and unconfigured upgrades are kept exactly as they were until you save a choice. Installation
still leaves Ruby's jobs paused, and the existing model, privacy firewall and platform read requirements still apply.

- With the new choice on, any app's saved `dm` chats qualify. There is no platform allowlist to maintain. Native local
  surfaces may omit the chat type; an unknown app may not. Unknown chat types are skipped.
- Turn any shown app off, or enter the saved app name to exclude one before it appears. App switches are global across
  configured profiles, not permissions to send messages. The app list comes from settings and the latest bounded scan;
  it is not a live inventory of every installed connector.
- Turn a configured profile off to stop its conversations and memory notes. WORK roles stay WORK and local-only.
  Extra profiles are declared in `extra_stores` with an existing profile name and `personal` or `business` lane; in the
  new mode `sources` may be omitted. A profile disabled by an older `enabled:false` entry cannot be enabled here.
- Review and confirm changes. An older Ruby without the addendum keeps its old pages; the Conversations block is hidden.
  A damaged settings file is reported as unknown, never as Off. Saves check the revision and preserve all unrelated
  values. The new choice applies to the next scan, not one already in progress; previously learned items are not erased.

Example field in `scan.json` (fictional app and profile):

```json
"conversations": {
  "mode": "direct",
  "apps": {"future_app": false},
  "profiles": {"helper": false}
}
```

Without this field, the old source list and group flags are unchanged. Returning to `mode: legacy` restores those
reading rules while keeping explicit app/profile exclusions. New choices get separate progress keys in Ruby's existing
scan-state table. Each unseen scope starts within the existing lookback (7 days by default, configurable up to 30),
minimum message age and message/character limits. Returning to a previously used scope resumes it. Scope changes can
reread recent chats from still-enabled apps as well; they cannot dump months of history in one request. No numbered
store migration is added. Older Ruby refuses a `scan.json` containing the new field: restore the saved old settings
before rolling Ruby back. The extra progress keys themselves do not prevent an older Ruby opening its store.

## Groups: only the messages Hermes saved as yours

Hermes keeps one admission record for every chat message it accepts (the `session_admissions` table in the same
`state.db`). The record names the real sender: app, chat, user id and whether it is a bot. In direct mode Ruby reads a
group, channel or thread message only when exactly one such record matches it (the same message id and conversation,
the same app and chat, not a bot) and that sender is you. "You" is the one user id that your direct chats with the
assistant in the same app and profile show. Ruby then reads the text from that record, which is exactly what the
sender sent: not the `[Name]` label, the channel's recent history or the quoted reply that Hermes adds to the saved
row. An assistant reply is read only when the last message before it was one of yours.

Everything else in a group is skipped and counted: messages from other people, messages from bots, messages saved
without a matching record, and records that are missing, appear twice or disagree with the message. This also covers
someone joining later and a conversation another member started that was later moved to you with `/resume`: each
message keeps the sender Hermes recorded when it arrived. Messages saved before your Hermes kept these records have
no sender and are skipped. A voice note or file with no typed text is not read from a group.

What Controls shows for skipped group messages:

- **Written by someone else, or saved without who wrote them.**
- **No direct chat to match you with.** Send the assistant one direct message in that app (same profile). Ruby
  then knows your id there and reads your group messages from the next scan, within the usual lookback.
- **Several people chat with the assistant directly in that app.** Ruby cannot tell which of them is you, so it
  reads no group messages from that app in that profile. Direct chats are read as before.
- **Hermes does not save senders in a form Ruby knows** (an older Hermes without the records, or a changed record
  format). Groups are skipped; direct chats keep working.

Text you forward or paste into a chat counts as yours, in a group as in a direct chat, because Hermes does not save
who first wrote it. Ruby never decides who wrote a message from a name, a label or the fact that nobody else has
spoken. It only reads these records; it keeps nothing of them.

Automated sources (cron, background, subagent, assistant-to-assistant and webhooks) stay skipped. The older explicit
extra-store `cron` choice remains supported for assistant briefing text only. This page cannot broaden it.

## Counts and privacy

Controls shows fixed reasons and per-profile counts from the most recent scan record. These are distinct conversations
within that bounded pass, not lifetime totals. A conversation can be counted again when later messages are scanned.
Raw text, titles, member names, member IDs and session IDs are never included in that view. A legacy scan without a
count report says so; no report is not evidence that nothing was skipped. Off profiles are not opened or counted.
Restricted-data sessions remain excluded by the existing rule before selection; these are not included in the new
conversation-reason counts. All existing quote, notice, skill, repeat, self-ingestion, privacy and volume rules remain.

## Verification boundary

Invented SQLite stores in the real Hermes schema, real offline bridge/backend routes and UI tests cover direct and
unknown apps, configured extra profiles, groups with only you, shared groups and threads, unlabelled messages, a later
join, `/resume`, bots, missing or contradicting records, several direct-chat people, automation, upgraded settings and
bounded scope changes. One probe writes a shared group through Hermes' own writers and reads it back with Ruby.
Finding your own group messages was also checked on a real Hermes store, by counting only. A scheduled scan of real
chats with a model, and native Windows and Linux runs, were not tested. Existing WAL observer limitations still apply.
