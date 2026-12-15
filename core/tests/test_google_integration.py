"""Beta 4 proactive Google integration, end to end, offline.

Unlike the per-module suites, nothing between the host and the render is stubbed here: the real
``ruby.google_mail`` / ``ruby.google_agenda`` readers (every page through ``hosted_read._CountRead``), the real
``ruby.google_brief`` gates, the real ``ruby.google_reason`` templates (and its real ``portal_transport`` for the opt-in
ranking) and the real tick / rhythm / ``private_watch`` entry points. Only the installed host dispatch
(``hosted_read._host_dispatch``) is a fake Gmail + Calendar answering synthetic ids-only / event pages, and the one
model POST is a fake ``outbound_http.request``. No network, credential, real account or real profile is touched.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
import types
from contextlib import contextmanager
from datetime import timedelta

import pytest

from conftest import et
from judge_helpers import task
from rhythm_helpers import Routed, rdoc, run, setup
from send_helpers import FakeTelegram
from ruby import google_brief, google_mail, google_reason, outbound_http, paths, private_watch, tick
from ruby.collectors import hosted_read
from ruby.schedule import to_local

GMAIL = "connectors__gmail__FETCH_EMAILS"
GCAL = "connectors__googlecalendar__EVENTS_LIST"
MAIL_ALIAS, CAL_ALIAS = "synth-int-mail", "synth-int-cal"
NT = frozenset({"no_training"})
MON = (2026, 11, 23)
MODEL = "synthetic/rank-model"
TITLE = "SYNTHTITLE"      # in every fake event summary: never in any output or at rest
MID = "SYNTHMID"          # in every fake message / thread id
EID = "SYNTHEVT"          # in every fake event id
TASK = task(1, "2026-11-23", title="Renew library card")
# Owner-only proof (uid and mode bits), flock and the FIFO companion are POSIX; without them (Windows) the brief
# refuses before any dispatch, which test_without_posix_ownership_nothing_is_dispatched checks on every platform.
POSIX_ONLY = pytest.mark.skipif(
    os.name != "posix", reason="POSIX owner-only proof, flock and FIFO companion (non-POSIX refusal tested separately)")


class NoPosixOwnership(types.ModuleType):
    """``os`` as ``ruby.google_brief`` sees it on a host without POSIX ownership or FIFOs (natively: Windows)."""

    def __getattr__(self, name):
        if name in ("getuid", "mkfifo"):
            raise AttributeError(name)
        return getattr(os, name)


# Synthetic mailbox: (message id, Gmail flags). Same reasoning as test_google_mail_signals: 10 unread,
# 5 important, 2 need a reply, 3 urgent; the read message never counts.
MAILBOX = [
    ("01", {"starred"}), ("02", {"important", "direct", "primary", "ask"}),
    ("03", {"important", "automated", "deadline"}), ("04", {"direct", "primary", "deadline"}),
    ("05", {"direct", "primary"}), ("06", {"starred", "automated", "deadline"}),
    ("07", {"direct", "primary", "automated", "ask"}), ("08", {"starred", "direct", "primary"}),
    ("09", {"deadline"}), ("10", {"important", "deadline"}),
    ("R1", {"read", "starred", "important", "direct", "primary", "ask", "deadline"}),
]
# Synthetic agenda relative to ``now``: (minutes from now, duration, summary, extra fields).
AGENDA = [
    (20, 30, f"Team sync {TITLE}-a", {}),                                   # next, meeting prep in 20 min
    (90, 60, f"Interview {TITLE}-b", {}),                                   # overlaps the private one
    (120, 60, f"Doctor {TITLE}-c", {"visibility": "private"}),              # busy, never classified
    (150, 30, f"Declined review {TITLE}-d", {"attendees": [{"self": True, "responseStatus": "declined"}]}),
    (300, 30, f"Lunch {TITLE}-e", {"transparency": "transparent"}),
    (400, 30, f"Cancelled call {TITLE}-f", {"status": "cancelled"}),
]
BRIEF_TEXT = "\n".join([
    "Calendar: 3 timed events in the next 24 h on your primary Google Calendar, next in 20 min, 2 overlapping events.",
    "Gmail: 10 unread - 3 urgent, 2 need a reply, 5 important.",
    "Next actions:",
    "- Resolve 2 overlapping events on your primary Google Calendar: pick which event to attend and tell the other organizer.",
    "- Meeting in 20 min - prep now: check the agenda, your open items and the one decision you need.",
    "- Urgent mail: 3 unread messages flagged urgent - read and answer these first.",
])
NUDGE_TEXT = "\n".join([
    "Resolve 2 overlapping events on your primary Google Calendar: pick which event to attend and tell the other organizer.",
    "Meeting in 20 min - prep now: check the agenda, your open items and the one decision you need.",
])


class FakeHost:
    """The installed host dispatch, faked: Gmail ids-only list pages and Calendar event pages from synthetic data,
    each with a data-use set (``(raw, data_use)`` exactly as ``hosted_read._host_dispatch`` returns)."""

    def __init__(self, base):
        self.base = base
        self.calls: list = []
        self.data_use = {GMAIL: NT, GCAL: NT}
        self.error = {}           # tool -> gateway error code
        self.agenda = AGENDA      # timed events (offsets from ``base``); one all-day event is always added

    def flag(self, query: str):
        hits = [name for name, _labels, terms in google_mail.FLAGS if terms in query]
        assert len(hits) <= 1
        return hits[0] if hits else None

    def gmail(self, args) -> dict:
        flag = self.flag(args["query"])
        ids = [f"{MID}-{mid}" for mid, flags in MAILBOX
               if "read" not in flags and (flag is None or flag in flags)]
        return {"messages": [{"messageId": i, "threadId": f"{i}-T"} for i in ids], "nextPageToken": "",
                "resultSizeEstimate": len(ids)}

    def gcal(self, args) -> dict:
        items = []
        for i, (offset, length, summary, extra) in enumerate(self.agenda):
            start = to_local(self.base + timedelta(minutes=offset))
            items.append({"id": f"{EID}{i:02d}", "status": "confirmed", "summary": summary,
                          "start": {"dateTime": start.isoformat()},
                          "end": {"dateTime": (start + timedelta(minutes=length)).isoformat()}, **extra})
        items.append({"id": f"{EID}99", "status": "confirmed", "summary": f"Holiday {TITLE}-g",
                      "start": {"date": "2026-11-23"}, "end": {"date": "2026-11-24"}})
        return {"kind": "calendar#events", "items": items}

    def __call__(self, tool, args):
        self.calls.append((tool, copy.deepcopy(args)))
        alias = args["connector_alias"]
        if tool in self.error:
            return json.dumps({"error": {"code": self.error[tool], "message": f"{TITLE} detail"}}), frozenset()
        doc = self.gmail(args) if tool == GMAIL else self.gcal(args)
        return json.dumps({"response": doc, "account": alias}), self.data_use[tool]

    def tools(self):
        return [t for t, _ in self.calls]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A named profile ``profiles/ruby-int`` (HERMES_HOME) with Ruby data in its ``workspace``, plus a sibling."""
    h = tmp_path / "profiles" / "ruby-int"
    (h / "workspace").mkdir(parents=True)
    (tmp_path / "profiles" / "other-profile").mkdir()
    for name in ("RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HERMES_HOME", str(h))
    monkeypatch.setenv("RUBY_DATA", str(h / "workspace"))
    google_reason.unbind_inference()
    yield h
    google_reason.unbind_inference()


@pytest.fixture
def ws(home):
    return home / "workspace"


@pytest.fixture
def host(monkeypatch):
    def make(base):
        fake = FakeHost(base)
        monkeypatch.setattr(hosted_read, "_host_dispatch", fake)
        return fake
    return make


def write_cfg(data, **over):
    doc = {"enabled": True, "mail": MAIL_ALIAS, "calendar": CAL_ALIAS, "lane": "personal", "inference": False,
           "delivery": True}
    doc.update(over)
    doc = {k: v for k, v in doc.items() if v is not None}
    p = data / "google_brief.json"
    p.write_text(json.dumps(doc))
    os.chmod(p, 0o600)


def pilot(data):
    paths.set_mode(data, "pilot", by="test", now=et(*MON, 7, 0))


@contextmanager
def companion(data):
    got, errors, stop, ready = [], [], threading.Event(), threading.Event()

    def body():
        try:
            google_brief.companion(data, got.append, stop=stop.is_set, poll=0.02, ready=ready.set)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            ready.set()

    t = threading.Thread(target=body, daemon=True)
    t.start()
    assert ready.wait(5)
    try:
        yield got, errors
    finally:
        stop.set()
        t.join(5)


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


PROVIDER = (TITLE, MID, EID)   # strings that exist only inside the fake provider pages
RAW = PROVIDER + ("2026-11-23", "2026/11", "T08:", "T10:")
RENDERED = ("Gmail: 10 unread", "Resolve 2 overlapping events", "Meeting in 20 min", "Urgent mail:", "primary Google Calendar")


def at_rest_clean(root):
    """No provider string and no rendered Google line in any file of the profile (DB, WAL, logs, state, ...);
    the aliases appear only in the owner's own google_brief.json. (Dates are not scanned at rest: the ordinary
    synthetic Todoist task legitimately carries one.)"""
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        blob = p.read_bytes()
        for needle in PROVIDER + RENDERED:
            assert needle.encode() not in blob, (p.name, needle)
        if p.name != "google_brief.json":
            assert MAIL_ALIAS.encode() not in blob and CAL_ALIAS.encode() not in blob, p.name


def clean_text(text):
    for needle in RAW + (MAIL_ALIAS, CAL_ALIAS, "@", "://"):
        assert needle not in text


def checked_requests(fake):
    """Every dispatch: only the two allowlisted Google tools, bound to their alias, minimal metadata only."""
    assert fake.calls
    for tool, args in fake.calls:
        assert tool in (GMAIL, GCAL)
        if tool == GMAIL:
            assert args["connector_alias"] == MAIL_ALIAS and args["ids_only"] is True
            assert args["include_payload"] is False and args["verbose"] is False
        else:
            assert args["connector_alias"] == CAL_ALIAS and args["calendarId"] == "primary"
            for field in ("description", "location", "organizer", "email", "hangoutLink", "conferenceData"):
                assert field not in args["fields"]


# ---------- foreground: input -> render ----------

@POSIX_ONLY
def test_preview_renders_the_real_signals_from_synthetic_pages(ws, host, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    now = et(*MON, 8, 0)
    fake = host(now)
    write_cfg(ws, delivery=False)
    text = google_brief.preview(ws, now)
    assert text == BRIEF_TEXT
    clean_text(text)
    checked_requests(fake)
    assert fake.tools().count(GCAL) == 1 and fake.tools().count(GMAIL) == 1 + len(google_mail.FLAGS)
    assert sorted(p.name for p in ws.iterdir()) == ["google_brief.json"]     # foreground writes nothing
    out, err = capsys.readouterr()
    assert out == err == ""
    assert not [r for r in caplog.records if any(n in r.getMessage() for n in RAW + RENDERED)]


@POSIX_ONLY
def test_private_watch_brief_prints_the_real_render_only(ws, host, monkeypatch, capsys):
    monkeypatch.setattr(private_watch, "_interactive", lambda: True)
    write_cfg(ws, delivery=False)
    fake = host(None)
    from datetime import datetime, timezone
    fake.base = datetime.now(timezone.utc)
    assert private_watch.main(["--brief"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and out.startswith("Calendar: 3 timed events in the next 24 h") and "Gmail: 10 unread" in out
    clean_text(out)
    at_rest_clean(ws.parent)


@POSIX_ONLY
def test_mail_only_config_never_speaks_about_the_calendar(ws, host):
    now = et(*MON, 8, 0)
    fake = host(now)
    write_cfg(ws, calendar=None)
    text = google_brief.preview(ws, now)
    assert text.startswith("Gmail: 10 unread") and GCAL not in fake.tools()
    lowered = text.lower()
    assert "calendar" not in lowered and "free" not in lowered and "focus" not in lowered


@POSIX_ONLY
@pytest.mark.parametrize("data_use,want", [
    (frozenset({"zero_retention"}), "calendar_unavailable"),
    (frozenset({"no_training", "zero_retention"}), "calendar_unavailable"),
    (frozenset({"allow_training"}), "calendar_unavailable"),
    (["no_training"], "calendar_unavailable"),                     # untyped requirement set: unenforced
])
def test_restricted_or_unenforced_data_use_fails_the_whole_brief(ws, host, data_use, want):
    now = et(*MON, 8, 0)
    fake = host(now)
    fake.data_use[GCAL] = data_use
    write_cfg(ws)
    with pytest.raises(google_brief.GoogleBriefError) as info:
        google_brief.preview(ws, now)
    assert info.value.code == want and info.value.__cause__ is None and info.value.__context__ is None
    assert fake.tools().count(GCAL) == 1                            # stopped at the refused page


@POSIX_ONLY
def test_calendar_outage_is_never_free_time_anywhere(ws, host):
    """A configured Google calendar that cannot be read: no Google line at all, and the ordinary brief never says
    the day is clear (it reports partial coverage instead)."""
    from ruby import rhythm
    now = et(*MON, 8, 0)
    fake = host(now)
    fake.error[GCAL] = "CONNECTION_EXPIRED"
    setup(ws)
    write_cfg(ws)
    tg = FakeTelegram()
    with companion(ws) as (got, errors):
        run(now, {}, Routed(rhythm_docs=[rdoc("brief")]), tg)
        time.sleep(0.3)
    assert got == [] and not errors
    assert GCAL in fake.tools()
    texts = tg.texts()
    assert texts and rhythm.CLEAR_DAY not in texts[0] and rhythm.PARTIAL_DAY in texts[0]
    for t in texts:
        clean_text(t)
    at_rest_clean(ws.parent)


# ---------- scheduled: real tick and rhythm -> owner-only companion ----------

@POSIX_ONLY
def test_real_tick_morning_brief_reaches_only_the_companion(ws, host, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    now = et(*MON, 8, 0)
    fake = host(now)
    setup(ws)                                 # Ruby pilot, rhythm live, Todoist collector, fake router + Telegram
    write_cfg(ws)
    tg = FakeTelegram()
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    with companion(ws) as (got, errors):
        rec = run(now, {"todoist": [TASK]}, r, tg)
        assert wait_for(lambda: got)
        n = len(fake.calls)
        r2 = Routed()
        run(now + timedelta(minutes=10), {"todoist": [TASK]}, r2, tg)
        time.sleep(0.3)
    assert got == [BRIEF_TEXT] and not errors
    assert len(fake.calls) == n                                   # once per slot: no re-read, no retry
    checked_requests(fake)
    # the ordinary brief is unchanged in scope: Todoist still reaches the normal sender ...
    assert rec["rhythm_slot"] == "brief" and rec["rhythm_outcome"] in ("sent", "unconfirmed")
    assert any("Library card renewal" in t for t in tg.texts())
    # ... and nothing Google-derived reaches it, a model prompt, the tick row, a log or anything at rest
    for t in tg.texts():
        clean_text(t)
        assert not any(n in t for n in RENDERED)
    blob = json.dumps([b for _, b in r.posts + r2.posts])
    assert not any(n in blob for n in PROVIDER + RENDERED + (MAIL_ALIAS, CAL_ALIAS))   # (the Todoist due date is ordinary)
    assert not any("google" in k for k in rec) and not any(n in json.dumps(rec, default=str) for n in RENDERED)
    out, err = capsys.readouterr()
    assert out == err == ""
    assert not [x for x in caplog.records if any(n in x.getMessage() for n in RAW + RENDERED)]
    at_rest_clean(ws.parent)


@POSIX_ONLY
def test_real_tick_nudge_between_slots(ws, host):
    now = et(*MON, 10, 0)
    fake = host(now)
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, errors):
        rec = tick.run(now=now)
        assert wait_for(lambda: got)
        n = len(fake.calls)
        tick.run(now=now + timedelta(minutes=10))                # same 30-minute window: nothing read again
        time.sleep(0.3)
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")
    assert got == [NUDGE_TEXT] and not errors and len(fake.calls) == n
    at_rest_clean(ws.parent)


@POSIX_ONLY
def test_delivery_is_off_by_default_and_nothing_is_read(ws, host):
    now = et(*MON, 10, 0)
    fake = host(now)
    pilot(ws)
    write_cfg(ws, delivery=None)                                  # key absent: default false
    tick.run(now=now)
    assert fake.calls == [] and not (ws / "google_private").exists()
    assert google_brief.scheduled(ws, now, slot="nudge") == "delivery_off"
    with pytest.raises(google_brief.GoogleBriefError) as info:    # no owner sink without explicit delivery
        google_brief.companion(ws, print)
    assert info.value.code == "disabled"


@pytest.mark.parametrize("doc", [None, {"enabled": False}])
def test_absent_or_disabled_config_reads_nothing(ws, host, doc):
    now = et(*MON, 8, 0)
    fake = host(now)
    setup(ws)
    if doc is not None:
        write_cfg(ws, **doc)
    run(now, {"todoist": [TASK]}, Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal.")])]),
        FakeTelegram())
    assert fake.calls == [] and not (ws / "google_private").exists()


# ---------- opt-in inference: one checked no-training request, never for the work lane ----------

class FakePortal:
    """``outbound_http.request`` for the model POST only; any other use fails the test."""

    def __init__(self, order):
        self.order = order
        self.posts: list = []

    def __call__(self, method, url, *, body=None, headers=None, timeout, max_bytes, follow_redirects=False):
        assert method == "POST" and url == google_reason.PORTAL_URL and not follow_redirects
        self.posts.append((json.loads(body), dict(headers)))
        content = json.dumps({"order": self.order})
        answer = {"model": MODEL, "choices": [{"finish_reason": "stop",
                                               "message": {"role": "assistant", "content": content}}]}
        return 200, json.dumps(answer).encode()


def bind(monkeypatch, order):
    portal = FakePortal(order)
    monkeypatch.setattr(outbound_http, "request", portal)
    google_reason.bind_inference(google_reason.portal_transport(lambda: "synthetic-token"), model=MODEL)
    return portal


def assert_policy(portal):
    assert len(portal.posts) == 1                                   # exactly one request, no retry
    body, headers = portal.posts[0]
    assert body["provider"] == {"data_collection": "deny", "zdr": True} and body["model"] == MODEL
    assert set(body) == set(google_reason.REQUEST_KEYS)
    user = body["messages"][1]["content"]
    assert not any(ch.isdigit() for ch in user)                     # no Google-derived count travels
    wire = json.dumps(body)
    assert not any(n in wire for n in RAW + RENDERED + (MAIL_ALIAS, CAL_ALIAS))
    assert headers["Authorization"] == "Bearer synthetic-token"


REORDERED = "\n".join(BRIEF_TEXT.split("\n")[:3] + [
    "- Urgent mail: 3 unread messages flagged urgent - read and answer these first.",
    "- Meeting in 20 min - prep now: check the agenda, your open items and the one decision you need.",
    "- Resolve 2 overlapping events on your primary Google Calendar: pick which event to attend and tell the other organizer.",
])


@POSIX_ONLY
def test_opt_in_inference_ranks_the_morning_preview(ws, host, monkeypatch):
    now = et(*MON, 8, 0)
    host(now)
    portal = bind(monkeypatch, ["mail_urgent", "prep_now", "cal_conflict"])
    write_cfg(ws, inference=True, delivery=False)
    assert google_brief.preview(ws, now) == REORDERED
    assert_policy(portal)


@POSIX_ONLY
def test_opt_in_inference_on_the_proactive_tick_path(ws, host, monkeypatch):
    now = et(*MON, 10, 0)
    host(now)
    portal = bind(monkeypatch, ["prep_now", "cal_conflict", "mail_urgent"])
    pilot(ws)
    write_cfg(ws, inference=True)
    with companion(ws) as (got, errors):
        tick.run(now=now)
        assert wait_for(lambda: got)
    assert got == ["\n".join(NUDGE_TEXT.split("\n")[::-1])] and not errors
    assert_policy(portal)
    at_rest_clean(ws.parent)


@POSIX_ONLY
def test_inference_off_never_contacts_the_model(ws, host, monkeypatch):
    now = et(*MON, 8, 0)
    host(now)
    portal = bind(monkeypatch, ["mail_urgent"])
    write_cfg(ws, inference=False, delivery=False)
    assert google_brief.preview(ws, now) == BRIEF_TEXT and portal.posts == []


@POSIX_ONLY
def test_work_lane_never_reaches_a_cloud_model(ws, host, monkeypatch):
    """Ruby keeps WORK-lane content local (no cloud host, no Telegram): even with ``inference`` true and a bound
    no-training route, Google signals of a work lane are ranked by the fixed deterministic order only."""
    now = et(*MON, 10, 0)
    host(now)
    portal = bind(monkeypatch, ["mail_urgent", "prep_now", "cal_conflict"])
    write_cfg(ws, inference=True, lane="work", delivery=False)
    assert google_brief.preview(ws, now) == "\n".join([
        "Calendar: 3 timed events in the next 24 h on your primary Google Calendar, next in 20 min, 2 overlapping events.",
        "Gmail: 10 unread - 3 urgent, 2 need a reply, 5 important.",
        "Next actions:"] + ["- " + line for line in NUDGE_TEXT.split("\n")] + [
        "- Urgent mail: 3 unread messages flagged urgent - read and answer these first."])
    assert portal.posts == []
    pilot(ws)
    write_cfg(ws, inference=True, lane="work")
    with companion(ws) as (got, _):
        tick.run(now=now)
        assert wait_for(lambda: got)
    assert got == [NUDGE_TEXT] and portal.posts == []


@POSIX_ONLY
def test_failed_model_answer_falls_back_to_fixed_templates_once(ws, host, monkeypatch):
    now = et(*MON, 8, 0)
    host(now)
    portal = bind(monkeypatch, ["not_an_action"])
    write_cfg(ws, inference=True, delivery=False)
    assert google_brief.preview(ws, now) == BRIEF_TEXT and len(portal.posts) == 1


# ---------- profile boundaries and the ordinary readers ----------

@POSIX_ONLY
def test_cross_profile_aliases_and_homes_are_refused_before_any_dispatch(ws, home, host, monkeypatch, tmp_path):
    now = et(*MON, 8, 0)
    fake = host(now)
    for alias in ("other-profile", "ruby-int", "default"):
        write_cfg(ws, calendar=alias)
        with pytest.raises(google_brief.GoogleBriefError) as info:
            google_brief.preview(ws, now)
        assert info.value.code == "alias_is_profile"
    write_cfg(ws)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "profiles" / "other-profile"))
    with pytest.raises(google_brief.GoogleBriefError) as info:
        google_brief.preview(ws, now)
    assert info.value.code == "profile_mismatch"
    assert fake.calls == []


def test_ordinary_hosted_read_still_refuses_no_training_pages(ws, host):
    """The subsystem is separate: the generic reader behind ordinary snapshots still refuses restricted data."""
    from ruby.collectors.base import CollectorError
    fake = host(et(*MON, 8, 0))
    for tool, alias, args in ((GMAIL, MAIL_ALIAS, {"query": "in:inbox", "ids_only": True}),
                              (GCAL, CAL_ALIAS, {"calendarId": "primary"})):
        with pytest.raises(CollectorError) as info:
            hosted_read.read(tool, args, account=alias, timeout=5)
        assert info.value.code == "data_use_restricted"
    assert len(fake.calls) == 2


# ---------- Review0 F2 / F3: the read uses the real clock; running and all-day events are never free time ----------

@POSIX_ONLY
def test_slow_ordinary_run_never_shows_prep_for_an_event_already_started(ws, host, monkeypatch):
    """The ordinary 08:00 brief's model run takes four minutes; an interview starts at 08:03. The Google brief that
    follows is read at 08:04 through the real readers: the interview is under way, so no "prep now" and no
    minutes-to-start are shown for it (with the pre-run clock it said "Interview in 3 min - prep now")."""
    from judge_helpers import ROUTER_CFG, collectors
    from router_helpers import FakeClock
    from ruby import rhythm, router
    now = et(*MON, 8, 0)
    fake = host(now)
    fake.agenda = [(3, 60, f"Interview {TITLE}-x", {})]
    setup(ws)
    write_cfg(ws)
    clock = FakeClock()
    real_run = rhythm._run

    def slow_run(*args, **kwargs):
        out = real_run(*args, **kwargs)
        clock.t += 240.0
        return out

    monkeypatch.setattr(rhythm, "_run", slow_run)
    tg = FakeTelegram()
    r = router.Router(dict(ROUTER_CFG), transport=Routed(rhythm_docs=[rdoc("brief")]), clock=clock.monotonic,
                      sleep=clock.sleep)
    with companion(ws) as (got, errors):
        rec = tick.run(now=now, collectors=collectors({}), judge_router=r, clock=clock.monotonic, transport=tg)
        assert wait_for(lambda: got)
    assert rec["rhythm_slot"] == "brief" and not errors
    assert got == ["\n".join([
        "Calendar: 1 timed event in the next 24 h on your primary Google Calendar, all already under way.",
        "Gmail: 10 unread - 3 urgent, 2 need a reply, 5 important.",
        "Next actions:",
        "- Urgent mail: 3 unread messages flagged urgent - read and answer these first.",
        "- Reply queue: 2 threads waiting on your answer (about 10 min).",
        "- Important: 5 unread marked important - skim them today.",
    ])]
    assert "Interview" not in got[0] and "prep now" not in got[0]
    gcal = [args for tool, args in fake.calls if tool == GCAL]
    assert len(gcal) == 1 and gcal[0]["timeMin"].startswith("2026-11-23T08:04:00")
    clean_text(got[0])
    at_rest_clean(ws.parent)


@POSIX_ONLY
def test_running_and_all_day_events_are_never_free_time(ws, host):
    """Real readers, calendar only: an event under way (60 min left) plus a private one later is never a focus
    window, and a day with only an all-day event is "no timed events", never "no events"."""
    now = et(*MON, 10, 0)
    fake = host(now)
    fake.agenda = [(-60, 120, f"Workshop {TITLE}-w", {}), (150, 30, f"Dentist {TITLE}-p", {"visibility": "private"})]
    write_cfg(ws, mail=None, delivery=False)
    text = google_brief.preview(ws, now)
    assert text == "Calendar: 2 timed events in the next 24 h on your primary Google Calendar, next in 2 h 30 min."
    assert "focus" not in text.lower()
    fake.agenda = []
    text = google_brief.preview(ws, now)
    assert text == ("Calendar: no timed events in the next 24 h on your primary Google Calendar "
                    "(all-day events and other calendars not counted).")
    assert "no events" not in text.lower()
    fake.agenda = [(150, 30, f"Planning {TITLE}-q", {})]           # one busy event, and it is the next one
    assert google_brief.preview(ws, now) == "\n".join([
        "Calendar: 1 timed event in the next 24 h on your primary Google Calendar, next in 2 h 30 min.",
        "Next actions:",
        "- Next primary-calendar event starts in 2 h 30 min - a workable focus window (other calendars not checked).",
    ])
    assert GMAIL not in fake.tools()
    clean_text(text)


# ---------- Gate1 Windows: no POSIX ownership -> nothing dispatched, ordinary brief unchanged in scope ----------

@pytest.mark.parametrize("todo", [False, True])
def test_without_posix_ownership_nothing_is_dispatched(ws, host, monkeypatch, capsys, todo):
    """Real readers, real rhythm brief: where owner-only cannot be proven (Windows), an enabled config is refused by
    preview, ``private_watch --brief`` / ``--companion`` and the scheduled hook before any host dispatch; the
    ordinary morning brief still sends the Todoist item, and with nothing else to say never calls the day clear over
    the unchecked Google calendar. Runs on every platform (on POSIX the uid / FIFO calls are hidden from
    ``ruby.google_brief`` only)."""
    from ruby import rhythm
    monkeypatch.setattr(google_brief, "os", NoPosixOwnership("os"))
    now = et(*MON, 8, 0)
    fake = host(now)
    setup(ws)
    write_cfg(ws)
    with pytest.raises(google_brief.GoogleBriefError) as info:
        google_brief.preview(ws, now)
    assert info.value.code == "config_not_owner_only" and info.value.__cause__ is None
    monkeypatch.setattr(private_watch, "_interactive", lambda: True)
    assert private_watch.main(["--brief"]) == 1 and private_watch.main(["--companion"]) == 1
    tg = FakeTelegram()
    if todo:
        r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
        rec = run(now, {"todoist": [TASK]}, r, tg)
    else:
        rec = run(now, {}, Routed(rhythm_docs=[rdoc("brief")]), tg)
    assert fake.calls == []                                       # no Google page was ever requested
    assert rec["rhythm_slot"] == "brief" and rec["rhythm_outcome"] in ("sent", "unconfirmed")
    texts = tg.texts()
    assert texts and all(rhythm.CLEAR_DAY not in t for t in texts)
    if todo:
        assert any("Library card renewal" in t for t in texts)    # other providers keep their scope
    else:
        assert rhythm.PARTIAL_DAY in texts[0]                     # "couldn't check everything", never "clear day"
    assert not any("google" in k for k in rec) and not (ws / "google_private").exists()
    out, err = capsys.readouterr()
    assert out == "" and not any(n in err for n in RAW + (MAIL_ALIAS, CAL_ALIAS))
    if os.name == "posix":   # nothing was dispatched (above); Windows may refuse reads of files SQLite holds locked
        at_rest_clean(ws.parent)
