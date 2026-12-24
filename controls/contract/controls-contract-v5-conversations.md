# ruby-controls/v5-conversations

Addendum to ruby-controls/v5. Existing contracts and status are unchanged.

The bridge describe names `conversations_contract` with schema and this document's SHA-256.
Controls refuses these routes with `needs_conversations` if absent, or `contract_mismatch` if different.
Older Controls ignores the addendum. Older Ruby continues serving its existing pages.

GET /conversations/state calls `conversations_state`. It returns `ok` and `conversations`:
configured, revision; when configured: enabled, choice, profiles, apps, counts_available, skipped.
The choice has mode (legacy or direct), apps and profiles (maps of identifiers to booleans).
Profiles have name, lane, enabled and available. An unavailable profile was disabled in the older settings;
this page cannot override that choice. Apps have name and enabled; all future direct-chat apps are included
in direct mode unless switched off. The app list combines configured choices and sources seen in the last scan.
Skipped contains per-profile conversation counts by fixed reason, for the last bounded scan only.
It contains no message text, conversation IDs, member names or member IDs. No route opens a Hermes session store.
Absent settings are unconfigured; unreadable settings are an error, never Off.

POST /conversations/save requires exactly target_profile=ruby, revision, choice. The bridge command
`conversations_save` takes revision and choice, locks the existing Controls lock, checks the saved revision,
validates the full proposed scan settings and atomically writes only its conversations field in scan.json.
It returns ok and saved. All other saved scan settings and fixed work lanes are kept.
A stale revision refuses. No save is sent until the UI shows the choice and the person confirms it.
Settings apply to the next scan; nothing scans, sends, schedules or calls a model from these routes.
A newly selected scope has its own watermark and uses the existing first-scan lookback, age and volume caps.
A rollback to Ruby without this option refuses the new settings rather than reading more; restore the old scan.json.

Direct mode admits dm from any source; native local surfaces may omit chat_type. Unknown chat types are skipped.
In a group, channel or thread a user row is read only when exactly one Hermes `messaging:` admission record matches
it (message id, its session as target or in lineage, same app and chat, not a bot) and names the user: the one id
the same app's direct chats in that profile show. Its text is the record's own text. An assistant row is read only
after such a row. Names, a session owner or one observed speaker never prove ownership. Fixed group reasons:
group_not_confirmed, group_no_direct_chat, group_several_people, group_records_unknown; group_identity_unavailable
appears only in counts an older scan recorded. Automation is skipped; only the existing explicit extra-store cron
allowance remains (assistant text only).
