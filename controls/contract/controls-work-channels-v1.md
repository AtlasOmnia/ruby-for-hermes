# ruby-work-channels/v1 — Controls addendum

Optional and independent of the frozen Controls v1-v4 contracts.
`describe-work-channels` returns ok, contract, contract_sha256. Only a matching
addendum enables the optional `/work-channels` route and card. Older Controls
never requests it; older Ruby answers unknown_command and the card is absent.

`work-channels` accepts exactly one object:
- {op: saved} returns contract, revision, personal, work, options (always empty),
  unavailable, held and checked: false, from this computer only. No service, chat or
  membership is contacted. GET /work-channels runs saved.
- {op: status} returns the same fields with options and checked: true, after fresh service
  and membership reads. The page runs it only on Check my channels (POST {op: check}).
- {op: select, choice} confirms a full-text destination (work starts off).
- {op: work_on, choice, confirmation} confirms the service/employer disclosure.
- {op: work_off} revokes work grants in one step, without contacting a service.
- {op: disconnect} holds full-text sending and revokes work grants.

An option contains platform, destination, choice, work_enabled, confirmation,
disclosure and replies. Choice binds the service-proved exact identity and
selection revision. Confirmation also binds the work-grant revision and disclosure.
Neither identity, capability flags nor credentials are accepted from the browser.
The backend adds the authenticated target_profile guard to every POST and removes
it before dispatch. Errors expose fixed codes only. POST never retries, and an
unknown response is displayed as unconfirmed, never as unchanged.

Fresh membership is required at review, selection, work enable and send. Work off
and disconnect do not require membership or a working service. Destination changes,
groups, stale choices and unavailable hosts cannot fall back to another channel.
The schema version is unchanged; selection and grants use lazy side tables.

Discord and Matrix are minimum one-way routes: no verified reply or action authority.
Their interactive plans and support remain unavailable. Matrix encrypted rooms and
E2EE-enabled adapters are refused: the installed host can retry an ambiguous E2EE
send; no plaintext alternative or credential copy is permitted.
