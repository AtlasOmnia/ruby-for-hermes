# Community watches · offline developer preview

A watch tells Ruby what to look for. It cannot read your accounts, decide to send a notification, buy anything, or act on your behalf. Everything starts off. This guide describes the choices implemented by the offline engine; the Controls interface and host connection are separate integration work. The sample uses fictional records only.

## Try one: a refund due tomorrow

1. Choose **Refund Watch**. Review the request for **returns**: a returned item, whether the refund is outstanding, the expected date and amount, and confirmation of repayment. No mailbox, payment credentials or general document access is needed.
2. Simulate. A verified $30 return due tomorrow should appear. A refund already received should not. Try a $40 minimum (4000 cents): the first example should disappear too.
3. Confirm the reviewed version. It installs **off**. Set your own lead time and minimum, then enable. Confirmation never grants access; Ruby still needs separate host permission for returns. A missing permission shows as `missing_grants`. Disable instead if you do not want to share that information.
4. On a host check Ruby can flag an outstanding return once. A verified refund closes the same case; silence does not. A finding is for Ruby to consider, not a message sent or a claim filed.
5. Inspect recent activity for the last check, count and permission holds. `checked` means the check ran without new work, `limit` means the check used its allowance, and `waiting` means enabled and awaiting a check (including after permission returns before the next check). Disable pauses checks. Remove deletes the package, its settings and activity. Ruby retains replay records even for cases that did not match, so reinstalling cannot revive older evidence.

## Choose a starting point

| Watch | Minimum source scopes | When to investigate | What ends a case |
|---|---|---|---|
| Refund Watch | returns | Returned and outstanding; within 3 days or overdue | Refund confirmed |
| Travel Guardian | reservations | Reservation within 7 days or a current disruption | Travel confirmed complete |
| Subscription Watch | billing | Renewal within 7 days or verified increase over the previous bill | Cancellation confirmed |
| Meeting Ready | calendar, documents | Within 2 days, assemble the verified research, document and talking-point checklist for the meeting | Preparation confirmed |
| Warranty Watch | warranties | Within 30 days of expiry or repair still open | Repair confirmed |
| Family Coordinator | family calendar | Conflict or preparation need within 7 days | Coordination confirmed |
| Price Protection | purchases, prices | Eligible purchase still in its claim window; comparable price lower than paid | Adjustment confirmed |

Lead time affects scheduled reminders, not immediate events such as disruptions, open repairs or price changes. A nonzero minimum suppresses unknown amounts too. For a verified change in price the minimum applies to the **difference**. If either price is missing or the bill did not rise, an upcoming verified renewal can still qualify on its own. Ruby reports only the renewal, uses the current bill for the minimum, and leaves the amount unknown if unavailable. Scopes describe normalized facts, not unrestricted access. The host must match records to the same case, verify source, currency, amount, eligibility and dates, and supply a coherent snapshot. Meeting Ready groups verified evidence codes for host preparation; it does not retrieve documents or invent research. Family conflicts and eligibility must come from trusted host evidence, not a claim inside a watch.

A verified price drop or subscription increase can qualify without a known deadline (`due=None`). The host must still confirm current eligibility for an adjustment or an active subscription, the matching change signal, and both comparable amounts. A missing date is not proof of eligibility. A supplied cutoff at or before the check time rules out the offer. Renewal alone always needs a date.

Undated findings keep `deadline=False`. For example, if you confirmed a personal rule to keep savings under $10 quiet unless there is a deadline, a $9.99 undated difference stays quiet and a $10 difference qualifies. A real upcoming cutoff overrides that personal rule, not the watch’s own minimum or permissions.

## Make and share a variation

Start with a catalog copy (the template helper understands short requests like “Watch refunds”). For a travel watch that reacts only to disruptions, keep the reservation requirement but remove `near` from the triggers. Here is the complete import object:

```json
{
  "schema": 1, "engine": 1, "id": "disruptions-only", "version": 1,
  "topic": "travel", "permissions": ["reservations"],
  "require": ["reserved"], "triggers": ["disruption"],
  "complete": "travelled", "approval": "always", "stop": "verified",
  "interval": 900, "limit": 8, "defaults": {"days": 7, "min_cents": 0}
}
```

All required evidence must be present; one trigger is enough. Start from a template and remove unwanted triggers, not proof requirements. Meeting Ready can instead require only `meeting` and request only `calendar` for a simple reminder. A watch cannot invent a new source or action. One watch per topic prevents competing copies. Choose a short lowercase identifier, not a name, address or secret. Export shares the definition, including its identifier and defaults, never your local settings, history, cases or grants. Inspect it before sharing.

Preview validates each import. Unknown fields, instructions, incompatible formats, unnecessary sources and unsafe limits are refused. If review expires after 15 minutes or another change replaces it, preview again. Increase the version to update and check newly requested sources. To undo, preview the saved previous definition and confirm rollback. Both changes reset settings to that version’s defaults and turn it off; reconfigure before enabling. To back out of the feature, disable and remove watches and leave the host integration off. No existing Ruby tables are migrated.

## Offline host notes

From `core`, run `python -m examples.community_demo` in an isolated offline environment. The in-memory demo goes from preview to confirmation, configuration, missing permissions, a finding, verified closure and disable for each watch. No scheduled jobs are created.

Use `ruby.community.manage(db, profile, now, request)` with exact JSON objects; import via `preview` and confirm via `install` or `update` with the identical package and returned `review`. Parse bounded JSON rejecting duplicate keys at the transport. Never let a package call management or supply actual grants. `simulate` evaluates fictional input without consulting or changing the watch ledger. `scan(db, profile, now, facts, grants)` is host-only: supply the entire current snapshot for enabled topics, not separate partial pages. Use unique opaque occurrence IDs, a new ID for each recurring event, and a strictly newer observation second for changed evidence. Re-present still-current work on subsequent checks. A missing fact is not closure. Revalidate consent, stop conditions and identity at handoff; atomically save accepted work in the trusted responsibility layer, or roll back the scan and retry. Serialize mutations with `BEGIN IMMEDIATE`; the caller owns rollback and commit. Use a private SQLite store with default tuple rows and a trusted profile slug. Never pass real records to this prototype.

Boundaries: 128 records per snapshot; observations at most one day old; 1–90 lead days, 0–100000000 minimum cents, 300–86400 seconds between opening checks and 1–16 new cases per watch per check. Verified completions bypass the opening throttle. Each authorized observation advances the replay fence even between checks; older proof cannot close newer outstanding work. Removing a watch retains the profile, opaque occurrence ID, topic, observation time, status and (until resolved) a digest, not the raw facts. The last 50 activity entries per profile are retained. Per-occurrence replay records accumulate with unique IDs; the host must bound intake and plan retention before deployment. Responses contain no raw source text. Invalid requests raise fixed `ValueError` reasons; rollback the transaction on error. `missing_grants` is a hold, not a request to auto-connect. No real-world effectiveness, platform coverage or approval for live use is implied.
