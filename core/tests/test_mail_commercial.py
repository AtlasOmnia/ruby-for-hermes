from email.message import EmailMessage
from examples.mail_replay import CTX
from ruby.mail_intake import inspect_mail
import pytest

CLAIM = '<p>Order confirmed. Return by 2027-01-17.</p>'


def screen(html=CLAIM, subject='Order details', double=False, **kw):
    msg = EmailMessage()
    msg['Subject'] = subject
    msg.set_content(html, subtype='html')
    msg.make_alternative()
    if double:
        msg.add_alternative(html, subtype='html')
    raw = msg.as_bytes()
    return inspect_mail(str(len(raw)).encode()+b'\n'+raw, whole_body=True, **(CTX | kw))


def test_single_alternative():
    r = screen()
    assert (r.state, r.kind, str(r.day)) == ('candidate','return','2027-01-17')
    assert screen(double=True).state == 'unsupported'
    assert screen(protected=True).state == 'blocked'
    assert screen(CLAIM + '<p>Security code</p>').state == 'blocked'
    assert screen(CLAIM + '<p>Final sale</p>').state == 'uncertain'
    assert screen(CLAIM + 'x'*2100).state == 'limit'


def newsletter(text, css='table {border-collapse: collapse;}', alt=''):
    return ('<!DOCTYPE html><html><head><style>'+css+'</style></head><body>'
            '<table width="100%"><tr><td><img src="https://example.invalid/logo" alt="'+alt+'">'
            +text+'</td></tr></table><!-- end --></body></html>')


def test_simple_commercial():
    assert screen(newsletter(CLAIM)).state == 'candidate'
    assert screen(newsletter('<p>Thanks for shopping.</p>', 'p{display:none}')).state == 'layout_no_cue'
    assert screen(newsletter(CLAIM, 'p {display:none}')).state == 'layout_dated'
    assert screen(newsletter(CLAIM, alt='Final sale')).state != 'candidate'
    assert screen(newsletter(CLAIM+'<!--cancelled-->')).state != 'candidate'
    assert screen(newsletter(CLAIM+'<p>Medical</p>')).state == 'blocked'
    assert screen(newsletter(CLAIM+'<script>text</script>')).state == 'unsupported'
    assert screen(newsletter('<p>Cancel free before 2027-02-01.</p>', 'p{display:none}')).state == 'layout_dated'
    assert screen(newsletter(CLAIM+'x'*2100)).state == 'limit'

@pytest.mark.parametrize('text,expected', [
    ('Order confirmed. Return by 2027-01-17.', 'layout_dated'),
    ('Receipt from January 7, 2027. Free cancellation available.', 'layout_unlinked'),
    ('Your subscription renews on January 17, 2027.', 'layout_dated'),
    ('Our return window is 30 days.', 'layout_relative'),
    ('Free cancellation before 2027-01-17. Final sale.', 'layout_conflict'),
    ('Free cancellation until 2027-02-30.', 'layout_invalid_date'),
    ('Your purchase was shipped on January 2, 2027.', 'layout_no_cue'),
    ('Return by January 17, 2027. Cancellation before February 1, 2027.', 'layout_multiple_link'),
    ('Return by January 17, 2027. Your lab results are ready.', 'blocked'),
])
def test_non_actionable_triage(text, expected):
    r = screen(newsletter('<p>'+text+'</p>', 'p{display:none}'))
    assert r.state == expected and r.kind is None and r.day is None

@pytest.mark.parametrize('text,expected', [
    ('Receipt December 1, 2026. Renewal: January 17, 2027.', 'review_renewal_future'),
    ('Receipt December 1, 2026. Next charge: December 10, 2026.', 'review_renewal_elapsed'),
    ('Receipt December 1, 2026. Renewal: January 17, 2027. Renewal: February 1, 2027.', 'layout_multiple_link'),
    ('Receipt December 1, 2026. Renewal:<br>January 17, 2027.', 'layout_multiple_link'),
    ('Receipt December 1, 2026. Renewal: January 17, 2027. Canceled.', 'layout_conflict'),
    ('Receipt December 1, 2026. Renewal: January 17, 2027. Security code', 'blocked'),
    ('Receipt December 1, 2026. Renewal: January 17, 2027. Trial ends January 20, 2027.', 'layout_multiple_link'),
])
def test_review_only(text, expected):
    r = screen(newsletter('<p>'+text+'</p>', 'p{display:none}'))
    assert r.state == expected and r.kind is None and r.day is None

@pytest.mark.parametrize('prefix', ['All sales are final.', 'All purchases are final.',
    'Returns cannot be accepted.', 'This item is final sale.', 'This item is sold as is.',
    'Returns have been suspended.', 'Exchanges only.', 'Custom products excluded.'])
def test_terms_before_claim(prefix):
    from examples.mail_replay import message
    html = ('<style>table{border-collapse:collapse}</style>'
            '<table><tr><td><p>'+prefix+'</p>'+CLAIM+'</td></tr></table>')
    for r in [inspect_mail(message(html), whole_body=True, **CTX), screen(html)]:
        assert r.state != 'candidate' and r.kind is None and r.day is None

@pytest.mark.parametrize('clause', ['All sales are final.', 'Exchanges only.', 'This item is sold as is.'])
def test_between_terms(clause):
    r = screen(newsletter('<p>Order confirmed. '+clause+' Return by 2027-01-17.</p>'))
    assert r.state != 'candidate'
