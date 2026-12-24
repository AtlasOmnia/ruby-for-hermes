"""Beta 11.14: both optional Setup blocks of issue #40 (Notes; Weather and bills) answer through the real authenticated
host with the SHIPPED ``PROVIDER_TRUST`` pins: nothing here replaces the pin table. The synthetic checkout holds
exactly the pinned files, so a file the routes need but the table lacks makes the block unavailable and this fails.
Synthetic workspace, no network, nothing saved."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[2] / "core"
ROUTES = {"/api/plugins/ruby-controls/notes-setup": "ruby-notes-setup/v1",
          "/api/plugins/ruby-controls/collectors-setup": "ruby-collectors-setup/v1"}


@pytest.fixture
def shipped(host, ruby_ws, tmp_path):
    client, auth = host
    client.get(next(iter(ROUTES)), headers=auth)
    api = next(m for m in list(sys.modules.values()) if getattr(m, "PLUGIN", None) == "ruby-controls"
               and hasattr(m, "_intents"))
    core = tmp_path / "core"
    for rel, pin in api.PROVIDER_TRUST.items():
        body = (CORE / rel).read_bytes()
        assert hashlib.sha256(body).hexdigest() == pin, f"stale PROVIDER_TRUST pin: {rel}"
        (core / rel).parent.mkdir(parents=True, exist_ok=True)
        (core / rel).write_bytes(body)
    manifest = ruby_ws / "manifest.json"
    saved = tmp_path / "manifest.json"
    if manifest.exists() or manifest.is_symlink():
        manifest.rename(saved)
    try:
        manifest.write_text(json.dumps({"repo": str(core), "profile": "ruby"}))
        yield api
    finally:
        manifest.unlink(missing_ok=True)
        if saved.exists() or saved.is_symlink():
            saved.rename(manifest)


def test_both_setup_blocks_answer_with_the_shipped_pins(host, shipped, ruby_ws):
    client, auth = host
    for url, contract in ROUTES.items():
        r = client.get(url, headers=auth)
        assert r.status_code == 200 and r.json().get("contract") == contract, (url, r.status_code, r.text[:200])
    assert not (ruby_ws / "collectors.json").exists()          # reading either block writes nothing
