"""Check-in style x natural replies (integration of ``ruby.checkin_style`` and ``ruby.dayplan.replies``).

The style changes only the wording of a completion check; the natural replies are understood the same way in every
style. Through the real tick -> driver -> Live.send path (fake Telegram) and the authenticated reply path
(``feedback.record_text_feedback`` with the allowed sender): a natural alias has exactly its legacy word's effect,
and a clarification / acknowledgement makes no task, calendar or to-do request and never moves a block, under every
style and with no settings file. Invented data only.
"""
from __future__ import annotations

import json

import pytest

from test_checkin_style import _checks, _drive, _shape

STYLES = (None, "adaptive", "conversational", "quick_replies")


def _root(tmp_path, monkeypatch, name):
    """A fresh synthetic data dir and queues for one run (same layout as test_checkin_style's comparison test)."""
    from ruby.hands import queue as hqueue
    root = tmp_path / name
    d = root / "workspace"
    d.mkdir(parents=True)
    calq, handq = root / "ruby-requests", root / "hands-queue"
    hqueue.ensure(calq)
    hqueue.ensure(handq)
    monkeypatch.setenv("RUBY_DATA", str(d))
    monkeypatch.setenv("RUBY_CALENDAR_QUEUE", str(calq))
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(handq))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    return d, calq, handq


def _queued(*qdirs):
    return sorted((p.name.split("-", 1)[0], json.loads(p.read_text()).get("action_type"))
                  for qd in qdirs for p in (qd / "incoming").glob("*.json"))


@pytest.mark.parametrize("accept", [False, True], ids=["soft", "accepted"])
def test_natural_aliases_equal_their_legacy_words_in_every_style(tmp_path, monkeypatch, accept):
    """"finished" / "give me another half hour" have exactly the effect of done / +30 (pings, requests, ledger,
    blocks, plan acceptance, queues), whatever the style."""
    got = {}
    for style in STYLES:
        for label, answers in (("legacy", {"todoist:1": "done", "todoist:3": "+30"}),
                               ("natural", {"todoist:1": "finished", "todoist:3": "give me another half hour"})):
            d, calq, handq = _root(tmp_path, monkeypatch, f"{style}-{label}")
            _, outs = _drive(d, style, accept=accept, replies=answers)
            kinds = [o["kind"] for o in outs]
            if label == "natural":
                assert [o.get("natural") for o in outs] == ["word", "word"], style
                assert [o.get("word") for o in outs] == ["done", "+30"], style
                assert all(o.get("confirm") for o in outs), style
            got[(style, label)] = (kinds, _shape(d), _queued(calq, handq))
    first = got[(None, "legacy")]
    assert first[0] == ["close", "move"]
    for key, value in got.items():
        assert value == first, key


@pytest.mark.parametrize("accept", [False, True], ids=["soft", "accepted"])
def test_unclear_and_still_working_replies_never_act_in_any_style(tmp_path, monkeypatch, accept):
    """"let's do that after lunch" asks back and "I'm still working on it" acknowledges, in every style: no request
    of any kind, no move, no +30, and the same pings / blocks / ledger whatever the wording of the check."""
    got = {}
    for style in STYLES:
        d, calq, handq = _root(tmp_path, monkeypatch, str(style))
        before_go = _queued(calq, handq)
        _, outs = _drive(d, style, accept=accept,
                         replies={"todoist:1": "let\u2019s do that after lunch", "todoist:3": "I\u2019m still working on it"})
        assert [(o.get("natural"), o["kind"]) for o in outs] == [("clarify", "clarify"), ("ack", "ack")], style
        for o in outs:
            assert "after lunch" not in o["confirm"].lower() and "Renew" not in o["confirm"], style
        pings, reqs, led, blk, plan = _shape(d)
        acted = [r for r in reqs if r[1] in ("todoist:1", "todoist:3") and r[0] != "calendar.block.create"]
        assert acted == [], style            # no move / complete / remove / reschedule for those blocks (go = create)
        states = {ref: state for ref, state, *_ in blk}
        assert states["todoist:1"] == "left" and states["todoist:3"] == "left", (style, states)
        ends = [c for c in _checks(d) if c["ref"] in ("todoist:1", "todoist:3")]
        assert [c["ref"] for c in ends] == ["todoist:1", "todoist:3"], style   # one check each, never re-checked
        if not accept:
            assert _queued(calq, handq) == before_go == [], style   # soft plan: nothing external at all
        got[style] = (pings, reqs, led, blk, plan, _queued(calq, handq))
    first = got[None]
    for style, value in got.items():
        assert value == first, style
