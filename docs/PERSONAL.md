# Personal advice • offline developer preview

Off by default. Nothing runs on import. This is a local, deterministic decision aid, not a model or a new assistant service. Try `python -m examples.personal_demo` from `core` in an isolated test environment. The demo compares a fictional person's preferred timing and priority against the same four situations with and without feedback. It doesn't contact a provider, deliver a message or measure actual users.

## Tell Ruby what fits

Use one sentence at a time. Review the interpretation before confirming. If the summary isn't right, discard it or change the sentence and preview again. Unsupported requests are refused rather than partly applied.

- “Be more aggressive about saving me money, but don't bother me with anything under $25 unless there's a deadline.” The threshold applies to savings, refunds, subscriptions and price adjustments. Exactly $25 qualifies. Unknown amounts still receive savings priority but never trigger quiet; rank alone does not verify a saving. Use dollars with up to two decimals.
- “Don't interrupt me with routine work matters during family time.” Defer routine work and meetings, not urgent deadlines. Replace *family* with *personal* to keep those matters quiet in personal time.
- “Prioritize routine work during professional time.” If contexts overlap, family time wins, then personal time, then professional time.
- “When I'm travelling alone, prioritize convenience over hotel amenities.” Requires travel topic and solo context. Amenities remain a secondary criterion.
- “When travelling with family, prefer refundable reservations, two beds and breakfast included.” Requires travel topic and family context. Missing companions do not imply solo; simultaneous solo and family labels give neutral advice.

You can also say “Please defer routine work and meetings during family time”, “On solo trips, prioritize convenience over hotel amenities”, or “Prioritize savings, but keep amounts below $25 quiet unless there is a deadline.” These are complete phrase templates, not free-form instructions.

## Correct a learned pattern

In **Setup → Explore fictional practice → Personal preferences**, choose **Edit preference** on a learned row. Check the topic, exact set of contexts, routine status and deadline condition. Choose **Prioritize** or **Lower priority**. Review, then **Save changes**, or **Cancel** without writing. Lower priority suggests deferral only without a deadline. This is an explicit exception for that situation, not a new rule for the whole topic. It takes priority over general settings, including later ones, until disabled, deleted or due for review. Edit it again to change the exception.

For a trusted caller the matching request is `{"op":"edit","id":"p1","proposal":{"choice":"prioritize"}}` (or `"lower"`). Use the actual row id and current revision. Only a learned pattern or its `exact` replacement accepts a choice. The host cannot supply new scope fields here. The original sentence-based edit API still replaces the whole rule, including scope.

## Private settings and feedback

```python
import sqlite3
from ruby import personal as p

db = sqlite3.connect(':memory:')  # synthetic only
now = 1800000000
item = dict(topic='meeting', contexts=['family'], cents=None, deadline=False, routine=True)
draft = p.propose("Don't interrupt me with routine work matters during family time.")
print(draft['summary'])  # review here; no database write
# Fictional person explicitly confirms this exact interpretation.
with db:
    state = p.confirm(db, 'fern', now, draft)
    row = state['preferences'][0]
    assert p.decide(db, 'fern', now, item)['timing'] == 'defer'
    p.manage(db, 'fern', now, {'op': 'disable', 'id': row['id']})
    p.manage(db, 'fern', now, {'op': 'undo'})
    p.manage(db, 'fern', now, {'op': 'delete', 'id': row['id']})
    p.observe(db, 'fern', now, item, 'meeting-1', 'rejected')
    assert p.decide(db, 'fern', now, item)['timing'] == 'normal'
db.close()
```

`manage` accepts exact bodies: `state` and `undo` require only `op`; `propose` adds `text`; `confirm` adds the returned `proposal`; `edit` takes `id` and a reviewed `proposal`; `disable` and `delete` take `id`. All but `propose` return `preferences` and `can_undo`. Inspect each summary, topics, contexts, source, kind, evidence counts, confidence and UTC dates privately. Enabled but inactive can mean tentative or due for review. An edited inference becomes an explicit setting. Reconfirming a rule replaces its setting and enables it. Editing into another existing rule is refused. The latest confirm, edit or disable can be undone until another settings change or fresh learning. Delete clears that recovery copy and cannot be undone.

Patterns are specific to topic, exact unordered context set, deadline and routine flags. Amounts are not retained or inferred as thresholds. Empty or contradictory contexts do not train. A deliberate rejection pauses repeats on later ticks until 24 hours after the vote (not in the same timestamp second), only for routine items without a deadline in that exact scope and profile. The pause suggests deferral without changing rank, confidence or pattern activation. An acceptance in the preceding 24 hours prevents a mixed signal from starting a pause. A later acceptance or correction ends it; ignoring a suggestion neither starts nor renews it. Disable or delete the row to stop it. Explicit priorities take precedence. Ruby checks the existing votes at decision time; no separate timer or preference is saved.

Three consecutive accepted observations raise rank; three rejected ones lower rank and suggest deferral unless due. A contrary vote suspends that trend. A correction resets the sample without guessing the replacement. If an explicit setting or disable protects the current row, a correction still cancels undo when it would restore the matching inference. Ignored events reserve only a replay marker; they never vote or extend an expiry. No channel choice, local time zone or hour-of-day is guessed from UTC. Timing describes interruption versus deferral in a situation.

Only the latest five non-silent observations within 30 days count. Evidence is evaluated at read time; an old vote aging out can end a trend before the 30-day review date. Confidence is a heuristic, not a calibrated probability: zero without a trend, otherwise 0.30 plus 0.15 per supporting observation capped at 0.90. Explicit settings have confidence 1 and stop applying after 365 days without confirmation. Their scopes discard overlapping inferred evidence and block new inference even while disabled or expired. Disabled inferred rows also stop learning. Delete removes stored preference and undo data; fresh, distinct feedback can teach again. For each affected topic, the profile keeps only a deletion cutoff in addition to replay markers. Feedback dated at or before that second is consumed without learning, conservatively including other contexts for the topic. Earlier builds did not store cutoffs; they cannot be reconstructed. This is logical deletion, not secure erasure of backups, database pages or journals.

## Host contract

Use a private, trusted SQLite connection, serializing reads and updates within a host transaction. Bind the active profile server-side; ids are local to it, not bearer tokens. Authenticate user actions, show the canonical proposal, check freshness and recheck current consent before applying. Never send memory, summaries, scopes or decisions back to a package. Reject stale or withdrawn sources upstream; this layer has no source identity. Use trusted event time, not import time. For delayed responses, bind the presentation before issuance and refuse it if the private database changed, as in `preview_judgment.Presentation`. Pass only finalized feedback tied to distinct verified suggestions, not a stream of reaction edits. An opaque event slug is consumed once per profile, even for silence. `recorded` means first receipt, not a vote. Replays return false. Map only unambiguous feedback to accepted/rejected/corrected; no response never counts as a vote.

Only call `decide` after trusted opportunity filtering. Use ordered criteria to prepare research or compare verified options, rank to break ties, and timing for optional follow-through. Normal is not a request to send; defer is for a later review and quiet is for no interruption. Re-evaluate at use time. Never change deadline capture, responsibility status, permissions, approval, budget, privacy, completion verification or safety gates. No scheduler, Controls registration, live feedback reader or execution hook is added here.

Storage initializes lazily: `personal_memory` holds a bounded pattern space and one undo snapshot per profile. `personal_seen` retains one profile-scoped digest per event indefinitely to prevent stale replay, not raw ids or message text. Use opaque random slugs, not identifiers derived from sensitive text. The host owns retention, backups and rollback. Roll back the transaction on error; to stop the experiment, stop calling it. No baseline migration needed. Older experimental engines do not understand `exact` rows or enforce cutoffs; stop using the preview rather than opening this state with one. Do not restore an older snapshot without reconciling later deletions and replay markers.

## Offline preview: timing, wording and meeting notes

The preview distinguishes “not now” from a lasting preference. One rejection can pause matching routine, undated work for 24 hours. A pattern inferred from repeated feedback stops holding an item once the item is 72 hours old. Ruby reconsiders it at the next ordinary check that wakes the judge, not necessarily at the 72-hour mark. This can take up to three more active hours. It does not guarantee delivery. A quiet period you set yourself still applies while its context is active. A deadline in the record or a recognized time cue in the note keeps the preview from classifying it as routine.

The offer check removes recognized unsupported action offers and urgency claims. If nothing usable remains, Ruby can show a neutral reminder instead, subject to privacy and validation checks. Ruby skips the extra commitment question when the offer already asks a question. These checks do not grant permission to act or verify every claim in free text. In particular, the guard does not certify pilot Todoist date wording: a known stale “due today” survives in the legacy rhythm regression. Work reminders in the shadow scan use a fixed pointer instead of model-written details. They cannot demonstrate the model’s writing quality.

Two optional helpers require a test host. The labeler uses note wording, lane, dates and supplied context, not an answer key. Its private `preview_labels` cache stores digests and classifications, not note text. The host must exclude private material before classification. Incomplete or conflicting calendar evidence at retry can stop the check with an error rather than an offer. Use a separate disposable store per profile and discard the cache with the experiment. For meeting preparation, the host supplies short numbered source lines outside the watch transaction. The selector returns line numbers, not prose. Ruby quotes at most six lines within 900 characters or falls back to a generic checklist. Check the sources: a citation shows where a claim came from, not whether it is true. Neither helper connects to your calendar, messages or files on its own.
