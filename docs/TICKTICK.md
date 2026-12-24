# TickTick for Ruby

If “Pick up a prescription” is on today’s TickTick list, Ruby can read it during a scheduled check without a CSV export. Ruby does not create, complete, reschedule or delete tasks. This is not a two-way sync or a copy of your entire backlog. It needs Hermes 1.0.0 or later. On [Windows](WINDOWS.md) it has been tested only with a pretend TickTick server.

## Connect with Hermes

Use the **Ruby profile**, not your default assistant. If it already has [TickTick’s official MCP server](https://help.ticktick.com/articles/7438129581631995904), check its address and permissions first. You do not need to give Ruby another password or paste a token into chat.

Disconnect other Ruby task readers first, including Todoist and Apple Reminders. Do not combine work and personal tasks under a less restrictive lane. A previously broader grant must be revoked in TickTick; changing local settings does not narrow a grant.

For a new connection, use [Hermes MCP settings](https://hermesagent.com/docs/user-guide/features/mcp). Add this entry under the existing `mcp_servers` mapping in the Ruby profile’s configuration. Do not replace other entries.

```yaml
mcp_servers:
  ticktick:
    url: https://mcp.ticktick.com
    auth: oauth
    oauth:
      scope: "tasks:read"
    tools:
      include: [list_undone_tasks_by_time_query]
    sampling:
      enabled: false
```

Alternatively, for a **new** alias only, set the same entry using the Hermes CLI (this replaces any existing entry with that name):

```sh
hermes -p ruby config set mcp_servers.ticktick '{"url":"https://mcp.ticktick.com","auth":"oauth","oauth":{"scope":"tasks:read"},"tools":{"include":["list_undone_tasks_by_time_query"]},"sampling":{"enabled":false}}'
```

Sign in with `hermes -p ruby mcp login ticktick` and review TickTick’s permission screen. Cancel if it asks for write access. If you use another server name, substitute it for `ticktick`. TickTick advertises separate read and write permissions; Ruby’s single read operation does not limit other clients or revoke any older grants.

In **Ruby Controls → Setup → Connections**, choose TickTick, check the server name and choose the privacy lane for the whole result. Do not label a mixed work and personal account as personal. Enable only if that lane is appropriate for all returned tasks. This does not start a paused schedule. A saved setting is not proof that the account is signed in.

Ruby asks TickTick for its default **today** window. A failed read is not an empty task list. Check sign-in and tool permissions if the reader is unavailable. Turn the reader off in Connections to stop future collection; revoke authorization separately in TickTick to disconnect Hermes. Neither step erases earlier Ruby history.

Use Hermes’ Python environment with MCP 2, httpx2 and support for pinned OAuth scopes. The worker runs noninteractively in the `ruby` profile. If the token expires, renew it in Hermes; Ruby will not open a browser or contact a separate login endpoint during a scheduled check. An alias identifies the configured connection, not a guaranteed account identity. Disable the reader before switching accounts. Task titles and due dates can enter normal Ruby snapshots and planning; the settings file does not store credentials.

**Preview limit:** Offline tests use synthetic data. A signed-in account and the exact response format returned to it have not been verified. Use the manual option below if your server returns an unsupported format.

## Review a TickTick backup locally

In [TickTick Web](https://help.ticktick.com/articles/7055781405648748544), open your avatar → Settings → Account → Backup & Import and generate a backup. Choose a private local copy of the CSV, not a URL, archive, network share or cloud placeholder. From the repository root:

```sh
cd core
python3 -B -S -m examples.ticktick_demo
python3 -B -S -m ruby.ticktick "/path/to/backup.csv"
python3 -B -S -m ruby.ticktick --show-tasks "/path/to/backup.csv"
```

The demo uses fictional data. The first review prints only JSON counts (`open`, `excluded`). `--show-tasks` adds an array of open tasks in file order with title, list, due date and priority. These are **private, untrusted strings**; keep stdout out of shared logs. Dates and priorities are displayed as exported, not interpreted; missing optional columns yield empty strings.

This is a standalone, in-memory snapshot review, not a connected provider. No credentials, file discovery, network requests, database updates, scheduling, model calls or write-back. Export again to refresh. It does not detect remote mounts.

## Supported CSV subset

- Regular `.csv` file (not a final symlink), UTF-8 with optional BOM, comma-separated; up to 8 MiB, 50,000 nonblank data records and 128 unique columns. Python CSV field limits apply. Header within the first 32 CSV records, optionally after blank lines and `Date:`, `Version:` or `Status:` metadata (quote multiline legends).
- English `List Name`, `Title`, `Status` required, case-insensitive. Optional `Kind`, `Due Date`, `Priority`. With no `Kind`, legacy rows are treated as tasks. Only status `0` and kind `TEXT` or `CHECKLIST` are shown. `NOTE` and statuses `1`, `2`, `-1` count as excluded. Checklist bodies, notes, tags, recurrence and hierarchy are not imported. Each row stands alone; no deduplication.
- Bad encoding, unsupported status/kind, missing open title, inconsistent row width, duplicate headers, unreadable files or exceeded limits fail the whole review (exit 2, no partial JSON). Success exits 0. Tested with synthetic backups only.
