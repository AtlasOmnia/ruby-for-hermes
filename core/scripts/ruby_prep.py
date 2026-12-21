"""Silent no-agent entry point installed beside the isolated ruby-prep worker package (``prepctl.py install``)."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ruby.prep import heartbeat
from ruby.prep import worker


if __name__ == "__main__":
    try:                                   # F4: every poll, before the pipeline; only with usable settings, so a
        _cfg = worker.load_config(worker.data_dir())      # worker that cannot answer does not count as running
    except Exception:  # noqa: BLE001 -- silent: any settings problem means no heartbeat
        _cfg = None
    if _cfg and _cfg.get("model"):
        heartbeat.write(worker.data_dir() / "queue", datetime.now(timezone.utc))
    sys.exit(worker.main())
