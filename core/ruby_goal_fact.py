#!/usr/bin/env python3
"""Ruby "goal help", the overnight part. Installed beside ``ruby_dream.py`` in the Ruby profile's scripts dir.

    python3 ruby_goal_fact.py [run]      the dream external stage (dream.json ``external_stages``)

Started by the dream, which sets ``RUBY_DREAM_NIGHT``. It does nothing unless ``workspace/controls/goal_help.json``
switches a part on, and it never sends anything; stdout stays empty.

- ``"fact": "on"``: one plain fact for at most three goals (``ruby.goal_fact.run_night``; rows in ``goal_facts`` only).
- ``"offers": "on"``, and only when ``ruby/goal_offers.py`` is installed: ``goal_offers.run_night(data, router, now)``,
  after the facts, with the same router. Not called when the facts stopped because the model gave no answer.

Both parts obey the dream's rule for external stages: any HOLD, or a run outside this night's window, does nothing.
Exit codes: 0 done / nothing to do, 3 held (HOLD), 4 outside the dream window or Controls hours, 5 settings invalid,
6 no store at the current schema. The store is this profile's ``workspace`` (the scripts dir's parent; ``RUBY_DATA``
for tests).
"""
import importlib
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby import goal_fact, goal_help  # noqa: E402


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


def _offers():
    """``ruby.goal_offers`` when it is installed, else None. An error inside the module is not hidden."""
    try:
        return importlib.import_module("ruby.goal_offers")
    except ModuleNotFoundError as exc:
        if exc.name != "ruby.goal_offers":
            raise
        return None


def run(data: Path, now: datetime, night, router=None) -> int:
    on = goal_help.load(data)
    offers = _offers() if on["offers"] else None
    if not on["fact"] and offers is None:
        return goal_fact.OK
    closed = goal_fact.gate(data, now, night)
    if closed is not None:
        return closed[0]
    router = router if router is not None else goal_fact.make_router(data)
    res = goal_fact.run_night(data, now=now, night=night, router=router) if on["fact"] else {"code": goal_fact.OK}
    if res["code"] != goal_fact.OK or res.get("outcome") == "stopped":
        return int(res["code"])
    if offers is not None and router is not None and goal_fact.gate(data, now, night) is None:
        offers.run_night(data, router, now)
    return goal_fact.OK


def main(argv: list[str]) -> int:
    if argv in ([], ["run"]):
        return run(_data(), _now(), os.environ.get("RUBY_DREAM_NIGHT"))
    sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
