"""Reminders (Almanac ``reminders``), weather (Open-Meteo, bucketed) and Bills Register collectors."""
from __future__ import annotations

import json

from collector_helpers import FIX, NOW, FakeAlmanac, FakeHTTP, load
from ruby.collectors import bills, reminders, weather
from ruby.collectors.almanac import AlmanacError

# ---------- reminders ----------

REM_CFG = {"lists": {"Work List Example": "business"}, "unmapped_lane": "personal", "horizon_h": 48}


def rem(answers=None):
    alm = FakeAlmanac(answers if answers is not None else {"reminders": load("almanac_reminders.json")})
    return reminders.collect(REM_CFG, NOW, almanac=alm), alm


def test_reminders_window_lanes_and_no_notes():
    res, alm = rem()
    assert alm.calls[0]["op"] == "reminders" and alm.calls[0]["limit"] == 200
    r = {x["title"]: x for x in res.records}
    assert set(r) == {"Return library book", "Call the shop", "Renew thing"}
    assert r["Return library book"]["overdue"] is True and r["Call the shop"]["overdue"] is False
    assert r["Renew thing"]["lane"] == "business" and r["Call the shop"]["lane"] == "personal"
    assert "private note text" not in json.dumps(res.records)
    assert res.coverage == {"source": "reminders", "ok": True, "error": None, "n": 3}


def test_reminders_failure():
    res, _ = rem({"reminders": AlmanacError("no_access", "x")})
    assert res.coverage == {"source": "reminders", "ok": False, "error": "no_access", "n": 0}


# ---------- weather ----------

W_CFG = {"lat": 10.0, "lon": 20.0, "hours": 24, "block_h": 3}
OM = "https://api.open-meteo.com/v1/forecast"


def wx(cfg=W_CFG, routes=None):
    http = FakeHTTP(routes if routes is not None else {OM: (200, load("open_meteo_hourly.json"))})
    return weather.collect(cfg, NOW, http=http), http


def test_weather_request_uses_configured_coords_only():
    res, http = wx()
    url = http.calls[0][0]
    assert "latitude=10.0" in url and "longitude=20.0" in url and "timeformat=unixtime" in url
    assert res.coverage["ok"] is True and res.coverage["n"] == 8


def test_weather_blocks_buckets_and_alerts():
    res, _ = wx()
    blocks = {r["block_start"]: r for r in res.records}
    first = blocks["2026-11-23T09:00:00-05:00"]
    assert first["precip_bucket"] == "none" and first["temp_bucket"] in {"mild", "warm"}
    noon = blocks["2026-11-23T12:00:00-05:00"]
    assert noon["precip_bucket"] == "high" and {"thunderstorm", "heavy_rain"} <= set(noon["alerts"])
    night = blocks["2026-11-24T00:00:00-05:00"]
    assert "high_wind" in night["alerts"]
    assert all(r["lane"] == "personal" and r["source"] == "weather" for r in res.records)


def test_weather_not_configured_has_no_default_location():
    res, http = wx(cfg={"hours": 24})
    assert res.coverage == {"source": "weather", "ok": False, "error": "not_configured", "n": 0}
    assert http.calls == []


def test_weather_http_error():
    res, _ = wx(routes={OM: (500, {"reason": "x"})})
    assert res.coverage["ok"] is False and res.coverage["error"] == "http_500"


def test_weather_malformed_payload():
    res, _ = wx(routes={OM: (200, {"hourly": {"time": [1, 2]}})})
    assert res.coverage["ok"] is False


# ---------- bills ----------

def bl(path=FIX / "bills_register.md", horizon_days=7):
    return bills.collect({"path": str(path), "horizon_days": horizon_days}, NOW)


def test_bills_eligibility_and_needs_confirmation():
    res = bl()
    r = {x["payee"]: x for x in res.records}
    assert r["Example Power Co"]["eligible"] is True and r["Example Power Co"]["amount"] == 112.40
    assert r["Example Gym"]["eligible"] is False and r["Example Gym"]["needs_confirmation"] is True
    assert "Old Streaming" not in r                       # closed: never eligible, not exposed
    assert "Example Insurance" not in r                   # active but outside the horizon
    assert all(x["lane"] == "personal" and x["source"] == "bills" for x in res.records)
    assert res.coverage == {"source": "bills", "ok": True, "error": None, "n": 3}


def test_bills_autopay_row_and_account_numbers_redacted():
    r = {x["ref"]: x for x in bl().records}
    phone = next(x for x in r.values() if x["category"] == "phone")
    assert phone["eligible"] is True and phone["autopay"] is True and phone["status"] == "autopay"
    assert "12345678" not in json.dumps(list(r.values()))


def test_bills_missing_or_wrong_schema(tmp_path):
    assert bills.collect({}, NOW).coverage["error"] == "not_configured"
    assert bl(tmp_path / "nope.md").coverage["error"] == "missing"
    bad = tmp_path / "b.md"
    bad.write_text("| payee | amount |\n|---|---|\n| x | 1 |\n")
    assert bl(bad).coverage == {"source": "bills", "ok": False, "error": "schema_mismatch", "n": 0}
