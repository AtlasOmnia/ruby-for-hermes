"""T4 / issue #1.4: secret-gate false negatives. ``redact`` and ``contains`` must both catch webhook URL paths, signed
query values, quoted JSON/JS keys, AWS-style secret access keys, lower-case / base32 keys and Basic/Bearer variants,
the outbound gates must refuse them, and benign UUIDs, hashes and ordinary links must still pass untouched. Every
"secret" here is fabricated at runtime from obviously fake parts; no real credential is copied into this repository."""
from __future__ import annotations

import base64
import hashlib
import random
import string
import uuid
from datetime import datetime, timezone

import pytest

from ruby import secrets, validate
from test_secrets import _ask_env, fake_alnum

M = secrets.MARKER
B64 = string.ascii_letters + "/+"


def fake_aws_secret(seed: int) -> str:
    """40 chars of the AWS secret-key alphabet with a single digit, so the old ">= 2 digits" rule misses it."""
    rnd = random.Random(seed)
    while True:
        s = "".join(rnd.choice(B64) for _ in range(39))
        if sum(c.isupper() for c in s) >= 2 and sum(c.islower() for c in s) >= 2:
            return s[:20] + str(seed % 10) + s[20:]


def fake_base32(n: int, seed: int, upper: bool = False) -> str:
    rnd = random.Random(seed)
    alphabet = (string.ascii_uppercase if upper else string.ascii_lowercase) + "234567"
    while True:
        s = "".join(rnd.choice(alphabet) for _ in range(n))
        if sum(c.isdigit() for c in s) >= 4:
            return s


def fake_lower_alnum(n: int, seed: int) -> str:
    rnd = random.Random(seed)
    while True:
        s = "".join(rnd.choice(string.ascii_lowercase + string.digits) for _ in range(n))
        if sum(c.isdigit() for c in s) >= 4 and any(c > "f" for c in s):
            return s


def fake_letters(n: int, seed: int) -> str:
    rnd = random.Random(seed)
    return "".join(rnd.choice(string.ascii_letters) for _ in range(n))


AWS_SECRET = fake_aws_secret(41)
SIG_HEX = hashlib.sha256(b"invented signature").hexdigest()
SAS_SIG = fake_alnum(43, 12) + "%2B" + fake_alnum(8, 13) + "%3D"
HOOK_TOKEN = fake_alnum(24, 11)
DISCORD_TOKEN = fake_alnum(40, 14) + "-" + fake_alnum(27, 15)

# (text, secret fragments that must vanish, benign parts that must survive)
WEBHOOKS = {
    "slack": (f"post to https://hooks.slack.com/services/T0FAKE1234/B0FAKE5678/{HOOK_TOKEN} today",
              [HOOK_TOKEN, "T0FAKE1234/B0FAKE5678"], ["https://hooks.slack.com/", " today"]),
    "discord": (f"hook https://discord.com/api/webhooks/123456789012345678/{DISCORD_TOKEN}.",
                [DISCORD_TOKEN], ["https://discord.com/api/webhooks/"]),
    "generic": (f"CI calls https://ci.example.invalid/webhooks/{fake_alnum(32, 16)} on push",
                [fake_alnum(32, 16)], ["https://ci.example.invalid/webhooks/", " on push"]),
    "zapier": ("zap https://hooks.zapier.example/hooks/catch/123456/ab12cd3/ now",
               ["123456/ab12cd3"], ["https://hooks.zapier.example/", " now"]),
}

SIGNED = {
    "s3": ("get https://bucket.s3.example.invalid/report.pdf?X-Amz-Algorithm=AWS4-HMAC-SHA256"
           "&X-Amz-Credential=FAKECREDENTIAL0%2F20261214%2Fus-east-1%2Fs3%2Faws4_request&X-Amz-Expires=3600"
           f"&X-Amz-Signature={SIG_HEX} ok",
           [SIG_HEX, "FAKECREDENTIAL0"], ["X-Amz-Expires=3600", "X-Amz-Algorithm=AWS4-HMAC-SHA256", " ok"]),
    "azure_sas": (f"blob https://acct.blob.example.invalid/c/f.txt?sv=2022-11-02&sp=r&sig={SAS_SIG} done",
                  [SAS_SIG[:20]], ["sv=2022-11-02", "sp=r", " done"]),
    "cloudfront": (f"cdn https://d1.example.invalid/v.mp4?Expires=1798761600&Signature={fake_alnum(60, 17)}"
                   "&Key-Pair-Id=K2FAKEPAIR end",
                   [fake_alnum(60, 17)], ["Expires=1798761600", " end"]),
    "gcs": (f"gcs https://storage.example.invalid/b/o?X-Goog-Signature={SIG_HEX}{SIG_HEX[:16]}&alt=media x",
            [SIG_HEX], ["alt=media", " x"]),
    "sig_param": (f"see https://api.example.invalid/dl?id=42&sig={fake_alnum(32, 18)}#top",
                  [fake_alnum(32, 18)], ["id=42", "#top"]),
}

QUOTED = {
    "json_password": ('{"password": "Hunter2-fake"}', ["Hunter2-fake"], '{"password": ' + M + "}"),
    "json_api_key": ('{"api_key":"fakeValue123", "user": "ann"}', ["fakeValue123"],
                     '{"api_key":' + M + ', "user": "ann"}'),
    "py_dict": ("{'client_secret': 'whatever-fake-9'}", ["whatever-fake-9"], "{'client_secret': " + M + "}"),
    "js_camel": ('const cfg = {"apiKey": "fake-key-7"};', ["fake-key-7"], 'const cfg = {"apiKey": ' + M + "};"),
    "json_aws": (f'{{"aws_secret_access_key": "{AWS_SECRET}"}}', [AWS_SECRET],
                 '{"aws_secret_access_key": ' + M + "}"),
    "ini_aws": (f"aws_secret_access_key = {AWS_SECRET}", [AWS_SECRET], "aws_secret_access_key = " + M),
    "escaped_json": ('{\\"accessToken\\": \\"abc123fake\\"}', ["abc123fake"], None),
}

LONG = {
    "aws_bare": AWS_SECRET,
    "aws_bare_2": fake_aws_secret(52),
    "base32_lower": fake_base32(32, 21),
    "base32_upper": fake_base32(32, 22, upper=True),
    "lower_alnum": fake_lower_alnum(40, 23),
}

BASIC_SHORT = base64.b64encode(b"ann:fake").decode()
AUTH = {
    "bearer_letters": (f"Authorization: Bearer {fake_letters(24, 31)}", fake_letters(24, 31)),
    "basic_letters": (f"authorization: basic {fake_letters(20, 32)}", fake_letters(20, 32)),
    "basic_short_userpass": (f"Authorization: Basic {BASIC_SHORT}", BASIC_SHORT),
    "bearer_upper_scheme": (f"BEARER {fake_letters(30, 33)} sent", fake_letters(30, 33)),
}

BENIGN = [
    f"item_ref {uuid.UUID(int=12345678901234567890)} and {uuid.uuid4()} and {str(uuid.uuid4()).upper()}",
    "sha " + hashlib.sha256(b"invented").hexdigest() + " md5 " + hashlib.md5(b"x").hexdigest(),
    "Check https://example.com/docs/getting-started?page=2&sort=asc#section for details",
    "see https://docs.example.org/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd/edit",
    "read https://example.com/docs/webhooks/getting-started and https://example.com/services/consulting",
    "map https://maps.example.com/search?q=tea&key=tea&auth=true&code=US&token=no",
    "track https://shop.example.com/orders/112-3456789-1234567?ref=email&utm_source=newsletter",
    "ThisIsAVeryLongCamelCaseIdentifierName and getUserAccountSettingsForCurrentUserToday",
    "some_really_long_snake_case_identifier_name and thisisaverylongsentencewithoutspaces2026",
    "files in /Users/example/Library/ApplicationSupport/RubyLogs/Archive today",
    'config {"password": null, "token": true, "secret": ""} is blank',
    "Basic internationalization is hard; a bearer bond is paper; Basic understanding helps",
    "Reset the password: tomorrow at noon with the team",
    "Your order 112-3456789-1234567 ships Tuesday; tracking 1Z999AA10123456784",
]


def _check(text, gone, kept):
    assert secrets.contains(text), text
    out, n = secrets.redact(text)
    assert n >= 1 and M in out
    for g in gone:
        assert g not in out, (g, out)
    for k in kept:
        assert k in out, (k, out)
    assert secrets.redact(out) == (out, 0)
    assert not secrets.contains(out)
    return out


@pytest.mark.parametrize("name", list(WEBHOOKS))
def test_webhook_url_paths_redacted(name):
    _check(*WEBHOOKS[name])


@pytest.mark.parametrize("name", list(SIGNED))
def test_signed_query_values_redacted(name):
    _check(*SIGNED[name])


@pytest.mark.parametrize("name", list(QUOTED))
def test_quoted_json_js_keys_redacted(name):
    text, gone, exact = QUOTED[name]
    out = _check(text, gone, [])
    if exact is not None:
        assert out == exact


@pytest.mark.parametrize("name", list(LONG))
def test_aws_lowercase_and_base32_secrets_redacted(name):
    secret = LONG[name]
    text = f"the key for the invented app is {secret} keep it"
    out = _check(text, [secret], ["the key for the invented app is ", " keep it"])
    assert out == f"the key for the invented app is {M} keep it"


@pytest.mark.parametrize("name", list(AUTH))
def test_basic_and_bearer_variants_redacted(name):
    text, secret = AUTH[name]
    out = _check(text, [secret], [])
    assert any(s in out.lower() for s in ("basic " + M.lower(), "bearer " + M.lower()))


@pytest.mark.parametrize("text", BENIGN)
def test_benign_uuids_hashes_and_ordinary_links_pass(text):
    assert secrets.redact(text) == (text, 0)
    assert not secrets.contains(text)
    assert validate.validate(text, kind="offer", item={"lane": "personal"}, records=[]).rule != "secret"


ALL_SHAPES = ([t for t, _, _ in WEBHOOKS.values()] + [t for t, _, _ in SIGNED.values()]
              + [t for t, _, _ in QUOTED.values()] + [f"key {s} here" for s in LONG.values()]
              + [t for t, _ in AUTH.values()])


@pytest.mark.parametrize("text", ALL_SHAPES)
def test_validator_refuses_outbound_text(text):
    for kind in ("offer", "question", "digest"):
        v = validate.validate(f"Heads up: {text}", kind=kind, item={"lane": "personal"}, records=[])
        assert (v.ok, v.rule) == (False, "secret")


@pytest.mark.parametrize("name", ["slack", "s3", "aws", "bearer"])
def test_ask_to_cloud_profile_refused(data_dir, monkeypatch, name):
    text = {"slack": WEBHOOKS["slack"][0], "s3": SIGNED["s3"][0], "aws": f"rotate {AWS_SECRET}",
            "bearer": AUTH["bearer_letters"][0]}[name]
    asks, conn, cfg, now, calls, http = _ask_env(data_dir, monkeypatch)
    item = {"ref": "scan:x", "lane": "personal", "kind": "want", "text": text, "due": None,
            "source_profile": "default", "session_ref": "default:s1", "local_only": False}
    out = asks.ask(conn, cfg, item, "default", router=None, now=now, http=http, key_reader=lambda home: "k")
    assert out["status"] == "refused" and out["reason"] == "secret" and calls == []
    conn.close()


def test_learned_fact_with_new_shapes_never_stored(data_dir):
    from ruby import learned, store
    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)
    status, _ = learned.upsert_inferred(conn, fact=f"Team hook is {WEBHOOKS['slack'][0]}", category="work",
                                        topic="hook", source="memory", evidence_ref="memory:default:USER.md#a",
                                        lane="personal", now=now, confidence=0.9)
    assert status == "suppressed_secret"
    learned.add_answer(conn, fact=f"answered: aws_secret_access_key = {AWS_SECRET}", category="other",
                       topic="aws", now=now)
    dump = "\n".join(conn.iterdump())
    assert HOOK_TOKEN not in dump and AWS_SECRET not in dump
    conn.close()


def test_benign_text_still_allowed_outbound(data_dir, monkeypatch):
    v = validate.validate(f"Doc https://docs.example.org/d/{uuid.uuid4()}/edit?usp=sharing is ready.",
                          kind="offer", item={"lane": "personal"}, records=[])
    assert v.ok
