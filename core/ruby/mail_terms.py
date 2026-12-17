"""Additional dated leads from a single explicit transaction block. No actions."""
import re
from datetime import datetime
from .document_intake import _DATE, _STOP, _WHEN, _parse, Finding

_HOTEL = (r'(?:we confirmed your [\w-]+ stay|we reserved a [\w-]+ room for you|'
          r'(?:your |one )?(?:[\w-]+ ){0,3}(?:suite|room|reservation|booking)(?: is)? (?:confirmed|reserved|booked))\. '
          r'(?:you can )?(?:free cancellation|cancel (?:free of charge|for free|at no cost|your reservation at no charge)) (?:until|by|through) ')
_RETURN = (r'(?:(?:(?:your )?[\w -]{1,48} (?:arrived|delivered)|delivered: [\w -]{1,36})\. )?'
           r'(?:(?:you (?:can|may) )?return (?:it|this purchase|your [\w -]{1,32}?)'
           r'(?: for a (?:full )?refund)? (?:by|through) |return deadline for a refund: |'
           r'the last day to return your [\w -]{1,32} for a refund is |'
           r'your [\w -]{1,32} is eligible for return and a full refund until )')
_RENEW = (r'(?:your )?(?:\$\d+(?:\.\d\d)? )?(?:(?:annual|monthly) )?(?:subscription|membership) '
          r'(?:will (?:automatically )?renew|(?:automatically )?renews)(?: automatically)? on ')
_END = {'hotel': r'\.(?: (?:after that, the first night is payable|a one-night fee applies afterward)\.)?',
        'return': r'(?: for a (?:full )?refund(?: to your original payment method)?)?\.',
        'renewal': r'(?: for \$\d+(?:\.\d\d)?(?: per month)?)?\.(?: (?:the charge is \$\d+|manage your plan in settings|we will charge \$\d+ to your saved payment method)\.)?'}
_RULES = {kind: re.compile(start + '(' + _DATE + ')' + _END[kind], re.I | re.ASCII)
          for kind, start in [('hotel', _HOTEL), ('return', _RETURN), ('renewal', _RENEW)]}
_VETO = re.compile(r'\b(?:may not|might|could|would|correction|revised|withdrawn|overrid\w*|replaced|'
                   r'waived|except\w*|invalid\w*|prohibited|ineligible|excluded|revoked|disabled|off|'
                   r'cannot|non[- ]?returnable|refund issued|cancell?ation confirmed|voided|supersede\w*)\b', re.I)


def explicit_terms(lines, now, lane, protected, consent):
    """Return None to try the original grammar only when no new rule matches."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return Finding('blocked')
    flat = ' '.join(lines)
    if len(lines) >= 2 and re.match(r'cancel free of charge ', lines[-1], re.I):
        lines = lines[:-2] + [' '.join(lines[-2:])]
    for index, line in enumerate(lines):
        for kind, rule in _RULES.items():
            match = rule.fullmatch(line)
            if not match:
                continue
            # A short merchant heading may precede the transaction; never pick
            # a date from a second transaction, a quote or a later correction.
            if index > 1 or (index and not re.fullmatch(r'[A-Za-z][A-Za-z &-]{1,45}', lines[0])):
                return Finding('uncertain')
            if _VETO.search(flat) or _STOP.search(line.lower().replace('at no cost', 'for free').replace('at no charge', 'for free')):
                return Finding('uncertain')
            if index and (_STOP.search(lines[0]) or re.search(r'\b(?:refund|returns?|cancellation|cancel|demo|test)\b', lines[0], re.I)):
                return Finding('uncertain')
            if len(re.findall(_DATE, flat, re.I)) != 1 or len(re.findall(r'\$', flat)) > 1:
                return Finding('uncertain')
            if not all(neutral_paragraph(tail) for tail in lines[index+1:]):
                return Finding('unverified_tail')
            try:
                day, _ = _parse(_WHEN.fullmatch(match[1]))
            except (ValueError, OverflowError, StopIteration):
                return Finding('uncertain')
            if day <= now.date():
                return Finding('elapsed_or_today')
            start = len(lines[0]) + 1 if index else 0
            return Finding('candidate', kind, day, start=start, end=start+len(line))
    return None


# Only trailing, nondated prose. Keep the full text for global checks; these
# lexical exceptions are local to a paragraph and cannot join two claims.
_TOPIC = re.compile(
    r'\b(?:cancel\w*|return\w*|eligib\w*|terms|order|purchase|charge\w*|pay\w*|renew\w*|'
    r'book(?!marks?\b)\w*|reserv\w*|refund\w*|deadline|sale|policy|valid\w*|subscription|'
    r'membership|rate|fee\w*|appl\w*|plan|stay|error|incorrect|discontinu\w*|demonstrat\w*|'
    r'illustrative|mistak\w*|terminat\w*|retract\w*|inaccurate|obsolete|disregard|offer|'
    r'expir\w*|lapse\w*|supersed\w*|denied|revers\w*|unenroll\w*|restrict\w*|outdated|'
    r'exception\w*|earlier|above|revised|notice is|ignore|extend\w*|instead|declin\w*)\b', re.I)


def neutral_paragraph(text):
    if not 60 <= len(text) <= 500 or not re.fullmatch(r"[a-zA-Z ,.'-]+[.]", text):
        return False
    clean = re.sub(r'\b(?:if|sample shown|plan to move|in the order they|do not appear on copies)\b',
                   ' ', text, flags=re.I)
    return not (_STOP.search(clean) or _VETO.search(clean) or _TOPIC.search(clean))
