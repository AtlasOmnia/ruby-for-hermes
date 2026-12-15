#!/usr/bin/env python3
"""Controls adapter for Ruby missions: one JSON request on stdin, one JSON reply on stdout.

  python scripts/ruby_mission_control.py --data-dir /ABS/PATH/TO/workspace  < {"op": "...", "payload": {...}}

Exit 0 when the reply is ``{"ok": true, ...}``, 1 for a denial, 2 for a usage error. The only options are
``--data-dir ABS``; the request carries an op and a payload, never a path, module, command or permission. Imports
come only from this trusted core checkout (the script's own ``core`` directory); ``PYTHONPATH``, the working
directory and user site-packages are dropped from ``sys.path`` before anything from Ruby is imported. See
``ruby.missions.service`` for the operations.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
CORE = Path(__file__).resolve().parents[1]
MAX_REQUEST = 64 * 1024


def _trusted_path() -> None:
    ambient = {os.path.abspath(p) for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p}
    ambient.add(os.path.abspath(os.getcwd()))
    try:
        import site
        ambient.add(os.path.abspath(site.getusersitepackages()))
    except Exception:  # noqa: BLE001
        pass
    skip = {str(CORE), str(CORE / "scripts")}
    keep = [p for p in sys.path if p and os.path.abspath(p) not in ambient and os.path.abspath(p) not in skip]
    sys.path[:] = [str(CORE)] + keep


def _reply(doc: dict, code: int) -> int:
    sys.stdout.write(json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return code


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "--data-dir" or not os.path.isabs(argv[1]):
        return _reply({"ok": False, "code": "usage"}, 2)
    raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
    if len(raw) > MAX_REQUEST:
        return _reply({"ok": False, "code": "request_too_large"}, 1)
    try:
        req = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _reply({"ok": False, "code": "bad_request"}, 1)
    if not isinstance(req, dict) or set(req) != {"op", "payload"} or not isinstance(req["op"], str):
        return _reply({"ok": False, "code": "bad_request"}, 1)
    _trusted_path()
    from ruby.missions import service
    out = service.command(Path(argv[1]), req["op"], req["payload"], now=datetime.now(timezone.utc))
    return _reply(out, 0 if out.get("ok") is True else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
