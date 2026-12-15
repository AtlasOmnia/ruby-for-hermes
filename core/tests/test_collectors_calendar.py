"""Calendar collector (Almanac ``find``): lanes from config, all-day markers, per-lane fields, failure paths."""
from __future__ import annotations

from collector_helpers import NOW, FakeAlmanac, load
from ruby.collectors import calendar
from ruby.collectors.almanac import AlmanacError

CFG = {"lanes": {"Work Example": "work", "Home Example": "personal", "Biz Example": "business",
                 "Mirror Example": "ignore"}, "unmapped_lane": "work"}


def run(cfg=CFG, answers=None):
    alm = FakeAlmanac(answers if answers is not None else {"find": load("almanac_find.json")})
    return calendar.collect(cfg, NOW, almanac=alm), alm


def by_ref_title(res):
    return {r["event_id"]: r for r in res.records}


def test_find_window_is_today_start_through_next_24h():
    res, alm = run()
    req = alm.calls[0]
    assert req["op"] == "find"
    assert req["start"] == "2026-11-23T00:00:00-05:00" and req["end"] == "2026-11-24T09:00:00-05:00"
    assert res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 5}


def test_lane_mapping_from_config_and_ignore_and_unmapped_default():
    res, _ = run()
    ev = by_ref_title(res)
    assert ev["EVT-A1"]["lane"] == "work" and ev["EVT-P1"]["lane"] == "personal" and ev["EVT-B1"]["lane"] == "business"
    assert "EVT-T1" not in ev                       # mapped to ignore
    assert ev["EVT-U1"]["lane"] == "work"            # unmapped -> configured strict default
    res2, _ = run(cfg={**CFG, "unmapped_lane": "personal"})
    assert by_ref_title(res2)["EVT-U1"]["lane"] == "personal"


def test_all_day_is_marker_not_busy():
    ev = by_ref_title(run()[0])
    assert ev["EVT-P2"]["all_day"] is True and ev["EVT-P2"]["busy"] is False
    assert ev["EVT-P1"]["busy"] is True


def test_record_shape_and_work_field_policy():
    ev = by_ref_title(run()[0])
    for r in ev.values():
        assert r["source"] == "calendar" and r["ref"].startswith("cal:") and r["fetched_at"] == "2026-11-23T14:00:00+00:00"
    work = ev["EVT-A1"]
    assert set(work) <= {"lane", "source", "ref", "fetched_at", "event_id", "occurrence", "title", "start", "end",
                        "all_day", "busy", "location", "virtual"}
    assert "calendar" not in work and "account" not in work
    personal = ev["EVT-P1"]
    assert personal["calendar"] == "Home Example" and personal["location"] == "Cafe Placeholder"


def test_virtual_location_flagged():
    ev = by_ref_title(run()[0])
    assert ev["EVT-B1"]["virtual"] is True and ev["EVT-P1"].get("virtual") is False


def test_refs_stable_and_unique():
    a = [r["ref"] for r in run()[0].records]
    b = [r["ref"] for r in run()[0].records]
    assert a == b and len(set(a)) == len(a)


def test_failure_is_coverage_not_exception():
    res, _ = run(answers={"find": AlmanacError("no_access", "no calendar access")})
    assert res.records == [] and res.coverage == {"source": "calendar", "ok": False, "error": "no_access", "n": 0}


def test_truncated_result_is_partial():
    doc = load("almanac_find.json")
    doc["truncated"] = True
    res, _ = run(answers={"find": doc})
    assert res.coverage["ok"] is False and res.coverage["error"] == "truncated"


def test_unexpected_exception_is_contained():
    def boom(req):
        raise RuntimeError("kaboom with private detail")
    res, _ = run(answers={"find": boom})
    assert res.coverage["ok"] is False and res.coverage["error"] == "RuntimeError"


def test_bounded_title_length():
    doc = load("almanac_find.json")
    doc["events"][1]["title"] = "x" * 5000
    ev = by_ref_title(run(answers={"find": doc})[0])
    assert len(ev["EVT-P1"]["title"]) <= 200


def test_window_end_is_real_hours_across_dst():
    from conftest import et
    start, end = calendar.window(et(2026, 10, 31, 12, 0), 24)   # fall-back night inside the window
    assert start == "2026-10-31T00:00:00-04:00" and end == "2026-11-01T11:00:00-05:00"


def test_almanac_runner_refuses_write_ops_and_missing_app(monkeypatch):
    import pytest
    from ruby.collectors import almanac
    run = almanac.make_runner()
    for op in ("create", "update", "delete", "create_reminder", "attach"):
        with pytest.raises(AlmanacError) as exc:
            run({"op": op}, timeout=1)
        assert exc.value.code == "refused"
    monkeypatch.setattr(almanac.sys, "platform", "darwin")
    monkeypatch.setattr(almanac, "app_path", lambda override=None: None)
    with pytest.raises(AlmanacError) as exc:
        run({"op": "find"}, timeout=1)
    assert exc.value.code == "not_installed"


def test_almanac_unsupported_platform_on_non_darwin(monkeypatch):
    from ruby.collectors import almanac
    monkeypatch.setattr(almanac.sys, "platform", "linux")
    res = calendar.collect(CFG, NOW, almanac=almanac.make_runner())
    assert res.records == []
    assert res.coverage == {"source": "calendar", "ok": False, "error": "unsupported_platform", "n": 0}
