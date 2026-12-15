"""W2 runtime lane: the local mission CLI. Interactive verbs through a REAL pseudo-terminal and the real
``scripts/ruby_mission_setup.py``; the rest in-process with a fake terminal."""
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

from ruby.missions import cli, configuration as C, engine, worker
from test_runtime_support import NOW, TITLE_CANARY, Tty, local_catalog, make_ws, public_catalog, record

# A real pseudo-terminal (``pty``) exists on POSIX only; on Windows the real script's non-terminal refusal and the
# in-process challenge are covered by test_winjoin_cli.py and the fake-terminal test below.
needs_pty = pytest.mark.skipif(os.name != "posix", reason="real pseudo-terminal (pty) is POSIX-only")

CORE = Path(__file__).resolve().parents[2]
SETUP = CORE / "scripts" / "ruby_mission_setup.py"


@pytest.fixture(autouse=True)
def no_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def write(tmp_path, name, obj) -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return p


def run_pty(args, *, answer, tmp_path, timeout=60):
    """Run the setup script on a real pseudo-terminal; answer the one-time code (``answer`` None = echo it)."""
    import pty                                    # POSIX only (imported lazily so Windows collection skips cleanly)
    master, slave = pty.openpty()
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(tmp_path), "TMPDIR": os.environ.get("TMPDIR", "")}
    p = subprocess.Popen([sys.executable, "-B", str(SETUP), *args], stdin=slave, stdout=slave, stderr=slave,
                         env=env, close_fds=True)
    os.close(slave)
    buf, answered, deadline = b"", False, time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                buf += chunk
            m = re.search(rb"type ([0-9A-F]{6}) and press Enter", buf)
            if m and not answered:
                os.write(master, (answer if answer is not None else m.group(1).decode()).encode() + b"\n")
                answered = True
            if p.poll() is not None and not r:
                break
        rc = p.wait(timeout=10)
    finally:
        os.close(master)
    return rc, buf.decode(errors="replace").replace("\r\n", "\n")


@needs_pty
def test_interactive_verbs_need_the_code_typed_on_a_real_terminal(tmp_path):
    data = make_ws(tmp_path)
    f = write(tmp_path, "setup.json", {"lanes": ["business"], "cleanup_consent": False})
    rc, out = run_pty(["--data-dir", str(data), "setup", "--revision", "0", "--input", str(f)], answer="ZZZZZZ",
                      tmp_path=tmp_path)
    assert rc == 1 and '"not_confirmed"' in out and C.load(data) is None and not (data / "missions").exists()
    rc, out = run_pty(["--data-dir", str(data), "setup", "--revision", "0", "--input", str(f)], answer=None,
                      tmp_path=tmp_path)
    assert rc == 0, out
    assert "Retention: each packet stays readable for at most 7 days" in out and "Cleanup consent: no" in out
    doc = C.load(data)
    assert doc["enabled"] is False and doc["revision"] == 1
    p = subprocess.run([sys.executable, "-B", str(SETUP), "--data-dir", str(data), "enable", "--revision", "1"],
                       input="whatever\n", capture_output=True, text=True, timeout=60,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert p.returncode == 1 and json.loads(p.stdout) == {"ok": False, "code": "not_interactive"}
    rc, out = run_pty(["--data-dir", str(data), "enable", "--revision", "1"], answer=None, tmp_path=tmp_path)
    assert rc == 0 and "local_drafts=auto" in out and "public_research=off" in out, out
    assert C.load(data)["enabled"] is True and C.load(data)["consent_at"] is not None


@needs_pty
def test_disclosure_shows_every_public_url_and_binds_its_digest(tmp_path):
    data = make_ws(tmp_path)
    C.setup(data, {"lanes": ["business"], "cleanup_consent": False}, revision=0, now=NOW)
    C.put_catalog(data, public_catalog(), revision=1, now=NOW, replace=False)
    rc, out = run_pty(["--data-dir", str(data), "disclose", "--revision", "2"], answer=None, tmp_path=tmp_path)
    assert rc == 0, out
    assert "GET https://agenda.hsf.example/2027/agenda" in out and "GET https://people.hsf.example/2027/speakers.txt" \
        in out and "never sent" in out
    doc = C.load(data)
    assert C.disclosure_current(doc) and doc["disclosure"]["digest"] in out


def test_local_enrollment_preview_inspection_and_the_viewer(tmp_path):
    data = make_ws(tmp_path)
    D = ["--data-dir", str(data)]

    def call(*args, tty=True, answer=None):
        t = Tty(answer=answer, tty=tty)
        rc = cli.main([*D, *args], stdin=t, stdout=t, now=NOW)
        return rc, t.getvalue()

    def js(text):
        return json.loads(text[text.index("{"):]) if text.lstrip().startswith("{") else json.loads(
            text[text.rindex("\n{") + 1:])

    sf = write(tmp_path, "s.json", {"lanes": ["business"], "cleanup_consent": True})
    assert call("setup", "--revision", "0", "--input", str(sf))[0] == 0
    cf = write(tmp_path, "c.json", local_catalog())
    rc, out = call("catalog", "add", "--revision", "1", "--input", str(cf))
    assert rc == 0 and js(out)["revision"] == 2
    ef = write(tmp_path, "e.json", record())
    assert call("event", "add", "--revision", "2", "--input", str(ef))[0] == 0
    assert js(call("disclose", "--revision", "3")[1]) == {"ok": False, "code": "no_public_source"}
    assert call("enable", "--revision", "3")[0] == 0
    rc, out = call("status")
    st = json.loads(out)
    assert rc == 0 and st["gate"] == "open" and st["summary"]["enabled"] and TITLE_CANARY not in out
    assert st["events"][0]["id"] == "hsf:2027-main" and st["retention"]["cleanup_consent"] is True
    rc, out = call("preview")
    pv = json.loads(out)["events"][0]
    assert pv["title"] == TITLE_CANARY and pv["window"] == "in_window" and pv["mode"] == "auto"
    assert pv["outputs"][:4] == ["brief", "comparison", "intro1", "intro2"] and pv["sources"][0]["where"] == "local"
    assert len(worker.run(data, now=NOW)["completed"]) == 1
    mid = engine.status(data)["missions"][0]["mission_id"]
    rc, out = call("inspect", mid)
    arts = json.loads(out)["artifacts"]
    brief = next(a["artifact_id"] for a in arts if a["name"] == "brief")
    rc, out = call("read", brief)
    assert rc == 0 and out.startswith("# Conference brief: " + TITLE_CANARY)
    assert json.loads(call("read", brief, tty=False)[1]) == {"ok": False, "code": "not_interactive"}
    (data / "HOLD").write_text("x")
    assert json.loads(call("read", brief)[1]) == {"ok": False, "code": "held"}
    (data / "HOLD").unlink()
    link = tmp_path / "link.json"
    link.symlink_to(ef)
    assert json.loads(call("event", "update", "--revision", "4", "--input", str(link))[1]) == {
        "ok": False, "code": "input_unreadable"}
    moved = write(tmp_path, "e2.json", record(deadline="2027-02-20T16:00:00-05:00"))
    assert call("event", "update", "--revision", "4", "--input", str(moved))[0] == 0
    assert C.load(data)["events"]["hsf:2027-main"]["revision"] == 2
    assert json.loads(call("catalog", "remove", "--revision", "5", "--id", "cat-hsf-2027")[1])["code"] == \
        "catalog_in_use"
    assert call("feedback", mid, "useful", "--revision", "5")[0] == 0
    assert json.loads(call("feedback", mid, "useful", "--revision", "5")[1]) == {"ok": False,
                                                                                "code": "stale_revision"}
    assert call("learning", "off", "--revision", "6")[0] == 0
    assert engine.status(data)["learning"]["enabled"] is False
    assert call("event", "remove", "--revision", "7", "--id", "hsf:2027-main")[0] == 0
    assert call("disable", "--revision", "8")[0] == 0 and C.load(data)["enabled"] is False
    assert call("bogus")[0] == 2
