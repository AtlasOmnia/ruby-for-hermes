# Ruby | private opportunity review

Offline local preview only, not an installation. No tools, scheduled jobs, account access, web fetching, ordering, live notification or edits. The two sample lines intentionally share a review window: the second is suppressed. To see the task on its own, feed only the second line to a fresh process.

From core with Python 3.11+ and IANA timezone data:

    python -B -m examples.opportunity_review --fictional < examples/opportunities.jsonl

JSONL in, one result per pass. One invocation is a throwaway fictional profile. A result with message=null stays quiet; receipt and reason fields are internal and are not for notification text. Invalid snapshots stop the session with a generic refusal. Never use real data here.

Each row contains now (UTC seconds), generation (positive grant epoch), snapshot. Update observed and the calendar on every permitted review. A private review lasts 15 minutes from review_at, not a sliding timestamp. Quiet is local start/end in minutes. Budget and reserved (0–3) represent a rolling day and capacity withheld for other work. Preserve real deadline capacity outside this demonstration. Supply complete busy intervals, locations only when independently known, and both optional namespaces (null to disable). Times are integer seconds; no implicit home assumption. Change generation on any permission or binding transition. The Python Practice host requires a separate dedicated trusted SQLite connection, fresh synthetic shadow permit, stable clock and coherent callbacks. Suppression persists across restarts only if the host keeps that database. Recreate neither database nor policy silently; checksum and metadata checks are not protection from deliberate full rollback. Keep database private. Reconcile expired state outside the preview.

Discovery uses a finite host-supplied register of stated preferences and time-limited explicit or category grants. A category may match any stated favorite in the approved region, without a task. The host supplies a curated public catalog, independent sources, complete records and prior high-water history including cancellations. This is not automatic learning or a browser. Refresh outside the nightly window too. Only matching fresh sources count. Sale, registration and show clocks are distinct. Calendar fit means attendance plus travel, not ticket availability or permission to buy.

Task inputs use typed descriptions, never guessed from private free text. For fold_towels, sort_batteries, dryer_vent and repot_basil the host can omit effort, hours, place, minutes and supplies to get conservative home defaults. Other types require explicit estimates. These are heuristics, not learned durations. Missing supplies yield a question, not an order. A reply with feedback [{"id":"<receipt>","action":"missing"}] while a supply question remains open produces one direct offer to compare supplies. No actual search occurs.

For dismissal use action dismiss. For one requested return use snooze or follow_up with at (future UTC seconds, at least an hour from initial display and before the original actionable window closes). Supply all current data again. A changed context, expiry, blocked window or withdrawn consent can prevent the return. No repeated chase. No model can authorize or bypass these decisions.
