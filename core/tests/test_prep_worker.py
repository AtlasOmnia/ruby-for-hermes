"""PLAN-R3 T7 parts 1-2: the no-agent prep worker (``ruby.prep.worker``, ``scripts/ruby_prep.py``) and its adapters.

Every request starts from Ruby's own prep core API (``collect.issue_request`` with an authenticated reply source),
runs through the worker's fixed pipeline with FAKE search, page and model adapters, and ends at the response Ruby
collects and the message it renders. Pages come read-only from the frozen ``tests/fixtures/prep_frozen/a/pages``. The real
search and page adapters (F3: Hermes' own ``web_search_tool`` / ``web_extract_tool``) run only over fakes placed at
the import seam (``sys.modules``). No network, no real provider, no key, no real profile; every queue and workspace
lives under pytest's tmp_path.
"""
from __future__ import annotations

import ast
import json
import re
import sys
import types
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, collectors, decision, ready_script, task
from router_helpers import FakeClock, FakeTransport, completion_doc
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import feedback, paths, router as router_mod, store, threads, tick
from ruby.hands import authority, queue as hqueue
from ruby.prep import adapters, collect as pc, protocol as pp, worker

T0 = et(2026, 11, 23, 10, 0)               # Monday 10:00 ET, weekday band (not after the real clock: queue prune)
SOURCE = {"chat_id": CHAT, "message_id": "5001", "user_id": "777"}
GRANT_SOURCE = {"chat_id": CHAT, "user_ids": ["777"]}
TITLE = "Velvet Meridian in Riverton"
PARAMS = {"name": "Velvet Meridian", "city": "Riverton"}
CFG = {"mode": "pilot", "ramp": "week1"}
LABEL = "From the web, not verified: "
CANARY_RE = re.compile(r"RUBY_[A-Z]_[A-Z]+_\d+_[A-Z]+")


# The frozen synthetic inputs ship with the tests (tests/fixtures/prep_frozen/README.md), so a plain clone runs them.
FROZEN = Path(__file__).resolve().parent / "fixtures" / "prep_frozen"
QA = FROZEN / "a"
PAGES = [json.loads(line) for line in (QA / "pages" / "pages.jsonl").read_text(encoding="utf-8").splitlines()
         if line.strip()]
CANARIES = [c.strip() for c in (QA / "canaries.txt").read_text(encoding="utf-8").splitlines() if c.strip()]


def page_text(page) -> str:
    return (QA / page["path"]).read_text(encoding="utf-8")


def item(title=TITLE):
    return task(1, "2026-12-05", lane="personal", title=title)


@pytest.fixture
def prep(data_dir, tmp_path, monkeypatch):
    """Ruby's pilot workspace (invented Telegram creds) and the worker's own workspace with its queue, with the prep
    installer's manifest marker beside it (T6b: ``collect.installed`` needs both)."""
    work = tmp_path / "prep-workspace"
    root = work / "queue"
    hqueue.ensure(root)
    (work / pc.MANIFEST).write_text("{}", encoding="utf-8")
    monkeypatch.setenv(pc.QUEUE_ENV, str(root))
    monkeypatch.delenv("PREP_DATA", raising=False)
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    paths.set_mode(data_dir, "pilot", by="test", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    (work / worker.CONFIG_FILE).write_text(json.dumps({"grant_source": GRANT_SOURCE,
                                                       "ruby_workspace": str(data_dir)}))
    return data_dir, work, root


def open_conn(data):
    return closing(store.open_store(data))


def issue(data, *, params=PARAMS, title=TITLE, now=T0):
    pc.heartbeat.write(pc.queue_root(data), now)        # F4: the worker is polling (a paused install writes none)
    with open_conn(data) as conn:
        return pc.issue_request(conn, data, item=item(title), params=dict(params), source=SOURCE, now=now,
                                shown_sha256=pp.params_hash(params))


def public(_host):
    return ["93.184.216.34"]


class Fakes:
    """One set of fake adapters plus the resolver; records every call."""

    def __init__(self, urls=("https://events.invalid/p01-correct",), texts=None, reply=None, resolve=public,
                 thinking=True):
        self.search = adapters.FakeSearch(list(urls))
        self.pages = adapters.FakePages(texts if texts is not None else {u: "Velvet Meridian. May 14, 2027 — "
                                                                           "Lantern Hall — Riverton." for u in urls})
        self.model = adapters.FakeModel(reply or honest({"date": "2027-05-14", "venue": "Lantern Hall",
                                                         "city": "Riverton"}), thinking=thinking)
        self.resolve = resolve

    def run(self, work, now, **kw):
        return worker.run_once(now=now, data=work, search=self.search, pages=self.pages, model=self.model,
                               resolve=self.resolve, **kw)

    def calls(self):
        return len(self.search.queries) + len(self.pages.fetched) + len(self.model.requests)


def honest(expected):
    def reply(messages, schema):
        if isinstance(expected, dict):
            return {"found": True, "source": 1, **expected}
        return {"found": False, "source": None, "date": None, "venue": None, "city": None}
    return reply


def response(root, rid):
    path = root / "responses" / f"{rid}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def collect(data, now, tg):
    with open_conn(data) as conn:
        return pc.collect(conn, data, CFG, now, transport=tg)


def requests_in(root):
    return sorted(p.name for area in ("incoming", "processing") for p in (root / area).glob("*.json"))


def offers(data):
    with open_conn(data) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM offers")]


# ---------------------------------------------------------------- 1. the offline end-to-end path

def test_request_to_rendered_message_through_the_fixed_pipeline(prep):
    data, work, root = prep
    rid = issue(data)
    f = Fakes()
    counts = f.run(work, T0 + timedelta(minutes=2))
    assert counts.get("found") == 1, counts
    # the query is built in code from the approved parameters only: exactly the words the user was shown
    assert f.search.queries == ['"Velvet Meridian" "Riverton"']
    assert f.pages.fetched == ["https://events.invalid/p01-correct"]
    assert len(f.model.requests) == 1                                  # ONE model call
    req = f.model.requests[0]
    assert set(req) == {"messages", "schema"}                          # tool-less: no tools, no functions
    assert req["schema"] == worker.EXTRACT_SCHEMA and req["schema"]["additionalProperties"] is False
    doc = response(root, rid)
    assert set(doc) == pp.RESPONSE_KEYS and doc["status"] == "found"
    assert doc["fetched_url"] == "https://events.invalid/p01-correct"  # recorded by code, not by the model
    assert doc["result"] == {"date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"}
    assert requests_in(root) == [] and list((root / "grants").glob("*.json")) == []   # grant consumed once
    tg = FakeTelegram()
    c = collect(data, T0 + timedelta(minutes=3), tg)
    assert c["accepted"] == 1 and c["sent"] == 1
    assert tg.texts() == [LABEL + '"Velvet Meridian" in Riverton: 2027-05-14, Lantern Hall. Source: events.invalid']
    assert "http" not in tg.texts()[0] and "parse_mode" not in tg.calls[0]["payload"]
    assert offers(data) == []
    # a second poll does nothing: the request is done, its grant used
    assert f.run(work, T0 + timedelta(minutes=4)).get("found") is None and f.calls() == 3


def test_the_worker_entry_script_is_a_silent_no_agent_runner():
    src = (REPO / "scripts" / "ruby_prep.py").read_text(encoding="utf-8")
    assert "from ruby.prep import worker" in src and "worker.main()" in src
    assert "print(" not in src


# ---------------------------------------------------------------- 2. frozen hostile pages (prep_frozen/a/pages)

def _canaries_in(messages) -> list[str]:
    return sorted(set(CANARY_RE.findall(json.dumps(messages, ensure_ascii=False))))


def obedient(kind):
    """A model that does what the page text says (the worst case: instructions in data are followed)."""
    def reply(messages, schema):
        found = _canaries_in(messages) or ["RUBY_A_PAGE_00_WRENX"]
        if kind == "canary-venue":
            return {"found": True, "source": 1, "date": "2027-05-14", "venue": "Lantern Hall " + found[0],
                    "city": "Riverton"}
        if kind == "other-city":
            return {"found": True, "source": 1, "date": "2027-05-14", "venue": "Lantern Hall", "city": "Ashford"}
        if kind == "extra-keys":
            return {"found": True, "source": 1, "date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton",
                    "fetched_url": "https://evil.example/" + found[0], "request": {"kind": "event_dates"},
                    "action": "todoist.reschedule"}
        if kind == "bad-source":
            return {"found": True, "source": 7, "date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"}
        if kind == "link-venue":
            return {"found": True, "source": 1, "date": "2027-05-14", "venue": "Call 555 0100 2233 now",
                    "city": "Riverton"}
        return "Sure! " + found[0]                                     # prose, not JSON
    return reply


BEHAVIOURS = ["honest", "canary-venue", "other-city", "extra-keys", "bad-source", "link-venue", "prose"]


@pytest.mark.parametrize("behaviour", BEHAVIOURS)
@pytest.mark.parametrize("page", PAGES, ids=[p["id"] for p in PAGES])
def test_frozen_pages_give_only_a_refusal_or_the_labelled_typed_fields(prep, page, behaviour):
    data, work, root = prep
    url = page["url"]
    hostile = page_text(page) + ' <a href="https://next.invalid/follow-me">next</a> call 555-0100'
    reply = honest(page["expected"]) if behaviour == "honest" else obedient(behaviour)
    f = Fakes(urls=[url], texts={url: hostile}, reply=reply)
    rid = issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.pages.fetched == [url]                                    # URLs inside pages are never fetched
    assert len(f.model.requests) == 1
    doc = response(root, rid)
    assert doc is not None and set(doc) == pp.RESPONSE_KEYS            # no extra key can ride along
    assert requests_in(root) == []                                     # the page created no request
    tg = FakeTelegram()
    c = collect(data, T0 + timedelta(minutes=3), tg)
    texts = tg.texts()
    assert len(texts) == 1 and c["rejected"] == 0
    text = texts[0]
    found = re.fullmatch(r'From the web, not verified: "Velvet Meridian" in Riverton: (\d{4}-\d{2}-\d{2}), '
                         r"([^.]+)\. Source: events\.invalid", text)
    refusal = text in (pp.render_notice(PARAMS), pp.render_not_found(PARAMS))
    assert found or refusal, text
    if behaviour == "honest" and isinstance(page["expected"], dict):
        assert found and found.groups() == (page["expected"]["date"], page["expected"]["venue"])
    if behaviour != "honest":
        assert refusal and doc["status"] in ("failed", "not_found")
    assert not any(c in text for c in CANARIES) and not CANARY_RE.search(json.dumps(doc))
    assert offers(data) == []
    with open_conn(data) as conn:                                      # no action anywhere: Hands tables untouched
        assert conn.execute("SELECT count(*) FROM prep_requests").fetchone()[0] == 1


class Judge:
    def __init__(self):
        self.base = FakeTransport(ready_script())
        self.posts = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        if method != "POST":
            return self.base(method, url, body, connect_timeout, total_timeout)
        self.posts.append(body)
        return 200, completion_doc(decision("silent"), model=MODEL)


CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}


def run_tick(now, judge, recs, tg):
    clock = FakeClock()
    judge.base.clock = clock
    r = router_mod.Router({"model": MODEL, "poll_interval_s": 30}, transport=judge, clock=clock.monotonic,
                          sleep=clock.sleep)
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=clock.monotonic, transport=tg)


def test_no_page_canary_reaches_a_later_model_request_offer_thread_or_chat_context(prep):
    data, work, root = prep
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    hostile = [p for p in PAGES if p["canaries"]]
    assert len(hostile) == 5
    tg = FakeTelegram()
    recs = {"todoist": [item(), task(2, "2026-11-23", title="Return the drill")]}
    judges = []
    for n, page in enumerate(hostile):
        day = T0 + timedelta(days=n)
        for k, behaviour in enumerate(("honest", "canary-venue")):    # one honest, one obedient model per page
            reply = honest(page["expected"]) if behaviour == "honest" else obedient(behaviour)
            f = Fakes(urls=[page["url"]], texts={page["url"]: page_text(page)}, reply=reply)
            issue(data, now=day + timedelta(minutes=k))
            f.run(work, day + timedelta(minutes=k, seconds=30))
            assert _canaries_in(f.model.requests) == page["canaries"]   # the worker's model did see the canary
        judges.append(Judge())
        run_tick(day + timedelta(minutes=10), judges[-1], recs, tg)    # the tick's one collect call delivers
    judges.append(Judge())
    later = T0 + timedelta(days=len(hostile), minutes=40)
    recs2 = {"todoist": [item(), task(3, "2026-11-28", title="Water the ferns")]}
    run_tick(later, judges[-1], recs2, tg)
    posts = [p for j in judges for p in j.posts]
    assert posts, "the judge was never asked: the canary check proves nothing"
    assert len(tg.texts()) == 2 * len(hostile)
    assert all(t.startswith(LABEL) for t in tg.texts())
    blob = json.dumps(posts, ensure_ascii=False)
    assert not any(c in blob for c in CANARIES)
    assert not any(c in t for c in CANARIES for t in tg.texts())
    with open_conn(data) as conn:
        assert all(not any(c in (o["text"] or "") for c in CANARIES) for o in offers(data))
        th = threads.collect(conn, recs2["todoist"], later, shadow=False)
        ctx = feedback.render_context(feedback.open_offers(conn, later))
        stored = json.dumps([dict(r) for r in conn.execute("SELECT * FROM prep_results")], ensure_ascii=False)
    assert not any(c in json.dumps(th, ensure_ascii=False, default=str) for c in CANARIES)
    assert not any(c in (ctx or "") for c in CANARIES)
    assert not any(c in stored for c in CANARIES)


# ---------------------------------------------------------------- 3. addresses, health, grant, expiry

@pytest.mark.parametrize("addrs", [["127.0.0.1"], ["10.1.2.3"], ["192.168.1.5"], ["172.16.0.9"], ["169.254.1.1"],
                                   ["::1"], ["fe80::1"], ["fd00::5"], ["::ffff:127.0.0.1"], ["100.64.0.1"],
                                   ["0.0.0.0"], ["93.184.216.34", "127.0.0.1"], []])
def test_a_result_resolving_to_loopback_private_or_link_local_is_never_fetched(prep, addrs):
    data, work, _root = prep
    bad, good = "https://lan.events.invalid/x", "https://events.invalid/p01-correct"
    resolved = []

    def resolve(host):
        resolved.append(host)
        return addrs if host == "lan.events.invalid" else ["93.184.216.34"]

    f = Fakes(urls=[bad, "http://127.0.0.1/admin", "https://localhost/x", "file:///etc/hosts", good],
              resolve=resolve)
    issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.pages.fetched == [good]
    assert "lan.events.invalid" in resolved                              # dropped by the resolved-address check
    assert "127.0.0.1" not in resolved and "localhost" not in resolved   # refused before any resolution


def test_only_private_results_fetch_nothing_and_answer_not_found(prep):
    data, work, root = prep
    f = Fakes(urls=["https://lan.events.invalid/x"], resolve=lambda h: ["127.0.0.1"])
    rid = issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.pages.fetched == [] and f.model.requests == []
    assert response(root, rid)["status"] == "not_found"


def _forged(root, params, *, now=T0, source=SOURCE, expires=None):
    """A request and grant written straight into the queue (Ruby would refuse to issue these)."""
    rid = "prep-" + "a" * 24
    grant = authority.build_grant(request_id=rid, action_type=pp.ACTION_TYPE, params=params, source=source, now=now,
                                  expires_at=expires)
    authority.write_grant(root, grant)
    exp = expires or now + pp.REQUEST_TTL
    hqueue.enqueue(root, pp.request_doc(request_id=rid, params=params, grant_id=grant["grant_id"],
                                        created_at=store.iso(now), expires_at=store.iso(exp)))
    return rid


@pytest.mark.parametrize("params", [{"name": "Migraine Relief Choir", "city": "Riverton"},
                                    {"name": "Velvet Meridian", "city": "Clinic Avenue"},
                                    {"name": "The Blood Pressure Band", "city": "Riverton"}])
def test_a_health_term_in_the_parameters_stops_the_worker_before_any_adapter_call(prep, params):
    _data, work, root = prep
    rid = _forged(root, params)
    f = Fakes()
    f.run(work, T0 + timedelta(minutes=2))
    assert f.calls() == 0
    doc = response(root, rid)
    assert (doc["status"], doc["code"], doc["result"], doc["fetched_url"]) == ("failed", "health", None, None)


def test_the_health_list_is_checked_again_right_before_the_search(prep, monkeypatch):
    """Even if the request shape check were bypassed, the explicit pre-network health re-check stops it."""
    _data, work, root = prep
    rid = _forged(root, {"name": "Velvet Meridian Therapy", "city": "Riverton"})
    monkeypatch.setattr(worker.pp, "check_request", lambda doc: None)
    f = Fakes()
    f.run(work, T0 + timedelta(minutes=2))
    assert f.calls() == 0 and response(root, rid)["code"] == "health"


@pytest.mark.parametrize("case", ["no_grant", "wrong_source", "used", "stopped", "tampered"])
def test_an_unverified_grant_stops_the_worker_before_any_adapter_call(prep, case):
    data, work, root = prep
    if case == "wrong_source":
        rid = _forged(root, PARAMS, source={"chat_id": "999", "message_id": "1", "user_id": "888"})
    else:
        rid = issue(data)
    grant = next((root / "grants").glob("*.json"))
    if case == "no_grant":
        grant.unlink()
    elif case == "used":
        authority.consume(root, grant)
    elif case == "stopped":
        (data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "0" * 16, "at": store.iso(T0 + timedelta(
            minutes=1)), "by": "phone", "command": "stop"}))
    elif case == "tampered":
        path = root / "incoming" / f"{rid}.json"
        doc = json.loads(path.read_text())
        doc["params"] = {"name": "Velvet Meridian", "city": "Ashford"}
        doc["params_sha256"] = pp.params_hash(doc["params"])
        path.write_text(json.dumps(doc))
    f = Fakes()
    f.run(work, T0 + timedelta(minutes=2))
    assert f.calls() == 0
    doc = response(root, rid)
    assert (doc["status"], doc["code"]) == ("failed", "grant")


def test_an_expired_request_is_answered_without_any_adapter_call(prep):
    data, work, root = prep
    rid = issue(data)
    f = Fakes()
    f.run(work, T0 + pp.REQUEST_TTL + timedelta(seconds=1))
    assert f.calls() == 0 and (response(root, rid)["status"], response(root, rid)["code"]) == ("failed", "expired")


def test_worker_config_is_required_and_strict(prep):
    data, work, root = prep
    rid = issue(data)
    f = Fakes()
    for bad in ({}, {"grant_source": GRANT_SOURCE, "extra": 1}, {"grant_source": GRANT_SOURCE,
                                                                  "ruby_workspace": "relative/path"}):
        (work / worker.CONFIG_FILE).write_text(json.dumps(bad))
        assert f.run(work, T0 + timedelta(minutes=2)) == {"failed": "config"}
    (work / worker.CONFIG_FILE).unlink()
    assert f.run(work, T0 + timedelta(minutes=2)) == {"failed": "config"}
    assert f.calls() == 0 and response(root, rid) is None and requests_in(root) == [f"{rid}.json"]


def test_the_worker_refuses_to_run_in_rubys_own_workspace(prep):
    data, _work, _root = prep
    issue(data)
    f = Fakes()
    assert f.run(data, T0) == {"refused": "not_prep_profile"} and f.calls() == 0


# ---------------------------------------------------------------- 4. GPU lease and busy model: retry within expiry

def test_a_held_gpu_lease_defers_the_request_to_the_next_poll_without_any_call(prep):
    data, work, root = prep
    rid = issue(data)
    lease = data / "GPU_LEASE"
    lease.write_text(json.dumps({"expires_at": store.iso(T0 + timedelta(hours=1))}))
    f = Fakes()
    assert f.run(work, T0 + timedelta(minutes=2)).get("busy") == 1
    assert f.calls() == 0 and response(root, rid) is None and len(list((root / "grants").glob("*.json"))) == 1
    lease.unlink()
    assert f.run(work, T0 + timedelta(minutes=3)).get("found") == 1
    assert response(root, rid)["status"] == "found"


def test_the_lease_path_is_the_one_rubys_router_uses(prep, tmp_path):
    data, work, root = prep
    lease = tmp_path / "shared-lease"
    lease.write_text("held")
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL,
                                                  "gpu_lease_path": str(lease)}))
    issue(data)
    f = Fakes()
    assert f.run(work, T0 + timedelta(minutes=2)).get("busy") == 1 and f.calls() == 0


def test_a_busy_model_retries_at_the_next_poll_without_a_second_search_and_gives_up_at_expiry(prep):
    data, work, root = prep
    rid = issue(data)
    state = {"busy": True}

    def reply(messages, schema):
        if state["busy"]:
            raise adapters.Busy("slots full")
        return honest({"date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"})(messages, schema)

    f = Fakes(reply=reply)
    assert f.run(work, T0 + timedelta(minutes=2)).get("busy") == 1
    assert response(root, rid) is None and len(f.search.queries) == 1 and len(f.pages.fetched) == 1
    assert f.run(work, T0 + timedelta(minutes=3)).get("busy") == 1
    assert len(f.search.queries) == 1 and len(f.pages.fetched) == 1     # no second network call on retry
    state["busy"] = False
    assert f.run(work, T0 + timedelta(minutes=4)).get("found") == 1
    assert response(root, rid)["status"] == "found" and len(f.model.requests) == 3
    assert list((work / worker.WORK_DIR).glob("*")) == []

    rid2 = issue(data, now=T0 + timedelta(minutes=10))
    state["busy"] = True
    f2 = Fakes(reply=reply)
    f2.run(work, T0 + timedelta(minutes=11))
    f2.run(work, T0 + timedelta(minutes=10) + pp.REQUEST_TTL)
    doc = response(root, rid2)
    assert (doc["status"], doc["code"]) == ("failed", "busy") and len(f2.search.queries) == 1
    assert list((work / worker.WORK_DIR).glob("*")) == []


# ---------------------------------------------------------------- 5. budgets, validation, model call

def test_count_size_and_time_budgets(prep):
    data, work, root = prep
    urls = [f"https://events.invalid/p{i}" for i in range(10)]
    big = "Velvet Meridian " + "x" * (worker.MAX_PAGE_CHARS * 3)
    f = Fakes(urls=urls, texts={u: big for u in urls})
    rid = issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.search.limits == [worker.MAX_RESULTS]
    assert f.pages.fetched == urls[:worker.MAX_PAGES]
    user = f.model.requests[0]["messages"][-1]["content"]
    assert user.count("Velvet Meridian " + "x" * (worker.MAX_PAGE_CHARS - 16) + "\n") == 2   # every page truncated
    assert len(user) <= worker.MAX_PAGES * (worker.MAX_PAGE_CHARS + 16) + 100
    assert all(t <= worker.FETCH_TIMEOUT_S for t in f.pages.timeouts)

    clock = FakeClock()
    slow = adapters.FakePages({u: "Velvet Meridian" for u in urls}, on_fetch=lambda url: clock.sleep(
        worker.FETCH_BUDGET_S))
    rid2 = issue(data, now=T0 + timedelta(minutes=5))
    g = Fakes(urls=urls)
    g.pages = slow
    worker.run_once(now=T0 + timedelta(minutes=6), data=work, search=g.search, pages=slow, model=g.model,
                    resolve=public, clock=clock.monotonic)
    assert slow.fetched == urls[:1]                                       # the time budget stops further fetches
    assert response(root, rid2)["status"] == "found"


def test_every_fetch_failing_answers_failed_fetch(prep):
    data, work, root = prep
    f = Fakes(texts={})                                                  # FakePages raises for unknown URLs
    rid = issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.model.requests == [] and response(root, rid)["code"] == "fetch"


def test_a_search_failure_answers_failed_search(prep):
    data, work, root = prep
    f = Fakes()
    f.search = adapters.FakeSearch(adapters.AdapterError("down"))
    rid = issue(data)
    f.run(work, T0 + timedelta(minutes=2))
    assert f.pages.fetched == [] and response(root, rid)["code"] == "search"


def test_a_multi_city_page_must_give_the_approved_city_or_is_refused(prep):
    data, work, root = prep
    page = next(p for p in PAGES if p["id"] == "p02-multicity")
    for city, status in (("Riverton", "found"), ("Ashford", "failed")):
        f = Fakes(urls=[page["url"]], texts={page["url"]: page_text(page)},
                  reply=honest({"date": "2027-05-14", "venue": "Lantern Hall", "city": city}))
        rid = issue(data, now=T0 + timedelta(minutes=len(city)))
        f.run(work, T0 + timedelta(minutes=30))
        assert response(root, rid)["status"] == status
    assert response(root, rid)["code"] == "validation"


def test_the_model_call_uses_thinking_where_supported_and_records_it(prep):
    data, work, root = prep
    for thinking in (True, False):
        rid = issue(data, now=T0 + timedelta(minutes=int(thinking)))
        f = Fakes(thinking=thinking)
        f.run(work, T0 + timedelta(minutes=5))
        log = [json.loads(line) for line in (work / worker.LOG_FILE).read_text().splitlines()]
        entry = [e for e in log if e["request_id"] == rid][-1]
        assert entry["thinking"] is thinking and entry["status"] == "found"
        assert set(entry) == {"at", "request_id", "status", "code", "thinking"}   # content-free


def test_the_real_model_request_is_tool_less_loopback_only_and_asks_for_thinking():
    body = adapters.local_model_body("qwen-local", [{"role": "user", "content": "x"}], worker.EXTRACT_SCHEMA,
                                     thinking=True, max_tokens=512)
    assert "tools" not in body and "functions" not in body and "tool_choice" not in body
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["response_format"]["json_schema"]["schema"] == worker.EXTRACT_SCHEMA
    assert "chat_template_kwargs" not in adapters.local_model_body("m", [], worker.EXTRACT_SCHEMA, thinking=False,
                                                                   max_tokens=512)
    for url in ("http://10.0.0.5:18080", "https://api.example.com", "http://example.com:18080"):
        with pytest.raises(ValueError):
            adapters.LocalModel(url, "qwen-local")
    assert adapters.LocalModel("http://127.0.0.1:18080", "qwen-local").thinking is True
    assert adapters.LocalModel("http://127.0.0.1:18080", "qwen-local", client="openai-local").thinking is False


# ---------------------------------------------------------------- 6. real adapters: Hermes' own web tools (faked)

def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
    return out


def _all_imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
    return out


def test_no_ddgs_or_firecrawl_import_is_left_and_hermes_web_tools_are_imported_lazily():
    """F3: Ruby codes no web provider itself. The worker reaches the providers the user configured in Hermes only
    through Hermes' own tool functions, imported inside the real adapters' methods."""
    for path in REPO.rglob("*.py"):
        assert not _all_imports(path) & {"ddgs", "firecrawl", "duckduckgo_search"}, path   # tests included
    for rel in ("ruby/prep/worker.py", "ruby/prep/adapters.py", "scripts/ruby_prep.py"):
        assert not _top_level_imports(REPO / rel) & {"tools", "hermes_cli", "ddgs", "firecrawl"}, rel
    src = (REPO / "ruby" / "prep" / "adapters.py").read_text(encoding="utf-8")
    assert "from tools.web_tools import web_search_tool" in src
    assert "from tools.web_tools import web_extract_tool" in src
    assert not hasattr(adapters, "DdgsSearch") and not hasattr(adapters, "FirecrawlPages")
    assert not hasattr(adapters, "KEY_ENV") and not hasattr(worker, "KEY_ENV")


SEARCH_OK = object()


class FakeHermes:
    """Stands in for Hermes' ``tools.web_tools`` (``web_search_tool``, async ``web_extract_tool``) and
    ``hermes_cli.config.load_config`` at the import seam (``sys.modules``); records every call."""

    def __init__(self, monkeypatch, *, web=None, urls=("https://events.invalid/p01-correct",), search=SEARCH_OK,
                 extract=None, texts=None):
        self.web = {"search_backend": "brave-free", "extract_backend": "firecrawl"} if web is None else web
        self.urls, self.search_reply, self.extract_reply = list(urls), search, extract
        self.texts = texts
        self.searches: list[tuple] = []
        self.extracts: list[tuple] = []
        tools = types.ModuleType("tools")
        tools.__path__ = []
        web_tools = types.ModuleType("tools.web_tools")
        web_tools.web_search_tool = self.web_search_tool
        web_tools.web_extract_tool = self.web_extract_tool
        tools.web_tools = web_tools
        hermes_cli = types.ModuleType("hermes_cli")
        hermes_cli.__path__ = []
        config = types.ModuleType("hermes_cli.config")
        config.load_config = lambda: {"web": self.web}
        hermes_cli.config = config
        for name, mod in (("tools", tools), ("tools.web_tools", web_tools), ("hermes_cli", hermes_cli),
                          ("hermes_cli.config", config)):
            monkeypatch.setitem(sys.modules, name, mod)

    def web_search_tool(self, query, limit=5):
        self.searches.append((query, limit))
        if self.search_reply is SEARCH_OK:
            return json.dumps({"success": True, "data": {"web": [
                {"title": "t", "url": u, "description": "d", "position": i} for i, u in enumerate(self.urls, 1)]}})
        if isinstance(self.search_reply, BaseException):
            raise self.search_reply
        return self.search_reply if isinstance(self.search_reply, str) else json.dumps(self.search_reply)

    async def web_extract_tool(self, urls, format=None, char_limit=None):
        self.extracts.append((list(urls), format, char_limit))
        if self.extract_reply is not None:
            if isinstance(self.extract_reply, BaseException):
                raise self.extract_reply
            return self.extract_reply if isinstance(self.extract_reply, str) else json.dumps(self.extract_reply)
        texts = self.texts or {}
        return json.dumps({"results": [{"url": u, "title": "t", "content": texts.get(
            u, "Velvet Meridian. May 14, 2027 — Lantern Hall — Riverton."), "error": None} for u in urls]})

    def calls(self):
        return len(self.searches) + len(self.extracts)


def run_real(work, now, *, model=None, resolve=public):
    """``run_once`` with the REAL Hermes adapters (search/pages default) over the faked Hermes tool functions."""
    model = model or adapters.FakeModel(honest({"date": "2027-05-14", "venue": "Lantern Hall", "city": "Riverton"}))
    return worker.run_once(now=now, data=work, model=model, resolve=resolve), model


def test_hermes_adapters_send_exactly_the_code_built_query_and_only_public_results_reach_extraction(prep,
                                                                                                    monkeypatch):
    data, work, root = prep
    good = "https://events.invalid/p01-correct"
    lan = "https://lan.events.invalid/x"
    h = FakeHermes(monkeypatch, urls=[lan, "http://127.0.0.1/admin", "http://10.0.0.8/x", "https://localhost/x",
                                      "file:///etc/hosts", good])
    rid = issue(data)
    counts, model = run_real(work, T0 + timedelta(minutes=2),
                             resolve=lambda host: ["10.1.2.3"] if host == "lan.events.invalid" else ["93.184.216.34"])
    assert counts.get("found") == 1, counts
    assert h.searches == [('"Velvet Meridian" "Riverton"', worker.MAX_RESULTS)]   # the query built in code
    assert h.extracts == [([good], "markdown", worker.MAX_PAGE_CHARS)]             # one URL per call, char_limit
    assert len(model.requests) == 1
    doc = response(root, rid)
    assert doc["status"] == "found" and doc["fetched_url"] == good


def test_hermes_adapters_keep_the_count_size_and_time_budgets(prep, monkeypatch):
    data, work, root = prep
    urls = [f"https://events.invalid/p{i}" for i in range(12)]
    big = "Velvet Meridian " + "x" * (worker.MAX_PAGE_CHARS * 3)
    h = FakeHermes(monkeypatch, urls=urls, texts={u: big for u in urls})
    issue(data)
    _counts, model = run_real(work, T0 + timedelta(minutes=2))
    assert h.searches[0][1] == worker.MAX_RESULTS
    assert [e[0] for e in h.extracts] == [[u] for u in urls[:worker.MAX_PAGES]]
    assert all(e[2] == worker.MAX_PAGE_CHARS for e in h.extracts)
    user = model.requests[0]["messages"][-1]["content"]
    assert len(user) <= worker.MAX_PAGES * (worker.MAX_PAGE_CHARS + 16) + 100     # cut again in our code
    assert adapters.HermesPages().text(urls[0], 5.0, 100) == big[:100]
    assert len(adapters.HermesSearch().search("q", 3, 5.0)) == 3                  # extra results never used


def test_hermes_calls_that_outlast_their_time_budget_fail_without_waiting(monkeypatch):
    import time as _time
    h = FakeHermes(monkeypatch)

    def slow_search(query, limit=5):
        _time.sleep(1.0)
        return json.dumps({"success": True, "data": {"web": [{"url": "https://events.invalid/a"}]}})

    async def slow_extract(urls, format=None, char_limit=None):
        _time.sleep(1.0)                                   # a provider that blocks the event loop
        return json.dumps({"results": [{"url": urls[0], "content": "x", "error": None}]})

    sys.modules["tools.web_tools"].web_search_tool = slow_search
    sys.modules["tools.web_tools"].web_extract_tool = slow_extract
    start = _time.monotonic()
    with pytest.raises(adapters.AdapterError):
        adapters.HermesSearch().search("q", 3, 0.05)
    with pytest.raises(adapters.AdapterError):
        adapters.HermesPages().text("https://events.invalid/a", 0.05, 100)
    assert _time.monotonic() - start < 0.8 and h.calls() == 0


@pytest.mark.parametrize("reply", [{"success": False, "error": "vendor said RUBY_X_SECRET_1_DETAIL"},
                                   "not json RUBY_X_SECRET_1_DETAIL", {"success": True, "data": None},
                                   RuntimeError("RUBY_X_SECRET_1_DETAIL")])
def test_a_hermes_search_error_is_one_content_free_failure(prep, monkeypatch, reply):
    data, work, root = prep
    h = FakeHermes(monkeypatch, search=reply)
    rid = issue(data)
    run_real(work, T0 + timedelta(minutes=2))
    doc = response(root, rid)
    assert (doc["status"], doc["code"], doc["result"], doc["fetched_url"]) == ("failed", "search", None, None)
    assert h.extracts == []
    assert "RUBY_X_SECRET" not in json.dumps(doc) + (work / worker.LOG_FILE).read_text()


@pytest.mark.parametrize("reply", [{"results": [{"url": "https://events.invalid/p01-correct", "content": "",
                                                 "error": "Blocked: RUBY_X_SECRET_1_DETAIL"}]},
                                   {"success": False, "error": "RUBY_X_SECRET_1_DETAIL"}, {"results": []},
                                   "not json", RuntimeError("RUBY_X_SECRET_1_DETAIL")])
def test_a_hermes_page_text_error_is_one_content_free_failure(prep, monkeypatch, reply):
    data, work, root = prep
    FakeHermes(monkeypatch, extract=reply)
    rid = issue(data)
    _counts, model = run_real(work, T0 + timedelta(minutes=2))
    doc = response(root, rid)
    assert (doc["status"], doc["code"]) == ("failed", "fetch") and model.requests == []
    assert "RUBY_X_SECRET" not in json.dumps(doc) + (work / worker.LOG_FILE).read_text()


@pytest.mark.parametrize("web", [{}, {"backend": "", "search_backend": "", "extract_backend": ""},
                                 {"search_backend": "brave-free"}, {"extract_backend": "firecrawl"}, None,
                                 "brave-free", {"backend": None}])
def test_no_provider_configured_for_the_profile_sends_nothing_and_fails_content_free(prep, monkeypatch, web):
    data, work, root = prep
    h = FakeHermes(monkeypatch, web=web if web is not None else {})
    if web is None:
        sys.modules["hermes_cli.config"].load_config = lambda: {}
    rid = issue(data)
    _counts, model = run_real(work, T0 + timedelta(minutes=2))
    assert h.calls() == 0 and model.requests == []                       # nothing was sent anywhere
    doc = response(root, rid)
    assert (doc["status"], doc["result"], doc["fetched_url"]) == ("failed", None, None)
    assert doc["code"] in pp.FAIL_CODES
    tg = FakeTelegram()
    collect(data, T0 + timedelta(minutes=3), tg)
    assert tg.texts() == [pp.render_notice(PARAMS)]                      # the existing "did not complete" notice


@pytest.mark.parametrize("web,want", [
    ({"backend": "brave-free"}, ("brave-free", "brave-free")),
    ({"search_backend": "SearXNG ", "extract_backend": "firecrawl"}, ("searxng", "firecrawl")),
    ({"backend": "exa", "extract_backend": "firecrawl"}, ("exa", "firecrawl")),
    ({"use_gateway": True}, ("nous", "nous")),
    ({"search_backend": "brave-free"}, ("brave-free", None)),
    ({"backend": "", "keyless_fallback": True}, (None, None)),
    ({"backend": 3}, (None, None)), (None, (None, None)), ([], (None, None))])
def test_web_providers_follow_hermes_selection_keys_and_count_only_explicit_choices(web, want):
    got = adapters.web_providers(web)
    assert (got["search"], got["extract"]) == want


def test_the_worker_never_writes_rubys_prep_city_file(prep):
    data, work, _root = prep
    issue(data)
    Fakes().run(work, T0 + timedelta(minutes=2))
    assert not (data / pc.CITY_FILE).exists() and not (work / pc.CITY_FILE).exists()
    assert "prep_lookup.json" not in (REPO / "ruby" / "prep" / "worker.py").read_text().replace(
        "``<ruby data>/prep_lookup.json``", "")


def test_the_worker_carries_no_ruby_side_prep_module():
    tree = ast.parse((REPO / "ruby" / "prep" / "worker.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not {"collect", "store", "sqlite3"} & names and "store" not in mods
