# Review a TickTick backup locally

In [TickTick Web](https://help.ticktick.com/articles/7055781405648748544), open your avatar → Settings → Account → Backup & Import and generate a backup. Choose a private local copy of the CSV, not a URL, archive, network share or cloud placeholder. From the repository root:

```sh
cd core
python3 -B -S -m examples.ticktick_demo
python3 -B -S -m ruby.ticktick "/path/to/backup.csv"
python3 -B -S -m ruby.ticktick --show-tasks "/path/to/backup.csv"
```

The demo uses fictional data. The first review prints only JSON counts (`open`, `excluded`). `--show-tasks` adds an array of open tasks in file order with title, list, due date and priority. These are **private, untrusted strings**; keep stdout out of shared logs. Dates and priorities are displayed as exported, not interpreted; missing optional columns yield empty strings.

This is a standalone, in-memory snapshot review, not a connected provider. No credentials, file discovery, network requests, database updates, scheduling, model calls or write-back. Export again to refresh. It does not detect remote mounts. No published first-party Hermes/Nous TickTick reader was identified; [the reported local skill](https://github.com/NousResearch/hermes-agent/issues/13577) is not a bundled reader.

## Supported CSV subset

- Regular `.csv` file (not a final symlink), UTF-8 with optional BOM, comma-separated; up to 8 MiB, 50,000 nonblank data records and 128 unique columns. Python CSV field limits apply. Header within the first 32 CSV records, optionally after blank lines and `Date:`, `Version:` or `Status:` metadata (quote multiline legends).
- English `List Name`, `Title`, `Status` required, case-insensitive. Optional `Kind`, `Due Date`, `Priority`. With no `Kind`, legacy rows are treated as tasks. Only status `0` and kind `TEXT` or `CHECKLIST` are shown. `NOTE` and statuses `1`, `2`, `-1` count as excluded. Checklist bodies, notes, tags, recurrence and hierarchy are not imported. Each row stands alone; no deduplication.
- Bad encoding, unsupported status/kind, missing open title, inconsistent row width, duplicate headers, unreadable files or exceeded limits fail the whole review (exit 2, no partial JSON). Success exits 0. Tested with synthetic backups only.
