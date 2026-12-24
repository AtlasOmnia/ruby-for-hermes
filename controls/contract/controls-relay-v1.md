# ruby-relay-assistant/v1 — Controls addendum

Optional and independent of the frozen Controls v1-v4 contracts and of ruby-work-channels/v1.
`describe-relay` returns ok, contract, contract_sha256. Only a matching addendum enables the
optional `/relay` route and the "Speak through your main assistant" card. Older Controls never
requests it; older Ruby answers unknown_command and the card is absent.

`relay` accepts exactly one object:
- {op: status} returns contract, assistants, pairing, relay, full_text_selected, excluded. relay.approvals is
  none, off, on, hands_missing or left; relay.calendar is none, not_set_up, off, on, missing or left (left: the
  choice is off but an entry is still listed; approvals off removes it again); relay.approvals_blocked is a fixed
  relay:* code or null. relay.refused and pairing.reason are the assistant plugin's last refusal before a send, or
  null: not_private, other_person, no_proof, matrix_encrypted, unsupported_platform, too_long, chat_unknown,
  late (no longer time to send after the plugin's last check) or check_failed (Ruby's last answer missing).
  relay.cleanup lists what a Turn off left behind (hands, calendar), else [].
- {op: install, profile} copies the ruby_relay plugin into that profile and enables it there.
- {op: uninstall, profile} disables and removes it (refused while the relay uses that profile).
- {op: pair, profile, platform, chat} queues one test message for that private chat.
- {op: on} names the earlier way and returns a confirm code; {op: on, confirm} turns it on.
- {op: off} names the earlier way and returns a confirm code; {op: off, confirm} turns it off.
- {op: approvals, on} (on is true or false) says what changes and returns a confirm code;
  {op: approvals, on, confirm} applies it. Off by default and only with a confirmed person. After a Turn off
  that left an entry, {op: approvals, on: false} (and {op: off}) removes exactly the recorded entries again and
  returns cleanup: what is still left.

An assistant is another Hermes profile on this computer (never ruby). Chats are that profile's
private Telegram, Discord and Matrix chats from its Hermes channel directory, by name; chat is an
opaque digest. Before every message (the test message too) the plugin proves from the chat service,
with the assistant's own account, that the chat is private with exactly the confirmed person (Matrix:
two members and no encryption); otherwise nothing is sent and the reason is reported. The person is
learned only from Hermes' verified sender of the reply to the test message. The browser sends no
identity, id, path or capability. The backend adds the authenticated target_profile guard to every
POST and removes it before dispatch. Errors expose fixed relay:* codes only. POST never retries.

Nothing is written to another profile except by install and uninstall, and by approvals: on adds one
grant_source entry to ruby-hands' hands.json naming only this relay's chat and person (pointers) and,
when Ruby's own calendar profile (ruby-calendar, from Ruby's calendar setup) holds the day plan's
calendar, one grant_sources entry with the same two pointers to its calendar.json, by that profile's
own owner-only save (the preview says so and its confirm code covers it). Approvals off and turning
the relay off remove exactly those entries and report each one (hands_entry_removed and, when that
calendar profile has settings, calendar_entry_removed). Turning on is refused beside
native notices, a saved private channel or a full-text selection: disconnect those first. Turning
off restores exactly the earlier way after confirmation, or holds when it was off or has changed.
Work and local-only items never go through the relay. The schema version is unchanged; the relay
keeps its own ledger tables and host-relay.json keeps its exact format.
