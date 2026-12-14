"""Travel collector: Almanac ``travel`` first, OSRM marked estimate as fallback, else null + reason; bounded time."""
from __future__ import annotations

from collector_helpers import NOW, FakeAlmanac, load
from ruby.collectors import calendar, travel
from ruby.collectors.almanac import AlmanacError
from test_collectors_calendar import CFG as CAL_CFG

HOME = {"lat": 10.123456, "lon": 20.987654}


def events():
    return calendar.collect(CAL_CFG, NOW, almanac=FakeAlmanac({"find": load("almanac_find.json")})).records


class Geo:
    def __init__(self, coords=(11.5, 21.5), delay=0.0, clock=None):
        self.calls, self.coords, self.delay, self.clock = [], coords, delay, clock

    def __call__(self, query, timeout):
        self.calls.append(query)
        if self.clock is not None:
            self.clock.t += self.delay
        return self.coords


class Route:
    def __init__(self, seconds=1234.0):
        self.calls, self.seconds = [], seconds

    def __call__(self, origin, dest, mode, timeout):
        self.calls.append((origin, dest, mode))
        return self.seconds


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def cfg(**osrm):
    base = {"enabled": True, "lanes": ["personal", "business"], "home_coords": None, "coord_decimals": 2,
            "mode": "driving"}
    base.update(osrm)
    return {"budget_s": 20, "max_events": 8, "osrm": base}


def run(c, answers, geo=None, route=None, clock=None):
    alm = FakeAlmanac(answers)
    geo, route = geo or Geo(), route or Route()
    res = travel.collect(c, NOW, events(), almanac=alm, geocode=geo, route=route, clock=clock or Clock())
    return res, alm, geo, route


def by_event(res):
    return {r["event_id"]: r for r in res.records}


def test_almanac_window_request_and_success_record():
    res, alm, geo, route = run(cfg(), {"travel": load("almanac_travel_window.json")})
    req = alm.calls[0]
    assert req["op"] == "travel" and req["start"] == "2026-11-23T09:00:00-05:00"
    assert req["end"] == "2026-11-24T09:00:00-05:00"
    a1 = by_event(res)["EVT-A1"]
    assert (a1["source"], a1["minutes"], a1["depart_by"], a1["provider"]) == (
        "almanac_travel", 27, "2026-11-23T09:33:00-05:00", "apple_maps")
    assert a1["lane"] == "work" and a1["ref"].startswith("travel:") and "origin_label" not in a1


def test_only_located_in_person_future_events_considered():
    res, *_ = run(cfg(), {"travel": load("almanac_travel_window.json")})
    assert set(by_event(res)) == {"EVT-A1", "EVT-P1"}   # B1 virtual, U1 no location, all-day skipped


def test_eta_error_falls_back_to_osrm_estimate_with_home_coords_rounded():
    res, _, geo, route = run(cfg(home_coords=HOME), {"travel": load("almanac_travel_window.json")})
    p1 = by_event(res)["EVT-P1"]
    assert p1["source"] == "osrm_estimate" and p1["minutes"] == 21 and p1["provider"] == "osrm_estimate"
    assert p1["depart_by"] == "2026-11-23T12:09:00-05:00" and p1["origin_kind"] == "home"
    assert geo.calls == ["Cafe Placeholder"]          # only the event location is geocoded
    assert route.calls == [((10.12, 20.99), (11.5, 21.5), "driving")]


def test_unknown_op_falls_back_lane_gated_and_never_geocodes_work():
    res, _, geo, route = run(cfg(home_coords=HOME), {})   # installed app answers Unknown op "travel"
    ev = by_event(res)
    assert ev["EVT-A1"]["minutes"] is None and ev["EVT-A1"]["reason"] == "osrm_lane_disallowed"
    assert ev["EVT-P1"]["source"] == "osrm_estimate"
    assert "100 Example Way, Sampletown" not in geo.calls
    assert res.coverage["source"] == "travel" and res.coverage["error"] == "almanac_unsupported"


def test_previous_event_origin_used_when_lane_allowed():
    # Make the earlier event personal: P1's origin becomes the previous in-person event, not home.
    c = dict(CAL_CFG, lanes={**CAL_CFG["lanes"], "Work Example": "personal"})
    evs = calendar.collect(c, NOW, almanac=FakeAlmanac({"find": load("almanac_find.json")})).records
    geo, route = Geo(), Route()
    res = travel.collect(cfg(home_coords=HOME), NOW, evs, almanac=FakeAlmanac({}), geocode=geo, route=route,
                         clock=Clock())
    p1 = by_event(res)["EVT-P1"]
    assert p1["origin_kind"] == "previous_event"
    assert geo.calls.count("100 Example Way, Sampletown") >= 1 and (10.12, 20.99) not in [o for o, _, _ in route.calls[1:]]


def test_no_home_coords_and_no_previous_gives_null_reason():
    res, _, geo, route = run(cfg(), {})
    p1 = by_event(res)["EVT-P1"]
    assert p1["minutes"] is None and p1["reason"] == "no_origin" and p1["source"] == "travel"


def test_osrm_disabled_gives_null_with_almanac_reason():
    res, _, geo, route = run(cfg(enabled=False), {})
    assert {r["reason"] for r in res.records} == {"almanac_unsupported"}
    assert geo.calls == [] and route.calls == []


def test_almanac_non_error_reasons_pass_through():
    doc = load("almanac_travel_window.json")
    doc["items"][1] = {"event": doc["items"][1]["event"], "travel": None, "reason": "travel_mode_none"}
    res, _, geo, _ = run(cfg(home_coords=HOME), {"travel": doc})
    assert by_event(res)["EVT-P1"]["reason"] == "travel_mode_none" and geo.calls == []


def test_bounded_total_time_budget():
    clock = Clock()
    geo = Geo(delay=30.0, clock=clock)
    res, *_ = run(cfg(home_coords=HOME), {}, geo=geo, clock=clock)
    assert by_event(res)["EVT-P1"]["reason"] in {"budget_exhausted"}
    assert by_event(res)["EVT-P1"]["minutes"] is None


def test_geocode_failure_is_reason_not_exception():
    def bad(query, timeout):
        raise OSError("network down")
    res, *_ = run(cfg(home_coords=HOME), {}, geo=bad)
    assert by_event(res)["EVT-P1"]["reason"] == "osrm_error"


def test_max_events_bound():
    c = cfg()
    c["max_events"] = 1
    res, *_ = run(c, {"travel": load("almanac_travel_window.json")})
    assert len(res.records) == 1


def test_almanac_other_error_coverage():
    res, *_ = run(cfg(enabled=False), {"travel": AlmanacError("timeout", "slow")})
    assert res.coverage["error"] == "almanac_timeout"
    assert {r["reason"] for r in res.records} == {"almanac_timeout"}
