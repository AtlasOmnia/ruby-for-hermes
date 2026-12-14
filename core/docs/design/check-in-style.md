# Check-in style (`follow_through.check_in_style`)

Status: beta. Wording of Day Driver completion checks only; natural replies are described at the end.

## Setting

Optional key inside `follow_through` of any Ruby Controls settings document (v1, v2, v3, v4):

| value            | completion check (Day Driver `end_check`)                                         |
|------------------|------------------------------------------------------------------------------------|
| `adaptive`       | `How did <title> go? All done?` plus `You can reply done, +30, later or skip.` only on the first check of the local day, and again only after a check that went unanswered (no reply, no-reply timer fired) and had no hint. Never twice in a row. **Default** (the key is absent). |
| `conversational` | `How did <title> go? All done?` — never a reply menu, fallbacks included.          |
| `quick_replies`  | The legacy text, byte for byte: `<title>: done? Reply done · +30 · later · skip` (soft plan) or `… · tomorrow · skip` (accepted plan). **Fail-safe** when the settings cannot be used. |

- Absent = `adaptive` (`ruby.checkin_style.DEFAULT`): no settings file at all, or a readable file of any version
  without the key. Choose **Quick replies** to keep the legacy menu. The key is never filled in by validation (or by
  the page when only another field changes), so files, digests and previews without it are byte-identical to the
  pre-style baseline (pinned by `tests/test_checkin_style.py`).
- Any other value: `invalid:check_in_style` (fixed code). A neighbouring unknown key stays `unknown_field`.
- The v4 description adds `check_in_styles` and `check_in_style_default` (`adaptive`); the page shows the control
  only when they are present, and an older file shows the default. A description without a default shows Quick
  replies. The v4 contract document and `CONTRACT_V4_SHA256` are unchanged (additive description keys);
  `controls-v4.schema.json` gains the optional enum, so `SCHEMA_V4_FILE_SHA256` is re-pinned.
- Preview effects carry `check_in_style` only when the key is given.
- Save guard `field_drop` (409 through the plugin): a save without the key over a stored file that has one is
  refused unless `allow_downgrade` (the installer flag), so an older page can never silently reset the style.
- Upgrades (`upgrade_view` / `to_v4`, `with_schedule`) carry the key.
- Settings that exist but cannot be used (unreadable, invalid, another profile's) and any lookup error resolve to
  `quick_replies` (`ruby.checkin_style.FALLBACK`, the exact legacy text; `for_conn` never raises), exactly like
  every other Controls setting fails to installed behaviour.

## What it never changes

Wording only. Not when or whether a check is sent (intensity, caps, spacing, hours, HOLD / STOP / pause, busy
suppression), not requests, calendar or Todoist effects, approvals (`Reply go` plan offers and `remove / keep`
conflict questions keep their explicit wording), not start nudges or shape questions, and not which replies are
understood — reply parsing does not depend on the style (see "Natural replies" below). Follow-up nudges (`ruby/followups.py`) keep
their own `REPLY_HINT`.

## Privacy-safe fallback

`ruby.saferender.ping_ladder(..., style=, hint=)`: the first-choice text above, then `<span> <title>: all done?`,
then the colliding title replaced by the generic placeholder, then every title replaced
(`to-do` / `work item`). Every step passes the unchanged `ruby.validate` gate or nothing is sent. Conversational
fallbacks never gain a menu; the adaptive hint is fixed vocabulary only (no titles, no `tomorrow`).

## Natural replies (`ruby/dayplan/replies.py`)

Works the same in every style. Checked only after the legacy closed vocabulary (done, +30, later, tomorrow, skip,
drop, shrink, fixed time, go, remove / keep) did not match, only for a reply bound to one live Day Driver message,
and only from the authenticated sender (`feedback.grant_source`); otherwise nothing changes (legacy fallthrough).
Exact phrases only (case, spaces, trailing punctuation and curly apostrophes normalized), at most 10 words; no model.

| reply (examples)                                         | result                                                     |
|----------------------------------------------------------|------------------------------------------------------------|
| "I'm still working on it", "still on it"                 | acknowledgement; never +30, never a move. On an end check the block is left as it is (no no-reply move); a later "done" on that message still closes it. On a start nudge nothing is written. |
| "give me another half hour", "another 30 minutes"        | exactly the legacy `+30` path                              |
| "finished", "I'm done", "all done"                       | exactly the legacy `done` path                             |
| "skip this one", "skip it"                               | exactly the legacy `skip` path                             |
| "later today", "let's do that later"                     | exactly the legacy `later` path                            |
| "move it to tomorrow", "tomorrow please"                 | exactly the legacy `tomorrow` path (soft plan: local only) |
| "let's do that after lunch", "at 2pm", "in an hour", "give me an hour", "not yet", "no" | a short clarifying question; no task, calendar or to-do request. With no answer the block is left as it is (never an implicit `later`). |
| end check: "yes", "yep", "yeah"                          | never `done` (a consent word never acts): "Nothing changed yet. To mark it done, reply done." Same as a clarifying question otherwise. |
| plan message: "yes", "sounds good", "do it", "go ahead"  | one clarification; never `go`, nothing written. Exact `go` still applies the plan. |

A natural reply to an earlier day's check-in is answered "That check-in is already closed. Nothing changed." and
writes nothing (not even the asked marker). Conflict questions get no natural handling (exact words only). Confirmations are short fixed texts with no task
title, place or invented time; they use the existing confirmation path and its hourly cap.
