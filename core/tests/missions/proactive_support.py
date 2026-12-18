"""Synthetic personal meeting workspace. No service or network required."""
import json
import os
from datetime import datetime
from pathlib import Path

from ruby.missions import configuration as C

MODEL = {"model": "example-local", "port": 19431, "local_only": True}
MODES = {"local_brief": "auto", "local_drafts": "auto", "deadline_check": "auto", "public_research": "off"}


def profile_home(root: Path) -> Path:
    return Path(os.path.realpath(root)) / ".hermes" / "profiles" / "ruby"


def make_workspace(root: Path) -> Path:
    """``<root>/.hermes/profiles/ruby/workspace`` (owner-only) with a synthetic firewall block."""
    data = profile_home(root) / "workspace"
    data.mkdir(parents=True, mode=0o700)
    os.chmod(data, 0o700)
    (data / "collectors.json").write_text(json.dumps(
        {"firewall": {"environment": "synthetic", "strict": True, "sources": {}}}))
    C.write_private_json(data, "proactive-model.json", MODEL)
    return data


def setup_missions(data: Path, *, now: datetime, lanes=("personal",), modes=None, records=(), catalogs=()) -> dict:
    """Missions set up and enabled through the configuration API (optionally with manual catalogs/events)."""
    doc = C.setup(data, {"lanes": list(lanes), "cleanup_consent": False}, revision=0, now=now)
    for cat in catalogs:
        doc = C.put_catalog(data, cat, revision=doc["revision"], now=now, replace=False)
    for rec in records:
        doc = C.put_event(data, rec, revision=doc["revision"], now=now, replace=False)
    return C.set_enabled(data, enabled=True, modes=dict(MODES, **(modes or {})), revision=doc["revision"], now=now)
