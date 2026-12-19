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
  Uppercase letters alone require ≥ 4.2 bits/char at the same 32-character minimum.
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
The marker itself never matches, so redaction is idempotent. Only counts leave this module; matched text is never
logged or persisted.
"""
from __future__ import annotations

import base64
import binascii
import math
import re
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


def _entropy(s: str) -> float:
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values())


def _cls(c: str) -> int:
    return 0 if c.isupper() else 1 if c.islower() else 2 if c.isdigit() else 3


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
    changes = sum(_cls(a) != _cls(b) for a, b in zip(tok, tok[1:]))
    if (len(tok) >= 40 and upper >= 2 and lower >= 2 and digit + tok.count("/") + tok.count("+") >= 1
            and ent >= 4.3 and changes >= 0.4 * (len(tok) - 1)):
        return True   # AWS-style secret access key (base64 alphabet, often a single digit)
    return (_ONE_CASE.fullmatch(tok) is not None and digit >= 2 and len(tok) - digit >= 8 and ent >= 3.7
            and changes >= 4)   # lower-case / base32 keys; words glued to a year have one change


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


def _redact_flat(text: str) -> tuple[str, int]:
    """The single-run detectors (a secret written contiguously)."""
    n = 0

    def sub(pattern, s):
        nonlocal n
        out, k = pattern.subn(MARKER, s)
        n += k
        return out

    text = sub(_PEM, text)
    for p in _TOKENS:
        text = sub(p, text)

    def share(m):
        nonlocal n
        token = m.group(2)
        if _HEXISH.fullmatch(token) or not _high_entropy(token):
            return m.group(0)
        n += 1
        return m.group(1) + MARKER

    def hook(m):
        nonlocal n
        url = m.group(0)
        host = _HOST.match(url)
        if not host:
            return url
        end = min([i for i in (url.find("?"), url.find("#")) if i >= 0] or [len(url)])
        path = url[host.end():end]
        seg = _HOOK_SEG.search(path)
        if seg:
            start = seg.end()
        elif host.group(1).lower().startswith("hooks."):
            start = 1 if path.startswith("/") else 0
        else:
            return url[:host.end()] + _SHARE.sub(share, path) + url[end:]
        tail = path[start:].rstrip(_TRAIL)
        if not tail or not _hook_secret(host.group(1), tail):
            return url
        n += 1
        a = host.end() + start
        return url[:a] + MARKER + url[a + len(tail):]
    text = _URL.sub(hook, text)

    def query(m):
        nonlocal n
        if not _query_secret(m.group(2)):
            return m.group(0)
        n += 1
        return f"{m.group(1)}={MARKER}"
    text = _QS.sub(query, text)

    def auth(m):
        nonlocal n
        if not _auth_secret(m.group(1), m.group(3)):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{MARKER}"
    text = _AUTH.sub(auth, text)

    def kv(m):
        nonlocal n
        if not _kv_secret(m.group(4), m.group(5)):
            return m.group(0)
        n += 1
        return m.group(0)[:m.start(5) - m.start()] + MARKER
    text = _KV.sub(kv, text)

    urls = [m.span() for m in _URL.finditer(text)]

    def long(m):
        nonlocal n
        a, b = m.span()
        if any(lo <= a and b <= hi for lo, hi in urls) or not _high_entropy(m.group(0)):
            return m.group(0)
        n += 1
        return MARKER
    text = _LONG.sub(long, text)
    return text, n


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


def _apply(text: str, spans) -> tuple[str, int]:
    merged: list = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    for a, b in reversed(merged):
        text = text[:a] + MARKER + text[b:]
    return text, len(merged)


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


def _base64_spans(text: str) -> list:
    """A base64 run, or line-wrapped runs of equal width (the last may be shorter), that decodes to a secret."""
    cores = _cores(text)
    spans = []
    for i, (a, b, ok) in enumerate(cores):
        if not ok or b - a < 16:
            continue
        width, chain = b - a, [(a, b)]
        for c, d, ok2 in cores[i + 1:]:
            if not ok2 or d - c > width:
                break
            chain.append((c, d))
            if d - c < width:
                break
        for n in range(len(chain), 0, -1):
            blob = "".join(text[c:d] for c, d in chain[:n])
            if (n == 1 or len(blob) % 4 == 0) and _b64_secret(blob):  # wrapped base64 is padded to 4
                spans.append((chain[0][0], chain[n - 1][1]))
                break
    return spans


def redact(text) -> tuple[str, int]:
    """``(scrubbed text, number of secrets replaced)``. Non-strings and empty strings come back unchanged; so does
    text with nothing to redact (invisible characters included)."""
    if not isinstance(text, str) or not text:
        return text, 0
    clean = _ZW.sub("", text)
    out, n_b64 = _apply(clean, _base64_spans(clean))
    out, n_split = _apply(out, _split_token_spans(out) + _split_entropy_spans(out))
    out, n_flat = _redact_flat(out)
    total = n_b64 + n_split + n_flat
    return (out, total) if total else (text, 0)


def scrub(text):
    return redact(text)[0]


def contains(text) -> bool:
    return redact(text)[1] > 0