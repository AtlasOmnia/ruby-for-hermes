# Local context (opt-in)

Ruby can keep a small, local store of **inert context**: short items you hand it on purpose, such as a commitment
from your notes or a summary of a conversation you exported yourself. Context is **off by default**. Nothing is
collected automatically, and an item never carries a permission, an action or a delivery right. Ruby never treats an
item's text as an instruction.

Storing an item doesn't show it to any model. A second setting, also off by default, lets Ruby's check-ins read live
items with a model on this computer: see [Let check-ins read context](#let-check-ins-read-context-off-by-default).
Conversation summaries are never shown to a model, with or without it.

Everything below runs locally through `rubyctl.py context …` (or the standalone `core/ruby_context.py` with
`RUBY_DATA=<workspace>`). Each call prints one JSON line on stdout and nothing on stderr. Exit `0` = done, `1` =
refused with a fixed code (`{"ok": false, "code": "…"}`, never payload text or paths), `2` = usage error.

```
rubyctl.py context [--data-dir DIR] status
rubyctl.py context enable | disable | purge
rubyctl.py context allow  --source S
rubyctl.py context revoke --source S
rubyctl.py context import --source S               < item.json      # one ruby-context/v1 item
rubyctl.py context import-conversation --source S  < summary.json   # one ruby-conversation-summary/v1 export
rubyctl.py context list [--source S]                                # metadata only, never the text
rubyctl.py context preview --source S --id I                        # one item's text, terminal-safe
rubyctl.py context delete  --source S --id I
rubyctl.py context suggest [--about TEXT] [--limit 1-10]            # local output only
rubyctl.py context feedback --source S --id I --label useful|not_useful|done
```

Without `--data-dir` the store lives in the Ruby profile workspace under the Hermes home, which must not be a
redirected path. The workspace must already exist; context never creates it.

## Lifecycle

1. **Enable.** `context enable` creates `<workspace>/context/` (mode 0700) holding `state.json` and `.lock` (0600).
   Before that, only `status`, `disable` and the removal commands run, and they write nothing (on a store that does
   not exist they create nothing, not even the `context` directory).
2. **Allow a source.** `context allow --source hermes-export`. A source name is `[a-z0-9][a-z0-9_-]{0,63}`; at most
   32 sources. An import from a source that is not allowed is refused `source_not_allowed` before its input is parsed.
3. **Import.** One JSON object on stdin, at most 16 KiB (see the shapes below). Re-importing the same content is
   `unchanged`; a newer observation for the same `source/id` is `replaced`; an older one is refused `stale`. The same
   id from another source is a separate item. At most 500 items unless you raise the limit
   (see [Item limit](#item-limit)).
4. **Review.** `list` shows metadata (`ref`, `kind`, timestamps, `chars`) and never the text. `preview` shows one
   item's text with control and format characters replaced by visible `<U+XXXX>` markers.
5. **Suggest and give feedback.** `suggest` ranks only `commitment` items and only prints them
   (`"delivery": "none"`). `feedback` records `useful`, `not_useful` or `done` on any live item; it changes the
   ranking of commitments on later calls (`done` hides one). Conversation summaries are kept for review and are never
   suggested.
6. **Remove.**
   - `delete --source S --id I` removes the item and its feedback and keeps a tombstone: a keyed hash,
     `HMAC-SHA256(key, SHA-256("source/id"))`, plus the deletion time. It does not retain the text, the id or the
     item's expiry. Tombstones **do not expire**: the item stays deleted even if an export later re-emits the same id
     with a later `expires_at` (refused `deleted`). Only `revoke` of that source removes them.
   - The key is 32 random bytes, separate for each store, in `context/.tombstone-key` (0600, same ownership, mode,
     link and symlink checks as `state.json`). It is never written to `state.json`, which keeps only `key_check`, an
     HMAC of a fixed label that pins the key. Someone who has `state.json` but not the key file cannot test a guessed
     id (such as `conv:42`). Someone who has both can, so a backup or archive that holds the whole `context/` folder
     is as sensitive as before; keep it private.
   - The key file exists only while there are tombstones: the first `delete` creates it, and the first save after the
     last tombstone is gone (for example `revoke` of the last source that had deletions) removes it. The next deletion
     gets a new key.
   - Once a tombstone exists, the store fails closed rather than lose a deletion. Every command, including `status`,
     `revoke` and `delete`, is refused and nothing is written if the key file is missing (`key_missing`), has been
     replaced or changed (`key_mismatch`), has the wrong length (`key_corrupt`), is a symlink, hard link, loose or not
     yours (`unsafe_storage`), or if `state.json` has tombstones but no `key_check` (`store_corrupt`). Ruby never makes
     a new key over existing tombstones. To recover, restore the key file from the same backup as `state.json`, or
     delete `<workspace>/context/` (which removes everything).
   - Tombstones are bounded at 2000 per source. Once a source has 2000, `delete` still removes
     items, but every import of an id that is not already stored from that source is refused `tombstones_full`
     until you `revoke` and re-allow it. A deletion that could not be recorded is never silently re-imported.
   - `revoke --source S` removes the source from the allowlist together with all of its items, feedback and
     tombstones. Allowing the source again starts clean.
   - Items expire at their `expires_at`. Every command, including `status`, `list`, `preview` and `suggest`, first
     removes expired items and their feedback under the store's exclusive lock and saves atomically, so expired
     text is not left at rest after a read. This also happens while context is disabled. When nothing has expired
     (and there are no old tombstones to re-key, below), a read writes nothing. `purge` does the same on demand and reports how many items it removed. Nothing runs on
     a schedule: an expired item stays on disk until the next `context` command.
   - `disable` turns imports, listing and suggestions off but keeps the stored data (expired items are still
     removed). It is not a removal; use `revoke` or `delete` for that. Deleting `<workspace>/context/` removes
     everything.
   - **Uninstall archives `context/`** with the rest of Ruby's state
     (`<profile>/ruby-archive/removed-<stamp>/context`). The archived copy is outside the store: expiry, `delete`
     and `revoke` no longer reach it, and a reinstall starts with no context. Delete the archived `context/` yourself if you do not want to keep it.

### Stores written by earlier builds

Earlier builds wrote `ruby-context-store/v1`, whose tombstones are an **unkeyed** SHA-256 of `source/id`. Ruby
cannot recover the ids from them and does not need to: the first command that opens such a store (a read such as
`status` included) makes a key and replaces each stored digest `d` with `HMAC-SHA256(key, d)`, under the exclusive
lock, then saves a `ruby-context-store/v2` file. This is the same value a new deletion of that id gets, so every
earlier deletion still holds (refused `deleted`), the per-source bound is unchanged and nothing is re-imported. A v1
store without tombstones is read as is and rewritten as v2 at its next save.

What this does not fix: copies of the old `state.json` made before the upgrade (backups, an uninstall archive, a
synced folder or snapshot, or old blocks the file system has not reused) still hold the unkeyed digests, and anyone
with such a copy can still test guesses against them. Delete or protect those copies yourself. A build older than
this one refuses a v2 store (`store_corrupt` / `unsafe_storage`) instead of reading it without its tombstones, so
rolling back means restoring a pre-upgrade copy of `context/` or deleting it.

Storage fails closed (`unsafe_storage`) if the workspace, the `context` directory or its files are not owned by you,
are writable or readable by group/other, are symlinks or hard links, or contain unexpected entries.

On **native Windows** the same rules are checked with the Windows security model instead of mode bits:

- The owner must be you, the account running Ruby (the token user or its default owner). The DACL must be present.
  `context` and every file in it may grant access only to you, `SYSTEM`, `Administrators`, `OWNER RIGHTS` and
  `CREATOR OWNER`. No other account may get write access to the workspace (Everyone, Users, Authenticated Users or
  another user). Allow entries that cannot be evaluated are refused. A volume without persistent ACLs (FAT, exFAT)
  is refused.
- Any reparse point (symlink, junction, mount point) at the workspace, at `context` or at a file is refused, never
  followed. Files must be single-link disk files.
- `enable` creates `context` with an explicit protected DACL (you, `SYSTEM`, `Administrators`; inherited by its
  files), whatever the parent allows. New files are checked on the open handle before anything is written to them.
- For a whole command, the workspace and `context` stay open without delete sharing. While the command runs,
  neither they nor any folder above them can be renamed or removed, so they cannot be swapped mid-command.
- Locking is `LockFileEx` (shared for reads, exclusive for writes, blocking). The atomic save is a write-through
  `MoveFileExW`, retried for under a second while another program holds the old file open, then refused.

On any other platform every context command is refused `unsupported_platform` before a lock module is loaded, and
nothing is created.

## Item limit

The store holds 500 items by default. To allow more, add `"context_max_items"` to `judge.json` in Ruby's data folder,
with a whole number from 500 to 2000 (for example `"context_max_items": 1000`). Remove the line to go back to 500.
`context status` shows the limit beside the item count.

- The limit only decides when a **new** item is refused (`store_full`). Items already stored can still be refreshed,
  deleted and read.
- With very long items, the 16 MiB file limit can come first. Imports are then refused `store_full` below the item
  limit, and so is a longer version of an item you already hold. Reading, deleting, revoking and disabling still work.
- If you lower it below the number of items you hold, nothing is lost and the store is not treated as damaged. Ruby
  just refuses new items until enough have expired or been deleted.
- A value outside 500-2000, one that isn't a whole number, or a `judge.json` that can't be read is refused
  (`invalid_settings`) by `context status` and the import commands. A bad value also stops Ruby's check-ins until you
  fix it, as any other bad value in `judge.json` does. No message tells you.
- Ruby reads a store of up to 2000 items whatever the setting is. A store above 2000 is refused as `store_corrupt`.
  Tombstones stay at 2000 per source, and the 16 MiB file limit is unchanged.

**Going back to an older version.** An older version counts every item in the file, expired ones too, and refuses a
store above 500 (`store_corrupt`). It also refuses a `judge.json` that has `context_max_items`. Before you go back:

1. Bring the store down: `delete` items, `revoke` a source, or wait for items to expire.
2. Run `rubyctl.py context status`. This also clears expired items out of the file. `items` must be 500 or less.
3. Remove `context_max_items` from `judge.json`.

If the line stays in `judge.json`, Ruby's check-ins stop, and so do the reminders and daily messages they send. No
message tells you. If the store is still above 500, every context command is refused, including `purge`, `revoke`
and `disable`, and check-ins run without context. Nothing is deleted: update again and it works as before.

## Let check-ins read context (off by default)

Add `"read_context": true` to `judge.json` in Ruby's data folder. Ruby then shows live items to its own local model
when a check-in decides whether anything is worth a message. Remove the line or set it to `false` to stop. Without it,
none of this code runs and the prompt is the same as before. Enabling the context store doesn't turn this on.

**Which model.** Only one on this computer: the `llama.cpp` or `openai-local` client with a numeric loopback address
(`127.0.0.1` or `::1`; not the name `localhost`) and no `api_key_env`. A model chosen through Hermes, a private-network
address and an endpoint with a key never get context. If Ruby falls back to such an endpoint, that request goes out
without it. Ruby can't see what listens behind a loopback address. If you tunnel that port to another computer or run
a proxy on it, your context goes there.

**Which items.** Live `commitment`, `preference` and `development` items from allowed sources, newest observation
first: at most 8 items, 400 characters each and 3,000 characters together. With the `openai-local` client, a very full
snapshot can leave no room for context; that check then runs without it and nothing says so. Never shown: conversation summaries (any
`conversation` item and any id starting `conv:`; no setting changes this), items marked `done`, and items that look
like they hold a password or token.

**What Ruby does with them.** The items are background, marked as untrusted data. They can't be the subject of a
message. When the model has seen context, Ruby keeps only its decision and which task, event or bill it picked. Code
writes the message from that record, for example `Renew energy plan — due tomorrow.`, and drops the model's wording and
anything else it returned. If code has no wording for the pick (a question, a mail, a work or private item), Ruby asks
the model once more without context and uses that answer in the usual way. So expect plainer messages, and sometimes a
second model request, while context is in use.

**What is kept.** No item text, id or hash is written to Ruby's database, snapshots, check-in records, logs, learned
facts, benchmarks or exports, and none is sent to chat or the overnight dream. What remains is the effect: that Ruby
did or didn't send a reminder about one of your own tasks, and when. The model server you run may keep its own logs or
prompt cache. Ruby doesn't control those.

**Stopping.** Ruby reads the setting and the store again right before each request, after the answer, and right before
a message is stored and sent. After `delete`, `revoke`, `disable`, `feedback --label done` or expiry, an item is out of
the next request. An answer that is already on its way is thrown away. There is no clean-up job because there is no
copy. Two things are not undone: a reminder already sent, and a check that stayed quiet. After a quiet check Ruby looks
again when something changes, or after `max_silence_h` (3 hours by default). Adding or refreshing an item doesn't start
a check by itself.

**Finished is not forgotten.** Marking an item `done`, or letting it expire, stops Ruby from showing it. A 👍 or 👎 you
gave Ruby's own message stays, because it is about your task and holds nothing from the item. `revoke` and `delete`
also leave that rating alone, and remove the item, its text and the marks stored with it.

**Live messages go by iMessage only.** Items have no lane, and Ruby treats content of unknown lane as work. A message
decided with context is therefore sent by iMessage and never falls back to Telegram, and so are later messages about
the same item while the first one is still in the prompt (`thread_days`, 7 by default). In live mode without an
iMessage connection, Ruby doesn't read context at all and messages go out as before. Practice mode reads it either way.

If Ruby can't use the store (for example `unsafe_storage`), the check-in runs without context and doesn't say so. Check
with `rubyctl.py context status`. Ruby 0.21.1 and older refuse a `judge.json` that has `read_context` and pause their
checks, so remove the line before you go back.

## Item shape: `ruby-context/v1`

Exactly these keys: `schema` (`"ruby-context/v1"`), `source` (must equal `--source`), `id`
(`[A-Za-z0-9][A-Za-z0-9._:-]{0,127}`), `kind` (`conversation`, `preference`, `commitment` or `development`), `text`
(1–4000 characters), `observed_at` (not in the future) and `expires_at` (in the future), both ISO 8601 with an offset.

## Conversation summaries: `ruby-conversation-summary/v1`

`import-conversation` takes a **sanitized summary** that you produced and exported yourself. It is not a chat
database, transcript or message list, and Ruby never opens Hermes' session database, logs or transcripts for it.
The command reads stdin only, opens no file or database, starts no process and makes no network call.

```json
{"schema": "ruby-conversation-summary/v1", "source": "hermes-export",
 "conversation_id": "20261215_101500_a1b2",
 "summary": "Agreed to send the deck to Sam on Friday.",
 "started_at": "2026-12-15T11:00:00Z", "ended_at": "2026-12-15T12:00:00Z",
 "turns": 12, "expires_at": "2026-12-29T12:00:00Z"}
```

- Exactly these eight keys. Any other key (`messages`, `transcript`, `grant`, `command`, …) is refused
  `invalid_export:fields`; so are duplicate keys, `NaN`/`Infinity`, non-UTF-8 input and anything that is not a JSON
  object (a raw SQLite file is refused `invalid_export:not_json`).
- `conversation_id`: `[A-Za-z0-9][A-Za-z0-9._-]{0,95}`. `summary`: 1–4000 characters. `turns`: integer 1–10000.
  Timestamps carry an offset (`Z` is accepted); `started_at` ≤ `ended_at` ≤ now < `expires_at`.
- Mapping to a stored item: `id` = `conv:<conversation_id>`, `kind` = `conversation`, `text` = `summary`,
  `observed_at` = `ended_at`, `expires_at` unchanged. The mapped item then goes through the same `ruby-context/v1`
  parser, allowlist, de-duplication, tombstone and revocation rules as `import`.
- `started_at` and `turns` are metadata: checked for shape and order, then dropped. They are not stored, shown,
  ranked or interpreted, and they are not part of the identity, so an export that differs only in them is
  `unchanged`.
- Refusal codes: `context_off`, `source_not_allowed`, `empty_input`, `too_large`, and
  `invalid_export:{not_json,fields,schema,source_mismatch,id,summary,turns,timestamp,order,future,expired}`; the
  mapped item can still be refused `stale`, `deleted` or `store_full`.
- A `ruby-conversation-summary/v1` export given to `import`, or a `ruby-context/v1` item given to
  `import-conversation`, is refused rather than converted.

## Limitations

- Ruby does not produce the export. Whatever writes the summary decides what it contains; Ruby checks the shape
  and bounds, not whether the summary is accurate, complete or free of personal data. Summarize and redact before
  importing.
- One object per call; there is no batch import, no watch mode and no scheduled import.
- Conversation items are stored for local review only: they do not feed suggestions, check-ins, prompts or models.
- Reading context in check-ins was tested with invented items and written-in-advance model answers. How well a real
  model uses it was not measured.
- An item imported with `import` under an id starting `conv:` shares the identity of a summary with the same
  conversation id from the same source.
- Windows: Ruby does not repair a loose ACL. A workspace whose inherited ACL lets another account write is
  refused, and so is a `context` folder copied in from elsewhere that kept a broad ACL. Fix the ACL yourself, or
  delete `context/` and run `enable` again. Elevated (administrator) runs were not tested.
- `RUBY_NOW` sets the clock for tests and is also honoured by the installed CLI. Without it the wall clock is used.
  A past `RUBY_NOW` inherited from the environment can show an item that has expired by the wall clock but has not
  yet been removed; once any command has removed it, it cannot come back.
- Tombstones written by earlier builds that already expired and were dropped cannot be recovered; those items can
  still be re-imported once.
- Keyed tombstones protect against someone who has `state.json` alone. They do not protect against someone who can
  read the whole `context/` folder (the key is next to it, by design, so Ruby can check deletions without a
  passphrase), and they do not hide how many deletions each source has or when they happened.
- Verified with synthetic data on macOS (Python 3.9 and 3.11), on Linux in Docker (Python 3.11 test suite,
  Python 3.13 CLI journey, no network, non-root) and on native Windows 11 with Python 3.14 on NTFS (standalone CLI,
  `rubyctl.py context --data-dir` and the context test files). Not verified on real Hermes exports, bare-metal
  Linux distributions, Windows network shares or ReFS, or Python before 3.13 on Windows (CPython 3.13 is the first
  version whose `os.mkdir(path, 0o700)` gives an owner-only ACL; the tests rely on it, the store does not).
