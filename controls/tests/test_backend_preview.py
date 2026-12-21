"""Host auth, scope, isolated pinned interpreter and durable offline settings."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from conftest import ROOT, RUBY_HOME

URL = "/api/plugins/ruby-controls/preview"
CORE = Path(os.environ["RC_RUBY_CORE"])
DB = RUBY_HOME / "offline-preview" / "practice.sqlite3"
POLICY = {"schema": "ruby-collectors/v1", "firewall": {
    "environment": "synthetic", "strict": True, "sources": {}}}


def body(feature="personal", revision="", op="state", **kwargs):
    return dict(target_profile="ruby", feature=feature, revision=revision, request=dict(op=op, **kwargs))


@pytest.fixture
def post(host, ruby_ws, monkeypatch, tmp_path):
    client, auth = host
    monkeypatch.setenv("RUBY_OFFLINE_PREVIEW_ROOT", str(ROOT))
    saved = {}
    DB.parent.mkdir(mode=0o700)
    try:
        DB.touch(mode=0o600)
        for name, doc in (("manifest.json", {"repo": str(CORE), "profile": "ruby"}),
                          ("collectors.json", POLICY), ("config.json", {"mode": "shadow"})):
            path = ruby_ws / name
            if path.exists() or path.is_symlink():
                saved[path] = path.rename(tmp_path / name)
            path.write_text(json.dumps(doc))
            path.chmod(0o600)

        def send(doc):
            response = client.post(URL, headers={**auth, "Content-Type": "application/json"},
                                   content=doc if isinstance(doc, str) else json.dumps(doc))
            if response.status_code in (400, 409, 413):
                assert response.json()["code"] in ("bad_json", "too_large")
                return {"ok": False, "error": "invalid"}
            assert response.status_code == 200, response.text
            return response.json()

        yield send
    finally:
        for name in ("manifest.json", "collectors.json", "config.json"):
            (ruby_ws / name).unlink(missing_ok=True)
        for path, original in saved.items():
            original.rename(path)
        shutil.rmtree(DB.parent)


personal = pytest.mark.skipif(not (CORE / "ruby/personal.py").is_file(), reason="personal absent")
community = pytest.mark.skipif(not (CORE / "ruby/community.py").is_file(), reason="community absent")


@personal
@community
def test_journey(post, host):
    assert host[0].post(URL, json=body()).status_code == 401
    a = post(body())
    assert a["ok"] and a["result"] == {"preferences": [], "can_undo": False}
    b = post(body("community"))
    assert DB.stat().st_size == 0 and list(DB.parent.iterdir()) == [DB]
    proposal = post(body("personal", a["revision"], "propose",
                         text="Don't interrupt me with routine work matters during family time."))
    write = body("personal", proposal["revision"], "confirm", proposal=proposal["result"])
    with ThreadPoolExecutor(2) as pool:
        raced = list(pool.map(post, [write, write]))
    assert sum(r["ok"] for r in raced) == 1
    assert post(write) == {"ok": False, "error": "stale"}
    assert post(body())["result"]["preferences"][0]["rule"] == "family_work"
    package = b["result"]["catalog"][0]
    review = post(body("community", b["revision"], "preview", raw=json.dumps(package)))
    result = review["result"]
    assert result["permissions"] == ["returns"]
    install = body("community", review["revision"], "install", package=result["package"], review=result["review"])
    assert not post({**install, "request": {**install["request"], "review": "0" * 48}})["ok"]
    installed = post(install)
    assert installed["result"]["installed"][0]["enabled"] is False
    assert post(body("community"))["result"] == installed["result"]
    sim = post(body("community", installed["revision"], "simulate", package=package))
    assert sim["result"]["findings"][0]["status"] == "ready"
    assert post(body("community")) == installed
    # Reopen from the separate trusted runtime, not through a dashboard child.
    subprocess.run([sys.executable, "-IBS", "-c", """
import sys, time
sys.path.insert(0, sys.argv[1])
from ruby import personal, community, preview_controls
with preview_controls.private_db(*sys.argv[2:]) as (db, check):
    db.execute('BEGIN IMMEDIATE')
    now = int(time.time())
    item = dict(topic='work', contexts=['family'], routine=True, deadline=False, cents=None)
    assert personal.decide(db, 'ruby', now, item)['timing'] == 'defer'
    assert community.manage(db, 'ruby', now, {'op':'state'})['installed'][0]['enabled'] is False
    check()
    db.commit()
""", str(CORE), str(ROOT), str(RUBY_HOME)], check=True, timeout=8)
    assert not list(Path(os.environ["TMPDIR"]).glob("rc-preview-*"))


@personal
def test_scope(post, monkeypatch, ruby_ws):
    good = post(body())
    assert good["ok"], good
    assert not post({**body(), "target_profile": "assistant"})["ok"]
    with monkeypatch.context() as m:
        m.delenv("RUBY_OFFLINE_PREVIEW_ROOT")
        assert post(body()) == {"ok": False, "error": "unavailable"}
    with monkeypatch.context() as m:
        m.setenv("RUBY_OFFLINE_PREVIEW_ROOT", str(ROOT / "elsewhere"))
        assert not post(body())["ok"]
    (ruby_ws / "collectors.json").write_text(json.dumps({**POLICY, "extra": True}))
    assert not post(body())["ok"]
    (ruby_ws / "collectors.json").write_text(json.dumps(POLICY))
    (ruby_ws / "config.json").write_text('{"mode":"live"}')
    assert not post(body())["ok"]
    assert DB.stat().st_size == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode and links")
@personal
def test_storage(post, tmp_path):
    assert post(body())["ok"]
    DB.chmod(0o644)
    assert not post(body())["ok"]
    DB.chmod(0o600)
    DB.parent.chmod(0o755)
    assert not post(body())["ok"]
    DB.parent.chmod(0o700)
    link = tmp_path / "other"
    os.link(DB, link)
    assert not post(body())["ok"]
    link.unlink()
    side = DB.with_name(DB.name + "-wal")
    side.touch()
    assert not post(body())["ok"]
    side.unlink()
    DB.rename(link)
    assert not post(body())["ok"] and not DB.exists()
    DB.symlink_to(link)
    assert not post(body())["ok"] and link.stat().st_size == 0


@community
def test_strict(post):
    state = post(body("community"))
    assert state["ok"]
    rev = state["revision"]
    pkg = state["result"]["catalog"][0]
    raw = json.dumps(pkg)
    for req in (body("community", rev, "preview", package=pkg),
                body("community", rev, "preview", raw='{"id":"other",' + raw[1:]),
                body("community", rev, "preview", raw='{"a":1e999}'),
                body("community", rev, "preview", raw='{"a":NaN}'),
                body("community", rev, "preview", raw=json.dumps({**pkg, "script": "untrusted"})),
                body("community", rev, "simulate", package=pkg, facts=[], grants=["returns"]),
                body("community", rev, "scan"), body("community", rev), body("community", path="other"),
                body("community", "", "preview", raw=raw), {**body(), "home": "elsewhere"},
                '{"feature":"personal",' + json.dumps(body("community"))[1:],
                json.dumps(body("community")).replace('"op":', '"op":"install","op":'),
                " " * 16385 + json.dumps(body("community")), "{", "[]"):
        assert post(req) == {"ok": False, "error": "invalid"}
    assert post(body("community")) == state and DB.stat().st_size == 0


@pytest.mark.parametrize("feature", [pytest.param("personal", marks=personal),
                                     pytest.param("community", marks=community)])
def test_only_one_engine(post, ruby_ws, tmp_path, feature):
    repo = tmp_path / "core"
    for module in ("__init__", "missions/__init__", "missions/permissions", "win_io", "preview_controls", feature):
        rel = "ruby/" + module + ".py"
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CORE / rel, repo / rel)
    (ruby_ws / "manifest.json").write_text(json.dumps({"repo": str(repo), "profile": "ruby"}))
    assert post(body(feature))["ok"]
    assert not post(body("community" if feature == "personal" else "personal"))["ok"]
    (repo / rel).write_text("# valid Python but not the reviewed bytes\n" + (repo / rel).read_text())
    assert post(body(feature)) == {"ok": False, "error": "unavailable"}
