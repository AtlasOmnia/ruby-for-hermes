import pytest
from examples.mail_replay import message, CTX
from ruby.mail_intake import inspect_mail


def example(text):
    return message('<style>p{color:navy}</style><table><tr><td>Receipt December 2, 2026.</td>'
                   '<td>'+text+'</td></tr></table>')


@pytest.mark.parametrize('label,expected', [
    ('Trial ends', 'trial_end'), ('Next charge:', 'next_charge'),
    ('Renews', 'renewal'), ('Renewal date:', 'renewal'),
    ('Your subscription automatically renews on', 'automatic'),
    ('Will not renew on', 'ambiguous'), ('May renew on', 'ambiguous'),
    ('Turn off automatic renewal:', 'ambiguous'), ('Example: next charge:', 'ambiguous'),
])
def test_signal(label, expected):
    from ruby.mail_evidence import describe
    raw = example(label+' January 30, 2027.')
    r = inspect_mail(raw, **CTX, whole_body=True)
    assert r.kind is None and r.day is None
    assert describe(raw, **CTX) == expected


@pytest.mark.parametrize('overrides', [{'protected':True}, {'consent':False}, {'lane':'work'}, {'cap':12}])
def test_no_bypass(overrides):
    from ruby.mail_evidence import describe
    assert describe(example('Next charge: January 30, 2027.'), **(CTX | overrides)) == 'withheld'


@pytest.mark.parametrize('text', ['Next charge: December 4, 2026.', 'Next charge: January 17, 2027. Medical.',
    'Renewal: January 8, 2027. Renewal: January 9, 2027.', 'Your security code. Renewal: January 8, 2027.',
    'Renewal:<br> January 8, 2027.', 'Next charge: January 20, 2027. Cancelled.'])
def test_no_false_date(text):
    from ruby.mail_evidence import describe
    assert describe(example(text), **CTX) == 'withheld'
