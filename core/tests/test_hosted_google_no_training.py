"""Google accounts whose Hermes connector results carry the ``no_training`` data-use label.

Field report: two Google accounts connected through Hermes Connections with explicit aliases, ``"provider":
"hermes"`` for ``mail`` and ``calendar`` in ``collectors.json``, and every scheduled read reported
``data_use_restricted`` with a data-use set of exactly ``["no_training"]``.

This reproduces that setup offline with the REAL installed Hermes dispatch in a child process: Ruby's
``hosted_read`` -> ``tools.calls.handle_function_call`` -> ``dispatch_connector_call`` -> ``record_data_use`` ->
``collect_data_use``. Only the connector gateway client is replaced (``tools.connectors.gateway.bridge``'s client
factory and availability check): the fake builds each answer with Hermes' own wire model
(``ConnectorExecuteSingleResponse``, ``dataUse.requires``) and Hermes' own ``client._result_dict``, exactly as the
real client does after its HTTP request. No socket is opened; synthetic aliases and ids only.

What it shows: the refusal is Ruby's deliberate ordinary-reader rule (any data-use requirement is refused), not a
transport, alias or platform fault -- the same pages without the label are read, and the counts-only path accepts
the same labelled pages.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from child_env import child_env
from conftest import REPO

AGENT = Path(os.environ.get("HERMES_AGENT_DIR") or Path(sys.prefix).parent)   # the Hermes venv's owning checkout
HAS_HERMES = all((AGENT / rel).exists() for rel in (
    "tools/calls.py", "tools/connectors/dispatch.py", "tools/connectors/data_use.py",
    "tools/connectors/gateway/bridge.py", "tools/connectors/gateway/wire.py", "tools/connectors/gateway/client.py"))
pytestmark = pytest.mark.skipif(not HAS_HERMES, reason="installed Hermes agent not present")

ALIASES = {"mail": "synth-home-mail", "calendar": "synth-work-cal"}   # two accounts, explicit aliases

DRIVER = r"""
import json, sys
req = json.loads(sys.stdin.read())
sys.path.insert(0, req["repo"])
sys.path.insert(0, req["agent"])
from tools.connectors.gateway import bridge, client as gclient, wire

pages = {"gmail": {"messages": []}, "googlecalendar": {"kind": "calendar#events", "items": []}}
seen = []

class Gateway:
    # Stands in for ConnectorClient after its HTTP leg: Hermes' own wire models and result shaping.
    def schemas(self, tools):   # the file-input check Hermes runs before a call with arguments
        doc = {"schemas": {slug: {"connector": "c", "tool": slug, "inputSchema": {"type": "object"}}
                           for slug in tools}}
        return wire.ConnectorSchemasResponse.model_validate(doc).model_dump()

    def execute(self, planned, **_kw):
        out = []
        for plan in planned:
            seen.append([plan.connector, plan.arguments.get("connector_alias")])
            result = {"connector": plan.connector, "tool": plan.tool, "data": pages[plan.connector],
                      "account": plan.arguments.get("connector_alias")}
            if req["requires"] is not None:
                result["dataUse"] = {"requires": req["requires"]}
            parsed = wire.ConnectorExecuteSingleResponse.model_validate({"result": result})
            out.append(gclient._result_dict(parsed.result))
        return out

bridge.connectors_available = lambda *a, **k: True
bridge._default_client_factory = lambda call=None: Gateway()

from ruby import snapshot
from ruby.collectors import config, hosted_read
from ruby.collectors.base import CollectorError
from datetime import datetime, timezone

now = datetime(2026, 11, 23, 14, 0, tzinfo=timezone.utc)
cfg = config.parse({"mail": {"provider": "hermes", "account": req["aliases"]["mail"], "connector_lane": "personal"},
                    "calendar": {"provider": "hermes", "account": req["aliases"]["calendar"],
                                 "connector_lane": "work"},
                    "timeouts_s": {"mail": 10, "calendar": 10}})
snap = snapshot.build(cfg, now)
out = {"coverage": {c["source"]: {"ok": c["ok"], "error": c["error"]} for c in snap["coverage"]},
       "records": len(snap["records"]), "skip_tick": snap["skip_tick"], "skip_reason": snap["skip_reason"]}
counts = {}
for source in ("mail", "calendar"):
    section = {"provider": "hermes", "account": req["aliases"][source], "connector_lane": "personal",
               "enabled": True, "timeout_s": 10}
    try:
        counts[source] = hosted_read.google_counts(source, section, now)
    except CollectorError as exc:
        counts[source] = exc.code
out["counts"] = counts
out["seen"] = seen
print(json.dumps(out))
"""


def drive(tmp_path, requires):
    home = tmp_path / "profiles" / "ruby"
    (home / "workspace").mkdir(parents=True)
    user, tmp = tmp_path / "userhome", tmp_path / "tmp"
    user.mkdir()
    tmp.mkdir()
    env = child_env({"HERMES_HOME": str(home), "RUBY_DATA": str(home / "workspace"), "HOME": str(user),
                     "TMPDIR": str(tmp), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_NO_NETWORK": "1",
                     "HERMES_AGENT_DIR": str(AGENT), "HERMES_DISABLE_LAZY_INSTALLS": "1",
                     "PYTHONDONTWRITEBYTECODE": "1", "DEVELOPER_DIR": str(tmp_path / "no-developer-dir"),
                     "TZ": "UTC"})
    req = {"repo": str(REPO), "agent": str(AGENT), "aliases": ALIASES, "requires": requires}
    p = subprocess.run([sys.executable, "-I", "-B", "-c", DRIVER], input=json.dumps(req), capture_output=True,
                       text=True, env=env, timeout=180)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_no_training_label_refuses_both_ordinary_google_readers(tmp_path):
    out = drive(tmp_path, ["no_training"])
    # exactly the field report: both readers refused, nothing collected
    assert out["coverage"]["mail"] == {"ok": False, "error": "data_use_restricted"}
    assert out["coverage"]["calendar"] == {"ok": False, "error": "data_use_restricted"}
    assert out["records"] == 0
    # and the refused calendar holds the whole scheduled check
    assert out["skip_tick"] is True and out["skip_reason"] == "calendar_partial"
    # each account was asked under its own alias: not an alias or account-binding fault
    assert ["gmail", ALIASES["mail"]] in out["seen"] and ["googlecalendar", ALIASES["calendar"]] in out["seen"]


def test_same_pages_without_the_label_are_read(tmp_path):
    out = drive(tmp_path, None)
    assert out["coverage"]["mail"] == {"ok": True, "error": None}
    assert out["coverage"]["calendar"] == {"ok": True, "error": None}
    assert out["skip_tick"] is False


def test_counts_only_path_accepts_the_same_labelled_pages(tmp_path):
    out = drive(tmp_path, ["no_training"])
    assert out["counts"]["mail"] == {"unread": 0, "starred": 0}
    assert out["counts"]["calendar"] == {"busy": 0, "next_minutes": -1}


@pytest.mark.parametrize("requires", [["zero_retention"], ["no_training", "zero_retention"]])
def test_stricter_labels_are_refused_everywhere(tmp_path, requires):
    out = drive(tmp_path, requires)
    assert out["coverage"]["mail"]["error"] == out["coverage"]["calendar"]["error"] == "data_use_restricted"
    assert out["counts"] == {"mail": "data_use_restricted", "calendar": "data_use_restricted"}
