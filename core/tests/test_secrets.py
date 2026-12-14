"""Outbound secret gate (ruby/secrets.py): deterministic detectors, false-positive guards, validator rule, learned
facts and asks to cloud-model profiles. Every "secret" here is generated at runtime from obviously fake parts; no real
credential is (or may ever be) copied into this repository."""
from __future__ import annotations

import hashlib
import random
import string
import uuid

import pytest

from ruby import secrets, validate

M = secrets.MARKER


def fake_alnum(n: int, seed: int = 7) -> str:
    rnd = random.Random(seed)
    chars = string.ascii_letters + string.digits
    while True:
        s = "".join(rnd.choice(chars) for _ in range(n))
        if any(c.isupper() for c in s) and any(c.islower() for c in s) and sum(c.isdigit() for c in s) >= 2:
            return s


GOOGLE = "AIza" + ("FakeKey0" * 5)[:35]
OPENAI = "sk-" + "proj-" + fake_alnum(40, 1)
ANTHROPIC = "sk-ant-" + "api03-" + fake_alnum(48, 2)
GITHUB = "ghp_" + fake_alnum(36, 3)
GITHUB_PAT = "github_pat_" + fake_alnum(22, 4) + "_" + fake_alnum(30, 5)
SLACK = "xoxb-" + "1234567890" + "-" + "FAKEtokenNOTreal99"
AWS = "AKIA" + "FAKEEXAMPLE12345"
JWT = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiJmYWtlLXVzZXIifQ" + "." + "ZmFrZS1zaWduYXR1cmUtbm90LXJlYWw"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIFAKEFAKEFAKE\nNOTAREALKEY==\n-----END RSA PRIVATE KEY-----"
ENTROPY = fake_alnum(40, 6)


@pytest.mark.parametrize("secret", [GOOGLE, OPENAI, ANTHROPIC, GITHUB, GITHUB_PAT, SLACK, AWS, JWT, ENTROPY])
def test_token_shapes_are_redacted(secret):
    text = f"the key for the invented app is {secret} keep it"
    out, n = secrets.redact(text)
    assert n == 1 and secret not in out and M in out
    assert out.startswith("the key for the invented app is ") and out.endswith(" keep it")
    assert secrets.contains(text) and not secrets.contains(out)


def test_pem_block_redacted_whole_even_when_whitespace_collapsed():
    for text in (f"before {PEM} after", " ".join(f"before {PEM} after".split())):
        out, n = secrets.redact(text)
        assert n == 1 and "MIIFAKE" not in out and "PRIVATE KEY" not in out
        assert out.startswith("before ") and out.endswith(" after")
    out, n = secrets.redact("x -----BEGIN PRIVATE KEY----- MIIFAKEunterminated")
    assert n == 1 and "MIIFAKE" not in out


@pytest.mark.parametrize("text,key", [
    ("password=hunter2fake", "password="), ("passwd: Tr0ub4dorFake", "passwd: "), ("token=abc123fake", "token="),
    ("api_key=fakeValue123", "api_key="), ("API-KEY: 'quoted fake 1'", "API-KEY: "), ("secret = s3cr3tFake", "secret = "),
    ("client_secret=whatever-fake-9", "client_secret="), ("access_token: zzzFAKE77", "access_token: "),
    ("Password: correcthorsebatteryfake", "Password: "),
])
def test_key_value_secrets_keep_key_and_redact_value(text, key):
    out, n = secrets.redact(f"note {text} end")
    assert n == 1 and out == f"note {key}{M} end"


def test_auth_headers_redacted():
    for scheme in ("Bearer", "Basic", "bearer"):
        out, n = secrets.redact(f"Authorization: {scheme} {fake_alnum(32, 9)}")
        assert n == 1 and fake_alnum(32, 9) not in out and M in out


@pytest.mark.parametrize("text", [
    "Check https://example.com/docs/getting-started?page=2&sort=asc#section for details",
    "see https://docs.example.org/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcd/edit",
    f"item_ref {uuid.UUID(int=12345678901234567890)} and {uuid.uuid4()}",
    "sha " + hashlib.sha256(b"invented").hexdigest() + " title_hash " + hashlib.sha256(b"x").hexdigest()[:12],
    "scan:" + hashlib.sha256(b"ref").hexdigest()[:24] + " note:apple:0123456789ab",
    "ThisIsAVeryLongCamelCaseIdentifierName in some code",
    "Reset the password: tomorrow at noon with the team",
    "The token ring was slow; the password manager is fine",
    "Your order 112-3456789-1234567 ships Tuesday; tracking 1Z999AA10123456784",
    "Pay rent by Friday, call Mom, and buy invented tea.",
    "Meeting at 10:00 -- bring the keys",
    "",
])
def test_false_positive_guards(text):
    assert secrets.redact(text) == (text, 0)
    assert not secrets.contains(text)


def test_specific_detectors_apply_inside_urls():
    out, n = secrets.redact(f"https://maps.example.com/api?key={GOOGLE}&q=tea")
    assert n == 1 and GOOGLE not in out


def test_redaction_is_idempotent_and_counts_each_secret():
    text = f"a {GOOGLE} b {GITHUB} c password=fakepw1"
    once, n = secrets.redact(text)
    assert n == 3
    assert secrets.redact(once) == (once, 0)


def test_validator_blocks_outgoing_text_with_a_secret():
    assert "secret" in validate.RULES
    for kind in ("offer", "question"):
        v = validate.validate(f"Your invented app key is {GOOGLE}", kind=kind, item={"lane": "personal"}, records=[])
        assert (v.ok, v.rule) == (False, "secret")
    assert validate.validate("Leave by 3 PM for the invented dentist.", kind="offer", item={"lane": "personal"},
                             records=[]).ok


def test_learned_inferred_fact_with_secret_never_stored(data_dir):
    from datetime import datetime, timezone
    from ruby import learned, store
    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)
    status, _ = learned.upsert_inferred(conn, fact=f"Uses key {GOOGLE} for the invented app", category="work",
                                        topic="key", source="memory", evidence_ref="memory:default:USER.md#a",
                                        lane="personal", now=now, confidence=0.9)
    assert status == "suppressed_secret"
    learned.add_answer(conn, fact=f"Asked 'wifi?'; answered: password=fakepw1 {GITHUB}", category="other",
                       topic="wifi", now=now)
    dump = "\n".join(conn.iterdump())
    assert GOOGLE not in dump and GITHUB not in dump and "fakepw1" not in dump
    assert [r["fact"] for r in learned.active_facts(conn)] == [f"Asked 'wifi?'; answered: password={M} {M}"]
    conn.close()


def test_session_profile_fact_with_secret_not_stored_but_candidate_kept_locally(data_dir):
    from datetime import datetime, timezone
    from ruby import extract, learned, store
    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)
    item = {"kind": "preference", "text": f"keeps the invented key {GOOGLE} in notes", "due": None, "confidence": 0.6,
            "message_ref": "default:1", "session_ref": "default:s1", "source_profile": "default", "lane": "personal",
            "local_only": False}
    added, facts, blocked = extract._commit(conn, "default", [item], 1, now, "scan1", 30)
    assert (added, facts, blocked) == (1, 0, 1)
    assert learned.active_facts(conn) == []
    conn.close()


def _ask_env(data_dir, monkeypatch):
    from datetime import datetime
    from ruby import asks, store
    from ruby.schedule import TZ
    conn = store.open_store(data_dir)
    now = datetime(2026, 11, 23, 11, tzinfo=TZ)
    cfg = {"hermes_root": str(data_dir), "targets": list(asks.TARGETS), "timeout_s": 5, "poll_s": 1,
           "daily_max": 6, "per_target_max": 2, "paraphrase_deadline_s": 5}
    monkeypatch.setattr(asks, "guard_status", lambda root, target, key_reader=None: (True, None))
    calls = []

    def http(method, url, key, body=None, timeout=20):
        calls.append(body)
        return 500, {}
    return asks, conn, cfg, now, calls, http


@pytest.mark.parametrize("target,lane", [("default", "personal"), ("business", "business"), ("work", "work")])
def test_ask_to_cloud_profile_with_secret_is_refused(data_dir, monkeypatch, target, lane):
    asks, conn, cfg, now, calls, http = _ask_env(data_dir, monkeypatch)
    item = {"ref": "scan:x", "lane": lane, "kind": "want", "text": f"rotate {GITHUB}", "due": None,
            "source_profile": target, "session_ref": f"{target}:{GITHUB}", "local_only": False}
    out = asks.ask(conn, cfg, item, target, router=None, now=now, http=http, key_reader=lambda home: "k")
    assert out["status"] == "refused" and out["reason"] == "secret" and calls == []
    assert GITHUB not in "\n".join(conn.iterdump())
    conn.close()


def test_ask_to_local_profile_is_not_gated(data_dir, monkeypatch):
    asks, conn, cfg, now, calls, http = _ask_env(data_dir, monkeypatch)
    item = {"ref": "scan:x", "lane": "work", "kind": "want", "text": f"rotate {GITHUB}", "due": None,
            "source_profile": "work-email", "session_ref": "work-email:s1", "local_only": True}
    out = asks.ask(conn, cfg, item, "work-email", router=None, now=now, http=http, key_reader=lambda home: "k")
    assert out["reason"] != "secret" and len(calls) == 1 and GITHUB in calls[0]["input"]
    conn.close()
