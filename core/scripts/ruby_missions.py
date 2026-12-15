#!/usr/bin/env python3
"""Operator entry for Ruby's optional mission job: the same verbs as ``rubyctl.py missions``.

  ~/.hermes/hermes-agent/venv/bin/python scripts/ruby_missions.py status|enable|disable|remove|recover
                 [--hermes-home ~/.hermes] [--dry-run] [--json]

Run from a checkout with Hermes' own Python (the supported cron store API). Never creates any job but the one owned
mission job, and only on ``enable``; registering it does not authorize any mission to run.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rubyctl  # noqa: E402

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "missions", *sys.argv[1:]]
    sys.exit(rubyctl.main())
