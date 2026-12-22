#!/usr/bin/env python3
"""Entry of the opt-in check monitor (``ruby.check_monitor``), started every 10 minutes by the operating system's own
scheduler (``rubyctl monitor enable``), never by Hermes. Takes no arguments, prints nothing; without a saved choice it
does nothing."""
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main() -> int:
    data = HERE.parent / "workspace"
    os.environ["HERMES_HOME"] = str(HERE.parent)
    os.environ.pop("RUBY_DATA", None)
    from ruby import check_monitor, ideas
    check_monitor.run(data, ideas._now())
    return 0


if __name__ == "__main__":
    sys.exit(main())
