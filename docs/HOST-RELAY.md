# Host-mediated relay (opt-in)

Ruby can hand a prepared message to a trusted parent assistant that already has a private conversation with the
owner. Ruby prepares the message, the parent host delivers it and reports the receipt, and replies are bound to the
original delivery. Ruby needs no messaging credentials, bot account or additional service of its own.

The relay is **opt-in through `rubyctl relay`**. It is off unless configured; existing standalone delivery paths
(Telegram, iMessage, Hermes home-channel notifications and Controls) are unchanged when no relay is configured. Enabling
the relay takes ownership of Ruby's `messages` role, so it cannot run beside native notices (`native-notices.json`) or
a saved private-channel choice. `rubyctl relay disconnect` removes the relay and makes the other message paths
available again. `rubyctl relay disable` stops handoffs.
While a relay is configured, including after `disable`, Ruby's other message paths stay held.

**Windows:** Use a private Ruby data folder with a restrictive access control list (ACL) that new files inherit. Ruby checks these permissions but does not change them automatically.

Run the example commands from the repository root (the parent of `core/`), using the Hermes Python that runs Ruby
and adding `--hermes-home <root>` for a non-default Hermes home:

```sh
export HERMES_PY="$HOME/.hermes/hermes-agent/venv/bin/python"
```

## Through your main assistant (Ruby Controls)

If your main assistant is another Hermes profile on this computer, Ruby ships a ready-made plugin for it,
`ruby_relay`. You set it up in Ruby Controls on the **Speak through your main assistant** card:

1. Choose the assistant (a Hermes profile on this computer) from the list.
2. Press **Install the Ruby plugin in …**. This copies `plugins/ruby_relay` into that profile and runs
   `hermes plugins enable ruby_relay` there. Nothing is written to another profile without this step. Restart that
   assistant so it loads the plugin. **Remove the Ruby plugin** disables and deletes it again.
3. Choose its private chat from the list (by name, from that assistant's own chat list) and press **Send a test
   message**. Reply to the test message in that chat. Your reply tells Ruby who you are: Hermes' verified sender
   for that platform. Ruby stores the chat and the person only as digests.
4. Press **Turn on**. Ruby names the way your messages went before (for example "Ruby's own Telegram chat") and asks
   you to confirm.

What the plugin does:

- Before every message, the test message included, it asks the chat service itself, with the assistant's own
  account, whether the chat is still private: Telegram must say `private` with the confirmed chat; Discord a direct
  message with exactly one person who is not a bot, the confirmed person; Matrix exactly two members, the assistant
  and the confirmed person, in a room without encryption while the assistant's Matrix encryption (`MATRIX_E2EE_MODE`)
  is `off`. If the answer is missing, says group, or names someone else, nothing is sent, Ruby counts the message as
  not sent, and Controls says why. Ruby never sends it elsewhere instead. A chat the assistant's chat list now calls a
  group is refused without asking. The check runs only when there is something to deliver, beside the gateway.
- That check can take seconds, so right after it, and directly before the send, the plugin asks Ruby once more about
  that one message. Ruby says yes only if nothing changed since the plugin took it: the same assistant, relay setup,
  chat and person (for the test message, the same pairing); no Pause or STOP; Ruby's mode and, if approvals through
  the assistant were on, approvals still on; for day plans, Max support and Ruby's other own messages, your hours,
  do not disturb and busy times still allow it now (a confirmation of what you just did does not wait for them); and
  at least 30 seconds left before the message's own deadline
  (`deliver_by`), the time Hermes' Discord sender gives a whole send (its Matrix sender allows one message 45 seconds,
  so a slow Matrix message can still arrive after that deadline). Ruby records her yes first and then reads
  all of this again before she answers, so a Pause that finishes while she is recording it wins. Otherwise, or if Ruby does not answer, the
  message is not sent and never sent later, and Controls says why when it would not be obvious ("too late" or "could
  not ask Ruby"). The plugin then checks that deadline itself and sends with nothing slow in between. A message Ruby
  cleared in time whose receipt comes after `deliver_by` is recorded as sent, not late, and does not stop Ruby; the
  terminal relay below keeps its rule. One race is left: a change that lands in the moment between
  Ruby's answer and the end of that send comes too late for that one message, which may still arrive. Every later
  message follows the change. If it was a Pause and the message was a suggestion, Ruby records that it went out during
  a pause and stops sending until you look, as before; a day plan, check-in, brief or confirmation is recorded as sent.
- Only Telegram, Discord and unencrypted Matrix private chats work. Other chat services are not offered and are
  refused. Each message gets at most one attempt on the chat service: on Telegram one plain message through Hermes'
  own connection settings (Hermes' usual Telegram sender repeats a message after a Telegram server error, which can
  post it twice, so the relay does not use it); on Discord and Matrix Hermes' own sender, which repeats only a message
  the service refused for sending too fast. A message longer than one Telegram message (4096 characters) is not sent.
- It delivers Ruby's exact text, each message starting with `Ruby:`, and tells Ruby the platform's message ID. It
  runs only inside that assistant's gateway and reaches Ruby through Ruby's own profile. Ruby's code never runs in
  the assistant's process.
- One Hermes process often serves several profiles. Each profile loads its own copy of the plugin. Each copy works
  only for its own profile: it sends with that profile's own account and settings, and only to that profile's chats.
  Only the assistant you chose in Controls is handed Ruby's messages. A message in another assistant's chat is never
  Ruby's, even when it has the same chat and message IDs.
- While nothing is set up for that assistant, the plugin only checks one small file in Ruby's folder. It starts no
  program until you send the test message, and it goes quiet again after **Turn off**.
- Ruby's check of a reply runs beside the gateway, not in its way: other chats go on while Ruby answers.
- A message is Ruby's only when it replies to one of Ruby's messages, or when it is exactly an answer Ruby's one
  waiting message accepts (for example `go` for a day plan or a suggested change, `yes` for a question). Ruby handles
  those, and the assistant's model never sees them. Every other message reaches the assistant unchanged. If two Ruby
  messages are waiting, an unquoted answer stays with the assistant: reply to the message itself.
- Hermes may split a long message into several parts. A reply to any part counts as a reply to the message.
- Ruby acts on a reply only when the confirmed person wrote it in the confirmed private chat, within 15 minutes.
  Ruby refuses a reply from anyone else, from a group, written by the assistant or another bot, forwarded or edited,
  and counts a repeated update once. The plugin has no tools or commands, so the assistant can't approve anything.
- Each message is sent, not sent, or unknown. Unknown means the assistant took the message but Ruby never got a
  receipt, or the send failed after a part of it arrived. It may have arrived, and Ruby never hands it over again. A
  reply to a part of an unknown message changes nothing. If the assistant stops checking for more than 90 seconds,
  Controls says it is off. Ruby then sends no day plans or support messages and doesn't count them as sent.
- Day plans and Max support run through the relay once it has a confirmed person and chat. Quiet hours, daily
  limits and Pause Ruby still apply on Ruby's side: a message waiting while Ruby is paused is not sent later. Your own
  words work as they do in Ruby's Telegram chat: `done`, `later`, a rating, an answer to a question.
- Work and local-only items never go through the relay. They are left out item by item, so the personal part of a
  message still goes.
- Turning it on is refused while the alert, a saved private channel or a Full messages choice is set up. Disconnect
  those first. **Turn off** names the earlier way. After you confirm, Ruby restores exactly that way. If you had
  turned messages off before, or that way has changed since, Ruby restores nothing and holds messages until you
  choose a way.

### Approving changes through your assistant (off by default)

Some of Ruby's suggestions change something when you reply `go` (for example moving a task to another day), and some
offer `undo` or numbered choices. These changes are made by `ruby-hands`, which acts only on a reply from a chat and
person listed in its own settings file (`hands.json`, `grant_source`).

Until you allow approvals through your assistant, Ruby sends only the plain suggestion there, without the `go` line,
and nothing it sends there can change anything. Web lookups are never offered there.

Day plans offer calendar blocks through your assistant only for your Ruby calendar: the optional `ruby-calendar`
profile from [Ruby's calendar setup](CALENDAR.md), holding the calendar your day plan uses, with approvals allowed
(below). Allowing approvals then also adds one entry for exactly this chat and this person to that profile's
`calendar.json` (`grant_sources`), and the confirmation says so. Ruby checks that the entry is there when it sends the
plan and again when you reply `go`. A plan sent before you allowed approvals keeps its no-calendar form.

In every other case (no Ruby calendar, your own calendar tool, approvals off, or the entry removed) the plan message
has no calendar line, and `go` accepts the plan without adding anything to your calendar. Ruby says so and checks in
at each block. Ruby never writes to another calendar tool's settings.

To allow them, press **Allow approvals from …** on the card and confirm. This is refused while the Hermes folder,
its `profiles` folder or its `state` folder can be changed by other users of this computer (the same check as Ruby's
calendar setup); Controls names the folder, and Ruby changes no folder's permissions. While one of them is like that,
an entry already added is not used, and **Stop approvals** still removes it. Ruby then adds one entry to `ruby-hands`'
`hands.json` for exactly this chat and this person. The entry holds only Ruby's own codes for them, never the chat's
or the person's IDs, and no other entry is changed. From then on, your replies there work as they do in Ruby's own
chat: the same words, time limits, daily limits, confirmations, expiry, repeated-update rules, pause (HOLD) and stop.
Ruby reports the outcome there too, and `undo` to it works there.

**Stop approvals**, or **Turn off** for the whole relay, removes exactly those entries again (the one in `hands.json`
and, if it was added, the one in your Ruby calendar profile). If you remove an entry yourself, Controls says so: without
the `hands.json` entry nothing can be approved there, and without the calendar entry day plans there add nothing to your
calendar, until you allow approvals again. If Ruby could write only one of the two, Controls says which part is on, and
you can press **Stop approvals** again until both are gone. If **Turn off** could not remove one of them, Ruby keeps a
note of exactly that entry (it allows nothing) and Controls says what is left; **Remove Ruby's leftover entries** on the
card tries again and touches no other entry. A relay set
up in a terminal (`rubyctl relay enable`, below) has no confirmed person and approves nothing, as before.

### What this does not protect against

The assistant has no tool that reaches Ruby. But Ruby's entry for the plugin is a local program
(`python -m ruby.relay_cli` in Ruby's profile), and Ruby cannot tell who started it. Any program running as the same
computer user can start it too, including an assistant that is allowed to run terminal commands. Such a program can
send Ruby what looks like your reply. There is no cheap protection against this: a secret held by the plugin sits in
files and memory that the same user can read. If one of your assistants may run terminal commands, keep approvals
through your assistant off, or do not use the relay.

An older Ruby reads the same relay file unchanged and keeps holding its other message paths. It ignores the entry in
`hands.json`'s list; turn approvals off before going back to an older Ruby.

## How the host integration works

1. **Choose a private destination and digest it.** The host selects a stable private conversation it controls,
   computes a SHA-256 digest of an opaque identifier for that destination, and keeps the destination itself local.
   Ruby stores only the digest. The digest is the host's attestation: Ruby cannot verify where the host delivers, so
   enabling the relay asserts that the destination is the owner's private conversation.
2. **Enable the relay in two steps.** `rubyctl relay enable` previews a 12-hex confirmation code and writes nothing;
   repeating the same command with `--confirm CODE` enables it. Each enable or re-point creates a higher generation, so
   older handoffs lapse as `target_changed`. Save the **generation returned by the confirmed enable** alongside
   that exact destination. Never refresh it from `status` in a poll loop: a later selection may belong to another
   conversation. Reconfigure the host explicitly when changing destinations.
3. **Take pending handoffs and deliver them.** The host polls `rubyctl relay take --generation N` (at most `--limit 8`, default 1).
   A limit outside 1 to 8 is refused with `{"error": "invalid_limit"}` and exit status 1, and nothing is taken.
   Missing generations are refused (`generation_required`). A generation that is not the current one (the relay was
   re-pointed or set up again since you saved it) is refused with `{"error": "generation_mismatch"}` and exit status 1,
   and nothing is taken. Treat it as "stop delivering", not as "nothing to send": read `rubyctl relay status` and
   reconfigure the host explicitly for the destination that the new generation belongs to; do not just adopt the new
   number. An empty `{"handoffs": []}` with exit status 0 means nothing can be handed off right now: there is nothing to
   send, or the relay is off or disabled, or its state cannot be read (for example after a copy or restore widened the
   state file's permissions), or Ruby cannot open its relay ledger (`host-relay.sqlite3` is a link, not a file, or
   readable by others). `rubyctl relay status` tells which (`state` is `active`, `disabled`, `off` or `invalid`; an
   unusable state file or ledger reads `invalid`); poll again later. If `host-relay.sqlite3` is readable by others, run
   `chmod 600` on it first: `disable` and `disconnect` refuse with `unsafe_storage` until then. A ledger that is busy at that moment (another Ruby
   command is writing it) or damaged inside also answers `[]` while status stays `active`. Check each item's
   `generation` against the saved destination before sending. Each item also has `ref`, `tag`, `text`, `expires_at` and `deliver_by`. `take` is the only command that returns
   message text, and a handoff is returned only once. The host must deliver promptly, before `deliver_by` (10 minutes after `take`
   or the offer's expiry, whichever comes first), or decline. Every Ruby send gate (mode, HOLD, quiet hours/DND, budget, duplicate, WORK
   taint, validator and expiry) still runs before a handoff is available.
4. **Report the outcome once.**
   - `confirm` with platform message ID(s) (`--message-id ID ...`) or a positive host acknowledgement without an ID
     (`--evidence host_ack`), plus optionally `--delivered-at ISO8601`. A delivery **at or after** `deliver_by` (no clock grace), or during a HOLD, is recorded truthfully as late/held and trips a safety stop (`relay_late` / `hold_violation`); it is
     never treated as a normal receipt.
   - `decline` with a fixed lower-snake `--reason CODE` when the host decided not to deliver (known not sent). This
     expires the offer and releases the budget slot. A handoff cannot be confirmed after it is declined or expired.
   - A taken handoff that is neither confirmed nor declined before two hours from **take**, not from the earlier attempt, becomes `relay:unconfirmed` (see
     **Uncertain delivery** below). At that cutoff neither report is accepted, even without a prior poll. History
     also settles timed-out handoffs across generations, including when disabled. No receipt is invented.
5. **Feed back authenticated replies.** The host authenticates that a reply came from the owner in the bound private
   conversation and binds it to the exact message it delivered. Pass the reply text on stdin to
   `rubyctl relay feedback` with the replied-to platform ID (`--reply-to`) and a unique inbound reply ID
   (`--inbound-id`). With `--ref delivery:N`, an unanchored confirmed delivery adopts `--reply-to` as its anchor; an
   already-anchored delivery must match it. Ruby's existing reply rating vocabulary (for example `👍`, `👎`,
   `too much`, or a short explicit assessment such as `that was helpful`) becomes a feedback label. Supported handling
   markers such as `on it` and `done` are recorded as handling state without granting action authority. Replies to
   open questions can be recorded as answers under the existing restrictions (open asked question, non-WORK lane,
   inside its answer window, up to the answer length limit; clear corrections must be bound to the same delivery). Approval and other authority-bearing control or
   consent words return `no_authority`; echo, replay, mismatch and replies received more than seven days after the original delivery attempt are refused.

`rubyctl relay status` returns state, host label, platform and generation, never the target digest. `rubyctl relay
history --days 7` returns the content-free lifecycle (`pending`, `taken`, `delivered`, `declined`, `lapsed`,
`unconfirmed`) and any feedback label, never message text. State files are owner-only.

## Fictional worked example

The names, IDs, digest and message below are invented. Assume the host has already installed Ruby and has a private
conversation in which it can deliver text as message ID `msg-1042` and receive replies.

### 1. Enable

```sh
HERMES_PY="$HOME/.hermes/hermes-agent/venv/bin/python"
TARGET_DIGEST=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef

# Preview: writes nothing, prints a confirm_relay code.
"$HERMES_PY" core/rubyctl.py relay enable \
  --host assistant --platform chat --target-digest "$TARGET_DIGEST"

# Confirm with the code from the previous JSON output.
"$HERMES_PY" core/rubyctl.py relay enable \
  --host assistant --platform chat --target-digest "$TARGET_DIGEST" --confirm 0123456789ab
```

`rubyctl relay status` now reports `{"state": "active", ...}`; the destination and digest are not shown.

### 2. Take and deliver, then confirm

```sh
"$HERMES_PY" core/rubyctl.py relay take --generation 1 --limit 1  # assume confirmed enable returned generation 1
```

Example output:

```json
{"handoffs": [{"deliver_by": "2026-12-20T08:11:00+00:00", "expires_at": "2026-12-20T08:30:00+00:00", "generation": 1, "ref": "delivery:12", "tag": "H42", "text": "Morning brief: the fictional library book is due today."}]}
```

The host delivers that text in its own conversation before `deliver_by` and reports what it actually received:

```sh
# Delivered as platform message msg-1042 at 08:03:10 UTC.
"$HERMES_PY" core/rubyctl.py relay confirm \
  --ref delivery:12 --message-id msg-1042 --delivered-at 2026-12-20T08:03:10+00:00
```

If the host's delivery layer positively acknowledged the send but returned no message ID, use
`--evidence host_ack` instead of `--message-id`. The first bound reply may then adopt its platform message ID as the
anchor. If the host decides not to deliver, it must release the handoff explicitly:

```sh
"$HERMES_PY" core/rubyctl.py relay decline --ref delivery:12 --reason quiet_time
```

### 3. Authenticated reply feedback

The host receives a reply from the owner in its private conversation, verifies the sender and that the reply targets
`msg-1042`, then passes the text on stdin:

```sh
printf '%s' '👍' | "$HERMES_PY" core/rubyctl.py relay feedback \
  --reply-to msg-1042 --inbound-id reply-9001
```

The reply is accepted at most once per inbound ID and bound to Ruby's own confirmed delivery. A supported rating
labels the delivery. Supported handling markers such as `on it` and `done` are recorded as handling state without
granting action authority. A reply to an open question can be recorded as its answer under the existing restrictions
(open asked question, non-WORK lane, inside its answer window, up to the answer length limit; clear corrections must be bound to the same delivery). Approval and other
authority-bearing control or consent words (for example `approve`, `go`, `undo`, `stop`) are refused with
`no_authority` even on open questions, without recording a fact or consuming the answer slot. Plain `yes` and `no`
can answer an open question; handling markers remain markers. Outside questions arbitrary text is `not_feedback`; an unknown reply target is `no_receipt`. If the host bound the reply
to its delivery itself, it may also pass `--ref delivery:12`; the reply must match any existing anchor.

### 4. Uncertain delivery and lifecycle

- **Ambiguous or lost receipt.** If the host sent the message but cannot prove whether it arrived, or lost the
  delivery result, it must not invent a receipt or confirm a guess. Do not decline either if the message may have been
  delivered. Leave the handoff unreported: it becomes `relay:unconfirmed` after the confirmation window, keeps its
  budget slot, has no receipt, and cannot be bound to feedback. Do not take or send that item again. Check
  `rubyctl relay history` to see its state.
- **Known not sent.** If delivery definitely did not happen (for example quiet hours, already covered, or transport
  refused before sending), call `decline` with a reason code. Ruby records it as not sent and releases the budget slot.
- **Paused or removed relay.** `disable` lapses pending handoffs (known not sent) and leaves taken ones to lapse; it
  cannot return to an older message channel by itself. `disconnect` additionally turns taken handoffs into
  `relay:unconfirmed`, removes the state file and frees the `messages` role; existing standalone paths can then be
  selected again. `rubyctl uninstall` disconnects the relay before archiving.

## Standalone behaviour and limits

- Tested offline with synthetic fixtures and a simulated host. No live parent assistant or chat platform was part of those runs.
  The `ruby_relay` plugin was tested with the installed Hermes plugin loader and its gateway hooks, with a stand-in
  platform send and stand-in answers to its private-chat check. It has not been tested with a real assistant, a real
  chat or a real Telegram, Discord or Matrix account.
- When no relay is configured (never enabled, or disconnected), Ruby's existing standalone delivery mechanisms and their behaviour are unchanged; the
  relay adds no requirement for a bot token, chat ID, messaging service or extra process inside Ruby.
- The host owns delivery and authentication. Ruby cannot verify the destination behind the digest or that the host
  authenticated a reply; binding a reply still requires a confirmed relay receipt, exact anchor match and an unused
  inbound ID.
- The relay accepts personal-lane offers without a proposal, questions and Daily Rhythm messages only;
  WORK-tainted Rhythm content is never relayed. It never grants action authority.
- A host must deliver before `deliver_by` (or decline) and must respect Ruby's HOLD and confirmation window. A late or
  held confirmation is recorded truthfully and triggers Ruby's existing safety stop.
- While configured, Ruby retains HOLD start/end times in the private relay ledger so a delayed receipt is checked
  against the pause at delivery, not the state at confirmation. A continuous pause includes replacement stops and
  ends at resume or when Ruby lifts the expired HOLD. Use Controls, phone resume or `rubyctl unhold`; a journal
  failure should be repaired before retrying the lift. Manually deleting or replacing HOLD bypasses that history.
