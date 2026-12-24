# iMessage on a Mac

Ruby ships `core/plugins/ruby_imsg`, by the Ruby for Hermes contributors, under this repository's MIT license. Its adapter is the version already used by the maintainer; the earlier private repository predates its service-proof and reaction support. `imsgcore` is copied because Hermes loads plugins as self-contained packages, without adding Ruby's `scripts` directory to its import path. Tests require every shared Python file to match byte for byte. Plugin version metadata is retained, not bumped.

## What you need

- A Mac with Messages signed in, and an existing **one-person iMessage** conversation. Upstream imsg 0.20.0 documents macOS 14 or newer; that minimum was not live-tested here. Groups and SMS are refused. Ruby never chooses a person using a model.
- Install the separate free [`imsg`](https://github.com/openclaw/imsg) command yourself (`brew install steipete/tap/imsg`). Ruby neither bundles nor updates it. Guided setup accepts **imsg 0.20.0**; other versions are not qualified here.
- A Ruby install and a private `ruby` Hermes profile. Use your Hermes Python for the commands below (the same `HERMES_PY` used to install Ruby).

**Sending does not need the plugin:** Ruby's sender invokes `imsg rpc` directly. The plugin adds incoming replies, chat turns and reactions through Hermes' platform API. It is installed but **not enabled** on a new Ruby install. Upgrades leave existing plugin enablement and `imsg.json` unchanged. Removing Ruby disables the plugin before removing its managed code, but retains your settings and journal.

## Permissions

In **System Settings → Privacy & Security → Full Disk Access**, allow the app that starts the process: your terminal for terminal setup, and the actual gateway host app for background operation. A successful terminal check does not prove the gateway host has permission. Restart that host after changing access.

For sending, allow the same host to control **Messages** in **Automation**. macOS may ask only on the first explicitly confirmed test send; setup does not claim to prove Automation permission in advance. Missing database access is detected before chat selection. A missing send permission or uncertain result leaves the binding unsaved, shows the remedy, and is never automatically retried. Optional Contacts access gives display names; always check the raw handle too.

No bridge launch, dylib injection, SIP change, network listener or separate daemon is required. Do not use `imsg launch` for Ruby.

## Guided setup

From the repository root:

```sh
"$HERMES_PY" core/rubyctl.py imessage setup
```

1. The command checks the Mac, `imsg --help` version and Messages database readiness. It reads at most thirty recent chat identities, not message history, and lists only eligible one-person iMessage chats. Keep the output private.
2. Pick a displayed number. It fetches that chat again, checks its identity has not changed, and shows the person, handle, chat GUID and row ID.
3. Check these against Messages yourself. Blank cancels. Only the exact word `yes` authorizes **one** fixed test text and saving a binding if the result is confirmed. `y` and `YES` do not send.
4. A confirmed test creates `imsg.json` beside the profile's `config.yaml` with owner-only permissions. It selects iMessage for Ruby's sends, with no fallback, while respecting Ruby's existing hold, practice and scheduling gates. Nothing resumes paused jobs.
5. If a test is unconfirmed, it may already have arrived. **Do not retry it.** The journal under `workspace/imsg/ledger.sqlite` records the attempt; resolve its state before another attempt. Setup never overwrites an existing `imsg.json`, including one made by hand. Back up and review an existing binding rather than using setup to replace it.

## Enable incoming replies and reactions

Sending and receiving are separate choices. After the confirmed test:

```sh
hermes -p ruby plugins enable ruby_imsg
hermes -p ruby config set platforms.imsg.enabled true
```

In the Ruby profile's local `.env`, set `IMSG_ALLOWED_USERS` to **exactly the handle shown by setup**. This is the gateway's inbound allow-list; do not use a wildcard. The profile already needs the included `ruby_feedback` plugin, which Ruby's installer enables. Restart only your Ruby gateway when ready; do not restart a shared host without checking its other work.

Reply directly to the setup test or to a new Ruby reminder. An unknown reply target or another person's message is dropped. With the default `plain_owner: false`, standalone texts are not delivered as chat turns. Reactions on Ruby-owned messages are sent only to the gateway's authorized reaction hook, never as text or a command. A tapback cannot authorize an action. If using Hands, its separate allowed grant-source pointers must be configured as described in the user guide; this wizard does not change Hands.

For service-neutral `any;-;` chat GUIDs, every incoming reply/reaction needs read-only proof of iMessage service. Every outgoing send forces `service: imessage` and disables SMS fallback. A non-iMessage receipt writes `SERVICE_STOP` beside the ledger and blocks later sends; clearing Ruby's HOLD does not clear that service stop. Investigate it before an operator removes it.

## Check, upgrade and remove

Use `"$HERMES_PY" core/rubyctl.py verify` to check installed code, `upgrade` to update it, and `uninstall` to remove it. They do not list chats or send tests. An edited managed file, differing unmanaged file, stale enabled entry with missing code, root-profile plugin copy, or unsafe old plugin migration is refused with a remedy rather than silently changing activation. An intact existing hand-installed copy of the version published here can be adopted by upgrade with no forced replacement and no settings changes.

To stop iMessage, first hold Ruby and disable the receiving platform/plugin through Hermes; review any separately configured Telegram connection before disabling the binding, because disabled iMessage does not mute Telegram. Keep the journal when rolling back so uncertain messages cannot be resent.

## Compatibility and test limits

The observed `imsg --help` reports 0.20.0 and exposes chats, group, rpc and service-forced send. Code and its documented RPC schema support reminder sends without the plugin. The included tests exercise the real Hermes **1.0.6** plugin loader with a fake `imsg` child, including reply ownership, reactions and one-attempt sends. macOS support depends on `imsg`; this release's tests did not establish a minimum OS version or qualify another Hermes release. A real message, reply and reaction exchange and setup on another Mac were not tested.

**Not live-tested for this change:** a clean Mac's permission prompts, first-run sign-in, a real reminder, reply or reaction, and background-host access. Those require the operator's live acceptance on their Mac. Offline tests do not establish that a new user's Mac is connected.
