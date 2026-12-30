"""The judgment step of a tick (S4/S5, spec §5–§8, §10). Shadow mode never calls the sender; pilot sends.

Order, once the slot is due and judgment is configured (``collectors.json`` + ``router.json``):
1. Snapshot (S2) + open session-scan candidates (S3) -> one record list; a partial calendar skips (``skipped_source``).
2. Wake gate (``wake.evaluate``) against the last *successfully judged* state. No wake -> ``gated_silent`` and no
   router traffic at all.
3. §8 wait-for-busy: ``router.wait_ready`` (openai-local and hermes: ``router.wait_available``, see below) up to the
   band deadline (``judge.json`` ``deadlines_s``; the tick keeps its single-flight lease meanwhile). Deadline passed -> ``skipped_busy``; offline -> ``skipped_offline`` — S14.3: only
   after re-polling an offline router for ``offline_grace_s`` (default 90 s, never past the band deadline; the count
   is recorded as ``offline_retries``). After a wait
   longer than ``rejudge_after_s`` (5 min) the snapshot is re-collected at the real current time and re-gated.
4. Judgment (``judge.judge``; it re-polls, normally instantly). S14.3: a transport error before any response
   (RemoteDisconnected / reset / first-byte timeout) re-sends the request at most once while time remains
   (``transport_retries``); a request that got any response is never re-sent. If *that* call waited > 5 min (the
   GPU was taken between poll and request), the snapshot is re-collected and the judgment repeated once
   (``rejudged``).
5. Invalid output -> ``failed`` (``invalid:<reason>``); offer/question -> ``validate.validate`` (lane policy; S13.1: the
   WORK context includes WORK-lane / local_only learned facts, ``validate.fact_records``) ->
   rejection ``failed`` (``validator:<rule>``). Neither advances the wake state (the
   ``nothing_needed`` silence does, see F9); neither consumes the slot.
6. A usable judgment (silent, or a validated offer/question) advances the wake state (``last_evaluated_hash``).
7. Delivery gates *after* validation, at the real post-wait time: HOLD re-checked (``held``), band unchanged (``band_changed``), not expired,
   question rules (S6 ``ruby/questions.py``: ≤ 1/day ``question_budget``, never overnight, never the same normalized
   question ``question_repeat`` or item ``question_item_repeat`` within 30 days, never when an answer already settles
   it ``question_answered``; an asked question gets a ``questions`` row), the S13.1 per-topic cooldown / feedback
   mute (``ruby.cooldown``: ``cooldown`` / ``muted`` / S14.2 ``acknowledged`` / S14.4 ``followup_cap``; the offer's
   validated ``related_refs`` join its topic; silent, shadow and pilot alike; the topic is recorded once the
   offer reached the user; S14.4: a passed commitment owes one check-in, ``ruby.commitments``),
   then caps/spacing (``caps.send_decision``; R6: the Controls level's day cap / gap when Controls is in force, else
   the legacy ramp, ``caps.offer_limits``; shadow is uncapped) and, on a fresh live install's install day, the
   first-day guard (``caps.first_day_block``: ≤ 2 live texts in total, ``first_day_cap``). Passing offers are
   written to ``offers`` as
   ``prepared`` — ``shadow = 1`` in shadow mode (never sent; the S5 shadow digest shows it).
8. S5, pilot only: ``sender.deliver_offer`` re-validates the text, writes ``send_claimed`` and makes one
   ``sendMessage`` call (``sent`` / ``unconfirmed`` / ``send_refused:<why>``). Shadow mode has no code path to it.
   S10 (spec §15.4): an offer's optional ``proposed_action`` (or, for a dream-connect candidate, its stored one) is
   checked in code before the validator (``acting.check_proposed``: allowlist, param schema, lane, budget, level). A
   rejected action leaves a plain offer (``action_outcome = rejected:<code>``). practice / ask add one generic line
   to the offer text ("would …" / "Reply go and I'll …") and a proposal row linked to the offer. PLAN-R3 T3 (J11,
   RC10): ``act`` is handled as ``ask`` here (``acting.judge_level``, ``action_outcome = act_as_ask``): the ask-level
   offer goes out with its reply line and a tick never enqueues a request.
Tick focus (2026-12-04): before any router traffic, ``_held_back`` lists the records Ruby must not offer now — the
record's own topic is cooling down / muted / acknowledged / at its follow-up cap (the same ``cooldown.block_reason``
and parameters as the delivery gate, item keys only) or the user is handling it (``ruby.handling``). Held records stay
in the prompt as context under a ``NOT NOW`` section; if every record is held the tick ends ``gated_silent`` /
``all_held_back:<reasons>`` with no model call (wake state not advanced). If the judge still picks an item the topic gate or a
handling marker blocks, it is re-judged once (``refocus``) with that ref added to NOT NOW — only when no stale-snapshot
re-judgment happened, so a tick never makes more than two judge requests. Windows, caps and every gate are unchanged.
Planning policy: right after ``commitments.observe`` the fresh collected snapshot (unfiltered, trusted sources only) feeds
``planning_dates.observe`` and ``planning_verify.reconcile_pending`` (``ruby.planning_policy.fresh_snapshot``); owner-approved
learned rules (``ruby.steering.learned_*`` -> ``ruby.planning_learn``) are applied in code -- quiet_source / quiet_before records join the pre-judge held-back set (``learned:<kind>``; all
held -> no model call), a pick of one is refocused once and otherwise dropped at the delivery gate, and a
flag_incomplete rule appends its fixed note to a statement made while its source could not be fully checked (dropped
as ``learned_flag_unfit`` if the flagged text fails the validator, never sent unflagged).
Beta 6 model4: with an explicit Hermes model route (``router.json`` ``"client": "hermes"``, a host-injected
``hermes_model.HermesModel``) step 3 waits with ``router.wait_available`` (no GPU / slot / idle claim; every revocation,
budget and network check runs there) and step 4 names its scope (``purpose="judge"``) and the prompt's WORK /
local-only taint (``restricted``), so a cloud route refuses a tainted snapshot before any request. A refusal ends the
tick ``failed`` / ``router:error:refused:<code>``; nothing is judged and nothing falls back.
Issue #3 (owner decision): on a route treated as remote (anything but a reviewed local one) the check-in leaves out,
before the request is built, what the overnight dream leaves out: records and learned facts without an explicit
personal / business lane, marked ``local_only`` or ``pointer_only``, or holding a secret Ruby recognises
(``_may_leave``, the one rule the rhythm slots use too), earlier messages that are WORK or of unknown taint
(``threads.tainted``) or in which Ruby recognises a secret (``_holds_secret`` over the whole thread: her earlier text,
the user's reply, what changed since; review 7), and patterns about WORK (``learn.may_leave``). The rest is judged; the count is a gate note
``work_excluded:<n>``. Left-out records count as unreviewed, so no "nothing else" claim passes over them (§7.1, as for
records omitted for length), and the prompt then carries one fixed note (``prompt.LEFT_OUT_NOTE``; no count, no
names) that the list is not complete. Opaque identifiers (``_ID_KEYS``) are not read for secrets. With no record
left -- at the first collect or at any re-collect -- the tick ends ``gated_silent`` / ``all_work_excluded`` (no
request; held records as with ``_all_held``). The refusal above stays the backstop for anything still restricted.
Review 10: before each hosted request is sent (the first one, the stale re-judge, the refocus) the request as built is
read whole once more with the router's final secret check (``router.holds_secret``). If Ruby recognises a secret in
it, it is rebuilt without any earlier-message thread; if it still holds one, also without the records and learned
facts whose own rendered text holds one (``_rendered_secret``); then also without the whole learned profile, the
steering page, the preferences and the prep note (``SECRET_STEPS``) -- each counted in ``work_excluded:<n>``, the
step reached as ``secret_rebuild:<1-3>``; no record left = ``all_work_excluded``. What that cannot clean is refused by
the router (``refused:secret_detected``).
Opt-in ``openai-local`` client (Ollama, LM Studio, ...): step 3 also waits with ``router.wait_available``. The server can
show that the model is available, never that it is idle, so nothing here records a free slot; the GPU lease, offline
grace, deadlines, retries and skip reasons are those of the llama.cpp client. A snapshot too long for one message of
that client is rendered again with a smaller budget (``_local_chars``); the dropped records are counted as usual.
The llama.cpp client is unchanged.
Beta 6 runtime6: ``run(task_binding=..., channel_binding=...)`` come from the user's saved choices
(``ruby.provider_runtime``). A task binding joins the snapshot (``snapshot.build(task_binding=)``) and, after the
planning policy, ``task_sources.sync_snapshot`` writes its items to the dates ledger; a channel binding is passed to
``sender.deliver_offer`` so a pilot offer goes only to that private chat. Without them nothing changes.
9. S5: the final records of every gated/judged tick are saved for the bench (``tick_snapshots``, mail bodies
   dropped, 14 days) unless ``digest.json`` ``capture_snapshots`` is false.
PLAN-R3 T3 (live path only; the synthetic preview keeps its own opt-in level): the trusted Controls level is read
ONCE per tick (``tick_level``: the settings ``controls.begin_tick`` loaded for this tick; absent, invalid, doubtful,
``quiet`` / ``current`` / ``custom`` / ``off`` = base rules) and that one value sets ``rules_version`` (so a slider move
wakes a fresh judgment), the prompt's rules, the wake gate (at ``max`` only a real reason wakes, ``wake.real_change``;
once only urgent texts are left today nothing else is judged, ``_spent``) and, at
``max``, the judge deadline (capped at ``judge.MAX_LEVEL_DEADLINE_S`` in every band; the tick lease is sized from the
capped value, ``lease_ttl``). No record content can set it. If a fresh read after a judgment finds another level, the
result is dropped (``failed`` / ``level_changed``): nothing is sent, the wake is not consumed and the next check judges
again. Thinking and the reply budget are per call (``judge.call_settings``); without a thinking switch the sampler
records ``thinking: unavailable``.
PLAN-R3 T4 (RC8, RC9, N3-N5): at the Active, Close and Max levels, while ``todoist.reschedule`` is at ``ask`` (``act``
counts as ``ask``; decided once per tick, ``_suggest``), the prompt uses the ``day_suggestion`` variant and eligible
Todoist records carry code-computed ``suggest_days`` (``suggestions.annotate``). An offer's ``day_suggestion``
``{item_ref, day}`` rides on the existing ``todoist.reschedule`` proposed action: ``suggestions.check`` (same item,
eligible lane, no done-claim, a day recomputed in code) and then ``acting.check_proposed``; a refusal leaves the plain
offer (``suggestion = rejected:<code>``). The code-built sentence with the day and the reply line is added after the
date correction, through the wording guard's bound-suggestion case, only when the whole text fits ``MAX_TEXT``.
Questions use the per-level daily cap (``questions.daily_max``, J5) of the same level.
F9 (second tuning round, after a real full-size profile ran at Max), live path only:
- A thinking call asks for ``reply_tokens`` + ``judge.THINKING_TOKENS``. A reply cut off by the allowance with no
  whole answer is ``failed`` / ``truncated`` (not ``invalid:schema``); a truncated thinking call is asked again ONCE
  with thinking off (``truncated_retry`` in the gate reason) only while fewer than two requests were made and the
  judge deadline has time left, so the two-request budget of ``lease_ttl`` holds.
- ``clean_model_text`` removes what only code may write from the model's text before anything else reads it: a
  leading label such as ``Project · topic —`` (no code adds one on this path), any ``(Practice: ...)`` note and any
  ``Reply go ...`` sentence. So exactly one practice note or reply line, the code's, can be in a message. F11: notes
  are removed to their matching parenthesis (or, unclosed, to their sentence end) and only when they read as the
  code's note; ordinary ``(practice: ...)`` prose and a label that is the item's own name are kept; English only.
- After the wording guard removed something from an offer about an item with a title (or a bill's payee), the
  remainder must still name the item (``offer_text.name_item``): if not, the deterministic ``Reminder: <name>``
  wording leads and the kept sentences follow (``renamed`` in ``guard_codes``); if the item cannot be named that way
  the offer ends ``guard_unnamed`` / ``dropped`` (F11: unless the item is time-critical by the code's measure; then
  the guarded wording is sent unchanged, as before F9). Never for WORK-lane, local_only or pointer_only items.
- The nothing-needed silence is decided on the model's own text, before the wording guard can rewrite it
  (``offer_text.only_nothing_needed``): a text that only says nothing is urgent or needed, or that was only a practice
  note or reply line, is not sent. Never for an item that is time-critical by the code's measure, nor when code bound
  a proposal or added its own question. The wake state advances, unless a shown item is time-critical or a
  shown task has a time later today.
- At a template level (Balanced and above), when the guard removed every question and proposal of a text, no
  proposed action, day suggestion or lookup was accepted, code adds no ask line and the item is not time-critical by
  the code's own measure (``wake.time_critical``, never the model's flag), the offer ends ``guard_emptied`` /
  ``dropped``. Both endings are judged silences: the wake state advances, no offer or topic row is written.
- Opt-in (``judge.json`` ``english_only``, off by default; nothing of it runs without): the checks on the model's
  wording read English, so a wording that cannot be recognised as English
  (``offer_text.recognised_english``; titles may be in any language) is not sent: an offer goes out as a wording built
  from the record (``language`` in ``guard_codes``), a question ends ``guard_language`` / ``dropped`` unless the item
  is time-critical, which is then reminded of the same way. An item without a name of its own (a mail has only its
  sender's subject), or whose title no wording may repeat, ends ``guard_unnamed``; a time-critical one is sent
  without its title (``untitled``). These silences keep the wake while a shown item is time-critical or a
  shown task has a time later today. Every silence and delivery rule still applies.
- Pilot: at most one sent judge-path message (offer or question) per rolling ``JUDGE_SPACING`` (60 min, between the
  checks' scheduled times: F11), at every
  level, unless the item is time-critical by the same code measure (``judge_spacing`` / ``dropped``). It is the last
  delivery gate, nothing is recorded for the item and the wake state from before the judgment is restored. Hands
  reports, mission offers, follow-ups, replies, rhythm briefs and day-plan pings neither count nor are held. Practice
  (shadow) mode is not spaced (pinned: shadow has no cap or spacing); its questions already count toward the
  per-level daily cap (``questions.questions_asked_today`` counts practice and pilot rows alike).
- Local context (``judge.json`` ``read_context``, off by default; ``ruby.context_judge``, docs/CONTEXT.md): the first
  request may show live context items to a loopback model. Only its decision and item are used, with a message written
  by code; otherwise the tick asks once more without context (``context_retry``). If a shown item is gone before the
  message is stored, it is dropped (``context_changed``) and the wake state from before the judgment is restored.
The tick row gets gate decision/reason, wait/polls, hashes, sampler, tokens, latency and refs — never offer text,
record content or prompts.
"""
from __future__ import annotations

import re

import json
from datetime import datetime, timedelta
from pathlib import Path

from . import am_reconcile, schedule_evidence
from . import (acting, actions, caps, changes, commitments, controls, cooldown, findings, handling, judge, learn,
               learned, local_chat, open_items, planning_policy, patterns, prompt, questions, saferender, secrets, sender,
               snapshot, steering, store, suggestions, task_sources, threads, validate, wake)
from .collectors import base, mail_wider
from .router import HOSTED_ID_KEYS, Router, holds_secret as _request_holds_secret, opaque_ids as _opaque_ids
from .schedule import WEEKDAY_LANES, current_zone, band_at, to_local, to_utc, weekday_lane_ok

QUESTION_REPEAT_DAYS = questions.REPEAT_DAYS
CANDIDATE_LIMIT = 50
NEW_PLACES = 10  # issue #35: of these, kept for items newer than the overnight queue (``_choose``)
DEFERRED_LIMIT = 500  # S14.1: not_before times handed to the wake gate (newest first)
ROUTER_SKIPS = {"busy_timeout": "skipped_busy", "offline": "skipped_offline"}


_NOTHING_NEEDED_RE = re.compile(
    r"\b(?:nothing(?:['’]s|\s+is)?\s+(?:pressing|urgent|needed|required)|nothing\s+needs\s+(?:you|doing|to\s+be\s+done)|"
    r"no\s+action\s+(?:is\s+)?(?:needed|required))\b", re.I)
# F9: what only code may write. A label such as "Project · topic —" at the start of a text is never added by code on
# this path (the model copies it from its thread context), and the practice note and the reply line are added by code
# for a checked action only (``actions.practice_line`` / ``ask_line``): the model's own are removed first.
_LABEL_WORD = r"[^\s·:—–]+"
_LABEL_RE = re.compile(rf"^\s*{_LABEL_WORD}(?:\s{_LABEL_WORD}){{0,2}}\s*·\s*{_LABEL_WORD}(?:\s{_LABEL_WORD}){{0,2}}"
                       r"\s*(?:[—–:]|\s-)\s+")
# F11 (G3-6): a note is the model's copy of the code's only when it says what Ruby would do or that nothing changes
# (``actions.practice_line``); ordinary prose such as "(practice: scales, then Chopin)" says neither and is kept. A
# note is removed up to its matching ``)`` (nested parentheses included) or, unclosed, to the end of its sentence.
# A reply line is any sentence telling the user to reply / respond / answer / say / type / send "go" (quoted or not).
# English only: a non-English note or reply line is not recognised (the nothing-needed check does not rely on them).
_PRACTICE_OPEN_RE = re.compile(r"\(\s*practice\s*:", re.I)
_PRACTICE_MARK_RE = re.compile(r"\b(?:would|I['’]d|nothing\s+(?:changes|changed|is\s+changed|will\s+change)|"
                               r"no\s+changes?)\b", re.I)
_SENTENCE_END_RE = re.compile(r"[.!?。！？؟](?=\s|$)")
_REPLY_GO_RE = re.compile(r"\b(?:reply|respond|answer|say|type|send)(?:\s*[:,])?\s+(?:back\s+)?(?:with\s+)?"
                          r"(?:the\s+word\s+)?[\"'“‘«]?go(?![\w-])", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.!?。！？؟])\s+")
JUDGE_SPACING = timedelta(minutes=60)   # F9: at most one judge-path message per rolling hour (``_spaced_out``)


def _without_practice_notes(text: str) -> str:
    out, i = [], 0
    while (m := _PRACTICE_OPEN_RE.search(text, i)) is not None:
        depth, end = 0, None
        for k in range(m.start(), len(text)):
            depth += {"(": 1, ")": -1}.get(text[k], 0)
            if depth == 0:
                end = k + 1
                break
        stop = _SENTENCE_END_RE.search(text, m.end())
        if stop is not None and (end is None or stop.end() < end):
            end = stop.end()            # unclosed (or closed only after the sentence ended): up to the sentence end
        end = len(text) if end is None else end
        if _PRACTICE_MARK_RE.search(text, m.end(), end):
            out.append(text[i:m.start()] + " ")
            i = end
        else:
            out.append(text[i:m.end()])
            i = m.end()
    return "".join(out) + text[i:]


def _label_names_item(label: str, rest: str, item) -> bool:
    """F11 (G3-6): the label prefix holds a word of the item's own name and the rest of the text does not name the
    item: the "label" is the item's name ("Rent · Water: both are due Friday." about the water bill), kept."""
    from . import offer_text
    if not item:
        return False
    return bool(offer_text._name_words(label) & offer_text._name_words(offer_text._name(item))) and not (
        offer_text.names_item(rest, item))


def clean_model_text(text: str, item=None) -> str:
    """F9: the model's text without the parts only code may write: a leading label prefix, any ``(Practice: ...)``
    note and any ``Reply go ...`` sentence. Nothing else changes (a stripped label's sentence gets its capital).
    F11 (G3-6): nested and unclosed notes, reply lines anywhere in a sentence and quoted ``go`` are removed; ordinary
    ``(practice: ...)`` prose and a label that is ``item``'s own name are kept (English only, see ``_REPLY_GO_RE``)."""
    out = _without_practice_notes(str(text or ""))
    m = _LABEL_RE.match(out)
    if m and not _label_names_item(out[:m.end()], out[m.end():], item):
        out = out[m.end():]
        out = out[:1].upper() + out[1:]
    return " ".join(" ".join(s for s in _SENTENCE_RE.split(out) if not _REPLY_GO_RE.search(s)).split())


def _unread(text: str, item: dict, refs: dict) -> bool:
    """The model's wording is not recognisably English, so the checks on offers, promises, practice notes and reply
    lines cannot read it (``offer_text.recognised_english``)."""
    from . import offer_text
    return not offer_text.recognised_english(text, item, refs.values())


def _keeps_wake(p) -> bool:
    """A shown item is time-critical, or a shown task has a time later today: a silence must not use up its wake."""
    return any(wake.time_critical(a) or ("task_due_today" in a["buckets"] and a["minutes_until"] is not None)
               for a in (p.annotations.get(ref) for ref in p.refs) if a)


def _record_wording(item: dict, refs: dict, now: datetime, time_critical: bool) -> str:
    """What replaces an unread wording: "" (the wording guard then writes its own named reminder, or WORK its fallback
    wordings), except that a timed calendar event today or tomorrow says when and a leave-by names its event. Built from
    the record alone; never for WORK-lane, local_only or pointer_only items."""
    if validate.pointer_only(item):
        return ""
    if item.get("event_ref") and time_critical:
        event = refs.get(item["event_ref"]) or {}
        title = " ".join(str(event.get("title") or "").split())
        return f"Time to leave for {title[:120]}." if title and not validate.pointer_only(event) else ""
    when, _ = saferender._when(item, now) if item.get("source") == "calendar" else (None, "")
    title = " ".join(str(item.get("title") or "").split())
    return f"{title[:120]} — {when}." if title and when and when.startswith(("today at", "tomorrow at")) else ""


def _untitled_wording(item: dict, now: datetime) -> str:
    """For a time-critical item whose own title no deterministic wording may repeat (it reads like a claim or an
    address): the bare fact and time, without the title. "" when the record gives neither."""
    if item.get("event_ref"):
        return "Time to leave for your next event."
    when, _ = saferender._when(item, now) if item.get("source") == "calendar" else (None, "")
    return f"You have an event {when}." if when and when.startswith(("today at", "tomorrow at")) else ""


def _check_time(at: datetime) -> datetime:
    """F11 (G3-5): the scheduled time of the check that ran at ``at`` (its tick's start): the */30 cron grid slot,
    in local time, so cron jitter and the time a judgment took never shift it."""
    local = to_local(at)
    return to_utc(local.replace(minute=local.minute - local.minute % 30, second=0, microsecond=0))


def _spaced_out(conn, at: datetime) -> bool:
    """F9: a judge-path message (offer or question) was already sent in the last ``JUDGE_SPACING`` (pilot). Only
    this path's own rows count (``prompt_hash`` is set by the judge alone): hands reports, mission offers,
    follow-ups, replies, rhythm briefs and day-plan pings neither count nor are held. Practice (shadow) mode is not
    spaced: ``shadow: no cap and no spacing`` is pinned (``tests/test_tick_judge.py``).

    F11 (G3-5): ``at`` is this check's tick start (never a time taken after the model call), and both it and the
    earlier message's check (its tick's ``started_at``; ``created_at`` only if that tick row is missing) are compared
    as scheduled check times (``_check_time``), so a message sent at one hour's check never holds the next hour's."""
    since = store.iso(to_utc(at) - 2 * JUDGE_SPACING)   # a wide pre-filter; the exact test is below
    rows = conn.execute(
        "SELECT COALESCE((SELECT t.started_at FROM ticks t WHERE t.tick_id = o.tick_id), o.created_at) AS checked "
        "FROM offers o WHERE o.shadow = 0 AND o.prompt_hash IS NOT NULL AND o.created_at > ? AND EXISTS "
        "(SELECT 1 FROM deliveries d WHERE d.offer_id = o.id AND d.status != 'not_sent')", (since,)).fetchall()
    now = _check_time(at)
    return any(now - _check_time(datetime.fromisoformat(r["checked"])) < JUDGE_SPACING for r in rows)


def _after_idea(conn) -> bool:
    """Issue #27: was the last live message an overnight idea? Such a message has no ``prompt_hash``, so ``_spaced_out``
    does not see it."""
    from .prep_offers import TRIGGER
    row = conn.execute("SELECT trigger FROM offers WHERE shadow = 0 AND state != 'expired' ORDER BY id DESC LIMIT 1").fetchone()
    return row is not None and row[0] == TRIGGER


def _finish(rec: dict, decision: str, reason: str, outcome: str, now: datetime) -> None:
    rec.update(decision=decision, reason=reason, outcome=outcome, finished_at=store.iso(now))


def level_of(eff) -> str | None:
    """PLAN-R3 T3: the judge level of trusted Controls settings: a template level (balanced, active, close, max) or
    None = base rules. Absent, invalid or fail-closed settings, closed hours, an ``off`` rule, a Max flag that
    disagrees with the level, and ``quiet`` / ``current`` / ``custom`` / unknown levels are all base."""
    try:
        if (eff is None or eff.source_state != "ok" or eff.fail_closed or eff.off_now or not eff.hours_open
                or bool(eff.max_on) != (eff.level == "max")):
            return None
        return prompt.rules_level(eff.level)
    except Exception:  # noqa: BLE001 — any doubt: base rules
        return None


def tick_level(conn=None, data=None, now: datetime | None = None) -> str | None:
    """The judge level of the tick in progress, from the one Controls read ``controls.begin_tick`` made for it; outside
    a tick (direct callers) one read for ``conn``'s data dir. None = base rules."""
    try:
        ctx = controls._CTX
        eff = ctx.get("eff")
        if eff is None or (data is not None and ctx.get("data") != str(Path(data))):
            eff = controls.for_conn(conn, now)[0] if conn is not None and now is not None else None
        return level_of(eff)
    except Exception:  # noqa: BLE001
        return None


def _level_now(conn, data, at: datetime) -> str | None:
    """A fresh Controls read at ``at`` (never the tick's cached settings), for the after-judgment check."""
    try:
        eff = controls.effective(Path(data), at) if data is not None else controls.for_conn(conn, at)[0]
    except Exception:  # noqa: BLE001
        return None
    return level_of(eff)


def _choose(rows: list, today) -> list[int]:
    """Issue #35: the ids of at most ``CANDIDATE_LIMIT`` of ``rows`` (queue order, then newest first), in that order.

    A full overnight queue would hide everything added since, so places are given out in turns: 1. items due today, then
    overdue ones, the latest due day first; 2. but up to ``NEW_PLACES`` stay free for the newest other items added after
    every queued one (without a queue: the newest items); 3. the rest goes by the order of ``rows``. Only a date that the
    check-in shows counts as due (``schedule_evidence.candidate_due``), not one the model guessed."""
    if len(rows) <= CANDIDATE_LIMIT:
        return [r["id"] for r in rows]
    due = {}
    for r in rows:
        at, day = wake.parse_when(schedule_evidence.candidate_due(r))
        day = to_local(at).date() if at else day
        if day is not None and day <= today:
            due[r["id"]] = day
    last = max((r["id"] for r in rows if r["queue_rank"] is not None), default=0)
    new = [r["id"] for r in rows if r["queue_rank"] is None and r["id"] > last and r["id"] not in due][:NEW_PLACES]
    first = sorted(due, key=due.get, reverse=True)[:CANDIDATE_LIMIT - len(new)]     # stable: today's keep their order
    picked = dict.fromkeys(first + new + [r["id"] for r in rows])
    kept = set(list(picked)[:CANDIDATE_LIMIT])
    return [r["id"] for r in rows if r["id"] in kept]


def candidate_records(conn, now: datetime, intake_cfg: dict | None = None, *,
                      band: str | None = None) -> tuple[list, list]:
    """Open, unexpired session-scan, dream-connect (S12) and configured sidecar candidates as snapshot records.
    Candidates in today's dream ``prepare`` queue come first, in queue rank order; the rest follow newest first. When
    there are more than ``CANDIDATE_LIMIT``, :func:`_choose` picks them (issue #35). Background facts and undated items
    said too long ago are no open items (``open_items``, issues #34 and #36). A scanned item carries ``said_at``.
    S14.1: expiry and ``not_before`` are filtered in SQL before the ``LIMIT`` (stale rows can no longer fill it); the
    ``not_before`` times of every eligible deferred candidate are still returned for ``wake.evaluate``. With ``band``
    given and work-lane items not offerable in it (``schedule.weekday_lane_ok``), business / work candidates take no slot."""
    sources = tuple((intake_cfg or {}).get("sources", {}))
    enabled = " OR ".join("intake_source = ?" for _ in sources)
    source_filter = ("source IN ('session_scan', 'dream_connect', '" + commitments.SOURCE + "')"
                     + (f" OR ({enabled})" if enabled else ""))
    lane_filter = ("" if band is None or weekday_lane_ok(band) else
                   " AND c.lane NOT IN (" + ", ".join(f"'{lane}'" for lane in WEEKDAY_LANES) + ")")
    at = store.iso(now)
    base_where = (
        "FROM candidates c WHERE status = 'open' AND (" + source_filter + ") "
        "AND (c.expires_at IS NULL OR julianday(c.expires_at) > julianday(?))" + lane_filter + " "
        "AND " + open_items.open_sql("c.") + " "
        "AND NOT EXISTS (SELECT 1 FROM mutes m WHERE m.namespace = c.mute_namespace "
        "AND m.item_ref = c.intake_item_ref) "
    )
    today = to_local(now).date()
    ids = _choose(conn.execute(
        "SELECT id, due, source, payload, "
        "(SELECT q.rank FROM dream_queue q WHERE q.candidate_id = c.id AND q.for_date = ?) AS queue_rank "
        + base_where +
        "AND (c.not_before IS NULL OR julianday(c.not_before) <= julianday(?)) "
        "ORDER BY queue_rank IS NULL, queue_rank, id DESC", (today.isoformat(), *sources, at, at, at)).fetchall(), today)
    by_id = {r["id"]: r for r in conn.execute(
        "SELECT id, item_ref, lane, kind, text, due, local_only, not_before, expires_at, created_at, source, "
        "intake_source, intake_item_ref, intake_deadline, intake_live, counts_toward_precision, mute_namespace, payload "
        "FROM candidates WHERE id IN (" + ",".join("?" * len(ids)) + ")", ids)}
    rows = [by_id[i] for i in ids if i in by_id]
    deferred = [datetime.fromisoformat(r[0]) for r in conn.execute(
        "SELECT c.not_before " + base_where + "AND c.not_before IS NOT NULL "
        "ORDER BY julianday(c.not_before) DESC LIMIT ?", (*sources, at, at, DEFERRED_LIMIT))]
    recs = []
    for r in rows:
        if r["expires_at"] and to_utc(datetime.fromisoformat(r["expires_at"])) <= to_utc(now):
            continue  # belt and braces: SQL already filtered
        if r["not_before"] and to_utc(datetime.fromisoformat(r["not_before"])) > to_utc(now):
            continue  # deferred: not shown until not_before
        source = r["source"]
        ref = r["item_ref"]
        fields = {"candidate_id": r["id"]}
        if source == "dream_connect" and r["payload"]:  # S10: a stored, text-free proposed action rides along
            try:
                stored = json.loads(r["payload"]).get("proposed_action")
            except (ValueError, AttributeError):
                stored = None
            if isinstance(stored, dict):
                fields["proposed_action"] = stored
            try:  # S13: the learned patterns the dream connected this candidate with
                pids = json.loads(r["payload"]).get("pattern_ids")
            except (ValueError, AttributeError):
                pids = None
            if isinstance(pids, list) and pids:
                fields["pattern_ids"] = [str(x) for x in pids][:8]
            cited = _cited_refs(conn, r["payload"])  # S13.1: the refs it combines = its cooldown topic
            if cited:
                from .dream import evening_cutoff
                slot = evening_cutoff(cited, r["text"])
                if slot and to_utc(slot) <= to_utc(now):
                    continue  # older rows may have a generic multi-day expiry
                fields["cited_refs"] = cited
        if source == commitments.SOURCE and r["payload"]:  # S14.4: a check-in cites the item it is about
            cited = _cited_refs(conn, r["payload"])
            if cited:
                fields["cited_refs"] = cited
        if r["intake_source"]:
            source = f"ext:{r['intake_source']}"
            ref = f"{source}:{r['intake_item_ref']}"
            fields.update(intake_source=r["intake_source"], intake_item_ref=r["intake_item_ref"],
                          intake_deadline=bool(r["intake_deadline"]), intake_live=r["intake_live"],
                          counts_toward_precision=bool(r["counts_toward_precision"]),
                          mute_namespace=r["mute_namespace"])
        if source == "session_scan":   # issue #36: shown to the model as ``said_on``; never a decision field
            fields["said_at"] = open_items.said_at(r)
        due = schedule_evidence.candidate_due(r)
        kind = "want" if source == "session_scan" and r["kind"] == "deadline" and not due else r["kind"]
        recs.append(base.record(r["lane"], source, ref, r["created_at"], kind=kind, text=r["text"], due=due,
                                local_only=bool(r["local_only"]), **fields))
    return recs, deferred


def _cited_refs(conn, payload) -> list[str]:
    """A dream-connect candidate's cited refs (payload ``refs``); ``cand:<id>`` resolves to that candidate's ref."""
    try:
        refs = json.loads(payload).get("refs")
    except (TypeError, ValueError, AttributeError):
        return []
    out = []
    for ref in refs if isinstance(refs, list) else []:
        ref = str(ref)
        if ref.startswith("cand:") and ref[5:].isdigit():
            row = conn.execute("SELECT item_ref, intake_source, intake_item_ref FROM candidates WHERE id = ?",
                               (int(ref[5:]),)).fetchone()
            if row is not None and row["item_ref"]:
                ref = (f"ext:{row['intake_source']}:{row['intake_item_ref']}" if row["intake_source"]
                       else row["item_ref"])
        if ref not in out:
            out.append(ref)
    return out[:cooldown.MAX_KEYS]


def _facts(conn) -> list[dict]:
    """Active facts for the prompt; S14.1 adds the selection inputs (lane, local_only, confidence, recency, evidence
    refs) — all already stored, none of them new content."""
    out = []
    for r in learned.active_facts(conn):
        try:
            ev = json.loads(r["evidence_ref"]) if r["evidence_ref"] else []
        except (TypeError, ValueError):
            ev = [r["evidence_ref"]]
        out.append({"fact": r["fact"], "category": r["category"], "topic": r["topic"], "inferred": r["inferred"],
                    "source": r["source"], "lane": r["lane"], "local_only": r["local_only"],
                    "confidence": r["confidence"], "updated_at": r["updated_at"] or r["learned_at"],
                    "evidence_ref": ev if isinstance(ev, list) else [str(ev)]})
    return out


def _same_evidence(original, current, keys) -> bool:
    """Compare cited content, allowing only the collection timestamp to advance."""
    def content(row):
        return {key: value for key, value in row.items() if key != "fetched_at"}

    return all(key in original and key in current and content(original[key]) == content(current[key])
               for key in keys)


def _expires(item: dict, refs: dict, now: datetime) -> datetime:
    t = wake.item_time(item, refs)
    if t is None or to_utc(t) <= to_utc(now):
        band = band_at(now)
        if band is None:
            return now
        t = datetime.combine(to_local(now).date(), band.end, tzinfo=current_zone())
    if item.get("source") == "dream_connect":
        from .dream import evening_cutoff
        slot = evening_cutoff(item.get("cited_refs") or (), item.get("text"))
        if slot and to_utc(slot) < to_utc(t):
            return slot
    return t


def questions_left(conn, now: datetime, level=None) -> int:
    return questions.questions_left(conn, now, level)


def _pilot_counts(conn, band_name: str, now: datetime) -> tuple[int, datetime | None]:
    lo, hi = store.counted_day(conn, now)
    n = conn.execute("SELECT count(*) FROM offers WHERE shadow = 0 AND band = ? AND state != 'expired' "
                     "AND created_at >= ? AND created_at < ?", (band_name, store.iso(lo), store.iso(hi))).fetchone()[0]
    last = conn.execute("SELECT max(created_at) FROM offers WHERE shadow = 0 AND state != 'expired'").fetchone()[0]
    return n, (datetime.fromisoformat(last) if last else None)


def _live_today(conn, now: datetime) -> int:
    """Live texts today across all bands (same counting as the per-band caps) — the first-day guard's input."""
    lo, hi = store.counted_day(conn, now)
    return conn.execute("SELECT count(*) FROM offers WHERE shadow = 0 AND state != 'expired' AND created_at >= ? "
                        "AND created_at < ?", (store.iso(lo), store.iso(hi))).fetchone()[0]


def _finds_fit(conn, cfg: dict, now: datetime) -> bool:
    """Issue #28: may a check-in be about a wider-search mail find? Old mail never takes the day's last text: with a
    limit of two or more, one always stays for everything else. Same limits as ``_delivery_block``, and the ledger every
    surface shares (its rows don't expire as offers do). Never raises."""
    if cfg.get("mode") == "shadow":
        return True
    try:
        band = band_at(now)
        today = _live_today(conn, now)
        lim = caps.offer_limits(conn, cfg, band, now)
        day = lim["source"] == "controls"
        cap = lim["cap"] if day else caps.cap_for(band, cfg["mode"], cfg["ramp"])
        sent = today if day else _pilot_counts(conn, band.name, now)[0]
        if not day and cap < 2:   # the evening's only text
            return False
        if caps.first_day_block(cfg, now, today + 1):
            return False
        used = caps.global_used(conn, now)
        total = used["day_cap"]
        total -= max(caps._urgent_now(conn, now, total), caps._reserve_now(conn, now, total))
        return cap - sent >= min(2, cap) and total - used["counted_today"] >= min(2, total)
    except Exception:  # noqa: BLE001 — unknown limits: the other messages come first
        return False


class _Snap:
    def __init__(self, conn, rec, ccfg, collectors, jcfg, band_name, intake_cfg=None, shadow=False, task_binding=None,
                 level=None, suggest=False, lookup=False, finds=None, carry=None):
        self.finds = finds or {}   # issue #28: which mail finds this check may offer (``mail_wider.trim``)
        self.conn, self.rec, self.ccfg, self.collectors, self.jcfg, self.band, self.intake_cfg = (
            conn, rec, ccfg, collectors, jcfg, band_name, intake_cfg)
        self.task_binding = task_binding
        self.shadow = bool(shadow)
        # #38: what the route may not carry is never shown to the judge (``work_channels.Carry``); None = as before
        self.carry = carry if carry is not None and not carry.legacy else None
        self.excluded = 0
        self.facts = _facts(conn)
        if self.carry is not None:
            self.facts = [f for f in self.facts if self.carry.keeps_fact(f)]
        # S13.1 (G2): local_only / WORK-lane facts are rendered to the judge, so the validator's WORK context covers them
        self.restricted = validate.fact_records(learned.active_facts(conn))
        self.profile_hash = prompt.profile_hash(self.facts)
        self.label = ((ccfg or {}).get("lane_labels") or {}).get("work") or validate.DEFAULT_LANE_LABEL
        self.level = level   # PLAN-R3 T3: the tick's one level read (None = base rules)
        # T4: day suggestions may be offered this tick (``_suggest``); #37: ``suggest`` may name the task lists
        # (``suggestions.lists``: "todoist" and/or "other"); ``True`` keeps meaning Todoist only
        self.lists = tuple(suggest) if isinstance(suggest, tuple) else (("todoist",) if suggest is True else ())
        self.suggest = bool(self.lists)
        # T6b: lookups too (prep installed, ``_lookup``); #37: their own switch (``_web_lookup_enabled``) decides
        self.lookup = lookup is True
        self.rules = prompt.rules_version(self.label, level, **({"day_suggestion": self.suggest,
                                                                  "event_lookup": self.lookup}
                                                                 if self.suggest or self.lookup else {}))
        self.preview = None
        self.prev = store.get_wake_state(conn)
        self.last_records = None

    def collect(self, now: datetime):
        """-> (records, gate) or None after recording ``skipped_source``."""
        try:
            if self.task_binding is None:
                snap = snapshot.build(self.ccfg, now, collectors=self.collectors)
            else:
                snap = snapshot.build(self.ccfg, now, collectors=self.collectors, task_binding=self.task_binding)
        except Exception:  # noqa: BLE001
            _finish(self.rec, "skipped_source", "snapshot_error", "skipped", now)
            return None
        self.rec["coverage"] = snapshot.summary(snap)
        self.rec["source_freshness"] = snap["freshness"]
        if snap["skip_tick"]:
            _finish(self.rec, "skipped_source", snap["skip_reason"], "skipped", now)
            return None
        self.rec["snapshot_hash"] = snap["hash"]
        try:  # S14.4: items that left / came back; commitments of completed items close silently (before the
            # candidates are read, so a closed check-in is not shown)
            commitments.observe(self.conn, snap["records"], snap["coverage"], now, self.shadow)
        except Exception:  # noqa: BLE001 — bookkeeping never breaks a tick
            pass
        # planning policy: the fresh, unfiltered, trusted snapshot feeds the dates ledger and the Todoist reconcile (own
        # savepoints, never raises), and today is marked for the applied learned rules
        planning_policy.fresh_snapshot(self.conn, snap, now, ccfg=self.ccfg)
        if self.task_binding is not None:   # runtime6: the chosen task source's items into the dates ledger
            task_sources.sync_snapshot(self.conn, snap, now)   # never raises; content-free counts
        steering.learned_expose(self.conn, now)
        try:  # tick focus: a "done" marker ends once the item is completed (gone from its source / due date moved)
            handling.settle(self.conn, snap["records"], snap["coverage"], now)
        except Exception:  # noqa: BLE001 — a marker problem never breaks a tick
            pass
        cands, deferred = candidate_records(self.conn, now, self.intake_cfg, band=self.band)
        found = mail_wider.trim(self.conn, snap["records"], now, shadow=self.shadow, ccfg=self.ccfg,
                                band=self.band, **self.finds)   # issue #28
        records = found + cands
        withheld = []
        if self.carry is not None:   # #38: left out per item before anything is judged or composed
            kept = [r for r in records if self.carry.keeps(r)]
            self.excluded = len(records) - len(kept)
            # the saved snapshot stays the superset every other reader expects (tripwires, observe, handling); what
            # was not shown is tagged, so the taint of what this tick composed is read from what it rendered
            withheld = [dict(r, withheld=True) for r in records if not self.carry.keeps(r)]
            found, cands = [r for r in found if self.carry.keeps(r)], [r for r in cands if self.carry.keeps(r)]
            records = kept
        try:  # S14 spec §17: ``deferrals`` record feature in hint mode only; a failure never breaks a tick
            records = changes.annotate(self.conn, records, self.jcfg, now, shadow=self.shadow)
        except Exception:  # noqa: BLE001
            records = found + cands
        if self.suggest:   # T4: code-computed candidate days on eligible records (only code sets the field)
            records = suggestions.annotate(records, now, self.lists)
        self.last_records = records + withheld
        try:  # S14.4: a recently offered timed task entering due-within-3-h wakes the gate
            deferred = list(deferred) + cooldown.wake_times(self.conn, records, now, self.shadow,
                                                            float(self.jcfg.get("thread_days", 7)) or 7)
        except Exception:  # noqa: BLE001
            pass
        g = wake.evaluate(self.prev, records=records, coverage=snap["coverage"], now=now, band=self.band,
                          profile_hash=self.profile_hash, rules_version=self.rules, deferred=deferred,
                          max_silence_s=float(self.jcfg["max_silence_h"]) * 3600, real_only=self.level == "max")
        if g.reasons == ["time_near"]:     # issue #24: not for something already covered or being handled
            held = _held_back(self.conn, records, now, {"mode": "shadow" if self.shadow else "pilot"}, self.jcfg)
            if wake.near(wake.annotate(records, now)) <= set(held):
                g.wake, g.reasons = False, ["no_change"]
        self.lead = None
        due = self.preview.reconsider(self.prev, records) if self.preview is not None else None
        if self.preview is not None and self.preview.retained:
            # The same opaque hint, still aimed at a future cadence of a current row, outlives an unrelated
            # judgment; a reached, passed or orphaned target is not carried (consumed once / expired).
            g.state = dict(g.state, preview_retry=self.preview.retained)
        displaced = self._displaced(records, now)  # R9 opt-in only; [] on the default host
        if g.wake and due:
            self.preview.consume_retry()  # a competing wake at the target consumes the hint; judged normally
        elif due:
            g.wake = True
            g.reasons = ["not_before_reached"]
            self.lead = self._approaching(records, now)  # a coincident verified lead the retry may not judge
        elif not g.wake and self.preview is not None:
            why = self._approaching(records, now) or ("displaced_reconsidered" if displaced else None)
            if why:
                g.wake = True
                g.reasons = [why]
        self.rec["gate"] = "wake" if g.wake else "silent"
        self.rec["gate_reason"] = ",".join(g.reasons)
        self.rec["profile_hash"] = self.profile_hash
        return records, g

    def _displaced(self, records: list, now: datetime) -> list:
        """R9, synthetic preview opt-in only: refs of displaced ordinary rows due for their one reconsideration at
        this cadence check and not held back (cooldown, handling, learned holds). Read only; any doubt -> []."""
        due = getattr(self.preview, "displaced_due", None)
        if due is None or not self.shadow:
            return []
        try:
            refs = due(self.prev, records)
            if not refs:
                return []
            held = _held_back(self.conn, records, now, {"mode": "shadow"}, self.jcfg)
            return [ref for ref in refs if ref not in held]
        except Exception:  # noqa: BLE001 — never wakes on an error
            return []

    def _approaching(self, records: list, now: datetime) -> str | None:
        """Synthetic preview only (``ruby.preview_time``), called when the gate found no change since the last
        successful judgment: the gate reason when a verified timed scan deadline reached its reconsideration point
        since then, else None. Held-back records (cooldown, handling, learned holds) never wake. Read only; any doubt
        means no early wake."""
        from . import preview_time  # pure helper; never imported on the standard path
        try:
            if not self.shadow or not self.prev:
                return None
            last = datetime.fromisoformat(self.prev["evaluated_at"])
            scans = {r["candidate_id"]: r for r in records
                     if r.get("source") == "session_scan" and r.get("candidate_id")}
            if not scans:
                return None
            held = _held_back(self.conn, records, now, {"mode": "shadow"}, self.jcfg)
            rows = self.conn.execute("SELECT id, source, status, due, payload FROM candidates WHERE id IN ("
                                     + ",".join("?" * len(scans)) + ")", tuple(scans)).fetchall()
            for row in rows:
                due = preview_time.verified_due(row)
                if due is not None and scans[row["id"]]["ref"] not in held and preview_time.crossed(due, last, now):
                    return preview_time.REASON
        except Exception:  # noqa: BLE001 — never wakes on an error
            return None
        return None


CAPTURED_DECISIONS = ("gated_silent", "model_silent", "offer", "question")
# issue #24: delivery refusals about recent or used-up texts. At Max, which asks again only for a reason, they put the
# wake back so the item is judged again at the next check (once the day is spent, ``_spent`` holds it instead).
RETRY_AT_MAX = ("controls_gap", "spacing", "cap_reached")
SEND_OUTCOMES = {"confirmed": ("sent", "sent"), "unconfirmed": ("unconfirmed", "unconfirmed")}


def run(conn, rec: dict, *, cfg: dict, ccfg: dict, jcfg: dict, router, now: datetime, collectors, clock,
        held=lambda: False, data=None, transport=None, capture: bool = True, intake_cfg: dict | None = None,
        task_binding=None, channel_binding=None, try_brief=None, tick_start=None, preview=None) -> None:
    band_name = band_at(now).name
    from . import native_offers
    level = None if preview is not None else tick_level(conn, data, now)   # T3: live path only, read once
    from . import work_channels
    # #38: what this check's route may carry, decided before collection (pilot only; shadow and preview as before)
    carry = (work_channels.carry(data, conn=conn, route=channel_binding, transport=transport)
             if preview is None and data is not None and cfg.get("mode") == "pilot" else None)
    cloud = getattr(getattr(router, "hermes", None), "location", None) == "cloud"
    snapper = _Snap(conn, rec, ccfg, collectors, jcfg, band_name, intake_cfg, shadow=cfg.get("mode") == "shadow",
                    task_binding=task_binding, level=level,
                    suggest=suggestions.lists(_suggest(conn, level, cfg, data), level, data),
                    lookup=_web_lookup_enabled(conn, level, cfg, data, now), carry=carry,
                    finds={"work": sender.work_deliverable(data, channel_binding, router)
                           or bool(carry is not None and carry.work and not cloud),
                           "personal_only": isinstance(channel_binding, native_offers.NativeRoute),
                           "fits": _finds_fit(conn, cfg, now)})
    try:
        _run(conn, rec, snapper, cfg=cfg, jcfg=jcfg, router=router, now=now, clock=clock, held=held, data=data,
             transport=transport, band_name=band_name, channel_binding=channel_binding,
             try_brief=try_brief, tick_start=tick_start, preview=preview)
    finally:
        if capture and rec.get("decision") in CAPTURED_DECISIONS and snapper.last_records is not None:
            try:
                store.save_snapshot(conn, rec["tick_id"], now, band_name, snapper.last_records, snapper.facts)
            except Exception:  # noqa: BLE001 — bench capture must never fail a tick
                pass


def _run(conn, rec: dict, snapper: "_Snap", *, cfg: dict, jcfg: dict, router, now: datetime, clock, held, data,
         transport, band_name: str, channel_binding=None, try_brief=None, tick_start=None, preview=None) -> None:
    t0 = clock()  # only the model budget starts here
    origin = t0 if tick_start is None else tick_start

    def cur() -> datetime:
        return now + timedelta(seconds=max(0.0, clock() - origin))

    deadline = judge.deadline_s(jcfg, band_name, snapper.level)   # T3: capped at Max

    def remaining() -> float:
        return max(0.0, deadline - (clock() - t0))

    limit_ms = float(jcfg["rejudge_after_s"]) * 1000
    snapper.preview = preview
    got = snapper.collect(now)
    if got is None:
        return
    if data is not None:
        try:  # R6 r4 (review R3 finding 2): labelled places in WORK mail / note bodies join the place denylist
            validate.remember_body_places(data, got[0], now)
        except Exception:  # noqa: BLE001 — bookkeeping never fails a tick
            pass
    records, g = got
    if snapper.excluded and not records:   # #38: only items this route may not carry: no request, nothing hinted
        _finish(rec, "gated_silent", "all_work_excluded", "silent", now)
        return
    if data is not None and _busy_gate(conn, Path(data), records, now):  # Controls v0.1: busy meeting, no judgment
        _finish(rec, "gated_off_band", "controls_busy", "silent", now)
        return
    if not g.wake:
        _finish(rec, "gated_silent", "no_change", "silent", now)
        return
    hb = _spent(conn, records, now, cfg, snapper.level, _held_back(conn, records, now, cfg, jcfg))
    if _all_held(records, hb, rec):  # tick focus: nothing offerable now -> no router wait, no model call
        _finish(rec, "gated_silent", _held_reason(hb), "silent", now)
        return

    rec.update(wait_ms=0, polls=0, rejudged=0, tokens_in=0, tokens_out=0, offline_retries=0, transport_retries=0)
    grace = float(jcfg.get("offline_grace_s", judge.DEFAULTS["offline_grace_s"]))  # S14.3; capped by remaining()
    hermes = isinstance(router, Router) and router.hermes is not None   # Beta 6 model4 (see the docstring)
    local = isinstance(router, Router) and router.local   # openai-local: available, never provably idle
    # issue #3: a route treated as remote sees only what may leave (docstring); a reviewed local route sees everything
    hosted = hermes and getattr(router.hermes, "location", None) != "local"
    left_out: dict = {}
    cut = {"level": 0}   # review 10: how far the secret rebuild (``safe_view``) went: 0 none ... 3 (SECRET_STEPS)

    def nothing_to_share(records, hb, at) -> bool:
        """issue #3: no record may leave, or every one that may is held back: the tick ends with no request."""
        if not hosted:
            return False
        kept = [r for r in records if _may_leave(r)]
        if not kept:
            _finish(rec, "gated_silent", "all_work_excluded", "silent", at)
            return True
        if _all_held(kept, hb, rec):
            _finish(rec, "gated_silent", _held_reason(hb), "silent", at)
            return True
        return False

    if nothing_to_share(records, hb, now):
        return
    try:
        pre = (router.wait_available if hermes or local else router.wait_ready)(remaining(), offline_grace_s=grace)
    except Exception as exc:  # noqa: BLE001
        _finish(rec, "failed", f"router:error:{type(exc).__name__}", "failed", cur())
        return
    rec["wait_ms"] += pre.wait_ms
    rec["polls"] += pre.polls
    rec["offline_retries"] += pre.offline_retries
    if pre.outcome != "ok":
        _skip(rec, pre.outcome, pre.wait_reason or pre.error, cur())
        return
    if pre.wait_ms > limit_ms:
        rec["rejudged"] = 1
        got = snapper.collect(cur())
        if got is None:
            return
        records, g = got
        if not g.wake:
            _finish(rec, "gated_silent", "no_change", "silent", cur())
            return
        hb = _spent(conn, records, cur(), cfg, snapper.level, _held_back(conn, records, cur(), cfg, jcfg))
        if _all_held(records, hb, rec):
            _finish(rec, "gated_silent", _held_reason(hb), "silent", cur())
            return
        if nothing_to_share(records, hb, cur()):
            return

    label = snapper.label
    refocused = False
    requests = 0  # judge requests this tick: never more than 2 (lease_ttl budgets the wait + 2 requests)
    spent, bases = 0.0, set()   # provider5: cost attributed to this tick's Hermes requests (see the router)
    tdays = int(jcfg.get("thread_days", judge.DEFAULTS["thread_days"]))
    tchars = int(jcfg.get("thread_chars", judge.DEFAULTS["thread_chars"]))
    steer = steering.section(conn, data, now)   # the user's steering page (switch on, checked page) or None
    think_kw, think_note = judge.call_settings(router, jcfg)   # T3: per-call thinking + reply budget

    promote = ()
    ctx = None
    if jcfg.get("read_context") is True and preview is None:   # opt-in local context; nothing of it runs without
        from . import context_judge
        ctx = context_judge.start(router, data, shadow=snapper.shadow, channel_binding=channel_binding)
        if ctx is not None:
            ctx.clock = cur

    def build_view(records, g, hb, chars=None):
        if promote:
            # NOT NOW caps before sorting. Reorder only the render input, never
            # the ordinary exclusions used to select rows for reassessment.
            hb = {**{ref: hb[ref] for ref in promote if ref in hb}, **hb}
        facts = snapper.facts
        if hosted:   # issue #3: left out before the request is built, so it never holds them
            kept = [r for r in records if _may_leave(r)]
            facts = [f for f in facts if _may_leave(f)]
            if cut["level"] >= 2:   # review 10: and those whose rendered text holds a secret (fields read together)
                kept = [r for r in kept if not _rendered_secret(prompt.render_record(r, None, True), _opaque_ids([r]))]
                facts = [f for f in facts if not _rendered_secret(prompt._profile_line(prompt._fact_dict(f)))]
            if cut["level"] >= 3:   # review 10: then the whole learned profile
                facts = []
            out = {"records": len(records) - len(kept), "facts": len(snapper.facts) - len(facts)}
            records = kept
        try:  # S14.4: what Ruby already said about the records (a thread problem never breaks a tick)
            th = threads.collect(conn, records, cur(), shadow=snapper.shadow, days=tdays) if tchars > 0 else {}
        except Exception:  # noqa: BLE001
            th = {}
        hints = _hints(conn, records, cur(), jcfg)
        if snapper.carry is not None:   # #38: an earlier message that was WORK (or unknown) is not shown either
            th = {ref: t for ref, t in th.items() if not threads.tainted(th, [ref])}
        if hosted:
            # review 7 / 9: a thread in which Ruby recognises a secret (her earlier text, the reply, what changed
            # since) is left out whole, as a WORK one is: decided by threads.collect on the whole stored values, before
            # the cut (``secret``; no key = left out), and again on what would be shown
            shared = {} if cut["level"] >= 1 else {
                ref: t for ref, t in th.items() if not threads.tainted(th, [ref]) and not t.get("secret", True)
                and not _holds_secret(t)}
            kept_hints = [h for h in hints if _pattern_may_leave(h)]
            out.update(threads=len(th) - len(shared), patterns=len(hints) - len(kept_hints))
            th, hints = shared, kept_hints
            left_out.clear()
            left_out.update(out)
        ceff, _ = controls.for_conn(conn, cur())
        if preview is None:   # T3: the live path uses the tick's one level read
            support = snapper.level
        else:   # Synthetic preview opt-in only (T2): the host's trusted effective template level (None = base rules).
            level = getattr(preview, "rules_level", None)
            support = level() if level is not None and snapper.shadow and not isinstance(router, Router) else None
        prefs = ceff.preferences_prompt() if ceff is not None else None
        page, prep = steer, (_prep_ready(conn, data, cur()) if support and snapper.lookup else None)
        if hosted and cut["level"] >= 3:   # review 10: also the steering page, the preferences and the prep note
            out["context"] = sum(x is not None for x in (page, prefs, prep))
            page = prefs = prep = None
            left_out.update(out)
        from . import checkin_mode
        cmode = checkin_mode.load(data)
        text_limit = int(cmode["max_chars"])
        multi_item = cmode["multi_item"] == "on"
        return prompt.build(records, cur(), band=band_name, facts=facts, changed=g.changed,
                         preferences=prefs,
                         questions_left=questions_left(conn, cur(), snapper.level),
                         max_chars=int(jcfg["snapshot_chars"]) if chars is None else chars,
                         hints=hints, hint_k=int(jcfg["pattern_hints"]),
                         hint_chars=int(jcfg["pattern_hint_chars"]), lane_label=label,
                         profile_chars=int(jcfg.get("profile_chars", prompt.PROFILE_CHARS)), threads=th,
                         thread_chars=tchars, held_back=hb, steering=page,
                         left_out=bool(hosted and out["records"]),   # issue #3: a fixed note, never a count
                         **({"max_text": text_limit} if text_limit != prompt.MAX_TEXT else {}),
                         **({"multi_item": True} if multi_item else {}),
                         **({"level": support} if support else {}),
                         **({"day_suggestion": True} if support and snapper.suggest else {}),
                         **({"event_lookup": True, "prep_ready": prep} if support and snapper.lookup else {}))

    def safe_view(records, g, hb):
        """Review 10: a hosted request in which the router's final check recognises a secret is rebuilt, step by step
        (:data:`SECRET_STEPS`): without any earlier-message thread; then also without the records / facts whose
        rendered text holds one; then also without the learned profile, steering page, preferences and prep note."""
        cut["level"] = 0
        p = build_view(records, g, hb)
        for level in SECRET_STEPS:
            ids = _opaque_ids(p.refs.values())
            if not hosted or not _request_holds_secret([m["content"] for m in p.messages], ids):
                break
            cut["level"] = level
            p = build_view(records, g, hb)
        return p

    while True:
        p = safe_view(records, g, hb)
        if hosted and cut["level"]:   # review 10: how far the rebuild went (a number, never what)
            rec["gate_reason"] = _gate_note(rec.get("gate_reason"), f"secret_rebuild:{cut['level']}")
        if hosted and cut["level"] >= 2 and not p.refs:   # review 10: nothing left that may leave: no request
            _finish(rec, "gated_silent", "all_work_excluded", "silent", cur())
            return
        if local and len(p.messages[-1]["content"]) > local_chat.MAX_MESSAGE_CHARS:
            p = build_view(records, g, hb, _local_chars(p, steer))
        if preview is not None:
            if not snapper.shadow or isinstance(router, Router):
                raise ValueError("not synthetic practice")
            p = preview.order(p, records, g.changed, hb, band_name,
                              lambda holds: build_view(records, g, holds))
            if preview.retry_block:
                if snapper.lead and snapper.prev:
                    # Nothing was judged: consume the hint without rebasing evaluated_at past the unjudged
                    # verified lead, so the ordinary next tick reconsiders it. No retry is re-armed.
                    store.set_wake_state(conn, {k: v for k, v in snapper.prev.items() if k != "preview_retry"},
                                         preview.check())
                else:
                    store.set_wake_state(conn, g.state, preview.check())
                _finish(rec, "gated_silent", preview.retry_block, "silent", cur())
                return
        rec.update(records_total=p.records_total, records_shown=p.records_shown, prompt_dropped=p.dropped,
                   dropped_by_source=p.dropped_by_source, profile_facts_total=p.profile_facts_total,
                   profile_facts_shown=p.profile_facts_shown, profile_chars=p.profile_chars,  # S14.1: counts only
                   thread_items_shown=p.thread_items_shown, thread_chars=p.thread_chars)     # S14.4: counts only
        if hosted and sum(left_out.values()):   # issue #3: how much was left out (a count, never what)
            rec["gate_reason"] = _gate_note(rec.get("gate_reason"), f"work_excluded:{sum(left_out.values())}")
        route_kw = {"purpose": "judge", "restricted": bool(p.work_taint),
                    "opaque_ids": _opaque_ids(p.refs.values())} if hermes else {}
        ctx = ctx if requests == 0 else None   # a second request never carries context
        if ctx is not None:
            route_kw["prepare"] = ctx.prepare
        if requests == 0 and preview is None:
            from . import adaptive_goals, adaptive_goals_mode, glide_triage, triage_mode
            if adaptive_goals_mode.load(data)["mode"] != "off" and p.messages:
                excs = adaptive_goals.active_exceptions_summary(data, now=cur())
                if excs:
                    lines = [f"- {ex['goal_title']}: temporary cadence '{ex['temp_cadence']}' "
                             f"(base '{ex['base_cadence']}') through {ex['expires_on']}; restart step: {ex['restart_step']}"
                             for ex in excs[:5]]
                    p.messages[-1] = {
                        **p.messages[-1],
                        "content": p.messages[-1]["content"] + "\n\nACTIVE ROUTINE EXCEPTIONS:\n" + "\n".join(lines),
                    }
            if triage_mode.load(data)["mode"] == "glide9_triage":
                triage_res = glide_triage.evaluate(data, list(p.refs.values()), now=cur())
                if triage_res.get("decision") == "silent":
                    store.set_wake_state(conn, g.state, cur())
                    _finish(rec, "gated_silent", f"glide_triage:{triage_res.get('reason')}", "silent", cur())
                    return
                sel_ref = triage_res.get("selected_ref")
                if sel_ref and sel_ref in p.refs and p.messages:
                    hint = (f"\n\nTRIAGE SELECTION: Local GLiDE 9B selected record {sel_ref} "
                            f"(score={triage_res.get('p_escalate')}) as the item needing a check-in now. "
                            f"Focus your offer on {sel_ref} unless a hard safety/privacy rule forbids it.")
                    p.messages[-1] = {**p.messages[-1], "content": p.messages[-1]["content"] + hint}
        j = judge.judge(router, p, remaining(), offline_grace_s=grace, transport_retries=1, **route_kw, **think_kw)
        requests += 1
        r = j.result
        rec["wait_ms"] += r.wait_ms
        rec["polls"] += r.polls
        rec["offline_retries"] += r.offline_retries
        rec["transport_retries"] += r.transport_retries
        rec["tokens_in"] += r.tokens_in or 0
        rec["tokens_out"] += r.tokens_out or 0
        sampler = r.sampler or None
        if hermes and isinstance(sampler, dict) and "cost_usd" in sampler:   # provider5: the tick's whole charge
            spent = round(spent + float(sampler["cost_usd"]), 9)
            bases.add(sampler.get("cost_basis"))
        if hermes and bases and isinstance(sampler, dict):
            sampler = dict(sampler, cost_usd=spent, cost_basis=next(
                b for b in ("reserved", "reported", "local_reported", "local") if b in bases or b == "local"))
        if think_note and isinstance(sampler, dict):
            sampler = dict(sampler, thinking=think_note)   # T3: the judge ran without thinking; say so
        rec.update(model_artifact=r.model, sampler=sampler, latency_ms=r.latency_ms,
                   prompt_hash=p.prefix_hash, request_hash=p.request_hash, judge_outcome=j.outcome)
        if preview is None and j.outcome == "ok" and _level_now(conn, data, cur()) != snapper.level:
            # T3 (RC16): the level changed while the model was judging: drop the result, keep the wake state
            _finish(rec, "failed", "level_changed", "dropped", cur())
            return
        if j.outcome == "invalid" and j.reason == "truncated":
            # F9: the token allowance ran out before an answer. One more request in this tick, thinking off, only
            # while the tick's two-request budget (``lease_ttl``) and the judge deadline have room for it.
            retry = judge.without_thinking(think_kw, jcfg)
            if retry is None or requests >= 2 or remaining() <= 0:
                _finish(rec, "failed", "truncated", "failed", cur())
                return
            think_kw = retry
            rec["gate_reason"] = _gate_note(rec.get("gate_reason"), "truncated_retry")
            if not (r.wait_ms > limit_ms and not rec["rejudged"] and not refocused):
                continue   # the same prompt again; a stale snapshot is re-collected just below instead
        if (r.wait_ms > limit_ms and not rec["rejudged"] and not refocused and requests < 2
                and j.outcome in ("ok", "invalid")):
            rec["rejudged"] = 1  # judged on a stale snapshot: re-collect and judge once more
            got = snapper.collect(cur())
            if got is None:
                return
            records, g = got
            if not g.wake:
                _finish(rec, "gated_silent", "no_change", "silent", cur())
                return
            hb = _spent(conn, records, cur(), cfg, snapper.level, _held_back(conn, records, cur(), cfg, jcfg))
            if _all_held(records, hb, rec):
                _finish(rec, "gated_silent", _held_reason(hb), "silent", cur())
                return
            if nothing_to_share(records, hb, cur()):
                return
            continue
        own_text = j.text   # what the model wrote, before a settled context answer gets the code's wording
        if ctx is not None and ctx.shown and j.outcome == "ok" and not ctx.settle(j, p.refs, to_local(cur())):
            rec["gate_reason"] = _gate_note(rec.get("gate_reason"), "context_retry")
            if remaining() <= 0:   # not used and no time to ask again: the wake is not consumed
                _finish(rec, "failed", "context_retry", "failed", cur())
                return
            continue
        # Issue #28: a message about another item that cites a mail find keeps its place, but the text is the model's own
        # and the find is unverified. The citation goes (so a held find never holds the other item) and the text below
        # is the item's own code-built reminder.
        cited_find = (j.outcome == "ok" and not mail_wider.is_find(p.refs.get(j.item_ref))
                      and mail_wider.cites_find(getattr(j, "related_refs", None), p.refs))
        if cited_find:
            j.related_refs = [ref for ref in j.related_refs if not mail_wider.is_find(p.refs.get(ref))]
        # refocus needs a second request still unspent: after a stale-snapshot re-judge (2 requests) it is barred, but
        # a long pre-judge wait (rejudged set before any request) leaves it available
        if (j.outcome == "ok" and j.decision in ("offer", "question") and not refocused and requests == 1
                and remaining() > 0):
            picked = (j.item_ref, *(getattr(j, "related_refs", None) or ()))
            if preview is not None and (any(ref in preview.focus_holds for ref in picked)
                                        or (j.item_ref in preview.deadlines and any(ref in hb for ref in picked))):
                # Retry with the offending holds visible, not the innocent
                # deadline held. Never salvage wording or remove citations.
                promote = picked
                refocused = True
                rec["gate_reason"] = _gate_note(rec.get("gate_reason"), "refocus")
                continue
            why = _focus_block(conn, j, p.refs.get(j.item_ref), records, cur(), cfg, jcfg)
            if not why and hb.get(j.item_ref) == "allowance_used":     # issue #24: an urgent item may be waiting
                why = "allowance_used"
            if why:  # tick focus: the pick is cooling down / being handled -> judge once more without it
                refocused = True
                if j.item_ref not in hb and any(r in hb for r in (getattr(j, "related_refs", None) or [])):
                    why = "cites_held"  # blocked only because it cited a held record: say so, not "you messaged"
                hb = {j.item_ref: why, **hb}  # first in order: never cut by the NOT NOW cap
                rec["gate_reason"] = _gate_note(rec.get("gate_reason"), "refocus")
                continue
        break

    if j.outcome not in ("ok", "invalid"):
        _skip(rec, j.outcome, r.wait_reason or r.error, cur())
        return
    if j.outcome == "invalid":
        _finish(rec, "failed", f"invalid:{j.reason}", "failed", cur())
        return
    if j.decision == "silent":
        quiet = getattr(preview, "silenced_state", None)  # R9 opt-in: deliberate silence is never "displaced"
        store.set_wake_state(conn, (quiet(p, g.state) if quiet else None) or g.state, cur())
        _finish(rec, "model_silent", "model", "silent", cur())
        return

    rec["item_ref"] = j.item_ref
    item = {**p.refs[j.item_ref], "_today": to_local(now).date()}
    from . import checkin_mode
    cmode = checkin_mode.load(data)
    model_first = cmode["prose_mode"] == "model_first"
    text_limit = int(cmode["max_chars"])
    lead_at = to_local(now)   # F13: the code-built lead writes the due as of the check's local time
    # Issue #28: about a wider-search find the model only picks. Code writes the text and nothing else rides on it.
    found = mail_wider.is_find(item)
    if found:
        j.trigger, j.related_refs = "mail_check", []
        spare = steering.learned_flag(conn, rec.get("coverage"), cur(), dropped_by_source=p.dropped_by_source)
        j.decision, j.proposed_action, j.day_suggestion, j.event_lookup, j.ask_when = "offer", None, None, None, False
        j.text = mail_wider.choose(item, lambda s: len(
            actions.with_line(s, spare) if spare else s) <= text_limit and validate.validate(
            s, kind="offer", item=item, records=records + snapper.restricted, home_addresses=jcfg["home_address"],
            employee_names=jcfg["employee_names"], lane_label=label).ok)
        if j.text is None:
            rec["validator_rule"] = "mail_check"
            _finish(rec, "failed", "validator:mail_check", "failed", cur())
            return
        rec["render_step"] = "mail_check"
    elif cited_find:
        j.text, j.ask_when = "", False   # always an offer: a question carries no citations (``judge.judge``)
    else:
        j.text = clean_model_text(j.text, item=item)   # F9: no model-written label, practice note, reply line
    model_text = j.text
    # the code's own measure (``wake.time_critical``: a leave-by, or an event within the hour); never the model's flag
    time_critical = bool(j.time_critical) and not bool(item.get("intake_source"))
    # Decided on the model's own text, before the wording guard turns "Nothing urgent ..." into a reminder. A text that
    # was only a practice note or reply line is empty here and says nothing either.
    from . import offer_text
    says_nothing = not time_critical and offer_text.only_nothing_needed(
        clean_model_text(own_text, item=item), item)
    if j.decision == "question" and not j.text and time_critical:   # nothing is asked: the item's own reminder instead
        if j.category == "health":   # a health question never gains a wording that names the item
            says_nothing = True
        else:
            j.decision = "offer"
    # naming applies on the live path to items that may be named at all (never WORK-lane, local_only, pointer_only)
    nameable = preview is None and not found and not (item.get("lane") == "work" or item.get("local_only")
                                        or validate.pointer_only(item))
    # Opt-in: a wording the English checks cannot read is never sent: an offer keeps its place with a wording built from the
    # record (below), a question is not asked. Silence as judged, except that a time-critical item is still reminded of.
    unread = cited_find or (not found and jcfg.get("english_only") is True and _unread(j.text, item, p.refs))
    if unread and j.decision == "question":
        if not time_critical or j.category == "health":   # a health question never gains a wording naming the item
            rec["guard_codes"] = ("language",)
            if not _keeps_wake(p):
                store.set_wake_state(conn, g.state, cur())
            _finish(rec, j.decision, "guard_language", "dropped", cur())
            return
        j.decision = "offer"
    # Judge statements are about the selected record. Deterministic summaries
    # (e.g. Max resets) can legitimately describe many unrelated due dates.
    related = getattr(j, "related_refs", None) or ()
    _sched_check = schedule_evidence.refusal_model_first if (model_first and nameable) else schedule_evidence.refusal
    rule = None if found else ("completed_action_claim" if validate.CLAIM_RE.search(j.text) else
            _sched_check(j.text, item, list(p.refs.values()), related_refs=related))
    if rule == "unconfirmed_deadline" and j.decision in ("offer", "question") and nameable and not model_first:
        # F12: the wording guard removes what the evidence check refuses (``offer_text.without_unsupported``) and the
        # check on the final text decides (``revalidate``). Nothing left of the model's text: silence, and as with a
        # refusal the wake is not consumed, so a later check can still judge the item.
        from . import offer_text
        kept = offer_text.without_unsupported(j.text, item=item, records=list(p.refs.values()), related_refs=related)
        code = "unsupported_only"
        if kept and j.decision == "question":
            # F13: a question too: the code-built lead names the item with its due and the model's question follows.
            # No question left: silence as above. A health question never gains a lead (it would name the item and
            # its due where the model text may not have). The question rules below are unchanged.
            kept, code = (("", "health_no_lead") if j.category == "health" else
                          offer_text.lead_question(kept, item=item, now=lead_at))
        if kept == "":
            rec["guard_codes"] = (code,)
            if code == "unnamed":   # F9: no deterministic wording can name the item: a judged silence
                store.set_wake_state(conn, g.state, cur())
            _finish(rec, j.decision, "guard_unnamed" if code == "unnamed" else "guard_unsupported", "dropped", cur())
            return
        if kept is not None:
            rule = None
            if j.decision == "question":   # F13: what is checked, recorded and sent from here on
                j.text = kept
                rec["guard_codes"] = ("unsupported", code)
    # Never build an action from rejected wording. A WORK offer that claims
    # completion still needs the validated, record-only fallback below.
    no_action = None   # why this judgment may not carry an action (a day suggestion rides on one: T4)
    if rule == "completed_action_claim" and j.decision == "offer" and _work_offer(item):
        action = None
        no_action = "validator:" + rule
        if getattr(j, "proposed_action", None):
            rec["action_outcome"] = "rejected:validator:" + rule
    elif rule:
        if rule == "completed_action_claim" and getattr(j, "day_suggestion", None) is not None:
            # T4: the suggestion's own refusal (``done_claim`` at the latest) stays on the record; nothing is built
            _suggested(conn, rec, j, item, p, records, snapper.suggest, cfg=cfg, data=data, now=cur())
        rec["validator_rule"] = rule
        _finish(rec, "failed", "validator:" + rule, "failed", cur())
        return
    elif j.item_ref in p.reconciliation:
        action = None  # a status check cannot authorize the proposed operation
        no_action = "status_uncertain"
        if getattr(j, "proposed_action", None):
            rec["action_outcome"] = "rejected:status_uncertain"
    else:
        action = _proposed(conn, rec, j, item, p, cfg=cfg, data=data, now=cur())
    only = None   # #37: a day suggestion for a list Ruby does not change: a code sentence, never an action
    if getattr(j, "day_suggestion", None) is not None and suggestions.list_of(item) not in (None, "todoist"):
        if no_action:
            rec["suggestion"] = "rejected:" + no_action
        else:
            only = suggestions.offer_only(rec, j, item, records, snapper.suggest, now=cur(), lists=snapper.lists)
    elif getattr(j, "day_suggestion", None) is not None:   # T4: rides on the existing todoist.reschedule action
        if no_action == "status_uncertain":
            rec["suggestion"] = "rejected:" + no_action
        else:   # for a completion claim this only records the suggestion's own refusal (``done_claim`` at the latest)
            action = _suggested(conn, rec, j, item, p, records, snapper.suggest, cfg=cfg, data=data,
                                now=cur()) or action
    lookup = None   # T6b: the shown-is-sent lookup sentence; never an action, nothing leaves before the reply
    if getattr(j, "event_lookup", None) is not None:
        lookup = _looked_up(rec, j, item, action, snapper.lookup, data=data, conn=conn)
    if (action is not None or lookup is not None) and data is not None:
        from . import native_offers   # #43: through the main assistant, only what its confirmed person can approve
        mode = native_offers.approvals(conn, channel_binding)
        if mode != "legacy" and action is not None and mode != "approve":
            rec.update(action_outcome="rejected:relay_no_approval",
                       **({"suggestion": "rejected:relay_no_approval"} if action.get("suggestion") else {}))
            action = None
        if mode != "legacy" and lookup is not None:     # a lookup's go needs ruby-prep's grant: never through it
            rec["lookup"], lookup = "rejected:relay", None
    shadow_mode = cfg["mode"] == "shadow"
    keys = cooldown.topic_keys(item, j.trigger, getattr(j, "related_refs", None))
    followup = cooldown.is_followup(conn, keys, cur(), shadow_mode, tdays or cooldown.DEFAULT_THREAD_DAYS)
    if action is not None and actions.already_applied(action["action_type"], action["plan"], p.refs):
        rec["action_outcome"] = "rejected:already_applied"  # S14.4: the item already has that value
        if followup:  # re-offering an action already taken since the last offer: reject the offer (spec §7)
            rec["validator_rule"] = "already_applied"
            _finish(rec, "failed", "validator:already_applied", "failed", cur())
            return
        action = None
    if unread:
        j.text = _record_wording(item, p.refs, cur(), time_critical)
        if cited_find and not j.text and item.get("source") != "bills":   # a bill is named by the wording guard below
            j.text = offer_text.untitled_reminder(item, lead_at, clock=False) or ""
    if j.decision == "offer" and not found:
        from . import am_dates
        j.text = am_dates.correct(j.text, to_local(now))
        if len(j.text) > text_limit:
            _finish(rec, "failed", "invalid:overlength", "failed", cur())
            return
    # Guard the plain offer too: a failed extra line falls back to this base.
    # A rewrite must never make a rejected proposal eligible to act.
    base_text = j.text
    unnamed = False   # F9: the guarded wording cannot name its item (``offer_text.name_item``)
    sugg = action.get("suggestion") if action is not None else (lookup or only or {}).get("sentence")  # T4/T6b/#37
    if j.decision == "offer" and not found and j.item_ref in p.reconciliation and validate.validate(
            j.text, kind="offer", item=item, records=records + snapper.restricted,
            home_addresses=jcfg["home_address"], employee_names=jcfg["employee_names"], lane_label=label).ok:
        base_text = am_reconcile.wording(j.text, j.item_ref, p.reconciliation)
    # ``am_reconcile``'s fixed lead before a stored suggestion repeated word for word ("If still needed: Consider
    # ..."): the wording guard reads the suggestion itself, which the record's own text grounds, and the lead stays.
    lead = base_text[:-len(j.text)] if base_text != j.text and base_text.endswith(j.text) else ""
    ask = False
    if j.decision == "offer" and not found:
        from . import offer_text

        private_work = _work_offer(item) and shadow_mode and (
            preview is not None or item.get("source") == "session_scan")

        def guarded(wording, *args, **kw):
            if lead and wording.startswith(lead):
                body = wording[len(lead):]
                result, append, codes = _guarded(body, *args, **kw)
                return (lead + result if result.startswith(body) else result), append, codes
            return _guarded(wording, *args, **kw)

        def _guarded(wording, bound, want_ask, suggestion=None, lookup_bound=False):
            if model_first and nameable:
                # Phase 1 opt-in model_first mode: preserve the model's clear prose for nameable personal items
                # without sentence-level pressure stripping or generic reminder replacement, while keeping due-day
                # conflict checks, hard privacy/safety validation, and action/suggestion bounds intact.
                cut = ()
                parts = offer_text._BREAK.split(wording)
                asked = [s for s in parts if offer_text._QUESTIONS.search(s)]
                if am_dates.due_conflict(" ".join(s for s in parts if s not in asked), [item], to_local(cur()),
                                         p.refs.values()) is not None:
                    wording = " ".join(asked) or _record_wording(item, p.refs, cur(), time_critical)
                    cut += ("due_day",)
                result = wording.strip()
                if suggestion:
                    result = f"{result} {suggestion}" if result else suggestion
                append = bool(want_ask) and not offer_text._QUESTIONS.search(result)
                return result, append, cut + ("model_first",)
            cut = ()   # F12: the parts the schedule evidence check refuses go first (never for unnameable items)
            kept = offer_text.without_unsupported(wording, item=item, records=list(p.refs.values()),
                                                  related_refs=related) if nameable else None
            if kept is not None and kept != wording:
                wording, cut = kept, ("unsupported",) if kept else ("unsupported_only",)
            if nameable or (_work_offer(item) and not private_work):   # a due day the item's own record contradicts:
                parts = offer_text._BREAK.split(wording)               # only its questions stay, after the reminder
                asked = [s for s in parts if offer_text._QUESTIONS.search(s)]
                if am_dates.due_conflict(" ".join(s for s in parts if s not in asked), [item], to_local(cur()),
                                         p.refs.values()) is not None:
                    wording = " ".join(asked) or _record_wording(item, p.refs, cur(), time_critical)
                    cut += ("due_day",)
            result, append, codes = offer_text.review(
                wording, item=item, annotation=p.annotations.get(j.item_ref), action_bound=bound,
                want_ask=want_ask, now=to_local(cur()), lookup_bound=lookup_bound, due_at=lead_at,
                **({"suggestion": suggestion} if suggestion else {}))
            if (not shadow_mode and item.get("source") == "todoist" and item.get("due")
                    and codes == ("pressure", "reminder") and (not nameable or offer_text.names_item(wording, item))):
                if suggestion:   # T4: the bound sentence stays with the unchanged model wording
                    wording = actions.with_line(wording, suggestion)
                return wording, want_ask and not any(q in wording for q in "?？؟⁇⁈⁉"), cut + ("dated_task",)
            if "due_day" in cut and _work_offer(item) and "reminder" in codes:
                return result, append, cut + codes
            if _work_offer(item) and not private_work and not validate.validate(
                    wording, kind="offer", item=item, records=records + snapper.restricted,
                    home_addresses=jcfg["home_address"], employee_names=jcfg["employee_names"], lane_label=label).ok:
                return wording, False, ("validator",)
            if private_work or ("reminder" in codes and validate.pointer_only(item)):
                result = ""
                if _work_offer(item):
                    result = next(s for step, s in saferender.offer_ladder(item, label, cur()) if step == "pointer")
                    if item.get("due") != to_local(cur()).date().isoformat():
                        result = "Check " + result.rsplit(" — check ", 1)[-1]
                return result, False, tuple(c for c in codes if c != "reminder") + ("restricted",)
            codes = cut + codes
            if nameable and set(codes) - {"ask_skipped"}:
                # F9: when the guard removed something, what is left must still name its item
                result, named = offer_text.name_item(result, item=item, now=lead_at, suggestion=suggestion)
                if named:
                    codes += (named,)
            return result, append, codes

        want_ask = bool(getattr(j, "ask_when", False)) and _ask_ok(conn, item, j.item_ref, shadow_mode)
        if sugg and len(base_text) + 1 + len(sugg) > text_limit:   # T4 (N5): the whole message must fit
            rec.update(**({"lookup": "rejected:overlength"} if lookup else
                          {"suggestion": "rejected:overlength", "action_outcome": "rejected:suggestion_overlength"}))
            action = sugg = lookup = None
        plain = base_text
        base_text, ask, rec["guard_codes"] = guarded(base_text, action is not None or lookup is not None,
                                                     want_ask and not sugg, sugg, lookup_bound=lookup is not None)
        if sugg and not (base_text.endswith(" " + sugg) and len(base_text) <= text_limit):
            # the bound sentence did not survive intact (a restricted wording path): no suggestion, no action
            rec.update(**({"lookup": "rejected:guard"} if lookup else
                          {"suggestion": "rejected:guard", "action_outcome": "rejected:suggestion_guard"}))
            action = sugg = lookup = None
            base_text, ask, rec["guard_codes"] = guarded(plain, False, want_ask)
        unnamed = "unnamed" in rec["guard_codes"]
        if unread:
            rec["guard_codes"] = ("language", *rec["guard_codes"])
        if private_work:  # never let a rejected pointer fall through to the R6 title ladder
            v = validate.validate(base_text, kind="offer", item=item, records=records + snapper.restricted,
                                  home_addresses=jcfg["home_address"], employee_names=jcfg["employee_names"],
                                  lane_label=label)
            if not v.ok and not (
                says_nothing and v.rule == "pointer_only_template"
                and action is None and lookup is None and not ask
            ):
                rec["validator_rule"] = v.rule
                _finish(rec, "failed", f"validator:{v.rule}", "failed", cur())
                return
    text = base_text
    plain_codes = ()   # F9: the guard codes of the plain fallback wording (used only if an added line is refused)
    if sugg:   # T4: the guard output already ends with the bound sentence; the plain fallback has neither
        base_text, _, plain_codes = guarded(plain, False, False)
    elif action is not None and action["level"] in ("practice", "ask"):
        line = (actions.practice_line if action["level"] == "practice" else actions.ask_line)(
            action["action_type"], action["plan"])
        text = actions.with_line(base_text, line)
        # If validation rejects the extra line below, its proposal goes too.
        base_text, _, plain_codes = guarded(base_text, False, False)
    if ask:  # S14.4: "when do you think you'll get to it?" ends the text
        asked = actions.with_line(text, commitments.ASK_LINE)
        if len(asked) <= text_limit:
            text = asked
        else:
            ask = False
    if j.decision == "question":
        from . import offer_text
        if offer_text.lookup_offer(j.text):
            # F8: no lookup can ever be bound to a question (event_lookup rides on offers only), and removing the
            # sentence would change what is being asked: the question is not sent; the wake is not consumed
            rec["validator_rule"] = "unbound_lookup"
            _finish(rec, "failed", "validator:unbound_lookup", "failed", cur())
            return
    vrecords = records + snapper.restricted

    def revalidate(text: str):  # Same checks for ladder selection and the final send claim.
        # The wording guard's own ``Reminder: <name> — <due>.`` lead is built by code from this record and the check's
        # time alone; the evidence check reads the rest (the model's sentences and every added line).
        # A find's text is code-built and quotes the subject as unverified: it claims no deadline (issue #28).
        rule = None if found else _sched_check(_without_reminder(text, item, lead_at), item, records,
                                               related_refs=related)
        if rule:
            return validate.Verdict(False, rule)
        return validate.validate(text, kind=j.decision, item=item, records=vrecords,
                                 home_addresses=jcfg["home_address"], employee_names=jcfg["employee_names"],
                                 lane_label=label)

    # F12: for an item the guard may rewrite, the evidence check on the final text decides here, before any sender
    v = revalidate(text) if nameable else validate.validate(
        text, kind=j.decision, item=item, records=vrecords, home_addresses=jcfg["home_address"],
        employee_names=jcfg["employee_names"], lane_label=label)
    if not v.ok and text != base_text:  # an added line itself tripped a rule: keep the plain offer, drop the extras
        if action is not None:
            rec["action_outcome"] = f"rejected:validator:{v.rule}"
        if lookup is not None:
            rec["lookup"] = f"rejected:validator:{v.rule}"
        action, text, ask, lookup = None, base_text, False, None
        unnamed = "unnamed" in plain_codes
        v = revalidate(text) if nameable else validate.validate(
            text, kind=j.decision, item=item, records=vrecords, home_addresses=jcfg["home_address"],
            employee_names=jcfg["employee_names"], lane_label=label)
    if ((v.ok or v.rule == "pointer_only_template") and _NOTHING_NEEDED_RE.search(text)
            and not re.search(r"[?？؟]", text) and action is None and lookup is None):
        # F8 (worth a message), judge path only: a text that itself says nothing is pressing or needed, with no
        # question and no proposal the user can accept, is silence. Kept out of validate.py, which every other sender
        # (digest, day plan, rhythm) shares and which stays byte-pinned. F11 (G3-6): a proposal counts only when code
        # bound one (an action, a day suggestion rides on one, or a lookup), never by the words of the text.
        v = validate.Verdict(False, "nothing_needed")
    if (says_nothing and (v.ok or _work_offer(item) or v.rule == "pointer_only_template") and action is None
            and lookup is None and not ask):
        # The same silence when the wording guard rewrote (or, for WORK, the validator refused) that text. ``ask`` is
        # the question code itself added to it.
        v = validate.Verdict(False, "nothing_needed")
    if not v.ok and v.rule != "nothing_needed" and j.decision == "offer" and _work_offer(item):
        # F11 (G3-8): a text that itself says nothing is needed is silence for WORK too, never a fallback wording.
        # R6: a WORK-lane offer whose model wording fails the validator falls back to the deterministic wordings
        # (saferender.offer_ladder: the record's own title + due / time, then the fixed pointer template variants),
        # each checked by the same validator; R6 r2: a wording already delivered today is skipped (the sender would
        # refuse it as a duplicate), and when every safe wording already went out the tick says so
        # (``fallback_duplicate``); the extras (action / ask lines) never ride on a fallback text
        def usable(s: str) -> bool:
            return len(s) <= text_limit and revalidate(s).ok
        ladder = [(step, s) for step, s in saferender.offer_ladder(item, label, cur()) if usable(s)]
        fresh = [(step, s) for step, s in ladder if not sender.delivered_today(conn, s, cur())]
        if ladder and not fresh:   # every safe wording already went out today: skip honestly, not a silent refusal
            rec["render_from_rule"] = v.rule
            _finish(rec, "offer", "fallback_duplicate", "dropped", cur())
            return
        if fresh:
            if action is not None:
                rec["action_outcome"] = f"rejected:validator:{v.rule}"
            rec.update(render_step=fresh[0][0], render_from_rule=v.rule)   # not tick columns (no schema change)
            action, text, ask, lookup = None, fresh[0][1], False, None
            v = validate.Verdict(True)
    if unread and nameable and j.decision == "offer" and (
            unnamed or "unsupported_only" in rec["guard_codes"] or text.startswith("Reminder: check this item")
            or not (v.ok or v.rule == "nothing_needed")):
        # The record's own wording cannot be sent either (its title reads like a claim or an address, or it has none).
        # Time-critical: the bare fact without the title. Otherwise silence as judged: the same fixed wording would
        # only be refused again at the next check.
        if action is not None:
            rec["action_outcome"] = "rejected:guard"
        if lookup is not None:
            rec["lookup"] = "rejected:guard"
        bare = _untitled_wording(item, cur()) if time_critical else ""
        if not bare or not revalidate(bare).ok:
            if not _keeps_wake(p):
                store.set_wake_state(conn, g.state, cur())
            _finish(rec, j.decision, "guard_unnamed", "dropped", cur())
            return
        action, text, ask, lookup, unnamed = None, bare, False, None, False
        j.text, rec["guard_codes"], v = bare, ("language", "untitled"), validate.Verdict(True)
    if not v.ok:
        if v.rule == "nothing_needed" and preview is None and not _keeps_wake(p):
            # A judged silence: not asked again until something changes (an item that comes within the hour does).
            # While a shown item is time-critical, or a shown task has a time later today, the wake stays, so this
            # silence never uses up that item's one.
            store.set_wake_state(conn, g.state, cur())
        rec["validator_rule"] = v.rule
        _finish(rec, "failed", f"validator:{v.rule}", "failed", cur())
        return
    if j.decision == "offer" and preview is None and rec.get("render_step") is None:
        from . import offer_text
        emptied = None
        if unnamed and not time_critical:
            # F9: no deterministic wording can name the item; say nothing. F11 (G3-1): never for an item that is
            # time-critical by the code's measure: its guarded wording goes out unchanged, as before F9
            emptied = "guard_unnamed"
        elif "unsupported_only" in (rec.get("guard_codes") or ()):
            emptied = "guard_unsupported"   # F12: nothing of the model's text is left once the refused claims go
        elif (snapper.level is not None and action is None and lookup is None and not ask and not time_critical
              and offer_text.asks_or_offers(model_text) and not offer_text._QUESTIONS.search(text)):
            # F9 (Balanced and above): the guard removed every question and proposal, nothing was accepted and the
            # item is not time-critical by the code's measure: what is left only restates the item
            emptied = "guard_emptied"
        if emptied:
            # F12: a refused wording, not a judged silence: the wake stays
            if emptied != "guard_unsupported" and not (unread and _keeps_wake(p)):
                store.set_wake_state(conn, g.state, cur())   # a judged silence: not asked again until something changes
            _finish(rec, j.decision, emptied, "dropped", cur())
            return
    absence = rec.get("render_step") is None and findings.absence_claim(j.text)

    def complete_view(rows):
        sources = (rec.get("coverage") or {}).get("sources")
        # issue #3: records left out for a hosted route were not reviewed either, like those omitted for length
        dropped = p.dropped + left_out.get("records", 0)
        return findings.complete(findings.gaps(sources, rows, dropped=dropped, ccfg=snapper.ccfg))

    if absence and not complete_view(records):
        # goals-ideas-v1 §7.1: a "nothing else / none / all clear" finding over a failed source, a missing body or
        # records omitted for length is unsupported -- refused like any validator rule (no send, wake not consumed)
        rec["validator_rule"] = "absence_unchecked"
        _finish(rec, "failed", "validator:absence_unchecked", "failed", cur())
        return
    flag = steering.learned_flag(conn, rec.get("coverage"), cur(), dropped_by_source=p.dropped_by_source)
    if flag:  # owner-approved flag_incomplete rule: the statement says what could not be checked, or is not sent
        flagged = actions.with_line(text, flag)
        if len(flagged) > text_limit or not validate.validate(
                flagged, kind=j.decision, item=item, records=vrecords, home_addresses=jcfg["home_address"],
                employee_names=jcfg["employee_names"], lane_label=label).ok:
            store.set_wake_state(conn, g.state, cur())
            _finish(rec, j.decision, "learned_flag_unfit", "dropped", cur())
            return
        text = flagged
    store.set_wake_state(conn, g.state, cur())  # a usable judgment: eligibility consumed

    at = cur()
    reason = "held" if held() else _delivery_block(conn, j, item, p, band_name, at, cfg,
                                                   time_critical=time_critical, records=records, jcfg=jcfg,
                                                   qlevel=snapper.level)
    if preview is not None and not reason:
        reason = preview.block(j, g.state)
    # Urgent alerts and actions need their own message. Otherwise let a live brief go first.
    if not reason and action is None and not time_critical and try_brief and try_brief():
        at = cur()
        if rec.get("rhythm_slot") == "brief" and rec.get("rhythm_outcome") in ("sent", "unconfirmed"):
            # Rhythm cools only the topics it actually covered. Let the rest wake again.
            store.restore_wake_state(conn, snapper.prev, at)
            _finish(rec, j.decision, "deferred_to_brief", "dropped", at)
            return

        # A timed item that passed during the brief must not inherit the band's later expiry.
        deadline = to_utc(_expires(item, p.refs, now))

        def fallback_block(when):
            if held():
                return "held"
            return "expired" if to_utc(when) >= deadline else None

        reason = fallback_block(at)
        if not reason:
            fresh = snapper.collect(at)
            at = cur()
            if fresh is None:
                store.restore_wake_state(conn, snapper.prev, at)
                return  # collect recorded the source failure
            records, fresh_gate = fresh
            # An uncited update can change the status of an unchanged request.
            # Reuse the judge's visibility and budget rules without another model call.
            refreshed = build_view(records, fresh_gate, _held_back(conn, records, at, cfg, jcfg))
            at = cur()
            current = {row["ref"]: row for row in records}
            cited = {j.item_ref, *(getattr(j, "related_refs", None) or ())}
            if item.get("event_ref"):
                cited.add(item["event_ref"])
            reason = fallback_block(at)
            if not reason:
                if absence and (not complete_view(records) or current.keys() != p.refs.keys() or
                                not _same_evidence(p.refs, current, current)):
                    reason = "absence_unchecked"
                elif (not _same_evidence(p.refs, current, cited) or
                      any(refreshed.reconciliation.get(ref) != p.reconciliation.get(ref) for ref in cited)):
                    reason = "stale_evidence"
                elif j.item_ref not in refreshed.refs or schedule_evidence.refusal(
                        # F12: a rewritable item is checked on the text that will be sent, the code-built lead aside
                        "" if found else _without_reminder(text, item, lead_at) if nameable else j.text,
                        {**refreshed.refs[j.item_ref], "_today": to_local(at).date()},
                        list(refreshed.refs.values()), related_refs=related):
                    reason = "stale_evidence"
                elif data is not None and _busy_gate(conn, Path(data), records, at):
                    reason = "controls_busy"
                else:
                    vrecords = records + snapper.restricted
                    reason = _delivery_block(conn, j, item, p, band_name, at, cfg,
                                             time_critical=time_critical, records=records, jcfg=jcfg,
                                             qlevel=snapper.level)
                if reason in ("absence_unchecked", "stale_evidence"):
                    store.restore_wake_state(conn, snapper.prev, at)
    if preview is not None and not reason:
        # Never inherit a grant from the first assessment (even after a brief).
        at = cur()
        reason = _delivery_block(conn, j, item, p, band_name, at, cfg,
                                 time_critical=time_critical, records=records, jcfg=jcfg, qlevel=snapper.level)
        if not reason:
            reason = preview.block(j, g.state)
            at = cur()
    if not reason and preview is None and not shadow_mode and not time_critical and _spaced_out(conn, now):
        # F9: at most one judge-path message per rolling hour (pilot). It is the last gate, so every other reason
        # keeps its name; nothing is recorded for the item (no offer, topic or question) and the wake state from
        # before this judgment is put back, so the item stays eligible at a later check.
        reason = "judge_spacing"
        store.restore_wake_state(conn, snapper.prev, at)
    context_used = ctx is not None and bool(ctx.shown)
    if not reason and context_used and not ctx.current():   # read again right before the message is stored and sent
        reason = "context_changed"
        store.restore_wake_state(conn, snapper.prev, at)
    # issue #24: too soon after another text, not refused; and at every level when that text was an overnight idea, which
    # must not use up the wake of the message it holds back
    if reason in RETRY_AT_MAX and (snapper.level == "max" or _after_idea(conn)):
        store.restore_wake_state(conn, snapper.prev, at)
    if reason:
        _finish(rec, j.decision, reason, "dropped", at)
        return
    # R6 r3 (review R2 finding 2, owner decision 3): iMessage only when the model SAW any WORK content -- the
    # prompt's own taint (every rendered record + learned fact, related refs included; R6 r4: and every earlier message
    # shown in YOUR EARLIER MESSAGES that was WORK or of unknown taint), or a WORK item -- also for a deterministic
    # fallback wording chosen on this call. R6 r4 (review R3 finding 1): stored with the offer's topic rows ("u"), so a
    # later prompt that replays this text knows it (``threads.collect``, ``sender.offer_taint``)
    taint = bool(p.work_taint) or item.get("lane") == "work" or context_used   # a context item has no lane: as WORK
    shadow = cfg["mode"] == "shadow"
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=item["lane"], item_ref=j.item_ref, text=text,
                             now=at, band=band_name, candidate_id=item.get("candidate_id"), tick_id=rec["tick_id"],
                             time_critical=time_critical, expires_at=_expires(item, p.refs, at), kind=j.decision,
                             shadow=shadow, trigger=j.trigger, prompt_hash=p.prefix_hash,
                             item_source=item.get("source"), item_key=item_key(item))
    rec["offer_id"] = oid
    used = [pid for pid, refs in p.pattern_refs.items() if j.item_ref in refs] + list(item.get("pattern_ids") or [])
    if used:  # S13: the patterns this offer used, so its feedback reaches them (dream ``learn``)
        rec["patterns_used"] = patterns.link_offer(conn, oid, used)
    if action is not None:  # practice / ask: the proposal rides on this offer (S17: a reply go applies at ask)
        acting.create_proposal(conn, offer_id=oid, now=at, **_prop_kw(action))
    if lookup is not None and not shadow:   # T6b: the shown parameters + hash, for the reply go (prep.collect)
        _bind_lookup(conn, rec, oid, lookup, at)
    if j.decision == "question":
        questions.record_asked(conn, offer_id=oid, text=j.text, item_ref=j.item_ref, lane=item["lane"],
                               category=j.category, topic=j.topic, shadow=shadow, now=at)
    if shadow:
        _remember_topic(conn, rec, oid, j, item, records, at, shadow=True, followup=followup, ask=ask, taint=taint)
        arm = getattr(preview, "displaced_state", None)  # R9 opt-in: one hint for the rows this contact displaced
        armed = arm(j, p, g.state) if arm else None
        if armed:
            store.set_wake_state(conn, armed, at)
        _finish(rec, j.decision, "shadow_prepared", "prepared", at)
        return
    if data is None:
        _finish(rec, j.decision, "send_refused:no_data_dir", "dropped", at)
        return

    # #38: WORK text takes the route that may carry it (exact grant read again at send); context is never routed
    via = snapper.carry.via(taint and not context_used, local_only=context_used) if snapper.carry is not None else None
    route = via if via is not None else channel_binding
    out = sender.deliver_offer(conn, oid, data=data, now=at, transport=transport or sender.urllib_transport,
                               revalidate=revalidate, work_taint=taint,
                               **({"channel_binding": route} if route is not None else {}))
    if out == "refused:held_work_imessage_only" or (via is not None and out.startswith("refused:channel:")):
        # R6 r3 (finding 3): known not sent -- re-arm the wake gate (the state before this judgment), so the next tick
        # asks again as soon as iMessage can take it (a leave-by while its bucket lasts), not after the 3 h silence
        store.restore_wake_state(conn, snapper.prev, at)
        rec["gate_reason"] = _gate_note(rec.get("gate_reason"), "rearmed_held")
    elif out == "refused:global_cap" and snapper.level == "max":     # issue #24: the same, found by the send budget
        store.restore_wake_state(conn, snapper.prev, at)
    if j.decision == "question" and out not in SEND_OUTCOMES:  # never reached the user: not an open question
        questions.discard(conn, oid)
    if out in SEND_OUTCOMES:  # it (may have) reached the user: the topic's cooldown starts
        _remember_topic(conn, rec, oid, j, item, records, at, shadow=False, followup=followup, ask=ask, taint=taint)
    reason, outcome = SEND_OUTCOMES.get(out, (f"send_{out}", "dropped"))  # refused:<why> -> send_refused:<why>
    _finish(rec, j.decision, reason, outcome, at)


def _without_reminder(text: str, item: dict, at: datetime) -> str:
    """``text`` without the deterministic lead ``offer_text`` writes for ``item`` at the check's local time ``at``
    (``Reminder: <its name> — <its due as of at>.``, or the nameless form); any other text is returned unchanged."""
    from . import offer_text
    due = offer_text._due_text(item, at)
    for name in (offer_text._name(item).rstrip("."), "check this item"):
        head = "Reminder: " + name + (f" — {due}." if due else ".")
        if name and (text == head or text.startswith(head + " ")):
            return text[len(head):].strip()
    return text


def _remember_topic(conn, rec: dict, oid, j, item: dict, records: list, at: datetime, *, shadow: bool,
                    followup: bool = False, ask: bool = False, taint: bool | None = None) -> None:
    related = getattr(j, "related_refs", None)
    try:
        cooldown.record(conn, tick_id=rec["tick_id"], offer_id=oid, item=item, trigger=j.trigger, records=records,
                        now=at, shadow=shadow, related=related, work_taint=taint)
    except Exception:  # noqa: BLE001 — bookkeeping never fails a tick that already sent
        pass
    rec["followup"] = int(bool(followup))  # S14.4: counts only
    try:  # S14.4: an owed check-in on this topic is now done; an offer that asked "when" opens a commitment
        commitments.on_reached(conn, offer_id=oid, keys=cooldown.topic_keys(item, j.trigger, related), now=at,
                               shadow=shadow)
        if ask and oid is not None:
            commitments.record_asked(conn, offer_id=oid, item_ref=j.item_ref, lane=item["lane"], shadow=shadow,
                                     now=at)
    except Exception:  # noqa: BLE001
        pass


def _work_offer(item: dict) -> bool:
    """R6: a WORK-lane item no longer held to the pointer template (``validate.template_only`` is False)."""
    return item.get("lane") == "work" and not validate.template_only(item)


def _ask_ok(conn, item: dict, item_ref: str, shadow: bool) -> bool:
    """S14.4: ask "when" only about a personal / work item the user does, never WORK-lane / local_only /
    pointer_only, never on a check-in, never while the item already has a live commitment."""
    if item.get("lane") == "work" or item.get("local_only") or item.get("pointer_only"):
        return False
    if item.get("source") == commitments.SOURCE:
        return False
    try:
        return not commitments.live_for(conn, item_ref, shadow)
    except Exception:  # noqa: BLE001
        return False


def _hints(conn, records: list, now: datetime, jcfg: dict) -> list:
    """S13: the top-K active learned patterns matching these records; a pattern problem never breaks a tick."""
    k = int(jcfg.get("pattern_hints", 0))
    if k <= 0:
        return []
    try:
        return patterns.match(conn, records, now, k=k)
    except Exception:  # noqa: BLE001
        return []


def item_key(item: dict) -> str | None:
    """The item's native, content-free source key (harness seam ``export_v1_offer_items``)."""
    if item.get("source") == "calendar" and item.get("event_id"):
        return f"{item['event_id']}|{item.get('occurrence') or ''}"
    if item.get("intake_item_ref"):
        return str(item["intake_item_ref"])
    ref = str(item.get("ref") or "")
    src = str(item.get("source") or "")
    return ref.split(":", 1)[1] if ref.startswith(src + ":") and ":" in ref else (ref or None)


def _proposed(conn, rec: dict, j, item: dict, p, *, cfg: dict, data, now: datetime) -> dict | None:
    """The offer's checked proposed action (the judge's own, else a dream-connect candidate's stored one), or None.
    Sets ``rec["action_outcome"]`` to the level or ``rejected:<code>``."""
    if j.decision != "offer" or data is None:
        return None
    dream = item.get("source") == "dream_connect"
    pa = j.proposed_action
    if pa is None and dream and isinstance(item.get("proposed_action"), dict):
        pa = item["proposed_action"]
    if pa is None:
        return None
    try:
        c = acting.check_proposed(conn, pa, refs=p.refs, item=item, cfg=cfg, data=data, now=now)
    except Exception as exc:  # noqa: BLE001 — a broken action never breaks the offer
        rec["action_outcome"] = f"rejected:error:{type(exc).__name__}"
        return None
    if not c.ok:
        rec["action_outcome"] = f"rejected:{c.code}"
        return None
    level = acting.judge_level(c.level)   # T3 (J11, RC10): act is handled as ask on the judge path
    rec["action_outcome"] = c.level if level == c.level else "act_as_ask"
    return {"level": level, "action_type": c.action_type, "plan": c.plan, "origin_lane": c.origin_lane,
            "reason_ref": c.reason_ref, "kind": "dream_connect" if dream else "judge",
            "candidate_id": item.get("candidate_id") if dream else None, "evidence_sources": c.evidence_sources}


def _suggest(conn, level, cfg: dict, data) -> bool:
    """T4 (RC9, RC14): day suggestions may be offered this tick: an Active / Close / Max level and
    ``todoist.reschedule`` at ``ask`` (``act`` is handled as ``ask``). Read once per tick; any doubt means no."""
    if level not in prompt.SUGGESTION_LEVELS or data is None:
        return False
    try:
        return acting.judge_level(acting.effective_level(conn, suggestions.ACTION_TYPE, cfg, Path(data))) == "ask"
    except Exception:  # noqa: BLE001
        return False


def _web_lookup_enabled(conn, level, cfg: dict, data, now: datetime) -> bool:
    """#37: web lookups may be offered this tick. Their own switch (``rubyctl lookups on|off``,
    ``prep.collect.lookups_choice``) decides, with no task list or ``ruby-hands`` needed; never chosen = the earlier
    rule (only while day suggestions are on), so existing setups keep what they had and new ones start off. Either
    way: a suggestion level and the ``ruby-prep`` profile installed and running (``_lookup``). Any doubt means no."""
    if not _lookup(level, data, now):
        return False
    try:
        from .prep import collect as prep_collect
        choice = prep_collect.lookups_choice(data)
    except Exception:  # noqa: BLE001
        return False
    if choice is None:
        return _suggest(conn, level, cfg, data)
    return choice is True


def _suggested(conn, rec: dict, j, item: dict, p, records: list, offered: bool, *, cfg: dict, data,
               now: datetime) -> dict | None:
    """T4 (RC8): an offer's ``day_suggestion`` as the checked ``todoist.reschedule`` action it rides on, with its
    code-built sentence, or None (``rec["suggestion"] = rejected:<code>``; the plain offer stays)."""
    def no(code: str) -> None:
        rec["suggestion"] = f"rejected:{code}"
        return None
    if j.decision != "offer" or data is None or not offered:
        return no("not_offered")
    if j.proposed_action is not None:
        return no("with_action")
    code, day = suggestions.check(j.day_suggestion, item=item, item_ref=j.item_ref, records=records, now=now,
                                  text=j.text)
    if code:
        return no(code)
    pa = suggestions.proposed_action(j.item_ref, day)
    try:
        c = acting.check_proposed(conn, pa, refs=p.refs, item=item, cfg=cfg, data=data, now=now)
    except Exception as exc:  # noqa: BLE001 — a broken suggestion never breaks the offer
        return no(f"error:{type(exc).__name__}")
    if not c.ok:
        return no(c.code)
    level = acting.judge_level(c.level)
    if level != "ask":
        return no(f"level:{c.level}")
    rec.update(suggestion="offered", action_outcome=c.level if level == c.level else "act_as_ask")
    return {"level": level, "action_type": c.action_type, "plan": c.plan, "origin_lane": c.origin_lane,
            "reason_ref": c.reason_ref, "kind": "judge", "candidate_id": None,
            "evidence_sources": c.evidence_sources, "suggestion": suggestions.sentence(c.plan)}


def _lookup(level, data, now: datetime) -> bool:
    """T6b (RC14): lookups may be offered this tick: a suggestion level, the prep profile installed (the
    installer's marker and the prep queue) and its worker running (F4: a fresh heartbeat), ``prep.collect.available``.
    Read once per tick; any doubt means no."""
    if level not in prompt.SUGGESTION_LEVELS or data is None:
        return False
    try:
        from .prep import collect as prep_collect
        return prep_collect.available(data, now) is True
    except Exception:  # noqa: BLE001
        return False


def _prep_ready(conn, data, now: datetime) -> str | None:
    """T6b: the judge's only prep view, content-free (kind, age, request id; the user-set lookup city)."""
    try:
        from .prep import collect as prep_collect
        return prep_collect.prompt_section(conn, data, now)
    except Exception:  # noqa: BLE001 — a prep problem never breaks a tick
        return None


def _looked_up(rec: dict, j, item: dict, action, offered: bool, *, data, conn=None) -> dict | None:
    """T6b: an offer's ``event_lookup`` as checked parameters and the code-built shown-is-sent sentence, or None
    (``rec["lookup"] = rejected:<code>``; the plain offer stays). Never together with a proposed action. RC11 (1):
    the categories of the facts, goals and questions connected with the item and the judge's related refs are
    checked in ``check_suggestion`` (read from ``conn``)."""
    def no(code: str) -> None:
        rec["lookup"] = f"rejected:{code}"
        return None
    if j.decision != "offer" or data is None or not offered:
        return no("not_offered")
    if action is not None or j.proposed_action is not None:
        return no("with_action")
    try:
        from .prep import collect as prep_collect, protocol as prep_protocol
        code, params = prep_collect.check_suggestion(j.event_lookup, item=item, item_ref=j.item_ref, data=data,
                                                     text=j.text, conn=conn,
                                                     related=getattr(j, "related_refs", None) or ())
    except Exception as exc:  # noqa: BLE001 — a broken lookup never breaks the offer
        return no(f"error:{type(exc).__name__}")
    if code:
        return no(code)
    rec["lookup"] = "offered"
    return {"params": params, "item": item, "sentence": prep_protocol.render_offer(params)}


def _bind_lookup(conn, rec: dict, oid, lookup: dict, at: datetime) -> None:
    try:
        from .prep import collect as prep_collect
        prep_collect.bind_offer(conn, offer_id=oid, item=lookup["item"], params=lookup["params"], now=at)
    except Exception:  # noqa: BLE001 — unbound: a reply go to this offer issues nothing
        rec["lookup"] = "unbound"


def _prop_kw(a: dict) -> dict:
    return {k: a[k] for k in ("kind", "action_type", "level", "plan", "origin_lane", "reason_ref", "candidate_id",
                              "evidence_sources")}


HELD_REASONS = ("handling", "muted", "acknowledged", "cooldown", "followup_cap")


def _topic_params(conn, cfg: dict, jc: dict, at: datetime) -> dict:
    """The per-topic gate parameters, one source for the delivery gate and the pre-judge hold (tick focus)."""
    ceff, _ = controls.for_conn(conn, at)  # Controls v0.1 (None = no data dir: the installed behaviour)
    return dict(shadow=cfg["mode"] == "shadow", cooldown_days=float(jc["cooldown_days"]),
                mute_days=ceff.mute_days(float(jc["mute_days"])) if ceff else float(jc["mute_days"]),
                ack_days=float(jc.get("ack_days", cooldown.DEFAULT_ACK_DAYS)),
                ack_due_nudge=bool(jc.get("ack_due_nudge", True)),
                max_followups=int(jc.get("max_followups_per_day", 0)),
                thread_days=float(jc.get("thread_days", cooldown.DEFAULT_THREAD_DAYS)))


def _handled(conn, item: dict | None, trigger, related, at: datetime) -> bool:
    try:
        return handling.active_for(conn, cooldown.topic_keys(item or {}, trigger, related), at) is not None
    except Exception:  # noqa: BLE001 — a marker problem never breaks a tick (markers only ever suppress)
        return False


def _held_back(conn, records: list, now: datetime, cfg: dict, jcfg: dict | None) -> dict:
    """Tick focus: ref -> reason for every record Ruby must not offer now (a handling marker on any of its keys, else
    its own topic's ``cooldown.block_reason`` with the delivery gate's parameters, item keys only). Read only; never
    raises ({} on error: the delivery gate still enforces everything)."""
    try:
        jc = jcfg or judge.DEFAULTS
        recs = [r for r in records or [] if isinstance(r, dict) and isinstance(r.get("ref"), str)]
        if not recs:
            return {}
        try:
            marked = handling.active(conn, now)
        except Exception:  # noqa: BLE001
            marked = {}
        params = _topic_params(conn, cfg, jc, now)
        keys_of = {r["ref"]: cooldown.topic_keys(r) for r in recs}
        every = sorted({k for ks in keys_of.values() for k in ks})
        hot: set = set()
        for i in range(0, len(every), 500):
            part = every[i:i + 500]
            hot |= {row[0] for row in conn.execute(
                f"SELECT DISTINCT topic FROM offer_topics WHERE shadow = ? AND topic IN ({','.join('?' * len(part))})",
                (int(params["shadow"]), *part))}
        out = {}
        for r in recs:
            ref, keys = r["ref"], keys_of[r["ref"]]
            if ref in out:
                continue
            if any(k in marked for k in keys):
                out[ref] = "handling"
                continue
            if not any(k in hot for k in keys):
                continue
            why = cooldown.block_reason(conn, item=r, trigger=None, records=records, now=now, related=None, **params)
            if why:
                out[ref] = why
        for ref, why in steering.learned_hold(conn, recs, now).items():  # owner-approved learned rules, in code
            out.setdefault(ref, why)
        return out
    except Exception:  # noqa: BLE001
        return {}


def _spent(conn, records: list, now: datetime, cfg: dict, level, held: dict) -> dict:
    """Issue #24, live at Max: once the day's texts that are not kept for urgent items are used up, every record that is
    not time-critical by the code's own measure is held too, so the model is not asked for a message that could not go
    out. The wake is not consumed. Never raises (the send budget still enforces everything)."""
    if level != "max" or cfg.get("mode") != "pilot":
        return held
    try:
        if not caps.offers_spent(conn, now):
            return held
        none_left = caps.offers_spent(conn, now, urgent=True)
        ann = wake.annotate(records, now)
    except Exception:  # noqa: BLE001
        return held
    return {**held, **{ref: "allowance_used" for ref, a in ann.items()
                       if isinstance(ref, str) and ref not in held and (none_left or not wake.time_critical(a))}}


def _all_held(records: list, held: dict, rec: dict) -> bool:
    refs = {r.get("ref") for r in records or [] if isinstance(r, dict) and isinstance(r.get("ref"), str)}
    if held:
        rec["gate_reason"] = _gate_note(rec.get("gate_reason"), f"held_back:{len(held)}")
    return bool(refs) and refs <= set(held)


def _held_reason(hb: dict) -> str:
    """``all_held_back:<reasons>`` — e.g. ``all_held_back:cooldown`` or ``all_held_back:cooldown+handling``."""
    return "all_held_back:" + "+".join(sorted(set(hb.values())))


# Issue #3: what a check-in or a rhythm slot may show a Hermes route treated as remote -- the one rule both use
# (``rhythm`` imports it) and the overnight dream's (``dream._may_leave``): an explicit personal / business lane, not
# local-only, not pointer-only, and no secret Ruby recognises (``secrets.contains``). A record or fact without a lane
# counts as WORK. The dream checks its own fields (text, title, category, due); a check-in shows every field of a
# record, so here every string the item holds is checked -- except, at the top of the item, the opaque identifiers
# the collectors and Ruby write (``_ID_KEYS``): never user text, and a timed recurring Google Calendar instance id
# (``<series>_<YYYYMMDDTHHMMSSZ>``) looks like a token, so every such event would be left out. The router's final
# secret gate leaves the same keys unread (one list, ``router.HOSTED_ID_KEYS``).
HOSTED_LANES = ("personal", "business")
_ID_KEYS = HOSTED_ID_KEYS


def _holds_secret(v) -> bool:
    if isinstance(v, dict):
        v = [x for k, x in v.items() if k not in _ID_KEYS]
    todo = [v]
    while todo:
        x = todo.pop()
        if isinstance(x, str):
            if secrets.contains(x):
                return True
        elif isinstance(x, dict):
            todo.extend(x.values())
        elif isinstance(x, (list, tuple)):
            todo.extend(x)
    return False


# Review 10: the secret rebuild's steps, in order: 1 earlier-message threads (and what changed since); 2 records and
# learned facts whose own rendered text holds a secret; 3 the whole learned profile, steering page, preferences and
# prep note. What still holds one is refused by the router (``refused:secret_detected``).
SECRET_STEPS = (1, 2, 3)


def _rendered_secret(text: str, ids=()) -> bool:
    """Review 10: the router's final secret check on one rendered record / fact line (its identifiers as ``ids``)."""
    return _request_holds_secret([text], ids)


def _may_leave(x) -> bool:
    d = x if isinstance(x, dict) else dict(x)
    return d.get("lane") in HOSTED_LANES and not d.get("local_only") and not d.get("pointer_only") and \
        not _holds_secret(d)


def _pattern_may_leave(hit) -> bool:
    """A matched pattern (``patterns.Hit``) may be shown to that route: never one about WORK (``learn.may_leave``)."""
    try:
        return learn.may_leave(hit.pattern)
    except Exception:  # noqa: BLE001 — a pattern that cannot be checked stays on this computer
        return False


def _gate_note(reason, note: str) -> str:
    parts = [x for x in str(reason or "").split(",") if x and not x.startswith(note.split(":")[0])]
    return ",".join(parts + [note])


def _focus_block(conn, j, item: dict | None, records: list, at: datetime, cfg: dict, jcfg: dict | None) -> str | None:
    """The reason the delivery gate would drop this pick on its topic (handling marker / cooldown family), or None."""
    if item is None:
        return None
    related = getattr(j, "related_refs", None)
    if _handled(conn, item, j.trigger, related, at):
        return "handling"
    learned_why = _learned_block(conn, j, item, records, at)
    if learned_why:
        return learned_why
    try:
        jc = jcfg or judge.DEFAULTS
        return cooldown.block_reason(conn, item=item, trigger=j.trigger, records=records or [], now=at,
                                     related=related, **_topic_params(conn, cfg, jc, at))
    except Exception:  # noqa: BLE001 — the delivery gate decides
        return None


def _learned_block(conn, j, item: dict, records, at: datetime) -> str | None:
    """``learned:<kind>`` when an applied learned rule holds the pick or a record it cites at ``at``, else None."""
    recs = [r for r in list(records or []) + [item] if isinstance(r, dict)]
    hold = steering.learned_hold(conn, recs, at)
    for ref in [j.item_ref, *(getattr(j, "related_refs", None) or [])]:
        if ref in hold:
            return hold[ref]
    return None


def _delivery_block(conn, j, item: dict, p, band_name: str, at: datetime, cfg: dict,
                    time_critical: bool | None = None, records: list | None = None,
                    jcfg: dict | None = None, qlevel=None) -> str | None:
    """``qlevel``: the tick's trusted level for the daily question cap (T4, J5; None = ``questions.DAILY_MAX``)."""
    band = band_at(at)
    if band is None or band.name != band_name:
        return "band_changed"
    if to_utc(_expires(item, p.refs, at)) <= to_utc(at):
        return "expired"
    if item.get("lane") in WEEKDAY_LANES and not weekday_lane_ok(band.name):  # S14.1: §10 band rule, in code
        return "weekday_lane_off_band"
    if j.decision == "question":
        q = questions.block_reason(conn, text=j.text, item_ref=j.item_ref, category=j.category, topic=j.topic, now=at,
                                   level=qlevel)   # T4: the per-level daily cap (J5)
        if q:
            return q
    jc = jcfg or judge.DEFAULTS  # S13.1 spec §7: per-topic cooldown / feedback mute, shadow and pilot alike
    ceff, _ = controls.for_conn(conn, at)  # Controls v0.1 (None = no data dir: the installed behaviour)
    if _handled(conn, item, j.trigger, getattr(j, "related_refs", None), at):  # tick focus: the user is on it
        return "handling"
    topic = cooldown.block_reason(conn, item=item, trigger=j.trigger, records=records or [], now=at,
                                  related=getattr(j, "related_refs", None), **_topic_params(conn, cfg, jc, at))
    if topic:
        return topic
    learned_why = _learned_block(conn, j, item, records, at)  # owner-approved learned rules, shadow and pilot alike
    if learned_why:
        return learned_why
    if ceff is not None:
        block = _follow_through_block(conn, ceff, j, item, at, cfg, jc)
        if block:
            return block
    if cfg["mode"] == "shadow":
        return None
    if ceff is not None:
        gap = controls.gap_block(conn, at)
        if gap:
            return gap
    if item.get("intake_source"):
        live = item.get("intake_live")
        if live == "never":
            return "intake_live_never"
        if live == "deadline_only" and not item.get("intake_deadline"):
            return "intake_deadline_required"
    sent, last = _pilot_counts(conn, band.name, at)
    today = _live_today(conn, at)
    first_day = caps.first_day_block(cfg, at, today)
    if first_day:
        return first_day
    lim = caps.offer_limits(conn, cfg, band, at)    # R6: the Controls level governs; the ramp is the fallback
    if lim["source"] == "controls":
        sent = today                                  # the Controls day cap counts the whole local day
    cap = lim["cap"] if lim["source"] == "controls" else caps.cap_for(band, cfg["mode"], cfg["ramp"])
    if item.get("intake_source") and cap and sent == cap - 1:
        other = conn.execute("SELECT 1 FROM candidates WHERE status = 'open' AND source NOT LIKE 'ext:%' "
                             "AND (expires_at IS NULL OR expires_at > ?) AND " + open_items.open_sql() + " LIMIT 1",
                             (store.iso(at), store.iso(at))).fetchone()
        if other is not None:
            return "leftover_cap"
    ok, why = caps.send_decision(at, band, sent, last, cfg["mode"], cfg["ramp"],
                                 bool(j.time_critical) if time_critical is None else time_critical, limits=lim)
    return None if ok else why


def _busy_gate(conn, data: Path, records: list, now: datetime) -> bool:
    """Controls v0.1: note when a busy calendar event covers now (for every surface's ``global_claim``) and tell
    whether the saved busy-meeting suppression skips this check. Never raises."""
    try:
        until = controls.busy_from(records, now)
        controls.note_busy(data, until, now)
        ceff, _ = controls.for_conn(conn, now)
        return bool(ceff is not None and ceff.busy_suppression and until is not None)
    except Exception:  # noqa: BLE001 — a controls bug never breaks a tick
        return False


def _follow_through_block(conn, ceff, j, item: dict, at: datetime, cfg: dict, jc: dict) -> str | None:
    """Controls v0.1 follow-through preferences enforced in code (contract §4)."""
    ft = ceff.follow_through
    shadow = cfg["mode"] == "shadow"
    if not ft["no_reply_followup"]:
        keys = cooldown.topic_keys(item, j.trigger, getattr(j, "related_refs", None))
        if cooldown.is_followup(conn, keys, at, shadow, float(jc.get("thread_days", cooldown.DEFAULT_THREAD_DAYS))):
            return "controls_no_followup"
    if ft["one_thing"]:
        since = store.iso(to_utc(at) - controls.one_thing_window(ft))
        row = conn.execute(
            "SELECT o.id FROM offers o WHERE o.shadow = ? AND o.state IN ('send_claimed','confirmed','unconfirmed') "
            "AND o.created_at >= ? AND NOT EXISTS (SELECT 1 FROM feedback f WHERE f.offer_id = o.id) "
            "ORDER BY o.created_at DESC LIMIT 1", (1 if shadow else 0, since)).fetchone()
        if row is not None:
            return "controls_one_thing"
    return None


def _local_chars(p, steer) -> int:
    """The snapshot budget that makes the user message fit one openai-local message: that client's limit less
    everything in the message that is not a record (``prompt.build`` itself takes the steering section off)."""
    text = p.messages[-1]["content"]
    shown = sum(len(line) for line in text.split("\n") if line.startswith("<record ref="))
    own = len(steer) if steer and p.steering_shown else 0
    return max(0, local_chat.MAX_MESSAGE_CHARS - (len(text) - shown) + own - 64)   # 64: the counts line may grow


def _skip(rec: dict, outcome: str, why, now: datetime) -> None:
    decision = ROUTER_SKIPS.get(outcome)
    if decision:
        _finish(rec, decision, str(why or outcome), "skipped", now)
    else:   # Beta 6 model4: a Hermes route refusal keeps its content-free code
        code = f":{why}" if isinstance(why, str) and why.startswith("refused:") else ""
        _finish(rec, "failed", f"router:{outcome}{code}", "failed", now)


_TICK_LEVEL = object()


def lease_ttl(band_name: str, jcfg: dict, rcfg: dict, base_ttl: int = 600, level=_TICK_LEVEL) -> int:
    """The tick lease must outlive the longest wait + two requests (judgment and one re-judgment). T3: sized from the
    judge deadline of ``level`` (default: the level of the tick in progress, ``tick_level``), capped at Max."""
    lvl = tick_level() if level is _TICK_LEVEL else level
    return int(base_ttl + judge.deadline_s(jcfg, band_name, lvl) + 2 * float(rcfg.get("total_timeout_s", 300)) + 60)