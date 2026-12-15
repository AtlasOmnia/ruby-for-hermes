"""Beta 4 proactive Google companion (``ruby.google_brief``). Synthetic only: the sibling reducers
(``ruby.google_mail`` / ``ruby.google_agenda``) and templates (``ruby.google_reason``) are stubbed, the router and
Telegram are fakes, and every profile lives under ``tmp_path``. No connector, network or real account is touched."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import types
from contextlib import contextmanager

import pytest

from conftest import et
from judge_helpers import task
from rhythm_helpers import Routed, rdoc, run, setup
from send_helpers import FakeTelegram
from ruby import paths, private_watch, tick
from ruby.collectors.base import CollectorError

MON = (2026, 11, 23)
SAT = (2026, 11, 28)
MARK = "SYNTH7731"   # appears only in the stubbed template text: any copy at rest is a leak
MAIL = {"unread": 4, "important": 2, "reply": 1, "urgent": 1}
AGENDA = {"busy": 3, "next_minutes": 25, "conflicts": 1, "prep_minutes": 20, "prep_kind": "meeting"}
TASK = task(1, "2026-11-23", title="Renew library card")
# Owner-only proof (uid and mode bits), flock and the FIFO companion are POSIX. Without them (Windows) every entry
# refuses before any read or write; that refusal runs on every platform in
# test_without_posix_ownership_every_entry_refuses_before_any_read, so these are skipped there, never weakened.
POSIX_REASON = "POSIX owner-only proof, flock and FIFO companion (non-POSIX refusal tested separately)"
POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason=POSIX_REASON)


class NoPosixOwnership(types.ModuleType):
    """``os`` as ``ruby.google_brief`` sees it on a host without POSIX ownership or FIFOs (natively: Windows)."""

    def __getattr__(self, name):
        if name in ("getuid", "mkfifo"):
            raise AttributeError(name)
        return getattr(os, name)


def gb():
    from ruby import google_brief   # lazily: a missing module fails each test, not collection
    return google_brief


class Fake:
    """Stub sibling modules: records every read / compose call; values may be dicts, junk or exceptions."""

    def __init__(self):
        self.reads, self.composed = [], []
        self.mail, self.agenda, self.text = dict(MAIL), dict(AGENDA), None

    def signals(self, source):
        def fn(section, now):
            self.reads.append((source, dict(section), now))
            value = self.mail if source == "mail" else self.agenda
            if isinstance(value, BaseException):
                raise value
            return dict(value) if type(value) is dict else value
        return fn

    def compose(self, mail, agenda, *, slot, inference=False):
        self.composed.append((mail, agenda, slot, inference))
        if isinstance(self.text, BaseException):
            raise self.text
        if self.text is not None:
            return self.text
        parts = []
        if mail and mail["urgent"]:
            parts.append(f"{mail['urgent']} urgent")
        if agenda and agenda["prep_minutes"] >= 0:
            parts.append(f"prep in {agenda['prep_minutes']} min")
        return f"{MARK} {slot}: " + ", ".join(parts) if parts else ""


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    mods = {"google_mail": f.signals("mail"), "google_agenda": f.signals("calendar")}
    for name, fn in mods.items():
        m = types.ModuleType(f"ruby.{name}")
        m.signals = fn
        monkeypatch.setitem(sys.modules, f"ruby.{name}", m)
    r = types.ModuleType("ruby.google_reason")
    r.compose = f.compose
    monkeypatch.setitem(sys.modules, "ruby.google_reason", r)
    return f


@pytest.fixture
def ws(data_dir, tmp_path, monkeypatch):
    """A bound profile: HERMES_HOME = tmp_path, Ruby data = <HERMES_HOME>/workspace (hosted_read._profile)."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    return data_dir


def write_cfg(data, mode=0o600, **over):
    doc = {"enabled": True, "mail": "synthetic-mail", "calendar": "synthetic-cal", "lane": "personal",
           "delivery": True}
    doc.update(over)
    doc = {k: v for k, v in doc.items() if v is not None}
    p = data / "google_brief.json"
    p.write_text(json.dumps(doc))
    os.chmod(p, mode)
    return p


def pilot(data):
    paths.set_mode(data, "pilot", by="test", now=et(*MON, 7, 0))


@contextmanager
def companion(data):
    got, errors, stop, ready = [], [], threading.Event(), threading.Event()

    def body():
        try:
            gb().companion(data, got.append, stop=stop.is_set, poll=0.02, ready=ready.set)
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


def leak_free(root):
    for p in root.rglob("*"):
        if p.is_file() and not p.is_symlink():
            assert MARK.encode() not in p.read_bytes(), p


def code(fn):
    with pytest.raises(gb().GoogleBriefError) as info:
        fn()
    exc = info.value
    assert exc.__cause__ is None and exc.__context__ is None   # fixed code only, never a chained provider error
    return exc.code


# ---------- config ----------

def test_config_defaults_are_off_and_explicit():
    cfg = gb().parse({"mail": "my-mail", "lane": "work"})
    assert cfg == {"enabled": False, "mail": "my-mail", "calendar": None, "lane": "work", "inference": False,
                   "delivery": False}


@pytest.mark.parametrize("doc", [
    None, [], {}, {"enabled": True, "lane": "work"},                                  # no alias at all
    {"enabled": True, "mail": "my-mail"},                                              # lane required
    {"enabled": True, "mail": "my-mail", "lane": "family"},
    {"enabled": "yes", "mail": "my-mail", "lane": "work"},
    {"enabled": True, "mail": "my-mail", "lane": "work", "delivery": 1},
    {"enabled": True, "mail": "my-mail", "lane": "work", "inference": None},
    {"enabled": True, "mail": "My Mail", "lane": "work"},
    {"enabled": True, "mail": ["my-mail"], "lane": "work"},
    {"enabled": True, "mail": "my-mail", "lane": "work", "todoist": "x"},              # unknown key
    {"enabled": True, "mail": "my-mail", "lane": "work", "profile": "omh"},
])
def test_config_refusals(doc):
    assert code(lambda: gb().parse(doc)) == "config_invalid"


def test_absent_config_is_off_and_creates_nothing(ws):
    assert gb().load_config(ws) is None
    assert list(ws.iterdir()) == []


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o602])
def test_config_must_be_owner_only(ws, mode):
    write_cfg(ws, mode=mode)
    assert code(lambda: gb().load_config(ws)) == "config_not_owner_only"


def test_config_symlink_refused(ws, tmp_path):
    real = write_cfg(tmp_path)
    (ws / "google_brief.json").symlink_to(real)
    assert code(lambda: gb().load_config(ws)) == "config_not_owner_only"


@POSIX_ONLY
@pytest.mark.parametrize("alias", ["default", "ruby-main", "other-one"])
def test_alias_is_never_a_profile_name(tmp_path, monkeypatch, alias):
    home = tmp_path / "profiles" / "ruby-main"
    (home / "workspace").mkdir(parents=True)
    (tmp_path / "profiles" / "other-one").mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_DATA", str(home / "workspace"))
    write_cfg(home / "workspace", calendar=alias)
    assert code(lambda: gb().load_config(home / "workspace")) == "alias_is_profile"


# ---------- foreground preview ----------

@POSIX_ONLY
def test_preview_reads_only_through_protected_sections(ws, fake):
    write_cfg(ws, inference=True, delivery=False)
    now = et(*MON, 10, 0)
    text = gb().preview(ws, now)
    assert text == f"{MARK} preview: 1 urgent, prep in 20 min"
    assert [(s, sec) for s, sec, _ in fake.reads] == [
        ("mail", {"provider": "hermes", "account": "synthetic-mail", "connector_lane": "personal", "timeout_s": 20}),
        ("calendar", {"provider": "hermes", "account": "synthetic-cal", "connector_lane": "personal",
                      "timeout_s": 20})]
    assert all(at == now and at.utcoffset() is not None for *_, at in fake.reads)
    assert fake.composed == [(MAIL, AGENDA, "preview", True)]
    assert sorted(p.name for p in ws.iterdir()) == ["google_brief.json"]   # foreground: no state, no files


@POSIX_ONLY
def test_preview_requires_explicit_enable(ws, fake):
    write_cfg(ws, enabled=False)
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == "disabled"
    assert fake.reads == []


@POSIX_ONLY
def test_missing_calendar_is_never_free_time(ws, fake):
    write_cfg(ws, calendar=None)
    fake.mail = {"unread": 0, "important": 0, "reply": 0, "urgent": 0}
    text = gb().preview(ws, et(*MON, 10, 0))
    assert fake.composed[0][1] is None and [s for s, *_ in fake.reads] == ["mail"]
    assert "Calendar" in text and "not set up" in text and "clear" not in text.lower()
    fake.text = "Your afternoon is free for focus work."
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == "text_unsafe"
    fake.text = "Good time to schedule the review."
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == "text_unsafe"


@POSIX_ONLY
@pytest.mark.parametrize("source,value,want", [
    ("mail", {"unread": 1, "important": 2, "reply": 0, "urgent": 0}, "mail_invalid"),     # important > unread
    ("mail", {"unread": True, "important": 0, "reply": 0, "urgent": 0}, "mail_invalid"),
    ("mail", {"unread": 501, "important": 0, "reply": 0, "urgent": 0}, "mail_invalid"),
    ("mail", {"unread": 1, "important": 0, "reply": 0, "urgent": 0, "subject": 0}, "mail_invalid"),
    ("mail", {"unread": "private subject"}, "mail_invalid"),
    ("mail", CollectorError("data_use_restricted"), "mail_unavailable"),
    ("mail", RuntimeError("private subject"), "mail_unavailable"),
    ("calendar", dict(AGENDA, next_minutes=1441), "calendar_invalid"),
    ("calendar", dict(AGENDA, prep_kind="Board dinner"), "calendar_invalid"),
    ("calendar", dict(AGENDA, conflicts=-1), "calendar_invalid"),
    ("calendar", {k: v for k, v in AGENDA.items() if k != "prep_kind"}, "calendar_invalid"),
    ("calendar", CollectorError("connection_expired"), "calendar_unavailable"),
])
def test_signals_fail_closed_with_fixed_codes(ws, fake, source, value, want):
    write_cfg(ws)
    setattr(fake, "mail" if source == "mail" else "agenda", value)
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == want
    assert fake.composed == []   # a failed configured source never becomes a partial (or "free") answer


@POSIX_ONLY
@pytest.mark.parametrize("text", [
    ["not text"], 7, "x" * 501, "Line one\x1b[2J", "Reply\u202eflipped", "I sent the reply for you.",
    "Write to someone@example.com", "Open https://example.invalid/x", "Due 2026-11-23",
    "Thread 18c2f9a7b3d4e5f6 waiting",
])
def test_unsafe_reason_text_is_refused(ws, fake, text):
    write_cfg(ws)
    fake.text = text
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) in ("text_invalid", "text_unsafe")


@POSIX_ONLY
def test_reason_crash_text_never_leaks(ws, fake):
    write_cfg(ws)
    fake.text = RuntimeError(f"{MARK} private subject")
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == "reason_failed"


@pytest.mark.parametrize("case", ["HOLD", "STOP", "demo", "mismatch", "missing_module"])
def test_guards_refuse_before_any_read(ws, fake, tmp_path, monkeypatch, case):
    write_cfg(ws)
    if case in ("HOLD", "STOP"):
        (ws / case).touch()
    elif case == "demo":
        (ws / "collectors.json").write_text('{"firewall":{"environment":"demo","strict":true}}')
    elif case == "mismatch":
        other = tmp_path / "other"
        other.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(other))
    else:
        monkeypatch.setitem(sys.modules, "ruby.google_mail", None)   # sibling not installed: import fails
    with pytest.raises(gb().GoogleBriefError):
        gb().preview(ws, et(*MON, 10, 0))
    assert fake.reads == []


@POSIX_ONLY
def test_hold_during_read_blocks_display(ws, fake):
    write_cfg(ws)

    def read(section, now):
        (ws / "HOLD").touch()   # the owner pauses while the read is in flight
        return dict(AGENDA)
    sys.modules["ruby.google_agenda"].signals = read
    assert code(lambda: gb().preview(ws, et(*MON, 10, 0))) == "held"


# ---------- scheduled companion ----------

@pytest.mark.parametrize("cfg,want", [(None, "disabled"),
                                      pytest.param({"enabled": False}, "disabled", marks=POSIX_ONLY),
                                      pytest.param({"delivery": False}, "delivery_off", marks=POSIX_ONLY)])
def test_scheduled_off_by_default_reads_nothing(ws, fake, cfg, want):
    pilot(ws)
    if cfg is not None:
        write_cfg(ws, **cfg)
    assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == want
    assert gb().tick(ws, et(*MON, 10, 0), rcfg=__import__("ruby.rhythm").rhythm.parse_config(None)) == want
    assert fake.reads == [] and not (ws / "google_private").exists()


@contextmanager
def _null():
    yield None


@POSIX_ONLY
def test_scheduled_codes_and_once_per_slot(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, errors):
        assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == "offered"
        assert gb().scheduled(ws, et(*MON, 10, 20), slot="nudge") == "repeated"   # same 30-min window
        assert gb().scheduled(ws, et(*MON, 10, 0), slot="bogus") == "slot_invalid"
        assert gb().scheduled(ws, et(*MON, 10, 30), slot="nudge", held=lambda: True) == "held"
        fake.text = ""
        assert gb().scheduled(ws, et(*MON, 11, 0), slot="nudge") == "nothing"
        assert wait_for(lambda: got)
    assert got == [f"{MARK} nudge: 1 urgent, prep in 20 min"] and not errors
    assert len(fake.reads) == 4
    state = json.loads((ws / "google_private" / "state.json").read_text())
    assert state == {"v": 1, "date": "2026-11-23", "keys": ["nudge-1000", "nudge-1100"]}   # schedule keys only
    leak_free(ws.parent)


@POSIX_ONLY
def test_no_listener_reads_nothing_and_claims_nothing(ws, fake):
    pilot(ws)
    write_cfg(ws)
    assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == "no_listener"
    assert fake.reads == [] and not (ws / "google_private" / "state.json").exists()


@POSIX_ONLY
@pytest.mark.parametrize("case,want", [("shadow", "not_pilot"), ("work_weekend", "lane_off_band"),
                                       ("overnight", "quiet"), ("live_firewall", "firewall")])
def test_scheduled_policy_refusals(ws, fake, case, want):
    if case != "shadow":
        pilot(ws)
    write_cfg(ws, lane="work" if case == "work_weekend" else "personal")
    if case == "live_firewall":
        (ws / "collectors.json").write_text('{"firewall":{"environment":"synthetic","strict":true}}')
    now = et(*SAT, 10, 0) if case == "work_weekend" else et(*MON, 23, 30) if case == "overnight" else et(*MON, 10, 0)
    with companion(ws) if case != "live_firewall" else _null():
        got = gb().scheduled(ws, now, slot="nudge")
    assert got == want or (case == "live_firewall" and got.startswith("firewall"))
    assert fake.reads == []


@POSIX_ONLY
def test_personal_lane_runs_on_weekend(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, _):
        assert gb().scheduled(ws, et(*SAT, 10, 0), slot="nudge") == "offered"
        assert wait_for(lambda: got)


@POSIX_ONLY
def test_daily_budget(ws, fake, monkeypatch):
    pilot(ws)
    write_cfg(ws)
    monkeypatch.setattr(gb(), "DAILY_ATTEMPTS", 1)
    with companion(ws):
        assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == "offered"
        assert gb().scheduled(ws, et(*MON, 10, 30), slot="nudge") == "budget"
    assert len(fake.reads) == 2


@POSIX_ONLY
def test_named_slots_are_never_starved_by_nudges(ws, fake, monkeypatch):
    """Review0 F1: the nudge budget never uses up the brief / midday / wrap slots (each still once a day)."""
    pilot(ws)
    write_cfg(ws)
    monkeypatch.setattr(gb(), "DAILY_ATTEMPTS", 2)
    with companion(ws) as (got, errors):
        assert gb().scheduled(ws, et(*MON, 8, 0), slot="brief") == "offered"
        assert gb().scheduled(ws, et(*MON, 8, 30), slot="nudge") == "offered"
        assert gb().scheduled(ws, et(*MON, 9, 0), slot="nudge") == "offered"
        assert gb().scheduled(ws, et(*MON, 9, 30), slot="nudge") == "budget"        # nudges: capped
        assert gb().scheduled(ws, et(*MON, 11, 30), slot="midday") == "offered"    # named slots: reserved
        assert gb().scheduled(ws, et(*MON, 18, 0), slot="wrap") == "offered"
        assert gb().scheduled(ws, et(*MON, 18, 10), slot="wrap") == "repeated"
        assert wait_for(lambda: len(got) == 5)
    assert not errors and len(fake.reads) == 10


@POSIX_ONLY
def test_default_nudge_budget_covers_every_band_window(ws):
    """Every 30-minute window of the default bands (08:00-23:00) can nudge once, and the three named slots on top."""
    from datetime import timedelta
    t = et(*MON, 8, 0)
    keys = []
    while t < et(*MON, 23, 0):
        key = gb().slot_key("nudge", t)
        assert gb()._claim(ws, t, key) is True, key
        keys.append(key)
        t += timedelta(minutes=30)
    assert len(keys) == 30 == gb().DAILY_ATTEMPTS
    for slot in ("brief", "midday", "wrap"):
        assert gb()._claim(ws, et(*MON, 22, 45), slot) is True
    assert gb()._claim(ws, et(*MON, 22, 50), "nudge-2230") is False            # state still valid, once per key
    with pytest.raises(gb().GoogleBriefError) as info:
        gb()._claim(ws, et(*MON, 23, 30), "nudge-2330")
    assert info.value.code == "budget"
    state = json.loads((ws / "google_private" / "state.json").read_text())
    assert len(state["keys"]) == 33 and all(gb()._KEY.fullmatch(k) for k in state["keys"])


def test_rhythm_slot_reads_with_the_clock_after_the_ordinary_run(ws, fake, monkeypatch):
    """Review0 F2: the rhythm hook passes the time *after* the ordinary run (its model call can take minutes), so
    minutes-to-event are never measured from a stale clock."""
    from datetime import timedelta
    from judge_helpers import ROUTER_CFG, collectors
    from router_helpers import FakeClock
    from ruby import rhythm, router
    setup(ws)
    write_cfg(ws)
    clock = FakeClock()
    real_run = rhythm._run
    seen = []

    def slow_run(*args, **kwargs):
        out = real_run(*args, **kwargs)
        clock.t += 240.0                       # the ordinary model run took four minutes
        return out

    def record(data, now, *, slot, held=None):
        seen.append((slot, now))
        return "recorded"

    monkeypatch.setattr(rhythm, "_run", slow_run)
    monkeypatch.setattr(gb(), "scheduled", record)
    now = et(*MON, 8, 0)
    r = router.Router(dict(ROUTER_CFG), transport=Routed(rhythm_docs=[rdoc("brief")]), clock=clock.monotonic,
                      sleep=clock.sleep)
    t0 = clock.t
    tick.run(now=now, collectors=collectors({}), judge_router=r, clock=clock.monotonic, transport=FakeTelegram())
    brief = [n for s, n in seen if s == "brief"]
    assert brief and brief[0] - now >= timedelta(seconds=240)
    assert brief[0] - now <= timedelta(seconds=clock.t - t0)


@POSIX_ONLY
def test_unsafe_state_or_sink_fails_closed(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws):
        fifo = ws / "google_private" / "companion.fifo"
        os.chmod(fifo, 0o666)
        assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == "sink_unsafe"
        os.chmod(fifo, 0o600)
        (ws / "google_private" / "state.json").write_text('{"v":1,"date":"x","keys":["Subject: hi"]}')
        os.chmod(ws / "google_private" / "state.json", 0o600)
        assert gb().scheduled(ws, et(*MON, 10, 0), slot="nudge") == "state_invalid"
    assert fake.reads == []


@POSIX_ONLY
def test_companion_drops_malformed_frames_and_refuses_twice(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, errors):
        fd = gb()._open_sink(ws)
        try:
            os.write(fd, b"no frame start\n")
            os.write(fd, b"\x1e\xff\xfe\n")
            os.write(fd, b"\x1eok\x1b[2J\n")
        finally:
            os.close(fd)
        assert gb()._emit(ws, "Synthetic line\nsecond") == "offered"
        assert wait_for(lambda: got)
        assert code(lambda: gb().companion(ws, print)) == "companion_running"
    assert got == ["Synthetic line\nsecond"] and not errors
    assert not (ws / "google_private" / "companion.fifo").exists()   # removed on exit


@POSIX_ONLY
def test_companion_drops_line_when_held_before_display(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, errors):
        (ws / "HOLD").touch()
        assert gb()._emit(ws, f"{MARK} late") == "offered"
        assert wait_for(lambda: errors)
    assert got == [] and [e.code for e in errors] == ["held"]


# ---------- real tick and scheduled brief ----------

@POSIX_ONLY
def test_scheduled_brief_through_real_tick_and_rhythm(ws, fake):
    setup(ws)                     # Ruby pilot, rhythm live, invented collectors, fake router + Telegram
    write_cfg(ws)
    tg = FakeTelegram()
    r = Routed(rhythm_docs=[rdoc("brief", [("todoist:1", "Library card renewal is due today.")])])
    with companion(ws) as (got, errors):
        rec = run(et(*MON, 8, 0), {"todoist": [TASK]}, r, tg)
        assert wait_for(lambda: got)
        r2 = Routed()
        run(et(*MON, 8, 10), {"todoist": [TASK]}, r2, tg)
        time.sleep(0.2)
    assert got == [f"{MARK} brief: 1 urgent, prep in 20 min"] and not errors
    assert [s for s, *_ in fake.reads] == ["mail", "calendar"]            # claimed once, before the reads
    assert fake.composed[0][2] == "brief"
    assert rec["rhythm_slot"] == "brief" and rec["rhythm_outcome"] in ("sent", "unconfirmed")
    assert tg.texts() and all(MARK not in t for t in tg.texts())           # never through the normal sender
    assert all(MARK not in json.dumps(b) for _, b in r.posts + r2.posts)   # never in a model prompt
    assert not any("google" in k for k in rec)
    leak_free(ws.parent)                                                   # no DB / log / snapshot copy


@POSIX_ONLY
def test_nudge_through_real_tick_without_rhythm(ws, fake):
    pilot(ws)
    write_cfg(ws)
    with companion(ws) as (got, errors):
        rec = tick.run(now=et(*MON, 10, 0))
        assert wait_for(lambda: got)
        again = tick.run(now=et(*MON, 10, 10))
        time.sleep(0.2)
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")    # the ordinary tick is unchanged
    assert again["decision"] == "interval_not_due"
    assert got == [f"{MARK} nudge: 1 urgent, prep in 20 min"] and not errors
    assert len(fake.reads) == 2
    leak_free(ws.parent)


def test_tick_unchanged_without_google_config(ws, fake):
    pilot(ws)
    rec = tick.run(now=et(*MON, 10, 0))
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")
    assert fake.reads == [] and not (ws / "google_private").exists()


@POSIX_ONLY
@pytest.mark.parametrize("case", ["outage", "invalid", "crash", "stale"])
def test_tick_failures_emit_nothing_and_never_retry(ws, fake, monkeypatch, case):
    pilot(ws)
    write_cfg(ws)
    if case == "outage":
        fake.agenda = CollectorError("connection_expired")
    elif case == "invalid":
        fake.mail = {"unread": 1, "important": 0, "reply": 0, "urgent": 2}
    elif case == "crash":
        fake.text = RuntimeError(f"{MARK} private subject")
    else:
        monkeypatch.setattr(gb(), "STALE_S", -1.0)
    with companion(ws) as (got, errors):
        rec = tick.run(now=et(*MON, 10, 0))
        n = len(fake.reads)
        tick.run(now=et(*MON, 10, 10))
        time.sleep(0.2)
    assert got == [] and not errors and n >= 1 and len(fake.reads) == n
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")
    leak_free(ws.parent)


@pytest.mark.parametrize("google", [False, True])
def test_ordinary_brief_never_claims_clear_day_over_an_outside_google_calendar(ws, fake, google):
    setup(ws)
    if google:
        write_cfg(ws, delivery=False)
    tg = FakeTelegram()
    from ruby import rhythm
    run(et(*MON, 8, 0), {}, Routed(rhythm_docs=[rdoc("brief")]), tg)
    text = tg.texts()[0]
    assert (rhythm.PARTIAL_DAY in text) is google and (rhythm.CLEAR_DAY in text) is not google
    assert fake.reads == []


# ---------- private_watch ----------

@pytest.fixture
def tty(monkeypatch):
    monkeypatch.setattr(private_watch, "_interactive", lambda: True)


@POSIX_ONLY
def test_watch_brief_prints_preview_only(ws, fake, tty, capsys):
    write_cfg(ws, delivery=False)
    assert private_watch.main(["--brief"]) == 0
    out, err = capsys.readouterr()
    assert out.strip().startswith(f"{MARK} preview") and not err
    assert "synthetic" not in out
    assert sorted(p.name for p in ws.iterdir()) == ["google_brief.json"]


@POSIX_ONLY
def test_watch_brief_refusals(ws, fake, monkeypatch, capsys):
    write_cfg(ws)
    monkeypatch.setattr(private_watch, "_interactive", lambda: False)
    assert private_watch.main(["--brief"]) == 2 and private_watch.main(["--companion"]) == 2
    monkeypatch.setattr(private_watch, "_interactive", lambda: True)
    assert private_watch.main(["--brief", "--mail", "x"]) == 2
    assert private_watch.main(["--brief", "--companion"]) == 2
    fake.text = RuntimeError(f"{MARK} private")
    assert private_watch.main(["--brief"]) == 1
    (ws / "STOP").touch()
    assert private_watch.main(["--companion"]) == 1
    out, err = capsys.readouterr()
    assert MARK not in out + err and "private" not in out + err
    assert len(fake.reads) == 2


# ---------- hosts without POSIX ownership (Windows) ----------

def test_without_posix_ownership_every_entry_refuses_before_any_read(ws, fake, monkeypatch, capsys):
    """Gate1 Windows: owner-only cannot be proven without a uid and mode bits, and there is no FIFO companion, so an
    enabled config is refused by preview, scheduled, tick, the companion and ``private_watch`` with one fixed code,
    before any read, compose or write; the ordinary tick still runs and no Google state is created. Runs on every
    platform: natively on Windows ``os`` has neither; on POSIX both are hidden from ``ruby.google_brief`` only."""
    from ruby import rhythm
    monkeypatch.setattr(gb(), "os", NoPosixOwnership("os"))
    pilot(ws)
    write_cfg(ws)
    now = et(*MON, 10, 0)
    assert code(lambda: gb().load_config(ws)) == "config_not_owner_only"
    assert code(lambda: gb().preview(ws, now)) == "config_not_owner_only"
    assert gb().scheduled(ws, now, slot="nudge") == "config_not_owner_only"
    assert gb().scheduled(ws, now, slot="brief") == "config_not_owner_only"
    assert gb().tick(ws, now, rcfg=rhythm.parse_config(None)) == "config_not_owner_only"
    assert code(lambda: gb().companion(ws, print)) == "config_not_owner_only"
    assert gb().covers_calendar(ws) is True                 # unverifiable config: the ordinary brief never says clear
    monkeypatch.setattr(private_watch, "_interactive", lambda: True)
    assert private_watch.main(["--brief"]) == 1 and private_watch.main(["--companion"]) == 1
    rec = tick.run(now=now)
    assert (rec["decision"], rec["reason"]) == ("ran_noop", "s1_skeleton")   # the ordinary tick is unchanged
    assert not any("google" in k for k in rec)
    assert fake.reads == [] and fake.composed == []
    assert not (ws / "google_private").exists()
    out, err = capsys.readouterr()
    assert out == "" and MARK not in err and "synthetic" not in err
    if os.name == "posix":   # no read happened (above); Windows may refuse byte reads of files SQLite holds locked
        leak_free(ws.parent)
