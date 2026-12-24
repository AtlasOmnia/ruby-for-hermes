"""Issue #40: the Notes setup routes through the real authenticated host, an isolated pinned snapshot of the real
notes setup modules, and a synthetic workspace. No network, no sign-in, no password field. Invented folders only."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

URL = "/api/plugins/ruby-controls/notes-setup"
CORE = Path(__file__).resolve().parents[2] / "core"


@pytest.fixture
def notes(host, ruby_ws, tmp_path, monkeypatch):
    client, auth = host
    assert client.get(URL).status_code == client.post(URL, json={}).status_code == 401
    client.get(URL, headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, 'PLUGIN', None) == 'ruby-controls'
               and hasattr(m, '_intents'))
    with monkeypatch.context() as m:                  # an unpinned closure (or an older Controls pin set)
        m.setattr(api, "PROVIDER_TRUST", {k: v for k, v in api.PROVIDER_TRUST.items() if k != "ruby/notes_setup.py"})
        unpinned = client.get(URL, headers=auth)
    assert unpinned.status_code == 503 and unpinned.json()["code"] == "notes_unavailable"
    core = tmp_path / "core"
    pins = dict(api.PROVIDER_TRUST)
    for rel in sorted(set(pins) | api.NOTES_FILES | {"ruby/collectors/notes.py"}):
        src = CORE / rel
        (core / rel).parent.mkdir(parents=True, exist_ok=True)
        (core / rel).write_bytes(src.read_bytes())
        pins[rel] = hashlib.sha256(src.read_bytes()).hexdigest()
    monkeypatch.setattr(api, "PROVIDER_TRUST", pins)
    manifest = ruby_ws / "manifest.json"
    saved = tmp_path / "manifest.json"
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    try:
        manifest.write_text(json.dumps({"repo": str(core), "profile": "ruby"}))
        yield api, ruby_ws
    finally:
        (ruby_ws / "collectors.json").unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)


def test_notes_routes(host, notes, tmp_path, monkeypatch):
    api, ws = notes
    client, auth = host
    st = client.get(URL, headers=auth).json()
    assert st["contract"] == "ruby-notes-setup/v1" and [a["kind"] for a in st["apps"]] == [
        "obsidian", "apple", "notion", "evernote", "keep", "keepworkspace"]
    vault = tmp_path / "vault"
    (vault / "Family").mkdir(parents=True)
    (vault / "Office").mkdir()

    def post(**over):
        body = dict(target_profile="ruby", op="preview", kind="obsidian", folders={"Family": "personal"},
                    unmapped_lane="work", location=str(vault))
        return client.post(URL, headers=auth, json={**body, **over})

    pv = post().json()
    assert {r["folder"]: r["treated"] for r in pv["rows"]} == {"(top of the folder)": "work", "Family": "personal",
                                                                "Office": "work"}
    for bad in (dict(password="x"), dict(kind="onenote"), dict(folders={"A": "secret"}), dict(location=None),
                dict(op="delete"), dict(target_profile="assistant"), dict(kind="apple"),
                dict(op="save", enabled=True, revision="nope")):
        assert post(**bad).status_code in (400, 403, 409), bad
    refused = post(location=str(tmp_path / "missing"))
    assert refused.status_code == 400 and refused.json()["message"] == "That notes folder does not exist on this computer."
    assert not (ws / "collectors.json").exists()      # previews and refusals write nothing
    saved = post(op="save", enabled=True, revision=st["revision"]).json()
    assert [a["kind"] for a in saved["apps"] if a["enabled"]] == ["obsidian"]
    doc = json.loads((ws / "collectors.json").read_text())
    assert doc == {"notes": {"obsidian": {"enabled": True, "folders": {"Family": "personal"}, "unmapped_lane": "work",
                                          "vault": str(vault)}}}
    stale = post(op="save", enabled=False, revision=st["revision"])
    assert stale.status_code == 400 and "changed" in stale.json()["message"]
    with monkeypatch.context() as m:
        m.setattr(api, "_scope", lambda: {"state": "not_ruby_profile"})
        assert client.get(URL, headers=auth).status_code != 200 and post().status_code != 200


def test_notes_routes_confirmations_declarations_and_keep_for_workspace(host, notes, tmp_path):
    """Beta 11.14 review fixes through the real host: the notes switch (revA1 F1), a strict firewall's declaration
    (F3) and Google Keep for Workspace (F2). Each new key passes only in its exact shape and only when confirmed."""
    api, ws = notes
    client, auth = host
    vault = tmp_path / "vault"
    vault.mkdir()

    def seed(doc):
        p = ws / "collectors.json"
        p.write_text(json.dumps(doc))
        p.chmod(0o600)

    def post(**over):
        body = dict(target_profile="ruby", op="preview", kind="obsidian", folders={}, unmapped_lane="work",
                    location=str(vault))
        return client.post(URL, headers=auth, json={**body, **over})

    rev = lambda: client.get(URL, headers=auth).json()["revision"]  # noqa: E731
    for bad in (dict(op="save", enabled=True, confirm_off="apple"), dict(op="save", enabled=True, confirm_off=["Apple!"]),
                dict(op="save", enabled=True, declare={"source": "notes_obsidian"}),
                dict(op="save", enabled=True, declare={"source": "calendar", "environment": "production"}),
                dict(confirm_off=[]), dict(declare={"source": "notes_obsidian", "environment": "production"}),
                dict(mailbox="reader@invented.example"), dict(kind="keepworkspace", location="/k.json")):
        assert post(**({"revision": rev()} if bad.get("op") == "save" else {}), **bad).status_code == 400, bad
    # all notes off: the preview lists the app that would wake; the save needs exactly that confirmation
    seed({"notes": {"enabled": False, "apple": {}}})
    pv = post().json()
    assert pv["all_off"] is True and pv["wake"] == [{"kind": "apple", "label": "Apple Notes"}]
    refused = post(op="save", enabled=True, revision=rev())
    assert refused.status_code == 400 and "switched off for every notes app" in refused.json()["message"]
    saved = post(op="save", enabled=True, revision=rev(), confirm_off=["apple"]).json()
    assert [a["kind"] for a in saved["apps"] if a["enabled"]] == ["obsidian"]
    assert json.loads((ws / "collectors.json").read_text())["notes"]["apple"] == {"enabled": False}
    # a strict firewall: the refusal carries the offer; sent back, it is saved with the settings
    seed({"firewall": {"schema": "ruby-firewall/v1", "environment": "production", "strict": True}})
    refused = post(op="save", enabled=True, revision=rev())
    offer = {"source": "notes_obsidian", "environment": "production"}
    assert refused.status_code == 400 and refused.json()["declare"] == offer
    assert post(op="save", enabled=True, revision=rev(), declare=offer).status_code == 200
    assert json.loads((ws / "collectors.json").read_text())["firewall"]["sources"] == {"notes_obsidian": "production"}
    # Google Keep for Workspace: a private key file's path and one address; the content is never sent back
    key = tmp_path / "ruby-keep.json"
    key.write_text(json.dumps({"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----INVENTED"}))
    key.chmod(0o600)
    seed({})
    kw = dict(kind="keepworkspace", location=str(key), mailbox="reader@invented.example")
    pv = post(**kw).json()
    assert pv["listed"] is False and "every person" in pv["allowing"]
    saved = post(op="save", enabled=True, revision=rev(), **kw)
    assert saved.status_code == 200 and "INVENTED" not in saved.text
    assert json.loads((ws / "collectors.json").read_text())["notes"]["keepworkspace"] == {
        "enabled": True, "folders": {}, "unmapped_lane": "work", "key_file": str(key), "mailbox": "reader@invented.example"}
    key.chmod(0o644)
    refused = post(**kw)
    assert refused.status_code == 400 and "private" in refused.json()["message"]
