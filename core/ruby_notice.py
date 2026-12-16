#!/usr/bin/env python3
"""Fixed, local, no-agent entry for Ruby's native notice job (``[ruby-notice g<N> …]``). ruby.native_jobs entry v1.

The packaged bytes are pinned in ``ruby.native_jobs.SCRIPT_SHA256``. Never accepts arguments. Hermes delivers this
script's stdout verbatim to the job's pinned target, so stdout is either exactly the fixed notice or nothing, and
stderr is always empty (Hermes keeps both in its job records). It prints the notice only when
``native_jobs.route`` still verifies the profile, the selection, the exact owned job, no duplicate and the selected
home's current target, and ``native_offers.take_notice`` (on Ruby's day shape) consumed a pending handoff for that
route. Every refusal or error is silence with exit status 0.
"""
import os
import sys
from pathlib import Path

NOTICE = "Ruby has a suggestion. Open Ruby to review it."
HERE = Path(__file__).absolute().parent


def _take() -> str:
    if (HERE.name != "scripts" or HERE.parent.name != "ruby" or HERE.parent.parent.name != "profiles"
            or HERE.resolve() != HERE or Path(__file__).is_symlink() or len(sys.argv) != 1
            or any((HERE / rel).is_symlink() for rel in ("ruby", "ruby/__init__.py", "ruby/native_jobs.py",
                                                         "ruby/native_offers.py"))
            or os.environ.get("HERMES_HOME") != str(HERE.parent)):
        return ""
    sys.path.insert(0, str(HERE))
    from ruby import controls, ideas, native_jobs, native_offers, paths, store
    data = HERE.parent / "workspace"
    route = native_jobs.route(data)
    if route is None or not native_offers.is_current(route) or not paths.db_path(data).is_file():
        return ""
    now = ideas._now()
    conn = store.open_store(data)
    try:
        with controls.zone_scope(data, now):
            text = native_offers.take_notice(conn, data=data, now=now, route=route)
    finally:
        conn.close()
    return text if text == NOTICE else ""


def main() -> None:
    sys.dont_write_bytecode = True
    out = os.dup(1)
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    os.dup2(null, 2)                        # nothing Ruby or Hermes logs reaches Hermes' job records
    try:
        text = _take()
    except BaseException:                   # noqa: BLE001 -- any refusal or failure is silence
        text = ""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:                       # noqa: BLE001
        pass
    if text == NOTICE:
        os.write(out, (NOTICE + "\n").encode("utf-8"))
    os._exit(0)


if __name__ == "__main__":
    main()
