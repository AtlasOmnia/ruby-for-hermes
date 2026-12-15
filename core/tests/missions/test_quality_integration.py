"""Quality lane: meeting, deadline and comparison (next to the conference) through the real worker, engine, research,
control script and mission CLI in one disposable workspace, with interference cases: the daily cap, a broken
catalog, a HOLD in the middle of one preparation and a moved occurrence must each affect only what they should.

Synthetic local catalogs only (``test_quality_support``); no network, no real profile.
"""
from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest

import test_quality_support as Q
import test_runtime_support as S
from ruby.missions import configuration as C, engine, research, worker


CORE = Path(__file__).resolve().parents[2]
SETUP = CORE / "scripts" / "ruby_mission_setup.py"
CONTROL = CORE / "scripts" / "ruby_mission_control.py"
GUIDE = CORE.parent / "docs" / "MISSIONS.md"
KINDS = ("conference", "meeting", "deadline", "comparison")
MARKS = {"conference": ("Mira Castell", "Harbor Systems Forum"), "meeting": ("Pat Lee", "Renewal pricing"),
         "deadline": ("budget justification", "finance contact"), "comparison": ("Larkspur", "Tidepool")}


@pytest.fixture(autouse=True)
def no_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def by_kind(data) -> dict:
    return {m["recipe"]: m for m in engine.status(data)["missions"]}


def packet(data, mid) -> dict:
    doc = C.load(data)
    return {a["name"]: engine.read_artifact(data, C.engine_settings(doc), a["artifact_id"], now=S.NOW)["text"]
            for a in engine.inspect(data, mid)["artifacts"] if a["state"] == "listed"}


def enroll_all(tmp_path, catalogs=None):
    data = S.make_ws(tmp_path)
    S.enroll(data, catalogs=catalogs or Q.catalogs(), records=[Q.record(k) for k in KINDS])
    return data


def test_four_recipes_complete_separately_under_the_daily_cap_without_cross_talk(tmp_path):
    data = enroll_all(tmp_path)
    first = worker.run(data, now=S.NOW)
    assert first["status"] == "ran" and len(first["completed"]) == 3 and first["deferred"] == {"comp:one": "daily_cap"}
    nxt = worker.run(data, now=S.NOW + timedelta(days=1))
    assert len(nxt["completed"]) == 1 and nxt["deferred"] == {}
    missions = by_kind(data)
    assert set(missions) == set(KINDS) and all(m["status"] == "complete" for m in missions.values())
    for kind, m in missions.items():
        texts = packet(data, m["mission_id"])
        assert set(texts) == set(research.OUTPUTS[kind]), kind
        joined = "\n".join(texts.values())
        assert all(x in joined for x in MARKS[kind]), kind
        for other, marks in MARKS.items():                    # nothing from another mission's catalog
            if other != kind:
                assert not any(x in joined for x in marks), (kind, other)
        assert Q.TITLES[kind] in joined and all(Q.TITLES[o] not in joined for o in KINDS if o != kind)
    ledger = (data / "missions" / "ledger.db").read_bytes()
    for kind in KINDS:
        assert Q.TITLES[kind].encode() not in ledger
    assert worker.run(data, now=S.NOW + timedelta(days=1, minutes=10))["completed"] == []


def test_a_broken_catalog_fails_alone_and_a_move_supersedes_only_its_own_packet(tmp_path):
    cats = Q.catalogs()
    cats[2] = Q.deadline_catalog("record: note\ntext: nothing to do here\n")       # no requirement records
    data = enroll_all(tmp_path, catalogs=cats)
    out = worker.run(data, now=S.NOW)
    missions = by_kind(data)
    assert missions["deadline"]["status"] == "failed" and len(out["failed"]) == 1
    assert {missions[k]["status"] for k in ("conference", "meeting")} == {"complete"}
    keep = {a["artifact_id"] for a in engine.inspect(data, missions["conference"]["mission_id"])["artifacts"]}
    doc = C.load(data)
    C.put_event(data, Q.record("meeting", deadline="2027-02-19T13:00:00-05:00"), revision=doc["revision"], now=S.NOW,
                replace=True)
    later = worker.run(data, now=S.NOW + timedelta(days=1, hours=-1, minutes=-30))
    assert len(later["superseded"]) == 1 and len(later["completed"]) == 2           # new meeting + deferred comparison
    st = {(m["recipe"], m["generation"]): m["status"] for m in engine.status(data)["missions"]}
    assert st[("meeting", 1)] == "superseded" and st[("meeting", 2)] == "complete"
    now_conf = by_kind(data)["conference"]
    assert {a["artifact_id"] for a in engine.inspect(data, now_conf["mission_id"])["artifacts"]} == keep
    assert now_conf["generation"] == 1 and by_kind(data)["deadline"]["status"] == "failed"


def test_hold_during_one_preparation_withholds_it_and_stops_everything_after(tmp_path, monkeypatch):
    data = enroll_all(tmp_path)
    real, seen = research.prepare, []

    def prepare(event, catalog, **kw):
        seen.append(event["kind"])
        if seen == ["meeting"]:                               # the most urgent mission is prepared first
            (data / "HOLD").write_text("operator hold")       # appears between research's own gate checks
        return real(event, catalog, **kw)
    monkeypatch.setattr(research, "prepare", prepare)
    out = worker.run(data, now=S.NOW)
    assert seen == ["meeting"] and out["completed"] == []                   # nothing is prepared after the HOLD
    meet = by_kind(data)["meeting"]
    assert meet["status"] == "ready" and meet["reason"] == "withheld"
    assert engine.inspect(data, meet["mission_id"])["artifacts"] == []
    assert list((data / "missions" / "artifacts").iterdir()) == []         # no partial output anywhere
    assert worker.run(data, now=S.NOW + timedelta(minutes=10)) == {"status": "gated", "reason": "held"}
    (data / "HOLD").unlink()
    again = worker.run(data, now=S.NOW + timedelta(minutes=20))
    assert meet["mission_id"] in again["completed"] and len(again["completed"]) == 3
    assert set(packet(data, meet["mission_id"])) == {"brief", "checklist"}


# ---------------------------------------------------------------- the real CLI and Controls script, as a user runs it

def _env(tmp_path) -> dict:
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(tmp_path), "TMPDIR": os.environ.get("TMPDIR", "")}


def cli(tmp_path, data, *args, stdin=""):
    p = subprocess.run([sys.executable, "-B", str(SETUP), "--data-dir", str(data), *args], input=stdin,
                       capture_output=True, text=True, timeout=60, env=_env(tmp_path))
    return p.returncode, p.stdout


def control(tmp_path, data, op, payload):
    p = subprocess.run([sys.executable, "-B", str(CONTROL), "--data-dir", str(data)],
                       input=json.dumps({"op": op, "payload": payload}), capture_output=True, text=True, timeout=60,
                       env=_env(tmp_path))
    return p.returncode, json.loads(p.stdout)


def read_on_pty(tmp_path, data, artifact) -> tuple[int, str]:
    import pty
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-B", str(SETUP), "--data-dir", str(data), "read", artifact],
                         stdin=slave, stdout=slave, stderr=slave, env=_env(tmp_path), close_fds=True)
    os.close(slave)
    buf, deadline = b"", time.monotonic() + 60
    try:
        while time.monotonic() < deadline:
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                buf += chunk
            elif p.poll() is not None:
                break
        rc = p.wait(timeout=10)
    finally:
        os.close(master)
    return rc, buf.decode(errors="replace").replace("\r\n", "\n")


@pytest.mark.skipif(os.name != "posix", reason="requires a POSIX pseudo-terminal")
def test_meeting_deadline_and_comparison_through_the_real_cli_and_controls_script(tmp_path):
    data = S.make_ws(tmp_path)
    C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=S.NOW)   # terminal-only verb
    rev = 1
    for cat in Q.catalogs()[1:]:
        f = tmp_path / f"{cat['catalog_id']}.json"
        f.write_text(json.dumps(cat))
        rc, out = cli(tmp_path, data, "catalog", "add", "--revision", str(rev), "--input", str(f))
        assert rc == 0, out
        rev = json.loads(out)["revision"]
    for kind in ("meeting", "deadline", "comparison"):
        f = tmp_path / f"{kind}.json"
        f.write_text(json.dumps(Q.record(kind)))
        rc, out = cli(tmp_path, data, "event", "add", "--revision", str(rev), "--input", str(f))
        assert rc == 0, out
        rev = json.loads(out)["revision"]
    rc, summary = control(tmp_path, data, "summary", {})
    assert rc == 0 and summary["enabled"] is False and summary["revision"] == rev
    caps = {"local_brief": "auto", "local_drafts": "off", "deadline_check": "auto", "public_research": "off"}
    rc, got = control(tmp_path, data, "configure", {"revision": rev, "enabled": True, "capabilities": caps})
    assert rc == 0 and got == {"ok": True}
    rc, out = cli(tmp_path, data, "preview")
    plans = {e["kind"]: e for e in json.loads(out)["events"]}
    assert rc == 0 and set(plans) == {"meeting", "deadline", "comparison"}
    for kind, e in plans.items():                 # drafts are off, yet nothing waits: no recipe needs drafts
        assert e["mode"] == "auto" and e["outputs"] == list(research.OUTPUTS[kind]), e
    out = worker.run(data, now=S.NOW)
    assert len(out["completed"]) == 3, out
    rc, summary = control(tmp_path, data, "summary", {})
    assert sorted(m["kind"] for m in summary["missions"]) == ["comparison", "deadline", "meeting"]
    assert {m["state"] for m in summary["missions"]} == {"complete"}
    blob = json.dumps(summary)
    for kind in ("meeting", "deadline", "comparison"):
        assert Q.TITLES[kind] not in blob and MARKS[kind][0] not in blob
    meet = next(m["id"] for m in summary["missions"] if m["kind"] == "meeting")
    rc, out = cli(tmp_path, data, "inspect", meet)
    arts = {a["name"]: a["artifact_id"] for a in json.loads(out)["artifacts"]}
    assert rc == 0 and set(arts) == {"brief", "checklist"} and "Pat Lee" not in out
    assert cli(tmp_path, data, "read", arts["checklist"])[0] == 1                       # not a terminal: refused
    rc, shown = read_on_pty(tmp_path, data, arts["checklist"])
    assert rc == 0, shown
    assert shown.lstrip().startswith("# Meeting checklist: " + Q.TITLES["meeting"])
    assert re.search(r"Renewal pricing and seat count\*\* ⟦C\d+⟧: bring your position on “renewal pricing”", shown)
    assert "“data retention” is not on the agenda" in shown


# ---------------------------------------------------------------- the public guide's worked example stays true

@pytest.mark.skipif(not GUIDE.is_file(), reason="docs/MISSIONS.md is not part of this checkout")
def test_the_guides_worked_example_enrolls_runs_and_prints_the_documented_checklist(tmp_path):
    text = GUIDE.read_text(encoding="utf-8")
    blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n   ```", text, re.S)
              if b.lstrip().startswith("{")]
    setup = next(b for b in blocks if "lanes" in b and "series" not in b and "caps" not in b)
    catalog = next(b for b in blocks if b.get("schema") == research.CATALOG_SCHEMA)
    record = next(b for b in blocks if "series" in b)
    data = S.make_ws(tmp_path)
    doc = C.setup(data, setup, revision=0, now=S.NOW)
    doc = C.put_catalog(data, catalog, revision=doc["revision"], now=S.NOW, replace=False)
    doc = C.put_event(data, record, revision=doc["revision"], now=S.NOW, replace=False)
    doc = C.set_enabled(data, enabled=True, modes=C.suggested_modes(doc), revision=doc["revision"], now=S.NOW)
    assert doc["revision"] == 4                                    # the revisions the guide's commands use
    out = worker.run(data, now=S.NOW)
    assert len(out["completed"]) == 1, out
    shown = packet(data, out["completed"][0])["checklist"]
    example = text.split("The checklist from this example looks like this", 1)[1].split("```", 2)[1]
    lines = [x.strip() for x in example.split("\n") if x.strip()]
    assert lines[0] == "# Meeting checklist: " + record["title"]
    for line in lines:
        assert line in shown, line
