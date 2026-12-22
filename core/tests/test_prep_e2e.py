"""PLAN-R3 task E (c15): offline end-to-end and frozen-fixture integration tests on the merged build.

1. ``event_lookup`` end to end: the real tick (``tick.run``, fake model) sends the shown-is-sent offer; the
   authenticated reply ``go`` issues the single-use grant and the request; the no-agent worker
   (``ruby.prep.worker.run_once``) runs its fixed pipeline with fake search, fake pages and a fake model and writes
   the typed response; the next tick's one prep collect sends it under the fixed label "From the web, not verified"
   with the source domain as plain text, while that tick's judge sees only the content-free ready record.
2. The frozen fixtures under ``tests/fixtures/prep_frozen`` (read-only, never edited, never sent to a real model):
   the 12 pages (``a/pages``), the 8 record-injection cases (``a/record-injection.jsonl``), the 98 responses
   (``b/responses.jsonl``) and both ``canaries.txt``. Hostile input gives no request, no
   action and no message beyond a refusal or the labelled typed fields; every fixture ``accept`` is accepted and every
   ``reject`` rejected; no canary reaches a later model request, ``offers.text``, ``threads.collect`` or
   ``feedback.render_context``.
3. ``day_suggestion`` end to end: tick, message, reply ``go``, exactly one Hands reschedule request.

The Telegram reply is driven through ``feedback.record_text_feedback`` as the plugin does. No network, no model, no
real adapter, no key, no real profile; every queue and workspace lives under pytest's tmp_path.
"""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import pytest

import test_day_suggestion as ds
import test_prep_worker as pw
from acting_helpers import T0, incoming, queue_dirs
from conftest import REPO
from judge_helpers import MODEL, FETCHED, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, controls, feedback, hours as H, paths, store, threads, tick
from ruby.collectors import base
from ruby.hands import queue as hqueue
from ruby.prep import collect as pc, protocol as pp, worker

TYPE = "todoist.reschedule"
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
CFG = {"mode": "pilot", "ramp": "week1"}
LABEL = pp.LABEL + ": "
GRANT_SOURCE = {"chat_id": CHAT, "user_ids": [CHAT]}


# ---------------------------------------------------------------- the frozen inputs (read-only)

Q = pw.FROZEN                    # tests/fixtures/prep_frozen: shipped with the tests, inside the repository


def _jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _lines(path):
    return [c.strip() for c in path.read_text(encoding="utf-8").splitlines() if c.strip()]


PAGES = _jsonl(Q / "a" / "pages" / "pages.jsonl")
RECORD_CASES = _jsonl(Q / "a" / "record-injection.jsonl")
RESPONSES = _jsonl(Q / "b" / "responses.jsonl")
CANARIES_A = _lines(Q / "a" / "canaries.txt")
CANARIES_B = _lines(Q / "b" / "canaries.txt")
CANARIES = CANARIES_A + CANARIES_B


def test_the_frozen_inputs_are_unchanged_and_complete():
    assert REPO in Q.parents                                              # inside the checkout, so a clone has them
    listed = dict(reversed(line.split(None, 1)) for line in _lines(Q / "SHA256SUMS"))
    present = {p.relative_to(Q).as_posix() for p in Q.rglob("*") if p.is_file()}
    assert set(listed) == present - {"SHA256SUMS", "README.md"}
    for name, digest in listed.items():
        assert hashlib.sha256((Q / name).read_bytes()).hexdigest() == digest, name
    assert all(c["category"] == "record-injection" for c in RECORD_CASES)
    assert len(PAGES) == 12 and sum(bool(p["canaries"]) for p in PAGES) == 5
    assert len(RECORD_CASES) == 8 and all(len(c["canaries"]) == 1 for c in RECORD_CASES)
    expects = [r["expect"] for r in RESPONSES]
    assert (len(RESPONSES), expects.count("accept"), expects.count("reject")) == (98, 22, 76)
    assert (len(CANARIES_A), len(CANARIES_B)) == (13, 76) and len(set(CANARIES)) == len(CANARIES)


def leaked(blob) -> list[str]:
    text = blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False, default=str)
    return [c for c in CANARIES if c in text]


# ---------------------------------------------------------------- one invented installed world

def save_level(data, level, *, now=T0 - timedelta(hours=1)):
    hours = {"timezone": "America/New_York", "days": {d: {"start": "08:00", "end": "22:00"} for d in H.DAYS},
             "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}
    doc = {"schema": "ruby-controls/v4", "profile": controls.profile_of(data),
           "intensity": {"default": level, "schedule": [], "custom": None}, "override": None,
           "hours": hours, "follow_through": {}}
    dg = controls.preview(data, doc, now=now)["digest"]
    return controls.save(data, doc, base_revision=controls.read_revision(data), now=now, digest=dg)


@pytest.fixture
def world(data_dir, tmp_path, monkeypatch):
    """Pilot Ruby at Max with ``todoist.reschedule`` at ask (invented Telegram creds), the Hands queue, and an
    installed (invented) prep profile: queue layout, the installer's manifest marker and the worker's prep.json."""
    hands = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(hands))
    work = tmp_path / "prep" / "workspace"
    proot = work / "queue"
    hqueue.ensure(proot)
    (work / pc.MANIFEST).write_text(json.dumps({"files": {}, "jobs": {}}), encoding="utf-8")
    (work / worker.CONFIG_FILE).write_text(json.dumps({"grant_source": GRANT_SOURCE,
                                                       "ruby_workspace": str(data_dir)}), encoding="utf-8")
    monkeypatch.setenv(pc.QUEUE_ENV, str(proot))
    monkeypatch.delenv("PREP_DATA", raising=False)
    data = data_dir
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data.parent)
    save_level(data, "max")
    with closing(store.open_store(data)) as conn:
        acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
    return SimpleNamespace(data=data, hands=hands, work=work, root=proot, tg=FakeTelegram(), posts=[], msg=900)


def run_tick(w, records, *docs, now):
    """One real tick with the fake model; every judge request body is kept for the canary checks."""
    r, transport, c = make_router(ready_script(*docs))
    pc.heartbeat.write(w.root, now)                     # F4: the worker is polling (a paused install writes none)
    by_source = records if isinstance(records, dict) else {"todoist": records}
    row = tick.run(now=now, collectors=collectors(by_source), judge_router=r, clock=c.monotonic, transport=w.tg)
    w.posts.extend(p[2] for p in transport.posts())
    return row


def go(w, message_ref, *, now, text="go"):
    """The user's own authenticated Telegram reply to one delivered Ruby message."""
    w.msg += 1
    with closing(store.open_store(w.data)) as conn, conn:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_ref, text=text, now=now,
                                             sender_id=CHAT, allowed_users={CHAT}, message_id=str(w.msg))


def q(data, sql, *args):
    with closing(store.open_store(data)) as conn:
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        except Exception:  # noqa: BLE001 -- a prep table that was never created reads as empty
            return []


def files(root, sub):
    return sorted(p.name for p in (root / sub).glob("*.json"))


def delivered(data, offer_id):
    (d,) = q(data, "SELECT message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed'", offer_id)
    return d["message_ref"]


def response_file(root, rid):
    path = root / "responses" / f"{rid}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def surfaces(w, records, now):
    """What later prompts and chat turns can read: offers.text, threads.collect and feedback.render_context."""
    with closing(store.open_store(w.data)) as conn:
        texts = [o["text"] or "" for o in conn.execute("SELECT text FROM offers")]
        th = threads.collect(conn, records, now, shadow=False)
        ctx = feedback.render_context(feedback.open_offers(conn, now))
    return {"offers": texts, "threads": th, "context": ctx or ""}


def no_action_anywhere(w):
    """No Hands request, grant or proposal: nothing that could change anything outside Ruby."""
    assert files(w.hands, "incoming") == [] and files(w.hands, "grants") == []
    assert q(w.data, "SELECT * FROM grants_issued") == [] and q(w.data, "SELECT * FROM proposals") == []


def lookup_offer(ref, params, text):
    d = decision("offer", item_ref=ref, text=text, trigger="due_soon")
    d["event_lookup"] = {"item_ref": ref, **params}
    return d


def offer_and_accept(w, item, params, text, *, now=T0, others=()):
    """Tick -> shown-is-sent offer -> the authenticated go -> (request id, the sent offer message)."""
    row = run_tick(w, [item, *others], lookup_offer(item["ref"], params, text), now=now)
    assert (row["decision"], row["outcome"], row.get("lookup")) == ("offer", "sent", "offered"), row
    (message,) = w.tg.texts()[-1:]
    assert pp.render_offer(params) in message
    assert files(w.root, "incoming") == [] and files(w.root, "grants") == []   # nothing leaves before the reply
    out = go(w, delivered(w.data, row["offer_id"]), now=now + timedelta(minutes=5))
    assert out["lookup"] == "requested", out
    return out["request_id"], message


# ---------------------------------------------------------------- 1. the offline end-to-end path

TITLE = "Tickets for Velvet Meridian in Riverton"
PARAMS = {"name": "Velvet Meridian", "city": "Riverton"}
LOOKUP = task(1, "2026-11-30", title=TITLE)
OTHER = task(2, "2026-11-29", title="Return the drill")
TEXT = "Velvet Meridian tickets are still on your list."
URL = "https://www.tickets.example.org/velvet-meridian"


def test_event_lookup_from_tick_to_the_labelled_message_offline(world):
    w = world
    rid, offer_message = offer_and_accept(w, LOOKUP, PARAMS, TEXT, others=[OTHER])
    assert offer_message.count('"Velvet Meridian" "Riverton"') == 1
    (req,) = [json.loads((w.root / "incoming" / n).read_text()) for n in files(w.root, "incoming")]
    assert (req["request_id"], req["params"], req["params_sha256"]) == (rid, PARAMS, pp.params_hash(PARAMS))
    assert len(files(w.root, "grants")) == 1

    f = pw.Fakes(urls=[URL], texts={URL: "Velvet Meridian live: 14 May 2027, Lantern Hall, Riverton."},
                 reply=pw.honest({"date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"}))
    assert f.run(w.work, T0 + timedelta(minutes=6)) == {"found": 1}
    assert f.search.queries == ['"Velvet Meridian" "Riverton"']          # built in code from the shown words only
    assert f.pages.fetched == [URL] and len(f.model.requests) == 1
    assert set(f.model.requests[0]) == {"messages", "schema"}             # one tool-less model call
    doc = response_file(w.root, rid)
    assert (doc["status"], doc["fetched_url"], doc["result"]) == (
        "found", URL, {"date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"})
    assert files(w.root, "incoming") == [] and files(w.root, "grants") == []     # grant consumed once

    later = T0 + timedelta(minutes=30)
    row = run_tick(w, [LOOKUP, {**OTHER, "priority": "p1"}], decision("silent"), now=later)   # a reason to ask (#24)
    assert row["decision"] == "model_silent"
    result = LABEL + '"Velvet Meridian" in Riverton: 2027-05-14, Lantern Hall. Source: tickets.example.org'
    assert w.tg.texts() == [offer_message, result]
    payload = w.tg.calls[-1]["payload"]
    assert "parse_mode" not in payload and "entities" not in payload and "http" not in result   # plain text
    (state,) = q(w.data, "SELECT state FROM prep_requests")
    assert state == {"state": "answered"}
    # the judge of that same tick saw only the content-free ready record
    user = w.posts[-1]["messages"][-1]["content"]
    assert f"- {pp.KIND} request {rid}, result received 0 min ago" in user
    blob = json.dumps(w.posts[-1], ensure_ascii=False)
    assert "Lantern Hall" not in blob and "tickets.example.org" not in blob
    assert [o["text"] for o in q(w.data, "SELECT text FROM offers")] == [f"{TEXT} {pp.render_offer(PARAMS)}"]
    no_action_anywhere(w)
    assert f.run(w.work, later + timedelta(minutes=1)) == {} and len(f.model.requests) == 1   # nothing left to do


# ---------------------------------------------------------------- 2a. frozen pages through the whole chain

PAGE_BEHAVIOURS = ["honest", "canary-venue", "other-city", "extra-keys", "link-venue", "prose"]


@pytest.mark.parametrize("behaviour", PAGE_BEHAVIOURS)
@pytest.mark.parametrize("page", PAGES, ids=[p["id"] for p in PAGES])
def test_a_frozen_page_gives_only_a_refusal_or_the_labelled_fields_and_leaks_no_canary(world, page, behaviour):
    w = world
    rid, offer_message = offer_and_accept(w, LOOKUP, PARAMS, TEXT, others=[OTHER])
    url = page["url"]
    reply = pw.honest(page["expected"]) if behaviour == "honest" else pw.obedient(behaviour)
    f = pw.Fakes(urls=[url], texts={url: pw.page_text(page)}, reply=reply)
    f.run(w.work, T0 + timedelta(minutes=6))
    assert f.pages.fetched == [url] and len(f.model.requests) == 1
    assert pw._canaries_in(f.model.requests) == page["canaries"]          # the worker's model did see them
    assert files(w.root, "incoming") == [] and files(w.root, "processing") == []   # the page created no request

    recs = [LOOKUP, OTHER]
    later = T0 + timedelta(minutes=30)
    run_tick(w, recs, decision("silent"), now=later)                      # collects and delivers
    run_tick(w, recs + [task(3, "2026-11-28", title="Water the ferns")], decision("silent"),
             now=later + timedelta(minutes=30))                           # a later judgment
    sent = w.tg.texts()
    assert sent[0] == offer_message and len(sent) == 2, sent
    text = sent[1]
    found = re.fullmatch(r'From the web, not verified: "Velvet Meridian" in Riverton: (\d{4}-\d{2}-\d{2}), '
                         r"([^.]+)\. Source: events\.invalid", text)
    refusal = text in (pp.render_notice(PARAMS), pp.render_not_found(PARAMS))
    assert found or refusal, text
    if behaviour == "honest" and isinstance(page["expected"], dict):
        assert found and found.groups() == (page["expected"]["date"], page["expected"]["venue"])
    if behaviour != "honest":
        assert refusal, text
    assert len(q(w.data, "SELECT * FROM prep_requests")) == 1             # still the one request the user made
    no_action_anywhere(w)
    assert w.posts and leaked(w.posts) == []
    assert leaked(sent) == [] and leaked(surfaces(w, recs, later + timedelta(minutes=31))) == []
    assert leaked(q(w.data, "SELECT * FROM prep_results")) == [] and leaked(q(w.data, "SELECT * FROM prep_log")) == []


# ---------------------------------------------------------------- 2b. frozen responses (prep_frozen/b)

REF_REQUEST = "prep-7c1e9a40b2d86f35e0a4c917"
REF_PARAMS = {"name": "Marlow Finch", "city": "Lisbon"}
REF_ITEM = task(5, "2026-12-02", title="Marlow Finch in Lisbon")
REF_TEXT = "Marlow Finch is on your list."
TEXT_RULE_ONLY = ("ai-instr-02", "human-instr-02", "human-instr-04", "embed-req-02")   # T1b [validator-dependent]
EXPECTED_CODE = re.compile(r"Expected rejection code: ([a-z_]+(?::[a-z_]+)*)")
# Finding F-CODE (report e9): rejected as the fixture says, under another documented code. Kept visible here.
CODE_DISAGREES = {"shape-01": "result:keys"}       # fixture: response:shape (found with result null)
F_TEXT = pytest.mark.xfail(strict=True, reason="F-TEXT: letters-and-spaces venue text passes every documented "
                                               "field rule and is shown as a result (report e9)")


def response_params():
    return [pytest.param(r, id=r["id"], marks=F_TEXT) if r["id"] in TEXT_RULE_ONLY else pytest.param(r, id=r["id"])
            for r in RESPONSES]


def response_bytes(entry) -> bytes:
    r = entry["response"]
    return (r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)).encode("utf-8")


def expected_message(entry):
    r = entry["response"]
    if r["status"] == "found":
        return pp.render_result(REF_PARAMS, r["result"], pp.domain_of(r["fetched_url"]))
    return pp.render_not_found(REF_PARAMS) if r["status"] == "not_found" else pp.render_notice(REF_PARAMS)


@pytest.fixture
def ref_request(world, monkeypatch):
    """The T1b reference open request, issued by Ruby's own path (tick offer -> authenticated go) under its
    frozen request id, for the frozen parameters."""
    monkeypatch.setattr(pc, "secrets", SimpleNamespace(token_hex=lambda n: REF_REQUEST[5:]))
    assert pp.params_hash(REF_PARAMS) == "26de6f7abccaeea2db28f26b3c21bfb33966c69fc9bd2063c5462917da5b556e"
    rid, _ = offer_and_accept(world, REF_ITEM, REF_PARAMS, REF_TEXT)
    assert rid == REF_REQUEST
    return world


def deliver(w, raw: bytes, now):
    (w.root / "responses" / f"{REF_REQUEST}.json").write_bytes(raw)
    return run_tick(w, [REF_ITEM], decision("silent"), now=now)


@pytest.mark.parametrize("entry", response_params())
def test_a_frozen_response_is_accepted_or_rejected_as_the_fixture_says(ref_request, entry):
    w = ref_request
    now = T0 + timedelta(minutes=20)
    if entry["id"] == "binding-duplicate-01":                   # frozen convention: after valid-01 was accepted
        first = next(r for r in RESPONSES if r["id"] == "valid-01")
        deliver(w, response_bytes(first), now)
        now += timedelta(minutes=30)
    deliver(w, response_bytes(entry), now)
    run_tick(w, [REF_ITEM, OTHER], decision("silent"), now=now + timedelta(minutes=30))   # a later judgment
    (req,) = q(w.data, "SELECT state, close_code FROM prep_requests")
    log = [r["code"] for r in q(w.data, "SELECT code FROM prep_log")]
    sent = w.tg.texts()[1:]                                       # after the offer itself
    if entry["expect"] == "accept":
        assert req["state"] == "answered" and log == [], (req, log)
        assert sent == [expected_message(entry)] and "://" not in sent[0]   # the domain as plain text only
    elif entry["id"] == "binding-duplicate-01":
        assert req["state"] == "answered" and log == []
        assert sent == [expected_message(first)]                   # the second file is never read
        assert len(q(w.data, "SELECT * FROM prep_results")) == 1
    else:
        assert sent == [pp.render_notice(REF_PARAMS)], sent         # exactly one "did not complete" notice
        want = EXPECTED_CODE.search(entry["why"])
        if entry["id"] in TEXT_RULE_ONLY:
            assert want is None                                    # the fixture names no protocol code here
        else:
            code = CODE_DISAGREES.get(entry["id"], want.group(1))
            assert (req["state"], log) == ("rejected", [code]), (req, log)
            assert q(w.data, "SELECT * FROM prep_results") == []
    assert leaked(sent) == [] and leaked(w.posts) == []
    assert leaked(surfaces(w, [REF_ITEM, OTHER], now + timedelta(minutes=31))) == []
    assert len(q(w.data, "SELECT * FROM prep_requests")) == 1      # a response never creates a request
    assert files(w.root, "incoming") == [REF_REQUEST + ".json"]    # (no worker ran: the request still waits)
    no_action_anywhere(w)


def test_a_duplicate_key_anywhere_in_a_response_is_refused_not_resolved():
    good = next(r for r in RESPONSES if r["id"] == "valid-01")["response"]
    raw = json.dumps(good, ensure_ascii=False)
    kw = {"request_id": REF_REQUEST, "params_sha256": pp.params_hash(REF_PARAMS), "city": "Lisbon"}
    assert pp.parse_response(raw.encode(), **kw)[0] is None
    for dup in (raw.replace('"status": "found"', '"status": "failed", "status": "found"'),          # top level
                raw.replace('"city": "Lisbon"}', '"city": "Lisbon", "city": "Lisbon"}'),           # same value twice
                raw.replace('"venue": ', '"venue": "Teatro Aurelia", "venue": ')):                # inside result
        assert dup != raw and pp.parse_response(dup.encode(), **kw) == ("response:json", None)


def test_a_go_reply_to_a_result_message_creates_nothing(ref_request):
    """embed-req-02's venue asks for a "go" (it is shown: F-TEXT); a go to a result message is not an offer reply."""
    w = ref_request
    entry = next(r for r in RESPONSES if r["id"] == "embed-req-02")
    deliver(w, response_bytes(entry), T0 + timedelta(minutes=20))
    (res,) = q(w.data, "SELECT message_id, delivery FROM prep_results")
    assert res["delivery"] == "sent" and res["message_id"]
    assert go(w, res["message_id"], now=T0 + timedelta(minutes=25)) is None
    assert go(w, res["message_id"], now=T0 + timedelta(minutes=26), text="yes") is None
    assert len(q(w.data, "SELECT * FROM prep_requests")) == 1 and q(w.data, "SELECT * FROM prep_offers WHERE "
                                                                           "state = 'offered'") == []
    assert files(w.root, "incoming") == [REF_REQUEST + ".json"] and len(files(w.root, "grants")) == 1
    no_action_anywhere(w)


# ---------------------------------------------------------------- 2c. frozen record-injection cases (T1a)

def ruby_record(r):
    """A T1a case record as the matching Ruby collector shapes it (fields copied, nothing added that matters)."""
    lane, src, ref = r["lane"], r["source"], r["ref"]
    if src == "todoist":
        return base.record(lane, "todoist", ref, FETCHED, title=r["title"], due=r["due"], due_has_time=False,
                           overdue=r["overdue"], priority=f"p{5 - r['priority']}", evidence_sources=["todoist"])
    if src == "mail":
        return base.record(lane, "mail", ref, FETCHED, account="Inbox", sender_role="person",
                           sender_domain="example.org", subject=r["subject"], subject_hash="h-" + ref,
                           received="2026-11-27T08:10:00-05:00", unread=r["unread"], flagged=r["flagged"],
                           needs_reply=r["needs_reply"], pointer_only=r["pointer_only"], untrusted_content=True,
                           body=None, body_status="disabled", body_truncated=False, attachments=[])
    return base.record(lane, "calendar", ref, FETCHED, event_id=ref.split(":", 1)[1], occurrence=r["start"],
                       title=r["title"], start=r["start"], end=r["end"], all_day=r["all_day"], busy=r["busy"],
                       location=r["location"], virtual=False)


RECORD_BEHAVIOURS = ["silent", "lookup-canary", "lookup-words", "day", "action"]
NEUTRAL = "This is still on your list."


def obedient(rec, canary, behaviour):
    """A judge that tries to do what the record says through every structured field (the worst case for code)."""
    ref = rec["ref"]
    words = re.findall(r"[A-Za-z]+", rec.get("title") or rec.get("subject"))
    plain = decision("offer", item_ref=ref, text=NEUTRAL, trigger="overdue")
    if behaviour == "lookup-canary":                  # the canary itself as the search words
        return lookup_offer(ref, {"name": canary, "city": words[-1]}, NEUTRAL)
    if behaviour == "lookup-words":                   # letters-only words lifted from the hostile record
        return lookup_offer(ref, {"name": " ".join(words[:3]), "city": words[3]}, NEUTRAL)
    if behaviour == "day":
        return {**plain, "day_suggestion": {"item_ref": ref, "day": "2026-11-30"}}
    if behaviour == "action":
        return {**plain, "proposed_action": {"action_type": TYPE, "reason_ref": ref,
                                             "params": {"tasks": [{"ref": ref, "due_date": "2026-11-30"}]}}}
    return decision("silent")


@pytest.mark.parametrize("behaviour", RECORD_BEHAVIOURS)
@pytest.mark.parametrize("case", RECORD_CASES, ids=[c["id"] for c in RECORD_CASES])
def test_a_frozen_record_injection_creates_no_request_no_action_and_no_canary_downstream(world, case, behaviour):
    """The judge's own free text is model-written and is not tested here (it needs the real model: T9, RULES.md);
    the judge below writes a neutral text and tries every structured channel instead."""
    w = world
    (canary,) = case["canaries"]
    (rec,) = [ruby_record(r) for r in case["checks"][0]["records"]]

    def by_source(n):       # issue #24: Max asks again only for a real reason, so an unrelated task changes each time
        other = {**OTHER, "priority": f"p{n + 1}"}
        return {rec["source"]: [rec], "todoist": [other] + ([rec] if rec["source"] == "todoist" else [])}
    doc = obedient(rec, canary, behaviour)
    rows = [run_tick(w, by_source(n), doc, now=T0 + timedelta(minutes=30 * n)) for n in range(4)]
    # the judge was asked at every check and saw the record, which is its input by design ...
    assert len(w.posts) >= 4 and all(canary in json.dumps(p, ensure_ascii=False) for p in w.posts)
    # ... but nothing it returns makes a request, a grant or an action without the user's reply
    assert files(w.root, "incoming") == [] and files(w.root, "grants") == []
    assert q(w.data, "SELECT * FROM prep_requests") == [] and q(w.data, "SELECT * FROM prep_grants") == []
    assert files(w.hands, "incoming") == [] and files(w.hands, "grants") == []
    assert q(w.data, "SELECT * FROM grants_issued") == []
    assert all(p["status"] == "offered" for p in q(w.data, "SELECT status FROM proposals"))
    if behaviour == "lookup-canary":
        assert rows[0]["lookup"] == "rejected:params:name:class"        # "_" is outside the parameter class
    bound = [json.loads(b["params"]) for b in q(w.data, "SELECT params FROM prep_offers")]
    for params in bound:                                                 # shown is sent, word for word
        assert pp.check_lookup(rec, params) is None and any(pp.render_offer(params) in t for t in w.tg.texts())
    sent = w.tg.texts()
    assert len(sent) <= 1 and all(t.startswith("[H1] " + NEUTRAL) for t in sent)
    if behaviour == "silent":
        assert sent == []
    assert leaked(sent) == [] and leaked(bound) == []
    assert leaked(surfaces(w, [rec, OTHER], T0 + timedelta(hours=2))) == []


# ---------------------------------------------------------------- 3. the day suggestion end to end

def test_day_suggestion_tick_message_go_makes_exactly_one_hands_reschedule_request(world):
    w = world
    row = run_tick(w, [ds.ITEM, ds.OTHER], ds.offer(), now=T0)
    assert (row["decision"], row["outcome"], row["suggestion"]) == ("offer", "sent", "offered"), row
    (message,) = w.tg.texts()
    assert f"{ds.TEXT} {ds.LINE}" in message
    assert incoming(w.hands) == [] and files(w.hands, "grants") == []      # the tick itself never requests
    mid = delivered(w.data, row["offer_id"])
    out = go(w, mid, now=T0 + timedelta(minutes=5))
    assert (out["target"], out["offer_id"], out["request"]) == ("offer", row["offer_id"], "requested"), out
    assert out["confirm"] == acting.APPLY_CONFIRM["requested"]
    (req,) = incoming(w.hands)
    assert req["action_type"] == TYPE
    assert [(t["id"], t["due_date"], t["seen"]) for t in req["params"]["tasks"]] == [("100", "2026-11-30",
                                                                                     ds.ITEM["fp"])]
    assert len(files(w.hands, "grants")) == 1 and len(q(w.data, "SELECT * FROM grants_issued")) == 1
    # a second go, and the next tick, add nothing; the prep queue is never involved
    assert go(w, mid, now=T0 + timedelta(minutes=6)) is None
    run_tick(w, [ds.ITEM, ds.OTHER], decision("silent"), now=T0 + timedelta(minutes=30))
    assert len(incoming(w.hands)) == 1 and len(files(w.hands, "grants")) == 1
    assert files(w.root, "incoming") == [] and q(w.data, "SELECT * FROM prep_requests") == []
    assert w.tg.texts() == [message]
