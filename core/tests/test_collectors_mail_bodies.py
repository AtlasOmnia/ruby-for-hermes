"""Mail bodies (spec §4 decision, 2026-11-27): read locally for every lane incl. WORK, cleaned, capped,
marked untrusted, attachments by name/type only, in memory for the tick only — never persisted."""
from __future__ import annotations

import json
from email.message import EmailMessage

import pytest

from collector_helpers import ACCOUNTS, NOW, build_mail_db
from ruby import store, tick
from ruby.collectors import mail, mailbody
from test_collectors_mail import CFG

HTML = """<html><head><style>p{color:red}</style><script>alert(1)</script></head>
<body><p>Hi there,</p><p>Can we move dinner to <b>7pm</b>? &amp; bring the list.</p>
<div>On Sat, Nov 21, 2026 at 9:00 AM Someone &lt;x@y.example&gt; wrote:</div>
<blockquote>old quoted text</blockquote></body></html>"""


def plain_msg(body: str, attach: bool = False) -> bytes:
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = "s", "a@b.example", "c@d.example"
    m.set_content(body)
    if attach:
        m.add_attachment(b"%PDF-1.4 secret bytes", maintype="application", subtype="pdf", filename="report.pdf")
    return bytes(m)


def html_msg(html: str) -> bytes:
    m = EmailMessage()
    m["Subject"] = "s"
    m.set_content("fallback plain")
    m.add_alternative(html, subtype="html")
    return bytes(m)


def emlx(raw: bytes) -> bytes:
    return f"{len(raw)}\n".encode() + raw + b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>'


# ---------- cleaning ----------

def test_emlx_parse_and_plain_cleaning_strips_quotes_and_signature():
    body = ("Thanks, see below.\nCan you confirm Tuesday?\n\n> previous line\n> more quoted\n"
            "-- \nA Person\nPhone 555-0100\n")
    out = mailbody.extract(emlx(plain_msg(body)))
    assert out["text"] == "Thanks, see below. Can you confirm Tuesday?"
    assert out["attachments"] == []


def test_html_to_text_drops_script_style_and_quoted_history():
    out = mailbody.extract(emlx(html_msg(HTML)))
    assert out["text"] == "Hi there, Can we move dinner to 7pm? & bring the list."
    assert "alert" not in out["text"] and "color" not in out["text"] and "old quoted" not in out["text"]


def test_attachments_names_and_types_only():
    out = mailbody.extract(emlx(plain_msg("see attached", attach=True)))
    assert out["attachments"] == [{"name": "report.pdf", "type": "application/pdf"}]
    assert "secret bytes" not in json.dumps(out)


def test_outlook_original_message_marker_and_mobile_signature():
    body = "Approved.\n\nSent from my iPhone\n\n-----Original Message-----\nFrom: x\nold"
    assert mailbody.extract(emlx(plain_msg(body)))["text"] == "Approved."


def test_garbage_is_none_not_exception():
    assert mailbody.extract(b"not an emlx") is None
    assert mailbody.extract(b"") is None


def test_emlx_path_scheme(tmp_path):
    store_dir = tmp_path / "ACC" / "[Gmail].mbox" / "All Mail.mbox" / "STORE-UUID" / "Data" / "5" / "1" / "Messages"
    store_dir.mkdir(parents=True)
    (store_dir / "15180.partial.emlx").write_bytes(b"x")
    loader = mail.EmlxLoader(tmp_path)
    assert loader(15180, "imap://ACC/%5BGmail%5D/All%20Mail") == b"x"
    small = tmp_path / "ACC" / "INBOX.mbox" / "S" / "Data" / "Messages"
    small.mkdir(parents=True)
    (small / "12.emlx").write_bytes(b"y")
    assert loader(12, "imap://ACC/INBOX") == b"y"
    assert loader(99999, "imap://ACC/INBOX") is None


# ---------- collector ----------

@pytest.fixture
def db(tmp_path):
    return build_mail_db(tmp_path / "Envelope Index")


def bodies(rowid, url):
    return {10: emlx(plain_msg("Are you free Saturday at 7?\n> quoted\n")),
            12: emlx(html_msg(HTML)),
            13: emlx(plain_msg("Resident R. fell in room 12; please review the report by 3 PM.", attach=True)),
            }.get(rowid)


def run(db, cfg=CFG, loader=bodies):
    return mail.collect(cfg, NOW, open_index=lambda: mail.connect_ro(db), accounts=lambda u: ACCOUNTS,
                        load_body=loader)


def test_bodies_attached_cleaned_and_marked_untrusted(db):
    r = {x["ref"]: x for x in run(db).records}
    assert r["mail:10"]["body"] == "Are you free Saturday at 7?" and r["mail:10"]["untrusted_content"] is True
    assert r["mail:12"]["body"].startswith("Hi there,")
    assert r["mail:11"]["body"] is None and r["mail:11"]["body_status"] == "unavailable"


def test_work_lane_full_content_in_memory_lane_tagged(db):
    r = {x["ref"]: x for x in run(db).records}
    u = r["mail:13"]
    assert u["lane"] == "work" and u["pointer_only"] is True and u["untrusted_content"] is True
    assert "Resident R. fell" in u["body"] and u["subject"] == "Resident incident follow-up"
    assert u["attachments"] == [{"name": "report.pdf", "type": "application/pdf"}]
    assert u["subject_hash"] and r["mail:14"]["lane"] == "work"


def test_body_caps_per_message_and_per_snapshot(db):
    long = emlx(plain_msg("word " * 5000))
    cfg = {**CFG, "bodies": {"per_message_chars": 100, "total_chars": 250}}
    recs = run(db, cfg, loader=lambda rowid, url: long).records
    lens = [len(x["body"]) for x in recs if x.get("body")]
    assert lens and max(lens) <= 100 and sum(lens) <= 250
    assert any(x.get("body_status") == "budget_exhausted" for x in recs)
    assert any(x.get("body_truncated") for x in recs)


def test_bodies_disabled_by_config(db):
    called = []
    recs = run(db, {**CFG, "bodies": {"enabled": False}}, loader=lambda *a: called.append(a)).records
    assert called == [] and all(x.get("body") is None for x in recs)


def test_body_loader_failure_contained(db):
    def bad(rowid, url):
        raise PermissionError("tcc")
    res = run(db, loader=bad)
    assert res.coverage["ok"] is True and {x["body_status"] for x in res.records} == {"error"}


# ---------- never persisted ----------

def test_body_text_never_persisted_in_ticks_metrics(data_dir, db):
    from test_snapshot import fakes
    (data_dir / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "calendar": {},
                                                          "mail": {}}))
    fns, _ = fakes(mail=lambda cfg, now: run(db))
    from conftest import et
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert rec["decision"] == "ran_noop"
    conn = store.open_store(data_dir)
    dump = json.dumps([dict(r) for t in ("ticks", "candidates", "offers") for r in conn.execute(f"SELECT * FROM {t}")])
    conn.close()
    metrics = (data_dir / "metrics" / "daily.json").read_text()
    for leak in ("Resident R.", "Saturday at 7", "Hi there", "report.pdf", "Resident incident"):
        assert leak not in dump and leak not in metrics
    raw = b"".join(p.read_bytes() for p in data_dir.rglob("*") if p.is_file())
    assert b"Resident R." not in raw and b"Saturday at 7" not in raw
