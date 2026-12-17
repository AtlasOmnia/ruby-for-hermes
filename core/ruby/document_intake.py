"""Read-only English document screening for a trusted local caller, not a sender.

No source identity, permission, or clock comes from the document. A candidate
is a lead for human verification, never a fact, send request or payment date.
Offsets index the whitespace-normalized plain text. Never persist that text.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import re


@dataclass(frozen=True)
class Finding:
    state: str
    kind: str | None = None
    day: date | None = field(default=None, repr=False)
    instant: datetime | None = field(default=None, repr=False)
    usd_minor: int | None = field(default=None, repr=False)
    start: int = 0
    end: int = 0


_FLAGS = re.I | re.ASCII
_MONTHS = 'january february march april may june july august september october november december'.split()
_DATE = r'(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[a-z]{3,9} [0-9]{1,2},? [0-9]{4})'
_TIME = r'(?:T| at | )([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))? *(AM|PM)? *(Z|[+-][0-9]{2}:[0-9]{2})'
_WHEN = re.compile('('+_DATE+')'+'(?:'+_TIME+r')?(?=$|[.!;](?: |$)| for (?:USD |\$))', _FLAGS)
_MARKERS = {
    'hotel': r'\b(?:(?:hotel |room )?(?:booking|reservation) (?:is |has been )?confirmed|reservation [a-z0-9]{4,24} confirmed at)\b',
    'return': r'\b(?:order (?:has shipped|was delivered|confirmed|is confirmed)|purchase confirmed)\b',
    'renewal': r'\b(?:subscription|membership) (?:will renew|renews|automatically renews) on\b',
    'commitment': r"\bi(?: will|['’]ll) (?:submit|send|pay|finish|call|file|renew|deliver)\b",
}
_CUES = {
    'hotel': r'\b(?:free cancellation (?:before|until|through)|cancel (?:for free |without penalty )?(?:before|by|until)|cancellation deadline:) ',
    'return': r'\b(?:return (?:by|window closes on)|eligible for return until|returns accepted until) ',
    'renewal': _MARKERS['renewal']+' ',
    'commitment': _MARKERS['commitment']+r' [^.!?;]{1,120}? by ',
}
_STOP = re.compile(r"\b(?:no|not|never|maybe|possible|possibly|quote|changed|extended|done|declined|rejected|final sale|all sales final|cancellation fee|new deadline|example|sample|tentative|draft|proposed|pending|estimate|estimated|if|unless|cancelled|canceled|refunded|returned|expired|completed|superseded|non[- ]?refundable|ignore|disregard|instead|rescheduled|unconfirmed|void|do not|won't|can't)\b|\[x\]|\?", _FLAGS)
_PRICE = re.compile(r'(?:\btotal(?: including taxes and fees)?[: ]+|\bfor )(?:(?:USD *)?\$|USD )([0-9]{1,7}|[0-9]{1,3}(?:,[0-9]{3}){1,2})\.([0-9]{2})(?=$|[.!;](?: |$))', _FLAGS)


def _parse(match):
    raw, hh, mm, ss, ampm, zone = match.groups()
    if '-' in raw:
        day = date.fromisoformat(raw)
    else:
        name, d, y = raw.lower().replace(',', '').split()
        month = next(i for i,m in enumerate(_MONTHS,1) if name in (m,m[:3]))
        day = date(int(y), month, int(d))
    if hh is None:
        return day, None
    h = int(hh)
    if ampm:
        if not 1 <= h <= 12:
            raise ValueError
        h = h % 12 + (12 if ampm.upper() == 'PM' else 0)
    if zone.upper() != 'Z' and (zone == '-00:00' or int(zone[-2:]) >= 60 or zone[1:] > '14:00'):
        raise ValueError
    dt = datetime.fromisoformat(f'{day}T{h:02d}:{mm}:{ss or "00"}{zone.upper()}')
    return day, dt.astimezone(timezone.utc)


def _visible(text):
    """Quarantine markup rather than following links or stitching claims across gaps."""
    if '\x00' in text or '\x01' in text:
        return None
    parts = []
    close = None
    for index, line in enumerate(text.lstrip('\ufeff').splitlines()):
        stripped = line.strip()
        if close:
            if stripped == close:
                close = None
            continue
        if index == 0 and stripped == '---':
            close = '---'
        elif stripped.startswith(('```', '~~~')):
            close = re.match(r'`{3,}|~{3,}', stripped)[0]
        elif '<!--' in line or '%%' in line:
            # Support only standalone comments, never discard visible clauses
            # next to a delimiter or guess which of several openers is active.
            opener, closer = ('<!--','-->') if '<!--' in line else ('%%','%%')
            if not stripped.startswith(opener) or ('<!--' in line and '%%' in line):
                return None
            after = stripped[len(opener):]
            if closer not in after:
                close = closer
            elif not after.endswith(closer) or after.count(closer) != 1 or opener in after[:-len(closer)]:
                return None
        elif re.search(r'<[a-zA-Z]',line):
            if not re.fullmatch(r'<([a-zA-Z]+)>[^<>]*</\1>',stripped) or _STOP.search(line):
                return None
        elif (line.startswith(('    ', '\t')) or stripped.startswith('>') or
              re.search(r'`|\[\[|\]\(|https?://|<|>',line,_FLAGS)):
            # Markup can veto a conclusion but must never supply positive evidence.
            visible = re.sub(r'https?://[^\s)]+', '', line, flags=_FLAGS)
            if not stripped.startswith('>') and _STOP.search(visible):
                return None
        else:
            parts.append(line)
            continue
        parts.append('\x01')
    if close:
        return None
    return ' '.join(' '.join(parts).split())


def inspect_document(text, *, now, lane, protected, consent, limit=1500):
    """Fail closed on incomplete context, multiple subjects or an uncertain cutoff."""
    if type(lane) is not str or lane != 'personal' or protected is not False or consent is not True:
        return Finding('blocked')
    if type(text) is not str or len(text)>512000 or type(limit) is not int or not 1<=limit<=1500:
        return Finding('limit')
    if not isinstance(now,datetime) or now.utcoffset() is None:
        return Finding('blocked')
    plain = _visible(text)
    if plain is None:
        return Finding('unsupported')
    markers = [(k,m) for k,pattern in _MARKERS.items() for m in re.finditer(pattern,plain,_FLAGS)]
    if not markers:
        return Finding('none')
    if len(markers)!=1 or _STOP.search(plain):
        return Finding('uncertain')
    kind, anchor = markers[0]
    cues = list(re.finditer(_CUES[kind],plain,_FLAGS))
    if len(cues)!=1 or cues[0].start()<anchor.start():
        return Finding('uncertain')
    cue=cues[0]
    when=_WHEN.match(plain,cue.end())
    # Require one unambiguous calendar date across the original document,
    # not just the text remaining after markup and the selected cue.
    dates = re.findall(_DATE, ' '.join(text.split()), _FLAGS)
    if (not when or len(dates) != 1 or dates[0] != when[1]
            or re.search(r'\d{1,4}/\d{1,2}/\d{1,4}', text)
            or re.search(r'\b(?:CAD|AUD|NZD|HKD|SGD|MXN|GBP|EUR|JPY|CNY|CHF)\b|[€£¥]', text, _FLAGS)):
        return Finding('uncertain')
    try:
        day,instant=_parse(when)
    except (ValueError, OverflowError, StopIteration):
        return Finding('uncertain')
    if (instant is None and day<=now.date()) or (instant is not None and instant<=now.astimezone(timezone.utc)):
        return Finding('elapsed_or_today')
    start,end=anchor.start(),when.end()
    if '\x01' in plain[start:end]:
        return Finding('uncertain')
    if end-start>limit:
        return Finding('limit')
    price=None
    prices=list(_PRICE.finditer(plain,start))
    if len(prices)>1 or (plain[end:].startswith(' for ') and not any(p.start()==end+1 for p in prices)):
        return Finding('uncertain')
    if len(prices)==1 and prices[0].end()-start<=limit and (prices[0].end()<=cue.start() or prices[0].start()==end+1):
        p=prices[0]
        if 'USD' in p[0].upper():
            price=int(p[1].replace(',','')+p[2])
        end=max(end,p.end())
    return Finding('candidate',kind,day,instant,price,start,end)