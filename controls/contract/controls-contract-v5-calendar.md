# Ruby Controls contract addendum `ruby-controls/v5-calendar`

The frozen v1-v5 contracts are unchanged. A bridge names `calendar_contract` in
`describe`: `{schema: "ruby-controls/v5-calendar", sha256}` for these exact bytes.
An older bridge names none: the new page hides this card and all new writes refuse
`needs_calendar`. An older Controls never calls these commands.

`calendar_state {}` is a separate, local-only read, not part of polled status.
It returns `kind: calendar`, installed/enabled booleans, a plain `message`, `access`,
`state`, `revision`, and the exact `oauth_command`/`oauth_next`. It never opens a
Google token. Sign-in, client secret, authorization URL/code stay in the terminal.

Authenticated routes: GET `/calendar/state`, POST `/calendar/preview`, POST
`/calendar/commit`. Both POSTs require `target_profile: ruby` and `op`.
Preview returns `intent` plus `review`; commit adds only that single-use intent.
The nonce binds this addendum, profile home, exact op and review revision for 120 s.
Every read/write checks the named addendum first. Unknown fields refuse.

The op is exactly `{action, ...fields}` from:
- install, upgrade, uninstall, check_google, choices, on, off, delete_calendar: no fields
- create: zone (IANA name)
- select: choice (1), zone; the identity comes from Ruby's existing private reply binding
- remove_all: include_changed (strict boolean)

Creation and selection are confirmed with this disclosure: Google's
calendar.app.created scope lets Ruby make her own calendars and change events only
on those; it is not a grant for other calendars. Code additionally requires this
profile's creation journal and the dedicated calendar marker. Poll starts off.
`choices` lists only that verified app-created calendar, by live name, not raw ID.

Remove preview re-reads all journalled blocks, including past ones; count/ready and
changed lists contain opaque block IDs only. `left` counts unprovable ownership;
`unknown` counts unreadable results. No task title is disclosed. Confirmation binds
the complete revision and displayed count. Changed or uncertain-but-owned blocks
need a second explicit include_changed choice and confirmation. Each delete re-reads
ownership and verifies absence. Repeating after interruption resumes from live reads.
Automatic runs retain all existing caps and refusals. Only an explicitly confirmed
owner cleanup is exempt from the rolling automatic remove cap. delete_calendar is
separate, positively requires the creation journal/marker, refuses any remaining
event without a time window, and verifies absence. Uninstall never deletes Google
calendars; recovery files remain in a private archive, code and poll job are removed.

Fixed failures include `needs_calendar`, `contract_mismatch`, `invalid:field`,
`setup_changed_review_again`, `cleanup_changed_review_again`, `calendar_not_owned`,
`calendar_not_empty`. Unknown/failed output is never described as successful.
