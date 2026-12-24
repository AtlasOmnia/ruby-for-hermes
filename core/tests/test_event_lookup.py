"""PLAN-R3 T6b: the ``event_lookup`` suggestion (shown-is-sent lookup offer) on top of the prep core (``ruby.prep``).

The tick tests drive the real tick entry point (``tick.run``) with real Controls v4 files, a fake clock, a fake router
transport (the fake model) and a fake Telegram; the reply tests drive ``feedback.record_text_feedback`` like the
Telegram plugin does. Every queue, profile, record and text here is invented and lives under pytest's tmp_path.
No network, no model, no worker, no real profile.
"""
from __future__ import annotations

import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from acting_helpers import T0, queue_dirs
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, controls, feedback, hours as H, paths, prompt, store, threads, tick
from ruby.hands import queue as hqueue
from ruby.prep import collect as pc, protocol as pp

TYPE = "todoist.reschedule"
MANIFEST = "prep-manifest.json"      # prepctl.paths(home)["manifest"]: the prep installer's marker
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
TITLE = "Tickets for The Lantern Choir in Riverton"
PARAMS = {"name": "The Lantern Choir", "city": "Riverton"}
TEXT = "The Lantern Choir tickets are still on your list."
SENTENCE = ('Look up event dates on the web? Exactly these words go to a search service: "The Lantern Choir" '
            '"Riverton". Reply "go" to this message to send them.')
VARIANT_LINE = "Ruby judgment prompt judge-v8+day_suggestion+event_lookup\n"
CANARY = "ZQXCANARY"
REF = "todoist:1"


def item(title=TITLE, lane="personal", **extra):
    return {**task(1, "2026-11-30", lane=lane, title=title), **extra}


OTHER = task(2, "2026-11-29", title="Return the drill")


# ---------------------------------------------------------------- set-up (invented profile, queues, controls)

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
    """Pilot Ruby at Max with todoist.reschedule at ask, invented Telegram creds, a Hands queue and an installed
    (invented) prep profile: its queue layout and the installer's manifest marker beside it."""
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(queue_dirs(tmp_path / "hands" / "workspace" / "queue")))
    proot = tmp_path / "prep" / "workspace" / "queue"
    hqueue.ensure(proot)
    (proot.parent / MANIFEST).write_text(json.dumps({"files": {}, "jobs": {}}), encoding="utf-8")
    monkeypatch.setenv(pc.QUEUE_ENV, str(proot))
    data = data_dir
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data.parent)
    save_level(data, "max")
    with closing(store.open_store(data)) as conn:
        acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
    return data, proot


def offer(text=TEXT, ref=REF, lane="personal", **lookup):
    d = decision("offer", item_ref=ref, text=text, trigger="due_soon", lane=lane)
    if lookup.get("drop") is not True:
        d["event_lookup"] = {"item_ref": lookup.get("lookup_ref", ref), **{**PARAMS, **lookup.get("params", {})}}
    return d


def run(records, *docs, now=T0, tg=None):
    r, transport, c = make_router(ready_script(*docs))
    pc.heartbeat.write(pc.queue_root(None), now)        # F4: the worker is polling (a paused install writes none)
    tg = tg if tg is not None else FakeTelegram()
    row = tick.run(now=now, collectors=collectors({"todoist": records}), judge_router=r, clock=c.monotonic,
                   transport=tg)
    return row, tg, transport


def body(transport, n=-1) -> dict:
    return transport.posts()[n][2]


def system(transport, n=-1) -> str:
    return body(transport, n)["messages"][0]["content"]


def user(transport, n=-1) -> str:
    return body(transport, n)["messages"][-1]["content"]


def q(data, sql, *args):
    with closing(store.open_store(data)) as conn:
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        except Exception:  # noqa: BLE001 -- a prep table that was never created reads as empty
            return []


def files(root, sub):
    return sorted(p.name for p in (root / sub).glob("*.json"))


def go(data, message_ref, *, now=T0 + timedelta(minutes=5), text="go", sender=CHAT, message_id="960",
       allowed=(CHAT,)):
    with closing(store.open_store(data)) as conn:
        return feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private",
                                             from_bot=False, reply_to_message_id=message_ref, text=text, now=now,
                                             sender_id=sender, allowed_users=set(allowed), message_id=message_id)


def delivered(data, offer_id):
    (d,) = q(data, "SELECT message_ref FROM deliveries WHERE offer_id = ? AND status = 'confirmed'", offer_id)
    return d["message_ref"]


def sent_lookup(world):
    """One tick that sends a valid lookup offer -> (data, root, tick row, message ref)."""
    data, root = world
    row, tg, transport = run([item(), OTHER], offer())
    assert (row["decision"], row["outcome"], row.get("lookup")) == ("offer", "sent", "offered"), row
    return data, root, row, delivered(data, row["offer_id"])


def found(rid, *, sha=None, venue="Harbor Hall", url="https://www.tickets.example.org/lantern"):
    return {"protocol": pp.PROTOCOL, "request_id": rid, "kind": pp.KIND, "params_sha256": sha or pp.params_hash(PARAMS),
            "status": "found", "result": {"date": "2026-12-12", "venue": venue, "city": "Riverton"},
            "fetched_url": url, "code": None}


def respond(root, rid, doc):
    (root / "responses" / f"{rid}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- schema field and routing (RC14)

def test_the_event_lookup_field_exists_only_in_the_event_lookup_variant():
    field = prompt.schema_for("event_lookup")["properties"]["event_lookup"]
    assert field["type"] == ["object", "null"] and field["additionalProperties"] is False
    assert set(field["required"]) == set(field["properties"]) == {"item_ref", "name", "city"}
    assert "day_suggestion" in prompt.schema_for("event_lookup")["properties"]
    for variant in ("base", "template", "day_suggestion"):
        assert "event_lookup" not in prompt.schema_for(variant)["properties"]
    assert prompt.EVENT_LOOKUP_TEXT_MAX == pp.MODEL_TEXT_RESERVE
    assert prompt.rules_version(None, "max", day_suggestion=True, event_lookup=True) != prompt.rules_version(
        None, "max", day_suggestion=True)


def test_the_installed_marker_is_the_prep_installers_manifest(tmp_path, monkeypatch):
    import prepctl
    monkeypatch.delenv(pc.QUEUE_ENV, raising=False)
    home = tmp_path / "home"
    data = home / "profiles" / "ruby" / "workspace"
    assert pc.MANIFEST == MANIFEST
    assert pc.marker(data) == prepctl.paths(home)["manifest"]
    assert pc.queue_root(data).parent == prepctl.paths(home)["workspace"]


def test_the_lookup_variant_is_used_only_when_the_prep_profile_is_installed(world):
    data, root = world
    _, _, t = run([item(), OTHER], decision("silent"))
    assert system(t).startswith(VARIANT_LINE)
    assert "event_lookup" in body(t)["response_format"]["json_schema"]["schema"]["properties"]
    marker = root.parent / MANIFEST
    doubts = [lambda: marker.unlink(),                                            # not installed
              lambda: marker.write_text("{not json", encoding="utf-8"),           # unreadable marker
              lambda: (marker.write_text("{}"), (root / "grants" / "used").rmdir()),   # no queue layout
              ]
    for n, doubt in enumerate(doubts, 1):
        doubt()
        # issue #24: Max asks again only for a real reason, so the other task changes
        _, _, t = run([item(), {**OTHER, "priority": f"p{n}"}], decision("silent"), now=T0 + timedelta(hours=n))
        assert system(t).startswith("Ruby judgment prompt judge-v8+day_suggestion\n"), n
        assert "event_lookup" not in json.dumps(body(t)["response_format"]), n


@pytest.mark.parametrize("level,action_level,line", [("balanced", "ask", "judge-v8"), ("max", "practice", "judge-v8")])
def test_no_lookup_below_active_or_without_day_suggestions(world, level, action_level, line):
    data, _ = world
    save_level(data, level, now=T0 - timedelta(minutes=30))
    with closing(store.open_store(data)) as conn:
        acting.set_level(conn, TYPE, action_level, by="j", now=T0 - timedelta(minutes=20), override=True)
    _, _, t = run([item(), OTHER], decision("silent"))
    assert system(t).startswith(f"Ruby judgment prompt {line}\n")
    assert "event_lookup" not in json.dumps(body(t)["response_format"])


# ---------------------------------------------------------------- shown is sent

def test_a_valid_lookup_offer_shows_the_parameters_word_for_word_and_issues_nothing(world):
    data, root = world
    row, tg, transport = run([item(), OTHER], offer())
    assert system(transport).startswith(VARIANT_LINE)
    assert (row["decision"], row["outcome"], row["lookup"]) == ("offer", "sent", "offered")
    (o,) = q(data, "SELECT id, text FROM offers")
    assert o["text"] == f"{TEXT} {SENTENCE}" and len(o["text"]) <= prompt.MAX_TEXT
    (message,) = tg.texts()
    assert SENTENCE in message and o["text"] in message
    (b,) = q(data, "SELECT offer_id, params, params_sha256, state FROM prep_offers")
    assert (b["offer_id"], json.loads(b["params"]), b["params_sha256"], b["state"]) == (
        o["id"], PARAMS, pp.params_hash(PARAMS), "offered")
    # nothing leaves Ruby before the user's reply: no grant, no request, no proposal
    assert q(data, "SELECT * FROM prep_requests") == [] and q(data, "SELECT * FROM prep_grants") == []
    assert files(root, "incoming") == [] and files(root, "grants") == []
    assert q(data, "SELECT id FROM proposals") == []


def test_the_request_parameters_equal_the_shown_parameters_byte_for_byte(world):
    data, root, row, mid = sent_lookup(world)
    out = go(data, mid)
    assert out["lookup"] == "requested" and out["confirm"]
    (message,) = [t for t in [r["text"] for r in q(data, "SELECT text FROM offers")]]
    shown = re.search(r'search service: "([^"]+)" "([^"]+)"\. ', message).groups()
    (name,) = files(root, "incoming")
    doc = json.loads((root / "incoming" / name).read_text(encoding="utf-8"))
    assert (doc["params"]["name"], doc["params"]["city"]) == shown
    assert doc["params"]["name"].encode("utf-8") == shown[0].encode("utf-8")
    assert doc["params"]["city"].encode("utf-8") == shown[1].encode("utf-8")
    assert doc["params_sha256"] == pp.params_hash(dict(zip(("name", "city"), shown)))


@pytest.mark.parametrize("params,code", [
    ({"name": "tickets.example.com"}, "params:name:url"),
    ({"name": "The Lantern Choir " + "x" * 40}, "params:name:length"),
    ({"name": "The Lantern Choir!"}, "params:name:class"),
    ({"city": "Riverton/North"}, "params:city:class"),
    ({"name": "The Velvet Choir"}, "origin:name"),
    ({"city": "Lakeside"}, "origin:city"),
])
def test_bad_parameters_are_refused_and_the_plain_offer_stays(world, params, code):
    data, root = world
    row, tg, _ = run([item(), OTHER], offer(params=params))
    assert row["lookup"] == f"rejected:{code}"
    assert (row["decision"], row["outcome"]) == ("offer", "sent")
    assert [r["text"] for r in q(data, "SELECT text FROM offers")] == [TEXT]
    assert not any("search service" in t for t in tg.texts())
    assert q(data, "SELECT * FROM prep_offers") == [] and files(root, "incoming") == []


def test_an_extra_key_is_refused(world):
    data, root = world
    d = offer()
    d["event_lookup"]["url"] = "https://tickets.example.org"
    row, tg, _ = run([item(), OTHER], d)
    assert (row["decision"], row["reason"]) == ("failed", "invalid:schema")     # the schema has no such key
    assert tg.calls == [] and q(data, "SELECT * FROM prep_offers") == []
    extra = {"item_ref": REF, **PARAMS, "url": "https://tickets.example.org"}
    assert pc.check_suggestion(extra, item=item(), item_ref=REF, data=data, text=TEXT) == ("schema", None)
    assert pc.check_suggestion({**PARAMS, "item_ref": REF}, item=item(), item_ref="todoist:2", data=data,
                               text=TEXT) == ("item_mismatch", None)


@pytest.mark.parametrize("rec,lane,code", [
    (item(lane="work"), "work", "lane:work"),
    (item(local_only=True), "personal", "lane:local_only"),
    (item(pointer_only=True), "personal", "lane:local_only"),
    (item(category="health"), "personal", "health:category"),
    (item(title=TITLE + " after therapy"), "personal", "health:term"),
    (item(notes="bring the prescription"), "personal", "health:term"),
])
def test_work_local_only_pointer_only_and_health_origins_are_refused(world, rec, lane, code):
    data, root = world
    row, tg, _ = run([rec, OTHER], offer(lane=lane))
    if rec.get("lane") == "work" or (rec.get("local_only") and not rec.get("pointer_only")):
        # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition on Telegram): never shown, so never looked up
        assert row.get("lookup") in (None, f"rejected:{code}")
    else:
        assert row["lookup"] == f"rejected:{code}"
    assert not any("search service" in t for t in tg.texts())
    assert not any("search service" in (r["text"] or "") for r in q(data, "SELECT text FROM offers"))
    assert q(data, "SELECT * FROM prep_offers") == [] and files(root, "incoming") == []


def test_a_lookup_never_rides_with_a_proposed_action(world):
    data, root = world
    d = offer()
    d["proposed_action"] = {"action_type": TYPE, "params": {"tasks": [{"ref": REF, "due_date": "2026-11-30"}]},
                            "reason_ref": REF}
    row, tg, _ = run([item(), OTHER], d)
    assert row["lookup"] == "rejected:with_action"
    assert q(data, "SELECT * FROM prep_offers") == []


def test_an_overlong_model_text_drops_the_lookup_not_the_offer(world):
    data, _ = world
    longest = ("The Lantern Choir tickets are still on your list. " * 5)[:prompt.MAX_TEXT - 1].rstrip() + "."
    row, tg, _ = run([item(), OTHER], offer(text=longest))
    assert row["lookup"] == "rejected:overlength" and row["outcome"] == "sent"
    assert [r["text"] for r in q(data, "SELECT text FROM offers")] == [longest]
    assert q(data, "SELECT * FROM prep_offers") == []


def test_the_city_may_be_the_one_user_set_prep_city(world):
    data, root = world
    rec = item(title="Tickets for The Lantern Choir")
    row, _, _ = run([rec, OTHER], offer())
    assert row["lookup"] == "rejected:origin:city"
    (data / "prep_lookup.json").write_text(json.dumps({"schema": "ruby-prep-lookup/v1", "city": "Riverton"}))
    with closing(store.open_store(data)) as conn, conn:
        conn.execute("DELETE FROM offer_topics")
    row, tg, t = run([rec, {**OTHER, "priority": "p1"}], offer(), now=T0 + timedelta(minutes=60))   # F9: an hour apart (was 30 minutes)
    assert "lookup city set by the user: Riverton" in user(t)
    assert row["lookup"] == "offered" and SENTENCE in tg.texts()[0]
    out = go(data, delivered(data, row["offer_id"]), now=T0 + timedelta(minutes=65))
    assert out["lookup"] == "requested" and len(files(root, "incoming")) == 1


# ---------------------------------------------------------------- the grant comes only from the authenticated reply

def test_an_authenticated_go_reply_creates_the_grant_and_the_request_once(world):
    data, root, row, mid = sent_lookup(world)
    out = go(data, mid)
    assert (out["target"], out["offer_id"], out["lookup"]) == ("offer", row["offer_id"], "requested")
    (r,) = q(data, "SELECT request_id, params_sha256, state FROM prep_requests")
    (g,) = q(data, "SELECT request_id, params_sha256, chat_id, message_id, user_id FROM prep_grants")
    assert (r["state"], r["request_id"], out["request_id"]) == ("open", g["request_id"], g["request_id"])
    assert r["params_sha256"] == g["params_sha256"] == pp.params_hash(PARAMS)
    assert (g["chat_id"], g["message_id"], g["user_id"]) == (CHAT, "960", CHAT)   # the reply's own provenance
    assert len(files(root, "grants")) == 1 and files(root, "incoming") == [f"{r['request_id']}.json"]
    (b,) = q(data, "SELECT state, request_id FROM prep_offers")
    assert (b["state"], b["request_id"]) == ("accepted", r["request_id"])
    assert go(data, mid, now=T0 + timedelta(minutes=6), message_id="961") is None    # single use
    assert len(q(data, "SELECT * FROM prep_requests")) == 1 and len(files(root, "incoming")) == 1


@pytest.mark.parametrize("kw", [{"sender": "999"}, {"message_id": None}, {"allowed": ("*",)},
                                {"text": "ok"}, {"now": T0 + timedelta(hours=25)}])
def test_no_grant_without_the_authenticated_reply(world, kw):
    data, root, _, mid = sent_lookup(world)
    out = go(data, mid, **kw)
    assert not (isinstance(out, dict) and out.get("lookup") == "requested")
    assert q(data, "SELECT * FROM prep_grants") == [] and q(data, "SELECT * FROM prep_requests") == []
    assert files(root, "grants") == [] and files(root, "incoming") == []
    assert q(data, "SELECT state FROM prep_offers") == [{"state": "offered"}]


def test_a_go_to_another_message_issues_nothing(world):
    data, root, _, mid = sent_lookup(world)
    assert go(data, str(int(mid) + 50)) is None
    assert q(data, "SELECT * FROM prep_requests") == [] and files(root, "grants") == []


def test_parameters_changed_after_they_were_shown_are_refused(world):
    data, root, _, mid = sent_lookup(world)
    with closing(store.open_store(data)) as conn, conn:
        conn.execute("UPDATE prep_offers SET params = ?",
                     (json.dumps({"name": "Lantern Choir", "city": "Riverton"}),))   # still in the title
    out = go(data, mid)
    assert (out["lookup"], out["code"]) == ("refused", "params_changed")
    assert q(data, "SELECT * FROM prep_requests") == [] and files(root, "grants") == []
    assert q(data, "SELECT state FROM prep_offers") == [{"state": "offered"}]


# ---------------------------------------------------------------- after the request: collection, expiry, canary

def test_an_unanswered_request_expires_with_exactly_one_notice_and_no_offers_row(world):
    data, root, _, mid = sent_lookup(world)
    go(data, mid)
    n_offers = len(q(data, "SELECT id FROM offers"))
    tg = FakeTelegram()
    with closing(store.open_store(data)) as conn:
        for minutes in (90, 130, 200):
            pc.collect(conn, data, {"mode": "pilot", "ramp": "week1"}, T0 + timedelta(minutes=minutes), transport=tg)
    assert tg.texts() == ['From the web, not verified: the lookup for "The Lantern Choir" in Riverton did not complete.']
    assert len(q(data, "SELECT id FROM offers")) == n_offers


@pytest.mark.parametrize("mutate,code", [
    (lambda d: d.update(params_sha256="0" * 64), "response:hash"),
    (lambda d: d["result"].update(venue="See tickets.example.org"), "result:venue:link"),
    (lambda d: d["result"].update(venue="Call 555 123 4567"), "result:venue:digits"),
    (lambda d: d["result"].update(venue="V" * 61), "result:venue:length"),
])
def test_bad_responses_to_a_suggested_request_are_rejected(world, mutate, code):
    data, root, _, mid = sent_lookup(world)
    rid = go(data, mid)["request_id"]
    doc = found(rid)
    mutate(doc)
    respond(root, rid, doc)
    tg = FakeTelegram()
    with closing(store.open_store(data)) as conn:
        pc.collect(conn, data, {"mode": "pilot", "ramp": "week1"}, T0 + timedelta(minutes=10), transport=tg)
        respond(root, rid, found(rid))                                   # a second response is never read
        pc.collect(conn, data, {"mode": "pilot", "ramp": "week1"}, T0 + timedelta(minutes=20), transport=tg)
    assert q(data, "SELECT code FROM prep_log") == [{"code": code}]
    assert q(data, "SELECT * FROM prep_results") == []
    assert tg.texts() == ['From the web, not verified: the lookup for "The Lantern Choir" in Riverton did not complete.']


def test_the_judge_sees_only_the_content_free_ready_record_and_no_canary(world):
    data, root, row, mid = sent_lookup(world)
    rid = go(data, mid)["request_id"]
    respond(root, rid, found(rid, venue=f"Harbor Hall {CANARY}"))
    tg = FakeTelegram()
    later = T0 + timedelta(minutes=30)
    recs = [item(), OTHER, task(3, "2026-11-28", title="Water the ferns")]
    row2, tg, t = run(recs, decision("silent"), now=later, tg=tg)
    # the tick's one prep collect delivered the labelled result (the user's own message) ...
    assert any(m.startswith('From the web, not verified: "The Lantern Choir" in Riverton: 2026-12-12, Harbor Hall '
                            + CANARY) for m in tg.texts())
    # ... and the judge of that same tick saw only kind, age and request id
    posts = [json.dumps(p[2], ensure_ascii=False) for p in t.posts()]
    assert posts and all(CANARY not in p and "Harbor" not in p and "tickets.example.org" not in p for p in posts)
    assert f"- {pp.KIND} request {rid}, result received 0 min ago" in user(t)
    row3, _, t3 = run(recs + [task(4, "2026-11-28", title="Sweep the porch")], decision("silent"),
                      now=later + timedelta(minutes=60))
    assert f"- {pp.KIND} request {rid}, result received 60 min ago" in user(t3)
    assert all(CANARY not in json.dumps(p[2], ensure_ascii=False) for p in t3.posts())
    now = later + timedelta(minutes=65)
    with closing(store.open_store(data)) as conn:
        assert all(CANARY not in (o["text"] or "") for o in conn.execute("SELECT text FROM offers"))
        th = threads.collect(conn, recs, now, shadow=False)
        ctx = feedback.render_context(feedback.open_offers(conn, now))
    assert CANARY not in json.dumps(th, ensure_ascii=False, default=str) and CANARY not in (ctx or "")
