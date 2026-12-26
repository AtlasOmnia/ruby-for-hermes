import json
from pathlib import Path
from ruby.day_preview import Day


def demo():
    return [json.loads(s) for s in (Path(__file__).parents[1]/'docs/day-preview.jsonl').read_text().splitlines()]


def test_day():
    day = Day()
    a,b,c,d = map(day.step,demo())
    assert a['links']['task']['event']=='notice' and not a['leads']
    assert b['freed'] and b['leads'][0]['reason']=='new_window'
    assert c['state']=='unchanged' and not c['leads']
    assert d['withdrawn'] and not d['leads']


def test_rejects():
    for field,value in [('coverage','partial'),('owner','other'),('lane','work'),('authorized',1),('origin','real')]:
        a,b,c,d=demo(); day=Day();day.step(a);day.step(b);c[field]=value
        assert day.step(c)=={'state':'unknown','discard_all':True}
        assert day.step(d)['state']=='unknown'


def test_rollback():
    a,b,c,_=demo();day=Day();day.step(a);day.step(b);c['items']=a['items']
    assert day.step(c)['state']=='unknown'

def test_scoped_link_and_ambiguous():
    row=demo()[0]; meeting,task,notice,*_=row['items']
    task['title']='Orlov greenhouse roof estimate'
    notice['title']='Orlov greenhouse roof planning'
    day=Day(); link=day.step(row)['links']['task']
    assert link['reason']=='similarity' and link['confidence']=='possible'
    row['items'].append(dict(notice,id='twin'))
    assert day.step(row)['links']['task']['reason']=='ambiguous'
    row['items'].append(dict(task,id='copy'))
    assert Day().step(row)['links']['copy']['event'] is None


def test_fragmentation():
    row=demo()[0];m,t,*_=row['items'];now=row['now']
    row['items']=[m,t];t.update(minutes=100,end=now+10800)  # 30 + 90 minutes free, neither fits 100
    assert Day().step(row)['overloaded']
    t.update(minutes=15,end=now-10)
    assert not Day().step(row)['overloaded']


def test_clock_shift_does_not_reissue_and_no_title_echo():
    row=demo()[1];row['items']=row['items'][3:];i,r=row['items'];r['start']=row['now']
    day=Day();first=day.step(row);assert first['leads'] and 'watercolor' not in json.dumps(first)
    for _ in range(2):
        row['now']+=60
        out=day.step(row)
        assert out['state']=='unchanged' and not out['leads']


def test_no_displacement():
    row=demo()[1];_,t,_,i,r=row['items'];row['items']=[t,i,r]
    t.update(start=r['start'],end=r['end'],minutes=60)
    assert not Day().step(row)['leads']


def test_discovery_on_already_booked_subject():
    row=demo()[1];m,_,_,_,r=row['items']
    m.update(status='active',title=r['title'],start=r['end'],end=r['end']+300)
    assert not Day().step(row)['leads']


def test_coverage_transition_and_lifetime_limit():
    a,b,_,_=demo();day=Day();day.step(a)
    b['items'].append(dict(a['items'][0],id='sleep'))
    out=day.step(b);assert not out['freed'] and not out['leads']
    b['until']+=60;assert not day.step(b)['freed']
    b['items']=[dict(a['items'][0],id='x'+str(i)) for i in range(65)]
    assert Day().step(b)['state']=='unknown'
    for key in ('due','freed'):assert not Day().step(a)[key]


def test_deferral_and_interests():
    a,b,_,_=demo(); day=Day()
    for row in (a,b):row['items'][1]['start']=a['now']+30
    day.step(a);assert day.step(b)['due']==['task']
    assert not day.step(b)['due']
    for cue in ('I do not want to learn','My sister wants to learn'):
        b['items'][3]['title']=cue+' coastal watercolor painting'
        assert not Day().step(b)['leads']
    b['items'][3]['title']='Learn coastal watercolor painting'
    b['items'].append(dict(b['items'][3],id='quit',status='withdrawn'))
    assert not Day().step(b)['leads']

def test_move_and_block_and_no_clock_confusion():
    a,b,c,d=demo();m=a['items'][0]
    b['items'][0].update(start=m['end'],end=m['end']+900,status='active')
    d=Day();d.step(a);out=d.step(b)
    assert out['freed']==[[m['start'],m['end']]] and out['leads'][0]['reason']=='new_window'
    b['items'][2].update(rev=2,status='cancelled')
    assert d.step(b)['links']['task']['event_status']=='cancelled'
    assert not d.step(b)['links']
    b['items'].pop()
    assert d.step(b)['discard_all']


def test_code_conflicts_and_same_titles():
    row=demo()[0];_,t,e,*_=row['items']
    t['title']='Orlov budget review 2027'
    e['title']='Different project review 2027'
    assert Day().step(row)['links']['task']['reason']!='reference'
    t['title']='Orlov greenhouse plans YZ4819'
    e['title']='Orlov greenhouse plans YZ4819'
    row['items'].append(dict(e,id='other',title='Orlov greenhouse plans YZ4820'))
    assert Day().step(row)['links']['task']['event']!='other'
    row['items'].append(dict(t,id='task2'))
    assert all(v['event'] is None for v in Day().step(row)['links'].values())


def test_pressure_and_drops():
    row=demo()[1];row['items'][1]['minutes']=400
    o=Day().step(row);assert o['overloaded'] and not o['current']
    row['items'][1]['minutes']=10
    row['items'][0]['status']='active'  # explicit off-hours blocker
    assert not Day().step(row)['current']
    row['observed']-=901
    assert Day().step(row)['discard_all']

def test_order_and_unrelated_item():
    import random
    rows=demo()
    rows[-1]['items'].append(dict(rows[-1]['items'][0],id='unrelated',title='Pottery shelf'))
    expected=list(map(Day().step,rows))
    assert not expected[-1]['links']
    for seed in range(5):
        for row in rows:
            random.Random(seed).shuffle(row['items'])
        day=Day()
        assert list(map(day.step,rows))==expected
        assert day.step(rows[-1])['state']=='unchanged'
