#!/usr/bin/env python3
"""Scheduled no-agent calendar worker; never loads an agent or task credential."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ruby.calendar.worker import main

if __name__ == "__main__":
    raise SystemExit(main())
