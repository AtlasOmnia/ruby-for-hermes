"""Absence claims need full coverage at judgment and again before fallback."""
import json

import pytest
import rhythm_helpers as rh
from ruby.collectors import base
from send_helpers import FakeTelegram
from test_am_group import INVALID, NOW, OFFER, TASKS


@pytest.mark.parametrize("fallback", [False, True])
def test_absence_requires_current_complete_sources(data_dir, monkeypatch, fallback):
    rh.setup(data_dir, rhythm_mode="live" if fallback else None)
    settings = dict(rh.CCFG, reminders={"limit": 5})
    (data_dir / "collectors.json").write_text(json.dumps(settings))
    sources = rh.collectors(TASKS)
    calls = []

    def reminders(*args):
        calls.append(args)
        count = 0 if fallback else settings["reminders"]["limit"]
        rows = [dict(source="reminders", ref=f"reminder:{i}", title=f"Errand {i}",
                     lane="personal", due="2026-11-24") for i in range(count)]
        warning = "incomplete_pages" if fallback and len(calls) >= 3 else None
        return base.Result(rows, base.coverage("reminders", True, warning, count))

    sources["reminders"] = reminders
    monkeypatch.setattr(rh, "collectors", lambda _: sources)
    pick = dict(OFFER, text=OFFER["text"] + " No other tasks are listed.")
    tg = FakeTelegram()
    row = rh.run(NOW, TASKS, rh.Routed([pick], [INVALID]), tg)
    assert calls and not tg.calls, row
    assert "absence_unchecked" in row["reason"]
    if fallback:
        assert len(calls) >= 3 and row["rhythm_outcome"] == "failed"
