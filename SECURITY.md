# Security policy

<a name="mission-authority"></a>

## Prep work authority

Preparation consent never authorizes a provider change. Prep work actions (`missions` in commands) require the separate Hands executor,
its existing grant source, a qualifying channel, an exact delivered offer and a matching authenticated reply.
A dashboard confirmation cannot substitute for this reply. Undo needs its own approval. A STOP invalidates older
consent. Follow [the shutdown order](docs/MISSIONS.md#stopping-and-rolling-back) before downgrading either profile.

## Supported versions

Ruby for Hermes is a pre-release beta. Only the latest source preview (Beta 16.1: Ruby 0.26.1, Controls 0.16.1)
receives fixes. The last tagged prerelease, `v0.1.0-beta.5`, no longer does.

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
offers and briefs are stored, not sent; the evening digest is still posted, to a Telegram chat you
configured. Live sending needs an
explicit `rubyctl.py mode pilot` or `install --live`, and Ruby's automatic safety can only ever switch back to
practice mode, never forward to live.

**No cloud model.** The model client talks only to a loopback address, or to a private-range IP literal you list
in `allowed_hosts` (including the 100.64.0.0/10 range). DNS names other than `localhost` and public addresses are
refused at configuration time. There is no cloud fallback.

**The model cannot act.** Ruby's scheduled jobs run without an agent and with no toolsets. The model returns JSON
that Ruby's own code checks against a schema. Ruby Controls registers no model-facing tool, hook or command. The
optional web-lookup worker (profile `ruby-prep`, below) follows the same rule: its one job is a no-agent script with
no toolsets, its profile config is `toolsets: []` with no model or MCP block, and its one model call sends messages
and a JSON schema only, without tools, to a model on a loopback address.

**Support levels grant nothing.** The level chosen in Ruby Controls changes the rules Ruby's model decides with, how
many questions it may ask a day and, from Active up, whether it may suggest a new day or a web lookup. Every level
shares one safety block that tells the model the level allows no new action. Nothing a level suggests happens until
you reply `go` to that exact message, through the same checks as any other ask-level offer.

**Quote comparisons use only what you typed in.** The comparison step (`core/ruby/assignments/`) calls no model, opens no
connection, sends no message and never writes a goal. It reads only Ruby's own store, settings and stop files. It
runs only after you press **Start** for the exact version you reviewed, and stops at your stop date and check limit. HOLD, a
STOP and closed hours stop it too. Vendors, amounts and dates are stored unencrypted in Ruby's `ruby.db`, like Ruby's other
records. Closed and cancelled comparisons are kept.

**Chat replies Ruby handles in code.** The `ruby_feedback` plugin records reactions, tapbacks and replies as labels
and adds Ruby's open offers as attributed data to Ruby's own chat turns. It is not only an observer. Before any model
turn, and only for the allowed user in Ruby's home chat, it handles these in code: the phone commands `stop`,
`stop today`, `pause Nh` and `resume`, and replies bound to one exact Ruby message (`go` or `do it`, check-in and plan
words such as `done`, `+30`, `later`, `skip` or `tomorrow`, and follow-up choices). For those it skips the chat turn
and sends one fixed confirmation. A one-word check-in answer (`done`, `+30`, `later`, `skip`, or `tomorrow` on an accepted plan) is applied
without a confirmation and still reaches the chat. Some replies are recorded and then still reach the chat: `undo` to a message that
carries an executed action queues an undo, `on it` or `done` to an offer marks it handled, and `too much` labels a
text not useful. On iMessage, a reply that is not provably Ruby's is skipped and a bare consent word gets one fixed
clarification. Other messages pass through unchanged. The model never decides any of these.

**Every outgoing line is checked in code.** Before any cap or send, `core/ruby/validate.py` drops a line that
carries something that looks like a credential, claims Ruby did something itself, names a street address or an
employee, names a protected work place, or breaks a pointer-only rule. Learned facts never store a credential.

**Protected work lane.** Records in the `work` lane (WORK) remain restricted; unmapped notes default to it.
Work text can leave through an explicitly confirmed private Telegram, Discord or Matrix destination, without a Mac.
The service/employer disclosure is required per exact account, user and destination. Membership and permission are read
again before dispatch; groups, a changed destination and a revoked grant are refused. No work permission is inferred
from a model, a directory label or Matrix's `m.direct`. Unknown delivery never permits a retry or fallback. The current
Matrix bridge refuses encrypted/E2EE-enabled paths because the installed host retries ambiguous E2EE errors.
Composers leave ineligible work items out and retain personal ones. Local-only still requires the unchanged iMessage
path. Existing `imessage_only` callers stay strict. No work-task changes or work in a Hermes model request is authorized.
Controls exposes the setting behind an optional addendum; older Controls/Ruby keep their existing settings path.
Channel qualification used invented membership/send answers only; real Telegram, Discord and Matrix were not tested.

**Stops that stick.** `HOLD` stops every tick and the digest. An SMS/RCS downgrade on iMessage writes a service stop
that refuses every send on every channel until you remove it. See [docs/RECOVERY.md](docs/RECOVERY.md).

**Profile isolation.** `rubyctl.py` installs into `<Hermes home>/profiles/ruby` only. It never touches the root cron
store or the root plugins directory, and it refuses a Hermes home reached through a symbolic link. The optional
`prepctl.py` installs into `<Hermes home>/profiles/ruby-prep` only, and Ruby's own install leaves out the worker's
network code (`ruby/prep/worker.py`, `ruby/prep/adapters.py`).

**Credentials.** The Telegram bot token lives in the `ruby` profile's `.env`. Ruby never prints or logs it, and
`rubyctl.py` never copies credentials. The optional `ruby-prep` worker uses whatever web providers you set up for
the `ruby-prep` profile with Hermes' own tool setup (`hermes -p ruby-prep tools`); any key those providers need is
kept by Hermes in that profile's own files. `prepctl.py` never places, reads or prints a key and never writes the
profile's `web:` settings: `verify` reports only whether a search provider and a page-text provider are configured,
and `uninstall` leaves the `.env` in place.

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

## Optional Spaces, chat links and Tech News

Local first use is separate from browser access, chat links and fetching news. [Spaces](docs/SPACES.md) · [Chat links](docs/SPACES-MOBILE.md) ·
[News worker](docs/NEWS-WORKER.md)

**What the code enforces**

- **Creating the first tracker.** On a new Mac setup, confirming the first tracker enables local Spaces. The existing Desktop access rules accept a native owner grant or a local non-browser client with the loopback session token. Keep that listener private; see the loopback limitation below. Neither chat nor a signed-in browser can enable Spaces. First use cannot reopen a disabled store. Mere suggestions and drafts do not save a tracker.
- **Separate permissions.** Approving a browser account, connecting goals or research and setting the address for chat links remain operator tasks in the terminal.
- **What needs confirmation.** Space edits, manual entries and Tech News settings require a review and explicit
  confirmation with a single-use token within two minutes, by the same caller in the same session and surface.
- **Three direct Tech News actions.** Trusted Desktop and the approved signed-in browser can use `refresh`, `save`
  and `unsave` in one press. Ruby checks access and the current feed version, not a review token. Saving or removing
  a bookmark is local. Refresh queues a request for up to an hour. A separately run worker can then fetch public
  feeds and optional pictures even with daily updates and the morning brief off. It enables neither and starts no worker.
- **The browser page needs two things:** a signed-in browser session of a dashboard that requires sign-in, and the one account
  you approved. A shared session token isn't accepted there, because it doesn't say who is asking. Writes must come from the
  page's own address, and a request that names another profile is refused.
- **Chat cannot read saved entries.** It builds the preview from the message alone. Link creation checks the store’s authorization metadata, not saved entries. A change link carries a random
  one-time code after `#`. It can be redeemed once within 15 minutes by the approved browser account or trusted Desktop.
  It is not a sign-in or a confirmation. Chat stores a pending proposal, not an edit. Turning Spaces off, changing the account, a STOP or a HOLD ends it.
- **The address file is private or refused.** `workspace/controls/spaces_chat.json` and its folder must be closed to other
  accounts. Ruby doesn't repair permissions or fall back to another address. `links status` never prints the address.
- **The news worker** sends plain requests to the fixed publishers below, without cookies and without following redirects.
  Nothing about you, your topics or your bookmarks is in them. It treats every feed as untrusted text.

**What it can't protect**

- **The rest of the dashboard.** Approving an account for Spaces protects Spaces only. Anyone who can sign in to that dashboard
  can reach other Ruby Controls features and Hermes' own pages. Conversation Memory rejects browser sessions.
  Use this setup only if you are the only person who signs in.
- **Your network.** Ruby doesn't create or check your address, certificate, proxy, sign-in or network rules. You confirm these
  yourself, and Ruby takes your word for it. Hermes switches profiles on a `profile` parameter, so your HTTPS front end must
  refuse one.
- **Loopback is a deployment assumption.** For Spaces and Conversation Memory, a header denylist catches some
  proxies, not a local forwarder that sends none of those headers. A remote holder of the required session token
  could then look local. Never forward the token-authenticated loopback listener.
- **What you type in chat.** Your message, Ruby's preview, the link and your host name are visible to the chat service. In
  ordinary chat the chat model set for the `ruby` profile sees them too, and it may be hosted.
- **A lost phone.** `owner --clear` closes Spaces, but the phone stays signed in to Hermes. Set a new dashboard password as well.
  [All the steps](docs/SPACES-MOBILE.md#if-a-phone-is-lost)
- **A restored backup.** It brings back old approvals, and can bring back ended sign-ins and an old password. Keep Hermes' current
  sign-in files and clear the old permissions while Ruby is on hold. [Steps](docs/SPACES-MOBILE.md#go-back)
- **Other programs running as you.** Spaces, headlines and briefs aren't encrypted, and any program running as your account on
  the computer can read them.

Not checked: a real phone, a real private network, sign-ins other than Hermes' username and password, Linux and Windows.

## Conversation Memory

The card in Ruby Controls changes three Hermes settings of the `ruby` profile, and only after you review and confirm: the
conversation size and two that decide when older messages are summarized. It may also store the earlier limit in the
plugin's own settings. The adapter makes no model or network request of its own. Checking model limits can still run
provider code through [normal Hermes plugin discovery](docs/PROVIDER-RUNTIME.md#which-plugins-can-run-during-setup).
A larger size can send more of the chat to your chat model with each message.

The dashboard checks review expiry itself. The helper also checks the dashboard's deadline under the configuration
lock. That second check assumes `time.monotonic()` readings share a clock across both processes on the same host;
without a common clock origin, the helper's comparison is unreliable.

## Optional web lookups (`ruby-prep`)

None of this has been tested against the real search or page-text services. Every test uses fake providers. This
release has been installed and run in one maintainer's `ruby` profile on macOS, where messages Ruby delivered over
iMessage were observed, but web lookups and the `ruby-prep` worker were not turned on there, so no real lookup has
been made. It has not been installed on any other platform.

When the optional `ruby-prep` profile is installed, Ruby may offer to look up the dates of a public event or
performer named in one of your items. These rules are in code:

- **When.** Only at the Active, Close and Max levels, only while web lookups are on (`rubyctl.py lookups on`; if you
  never chose `on` or `off`, only on a check where Todoist day suggestions are on, which means Todoist changes at `ask`,
  or at `act`, which the model's offers treat as `ask`), and only while the prep profile counts as
  installed and running: `prepctl.py`'s manifest is a regular file holding a JSON object, the prep queue folders
  exist, and the worker wrote its heartbeat within the last 10 minutes. The worker writes the heartbeat on each poll
  only when its settings file is usable and names a model. Any doubt means no lookup. A paused poll job stops the
  heartbeat, so offers stop within 10 minutes; the same check runs again when you reply `go`.
- **What you read is what is sent.** The offer shows the two parameters, an event or performer name (3-48 characters)
  and a city (2-32 characters), word for word in quotes. Both must appear in the item's own title, or, for an email
  (personal or business), in its subject (ignoring case and spacing); the city may instead be the one lookup city you
  set yourself. They may hold only letters, digits, spaces and `' ’ & . -`, and nothing shaped like a web address.
  The worker's search query is exactly those quoted words, built in code. A request whose parameters differ from the
  shown ones is refused.
- **An email's subject is written by its sender.** Anyone who can email you chooses the words a lookup for that email
  could use, and a sender who also controls a web page could shape the result. What protects you: the offer shows the
  exact words that would be sent; nothing is sent until you reply `go`; work mail is never used (it is pointer-only);
  a subject with a recognised health word is refused like any other item; and the answer comes back only as fixed
  fields (dates, venue, source domain) labelled "From the web, not verified".
- **Never for these items.** WORK, local-only and pointer-only items; an item whose own category is `health`, or that
  is connected with a learned fact, goal or question in category `health`; and any item or parameter containing a
  word from the health list. The list is one constant in `core/ruby/prep/health.py` (63 entries): the health words
  Ruby already uses to skip mail, the 20 frozen evaluation terms, and further words such as doctor, Dr, dentist,
  therapist, counselling, psych-, rehab, physio, oncology, chemo, fertility, IVF, support group and AA/NA meeting.
  Words match on word edges only, in any case, with plural endings, after accents and invisible characters are
  removed; "AA" and "NA" alone match only in capitals. Connected means: a question about the item (or a record the
  judge related to it), a goal whose progress cites the item, or an active learned fact with at least one source the
  store links to the item (your answer to a question about it, or a profile ask about it). A health fact Ruby knows
  about you in general (learned from memory, sessions or conversation, with no link to the item) does not block
  lookups for unrelated items; only word matches and records linked to the item do. Ruby checks all of
  this before it offers and again, with the records as they are then, before it issues the request on your `go`;
  the worker checks the same word list again before any network call.
- **Your reply is the only authority.** A reply `go` or `do it` from the allowed user to that exact delivered message,
  within 24 hours and not before a STOP, issues one request and one single-use grant bound to the request id, the
  action type and the parameter hash. Both expire after 2 hours. The worker verifies the grant against the reply
  sources set in its own `prep.json` and against STOP. At most 3 requests are issued per local day. A response can
  never create a request or an action.
- **What the worker fetches.** It reads at most 8 search results and drops every result that is not a public
  `http(s)` address: IP literals, local names and any host that resolves to a loopback, private, link-local or other
  non-global address are dropped before any fetch. It fetches text for at most 3 pages, 8000 characters each, 20
  seconds per page and 60 seconds in total. Links inside pages are never followed.
- **What comes back.** One tool-less model call on the loopback address picks a page number and typed fields. Code
  checks them: a real calendar date, a venue of 2-60 characters with no link shape and no phone-number-length digit
  run, and a city that must equal the approved one. Code, not the model, sets the fetched address; Ruby shows only
  its domain, as plain text.
- **What Ruby's models see.** Results are stored in Ruby's own prep tables, never as offers. Ruby's model is shown
  only a content-free record per result (kind, age, request id) and the lookup city you set. Tests with planted
  marker strings check that result text reaches no later model request, offer text, thread block or the chat
  context Ruby adds to its own chat turns.
- **What you receive.** One message under the fixed label "From the web, not verified", sent through Ruby's usual
  validator, message budget and send gates. An unanswered request ends after 2 hours with one "did not complete"
  notice.

## Network access

Ruby opens a connection only to what you configure:

| Destination | When |
|---|---|
| Your local model router (loopback or allow-listed private IP) | `router.json` exists |
| Telegram Bot API | Telegram credentials are in the profile `.env`: sending in live mode, the evening digest, and a read-only group-admin check in `rubyctl.py status` / `verify` |
| Todoist API | the Todoist collector is configured (read); the optional `ruby-hands` executor, once installed and allowed past practice level, writes there |
| Open-Meteo (weather), `api.open-meteo.com` | the weather collector is configured |
| Open-Meteo city search, `geocoding-api.open-meteo.com` | only when the user presses Search cities in Controls; sends the city query, not notes or bills |
| Google sign-in, `oauth2.googleapis.com`, and Google Keep, `keep.googleapis.com` | Google Keep for Google Workspace is set up (`notes.keepworkspace`): one token request signed with the administrator's service-account key, then read-only list requests for the one configured address |
| OpenStreetMap Nominatim and OSRM (travel time) | the travel collector is configured to use them |
| The local Hermes gateway on 127.0.0.1 | look-up-only questions to other assistant profiles are configured (`asks.json`) |
| `techcrunch.com`, `www.theverge.com`, `feeds.arstechnica.com` and `www.engadget.com` | only when you run or schedule the Tech News worker and an update is due: the publishers' public feeds |
| `techcrunch.com`, `platform.theverge.com`, `cdn.arstechnica.net` and `s.yimg.com` | the same run, for at most 10 small story pictures, and only if Pillow is installed |
| The home channel you name, through `hermes send` | the check monitor is on (`rubyctl.py monitor enable`, off by default): one fixed text per outage, and `monitor test` |

The optional `ruby-prep` worker adds these destinations. They are contacted from the `ruby-prep` profile, never from
Ruby's own profile, and only after you accepted a lookup and while the worker's poll job is resumed. Ruby codes no
web provider of its own: search and page text go through Hermes' own `web_search` and `web_extract` tool functions,
to **whatever web providers you configured for the `ruby-prep` profile in Hermes**:

| Destination | What it receives |
|---|---|
| The web search provider configured for the `ruby-prep` profile: `web.search_backend` in `~/.hermes/profiles/ruby-prep/config.yaml`, else `web.backend` (`web.use_gateway: true` = Hermes' managed Tool Gateway) | The quoted words you were shown, `"<name>" "<city>"`, asking for at most 8 results, plus whatever that provider's Hermes integration sends with a search (for example its API key). |
| The page-text provider configured for that profile: `web.extract_backend`, else `web.backend` | The address of each page to read, at most 3 per lookup, one per call. Depending on the provider, it fetches the page itself (the page site then sees the provider's request) or Hermes fetches it from your computer. |
| The page sites themselves | A request for the page, when the configured page-text provider fetches from your computer. |
| Your DNS resolver | The host name of each search result, resolved before the worker decides whether to fetch it. |
| Your local model on a loopback address (`prep.json` `model`) | The fetched page text, for the one extraction call. |

A local model does not make a lookup private: the words and page addresses go to these third parties, and their terms
apply.

When the profile names no search provider or no page-text provider, the worker sends nothing: the request fails with
a content-free code (`search`) and you get the usual "did not complete" notice. Hermes' own autodetection and its
keyless free tier, which Hermes uses when nothing is configured, never count as a choice. Two Hermes settings can
still add destinations after a provider you chose fails a call: `web.keyless_rescue` and `web.keyless_fallback` (both
on by default in Hermes) retry that one call on Hermes' keyless free-tier providers. Set both to `false` in the
`ruby-prep` profile if you want only the providers you named. Hermes' web tools may also keep page text in that
profile's own cache (`cache/web`), as they do for any Hermes web call.

Calendar, Reminders, Apple Mail and Apple Notes are read locally: Calendar and Reminders through a separate macOS
helper app that is not part of this repository, Mail's index read-only, Notes through its scripting interface. Ruby
sends no telemetry or analytics. Ruby Controls makes no network request of its own.

The opt-in [wider mail search](docs/USER-GUIDE.md#find-bills-youve-already-opened) reads more of Mail's index: subject
lines from the last 30 days in every folder except Sent, Drafts, Outbox and Trash. For mail that looks like a bill and
isn't in spam, it also reads the start of the message file for its sender-check headers, unless mail bodies are off. The
model you configured gets the kind (bill, renewal or deadline), date, account name and read state, not the subject,
sender or folder. From spam it gets only a count. The message Ruby sends you does quote the subject, sender and folder.
It is kept with her other messages, and like them it is given to the chat model when you talk to Ruby. The search is read-only.

## Known limitations

- Beta 5 uses `America/New_York`. On `main` this is the default; you can [change the time zone and reschedule jobs](docs/USER-GUIDE.md#change-rubys-time-zone).
- The model client checks that the router is idle before each request; another client can still load a different
  model between that check and the request (a one-round-trip window, documented in `core/ruby/router.py`).
- When session scanning is enabled (`scan.json`), Ruby reads the sessions of the other Hermes profiles you list,
  read-only. A SQLite store in WAL mode (Hermes session stores, Apple Mail's index) is read only through the
  sandboxed observer in [core/SQLITE-OBSERVER.md](core/SQLITE-OBSERVER.md), which needs macOS, or Linux 6.2 or newer with
  Landlock. A WAL store is
  refused, not read another way, when it is idle (its writer closed it cleanly, so there is no `-wal`/`-shm` beside
  it), when its `-shm` is missing, on any other platform, or on macOS when Ruby itself already runs inside a sandbox.
- Commitments ledger limits are time-based, with no cap on row count. Open items a source keeps reporting stay as long
  as the source has them. Goal and follow-up titles follow those tables' own lifecycles. Deleted rows are removed
  with SQL `DELETE`, which does not overwrite freed database pages or older backups of the store.
- Web lookups (`ruby-prep`) are untested against real providers: no real provider was called in testing. The
  worker's calls to Hermes' `web_search_tool` and `web_extract_tool` were written against the Hermes source and tested
  only with fakes in their place. That a no-agent script job can import Hermes' web tools was checked once, offline,
  by importing them (no call) the way Hermes' cron runner starts a `.py` job on a managed install
  (`cron/scheduler_script.py`); `prepctl.py verify` does not check it.
- Hermes' web tools take no timeout. The worker abandons a search or page-text call that outlasts its time budget
  (20 seconds per call, 60 seconds for all pages) and moves on, but the abandoned call may still finish in the
  background until the job ends.
- Health detection for lookups is a fixed word list plus the `health` category of the item and of the learned facts,
  goals and questions connected with it. A word list cannot catch every health topic: an item with none of the
  listed words and no connected `health` record (for example "see Patel 3 pm") is not caught, and the words you read
  in the offer, before you reply `go`, are then the only safeguard. A goal, a question or a learned fact is connected
  only through the item references the store records, so a general `health` fact with no link to the item does not
  stop a lookup for it. The check also refuses ordinary uses of a listed word (for example a band called "Therapy
  Lanterns", a street called "Clinic Avenue", "Psychedelic Furs" or "Dr Who"); that over-refusal is deliberate.
- Health is the only topic excluded besides WORK, local-only and pointer-only items. A task titled with a friend's
  name and a venue would send that name to the search engines once you accept; the quoted words in the offer are the
  only control for that.
- A quoted reply to a lookup result message can carry its date, venue, city and domain into Ruby's chat turn: when
  you reply by quoting a message, the chat gateway may include the quoted text in what Ruby's chat model sees. Ruby
  stores no offer for a result message, so its feedback plugin does not attach it, but it cannot remove a quote the
  gateway adds. That is gateway behaviour outside Ruby and was not tested here.
- Speaking through your main assistant (the `ruby_relay` plugin, [docs/HOST-RELAY.md](docs/HOST-RELAY.md)): the
  assistant has no tool that reaches Ruby, but the plugin reaches Ruby through a local program
  (`python -m ruby.relay_cli` in Ruby's profile) and Ruby cannot tell who started it. Any program running as the same
  operating-system user, including an assistant that is allowed to run terminal commands, could start it and send
  Ruby what looks like your reply in the confirmed chat. Ruby adds no secret for this: a secret the plugin holds sits
  in files and memory that the same user can read, so it would not stop such a program. With approvals through your
  assistant on (off by default), such a reply could approve a change Ruby suggested there, within the same limits as
  your own reply. If one of your assistants may run terminal commands, keep approvals through your assistant off.
  Turning them on adds one entry to `ruby-hands`' `hands.json` for exactly that chat and person; turning them or the
  relay off removes it. Before every message the plugin asks the chat service, with the assistant's own account,
  whether the chat is still private with the confirmed person (Telegram, Discord and unencrypted Matrix only); if not,
  nothing is sent and nothing goes elsewhere. Each message gets at most one attempt on the service.
- Ruby and the `ruby-prep` worker run as the same operating-system user. The prep queue folders are created with mode
  0700, which keeps other users out but not other programs running as you. Such a program can read a request file
  (including its parameter hash) and write a matching file into `responses/`. Ruby reads only the response file of
  each of its own open requests, accepts it once and only with that request's hash, and still applies every field
  check, so such a file can show at most the typed fields under the "not verified" label.
- Code does not refuse a past or cancelled event date. The worker's model is told to report only a confirmed,
  upcoming date, and code checks only that the date is a real calendar date; a stale page can still produce a past
  date.
- The heartbeat shows only that the worker polls with usable settings. It does not show that a web provider is
  configured or working: a lookup you accept in that state ends with the "did not complete" notice. For up to 10
  minutes after the poll job is paused Ruby may still offer a lookup. Any program running as the same user can
  write a heartbeat file; the only effect is an offer with no worker behind it.
