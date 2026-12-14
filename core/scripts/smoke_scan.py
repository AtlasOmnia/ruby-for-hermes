#!/usr/bin/env python3
"""Counts-only live smoke for the S3 session scanner (and optionally the local router). Writes nothing.

  ~/.hermes/hermes-agent/venv/bin/python scripts/smoke_scan.py [--hermes-root ~/.hermes] [--router URL --model ID]

Reads each source profile's session store read-only (``mode=ro``) exactly as a first scan would (lookback,
min age, caps) and prints per-store counts and timing. Never prints message text, titles or memory content.
With ``--router``, probes router status and sends one *invented* extraction request (no real content).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ruby import extract, learned, router, scanner  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hermes-root", default="~/.hermes")
    ap.add_argument("--router")
    ap.add_argument("--model")
    ap.add_argument("--deadline-s", type=float, default=60)
    a = ap.parse_args()
    cfg = scanner.parse_config({"schema": scanner.SCHEMA, "hermes_root": a.hermes_root})
    now = datetime.now(timezone.utc)
    budget = scanner.Budget(cfg["caps"]["scan_chars"])
    for s in cfg["stores"]:
        t0 = time.monotonic()
        ex = scanner.read_store(s, None, now, cfg, budget=budget)
        ms = int((time.monotonic() - t0) * 1000)
        c = ex["counts"]
        nb = len(scanner.batches(ex, cfg["caps"]["batch_chars"]))
        print(f"{s['profile']:<10} lane={s['lane']:<8} local_only={int(s['local_only'])} error={ex['error']} "
              f"eligible={c['eligible']} included={c['included']} chars={c['chars']} batches={nb} "
              f"session_capped={c['session_capped']} deferred={c['deferred']} ruby_ask_turns={c['ruby_ask_excluded']} "
              f"ruby_ask_sessions={c['ruby_ask_sessions']} hw_set={ex['high_water'] is not None} ms={ms}")
    entries = learned.collect_entries(cfg, now)
    by = {}
    for e in entries:
        by[(e["profile"], e["origin"])] = by.get((e["profile"], e["origin"]), 0) + 1
    print("memory entries:", {f"{p}/{o}": n for (p, o), n in sorted(by.items())})
    if a.router:
        r = router.Router({"base_url": a.router, "model": a.model})
        print("router status:", r.status()["state"])
        batch = {"messages": [{"msg_id": 1, "message_ref": "smoke:1", "session_ref": "smoke:s1", "role": "user",
                               "text": "Invented smoke test: please remind me to renew the library card by "
                                       "2030-01-15.", "time": "2030-01-01T09:00", "source": "tui",
                               "profile": "smoke", "lane": "personal", "local_only": False}], "high_water": 1}
        res = r.complete(extract.build_messages(batch, now), extract.SCHEMA, "ruby_extract", a.deadline_s)
        n = len(res.data["items"]) if res.outcome == "ok" else None
        print(f"router extraction: outcome={res.outcome} error={res.error} items={n} model={res.model} "
              f"tokens_in={res.tokens_in} tokens_out={res.tokens_out} latency_ms={res.latency_ms} "
              f"wait_ms={res.wait_ms} polls={res.polls}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
