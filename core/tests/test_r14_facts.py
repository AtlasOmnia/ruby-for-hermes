"""Private discovery component contracts; invented structured inputs only."""
from copy import deepcopy
import re

import pytest

from ruby.preview_discovery import propose

NOW = 1798804800
SHOW, END = 1799175600, 1799182800


def snapshot():
    event = dict(occurrence="gig1", artist="band1", region="bay", zone="UTC",
                 revision=2, seen=NOW, status="scheduled", registration=1798808400,
                 opens=1798898400, closes=1798988400, start=SHOW, end=END)
    return dict(busy=[], travel=1800, artists={"band1": "Silver Tide", "band2": "Blue Hill"},
                interests=[dict(scope="favorites", artist=None, region="bay", state="granted",
                                since=NOW-100, expires=NOW+86400)],
                favorites=[dict(artist="band1", state="stated", since=NOW-100, expires=NOW+86400)],
                sources={"src1": dict(role="organizer", owner="company1", region="bay"),
                         "src2": dict(role="seller", owner="company2", region="bay")},
                records=[dict(event, source=s) for s in ("src1", "src2")], previous=[])


def ask(d, now=NOW, zone="UTC"):
    return propose(d, now=now, zone=zone)


def change(d, **fields):
    for row in d["records"]:
        row.update(fields)


def test_notice():
    d = snapshot()
    before = deepcopy(d)
    item, = ask(d)
    assert d == before
    assert set(item) == {"id", "kind", "text", "priority", "decision_by", "until", "evidence"}
    assert item["kind"] == "concert" and re.fullmatch("[0-9a-f]{64}", item["id"])
    assert item["decision_by"] == item["until"] == 1798808400
    assert 1 <= item["priority"] <= 3
    assert 1 <= len(item["evidence"]) <= 6
    assert all(re.fullmatch("[a-z_]+", x) for x in item["evidence"])
    text = item["text"]
    assert len(text) <= 400 and text.splitlines() == [text]
    for part in ("Silver Tide", "concert", "organizer", "seller", "calendar", "travel",
                 "Registration closes Jan 1, 2027 13:00", "Jan 2, 2027 14:00",
                 "Jan 3, 2027 15:00", "Jan 5, 2027 19:00", "21:00", "+0000"):
        assert part in text
    assert not any(s in text for s in ("src1", "gig1", "band1", "company1", "bay"))


def test_swap_and_removal():
    d = snapshot()
    d["records"] += [dict(r, occurrence="gig2", artist="band2") for r in d["records"]]
    first, = ask(d)
    d["favorites"][0]["artist"] = "band2"
    second, = ask(d)
    assert "Blue Hill" in second["text"] and first["id"] != second["id"]
    d["favorites"] = []
    assert not ask(d)
    d["interests"][0].update(scope="specific", artist="band1")
    assert ask(d)[0]["id"] == first["id"]
    d["interests"][0]["state"] = "revoked"
    assert not ask(d)


@pytest.mark.parametrize("key", ["busy", "interests", "previous", "sources", "records", "travel"])
def test_missing(key):
    d = snapshot()
    del d[key]
    assert ask(d) == []


@pytest.mark.parametrize("key,state", [("interests", "revoked"), ("interests", "mentioned"),
                                      ("favorites", "removed"), ("favorites", "mentioned")])
def test_no_inference(key, state):
    d = snapshot()
    d[key][0]["state"] = state
    assert not ask(d)


@pytest.mark.parametrize("key", ["interests", "favorites"])
def test_no_extension(key):
    d = snapshot()
    d[key][0]["expires"] = NOW+10
    assert ask(d)[0]["until"] == NOW+10
    change(d, seen=NOW+10)
    assert not ask(d, NOW+10)
    d[key][0].update(since=NOW+11, expires=NOW+50)
    assert not ask(d, NOW+10)
    d[key][0].update(since=NOW, expires=NOW+91*86400)
    with pytest.raises(ValueError):
        ask(d, NOW+10)


@pytest.mark.parametrize("field,value", [("source", "fake"), ("status", "cancelled"),
    ("occurrence", "gig9"), ("revision", 1), ("region", "away"), ("artist", "band2"),
    ("seen", NOW+1), ("seen", NOW-21600), ("zone", "America/New_York"),
    ("registration", None), ("opens", NOW+4000), ("closes", SHOW),
    ("start", SHOW+1), ("end", END+1)])
def test_no_partial_agreement(field, value):
    d = snapshot()
    d["records"][1][field] = value
    assert not ask(d)


def test_source_and_decoy():
    d = snapshot()
    d["records"].append(dict(d["records"][0], source="fake", status="cancelled"))
    assert ask(d)
    d["sources"]["src2"]["owner"] = "company1"
    assert not ask(d)
    d["sources"]["src2"].update(owner="company2", role="organizer")
    assert not ask(d)
    d["sources"]["src2"].update(role="seller", region="away")
    assert not ask(d)
    d["sources"]["src2"]["region"] = "bay"
    d["records"].append(dict(d["records"][0], status="cancelled"))
    assert not ask(d)


def test_rescan_and_rollback():
    d = snapshot()
    old, = ask(d)
    d["previous"] = deepcopy(d["records"])
    change(d, start=SHOW+3600, seen=NOW+1)
    assert not ask(d, NOW+1)
    change(d, revision=3)
    updated, = ask(d, NOW+1)
    assert old["id"] == updated["id"] and "20:00" in updated["text"]
    d["records"].reverse()
    assert ask(d, NOW+1) == [updated]
    change(d, revision=1)
    assert not ask(d, NOW+1)
    change(d, revision=3, seen=NOW-1)
    assert not ask(d, NOW+1)
    change(d, seen=NOW+1)
    d["previous"][0]["status"] = "cancelled"
    assert not ask(d, NOW+1)


@pytest.mark.parametrize("fields", [dict(status="cancelled"), dict(status="sold_out"),
    dict(artist="band2"), dict(region="away"), dict(registration=NOW), dict(end=SHOW),
    dict(opens=SHOW), dict(closes=END), dict(registration=SHOW), dict(zone="Europe/Paris")])
def test_suppressed_even_if_agreed(fields):
    d = snapshot()
    change(d, **fields)
    assert not ask(d)


def test_sale_and_freshness():
    d = snapshot()
    change(d, registration=None, opens=NOW-100, seen=NOW-100)
    item, = ask(d)
    assert item["decision_by"] == 1798988400 and item["until"] == NOW+21500
    assert "Registration" not in item["text"] and "Sale closes" in item["text"]
    change(d, closes=NOW)
    assert not ask(d)


def test_travel_and_half_open():
    d = snapshot()
    d["busy"] = [[SHOW-2000, SHOW-1800], [END+1800, END+1801]]
    assert ask(d)
    for interval in ([SHOW-1801, SHOW-1799], [SHOW, END], [END+1799, END+1800]):
        assert not ask(dict(d, busy=[interval]))


def test_zone_and_fold():
    d = snapshot()
    change(d, zone="America/New_York")
    assert "14:00 -0500" in ask(d, zone="America/New_York")[0]["text"]
    change(d, start=1825565400, end=1825565400+7200)
    assert not ask(d, zone="America/New_York")


@pytest.mark.parametrize("bad", [True, 1.0, None, [], "private-token", 10**100])
def test_types(bad):
    d = snapshot()
    with pytest.raises(ValueError):
        ask(d, bad)
    change(d, opens=bad)
    with pytest.raises(ValueError) as e:
        ask(d)
    assert "private-token" not in str(e.value)


def test_closed_schema():
    d = snapshot()
    for bad in (dict(d, task="private-token"), dict(d, busy=[[1, 1]]), dict(d, travel=False),
                dict(d, artists={"band1": "https://private-token"}), dict(d, interests=[{}])):
        with pytest.raises(ValueError) as e:
            ask(bad)
        assert "private-token" not in str(e.value)
    for zone in ("EST", "../private-token", "Area/Unknown", None):
        with pytest.raises(ValueError):
            ask(d, zone=zone)
    d["records"][0]["owner"] = "private-token"
    with pytest.raises(ValueError):
        ask(d)
