"""Synthetic evidence changes and partial coverage must not revive stale requests."""
import json

import pytest

from judge_helpers import decision, mail
from rhythm_helpers import Routed, q, rdoc, run, setup
from send_helpers import FakeTelegram
from test_am_group import INVALID
from test_am_reconcile import ASK, MISSING, NOW


@pytest.mark.parametrize("lane,blocked", [("personal", True), ("work", False)])
def test_new_draft_after_failed_brief(data_dir, lane, blocked):
    setup(data_dir)
    channel = FakeTelegram()
    draft = dict(mail(3, "Onboarding packet drafted"), lane=lane)
    sources = {"todoist": [ASK], "mail": lambda n: [] if n == 0 else [draft]}
    model = Routed([decision("offer", ASK["ref"], MISSING)], [INVALID])
    row = run(NOW, sources, model, channel)
    assert row["rhythm_outcome"] == "failed"
    if blocked:
        assert row["reason"] == "stale_evidence"
        assert not channel.calls and not q(data_dir, "SELECT * FROM offers")
    else:
        assert row["reason"] == "sent" and MISSING in channel.texts()[0]


def test_partial_brief_keeps_draft_qualification(data_dir):
    setup(data_dir, ruby_mode="shadow", rhythm_mode="shadow")
    draft = dict(mail(3, "Onboarding packet drafted"), body_status="ok", body_truncated=True)
    claim = MISSING + " Nothing else is due."
    model = Routed(rhythm_docs=[rdoc("brief", [(ASK["ref"], claim)])])
    run(NOW, {"todoist": [ASK], "mail": [draft]}, model, None)
    row, = q(data_dir, "SELECT text, dropped FROM rhythm_runs")
    assert json.loads(row["dropped"])["absence_rendered"] == 1
    text = row["text"].lower()
    assert "onboarding packet" in text and "draft" in text and "confirm" in text
    assert "nothing else" not in text and "from scratch" not in text and ASK["title"].lower() not in text
