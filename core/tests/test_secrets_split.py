"""S9 repair: the outbound secret gate (ruby/secrets.py) must catch a secret that is split across whitespace or
invisible characters — a newline, CRLF, tab, indented line wrap, a single space or a zero-width character — and the
adversarial wrappers around it (URL query, code fence, quotes, base64). Joined text is only flagged when it matches a
SPECIFIC provider shape (or every fragment is itself high-entropy), so ordinary prose, URLs, UUIDs and Ruby's own
hashes/refs that happen to sit on consecutive lines stay clean. Every "secret" is generated at runtime from obviously
fake parts (see test_secrets.py); no real credential is, or may ever be, copied into this repository."""
from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import datetime, timezone

import pytest

from ruby import secrets, validate
from test_secrets import (ANTHROPIC, AWS, ENTROPY, GITHUB, GITHUB_PAT, GOOGLE, JWT, OPENAI, SLACK, _ask_env)

M = secrets.MARKER
PROVIDERS = {"google": GOOGLE, "openai": OPENAI, "anthropic": ANTHROPIC, "github": GITHUB, "github_pat": GITHUB_PAT,
             "slack": SLACK, "aws": AWS, "jwt": JWT}
SHAPES = {**PROVIDERS, "entropy": ENTROPY}
SEPS = {"lf": "\n", "crlf": "\r\n", "tab": "\t", "zw": "\u200b", "zwj": "\u200d", "bom": "\ufeff", "indent": "\n    ",
        "space": " "}


def split(secret: str, sep: str, *at: int) -> str:
    cuts = [0, *at, len(secret)]
    return sep.join(secret[a:b] for a, b in zip(cuts, cuts[1:]))


def fragments(secret: str, *at: int) -> list[str]:
    cuts = [0, *at, len(secret)]
    return [secret[a:b] for a, b in zip(cuts, cuts[1:])]


def assert_gone(out: str, secret: str, *at: int):
    for frag in fragments(secret, *at):
        if len(frag) >= 6:
            assert frag not in out, frag


CASES = [(name, sep, at) for name in SHAPES for sep in SEPS.values() for at in ((16,),)]
CASES += [(name, sep, at) for name in PROVIDERS for sep in ("\n", "\r\n", "\t", "\u200b")
          for at in ((2,), (10, 25))]


@pytest.mark.parametrize("name,sep,at", CASES, ids=[f"{n}-{s.encode('unicode_escape').decode()}-{a}"
                                                     for n, s, a in CASES])
def test_split_secret_detected_and_redacted(name, sep, at):
    secret = SHAPES[name]
    text = f"the key for the invented app is {split(secret, sep, *at)} keep it"
    assert secrets.contains(text)
    out, n = secrets.redact(text)
    assert n >= 1 and M in out
    assert_gone(out, secret, *at)
    assert out.startswith("the key for the invented app is ") and out.endswith("keep it")
    assert not secrets.contains(out)


WRAPS = {
    "url": "see https://maps.example.com/api?key={s}&q=tea for the map",
    "fence": "config:\n```\n{s}\n```\nthat is all",
    "inline_code": "use `{s}` there",
    "single_quote": "key = '{s}' ok",
    "double_quote": 'the key "{s}" ok',
    "paren": "(token {s}) ok",
}


@pytest.mark.parametrize("wrap", list(WRAPS))
@pytest.mark.parametrize("name", list(PROVIDERS))
@pytest.mark.parametrize("sep", ["\n", "\r\n", "\u200b"])
def test_split_secret_inside_wrappers(wrap, name, sep):
    secret = PROVIDERS[name]
    text = WRAPS[wrap].format(s=split(secret, sep, 16))
    assert secrets.contains(text)
    out, _ = secrets.redact(text)
    assert_gone(out, secret, 16)


@pytest.mark.parametrize("name", list(PROVIDERS))
def test_base64_wrapped_secret(name):
    blob = base64.b64encode(f"export INVENTED_KEY={PROVIDERS[name]}\n".encode()).decode()
    for text in (f"payload {blob} end", "payload\n" + "\n".join(blob[i:i + 20] for i in range(0, len(blob), 20))
                 + "\nend"):
        assert secrets.contains(text), text
        out, _ = secrets.redact(text)
        assert blob[:20] not in out and out.startswith("payload") and out.endswith("end")


@pytest.mark.parametrize("text", [
    "Use the sk-\nprefix for keys always here and there",
    "The ghp_\nprefix marks a personal token in docs",
    "Ask about the AKIA\nform tomorrow please and later today",
    "We discussed xoxb-\nstyle bot tokens without examples here",
    "AIza\nis how those keys begin, nothing more to say about it",
    "The eyJ\nprefix starts a JWT header, see the docs",
    "Pay rent\nby Friday,\r\ncall Mom,\tand buy invented tea.",
    "ThisIsAVeryLong\nCamelCaseIdentifierName in some code",
    "item_ref " + str(uuid.UUID(int=12345678901234567890)) + "\n" + str(uuid.UUID(int=98765432109876543210)),
    "sha " + hashlib.sha256(b"invented").hexdigest() + "\n" + hashlib.sha256(b"x").hexdigest(),
    "scan:" + hashlib.sha256(b"ref").hexdigest()[:24] + "\nnote:apple:0123456789ab\nscan:" + "ab12" * 6,
    "Check https://example.com/docs/getting-started?page=2\nhttps://docs.example.org/d/1AbCdEfGhIjKlMnOpQ/edit",
    "Your order 112-3456789-1234567\nships Tuesday; tracking 1Z999AA10123456784\n1Z999AA10123456785",
    "Meeting at 10:00 --\tbring the keys\u200b and the badge",
    "Version v1.2.3-Beta4\nBuild 2026.11.28-RC2 for TestFlight12",
    "AKIA\nQ3\nS9\nA1\n2026\nID42\nOK",
    "sk- Meeting\tBuildRC2\nID42 Thanks\r\nVersion 2026 OK Q3",
    "",
])
def test_split_false_positive_guards(text):
    assert secrets.redact(text) == (text, 0)
    assert not secrets.contains(text)


@pytest.mark.parametrize("sep", ["\n", "\r\n", "\t", "\u200b"])
@pytest.mark.parametrize("name", list(SHAPES))
def test_validator_blocks_split_secret(name, sep):
    text = f"Your invented app key is {split(SHAPES[name], sep, 16)} today"
    for kind in ("offer", "question", "digest"):
        v = validate.validate(text, kind=kind, item={"lane": "personal"}, records=[])
        assert (v.ok, v.rule) == (False, "secret")


@pytest.mark.parametrize("sep", ["\n", "\r\n", "\t", "\u200b"])
@pytest.mark.parametrize("name", list(SHAPES))
def test_learned_split_secret_never_stored(data_dir, name, sep):
    from ruby import learned, store
    secret = SHAPES[name]
    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)
    status, fid = learned.upsert_inferred(conn, fact=f"Uses key {split(secret, sep, 16)} for the invented app",
                                          category="work", topic="key", source="memory",
                                          evidence_ref="memory:default:USER.md#a", lane="personal", now=now,
                                          confidence=0.9)
    assert (status, fid) == ("suppressed_secret", 0)
    learned.add_answer(conn, fact=f"Asked 'wifi?'; answered: {split(secret, sep, 16)} ok", category="other",
                       topic="wifi", now=now)
    dump = "\n".join(conn.iterdump())
    assert_gone(dump, secret, 16)
    assert [r["fact"] for r in learned.active_facts(conn)] == [f"Asked 'wifi?'; answered: {M} ok"]
    conn.close()


@pytest.mark.parametrize("sep", ["\n", "\r\n", "\t", "\u200b"])
@pytest.mark.parametrize("name", list(SHAPES))
def test_ask_to_cloud_with_split_secret_refused_before_send(data_dir, monkeypatch, name, sep):
    secret = SHAPES[name]
    asks, conn, cfg, now, calls, http = _ask_env(data_dir, monkeypatch)
    item = {"ref": "scan:x", "lane": "personal", "kind": "want", "text": f"rotate {split(secret, sep, 16)} soon",
            "due": None, "source_profile": "default", "session_ref": "default:s1", "local_only": False}
    out = asks.ask(conn, cfg, item, "default", router=None, now=now, http=http, key_reader=lambda home: "k")
    assert out["status"] == "refused" and out["reason"] == "secret" and calls == []
    rows = conn.execute("SELECT status, reason FROM asks").fetchall()
    assert [tuple(r) for r in rows] == [("refused", "secret")]
    assert_gone("\n".join(conn.iterdump()), secret, 16)
    conn.close()


def test_zero_width_free_text_is_returned_unchanged():
    text = "hello\u200b world\ufeff and\u200d friends"
    assert secrets.redact(text) == (text, 0)


def test_split_redaction_is_idempotent_and_counts_once():
    text = f"a {split(GOOGLE, chr(10), 16)} b {split(GITHUB, chr(13) + chr(10), 16)} c"
    once, n = secrets.redact(text)
    assert n == 2 and once == f"a {M} b {M} c"
    assert secrets.redact(once) == (once, 0)
