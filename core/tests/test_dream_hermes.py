"""The overnight dream on a model picked in Hermes: off by default, its own permission, filtered content.

Synthetic and offline: a scripted ``PluginLlm``-shaped model, a real ``model_binding.HermesHost`` over an in-memory
Hermes config, the real consent and budget files in a temporary workspace, injected time, no sockets.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from child_env import child_env
from conftest import REPO, et
from judge_helpers import MODEL, cal, make_router, posted_user_text, ready_script, task
from ruby import (controls, dream, hermes_host, hermes_model as hm, model_binding as mb, paths, patterns, provider_choices,
                  provider_runtime as pr, provider_setup as ps, store)
from test_dream import (DAY, FIRE, NIGHT, _connect_fixture, cand, conn_, connect_doc, fact, no_calendar, proposal,
                        run_row, stage_rows, write_cfg)
from test_patterns_learn import _offer, overdue_pattern

KEY, LABEL, PROFILE = "hermes-cloud", "personal-label", "ruby"
CHECKIN_LIMITS = hm.Limits(20, 100_000, 2.0, 0.05)
CAPS = ("--daily-requests", "10", "--daily-tokens", "200000", "--daily-cost-usd", "1", "--reserve-usd", "0.05")
SECRETIVE = "Zephyrine"          # every item that must never leave carries this invented word


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("real network used")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.delenv("RUBY_NO_NETWORK", raising=False)


class Llm:
    """``PluginLlm.complete``-shaped: answers each stage with its own reply; ``hook`` runs while it answers."""

    def __init__(self):
        self.calls, self.hook, self.error = [], None, None
        self.replies = {"patterns": {"patterns": []}, "candidates": {"candidates": []}}

    def complete(self, messages, *, provider=None, model=None, temperature=None, max_tokens=None, timeout=None,
                 purpose=None):
        self.calls.append(dict(messages=messages, provider=provider, model=model, purpose=purpose))
        if self.hook:
            self.hook()
        if self.error:
            raise self.error
        (key,) = [k for k in self.replies if f'top-level key is "{k}"' in messages[0]["content"]]
        return SimpleNamespace(text=json.dumps(self.replies[key]), provider=provider, model=model,
                               usage=SimpleNamespace(input_tokens=100, output_tokens=20, cost_usd=0.01))


class World:
    def __init__(self, data):
        self.data, self.llm = data, Llm()
        self.config = {"model": {"provider": "openrouter", "default": MODEL}}
        self.model = mb.HermesHost(profile=PROFILE, llm=self.llm, read_config=lambda: self.config,
                                   custom_providers=lambda c: [], env=lambda: {},
                                   reviewed=(mb.ReviewedRoute(KEY, "openrouter", "cloud"),),
                                   recovery_target=lambda: (self.config["model"]["provider"],
                                                            self.config["model"]["default"]))
        self.tools = SimpleNamespace(get_all_tool_names=lambda: ["board_list"])
        self.board = provider_choices.Adapter("tasks", "board", "board_list", frozenset({"read"}))

    def doc(self):
        got = mb.host_routes(self.model)
        return {"registry": self.tools, "gateway": None, "model_routes": got["model_routes"],
                "adapters": [self.board, *got["adapters"]], "profile": PROFILE}

    def inventory(self):
        return ps.from_host(self.doc())[0]

    def host(self, **over):
        return pr.RuntimeHost(**{"inventory": self.inventory, "model": self.model, **over})

    def choose(self):
        inv = self.inventory()
        ps.select(self.data, inv, "model", KEY, now=DAY, confirm_cloud=ps.confirm_code(inv["model"][KEY]))

    def checkins(self, scopes=("judge",)):
        """The ordinary model choice and its check-in permission."""
        self.choose()
        kw = dict(account=LABEL, model=MODEL, scopes=scopes, limits=CHECKIN_LIMITS)
        code = ps.permit_preview(self.data, self.inventory(), PROFILE, KEY, **kw)["confirm_permission"]
        ps.permit(self.data, self.inventory(), PROFILE, KEY, confirm=code, now=DAY, **kw)

    def cli(self, *args):
        import rubyctl
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rubyctl.providers_cmd(self.data, [*args, "--json"], host=self.doc)
        return rc, json.loads(buf.getvalue())

    def permit_args(self, *extra, caps=CAPS, model=MODEL):
        return ("permit", "dream", KEY, "--label", LABEL, "--model", model, *caps, *extra)

    def permit(self, caps=CAPS):
        rc, out = self.cli(*self.permit_args(caps=caps))
        assert rc == 0, out
        rc, out = self.cli(*self.permit_args("--confirm-permission", out["preview"]["confirm_permission"], caps=caps))
        assert rc == 0 and out["result"] == "granted", out
        return out

    def run(self, now=FIRE, calendar_fn=no_calendar, sessions_fn=lambda a, b: [], **kw):
        return dream.run(now, host=kw.pop("host", self.host()), calendar_fn=calendar_fn, sessions_fn=sessions_fn,
                         gpu_lease=lambda: False, sleep=lambda s: None, **kw)

    def sent(self):
        return json.dumps([c["messages"] for c in self.llm.calls], ensure_ascii=False)


@pytest.fixture
def w(data_dir):
    world = World(data_dir)
    world.checkins()
    return world


def learned_day(conn):
    """A day with one personal and one WORK outcome, so ``learn`` has something to ask about."""
    good = patterns.propose(conn, overdue_pattern(), origin="live", now=DAY, status="active")
    _offer(conn, "todoist:1", DAY, pids=[good], label="useful")
    return good


def jazz(conn, w):
    f, c, u_f, u_c = _connect_fixture(conn)
    w.llm.replies["candidates"] = connect_doc(
        proposal("Wednesday evening is free: a jazz outing for the book club would fit.", [f"F{f}", f"C{c}", "V1"]))
    return f, c


# ---------- off by default ----------

@pytest.mark.parametrize("scopes", [("judge",), ("judge", "dream")])
def test_a_check_in_permission_never_covers_the_dream(data_dir, scopes, monkeypatch):
    w = World(data_dir)
    w.checkins(scopes)
    monkeypatch.setattr(pr, "overnight_router", lambda *a: pytest.fail("dream route built without its permission"))
    monkeypatch.setattr(dream, "_run", lambda *a, **k: pytest.fail("the night ran"))
    before = sorted(p.name for p in data_dir.iterdir())
    assert w.run() == {"outcome": "held"} and w.llm.calls == []
    assert sorted(p.name for p in data_dir.iterdir()) == before


def test_without_the_permission_the_cron_entry_never_asks_hermes(w, monkeypatch):
    monkeypatch.setattr(hermes_host, "dream_main", lambda: pytest.fail("Hermes started"))
    assert dream.main() == 0


def test_a_saved_task_choice_still_holds_the_dream(w):
    w.permit()
    ps.select(w.data, w.inventory(), "tasks", "board", now=DAY)
    assert w.run() == {"outcome": "held"} and w.llm.calls == [] and not (w.data / "ruby.db").exists()


# ---------- the permission ----------

def test_the_preview_warns_that_overnight_content_may_leave_and_writes_nothing(w):
    before = {p.name: p.read_bytes() for p in w.data.iterdir() if p.is_file()}
    rc, out = w.cli(*w.permit_args())
    text = out["preview"]["disclosure"]
    assert rc == 0 and {p.name: p.read_bytes() for p in w.data.iterdir() if p.is_file()} == before
    assert "OVERNIGHT CONTENT MAY LEAVE THIS COMPUTER" in text and "off by default" in text.lower()
    assert "provider openrouter" in text and "Hermes' built-in endpoint for provider openrouter" in text
    for named in ("learned facts", "follow-ups", "task", "calendar", "WORK", "local-only", "context store", "retries", "password",
                  "can send the same content again"):
        assert named in text, named
    assert "reviewed local" not in text
    rc, out = w.cli(*w.permit_args("--confirm-permission", "0" * 16))
    assert rc == 1 and out["error"] == "permission_mismatch" and not (w.data / mb.DREAM_CONSENT_FILE).exists()


def test_the_permission_is_separate_from_the_check_in_permission(w):
    checkin = (w.data / mb.CONSENT_FILE).read_bytes()
    out = w.permit()
    assert out["dream_permission"] == "granted" and out["model_permission"] == "granted"
    assert (w.data / mb.CONSENT_FILE).read_bytes() == checkin
    c = mb.DreamConsentStore(w.data).load(PROFILE)
    assert c.scopes == hm.OVERNIGHT_SCOPES and c.key != mb.ConsentStore(w.data).load(PROFILE).key
    rc, out = w.cli("revoke", "dream")
    assert rc == 0 and out["dream_permission"] == "missing" and out["model_permission"] == "granted"


def test_a_check_in_consent_file_copied_over_is_no_dream_permission(data_dir):
    w = World(data_dir)
    w.checkins(("judge", "dream"))
    (data_dir / mb.DREAM_CONSENT_FILE).write_bytes((data_dir / mb.CONSENT_FILE).read_bytes())
    (data_dir / mb.DREAM_CONSENT_FILE).chmod(0o600)
    conn = conn_(data_dir)
    jazz(conn, w)
    w.run()
    assert w.llm.calls == [] and "consent_unreadable" in stage_rows(conn)["connect"]["reason"]


def test_the_permission_needs_the_same_model_the_check_ins_use(w):
    rc, out = w.cli(*w.permit_args(model="another-model"))
    assert rc == 1 and out["error"] == "permit_model_first"
    (w.data / "router.json").unlink()
    rc, out = w.cli(*w.permit_args())
    assert rc == 1 and not (w.data / mb.DREAM_CONSENT_FILE).exists()


def test_a_route_labelled_local_can_never_get_the_overnight_permission():
    route = provider_choices.Adapter("model", "desk", "custom:desk", frozenset({"chat"}), "local",
                                     "http://127.0.0.1:8080/v1")
    limits = hm.Limits(5, 50_000)
    sha = hm.disclosure_sha256(route, LABEL, MODEL, PROFILE, hm.OVERNIGHT_SCOPES, limits)
    with pytest.raises(ValueError):
        hm.Consent(route, LABEL, MODEL, PROFILE, hm.OVERNIGHT_SCOPES, limits, sha).check()
    for mixed in ({"judge", hm.OVERNIGHT}, {"dream", hm.OVERNIGHT}):
        assert not hm.valid_scopes(frozenset(mixed))


@pytest.mark.parametrize("off", [lambda w: ps.disconnect(w.data, "model"), lambda w: ps.disconnect(w.data, "all"),
                                 lambda w: ps.revoke_model_permission(w.data), lambda w: ps.rollback_router(w.data)],
                         ids=["disconnect-model", "disconnect-all", "revoke-model", "rollback"])
def test_turning_the_model_off_ends_the_dream_permission_for_good(w, off):
    w.permit()
    off(w)
    with pytest.raises(hm.Refused, match="no_choice"):
        mb.DreamConsentStore(w.data).load(PROFILE)
    if "model" not in ps.load(w.data):
        w.choose()                                              # choosing the same model again brings nothing back
    assert w.run() == {"outcome": "held"} and w.llm.calls == []


def test_the_new_files_are_part_of_rubys_state():
    assert {mb.DREAM_CONSENT_FILE + s for s in ("", ".lock", ".tmp")} <= set(paths.STATE_NAMES)


# ---------- a permitted night ----------

def test_a_permitted_night_runs_both_model_stages_on_exactly_that_route(w):
    w.permit()
    conn = conn_(w.data)
    learned_day(conn)
    jazz(conn, w)
    assert w.run()["outcome"] == "done"
    assert [c["purpose"] for c in w.llm.calls] == ["ruby:overnight"] * 2
    assert {(c["provider"], c["model"]) for c in w.llm.calls} == {("openrouter", MODEL)}
    st = stage_rows(conn)
    assert st["learn"]["status"] == st["connect"]["status"] == "done"
    assert json.loads(st["connect"]["counts"])["stored"] == 1 and run_row(conn)["reason"] is None
    dreams, judge = mb.DreamConsentStore(w.data).load(PROFILE), mb.ConsentStore(w.data).load(PROFILE)
    ledger = hm.FileLedger(w.data / mb.LEDGER_FILE)
    day = mb.build_model(w.model, w.data).day()
    assert ledger.usage(dreams.key, day)["requests"] == 2 and ledger.usage(judge.key, day)["requests"] == 0
    assert w.run(FIRE + timedelta(hours=2))["outcome"] == "already_done" and len(w.llm.calls) == 2


def test_the_route_is_never_reported_as_idle(w, monkeypatch):
    w.permit()
    conn_(w.data)
    seen, real = [], dream._set_run
    monkeypatch.setattr(dream, "_set_run", lambda *a, **k: seen.append((k["status"], k.get("reason"))) or real(*a, **k))
    w.run()
    assert ("running", "available") in seen


def test_external_stages_do_not_run_on_a_hermes_night(w):
    write_cfg(w.data, {"external_stages": [{"name": "extra", "command": [sys.executable], "timeout_s": 5}]})
    w.permit()
    conn = conn_(w.data)
    w.run(runner=lambda *a: pytest.fail("external stage ran"))
    row = stage_rows(conn)["ext:extra"]
    assert (row["status"], row["reason"]) == ("skipped", "hermes_route")


# ---------- what may leave ----------

def forbidden_day(conn):
    """One WORK, local-only, pointer-only or unlabelled item in every input both stages read."""
    fact(conn, f"{SECRETIVE} fact work", topic="a", lane="work", category="work")
    fid = fact(conn, f"{SECRETIVE} fact local", topic="b")
    conn.execute("UPDATE learned_facts SET local_only = 1 WHERE id = ?", (fid,))
    fid = fact(conn, f"{SECRETIVE} fact unlabelled", topic="c")
    conn.execute("UPDATE learned_facts SET lane = NULL WHERE id = ?", (fid,))
    cand(conn, f"{SECRETIVE} follow-up work", lane="work")
    cand(conn, f"{SECRETIVE} follow-up local", local_only=1)
    cand(conn, f"{SECRETIVE} follow-up from the context store", source="context:notes")
    cand(conn, f"{SECRETIVE} follow-up from an unknown source", source="something_new")
    records = [task(1, "2026-11-24", title="Renew library card"),
               task(2, "2026-11-24", lane="work", title=f"{SECRETIVE} task work"),
               {**task(3, "2026-11-24", title=f"{SECRETIVE} task local"), "local_only": True},
               {**task(4, "2026-11-24", title=f"{SECRETIVE} task pointer"), "pointer_only": True},
               {**task(5, "2026-11-24", title=f"{SECRETIVE} task unlabelled"), "lane": None},
               {**task(6, "2026-11-24", title=f"{SECRETIVE} context item", source="context")}]
    store.save_snapshot(conn, "t-evening", DAY.replace(hour=20), "weekday", records, [])


def forbidden_calendar(now, days):
    return [cal("e1", "2026-11-24T12:00:00-05:00", title="Lunch with the book club", end="2026-11-24T13:00:00-05:00"),
            cal("e2", "2026-11-24T09:00:00-05:00", lane="work", title=f"{SECRETIVE} meeting"),
            {**cal("e3", "2026-11-24T10:00:00-05:00", title=f"{SECRETIVE} local event"), "local_only": True},
            {**cal("e4", "2026-11-24T11:00:00-05:00", title=f"{SECRETIVE} pointer event"), "pointer_only": True},
            {**cal("e5", "2026-11-24T14:00:00-05:00", title=f"{SECRETIVE} unlabelled event"), "lane": None}]


def test_connect_sends_only_labelled_personal_and_business_items(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    cand(conn, "Business licence renewal question", lane="business")
    forbidden_day(conn)
    w.run(calendar_fn=forbidden_calendar)
    (call,) = [c for c in w.llm.calls if "candidates" in c["messages"][1]["content"]]
    body = call["messages"][1]["content"]
    assert SECRETIVE not in w.sent()
    for shown in ("live jazz", "Book club asked", "Business licence", "Renew library card", "Lunch with the book club"):
        assert shown in body, shown
    assert json.loads(stage_rows(conn)["connect"]["counts"])["inputs"]["work_excluded"] >= 13


@pytest.mark.parametrize("over", [{"local_only": 1}, {"pointer_only": 1}, {"lane": "work"}, {"lane": None}, {"lane": "x"}])
def test_the_last_check_before_a_request_refuses_each_protected_mark_alone(over):
    assert dream._may_leave({"lane": "personal"}) and not dream._may_leave({"lane": "personal", **over})


def test_a_hidden_evening_event_shows_no_evening_at_all(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    w.run(calendar_fn=lambda now, days: [
        {**cal("e9", "2026-11-26T19:00:00-05:00", title="x", end="2026-11-26T20:00:00-05:00"), "pointer_only": True}])
    doc = json.loads(w.llm.calls[-1]["messages"][1]["content"])
    assert doc["free_evenings"] == [] and doc["calendar"] == []


def work_patterns(conn):
    """Every kind of pattern that is about WORK, each one useful today, active and with its own need type."""
    made = {}
    for name, over in {
            "work_only_need": {"lane_scope": ["work"], "offer_shape": patterns.WORK_SHAPE, "action_type": None},
            "mixed_scope_need": {"lane_scope": ["personal", "work"], "offer_shape": patterns.WORK_SHAPE,
                                 "action_type": None},
            "work_signal_need": {"signals": [{"source": "todoist", "where": {"lane": "work"}, "min_count": 1}]},
            "work_pointer": {}}.items():
        made[name] = patterns.propose(conn, overdue_pattern(need_type=name, **over), origin="live", now=DAY,
                                      status="active")
    for i, pid in enumerate(made.values()):
        _offer(conn, f"todoist:{50 + i}", DAY + timedelta(minutes=i), pids=[pid], label="useful")
    return list(made)


def reschedules(conn, lane, first):
    """The user moved four overdue tasks of one list himself: a missed need the learn stage mines."""
    base = [dict(task(first + i, "2026-11-20", lane=lane, title="Chore", overdue=True), recurring=False,
                 project=f"list-{lane}") for i in range(4)]
    return base, [dict(r, due="2026-12-02", overdue=False) for r in base]


def test_work_patterns_reach_the_local_model_but_never_a_hermes_route(w, data_dir):
    conn = conn_(data_dir)
    names = work_patterns(conn)
    learned_day(conn)
    pairs = [reschedules(conn, "work", 100), reschedules(conn, "personal", 200)]
    store.save_snapshot(conn, "t-a", DAY, "weekday", sum((p[0] for p in pairs), []), [])
    store.save_snapshot(conn, "t-b", DAY + timedelta(hours=6), "weekday", sum((p[1] for p in pairs), []), [])
    w.permit()
    w.run()
    (call,) = w.llm.calls
    body = json.loads(call["messages"][1]["content"])
    assert body["observations"] and body["known"]                              # the personal ones are still sent
    text = json.dumps(body)
    assert all(n not in text for n in names) and '"work"' not in text and "lane work" not in text
    model = json.loads(stage_rows(conn)["learn"]["counts"])["model"]
    assert model["work_excluded"] == 9                                         # 4 outcomes, 1 mined, 4 known

    ps.disconnect(data_dir, "model")                                           # the same day on the local router
    conn.execute("DELETE FROM dream_stages")
    conn.execute("DELETE FROM dream_runs")
    r, t, clock = make_router(ready_script({"patterns": []}))
    dream.run(FIRE, router=r, calendar_fn=no_calendar, sessions_fn=lambda a, b: [], clock=clock.monotonic,
              sleep=clock.sleep)
    local = posted_user_text(t, 0)
    assert all(n in local for n in names)
    assert t.posts()[0][2]["messages"][0]["content"] == patterns.PROPOSE_SYSTEM


def test_only_work_outcomes_make_no_request_at_all(w):
    w.permit()
    conn = conn_(w.data)
    work_patterns(conn)
    w.run()
    assert w.llm.calls == []
    assert json.loads(stage_rows(conn)["learn"]["counts"])["model"]["skipped"] == "no_inputs"


def test_connect_hints_never_carry_a_work_pattern(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    names = work_patterns(conn)
    store.save_snapshot(conn, "t-evening", DAY.replace(hour=20), "weekday",
                        [dict(task(i, "2026-11-20", overdue=True), project="home") for i in range(3)], [])
    write_cfg(w.data, {"learn": {"pattern_hints": 8}})
    good = patterns.propose(conn, overdue_pattern(), origin="live", now=DAY, status="active")
    assert patterns.get(conn, good)
    w.run()
    body = w.llm.calls[-1]["messages"][1]["content"]
    assert "overdue_pileup" in body and all(n not in body for n in names)


def test_the_context_store_never_enters_the_route(w):
    from ruby import context_store as cs
    now = FIRE - timedelta(hours=8)
    item = {"schema": "ruby-context/v1", "source": "notes-app", "id": "n1", "kind": "preference",
            "text": f"{SECRETIVE} context note", "observed_at": now.isoformat(),
            "expires_at": (now + timedelta(days=5)).isoformat()}
    with cs.Store(w.data, create=True) as box:
        box.state["enabled"] = True
        cs.allow(box.state, "notes-app")
        assert cs.import_payload(box.state, json.dumps(item).encode(), source="notes-app", now=now)[0] == "stored"
        box.save()
    w.permit()
    conn = conn_(w.data)
    learned_day(conn)
    jazz(conn, w)
    w.run()
    assert len(w.llm.calls) == 2 and SECRETIVE not in w.sent()


def test_a_prompt_section_nobody_reviewed_for_this_route_refuses_the_request(w, monkeypatch):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    real = dream._render
    monkeypatch.setattr(dream, "_render", lambda inp, night: {**real(inp, night), "context": ["later addition"]})
    w.run()
    assert w.llm.calls == [] and stage_rows(conn)["connect"]["reason"] == "refused:privacy_excluded"


PASSWORD, API_KEY = "hunter2-Quokka77", "Zz91kQm20PlxT7"        # invented values


@pytest.mark.parametrize("where", ["fact", "category", "follow-up", "task", "event"])
def test_connect_never_sends_an_item_that_ruby_recognises_as_holding_a_secret(w, where):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    text, tasks, events = f"Router login password: {PASSWORD} for the cabin", [task(1, "2026-11-24", title="Buy tea")], []
    if where == "fact":                                        # as stored before the secret check knew this form
        fid = fact(conn, "Cabin note", topic="cabin")
        conn.execute("UPDATE learned_facts SET fact = ? WHERE id = ?", (text, fid))
    elif where == "category":
        fid = fact(conn, "Cabin note", topic="cabin")
        conn.execute("UPDATE learned_facts SET category = ? WHERE id = ?", (text, fid))
    elif where == "follow-up":
        cand(conn, text)
    elif where == "task":
        tasks.append(task(2, "2026-11-24", title=f"Use api_key={API_KEY} on site"))
    else:
        events.append(cal("e1", "2026-11-24T12:00:00-05:00", title=text, end="2026-11-24T13:00:00-05:00"))
    store.save_snapshot(conn, "t-evening", DAY.replace(hour=20), "weekday", tasks, [])
    w.run(calendar_fn=lambda now, days: events)
    (call,) = w.llm.calls
    assert PASSWORD not in w.sent() and API_KEY not in w.sent()
    assert "Buy tea" in call["messages"][1]["content"] and "live jazz" in call["messages"][1]["content"]


def test_a_pattern_that_holds_a_secret_reaches_neither_step(w):
    w.permit()
    conn = conn_(w.data)
    learned_day(conn)
    jazz(conn, w)
    shape = "say the password: quokkamountainriver"
    patterns.propose(conn, overdue_pattern(need_type="cabin_visit", offer_shape=shape), origin="live", now=DAY,
                     status="active")
    store.save_snapshot(conn, "t-evening", DAY.replace(hour=20), "weekday",
                        [dict(task(i, "2026-11-20", overdue=True), project="home") for i in range(3)], [])
    write_cfg(w.data, {"learn": {"pattern_hints": 8}})
    w.run()
    assert len(w.llm.calls) == 2 and "overdue_pileup" in w.sent()
    assert "quokkamountainriver" not in w.sent() and "cabin_visit" not in w.sent()


def test_tasks_without_a_lane_are_never_learned_from_as_personal(w):
    w.permit()
    conn = conn_(w.data)
    before, after = [[{**r, "lane": None} for r in x] for x in reschedules(conn, "personal", 300)]
    store.save_snapshot(conn, "t-a", DAY, "weekday", before, [])
    store.save_snapshot(conn, "t-b", DAY + timedelta(hours=6), "weekday", after, [])
    w.run()
    assert w.llm.calls == [] and json.loads(stage_rows(conn)["learn"]["counts"])["missed"]["rescheduled"] == 1
    assert [p["lane_scope"] for p in map(lambda r: patterns.get(conn, r[0]),
                                         conn.execute("SELECT id FROM patterns").fetchall())] == [["work"]]


# ---------- it closes immediately, and nothing replaces it ----------

def _revoke(w):
    ps.revoke_dream_permission(w.data)


def _move(w):
    w.config["model"]["provider"] = "anthropic"


def _new_default(w):
    w.config["model"]["default"] = "another-model"


def _endpoint(w):
    w.config["model"]["base_url"] = "https://elsewhere.example/v1"


@pytest.mark.parametrize("change,code", [(_revoke, "revoked"), (_move, "revoked"), (_new_default, "revoked"),
                                         (_endpoint, "revoked"), (lambda w: ps.disconnect(w.data, "model"), "revoked")],
                         ids=["revoked", "provider", "model", "endpoint", "disconnected"])
def test_a_change_between_the_gate_and_the_send_stops_the_request(w, monkeypatch, change, code):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    real = dream._fit

    def last_moment(*a):                                       # the gate passed, the prompt is being built
        change(w)
        return real(*a)
    monkeypatch.setattr(dream, "_fit", last_moment)
    out = w.run()
    assert w.llm.calls == []
    assert stage_rows(conn)["connect"]["reason"] == f"refused:{code}"
    assert (out["outcome"], run_row(conn)["reason"]) == ("partial", f"model:refused:{code}")


def _hold(w):
    paths.hold_path(w.data).write_text("{}")


def _task_choice(w):
    ps.select(w.data, w.inventory(), "tasks", "board", now=DAY)


@pytest.mark.parametrize("stop", [_hold, _task_choice], ids=["hold", "task-choice"])
def test_a_hold_or_task_choice_between_the_gate_and_the_send_stops_the_request(w, monkeypatch, stop):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    real = dream._fit

    def last_moment(*a):
        stop(w)
        return real(*a)
    monkeypatch.setattr(dream, "_fit", last_moment)
    w.run()
    assert w.llm.calls == [] and stage_rows(conn)["connect"]["reason"] == "refused:revoked"


def test_a_plain_controls_pause_does_not_stop_the_dream_request(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    assert controls.control(w.data, "pause", now=FIRE - timedelta(hours=1), hours=3)["outcome"] == "hold_set"
    assert w.run()["outcome"] == "done" and len(w.llm.calls) == 1


def test_a_night_killed_during_a_request_sends_it_again_and_every_send_is_counted(w):
    """What docs/HERMES-MODEL.md says about an interrupted run."""
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    w.llm.hook = lambda: sys.exit(9)
    for hours in (0, 1, 2):
        with pytest.raises(SystemExit):
            w.run(FIRE + timedelta(hours=hours))
    assert len(w.llm.calls) == 3 and len({json.dumps(c["messages"]) for c in w.llm.calls}) == 1
    key = mb.DreamConsentStore(w.data).load(PROFILE).key
    day = mb.build_model(w.model, w.data).day()
    assert hm.FileLedger(w.data / mb.LEDGER_FILE).usage(key, day)["requests"] == 3


@pytest.mark.parametrize("damage", [
    pytest.param("mode", marks=pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")), "content"])
@pytest.mark.parametrize("command", [("disconnect", "model"), ("disconnect", "all"), ("revoke", "model")])
def test_a_damaged_dream_permission_does_not_keep_the_check_in_permission(w, damage, command):
    w.permit()
    path = w.data / mb.DREAM_CONSENT_FILE
    path.chmod(0o644) if damage == "mode" else path.write_text("{")
    rc, out = w.cli(*command)
    assert rc == 1 and out["error"] == ("consent_unsafe" if damage == "mode" else "consent_unreadable")
    if "model" not in ps.load(w.data):
        w.choose()
    with pytest.raises(hm.Refused, match="no_choice"):
        mb.ConsentStore(w.data).load(PROFILE)


def test_an_answer_to_a_request_revoked_meanwhile_is_discarded(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    w.llm.hook = lambda: _revoke(w)
    w.run()
    assert len(w.llm.calls) == 1 and stage_rows(conn)["connect"]["reason"] == "refused:revoked_during_call"
    assert conn.execute("SELECT count(*) FROM candidates WHERE source = 'dream_connect'").fetchone()[0] == 0


@pytest.mark.parametrize("change", [_move, _new_default, _endpoint], ids=["provider", "model", "endpoint"])
def test_a_route_changed_before_the_night_is_refused_with_a_visible_reason(w, change, monkeypatch):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    change(w)
    monkeypatch.setattr(dream, "_make_router", lambda d: pytest.fail("another router was built"))
    assert w.run()["outcome"] == "partial" and w.llm.calls == []
    assert run_row(conn)["reason"].startswith("model:provider:model:")
    assert stage_rows(conn)["replay"]["status"] == "done"      # the database stages need no model


def test_a_local_router_put_back_by_hand_is_never_used_instead(w, monkeypatch):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    (w.data / "router.json").write_text(json.dumps({"model": MODEL}))
    monkeypatch.setattr(dream, "_make_router", lambda d: pytest.fail("fell back to the local router"))
    w.run()
    assert w.llm.calls == [] and run_row(conn)["reason"] == "model:provider:model:router_not_hermes"


def test_an_injected_router_is_never_used_instead(w):
    w.permit()
    r, t, _ = make_router(ready_script({"candidates": []}))
    w.run(router=r)
    assert t.calls == []


def test_a_missing_plugin_is_a_visible_reason_not_another_model(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    w.run(host=w.host(model=None))
    assert w.llm.calls == [] and run_row(conn)["reason"] == "model:provider:model:host_capability_missing"


def test_a_failed_host_request_is_final(w):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    w.llm.error = ConnectionError("synthetic")
    w.run()
    w.run(FIRE + timedelta(hours=2))
    assert len(w.llm.calls) == 1 and stage_rows(conn)["connect"]["reason"] == "router:error:host:ConnectionError"


# ---------- limits ----------

@pytest.mark.parametrize("caps,code", [
    (("--daily-requests", "1", "--daily-tokens", "200000", "--daily-cost-usd", "1", "--reserve-usd", "0.05"),
     "quota_requests"),
    (("--daily-requests", "9", "--daily-tokens", "1500", "--daily-cost-usd", "1", "--reserve-usd", "0.05"),
     "quota_tokens"),
    (("--daily-requests", "9", "--daily-tokens", "200000", "--daily-cost-usd", "0.05", "--reserve-usd", "0.05"),
     "quota_cost")])
def test_a_reached_limit_is_shown_in_dream_status(w, caps, code):
    w.permit(caps)
    conn = conn_(w.data)
    learned_day(conn)
    jazz(conn, w)
    assert w.run()["outcome"] == "partial"
    row = run_row(conn)
    assert row["reason"] == f"model:refused:{code}" and row["finished_at"]
    assert len(w.llm.calls) <= 1
    import rubyctl
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert rubyctl.dream_cmd(w.data, ["status"], False, False) == 0
    assert f"model:refused:{code}" in buf.getvalue()


def test_a_limit_that_stops_the_learn_stage_is_named_on_its_own_row(w):
    w.permit(("--daily-requests", "9", "--daily-tokens", "1", "--daily-cost-usd", "1", "--reserve-usd", "0.05"))
    conn = conn_(w.data)
    learned_day(conn)
    w.run()
    row = stage_rows(conn)["learn"]
    assert row["reason"] == "model:refused:quota_tokens" and w.llm.calls == []
    assert json.loads(row["counts"])["evidence"]["useful"] == 1               # its database work is kept


# ---------- the scheduled entry ----------

def test_the_cron_entry_goes_through_the_plugin_once_the_permission_exists(w, monkeypatch):
    w.permit()
    seen = []
    monkeypatch.setattr(hermes_host, "_delegate", lambda command="tick": seen.append(
        (command, __import__("os").environ.get("HERMES_DISABLE_LAZY_INSTALLS"))) or 0)
    monkeypatch.setenv("RUBY_NOW", FIRE.isoformat())
    assert dream.main() == 0 and seen == [("dream", "1")]
    _revoke(w)
    assert dream.main() == 0 and len(seen) == 1


def test_an_unserved_night_records_why_and_calls_nothing(w, monkeypatch):
    w.permit()
    conn = conn_(w.data)
    jazz(conn, w)
    monkeypatch.setattr(hermes_host, "_delegate", lambda command="tick": None)
    monkeypatch.setattr(hermes_host, "scheduled_host", lambda data: w.host(model=None))
    monkeypatch.setenv("RUBY_NOW", FIRE.isoformat())
    assert dream.main() == 0
    assert run_row(conn, NIGHT)["reason"] == "model:provider:model:host_capability_missing"


def test_the_plugin_command_serves_the_dream_with_its_own_model(w, monkeypatch):
    w.permit()
    seen = []
    monkeypatch.setattr(hermes_host, "build_host", lambda data, llm=None, plugin_profile=None:
                        seen.append((llm, plugin_profile)) or w.host())
    monkeypatch.setattr(dream, "run", lambda **k: seen.append(sorted(k)))
    assert hermes_host.serve_dream(w.llm, profile=PROFILE) == 0
    assert seen == [(w.llm, PROFILE), ["host"]] and hermes_host._served is True


def test_the_dry_run_says_which_route_the_night_would_use(w):
    assert dream.plan(et(2026, 11, 24, 0, 30), w.data)["hermes_permission"] is False
    w.permit()
    assert dream.plan(et(2026, 11, 24, 0, 30), w.data)["hermes_permission"] is True


# ---------- the installed Hermes: its CLI, plugin loader and ``ctx.llm`` ----------

AGENT = Path(os.environ.get("HERMES_AGENT_DIR", Path.home() / ".hermes" / "hermes-agent"))

REAL_NIGHT = """
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path
from ruby import dream, hermes_host, hermes_model as hm, provider_setup as ps
home = Path(os.environ["HERMES_HOME"]); ws = home / "workspace"; now = datetime.now(timezone.utc)
inv, profile = ps.from_host(hermes_host.setup_inventory(home))
ps.select(ws, inv, "model", "hermes-cloud", now=now, confirm_cloud=ps.confirm_code(inv["model"]["hermes-cloud"]))
kw = dict(account="personal-label", model="synthetic-model-1", limits=hm.Limits(9, 200_000, 1.0, 0.01))
code = ps.permit_preview(ws, inv, profile, "hermes-cloud", scopes=("judge",), **kw)["confirm_permission"]
ps.permit(ws, inv, profile, "hermes-cloud", scopes=("judge",), confirm=code, now=now, **kw)
if sys.argv[-1] == "dream":
    code = ps.permit_dream_preview(ws, inv, profile, "hermes-cloud", **kw)["confirm_permission"]
    ps.permit_dream(ws, inv, profile, "hermes-cloud", confirm=code, now=now, **kw)
raise SystemExit(dream.main())
"""


@pytest.mark.skipif(not (AGENT / "agent" / "plugin_llm.py").exists(),
                    reason="installed Hermes (HERMES_AGENT_DIR) not present")
@pytest.mark.parametrize("allowed,enabled,reason", [
    (True, True, "model:router:error:host:"), (True, False, "model:provider:model:host_capability_missing"),
    (False, True, None)], ids=["permitted", "plugin-off", "check-ins-only"])
def test_the_installed_hermes_serves_the_night_only_with_the_permission(tmp_path, allowed, enabled, reason):
    """The endpoint is a closed loopback port, so a request that really leaves Hermes ends as a host error."""
    home = tmp_path / "h" / ".hermes" / "profiles" / "ruby"
    ws = home / "workspace"
    ws.mkdir(parents=True)
    shutil.copytree(REPO / "plugins" / "ruby_model", home / "plugins" / "ruby_model")
    shutil.copytree(REPO / "ruby", home / "scripts" / "ruby")          # the plugin serves only the installed package
    (home / "config.yaml").write_text(json.dumps({
        "model": {"provider": "custom", "base_url": "http://127.0.0.1:9/v1", "default": "synthetic-model-1",
                  "api_key": "synthetic-not-a-secret"},
        "plugins": {"enabled": ["ruby_model"] if enabled else [], "entries": {"ruby_model": {"llm": {
            "allow_provider_override": True, "allowed_providers": ["custom"], "allow_model_override": True,
            "allowed_models": ["synthetic-model-1"]}}}}}))
    conn = conn_(ws)
    _connect_fixture(conn)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "h"), "TMPDIR": str(tmp_path), "HERMES_HOME": str(home),
           "RUBY_DATA": str(ws), "RUBY_NOW": FIRE.isoformat(), "PYTHONDONTWRITEBYTECODE": "1",
           "RUBY_NO_NETWORK": "0"}   # the request must leave Ruby; the endpoint is a closed port on this computer
    src = f"import sys\nsys.path[0:0] = {[str(home / 'scripts'), str(AGENT)]!r}\n" + REAL_NIGHT
    r = subprocess.run([sys.executable, "-c", src, "dream" if allowed else "judge"], capture_output=True, text=True,
                       timeout=300, cwd=str(tmp_path), env=child_env(env))
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr
    row = run_row(conn)
    if reason is None:
        assert row is None
    else:
        assert row["reason"].startswith(reason), dict(row)
