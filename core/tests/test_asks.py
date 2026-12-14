"""S6 look-up-only asks to other profiles (spec §7b): code-enforced locality (every lane × target), budgets
(≤ 6/day, ≤ 2/target, 1 in flight, 180 s timeout), fail-closed when the target's read-only guard is not installed,
the S3 self-ingestion tag on every ask, cloud tokens per ask, and answers stored only as the local model's
paraphrase (``source=profile:<name>``, inferred, never overriding an answer; raw answers never persisted).
All data invented; the run API and the router are fakes; nothing touches the network or a real Hermes home."""
from __future__ import annotations

import json
import logging
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import et
from router_helpers import FakeClock
from session_fixtures import db_for, make_root
from ruby import asks, learned, rollup, router, scanner, store

T0 = et(2026, 11, 23, 9, 30)  # Monday, weekday band
KEY = "invented-api-key-0001"
ANSWER = "Yes, the user is still looking for a small used hatchback and the budget is about nine thousand dollars."


# ---------- fakes ----------

def write_yaml(path: Path, doc: dict) -> None:
    import yaml
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc))


def profile_home(root: Path, target: str) -> Path:
    return root if target == "default" else root / "profiles" / target


GUARD = {"version": 1, "callers": ["default", "ruby"], "targets": ["business", "default", "work", "work-email"]}


def make_hermes(tmp_path, *, guard=GUARD, enabled=asks.TARGETS, disabled=(), keys=asks.TARGETS):
    root = make_root(tmp_path)
    manifest = {"name": "specialist-routing", "version": "1.1.0", "provides_hooks": ["pre_tool_call"]}
    if guard is not None:
        manifest["ruby_readonly"] = guard
    write_yaml(root / "plugins" / "specialist-routing" / "plugin.yaml", manifest)
    for t in asks.TARGETS:
        doc = {"plugins": {"enabled": ["specialist-routing"] if t in enabled else [],
                           "disabled": ["specialist-routing"] if t in disabled else []}}
        if t in keys:
            doc["platforms"] = {"api_server": {"enabled": True, "key": KEY, "port": 8642}}
        base = profile_home(root, t)
        cfg_path = base / "config.yaml"
        if t == "default":
            doc.setdefault("platforms", {}).setdefault("api_server", {})["port"] = 8642
        write_yaml(cfg_path, doc)
    return root


class FakeRuns:
    """The shared gateway run API (`/p/<profile>/v1/runs`), scripted. Records every call (method, url, key, body)."""

    def __init__(self, answer=ANSWER, polls=1, status="completed", usage=None, post_status=202, clock=None,
                 never_done=False):
        self.calls = []
        self.answer, self.polls, self.status, self.post_status = answer, polls, status, post_status
        self.usage = usage if usage is not None else {"input_tokens": 900, "output_tokens": 60, "total_tokens": 960}
        self.never_done = never_done
        self.n = 0

    def __call__(self, method, url, key, body=None, timeout=20):
        self.calls.append((method, url, key, body))
        if method == "POST" and url.endswith("/v1/runs"):
            return self.post_status, {"run_id": "run_abc", "status": "started"}
        if method == "POST" and url.endswith("/stop"):
            return 200, {"status": "stopping"}
        self.n += 1
        if self.never_done or self.n < self.polls:
            return 200, {"status": "running"}
        out = {"status": self.status, "output": self.answer}
        if self.usage:
            out["usage"] = self.usage
        return 200, out

    def posts(self):
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith("/v1/runs")]


class FakeRouter:
    """Local paraphrase model: returns the scripted facts (each call pops one; the last repeats)."""

    def __init__(self, *facts_lists, outcome="ok"):
        self.facts = [list(f) for f in facts_lists] or [[]]
        self.outcome = outcome
        self.calls = []

    def complete(self, messages, schema, schema_name="", deadline_s=0.0):
        self.calls.append((messages, schema_name))
        if self.outcome != "ok":
            return router.RouterResult(outcome=self.outcome)
        facts = self.facts[0] if len(self.facts) == 1 else self.facts.pop(0)
        return router.RouterResult(outcome="ok", data={"facts": facts}, tokens_in=50, tokens_out=20, model="m")


def para(text="Looking for a small used hatchback for the family, around 9k", category="finance", topic="car-search",
         ref="answer", conf=0.7):
    return {"fact": text, "category": category, "topic": topic, "entry_ref": ref, "confidence": conf}


def item(lane="personal", profile="default", local_only=None, source="session_scan", ref="scan:abc",
         text="Wants a cheap recent car for a family member", kind="todo", due="2026-11-30"):
    return {"ref": ref, "lane": lane, "source": source, "source_profile": profile,
            "local_only": (lane == "work") if local_only is None else local_only, "kind": kind, "text": text,
            "due": due, "session_ref": "s001", "confidence": 0.5}


@pytest.fixture
def env(tmp_path, data_dir):
    root = make_hermes(tmp_path)
    conn = store.open_store(data_dir)
    cfg = asks.parse_config({"schema": "ruby-asks/v1", "enabled": True, "hermes_root": str(root)})
    yield root, conn, cfg
    conn.close()


def do_ask(conn, cfg, it, target, runs=None, rtr=None, now=T0, clock=None):
    clock = clock or FakeClock()
    runs = runs or FakeRuns()
    out = asks.ask(conn, cfg, it, target, router=rtr or FakeRouter([para()]), now=now, http=runs,
                   sleep=clock.sleep, clock=clock.monotonic, trigger="test")
    return out, runs


# ---------- locality matrix (every lane × target) ----------

ITEMS = {
    "personal": item("personal", "default"),
    "personal_local_only": item("personal", "default", local_only=True),
    "business": item("business", "business"),
    "work_session": item("work", "work"),
    "work_mail_session": item("work", "work-email"),
    "work_mail_record": item("work", None, source="mail", ref="mail:9"),
    "work_calendar": item("work", None, source="calendar", ref="cal:U"),
}
MATRIX = {  # target -> mode (full | pointer) or None (refused)
    "personal":            {"default": "full", "business": None, "work": None, "work-email": None},
    "personal_local_only": {"default": "pointer", "business": None, "work": None, "work-email": None},
    "business":               {"default": "pointer", "business": "full", "work": None, "work-email": None},
    "work_session":         {"default": "pointer", "business": None, "work": "pointer", "work-email": "full"},
    "work_mail_session":    {"default": None, "business": None, "work": None, "work-email": "full"},
    "work_mail_record":     {"default": None, "business": None, "work": None, "work-email": "full"},
    "work_calendar":        {"default": "pointer", "business": None, "work": "pointer", "work-email": "full"},
}


@pytest.mark.parametrize("name,target", [(n, t) for n in MATRIX for t in asks.TARGETS])
def test_locality_matrix(name, target):
    mode, reason = asks.locality(ITEMS[name], target)
    assert mode == MATRIX[name][target], (name, target, reason)
    if mode is None:
        assert reason.startswith("locality:")


@pytest.mark.parametrize("name,target", [(n, t) for n in MATRIX for t in asks.TARGETS if MATRIX[n][t]])
def test_request_text_follows_the_mode(name, target):
    it = ITEMS[name]
    mode = MATRIX[name][target]
    text = asks.build_request(it, target, mode)
    assert text.startswith(scanner.RUBY_ASK_TAG)                       # S3 self-ingestion tag on every ask
    assert len(text) <= asks.MAX_REQUEST_CHARS
    if mode == "pointer":
        assert it["text"] not in text and "car" not in text.lower()     # pointers carry no item content
    else:
        assert it["text"] in text


def test_unknown_target_or_lane_refused():
    assert asks.locality(item(), "ruby")[0] is None
    assert asks.locality(item(), "assistant")[0] is None
    assert asks.locality(dict(item(), lane="mystery"), "default")[0] is None


@pytest.mark.parametrize("name,target", [(n, t) for n in MATRIX for t in asks.TARGETS if not MATRIX[n][t]])
def test_refused_locality_never_calls_the_target(env, name, target):
    root, conn, cfg = env
    out, runs = do_ask(conn, cfg, ITEMS[name], target)
    assert out["status"] == "refused" and out["reason"].startswith("locality:")
    assert runs.calls == []
    row = conn.execute("SELECT status, reason FROM asks").fetchone()
    assert row["status"] == "refused"


# ---------- the call: contract, tag, tokens, answer handling ----------

def test_ask_uses_the_run_api_contract_and_tags_the_session(env):
    root, conn, cfg = env
    out, runs = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert out["status"] == "answered"
    method, url, key, body = runs.posts()[0]
    assert url == "http://127.0.0.1:8642/p/default/v1/runs" and key == KEY
    assert body["session_id"].startswith(asks.SESSION_PREFIX) and asks.SESSION_PREFIX.startswith("spec-ro-")
    assert body["input"].startswith("[ruby-ask]") and "look-up only" in body["instructions"].lower()
    row = conn.execute("SELECT * FROM asks").fetchone()
    assert (row["target"], row["status"], row["mode"], row["tokens"], row["tokens_in"], row["tokens_out"],
            row["cloud"]) == ("default", "answered", "full", 960, 900, 60, 1)
    assert row["session_id"] == body["session_id"] and row["candidate_ref"] == "scan:abc"


def test_work_email_tokens_are_local_not_cloud(env):
    root, conn, cfg = env
    do_ask(conn, cfg, ITEMS["work_mail_session"], "work-email")
    row = conn.execute("SELECT cloud, tokens FROM asks").fetchone()
    assert (row["cloud"], row["tokens"]) == (0, 960)
    doc = rollup.build(conn, T0, {"mode": "shadow", "ramp": "week1"}, hold=False)
    assert doc["tokens"]["cloud_tokens_profile_asks"] == 0


def test_answer_becomes_paraphrased_profile_fact_and_raw_answer_never_persists(env, data_dir):
    root, conn, cfg = env
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert out["facts_added"] == 1
    f = [dict(r) for r in learned.active_facts(conn)]
    assert len(f) == 1
    assert (f[0]["source"], f[0]["inferred"], f[0]["lane"]) == ("profile:default", 1, "personal")
    assert json.loads(f[0]["evidence_ref"]) == [f"ask:{out['ask_id']}"]
    assert conn.execute("SELECT answer FROM asks").fetchone()["answer"] is None
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    blob = b"".join(p.read_bytes() for p in data_dir.iterdir() if p.is_file())
    assert b"nine thousand" not in blob and b"small used hatchback and the budget" not in blob


def test_copied_answer_is_retried_then_dropped(env):
    root, conn, cfg = env
    copied = para(text=ANSWER[:200])
    rtr = FakeRouter([copied], [copied])
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default", rtr=rtr)
    assert (out["status"], out["facts_added"], out["verbatim_rejected"]) == ("answered", 0, 1)
    assert len(rtr.calls) == 2                                           # one paraphrase retry
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0


def test_profile_answer_never_overrides_the_users_answer(env):
    root, conn, cfg = env
    learned.add_answer(conn, fact="Not shopping for a car any more", category="finance", topic="car-search",
                       now=T0 - timedelta(days=1))
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert out["facts_added"] == 0 and out["facts_suppressed"] == 1
    active = learned.active_facts(conn)
    assert [r["source"] for r in active] == ["answer"]


def test_paraphrase_unavailable_drops_answer_without_persisting(env):
    root, conn, cfg = env
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default", rtr=FakeRouter(outcome="offline"))
    assert (out["status"], out["reason"], out["facts_added"]) == ("answered", "paraphrase:offline", 0)
    assert conn.execute("SELECT answer FROM asks").fetchone()["answer"] is None


def test_answer_facts_from_work_targets_are_local_only(env):
    root, conn, cfg = env
    do_ask(conn, cfg, ITEMS["work_mail_session"], "work-email",
           rtr=FakeRouter([para(text="Follow-up form is still pending review", category="work", topic="w1")]))
    r = learned.active_facts(conn)[0]
    assert (r["lane"], r["local_only"], r["source"]) == ("work", 1, "profile:work-email")


def test_failed_rejected_and_empty_runs(env):
    root, conn, cfg = env
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default", runs=FakeRuns(status="failed"))
    assert (out["status"], out["reason"]) == ("failed", "run:failed")
    out, _ = do_ask(conn, cfg, ITEMS["business"], "business", runs=FakeRuns(post_status=403))
    assert (out["status"], out["reason"]) == ("failed", "rejected:http_403")
    out, _ = do_ask(conn, cfg, dict(ITEMS["business"], ref="scan:x2"), "business", runs=FakeRuns(answer="  "))
    assert (out["status"], out["reason"]) == ("failed", "empty")


def test_timeout_is_180_seconds_and_stops_the_run(env):
    root, conn, cfg = env
    clock = FakeClock()
    runs = FakeRuns(never_done=True)
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default", runs=runs, clock=clock)
    assert (out["status"], out["reason"]) == ("timeout", "timeout:180s")
    assert any(c[1].endswith("/run_abc/stop") for c in runs.calls)
    assert 180 <= clock.t - 1000.0 <= 185
    with pytest.raises(asks.ConfigError):
        asks.parse_config({"schema": "ruby-asks/v1", "timeout_s": 181})


# ---------- budgets + in flight ----------

def test_budget_two_per_target_and_six_per_day(env):
    root, conn, cfg = env
    plan = [("default", "personal"), ("default", "personal"), ("default", "personal"),
            ("business", "business"), ("business", "business"), ("work-email", "work_mail_session"),
            ("work-email", "work_mail_session"), ("work", "work_session"), ("work", "work_session")]
    got = []
    for i, (t, name) in enumerate(plan):
        out, _ = do_ask(conn, cfg, dict(ITEMS[name], ref=f"scan:{i}"), t, now=T0 + timedelta(minutes=i))
        got.append((t, out["status"], out.get("reason")))
    assert got[2] == ("default", "refused", "budget:target")
    assert [g[1] for g in got].count("answered") == 6
    assert got[-1] == ("work", "refused", "budget:daily")
    b = asks.budget(conn, T0 + timedelta(minutes=10))
    assert (b["used"], b["max"], b["by_target"]["default"], b["in_flight"]) == (6, 6, 2, 0)
    out, _ = do_ask(conn, cfg, dict(ITEMS["personal"], ref="scan:next"), "default", now=et(2026, 11, 24, 9, 30))
    assert out["status"] == "answered"                                    # a new local day


def test_refusals_do_not_consume_budget(env):
    root, conn, cfg = env
    for i in range(8):
        do_ask(conn, cfg, dict(ITEMS["personal"], ref=f"scan:r{i}"), "business")   # locality refusals
    assert asks.budget(conn, T0)["used"] == 0


def test_one_in_flight(env):
    root, conn, cfg = env
    store.add_ask(conn, target="business", question="q", now=T0 - timedelta(seconds=30), status="in_flight")
    out, runs = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert (out["status"], out["reason"]) == ("refused", "in_flight") and runs.calls == []


def test_stale_in_flight_is_reconciled_as_timeout(env):
    root, conn, cfg = env
    store.add_ask(conn, target="business", question="q", now=T0 - timedelta(minutes=30), status="in_flight")
    out, _ = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert out["status"] == "answered"
    assert tuple(conn.execute("SELECT status, reason FROM asks WHERE id = 1").fetchone()) == ("timeout", "orphaned")


def test_config_bounds():
    for bad in ({"daily_max": 7}, {"per_target_max": 3}, {"timeout_s": 0}, {"ambiguous_min": 0.8},
                {"nope": 1}, {"schema": "ruby-asks/v9"}):
        with pytest.raises(asks.ConfigError):
            asks.parse_config({"schema": "ruby-asks/v1", **bad})
    cfg = asks.parse_config({"schema": "ruby-asks/v1"})
    assert (cfg["daily_max"], cfg["per_target_max"], cfg["timeout_s"]) == (6, 2, 180)


# ---------- fail closed when the target's read-only guard is missing ----------

@pytest.mark.parametrize("over,why", [
    ({"guard": None}, "guard_missing:no_capability"),
    ({"guard": {**GUARD, "targets": ["business", "work"]}}, "guard_missing:target_not_guarded"),
    ({"guard": {**GUARD, "callers": ["default"]}}, "guard_missing:caller_not_allowed"),
    ({"guard": {**GUARD, "version": 0}}, "guard_missing:no_capability"),
    ({"enabled": ("business", "work", "work-email")}, "guard_missing:plugin_not_enabled"),
    ({"disabled": ("default",)}, "guard_missing:plugin_disabled"),
    ({"keys": ("business",)}, "guard_missing:no_key"),
])
def test_ask_refused_when_target_guard_missing(tmp_path, data_dir, over, why):
    root = make_hermes(tmp_path, **over)
    conn = store.open_store(data_dir)
    cfg = asks.parse_config({"schema": "ruby-asks/v1", "enabled": True, "hermes_root": str(root)})
    out, runs = do_ask(conn, cfg, ITEMS["personal"], "default")
    assert (out["status"], out["reason"]) == ("refused", why)
    assert runs.calls == []
    conn.close()


def test_guard_missing_when_plugin_absent(tmp_path):
    root = make_root(tmp_path)
    assert asks.guard_status(root, "default") == (False, "guard_missing:no_plugin")


# ---------- self-ingestion: Ruby never scans her own asks ----------

def test_ruby_ask_turns_in_a_target_store_are_never_scanned(tmp_path):
    root = make_hermes(tmp_path)
    req = asks.build_request(ITEMS["personal"], "default", "full")
    db = db_for(root, "default")
    t = T0 - timedelta(hours=2)
    normal = db.session(source="api_server", started=t, title="normal chat")
    db.msg(normal, "user", "before", t)
    db.msg(normal, "user", req, t)
    db.msg(normal, "assistant", "answer to ruby", t)
    db.close()
    import sqlite3
    c = sqlite3.connect(str(root / "state.db"))
    c.execute("INSERT INTO sessions(id, source, started_at, title, chat_type, profile_name) VALUES (?,?,?,?,?,?)",
              (asks.SESSION_PREFIX + "default-0123456789ab", "api_server", t.timestamp(), "untitled", "dm", "default"))
    c.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES (?,?,?,?)",
              (asks.SESSION_PREFIX + "default-0123456789ab", "user", "plain question without tag", t.timestamp()))
    c.commit()
    c.close()
    cfg = scanner.parse_config({"schema": "ruby-scan/v1", "hermes_root": str(root)})
    st = next(s for s in cfg["stores"] if s["profile"] == "default")
    ex = scanner.read_store(st, None, T0, cfg)
    assert [m["text"] for m in ex["messages"]] == ["before"]
    assert ex["counts"]["ruby_ask_excluded"] >= 2


# ---------- trigger (scan path, narrow, logged) ----------

def _cand(conn, ref, conf, *, lane="personal", profile="default", local_only=0, created=T0, status="open"):
    conn.execute("INSERT INTO candidates(item_ref, lane, source, status, created_at, kind, text, due, source_profile, "
                 "session_ref, message_ref, confidence, local_only) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (ref, lane, "session_scan", status, store.iso(created), "todo", f"Invented item {ref}",
                  "2026-11-30", profile, "s001", "m1", conf, local_only))


def test_trigger_asks_only_the_ambiguous_candidate_once(env, caplog):
    root, conn, cfg = env
    _cand(conn, "scan:sure", 0.9)
    _cand(conn, "scan:noise", 0.1)
    _cand(conn, "scan:maybe", 0.5)
    caplog.set_level(logging.INFO, logger="ruby.asks")
    clock = FakeClock()
    runs = FakeRuns()
    out = asks.maybe_ask(conn, cfg, FakeRouter([para()]), T0, http=runs, sleep=clock.sleep, clock=clock.monotonic)
    assert out["candidate_ref"] == "scan:maybe" and out["status"] == "answered"
    assert len(runs.posts()) == 1
    assert any("ruby ask" in r.getMessage() and "scan:maybe" in r.getMessage() for r in caplog.records)
    row = conn.execute("SELECT trigger FROM asks").fetchone()
    assert row["trigger"] == "ambiguous_candidate"
    again = asks.maybe_ask(conn, cfg, FakeRouter([para()]), T0 + timedelta(hours=9), http=runs, sleep=clock.sleep,
                           clock=clock.monotonic)
    assert again is None and len(runs.posts()) == 1                       # never the same candidate twice


def test_trigger_targets_the_source_profile(env):
    root, conn, cfg = env
    _cand(conn, "scan:atl", 0.45, lane="business", profile="business")
    clock = FakeClock()
    runs = FakeRuns()
    out = asks.maybe_ask(conn, cfg, FakeRouter([para(category="work", topic="w")]), T0, http=runs,
                         sleep=clock.sleep, clock=clock.monotonic)
    assert out["target"] == "business" and "/p/business/v1/runs" in runs.posts()[0][1]


def test_trigger_is_off_when_disabled_overnight_or_without_config(env, data_dir):
    root, conn, cfg = env
    _cand(conn, "scan:maybe", 0.5)
    runs = FakeRuns()
    off = asks.parse_config({"schema": "ruby-asks/v1", "enabled": False, "hermes_root": str(root)})
    assert asks.maybe_ask(conn, off, FakeRouter(), T0, http=runs) is None
    assert asks.maybe_ask(conn, cfg, FakeRouter(), et(2026, 11, 24, 2, 0), http=runs) is None
    assert asks.load(data_dir) is None                                      # no asks.json -> asks disabled
    assert runs.calls == []


def test_scan_runs_ask_after_a_successful_scan(tmp_path, data_dir):
    from ruby import scan_tick
    root = make_hermes(tmp_path)
    (data_dir / "scan.json").write_text(json.dumps({"schema": "ruby-scan/v1", "hermes_root": str(root),
                                                    "memory": {"enabled": False}}))
    (data_dir / "asks.json").write_text(json.dumps({"schema": "ruby-asks/v1", "enabled": True,
                                                    "hermes_root": str(root)}))
    conn = store.open_store(data_dir)
    _cand(conn, "scan:maybe", 0.5)
    calls = []

    def fake_maybe(c, cfg, rtr, now, **kw):
        calls.append(now)
        return None
    import ruby.asks as asks_mod
    orig = asks_mod.maybe_ask
    asks_mod.maybe_ask = fake_maybe
    try:
        scan_tick.maybe_run(conn, data_dir, et(2026, 11, 23, 9, 0), router=FakeRouter())
    finally:
        asks_mod.maybe_ask = orig
    assert calls == [et(2026, 11, 23, 9, 0)]
    conn.close()


# ---------- metrics + rubyctl ----------

def test_rollup_asks_by_target_and_outcome(env):
    root, conn, cfg = env
    do_ask(conn, cfg, ITEMS["personal"], "default")
    do_ask(conn, cfg, dict(ITEMS["personal"], ref="scan:2"), "business")                       # refused
    do_ask(conn, cfg, dict(ITEMS["business"], ref="scan:3"), "business", runs=FakeRuns(status="failed"))
    doc = rollup.build(conn, T0, {"mode": "shadow", "ramp": "week1"}, hold=False)
    pa = doc["productivity"]["profile_asks"]
    assert (pa["asked"], pa["answered"]) == (2, 1)
    assert pa["by_target"]["default"] == {"answered": 1}
    assert pa["by_target"]["business"] == {"refused": 1, "failed": 1}
    assert doc["tokens"]["cloud_tokens_profile_asks"] == 1920
    assert doc["productivity"]["ask_budget"] == {"used": 2, "max": 6}


def test_rubyctl_asks_list_and_status_budgets(env, data_dir, capsys, monkeypatch):
    root, conn, cfg = env
    do_ask(conn, cfg, ITEMS["personal"], "default")
    import rubyctl
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "asks", "list", "--data-dir", str(data_dir), "--json"])
    assert rubyctl.main() == 0
    got = json.loads(capsys.readouterr().out)
    assert got[0]["target"] == "default" and got[0]["status"] == "answered" and "question" not in got[0]
    out = rubyctl.budgets_report(data_dir, T0)
    assert "asks 1/6" in out and "questions 0/1" in out and "default 1/2" in out
