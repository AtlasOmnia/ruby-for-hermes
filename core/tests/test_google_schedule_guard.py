"""Synthetic workspace: no access to calendars, accounts, or models."""
from datetime import datetime, timezone
import pytest
from ruby import backlog, google_brief, dream
from ruby.dayplan import driver

NOW = datetime(2026, 12, 15, 16, tzinfo=timezone.utc)


@pytest.mark.parametrize('value,paused', [('on',True),('broken',True),('off',False)])
def test_schedule_visibility(tmp_path, monkeypatch, value, paused):
    def config(data):
        if value == 'broken':
            raise google_brief.GoogleBriefError('config_invalid')
        return {'enabled':value == 'on','calendar':'example'}
    monkeypatch.setattr(google_brief,'load_config',config)
    dcfg = driver.parse_config({'mode':'shadow'})
    assert ('paused' in ' '.join(driver.status(None, dcfg, NOW, data=tmp_path))) == paused
    monkeypatch.setattr(driver,'_boost_active',lambda *a:False)
    monkeypatch.setattr(driver,'collect',lambda *a:None)
    seen=[]
    from ruby import snapshot
    def inspect(*a,**kw):
        seen.append(True)
        raise RuntimeError
    monkeypatch.setattr(snapshot,'build',inspect)
    driver.step(None,{},dcfg=dcfg,rcfg={},ccfg={},jcfg={},router=None,now=NOW,data=tmp_path)
    assert bool(seen) != paused
    monkeypatch.setattr(driver,'_message_event',lambda *a:{'outcome':next(iter(driver.LIVE_PING_DONE)), 'ping_kind':driver.PLAN_OFFER})
    monkeypatch.setattr(driver,'_data_of',lambda c:tmp_path)
    monkeypatch.setattr(driver,'_go',lambda *a:{'reason':'ordinary'})
    reply=driver.on_reply(None,chat_id=1,message_id=2,text='go',now=NOW)
    assert reply['reason'] == ('private_calendar' if paused else 'ordinary')
    if paused:
        assert driver._apply_plan(None,{},NOW)==0
        assert backlog.maybe_reset(None,data=tmp_path,cfg={},dcfg={},snap={},now=NOW,transport=None,label='x')['reason']=='private_calendar'
        assert dream.default_calendar_fn(tmp_path)(NOW,1) is None
