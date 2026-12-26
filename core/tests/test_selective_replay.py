import json
from pathlib import Path

from ruby.selective_replay import Replay

NOW = 1800000000
T = dict(source='todoist', account='p', entity='a', occurrence='b', at=NOW+2000,
         observed=NOW, revision=1, status='open', lane='personal', coverage='complete', origin='synthetic')
E = dict(T, source='calendar', status='pending')


def test_target_only():
    r = Replay()
    out = r.step(NOW, T, [dict(E, entity='other'), E])
    assert out['reason'] == 'changed' and len(out['packet']['support']) == 1
    assert not r.check(out['ticket'], {'decision': 'offer', 'slot': 1})
    assert r.check(out['ticket'], {'decision': 'offer', 'slot': 0})
    assert r.step(NOW+1, T, [E]) == {'reason':'unchanged'}
    assert not r.check(out['ticket'], {'decision': 'offer', 'slot': 0})
    assert r.step(NOW+2, T, [dict(E, revision=2, at=NOW+3600)])['reason'] == 'changed'
    assert r.step(NOW+3, T, [E]) == {'reason':'unknown'}


def test_invalidations():
    r = Replay()
    old = r.step(NOW, T, [E])
    for bad in [dict(E, coverage='partial'), dict(E, lane='work'), dict(E, status='done'), dict(E, revision=True)]:
        assert r.step(NOW, T, [bad]) == {'reason':'unknown'}
        assert not r.check(old['ticket'], {'decision':'silent','slot':None})
    assert r.step(NOW-1, T, [E]) == {'reason':'unknown'}
    assert r.step(NOW+1, T, [E])['reason']=='unchanged'
    assert r.step(NOW+901, T, []) == {'reason':'unknown'}


def test_deferral_and_expiry():
    r = Replay()
    assert r.step(NOW,T,[],NOW+30)=={'reason':'deferred'}
    assert r.step(NOW+30,T,[],NOW+30)['reason']=='due'
    assert r.step(NOW+31,T,[],NOW+30)=={'reason':'unchanged'}


def test_support_disappearing_is_not_proof_of_change():
    r = Replay()
    first = r.step(NOW, T, [E])
    assert r.step(NOW+1, T, []) == {'reason': 'unknown'}
    assert not r.check(first['ticket'], {'decision':'offer','slot':0})
    assert r.step(NOW+2, T, [E]) == {'reason':'unchanged'}
    assert r.step(NOW+3, T, [dict(E, revision=2,status='cancelled')])['reason']=='changed'


def test_packet_failure_does_not_consume_transition(monkeypatch):
    r = Replay()
    with monkeypatch.context() as m:
        m.setattr('ruby.selective_guard.packet',lambda *_: None)
        assert r.step(NOW,T,[E]) == {'reason':'unknown'}
    assert r.step(NOW,T,[E])['reason']=='changed'


def test_target_echo_never_confirms_old_target():
    for override in ({'revision': 2, 'status': 'cancelled'}, {'at': NOW}, {'status':'done'}, {}):
        assert Replay().step(NOW,T,[dict(T,**override),E]) == {'reason':'unknown'}


def test_scope_boundary_and_check_lifetime():
    r = Replay()
    ticket = r.step(NOW,dict(T,revision=2),[])['ticket']
    assert r.check(ticket,{'decision':'offer','slot':0})
    assert not r.check(ticket,{'decision':'silent','slot':None})
    assert r.step(NOW,T,[]) == {'reason':'unknown'}
    assert r.step(NOW,dict(T,entity='another'),[]) == {'reason':'unknown'}
    for value in (0,False,'soon',2**31):
        assert Replay().step(NOW,T,[],value) == {'reason':'unknown'}


def test_policy_refusal(monkeypatch):
    from ruby import planning_firewall as fw
    def deny(*args):
        raise fw.FirewallError('refused')
    monkeypatch.setattr(fw,'require_output',deny)
    assert Replay().step(NOW,T,[])=={'reason':'unknown'}


def test_cli(monkeypatch,capsys):
    import io
    from ruby import selective_replay
    line=json.dumps(dict(now=NOW,target=T,evidence=[E]))+'\n'
    monkeypatch.setattr('sys.stdin',io.TextIOWrapper(io.BytesIO((line*2).encode())))
    assert selective_replay.main()==0
    first,second=map(json.loads,capsys.readouterr().out.splitlines())
    assert first['packet']['support'][0]['slot']==1 and second=={'reason':'unchanged'}


def test_cancellation_cannot_be_forgotten_by_omission():
    r = Replay()
    cancelled = dict(T, status='cancelled', revision=4)
    assert r.step(NOW,T,[cancelled]) == {'reason':'unknown'}
    assert r.step(NOW,T,[]) == {'reason':'unknown'}
    assert r.step(NOW,dict(T,revision=4),[]) == {'reason':'unknown'}
    assert r.step(NOW,dict(T,revision=5),[])['reason']=='changed'


def test_first_target_locked_before_selection():
    r=Replay()
    r.step(NOW,T,[T])
    assert r.step(NOW,dict(T,entity='different'),[]) == {'reason':'unknown'}


def test_cli_duplicate(monkeypatch,capsys):
    import io
    from ruby import selective_replay
    monkeypatch.setattr('sys.stdin',io.TextIOWrapper(io.BytesIO(b'{"now":1,"now":2}\n')))
    assert selective_replay.main()==2
    assert json.loads(capsys.readouterr().out)=={'reason':'invalid_input'}


def test_independent_cases():
    cases = json.loads(Path(__file__).with_name('selective_cases.json').read_text())
    assert len(cases)>=16
    for c in cases:
        out=Replay().step(c['now'], c['target'], c['evidence'])
        if c['expected'] is None:
            assert out=={'reason':'unknown'}, c['name']
        else:
            assert [s['source'] for s in out['packet']['support']]==c['expected'],c['name']
