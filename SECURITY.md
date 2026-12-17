# Security policy

## Mission authority

Preparation consent never authorizes a provider change. Mission actions require the separate Hands executor,
its existing grant source, a qualifying channel, an exact delivered offer and a matching authenticated reply.
A dashboard confirmation cannot substitute for this reply. Undo needs its own approval. A STOP invalidates older
consent. Follow [the shutdown order](docs/MISSIONS.md#stopping-and-rolling-back) before downgrading either profile.

## Supported versions

Ruby for Hermes is a pre-release beta. Only the latest beta (`v0.1.0-beta.5`) receives fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through the repository host's private vulnerability reporting, not in a
public issue, discussion or pull request. Include the version, the steps to reproduce and what you expected.

Reproduce with invented data. Do not send real messages, calendar entries, mail, tokens, database files or logs from
your own Ruby profile. If a real file is the only way to show the problem, describe its shape (field names, sizes,
counts) instead of attaching it.

You will get an acknowledgement, and we will agree on a disclosure date with you before anything is published.

## What Ruby is designed to do

These are the protections the code is built around. Report anything that gets around one of them.

**Practice by default.** A fresh install is in practice mode (`shadow`) with every job paused. In practice mode
offers and briefs are stored, not sent; the evening shadow digest is still posted, to a Telegram chat you
configured. Live sending needs an
explicit `rubyctl.py mode pilot` or `install --live`, and Ruby's automatic safety can only ever switch back to
practice mode, never forward to live.

**No cloud model.** The model client talks only to a loopback address, or to a private-range IP literal you list
in `allowed_hosts` (including the 100.64.0.0/10 range). DNS names other than `localhost` and public addresses are
refused at configuration time. There is no cloud fallback.

**The model cannot act.** Ruby's scheduled jobs run without an agent and with no toolsets. The model returns JSON
that Ruby's own code checks against a schema. Ruby Controls registers no model-facing tool, hook or command.

**Chat replies Ruby handles in code.** The `ruby_feedback` plugin records reactions, tapbacks and replies as labels
and adds Ruby's open offers as attributed data to Ruby's own chat turns. It is not only an observer. Before any model
turn, and only for the allowed user in Ruby's home chat, it handles these in code: the phone commands `stop`,
`stop today`, `pause Nh` and `resume`, and replies bound to one exact Ruby message (`go` or `do it`, check-in and plan
words such as `done`, `+30`, `later`, `skip` or `tomorrow`, and follow-up choices). For those it skips the chat turn
and sends one fixed confirmation. Some replies are recorded and then still reach the chat: `undo` to a message that
carries an executed action queues an undo, `on it` or `done` to an offer marks it handled, and `too much` labels a
text not useful. On iMessage, a reply that is not provably Ruby's is skipped and a bare consent word gets one fixed
clarification. Other messages pass through unchanged. The model never decides any of these.

**Every outgoing line is checked in code.** Before any cap or send, `core/ruby/validate.py` drops a line that
carries something that looks like a credential, claims Ruby did something itself, names a street address or an
employee, names a protected work place, or breaks a pointer-only rule. Learned facts never store a credential.

**Protected work lane.** Records in the `work` lane (WORK) are the most restricted: their text is never written to
another lane's stores, unmapped notes default to it, and a message built from any WORK record is sent only over
iMessage. Without an iMessage binding it is held, not sent another way.

**Stops that stick.** `HOLD` stops every tick and the digest. An SMS/RCS downgrade on iMessage writes a service stop
that refuses every send on every channel until you remove it. See [docs/RECOVERY.md](docs/RECOVERY.md).

**Profile isolation.** `rubyctl.py` installs into `<Hermes home>/profiles/ruby` only. It never touches the root cron
store or the root plugins directory, and it refuses a Hermes home reached through a symbolic link.

**Credentials.** The Telegram bot token lives in the `ruby` profile's `.env`. Ruby never prints or logs it, and
`rubyctl.py` never copies credentials.

**Untrusted content.** Mail, notes and other source text is marked untrusted, capped, and kept in memory for a single
tick. Prompts tell the model never to follow instructions inside a record. That reduces prompt injection; it does
not rule it out, which is why the checks above are in code and do not depend on the model.

**Commitments ledger.** Unlike other source text, dated tasks, events, bills, goal dates, Ruby's follow-ups and the
commitments you tell Ruby (`python -m ruby.planning_commitments`) persist in the `planning_dates_*` tables of Ruby's store,
so reminders survive a collector outage. What is kept, and for how long (`core/ruby/planning_dates.py`):

- No place, description or body is stored. A `local_only` / `pointer_only` record is stored without a title.
- A collected title (Todoist, Reminders, Calendar, Bills; every lane, WORK included) is stored only while the item is
  open and due within 7 local days, the most the brief and the reminders show. A collector's next report sets it
  again. A title you told Ruby is kept while the item is open.
- A done, cancelled, passed, dismissed, merged or expired item keeps no title.
- An open item more than 30 days past due expires (closed, no title) when none of its sources reported it and nothing
  changed on it for 30 days. Telling it again or a source reporting it again reopens it.
- A closed item is deleted with its links, reminder history, shown marks and log rows 14 days after it closed, unless
  a source reported it (or you told it again) in those 14 days: then it is kept, without a title, so a dismissal or
  completion sticks.
- Shown marks older than 8 days are kept only as the latest one of their kind. Log rows (item ids and codes only) are
  deleted after 30 days. An open item's reminder history is kept, so no stage is repeated.
- These limits run on every collected tick and with `python -m ruby.planning_commitments prune`. `forget <key>` deletes one
  item and every row about it at once. A source that still has the item brings it back as a new item on its next
  report; `dismiss <key> --forever` keeps it closed instead.

## Network access

Ruby opens a connection only to what you configure:

| Destination | When |
|---|---|
| Your local model router (loopback or allow-listed private IP) | `router.json` exists |
| Telegram Bot API | Telegram credentials are in the profile `.env`: sending in live mode, the shadow digest, and a read-only group-admin check in `rubyctl.py status` / `verify` |
| Todoist API | the Todoist collector is configured (read); the optional `ruby-hands` executor, once installed and allowed past practice level, writes there |
| Open-Meteo (weather) | the weather collector is configured |
| OpenStreetMap Nominatim and OSRM (travel time) | the travel collector is configured to use them |
| The local Hermes gateway on 127.0.0.1 | look-up-only questions to other assistant profiles are configured (`asks.json`) |

Calendar, Reminders, Apple Mail and Apple Notes are read locally: Calendar and Reminders through a separate macOS
helper app that is not part of this repository, Mail's index read-only, Notes through its scripting interface. Ruby
sends no telemetry or analytics. Ruby Controls makes no network request of its own.

## Known limitations

- Beta 5 uses `America/New_York`. On `main` this is the default; you can [change the time zone and reschedule jobs](docs/USER-GUIDE.md#change-rubys-time-zone).
- The model client checks that the router is idle before each request; another client can still load a different
  model between that check and the request (a one-round-trip window, documented in `core/ruby/router.py`).
- When session scanning is enabled (`scan.json`), Ruby reads the sessions of the other Hermes profiles you list,
  read-only. A SQLite store in WAL mode (Hermes session stores, Apple Mail's index) is read only through the
  sandboxed observer in [core/SQLITE-OBSERVER.md](core/SQLITE-OBSERVER.md), which runs on macOS only. A WAL store is
  refused, not read another way, when it is idle (its writer closed it cleanly, so there is no `-wal`/`-shm` beside
  it), when its `-shm` is missing, on any other platform, or when Ruby itself already runs inside a sandbox.
- Commitments ledger limits are time-based, with no cap on row count. Open items a source keeps reporting stay as long
  as the source has them. Goal and follow-up titles follow those tables' own lifecycles. Deleted rows are removed
  with SQL `DELETE`, which does not overwrite freed database pages or older backups of the store.
