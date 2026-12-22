"""Short seeds and letter-only keys: catch rates and the ordinary text that must keep passing, both measured on the
generated samples in secret_rates.py. Nothing here is a real credential."""
from __future__ import annotations

import base64
import time

import pytest

import secret_rates as R
from ruby import secrets, validate

M = secrets.MARKER


@pytest.fixture(scope="module")
def caught():
    return {k: hit / total for k, (hit, total) in R.rates(secrets, R.secret_texts()).items()}


@pytest.mark.parametrize("kind,least", [
    ("base32 16, labelled", .975), ("base32 16, labelled, lower case", .975), ("base32 16, labelled, groups of four", .91),
    ("base32 16, labelled, lower case, groups of four", .91),
    ("base32 26, labelled", .995), ("base32 26, labelled, lower case", .995), ("base32 26, labelled, groups of four", .98),
    ("base32 16, groups of four, no label", .82), ("base32 26, groups of four, no label", .94),
    ("base32 32, groups of four, no label", .98),
    ("base32 32", .998), ("base32 32, lower case", .998),
    ("lower-case letters 32", .98), ("lower-case letters 40", .99),
    ("upper-case letters 32", .98), ("upper-case letters 40", .99),
    ("lower-case letters and digits 40", 1.0)])
def test_catch_rate(caught, kind, least):
    assert caught[kind] >= least, caught[kind]


def test_a_short_code_without_context_is_left_alone(caught):
    """A stated limit: nothing separates it from an order or booking reference."""
    assert caught["base32 16, no label"] == caught["base32 26, no label"] == 0
    texts = R.lookalike_texts()
    for kind in ("random 16-character references", "random 26-character references", "voucher codes, four dashed groups"):
        assert not any(secrets.contains(t) for t in texts[kind])


#: Most texts per kind that may be stopped; every kind not listed must pass completely.
ALLOWED = {"words glued together, upper case": 10,      # 7 of 3000 already before the letter rule
           "words glued together with a year": 6,       # such as "renewalrhythmwindowrenewalrhythm2017"
           "ordinary text next to 2FA, secret, seed ...": 40}


def test_ordinary_text_passes():
    for kind, texts in R.ordinary_texts().items():
        stopped = [t for t in texts if secrets.contains(t)]
        assert len(stopped) <= ALLOWED.get(kind, 0), (kind, len(stopped), stopped[:5])


@pytest.mark.parametrize("text", [
    "Secret Santa: internationalization, then donaudampfschifffahrtsgesellschaft",
    "2FA seed order: call mama this week then text back when they come home",
    "The secret is take bus2 from bay4 then walk",
    "Seed bank IBAN NL55 INGB 7654 3222 22",
    "Seed bank IBAN GB33 XKQB 2344 5566 7777 22",
    "OTP missing, tracking 1Z999AA10123456784 and order 112-3456789-1234567",
    "https://example.com/2fa/qzmkxvbpwjrtfsnhqzmk is the help page",
    "Route EGLL KJFK EDDF LFPG KLAX, runways RW24 RW25",
    "2FA reminder: milk eggs bay4 sofa soup",
    "the base32 alphabet is ABCDEFGHIJKLMNOPQRSTUVWXYZ234567",
])
def test_ordinary_text_with_a_seed_word_or_shape_passes(text):
    assert secrets.redact(text) == (text, 0)


SEED16, SEED26 = "QZMK3XVB7PWJ2RTF", "QZMK3XVB7PWJ2RTF5SNHQ4KZXD"


@pytest.mark.parametrize("text,expected", [
    (f"2FA seed {SEED16} here", f"2FA seed {M} here"),
    (f"{SEED26} is the TOTP secret", f"{M} is the TOTP secret"),
    (f"authenticator: {SEED26}======.", f"authenticator: {M}."),
    (f"secret = {R.fours(SEED16)} end", f"secret = {M} end"),
    (f"setup key {R.fours(SEED16.lower(), '-')}, thanks", f"setup key {M}, thanks"),
    (f"open https://example.com/add?seed={SEED16}&step=2", f"open https://example.com/add?seed={M}&step=2"),
    (f"keep {R.fours(SEED16)} safe", f"keep {M} safe"),
    ("note qzmkxvbpwjrtfsnhgqkzxdwvmjbqtrcx end", f"note {M} end"),
])
def test_whole_value_is_replaced_once(text, expected):
    assert secrets.redact(text) == (expected, 1)
    assert secrets.redact(expected) == (expected, 0)
    for kind in ("offer", "question", "digest"):
        v = validate.validate(text, kind=kind, item={"lane": "personal"}, records=[])
        assert (v.ok, v.rule) == (False, "secret")


@pytest.mark.parametrize("label", [
    "2FA", "MFA", "OTP", "TOTP", "HOTP", "otpauth", "Authenticator", "two-factor", "2-step", "setup key", "secret", "seeds",
    "base32"])
def test_each_label_marks_a_short_seed(label):
    assert secrets.redact(f"{label} is {SEED16}") == (f"{label} is {M}", 1)


def test_the_marker_is_not_a_label_for_its_neighbours():
    text = f"password=fakepw1 and ref {SEED16}"
    once, n = secrets.redact(text)
    assert (once, n) == (f"password={M} and ref {SEED16}", 1)
    assert secrets.redact(once) == (once, 0)


TAIL = "Qz8Lm2Xp9T"


@pytest.mark.parametrize("text", [
    f"client_secret: {SEED16}!{TAIL}", f"secret={SEED16}.{TAIL}", f"https://a.example/x?secret={SEED16}.{TAIL}&b=1",
    f"secret header Bearer ab.{SEED16}.{TAIL}", f"2FA password: {SEED16}!{TAIL}",
    f"password=https://a.example/share/{'qzmkxvbpwjrtfsnhgqkzxdwvmjbqtrcx'}/{TAIL}"])
def test_nothing_is_left_around_a_seed_inside_a_longer_value(text):
    out = secrets.scrub(text)
    assert TAIL not in out and SEED16 not in out and "2RTF" not in out
    assert secrets.scrub(out) == out


def test_the_seed_rules_only_ever_remove_more(monkeypatch):
    """Everything the other rules remove stays removed, in 20,000 secrets of mixed shapes."""
    texts = R.mixed_texts()
    got = [secrets.redact(t) for t in texts]
    monkeypatch.setattr(secrets, "_shape_spans", lambda text: [])
    for text, (out, n) in zip(texts, got):
        plain, k = secrets.redact(text)
        assert R.only_removes_more(plain, out, M), (text, plain, out)
        assert n or not k, text


def test_a_label_far_away_does_not_count():
    text = "2FA is on. " + "The invented parcel is late again. " * 3 + f"Ref {SEED16}"
    assert secrets.redact(text) == (text, 0)


@pytest.mark.parametrize("step", ["redact", "_seed_spans"])
@pytest.mark.parametrize("piece", [
    "ABCD ", "abcd-", "AB2D ", "2FA ", "secret ", "A" * 31 + " ", "a", "A", "2", "seed QZMK3XVB7PWJ2RTF ",
    "https://example.com/qzmkxvbpwjrtfsnh ", "ABCDEFGHIJKLMNOP ", "eHNrLWFiY2RlZmdo ", "c2stYWJjZGVmZ2hp ", "ABCD EFGH IJKL MNOPQ ", "two-", "QZMK3XVB7PWJ2RTF="])
def test_cost_grows_in_step_with_length(piece, step):
    def cost(n: int) -> float:
        text = "2FA " + (piece * (n // len(piece) + 1))[:n] + "!"
        best = 9.0
        for _ in range(3):
            t0 = time.perf_counter()
            getattr(secrets, step)(text)
            best = min(best, time.perf_counter() - t0)
        return best
    small, large = cost(20_000), cost(160_000)
    assert large < 1.0 and large < 30 * small + 0.02     # 8 times the text; quadratic work would be 64 times


def test_a_base64_secret_is_found_wherever_its_bytes_start():
    for lead in range(8):
        raw = b"\xff" * lead + b" sk-" + b"a1B2c3D4" * 4
        blob = base64.b64encode(raw).decode()
        lines = "\n".join(blob[i:i + 16] for i in range(0, len(blob), 16))
        assert secrets.redact(f"{'x' * 16} note:\n{lines}")[0] == f"{'x' * 16} note:\n{M}", lead
        width = 17 + lead % 3                             # an ordinary word of the same width right before it
        lines = "\n".join(blob[i:i + width] for i in range(0, len(blob), width))
        assert secrets.redact("x" * width + "\n" + lines) == ("x" * width + "\n" + M, 1), lead


def test_many_long_words_are_not_a_base64_secret():
    assert not secrets.contains("ABCDEFGHIJKLMNOP " * 400)


def test_a_letter_only_key_after_share_is_removed():
    url = "https://a.example/share/"
    assert secrets.redact(f"see {url}qzmkxvbpwjrtfsnhgqkzxdwvmjbqtrcx/1") == (f"see {url}{M}/1", 1)


def test_a_costly_base64_search_ends_and_removes_the_lines():
    """A token with the wrong neighbour never matches, so every start and every length would be tried."""
    blob = base64.b64encode(b"xxghp_" + b"a1B2" * 9 + b"_" + b" filler." * 1500).decode()
    lines = " ".join(blob[i:i + 16] for i in range(0, len(blob), 16))
    t0 = time.perf_counter()
    assert secrets.redact(lines) == (M, 1)
    assert time.perf_counter() - t0 < 2


def test_samples_repeat_and_are_large_enough():
    assert R.secret_texts(50) == R.secret_texts(50) and R.ordinary_texts(50) == R.ordinary_texts(50)
    assert sum(len(v) for v in R.ordinary_texts().values()) > 30_000
