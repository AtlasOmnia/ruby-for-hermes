from datetime import datetime, timezone
from ruby import selective_judge as sj, router
from ruby.selective_replay import Replay

NOW=1800000000
T=dict(source='todoist',account='p',entity='a',occurrence='a',at=NOW-600,observed=NOW,revision=1,coverage='complete',lane='personal',origin='synthetic',status='open')
E=dict(T,source='calendar',at=NOW+600,status='pending')
REC=dict(source='todoist',lane='personal',title='Reserve a seat',ref='todoist:1',due=datetime.fromtimestamp(T['at'],timezone.utc).isoformat())

class Probe:
    calls=0
    def complete(self,messages,schema,**kw):
        self.calls+=1
        self.messages=messages
        return router.RouterResult('ok',data={'decision':'silent'})


def test_scope():
    w=Probe();r=Replay()
    o=sj.observe(r,w,NOW,REC,T,[E,dict(E,entity='other',status='done')])
    assert o['decision']=='silent' and w.calls==1
    assert 'pending' in w.messages[-1]['content'] and '"other"' not in w.messages[-1]['content'] and '"done"' not in w.messages[-1]['content']
    assert sj.observe(r,w,NOW,REC,T,[E]) is None and w.calls==1
    for e in [dict(E,lane='work'),dict(E,coverage='hidden'),dict(E,observed=NOW-999),dict(E,title='private')]:
        assert sj.observe(Replay(),w,NOW,REC,T,[e]) is None
    for bad in [dict(REC,lane='business'),dict(REC,source='calendar'),dict(REC,local_only=True),dict(REC,extra='secret')]:
        assert sj.observe(Replay(),w,NOW,bad,T,[E]) is None
    assert w.calls==1


def test_off_target():
    class Wrong(Probe):
        def complete(self,*a,**kw):
            return router.RouterResult('ok',data={'decision':'offer','item_ref':'cal:999','text':'Other event'})
    assert sj.observe(Replay(),Wrong(),NOW,REC,T,[E])['invalid']
