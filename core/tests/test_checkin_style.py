"""Check-in style (Ruby Controls ``follow_through.check_in_style``: adaptive / conversational / quick_replies).

Settings: optional, validated, digest-bound through preview -> save, backwards compatible (older files, previews and
descriptions are byte-identical to the pre-style baseline), carried through every upgrade helper, never silently
dropped by a save. An absent style is adaptive (the approved default); unusable settings fail safe to quick_replies.
Rendering: only the Day Driver completion check changes; quick_replies is the exact legacy text
(soft vs accepted); conversational never carries the menu (fallback wordings included); adaptive adds the fixed hint
only on the first check of the day and after an unanswered check that had none. The real tick -> driver -> Live.send
path with a fake Telegram proves the texts that leave, that explicit replies keep working in every style through the
authenticated reply path, and that a style changes no send, cap, request or approval. Invented data only.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dayplan_helpers import World, blocks, events, item, q, run, t, task
from send_helpers import CHAT, FakeTelegram
from test_dayplan_live import (TICKS, check_msg, hands_incoming, incoming, plan_doc, plan_msg, planned, reply,  # noqa: F401
                               sent, world)
from test_dayplan_live import queues  # noqa: F401  (fixture)

MENU_SOFT = "done? Reply done · +30 · later · skip"
MENU_ACCEPTED = "done? Reply done · +30 · later · tomorrow · skip"
NOW = datetime(2026, 11, 23, 14, tzinfo=timezone.utc)

# Pre-style baseline (computed from this tree before the check-in style change): older settings digest, describe and
# preview exactly as before this change.
BASE_DIGEST = {"v1": "7638a5870fd84586b924dc1c7ebc01dbd360f97b398812d44610b0e47b2401df",
               "v1_gentle": "7fa7ab6861e515e7c1003c4ac2314d9bfd632420714c9d15dbd464a6dba17ae6",
               "v3": "dd1a4140769ecc1ed423b450899b5a129e79337b4771a2bcaab18fbde6003ba9",
               "v4_default": "059d3c8ca298ddfda9f70ef48ddba71d573b9a1c442db7f075dbfd19c40b808c"}
BASE_DESCRIBE = {None: "c54bfd835f28fda31a42c3623d475c3d59fa2cd523d37f9d345686d024d7a335",
                 "ruby-controls/v2": "e720cd51d57b953c02df7e9398e2fedf61e5730415b6f928972428d96c4b7b7a",
                 "ruby-controls/v3": "054ff6f25a37228a65c818ec2dae5de1835931e0b5964738066acbb5617ff61d"}
BASE_PREVIEW_V1_GENTLE = "7f61932f33b0bdfdfb0c58725773b868467e3fbce8c23fae6b577e044d6134cb"
BASE_PREVIEW_V4_DEFAULT = "9f24e32b22deac92020b743db9eb2940bdd29022b5bd355ba62447be9664df8c"


def _h(o) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()


def _c():
    from ruby import controls
    return controls


@pytest.fixture
def rdata(tmp_path):
    """A data dir whose profile is ``ruby`` (controls.profile_of = the parent directory name)."""
    d = tmp_path / "ruby" / "workspace"
    d.mkdir(parents=True)
    return d


ABSENT = object()


def v1(style=ABSENT, **ft):
    doc = {"schema": "ruby-controls/v1", "profile": "ruby", "follow_through": dict(ft)}
    if style is not ABSENT:
        doc["follow_through"]["check_in_style"] = style
    return doc


def v4(style=ABSENT):
    doc = _c().to_v4(None, NOW)
    if style is not ABSENT:
        doc["follow_through"]["check_in_style"] = style
    return doc


def save(data, doc, base=None, **kw):
    c = _c()
    pv = c.preview(data, doc, NOW)
    return c.save(data, doc, base_revision=c.read_revision(data) if base is None else base, now=NOW,
                  digest=pv["digest"], **kw)


# ---- settings: validation, compatibility, round trip ---------------------------------------------------------------

def test_older_documents_are_digest_identical_to_the_pre_style_baseline():
    c = _c()
    assert c.digest(c.validate(v1(), profile="ruby")) == BASE_DIGEST["v1"]
    assert c.digest(c.validate(v1(tone="gentle"), profile="ruby")) == BASE_DIGEST["v1_gentle"]
    v3 = {"schema": "ruby-controls/v3", "profile": "ruby", "support_schedule": None, "support_boost": None}
    assert c.digest(c.validate(v3, profile="ruby")) == BASE_DIGEST["v3"]
    assert c.digest(c.validate(v4(), profile="ruby")) == BASE_DIGEST["v4_default"]
    for doc in (v1(), v4()):
        assert "check_in_style" not in c.validate(doc, profile="ruby")["follow_through"]   # never filled in
    assert "check_in_style" not in c.FOLLOW_DEFAULTS


def test_older_describe_and_preview_bytes_are_unchanged(rdata):
    c = _c()
    for k, want in BASE_DESCRIBE.items():
        assert _h(c.describe(k)) == want, k
    assert _h(c.preview(rdata, v1(tone="gentle"), NOW)) == BASE_PREVIEW_V1_GENTLE
    assert _h(c.preview(rdata, v4(), NOW)) == BASE_PREVIEW_V4_DEFAULT


def test_describe_v4_lists_the_styles_and_the_default():
    c = _c()
    d = c.describe_v4()
    assert d["check_in_styles"] == ["adaptive", "conversational", "quick_replies"]
    assert d["check_in_style_default"] == "adaptive"           # absent = the approved default
    assert d["contract_sha256"] == c.CONTRACT_V4_SHA256       # the pinned v4 contract handshake is untouched


@pytest.mark.parametrize("style", ["adaptive", "conversational", "quick_replies"])
@pytest.mark.parametrize("make", [v1, v4], ids=["v1", "v4"])
def test_each_style_validates_and_binds_the_digest(style, make):
    c = _c()
    norm = c.validate(make(style), profile="ruby")
    assert norm["follow_through"]["check_in_style"] == style
    assert c.digest(norm) != c.digest(c.validate(make(), profile="ruby"))
    others = {c.digest(c.validate(make(s), profile="ruby")) for s in c.CHECK_IN_STYLES if s != style}
    assert c.digest(norm) not in others


@pytest.mark.parametrize("bad", ["Adaptive", "quick replies", "menu", "", None, 1, True, ["adaptive"],
                                 {"style": "adaptive"}])
@pytest.mark.parametrize("make", [v1, v4], ids=["v1", "v4"])
def test_invalid_styles_are_refused_with_a_fixed_code(bad, make):
    c = _c()
    with pytest.raises(c.ControlsError) as ei:
        c.validate(make(bad), profile="ruby")
    assert ei.value.code == "invalid:check_in_style"


def test_a_neighbouring_unknown_key_is_still_unknown_field():
    c = _c()
    doc = v4("adaptive")
    doc["follow_through"]["check_in_styles"] = "adaptive"
    with pytest.raises(c.ControlsError) as ei:
        c.validate(doc, profile="ruby")
    assert ei.value.code == "unknown_field"


def test_preview_save_status_effective_round_trip(rdata):
    c = _c()
    pv = c.preview(rdata, v4("conversational"), NOW)
    assert pv["effects"]["check_in_style"] == "conversational" and pv["effects"]["permissions_change"] is False
    with pytest.raises(c.ControlsError) as ei:      # a different style than the one previewed is not saved
        c.save(rdata, v4("quick_replies"), base_revision=0, now=NOW, digest=pv["digest"])
    assert ei.value.code == "digest_mismatch"
    res = c.save(rdata, v4("conversational"), base_revision=0, now=NOW, digest=pv["digest"])
    assert res == {"revision": 1, "digest": pv["digest"]}
    raw = json.loads((rdata / "controls" / "settings.json").read_text())
    assert raw["follow_through"]["check_in_style"] == "conversational"
    norm, state, _ = c.read_settings(rdata)
    assert state == "ok" and c.digest(norm) == pv["digest"]
    st = c.status(rdata, NOW)
    assert st["settings"]["follow_through"]["check_in_style"] == "conversational"
    assert st["settings"]["digest"] == pv["digest"]
    eff = c.effective(rdata, NOW)
    assert eff.check_in_style == "conversational"
    # the acknowledgement the tick writes carries the same digest, so the page reads "Loaded"
    c.acknowledge(rdata, eff, now=NOW, tick_id="t1")
    assert c.status(rdata, NOW)["loaded"] is True
    # every other setting resolves exactly as without the style (wording only)
    base = c.validate(v4(), profile="ruby")
    assert {k: v for k, v in norm["follow_through"].items() if k != "check_in_style"} == base["follow_through"]


def test_absent_style_is_adaptive_and_unusable_settings_are_the_legacy_wording(rdata):
    c = _c()
    assert c.effective(rdata, NOW).check_in_style == "adaptive"            # no file: the approved default
    save(rdata, v1(tone="brief"))
    assert c.effective(rdata, NOW).check_in_style == "adaptive"            # older file without the field
    save(rdata, v4())
    assert c.effective(rdata, NOW).check_in_style == "adaptive"            # v4 file without the field
    (rdata / "controls" / "settings.json").write_text("{not json")
    eff = c.effective(rdata, NOW)
    assert eff.source_state == "invalid" and eff.check_in_style == "quick_replies"   # unusable: legacy wording
    raw = {**v1("chatty"), "revision": 3}
    (rdata / "controls" / "settings.json").write_text(json.dumps(raw))
    eff = c.effective(rdata, NOW)
    assert eff.source_state == "invalid" and eff.code == "invalid:check_in_style" and eff.check_in_style == "quick_replies"


def test_a_save_never_silently_drops_a_saved_style(rdata):
    c = _c()
    save(rdata, v4("quick_replies"))
    with pytest.raises(c.ControlsError) as ei:
        save(rdata, v4())                                  # a page that does not know the field
    assert ei.value.code == "field_drop" and ei.value.detail == {"field": "check_in_style"}
    assert c.effective(rdata, NOW).check_in_style == "quick_replies"      # nothing was written
    save(rdata, v4("adaptive"))                            # an explicit choice is always fine
    assert c.effective(rdata, NOW).check_in_style == "adaptive"
    save(rdata, v4(), allow_downgrade=True)                # the explicit installer flag may drop it
    assert "check_in_style" not in c.read_settings(rdata)[0]["follow_through"]


def test_upgrade_helpers_carry_the_style(rdata):
    c = _c()
    v3 = {"schema": "ruby-controls/v3", "profile": "ruby", "support_schedule": None, "support_boost": None,
          "follow_through": {"tone": "gentle", "check_in_style": "conversational"}}
    save(rdata, v3)
    up = c.upgrade_view(rdata, NOW)["v4_upgrade"]
    assert up["follow_through"]["check_in_style"] == "conversational" and up["follow_through"]["tone"] == "gentle"
    sched = c.with_schedule(c.read_settings(rdata)[0], None, NOW)
    assert sched["follow_through"]["check_in_style"] == "conversational"
    save(rdata, up)                                        # the page saves Ruby's own upgrade
    norm = c.read_settings(rdata)[0]
    assert norm["schema"] == "ruby-controls/v4" and norm["follow_through"]["check_in_style"] == "conversational"
    assert c.upgrade_view(rdata, NOW) == {}


def test_entry_script_round_trip(rdata, monkeypatch):
    """The plugin's JSON entry (``ruby_controls.py``): describe -> preview -> save -> status, as the page calls it."""
    import ruby_controls
    monkeypatch.setenv("HERMES_HOME", str(rdata.parent))
    monkeypatch.setenv("RUBY_NOW", NOW.isoformat())
    d = ruby_controls.run("describe", {"contract": "ruby-controls/v4"})
    assert d["ok"] and d["check_in_styles"] == ["adaptive", "conversational", "quick_replies"]
    doc = v4("quick_replies")
    pv = ruby_controls.run("preview", {"settings": doc})
    assert pv["ok"] and pv["effects"]["check_in_style"] == "quick_replies"
    sv = ruby_controls.run("save", {"settings": doc, "base_revision": 0, "digest": pv["digest"]})
    assert sv == {"ok": True, "revision": 1, "digest": pv["digest"]}
    st = ruby_controls.run("status", {"contract": "ruby-controls/v4"})
    assert st["settings"]["follow_through"]["check_in_style"] == "quick_replies"
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"settings": v4("loud")})))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert ruby_controls.main(["ruby_controls.py", "preview"]) == 0
    assert json.loads(out.getvalue()) == {"ok": False, "code": "invalid:check_in_style"}


def test_json_schema_names_the_same_styles():
    from conftest import REPO
    schema = json.loads((REPO / "ruby" / "schema" / "controls-v4.schema.json").read_text())
    assert schema["properties"]["follow_through"]["properties"]["check_in_style"] == {
        "enum": ["adaptive", "conversational", "quick_replies"]}
    assert "check_in_style" not in schema["properties"]["follow_through"].get("required", [])


# ---- rendering: driver wording and the saferender ladders ------------------------------------------------------------

def _block(**kw):
    b = {"title": "Renew library card", "pointer_only": 0, "lane": "personal", "start": "2026-11-23T09:00:00-05:00",
         "end": "2026-11-23T09:30:00-05:00", "cal": "on", "ref": "todoist:1"}
    b.update(kw)
    return b


BLOCKS = {"task": _block(), "pointer": _block(title=None, pointer_only=1, lane="work")}


@pytest.mark.parametrize("which", list(BLOCKS))
@pytest.mark.parametrize("soft,off_cal", [(False, False), (True, False), (False, True)])
def test_quick_replies_is_the_exact_legacy_text_and_ladder(which, soft, off_cal):
    from ruby.dayplan import driver
    b = BLOCKS[which]
    for kind in ("start_nudge", "end_check", "ask_shape"):
        for hint in (False, True):
            assert driver._texts(b, kind, soft, off_cal, "quick_replies", hint) == driver._texts(b, kind, soft, off_cal)
            assert driver._ping_ladder(b, kind, soft, off_cal, "quick_replies", hint) == \
                driver._ping_ladder(b, kind, soft, off_cal)
    legacy = driver._texts(b, "end_check", soft, off_cal)
    assert legacy.endswith(MENU_SOFT if soft else MENU_ACCEPTED)          # soft never offers tomorrow


@pytest.mark.parametrize("which", list(BLOCKS))
@pytest.mark.parametrize("soft,off_cal", [(False, False), (True, False), (False, True)])
def test_conversational_never_carries_the_menu_in_any_wording(which, soft, off_cal):
    from ruby.dayplan import driver
    b = BLOCKS[which]
    for hint in (False, True):                               # a stray hint flag never adds it either
        ladder = driver._ping_ladder(b, "end_check", soft, off_cal, "conversational", hint)
        assert len(ladder) >= 2
        for step, text in ladder:
            assert "Reply" not in text and "reply" not in text and "·" not in text and "+30" not in text, (step, text)
            assert "tomorrow" not in text and text.endswith("done?"), (step, text)
            if soft or off_cal:
                assert "block" not in text, (step, text)    # never claims a calendar block
    assert driver._texts(b, "end_check", soft, off_cal, "conversational") == \
        f"How did {driver._display(b, soft or off_cal)} go? All done?"


@pytest.mark.parametrize("soft", [False, True])
def test_adaptive_adds_only_the_fixed_hint_and_only_when_asked(soft):
    from ruby import checkin_style as cs
    from ruby.dayplan import driver
    b = BLOCKS["task"]
    plain = driver._texts(b, "end_check", soft, False, "adaptive", False)
    hinted = driver._texts(b, "end_check", soft, False, "adaptive", True)
    assert plain == "How did Renew library card go? All done?"
    assert hinted == f"{plain} {cs.HINT}" and "tomorrow" not in hinted and "·" not in hinted
    for step, text in driver._ping_ladder(b, "end_check", soft, False, "adaptive", True):
        assert text.endswith(cs.HINT), step
    for step, text in driver._ping_ladder(b, "end_check", soft, False, "adaptive", False):
        assert cs.HINT not in text and "Reply" not in text, step
    # start nudges and shape questions carry no menu and are the same in every style
    for kind in ("start_nudge", "ask_shape"):
        assert {driver._texts(b, kind, soft, False, s, True) for s in cs.STYLES} == {driver._texts(b, kind, soft)}


def test_style_fallback_ladder_degrades_titles_without_adding_content_or_a_menu():
    """Privacy-safe fallback: when the first wording fails the validator, the next steps only drop content (time
    frame, then the placeholder) and keep the style; nothing passing = nothing sent."""
    from ruby import checkin_style as cs, saferender as sr
    e = sr.Entry(span="09:00-09:30", title="Renew library card")
    for style, hint in (("conversational", False), ("adaptive", True), ("adaptive", False)):
        first = cs.end_text("Renew library card", style=style, hint=hint, legacy="unused")
        ladder = sr.ping_ladder(e, "end_check", legacy=first, style=style, hint=hint,
                                ok_title=lambda s: "library" not in s)
        steps = [s for s, _ in ladder]
        assert steps[:2] == ["legacy", "safe_frame"] and steps[2] in ("degrade_colliding", "degrade_all")
        got = sr.choose(ladder, lambda s: "library" not in s)          # the title is refused everywhere
        assert got.step in ("degrade_colliding", "degrade_all")
        assert got.text == f"09:00-09:30 {sr.TASK_PLACEHOLDER}: all done?" + (f" {cs.HINT}" if hint else "")
        assert "Reply done ·" not in got.text
        assert sr.choose(ladder, lambda s: False).text is None           # nothing passes -> nothing to send


# ---- hint rule ------------------------------------------------------------------------------------------------------

def _ev(conn, *, text, at, reply=None, ignored=None, outcome="sent", kind="end_check", day="2026-11-23"):
    conn.execute("INSERT INTO day_events (local_date, plan_id, kind, ping_kind, outcome, text, reply, ignored_at, "
                 "mode, at) VALUES (?, 'p1', 'ping', ?, ?, ?, ?, ?, 'live', ?)",
                 (day, kind, outcome, text, reply, ignored, at))


def test_hint_rule_first_of_day_then_only_after_an_unanswered_unhinted_check(data_dir):
    from ruby import checkin_style as cs, store
    conn = store.open_store(data_dir)
    try:
        due = lambda: cs.hint_due(conn, "2026-11-23")  # noqa: E731
        assert due()                                                       # first check of the day
        _ev(conn, text="x: all done?", at="a", outcome="suppressed")       # never delivered: does not count
        _ev(conn, text="x has moved 3 times. Drop it, shrink it, or pick a fixed time?", at="b", kind="ask_shape")
        assert due()
        _ev(conn, text=f"How did a go? All done? {cs.HINT}", at="c", reply="done")
        assert not due()                                                   # just shown
        _ev(conn, text="How did b go? All done?", at="d", reply="+30")
        assert not due()                                                   # answered: no need
        _ev(conn, text="How did c go? All done?", at="e", ignored="e2")
        assert due()                                                       # unanswered and had no hint
        _ev(conn, text=f"How did d go? All done? {cs.HINT}", at="f", ignored="f2")
        assert not due()                                                   # never twice in a row
        assert cs.hint_due(conn, "2026-11-24")                             # a new day starts fresh
        _ev(conn, text=f"How did e go? All done? {cs.HINT}", at="g", outcome="would", day="2026-11-24")
        assert not cs.hint_due(conn, "2026-11-24")                         # a shadow would-ping counts as shown
    finally:
        conn.close()


def test_hint_rule_and_style_lookup_fail_safe(data_dir, monkeypatch):
    from ruby import checkin_style as cs, controls

    class Broken:
        def execute(self, *a, **k):
            raise RuntimeError("boom")
    assert cs.hint_due(Broken(), "2026-11-23") is False

    def boom(*a, **k):
        raise RuntimeError("unreadable")
    monkeypatch.setattr(controls, "for_conn", boom)
    assert cs.for_conn(object(), NOW) == "quick_replies"                   # any doubt: legacy wording
    monkeypatch.setattr(controls, "for_conn", lambda conn, now: (None, None))
    assert cs.for_conn(object(), NOW) == "quick_replies"
    assert cs.resolve(None) == cs.resolve({"check_in_style": "LOUD"}) == "quick_replies"
    assert cs.resolve({}) == cs.resolve({"tone": "brief"}) == "adaptive"   # a usable block without the key
    assert cs.DEFAULT == "adaptive" and cs.FALLBACK == "quick_replies"


# ---- the real path: tick -> driver -> Live.send (fake Telegram) and authenticated replies --------------------------

def set_style(data_dir, style):
    """Save the style exactly as the Controls page does (preview digest -> save), for this test's profile."""
    from ruby import controls
    doc = {"schema": "ruby-controls/v1", "profile": controls.profile_of(data_dir),
           "follow_through": {"check_in_style": style}}
    pv = controls.preview(data_dir, doc, t(7, 0))
    controls.save(data_dir, doc, base_revision=controls.read_revision(data_dir), now=t(7, 0), digest=pv["digest"])


def _checks(data_dir):
    return [e for e in events(data_dir, "ping") if e["ping_kind"] == "end_check" and e["outcome"] == "sent"]


def _drive(data_dir, style, *, accept=False, replies=None):
    """Live soft plan (or accepted with ``accept``) over the standard ticks; ``replies`` maps a ref to the reply sent
    to its first end check right after it arrives."""
    from dayplan_helpers import Routed
    from test_dayplan_live import live
    live(data_dir)
    if style is not None:
        set_style(data_dir, style)
    w, r, tg = world(), Routed(plans=[plan_doc()]), FakeTelegram()
    run(t(8, 0), w, r, tg)
    if accept:
        reply(data_dir, plan_msg(data_dir), "go", t(8, 5), msg="901")
    done = set()
    outs = []
    for hh, mm in TICKS:
        run(t(hh, mm), w, r, tg)
        for e in _checks(data_dir):
            if replies and e["ref"] in replies and e["ref"] not in done:
                done.add(e["ref"])
                outs.append(reply(data_dir, e["message_id"], replies[e["ref"]], t(hh, mm + 2), msg=f"9{len(done)}0"))
    return tg, outs


def _body(text):
    return text.split("] ", 1)[1]


def test_real_path_no_settings_file_is_adaptive(data_dir, queues):
    """No Controls settings at all = the approved default, adaptive (hint on the first check only)."""
    from ruby import checkin_style as cs
    tg, _ = _drive(data_dir, None, replies={"todoist:1": "done", "todoist:3": "done"})
    texts = [c["text"] for c in _checks(data_dir)]
    assert texts and all(x.startswith("How did ") and "Reply done ·" not in x for x in texts)
    assert texts[0].endswith(cs.HINT) and not texts[1].endswith(cs.HINT)


def test_real_path_unreadable_settings_hold_checks(data_dir, queues):
    """A broken document can hide a foreign zone; do not send on the legacy clock."""
    from dayplan_helpers import Routed
    from test_dayplan_live import live
    live(data_dir)
    (data_dir / "controls").mkdir(exist_ok=True)
    (data_dir / "controls" / "settings.json").write_text("{not json")
    w, r, tg = world(), Routed(plans=[plan_doc()]), FakeTelegram()
    for hh, mm in ((8, 0),) + tuple(TICKS):
        run(t(hh, mm), w, r, tg)
    texts = [c["text"] for c in _checks(data_dir)]
    assert texts == [] and not tg.calls


def test_real_path_adaptive_hint_first_and_after_an_unanswered_check(data_dir, queues):
    """Adaptive chosen. Hint on the first check (answered), none on the next (answered), none on the
    WORK pointer check (left unanswered), hint again on its re-check after the no-reply timer."""
    from ruby import checkin_style as cs
    tg, outs = _drive(data_dir, "adaptive", replies={"todoist:1": "done", "todoist:3": "done"})
    checks = _checks(data_dir)
    assert [(c["ref"], cs.HINT in c["text"], c["reply"], c["ignored_at"] is not None) for c in checks] == [
        ("todoist:1", True, "done", False), ("todoist:3", False, "done", False),
        ("todoist:9", False, None, True), ("todoist:9", True, None, False)]
        # cadence delays the first WORK ask to 11:50 (suppressed retries in the journal); its unanswered re-check
        # goes out at 13:00 and its own no-reply timer expires after the run window — the hint ladder is the pin here
    texts = [c["text"] for c in checks]
    assert texts[0] == f"How did Renew library card go? All done? {cs.HINT}"
    assert texts[2] == "How did WORK — focus time go? All done?"         # soft plan: no "block", pointer only
    assert all("Reply done ·" not in x and "tomorrow" not in x for x in texts)
    sent_bodies = [_body(x) for x in tg.texts()]
    for x in texts:                                     # the journal holds exactly what left
        assert x in sent_bodies
    assert [o["kind"] for o in outs] == ["close", "close"]   # explicit replies still work


def test_real_path_conversational_never_appends_the_menu_and_commands_work(data_dir, queues):
    calq, handq = queues
    tg, outs = _drive(data_dir, "conversational", replies={"todoist:1": "done", "todoist:3": "+30"})
    checks = _checks(data_dir)
    assert checks
    for x in [c["text"] for c in checks] + [_body(x) for x in tg.texts()[1:]]:
        assert "Reply" not in x and "·" not in x and "skip" not in x, x
    assert [o["kind"] for o in outs] == ["close", "move"]                # done closes; +30 re-times (soft: local)
    assert incoming(calq) == [] and hands_incoming(handq) == []         # soft plan: still nothing external


def test_real_path_quick_replies_is_exact_legacy_soft_then_accepted(data_dir, queues):
    tg, _ = _drive(data_dir, "quick_replies")
    texts = [c["text"] for c in _checks(data_dir)]
    assert texts and all(x.endswith(MENU_SOFT) for x in texts)        # soft plan: no tomorrow


def test_real_path_quick_replies_accepted_plan_offers_tomorrow(data_dir, queues):
    tg, _ = _drive(data_dir, "quick_replies", accept=True)
    texts = [c["text"] for c in _checks(data_dir)]
    assert texts and all(x.endswith(MENU_ACCEPTED) for x in texts)


def _shape(data_dir):
    pings = [(e["ping_kind"], e["ref"], e["at"], e["outcome"], e["reason"]) for e in events(data_dir, "ping")]
    reqs = [(e["action"], e["ref"], e["outcome"], e["code"]) for e in events(data_dir, "request")]
    led = q(data_dir, "SELECT kind, counted, surface FROM send_ledger ORDER BY id")
    blk = [(b["ref"], b["state"], b["cal"], b["start"], b["end"]) for b in blocks(data_dir)]
    plan = q(data_dir, "SELECT accepted_at, declined_at FROM day_plans")
    return pings, reqs, led, blk, plan


@pytest.mark.parametrize("accept", [False, True], ids=["soft", "accepted"])
def test_style_changes_wording_only_never_sends_caps_requests_or_approvals(tmp_path, monkeypatch, accept):
    """The same invented day under each style (and with no settings): identical pings (kind, ref, time, outcome,
    reason), requests, send-ledger rows, block states and plan acceptance; queues identical."""
    from ruby.hands import queue as hqueue
    shapes, queues_out = {}, {}
    for style in (None, "adaptive", "conversational", "quick_replies"):
        root = tmp_path / str(style)
        d = root / "workspace"
        d.mkdir(parents=True)
        calq, handq = root / "ruby-requests", root / "hands-queue"
        hqueue.ensure(calq)
        hqueue.ensure(handq)
        monkeypatch.setenv("RUBY_DATA", str(d))
        monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
        monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
        monkeypatch.delenv("HERMES_HOME", raising=False)
        _drive(d, style, accept=accept, replies={"todoist:1": "done", "todoist:3": "later"})
        shapes[style] = _shape(d)
        queues_out[style] = sorted((p.name.split("-", 1)[0], json.loads(p.read_text()).get("action_type"))
                                   for qd in (calq, handq) for p in (qd / "incoming").glob("*.json"))
    first = shapes[None]
    assert first[0], "no pings were produced"
    for style, got in shapes.items():
        assert got == first, style
    assert len({json.dumps(v, sort_keys=True) for v in queues_out.values()}) == 1
    if not accept:
        assert queues_out[None] == []                                 # soft plan: nothing external in any style


def test_real_path_a_title_the_validator_refuses_is_never_sent_in_any_style(data_dir, queues):
    """Privacy-safe fallback on the real path: a personal title the unchanged validator refuses (a completed-action
    claim) makes every wording fail, so the end check is journalled refused and nothing about it leaves."""
    from dayplan_helpers import Routed
    from test_dayplan_live import live
    live(data_dir)
    set_style(data_dir, "conversational")
    w = World()
    w.add(dict(task(1, "2026-11-23", title="I moved the boxes already"), fp="0123456789abcdef"))
    tg = FakeTelegram()
    r = Routed(plans=[{"items": [item("todoist:1", 30)]}])
    run(t(8, 0), w, r, tg)
    for hh, mm in TICKS[:4]:
        run(t(hh, mm), w, r, tg)
    ends = [e for e in events(data_dir, "ping") if e["ping_kind"] == "end_check"]
    assert ends and all(e["outcome"] in ("refused", "suppressed") for e in ends)
    assert all("moved" not in x.lower() for x in tg.texts()[1:])
