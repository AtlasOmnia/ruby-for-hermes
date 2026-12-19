"""Synthetic issue 1 fixtures; keep non-sensitive context intact."""
import pytest

from ruby import secrets, validate


SITE = "https://files.example.invalid"
SHARE = "Kv14TqSrE2TzM6Mn8Hb5XfB9Qy7PwLs4"


@pytest.mark.parametrize("prefix,value,suffix", [
    ("Bearer ", "qzmkxvbpwjrtfsnh", ""),
    (SITE + "/download?custom_signature=", "L9mkwP2Yh48aQvs6", ""),
    (SITE + "/share/", SHARE, ""),
    ("", "QJPTZRWVMNKXBCGHFYASLUDEOWPIRTJK", ""),
    ("Authorization: bEaReR ", "ABCDEFGHIJKLMNOP", ""),
    (SITE + "/?page=1&vendor-v2-Signature=", "SyntheticValue42", "&sort=date#top"),
    (SITE + "/v2/Share/", SHARE, "/view?page=1#top"),
], ids=["bearer", "signature", "share", "base32", "header", "vendor", "nested-share"])
def test_sensitive_value_only(prefix, value, suffix):
    text = prefix + value + suffix
    expected = prefix + secrets.MARKER + suffix
    assert secrets.redact(text) == (expected, 1)
    assert secrets.contains(text)
    assert secrets.redact(expected) == (expected, 0)
    verdict = validate.validate(text, kind="offer", item={"lane": "personal"}, records=[])
    assert (verdict.ok, verdict.rule) == (False, "secret")


@pytest.mark.parametrize("text", [
    "Basic internationalization is hard; a bearer bond is paper",
    SITE + "/d/" + SHARE + "/edit",
    SITE + "/share/0123456789abcdef0123456789abcdef",
    SITE + "/share/this-is-an-ordinary-document-title",
    SITE + "/?custom_signature=short&signature_format=ordinarydescription",
    "THISISANORDINARYUPPERCASEIDENTIFIER",
])
def test_nonsecret_context(text):
    assert secrets.redact(text) == (text, 0)
    assert not secrets.contains(text)
