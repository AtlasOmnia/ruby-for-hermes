"""The install package boundary: exactly the shipping files, no private Hermes core import, and the host's documented
mandatory plugin-route auth gate (not a plugin-imported private guard) refusing every unauthenticated route."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from conftest import RUBY_HOME

PKG = RUBY_HOME / "plugins" / "ruby-controls"
BASE = "/api/plugins/ruby-controls"
# Keep in step with scripts/package_files.txt (the single allowlist the packager and the runner both read).
SHIP = {"plugin.yaml", "__init__.py", "README.md", "CHANGELOG.md", "LICENSE", "contract/controls-contract-v1.md",
        "contract/controls-contract-v2.md", "contract/controls-contract-v3.md", "contract/controls-contract-v4.md", "contract/controls-contract-v5.md",
        "contract/controls-contract-v5-ideas.md", "contract/controls-contract-v5-prep.md", "contract/controls-contract-v5-prep-offers.md", "contract/controls-contract-v5-conversations.md", "contract/controls-collectors-setup-v1.md", "contract/controls-contract-v5-dayplan-picks.md", "contract/controls-contract-v5-calendar.md", "dashboard/manifest.json", "dashboard/plugin_api.py", "desktop/plugin.js",
        "dashboard/mission_trust.json", "dashboard/spaces_trust.json", "dashboard/spaces_mobile.js",
        "contract/controls-spaces-v1.md", "contract/controls-work-channels-v1.md", "contract/controls-relay-v1.md"}
# Documented public plugin surface (developer-guide/plugins/public-api.md: ``hermes_constants`` whole module).
PUBLIC_HERMES = {"hermes_constants"}


def test_installed_package_is_exactly_the_shipping_set():
    got = {p.relative_to(PKG).as_posix() for p in PKG.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    assert got == SHIP


def test_shipped_package_has_no_private_core_imports():
    from hermes_cli.plugin_validate_private_imports import private_import_findings
    assert private_import_findings(PKG) == []


def test_shipped_python_imports_only_documented_public_hermes_modules():
    bad = []
    for py in PKG.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text())):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for m in mods:
                top = m.split(".")[0]
                if (top.startswith("hermes") or top in ("agent", "tools", "gateway", "cron")) and m not in PUBLIC_HERMES:
                    bad.append(f"{py.name}:{node.lineno} {m}")
    assert bad == []


@pytest.mark.parametrize("method,path", [("GET", "/state"), ("POST", "/preview"), ("POST", "/commit"),
                                         ("POST", "/control/intent"), ("POST", "/control"),
                                         ("POST", "/ideas/preview"), ("POST", "/ideas/commit"),
                                         ("GET", "/missions/state"), ("POST", "/missions/intent"),
                                         ("POST", "/missions/commit"), ("POST", "/output-feedback"),
                                         ("GET", "/ticktick"), ("POST", "/ticktick"),
                                         ("GET", "/work-channels"), ("POST", "/work-channels"),
                                         ("GET", "/conversation-memory"), ("POST", "/conversation-memory/preview"),
                                         ("POST", "/conversation-memory/confirm"),
                                         ("GET", "/relay"), ("POST", "/relay"),
                                         ("GET", "/spaces/status"), ("POST", "/spaces/request"),
                                         ("GET", "/spaces/mobile"), ("GET", "/spaces/mobile.js"),
                                         ("GET", "/assignments"), ("POST", "/assignments")])
@pytest.mark.parametrize("headers", [{}, {"X-Hermes-Session-Token": "forged"}, {"Authorization": "Bearer forged"}])
def test_host_gate_refuses_every_route_without_valid_session(host, ruby_ws, method, path, headers):
    client, _ = host
    body = {"human": True, "target_profile": "ruby", "action": "pause_1h"}  # caller flags are never auth
    r = client.request(method, BASE + path, headers=headers, json=None if method == "GET" else body)
    assert r.status_code == 401
    assert not (RUBY_HOME / "workspace" / "controls" / "settings.json").exists()
    assert not (RUBY_HOME / "workspace" / "HOLD").exists()
