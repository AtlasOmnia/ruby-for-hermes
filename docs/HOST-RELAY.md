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
   inside its answer window, once, up to the answer length limit). Approval and other authority-bearing control or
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
(open asked question, non-WORK lane, inside its answer window, once, up to the answer length limit). Approval and other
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
