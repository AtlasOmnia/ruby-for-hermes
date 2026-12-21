"""Combined public entry point, fictional snapshots only."""
import sqlite3
from contextlib import closing
import pytest
from ruby.preview_opportunities import Permit, Practice, Refused

NOW = 1798804800

@pytest.fixture
def feed():
    return dict(observed=NOW, busy=[], zone="UTC", discovery={'travel': 1800, 'artists': {'band1': 'Silver Tide', 'band2': 'Blue Hill'}, 'interests': [{'scope': 'favorites', 'artist': None, 'region': 'bay', 'state': 'granted', 'since': 1798804700, 'expires': 1798891200}], 'favorites': [{'artist': 'band1', 'state': 'stated', 'since': 1798804700, 'expires': 1798891200}], 'sources': {'src1': {'role': 'organizer', 'owner': 'company1', 'region': 'bay'}, 'src2': {'role': 'seller', 'owner': 'company2', 'region': 'bay'}}, 'records': [{'occurrence': 'gig1', 'artist': 'band1', 'region': 'bay', 'zone': 'UTC', 'revision': 2, 'seen': 1798804800, 'status': 'scheduled', 'registration': 1798808400, 'opens': 1798898400, 'closes': 1798988400, 'start': 1799175600, 'end': 1799182800, 'source': 'src1'}, {'occurrence': 'gig1', 'artist': 'band1', 'region': 'bay', 'zone': 'UTC', 'revision': 2, 'seen': 1798804800, 'status': 'scheduled', 'registration': 1798808400, 'opens': 1798898400, 'closes': 1798988400, 'start': 1799175600, 'end': 1799182800, 'source': 'src2'}], 'previous': []}, planning=dict(tasks=[dict(id="task1",label="fold_towels",status="open",priority=1,due=None)],locations=[[NOW,NOW+36000,"home"]]), review=dict(private_review=True,review_at=NOW,quiet=[1320,420],budget=3,reserved=0), feedback=[])

@pytest.fixture
def host(feed):
    with closing(sqlite3.connect(":memory:")) as db:
        yield Practice(db,lambda: Permit("demo",1,True,True,True),lambda:feed,lambda:NOW)


def test_review_priority_and_duplicate(host,feed):
    out=host.review()
    assert out["items"][0]["kind"]=="concert"
    assert not host.review()["items"]
    assert 'Silver Tide' not in ''.join(host.db.iterdump())
    assert not Practice(host.db,lambda:Permit("demo",2,True,True,True),host.snapshot,host.clock).review()["items"]


def test_fit_requires_home(host,feed):
    feed['discovery']=None
    feed['planning']['locations']=[]
    assert not host.review()['items']
    feed['planning']['locations']=[[NOW,NOW+36000,'home']]
    text=host.review()['items'][0]['text']
    assert 'towels' in text and 'quick win' in text


def test_supply_answer(host,feed):
    feed['discovery']=None
    task=feed['planning']['tasks'][0];task['label']='repot_basil'
    q=host.review()['items'][0];assert 'soil' in q['text']
    feed['feedback']=[dict(id=q['id'],action='missing')]
    follow=host.review()['reply'];assert 'Amazon' in follow and 'Walmart' in follow
    with pytest.raises(Refused):host.review()


@pytest.mark.parametrize('change',[dict(observed=NOW-901),dict(observed=NOW+1),dict(busy=None),dict(private=True)])
def test_invalid_snapshot(host,feed,change):
    feed.update(change)
    with pytest.raises(Refused):host.review()


def test_no_handoff_on_quiet_or_capacity(host,feed):
    feed['review']['quiet']=[1,1439]
    assert not host.review()['items']
    feed['review'].update(quiet=[1320,420],reserved=3)
    assert not host.review()['items']
