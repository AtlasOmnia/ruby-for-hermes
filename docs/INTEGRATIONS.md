# Connect your own services

Ruby uses the Hermes **ruby** profile. A connection in a different profile is not permission to use it here. Nothing below requires a particular task manager, chat service or model. Start with jobs paused. Connect the account in Hermes first, then choose what Ruby may read. Never paste a password, OAuth token or bot key into Ruby.

## Where should Ruby alert me?

Set up [messaging in Hermes](https://hermesagent.com/docs/user-guide/messaging) and choose a home channel. In **Ruby Controls → Setup → Connections → Alert when a suggestion is waiting**, choose an offered destination and review the change. To see eligible destinations locally, run `python rubyctl.py notices status` from `core/` with Hermes Python. Ruby checks the current profile and destination before handoff. An installed plugin alone isn't enough.

Eligible homes include numeric Telegram and Discord destinations and supported Matrix room IDs (not room aliases). This sends a generic notice, not the suggestion. A group can see that you received a notice. This choice **replaces other proactive messages**, including digests. Changing the destination requires a fresh selection. Turning it off pauses delivery instead of falling back. **Send normal messages again**, in the same row, ends that pause. [Details](PROVIDERS.md#inbox-notifications-through-hermes).

**WhatsApp:** use the [Hermes WhatsApp guide](https://hermesagent.com/docs/user-guide/messaging/whatsapp) to connect the Ruby profile and set its home chat. The linked-device bridge (`whatsapp`) is unofficial and carries account-ban risk. It accepts a supported phone number, direct chat (`@s.whatsapp.net`), linked identity (`@lid`) or group (`@g.us`). The separate Meta Cloud API (`whatsapp_cloud`) uses a phone number; Meta’s business messaging rules can prevent delivery. Choose the intended route explicitly. Ruby never switches between them. Use a direct chat for personal alerts: every member of a selected group can see the notice. Status broadcasts, newsletters and multiple destinations are excluded. Feedback stays local; a WhatsApp reply does not approve or rate anything.

**Hermes Mobile for iOS:** follow [Nous's pairing instructions](https://hermesagent.com/docs/user-guide/mobile). Pairing for push and sharing Reminders are separate choices. The official connector's `push` platform targets **all paired devices**, not one selected iPhone. Ruby does not offer that as a single-device route. A Hermes session notification is not a Ruby delivery receipt.

## Was a suggestion helpful?

**React to the message** where Ruby supports reactions (original Telegram delivery and the optional iMessage adapter). Otherwise use **Reply** on that particular message. Send a keyboard emoji like 👍, ❤️ or 👎, or a short assessment such as “That was really helpful” or “That didn’t help.” No command or reference number. Ruby recognizes clear, whole replies; it does not guess the sentiment of an unrelated message or parse complex requests as ratings. It stores a rating, not the full sentence, in its feedback record. Your chat service may still retain your reply.

A reply needs a verifiable sender and a link to exactly one confirmed message. Telegram and iMessage have dedicated paths. The optional private-channel handler for Discord, Matrix and Signal requires a host that supplies verified bindings and receipts. A **generic home-channel alert** (including WhatsApp and WhatsApp Cloud) has no reliable reply anchor. Use Controls for those, or whenever the channel cannot verify a reaction or reply.

**Ruby Controls → Home → Feedback → Review outputs** opens the stored history on demand. Choose **Useful** or **Not useful** beside an item; select the other rating to change it. Use **Older outputs** to continue through the history. **Hide outputs** closes the list. Only open this on a trusted screen. Ratings do not approve actions, mark tasks done or turn uncertain delivery into confirmation.

On Linux and Windows, history may be temporarily unavailable while Ruby has its database open. Wait for the current job to finish, then reopen **Review outputs**. Don’t delete database files to force a refresh.

This list covers retained suggestions, routine messages, digest entries, plan check-ins, follow-ups, reminders and resets. It is not a transcript of all Hermes chat. Private or unverified text and outputs without a retained body show a placeholder. The time and type can still identify an item. Delivery without a receipt is marked unconfirmed. A rating on a brief, midday message or daily wrap-up counts toward Ruby’s existing automatic pause for repeatedly unhelpful messages. A dashboard rating for a plan check-in, follow-up, reminder or reset is a review record, not a scheduling instruction. Rescheduling preserves the earlier follow-up and reminder times for review, not their message bodies. Confirmed silence gives limited positive credit to the suggestion category, not an explicit endorsement. Unconfirmed silence has no effect.

## TickTick

[Connect TickTick through Hermes](TICKTICK.md) for a read-only view of today’s unfinished tasks. Enable it in **Setup → Connections** after signing in.

Alternatively, review a TickTick CSV backup offline with `python -B -S -m ruby.ticktick /path/to/backup.csv`. Counts only unless you add `--show-tasks`. This is a manual snapshot, not a live connection or scheduled task feed.

## Gmail and Todoist

With your accounts connected in Hermes Connections, assign aliases. In a private terminal, set `HERMES_HOME` to the absolute path of the named `profiles/ruby` directory. Use the Hermes Python from `core/`. Run just the preview you want, substituting your actual alias and privacy category:

```sh
python -m ruby.integrations
python -m ruby.integrations gmail my-mail work
python -m ruby.integrations todoist my-tasks personal
```

**Read the preview before repeating the same command with its `--confirm` code.** The code is tied to this workspace, settings and choice. This saves a reader in `workspace/collectors.json`. It does not sign in, verify account access or start jobs. Even practice runs can query a provider. Use `work` for mixed or sensitive accounts; `personal` and `business` apply to the entire account too. Existing processing and delivery rules apply. Hosted calls may incur charges and may be visible to Hermes hooks. Aliases can appear in shell history.

- Gmail: unread inbox metadata, including subjects, not message bodies. For restricted accounts, **do not enable this reader**. See the [private counts-only option](CONNECTORS.md#google-private-foreground-check). If scheduled reads report `data_use_restricted`, follow [these steps](CONNECTORS.md#if-google-reads-fail-with-data_use_restricted). On a Mac, Apple Mail is a separate reader; the command won't replace it.
- Todoist: reads tasks in Ruby's time window, without task edits. A held or conflicting task source blocks setup. For other task choices see [providers](PROVIDERS.md).
- To stop one hosted reader, preview `python -m ruby.integrations disable gmail`, `python -m ruby.integrations disable calendar` (a Google Calendar reader you added by hand) or `python -m ruby.integrations disable todoist`, then confirm. This leaves its settings, previously collected data, other readers and Hermes access intact. It doesn't cancel a read in progress. Re-enable an unchanged reader with its original command. To revoke provider access, disconnect in Hermes separately.

## Apple Reminders

**Scheduled on a Mac:** use the optional [Almanac](https://github.com/AtlasOmnia/almanac) bridge in Connections. Choose Reminders explicitly. Don't enable another task source alongside it.

**On demand through an iPhone:** the optional [Ruby Reminders skill](../skills/ruby-reminders/SKILL.md) uses the official Hermes Mobile connector, not Almanac. To opt in, review and copy the `skills/ruby-reminders` folder into the Ruby profile's `skills/` directory without replacing an existing skill. In Hermes Mobile, grant the Ruby agent Reminders read access under Device Access. In a new private Ruby chat, ask for an iPhone Reminders check. The skill requests one page of up to 20 incomplete reminders and disables automatic follow-up for that request. The phone may need to wake. Pending does not mean empty.

This is guidance for a Hermes agent, not a permission barrier. Tool results may include notes and list names and may reach the model, hooks, device request store and chat history. Use only a trusted private session. Grant read access only. Removing the skill does not revoke device access or erase history. Revoke access in the app. This does not feed scheduled Ruby checks.