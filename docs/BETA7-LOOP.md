# Beta 7: shadow mail loop

Ruby can watch fictional hotel, return and renewal mail through check-ins, as practice.
It works out when it would have surfaced each deadline and records the reply.
The loop creates no live offers, sends no messages and takes no external actions.

The loop is opt-in and runs only in shadow mode. It is reached only through the existing
`tick.run(practice_feed=MailFeed(...))` seam, so the tick's own gates apply first: shadow mode,
the current check-in slot, DND/HOLD/STOP and the strict synthetic firewall. It adds no scheduler and
does not connect to a mailbox. The `practice_holds` table stores
held corrections between check-ins (see *Corrections*); it holds only keyed digests, revisions and
epoch times.

## Modules

- **`ruby/mail_watch.py` (FR1).** `discover(item, ...)` reads one trusted `MailItem` through
  `mail_intake.inspect_mail(mode="evidence", whole_body=True)`. It returns exactly one of:
  - `Discovery`: day-only or exact terms
  - `Hold`: review-only
  - `Ignore`

  Identity (occurrence, revision), lane, protection and sender authentication come from the
  trusted source, never from the content. `MailItem.authenticated` defaults to `False`; only an
  explicit `True` is parsed, anything else is `Ignore("unauthenticated")`. The functions that check an independent record are
  `corroborate`/`corroboration` (for a Discovery) and `hold_corroboration` (for a Hold).
- **`ruby/shadow_policy.py` (FR2, FR4).** A pure `assess(signal, proof, policy, now, check=, observed=)`
  function that returns a `Choice` with a fixed reason token. It checks:
  - evidence, revision, chronology and freshness
  - handled and permission
  - that the terms are exact
  - the lead window, confidence, value and urgency

  A `Proof` counts only when its source set `authenticated=True` (see *Trust and clock*).
- **`ruby/shadow_loop.py` (FR3, FR5).** `MailFeed.process` handles the read, corroboration,
  scheduling, decision and release phases in one transaction. It reuses:
  - `responsibilities` for watches, generations and tombstones
  - `watch_health` for coverage and revoke
  - `watch_controls` for the grant
  - `watch_feedback` for receipts and replies
  - `caps`

  `respond(conn, receipt, label, ...)` handles replies.

## When mail becomes a watch

| Mail | Independent record | Result |
|---|---|---|
| Exact instant | none needed | Watch on the mail's instant (excluded from scoring: unlabeled) |
| Day-only | exact, same local day, same kind, fresh, permitted, corroborated | Watch on the record's instant |
| Day-only | none, not independent, or a different day | Review-only or `disagreement`. Never previewed. |
| Ambiguous (`uncertain`, `multiple_dates`) that states the kind's own term on one date | exact, same occurrence and revision, same kind, on that stated day, fresh, permitted, corroborated | Watch on the record's instant |
| Ambiguous, with no such statement, or a closure, hedge or sensitive word | any | Hold: vetoes every kind of that occurrence at that revision |
| Quarantined, unverified tail, layout, alternative disagreement, injection | any | Hold, never upgradable |
| Unauthenticated, blocked lane, protected, no consent | any | Ignored, never parsed |
| any | record not explicitly `authenticated=True` | The record is refused as `unauthenticated` (`unverified` in policy). It never upgrades, lifts a Hold or closes a watch. |

A **claim** in ambiguous mail must meet all of these:
- It sits on one visible line with a single named calendar date.
- The same line names the kind's own term: *cancel* for hotel, *return* or *refund* for return,
  *renew* or *next charge/billing* for renewal.
- The line has no hedge (`document_intake._STOP`).
- No closure, inactive, sensitive or control signal appears anywhere in the mail or its subject.

A claim is never evidence on its own. It only limits which independent record may confirm the
held occurrence. The terms, including the deadline, always come from the record.

The template case shows how this works. A confirmation with check-in, check-out and
cancellation dates produces exactly one claim, for the cancellation day. A record for the
check-in day is therefore refused with the reason `day`.

**Corrections.** A higher trusted revision whose record confirms the new day is a new
generation. Receipts from the old generation are refused (`replaced_evidence` in the frozen
case). A correction mail without a matching revision record stays a Hold and vetoes every kind
of the occurrence at that revision and older. The hold is stored in `practice_holds`, so the veto
keeps applying on later check-ins and after a restart, after the correction mail has left the read
batch. Older watches it fences report `review_only` and get no receipt; a receipt already issued
for a fenced generation loses its preview row, so a reply to it is refused.

A stored hold is lifted for one kind only when an authenticated exact record at that revision
corroborates the kind on a day the mail claimed, or when a newer revision of that kind is admitted.
The claimed day is stored only as a keyed digest, never as a date. Holds are deleted in the same
transaction when the occurrence is forgotten or the scope is revoked, when every kind is terminal
or newer, or once nothing is left to fence and the hold has expired (see *Limits*).

**Later check-ins.** The store keeps evidence digests and timing metadata, not raw mail. When no mail arrives, a day-only
watch is explained by re-deriving its terms from the record's kind, the record's price (if any)
and the stored deadline. Those terms count only if they hash back to the stored evidence. This
is how a disagreement stays `disagreement` on later check-ins.

**Late records.** A record can arrive after the mail, at the same revision:
- *Day-only watch.* When the watch is due (or its mail is delivered again) and an authenticated,
  fresh, exact record corroborates it on the same local day, the row is rewritten in place to the
  record's instant. The rewrite is guarded: same scope, item, revision and stored day-only evidence,
  and only to a later instant on the same day. Exact-against-exact conflicts at one revision stay
  blocked as `disagreement`.
- *Held ambiguous mail.* A record whose own kind and local day match a stored claim lifts the hold
  for that kind through `hold_corroboration`, and the watch takes the record's terms.

## Follow-through (FR3–FR5)

The loop applies these gates in order, earliest deadline first:
1. coverage
2. controls
3. corroboration
4. freshness
5. confidence
6. value
7. lead window
8. deferral
9. quiet hours
10. daily budget

What the loop does in each situation:
- **Receipts:** each generation is surfaced once. `later` defers it and allows one
  reconsideration (`MailFeed.reconsider`, default 1). A `later` binds to the generation it
  answered: it still defers a re-issued revision with identical terms, but a correction that
  changes the terms is surfaced on its own. `handled`, `dismiss` and `correction` close the watch and keep it silent. With
  no reply, the receipt stays `unknown`, and it expires at `min(deadline, surfaced + 48h)`.
- **Outage:** a single latched warning, then a fresh recovery.
- **Controls:** pause, STOP and revoke stop the read itself. Forget removes the payload and the
  replies. Forget and revoke also delete the stored holds of that occurrence or scope (SQLite
  triggers, same transaction).
- **Generations:** a new account generation has a separate scope. A corrected item can change revision within that scope.

## Trust and clock

- **Authentication fails closed.** `MailItem.authenticated` and `Proof.authenticated` both default
  to `False`. Only the boolean `True` counts; a missing attribute, `1`, `"true"` or `None` does not.
  In `corroboration` and `hold_corroboration` the check runs right after the shape check, before
  any comparison with the record's content. Trust is never inferred from mail text, terms,
  confidence, corroboration or labels. The flag is set by the trusted source; this repository
  does not verify where a record came from.
- **Clock window has no tolerance.** A record must be observed at
  `signal.checked_at <= proof.checked_at <= now`, where `now` is the evaluation instant:
  - earlier than the watch's own observation: `chronology` (it may predate a correction)
  - later than `now`: `stale` in policy, `chronology` in intake
  - fresh while `now < min(checked_at + fresh_s, valid_until)` in policy (`fresh_s` default 900 s);
    intake uses `MAX_AGE` in place of `fresh_s`
- The release phase reads `clock()` once. It must be timezone-aware and not earlier than `now`,
  or the batch is dropped. Candidates are reassessed at that instant, and a release proof older
  than the decision proof becomes `stale`.
- **Adapter obligation:** a snapshot adapter must stamp `checked_at` from the loop's evaluation
  clock, no later than that evaluation's `now`. A source that stamps its own later wall-clock read
  time is refused on purpose.

## Reproduce

Use a full Git clone of [Ruby for Hermes](https://github.com/AtlasOmnia/ruby-for-hermes) with the Beta 7
development branch checked out. Start at the repository root with Python 3.11.15, pytest and IANA time zone
data available. The tests and demo use fictional inputs and need no accounts or running Hermes instance.

```sh
cd core
python -m pytest -q -p no:cacheprovider tests/test_loop_*.py
python -m examples.loop_demo
```

For the comparison, stay in `core/`. The runner uses `git archive` and checks the exact baseline commit ID.
A source ZIP is not enough. If the object check fails, the comparison cannot run from that checkout; the
runner does not fetch missing history. The journey tests also need this history. Only the demo works without it.
The frozen fixture records its original development snapshot for provenance; the public comparison
uses the pre-loop commit below, with general work and business exclusions instead of site-specific ones.

```sh
git cat-file -e 'f6df3f32c5ddde4cd796c19c8fbe434f6e00c069^{commit}' && python tests/benchmark_b7m/run.py
```

`run.py` replays the frozen corpus `tests/benchmark_b7m/cases.json` (sha256
`62df610e…5ce8`, 47 cases, 151 steps). It runs every step in its own isolated interpreter against
a persistent disposable workspace. An independent scorer reads only the observed store, the
receipts, health and controls, and compares them with the labels after execution. Beta 11 renamed
two invented people in the corpus, which changed its checksum; the replay results are unchanged.

## Observed on the local candidate (fictional, offline)

The frozen corpus does not exercise the authentication default, stored holds, generation-bound
`later` or late records. Those are covered only by the offline unit tests
(`tests/test_loop_auth.py`, `tests/test_loop_late.py` and the other loop suites). The table below
is unchanged by them.

| Measure | Base f6df3f3 | Candidate |
|---|---:|---:|
| Expected surfaces found | 0/26 | 26/26 |
| Missed / false / repeat | 26 / 0 / 0 | 0 / 0 / 0 |
| Correct silence | 113/113 | 113/113 |
| Decision agreement | 25/139 | 139/139 |
| Replies (accepted or refused as labeled) | 4/10 | 10/10 |
| Final receipt labels | 0/24 | 24/24 |
| Coverage outage evaluations / coverage-lost cases | 0/5, 0/1 | 5/5, 1/1 |
| Delivered / actions / raw text persisted | 0 / 0 / no | 0 / 0 / no |

Excluded from scoring: unlabeled and unsupported cases (4 cases, 5 evaluations). They are never
counted as misses. See the [frozen cases](../core/tests/benchmark_b7m/cases.json) and [scorer](../core/tests/benchmark_b7m/score.py).

## Limits

- These are fictional, offline, synthetic replays only. They are not real-mail accuracy. Real
  validation needs fresh consent and is still open.
- A claim in ambiguous mail is a lexical consistency check. It never grants authority. Mail that
  needs a layout scan (complex CSS) never yields a claim.
- Occurrence identity depends on trusted metadata. A merchant that splits one booking across
  threads creates two watches.
- The authentication, hold, `later` and late-record behavior is tested only against fictional
  in-memory records and a disposable store. No real record source, mail account or clock adapter
  has been connected.
- `authenticated=True` is a promise from the record source. The loop cannot detect a source that
  sets it falsely.
- There is no clock tolerance. A source with clock skew, or one that stamps its own later read
  time, is refused (`stale` or `chronology`) instead of being accepted.
- A stored hold at revision R also fences a later *exact* mail at the same R. Only a
  claim-matching record at R or a newer revision lifts it.
- A hold with nothing left to fence is kept until `max(observation + 14 days, end of the latest
  claimed day)`. After that, a delayed lower-revision replay of a kind that was never watched is no
  longer fenced.
- A stored claim matches exactly one day: the record's own local day.
- A late same-revision upgrade happens only when the day-only watch is due or its mail is
  delivered again, and only to a later instant on the same local day.
- On later check-ins, a day-only watch with no record reports `unverified` rather than
  `review_only`. Both are silent.
- `respond` returns only accepted or refused, so refusal reasons are not observable.