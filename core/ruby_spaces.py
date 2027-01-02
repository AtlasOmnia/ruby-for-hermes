#!/usr/bin/env python3
"""Ruby Spaces entry. With a command: the local operator CLI (``ruby_spaces.py --help``). With none: the Ruby Controls
child, one JSON request on stdin and one JSON reply on stdout. See :mod:`ruby.spaces.cli`."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ruby.spaces.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
