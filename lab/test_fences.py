from contextlib import closing
import pytest
import execution as ex
from test_execution import finance,T0
from test_curiosity import book, example, ON, NOW, DAY9, st


@pytest.mark.parametrize('action', ['stop','hold','pause'])
def test_toggle_during_work(tmp_path,action):
    with closing(ex.open_db(tmp_path/'jobs.sqlite')) as conn:
        assert ex.propose(conn,finance(),T0)['ok']
        assert ex.sync_goal(conn,'o_1','g_fin',2,'active',T0)['ok']
        who=('w_fin','o_1')
        assert ex.start(conn,*who,1,True,T0)['ok']
        def toggle(name,info):
            if name!='computed': return
            if action=='stop':
                ex.stop(conn,T0); ex.clear_stop(conn,T0)
                assert ex.start(conn,*who,1,True,T0)['ok']
            elif action=='hold':
                ex.hold(conn,True,T0); ex.hold(conn,False,T0)
            else:
                ex.pause(conn,*who,T0); ex.resume(conn,*who,1,T0)
        assert ex.run_step(conn,'early',lambda:T0,hook=toggle)['outcome']=='dropped'
        assert ex.run_step(conn,'fresh',lambda:T0)['outcome']=='done'


@pytest.mark.parametrize('action', ['expire','cancel','withdraw','cap','future'])
def test_no_stale_evidence(tmp_path,action):
    turns,h,f=example()
    with closing(book(tmp_path)) as nb:
        q=nb.notice(turns,h,f,ON,NOW)['proposals'][0]['question']
        assert nb.investigate(q,f,ON,NOW)['status']=='answered'
        if action=='expire':
            assert not nb.investigate(q,f,ON,DAY9).get('note',{}).get('findings')
        if action=='cancel':
            f['statements'].append(st('cancel','l1','s1','status','cancelled'))
            assert nb.investigate(q,f,ON,NOW)['status']!='answered'
            assert not nb.activity(q,NOW)
        if action=='withdraw':
            nb.notice([dict(turns[0],withdrawn=True)],h,f,dict(ON,paused=True),NOW)
            assert not nb.view(NOW)
        if action=='cap':
            for i in range(1,9):
                f['statements'][0].update(revision=i+1,observed=f'2027-02-02T00:00:0{i}Z')
                nb.investigate(q,f,ON,NOW)
            assert nb.status(q)['attempts']<=6
        if action=='future':
            f['statements'][0]['observed']=DAY9
            assert nb.investigate(q,f,ON,NOW)['status']=='blocked'
