# Beta 7: offline watch replay

A fictional $900 stay gets a cheaper but wrong room, then a comparable $714 quote.
The shadow check-in previews $186 once, with ten minutes left to decide. A repeat
quote is suppressed. Fresh handled evidence closes the watch; replaying the quote
cannot reopen it. These are simulated decisions, not messages or bookings.

## Reproduce

From `core/`, with Python 3.11.15, pytest and the local Git object for
`dad002e0d1e04b1f8658f1997a28b1d251b33d7a` (no fetch):

```sh
python -m pytest -p no:cacheprovider -q tests/test_b7_journey.py
python tests/benchmark_b7/run.py --trace
```

Omit `--trace` for totals only. Each slot runs `ruby.tick.run` in a new interpreter
with isolated home and workspace, retaining just that case's files between slots.
The test checks persisted states and preview receipts. The runner exports Beta 6's
`core/ruby` via `git archive`, verifies its commit header and checks the imported
core location. Both builds get identical input frames, checked by SHA-256; expected
outcome labels stay in the scorer. Frozen before benchmark implementation:
`tests/fixtures/b7/cases.json` (LF SHA-256
`95e3f0610bd65fee42aa34cd95e66da6cef59ab2bc1efff3722ba054fd635133`).

## Observed on the local candidate

| Measure | Count / denominator |
|---|---:|
| Hotel opportunities previewed at first labeled eligible slot | 3 / 3 opportunities |
| No preview between eligibility and closure or cutoff (exclusive) | 0 / 3 opportunities |
| Previews at or after handled evidence | 0 / 5 handled slots |
| Unnecessary previews (outside first eligible slot or extra copies) | 0 / 3 previews |
| Shadow interventions | 3 / 25 hotel slots |
| Entirely silent hotel controls (late, already handled, noise) | 3 / 3 cases |
| Watching → handled at labeled closure | 4 / 4 closures |
| Local coverage warning flags | 1 / 1 outage |
| Verified recovery with a preview after two missing snapshots | 1 / 1 outage |
| Return checks due at labeled slot | 2 / 2 return windows |
| Explicit item registrations | 0 / 6 hotels; 2 / 2 returns |

Setup counts are successful per-item registrations, not onboarding clicks. The
harness supplies synthetic consent, thresholds and source configuration. No Mission
is created. Return windows are registered directly in the same ledger alongside
the tick: one closes on an explicit return report, the other expires. **No automated
purchase detection, return reminder or refund action** is measured. The check-in loop
records coverage from the feed read itself; recovery also
requires a real shadow decision. A warning flag is not proof of warning delivery.

Beta 6 ran 32 check-ins with the same frames through an injected synthetic mail
collector (30 available snapshots, two unavailable). It has no practice-feed
interface for these watches. Its watch outcomes are **unsupported**, not misses.
The candidate ran 32 check-ins with the hotel practice feed or separate return
ledger check. Both ended with zero offer, send-ledger and delivery rows. The
adapters differ; this is a capability replay, not a controlled model comparison.
Plain Hermes: **unavailable**, not tested. No live scheduler, model, account,
external action, time saved or real-world accuracy was evaluated.

## Ruby Controls in Beta 7

This replay does not use Ruby Controls: the harness supplies consent itself. On the
page, these watches have a **Practice watches** card on **Setup**, with **Opt in**,
**Pause** and **Revoke**; each asks you to confirm first. Beta 7 also rebuilds the
page into five places (Home, Schedule, Goals & routines, Style and Setup). Ruby's
rules and limits are unchanged. See
[Using Ruby Controls](../README.md#using-ruby-controls).
