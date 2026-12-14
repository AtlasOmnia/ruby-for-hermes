#!/usr/bin/env python3
"""Cron entry point for ``[ruby] Dream`` (no-agent, overnight grid). Installed beside the ``ruby`` package in the
profile's scripts dir; stdout stays empty so cron delivery is silent. Never sends anything."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby.dream import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
