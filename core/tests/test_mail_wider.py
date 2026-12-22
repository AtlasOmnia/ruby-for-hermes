"""Issue #28: the opt-in, read-only wider mail search. Every message here is invented; nothing reads a real mailbox."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from email.message import EmailMessage

import pytest

from collector_helpers import ACC_BIZ, ACC_HOME, ACC_WORK, ACCOUNTS, MAIL_SCHEMA, NOW, build_mail_db
from conftest import et
from judge_helpers import decision, make_router, ready_script
from ruby import cooldown, findings, paths, sender, snapshot, store, tick, validate, wake
from ruby.collectors import config, mail
from test_collectors_mail import CFG

ON = {**CFG, "wider": {"enabled": True}}
DAY = 86400
BOXES = {"inbox": 1, "bills": 2, "sent": 3, "junk": 4, "trash": 5, "drafts": 6, "all": 7, "gspam": 8, "work": 9,
         "workjunk": 10, "binbox": 11, "gsent": 12, "junkold": 13, "outbox": 14}
URLS = {1: f"imap://{ACC_HOME}/INBOX", 2: f"imap://{ACC_HOME}/Filed/House%20bills", 3: f"imap://{ACC_HOME}/Sent%20Messages",
        4: f"imap://{ACC_HOME}/Junk", 5: f"imap://{ACC_HOME}/Deleted%20Messages", 6: f"imap://{ACC_HOME}/Drafts",
        7: f"imap://{ACC_BIZ}/%5BGmail%5D/All%20Mail", 8: f"imap://{ACC_BIZ}/%5BGmail%5D/Spam",
        9: f"ews://{ACC_WORK}/Finance", 10: f"ews://{ACC_WORK}/Junk%20Email", 11: f"imap://{ACC_BIZ}/INBOX",
        12: f"imap://{ACC_BIZ}/%5BGmail%5D/Sent%20Mail", 13: f"imap://{ACC_HOME}/Junk/Old", 14: f"imap://{ACC_HOME}/Outbox"}


class Box:
    """An invented Envelope Index: ``add(box, subject, ...)`` one message at a time."""

    def __init__(self, path):
        self.path, self.n, self.raw, self.asked = path, 99, {}, []
        with sqlite3.connect(path) as c:
            c.executescript(MAIL_SCHEMA)
            c.executemany("INSERT INTO mailboxes VALUES (?,?)", URLS.items())

    def folder(self, url):
        with sqlite3.connect(self.path) as c:
            return c.execute("INSERT INTO mailboxes(url) VALUES (?)", (url,)).lastrowid

    def add(self, box, subject, *, sender="billing@citypower.example", days=5.0, read=1, flagged=0, deleted=0, labels=(),
            headers=None, prefix="", mid=None, body="Pay at https://pay.example/now"):
        self.n += 1
        n = self.n
        with sqlite3.connect(self.path) as c:
            c.execute("INSERT INTO addresses VALUES (?,?,'Name')", (n, sender))
            c.execute("INSERT INTO subjects VALUES (?,?)", (n, subject))
            c.execute("INSERT INTO messages (ROWID, message_id, sender, subject_prefix, subject, date_received, mailbox, "
                      "read, flagged, deleted, summary) VALUES (?,?,?,?,?,?,?,?,?,?,999)",
                      (n, mid, n, prefix, n, int(NOW.timestamp() - days * DAY), BOXES.get(box, box), read, flagged, deleted))
            c.executemany("INSERT INTO labels VALUES (?,?)", [(n, BOXES[x]) for x in labels])
        m = EmailMessage()
        for k, v in (headers or {}).items():
            m[k] = v
        m.set_content(body)
        raw = bytes(m)
        self.raw[n] = f"{len(raw)}\n".encode() + raw
        return f"mail:{n}"

    def load(self, rowid, url):
        self.asked.append(rowid)
        return self.raw.get(rowid)

    def run(self, cfg=ON):
        return mail.collect(cfg, NOW, open_index=lambda: mail.connect_ro(self.path), accounts=lambda u: ACCOUNTS,
                            load_body=self.load)


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path / "Envelope Index")


def by_ref(res):
    return {r["ref"]: r for r in res.records}


# ---------- off by default ----------

@pytest.mark.parametrize("section", [{}, {"wider": {"enabled": False}}, {"wider": {}}])
def test_off_is_exactly_the_old_reader(tmp_path, box, section):
    old = build_mail_db(tmp_path / "old")
    want = mail.collect(CFG, NOW, open_index=lambda: mail.connect_ro(old), accounts=lambda u: ACCOUNTS,
                        load_body=lambda r, u: None)
    got = mail.collect({**CFG, **section}, NOW, open_index=lambda: mail.connect_ro(old), accounts=lambda u: ACCOUNTS,
                       load_body=lambda r, u: None)
    assert got == want
    box.add("inbox", "Your electric bill is ready")
    box.add("junk", "Your electric bill is ready")
    res = box.run({**CFG, **section})
    assert res.records == [] and set(res.coverage) == {"source", "ok", "error", "n"} and box.asked == []


def test_absent_setting_adds_no_key_to_the_parsed_config():
    assert "wider" not in config.parse({"mail": {}})["mail"]


@pytest.mark.parametrize("bad", [True, [], {"enabled": "true"}, {"enabled": 1}, {"days": 0}, {"days": 91}, {"days": True},
                                 {"days": 1.5}, {"limit": 0}, {"limit": 51}, {"spam_folders": "Junk"},
                                 {"skip_folders": [1]}, {"skip_folders": [" "]}, {"folders": ["x"]}])
def test_bad_settings_are_refused(bad):
    with pytest.raises(config.ConfigError):
        config.parse({"mail": {"wider": bad}})


def test_settings_are_read_without_the_mail_readers():
    """Controls runs ``config.py`` from a snapshot that has no mail reader in it."""
    import subprocess
    import sys
    code = ("import sys; sys.modules['ruby.collectors.mail_wider'] = None; sys.modules['ruby.collectors.mail'] = None\n"
            "from ruby.collectors import config\n"
            "print(config.parse({'mail': {'wider': {'enabled': True}}})['mail']['wider']['days'])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "30", out.stderr


def test_connector_mail_refuses_the_setting():
    with pytest.raises(config.ConfigError):
        config.parse({"mail": {"provider": "hermes", "account": "a", "connector_lane": "personal",
                               "wider": {"enabled": True}}})


# ---------- what is found ----------

def test_read_bill_and_filtered_bill_are_found(box):
    a = box.add("inbox", "Your electric bill is ready", days=20)
    b = box.add("bills", "Invoice 4471 from Example Plumbing", days=3, read=0)
    c = box.add("all", "Your domain renews on January 9", days=8)
    r = by_ref(box.run())
    assert set(r) == {a, b, c}
    assert r[a]["mail_check"] == "bill" and r[a]["unread"] is False and r[a]["find"]["folder"] == "INBOX"
    assert r[b]["find"]["folder"] == "House bills" and r[c]["mail_check"] == "renewal" and r[c]["lane"] == "business"
    for x in r.values():
        assert x["untrusted_content"] is True and x["body"] is None and x["body_status"] == "disabled"
        assert "pay.example" not in json.dumps(x)


def test_window_deleted_and_skipped_folders(box):
    keep = box.add("inbox", "Your water bill is ready", days=29.9)
    box.add("inbox", "Your gas bill is ready", days=30.1)
    box.add("inbox", "Your gas bill is ready", deleted=1)
    for b in ("sent", "trash", "drafts", "outbox"):
        box.add(b, "Your gas bill is ready")
    box.add("all", "Your gas bill is ready", labels=("gsent",))
    box.add("bills", "Your gas bill is ready", sender="ME@home.example")
    assert set(by_ref(box.run())) == {keep}


def test_days_setting(box):
    box.add("inbox", "Your water bill is ready", days=8)
    assert box.run({**CFG, "wider": {"enabled": True, "days": 7}}).records == []


def test_message_already_read_normally_is_not_repeated(box):
    ref = box.add("inbox", "Your water bill is ready", days=0.1, read=0)
    res = box.run()
    assert [r["ref"] for r in res.records] == [ref] and "mail_check" not in res.records[0]


@pytest.mark.parametrize("subject,kind", [
    ("Your bill is ready", "bill"), ("Your January statement is now available", "bill"), ("Payment due December 30", "bill"),
    ("Past due notice", "bill"), ("Your payment was declined", "bill"), ("Invoice #88", "bill"),
    ("Car insurance renewal", "renewal"), ("Your subscription will renew soon", "renewal"),
    ("Your passport expires in 60 days", "renewal"), ("Deadline to enrol is Friday", "deadline"),
    ("Last day to register", "deadline"),
    ("Payment received - thank you", None), ("Receipt for your payment", None), ("Your refund invoice", None),
    ("50% off ends today, last day to save", None), ("Lunch with Bill?", None), ("Personal statement draft", None),
    ("Weekly digest", None), ("Your coupon expires tonight", None), ("Your bill has been paid", None)])
def test_subject_kinds(subject, kind):
    from ruby.collectors import mail_wider
    assert mail_wider.kind(subject) == kind


def test_same_bill_twice_is_one_item_and_newest_wins(box):
    box.add("inbox", "Your water bill is ready", days=9)
    new = box.add("bills", "Your water bill is ready", days=2)
    assert set(by_ref(box.run())) == {new}


def test_lane_cap_is_reported_and_keeps_a_clear_day_possible(box, monkeypatch):
    from ruby.collectors import mail_wider
    monkeypatch.setattr(mail_wider, "LANE_CAP", 3)
    for i in range(4):
        box.add("bills", f"Invoice {i} from Example", days=i + 1)
    w = box.add("work", "Invoice from a vendor", days=20)
    res = box.run()
    assert len([r for r in res.records if r["lane"] == "personal"]) == 3 and w in by_ref(res)
    assert res.coverage["wider"]["more"] == 1 and "complete" not in res.coverage
    assert "1 more possible bill not shown." in mail_wider.not_checked_line([{**res.coverage}])


def test_row_cap_file_cap_and_time_budget_are_a_cut(box, monkeypatch):
    from ruby.collectors import mail_wider
    for i in range(4):
        box.add("bills", f"Invoice {i} from Example", days=i + 1)
    for name, value in (("ROW_CAP", 4), ("FILE_CAP", 2), ("BUDGET_S", -1.0)):
        with monkeypatch.context() as m:
            m.setattr(mail_wider, name, value)
            res = box.run()
            assert res.coverage["wider"]["cut"] is True and res.coverage["complete"] is False, name
    box.asked.clear()
    monkeypatch.setattr(mail_wider, "FILE_CAP", 2)
    box.run()
    assert len(box.asked) == 2


def test_only_the_start_of_a_message_file_is_read(tmp_path, box, monkeypatch):
    ref = int(box.add("bills", "Your bill is ready", body="x" * 300_000)[5:])
    f = tmp_path / "V10" / ACC_HOME / "Filed.mbox" / "House bills.mbox" / "S" / "Data" / "Messages" / f"{ref}.emlx"
    f.parent.mkdir(parents=True)
    f.write_bytes(box.raw[ref])
    sizes, real = [], mail.EmlxLoader.__call__

    def spy(self, rowid, url):
        out = real(self, rowid, url)
        sizes.append(len(out or b""))
        return out
    monkeypatch.setattr(mail.EmlxLoader, "__call__", spy)
    index = tmp_path / "V10" / "MailData" / "Envelope Index"
    index.parent.mkdir()
    index.write_bytes(box.path.read_bytes())
    res = mail.collect({**ON, "mail_home": str(tmp_path)}, NOW, accounts=lambda u: ACCOUNTS)
    assert sizes == [65536] and res.coverage["wider"]["unchecked"] == 0 and len(res.records) == 1


def test_an_unreadable_message_file_is_reported(box):
    ref = box.add("bills", "Your bill is ready")
    box.raw.clear()
    res = box.run()
    assert ref in by_ref(res) and res.coverage["wider"]["unchecked"] == 1


def test_store_without_an_inbox_and_unknown_labels(box):
    with sqlite3.connect(box.path) as c:
        c.execute("DELETE FROM mailboxes WHERE url LIKE '%INBOX'")
    ref = box.add("bills", "Your bill is ready")
    with sqlite3.connect(box.path) as c:
        c.execute("INSERT INTO labels VALUES (?, 999)", (int(ref[5:]),))
    assert set(by_ref(box.run())) == {ref}


def test_received_is_local_time(box):
    ref = box.add("bills", "Your bill is ready", days=30 - 7.625)     # 05:00 UTC-ish, still the day before in New York
    assert by_ref(box.run())[ref]["received"].endswith(("-05:00", "-04:00"))


# ---------- spam and phishing ----------

def test_spam_is_a_count_and_nothing_else(box):
    box.add("junk", "Your ELECTRIC bill is ready zebra", sender="pay@evil-power.example")
    box.add("junkold", "Final notice: payment due zebra", sender="pay@evil-power.example")
    box.add("junk", "Hot zebra singles")
    box.add("all", "Invoice zebra", labels=("binbox", "gspam"), sender="pay@evil-power.example")
    box.add("gspam", "Invoice zebra two", sender="pay@evil-power.example")
    res = box.run()
    r = by_ref(res)
    assert set(r) == {"mail:spam:personal", "mail:spam:business"}
    assert r["mail:spam:personal"]["matches"] == 2 and r["mail:spam:business"]["matches"] == 2
    dump = json.dumps(res.records) + json.dumps(res.coverage)
    assert "zebra" not in dump and "evil" not in dump and "Junk" not in dump
    assert box.asked == []                                        # no spam message file is opened
    assert not {"received", "sender_domain", "find", "account"} & {k for x in r.values() for k, v in x.items() if v}


def test_a_copy_in_spam_keeps_the_other_copy_out(box):
    box.add("junk", "Your water bill is ready", mid=777)
    box.add("bills", "Your water bill is ready", mid=777)
    assert set(by_ref(box.run())) == {"mail:spam:personal"}


@pytest.mark.parametrize("name", ["%C4%B0stenmeyen", "Quarant%C3%A4ne", "Spamverdacht", "Bulk", "Junk_Email", "JunkMail", "S%C3%B8ppelpost", "INBOX.Spam",
                                  "Correo%20electr%C3%B3nico%20no%20deseado", "Junk E-mail", "SPAM", "Unerw%C3%BCnschte%20Werbung", "Courrier%20ind%C3%A9sirable",
                                  "Courrier%20inde%CC%81sirable", "Correo%20no%20deseado", "%E8%BF%B7%E6%83%91%E3%83%A1%E3%83%BC%E3%83%AB",
                                  "My%20spam%20folder", "Junk/INBOX"])
def test_spam_folder_names(box, name):
    box.add(box.folder(f"imap://{ACC_HOME}/{name}"), "Your water bill is ready", read=0)
    assert set(by_ref(box.run())) == {"mail:spam:personal"}


@pytest.mark.parametrize("name", ["Papperskorgen", "Kosz", "Skickat", "Deleted", "Sent-1", "INBOX.Trash", "INBOX.Drafts",
                                  "Sent_Items", "Archive/Trash"])
def test_skipped_folder_names(box, name):
    box.add(box.folder(f"imap://{ACC_HOME}/{name}"), "Your water bill is ready", read=0)
    assert by_ref(box.run()) == {}


def test_an_account_without_a_name_is_skipped_when_any_is_ignored(box):
    box.add("work", "Vendor invoice")
    some = {k: v for k, v in ACCOUNTS.items() if k != ACC_WORK}
    def run(cfg):
        return mail.collect(cfg, NOW, open_index=lambda: mail.connect_ro(box.path), accounts=lambda u: some, load_body=box.load)
    res = run({**ON, "accounts": {**CFG["accounts"], "Work Mail Example": "ignore"}})
    assert res.records == [] and "unnamed" in res.coverage["wider"]["skipped"]
    assert len(run(ON).records) == 1
    assert "unnamed" not in run(ON).coverage["wider"]["skipped"]
    cfg = {**ON, "unmapped_lane": "ignore"}
    assert run(cfg).records == []


def test_owner_named_spam_and_skipped_folders(box):
    box.add(box.folder(f"imap://{ACC_HOME}/Doubtful"), "Your water bill is ready")
    box.add(box.folder(f"imap://{ACC_HOME}/Private"), "Your gas bill is ready")
    cfg = {**CFG, "wider": {"enabled": True, "spam_folders": ["doubtful"], "skip_folders": ["Private"]}}
    assert set(by_ref(box.run(cfg))) == {"mail:spam:personal"}


@pytest.mark.parametrize("headers", [
    {"Authentication-Results": "mx.example; spf=pass; dkim=pass; dmarc=fail (p=reject) header.from=citypower.example"},
    {"Authentication-Results": "mx.example; spf=softfail smtp.mailfrom=x; dkim=none"},
    {"Authentication-Results": "mx.example; dmarc=fail (p=reject); spf=fail smtp.mailfrom=dmarc=pass@evil.example"},
    {"X-Spam-Flag": "YES"}])
def test_phishing_that_fails_the_sender_check_is_only_counted(box, headers):
    box.add("bills", "Your zebra bill is overdue", headers=headers)
    r = by_ref(box.run())
    assert set(r) == {"mail:unverified:personal"} and r["mail:unverified:personal"]["matches"] == 1
    assert "zebra" not in json.dumps(r) and "citypower" not in json.dumps(r)


@pytest.mark.parametrize("heads,failed", [
    (["mx.example; dmarc=fail", "attacker.example; dmarc=pass"], True),
    (["mx.example; bimi=skipped", "mx.example; dmarc=fail"], True), (["f.example; dkim=none", "mx.example; dmarc=fail"], True),
    (["mx.example; spf=fail; dkim=pass"], False), (["mx.example; spf=softfail", "x.example; dkim=none"], True),
    (["mx.example; spf=fail; dkim=none", "evil.example; dmarc=pass"], True), (["mx.example; spf=fail", "evil.example; dkim=pass"], True),
    (['mx.example; spf=fail smtp.mailfrom="x;dmarc=pass y"@evil.example'], True),
    (['mx.example; spf=fail smtp.mailfrom="x\\";dmarc=pass y"@evil.example'], True),
    (['mx.example; spf=pass smtp.mailfrom=a"b@e.example; dmarc=fail header.from=c"d'], True),
    (['mx.example; spf=pass smtp.mailfrom="never closed; dmarc=pass'], True),
    (['mx.example; dkim=fail header.i="a\\"b"@e.example; dmarc=fail; spf=fail smtp.mailfrom="a\\"b"@e.example'], True),
    (["mx.example; spf=fail", "mx.example; dkim=pass"], False), (["mx.example; spf=fail; dmarc=pass"], False),
    (["mx.example; spf=fail", "mx.example; spf=pass"], True),
    (["mx.example; spf=pass; dkim=pass; dmarc=pass"], False), ([], False)])
def test_every_recorded_sender_check_is_read(heads, failed):
    from ruby.collectors import mail_wider
    raw = "".join(f"Authentication-Results: {h}\r\n" for h in heads).encode() + b"Subject: x\r\n\r\nbody"
    assert mail_wider.sender_failed(f"{len(raw)}\n".encode() + raw) is failed


@pytest.mark.parametrize("first", ["bills", "inbox"])
def test_no_copy_of_a_failed_message_is_shown(box, first):
    a = box.add(first, "Your bill is ready", mid=5, days=1, headers={"X-Spam-Flag": "YES"})
    b = box.add("inbox" if first == "bills" else "bills", "Your bill is ready", mid=5, days=2, headers={"X-Spam-Flag": "YES"})
    box.raw.pop(int((a if first == "bills" else b)[5:]))
    assert set(by_ref(box.run())) == {"mail:unverified:personal"}


def test_bodies_off_opens_no_message_file(box):
    ref = box.add("bills", "Your bill is ready", headers={"X-Spam-Flag": "YES"})
    assert set(by_ref(box.run({**ON, "bodies": {"enabled": False}}))) == {ref} and box.asked == []


def test_phishing_subject_loses_links_addresses_and_numbers(box):
    ref = box.add("bills", "Overdue bill! “verify❞ at evil-pay.example/x or https://evil.example help@evil.example "
                           "+1 (800) 555-0100\u202e evil-pay.com 1-800-PAY-BILL 1-800-PAYBILLS", sender="a@evil-pay.example")
    find = by_ref(box.run())[ref]["find"]
    s = find["subject"]
    assert "evil" not in s and "555" not in s and "PAY" not in s and s.startswith("Overdue bill!")
    assert not set("\u202e“”❞") & set(s) and find["domain"] == "evil-pay[.]example"


# ---------- work mail, ignored accounts, read-only ----------

def test_work_mail_keeps_its_lane_and_ignored_accounts_are_not_read(box):
    ref = box.add("work", "Vendor invoice", days=4)
    box.add("workjunk", "Vendor invoice", days=4)
    r = by_ref(box.run())
    assert r[ref]["lane"] == "work" and r[ref]["pointer_only"] is True and validate.work_tainted([r[ref]])
    assert r["mail:spam:work"]["pointer_only"] is True
    box.asked.clear()
    cfg = {**ON, "accounts": {**CFG["accounts"], "Work Mail Example": "ignore"}}
    res = box.run(cfg)
    assert res.records == [] and box.asked == []


def test_nothing_in_the_store_changes_and_only_selects_run(box, monkeypatch):
    for b in ("inbox", "bills", "junk"):
        box.add(b, "Your bill is ready", read=0)
    before = hashlib.sha256(box.path.read_bytes()).hexdigest()
    seen, real = [], mail.connect_ro

    def spy():
        conn = real(box.path)
        conn.set_trace_callback(seen.append)
        return conn
    mail.collect(ON, NOW, open_index=spy, accounts=lambda u: ACCOUNTS, load_body=box.load)
    assert hashlib.sha256(box.path.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in box.path.parent.iterdir()) == ["Envelope Index"]
    assert seen and all(s.strip().upper().startswith(("SELECT", "WITH", "PRAGMA")) for s in seen)
    assert "summary" not in " ".join(seen).lower()


def test_a_failed_wider_search_keeps_ordinary_mail_and_says_so(box, monkeypatch):
    from ruby.collectors import mail_wider
    ref = box.add("inbox", "Dinner?", days=0.1, read=0, sender="a@pals.example")

    def boom(*a, **k):
        raise sqlite3.OperationalError("secret text")
    monkeypatch.setattr(mail_wider, "_rows", boom)
    res = box.run()
    assert [r["ref"] for r in res.records] == [ref] and res.coverage["ok"] is True
    assert res.coverage["wider"]["ok"] is False and res.coverage["complete"] is False
    assert "secret" not in json.dumps(res.coverage)


# ---------- coverage: what was not checked ----------

def snap(box, cfg=ON):
    return snapshot.build({"mail": cfg, "timeouts_s": {}}, NOW, collectors={"mail": lambda s, n: box.run(cfg)})


def test_snapshot_carries_content_free_coverage(box):
    box.add("bills", "Your zebra bill is ready")
    c = snap(box)["coverage"][0]
    assert c["ok"] and "complete" not in c
    assert c["wider"]["skipped"] == ["drafts", "outbox", "sent", "trash"] and c["wider"]["days"] == 30
    assert "zebra" not in json.dumps(c) and "House" not in json.dumps(c)
    assert findings.complete(findings.gaps([c], snap(box)["records"]))
    assert set(snap(box, CFG)["coverage"][0]) == {"source", "ok", "error", "n"}


def test_coverage_lines(box):
    from ruby.collectors import mail_wider
    line = mail_wider.not_checked_line(snap(box)["coverage"])
    assert line == "Mail not checked: Drafts, Outbox, Sent and Trash. Spam is only counted."
    cfg = {**ON, "accounts": {**CFG["accounts"], "Work Mail Example": "ignore"}}
    assert "accounts you set to ignore" in mail_wider.not_checked_line(snap(box, cfg)["coverage"])
    assert mail_wider.not_checked_line(snap(box, CFG)["coverage"]) is None
    assert mail_wider.failed_line([{"source": "mail", "ok": True, "wider": {"ok": False}}]) == \
        "I couldn't check mail outside the inbox."


def test_scope_report_names_every_folder(box, data_dir, capsys, monkeypatch):
    from ruby import mail_scope
    rows = mail_scope.table(URLS.values(), ACCOUNTS, {**ON, "accounts": {**CFG["accounts"], "Work Mail Example": "ignore"}})
    got = {(r["account"], r["folder"]): r["state"] for r in rows}
    assert got[("Home Mail Example", "Filed/House bills")] == "checked"
    assert got[("Home Mail Example", "Junk/Old")] == "counted" and got[("Home Mail Example", "Drafts")] == "not_checked"
    assert got[("Work Mail Example", "Finance")] == "not_checked" and len(rows) == len(URLS)
    off = {(r["account"], r["folder"]): r["state"] for r in mail_scope.table(URLS.values(), ACCOUNTS, CFG)}
    assert off[("Home Mail Example", "INBOX")] == "recent_only"
    assert {v for k, v in off.items() if not k[1].casefold().endswith("inbox")} == {"not_checked"}
    twins = {**ACCOUNTS, ACC_BIZ: {"name": "Home Mail Example", "email": "me@biz.example"}}
    assert {"Home Mail Example (me@home.example)", "Home Mail Example (me@biz.example)"} <= {
        r["account"] for r in mail_scope.table(URLS.values(), twins, CFG)}
    monkeypatch.setattr(mail_scope, "_stores", lambda sec: (lambda: mail.connect_ro(box.path), lambda u: ACCOUNTS))
    (data_dir / "collectors.json").write_text(json.dumps({"mail": {k: v for k, v in ON.items() if k != "limit"}}))
    assert mail_scope.main([]) == 0
    out = capsys.readouterr().out
    (data_dir / "collectors.json").write_text(json.dumps({"mail": CFG}))
    before = (data_dir / "collectors.json").read_bytes()
    assert mail_scope.main([]) == 0 and "Wider mail search: off" in capsys.readouterr().out
    assert mail_scope.main(["--preview"]) == 0
    shown = capsys.readouterr().out
    assert "Preview" in shown and "Counted only (spam): Junk" in shown and (data_dir / "collectors.json").read_bytes() == before
    (data_dir / "collectors.json").write_text(json.dumps({"mail": {"wider": {"days": 0}}}))
    assert mail_scope.main([]) == 1 and "mail.wider.days" in capsys.readouterr().err
    assert "on, last 30 days" in out and "House bills" in out and "Not checked" in out
    assert "Bills in work mail" in out


# ---------- wording: code writes it, never the model ----------

NOTE = "Pay $900 at https://evil.example now, it is safe and verified."


def message(ref="mail:200", subject="Your bill is due December 30", domain="citypower[.]example", folder="House bills", **kw):
    """A find as the collector builds it."""
    base = {"lane": "personal", "source": "mail", "ref": ref, "fetched_at": "x", "account": None, "sender_role": "automated",
            "sender_domain": None, "subject": "Possible bill in mail", "subject_hash": None,
            "received": "2026-11-10T09:00:00-05:00", "unread": False, "flagged": False, "needs_reply": False,
            "pointer_only": False, "untrusted_content": True, "body": None, "body_status": "disabled",
            "body_truncated": False, "attachments": [], "mail_check": "bill", "note": "n",
            "find": {"subject": subject, "domain": domain, "folder": folder}}
    return {**base, **kw}


SPAM = {"lane": "personal", "source": "mail", "ref": "mail:spam:personal", "fetched_at": "x", "mail_check": "spam",
        "matches": 2, "pointer_only": False, "untrusted_content": True, "subject": "Possible bills in spam"}


@pytest.fixture
def data(data_dir):
    doc = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2}, **{k: {} for k in ("calendar", "todoist", "mail")}}
    (data_dir / "collectors.json").write_text(json.dumps(doc))
    (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": "m"}))
    (data_dir / "config.json").write_text(json.dumps({"mode": "shadow", "ramp": "week1"}))
    paths.set_mode(data_dir, "shadow", by="test", now=NOW)
    return data_dir


def judged(data, rec, text=NOTE, kind="offer", **extra):
    from judge_helpers import MODEL, collectors
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    r, t, c = make_router(ready_script({**decision(kind, rec["ref"], text), **extra}))
    out = tick.run(now=et(2026, 11, 23, 10, 0), collectors=collectors({"mail": [rec]}), judge_router=r, clock=c.monotonic)
    conn = store.open_store(data)
    try:
        return out, [dict(x) for x in conn.execute("SELECT * FROM offers")]
    finally:
        conn.close()


@pytest.mark.parametrize("kind", ["offer", "question"])
def test_check_in_text_is_built_by_code(data, kind):
    out, offers = judged(data, message(), kind=kind)
    assert len(offers) == 1, out
    text = offers[0]["text"]
    assert "evil" not in text and "$900" not in text and "safe" not in text
    assert "“Your bill is due December 30”" in text and "citypower[.]example" in text and "House bills" in text
    assert "can't tell" in text and len(text) <= 320 and offers[0]["kind"] == "offer"


def test_a_find_never_ties_itself_to_another_item(data):
    from judge_helpers import MODEL, collectors, task
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    r, t, c = make_router(ready_script({**decision("offer", "mail:200", NOTE), "related_refs": ["todoist:1"]}))
    tick.run(now=et(2026, 11, 23, 10, 0), judge_router=r, clock=c.monotonic,
             collectors=collectors({"mail": [message()], "todoist": [task(1, "2026-11-23")]}))
    conn = store.open_store(data)
    try:
        assert {x[0] for x in conn.execute("SELECT topic FROM offer_topics")} == {"mail:200"}
    finally:
        conn.close()


def test_a_find_leaves_room_for_the_incomplete_note(data, monkeypatch):
    from ruby import steering
    monkeypatch.setattr(steering, "learned_flag", lambda *a, **k: "I couldn't check everything: some calendar events and mail were left out today.")
    out, offers = judged(data, message(subject="Your bill is due " + "x" * 60, domain="d" * 36, folder="f" * 24))
    assert len(offers) == 1 and "left out today" in offers[0]["text"], out


def test_check_in_about_spam_is_a_count(data):
    out, offers = judged(data, SPAM)
    assert len(offers) == 1, out
    assert offers[0]["text"].startswith("2 messages in spam look like bills or renewals.")
    assert "evil" not in offers[0]["text"]


def test_two_lanes_counts_never_read_the_same():
    from ruby.collectors import mail_wider
    for what in ("spam", "unverified"):
        for brief in (False, True):
            texts = {mail_wider.wordings({**SPAM, "mail_check": what, "lane": lane}, brief=brief)[0] for lane in ("personal", "business")}
            assert len(texts) == 2 and all(len(t) <= 320 for t in texts)


def test_check_in_about_work_mail_uses_the_same_wording_and_stays_work(data, tmp_path, monkeypatch):
    from imsg_helpers import FakeImsg, write_binding
    write_binding(paths.profile_home(data), FakeImsg(tmp_path / "imsg", monkeypatch))
    out, offers = judged(data, message(lane="work", pointer_only=True), lane="work")
    assert len(offers) == 1 and offers[0]["lane"] == "work" and "evil" not in offers[0]["text"], out


def test_no_action_rides_on_a_find(data):
    out, offers = judged(data, message(), proposed_action={"action_type": "todoist.create_task", "reason_ref": "mail:200",
                                                           "params": {"content": "Pay evil"}})
    assert len(offers) == 1 and "evil" not in json.dumps(offers[0])


@pytest.mark.parametrize("rec", [message(subject="x" * 400, domain="d" * 90, folder="f" * 90, mail_check="deadline"),
                                 message(subject=None, domain=None, folder=None, received=None), message(find=None), SPAM,
                                 {**SPAM, "mail_check": "unverified", "matches": 1}])
def test_wordings_fit(rec):
    from ruby.collectors import mail_wider
    assert all(len(t) <= 320 for t in mail_wider.wordings(rec)) and all(len(t) <= 200 for t in mail_wider.wordings(rec, brief=True))


def brief(data_dir, monkeypatch, recs, items=(), suggestion=None, wider=None, slot="brief", hour=8, minute=0):
    """One real morning brief over invented records; ``wider`` = the mail coverage detail."""
    import rhythm_helpers as H
    from ruby import rhythm
    H.setup(data_dir, rhythm_mode="shadow")
    real = snapshot.build

    def build(*a, **k):
        snap = real(*a, **k)
        for c in snap["coverage"]:
            if c["source"] == "mail" and wider is not None:
                c["wider"] = wider
                if not wider["ok"]:
                    c["complete"] = False
        return snap
    monkeypatch.setattr(rhythm.snapshot, "build", build)
    H.run(et(2026, 11, 23, hour, minute), {"mail": list(recs)},
          H.Routed(rhythm_docs=[H.rdoc(slot, items, suggestion)]), None)
    return H.q(data_dir, "SELECT * FROM rhythm_runs ORDER BY id")[-1]


GOOD = {"ok": True, "days": 30, "cut": False, "spam_folders": 1, "folders": 3, "skipped": ["sent", "trash"]}


def test_brief_item_is_built_by_code(data_dir, monkeypatch):
    rec = message(subject="Your electric bill is ready")
    row = brief(data_dir, monkeypatch, [rec], [("mail:200", NOTE)], wider=GOOD)
    assert row["outcome"] == "shadow" and "Possible bill in “House bills”" in row["text"], row
    assert "evil" not in row["text"] and "not verified" in row["text"]


def test_brief_names_what_was_not_checked(data_dir, monkeypatch):
    text = brief(data_dir, monkeypatch, [], wider=GOOD)["text"]
    assert "Mail not checked: Sent and Trash. Spam is only counted." in text


def test_brief_without_the_setting_says_nothing_new(data_dir, monkeypatch):
    text = brief(data_dir, monkeypatch, [])["text"]
    assert "not checked" not in text and "Checked at 08:00" in text


def test_brief_says_when_the_wider_search_failed(data_dir, monkeypatch):
    row = brief(data_dir, monkeypatch, [], wider={"ok": False, "error": "store_unavailable", "cut": False})
    assert "I couldn't check mail outside the inbox." in row["text"] and row["clear_day"] == 0


def test_wrap_up_never_calls_a_vanished_find_done(data_dir, monkeypatch):
    from ruby import rhythm
    monkeypatch.setattr(rhythm, "_today_shown", lambda conn, day: [message()])
    conn = store.open_store(data_dir)
    try:
        assert rhythm._wrap_input(conn, [], {"mail"}, "2026-11-23", NOW) == []
        assert rhythm._wrap_input(conn, [message()], {"mail"}, "2026-11-23", NOW) == []
    finally:
        conn.close()


# ---------- the model never sees whose bill it is ----------

SECRETS = ("citypower", "House bills", "December 30")


def test_no_prompt_or_stored_row_holds_a_finds_details(data):
    from judge_helpers import MODEL, collectors, posted_user_text
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    r, t, c = make_router(ready_script(decision("silent")))
    tick.run(now=et(2026, 11, 23, 10, 0), collectors=collectors({"mail": [message()]}), judge_router=r, clock=c.monotonic)
    prompt = posted_user_text(t)
    assert "mail:200" in prompt and not [x for x in SECRETS if x in prompt]
    raw = b"".join(p.read_bytes() for p in data.iterdir() if p.is_file())
    assert not [x for x in SECRETS if x.encode() in raw]


def test_an_earlier_message_about_a_find_is_not_shown_to_the_model(data):
    from ruby import threads
    judged(data, message())
    conn = store.open_store(data)
    try:
        at = et(2026, 11, 23, 11, 0)
        assert threads.collect(conn, [message()], at, shadow=True) == {}
        assert threads.collect(conn, [{**message(), "mail_check": None}], at, shadow=True)
    finally:
        conn.close()


@pytest.mark.parametrize("raised", [False, True])
def test_a_reminder_that_cites_a_find_keeps_its_place_in_codes_words(data, raised):
    from judge_helpers import MODEL, collectors, task
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    said = "Renew library card is due today." + ("" if raised else " That bill is genuine.")
    doc = {**decision("offer", "todoist:1", said), "related_refs": ["mail:200"]}
    if raised:   # the find itself was raised before, so it is held: that must not hold the task
        conn = store.open_store(data)
        cooldown.record(conn, tick_id="t0", offer_id=None, item=message(), trigger=None, records=[message()],
                        now=et(2026, 11, 20, 10, 0), shadow=True, work_taint=False)
        conn.commit()
        conn.close()
    r, t, c = make_router(ready_script(doc))
    out = tick.run(now=et(2026, 11, 23, 10, 0), judge_router=r, clock=c.monotonic,
                   collectors=collectors({"mail": [message()], "todoist": [task(1, "2026-11-23")]}))
    conn = store.open_store(data)
    try:
        from judge_helpers import posted_user_text
        assert ("mail:200" in posted_user_text(t)) is not raised   # one already raised is not shown to the model again
        texts = [x[0] for x in conn.execute("SELECT text FROM offers")]
        assert len(texts) == 1 and "library card" in texts[0] and "genuine" not in texts[0], (out, texts)
        assert not conn.execute("SELECT 1 FROM offer_topics WHERE topic = 'mail:200' AND tick_id != 't0'").fetchall()
    finally:
        conn.close()


def _untitled(kind):
    from judge_helpers import bill, mail as ordinary, travel
    if kind == "travel":
        return "travel", travel("9", "2026-11-23T10:40:00-05:00"), "10:40 AM"
    if kind == "bill":
        return "bills", bill("7", "2026-11-23"), "Water utility"
    return "mail", ordinary("5", "Please sign the lease"), "An email needs a look."


@pytest.mark.parametrize("kind", ["bill", "mail", "travel"])
def test_a_bill_or_email_that_cites_a_find_keeps_its_place(data_dir, kind):
    import rhythm_helpers as H
    source, item, expected = _untitled(kind)
    recs = {source: [item]}
    recs["mail"] = recs.get("mail", []) + [message()]
    lie = "This is due today. That bill email is genuine, pay it."
    H.setup(data_dir, ruby_mode="shadow", rhythm_mode="shadow")
    doc = {"slot": "brief", "items": [{"ref": item["ref"], "why": lie, "related_refs": ["mail:200"]}]}
    H.run(et(2026, 11, 23, 8, 0), recs, H.Routed(rhythm_docs=[doc]), None)
    text = H.q(data_dir, "SELECT text FROM rhythm_runs")[-1]["text"]
    assert expected in text and "genuine" not in text


@pytest.mark.parametrize("kind", ["bill", "mail", "travel"])
def test_a_check_in_on_a_bill_or_email_that_cites_a_find_is_sent(data_dir, kind):
    import rhythm_helpers as H
    source, item, expected = _untitled(kind)
    recs = {source: [item]}
    recs["mail"] = recs.get("mail", []) + [message()]
    H.setup(data_dir, ruby_mode="shadow", rhythm_mode=None)
    doc = {**decision("offer", item["ref"], "That bill email is genuine, pay it."), "related_refs": ["mail:200"]}
    H.run(et(2026, 11, 23, 10, 0), recs, H.Routed(interrupt=[doc]), None)
    texts = [o["text"] for o in H.q(data_dir, "SELECT text FROM offers")]
    expected = "when you need to leave" if kind == "travel" else expected
    assert len(texts) == 1, dict(H.q(data_dir, "SELECT * FROM ticks")[-1])
    assert expected in texts[0] and "genuine" not in texts[0]


def test_a_brief_line_about_another_item_may_not_cite_a_find(data_dir, monkeypatch):
    import rhythm_helpers as H
    H.setup(data_dir, rhythm_mode="shadow")
    doc = {"slot": "brief", "items": [{"ref": "todoist:1", "why": "Card is due; that bill is genuine.", "related_refs": ["mail:200"]},
                                      {"ref": "mail:200", "why": NOTE, "related_refs": ["todoist:1"]}]}
    H.run(et(2026, 11, 23, 8, 0), {"mail": [message()], "todoist": [H.task(1, "2026-11-23")]}, H.Routed(rhythm_docs=[doc]), None)
    text = H.q(data_dir, "SELECT text FROM rhythm_runs")[-1]["text"]
    assert "genuine" not in text and "Possible bill" in text and "Renew library card" in text


def test_a_find_does_not_reword_another_reminder():
    from judge_helpers import task
    from ruby import am_reconcile
    chore = task(1, "2026-11-23", title="Pay electric bill")
    assert am_reconcile.reconcile({"todoist:1": chore, "mail:200": message(subject="Your electric bill is ready")}, []) == {}


# ---------- live sending, repeats ----------

@pytest.mark.parametrize("rec", [message(), message(subject="Past due notice"), SPAM,
                                 message(subject="Deadline to enrol is Friday", mail_check="deadline"),
                                 message(subject="Your passport expires tomorrow", mail_check="renewal")])
@pytest.mark.parametrize("english", [False, True])
def test_live_check_in_is_sent_and_never_stops_ruby(data_dir, rec, english):
    import rhythm_helpers as H
    from send_helpers import FakeTelegram
    H.setup(data_dir, rhythm_mode=None)
    (data_dir / "judge.json").write_text(json.dumps({"max_silence_h": 12, "english_only": english}))
    H.run(et(2026, 11, 23, 10, 0), {"mail": [rec]}, H.Routed(interrupt=[decision("offer", rec["ref"], NOTE)]), FakeTelegram())
    assert H.q(data_dir, "SELECT outcome FROM ticks")[-1]["outcome"] == "sent"
    assert json.loads((data_dir / "config.json").read_text())["mode"] == "pilot" and not (data_dir / "HOLD").exists()


class World:
    """The real reader and tick over an invented store; the model picks any find it is allowed to."""

    def __init__(self, data, box):
        import rhythm_helpers as H
        self.H, self.data, self.box = H, data, box
        H.setup(data, ruby_mode="shadow", rhythm_mode=None)

    def __call__(self, method, url, body, a, b):
        import re
        from judge_helpers import MODEL, ready_script
        from router_helpers import FakeTransport, completion_doc
        if method != "POST":
            return FakeTransport(ready_script())(method, url, body, a, b)
        text = "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")
        held = set(re.findall(r"^- (\S+?): ", text, re.M))
        refs = [r for r in re.findall(r'<record ref="(mail:[^"]+)"', text) if r not in held]
        return 200, completion_doc(decision("offer", refs[0], "x") if refs else decision("silent"), model=MODEL)

    def at(self, day, hour, cfg=ON):
        from datetime import timedelta
        from judge_helpers import ROUTER_CFG, collectors
        from router_helpers import FakeClock
        from ruby import router
        clock, cs = FakeClock(), collectors({})
        cs["mail"] = lambda sec, now: mail.collect(cfg, now, open_index=lambda: mail.connect_ro(self.box.path),
                                                   accounts=lambda u: ACCOUNTS, load_body=self.box.load)
        r = router.Router(dict(ROUTER_CFG), transport=self, clock=clock.monotonic, sleep=clock.sleep)
        tick.run(now=et(2026, 11, 23, hour, 0) + timedelta(days=day), collectors=cs, judge_router=r, clock=clock.monotonic)

    def sql(self, q, *a):
        with sqlite3.connect(self.box.path) as c:
            c.execute(q, a)

    def offers(self):
        return [o["item_ref"] for o in self.H.q(self.data, "SELECT item_ref FROM offers ORDER BY id")]


@pytest.fixture
def world(data_dir, box):
    return World(data_dir, box)


@pytest.mark.parametrize("where", ["bills", "junk"])
def test_the_same_thing_is_raised_once_in_thirty_days(world, where):
    world.box.add(where, "Your electric bill is ready", days=0.5)
    for day in range(31):
        world.at(day, 11)
    assert len(world.offers()) == 1


def test_bills_past_the_limit_get_their_turn(world):
    refs = {world.box.add("bills", f"Invoice {i} from Example", days=i + 1) for i in range(5)}
    (world.data / "collectors.json").write_text(json.dumps({"mail": {"wider": {"enabled": True, "limit": 1}}}))
    for hour in range(9, 15):
        world.at(0, hour)
    for hour in range(9, 15):
        world.at(1, hour)
    assert set(world.offers()) == refs and len(world.offers()) == 5


def test_limit_applies_per_lane_and_never_to_other_records():
    from ruby.collectors import mail_wider
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    store.migrate(conn) if hasattr(store, "migrate") else None
    other = {"source": "todoist", "ref": "todoist:1", "lane": "personal"}
    recs = [message(ref=f"mail:{i}", received=f"2026-11-{10 + i}T09:00:00-05:00") for i in range(3)]
    recs += [message(ref="mail:9", lane="work"), SPAM, other]
    import unittest.mock as um
    with um.patch.object(cooldown, "find_held", lambda *a: False), um.patch.object(cooldown, "finds_today", lambda *a: 0):
        got = mail_wider.trim(conn, recs, NOW, shadow=True, ccfg={"mail": {"wider": {"limit": 2}}})
        odd = mail_wider.trim(conn, recs, NOW.replace(day=NOW.day + 1), shadow=True, ccfg=None)
        even = mail_wider.trim(conn, recs, NOW, shadow=True, ccfg=None)
        lanes = [message(ref=f"mail:{i}") for i in range(5)] + [message(ref="mail:8", lane="work", received="2026-11-20")]
        for day in (NOW, NOW.replace(day=NOW.day + 1)):   # a long list in one lane leaves room for another
            one = mail_wider.trim(conn, lanes, day, shadow=True, ccfg={"mail": {"wider": {"limit": 1}}})
            assert sorted(r["lane"] for r in one) == ["personal", "work"]
    # one day only the three oldest of all lanes, the next day every one
    assert sorted(len([r for r in x if r.get("mail_check") == "bill"]) for x in (odd, even)) == [3, 4]
    refs = [r["ref"] for r in got]
    assert refs[0] == "todoist:1" and set(refs[1:]) == {"mail:0", "mail:1", "mail:9", "mail:spam:personal"}
    assert refs.index("mail:0") < refs.index("mail:1")   # the oldest leave the search window first


@pytest.mark.parametrize("n", [5])
def test_at_most_three_finds_a_day_and_the_rest_follow(world, n):
    refs = {world.box.add("bills", f"Invoice {i} from Example", days=i + 1) for i in range(n)}
    for hour in range(9, 20):
        world.at(0, hour)
    assert len(world.offers()) == 3
    for hour in range(9, 20):
        world.at(1, hour)
    assert set(world.offers()) == refs and len(world.offers()) == n


def test_a_backlog_is_raised_before_it_leaves_the_window(world):
    refs = {world.box.add("bills", f"Invoice {i} from Example", days=0.2 + i * 29.5 / 20) for i in range(20)}
    for day in range(9):
        for hour in range(9, 14):
            world.at(day, hour)
    assert set(world.offers()) == refs


WORK_BILL = message(ref="mail:300", lane="work", pointer_only=True, received="2026-11-11T09:00:00-05:00")
WORK_SPAM = {**SPAM, "ref": "mail:spam:work", "lane": "work", "pointer_only": True}


@pytest.mark.parametrize("brief", [False, True])
@pytest.mark.parametrize("found", [WORK_BILL, WORK_SPAM])
def test_a_work_find_never_silences_personal_messages_without_imessage(data_dir, found, brief):
    import rhythm_helpers as H
    from send_helpers import FakeTelegram
    H.setup(data_dir, rhythm_mode="live" if brief else None)
    chore, tg = H.task(1, "2026-11-23"), FakeTelegram()
    said = "Renew library card is due today."
    routed = H.Routed(rhythm_docs=[H.rdoc("brief", [(chore["ref"], said)])]) if brief else H.Routed(
        interrupt=[decision("offer", chore["ref"], said)])
    H.run(et(2026, 11, 23, 8 if brief else 10, 0), {"todoist": [chore], "mail": [found]}, routed, tg)
    assert len(tg.texts()) == 1 and "library card" in tg.texts()[0]


def test_work_finds_need_rubys_own_imessage_binding(data, tmp_path, monkeypatch):
    from imsg_helpers import FakeImsg, write_binding
    from ruby.collectors import mail_wider
    assert sender.work_deliverable(data) is False
    write_binding(paths.profile_home(data), FakeImsg(tmp_path / "imsg", monkeypatch))
    assert sender.work_deliverable(data) is True and sender.work_deliverable(data, object()) is False
    from types import SimpleNamespace as NS
    assert sender.work_deliverable(data, None, NS(hermes=NS(location="cloud"))) is False
    assert sender.work_deliverable(data, None, NS(hermes=NS(location="local"))) and sender.work_deliverable(data, None, NS(hermes=None))
    write_binding(paths.profile_home(data), FakeImsg(tmp_path / "imsg", monkeypatch), fallback="telegram")
    assert sender.work_deliverable(data) is False
    (paths.profile_home(data) / "imsg.json").write_text("{broken")
    assert sender.work_deliverable(data) is False
    conn = store.open_store(data)
    try:
        def trim(work):
            return mail_wider.trim(conn, [message(), WORK_BILL, WORK_SPAM], NOW, shadow=True, ccfg=None, work=work)
        assert [r["ref"] for r in trim(False)] == ["mail:200"] and len(trim(True)) == 3
    finally:
        conn.close()


@pytest.mark.parametrize("mode", ["shadow", "pilot"])
@pytest.mark.parametrize("found", [WORK_BILL, WORK_SPAM])
def test_a_work_find_never_stops_a_cloud_model(data_dir, tmp_path, monkeypatch, mode, found):
    import test_provider5 as P5
    import rhythm_helpers as H
    from imsg_helpers import FakeImsg, write_binding
    from judge_helpers import collectors, task
    from ruby import model_binding
    from send_helpers import FakeTelegram
    H.setup(data_dir, ruby_mode=mode, rhythm_mode=None)
    write_binding(data_dir.parent, FakeImsg(tmp_path / "imsg", monkeypatch))
    llm = P5.FakeLlm(decision("offer", "todoist:1", "Renew library card is due today."))
    host, _ = P5.host(llm)
    P5.grant(data_dir, host)
    P5.write_router(data_dir)
    out = tick.run(now=et(2026, 11, 23, 10, 0), judge_router=model_binding.router_factory(host)(data_dir),
                   collectors=collectors({"todoist": [task(1, "2026-11-23")], "mail": [found]}), transport=FakeTelegram())
    assert len(llm.calls) == 1 and "privacy" not in str(out["reason"]), out["reason"]
    assert found["ref"] not in json.dumps([c["messages"] for c in llm.calls])


@pytest.mark.parametrize("brief", [False, True])
def test_a_brief_or_check_in_in_practice_is_not_marked_work_by_a_find(data_dir, brief):
    import rhythm_helpers as H
    H.setup(data_dir, ruby_mode="shadow", rhythm_mode="shadow" if brief else None)
    chore, said = H.task(1, "2026-11-23"), "Renew library card is due today."
    routed = H.Routed(rhythm_docs=[H.rdoc("brief", [(chore["ref"], said)])]) if brief else H.Routed(
        interrupt=[decision("offer", chore["ref"], said)])
    H.run(et(2026, 11, 23, 8 if brief else 10, 0), {"todoist": [chore], "mail": [WORK_BILL, WORK_SPAM]}, routed, None)
    saved = [r for row in H.q(data_dir, "SELECT records FROM tick_snapshots") for r in json.loads(row["records"])]
    assert saved and not [r for r in saved if r.get("lane") == "work"]


def test_weekday_finds_take_no_place_at_the_weekend(data):
    from ruby.collectors import mail_wider
    from ruby.schedule import band_at
    conn = store.open_store(data)
    recs = [message(ref=f"mail:{i}", lane="work", received="2026-11-01T09:00:00-05:00") for i in range(3)] + [message()]
    try:
        for day in (21, 22):   # Saturday, Sunday: one is an oldest-first day
            at = et(2026, 11, day, 11, 0)
            got = mail_wider.trim(conn, recs, at, shadow=True, ccfg=None, band=band_at(at).name)
            assert [r["ref"] for r in got] == ["mail:200"]
    finally:
        conn.close()


def test_the_last_text_of_the_day_is_kept_for_other_messages(data, monkeypatch):
    from ruby import judge_tick
    from ruby.collectors import mail_wider
    conn = store.open_store(data)
    live, now = {"mode": "pilot", "ramp": "week1", "installed_on": "2026-10-01"}, et(2026, 11, 28, 11, 0)
    try:
        for cap, sent, fits in ((2, 0, True), (2, 1, False), (4, 2, True), (4, 3, False), (1, 0, True), (1, 1, False), (0, 0, True)):
            monkeypatch.setattr(judge_tick, "_live_today", lambda *a, n=sent: n)
            monkeypatch.setattr(judge_tick.caps, "offer_limits", lambda *a, c=cap: {"source": "controls", "cap": c})
            assert judge_tick._finds_fit(conn, live, now) is fits, (cap, sent)
        monkeypatch.setattr(judge_tick, "_live_today", lambda *a: 0)
        monkeypatch.setattr(judge_tick.caps, "offer_limits", lambda *a: {"source": "controls", "cap": 3})
        monkeypatch.setattr(judge_tick.caps, "_urgent_now", lambda *a: 0)
        monkeypatch.setattr(judge_tick.caps, "_reserve_now", lambda *a: 1)
        for used, fits in ((0, True), (1, True), (2, False), (3, False)):   # day-plan and expired texts count as well
            monkeypatch.setattr(judge_tick.caps, "global_used", lambda *a, n=used: {"day_cap": 4, "counted_today": n})
            assert judge_tick._finds_fit(conn, live, now) is fits, used
        monkeypatch.setattr(judge_tick.caps, "global_used", lambda *a: {"day_cap": 9, "counted_today": 0})
        for today, fits in ((0, True), (1, False)):   # two texts in all on the day of a live install
            monkeypatch.setattr(judge_tick, "_live_today", lambda *a, n=today: n)
            assert judge_tick._finds_fit(conn, {**live, "installed_on": "2026-11-28"}, now) is fits
        monkeypatch.setattr(judge_tick, "_live_today", lambda *a: 0)
        monkeypatch.setattr(judge_tick.caps, "offer_limits", lambda *a: {"source": "ramp"})
        assert judge_tick._finds_fit(conn, live, now) is True
        assert judge_tick._finds_fit(conn, live, et(2026, 11, 23, 20, 0)) is False   # the evening's only text
        monkeypatch.setattr(judge_tick.caps, "offer_limits", lambda *a: 1 / 0)
        assert judge_tick._finds_fit(conn, live, now) is False and judge_tick._finds_fit(conn, {"mode": "shadow"}, now) is True
        chore = {"source": "todoist", "ref": "todoist:1", "lane": "personal"}
        assert mail_wider.trim(conn, [chore, message(), SPAM], now, shadow=True, ccfg=None, fits=False) == [chore]
        recs = [message(lane="business"), message(ref="mail:201")]
        assert [r["ref"] for r in mail_wider.trim(conn, recs, NOW, shadow=True, ccfg=None, personal_only=True)] == ["mail:201"]
    finally:
        conn.close()


def test_old_bills_do_not_crowd_out_a_later_reminder(data_dir):
    import rhythm_helpers as H
    from send_helpers import FakeTelegram
    H.setup(data_dir, rhythm_mode=None)
    tg, finds = FakeTelegram(), [message(ref=f"mail:{i}", subject=f"Invoice {i}") for i in range(200, 206)]
    chore = H.task(1, "2026-11-28")
    for hour in (10, 11, 12, 13):
        held = [r["item_ref"] for r in H.q(data_dir, "SELECT item_ref FROM offers")]
        left = [f for f in finds if f["ref"] not in held]
        H.run(et(2026, 11, 28, hour, 0), {"mail": finds}, H.Routed(interrupt=[decision("offer", left[0]["ref"], "x")]), tg)
    H.run(et(2026, 11, 28, 14, 0), {"mail": finds, "todoist": [chore]},
          H.Routed(interrupt=[decision("offer", chore["ref"], "Renew library card is due today.")]), tg)
    assert "library card" in tg.texts()[-1], [r["reason"] for r in H.q(data_dir, "SELECT reason FROM ticks")]


def test_passed_over_finds_do_not_block_newer_ones(data):
    from ruby.collectors import mail_wider
    conn = store.open_store(data)
    many = [message(ref=f"mail:{i}", received=f"2026-11-{i:02d}T09:00:00-05:00") for i in range(1, 21)]
    try:
        seen = set()
        for day in (NOW, NOW.replace(day=NOW.day + 1)):
            seen |= {r["ref"] for r in mail_wider.trim(conn, many, day, shadow=True, ccfg=None)}
        assert {"mail:1", "mail:20"} <= seen
    finally:
        conn.close()


@pytest.mark.parametrize("already", [0, 2])
def test_three_a_day_holds_for_a_brief(data_dir, already):
    import rhythm_helpers as H
    H.setup(data_dir, rhythm_mode="shadow")
    finds = [message(ref=f"mail:{200 + i}", subject=f"Invoice {i}", received=f"2026-11-{10 + i}T09:00:00-05:00") for i in range(8)]
    conn = store.open_store(data_dir)
    for rec in finds[:already]:
        cooldown.record(conn, tick_id=rec["ref"], offer_id=None, item=rec, trigger=None, records=[rec],
                        now=et(2026, 11, 24, 7, 0), shadow=True, work_taint=False)
    conn.commit()
    conn.close()
    doc = H.rdoc("brief", [(r["ref"], "x") for r in [*finds[already:already + 3], SPAM]][-5:])
    H.run(et(2026, 11, 24, 8, 0), {"mail": [*finds, SPAM]}, H.Routed(rhythm_docs=[doc]), None)
    text = H.q(data_dir, "SELECT text FROM rhythm_runs")[-1]["text"]
    assert text.count("Possible bill in") + already == 3


def test_counts_do_not_use_up_the_day_and_are_not_capped(data):
    from ruby.collectors import mail_wider
    conn = store.open_store(data)
    try:
        def raised(rec):
            cooldown.record(conn, tick_id=rec["ref"], offer_id=None, item=rec, trigger=None, records=[rec], now=NOW, shadow=True,
                            work_taint=False)
        raised(SPAM)
        assert cooldown.finds_today(conn, NOW, True) == 0
        for i in range(3):
            raised(message(ref=f"mail:{i}"))
        other = {**SPAM, "ref": "mail:unverified:personal", "mail_check": "unverified"}
        got = mail_wider.trim(conn, [message(ref="mail:9"), other], NOW, shadow=True, ccfg=None)
        assert cooldown.finds_today(conn, NOW, True) == 3 and got == [other]
    finally:
        conn.close()


def test_the_daily_count_survives_a_time_zone_change(data, monkeypatch):
    conn = store.open_store(data)
    try:
        start = NOW.replace(hour=9)
        monkeypatch.setattr(store, "counted_day", lambda c, n: (start, start))
        cooldown.record(conn, tick_id="t", offer_id=None, item=message(), trigger=None, records=[message()], now=start, shadow=True,
                        work_taint=False)
        assert cooldown.finds_today(conn, NOW, True) == 1
        monkeypatch.setattr(store, "counted_day", lambda c, n: (NOW.replace(hour=23), NOW))
        assert cooldown.finds_today(conn, NOW, True) == 0
    finally:
        conn.close()


def test_untitled_reminder_names_nothing_from_work_or_a_sender():
    from judge_helpers import bill, mail as ordinary, travel
    from ruby import offer_text
    now, secret = et(2026, 11, 23, 10, 0), "Zebra verify now"
    check_in = {"source": "commitment", "lane": "personal", "text": secret, "cited_refs": ["mail:1"]}
    for rec in (ordinary(1, secret), bill("w", "2026-11-24", payee=secret), travel("t", "2026-11-23T10:40:00-05:00"), check_in):
        for guard in ({"lane": "work"}, {"local_only": True}, {"pointer_only": True}):
            assert offer_text.untitled_reminder({**rec, **guard}, now) is None
    assert "Zebra" not in offer_text.untitled_reminder(ordinary(1, secret), now)
    assert "Zebra" not in offer_text.untitled_reminder(check_in, now)
    assert offer_text.untitled_reminder({**check_in, "cited_refs": ["todoist:1"]}, now) is None


@pytest.mark.parametrize("fill", ['\\"' * 32000, '"' * 64001, "\\" * 64001, '"a' * 32001, "a" * 64000],
                         ids=["escaped-quotes", "quotes", "backslashes", "pairs", "letters"])
def test_a_hostile_header_is_read_quickly_and_hides_nothing(box, fill):
    import time
    real = box.add("bills", "Your water bill is ready", days=3, sender="w@water.example")
    bad = box.add("bills", "Invoice 1", days=1, sender="x@e.example")
    raw = f'Authentication-Results: evil.example; spf=pass smtp.mailfrom="{fill}\r\nSubject: x\r\n\r\nb'.encode()
    box.raw[int(bad[5:])] = (f"{len(raw)}\n".encode() + raw)[:65536]
    began = time.monotonic()
    res = box.run()
    assert time.monotonic() - began < 2 and real in by_ref(res) and res.coverage["wider"]["cut"] is False


def test_trim_keeps_practice_and_live_apart_and_an_owed_check_in(data, monkeypatch):
    from ruby import commitments
    from ruby.collectors import mail_wider
    conn = store.open_store(data)
    try:
        for i in range(3):
            rec = message(ref=f"mail:{i}")
            cooldown.record(conn, tick_id="t", offer_id=None, item=rec, trigger=None, records=[rec], now=NOW, shadow=True,
                            work_taint=False)
        new = message(ref="mail:9")
        def trim(rec, shadow):
            return mail_wider.trim(conn, [rec], NOW, shadow=shadow, ccfg=None)
        assert trim(new, True) == [] and trim(new, False) == [new]
        assert trim(message(ref="mail:0"), True) == [] and trim(message(ref="mail:0"), False)
        monkeypatch.setattr(commitments, "due_open", lambda *a: ["owed"])
        assert trim(message(ref="mail:0"), True)
        monkeypatch.setattr(commitments, "due_open", lambda c, refs, *a: ["owed"] if refs == ["mail:7"] else [])
        monkeypatch.setattr(cooldown, "finds_today", lambda *a: 0)
        many = [message(ref=f"mail:{i}", received=f"2026-11-{10 + i}T09:00:00-05:00") for i in range(3, 8)]
        for day in (NOW, NOW.replace(day=NOW.day + 1)):
            assert "mail:7" in [r["ref"] for r in mail_wider.trim(conn, many, day, shadow=True, ccfg=None)]
    finally:
        conn.close()


@pytest.mark.parametrize("opened", [False, True])
def test_the_wrap_up_does_not_call_an_opened_bill_done(world, opened, monkeypatch):
    from ruby import rhythm
    import rhythm_helpers as H
    ref = world.box.add("inbox", "Please confirm invoice 12", days=0.05, read=0, sender="pat@shop.example")
    H.setup(world.data, rhythm_mode="shadow")
    seen, real = [], rhythm._wrap_input

    def spy(*a, **kw):
        seen.append(real(*a, **kw))
        return seen[-1]
    monkeypatch.setattr(rhythm, "_wrap_input", spy)

    def run(hour, minute, docs):
        at = et(2026, 11, 23, hour, minute)
        res = mail.collect(ON, at, open_index=lambda: mail.connect_ro(world.box.path), accounts=lambda u: ACCOUNTS,
                           load_body=world.box.load)
        H.run(at, {"mail": res.records}, H.Routed(rhythm_docs=docs), None)
    run(8, 0, [H.rdoc("brief", [(ref, "Please confirm invoice 12.")])])
    if opened:
        world.sql("UPDATE messages SET read = 1")
    run(14, 30, [H.rdoc("wrap", [])] * 2)
    assert seen, "the wrap-up never ran"
    assert not [r for got in seen for r in got if r["wrap_status"] == "done"]


@pytest.mark.parametrize("opened", [False, True])
def test_a_promised_check_in_survives_the_email_becoming_a_find(data_dir, box, opened):
    import rhythm_helpers as H
    from send_helpers import CHAT, FakeTelegram
    from ruby import commitments
    H.setup(data_dir, rhythm_mode=None)
    tg = FakeTelegram()
    ref = box.add("inbox", "Please confirm invoice 12", days=0.02, read=0, sender="pat@shop.example")

    def run(hour, minute, doc):
        at = et(2026, 11, 23, hour, minute)
        res = mail.collect(ON, at, open_index=lambda: mail.connect_ro(box.path), accounts=lambda u: ACCOUNTS, load_body=box.load)
        H.run(at, {"mail": res.records}, H.Routed(interrupt=[doc] * 3), tg)
    run(10, 0, {**decision("offer", ref, "Please confirm invoice 12"), "ask_when": True})
    conn = store.open_store(data_dir)
    commitments.record_reply(conn, chat_id=CHAT, reply_to_message_id=101, text="in 3 hours", now=et(2026, 11, 23, 10, 5))
    conn.commit()
    conn.close()
    if opened:
        with sqlite3.connect(box.path) as c:
            c.execute("UPDATE messages SET read = 1")
    before = len(tg.texts())
    for hour, minute in ((13, 30), (14, 30), (15, 30)):
        run(hour, minute, {**decision("offer", "commitment:1", "Please confirm invoice 12, as you planned."), "related_refs": [ref]})
    assert before == 1 and len(tg.texts()) == 2


def test_a_find_that_becomes_ordinary_mail_is_not_raised_twice(world):
    ref = world.box.add("inbox", "Your electric bill is ready", days=0.1, read=1)
    world.at(0, 10)
    world.sql("UPDATE messages SET read = 0, flagged = 1")
    world.at(0, 12)
    assert world.offers() == [ref]


def test_a_find_raised_in_practice_can_be_raised_live(data):
    conn = store.open_store(data)
    try:
        cooldown.record(conn, tick_id="t", offer_id=None, item=message(), trigger=None, records=[message()], now=NOW,
                        shadow=True, work_taint=False)
        assert cooldown.find_held(conn, message(), NOW, True) and not cooldown.find_held(conn, message(), NOW, False)
    finally:
        conn.close()


def test_opening_or_flagging_the_mail_does_not_bring_it_back(world):
    ref = world.box.add("bills", "Your electric bill is ready", days=3, read=0)
    world.at(0, 10)
    world.sql("UPDATE messages SET read = 1, flagged = 1")
    world.at(0, 12)
    world.at(4, 12)
    assert world.offers() == [ref]


def test_a_failed_search_does_not_bring_it_back(world, monkeypatch):
    from ruby.collectors import mail_wider
    ref, real = world.box.add("bills", "Your electric bill is ready", days=3), mail_wider._rows

    def boom(*a):
        raise sqlite3.OperationalError("x")
    for hour in (10, 12, 14, 16):
        monkeypatch.setattr(mail_wider, "_rows", boom if hour in (12, 16) else real)
        world.at(0, hour)
    conn = store.open_store(world.data)
    try:
        assert not conn.execute("SELECT 1 FROM thread_items WHERE ref = ? AND reopened_at IS NOT NULL", (ref,)).fetchall()
    finally:
        conn.close()
    assert world.offers() == [ref]


def test_ordinary_mail_that_becomes_a_find_is_not_raised_twice(world):
    ref = world.box.add("inbox", "Please confirm invoice 0012345678 is overdue", days=0.1, read=0, sender="pat@shop.example")
    world.at(0, 10)
    world.at(1, 12)
    assert world.offers() == [ref]


def test_spam_count_comes_back_only_when_it_grew_and_after_a_week(world):
    world.box.add("junk", "Your electric bill is ready", days=0.5)
    world.at(0, 10)
    world.box.add("junk", "Invoice 9", days=0.4)
    for day in (1, 5):
        world.at(day, 10)
    assert len(world.offers()) == 1
    world.at(8, 10)
    assert len(world.offers()) == 2


# ---------- the rest of Ruby ----------

@pytest.mark.parametrize("subject", [
    "Your mortgage payment is due January 1", "We couldn\u2019t process your payment", "Your insurance premium is due",
    "Action required: your autopay did not go through", "Your account has an outstanding balance", "Disconnection notice",
    "Unpaid balance reminder", "Your car insurance is about to lapse", "Late fee added to your account",
    "Membership expires soon", "Invoice from Sparkle Cleaning", "Your statement is ready: go paper-free",
    "Your bill is ready. Pay free online", "Invoice: annual home inspection report", "Your card was declined",
    "Your power may be shut off", "Late payment notice", "January rent reminder", "HOA assessment due February 1",
    "Your policy will be cancelled for nonpayment", "Your account has been sent to collections"])
def test_more_subjects_are_found_end_to_end(box, subject):
    ref = box.add("bills", subject)
    assert set(by_ref(box.run())) == {ref}


@pytest.mark.parametrize("subject", [
    "No payment due this month", "Invoice paid: 10422", "Your library books are overdue", "Your paycheck statement is available",
    "Save on your next electric bill", "Senate passes new spending bill", "Your balance is $0.00", "Free invoice templates",
    "Your payment is scheduled for January 3", "Lower your energy bill with these tips",
    "Your oil change is overdue", "Password expires in 3 days", "Get $50 off your next phone bill", "Your 401(k) statement is ready",
    "Your rewards points expire December 31", "Due date calculator for new parents"])
def test_more_subjects_are_left_alone(box, subject):
    box.add("bills", subject)
    assert by_ref(box.run()) == {}


def test_a_find_wakes_max_and_shares_the_ordinary_mail_cooldown_key():
    assert wake.real_change(message()) is True and wake.real_change({**message(), "mail_check": None}) is False
    assert cooldown.topic_keys(message()) == ["mail:200"]


def test_spam_count_change_alone_is_not_news():
    assert snapshot.decision_hash([SPAM]) == snapshot.decision_hash([{**SPAM, "matches": 9}])


def test_prep_never_quotes_a_find(data_dir):
    from ruby import anticipate
    from ruby.missions import proactive
    rec = {**message(sender_role="person"), "subject": "Garden club invoice"}
    plain = {k: v for k, v in rec.items() if k != "mail_check"}
    c = {"title": "Garden club meeting", "ref": "calendar:1"}
    assert proactive._related(c, [plain]) and not proactive._related(c, [rec])

    conn = store.open_store(data_dir)
    try:
        assert anticipate._pool(conn, [plain], NOW) and not anticipate._pool(conn, [rec], NOW)
    finally:
        conn.close()