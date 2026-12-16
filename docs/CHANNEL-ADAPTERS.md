# Private channel adapters (Beta 6, unshipped)

Status: library code and synthetic tests only. Nothing in Ruby calls it yet, and Telegram and iMessage delivery are
unchanged. It ships only after the parent has wired setup, sender and feedback, and has exercised them.

## What it is

`ruby.channel_adapter` is a **final-mile** adapter. It delivers one Ruby text to one private personal chat
through a Hermes gateway capability that the host supplies. It runs after every existing gate: lane validator, HOLD,
mode, quiet hours, global budget, `store.claim_send`, service stop and planning firewall. It sits where
`ruby.sender.send_text` makes its single transport attempt today. It adds no rights of its own. It makes one
attempt, never retries and never falls back to another channel.

`ruby.channel_feedback` turns a verified reply to one of those messages into one feedback label
(`store.set_feedback(source="reply")`) and does nothing else.

## Binding

A `Binding` holds the following, and its fingerprint covers all of it:

| field | meaning |
|---|---|
| `key` | the `provider_choices` alias (role `messages`) the user chose |
| `platform` | gateway platform id; must be one of the reviewed platforms: `discord`, `matrix`, `signal` |
| `profile` | Hermes profile the gateway routes for |
| `account` | bot account alias the gateway serves that platform with (never a credential) |
| `owner_id` | the owner's platform user id |
| `destination` | the private chat id (Discord DM channel, Matrix DM room, Signal number) |
| `scope` | `SessionSource.scope_id` of that chat: `None` for a Discord DM, the homeserver for Matrix |
| `audience` | only `personal` is accepted |
| `generation` | increases each time the user makes an explicit new choice, e.g. after a revocation |

Changing any field changes the fingerprint, so no old receipt or consumed reply carries over.

Refused platforms:
- `telegram`, `imsg` and `bluebubbles` already have their own paths in `ruby.sender`.
- Work suites: `slack`, `mattermost`, `teams`, `google_chat`, `msgraph_webhook`.
- Also `sms`, `email`, `webhook`, `api_server`, `local` and `relay`, plus any platform not on the list.

Adding a platform requires a review of its gateway DM semantics first.

## Host capability (injected in memory)

```python
HostGateway(profile="ruby", accounts={"discord": "<bot alias>"},
            connected=lambda: gateway_config.get_connected_platforms(),
            send=lambda platform, chat_id, content, metadata: <sync bridge to adapter.send>)
```

`send` must return a Hermes `SendResult`-shaped object: `success`, `message_id`, `error_kind` and
`continuation_message_ids`. `raw_response` is never read. Anything that is not a `HostGateway` is refused, so a
string from config can never become a callable. An awaitable result is closed without being awaited and counts as
`unconfirmed` (`async_capability`).

## Send checks, in order

All failures return fixed reason codes, never exception text.

1. The host capability is reviewed and the binding is valid.
2. WORK-derived content (`work=True`) is held as `held:work_imessage_only`; owner decision 3 is unchanged.
3. The text is non-empty and at most 4096 characters.
4. The binding is not revoked.
5. The setup choice still resolves to this platform with the `notify` feature.
6. The host profile and account alias match the binding.
7. The platform is still connected at dispatch time.
8. The send intent is written to the ledger before the call. If the claim fails, nothing is sent. A repeated
   `ref` is refused.
9. One send to `binding.destination` with `metadata={"ruby_ref": ref}`.
10. Outcome:
    - `success` with a message id: `confirmed`, and the receipt anchors are the message id plus any continuation ids.
    - `success` without an id (Hermes' Signal adapter today): `unconfirmed` / `no_receipt_id`.
    - Any failure: `unconfirmed` / `send_failed:<error_kind>`.

## Feedback checks

A reply counts only when all of the following hold:
- Same platform, profile and account.
- `chat_type == "dm"`, the author is not a bot and the scope is the bound one.
- Same chat, same owner, not internal, and the reply has its own message id.
- The choice still resolves with the `feedback` feature (`notify` alone is not enough) and the platform is connected.
- The binding is not revoked.
- It replies to a confirmed anchor of this fingerprint within 7 days.
- It is not a replay and not an echo of Ruby's own message.

Accepted words map to labels: 👍 ❤ 🔥 💯 mean useful; 👎 💩 mean not useful; 🤔 means tune; "too much" means not
useful. Consent, apply, undo, handling, day-plan and phone-control words return `no_authority`. Other text returns
`not_feedback` and is not consumed. The label is written only if the receipt's `delivery:<id>` is a confirmed,
non-shadow delivery on the same platform, chat and message id.

## Ledger

`Ledger(path)` is a private SQLite file (0600) in a 0700 directory. The proposed location is
`<data>/channels/ledger.sqlite3`. It holds:
- receipts and their anchors;
- consumed inbound ids;
- revocations, which are kept indefinitely.

Receipts are pruned after twice the feedback window. A reply to a pruned receipt is `no_receipt`.

## Known limits

- Hermes does not forward Discord, Matrix or Signal reactions (`gateway_platform_event` reactions are Telegram-only).
  On these platforms feedback works only as a reply, so the onboarding line's "React 👍" is not accurate there.
- Hermes' Signal adapter returns `message_id=None`, so Signal delivery can never be confirmed and gets no feedback
  until the host exposes a stable message id.
- Matrix classes an unnamed `m.direct` room as `dm` whatever its size. Setup must check that the room is truly 1:1;
  this contract cannot prove it.
- Only `pre_gateway_dispatch`, which runs before auth, carries `reply_to_message_id`.
  `post_gateway_admission` does not carry it. The identity binding above therefore acts as the gate.
- No stable Hermes contract yet lets Ruby's tick process send through a gateway adapter, or gives a stable bot
  account alias. The host capability is a parent and host integration item.

## What the installed Hermes provides (W8, checked against Hermes 759a620fb99)

`core/tests/test_gateway8.py` runs these checks against the installed Hermes code.

| need | installed Hermes | usable by Ruby? |
|---|---|---|
| delivery id | the Discord adapter's `send` returns a `SendResult` with the platform `message_id` | only inside the gateway process, and only through the runner's private adapter map |
| send from the scheduled tick | the tick runs as a subprocess of the cron job. No control-socket verb sends. `gateway.outbound.send` is not public plugin API, and it would load every enabled plugin into the tick | no |
| exact bot and profile | `PlatformActions` resolves the profile's own adapter and refuses shared-bot targets that no route maps to the profile | yes, but its only verbs are `add_reaction` and `set_thread_title` |
| 1:1 membership | no host operation reports who is in a chat: nothing on the adapter base class, `PlatformEntry`, `PlatformActions` or the control socket. `get_chat_info` reports `type: dm` when there is no client, when the channel is unresolved, and on any exception | no |

As a result, production builds no channel capability. `hermes_host.build_host` sets `channels=None`, and
`setup_inventory` sets `gateway: None`. A saved `messages` choice is refused as `unavailable` in both the tick and the
gateway hooks. Wired by hand over the real adapter, the route still refuses before any claim or send, with
`membership_unavailable`. If `get_chat_info` is wired in as a membership read, it is refused as
`not_private_membership`.

Smallest upstream contract: add two verbs to the existing capability-gated `PlatformActions` (contract v2).
- `private_peer(platform, chat_id)` returns `{"ok": true, "chat_type": "dm", "peer_user_ids": [...], "bot_user_id"}`.
  It succeeds only when the live client resolves a `discord.DMChannel` whose recipient is a person; anything else is
  `not_private`.
- `send_text(platform, chat_id, text)` returns `{"ok": true, "message_id", "continuation_message_ids"}`.

The scheduled tick also needs an authenticated, same-user, profile-bound control-socket verb that forwards to those
two verbs. The patch and its tests are in the W8 evidence (`evidence-gateway8/upstream/`); they are not in this tree.
