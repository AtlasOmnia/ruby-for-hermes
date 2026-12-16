"""Reminders collector: Almanac ``reminders`` (open reminders), overdue + due within ``horizon_h``.

List -> lane from config. Bridge note previews are discarded; undated reminders are skipped (not time-relevant).
"""
from __future__ import annotations

from datetime import datetime

from . import base
from .almanac import AlmanacError
from .todoist import in_window, parse_due

SOURCE = "reminders"


def collect(cfg: dict, now: datetime, *, almanac) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        try:
            doc = almanac({"op": "reminders", "limit": 200}, timeout=float(cfg.get("timeout_s", 30)))
        except AlmanacError as exc:
            return base.failed(SOURCE, exc.code)
        items = doc.get("reminders")
        if not isinstance(items, list):
            return base.failed(SOURCE, "bad_result")
        fetched = base.stamp(now)
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        records = []
        for r in items:
            if not isinstance(r, dict) or r.get("completed"):
                continue
            value, has_time = parse_due({"date": r.get("due")} if r.get("due") else None)
            if value is None:
                continue
            include, overdue = in_window(value, has_time, now, float(cfg.get("horizon_h", 48)))
            if not include:
                continue
            lane = base.resolve_lane([r.get("list")], cfg.get("lists", {}), default)
            if lane == base.IGNORE:
                continue
            fields = {"title": base.clip(r.get("title")),
                      "due": value.isoformat(timespec="seconds") if has_time else value.isoformat(),
                      "due_has_time": has_time, "overdue": overdue}
            if lane != "work":
                fields["list"] = base.clip(r.get("list"), 80)
            records.append(base.record(lane, SOURCE, f"reminder:{r.get('id')}", fetched, **fields))
        records.sort(key=lambda x: (x["due"], x["ref"]))
        limit = int(cfg.get("limit", 100))
        total = doc.get("total")
        partial = total > len(items) if type(total) is int else len(items) >= 200
        error = "incomplete_pages" if partial or doc.get("truncated") or len(records) > limit else None
        records = records[:limit]
        return base.Result(records, base.coverage(SOURCE, True, error, len(records)))

    return base.guarded(SOURCE, body)
