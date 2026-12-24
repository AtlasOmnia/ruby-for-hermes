"""Review of the overnight ideas (addendum ``ruby-controls/v5-prep``) through the real host route and Ruby's real bridge:
one read, one answer, and nothing else. Invented data only."""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from conftest import RUBY_HOME
from test_backend_v5_ideas import BASE, BRIDGE, WS, _plugin, _state, swap  # noqa: F401

pytestmark = pytest.mark.skipif(not BRIDGE.exists() or "prep_review" not in BRIDGE.read_text(),
                                reason="the candidate Ruby has no overnight review")
TITLE = "Dentist"


@pytest.fixture
def idea():
    """One accepted personal idea and one work idea in the synthetic Ruby's store; everything is removed afterwards."""
    sys.path.insert(0, str(RUBY_HOME / "scripts"))
    from ruby import prepstore, store
    now = datetime.now(timezone.utc)
    night = (now.astimezone(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()   # Ruby's own day, not UTC's
    start = (now + timedelta(days=1)).isoformat(timespec="minutes")
    prep = WS / "controls" / "prep.json"
    prep.parent.mkdir(exist_ok=True)
    prep.write_text(json.dumps({"schema": "ruby-prep/v1", "mode": "log"}))
    conn = store.open_store(WS)
    recs = [{"ref": f"cal:rc-{lane}", "source": "calendar", "lane": lane, "title": f"{TITLE} {lane}", "start": start}
            for lane in ("personal", "work")]
    store.save_snapshot(conn, "rc-prep", now, "weekday", recs, [])
    base = {"night": night, "created_at": store.iso(now)}
    prepstore.write_night(conn, night, [{**base, "row_kind": "need", "status": "accepted", "lane": lane, "capability": "checklist",
                                         "commitment_type": "meeting", "commitment_key": f"cal:rc-{lane}", "commitment_start": start}
                                        for lane in ("personal", "work")], {**base, "row_kind": "night", "status": "done"})
    ids = [r[0] for r in conn.execute("SELECT id FROM prep_needs WHERE row_kind = 'need' ORDER BY id")]
    conn.close()
    yield ids
    conn = store.open_store(WS)
    conn.execute("DROP TABLE prep_needs")
    conn.execute("DROP TABLE IF EXISTS prep_reviews")
    conn.execute("DELETE FROM tick_snapshots WHERE tick_id = 'rc-prep'")
    conn.close()
    prep.unlink()


def review(client, auth, **over):
    return client.post(f"{BASE}/prep/review", headers=auth, json={"target_profile": "ruby", **over})


def seen(client, auth):
    r = client.get(f"{BASE}/prep/state", headers=auth, params={"profile": "ruby"})
    assert r.status_code == 200, r.text
    return r.json()["prep"]


def test_read_answer_change(host, idea):
    client, auth = host
    assert "prep" not in _state(client, auth)["v5"]["status"]
    v = seen(client, auth)
    assert v["on"] and [i["id"] for i in v["ideas"]] == [idea[0]] and v["ideas"][0]["text"].startswith("\u201cDentist personal\u201d is ")
    for answer, useful in (("useful", 1), ("not_useful", 0)):
        r = review(client, auth, id=idea[0], answer=answer)
        assert r.status_code == 200 and r.json()["saved"] is True and r.json()["useful"] == useful
    v = seen(client, auth)
    assert v["ideas"] == [] and v["reviewed"] == 1


def test_refusals_write_nothing(host, idea):
    client, auth = host
    assert client.get(f"{BASE}/prep/state").status_code == 401
    r = client.get(f"{BASE}/prep/state", headers=auth, params={"profile": "assistant"})
    assert (r.status_code, r.json()["code"]) == (403, "not_ruby_profile")
    ok = {"id": idea[0], "answer": "useful"}
    assert client.post(f"{BASE}/prep/review", json={"target_profile": "ruby", **ok}).status_code == 401
    for body, status, code in (({**ok, "target_profile": "default"}, 403, "wrong_profile"), ({**ok, "send": True}, 400, "invalid:field"),
                               ({"id": idea[0]}, 400, "invalid:field"), ({**ok, "answer": "yes"}, 400, "invalid:field"),
                               ({**ok, "id": "1"}, 400, "invalid:field"), ({**ok, "id": idea[1]}, 404, "not_found")):
        r = review(client, auth, **body)
        assert (r.status_code, r.json()["code"]) == (status, code)
    assert client.get(f"{BASE}/prep/review", headers=auth).status_code in (404, 405)
    assert seen(client, auth)["reviewed"] == 0
    prep = WS / "controls" / "prep.json"
    keep = prep.read_text()
    prep.write_text(keep.replace("log", "off"))
    assert seen(client, auth) == {"on": False}
    r = review(client, auth, **ok)
    assert (r.status_code, r.json()["code"]) == (409, "prep_off")


def test_only_a_ruby_naming_the_pinned_addendum(host, idea, swap):   # noqa: F811
    client, auth = host
    doc = RUBY_HOME / "plugins" / "ruby-controls" / "contract" / "controls-contract-v5-prep.md"
    pin = _plugin().PREP_CONTRACT_SHA256
    text = BRIDGE.read_text()
    assert hashlib.sha256(doc.read_bytes()).hexdigest() == pin and pin in text
    v5pin = _plugin().CONTRACT_V5_SHA256
    for new, code in ((text.replace(pin, "0" * 64), "contract_mismatch"), (text.replace(v5pin, "0" * 64), "contract_mismatch"),
                      (text.replace('PREP_CONTRACT = "ruby-controls/v5-prep"', 'PREP_CONTRACT = "x"'), "contract_mismatch"),
                      (text.replace('out["prep_contract"] =', 'out["later"] ='), "needs_prep")):
        assert new != text
        swap(BRIDGE, new)
        for r in (client.get(f"{BASE}/prep/state", headers=auth, params={"profile": "ruby"}), review(client, auth, id=idea[0], answer="useful")):
            assert not r.json()["ok"] and r.json()["code"] == code


def offers(client, auth, **over):
    return client.post(f"{BASE}/prep/offers", headers=auth, json={"target_profile": "ruby", **over})


def choice(on):
    """The synthetic Ruby is in practice mode, as installed."""
    return {"on": on, "practice": True, "held": None}


def _state_doc(client, auth):
    return client.get(f"{BASE}/prep/state", headers=auth, params={"profile": "ruby"}).json()


@pytest.fixture
def over_the_bar(idea):
    """Twenty answered nights, a fortnight back; ``idea`` drops the tables they are in."""
    from ruby import prepreview, prepstore, store
    now = datetime.now(timezone.utc)
    conn = store.open_store(WS)
    for i in range(20):
        night = (now.date() - timedelta(days=3 + i)).isoformat()
        base = {"night": night, "created_at": f"{night}T05:00:00+00:00"}
        prepstore.write_night(conn, night, [{**base, "row_kind": "need", "status": "accepted", "lane": "personal", "capability": "checklist",
                                             "commitment_type": "meeting", "commitment_key": f"cal:old{i}"}], {**base, "row_kind": "night", "status": "done"})
        assert prepreview.save(conn, conn.execute("SELECT max(id) FROM prep_needs WHERE row_kind = 'need'").fetchone()[0], "useful", now)
    conn.close()
    yield idea
    conn = store.open_store(WS)
    conn.execute("DROP TABLE IF EXISTS prep_offer_choice")
    conn.close()


def test_the_choice_is_refused_below_the_bar(host, idea):
    client, auth = host
    assert _state_doc(client, auth)["offers"] == choice(False)
    r = offers(client, auth, on=True)
    assert (r.status_code, r.json()["code"]) == (409, "prep_bar")
    assert _state_doc(client, auth)["offers"] == choice(False)


def test_the_choice_over_the_bar(host, over_the_bar):
    client, auth = host
    s = _state_doc(client, auth)
    assert s["prep"]["met"] is True and s["offers"] == choice(False)
    for on in (True, False):
        r = offers(client, auth, on=on)
        assert r.status_code == 200 and r.json()["saved"] is True and r.json()["on"] is on
        assert _state_doc(client, auth)["offers"] == choice(on)
    assert client.post(f"{BASE}/prep/offers", json={"target_profile": "ruby", "on": True}).status_code == 401
    for body, status, code in (({"on": True, "target_profile": "default"}, 403, "wrong_profile"), ({}, 400, "invalid:field"),
                               ({"on": 1}, 400, "invalid:field"), ({"on": True, "now": True}, 400, "invalid:field")):
        r = offers(client, auth, **body)
        assert (r.status_code, r.json()["code"]) == (status, code)
    assert _state_doc(client, auth)["offers"] == choice(False)


def test_a_ruby_without_the_choice_keeps_its_review(host, idea, swap):   # noqa: F811
    client, auth = host
    doc = RUBY_HOME / "plugins" / "ruby-controls" / "contract" / "controls-contract-v5-prep-offers.md"
    pin, text = _plugin().PREP_OFFERS_CONTRACT_SHA256, BRIDGE.read_text()
    assert hashlib.sha256(doc.read_bytes()).hexdigest() == pin and pin in text
    for new, code in ((text.replace(pin, "0" * 64), "contract_mismatch"),
                      (text.replace('out["prep_offers_contract"] =', 'out["later"] ='), "needs_prep_offers")):
        assert new != text
        swap(BRIDGE, new)
        s = _state_doc(client, auth)
        assert s["ok"] and s["prep"]["on"] is True and "offers" not in s
        assert offers(client, auth, on=True).json()["code"] == code
        assert review(client, auth, id=idea[0], answer="useful").json()["saved"] is True
