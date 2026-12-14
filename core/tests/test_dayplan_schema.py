"""S16a: day-plan item schema + strict validator (spec docs/design/s16-day-driver.md §4). Synthetic refs only."""
from __future__ import annotations

from datetime import date, time
from zoneinfo import ZoneInfo

from ruby.dayplan import schema

TZ = ZoneInfo("America/New_York")
DAY = date(2027, 3, 3)  # a Wednesday
SHOWN = {"todoist:1": {"lane": "personal"}, "todoist:2": {"lane": "business"}, "todoist:3": {"lane": "work"},
         "todoist:4": {"lane": "personal", "local_only": True}}


def _item(**kw):
    base = {"ref": "todoist:1", "why": "due today", "est_minutes": 30, "earliest": None, "latest": None,
            "energy": "any", "must_today": False}
    base.update(kw)
    return base


def _v(raw, shown=SHOWN):
    return schema.validate_plan(raw, shown_refs=shown, day=DAY, tz=TZ)


def test_valid_item_parses_to_plan_item():
    res = _v([_item(earliest="09:30", latest="12:00", energy="high", must_today=True)])
    assert res.ok and not res.rejects
    (it,) = res.items
    assert it.ref == "todoist:1" and it.est_minutes == 30 and it.energy == "high" and it.must_today is True
    assert it.earliest.tzinfo is not None and it.earliest.time() == time(9, 30) and it.earliest.date() == DAY
    assert it.latest.time() == time(12, 0)
    assert it.index == 0 and it.pointer_only is False


def test_ref_must_be_a_shown_ref():
    res = _v([_item(ref="todoist:999")])
    assert res.items == () and res.rejects == ((0, "ref_not_shown"),)


def test_shown_refs_may_be_a_plain_set():
    res = schema.validate_plan([_item()], shown_refs={"todoist:1"}, day=DAY, tz=TZ)
    assert res.ok and res.items[0].pointer_only is False


def test_work_and_local_only_refs_are_pointer_only():
    res = _v([_item(ref="todoist:3"), _item(ref="todoist:4"), _item(ref="todoist:2")])
    assert [i.pointer_only for i in res.items] == [True, True, False]
    assert [i.title_policy for i in res.items] == ["pointer_only", "pointer_only", "task_title"]


def test_exact_key_set_required():
    extra = _item()
    extra["title"] = "free text"
    missing = _item()
    del missing["why"]
    res = _v([extra, missing])
    assert res.rejects == ((0, "bad_keys"), (1, "bad_keys"))


def test_field_types_are_strict():
    cases = [
        (_item(est_minutes="30"), "bad_est_minutes"),
        (_item(est_minutes=True), "bad_est_minutes"),
        (_item(est_minutes=2), "bad_est_minutes"),
        (_item(est_minutes=1000), "bad_est_minutes"),
        (_item(energy="medium"), "bad_energy"),
        (_item(must_today="yes"), "bad_must_today"),
        (_item(why=""), "bad_why"),
        (_item(why="x" * 500), "bad_why"),
        (_item(earliest="9am"), "bad_earliest"),
        (_item(latest="25:00"), "bad_latest"),
        (_item(earliest="12:00", latest="11:00"), "bad_window"),
        (_item(ref=7), "ref_not_shown"),
    ]
    for raw, code in cases:
        res = _v([raw])
        assert res.rejects == ((0, code),), (raw, res.rejects)


def test_duplicate_refs_rejected_after_first():
    res = _v([_item(), _item(why="again")])
    assert len(res.items) == 1 and res.rejects == ((1, "duplicate_ref"),)


def test_structural_errors_fail_whole_plan():
    assert _v({"ref": "x"}).ok is False and _v({"ref": "x"}).error == "not_a_list"
    too_many = [_item(ref=f"t{i}") for i in range(schema.MAX_ITEMS + 1)]
    res = _v(too_many, shown={f"t{i}" for i in range(20)})
    assert res.ok is False and res.error == "too_many_items" and res.items == ()
    assert _v(["not a dict"]).rejects == ((0, "not_an_object"),)


def test_naive_tz_refused():
    import pytest
    with pytest.raises(ValueError):
        schema.validate_plan([_item()], shown_refs=SHOWN, day=DAY, tz=None)
