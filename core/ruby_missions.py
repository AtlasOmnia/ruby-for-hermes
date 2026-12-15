#!/usr/bin/env python3
"""Fixed, local, no-agent entry for Ruby's optional mission job (``[ruby-missions m…]``). ruby.mission_jobs entry v1.

The packaged bytes are pinned in ruby.mission_jobs. Never accepts arguments or prints mission data. Runs
``ruby.missions.worker.main()`` only for an on-time fire of the registered job; a missing worker fails closed.
"""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).absolute().parent
if (HERE.name != "scripts" or HERE.parent.name != "ruby" or HERE.parent.parent.name != "profiles"
        or HERE.resolve() != HERE or Path(__file__).is_symlink() or len(sys.argv) != 1
        or any((HERE / rel).is_symlink() for rel in ("ruby", "ruby/__init__.py", "ruby/mission_jobs.py"))
        or (os.environ.get("HERMES_HOME") and Path(os.environ["HERMES_HOME"]) != HERE.parent)):
    sys.exit(1)
sys.path.insert(0, str(HERE))

from ruby.mission_jobs import scheduled_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(scheduled_main(HERE.parent))
