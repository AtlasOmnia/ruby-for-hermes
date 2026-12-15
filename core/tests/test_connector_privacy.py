"""Connector privacy (Review4 F6/F7): declined invitations, attendee minimisation, private-event protection and the
hosted-mail triage refusal. Synthetic offline data only; ``read`` and the mail stores are fakes."""
from __future__ import annotations

import json

import pytest

from collector_helpers import NOW
from ruby import mail_triage as mt
from ruby.collectors import google_calendar as gc
from test_google_calendar import FakeRead, by_id, dt, ev, page

import ruby_mail_triage

CFG = {"lanes": {}, "accounts": {}, "unmapped_lane": "work", "horizon_h": 24, "limit": 300,
       "provider": "hermes", "account": "acct-example", "connector_lane": "personal", "timeout_s": 30}
GUEST = "guest.fixture@example.invalid"
MARK = "PRIVATE-TITLE-MARKER"


def cal(*items, cfg=None):
    read = FakeRead(page(list(items)))
    return gc.collect(dict(CFG if cfg is None else cfg), NOW, read=read), read


def timed(eid, h, **extra):
    return ev(eid, dt(f"2026-11-23T{h:02d}:00:00-05:00"), dt(f"2026-11-23T{h:02d}:30:00-05:00"), **extra)


def me(status):
    return {"self": True, "responseStatus": status}


def other(status):
    return {"responseStatus": status, "email": GUEST, "displayName": "Guest Fixture"}


# ---------- request minimisation ----------

def test_attendee_selector_requests_only_self_and_response_status():
    _, read = cal()
    fields = read.calls[0]["arguments"]["fields"]
    assert fields.count("attendees") == 1 and "attendees(self,responseStatus)" in fields
    for banned in ("email", "displayName", "organizer", "creator", "description", "attachments", "conferenceData",
                   "hangoutLink", "comment", "additionalGuests", "items(*", "items/*", "attendees)"):
        assert banned not in fields


# ---------- declined invitations ----------

def test_self_declined_event_is_excluded_and_never_busy():
    res, _ = cal(timed("ev-no", 10, attendees=[other("accepted"), me("declined")]), timed("ev-yes", 11))
    assert set(by_id(res)) == {"ev-yes"} and res.coverage == {"source": "calendar", "ok": True, "error": None, "n": 1}


@pytest.mark.parametrize("status", ["accepted", "tentative", "needsAction", None])
def test_self_not_declined_stays_busy(status):
    entry = me(status) if status else {"self": True}
    r = by_id(cal(timed("ev-x", 10, attendees=[entry]))[0])["ev-x"]
    assert r["busy"] is True and r["title"] == "Title ev-x"


def test_other_guest_declining_does_not_drop_the_event():
    r = by_id(cal(timed("ev-g", 10, attendees=[other("declined"), {"self": False, "responseStatus": "declined"}]))[0])
    assert r["ev-g"]["busy"] is True


def test_attendee_data_is_never_retained():
    res, _ = cal(timed("ev-a", 10, attendees=[other("accepted"), me("accepted")]))
    blob = json.dumps(res.records)
    for s in (GUEST, "Guest Fixture", "accepted", "responseStatus", "attendee"):
        assert s not in blob
    assert "attendees" not in res.records[0]


def test_declined_private_event_is_excluded():
    res, _ = cal(timed("ev-p", 10, visibility="private", summary=MARK, attendees=[me("declined")]))
    assert res.records == [] and res.coverage["ok"] is True and MARK not in json.dumps(res.records)


@pytest.mark.parametrize("attendees", ["me", {"self": True}, [None], ["x"], [{"self": "true", "responseStatus": 1}],
                                       [me("declined"), me("accepted")]])
def test_malformed_or_ambiguous_attendees_fail_closed(attendees):
    res, _ = cal(timed("ev-ok", 9), timed("ev-bad", 10, attendees=attendees))
    assert res.records == [] and res.coverage["ok"] is False and res.coverage["error"] == "bad_result"


# ---------- private events ----------

@pytest.mark.parametrize("vis", ["secret", "PRIVATE", "", 7, ["private"], {"v": 1}, True])
def test_unknown_visibility_is_treated_as_private(vis):
    r = by_id(cal(timed("ev-u", 10, visibility=vis, summary=MARK, location="Clinic Fixture"))[0])["ev-u"]
    assert r["title"] is None and r["location"] is None and r["virtual"] is False and r["busy"] is True


@pytest.mark.parametrize("vis", ["default", "public", None])
def test_default_and_public_visibility_keep_title(vis):
    extra = {} if vis is None else {"visibility": vis}
    r = by_id(cal(timed("ev-d", 10, **extra))[0])["ev-d"]
    assert r["title"] == "Title ev-d"


def test_private_event_record_carries_no_text_fields_in_any_lane():
    for lane in ("personal", "work"):
        res, _ = cal(timed("ev-p", 10, visibility="confidential", summary=MARK, location="https://meet.example/x"),
                     cfg={**CFG, "connector_lane": lane})
        blob = json.dumps(res.records)
        assert MARK not in blob and "meet.example" not in blob


# ---------- hosted mail triage ----------

def _data(tmp_path, mail_sec):
    d = tmp_path / "data"
    d.mkdir()
    (d / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "mail": mail_sec}))
    return d


HOSTED = [{"provider": "hermes", "account": "mail-fixture", "connector_lane": "work"},
          {"provider": "hermes", "account": "mail-fixture", "connector_lane": "personal", "enabled": False},
          {"provider": "hermes"}, {"account": "mail-fixture"}, {"connector_lane": "work"},
          {"provider": "apple", "connector_lane": "work"}]


@pytest.mark.parametrize("sec", HOSTED)
def test_triage_refuses_hosted_mail_section(tmp_path, sec):
    with pytest.raises(mt.TriageError, match="^mail_reader_hosted$"):
        mt.read_collectors_mail(_data(tmp_path, sec))


def test_hosted_triage_command_never_opens_local_mail(tmp_path):
    touched = []
    stores = (lambda: touched.append("index"), lambda u: touched.append("accounts"), lambda *a: touched.append("b"))
    out = []
    rc = ruby_mail_triage.main(["--data-dir", str(_data(tmp_path, HOSTED[0])), "--business", "w@work.example",
                                "--no-model"], now=NOW, stores=stores,
                               out=type("W", (), {"write": lambda s, x: out.append(x)})())
    assert rc == 1 and json.loads("".join(out)) == {"ok": False, "code": "mail_reader_hosted", "dry_run": True}
    assert touched == []


def test_local_mail_mapping_still_returned_for_work_exclusions(tmp_path):
    sec = {"accounts": {"Work Fixture": "work", "Old Fixture": "ignore"}, "unmapped_lane": "work"}
    assert mt.read_collectors_mail(_data(tmp_path, sec)) == sec
