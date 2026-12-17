from contextlib import closing
from dataclasses import replace
from datetime import timedelta

import pytest

from ruby import store, watch_feedback as wf
from test_b7_decision import start, evidence, fire, DUE, ITEM, feed


def preview(data):
    s = start(data)
    out = fire(s, lambda key: evidence(s))
    return out.decisions[0].receipt


def respond(data, token, label, **changes):
    s = feed()
    args = dict(now=int(DUE.timestamp()) + 60, scope=s._scope(), until=None)
    args.update(changes)
    with closing(store.open_store(data)) as db:
        return wf.apply(db, token, label, **args)


@pytest.mark.parametrize("label", ["useful", "mute", "irrelevant", "correct", "handled"])
def test_scoped_reply_and_replay(data_dir, label):
    receipt = preview(data_dir)
    assert receipt and not respond(data_dir, receipt, label, scope="f"*64)
    assert respond(data_dir, receipt, label)
    assert not respond(data_dir, receipt, "handled")
    with closing(store.open_store(data_dir)) as db:
        assert wf.outcomes(db, feed()._scope()) == {label: 1}
    now = DUE + timedelta(minutes=30)
    assert fire(feed(), lambda key: None, now).due == int(label == "useful")


def test_silence_unknown_stale_rejected(data_dir):
    receipt = preview(data_dir)
    assert not respond(data_dir, receipt, "useful", now=int(DUE.timestamp())+600)
    with closing(store.open_store(data_dir)) as db:
        assert wf.outcomes(db, feed()._scope()) == {"unknown": 1}
    fire(feed((replace(ITEM, revision=2),)), lambda key: None, DUE + timedelta(minutes=30))
    assert not respond(data_dir, receipt, "handled")


def test_later_requires_fresh_quote_and_new_receipt(data_dir):
    receipt = preview(data_dir)
    now = DUE + timedelta(hours=1)
    assert respond(data_dir, receipt, "later", until=int(now.timestamp()))
    assert not fire(feed(), lambda key: None, DUE + timedelta(minutes=30)).due
    decision, = fire(feed(), lambda key: evidence(feed(), now=now), now).decisions
    assert decision.reason == "preview" and decision.receipt != receipt
    assert not respond(data_dir, receipt, "handled", now=int(now.timestamp()))
    with closing(store.open_store(data_dir)) as db:
        assert wf.outcomes(db, feed()._scope()) == {"later": 1, "unknown": 1}


@pytest.mark.parametrize("label,until", [("later", 1), ("later", None), ("later", True), ("mute", 1), ("yes", None)])
def test_bad_reply(data_dir, label, until):
    assert not respond(data_dir, preview(data_dir), label, until=until)


def test_issue5_scope_does_not_mute_new_occurrence(data_dir):
    token = preview(data_dir)
    assert respond(data_dir, token, "mute")
    other = replace(ITEM, body=ITEM.body.replace("ABC999", "ABC998"))
    s = feed((ITEM, other))
    now = DUE + timedelta(minutes=30)
    assert fire(s, lambda k: None, now).admitted == 1
    later = now + timedelta(minutes=30)
    assert fire(s, lambda k: evidence(s, other, later), later).decisions[0].reason == "preview"


def test_later_survives_new_revision(data_dir):
    token = preview(data_dir)
    assert respond(data_dir, token, "later", until=int(DUE.timestamp())+7200)
    item = replace(ITEM, revision=2)
    s = feed((item,))
    assert fire(s, lambda k: None, DUE + timedelta(minutes=30)).admitted == 1
    later = DUE + timedelta(minutes=60)
    assert not fire(s, lambda k: evidence(s, item, later), later).decisions


def test_reply_after_firewall_change(data_dir):
    token = preview(data_dir)
    (data_dir / "collectors.json").unlink()
    assert not respond(data_dir, token, "handled")


def test_concurrent_replies(data_dir):
    from concurrent.futures import ThreadPoolExecutor
    token = preview(data_dir)
    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(lambda label: respond(data_dir, token, label), ["handled", "correct", "useful"])) == 1

def test_grant_rotation_invalidates_old_reply(data_dir):
    from ruby import watch_controls as ctl
    s = start(data_dir)
    s.grant = ctl.command(data_dir, "opt-in")["grant"]
    receipt = fire(s, lambda key: evidence(s)).decisions[0].receipt
    assert ctl.command(data_dir, "pause")["state"] == "paused"
    assert not respond(data_dir, receipt, "handled")
    assert ctl.command(data_dir, "opt-in")["state"] == "on"
    assert not respond(data_dir, receipt, "handled")

def test_revoke_removes_only_affected_reply_evidence(data_dir):
    preview(data_dir)
    s = feed()
    with closing(store.open_store(data_dir)) as db:
        db.execute("UPDATE practice_replies SET label='useful'")
        db.execute("""INSERT INTO practice_replies SELECT 'unrelated',?,item,revision,evidence,issued,
                   expires,label,until_at,at,local_date FROM practice_replies""", ("f"*64,))
    s.revoke = True
    fire(s, lambda key: None, DUE + timedelta(minutes=30))
    assert s.health.status == "revoked"
    with closing(store.open_store(data_dir)) as db:
        assert wf.outcomes(db, s._scope()) == {}
        assert wf.outcomes(db, "f"*64) == {"useful": 1}
