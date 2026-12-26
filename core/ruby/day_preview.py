"""Isolated, trusted fictional day stream. No delivery, provider or live store."""
import json
import re
import sys
from copy import deepcopy

from . import planning_firewall as fw, secrets

_ID = re.compile('[a-z0-9_]{1,32}')
_STATUSES = {'task': ('open','done','dropped'), 'event': ('active','cancelled'),
             'interest': ('explicit','withdrawn'), 'resource': ('available','withdrawn')}
_POLICY = fw.parse_policy({'environment':'synthetic','strict':True})


def _require(ok):
    if not ok:
        raise ValueError('invalid snapshot')


def _integer(n):
    return type(n) is int and 1 <= n <= 2147483647


def _identifier(s):
    return type(s) is str and _ID.fullmatch(s)


def _snapshot(row, previous):
    _require(type(row) is dict and set(row)==set('origin lane owner coverage authorized observed now until items'.split()))
    _require(row['authorized'] is True and row['origin']=='synthetic' and row['lane']=='personal'
             and row['coverage']=='complete' and _identifier(row['owner']))
    now, until = row['now'],row['until']
    _require(all(_integer(row[x]) for x in ('now','until','observed')) and
             0 <= now-row['observed'] <= 900 and 0 < until-now <= 86400)
    _require(type(row['items']) is list and len(row['items'])<=64)
    items, error = fw.admit_records(_POLICY,row['origin'],row['items'])
    _require(not error)
    seen = {}
    for x in items:
        _require(type(x) is dict and set(x)==set('id kind title status start end minutes rev owner'.split()))
        _require(x['owner']==row['owner'] and _identifier(x['id']) and x['id'] not in seen)
        _require(type(x['kind']) is str and x['kind'] in _STATUSES and x['status'] in _STATUSES[x['kind']])
        _require(all(_integer(x[k]) for k in ('start','end','rev')) and x['start']<x['end'])
        _require(type(x['minutes']) is int and (1<=x['minutes']<=480 if x['kind'] in ('resource','task') else x['minutes']==0))
        t=x['title']
        _require(type(t) is str and 1<=len(t)<=160 and t.strip() and t.isprintable()
                 and not any(c in t for c in '<>') and not secrets.contains(t))
        seen[x['id']]=x
    if previous:
        _require(row['owner']==previous['owner'] and now>=previous['now'] and row['observed']>=previous['observed'])
        for old in previous['items']:
            x=seen.get(old['id'])
            _require(x is not None and x['kind']==old['kind'])
            if x!=old:
                _require(x['rev']>old['rev'] and old['status']==_STATUSES[old['kind']][0])
    return {'now':now,'until':until,'items':sorted(items,key=lambda x:x['id'])}


def _reserve(snap, gaps):
    """Find one conservative non-preemptive fit; failure is not proof of overload."""
    free = [tuple(g) for g in gaps]
    now, until = snap['now'], snap['until']
    work = sorted((x['end'] if x['end'] > now else until, max(now,x['start']),
                   x['minutes'] * 60, x['id']) for x in snap['items']
                  if x['kind']=='task' and x['status']=='open' and x['end']<=until)
    impossible = any(not any(min(b,d)-max(a,r)>=length for a,b in free)
                     for d,r,length,_ in work)
    for deadline, release, length, _ in work:
        for index,(a,b) in enumerate(free):
            start = max(a,release)
            end = start+length
            if end <= min(deadline,b):
                free[index:index+1] = [(x,y) for x,y in ((a,start),(end,b)) if x<y]
                break
        else:
            return impossible, None
    return False, [list(g) for g in free]


def _key(lead):
    return lead['interest'],lead['resource']


class Day:
    """One bounded input stream; invalid data revokes the entire preview."""
    def __init__(self):
        self.previous=None
        self.active={}
        self.matches={}
        self.overloaded=False
        self.uncertain=False
        self.link_keys={}
        self.closed=False

    def step(self,row):
        try:
            _require(not self.closed)
            return self._advance(row)
        except (ValueError,TypeError,KeyError,OverflowError):
            self.closed=True
            self.active.clear()
            self.link_keys.clear()
            self.previous=None
            self.matches.clear()
            return {'state':'unknown','discard_all':True}

    def _advance(self,row):
        from .day_retrieve import links
        from .day_reassess import assess
        from .day_discover import discover
        snap=_snapshot(row,self.previous)
        prior={k:self.previous[k] for k in snap} if self.previous else None
        by_id={x['id']:x for x in snap['items']}
        now=snap['now']
        found=links(dict(snap,items=[x for x in snap['items'] if x['kind']!='event' or x['end']>now]))
        changed={}
        keys={}
        for tid,link in found.items():
            task=by_id[tid]
            _require(task['kind']=='task' and task['status']=='open' and task['start']<=now)
            if link['event'] is not None:
                ev=by_id[link['event']]
                _require(ev['kind']=='event')
                link=dict(link,confidence='possible',event_status=ev['status'])
            keys[tid]=(task['rev'],link['reason'],link['event'],
                       by_id[link['event']]['rev'] if link['event'] else None)
            if keys[tid]!=self.link_keys.get(tid):
                changed[tid]=link
        plan=assess(prior,snap)
        impossible, free = _reserve(snap,plan['gaps'])
        plan['overloaded'] |= impossible
        plan['fit_uncertain'] = free is None and not plan['overloaded']
        leads=[] if free is None or plan['overloaded'] else discover(snap,free,plan['freed'])
        active={_key(x):x for x in leads}
        _require(len(active)==len(leads)<=3)
        new=[]
        for key,x in active.items():
            old=self.active.get(key)
            if old is None:
                new.append(x)
        removed=sorted(set(self.active)-set(active))
        removed_links=sorted(set(self.matches)-set(found))
        update=bool(changed or new or removed or removed_links or plan['due'] or plan['freed']
                    or not prior or self.overloaded!=plan['overloaded'] or self.uncertain!=plan['fit_uncertain'])
        fw.require_output(_POLICY,'simulated',{'synthetic'})
        self.active=deepcopy(active)
        self.link_keys=keys
        self.matches=deepcopy(found)
        self.previous=deepcopy({**row,**snap})
        self.overloaded=plan['overloaded']
        self.uncertain=plan['fit_uncertain']
        return dict(state='changed' if update else 'unchanged',links=changed, retired=removed_links,
                    withdrawn=removed, leads=new, current=leads, **plan)


def _unique(pairs):
    _require(len(dict(pairs))==len(pairs))
    return dict(pairs)


def main():
    day=Day()
    for line in iter(lambda:sys.stdin.buffer.readline(65537),b''):
        try:
            _require(len(line)<=65536)
            result=day.step(json.loads(line,object_pairs_hook=_unique))
        except (ValueError,RecursionError):
            result={'state':'unknown','discard_all':True}
        print(json.dumps(result,sort_keys=True),flush=True)
        if result['state']=='unknown':
            return 2
    return 0


if __name__=='__main__':
    sys.exit(main())