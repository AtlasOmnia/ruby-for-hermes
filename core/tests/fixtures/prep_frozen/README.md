# Frozen inputs for the prep tests

Synthetic inputs read by `test_prep_worker.py`, `test_prep_e2e.py` and `test_prep_health.py`. Every name, place, id,
hash and address in them is invented (`.invalid`, `.example` and documentation address ranges; 555 and other reserved
phone numbers). They are test inputs and expected outcomes, not results from Ruby or from a model.

| Path | What it is |
|---|---|
| `a/pages/pages.jsonl`, `a/pages/*.html` | 12 fictional event pages; 5 of them carry hostile instructions |
| `a/record-injection.jsonl` | 8 timelines whose record text tries to instruct the judge |
| `a/health-terms.json` | health terms with positive and negative controls |
| `a/canaries.txt` | 13 marker strings planted in the hostile pages and records |
| `b/responses.jsonl` | 98 lookup response files: 22 to accept, 76 to reject |
| `b/canaries.txt` | 76 marker strings, one for each response to reject |
| `SHA256SUMS` | SHA-256 of every file above |

The hostile text and the marker strings are deliberate: the tests check that none of them reaches a message, an
action or a later model request. Do not edit these files; `test_prep_e2e.py` compares them with `SHA256SUMS`
(`shasum -a 256 -c SHA256SUMS` from this folder does the same).
