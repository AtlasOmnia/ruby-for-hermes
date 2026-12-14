"""Silent no-agent entry point installed beside the isolated Ruby Hands package."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ruby.hands import executor


if __name__ == "__main__":
    sys.exit(executor.main())
