from contextlib import closing
import pytest
import execution as ex
import strategy, demo
from test_execution import finance,T0
from test_curiosity import book, example, ON, NOW, DAY1, DAY4, DAY9, st, turn, hint, hints, facts, ent, lst


def test_dormancy_not_reset_by_hint(tmp_path):
    turns,h,_=example()
    f=facts([ent('e_mv','Mara Vell',genre='folk')],[lst('l9','e_mv','s9','Old tour')],
            [st('z1','l9','s9','date','2026-05-01',role='event')])
    with closing(book(tmp_path)) as nb:
        q=nb.notice(turns,h,f,ON,NOW)['proposals'][0]['question']
        for when in (NOW,DAY1,DAY4):
            assert nb.investigate(q,f,ON,when)['status']=='no_match'
        for c in ({},{'style':'folk'}):
            p=nb.notice([turn('t6','Still love Mara Vell and folk music.')],
                        hints(hint('t6','Mara Vell',constraints=c)),f,ON,DAY9)['proposals'][0]
            assert p['question']==q and nb.investigate(q,f,ON,DAY9)['status']=='dormant'
        assert nb.status(q)['attempts']==3


@pytest.mark.parametrize('role',['footer','published','deadline'])
def test_date_roles_do_not_supersede_each_other(tmp_path,role):
    turns,h,f=example()
    f['statements']=[st('j1','l1','s1','date','2024-09-01',role='event',observed='2024-08-01T00:00:00Z'),
                     st('j2','l1','s1','date','2027-01-31',role=role),st('j3','l1','s1','venue','Old Mill Hall')]
    with closing(book(tmp_path)) as nb:
        q=nb.notice(turns,h,f,ON,NOW)['proposals'][0]['question']
        assert nb.investigate(q,f,ON,NOW)['status']=='no_match'
        assert nb.activity(q,NOW) is None


def test_no_current_goal_no_start(tmp_path):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        assert ex.propose(c,finance(),T0)['ok']
        assert not ex.start(c,'w_fin','o_1',1,True,T0)['ok']
        assert ex.view(c,'w_fin')['plan']['charged']==0


@pytest.mark.parametrize('phase',['before','during','after'])
def test_owner_revision_change(tmp_path,phase):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        b=finance()
        def sync(rev): return ex.sync_goal(c,'o_1','g_fin',rev,'active',T0)
        assert sync(2)['ok'] and ex.propose(c,b,T0)['ok']
        if phase=='before': assert sync(3)['ok']
        assert ex.start(c,'w_fin','o_1',1,True,T0)['ok']==(phase!='before')
        def bump(stage,info):
            if stage=='computed' and phase=='during': assert sync(3)['ok']
        result=ex.run_step(c,'w',lambda:T0,hook=bump)
        if phase=='before': assert result['outcome']=='idle' and ex.view(c,'w_fin')['plan']['charged']==0
        if phase=='during': assert result['outcome']=='dropped'
        if phase=='after':
            assert ex.answer(c,'w_fin','o_1',1,'weekly_hours',3,T0)['ok']
            assert ex.run_step(c,'w',lambda:T0)['outcome']=='done'
            assert ex.brief(c,'w_fin',1)['ok'] and sync(3)['ok']
        assert not sync(2)['ok']
        assert not ex.brief(c,'w_fin',1)['ok']
        assert ex.view(c,'w_fin')['plan']['brief'] is None


def test_spelled_claim():
    w=demo.fixture('finance')
    w['proposal']['alternatives'][0]['tradeoff']='Earns twice as much within ten weeks, guaranteed.'
    with pytest.raises(strategy.StrategyError): strategy.draft(w['goal'],w['proposal'])

def test_delete_after_completion(tmp_path):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        def sync(rev,status): return ex.sync_goal(c,'o_1','g_fin',rev,status,T0)
        assert sync(2,'active')['ok'] and ex.propose(c,finance(),T0)['ok']
        assert sync(3,'completed')['ok'] and sync(4,'deleted')['ok']
        assert not ex.view(c,'w_fin')['ok']
        assert not ex.propose(c,finance(plan_id='new'),T0)['ok']

@pytest.mark.parametrize('reason',ex.ENDS)
def test_owner_decision_survives_goal_change(tmp_path,reason):
    with closing(ex.open_db(tmp_path/'test.sqlite')) as c:
        def sync(rev,status): return ex.sync_goal(c,'o_1','g_fin',rev,status,T0)
        assert sync(2,'active')['ok'] and ex.propose(c,finance(),T0)['ok']
        assert not sync(2,'suspended')['ok']
        assert ex.end(c,'w_fin','o_1',reason,T0)['ok'] and sync(3,'completed')['ok']
        p=ex.view(c,'w_fin')['plan']
        assert p['state']==reason and p['goal_completed']==(reason=='met_by_owner')
        assert sync(4,'deleted')['ok'] and not ex.view(c,'w_fin')['ok']


def test_missing_input_can_be_grounded(tmp_path):
    f=facts([ent('e_rf','Riverfest',kind='event')],[lst('l1','e_rf','s1','Riverfest',region='Leeds')],
            [st('r1','l1','s1','date','2027-03-14',role='event')])
    with closing(book(tmp_path)) as nb:
        q=nb.notice([turn('t1','I want to go to Riverfest this year.')],
                    hints(hint('t1','Riverfest',needs=('region',))),f,ON,NOW)['proposals'][0]['question']
        def clarify(author,**cons):
            return nb.notice([turn('t2','For Riverfest I mean the one in Leeds.',authorship=author)],
                             hints(hint('t2','Riverfest',constraints=cons)),f,ON,DAY1)['proposals']
        assert not clarify('forwarded',region='Leeds')
        assert not clarify('first_party',region='York')
        assert not clarify('first_party',region='Leeds',extra='Leeds')
        assert nb.investigate(q,f,ON,DAY1)['status']=='needs_input'
        [p]=clarify('first_party',region='Leeds')
        assert p['question']==q and p['state']=='open' and not p['missing']
        assert nb.investigate(q,f,ON,DAY1)['status']=='answered'
        assert nb.status(q)['attempts']==1
