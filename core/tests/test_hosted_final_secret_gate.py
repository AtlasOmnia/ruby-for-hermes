"""Review 10 (lane fixsecret3): one categorical secret rule on every hosted Hermes request, plus graceful leave-out
before it and a scrub before the stored reply is cut.

1. Final gate: ``router._complete_hermes`` runs ``secrets.contains`` over every message of a request to a route treated
   as remote, whole and joined, exactly as it would be sent; a hit is ``refused:secret_detected`` before any wait,
   charge or host call. The only text it does not read is a shown record's opaque identifier value (the same
   top-level keys the "may leave" rule skips) that on its own looks like a key -- a recurring Google Calendar
   instance id. A reviewed local route is unchanged.
2. Before that gate the check-in (first request, stale re-judge, refocus) and the daily messages (brief, midday,
   wrap-up) rebuild the request: first without any earlier-message thread, then without the records / facts whose
   rendered text holds a recognised secret; counted in ``work_excluded``. If it still holds one, the router refuses.
3. ``commitments.record_reply`` / ``questions._answer`` scrub the whole reply before cutting it to the stored length.
4. A thread without the ``secret`` key is left out on a hosted route.

Synthetic only: the Hermes facade is ``test_model4.FakeLlm``; invented items, replies and keys; no sockets.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import collectors, decision, task
from send_helpers import FakeTelegram
from test_hosted_privacy_round2 import CELLO, INSTANCE
from test_hosted_thread_secrets import OTHER, OTHER_OFFER
from test_hosted_thread_secrets_uncut import _seed as seed_thread
from test_model4 import (CLOUD, GOOD, LOCAL, OFFER, SCHEMA, T0, TASK, FakeLlm, _offline, make, rows, run_tick,  # noqa: F401
                         setup)
from test_rhythm_hosted import Llm as RhythmLlm, _doc, _runs, _setup as rhythm_setup, _tick as rhythm_tick
from ruby import commitments, cooldown, judge, judge_tick, learned, questions, rhythm, router, secrets, store, threads
from ruby.collectors import base

SEED = "JBSWY3DPEHPK3PXP"                                    # invented 2FA seed (RFC 6238 example shape)
TOKEN = "ghp_" + "Zq8Lm2Vx7Rt4Nw6Ks9Pd3Hf5Jb1Gc0Ya2Ue4Wo"[:36]   # invented, GitHub-shaped
LONG = ("Not sure yet, I still have to find the old card and the letter from the branch, and I wrote the bank app "
        "setup down here so I do not lose it, ")
SEED_MSG = LONG + SEED + " is my 2FA seed for the library account"      # review 10 S1: label past character 160
TOKEN_MSG = LONG[:130].rstrip() + " " + TOKEN + " for the deploy"        # review 10 S2: token end past character 160
HOME = "4242"
LABEL_TEXT = "Did you write down the 2FA setup key the library app gave you?"   # review 10 C1
# a record whose secret is split across two fields: neither value is recognised alone, the rendered record is
SPLIT = {**task(5, "2026-11-23", title="Library app sign-in"), "code": SEED,
         "code_note": "my 2FA seed for the library app"}
TASK2 = task(4, "2026-11-23", title="Return the drill")
MON = (2026, 11, 23)
GOOD1 = "Library card renewal is due today."
GOOD2 = "The drill return is due today."
THREAD = '<thread ref=\\"todoist:1\\"'


def _sent(llm) -> str:
    return json.dumps([c["messages"] for c in llm.calls], ensure_ascii=False)


def _gate(data) -> list:
    return (rows(data, "SELECT gate_reason FROM ticks ORDER BY id DESC LIMIT 1")[0]["gate_reason"] or "").split(",")


def _clean(calls) -> None:
    """No request that left carries anything ``secrets.contains`` recognises: per message and joined."""
    for c in calls:
        msgs = c["messages"] if isinstance(c, dict) else c
        texts = [m["content"] for m in msgs]
        assert not [i for i, t in enumerate(texts) if secrets.contains(t)], texts
        assert not secrets.contains("\n".join(texts))


def _msgs(where, value):
    m = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "invented note"}]
    if where == "system":
        m[0]["content"] += f" Saved key {value}."
    elif where == "user":
        m[1]["content"] += f" the code is {value}"
    elif where == "assistant":
        m[1:1] = [{"role": "user", "content": "first"}, {"role": "assistant", "content": f"noted: {value}"}]
    elif where == "last":
        m.append({"role": "user", "content": f"and again {value}"})
    return m


# ---------------------------------------------------------------- 1. the final gate in the router

def test_premise_the_invented_values():
    assert secrets.contains(TOKEN) and secrets.contains(SEED_MSG) and secrets.contains(TOKEN_MSG)
    assert not secrets.contains(SEED) and not secrets.contains(LABEL_TEXT)
    assert not secrets.contains(SPLIT["code"]) and not secrets.contains(SPLIT["code_note"])
    assert judge_tick._may_leave(SPLIT)                       # each value alone passes the per-value rule
    assert secrets.contains(judge_tick.prompt.render_record(SPLIT, None, True))


@pytest.mark.parametrize("where", ["system", "user", "assistant", "last"])
def test_hosted_request_holding_a_secret_in_any_message_is_refused_before_anything(where, caplog):
    r, b, _ = make(CLOUD)
    with caplog.at_level(logging.DEBUG):
        res = r.complete(_msgs(where, TOKEN), SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert (res.outcome, res.error, res.data) == ("error", "refused:secret_detected", None)
    assert b.llm.calls == [] and b.ledger.usage(b.consent.key, b.day())["requests"] == 0
    assert TOKEN[4:16] not in json.dumps(res.record(), default=str) + caplog.text


def test_a_secret_split_across_two_messages_is_refused():
    msgs = [{"role": "system", "content": "Reply with JSON. Ask about the library: my 2FA seed is"},
            {"role": "user", "content": f"{SEED} on the card"}]
    assert not any(secrets.contains(m["content"]) for m in msgs)
    r, b, _ = make(CLOUD)
    res = r.complete(msgs, SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert res.error == "refused:secret_detected" and b.llm.calls == []


def test_a_clean_hosted_request_and_any_local_request_are_sent():
    r, b, _ = make(CLOUD)
    assert r.complete(_msgs("user", "on Monday"), SCHEMA, deadline_s=30, purpose="judge",
                      restricted=False).outcome == "ok"
    assert len(b.llm.calls) == 1
    r, b, _ = make(LOCAL)
    res = r.complete(_msgs("user", TOKEN), SCHEMA, deadline_s=30, purpose="judge", restricted=False)
    assert res.outcome == "ok" and TOKEN in json.dumps(b.llm.calls[0]["messages"])


def test_only_a_shown_records_identifier_that_looks_like_a_key_is_not_read():
    el = judge_tick.prompt.render_record(CELLO, None, True)
    msgs = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": el}]
    assert secrets.contains(el)
    ids = router.opaque_ids([CELLO, TASK])
    assert ids == frozenset({INSTANCE})
    r, b, _ = make(CLOUD)
    assert r.complete(msgs, SCHEMA, deadline_s=30, purpose="judge", restricted=False).error == \
        "refused:secret_detected"                               # strict without the shown records' ids
    assert r.complete(msgs, SCHEMA, deadline_s=30, purpose="judge", restricted=False, opaque_ids=ids).outcome == "ok"
    msgs[1]["content"] += f"\nthe code is {TOKEN}"
    assert r.complete(msgs, SCHEMA, deadline_s=30, purpose="judge", restricted=False,
                      opaque_ids=ids).error == "refused:secret_detected"
    # an identifier key is read only at the top of the record; a content key is always read
    assert router.opaque_ids([{**TASK, "notes": INSTANCE}, {"lane": "personal", "x": {"event_id": INSTANCE}}]) == \
        frozenset()


# ---------------------------------------------------------------- 2. check-in: graceful leave-out, then the gate

def _seed_c1(data):
    """Review 10 C1: Ruby's earlier text holds the label, the user's reply the bare seed; neither alone is recognised."""
    conn = store.open_store(data)
    try:
        for shadow in (0, 1):
            iso = store.iso(T0 - timedelta(days=2))
            oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                               "VALUES ('interrupt','personal','todoist:1',?,'resolved',?,?)",
                               (LABEL_TEXT, iso, iso)).lastrowid
            conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) "
                         "VALUES (?,?,?,?,?,?)", (f"c1-{shadow}", oid, "todoist:1",
                                                  json.dumps({"f": cooldown.diff_fields(TASK), "u": 0}), shadow, iso))
            conn.execute("INSERT INTO commitments(offer_id, item_ref, lane, shadow, state, reply, asked_at, "
                         "replied_at, closed_at, updated_at) VALUES (?,'todoist:1','personal',?,'done',?,?,?,?,?)",
                         (oid, shadow, SEED, iso, iso, iso, iso))
        conn.commit()
    finally:
        conn.close()


def test_C1_label_in_ruby_text_and_a_bare_seed_in_the_reply_leaves_the_thread_out(setup):
    data = setup(CLOUD)
    _seed_c1(data)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and SEED not in sent and THREAD not in sent and "Renew library card" in sent
    _clean(llm.calls)
    assert "work_excluded:1" in _gate(data)


@pytest.mark.parametrize("path", ["first", "refocus", "stale"])
def test_a_record_whose_fields_together_hold_a_secret_is_left_out_on_every_build(setup, monkeypatch, path):
    data = setup(CLOUD)
    tasks, llm = [TASK, SPLIT], FakeLlm(OFFER)
    if path == "refocus":
        seed_thread(data, "older", "renewed it at the front desk, all fine.", recent=True)
        tasks, llm = [TASK, OTHER, SPLIT], FakeLlm(OFFER, OTHER_OFFER)
    if path == "stale":
        real, n = judge.judge, {"calls": 0}

        def stale(*a, **kw):
            j = real(*a, **kw)
            n["calls"] += 1
            if n["calls"] == 1:
                j.result.wait_ms = 400_000
            return j
        monkeypatch.setattr(judge, "judge", stale)
    rec, _ = run_tick(CLOUD, {"todoist": tasks}, llm)
    assert len(llm.calls) == (1 if path == "first" else 2), (rec["decision"], rec["reason"], rec.get("gate_reason"))
    if path == "refocus":
        assert "refocus" in (rec["gate_reason"] or "") and rec["item_ref"] == "todoist:9"
    for call in llm.calls:
        one = json.dumps(call["messages"], ensure_ascii=False)
        assert SEED not in one and "todoist:5" not in one and "Renew library card" in one
    _clean(llm.calls)
    assert any(x.startswith("work_excluded:") for x in _gate(data))
    assert SEED not in json.dumps(rec, default=str)


def test_threads_are_left_out_first_and_records_stay(setup):
    """A thread that only together with the request reads as a secret: the rebuild without threads is enough."""
    data = setup(CLOUD)
    _seed_c1(data)
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK, TASK2]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and SEED not in sent and THREAD not in sent
    assert "Renew library card" in sent and "Return the drill" in sent        # no record had to go
    _clean(llm.calls)


def test_a_fact_whose_topic_and_text_together_hold_a_secret_is_left_out(setup):
    data = setup(CLOUD)
    conn = store.open_store(data)
    try:
        st, _ = learned.upsert_inferred(conn, fact=SEED, category="preference", topic="library 2FA seed",
                                        source="memory", evidence_ref="mem:9", lane="personal", now=T0, confidence=0.9)
        assert st == "inserted"
        conn.commit()
    finally:
        conn.close()
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert len(llm.calls) == 1 and SEED not in _sent(llm) and "Renew library card" in _sent(llm)
    _clean(llm.calls)
    assert "work_excluded:1" in _gate(data)


def _two_facts(data, at=T0):
    """Two learned facts, each clean alone; their profile lines side by side read as a labelled seed."""
    conn = store.open_store(data)
    try:
        for topic, fact in (("library", "my library 2FA seed is on the next line"), ("library app", SEED)):
            st, _ = learned.upsert_inferred(conn, fact=fact, category="preference", topic=topic, source="memory",
                                            evidence_ref="mem:8", lane="personal", now=at, confidence=0.9)
            assert st == "inserted"
        conn.commit()
    finally:
        conn.close()


def test_two_facts_that_only_read_as_a_secret_together_drop_the_learned_profile(setup):
    data = setup(CLOUD)
    _two_facts(data)
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and SEED not in sent and "Renew library card" in sent
    _clean(llm.calls)
    gate = _gate(data)
    assert "secret_rebuild:3" in gate and "work_excluded:2" in gate


def test_a_recurring_google_event_still_reaches_the_hosted_check_in_beside_a_left_out_record(setup):
    data = setup(CLOUD)
    llm = FakeLlm(decision("silent"))
    run_tick(CLOUD, {"calendar": [CELLO], "todoist": [TASK, SPLIT]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and "Cello lesson" in sent and SEED not in sent
    assert "work_excluded:1" in _gate(data)


def test_only_records_holding_a_secret_together_make_no_request(setup):
    data = setup(CLOUD)
    llm = FakeLlm(OFFER)
    rec, _ = run_tick(CLOUD, {"todoist": [SPLIT]}, llm)
    assert llm.calls == [] and (rec["decision"], rec["reason"]) == ("gated_silent", "all_work_excluded")


def test_what_the_leave_out_cannot_reach_is_refused_by_the_router(setup, monkeypatch, capsys, caplog):
    data = setup(CLOUD)
    monkeypatch.setattr(judge_tick, "_rendered_secret", lambda text, ids=(): False)   # e.g. split across records
    llm = FakeLlm(OFFER)
    with caplog.at_level(logging.DEBUG):
        rec, _ = run_tick(CLOUD, {"todoist": [TASK, SPLIT]}, llm)
    assert llm.calls == []
    assert (rec["decision"], rec["reason"]) == ("failed", "router:error:refused:secret_detected")
    out = capsys.readouterr()
    assert SEED not in json.dumps(rec, default=str) + out.out + out.err + caplog.text
    assert SEED not in json.dumps(rows(data, "SELECT * FROM ticks"), default=str)


def test_reviewed_local_route_still_sees_every_record_and_thread(setup):
    setup(LOCAL)
    llm = FakeLlm(OFFER)
    run_tick(LOCAL, {"todoist": [TASK, SPLIT]}, llm)
    assert len(llm.calls) == 1 and SEED in _sent(llm)


def test_a_thread_without_the_secret_key_is_left_out_on_a_hosted_route(setup, monkeypatch):
    """Review 10 P3-2: fail closed when ``threads.collect`` gives a thread no ``secret`` key."""
    data = setup(CLOUD)
    seed_thread(data, "older", "renewed it at the front desk, all fine.")
    real = threads.collect

    def stripped(*a, **k):
        out = real(*a, **k)
        for t in out.values():
            t.pop("secret", None)
        return out
    monkeypatch.setattr(threads, "collect", stripped)
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    assert len(llm.calls) == 1 and "front desk" not in sent and THREAD not in sent and "Renew library card" in sent
    assert "work_excluded:1" in _gate(data)


def test_control_a_thread_with_the_flag_false_is_still_shared(setup):
    data = setup(CLOUD)
    seed_thread(data, "older", "renewed it at the front desk, all fine.")
    llm = FakeLlm(OFFER)
    run_tick(CLOUD, {"todoist": [TASK]}, llm)
    assert THREAD in _sent(llm) and "front desk" in _sent(llm)


# ---------------------------------------------------------------- 2b. daily messages (brief, midday, wrap-up)

def test_hosted_brief_leaves_a_record_holding_a_split_secret_out_and_sends_the_rest(data_dir):
    rhythm_setup(data_dir)
    llm, tg = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)])), FakeTelegram()
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, SPLIT]}, llm, tg)
    assert len(llm.rhythm_calls) == 1 and SEED not in llm.sent() and "Renew library card" in llm.sent()
    _clean(llm.rhythm_calls)
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["consumed"]) == ("sent", 1)
    assert json.loads(row["dropped"])["work_excluded"] == 1 and SEED not in json.dumps(row, default=str)


def test_hosted_brief_records_how_far_the_rebuild_went(data_dir):
    rhythm_setup(data_dir)
    _two_facts(data_dir, et(*MON, 7, 0))
    llm, tg = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)])), FakeTelegram()
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK]}, llm, tg)
    assert len(llm.rhythm_calls) == 1 and SEED not in llm.sent()
    _clean(llm.rhythm_calls)
    dropped = json.loads(_runs(data_dir)[0]["dropped"])
    assert dropped["secret_rebuild"] == 3 and dropped["work_excluded"] == 2


def test_hosted_brief_with_only_such_a_record_is_a_quiet_slot(data_dir):
    rhythm_setup(data_dir)
    llm, tg = RhythmLlm(), FakeTelegram()
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [SPLIT]}, llm, tg)
    (row,) = _runs(data_dir)
    assert llm.rhythm_calls == [] and (row["outcome"], row["silent_reason"]) == ("silent", "all_work_excluded")


def test_hosted_midday_leaves_a_new_record_holding_a_split_secret_out(data_dir):
    rhythm_setup(data_dir)
    llm = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)]), _doc("midday", [("todoist:4", GOOD2)]))
    tg = FakeTelegram()
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK]}, llm, tg)
    rhythm_tick(CLOUD, et(*MON, 11, 30), {"todoist": [TASK, TASK2, SPLIT]}, llm, tg)
    assert len(llm.rhythm_calls) == 2
    midday = json.dumps(llm.rhythm_calls[1])
    assert "Return the drill" in midday and SEED not in midday
    _clean(llm.rhythm_calls)
    assert json.loads(_runs(data_dir)[1]["dropped"])["work_excluded"] == 1


def test_hosted_wrap_leaves_a_fact_holding_a_split_secret_out(data_dir):
    rhythm_setup(data_dir)
    conn = store.open_store(data_dir)
    try:
        learned.upsert_inferred(conn, fact=SEED, category="preference", topic="library 2FA seed", source="memory",
                                evidence_ref="mem:9", lane="personal", now=et(*MON, 7, 0), confidence=0.9)
        conn.commit()
    finally:
        conn.close()
    llm = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)]), _doc("wrap", [("todoist:1", "Library card renewed.")]))
    tg = FakeTelegram()
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, TASK2]}, llm, tg)
    rhythm_tick(CLOUD, et(*MON, 14, 30), {"todoist": [TASK2]}, llm, tg)
    assert len(llm.rhythm_calls) == 2 and SEED not in llm.sent()
    _clean(llm.rhythm_calls)
    runs = _runs(data_dir)
    assert [(r["slot"], r["outcome"]) for r in runs] == [("brief", "sent"), ("wrap", "sent")]
    assert json.loads(runs[1]["dropped"])["work_excluded"] == 1


def test_hosted_brief_the_leave_out_cannot_clean_is_refused_by_the_router(data_dir, monkeypatch):
    rhythm_setup(data_dir)
    monkeypatch.setattr(judge_tick, "_rendered_secret", lambda text, ids=(): False)
    llm, tg, seen = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)])), FakeTelegram(), []
    rhythm_tick(CLOUD, et(*MON, 8, 0), {"todoist": [TASK, SPLIT]}, llm, tg, seen)
    assert seen == [(False, "refused:secret_detected")] and llm.rhythm_calls == [] and tg.calls == []
    row = _runs(data_dir)[0]
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "router:error:refused:secret_detected", 0)


def test_reviewed_local_brief_still_sees_the_record(data_dir):
    rhythm_setup(data_dir, LOCAL)
    llm, tg = RhythmLlm(_doc("brief", [("todoist:1", GOOD1)])), FakeTelegram()
    rhythm_tick(LOCAL, et(*MON, 8, 0), {"todoist": [TASK, SPLIT]}, llm, tg)
    assert len(llm.rhythm_calls) == 1 and SEED in llm.sent()


# ---------------------------------------------------------------- 3. the stored reply is scrubbed before it is cut

def _ask_and_reply(data, message, kind="asked"):
    conn = store.open_store(data)
    try:
        at = T0 - timedelta(days=2)
        iso = store.iso(at)
        oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                           "VALUES ('interrupt','personal','todoist:1',?,'resolved',?,?)",
                           ("Library card: when do you think you'll get to it?", iso, iso)).lastrowid
        conn.execute("INSERT INTO offer_topics(tick_id, offer_id, topic, state, shadow, created_at) VALUES (?,?,?,?,?,?)",
                     (f"ask-{oid}", oid, "todoist:1", json.dumps({"f": cooldown.diff_fields(TASK), "u": 0}), 1, iso))
        commitments.record_asked(conn, offer_id=oid, item_ref="todoist:1", lane="personal", shadow=True, now=at)
        conn.execute("INSERT INTO deliveries(offer_id, transport, status, message_ref, attempted_at, chat_id) "
                     "VALUES (?,?,?,?,?,?)", (oid, "telegram", "confirmed", "m1", iso, HOME))
        out = questions.record_reply(conn, home_chat_id=HOME, chat_id=HOME, chat_type="private", from_bot=False,
                                     reply_to_message_id="m1", text=message, now=at + timedelta(minutes=5))
        conn.commit()
        row = conn.execute("SELECT state, reply, candidate_id FROM commitments ORDER BY id DESC LIMIT 1").fetchone()
        cand = conn.execute("SELECT text FROM candidates WHERE id = ?", (row["candidate_id"],)).fetchone() \
            if row["candidate_id"] else None
        return out, dict(row), (cand["text"] if cand else None)
    finally:
        conn.close()


@pytest.mark.parametrize("message,piece", [(SEED_MSG, SEED), (TOKEN_MSG, TOKEN[4:20])])
def test_a_long_reply_is_scrubbed_before_it_is_cut_for_storage(data_dir, message, piece):
    out, row, _ = _ask_and_reply(data_dir, message)
    assert out["state"] == row["state"] == "unparsed"                     # the meaning is classified as before
    assert row["reply"] and piece not in row["reply"] and len(row["reply"]) <= commitments.REPLY_MAX
    assert row["reply"].startswith("Not sure yet, I still have to find the old card")
    assert not secrets.contains(row["reply"])


def test_a_timed_reply_keeps_its_time_and_its_candidate_holds_no_part_of_the_secret(data_dir):
    msg = "tomorrow at 5pm, " + LONG[:110] + TOKEN + " is the deploy key"
    out, row, cand = _ask_and_reply(data_dir, msg)
    assert out["state"] == row["state"] == "open" and cand
    for text in (row["reply"], cand):
        assert TOKEN[4:20] not in text and TOKEN[:12] not in text


def test_a_question_answer_is_scrubbed_before_it_is_cut(data_dir, monkeypatch):
    """Review 10 P3-3: today ``_clear_answer`` only takes short answers; the cut must still never come first."""
    monkeypatch.setattr(questions, "_clear_answer", lambda q, r: True)
    reply = "I prefer " + "and " * 32 + TOKEN + " is it"                   # the token runs across character 160
    assert not secrets.contains(reply[:questions.ANSWER_MAX_CHARS]) and TOKEN[:12] in reply[:questions.ANSWER_MAX_CHARS]
    conn = store.open_store(data_dir)
    try:
        at = T0 - timedelta(hours=1)
        iso = store.iso(at)
        oid = conn.execute("INSERT INTO offers(tag, lane, item_ref, text, state, created_at, updated_at) "
                           "VALUES ('question','personal','todoist:1','Do you still use the library app?',"
                           "'confirmed',?,?)", (iso, iso)).lastrowid
        conn.execute("INSERT INTO questions(offer_id, qkey, item_ref, lane, state, shadow, asked_at, expires_at, "
                     "updated_at, category) VALUES (?,?,'todoist:1','personal','asked',1,?,?,?,'preference')",
                     (oid, "q-1", iso, store.iso(at + timedelta(days=2)), iso))
        row = conn.execute("SELECT * FROM questions WHERE offer_id = ?", (oid,)).fetchone()
        got = questions._answer(conn, row, "reply", reply, at + timedelta(minutes=5))
        assert got and got["fact_id"]
        fact = conn.execute("SELECT fact FROM learned_facts WHERE id = ?", (got["fact_id"],)).fetchone()["fact"]
    finally:
        conn.close()
    assert TOKEN[:12] not in fact and TOKEN[4:16] not in fact


def test_S3_local_route_still_shows_the_reply_without_the_secret(setup):
    data = setup(LOCAL)
    _ask_and_reply(data, SEED_MSG)
    llm = FakeLlm(OFFER)
    run_tick(LOCAL, {"todoist": [TASK]}, llm)
    sent = _sent(llm)
    assert "Not sure yet, I still have to find the old card" in sent and SEED not in sent


def test_a_collected_value_that_must_be_cut_is_scrubbed_first():
    long = "Pick up the parcel " + "and the letter " * 9 + TOKEN + " for the deploy"
    assert len(long) > 180 and not secrets.contains(long[:179]) and TOKEN[:12] in long[:179]
    cut = base.clip(long, 180)
    assert TOKEN[:12] not in cut and cut.startswith("Pick up the parcel") and not secrets.contains(cut)
    short = f"door code {TOKEN}"
    assert base.clip(short, 180) == short                      # uncut: unchanged, so the item is still left out


def test_a_learned_fact_is_checked_whole_before_it_is_capped(data_dir):
    fact = "The cabin router " + "and the shed " * 16 + TOKEN + " is its key"
    assert not secrets.contains(learned.cap_fact(fact)) and TOKEN[:12] in learned.cap_fact(fact)
    conn = store.open_store(data_dir)
    try:
        st, fid = learned.upsert_inferred(conn, fact=fact, category="preference", topic="cabin", source="memory",
                                          evidence_ref="mem:7", lane="personal", now=T0, confidence=0.9)
    finally:
        conn.close()
    assert (st, fid) == ("suppressed_secret", 0)


def test_threads_secret_reads_a_non_text_value_as_it_is_shown():
    class Odd:
        def __str__(self):
            return f"saved {TOKEN}"
    assert threads._secret(Odd()) is True
    assert threads._secret(12345, None, "") is False
