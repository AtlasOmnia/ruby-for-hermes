#!/usr/bin/env python3
"""Local mission setup CLI (enrollment, preview, inspection, viewer, preparation-only approvals).

  python scripts/ruby_mission_setup.py --data-dir /ABS/PATH/TO/workspace <verb> ...

Run with a trusted core checkout; imports come only from this checkout (``PYTHONPATH``, the working directory and
user site-packages are dropped). See ``ruby.missions.cli`` for the verbs. Interactive verbs need a terminal.

  python scripts/ruby_mission_setup.py --data-dir /ABS/PATH/TO/workspace run-once

runs one fire now for an offline (local-catalog) setup, through the scheduled worker's own gates.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
CORE = Path(__file__).resolve().parents[1]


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


if __name__ == "__main__":
    _trusted_path()
    from ruby.missions import cli
    sys.exit(cli.main(sys.argv[1:]))
