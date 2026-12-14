#!/usr/bin/env python3
"""Fixed, local, no-agent entry for claimed Ideas occurrences. ruby.ideas runner v1.

The packaged bytes are pinned in ruby.ideas. Never accept user arguments or print routine data.
"""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).absolute().parent
if (HERE.name != "scripts" or HERE.parent.name != "ruby" or HERE.parent.parent.name != "profiles"
        or HERE.resolve() != HERE or Path(__file__).is_symlink() or len(sys.argv) != 1
        or any((HERE / rel).is_symlink() for rel in ("ruby", "ruby/__init__.py", "ruby/ideas.py"))
        or (os.environ.get("HERMES_HOME") and Path(os.environ["HERMES_HOME"]) != HERE.parent)):
    sys.exit(1)
sys.path.insert(0, str(HERE))

from ruby.ideas import runner_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(runner_main(HERE.parent))
