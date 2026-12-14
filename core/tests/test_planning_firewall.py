"""Planning logic ``firewall``: production / demo / synthetic separation at the real source boundaries.

Policy is explicit (``collectors.json`` ``firewall`` block, ``ruby-firewall/v1``); provenance comes from the trusted
config structure (harness seams) and the operator's declarations, never from names or record contents. Everything
here is synthetic and injected; nothing is live.
"""
from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime

import pytest
from pathlib import Path

from collector_helpers import NOW
from conftest import et
from ruby import mail_triage as mt
from ruby import planning_firewall as fw
from ruby import paths, snapshot, store, tick
from ruby.collectors import base, bills, calendar, config as ccfg, mail, notes, notes_apple, reminders, todoist, travel, weather
from test_snapshot import FETCHED, fakes, ok

import ruby_mail_triage

LOOP = "http://127.0.0.1:8765/"
SYNTH_TASK = {"id": "77", "content": "Synthetic fixture task", "project_id": "1", "priority": 4,
              "due": {"date": "2026-11-23", "is_recurring": False}}


class SpyHttp:
    """Any HTTP call is recorded; answers with one synthetic Todoist task / empty weather."""

    def __init__(self):
        self.calls: list[str] = []

    def __call__(self, url, headers=None, timeout=15.0):
        self.calls.append(url)
        if "projects" in url:
            return 200, {"results": [{"id": "1", "name": "Inbox"}], "next_cursor": None}
        if "tasks" in url:
            return 200, {"results": [SYNTH_TASK], "next_cursor": None}
        return 200, {}


def doc(firewall=None, **sections):
    d = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, **sections}
    if firewall is not None:
        d["firewall"] = firewall
    return d


def pol(environment, strict=True, **sources):
    return {"schema": fw.SCHEMA, "environment": environment, "strict": strict, "sources": sources}


# ---------- policy + structure ----------

def test_no_policy_keeps_legacy_config_and_paths_unchanged():
    d = doc(todoist={"base_url": LOOP}, weather={"lat": 1, "lon": 2}, bills={"path": "/x/bills.md"})
    cfg = ccfg.parse(copy.deepcopy(d))
    assert "firewall" not in cfg and all(fw.KEY not in cfg[s] for s in ("todoist", "weather", "bills"))
    spy = SpyHttp()
    res = todoist.collect(cfg["todoist"], NOW, http=spy, env={"TODOIST_API_KEY": "k"})
    assert res.coverage["ok"] and spy.calls                     # legacy seam path still works with no policy
    assert fw.admit(None, fw.UNKNOWN) == (True, "no_policy")
    assert fw.check_output(None, "live", {fw.UNKNOWN}) == (True, "no_policy")


@pytest.mark.parametrize("block", [
    "production", {"environment": "staging"}, {"strict": True}, {"environment": "production", "strict": "yes"},
    {"environment": "production", "sources": {"todoist": "prod"}}, {"environment": "production", "extra": 1},
    {"environment": "production", "schema": "ruby-firewall/v0"}, {"environment": "production", "sources": []},
])
def test_policy_block_is_validated_fail_closed(block):
    with pytest.raises(ccfg.ConfigError):
        ccfg.parse(doc(block, weather={"lat": 1, "lon": 2}))


def test_strict_defaults_to_true_and_policy_is_not_forgeable_from_json():
    cfg = ccfg.parse(doc({"environment": "production"}, weather={"lat": 1, "lon": 2}))
    assert isinstance(cfg["firewall"], fw.Policy) and cfg["firewall"]["strict"] is True
    # A section cannot smuggle its own admission: ``_`` keys are dropped by parse, and a non-Admission stamp refuses.
    cfg = ccfg.parse(doc(pol("production"), weather={"lat": 1, "lon": 2, "_firewall": {"admitted": True}}))
    assert isinstance(cfg["weather"][fw.KEY], fw.Admission)
    forged = {"lat": 1, "lon": 2, fw.KEY: {"admitted": True, "provenance": "production"}}
    spy = SpyHttp()
    assert weather.collect(forged, NOW, http=spy).coverage["error"] == "firewall_refused" and spy.calls == []


@pytest.mark.parametrize("source,sec,top,expected", [
    ("todoist", {}, {}, "live"), ("todoist", {"base_url": LOOP}, {}, "seam"),
    ("weather", {"base_url": LOOP + "f"}, {}, "seam"), ("calendar", {}, {"json_dir": str(Path(__file__).resolve().parent / "fx")}, "seam"),
    ("reminders", {}, {}, "live"), ("travel", {"osrm": {"enabled": True}}, {"json_dir": str(Path(__file__).resolve().parent / "fx")}, "mixed"),
    ("travel", {"osrm": {"enabled": False}}, {"json_dir": str(Path(__file__).resolve().parent / "fx")}, "seam"),
    ("mail", {"mail_home": "/m", "accounts_db": "/a"}, {}, "seam"), ("mail", {"mail_home": "/m"}, {}, "mixed"),
    ("mail", {}, {}, "live"), ("bills", {"path": "/b"}, {}, "path"), ("notes_obsidian", {"vault": "/v"}, {}, "path"),
    ("notes_apple", {}, {}, "live"), ("some_future_source", {}, {}, "path"),
])
def test_structure_is_derived_from_seams_not_names(source, sec, top, expected):
    assert fw.structure(source, sec, {"almanac": top}) == expected


def test_declarations_cannot_contradict_structure():
    with pytest.raises(ccfg.ConfigError, match="firewall_contradiction"):   # live endpoint labelled demo
        ccfg.parse(doc(pol("demo", todoist="demo"), todoist={}))
    with pytest.raises(ccfg.ConfigError, match="firewall_contradiction"):   # harness seam labelled production
        ccfg.parse(doc(pol("production", todoist="production"), todoist={"base_url": LOOP}))


# ---------- strict mode fails closed ----------

@pytest.mark.parametrize("policy,sections,reason", [
    (pol("production"), {"todoist": {"base_url": LOOP}}, "unknown_provenance"),            # undeclared seam
    (pol("production"), {"bills": {"path": "/b"}}, "unknown_provenance"),                  # undeclared path
    (pol("production", weather="synthetic"), {"weather": {"base_url": LOOP + "f", "lat": 1, "lon": 2},
                                              "todoist": {}}, "non_production_input"),     # mixed config
    (pol("demo"), {"todoist": {}}, "production_input"),                                    # demo reading live
    (pol("synthetic", todoist="demo"), {"todoist": {"base_url": LOOP}}, "non_synthetic_input"),
    (pol("demo"), {"almanac": {"json_dir": str(Path(__file__).resolve().parent / "fx")}, "calendar": {}, "travel": {}}, "mixed_source"),
])
def test_strict_refuses_unknown_mixed_and_crossed_sources(policy, sections, reason):
    with pytest.raises(ccfg.ConfigError, match=reason):
        ccfg.parse(doc(policy, **sections))


def test_strict_accepts_clean_production_and_clean_demo():
    prod = ccfg.parse(doc(pol("production", bills="production"), todoist={}, mail={}, bills={"path": "/b"}))
    assert {s: prod[s][fw.KEY]["provenance"] for s in ("todoist", "mail", "bills")} == dict.fromkeys(
        ("todoist", "mail", "bills"), "production")
    demo = ccfg.parse(doc(pol("demo", calendar="demo", travel="synthetic", todoist="synthetic"),
                          almanac={"json_dir": str(Path(__file__).resolve().parent / "fx")}, calendar={}, travel={"osrm": {"enabled": False}},
                          todoist={"base_url": LOOP}))
    assert all(demo[s][fw.KEY]["admitted"] for s in ("calendar", "travel", "todoist"))
    # A disabled section is never collected, so it never blocks a strict config.
    assert ccfg.parse(doc(pol("production"), todoist={"base_url": LOOP, "enabled": False}))


# ---------- the collector boundary: refused sources are never read ----------

def test_non_strict_production_refuses_synthetic_source_before_any_read():
    cfg = ccfg.parse(doc(pol("production", strict=False, todoist="synthetic"), todoist={"base_url": LOOP},
                         weather={"lat": 1, "lon": 2}))
    spy = SpyHttp()
    res = todoist.collect(cfg["todoist"], NOW, http=spy, env={"TODOIST_API_KEY": "k"})
    assert (res.records, res.coverage["error"], spy.calls) == ([], "firewall_refused", [])
    assert cfg["todoist"][fw.KEY]["reason"] == "non_production_input"
    res = weather.collect(cfg["weather"], NOW, http=spy)
    assert spy.calls and res.coverage["error"] != "firewall_refused"     # production weather still read


def test_demo_environment_never_reads_live_sources():
    cfg = ccfg.parse(doc(pol("demo", strict=False), todoist={}, calendar={}, mail={}))
    spy, cal_calls, mail_calls = SpyHttp(), [], []
    assert todoist.collect(cfg["todoist"], NOW, http=spy, env={"TODOIST_API_KEY": "k"}).coverage["error"] == \
        "firewall_refused"
    assert calendar.collect(cfg["calendar"], NOW, almanac=lambda *a, **k: cal_calls.append(a)).coverage["error"] == \
        "firewall_refused"
    assert calendar.collect_places(cfg["calendar"], NOW, almanac=lambda *a, **k: cal_calls.append(a)) \
        .coverage["error"] == "firewall_refused"
    assert mail.collect(cfg["mail"], NOW, open_index=lambda: mail_calls.append(1)).coverage["error"] == \
        "firewall_refused"
    assert (spy.calls, cal_calls, mail_calls) == ([], [], [])


def test_demo_seam_declared_demo_is_admitted_and_read():
    cfg = ccfg.parse(doc(pol("demo", todoist="demo"), todoist={"base_url": LOOP}))
    spy = SpyHttp()
    res = todoist.collect(cfg["todoist"], NOW, http=spy, env={"TODOIST_API_KEY": "k"})
    assert res.coverage["ok"] and len(res.records) == 1 and all(u.startswith(LOOP) for u in spy.calls)


def test_bills_and_travel_honour_the_gate(tmp_path):
    p = tmp_path / "bills.md"
    p.write_text("| payee | amount | due |\n|---|---|---|\n| Example Utility | 10 | 2026-11-24 |\n")
    cfg = ccfg.parse(doc(pol("production", strict=False, bills="synthetic"), bills={"path": str(p)}))
    assert bills.collect(cfg["bills"], NOW).coverage["error"] == "firewall_refused"
    cfg = ccfg.parse(doc(pol("production", strict=False), almanac={"json_dir": str(Path(__file__).resolve().parent / "fx")}, travel={}))
    calls = []
    res = travel.collect(cfg["travel"], NOW, [], almanac=lambda *a, **k: calls.append(a),
                         geocode=lambda *a: calls.append(a), route=lambda *a: calls.append(a))
    assert res.coverage["error"] == "firewall_refused" and calls == []
    assert cfg["travel"][fw.KEY]["provenance"] == "mixed"


def test_notes_and_reminders_gate_including_the_learned_scan_path(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "n.md").write_text("# Synthetic note\nbody")
    cfg = ccfg.parse(doc(pol("production", strict=False, notes_obsidian="synthetic"),
                         notes={"obsidian": {"vault": str(vault)}}))
    runs = []
    assert cfg["notes_obsidian"][fw.KEY]["admitted"] is False
    assert notes.memory_records(cfg, NOW) == []          # learned-scan path: the stamp survives scan_section
    from ruby.collectors import notes_obsidian
    assert notes_obsidian.collect(notes.scan_section(cfg, "notes_obsidian"), NOW).coverage["error"] == \
        "firewall_refused"
    demo = ccfg.parse(doc(pol("demo", strict=False), notes={"apple": {}}, reminders={}))
    assert notes_apple.collect(demo["notes_apple"], NOW, run=lambda *a: runs.append(a)).coverage["error"] == \
        "firewall_refused"
    assert reminders.collect(demo["reminders"], NOW, almanac=lambda *a, **k: runs.append(a)).coverage["error"] == \
        "firewall_refused"
    assert runs == []


def test_snapshot_drops_refused_source_and_reports_input_provenance():
    cfg = ccfg.parse(doc(pol("production", strict=False, todoist="synthetic"), calendar={}, todoist={"base_url": LOOP}))
    spy = SpyHttp()
    fns, _ = fakes(todoist=lambda sec, now: todoist.collect(sec, now, http=spy, env={"TODOIST_API_KEY": "k"}))
    fns = {k: fns[k] for k in ("calendar", "todoist")}
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert {c["source"]: c["error"] for c in snap["coverage"]}["todoist"] == "firewall_refused"
    assert not [r for r in snap["records"] if r["source"] == "todoist"] and spy.calls == []
    assert fw.input_provenances(cfg, snap) == {"production"}
    assert [a["source"] for a in fw.refusals(cfg)] == ["todoist"]


def test_guard_collectors_gates_injected_collector_functions():
    cfg = ccfg.parse(doc(pol("production", strict=False, todoist="synthetic"), calendar={}, todoist={"base_url": LOOP}))
    called = []
    fns = fw.guard_collectors(cfg, {"calendar": lambda sec, now: ok("calendar", []),
                                    "todoist": lambda sec, now: called.append(1)})
    snap = snapshot.build(cfg, NOW, collectors=fns)
    assert called == [] and {c["source"]: c["error"] for c in snap["coverage"]}["todoist"] == "firewall_refused"
    plain = {"calendar": lambda sec, now: ok("calendar", [])}
    assert fw.guard_collectors(ccfg.parse(doc(calendar={})), plain) is plain      # no policy: untouched


# ---------- the real tick entry: rejected inputs never enter the production store ----------

def _dump(data_dir) -> str:
    conn = sqlite3.connect(str(paths.db_path(data_dir)))
    try:
        return "\n".join(conn.iterdump())
    finally:
        conn.close()


def test_tick_strict_production_with_synthetic_seam_is_held(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(doc(pol("production"), calendar={},
                                                             todoist={"base_url": LOOP})))
    spy = SpyHttp()
    fns, _ = fakes(todoist=lambda sec, now: todoist.collect(sec, now, http=spy, env={"TODOIST_API_KEY": "k"}))
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid") and spy.calls == []
    assert "Synthetic fixture task" not in _dump(data_dir)


def test_tick_non_strict_production_never_ingests_synthetic_records(data_dir):
    (data_dir / "collectors.json").write_text(json.dumps(doc(
        pol("production", strict=False, todoist="synthetic"), calendar={}, todoist={"base_url": LOOP})))
    spy = SpyHttp()
    fns, _ = fakes(todoist=lambda sec, now: todoist.collect(sec, now, http=spy, env={"TODOIST_API_KEY": "k"}))
    fns = {k: fns[k] for k in ("calendar", "todoist")}
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert rec["decision"] == "ran_noop" and spy.calls == []
    conn = store.open_store(data_dir)
    try:
        cov = json.loads(conn.execute("SELECT coverage FROM ticks ORDER BY id DESC LIMIT 1").fetchone()[0])
    finally:
        conn.close()
    assert {c["source"]: (c["error"], c["n"]) for c in cov["sources"]}["todoist"] == ("firewall_refused", 0)
    assert "Synthetic fixture task" not in _dump(data_dir) and "todoist:77" not in _dump(data_dir)


# ---------- downstream outputs ----------

@pytest.mark.parametrize("policy,sink,provs,expected", [
    (pol("production"), "live", {"production"}, (True, "match")),
    (pol("production"), "live", set(), (True, "match")),
    (pol("production"), "live", {"production", "synthetic"}, (False, "non_production_input")),
    (pol("production"), "live", {"unknown"}, (False, "unknown_provenance")),
    (pol("production", strict=False), "live", {"unknown"}, (True, "unknown_permitted")),
    (pol("production"), "live", {"mixed"}, (False, "mixed_source")),
    (pol("demo"), "live", {"demo"}, (False, "non_production_environment")),
    (pol("demo", strict=False), "live", {"synthetic"}, (False, "non_production_environment")),
    (pol("demo"), "simulated", {"demo", "synthetic"}, (True, "simulated")),
    (pol("demo"), "simulated", {"production"}, (False, "production_input")),
    (pol("production"), "broadcast", {"production"}, (False, "unknown_sink")),
])
def test_check_output(policy, sink, provs, expected):
    assert fw.check_output(fw.parse_policy(policy), sink, provs) == expected


def test_require_output_raises_content_free_code():
    with pytest.raises(fw.FirewallError) as exc:
        fw.require_output(fw.parse_policy(pol("demo")), "live", {"demo"})
    assert exc.value.code == "non_production_environment"


# ---------- store binding + refusal log ----------

def test_store_binding_keeps_environments_apart_without_committing():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    prod, demo = fw.parse_policy(pol("production")), fw.parse_policy(pol("demo"))
    assert fw.bind_store(conn, None, NOW) == "unbound"
    conn.execute("BEGIN")
    assert fw.bind_store(conn, prod, NOW) == "bound" and conn.in_transaction       # caller's transaction left open
    conn.execute("COMMIT")
    assert fw.bind_store(conn, prod, NOW) == "match"
    for policy, code in ((demo, "store_environment_mismatch"), (None, "store_policy_missing")):
        with pytest.raises(fw.FirewallError) as exc:
            fw.bind_store(conn, policy, NOW)
        assert exc.value.code == code
    row = conn.execute("SELECT environment, bound_at FROM planning_firewall_binding").fetchone()
    assert row[0] == "production" and row[1].endswith("-05:00")                     # Ruby local time
    with pytest.raises(ValueError):
        fw.bind_store(conn, prod, datetime(2026, 11, 23, 9, 0))                     # naive now refused


def test_refusal_log_is_content_free_and_idempotent():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    cfg = ccfg.parse(doc(pol("production", strict=False, todoist="synthetic"), todoist={"base_url": LOOP}))
    assert fw.log_refusals(conn, cfg, NOW, where="tick") == 1
    assert fw.log_refusals(conn, cfg, NOW, where="tick") == 1
    rows = conn.execute("SELECT at, where_, source, provenance, reason FROM planning_firewall_events").fetchall()
    assert len(rows) == 2 and rows[0][1:] == ("tick", "todoist", "synthetic", "non_production_input")
    with pytest.raises(ValueError):
        fw.log_refusals(conn, cfg, NOW, where="Free text with a subject line")


def test_admit_records_generic_guard_for_other_paths():
    prod = fw.parse_policy(pol("production"))
    recs = [{"ref": "a"}]
    assert fw.admit_records(prod, "production", recs) == (recs, None)
    assert fw.admit_records(prod, "demo", recs) == ([], "non_production_input")
    assert fw.admit_records(prod, "made-up", recs) == ([], "unknown_provenance")


# ---------- mail triage boundary ----------

def _triage_dir(tmp_path, firewall, name="data", **mail_sec):
    d = tmp_path / name
    d.mkdir()
    (d / "collectors.json").write_text(json.dumps(doc(firewall, mail=mail_sec)))
    return d


def test_mail_triage_refuses_synthetic_store_in_production_before_reading(tmp_path, monkeypatch):
    d = _triage_dir(tmp_path, pol("production"))
    touched = []
    monkeypatch.setattr(mail, "default_index_path", lambda *a: touched.append(a))
    mapping = mt.read_collectors_mail(d)
    with pytest.raises(mt.TriageError, match="firewall_refused"):
        mt.default_stores(mapping, tmp_path / "Mail", tmp_path / "Accounts4.sqlite")
    assert touched == []
    out = []
    rc = ruby_mail_triage.main(["--data-dir", str(d), "--personal", "triage.fixture@icloud.com", "--no-model",
                                "--mail-home", str(tmp_path / "Mail"), "--accounts-db", str(tmp_path / "a.sqlite")],
                               now=NOW, out=type("W", (), {"write": lambda s, x: out.append(x)})())
    assert rc == 1 and json.loads("".join(out))["code"] == "firewall_refused" and touched == []


def test_mail_triage_demo_refuses_real_store_and_admits_declared_synthetic(tmp_path, monkeypatch):
    touched = []
    monkeypatch.setattr(mail, "default_index_path", lambda home=None: touched.append(home) or tmp_path / "EI")
    d = _triage_dir(tmp_path, pol("demo"))
    with pytest.raises(mt.TriageError, match="firewall_refused"):
        mt.default_stores(mt.read_collectors_mail(d))                                   # real ~/Library/Mail
    assert touched == []
    d2 = _triage_dir(tmp_path, pol("demo", mail="synthetic"), "d2")
    stores = mt.default_stores(mt.read_collectors_mail(d2), str(tmp_path / "M"), str(tmp_path / "A"))
    assert len(stores) == 3 and touched == [str(tmp_path / "M")]


def test_mail_triage_policy_errors_and_legacy(tmp_path):
    assert mt.read_collectors_mail(None) == {}
    with pytest.raises(mt.TriageError, match="firewall_invalid"):
        mt.read_collectors_mail(_triage_dir(tmp_path, {"environment": "nowhere"}))
    raw = {"accounts": {}, "_firewall": {"environment": "production"}}               # JSON cannot forge a policy
    legacy = mt.read_collectors_mail(_triage_dir(tmp_path, None, "legacy", **raw))
    assert legacy == raw and not isinstance(legacy.get("_firewall"), fw.Policy)
    with pytest.raises(mt.TriageError, match="demo_address"):                        # existing gate preserved
        mt.parse_options(["demo.user@icloud.com"], [])