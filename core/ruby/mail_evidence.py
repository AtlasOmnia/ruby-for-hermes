"""Fixed lexical categories only; no merchant, amount, date or action."""
import re
from .collectors import mailbody
from .document_intake import _DATE, _STOP, _WHEN, _parse
from .mail_intake import inspect_mail
from .mail_layout import Layout, _LINKED

_NEG = re.compile(r"\b(?:may|might|could|would|example|turn off|disabled|stopped|paused|cancel|opt out|ending|avoid|suspended|terminated|doesn't|won't|isn't|without)\b", re.I)


def describe(raw, *, now, lane, protected, consent, cap=2000):
    result = inspect_mail(raw, now=now, lane=lane, protected=protected, consent=consent,
                          cap=cap, whole_body=True)
    if result.state != 'review_renewal_future':
        return 'withheld'
    msg = mailbody._message(raw)
    body = list(msg.iter_parts())[0] if msg.is_multipart() else msg
    lines, aux, _ = Layout().scan(body.get_content(errors='strict'))
    signals = []
    for line in lines:
        for match in re.finditer(r'\b' + _DATE + r'\b', line, re.I):
            label = _LINKED.search(line[:match.start()])
            if not label:
                continue
            day, _ = _parse(_WHEN.fullmatch(match[0]))
            if day <= now.date():
                return 'withheld'
            phrase = label[0].lower()
            # Scope conditional wording to the transaction, not a detached FAQ.
            sentence = re.split(r'[.!;]', line[:match.start()])[-1]
            if _NEG.search(sentence) or _STOP.search(sentence):
                return 'ambiguous'
            if phrase.startswith('trial'):
                signals.append('trial_end')
            elif phrase.startswith('next charge'):
                signals.append('next_charge')
            elif phrase.startswith('renew'):
                signals.append('automatic' if re.search(r'\bauto(?:matically|matic)?[ -]renew', sentence, re.I) else 'renewal')
    return signals[0] if len(signals) == 1 else 'ambiguous'
