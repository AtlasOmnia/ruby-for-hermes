# Legacy Controls readers

Byte-for-byte copies of earlier releases of `ruby/controls.py`, used only by the rollback tests to prove that an
older Ruby runtime reading a newer settings file fails closed to current behaviour (never more permissive).

| File | Release it reproduces | Used by |
| --- | --- | --- |
| `controls_v1.py` | before `ruby-controls/v2` (knows `ruby-controls/v1` only) | `tests/test_max_budget.py` |
| `controls_v2.py` | before `ruby-controls/v3` (knows `ruby-controls/v1` and `/v2`) | `tests/test_max_schedule.py` |

These files are not part of the `ruby` package and are never imported normally. Each test reads the file, checks its
SHA-256 against the digest pinned in the test, and executes it as an isolated `ruby._legacy_*` module whose relative
imports resolve against the current `ruby` package. Do not edit them; a changed byte fails the pinned-digest check.

```
7bbe0d1a44db44c34bfdd6dbe0da419a4c97ef4aec914e6540b8ccac423c37b2  controls_v1.py
8b5e1af874aeb53063d6003af93c91f5bb4dd0066e65660cad18029968ff5819  controls_v2.py
```
