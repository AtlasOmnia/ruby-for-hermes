# Rate a native suggestion locally

From `core/`, use the same Hermes Python and Ruby profile as for notice setup:

```sh
~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices review
# For a suggestion shown as [H1], choose one:
~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices feedback H1 helpful
~/.hermes/hermes-agent/venv/bin/python rubyctl.py notices feedback H1 not-helpful
```

Use the exact tag without brackets. For a different Hermes root, append
`--hermes-home ROOT` to each command. Review displays private text locally;
reading alone records nothing. Feedback writes `useful` or `not_useful` to the
existing feedback table with source `native_owner`. Repeating the command
replaces that label, not other sources. No free text, API, reaction or chat reply
is accepted as owner feedback. It never sends, cancels, confirms delivery or
authorizes action. Even a pending notice can still go out after a negative rating.

Feedback is stricter than review: it requires an unambiguous open personal offer
without a proposal, in pilot mode, with the same active native route and no
hold or intervening stop. A pending handoff must be less than an hour old;
a taken handoff remains eligible until the offer expires or closes. Missing,
changed or unavailable routes refuse the write. Exit codes: 0 saved, 1 refused,
2 usage or profile error.

Offline example: `python -m examples.notice_feedback_demo` uses a temporary
store, a fixed clock and a simulated active route.
