"""Non-rendering commercial HTML scan. Never fetch resources or evaluate CSS.
Complex layouts may inform a review state, never provide a positive claim.
"""
from html.parser import HTMLParser
import re

_VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
_BLOCK = set('div p tr td th table br hr section li header footer article center h1 h2 h3'.split())
_SIMPLE = _BLOCK | set('html head body meta style tbody strong b span img'.split())
_CUE = re.compile(r'\b(?:return(?:s|able)?|refund\w*|renew\w*|cancel\w*|deadline|expires?|expiration|due by|auto[- ]?pay|billing date|next charge|last day|trial ends?)\b', re.I)


class Layout(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.chunks = []
        self.aux = []
        self.simple = True
        self.styled = False
        self.has_table = False

    def handle_decl(self, decl):
        if decl.lower().strip() != 'doctype html':
            self.simple = False

    def handle_comment(self, data):
        self.aux.append(data)
        if data.strip().lower() not in ('', 'end', 'begin', 'start'):
            self.simple = False

    handle_pi = unknown_decl = handle_comment

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'iframe', 'object', 'embed', 'form', 'svg', 'template') or len(self.stack) >= 96:
            raise ValueError
        self.has_table |= tag == 'table'
        self.styled |= tag == 'style'
        if tag not in _SIMPLE or len(dict(attrs)) != len(attrs):
            self.simple = False
        for key, value in attrs:
            if key.startswith('on'):
                raise ValueError
            if key in ('alt', 'title', 'aria-label') and value:
                self.aux.append(value)
            if not ((tag == 'img' and key == 'src' and (value or '').startswith('https://'))
                    or (tag == 'img' and key == 'alt' and value == '')
                    or (tag == 'table' and key == 'width' and value == '100%')
                    or (tag == 'meta' and key == 'charset' and (value or '').lower() == 'utf-8')):
                self.simple = False
        if tag not in _VOID:
            self.stack.append(tag)
        if tag in _BLOCK or tag == 'img':
            self.chunks.append('\n')

    def handle_startendtag(self, tag, attrs):
        if tag not in _VOID:
            self.simple = False
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.simple = False
            if tag in self.stack:
                del self.stack[len(self.stack)-1-self.stack[::-1].index(tag):]
        else:
            self.stack.pop()
        if tag in _BLOCK:
            self.chunks.append('\n')

    def handle_data(self, data):
        if 'style' in self.stack:
            if not re.fullmatch(r'\s*table\s*\{\s*border-collapse\s*:\s*collapse\s*;?\s*\}\s*', data, re.I):
                self.simple = False
        elif 'head' in self.stack:
            if data.strip():
                self.aux.append(data)
                self.simple = False
        else:
            self.chunks.append(data)

    def scan(self, body):
        if len(body) > 512000:
            raise ValueError
        self.feed(body)
        self.close()
        if not self.styled or not self.has_table:
            raise ValueError
        self.simple &= not self.stack
        lines = [' '.join(t.split()) for t in ''.join(self.chunks).splitlines() if t.strip()]
        aux = ' '.join(' '.join(self.aux).split())
        return lines, aux, self.simple


def needs_review(text):
    return bool(_CUE.search(text))


# These are diagnostic categories only. Even an exact date in complex HTML
# cannot establish visibility, ownership, eligibility or current status.
_LINKED = re.compile(r'\b(?:return(?:s| window)?|refund|renew(?:al|s)?|(?:free )?cancel(?:lation)?|'
                     r'trial ends?|deadline|expires?|next charge|due)'
                     r'(?: (?:by|before|until|through|on|ends|closes|date|is|at|for free|free)){0,3}[: ]+$', re.I)


def date_links(text):
    from .document_intake import _DATE, _WHEN, _parse
    valid = linked = malformed = 0
    for match in re.finditer(r'\b' + _DATE + r'\b', text, re.I):
        try:
            _parse(_WHEN.fullmatch(match[0]))
        except (StopIteration, ValueError, OverflowError):
            malformed += 1
            continue
        valid += 1
        if _LINKED.search(text[:match.start()]):
            linked += 1
    return valid, linked, malformed


def _review_date(lines, now):
    from .document_intake import _DATE, _WHEN, _parse
    from datetime import datetime
    if not isinstance(now, datetime) or now.utcoffset() is None:
        return 'blocked'
    for line in lines:
        for match in re.finditer(r'\b' + _DATE + r'\b', line, re.I):
            cue = _LINKED.search(line[:match.start()])
            if cue and re.match(r'(?:renew|next charge|trial)', cue[0], re.I):
                try:
                    day, _ = _parse(_WHEN.fullmatch(match[0]))
                except (StopIteration, ValueError, OverflowError):
                    return 'layout_invalid_date'
                return 'review_renewal_future' if day > now.date() else 'review_renewal_elapsed'
    return 'layout_multiple_link'


def review_state(versions, now):
    if len(versions) != 1:
        return 'layout_alternatives'
    outcomes = []
    for lines in versions:
        text = ' '.join(lines)
        if not needs_review(text):
            outcomes.append('layout_no_cue')
            continue
        if re.search(r'\b(?:final sale|non[- ]?refundable|cancelled|canceled|refunded|expired|terminated|closed)\b', text, re.I):
            return 'layout_conflict'
        count, linked, invalid = date_links(text)
        if count > 1 and linked == 1 and not invalid:
            return _review_date(lines, now)
        if count > 1:
            return 'layout_multiple_link' if linked else 'layout_multiple'
        if invalid:
            return 'layout_invalid_date'
        if re.search(r'\b\d{1,3}[- ](?:business )?(?:days?|weeks?|months?|hours?)\b', text, re.I):
            return 'layout_relative'
        outcomes.append('layout_dated' if linked else 'layout_unlinked' if count else 'review_markup')
    return outcomes[0]
