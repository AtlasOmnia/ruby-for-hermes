"""Independent end-to-end and boundary regressions, synthetic data only."""
from contextlib import closing
import json
import pytest
import execution as ex
from test_execution import finance, T0


def test_expired_claim(tmp_path):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        assert ex.propose(c, finance(), T0)['ok']
        assert ex.sync_goal(c,'o_1','g_fin',2,'active',T0)['ok']
        assert ex.start(c,'w_fin','o_1',1,True,T0)['ok']
        times=iter([T0, T0+60])
        assert ex.run_step(c,'late',lambda: next(times),lease=60)['outcome']=='dropped'
        assert ex.view(c,'w_fin')['plan']['worksheet'] is None
        assert ex.run_step(c,'retry',lambda:T0+61)['outcome']=='done'


def test_bad_controls(tmp_path):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        assert ex.propose(c, finance(), T0)['ok']
        assert ex.sync_goal(c,'o_1','g_fin',2,'active',T0)['ok']
        assert not ex.start(c,'w_fin','o_1',True,True,T0)['ok']
        assert ex.hold(c,True,T0)['ok']
        assert not ex.hold(c,'false',T0)['ok']
        assert ex.run_step(c,'demo',lambda:T0)['outcome']=='held'


@pytest.mark.parametrize('name', ['finance','language'])
def test_journey(name,tmp_path):
    import demo
    result = demo.journey(tmp_path,name)
    assert result['stages']==['selected','proposed','active','waiting','active','prepared']
    assert result['charged']==2 and not result['goal_completed']
    assert result['projection']['kind']=='deliverable'
    assert result['brief']['basis']['worksheet_attempt']==result['worksheet']['attempt']
    assert result['brief']['order'] and result['brief']['excluded']
    assert result['limits_checked']


def test_discovery(tmp_path):
    import demo
    result=demo.discover(tmp_path)
    assert result['forwarded']==[] and result['after_withdrawal']==[]
    assert 'Old Mill Hall' in json.dumps(result['findings'])
    assert 'Quay Club' not in json.dumps(result['findings'])
