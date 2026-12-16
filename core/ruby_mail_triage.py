#!/usr/bin/env python3
"""Ruby mail triage dry run (staged, read-only). Private operator command; nothing is sent, scheduled or written.

    python3 ruby_mail_triage.py --data-dir <ruby workspace> --personal <icloud address> [--personal ...]
                                [--business <exact address> ...] [--since-h 24] [--limit 25] [--no-model]
                                [--excerpts] [--mail-home DIR] [--accounts-db FILE]

Reads Apple Mail's Envelope Index and Accounts DB strictly read-only and the messages' local ``.emlx`` bodies,
only for the exact addresses given (``ruby.mail_triage`` documents every exclusion). ``--data-dir`` supplies
``router.json`` (loopback primary only; no fallbacks, no API keys) and, if present, ``collectors.json`` (accounts it
maps to ``work`` / ``ignore`` are always skipped). Prints one JSON object: aggregate counts by default; ``--excerpts``
adds bounded, sanitized per-message excerpts and is for the operator's own terminal only. Refusals print
``{"ok": false, "code": <fixed code>}`` and exit 1; usage errors exit 2. Nothing is logged.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import mail_triage as mt  # noqa: E402
from ruby import router as router_mod  # noqa: E402
from ruby.schedule import TZ  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ruby_mail_triage.py", description="Read-only personal/Business mail triage dry run")
    p.add_argument("--data-dir", required=True, type=Path)
    p.add_argument("--personal", action="append", default=[], metavar="ADDRESS")
    p.add_argument("--business", action="append", default=[], metavar="ADDRESS")
    p.add_argument("--since-h", type=int, default=mt.DEFAULTS["since_h"])
    p.add_argument("--limit", type=int, default=mt.DEFAULTS["per_lane_limit"], help="messages per lane")
    p.add_argument("--model-deadline-s", type=float, default=mt.DEFAULTS["model_deadline_s"])
    p.add_argument("--no-model", action="store_true", help="heuristic labels only; no model request")
    p.add_argument("--excerpts", action="store_true", help="private: include sanitized per-message excerpts")
    p.add_argument("--mail-home", type=Path)
    p.add_argument("--accounts-db", type=Path)
    return p


def main(argv=None, *, now: datetime | None = None, stores=None, transport=None, clock=None, out=None) -> int:
    """``stores`` / ``transport`` / ``clock`` ((monotonic, sleep)) are test seams; the command uses the real ones."""
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        opts = mt.parse_options(args.personal, args.business, since_h=args.since_h, per_lane_limit=args.limit,
                                model_deadline_s=args.model_deadline_s, excerpts=args.excerpts,
                                use_model=not args.no_model)
        mapping = mt.read_collectors_mail(args.data_dir)
        router = None
        if opts["use_model"]:
            timing = {"clock": clock[0], "sleep": clock[1]} if clock else {}
            router = router_mod.Router(mt.local_router_config(args.data_dir), transport=transport, **timing)
        if stores is None:
            stores = mt.default_stores(mapping, args.mail_home, args.accounts_db)
        open_index, accounts_fn, load_body = stores
        from ruby import controls
        at = now or datetime.now(TZ)
        with controls.zone_scope(args.data_dir, at):
            result = mt.run(opts, now=at, open_index=open_index, accounts_fn=accounts_fn,
                            load_body=load_body, mapping=mapping, router=router)
    except mt.TriageError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "dry_run": True}), file=out)
        return 1
    except Exception as exc:  # noqa: BLE001 — never echo an exception message (it can carry mail content)
        print(json.dumps({"ok": False, "code": "internal_error", "error": type(exc).__name__, "dry_run": True}),
              file=out)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1), file=out)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
