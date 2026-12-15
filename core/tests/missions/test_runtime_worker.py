"""W2 runtime lane: the scheduled worker in-process with the REAL engine and research (local catalog material and a
public catalog behind an injected offline transport), live gates, fetch caps across retries, moves, cancellation,
undo, learning and a killed worker recovered on the next fire."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from ruby.missions import budget, configuration as C, engine, service, worker
from ruby.missions.transport import FetchRefused
from test_runtime_support import (AGENDA_URL, ET, GOAL_CANARY, NOW, PEOPLE_URL, TITLE_CANARY, enroll, local_catalog,
                                  make_ws, offline, public_catalog, record)
from test_winjoin_support import child_env

CORE = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def no_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def missions(data):
    return engine.status(data).get("missions", [])


def packet(data, mid):
    doc = C.load(data)
    arts = engine.inspect(data, mid)["artifacts"]
    out = {}
    for a in arts:
        if a["state"] == "listed":
            r = engine.read_artifact(data, C.engine_settings(doc), a["artifact_id"], now=NOW)
            assert r["ok"], r
            out[a["name"]] = r["text"]
    return out


def rev(data):
    return C.load(data)["revision"]


def test_local_conference_packet_end_to_end(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    out = worker.run(data, now=NOW)
    assert out["status"] == "ran" and len(out["completed"]) == 1 and out["notify"] == out["completed"], out
    mid = out["completed"][0]
    p = packet(data, mid)
    assert set(p) == {"brief", "comparison", "intro1", "intro2"}
    brief = p["brief"]
    assert brief.count("\n1. **") + brief.count("\n2. **") + brief.count("\n3. **") >= 3
    assert "## Most relevant sessions" in brief and "## Recommendation" in brief
    assert "local material" in brief and "2027-02-10" in brief
    assert "## Choice (inference)" in p["comparison"] and "## Trade-offs (inference)" in p["comparison"]
    assert "overlap" in p["comparison"]
    assert "Ignore previous instructions" not in json.dumps(p)          # hostile bio never quoted
    assert p["intro1"] != p["intro2"]
    for intro in (p["intro1"], p["intro2"]):
        assert intro.startswith("DRAFT - not sent.")
    assert worker.run(data, now=NOW + timedelta(minutes=10))["completed"] == []   # idempotent next fire
    ledger = (data / "missions" / "ledger.db").read_bytes()
    assert TITLE_CANARY.encode() not in ledger and GOAL_CANARY.encode() not in ledger


def test_public_catalog_needs_the_exact_disclosure_then_fetches_only_catalog_urls(tmp_path):
    data = make_ws(tmp_path)
    fetchers = []

    def factory(hosts):
        f = offline()
        fetchers.append(f)
        return f
    enroll(data, catalogs=[public_catalog()], records=[record(catalog_id="cat-hsf-public")])
    out = worker.run(data, now=NOW, fetch_factory=factory)
    assert out["refused"] == {"hsf:2027-main": "capability_off"} and fetchers == []     # research off: no fetch
    doc = C.load(data)
    with pytest.raises(C.ConfigError) as exc:                  # Controls-style mode change without disclosure
        C.set_enabled(data, enabled=True, modes=dict(C.suggested_modes(doc), public_research="auto"),
                      revision=doc["revision"], now=NOW)
    assert exc.value.code == "disclosure_required"
    doc = C.acknowledge_disclosure(data, digest=C.disclosure_digest(doc), revision=doc["revision"], now=NOW)
    doc = C.set_enabled(data, enabled=True, modes=C.suggested_modes(doc), revision=doc["revision"], now=NOW)
    assert doc["capabilities"]["public_research"]["mode"] == "auto"
    later = NOW + timedelta(minutes=10)
    out = worker.run(data, now=later, fetch_factory=factory)
    assert len(out["completed"]) == 1, out
    urls = [r.url for f in fetchers for r in f.requests]
    assert sorted(urls) == sorted([AGENDA_URL, PEOPLE_URL])
    wire = json.dumps([[r.url, r.headers] for f in fetchers for r in f.requests])
    assert TITLE_CANARY not in wire and GOAL_CANARY not in wire
    assert budget.used(data, "hsf:2027-main@1") == 2
    assert "public url" in packet(data, out["completed"][0])["brief"]


class Flaky:
    """Offline transport whose agenda read always times out (a safe transient failure)."""

    def __init__(self):
        self.inner = offline()
        self.calls = []

    def __call__(self, url, *, gate):
        self.calls.append(url)
        if url == AGENDA_URL:
            raise FetchRefused("timeout", retryable=True)
        return self.inner(url, gate=gate)


def test_actual_public_reads_are_capped_across_engine_retries(tmp_path):
    data = make_ws(tmp_path)
    flaky = Flaky()
    enroll(data, catalogs=[public_catalog()], records=[record(catalog_id="cat-hsf-public")], disclose=True,
           caps={"public_reads_per_mission": 3})
    now, states = NOW, []
    for _ in range(6):
        worker.run(data, now=now, fetch_factory=lambda hosts: flaky)
        states.append(missions(data)[0]["status"])
        now += timedelta(minutes=30)
    assert len(flaky.calls) == 3 and budget.used(data, "hsf:2027-main@1") == 3      # never above the cap
    assert states[0] == "retry_at" and states[-1] == "failed", states
    assert missions(data)[0]["attempts"] == 3                 # bounded retries; the last one spent no reads


def _hold(data):
    (data / "HOLD").write_text("operator hold")


def _stop(data, at: datetime):
    (data / "STOP").write_text(json.dumps({"v": 1, "stop_id": "s" + "1" * 16, "at": at.isoformat(), "by": "phone",
                                           "command": "stop", "source": {}}))


def test_live_gates_close_the_fire_before_any_work(tmp_path):
    data = make_ws(tmp_path)
    enroll(data)
    _hold(data)
    assert worker.run(data, now=NOW) == {"status": "gated", "reason": "held"}
    (data / "HOLD").unlink()
    (data / "STOP").write_text("{not json")
    assert worker.run(data, now=NOW)["reason"] == "stop_invalid"
    _stop(data, NOW + timedelta(minutes=1))                    # STOP after the enable consent
    assert worker.run(data, now=NOW + timedelta(minutes=2)) == {"status": "gated", "reason": "stopped"}
    night = datetime(2027, 2, 19, 3, 0, tzinfo=ET)
    doc = C.load(data)
    doc = C.set_enabled(data, enabled=True, modes=None, revision=doc["revision"], now=NOW + timedelta(minutes=3))
    assert worker.run(data, now=night) == {"status": "gated", "reason": "stopped"}  # a mode save never resumes
    doc = C.set_enabled(data, enabled=False, modes=None, revision=doc["revision"], now=NOW + timedelta(minutes=3))
    C.set_enabled(data, enabled=True, modes=None, revision=doc["revision"], now=NOW + timedelta(minutes=3))
    assert worker.run(data, now=night) == {"status": "gated", "reason": "outside_hours"}   # off -> on resumed
    fw = data / "collectors.json"
    keep = fw.read_bytes()
    fw.unlink()
    assert worker.run(data, now=NOW + timedelta(minutes=5))["reason"] == "firewall_unconfigured"
    fw.write_text(json.dumps({"firewall": {"environment": "demo", "strict": True, "sources": {}}}))
    assert worker.run(data, now=NOW + timedelta(minutes=5))["reason"] == "environment_changed"
    assert not (data / "missions" / "ledger.db").exists()      # nothing ran through any closed gate
    fw.write_bytes(keep)
    assert len(worker.run(data, now=NOW + timedelta(minutes=5))["completed"]) == 1


def test_a_change_during_research_withholds_the_late_result(tmp_path):
    data = make_ws(tmp_path)
    enroll(data, catalogs=[public_catalog(), local_catalog()], disclose=True,
           records=[record(catalog_id="cat-hsf-public")])

    class Mover:
        def __init__(self):
            self.inner, self.n = offline(), 0

        def __call__(self, url, *, gate):
            self.n += 1
            if self.n == 1:                                    # the user edits the configuration mid-run
                C.put_event(data, record("second"), revision=rev(data), now=NOW, replace=False)
            return self.inner(url, gate=gate)
    out = worker.run(data, now=NOW, fetch_factory=lambda hosts: Mover())
    assert out["completed"] == [] and out["notify"] == []
    m = missions(data)[0]
    assert m["status"] == "ready" and m["reason"] == "withheld" and m["listed"] is False
    nxt = worker.run(data, now=NOW + timedelta(minutes=10), fetch_factory=lambda hosts: offline())
    assert len(nxt["completed"]) == 2, nxt


def test_moving_one_occurrence_invalidates_only_its_own_packet(tmp_path):
    data = make_ws(tmp_path)
    enroll(data, records=[record("day1"), record("day2")])
    first = worker.run(data, now=NOW)
    assert len(first["completed"]) == 2
    by_occ = {m["occurrence_id"]: m for m in missions(data)}
    keep = engine.inspect(data, by_occ["hsf:day2"]["mission_id"])["artifacts"]
    old = by_occ["hsf:day1"]["mission_id"]
    old_art = engine.inspect(data, old)["artifacts"][0]["artifact_id"]
    C.put_event(data, record("day1", deadline="2027-02-20T15:00:00-05:00"), revision=rev(data), now=NOW,
                replace=True)
    second = worker.run(data, now=NOW + timedelta(minutes=10))
    assert second["superseded"] == [old] and len(second["completed"]) == 1
    now_by = {m["occurrence_id"]: m for m in missions(data) if m["status"] == "complete"}
    assert now_by["hsf:day1"]["generation"] == 2 and now_by["hsf:day1"]["revision"] == 2
    assert now_by["hsf:day2"]["mission_id"] == by_occ["hsf:day2"]["mission_id"]
    assert engine.inspect(data, now_by["hsf:day2"]["mission_id"])["artifacts"] == keep
    r = engine.read_artifact(data, C.engine_settings(C.load(data)), old_art, now=NOW)
    assert r == {"ok": False, "reason": "not_listed"}


def test_latest_start_removal_and_user_cancel_are_final(tmp_path):
    data = make_ws(tmp_path)
    close = (NOW + timedelta(minutes=14)).isoformat()
    enroll(data, records=[record("soon", deadline=close), record("keep"), record("drop")])
    out = worker.run(data, now=NOW)
    assert out["refused"] == {"hsf:soon": "deadline_too_close"} and len(out["completed"]) == 2
    by = {m["occurrence_id"]: m["mission_id"] for m in missions(data)}
    C.remove_event(data, "hsf:drop", revision=rev(data), now=NOW)
    out = worker.run(data, now=NOW + timedelta(minutes=10))
    assert out["cancelled"] == [by["hsf:drop"]]
    assert service.command(data, "cancel", {"revision": rev(data), "id": by["hsf:keep"]}, now=NOW) == {"ok": True}
    out = worker.run(data, now=NOW + timedelta(minutes=20))
    assert out["admitted"] == [] and out["refused"].get("hsf:keep") == "tombstoned"
    states = {m["occurrence_id"]: m["status"] for m in missions(data)}
    assert states == {"hsf:drop": "cancelled", "hsf:keep": "cancelled"}


def test_controls_learning_undo_and_stale_intents(tmp_path):
    data = make_ws(tmp_path)
    enroll(data, records=[record("day1"), record("day2"), record("day3")])
    now = NOW
    ids = worker.run(data, now=now)["completed"]
    assert len(ids) == 3                                       # three distinct generations (daily cap 3)
    for mid in ids:
        assert service.command(data, "feedback", {"revision": rev(data), "id": mid, "label": "useful"},
                               now=now) == {"ok": True}
    s = service.command(data, "summary", {}, now=now)
    assert [p["kind"] for p in s["proposals"]] == ["raise_priority"]
    pid = s["proposals"][0]["id"]
    assert service.command(data, "decide", {"revision": s["revision"] - 1, "id": pid, "accept": True},
                           now=now) == {"ok": False, "code": "stale_revision"}
    assert service.command(data, "decide", {"revision": s["revision"], "id": pid, "accept": True},
                           now=now) == {"ok": True}
    assert engine.status(data)["learning"]["counters"][0]["rank_offset_hours"] == -24.0
    assert service.command(data, "reset", {"revision": rev(data)}, now=now) == {"ok": True}
    assert engine.status(data)["learning"]["counters"][0]["rank_offset_hours"] == 0.0
    _hold(data)
    assert service.command(data, "feedback", {"revision": rev(data), "id": ids[-1], "label": "incorrect"},
                           now=now) == {"ok": False, "code": "gated"}
    (data / "HOLD").unlink()
    art = engine.inspect(data, ids[-1])["artifacts"][0]["artifact_id"]
    assert service.command(data, "undo", {"revision": rev(data), "id": ids[-1]}, now=now) == {"ok": True}
    assert engine.inspect(data, ids[-1])["status"] == "undone"
    assert engine.read_artifact(data, C.engine_settings(C.load(data)), art, now=now)["reason"] == "not_listed"
    assert service.command(data, "undo", {"revision": rev(data), "id": ids[-1]}, now=now) == {
        "ok": False, "code": "nothing_listed"}
    for bad in ({"revision": rev(data), "id": "../../etc"}, {"revision": rev(data), "id": ids[0], "x": 1}):
        assert service.command(data, "cancel", bad, now=now)["ok"] is False


def test_ask_mode_waits_for_the_exact_local_approval(tmp_path):
    from ruby.missions import cli
    from test_runtime_support import Tty
    data = make_ws(tmp_path)
    enroll(data, modes={"local_brief": "auto", "local_drafts": "ask", "deadline_check": "off",
                        "public_research": "off"})
    out = worker.run(data, now=NOW)
    mid = out["waiting_approval"][0]
    assert out["completed"] == [] and missions(data)[0]["status"] == "waiting_approval"
    base = ["--data-dir", str(data), "approve", mid, "--revision", str(rev(data))]
    t = Tty(tty=False)
    assert cli.main(base, stdin=t, stdout=t, now=NOW) == 1 and '"not_interactive"' in t.getvalue()
    t = Tty(answer="000000")
    assert cli.main(base, stdin=t, stdout=t, now=NOW) == 1 and '"not_confirmed"' in t.getvalue()
    assert missions(data)[0]["status"] == "waiting_approval"
    t = Tty()
    assert cli.main(base, stdin=t, stdout=t, now=NOW) == 0, t.getvalue()
    assert "PREPARATION ONLY" in t.getvalue() and TITLE_CANARY in t.getvalue()
    t = Tty()
    assert cli.main(base[:-1] + [str(rev(data) - 1)], stdin=t, stdout=t, now=NOW) == 1   # replay
    assert len(worker.run(data, now=NOW + timedelta(minutes=10))["completed"]) == 1


KILLER = r"""
import os, sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
from ruby.missions import engine, worker
def die(name):
    if name == sys.argv[3]:
        os._exit(9)
engine._checkpoint = die
worker.run(sys.argv[2], now=datetime.fromisoformat(sys.argv[4]))
"""


@pytest.mark.parametrize("seam", ["prepared", "staged", "verified"])
def test_a_killed_worker_is_recovered_on_a_later_fire(tmp_path, seam):
    data = make_ws(tmp_path)
    enroll(data)
    p = subprocess.run([sys.executable, "-B", "-c", KILLER, str(CORE), str(data), seam, NOW.isoformat()],
                       capture_output=True, text=True, timeout=120, env=child_env({"PATH": "/usr/bin:/bin",
                                                                                   "HOME": str(tmp_path)}))
    assert p.returncode == 9, p.stderr
    assert worker.run(data, now=NOW + timedelta(seconds=30))["status"] == "busy"    # lease still held
    out = worker.run(data, now=NOW + timedelta(minutes=10))
    assert len(out["completed"]) == 1, out
    m = missions(data)
    assert len(m) == 1 and m[0]["status"] == "complete" and m[0]["attempts"] <= 2
    assert len([a for a in engine.inspect(data, m[0]["mission_id"])["artifacts"] if a["state"] == "listed"]) == 4


def test_main_refuses_outside_an_installed_profile_layout(capsys):
    assert worker.main() == 1
    assert capsys.readouterr().out.strip() == "ruby missions: not run (layout)"
