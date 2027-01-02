#!/usr/bin/env python3
"""Ruby Controls v0.1 entry (contract docs/design/controls-contract-v1.md §6; S18 v2: controls-contract-v2.md; daily Max hours v3: controls-contract-v3.md). Installed beside ``ruby_tick.py`` in
the Ruby profile's scripts dir and called only by the Ruby Controls desktop plugin's authenticated backend:

    python ruby_controls.py <describe|status|preview|save|control>   # one JSON object on stdin and on stdout

The data dir is the profile workspace (``$HERMES_HOME/workspace``); the plugin never passes a path. Refusals are
``{"ok": false, "code": <fixed code>}`` with exit 0; nothing is ever printed to stderr on a refusal.
"""
import json
import os
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import controls  # noqa: E402

MAX_STDIN = 16384
RELAY_CONTRACT_SHA256 = "47d15f3c2d6270681bd194ad4907917d77849f3d3f94d0060e844c383413e5e1"   # sha256 of docs/design/controls-relay-v1.md (the addendum text)
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _real_dir(path: Path) -> bool:
    """A directory that is not a symlink and, on Windows, not a junction or other reparse point (lstat only)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) \
        and not (getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("RUBY_NOW must carry a UTC offset")
        return dt
    return datetime.now(timezone.utc)


def _out(doc: dict) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True))
    sys.stdout.flush()
    return 0


def run(cmd: str, payload: dict) -> dict:
    now = _now()
    if cmd == "describe-work-channels":
        return {"ok": True, "contract": "ruby-work-channels/v1", "contract_sha256": "fd75f1ba00c95899a3a8c24846d06d4964edb9a3717989802bdacffdd4fb5066"}
    if cmd == "describe-relay":   # #43 optional addendum: speak through the main assistant
        return {"ok": True, "contract": "ruby-relay-assistant/v1", "contract_sha256": RELAY_CONTRACT_SHA256}
    if cmd == "describe":   # S18: {"contract": "ruby-controls/v2"} selects the v2 description; default = v1 bytes
        return {"ok": True, **controls.describe(payload.get("contract"))}
    home = os.environ.get("HERMES_HOME")  # never RUBY_DATA or a caller-supplied path: the profile home only
    if not home:
        return {"ok": False, "code": "no_workspace"}
    data = Path(home) / "workspace"
    if not _real_dir(data):
        return {"ok": False, "code": "no_workspace"}
    if controls.profile_of(data) != "ruby":
        return {"ok": False, "code": "wrong_profile"}
    if cmd == "work-channels":
        from ruby import paths, work_channel_setup
        from ruby.hermes_channels import _quiet
        try:
            with _quiet():
                if payload.get("op") not in ("work_off", "disconnect", "saved"):   # saved: this computer only
                    agent = paths.hermes_agent_dir()
                    sys.path.insert(0, str(agent))
                    paths.attach_hermes_packages(agent)
                return {"ok": True, **work_channel_setup.command(data, payload, now=now)}
        except SystemExit:
            return {"ok": False, "code": "channel:host_unavailable"}
        except ValueError as exc:
            code = str(exc)
            return {"ok": False, "code": code if code.startswith("channel:") else "channel:unavailable"}
    if cmd == "relay":
        from ruby import relay_setup
        try:
            return {"ok": True, **relay_setup.command(data, payload, now=now)}
        except relay_setup.SetupError as exc:
            return {"ok": False, "code": str(exc.args[0])}
    if cmd == "status":   # v4: {"contract": "ruby-controls/v4"} adds Ruby's own v1-v3 -> v4 upgrade (upgrade_view)
        #                   and (Phase A) the read-only acceptance summary (acceptance_view)
        doc = {"ok": True, **controls.status(data, now)}
        if payload.get("contract") == controls.SCHEMA_V4:
            doc.update(controls.upgrade_view(data, now))
            try:   # Phase A: the read-only acceptance summary (v4 callers only; never breaks status)
                doc.update(controls.acceptance_view(data, now))
            except Exception as exc:  # noqa: BLE001 — fixed code only
                doc["acceptance"] = {"ok": False, "code": f"internal:{type(exc).__name__}"}
        return doc
    if cmd == "preview":
        return {"ok": True, **controls.preview(data, payload.get("settings"), now=now)}
    if cmd == "save":
        res = controls.save(data, payload.get("settings"), base_revision=payload.get("base_revision"), now=now,
                            digest=payload.get("digest"), allow_downgrade=payload.get("allow_downgrade", False))
        return {"ok": True, **res}
    # Separate verbs: an older entry must reject a checked lift, not ignore
    # an unfamiliar field on the legacy one-shot control command.
    if cmd == "resume-intent":
        return {"ok": True, "revision": controls.resume_revision(data)}
    if cmd == "resume-checked":
        return {"ok": True, **controls.control(data, "resume", now=now,
                                                resume_revision_expected=payload.get("revision"))}
    if cmd == "control":
        return {"ok": True, **controls.control(data, payload.get("action"), now=now, hours=payload.get("hours"))}
    return {"ok": False, "code": "unknown_command"}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return _out({"ok": False, "code": "usage"})
    raw = sys.stdin.read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        return _out({"ok": False, "code": "too_large"})
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return _out({"ok": False, "code": "bad_json"})
    if not isinstance(payload, dict):
        return _out({"ok": False, "code": "bad_json"})
    try:
        return _out(run(argv[1], payload))
    except controls.ControlsError as exc:
        return _out({"ok": False, "code": exc.code, **exc.detail})
    except Exception as exc:  # noqa: BLE001 — fixed code only, never a trace or a path
        return _out({"ok": False, "code": f"internal:{type(exc).__name__}"})


if __name__ == "__main__":
    sys.exit(main(sys.argv))
