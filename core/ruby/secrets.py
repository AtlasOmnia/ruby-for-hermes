"""Deterministic secret detection for Ruby's outbound gate (spec §4 secret rule). Source text (mail, notes,
sessions, memory, Mnemosyne) reaches the **local** model unredacted — it never leaves the Mac. What leaves is gated
here: the output validator (rule ``secret``: Telegram offers, questions, digest lines and the open-offer context),
profile asks to cloud-model targets (refused, ``reason=secret``) and learned facts (never stored with a secret; they
can surface in later outbound text).

Detected shapes (``redact`` replaces each with :data:`MARKER` ``[redacted secret]``; ``contains`` reports any):
- PEM private-key blocks (``-----BEGIN … PRIVATE KEY----- … -----END … -----``; unterminated: to the end);
- provider tokens: Google API keys (``AIza`` + 35), OpenAI/Anthropic ``sk-…``, GitHub ``gh[pousr]_…`` and
  ``github_pat_…``, Slack ``xox?-…``, AWS access key ids (``AKIA``/``ASIA`` + 16), JWTs (``eyJ….eyJ….…``);
- ``Bearer``/``Basic`` credentials, any scheme case (Bearer ≥ 16 chars; Basic ≥ 16 except plain lower-, upper- or
  title-case words, or a shorter ``Basic`` value that base64-decodes to ``user:pass``; the scheme word is kept);
- ``password=``/``token:``/``api_key=``/``secret=``/``client_secret:``/``aws_secret_access_key=`` … key-value pairs,
  the key bare or quoted as in JSON/JS/Python (``"password": "…"``, ``'api_key': '…'``, escaped ``\\"key\\": \\"…\\"``;
  the key and separator are kept, the value redacted; a ``:`` value must look secret-like — quoted, a digit or symbol,
  or ≥ 12 chars — so prose such as "reset the password: tomorrow" and JSON ``null``/``true`` are left alone);
- webhook URLs (T4): the path after ``/webhook(s)/`` or ``/hooks/`` (or the whole path on a ``hooks.`` host, e.g.
  Slack ``/services/T…/B…/…``) when a segment looks like a token; the scheme, host and marker segment are kept;
- signed / credential URL query values (T4): ``sig``, ``signature``, vendor ``-signature`` / ``_signature`` suffixes, ``X-Amz-Signature``, ``X-Amz-Credential``,
  ``X-Goog-Signature``, ``token``, ``access_token``, ``key``, ``policy`` … when the value is ≥ 16 chars, or ≥ 8 with a
  letter and a digit; the parameter name and every other parameter are kept;
- long high-entropy tokens (≥ 32 chars of ``[A-Za-z0-9_\\-+/=]``) outside URLs: ≥ 2 upper, ≥ 2 lower, ≥ 2 digits and
  Shannon entropy ≥ 3.5 bits/char; or (T4) AWS-style secret keys — ≥ 40 chars, mixed case, a digit or ``/``/``+``,
  entropy ≥ 4.3 and a character-class change at ≥ 40 % of positions; or (T4) single-case letters+digits keys (lower-case, base32)
  with ≥ 2 digits, ≥ 8 letters, entropy ≥ 3.7 and ≥ 4 letter/digit changes. Hex hashes and UUIDs (any case), other
  URL path segments (except high-entropy tokens directly after ``/share/``) and Ruby's own refs never qualify.
  Uppercase letters alone require ≥ 4.2 bits/char at the same 32-character minimum. Any other single-case token of
  that length (letters, or letters and digits, ≥ 20 letters, entropy ≥ 3.3) qualifies when at least 30 % of its
  neighbouring letters are pairs that are rare in written words: random letters are full of them, while words,
  compounds and names glued together in many languages are not (``_WORD_PAIRS``);
- short base32 seeds (``A-Z2-7`` in one case; never a URL path segment), only with evidence besides the letters.
  Within 60 characters of a label (2FA, MFA, OTP, TOTP, authenticator, two-factor, setup key, secret, seed, base32, otpauth):
  16–31 characters with ≥ 30 % rare pairs or ≥ 4 letter/digit changes, or ≥ 4 groups of four split by a space or ``-``
  with ≥ 25 % rare pairs (40 % when there is a single letter/digit change) or ≥ 4 changes. Without a label: only
  space-separated groups with ≥ 25 % rare pairs and a digit before a letter. Four groups always need ≥ 9 letters, one
  group mixing letters and digits and none of digits alone, which leaves out four-letter words, airport codes and
  account numbers. A bare 16–31 character code with no label is NOT caught: it looks like any order or booking
  reference.
Split / wrapped secrets (S9 repair) are caught too:
- zero-width and other invisible format characters (``U+200B``–``U+200F``, ``U+2060``–``U+2064``, ``U+FEFF``,
  soft hyphen) are removed before detection (the returned text drops them only when something was redacted);
- a provider token broken across whitespace (newline, CRLF, tab, an indented line wrap, a space) is joined fragment by
  fragment and must then match a SPECIFIC provider shape above, with ≥ 2 digits (plus ≥ 2 upper-case for AWS, or
  upper- and lower-case otherwise; the JWT shape is specific enough) and every later fragment holding a
  non-lower-case character — so prose such as "the sk- / prefix for keys" never joins into a hit; the whole span
  (all fragments) is redacted as one secret;
- the generic high-entropy rule joins only fragments that are each high-entropy on their own (≥ 12 chars with
  upper, lower and digit, ≥ 3.0 bits/char) and whose join passes the full rule, outside URLs;
- base64 blobs (one run, or line-wrapped runs of equal width) are decoded and redacted whole when the decoded text
  holds a PEM block or a provider token.
Wrappers — URL query values, code fences/backticks, quotes, brackets — need no special case: fragments are runs of
token characters, whatever punctuation surrounds them.
The rules known by letters alone (seeds, letter-only keys) look at the original text and only add to what the other
rules remove, so they never leave the rest of a longer value behind. The search for the end of a wrapped base64 secret
is limited (``_B64_BUDGET``); past the limit all its lines are removed.
The marker itself never matches. Masking brings what follows closer to a label, so masking a text of many secrets twice
can remove a further seed; it never brings one back. Only counts leave this module; matched text is never
logged or persisted.
"""
from __future__ import annotations

import base64
import binascii
import math
import re
from bisect import bisect_left
from collections import Counter

MARKER = "[redacted secret]"

_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY[A-Z ]*-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY[A-Z ]*-----|\Z)",
                  re.S)
_B = r"(?<![A-Za-z0-9_\-])"
_E = r"(?![A-Za-z0-9_\-])"
_TOKENS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),                                  # Google API key
    re.compile(_B + r"sk-[A-Za-z0-9_\-]{20,}"),                              # OpenAI / Anthropic
    re.compile(_B + r"gh[pousr]_[A-Za-z0-9]{36,}" + _E),                     # GitHub tokens
    re.compile(_B + r"github_pat_[A-Za-z0-9_]{20,}"),                        # GitHub fine-grained PAT
    re.compile(_B + r"xox[abposre]-[A-Za-z0-9\-]{10,}"),                     # Slack
    re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),      # AWS access key id
    re.compile(_B + r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),  # JWT
)
_AUTH = re.compile(r"\b(Bearer|Basic)(\s+)([A-Za-z0-9._~+/=\-]{8,})", re.I)
_KEYS = (r"(?:aws[_-]?)?secret[_-]?access[_-]?key|(?:aws[_-]?)?session[_-]?token|security[_-]?token|"
         r"password|passwd|pwd|passcode|api[_-]?key|apikey|api[_-]?secret|client[_-]?secret|secret[_-]?key|"
         r"access[_-]?token|refresh[_-]?token|auth[_-]?token|private[_-]?key|token|secret")
# groups: 1 opening quote of a JSON/JS/Python key (or none), 2 key, 3 its closing quote (``\"`` when escaped),
# 4 separator, 5 value
_KV = re.compile(r"(?<![A-Za-z0-9])([\"']?)(" + _KEYS + r")(\\?\1)(\s*[:=]\s*)"
                 r"(\"[^\"\n]*\"|'[^'\n]*'|\\\"[^\"\n]*?\\\"|[^\s,;]+)", re.I)
_QNAMES = (r"[a-z0-9][a-z0-9_.-]*[_-]signature|"
           r"(?:x-amz-|x-goog-)?(?:signature|credential|security-token)|sig|token|access_token|id_token|"
           r"refresh_token|auth|api[_-]?key|apikey|key|secret|client_secret|password|pwd|code|policy|sas|hmac")
_QS = re.compile(r"(?<=[?&;])(" + _QNAMES + r")=([^&#\s]+)", re.I)
_HOST = re.compile(r"https?://([^\s/?#]+)", re.I)
_SHARE = re.compile(r"(/share/)([A-Za-z0-9_+=\-]{32,})(?=/|$)", re.I)
_HOOK_SEG = re.compile(r"/(?:api/)?(?:webhooks?|hooks)/", re.I)
_TRAIL = ".,;:!?)]}'\"`/"
_HEXISH = re.compile(r"[0-9a-fA-F\-]+")
_ONE_CASE = re.compile(r"[a-z0-9]+|[A-Z0-9]+")
_URL = re.compile(r"\bhttps?://\S+", re.I)
_LONG = re.compile(r"(?<![A-Za-z0-9_\-+/=])[A-Za-z0-9_\-+/=]{32,}(?![A-Za-z0-9_\-+/=])")


# Letter pairs that are ordinary in written words: the 290 most frequent across word lists of eleven European languages,
# about 96 % of all pairs there. Read as first letter: possible next letters.
_WORD_PAIRS = frozenset(a + b for a, nexts in (p.split(":") for p in (
    "a:abcdefghijklmnoprstuvwyz b:aeiloru c:aehiklortuz d:adeilnorsu e:abcdefghiklmnoprstuvxyz f:aefgilorstu "
    "g:aehilnoru h:aeilmnorstuw i:abcdefgklmnopqrstvz j:aeu k:aehilorsu l:adeilmostuy m:abeimopu n:acdeghiknostuvyz "
    "o:bcdefghiklmnoprstuvw p:aefhilopru q:u r:abcdegijklmnorstuwyz s:acehiklmnopstuvyz t:aehikorstuyz "
    "u:abcdefgiklmnprst v:aeio w:aeio y:acmnops z:aeikpy").split()) for b in nexts)
_SEED = re.compile(r"(?<![A-Za-z0-9_\-+/])(?:[A-Z2-7]{16,31}|[a-z2-7]{16,31})(?![A-Za-z0-9_\-+/])=*")
_FOURS = re.compile(r"(?<![A-Za-z0-9_\-+/])(?:(?:[A-Z2-7]{4}[ \u00a0-]){3,}[A-Z2-7]{4}|"
                    r"(?:[a-z2-7]{4}[ \u00a0-]){3,}[a-z2-7]{4})(?![A-Za-z0-9_+/])")
_SEED_LABEL = re.compile(r"(?<![A-Za-z0-9])(?<!\[redacted )(?:2fa|mfa|[th]?otp|otpauth|authenticator|"
                         r"(?:two|2)[ -]?(?:factor|step)|set-?up[ _-]?key|secret|seed|base32)s?(?![A-Za-z0-9])", re.I)
_LABEL_REACH = 60


def _entropy(s: str) -> float:
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values())


def _cls(c: str) -> int:
    return 0 if c.isupper() else 1 if c.islower() else 2 if c.isdigit() else 3


def _rare_pairs(s: str) -> float:
    """Share of neighbouring letters that are not an ordinary word pair (nor in alphabet order): about 0.5 for random
    letters, below 0.1 for words."""
    s = s.lower()
    pairs = [(a, b) for a, b in zip(s, s[1:]) if a.isalpha() and b.isalpha()]
    return sum(a + b not in _WORD_PAIRS and ord(b) - ord(a) != 1 for a, b in pairs) / max(len(pairs), 1)


def _changes(s: str) -> int:
    return sum(_cls(a) != _cls(b) for a, b in zip(s, s[1:]))


def _high_entropy(tok: str) -> bool:
    upper = sum(c.isupper() for c in tok)
    lower = sum(c.islower() for c in tok)
    digit = sum(c.isdigit() for c in tok)
    ent = _entropy(tok)
    if upper >= 2 and lower >= 2 and digit >= 2 and ent >= 3.5:
        return True
    if _HEXISH.fullmatch(tok):
        return False  # hex hashes and UUIDs, any case
    if upper == len(tok) and ent >= 4.2:
        return True  # high-diversity letters-only base32 shape
    changes = _changes(tok)
    if (len(tok) >= 40 and upper >= 2 and lower >= 2 and digit + tok.count("/") + tok.count("+") >= 1
            and ent >= 4.3 and changes >= 0.4 * (len(tok) - 1)):
        return True   # AWS-style secret access key (base64 alphabet, often a single digit)
    if _ONE_CASE.fullmatch(tok) is None:
        return False
    return digit >= 2 and len(tok) - digit >= 8 and ent >= 3.7 and changes >= 4   # lower-case / base32 keys


def _random_letters(tok: str) -> bool:
    """A single-case token of (almost) only letters that are not words."""
    return (_ONE_CASE.fullmatch(tok) is not None and not _HEXISH.fullmatch(tok)
            and sum(c.isalpha() for c in tok) >= 20 and _entropy(tok) >= 3.3 and _rare_pairs(tok) >= 0.3)


def _near(labels: list, a: int, b: int) -> bool:
    """Whether one of the sorted, separate ``labels`` lies within :data:`_LABEL_REACH` characters of ``a:b``."""
    i = bisect_left(labels, a - _LABEL_REACH, key=lambda span: span[1])
    return i < len(labels) and labels[i][0] <= b + _LABEL_REACH


def _seed_spans(text: str) -> list:
    """Short base32 seeds: next to a label, or written in groups of four that mix letters and digits."""
    labels = [m.span() for m in _SEED_LABEL.finditer(text)]
    spans = []
    for m in _SEED.finditer(text) if labels else ():
        if _near(labels, *m.span()) and (_changes(m.group().rstrip("=")) >= 4
                                         or _rare_pairs(m.group()) >= 0.3):
            spans.append(m.span())
    for m in _FOURS.finditer(text):
        for a in range(m.start(), m.end() - 18, 5):   # every four neighbouring groups: words may surround the seed
            groups = [text[i:i + 4] for i in range(a, a + 20, 5)]
            rare = _rare_pairs(" ".join(groups))
            changes = sum(map(_changes, groups))
            if not changes or any(g.isdigit() for g in groups) or sum(c.isalpha() for g in groups for c in g) < 9:
                continue   # four-letter words and airport codes; account and card numbers
            if _near(labels, a, a + 19):
                hit = rare >= (0.25 if changes > 1 else 0.4) or changes >= 4   # "bus2" among words is one change
            else:
                hit = (rare >= 0.25 and "-" not in text[a:a + 19]
                       and any(x.isdigit() and y.isalpha() for g in groups for x, y in zip(g, g[1:])))
            if hit:
                spans.append((a, a + 19))
    return spans


def _auth_secret(scheme: str, value: str) -> bool:
    if len(value) >= 16:
        if scheme.lower() == "bearer":
            return True
        return not (value.isalpha() and (value.islower() or value.isupper() or value.istitle()))
    if scheme.lower() != "basic" or len(value) % 4:
        return False
    try:
        raw = base64.b64decode(value, validate=True).decode("ascii")
    except (binascii.Error, ValueError):
        return False
    return re.fullmatch(r"[\x21-\x7e]+:[\x20-\x7e]*", raw) is not None   # user:pass


def _hook_secret(host: str, tail: str) -> bool:
    segs = [s for s in tail.split("/") if s]
    if host.lower().startswith("hooks."):
        return any(len(s) >= 16 or (len(s) >= 6 and any(c.isdigit() for c in s)) for s in segs)
    return any(len(s) >= 16 and any(c.isdigit() for c in s) and any(c.isalpha() for c in s) for s in segs)


def _query_secret(value: str) -> bool:
    if value.startswith("[redacted"):
        return False
    return len(value) >= 16 or (len(value) >= 8 and any(c.isdigit() for c in value)
                                and any(c.isalpha() for c in value))


def _kv_secret(sep: str, value: str) -> bool:
    if value.startswith("[redacted"):
        return False
    if value.startswith('\\"'):
        return len(value) > 4
    if value[:1] in "\"'":
        return len(value) > 2
    if "=" in sep:
        return len(value) >= 3
    return len(value) >= 4 and (len(value) >= 12 or any(not c.isalpha() for c in value))


class _Work:
    """A text being rewritten, and which characters of the original are still in it."""

    def __init__(self, text: str):
        self.text, self.n, self.origin = text, 0, range(len(text))

    def cut(self, spans) -> None:
        """Put the marker in place of each of the sorted, separate ``spans`` of the current text."""
        texts, origin, end = [], [], 0
        for a, b in spans:
            texts += self.text[end:a], MARKER
            origin += self.origin[end:a]
            origin += [-1] * len(MARKER)
            end = b
            self.n += 1
        if texts:
            self.text = "".join(texts) + self.text[end:]
            self.origin = origin + list(self.origin[end:])

    def removed(self, length: int) -> list:
        """The spans of the original text (``length`` characters) that are gone."""
        spans, end = [], 0
        for at in [i for i in self.origin if i >= 0] + [length]:
            if at > end:
                spans.append((end, at))
            end = at + 1
        return spans


def _path_spans(m) -> list:
    """The secret part of a webhook URL's path, or the keys after ``/share/`` in any other URL."""
    url = m.group(0)
    host = _HOST.match(url)
    if not host:
        return []
    end = min([i for i in (url.find("?"), url.find("#")) if i >= 0] or [len(url)])
    path, at = url[host.end():end], m.start() + host.end()
    seg = _HOOK_SEG.search(path)
    if seg:
        start = seg.end()
    elif host.group(1).lower().startswith("hooks."):
        start = 1 if path.startswith("/") else 0
    else:
        return [(at + k.start(2), at + k.end(2)) for k in _SHARE.finditer(path)
                if not _HEXISH.fullmatch(k.group(2)) and _high_entropy(k.group(2))]
    tail = path[start:].rstrip(_TRAIL)
    return [(at + start, at + start + len(tail))] if tail and _hook_secret(host.group(1), tail) else []


def _cut_flat(work: _Work) -> None:
    """The single-run detectors (a secret written contiguously), each on what the ones before it left."""
    for p in (_PEM, *_TOKENS):
        work.cut([m.span() for m in p.finditer(work.text)])
    work.cut([span for m in _URL.finditer(work.text) for span in _path_spans(m)])
    work.cut([m.span(2) for m in _QS.finditer(work.text) if _query_secret(m.group(2))])
    work.cut([m.span(3) for m in _AUTH.finditer(work.text) if _auth_secret(m.group(1), m.group(3))])
    work.cut([m.span(5) for m in _KV.finditer(work.text) if _kv_secret(m.group(4), m.group(5))])
    work.cut(_long_spans(work.text, _high_entropy))


def _long_spans(text: str, rule) -> list:
    """Long tokens outside URLs that ``rule`` accepts."""
    urls = [m.span() for m in _URL.finditer(text)]
    return [m.span() for m in _LONG.finditer(text)
            if not any(lo <= m.start() and m.end() <= hi for lo, hi in urls) and rule(m.group(0))]


def _shape_spans(text: str) -> list:
    """Keys known by their letters alone: long letter-only tokens (also after ``/share/``) and short seeds."""
    shared = [(m.start() + k.start(2), m.start() + k.end(2)) for m in _URL.finditer(text)
              for k in _SHARE.finditer(m.group(0)) if _random_letters(k.group(2))]
    return _long_spans(text, _random_letters) + shared + _seed_spans(text)


_ZW = re.compile("[\u00ad\u180e\u200b-\u200f\u2060-\u2064\ufeff]")
_RUN = re.compile(r"[A-Za-z0-9_\-.]+")                 # provider-token characters (``.`` for JWTs)
_GAP = re.compile(r"\s+")
_PREFIX = re.compile(r"AIza|sk-|gh[pousr]_|github_pat_|xox[abposre]-|AKIA|ASIA|eyJ")
_LITERALS = (("AIza", "sk-", "github_pat_", "AKIA", "ASIA", "eyJ") + tuple(f"gh{c}_" for c in "pousr")
             + tuple(f"xox{c}-" for c in "abposre"))
_AWS = _TOKENS[5]
_JWT = _TOKENS[6]
_MAX_JOIN = 300
_MAX_PIECES = 12
_WORD = re.compile(r"\S+")
_STRIP = "\"'`()[]{}<>,;:!?"
_B64 = re.compile(r"[A-Za-z0-9+/=_\-]+")
_B64_BUDGET = 1_000_000   # characters decoded per text while looking for where a base64 secret ends
_LOOSE = re.compile("|".join([r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY"]
                             + [re.sub(r"\(\?<?![^)]*\)", "", p.pattern) for p in _TOKENS]))


def _stage(joined: str) -> str:
    """``token`` (starts with a known provider prefix), ``partial`` (could still grow into one) or ``no``."""
    if any(joined.startswith(lit) for lit in _LITERALS):
        return "token"
    return "partial" if any(lit.startswith(joined) for lit in _LITERALS) else "no"


def _tokenish(pat, body: str) -> bool:
    """A joined (split) match must look like a real credential, not prose glued together."""
    if pat is _JWT:
        return True
    digits = sum(c.isdigit() for c in body)
    if pat is _AWS:
        return digits >= 2 and sum(c.isupper() for c in body) >= 2
    return digits >= 2 and any(c.isupper() for c in body) and any(c.islower() for c in body)


def _merge(spans) -> list:
    merged: list = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _split_token_spans(text: str) -> list:
    """Provider tokens whose characters are spread over whitespace-separated runs (only spans crossing a gap)."""
    runs = [m.span() for m in _RUN.finditer(text)]
    linked = [i + 1 < len(runs) and _GAP.fullmatch(text, runs[i][1], runs[i + 1][0]) is not None
              for i in range(len(runs))]
    spans = []
    for k, (ra, rb) in enumerate(runs):
        if not linked[k]:
            continue  # nothing to join: the single-run pass handles it
        for p in {ra} | {m.start() for m in _PREFIX.finditer(text, ra, rb) if m.start() > ra}:
            segs = [(p, rb, 0)]
            joined, pre = text[p:rb], text[p - 1:p]
            j, end = k, None
            while True:
                stage = _stage(joined)
                if stage == "no":
                    break
                full = False
                if stage == "token" and len(segs) > 1:
                    for pat in _TOKENS:
                        m = pat.match(pre + joined, len(pre))
                        if not m:
                            continue
                        me = m.end() - len(pre)
                        last = [s for s in segs if s[2] < me][-1]
                        pieces = segs.index(last) + 1
                        if pieces == 1 or me < 8 * pieces or not _tokenish(pat, joined[:me]):
                            continue  # wrapped tokens come in long fragments, not a salad of short words
                        e = last[0] + (me - last[2])
                        end = e if end is None else max(end, e)
                        full = full or me == len(joined)
                if not linked[j] or len(joined) > _MAX_JOIN or len(segs) >= _MAX_PIECES:
                    break
                if end is not None and not full:
                    break  # the token ended inside the joined text: later fragments cannot belong to it
                na, nb = runs[j + 1]
                nxt = text[na:nb]
                if all(c.islower() for c in nxt):
                    break  # a lower-case word is prose, not a token fragment
                segs.append((na, nb, len(joined)))
                joined += nxt
                j += 1
            if end is not None:
                spans.append((p, end))
    return spans


def _cores(text: str) -> list:
    """Whitespace-separated words with surrounding punctuation stripped: (start, end, all base64/token chars)."""
    out = []
    for m in _WORD.finditer(text):
        a, b = m.span()
        while a < b and text[a] in _STRIP:
            a += 1
        while b > a and text[b - 1] in _STRIP:
            b -= 1
        out.append((a, b, a < b and _B64.fullmatch(text, a, b) is not None))
    return out


def _piece_entropy(tok: str) -> bool:
    return (len(tok) >= 12 and any(c.isupper() for c in tok) and any(c.islower() for c in tok)
            and any(c.isdigit() for c in tok) and _entropy(tok) >= 3.0)


def _split_entropy_spans(text: str) -> list:
    """Generic rule across gaps: only when every fragment is high-entropy itself and the join passes the full rule."""
    urls = [m.span() for m in _URL.finditer(text)]
    cores = _cores(text)
    spans, i = [], 0
    while i < len(cores):
        chain = []
        while i < len(cores):
            a, b, ok = cores[i]
            if not ok or not _piece_entropy(text[a:b]) or any(lo < b and a < hi for lo, hi in urls):
                break
            chain.append((a, b))
            i += 1
        if len(chain) >= 2:
            joined = "".join(text[a:b] for a, b in chain)
            if len(joined) >= 32 and _high_entropy(joined):
                spans.append((chain[0][0], chain[-1][1]))
        if not chain:
            i += 1
    return spans


def _b64_secret(blob: str) -> bool:
    blob = blob.rstrip("=")
    if len(blob) < 16:
        return False
    for dec in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = dec(blob + "=" * (-len(blob) % 4)).decode("utf-8", "ignore")
        except (binascii.Error, ValueError):
            continue
        raw = _ZW.sub("", raw)
        if _PEM.search(raw) or any(p.search(raw) for p in _TOKENS):
            return True
    return False


def _may_hold_secret(blob: str) -> bool:
    """Whether any part of ``blob`` could decode to a secret: every alignment decoded once, token edges ignored."""
    for chars in (blob.replace("-", "").replace("_", ""), blob.replace("-", "+").replace("_", "/")):
        chars = chars.replace("=", "")
        for shift in range(4):
            part = chars[shift:]
            part = part[:len(part) - (len(part) % 4 == 1)]
            raw = _ZW.sub("", base64.b64decode(part + "=" * (-len(part) % 4)).decode("utf-8", "ignore"))
            if _LOOSE.search(raw):
                return True
    return False


def _base64_spans(text: str) -> list:
    """A base64 run, or line-wrapped runs of equal width (the last may be shorter), that decodes to a secret."""
    cores = _cores(text)
    last = list(range(len(cores)))   # index of the last run that can continue the one at i
    for i in range(len(cores) - 2, -1, -1):
        (a, b, ok), (c, d, ok2) = cores[i:i + 2]
        if ok and ok2 and d - c <= b - a:
            last[i] = last[i + 1] if d - c == b - a else i + 1
    spans, budget, checked, possible = [], _B64_BUDGET, -1, False
    for i, (a, b, ok) in enumerate(cores):
        if not ok or b - a < 16 or (spans and cores[last[i]][1] <= spans[-1][1]):
            continue
        if last[i] > checked:   # first run of a group: most text ends here
            checked = last[i]
            possible = _may_hold_secret("".join(text[c:d] for c, d, _ in cores[i:checked + 1]))
        if not possible:
            continue
        for end in range(last[i], i - 1, -1):
            blob = "".join(text[c:d] for c, d, _ in cores[i:end + 1])
            budget -= len(blob)
            if budget < 0:
                spans.append((a, cores[last[i]][1]))   # too costly to tell where it ends: remove all of it
                break
            if (end == i or len(blob) % 4 == 0) and _b64_secret(blob):  # wrapped base64 is padded to 4
                spans.append((a, cores[end][1]))
                break
    return spans


def redact(text) -> tuple[str, int]:
    """``(scrubbed text, number of secrets replaced)``. Non-strings and empty strings come back unchanged; so does
    text with nothing to redact (invisible characters included)."""
    if not isinstance(text, str) or not text:
        return text, 0
    clean = _ZW.sub("", text)
    work = _Work(clean)
    work.cut(_merge(_base64_spans(clean)))
    work.cut(_merge(_split_token_spans(work.text) + _split_entropy_spans(work.text)))
    _cut_flat(work)
    shapes = _shape_spans(clean)
    if shapes:   # found in the original text and added to the rest, so they never shorten what another rule removes
        both = _merge(shapes + work.removed(len(clean)))
        work = _Work(clean)
        work.cut(both)
    return (work.text, work.n) if work.n else (text, 0)


def scrub(text):
    return redact(text)[0]


def contains(text) -> bool:
    return redact(text)[1] > 0