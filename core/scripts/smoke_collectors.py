#!/usr/bin/env python3
"""Live read-only smoke for the S2 collectors. Prints ONLY per-source ok / n / error (never content).

    ~/.hermes/hermes-agent/venv/bin/python scripts/smoke_collectors.py [--config PATH] [--bridge-dir DIR]

Without ``--config`` every source runs with defaults: no lane mappings (everything falls to the strict
``work`` lane, so the OSRM fallback never sends a location anywhere), weather and bills ``not_configured``.
``--bridge-dir`` keeps Almanac's request/result files in a scratch folder. Nothing is written except those
transient bridge files; no model calls, no sends.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ruby import snapshot  # noqa: E402
from ruby.collectors import config as ccfg  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--bridge-dir")
    a = ap.parse_args()
    doc = json.loads(Path(a.config).read_text()) if a.config else {
        "schema": ccfg.SCHEMA, **{s: {} for s in ccfg.SOURCES}}
    if a.bridge_dir:
        doc.setdefault("almanac", {})["bridge_dir"] = a.bridge_dir
    cfg = ccfg.parse(doc)
    t0 = time.monotonic()
    snap = snapshot.build(cfg, datetime.now(timezone.utc))
    for c in snap["coverage"]:
        print(f"{c['source']:<10} ok={c['ok']!s:<5} n={c['n']:<4} error={c['error']}")
    print(f"skip_tick={snap['skip_tick']} total={snap['total']} by_lane={snap['by_lane']} "
          f"elapsed_s={time.monotonic() - t0:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
