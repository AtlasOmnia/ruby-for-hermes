"""The planning firewall wired at the real runtime input / store / output boundaries.

Inputs: every snapshot (injected collectors too), the places pass, intake file drops, the session scan (learning) and
gym outcomes (simulated learning). Store: the tick binds ``ruby.db`` to one environment and refuses a downgrade.
Outputs: ``sender.send_text`` (every surface, every channel), ``deliver_offer`` and the day driver's live gate, dream
external stages, and :func:`ruby.planning_boundary.require_live` for other callers. Production provisioning is explicit
(``rubyctl install --production`` / ``rubyctl firewall provision``). Synthetic data only; nothing is live.
"""
from __future__ import annotations

import json
import sqlite3
import uuid

import pytest
from types import SimpleNamespace

from collector_helpers import NOW
from conftest import et
from send_helpers import FakeTelegram, write_env
from test_snapshot import fakes, ok
from ruby import dream, controls, learn, mail_triage as mt, planning_boundary as mb, planning_firewall as fw
from ruby import paths, scanner, sender, snapshot, store, tick
from ruby.collectors import config as ccfg
from ruby.dayplan import driver
from ruby.validate import Verdict

import rubyctl

T0 = et(2026, 11, 23, 9, 0)
LOOP = "http://127.0.0.1:8765/"


def pol(environment, strict=True, **sources):
    return {"schema": fw.SCHEMA, "environment": environment, "strict": strict, "sources": sources}


def write_collectors(data, firewall=None, **sections):
    """``calendar`` (live Almanac) is on unless the policy is non-production: there a live source is refused."""
    live_ok = firewall is None or firewall.get("environment") == "production"
    doc = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, **({"calendar": {}} if live_ok else {}),
           **sections}
    if firewall is not None:
        doc["firewall"] = firewall
    (data / "collectors.json").write_text(json.dumps(doc))
    return doc


def binding_row(data):
    conn = sqlite3.connect(str(paths.db_path(data)))
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'planning_firewall_binding'").fetchone() is None:
            return None
        return conn.execute("SELECT environment, strict FROM planning_firewall_binding").fetchone()
    finally:
        conn.close()


def last_tick(data):
    conn = store.open_store(data)
    try:
        return dict(conn.execute("SELECT decision, reason FROM ticks ORDER BY id DESC LIMIT 1").fetchone())
    finally:
        conn.close()


def cal_only():
    fns, _ = fakes()
    return {"calendar": fns["calendar"]}


# ---------- require_live: the shared output gate ----------

def test_require_live_legacy_and_production(data_dir):
    assert mb.require_live(data_dir) == "no_policy"                      # nothing configured: legacy, unchanged
    write_collectors(data_dir)
    assert mb.require_live(data_dir) == "no_policy"                      # collectors without a block: legacy
    write_collectors(data_dir, pol("production"))
    assert mb.require_live(data_dir) == "match"
    assert mb.live_refusal(data_dir) is None


@pytest.mark.parametrize("firewall,sections,code", [
    (pol("demo"), {}, "non_production_environment"),
    (pol("synthetic"), {}, "non_production_environment"),
    (pol("production"), {"todoist": {"base_url": LOOP}}, "firewall_config_invalid"),     # strict: undeclared seam
    ({"environment": "staging"}, {}, "firewall_config_invalid"),
])
def test_require_live_denies(data_dir, firewall, sections, code):
    write_collectors(data_dir, firewall, **sections)
    with pytest.raises(fw.FirewallError) as exc:
        mb.require_live(data_dir)
    assert exc.value.code == code
    assert mb.live_refusal(data_dir) == f"firewall:{code}"


# ---------- store binding: the tick pins ruby.db; a downgrade is held ----------

def test_legacy_tick_creates_no_binding(data_dir):
    write_collectors(data_dir)
    rec = tick.run(now=T0, collectors=cal_only())
    assert rec["decision"] == "ran_noop" and binding_row(data_dir) is None


@pytest.mark.parametrize("downgrade,reason", [
    (None, "firewall_store_policy_missing"),
    (pol("demo"), "firewall_store_environment_mismatch"),
    (pol("production", strict=False), "firewall_store_strict_downgrade"),
])
def test_tick_binds_production_and_holds_a_downgrade(data_dir, downgrade, reason):
    write_collectors(data_dir, pol("production"))
    assert tick.run(now=T0, collectors=cal_only())["decision"] == "ran_noop"
    assert binding_row(data_dir) == ("production", 1)
    write_collectors(data_dir, downgrade)
    rec = tick.run(now=et(2026, 11, 23, 9, 30), collectors=cal_only())
    assert (rec["decision"], rec["reason"]) == ("held", reason)
    assert last_tick(data_dir) == {"decision": "held", "reason": reason}
    with pytest.raises(fw.FirewallError):
        mb.require_live(data_dir)                                        # every other output sees it too
    assert binding_row(data_dir) == ("production", 1)                    # the binding itself never moves


def test_removing_collectors_json_on_a_bound_store_is_held(data_dir):
    write_collectors(data_dir, pol("production"))
    tick.run(now=T0, collectors=cal_only())
    (data_dir / "collectors.json").unlink()
    rec = tick.run(now=et(2026, 11, 23, 9, 30))
    assert (rec["decision"], rec["reason"]) == ("held", "firewall_store_policy_missing")


def test_non_strict_binding_ratchets_to_strict(data_dir):
    write_collectors(data_dir, pol("production", strict=False))
    tick.run(now=T0, collectors=cal_only())
    assert binding_row(data_dir) == ("production", 0)
    write_collectors(data_dir, pol("production"))
    tick.run(now=et(2026, 11, 23, 9, 30), collectors=cal_only())
    assert binding_row(data_dir) == ("production", 1)


# ---------- inputs ----------

def test_snapshot_gates_plain_injected_collectors():
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "firewall": pol("production", strict=False, todoist="synthetic"),
                      "calendar": {}, "todoist": {"base_url": LOOP}})
    called = []
    snap = snapshot.build(cfg, NOW, collectors={"calendar": lambda sec, now: ok("calendar", []),
                                                "todoist": lambda sec, now: called.append(1) or ok("todoist", [])})
    assert called == []
    assert {c["source"]: c["error"] for c in snap["coverage"]}["todoist"] == "firewall_refused"


def test_places_pass_gates_injected_calendar_places(data_dir):
    write_collectors(data_dir, pol("production", strict=False, calendar="synthetic"),
                     almanac={"json_dir": str(data_dir)})                # a synthetic seam in production: refused
    called = []
    tick._places_step(data_dir, ccfg.load(data_dir), T0,
                      {"calendar_places": lambda sec, now: called.append(1) or ok("calendar_places", [])})
    assert called == []


def _intake(data, name="sidecar"):
    (data / "intake.json").write_text(json.dumps({"schema": "ruby-intake/v1", "sources": {name: {
        "max_per_day": 10, "live": "any", "counts_toward_precision": True, "mute_namespace": "side-items"}}}))
    item_id = str(uuid.uuid4())
    drop = data / "intake" / name
    drop.mkdir(parents=True)
    (drop / f"{item_id}.json").write_text(json.dumps({
        "schema": "ruby-intake-item/v1", "id": item_id, "source": name, "item_ref": "task:one", "lane": "personal",
        "kind": "deadline", "text": "A synthetic intake item", "due": "2026-11-23",
        "expires_at": "2026-11-24T14:00:00-05:00", "deadline": True}))
    return drop / f"{item_id}.json"


def _candidates(data):
    conn = store.open_store(data)
    try:
        return conn.execute("SELECT count(*) FROM candidates WHERE source LIKE 'ext:%'").fetchone()[0]
    finally:
        conn.close()


def test_intake_strict_undeclared_source_holds_the_tick(data_dir):
    write_collectors(data_dir, pol("production"))
    item = _intake(data_dir)
    rec = tick.run(now=T0, collectors=cal_only())
    assert (rec["decision"], rec["reason"]) == ("held", "config_invalid") and item.exists()


def test_intake_non_strict_refused_source_is_never_read(data_dir):
    write_collectors(data_dir, pol("production", strict=False, **{"intake:sidecar": "synthetic"}))
    item = _intake(data_dir)
    assert tick.run(now=T0, collectors=cal_only())["decision"] == "ran_noop"
    assert item.exists() and _candidates(data_dir) == 0


def test_intake_declared_production_source_is_ingested(data_dir):
    write_collectors(data_dir, pol("production", **{"intake:sidecar": "production"}))
    item = _intake(data_dir)
    tick.run(now=T0, collectors=cal_only())
    assert not item.exists() and _candidates(data_dir) == 1


def _scan(data, root, **extra):
    (data / "scan.json").write_text(json.dumps({"schema": "ruby-scan/v1", "hermes_root": str(root),
                                                "stores": [{"profile": "default", "lane": "personal"}], **extra}))


def test_scan_stores_are_gated_learning_input(data_dir, tmp_path):
    root = tmp_path / "hermes-fixture"                                   # a harness root: an operator path
    root.mkdir()
    _scan(data_dir, root)
    assert len(scanner.load(data_dir)["stores"]) == 4                    # legacy: unchanged
    write_collectors(data_dir, pol("production"))
    with pytest.raises(scanner.ConfigError, match="firewall_refused"):
        scanner.load(data_dir)                                           # strict: undeclared session stores
    assert learn.default_sessions(data_dir)(T0, T0) == []
    write_collectors(data_dir, pol("production", strict=False, **{"scan:default": "synthetic"}))
    cfg = scanner.load(data_dir)                                         # non-strict: the refused store is dropped,
    assert [s["profile"] for s in cfg["stores"]] == ["business", "work", "work-email"]   # undeclared = unknown, permitted
    write_collectors(data_dir, pol("demo", **{f"scan:{p}": "demo" for p in scanner.PROFILES}))
    assert len(scanner.load(data_dir)["stores"]) == 4                    # declared demo harness stores: admitted


def test_scan_real_session_stores_are_production_and_refused_in_demo(data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".hermes").mkdir()
    _scan(data_dir, "~/.hermes")
    write_collectors(data_dir, pol("demo"))
    with pytest.raises(scanner.ConfigError, match="firewall_refused"):
        scanner.load(data_dir)
    write_collectors(data_dir, pol("production"))
    assert len(scanner.load(data_dir)["stores"]) == 4
    write_collectors(data_dir, pol("production", **{"scan:default": "demo"}))
    with pytest.raises(scanner.ConfigError, match="firewall_contradiction"):
        scanner.load(data_dir)


def test_gym_outcomes_are_never_learned_into_production(data_dir, capsys):
    write_collectors(data_dir, pol("production"))
    missing = data_dir / "never-read.jsonl"
    assert rubyctl.patterns_cmd(data_dir, ["learn-gym", str(missing)], False, False, None) == 2
    assert "firewall:non_production_input" in capsys.readouterr().out


def test_bound_store_without_policy_refuses_scan_and_mail_triage(data_dir, tmp_path):
    write_collectors(data_dir, pol("production"))
    tick.run(now=T0, collectors=cal_only())
    write_collectors(data_dir)
    _scan(data_dir, tmp_path)
    with pytest.raises(scanner.ConfigError, match="store_policy_missing"):
        scanner.load(data_dir)
    with pytest.raises(mt.TriageError) as exc:
        mt.read_collectors_mail(data_dir)
    assert str(exc.value) == "firewall_store_policy_missing"


def test_dream_calendar_keeps_the_declared_seam(data_dir, monkeypatch):
    write_collectors(data_dir, pol("demo", calendar="demo"), calendar={}, almanac={"json_dir": str(data_dir)})
    seen = []
    monkeypatch.setattr("ruby.collectors.almanac.make_runner",
                        lambda app, bridge, json_dir=None: seen.append(json_dir) or (lambda *a, **k: {"events": []}))
    dream.default_calendar_fn(data_dir)(T0, 2)
    assert seen == [str(data_dir)]                                       # never the live app in a demo install


# ---------- outputs ----------

@pytest.fixture
def pilot(data_dir):
    paths.set_mode(data_dir, "pilot", by="test", now=T0)
    write_env(data_dir.parent)
    return data_dir


@pytest.mark.parametrize("creds", [sender.Credentials(token="t", chat_id="1"),
                                   sender.Credentials(token="t", chat_id="g", channel="imessage", imsg=SimpleNamespace(ledger="imsg/ledger.db"))])
def test_send_text_refuses_every_channel_outside_production(pilot, creds):
    write_collectors(pilot, pol("demo"))
    t = FakeTelegram()
    res = sender.send_text(creds, "[H1] synthetic", t, now=T0, data=pilot)
    assert (res.confirmed, res.state, res.reason) == (False, "held", "firewall:non_production_environment")
    assert t.calls == []


def test_deliver_offer_refused_before_any_claim(pilot):
    write_collectors(pilot, pol("demo"))
    conn = store.open_store(pilot)
    oid = store.create_offer(conn, tag="H1", lane="personal", item_ref="todoist:1", text="Synthetic reminder.",
                             now=T0, band="weekday", expires_at=et(2026, 11, 23, 12, 0), shadow=False)
    t = FakeTelegram()
    out = sender.deliver_offer(conn, oid, data=pilot, now=T0, transport=t, revalidate=lambda s: Verdict(True),
                               work_taint=False)
    assert out == "refused:firewall:non_production_environment" and t.calls == []
    assert conn.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
    assert store.offer_state(conn, oid) == "expired"
    conn.close()


def test_legacy_pilot_send_unchanged(pilot):
    t = FakeTelegram()
    res = sender.send_text(sender.load_credentials(pilot.parent), "[H1] synthetic", t, now=T0, data=pilot)
    assert res.confirmed and len(t.calls) == 1


def test_day_driver_live_gate_follows_the_firewall(pilot):
    cfg = paths.load_config(pilot)
    assert driver.live_ok(pilot, cfg)
    write_collectors(pilot, pol("demo"))
    assert not driver.live_ok(pilot, cfg)                                # day plans fall back to shadow (simulated)


def test_dream_external_stage_is_a_live_output(data_dir, tmp_path):
    import sys
    marker = tmp_path / "ran.txt"
    (data_dir / "dream.json").write_text(json.dumps({"schema": "ruby-dream/v1", "external_stages": [
        {"name": "ext-a", "command": [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"],
         "timeout_s": 30}]}))
    write_collectors(data_dir, pol("demo"))
    dream.run(et(2026, 11, 24, 0, 30), calendar_fn=lambda now, days: None, sleep=lambda s: None)
    conn = store.open_store(data_dir)
    row = conn.execute("SELECT status, reason FROM dream_stages WHERE stage = 'ext:ext-a'").fetchone()
    conn.close()
    assert not marker.exists() and tuple(row) == ("skipped", "firewall:non_production_environment")


# ---------- provisioning + controls ----------

def test_provision_production_writes_strict_block_and_binds(data_dir):
    write_collectors(data_dir, bills={"path": str(data_dir / "bills.md")}, weather={"lat": 1, "lon": 2})
    ok_, lines = mb.provision(data_dir, T0, dry=True)
    assert ok_ and "firewall" not in json.loads((data_dir / "collectors.json").read_text())   # dry: nothing written
    ok_, lines = mb.provision(data_dir, T0)
    block = json.loads((data_dir / "collectors.json").read_text())["firewall"]
    assert ok_ and block == pol("production", bills="production")
    assert binding_row(data_dir) == ("production", 1) and mb.require_live(data_dir) == "match"
    assert mb.provision(data_dir, T0)[0]                                  # idempotent


def test_provision_refuses_seams_and_other_environments(data_dir):
    write_collectors(data_dir, todoist={"base_url": LOOP})
    ok_, lines = mb.provision(data_dir, T0)
    assert not ok_ and "firewall" not in json.loads((data_dir / "collectors.json").read_text())
    assert not paths.db_path(data_dir).exists()
    write_collectors(data_dir, pol("demo"))
    assert not mb.provision(data_dir, T0)[0]


def test_rubyctl_firewall_command(data_dir, capsys):
    write_collectors(data_dir)
    assert rubyctl.firewall_cmd(data_dir, ["provision"], dry=False, as_json=False) == 0
    assert rubyctl.firewall_cmd(data_dir, ["status"], dry=False, as_json=True) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["environment"] == "production" and out["bound"] == "production" and out["live"] == "match"


def test_controls_permissions_do_not_list_the_firewall_as_a_source(data_dir):
    write_collectors(data_dir, pol("production"))
    assert "firewall" not in controls._permissions(data_dir)["sources"]["configured"]
