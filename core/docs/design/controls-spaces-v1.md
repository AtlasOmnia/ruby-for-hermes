# Ruby Spaces v1 — shared interface
One optional, local, default-off service. Templates cannot run code, execute SQL or initiate network requests. A Space definition is inert, not a grant. Space edits, manual entries and news settings require preview then explicit confirmation. Direct news actions are listed below. Only operator setup enables data sources or reopens a disabled store. A trusted local Desktop owner can initialize a new store by confirming a first tracker. No messaging, spend, scheduling external events, auto-actions or inferred permission.

## Python boundary
`ruby.spaces.contract.Context(data: Path, actor: str, caller: str, session: str, event: str, clock: Callable[[],int])` immutable, Unix seconds. Created by trusted adapter only, not request. data = physical workspace. Actors operator, desktop, web, session, tick. Require nonempty opaque caller/session/event. No binding inferred from a model. No private reads from unverified sessions. `ruby.spaces.service.handle(ctx, request: dict) -> dict` sole storage gateway. Strict JSON, no unknown keys. Responses `{ok:false,code:string}` (fixed errors, no exceptions/private text), or `{ok:true,...}`. Deny disabled, HOLD, wrong profile, stale, malformed and ambiguous inputs. Request `op` values:
- `status` -> enabled:boolean, contract:"ruby-spaces/v1". Only operator `enable`/`disable` and `owner` + identity (account or null to clear). No initialization on read. operator `grant`/`revoke` + id,rev,source for explicit projection. No other grant path.
- `list` optional archived:boolean -> spaces:[summary]. `show` + id, optional offset:int (0 default) -> space:detail. `export` + id -> definition (inert stripped template). summary = {id,title,rev,archived,pinned,visibility}; visibility always|weekdays|weekends|hidden. detail adds {definition,rows,total,offset,updated,projection}. rows:[{id,values}] max 50 per page. projection:{source:string,as_of:int,items:[{title:string,status:string}]} or null. Manual rows separate from derived, references rechecked before return.
- `preview` + change -> {ok:true,token,summary:string,change,expires:int}; human-reviewable exact normalized change, no hidden effects. `confirm` or `cancel` + token -> {ok:true,id,rev} (cancel just ok). Token 128+ random bits, 120s expiry checked after lock, bind to store generation, caller, actor, session and exact change/base. New event required. Single consumption under transaction, no replay effects. On disable invalidate. Service owns pending, not JS. No direct apply route for these edits. All changes except create and describe require id and rev (positive int CAS, increments even undo). Fixed kinds via change.kind:
- describe + text (normalized to create); redesign + text (normalized to revise); create + definition; revise + definition (never lose populated data); add + values; update + row (record id), values (partial); remove + row; archive, restore, duplicate, undo; preferences + pinned:boolean,visibility:string. Duplicate copies manual rows with fresh ids, no grants. Undo bounded latest manual change only. No archive refresh.
- `tick` only tick actor -> {ok:true,refreshed:int}. Only explicitly enabled sources; no implicit model, new collectors or network. `refresh.project(data:Path, source:str, now:int) -> projection or None` reads authorized current local source, never DB writes. Reproject on show to avoid returning withdrawn data. Sources goals|research, only when safe (otherwise refuse). No storing source text in undo or template.

## Interactive requests

Only trusted Desktop (verified native owner or eligible direct loopback session token) and the approved signed-in
browser account for the Ruby profile may use `assistant` and `news`. Browser POSTs require same origin. Both paths
require enabled Spaces, current authorization and no HOLD. A chat session has neither permission. Success wraps the
result as `{ok:true,result:...}`.

- `assistant` takes exactly `{op:"assistant",intent:object}` (e.g. `{"op":"assistant","intent":{"action":"ask","text":"Open my Spaces"}}`)
  or `{op:"assistant",ticket:string}` (32 lowercase hex digits). Core validates the intent. A chat proposal ticket
  travels in the link fragment, not as a credential. Either authorized path can redeem it once within 15 minutes;
  Desktop does not need browser enrollment. Redemption consumes the proposal, not a confirmation. Resolution can list,
  open, offer choices or return a review. Apply a proposed edit only via the ordinary `confirm` in that same session.
- `news` takes `{op:"news",id:string,action:string,...}` for a Tech News Space. Only the following additional fields
  are allowed. A read or successful change returns the feed, including its integer `version` (not the Space `rev`).

| `action` | Additional fields | Effect |
| --- | --- | --- |
| `read` | none | Read the local feed, not the publishers. |
| `refresh` | `version:int` | Queue a manual fetch. |
| `save`, `unsave` | `version:int`, `story:string` (64 lowercase hex digits) | Add or remove a local bookmark. |
| `settings_preview` | `version:int`, `focus:string`, `daily:bool`, `brief:bool`, `zone:string`, optional `interests:string[]` (up to eight, 2–48 characters each) | Return `{token,settings,version}` for review. Omitted interests are retained. |
| `settings_confirm` | `token:string` (43 URL-safe characters) | Apply the reviewed settings, not client-supplied replacements. |

Refresh, save and unsave are direct one-press actions: no review token. Each requires the current feed version;
stale requests fail. Refresh authorizes a separately run worker to fetch fixed public feeds and optional publisher
pictures, even if both morning options are off. The queue expires after one hour. No direct action starts or schedules
a worker or enables daily updates or a morning brief.

Show the server-returned settings and require explicit confirmation in a new event within 120 seconds. The single-use
settings token binds actor, caller, session, store and generation, STOP and pause history, Space ID and revision,
feed version, previous settings and reviewed choices. Re-read and review again after a stale or expired review.
There is no news settings cancel action; discard the token locally and let it expire.

## Definition and pure functions
`schema.validate(doc:dict)->dict`, `schema.values(definition:dict, raw:dict, partial:bool=False)->dict`, `builder.build(text:str, current:dict|None=None)->dict`, `templates.export(definition:dict)->dict`. All pure, raise ValueError with fixed code on invalid input. `build` returns definition; explicit natural language create/revise and customization, reject ambiguity, no provider. Definition exact {schema:"ruby-spaces/v1", title:str, fields:[{key:str,label:str,type:str,options?:[str]}], widgets:[{type:str,title:str,field?:str,group?:str}]}. keys lower snake ASCII <=32, first letter, no reserved prototype or code keys. Field types text,note,number,money (integer cents),date (ISO),bool,enum (options required). All optional. Widgets table,form,checklist(bool field),note(note field),board(enum field),chart(number/money field, optional group text/enum/date field),summary(optional numeric field else count),counter(number field),progress(bool field),quiz(text field question, group text answer). Pure local interactions through row changes only. No scripts. 1..24 fields, 1..12 widgets; 50 spaces, 2000 rows/space, field text 2000, note 8000, title 100, definition 32KiB, values 12KiB, request 48KiB, response 1MiB. Reject secrets, nonfinite numbers, unsafe strings, unknown keys, invalid references, duplicate fields. Templates never include data, schedules or grants.

## Controls
**First use (additive, local Desktop only).** Only an explicit `first_use: true` alongside `enabled: false` and the matching contract offers first setup. Absence is not permission. `first_preview` accepts only a create or describe change and returns the exact proposed layout for review. `first_cancel` discards a review. `first_confirm` consumes the short-lived review for the same local owner and workspace and creates the tracker. No new store on status, draft or cancellation. Reject replay, pause boundaries, a changed store, web and chat callers. This path grants no access to saved data from chat and no owner enrollment, source grants or scheduler changes.

Mounted prefix `/api/plugins/ruby-controls`; GET `/spaces/status`, POST `/spaces/request` JSON body exactly service request for list/show/export/preview/confirm/cancel/assistant/news and the local first-use requests above; GET `/spaces/mobile` gated browser page. No private output before trusted caller + bound Ruby profile. Browser same-origin checks, no sign-in or confirmation tokens in URLs, no arbitrary HTML, CSP no third parties, no-store. Controls invokes pinned child `core/ruby_spaces.py` via stdin {actor,caller,session,event,request} with trusted HERMES_HOME (workspace child), no user path or operator mode in HTTP. `ruby.spaces.cli.bridge(data:Path, envelope:dict)->dict` validates and builds trusted desktop/web context. Fail closed on older host. No raw private data in errors, logs, notifications or chat history without proven private sink.
