"""Issue #40, review revA1 F2: Google Keep for Google Workspace accounts, live and read-only.

Google allows the Keep API only for a Workspace administrator's service account with domain-wide delegation; Ruby asks
only for ``keep.readonly`` for one mailbox. Everything here is invented: a key generated for the test, made-up Google
answers through a scripted transport. No Google service is contacted, no real key is opened.
"""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from child_env import WINDOWS, privacy_gaps
from collector_helpers import NOW
from ruby.collectors import base, config as ccfg, notes_contract as nc

try:
    from ruby.collectors import notes_keep_workspace as kw
except ImportError:                  # the base has no live Keep route: these tests fail there, they do not skip
    kw = None
crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")   # Hermes' environment ships it
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding  # noqa: E402

MAX_BYTES = 4_000_000
MAILBOX = "reader@invented.example"
CLIENT = "ruby-keep@invented-project.iam.gserviceaccount.example"
TOKEN = "ya29.INVENTED_ACCESS_TOKEN_MARK"
NOTE_TEXT = "INVENTED_NOTE_TEXT_MARK"
KEY_PATH = str(Path("/invented/keys/ruby-keep.json").absolute())      # with a drive on Windows; never opened


@pytest.fixture(scope="module")
def rsa_key():
    return crypto.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def key_file(tmp_path, rsa_key):
    pem = rsa_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    p = tmp_path / "keys" / "ruby-keep.json"
    p.parent.mkdir(mode=0o700)
    p.write_text(json.dumps({"type": "service_account", "project_id": "invented-project", "private_key_id": "k1",
                             "private_key": pem, "client_email": CLIENT,
                             "token_uri": "https://oauth2.googleapis.com/token"}))
    p.chmod(0o600)
    return p


def set_mode(path, mode):
    """``path.chmod(mode)``. On Windows that lets nobody else in, so there "others may read" (0o644) is a real access
    entry: Everyone may read; 0o600 takes it away again."""
    path.chmod(mode)
    shared = bool(mode & 0o044)
    if WINDOWS:
        tool = os.path.join(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
        change = ["/grant", "*S-1-1-0:(R)"] if shared else ["/remove:g", "*S-1-1-0"]
        subprocess.run([tool, str(path), *change], check=True, capture_output=True, timeout=30)
    assert bool(privacy_gaps(path, 0o600)) is shared


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")


def note(name, *, title="Groceries", text=NOTE_TEXT, age_h=1.0, trashed=False, items=None):
    n = {"name": f"notes/{name}", "createTime": _iso(NOW - timedelta(days=30)),
         "updateTime": _iso(NOW - timedelta(hours=age_h)), "trashed": trashed, "title": title,
         "permissions": [{"name": f"notes/{name}/permissions/1", "role": "OWNER", "email": MAILBOX}]}
    if trashed:
        n["trashTime"] = _iso(NOW - timedelta(minutes=5))
    n["body"] = {"list": {"listItems": items}} if items is not None else {"text": {"text": text}}
    return n


class Google:
    """Scripted Google: the token answer, then one answer per list page. Records every request it is sent."""

    def __init__(self, pages, token=None, token_status=200):
        self.pages = list(pages)
        self.token = token if token is not None else {"access_token": TOKEN, "token_type": "Bearer",
                                                      "expires_in": 3599}
        self.token_status = token_status
        self.sent = []

    def __call__(self, method, url, *, body=None, headers=None, timeout, max_bytes):
        self.sent.append({"method": method, "url": url, "body": body, "headers": dict(headers or {}),
                          "timeout": timeout, "max_bytes": max_bytes})
        if url == kw.TOKEN_URL:
            return self.token_status, json.dumps(self.token).encode()
        answer = self.pages.pop(0)
        if isinstance(answer, tuple):
            return answer
        return 200, json.dumps(answer).encode()


def read(key_file, google, **cfg):
    sec = {"key_file": str(key_file), "mailbox": MAILBOX, "since_h": 24, "timeout_s": 30, **cfg}
    return kw.read_items(sec, NOW, request=google, sign=kw.rs256)


def claims_of(assertion, public):
    head, payload, sig = assertion.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    public.verify(pad(sig), f"{head}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())   # raises if forged
    return json.loads(pad(head)), json.loads(pad(payload))


def test_reads_one_mailbox_read_only_with_paging_and_an_update_time_filter(key_file, rsa_key):
    g = Google([{"notes": [note("a"), note("b", trashed=True)], "nextPageToken": "p2"},
                {"notes": [note("c", items=[{"text": {"text": "milk"}, "checked": True},
                                            {"text": {"text": "eggs"}, "checked": False,
                                             "childListItems": [{"text": {"text": "brown"}}]}])]}])
    items = read(key_file, g)
    assert [it["id"] for it in items] == ["notes/a", "notes/c"]                # the trashed note is skipped
    assert items[0]["text"] == NOTE_TEXT and items[0]["folder"] is None         # no labels: every note is work
    assert items[1]["text"] == "[x] milk\n[ ] eggs\n  [ ] brown"                # list items become text lines
    assert items[0]["modified"] == (NOW - timedelta(hours=1)).astimezone(timezone.utc).replace(microsecond=123456)
    token, page1, page2 = g.sent
    assert (token["method"], token["url"]) == ("POST", "https://oauth2.googleapis.com/token")
    form = parse_qs(token["body"].decode())
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"] and set(form) == {"grant_type",
                                                                                                    "assertion"}
    head, claims = claims_of(form["assertion"][0], rsa_key.public_key())
    assert head == {"alg": "RS256", "typ": "JWT"}
    assert claims["iss"] == CLIENT and claims["sub"] == MAILBOX                 # one mailbox, the one configured
    assert claims["scope"] == "https://www.googleapis.com/auth/keep.readonly"  # read-only, nothing wider
    assert claims["aud"] == "https://oauth2.googleapis.com/token" and claims["exp"] - claims["iat"] == 3600
    for page in (page1, page2):
        parts = urlsplit(page["url"])
        assert page["method"] == "GET" and page["body"] is None
        assert (parts.scheme, parts.netloc, parts.path) == ("https", "keep.googleapis.com", "/v1/notes")
        assert page["headers"]["Authorization"] == f"Bearer {TOKEN}"
        q = parse_qs(parts.query)
        since = (NOW - timedelta(hours=24)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        assert q["filter"] == [f'updateTime > "{since}"'] and q["pageSize"] == [str(kw.PAGE_SIZE)]
    assert "pageToken" not in parse_qs(urlsplit(page1["url"]).query)
    assert parse_qs(urlsplit(page2["url"]).query)["pageToken"] == ["p2"]
    assert kw.MAX_BYTES == MAX_BYTES
    assert all(s["max_bytes"] <= MAX_BYTES + 1 and 0 < s["timeout"] <= 30 for s in g.sent)


def test_through_the_contract_every_note_is_work_and_never_leaves_for_a_model(key_file, monkeypatch):
    from ruby import dream, judge_tick
    g = Google([{"notes": [note("a"), note("b")]}])

    class Reader:
        declaration = kw.DECLARATION

        def read(self, cfg, now):
            return read(key_file, g)
    res = nc.collect("keepworkspace", {"folders": {}, "unmapped_lane": "work"}, NOW, reader=Reader())
    assert res.coverage["ok"] and len(res.records) == 2
    assert {r["source"] for r in res.records} == {"notes_keepworkspace"}
    assert all(r["lane"] == "work" and r["pointer_only"] for r in res.records)
    assert not any(judge_tick._may_leave(r) or dream._may_leave(r) for r in res.records)
    assert nc.missing(kw.DECLARATION) == [] and kw.DECLARATION.folder is None


@pytest.mark.parametrize("answers,code", [
    ([(302, b"")], "redirect_refused"),                                  # never followed
    ([{"notes": [note("a")], "nextPageToken": "p2"}, (500, b"{}")], "list_failed"),    # half-finished: a failure
    ([{"notes": [note("a")], "nextPageToken": "p"}] * 9, "too_many_notes"),             # never a cut-off list
    ([(403, b'{"error": {"message": "nope"}}')], "list_refused"),
    ([(200, b"not json")], "bad_output"),
    ([{"notes": [{"name": "notes/x", "updateTime": "yesterday"}]}], "bad_output"),
    ([(200, b"x" * (MAX_BYTES + 1))], "response_too_large"),
])
def test_a_failed_or_unfinished_read_is_never_no_notes(key_file, answers, code):
    g = Google(answers)
    with pytest.raises(base.CollectorError) as failed:
        read(key_file, g)
    assert failed.value.code == code
    assert [s["method"] for s in g.sent].count("POST") == 1              # GET only, apart from the token request


def test_no_notes_is_an_empty_list(key_file):
    assert read(key_file, Google([{}])) == []


@pytest.mark.parametrize("status,token,code", [(400, {"error": "unauthorized_client"}, "token_refused"),
                                               (200, {"token_type": "Bearer"}, "token_failed"),
                                               (302, {}, "token_failed")])
def test_a_refused_token_fails_and_no_list_is_asked_for(key_file, status, token, code):
    g = Google([], token=token, token_status=status)
    with pytest.raises(base.CollectorError) as failed:
        read(key_file, g)
    assert failed.value.code == code and len(g.sent) == 1


def test_errors_carry_no_key_token_or_note_text(key_file, monkeypatch):
    key = key_file.read_text()

    def leaky(method, url, **kw_):
        raise OSError(f"connection reset while sending {TOKEN} {key} {NOTE_TEXT}")
    with pytest.raises(base.CollectorError) as failed:
        read(key_file, leaky)
    seen = json.dumps(nc.collect("keepworkspace", {}, NOW, reader=_raising(failed.value)).coverage)
    for secret in (TOKEN, NOTE_TEXT, "PRIVATE KEY", CLIENT, MAILBOX, str(key_file)):
        assert secret not in str(failed.value) and secret not in seen
    assert failed.value.code == "network_failed"


def _raising(exc):
    class R:
        declaration = kw.DECLARATION

        def read(self, cfg, now):
            raise exc
    return R()


@pytest.mark.parametrize("mode,write,code", [(0o644, None, "key_not_private"), (0o600, "{}", "key_invalid"),
                                             (0o600, "not json", "key_invalid"), (None, None, "key_missing")])
def test_the_key_file_must_be_a_private_service_account_key(key_file, mode, write, code):
    if write is not None:
        key_file.write_text(write)
    if mode is None:
        key_file.unlink()
    else:
        set_mode(key_file, mode)
    g = Google([{"notes": [note("a")]}])
    with pytest.raises(base.CollectorError) as failed:
        read(key_file, g)
    assert failed.value.code == code and g.sent == []                   # nothing is sent with a bad key


def test_only_the_two_fixed_google_addresses_are_ever_used(key_file):
    sent = []

    def g(method, url, **kw_):
        sent.append((method, url))
        raise AssertionError("not reached")
    for bad in ("https://keep.googleapis.com.invented.example/v1/notes", "http://keep.googleapis.com/v1/notes",
                "https://oauth2.googleapis.com/token?x=1"):
        with pytest.raises(base.CollectorError, match="address_refused"):
            kw._send(g, "GET", bad, None, {}, deadline=NOW.timestamp() + 30, clock=lambda: NOW.timestamp())
    with pytest.raises(base.CollectorError, match="address_refused"):
        kw._send(g, "POST", kw.LIST_URL, b"", {}, deadline=NOW.timestamp() + 30,
                 clock=lambda: NOW.timestamp())                         # a list request is never a POST
    assert sent == []


def test_the_worker_never_runs_without_the_network(monkeypatch, key_file):
    monkeypatch.setenv("RUBY_NO_NETWORK", "1")
    with pytest.raises(base.CollectorError, match="network_off"):
        kw.reader().read({"key_file": str(key_file), "mailbox": MAILBOX}, NOW)


def test_the_worker_process_answers_items_or_a_code_and_nothing_else(key_file, monkeypatch):
    g = Google([{"notes": [note("a")]}])
    monkeypatch.setattr(kw, "_request", g)
    monkeypatch.delenv("HERMES_AGENT_DIR", raising=False)     # the test's own Python already has the packages
    out = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"key_file": str(key_file), "mailbox": MAILBOX,
                                                             "now": NOW.isoformat(), "cfg": {"since_h": 24}})))
    monkeypatch.setattr("sys.stdout", out)
    kw._main()
    got = json.loads(out.getvalue())
    assert [it["id"] for it in got["items"]] == ["notes/a"]
    set_mode(key_file, 0o644)
    out2 = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"key_file": str(key_file), "mailbox": MAILBOX,
                                                             "now": NOW.isoformat(), "cfg": {}})))
    monkeypatch.setattr("sys.stdout", out2)
    kw._main()
    assert json.loads(out2.getvalue()) == {"error": "key_not_private"}


def test_config_checks_the_key_path_and_the_mailbox():
    good = {"notes": {"keepworkspace": {"key_file": KEY_PATH, "mailbox": MAILBOX}}}
    cfg = ccfg.parse(good)
    assert cfg["notes_keepworkspace"]["unmapped_lane"] == "work" and ccfg.enabled(cfg, "notes_keepworkspace")
    for bad in ({"key_file": "relative.json", "mailbox": MAILBOX}, {"key_file": KEY_PATH, "mailbox": "not-an-address"},
                {"key_file": KEY_PATH, "mailbox": MAILBOX, "private_key": "x"},
                {"key_file": KEY_PATH, "mailbox": [MAILBOX, "second@invented.example"]}):
        with pytest.raises(ccfg.ConfigError):
            ccfg.parse({"notes": {"keepworkspace": bad}})
    ccfg.parse({"notes": {"keepworkspace": {"enabled": False}}})       # off needs neither


def test_the_firewall_treats_it_as_a_live_production_source():
    doc = {"notes": {"keepworkspace": {"key_file": KEY_PATH, "mailbox": MAILBOX}},
           "firewall": {"schema": "ruby-firewall/v1", "environment": "production", "strict": True}}
    cfg = ccfg.parse(doc)
    assert cfg["notes_keepworkspace"]["_firewall"]["provenance"] == "production"
    with pytest.raises(ccfg.ConfigError, match="notes_keepworkspace"):
        ccfg.parse({**doc, "firewall": {**doc["firewall"], "environment": "demo"}})


# ---------------------------------------------------------------- Controls setup: path and mailbox only

def test_setup_stores_only_the_path_and_the_mailbox_and_never_reads_the_key(tmp_path, key_file, monkeypatch):
    from ruby import notes_setup as ns
    data = tmp_path / "workspace"
    data.mkdir(mode=0o700)
    import builtins
    real_open, real_read, ino = io.open, os.read, key_file.stat().st_ino

    def guarded(path, *a, **k):
        assert not isinstance(path, (str, os.PathLike)) or os.fspath(path) != str(key_file), "setup read the key"
        return real_open(path, *a, **k)

    def guarded_read(fd, n):
        assert os.fstat(fd).st_ino != ino, "setup read the key"
        return real_read(fd, n)
    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setattr(io, "open", guarded)
    monkeypatch.setattr(os, "read", guarded_read)
    st = ns.status(data)
    app = next(a for a in st["apps"] if a["kind"] == "keepworkspace")
    assert app["location_key"] == "key_file" and app["mailbox"] is None and app["labels"] is False
    pv = ns.preview(data, "keepworkspace", folders={}, unmapped_lane="work", location=str(key_file), mailbox=MAILBOX)
    assert pv["rows"] == [] and pv["no_folder"] == "work" and pv["listed"] is False
    assert "every note counts as work" in pv["how"].lower()
    assert "every person" in pv["allowing"] and MAILBOX in pv["allowing"]
    st = ns.save(data, "keepworkspace", enabled=True, folders={}, unmapped_lane="work", location=str(key_file),
                 mailbox=MAILBOX, revision=st["revision"])
    doc = json.loads((data / "collectors.json").read_text())
    assert doc["notes"]["keepworkspace"] == {"enabled": True, "folders": {}, "unmapped_lane": "work",
                                             "key_file": str(key_file), "mailbox": MAILBOX}
    app = next(a for a in st["apps"] if a["kind"] == "keepworkspace")
    assert app["enabled"] and app["location"] == str(key_file) and app["mailbox"] == MAILBOX
    assert "PRIVATE KEY" not in json.dumps(st)


def test_setup_refuses_a_key_file_others_can_read_and_labels_it_cannot_have(tmp_path, key_file):
    from ruby import notes_setup as ns
    data = tmp_path / "workspace"
    data.mkdir(mode=0o700)
    rev = ns.status(data)["revision"]
    set_mode(key_file, 0o644)
    with pytest.raises(ValueError, match="private"):
        ns.save(data, "keepworkspace", enabled=True, folders={}, unmapped_lane="work", location=str(key_file),
                mailbox=MAILBOX, revision=rev)
    set_mode(key_file, 0o600)
    with pytest.raises(ValueError, match="no labels"):
        ns.preview(data, "keepworkspace", folders={"Family": "personal"}, unmapped_lane="work",
                   location=str(key_file), mailbox=MAILBOX)
    with pytest.raises(ValueError, match="address"):
        ns.preview(data, "keepworkspace", folders={}, unmapped_lane="work", location=str(key_file),
                   mailbox="someone")
    with pytest.raises(ValueError):
        ns.preview(data, "keep", folders={}, unmapped_lane="work", location=str(tmp_path), mailbox=MAILBOX)
    assert not (data / "collectors.json").exists()


def test_controls_explains_which_keep_route_fits():
    from ruby import notes_setup as ns
    assert "personal" in ns.HOW["keep"].lower() and "administrator" in ns.HOW["keep"].lower()
    assert "administrator" in ns.HOW["keepworkspace"].lower() and "takeout" in ns.HOW["keepworkspace"].lower()
