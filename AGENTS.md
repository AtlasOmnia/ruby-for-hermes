<!-- omh:agent-instructions:begin -->
# Helping someone set up Ruby for Hermes

Use this guide when someone asks you to install Ruby, connect an app or add an integration. Reading this file is not permission to change a machine or open an account. For an explanation, answer without making changes. For a setup request, start with a plan, not an install.

## Start with the outcome

Ask what the person wants Ruby to help with, which computer will run her and where, if anywhere, they want messages. Reuse answers they already gave. A good first goal is “Show me today’s unfinished TickTick tasks in practice, without sending messages.” That needs a reader, not permission to edit tasks.

1. Identify the OS, Hermes version, Hermes installation and target profile. Distinguish the **Hermes root** from the **Ruby profile home** under `profiles/ruby`. Don’t assume your current chat runs in that profile. Don’t create a second Ruby over an existing install. The `--hermes-home` argument to `rubyctl.py` takes the **root**. For provider checks and the integration and TickTick setup modules, set `HERMES_HOME` explicitly to the **Ruby profile directory** for each invocation, never the inherited chat profile. Controls’ `--profile-home` takes that same directory. For the Hermes CLI, explicitly target the `ruby` profile in the intended installation.
2. With permission, check only relevant connection names, capabilities and status in that profile. Don’t open messages, tasks, account contents, credential files or other profiles for an inventory. [Checking availability can load plugin code](docs/PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup), even for a Kanban check that finds Kanban off. Ask before running discovery if trust is unclear.
3. For each requested tool, report **available to Ruby**, **needs setup**, **unsupported**, or **could not verify**. Name the evidence and the smallest next step. A tool in a different profile or a generic MCP server in Hermes is not automatically a Ruby integration. Never copy credentials across profiles. Have the user sign in through the service’s supported flow, not in chat.
4. Propose one starting source, the exact access required, what data might leave the machine, any cost and how to undo the change. Flag the [default chat scan](docs/USER-GUIDE.md#what-ruby-reads-from-your-chats): when active on a new setup, it can read conversations and memory notes from the main, `business`, `work` and `work-email` profiles if present. Ask before installing, changing a connection, reading real records, granting permissions, restarting services or activating jobs. Keep permission to read, write, spend and send separate.

## Try it before installing

From the repository root on macOS or Linux with Python 3.11 or newer, the [offline demo](demo/README.md) uses invented records. It doesn’t need Hermes or a provider. **Verified on macOS with Python 3.11.15, exit 0, 2027-01-02:**

```sh
python3 -B demo/sample_briefing.py --workdir "$(mktemp -d "${TMPDIR:-/tmp}/ruby-demo.XXXXXX")"
```

Expect `DEMO OK` and `messages sent: 0`. This proves the example runs, not that a real account works.

For a **macOS installation preview**, first identify Hermes’ own Python interpreter and set `HERMES_PY` as in the [quickstart](docs/QUICKSTART.md#before-you-start). Set the variable and run this block in the same shell. Use a new temporary directory, not the person’s live profile. **Verified on macOS with Python 3.11.15 and a Hermes 1.1.2 development build, exit 0, 2027-01-02:**

```sh
SANDBOX="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/ruby-practice.XXXXXX")" && pwd -P)"
mkdir -p "$SANDBOX/hermes/profiles/ruby"
"$HERMES_PY" core/rubyctl.py install --dry-run --hermes-home "$SANDBOX/hermes"
```

Look for practice mode (`shadow`) and paused jobs. This creates temporary directories and previews the plan only. Stop here for a preview. An actual installation can enable a plugin, download dependencies and change the Hermes environment even with a throwaway home.

## Install or update safely

- **New install:** Follow the [Mac quickstart](docs/QUICKSTART.md), [Linux or Docker guide](docs/LINUX.md) or [Windows practice preview](docs/WINDOWS.md) for the target machine. On Windows use a disposable Hermes installation only: installation, verification and removal remain unverified for this preview. Use Core and [Ruby Controls](controls/README.md#install--rollback) from the same revision. Controls is a separate settings interface, not the scheduler. Stay in practice mode with jobs paused. For a no-send trial leave Telegram unconfigured: even in practice the evening digest can post there. Review [which chats Ruby reads](docs/USER-GUIDE.md#what-ruby-reads-from-your-chats) before running any real check.
- **Existing install:** Follow the [upgrade guide](docs/USER-GUIDE.md#upgrading), not the new-install path. Identify the installed source and local changes. Record the mode, existing stops, job states and connection choices privately. Coordinate a maintenance window, stop affected writers and verify a private backup of the matching source, profile, databases and settings before applying changes. Review the dry run. Stop on unexpected replacements, version warnings or failed checks; don’t force an upgrade. Preserve existing pauses and permissions. Don’t stop a shared gateway from inside it.
- **Afterward:** Use the platform guide’s verification steps. Verify the installed version, intended profile, job states and, if installed, Controls separately. If verification fails, keep automation stopped and consult [recovery](docs/RECOVERY.md). Don’t restore revoked access or reuse old approval links. Installation alone does not authorize activation.

## Match the tool to the right setup path

In Ruby Controls, **Setup → Connections** shows choices for tasks, models and messages when the provider routes are available. Review the exact choice before confirming it. If the page can’t check it, use the [profile-specific terminal instructions](docs/PROVIDERS.md#command-line) or report it as unverified. This is not a complete inventory. TickTick uses a separate reader; its absence from provider status means **could not verify**, not **missing**.

| Request | Where to start | What to check |
| --- | --- | --- |
| “Read my tasks.” | [TickTick](docs/TICKTICK.md), [Todoist](docs/INTEGRATIONS.md#gmail-and-todoist), [Apple Reminders on Mac](docs/INTEGRATIONS.md#apple-reminders) or [Hermes Kanban](docs/USER-GUIDE.md#connections) | Choose one reader. TickTick Today and Kanban are read-only. Kanban cards count as work. Explain the effects below and get approval before switching. |
| “Help me plan around mail or meetings.” | [Gmail](docs/INTEGRATIONS.md#gmail-and-todoist), [hosted readers](docs/CONNECTORS.md) or [Apple Calendar on Mac](docs/PROVIDERS.md#apple-calendar-and-reminders-without-almanac-mac) | Gmail’s reader uses unread inbox subjects, not bodies. Treat mixed accounts as work. Respect service restrictions; a refused read is not an empty inbox. |
| “Write check-ins.” | [Local model](docs/LOCAL-INFERENCE.md) or [Hermes model](docs/HERMES-MODEL.md) | Review the route, disclosure and spending limits. A saved model choice is not a grant. Check which features the choice would disable before switching. |
| “Send me updates.” | [Telegram](docs/USER-GUIDE.md#telegram-start-with-a-private-chat), [iMessage on Mac](docs/IMESSAGE.md) or [private channels](docs/CHANNEL-ADAPTERS.md) | Confirm the private destination and separate work permission. Don’t send a test without approval. |

**Before changing tasks:** Selecting Kanban switches off Todoist and Reminders and stops the overnight run. Disconnecting a saved Hermes task choice leaves those older readers on hold; [resume only the intended reader](docs/PROVIDERS.md#command-line) with approval. TickTick refuses setup while Todoist or Reminders is on.

**Before choosing [alerts only](docs/PROVIDERS.md#inbox-notifications-through-hermes):** The alert is generic and can be visible to a group. Choosing it replaces other proactive messages, including digests. To return to ordinary Telegram or iMessage delivery, get approval for both **Turn off** and **Send normal messages again**.

### Example: “TickTick works in my main assistant”

- **Inspect, don’t overwrite.** Check only the Ruby profile’s relevant `mcp_servers` metadata (server name, official URL, `tasks:read` scope and tool filter) against the [TickTick guide](docs/TICKTICK.md#connect-with-hermes), plus the TickTick choice in Controls. Never use the new-alias configuration command over an existing entry. If you can’t check safely, say so.
- **Connect only with approval.** For a missing connection, propose the official read-only setup. Have the user sign in and review the privacy category for the entire result. Cancel if asked for write access. Never label mixed work and personal tasks as personal. Saving a choice doesn’t start a paused schedule.
- **Verify separately.** Ruby has no TickTick-only live test command. A live check runs through Ruby’s Tick job, which can run all configured readers. Explain the full scope and possible side effects first. Don’t run it without approval covering those effects. If authorized, use a harmless unfinished item due today as the check and don’t print the list. A failed read is not an empty list. The shipped offline tests don’t verify a signed-in account or its response format.
- **Report and disconnect.** If you only saved the choice, report “configured, live read not tested.” Turning off the reader stops collection; revoking access in TickTick is separate.

## If an integration is missing

First distinguish missing sign-in, a missing permission, an unavailable provider and a tool Ruby has no adapter for. Don’t substitute a different account or provider. If a saved choice changed, show what changed and ask for a fresh review. For an unsupported tool, give the user a clear limit and offer a separate development proposal.

For example, a new task app might return only the first page of results. Don’t present that page as the whole day’s work. Test that the adapter rejects a partial response instead of telling the user they have nothing left to do.

For contributors, read [Contributing](CONTRIBUTING.md), [provider choices](docs/PROVIDERS.md) and [runtime checks](docs/PROVIDER-RUNTIME.md). For a task source, follow the [task adapter contract](docs/TASK-ADAPTERS.md) from [discovery](core/ruby/provider_choices.py) through [mapping and normalization](core/ruby/task_sources.py) to the [collector](core/ruby/collectors/task_adapter.py). Start read-only. Bind the reviewed tool to the intended account and reject incomplete or mismatched results. For messaging, follow the [channel contract](docs/CHANNEL-ADAPTERS.md) instead.

Test with fictional data and fake transports, including unavailable tools, account changes and denied permissions. Don’t hand-edit generated trust files, loosen safety checks or bypass a stop to make a test pass. Report what was installed, what actually worked, what remains paused or untested, and how the person can disconnect or recover. Never include private records or credentials in a public report.
<!-- omh:agent-instructions:end -->