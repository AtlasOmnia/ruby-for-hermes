"""Count-only diagnostic for synthetic messages, never grants admission."""
from collections import Counter
from examples.mail_replay import CTX, message
from ruby.mail_intake import inspect_mail, mailbody, _Blocks


def classify(raw):
    state = inspect_mail(raw, whole_body=True, **CTX).state
    if state != 'unsupported':
        return state
    step = 'malformed'
    try:
        msg = mailbody._message(raw)
        if msg is None:
            return step
        step = 'mime'
        if msg.get_content_type() == 'multipart/alternative':
            parts = list(msg.iter_parts())
            if (len(parts) != 2 or {p.get_content_type() for p in parts} != {'text/plain', 'text/html'}
                    or (msg.preamble or '').strip() or (msg.epilogue or '').strip()):
                return step
        elif msg.get_content_type() == 'text/html':
            parts = [msg]
        else:
            return step
        step = 'headers'
        for p in [msg, *parts]:
            if (p.defects or p.get_filename() or p.get_content_disposition() not in (None, 'inline')
                    or len(p.get_all('Content-Type', [])) != 1 or any(v.defects for v in p.values())
                    or any(len(p.get_all(k, [])) > 1 for k in ('Subject', 'Content-Disposition', 'Content-Transfer-Encoding'))):
                return step
        for p in parts:
            step = 'encoding'
            body = p.get_content(errors='strict')
            if p.defects:
                return step
            if p.get_content_type() == 'text/html':
                step = 'markup'
                _Blocks().lines(body)
    except Exception:
        return step
    return 'other_unsupported'


if __name__ == '__main__':
    def wrap(payload):
        return str(len(payload)).encode() + b'\n' + payload

    samples = [message('<p>Order confirmed. Return by 2027-01-01.</p>'),
               message('<div hidden>Order confirmed.</div>'), wrap(b'Content-Type: text/plain\r\n\r\nText'),
               wrap(b'Content-Type: text/html; charset=x-fictional\r\n\r\nText'),
               wrap(b'Content-Type: text/html\r\nSubject: A\r\nSubject: B\r\n\r\nText'), wrap(b'')]
    result = Counter(map(classify, samples))
    assert result == Counter(['candidate', 'markup', 'mime', 'encoding', 'headers', 'malformed']), result
    print(dict(result))
