"""A failed or empty brief cannot authorize stale interrupt text."""
import pytest

from judge_helpers import task
from rhythm_helpers import Routed, q, rdoc, run, setup
from send_helpers import FakeTelegram
from test_am_group import FIRST, INVALID, NOW, OFFER


def test_pending_offer_prevents_empty_clear_day(data_dir):
    setup(data_dir)
    tg = FakeTelegram()
    model = Routed([OFFER], [rdoc("brief")])
    row = run(NOW, {"todoist": [FIRST]}, model, tg)
    assert (row["rhythm_outcome"], row["reason"]) == ("silent", "sent")
    assert len(tg.calls) == 1 and OFFER["text"] in tg.texts()[0]


@pytest.mark.parametrize("updated", [[], [task(1, "2026-11-24")]], ids=["removed", "moved"])
def test_changed_task_blocks_fallback(data_dir, updated):
    setup(data_dir)
    tg = FakeTelegram()
    sources = {"todoist": lambda n: [FIRST] if n == 0 else updated}
    row = run(NOW, sources, Routed([OFFER], [INVALID]), tg)
    assert row["rhythm_outcome"] == "failed" and row["reason"] == "stale_evidence"
    assert not tg.calls and not q(data_dir, "SELECT * FROM offers")
