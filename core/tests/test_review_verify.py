"""Independent fictional component checks at the Practice.review boundary."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import pytest
from ruby.preview_opportunities import Practice, Permit, Refused


def at(h, m=0, day=4):
    return int(datetime(2027, 1, day, h, m, tzinfo=timezone.utc).timestamp())


def job(key="a", label="fold_towels", **changes):
    return dict(dict(id=key, label=label, status="open", priority=2, due=None), **changes)


@pytest.fixture
def review():
    with closing(sqlite3.connect(":memory:")) as db:
        def call(*tasks, now=at(8), busy=None, home=None, feedback=None):
            locations = [[a,b,"home"] for a,b in ([(at(8),at(21))] if home is None else home)]
            snap = dict(observed=now, zone="UTC", discovery=None, busy=busy or [],
                        planning=dict(tasks=list(tasks),locations=locations), feedback=feedback or [],
                        review=dict(private_review=True,review_at=now,quiet=[1320,420],budget=3,reserved=0))
            return Practice(db,lambda:Permit("fiction",1,True,True,True),lambda:snap,lambda:now).review()["items"]
        yield call


@pytest.mark.parametrize("label", ["fold_towels", "sort_batteries", "dryer_vent"])
def test_defaults_require_home(review,label):
    t=job(label=label)
    assert not review(t,home=[])
    assert "location_window" in review(t)[0]["evidence"]


def test_upper_and_busy_slack(review):
    t=job(minutes=[5,35],due=at(10))
    assert not review(t,busy=[[at(8),at(9,6)]])
    text=review(t,busy=[[at(8),at(9,5)]])[0]["text"]
    assert "09:15" in text and "5–35" in text


@pytest.mark.parametrize("effort,when",[("light","16:00"),("heavy","Tuesday")])
def test_pressure(review,effort,when):
    item=review(job(effort=effort),home=[(at(8),at(21,day=5))],busy=[[at(10),at(14)]])[0]
    assert when in item["text"] and "quick_win" not in item["evidence"]


def test_eta_and_reconfirmation(review):
    t=job(label="repot_basil",supplies="expected",available_at=at(11,1))
    assert not review(t,home=[(at(9),at(11,30))])
    text=review(t)[0]["text"]
    assert "If" in text and "11:05" in text


def test_elapsed_eta_not_ready(review):
    assert not review(job(supplies="expected",available_at=at(8)))


@pytest.mark.parametrize("supply,phrase",[("unknown","soil"),("missing","Walmart")])
def test_question_not_slot(review,supply,phrase):
    text=review(job(label="repot_basil",supplies=supply),home=[])[0]["text"]
    assert phrase in text and "UTC" not in text and "?" in text


def test_last_chance_before_cooldown(review):
    early=job(priority=1,due=at(9,30))
    later=job("b","dryer_vent",priority=3,due=at(18))
    selected=review(early,later)[0]
    assert selected["decision_by"]==at(9,30), selected["text"]


def test_dismissed_task_cannot_take_only_slot(review):
    old=job(priority=3)
    slot=[(at(11),at(11,15))]
    first=review(old,home=slot)[0]
    assert not review(old,home=slot,feedback=[dict(id=first["id"],action="dismiss")])
    items=review(old,job("b","sort_batteries"),home=slot,now=at(9))
    assert items and "batteries" in items[0]["text"]


@pytest.mark.parametrize("action",["snooze","follow_up"])
def test_request_at_first_permitted_return(review,action):
    t=job()
    slot=[(at(13),at(17))]
    shown=review(t,home=slot)[0]
    assert not review(t,home=slot,feedback=[dict(id=shown["id"],action=action,at=at(9))])
    assert review(t,home=slot,now=at(9))[0]["id"]==shown["id"]


@pytest.mark.parametrize("quick,slow",[("one","two"),("two","one")])
def test_equal_priority_open_day_not_id_lottery(review,quick,slow):
    item=review(job(quick),job(slow,"dryer_vent",effort="heavy",minutes=[45,75]))[0]
    assert "quick_win" in item["evidence"] and "09:00" in item["text"],item["text"]
