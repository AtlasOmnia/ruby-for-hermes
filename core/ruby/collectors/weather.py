"""Weather collector: Open-Meteo hourly for the configured point, bucketed into local 3-hour blocks.

No default location: without ``lat``/``lon`` in config the source reports ``not_configured``. Exact
values are kept for display; the decision hash uses only the buckets and alerts.
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta, timezone

from ..schedule import current_zone, to_local, to_utc
from . import base

SOURCE = "weather"
URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = "temperature_2m,precipitation_probability,precipitation,weather_code,wind_gusts_10m"
THUNDER = {95, 96, 99}
SNOW = set(range(71, 78)) | {85, 86}
HEAVY_RAIN_CODES = {65, 67, 82}


def precip_bucket(p) -> str:
    p = p or 0
    return "none" if p < 20 else "low" if p < 40 else "likely" if p < 70 else "high"


def temp_bucket(f) -> str:
    return "cold" if f < 45 else "cool" if f < 60 else "mild" if f < 75 else "warm" if f < 88 else "hot"


def _alerts(rows) -> list:
    out = set()
    for r in rows:
        code = r["code"]
        if code in THUNDER:
            out.add("thunderstorm")
        if code in SNOW:
            out.add("snow")
        if (r["precip"] or 0) >= 0.3 or code in HEAVY_RAIN_CODES:
            out.add("heavy_rain")
        if (r["gust"] or 0) >= 40:
            out.add("high_wind")
        if r["temp"] >= 95:
            out.add("heat")
        if r["temp"] <= 32:
            out.add("freeze")
    return sorted(out)


def collect(cfg: dict, now: datetime, *, http) -> base.Result:
    def body() -> base.Result:
        base.admit(cfg)
        lat, lon = cfg.get("lat"), cfg.get("lon")
        if lat is None or lon is None:
            return base.failed(SOURCE, "not_configured")
        hours = int(cfg.get("hours", 24))
        block_h = max(1, int(cfg.get("block_h", 3)))
        q = urllib.parse.urlencode({"latitude": lat, "longitude": lon, "hourly": HOURLY,
                                    "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
                                    "precipitation_unit": "inch", "timeformat": "unixtime", "timezone": "GMT",
                                    "forecast_hours": hours + 2 * block_h, "past_hours": block_h})
        status, doc = http(f"{cfg.get('base_url') or URL}?{q}", {}, float(cfg.get("timeout_s", 15)))
        if status != 200:
            return base.failed(SOURCE, f"http_{status}")
        h = (doc or {}).get("hourly") or {}
        keys = ("time", "temperature_2m", "precipitation_probability", "precipitation", "weather_code",
                "wind_gusts_10m")
        if not all(isinstance(h.get(k), list) for k in keys) or len({len(h[k]) for k in keys}) != 1:
            return base.failed(SOURCE, "bad_result")
        rows = [{"t": datetime.fromtimestamp(int(t), timezone.utc), "temp": float(temp), "prob": prob,
                 "precip": precip, "code": int(code) if code is not None else -1, "gust": gust}
                for t, temp, prob, precip, code, gust in zip(*(h[k] for k in keys)) if temp is not None]
        local = to_local(now)
        first = local.replace(hour=(local.hour // block_h) * block_h, minute=0, second=0, microsecond=0)
        fetched = base.stamp(now)
        records = []
        n_blocks = max(1, -(-hours // block_h))
        for i in range(n_blocks):
            start = to_utc(first) + timedelta(hours=i * block_h)
            end = start + timedelta(hours=block_h)
            block = [r for r in rows if start <= r["t"] < end]
            if not block:
                continue
            temps = [r["temp"] for r in block]
            prob = max((r["prob"] or 0) for r in block)
            bs = to_local(start).isoformat(timespec="seconds")
            records.append(base.record(
                "personal", SOURCE, f"weather:{bs}", fetched, block_start=bs,
                block_end=to_local(end).isoformat(timespec="seconds"),
                precip_bucket=precip_bucket(prob), temp_bucket=temp_bucket(max(temps)),
                temp_min_f=round(min(temps)), temp_max_f=round(max(temps)), precip_prob_max=prob,
                alerts=_alerts(block)))
        if not records:
            return base.failed(SOURCE, "no_data")
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
