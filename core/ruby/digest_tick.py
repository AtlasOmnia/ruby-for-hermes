"""Cron entry for ``[ruby] Shadow digest`` (no-agent, fires every 30 min 19:00-22:30; spec §9.3). Posts once per
local day at ``digest.json`` ``time`` when Ruby is in shadow mode and not on HOLD. stdout is always empty.

Env (tests/ops): RUBY_DATA, RUBY_NOW (ISO, aware).
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

from . import digest, feedback, paths, sender, store
from .rollup import write_atomic, build


def _now() -> datetime:
    raw = os.environ.get("RUBY_NOW")
    if raw:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            raise ValueError("RUBY_NOW must carry a UTC offset")
        return dt
    return datetime.now(timezone.utc)


def _transport():
    return sender.urllib_transport


def run(now: datetime | None = None, *, trigger: str = "scheduled", transport=None) -> dict:
    now = now or _now()
    data = paths.data_dir()
    if paths.hold_path(data).exists():
        return {"outcome": "held"}
    try:
        cfg = digest.load_config(data)
        mode_cfg = paths.load_config(data)
    except (digest.ConfigError, paths.ConfigError):
        return {"outcome": "config_invalid"}
    conn = store.open_store(data)
    try:
        if trigger == "scheduled" and not digest.due(conn, now, cfg):
            return {"outcome": "not_due"}
        out = digest.run(conn, data, now, trigger=trigger, transport=transport or _transport(), cfg=cfg)
        try:  # shadow labels -> bench JSONL (workspace only)
            feedback.export_bench(conn, paths.data_dir() / feedback.BENCH_EXPORT)
        except Exception:  # noqa: BLE001
            pass
        try:
            write_atomic(paths.metrics_path(data), build(conn, now, mode_cfg, hold=False))
        except Exception:  # noqa: BLE001
            pass
        return out
    finally:
        conn.close()


def main() -> int:
    run()
    return 0  # silent; errors raise -> non-zero exit -> cron failure alert


if __name__ == "__main__":
    sys.exit(main())
