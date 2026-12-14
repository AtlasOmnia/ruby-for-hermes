#!/usr/bin/env python3
"""Ruby P1 anticipation pass (log only). Installed beside ``ruby_dream.py`` in the Ruby profile's scripts dir.

    python3 ruby_anticipate.py [run]                 the dream external stage ``anticipate`` (dream.json)
    python3 ruby_anticipate.py report [--nights N]   read-only summary + the 14-night log-only gate (JSON)

``run`` is started by the dream (``dream.json`` ``external_stages``; the dream sets ``RUBY_DREAM_NIGHT``) and writes
rows in ``prep_needs`` only; stdout stays empty. It does nothing unless ``workspace/controls/prep.json`` says
``"mode": "log"``. It never sends anything. Exit codes: 0 done / nothing to do, 3 held (HOLD), 4 outside the dream
window or Controls hours, 5 prep.json / dream.json invalid, 6 no store at the current schema.

``report`` prints one JSON object: every night of the window (with or without a row; the dream's own stage row for
nights without one), tokens, and the P1 acceptance gate over the last 14 nights (R3: 12 completed nights = ``done``
nights + quiet nights, i.e. ``skipped`` / ``no_commitments``; ``nights_quiet`` shows them; the median run time is over
``done`` nights only). It opens the store with ``mode=ro``; only if this SQLite refuses that does it use a
``query_only`` connection, which can change no row but may checkpoint the WAL into the main file when it closes.
The store is this profile's ``workspace`` (the scripts dir's parent; ``RUBY_DATA`` for tests).
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import anticipate  # noqa: E402


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("RUBY_NOW must carry a UTC offset")
        return dt
    return datetime.now(timezone.utc)


def _data() -> Path:
    env = os.environ.get("RUBY_DATA")
    return Path(env) if env else Path(__file__).resolve().parent.parent / "workspace"


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "run"
    if cmd == "run" and len(argv) <= 1:
        data = _data()
        res = anticipate.run_night(data, now=_now(), night=os.environ.get("RUBY_DREAM_NIGHT"),
                                   calendar_fn=anticipate.default_calendar_fn(data))
        return int(res["code"])
    if cmd == "report" and (len(argv) == 1 or (len(argv) == 3 and argv[1] == "--nights" and argv[2].isdigit()
                                               and 1 <= int(argv[2]) <= 60)):
        nights = int(argv[2]) if len(argv) == 3 else 14
        sys.stdout.write(json.dumps(anticipate.report(_data(), _now(), nights), indent=1, sort_keys=True) + "\n")
        return 0
    sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
