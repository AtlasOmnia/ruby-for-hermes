"""Experimental offline reader for complete, simple English HTML messages.

Trusted caller owns the policy, aggregate budget and source completeness.
No inbox access, storage, actions or delivery. A day is a review lead only.
"""
from html.parser import HTMLParser
import re

from .collectors import mailbody
from .document_intake import Finding, inspect_document, _DATE, _STOP

_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufffd]')
_INACTIVE = re.compile(r'\b(?:account|billing|service|payments?|charges?|plan|renewals?|subscription|membership)\b'
                       r'[^.!?]{0,60}\b(?:closed|stopped|halted|suspended|terminated|disabled|deactivated|paused|ended|discontinued)\b', re.I)
_CLOSED = re.compile(r'\b(?:returns?|return window|return period|booking|reservation|subscription|membership|cancellation window) (?:is |are |has |have |now |already |been )*(?:closed|ended|disabled|unavailable|denied|blocked|terminated)\b', re.I)
_EXCLUDE = re.compile(r'\b(?:work|business|confidential|internal use only|password|verification|security alert|security code|one.time code|patients?|health|healthcare|medical|prescriptions?|clinic\w*|hospital|diagnos\w*|lab(?:oratory)? results?|test results?|physician|pharmacy|medication\w*|appointment\w*|radiology)\b|^\s*(?:re|fw|fwd):', re.I | re.M)
_BLOCKS = {'p', 'div', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'table', 'tbody', 'tr', 'td', 'th', 'br', 'caption', 'article', 'main', 'aside', 'header', 'section', 'footer'}
_INLINE = {'html', 'body', 'strong', 'b', 'span', 'em', 'a'}
_SUPPORT = re.compile(r'(?:questions|need help)\?', re.I)
_LINK = re.compile(r'(?:help: )?https?://[\w./-]+', re.I)


_STYLE = re.compile(
    r'(?:padding|letter-spacing): *[1-9]\d?px|border-collapse: *collapse|'
    r'border-left: *[1-9]px solid [a-z]+|font: *(?:1[2-9]|2\d)px [a-z]+|'
    r'color: *#[0-6][a-f0-9]{5}', re.I)


def _safe_attrs(tag, attrs):
    if len(dict(attrs)) != len(attrs):
        return False
    for key, value in attrs:
        if not value:
            return False
        if key == 'style':
            if not all(_STYLE.fullmatch(x.strip()) for x in value.rstrip(';').split(';')):
                return False
        elif tag == 'a' and key == 'href' and value.startswith('https://'):
            continue
        elif not re.fullmatch({('table', 'role'): 'presentation', ('table', 'width'): '100%',
                               ('table', 'cellpadding'): r'\d{1,2}', ('td', 'bgcolor'): '#[ef][a-f0-9]{5}',
                               ('th', 'scope'): 'row'}.get((tag, key), r'(?!)'), value):
            return False
    return True


class _Blocks(HTMLParser):
    """Only accept balanced markup with limited presentation attributes. No CSS visibility guesses."""
    def __init__(self):
        super().__init__()
        self.stack = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag not in _BLOCKS | _INLINE or len(self.stack) >= 32:
            raise ValueError
        if not _safe_attrs(tag, attrs):
            raise ValueError
        if tag in _BLOCKS:
            self.parts.append('\n')
        if tag != 'br':
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag != 'br':
            raise ValueError
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            raise ValueError
        if tag in _BLOCKS:
            self.parts.append('\n')

    def handle_data(self, data):
        if any(ch in data for ch in '<>\x00\x01\ufffd'):
            raise ValueError
        self.parts.append(re.sub(r'\s+', ' ', data))

    def handle_comment(self, data):
        raise ValueError

    def handle_decl(self, decl):
        raise ValueError

    handle_pi = unknown_decl = handle_comment

    def lines(self, html):
        self.feed(html)
        self.close()
        if self.stack:
            raise ValueError
        return [' '.join(line.split()) for line in ''.join(self.parts).splitlines() if line.strip()]


def inspect_mail(data, *, now, lane, protected, consent, cap=2000, mode='evidence', whole_body=False):
    if type(lane) is not str or lane != 'personal' or protected is not False or consent is not True:
        return Finding('blocked')
    if type(cap) is not int or not 1 <= cap <= 2000 or type(data) is not bytes or len(data) > 5_000_000:
        return Finding('limit')
    if mode not in ('blocks', 'evidence'):
        return Finding('unsupported')
    try:
        head, raw = data.split(b'\n', 1)
        if not re.fullmatch(rb'[ \t]{0,24}[0-9]{1,8}[ \t]{0,24}\r?', head) or int(head) != len(raw):
            return Finding('incomplete')
        msg = mailbody._message(data)
        if msg is None:
            return Finding('unsupported')
        if msg.get_content_type() == 'multipart/alternative':
            parts = list(msg.iter_parts())
            types = sorted(p.get_content_type() for p in parts)
            if (types not in (['text/html'], ['text/html', 'text/plain'])
                    or (msg.preamble or '').strip() or (msg.epilogue or '').strip()):
                return Finding('unsupported')
        elif msg.get_content_type() == 'text/html':
            parts = [msg]
        else:
            return Finding('unsupported')
        for part in [msg, *parts] if msg.is_multipart() else parts:
            if (part.defects or part.get_filename() or part.get_content_disposition() not in (None, 'inline')
                    or len(part.get_all('Content-Type', [])) != 1
                    or any(len(part.get_all(k, [])) > 1 for k in ('Content-Transfer-Encoding', 'Content-Disposition', 'Subject'))
                    or any(v.defects for v in part.values())):
                return Finding('unsupported')
            if any(_EXCLUDE.search(' '.join(str(v).split())) for v in part.values()):
                return Finding('blocked')
            subject = ' '.join(str(part.get('Subject', '')).split())
            if _INACTIVE.search(subject) or _CONTROL.search(subject) or _CLOSED.search(subject) or _STOP.search(subject) or re.search(r'\b(?:refund|correction|cancell?ation confirmed|revoked|override|disabled|replaced|updated|ending|off|nonreturnable|received your return)\b|\d', subject, re.I):
                return Finding('uncertain')
        versions = []
        complex_layout = False
        commercial = False
        for part in parts:
            if part.is_multipart() or str(part.get('Content-Transfer-Encoding', '7bit')).lower() not in ('7bit', '8bit', 'quoted-printable', 'base64'):
                return Finding('unsupported')
            body = part.get_content(errors='strict')
            if part.defects or _CONTROL.search(body):
                return Finding('unsupported')
            from .mail_layout import Layout, review_state
            aux = ''
            if part.get_content_type() == 'text/html':
                try:
                    lines = _Blocks().lines(body)
                except ValueError:
                    if mode != 'evidence':
                        raise
                    lines, aux, simple = Layout().scan(body)
                    commercial = True
                    complex_layout |= not simple
                    if not lines:
                        return Finding('unsupported')
            else:
                if re.search(r'[<>]|^On .*wrote:', body, re.M | re.I):
                    return Finding('quarantined')
                lines = [' '.join(x.split()) for x in body.splitlines() if x.strip()]
            text = '\n'.join(lines)
            if _EXCLUDE.search(aux) or _CONTROL.search(aux):
                return Finding('blocked')
            if _EXCLUDE.search(' '.join(text.split())) or _EXCLUDE.search(text) or _EXCLUDE.search(body):
                return Finding('blocked')
            # Check each decoded alternative before comparing extracted fields.
            if _INACTIVE.search(' '.join(text.split())) or _CONTROL.search(text) or _CLOSED.search(' '.join(text.split())):
                return Finding('uncertain')
            if len(text) > cap:
                # Synthetic long-form evaluation only. A caller enforcing a
                # whole-body budget must never opt into span accounting.
                if (commercial or whole_body is not False or mode != 'evidence' or len(parts) != 1
                        or len(text) > 12000 or len(lines) > 100):
                    return Finding('limit')
                from .mail_terms import explicit_terms
                lead = explicit_terms(lines, now, lane, protected, consent)
                if lead is None or lead.state != 'candidate' or lead.end > cap:
                    return Finding('limit')
                return lead
            cap -= len(text)
            versions.append(lines)
    except Exception:  # malformed MIME, transfer encoding or HTML
        return Finding('unsupported')
    # Complex CSS may mask or reorder claims. Report only a lexical review state;
    # do not treat a keyword, a hidden element or an alt attribute as evidence.
    if complex_layout:
        return Finding(review_state(versions, now))
    # Never confirm a fragment of a commercial template. Require a single
    # complete claim in every part, with no unexamined preface or appendix.
    results = [_screen(lines.copy(), now, lane, protected, consent, mode) for lines in versions]
    if commercial:
        for lines, result in zip(versions, results):
            if result.state == 'candidate' and (
                    len(lines) != 1 or result.start != 0 or
                    not re.fullmatch(r'(?:order confirmed\. return by|booking confirmed\. cancel by|'
                                     r'(?:subscription|membership) renews on) ' + _DATE + r'[.!]?',
                                     lines[0], re.I | re.ASCII) or
                    lines[0][result.end:].strip() not in ('', '.', '!')):
                return Finding('uncertain')
    if len(results) == 2:
        claims = {(r.kind, r.day, r.instant, r.usd_minor) for r in results}
        amounts = [re.findall(r'(?:USD *|\$)\d[\d,.]*\b', ' '.join(v), re.I) for v in versions]
        if len(claims) != 1 or amounts[0] != amounts[1] or any(r.state != 'candidate' for r in results):
            return Finding('disagreement')
    return results[0]


def _screen(lines, now, lane, protected, consent, mode):
    text = '\n'.join(lines)
    if mode == 'evidence':
        # Only whole trailing support blocks are exempt. Never remove a gap
        # between a confirmation and its terms or hide another date.
        while lines and (_SUPPORT.fullmatch(lines[-1]) or _LINK.fullmatch(lines[-1])):
            if _STOP.search(lines[-1].rstrip('?')) or re.search(_DATE, lines[-1], re.I):
                return Finding('uncertain')
            lines.pop()
        text = '\n'.join(lines)
        if re.search(r'https?://|`|\[\[|\]\(|%%|^---', text, re.M | re.I):
            return Finding('quarantined')
        from .mail_terms import explicit_terms
        extra = explicit_terms(lines, now, lane, protected, consent)
        if extra is not None:
            return extra
        flat = ' '.join(text.split())
        if _STOP.search(flat) or re.search(
                r"\b(?:might|could|would|may be|cancell?ation (?:confirmed|processed|received)|"
                r"revoked|invalid|except|cannot|ineligible|prohibited|excluded|non[- ]?returnable|"
                r"refund|correction|corrected|revised|withdrawn|rescinded|voided)\b", flat, re.I):
            return Finding('uncertain')
        if len(re.findall(_DATE, flat, re.I)) > 1:
            return Finding('multiple_dates')
        if re.search(r'\b\d{1,2} [a-z]{3,9} \d{4}\b', flat, re.I):
            return Finding('unsupported_date_order')
    result = inspect_document(text, now=now, lane=lane, protected=protected, consent=consent)
    if result.state == 'none':
        return Finding('quarantined' if '://' in text else 'no_marker')
    if result.state == 'candidate' and result.kind == 'commitment':
        return Finding('unsupported')  # a sender's promise is not the recipient's
    if result.state == 'candidate' and mode == 'evidence':
        # A later clause may supersede the lead even without known stop words.
        # Only a complete claim or a standalone navigation label can end it.
        trailing = flat[result.end:].strip()
        if not re.fullmatch(r'[.!;]?(?: *Manage order)?', trailing, re.I):
            return Finding('unverified_tail')
    return result
