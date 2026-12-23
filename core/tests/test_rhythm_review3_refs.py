"""Issue #3 review fixes, round 3 (review3-privacy PC3, PC4): the morning brief's bad-line drop compares refs in one
normalised form (NFKC, then casefold, whitespace around a ``:`` / ``-`` joiner removed, leading zeros of a number
removed), so a line whose ref is a shown ref in disguise is refused whole as before instead of being dropped silently:

PC3  a shown ref joined to another ref by ``-``, ``:`` or a space, written with a leading zero, or written full-width;
PC4  a dropped line's ``related_refs`` naming a shown ref in another case (and a kept line's ``related_refs`` naming the
     dropped ref in another case).

A different, unshown ref (review2/review3 G9-style controls) is still dropped as a separable line and the rest sent.
The reviewer's probes (``evidence/review3-privacy/probes/test_privacy_review3.py``: PC3, PC4, GC1, GC2, GC5) are
ported here. Invented data only.
"""
from __future__ import annotations

import json
import time

import pytest

from conftest import et
from judge_helpers import collectors, decision, task
from rhythm_helpers import q, setup as rsetup
from send_helpers import FakeTelegram
from test_model4 import CLOUD, FakeLlm, hcfg, make
from ruby import rhythm, tick

MON = (2026, 11, 23)
ERRAND = task(61, "2026-11-23", title="Pick up the Quillon rug from the cleaners")
ERRAND2 = task(62, "2026-11-23", title="Book the Marrowby piano tuner")


class Llm(FakeLlm):
    def __init__(self, *docs):
        super().__init__(decision("silent"))
        self.rq = list(docs)

    def complete(self, messages, **kw):
        if str(messages[0]["content"]).startswith("Ruby rhythm prompt"):
            if not self.rq:
                raise AssertionError("unexpected rhythm call")
            self.replies = [self.rq.pop(0)]
        else:
            self.replies = [decision("silent")]
        return super().complete(messages, **kw)


def _brief(data_dir, items):
    rsetup(data_dir)
    (data_dir / "router.json").write_text(json.dumps(hcfg(CLOUD)))
    llm = Llm({"slot": "brief", "items": [{"ref": r, "why": w, "related_refs": rel} for r, w, rel in items]})
    tg = FakeTelegram()
    r, _, clock = make(CLOUD, llm=llm)
    tick.run(now=et(*MON, 8, 0), collectors=collectors({"todoist": [ERRAND, ERRAND2]}), judge_router=r,
             clock=clock.monotonic, transport=tg)
    row = q(data_dir, "SELECT outcome, reason, dropped, consumed FROM rhythm_runs ORDER BY id DESC")[0]
    return row, tg


def _bad_line(data_dir, bad, rel=None):
    return _brief(data_dir, [(bad, "The rug and the tuner both need you today.", rel),
                             (ERRAND2["ref"], "Book the Marrowby piano tuner today.", None)])


# shown refs: todoist:61 (rug), todoist:62 (tuner)
EDGE3 = ["todoist:61-todoist:99", "todoist:61:todoist:99", "todoist:99-todoist:61", "todoist:99:todoist:61",
         "todoist: 61", "todoist:061", "ｔｏｄｏｉｓｔ:61", "todoist:61-reminder:4"]          # reviewer PC3
MORE = ["todoist:61 - todoist:99", "todoist :61", "todoist:0061", "ＴＯＤＯＩＳＴ：６１", "todoist:６１",
        "reminder:4-todoist:61", "task_0a1b:7:todoist:61", "todoist:61:task_0a1b:7", "todoist:61 todoist:99"]
GLUED = ["Todoist:61", "todoist:61 ", "todoist:61\u200b", "todoist:61todoist:61", "todoist:99todoist:61",
         "todoist:61_", "todoist:61,todoist:99", "todoist:61 & todoist:99", "todoist:61todoist:99:x",
         "reminders:4_todoist:61"]                                                                # reviewer GC1
DIFFERENT = ["todoist:611", "todoist:6", "todoist:61x", "todoist:61-3", "todoist:61:3", "reminder:61", "xtodoist:61",
             "todoist:6161", "todoist:99", "TODOIST:99", "todoist:610", "todoist:601", "todoist:6-1",
             "x-todoist:61", "todoist:061x"]                                                       # GC2 + G9-style


@pytest.mark.parametrize("bad", EDGE3 + MORE + GLUED)
def test_a_shown_ref_in_disguise_refuses_the_whole_brief(data_dir, bad):
    row, tg = _bad_line(data_dir, bad)
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0), (bad, dict(row))
    assert tg.calls == []


@pytest.mark.parametrize("bad", DIFFERENT)
def test_a_different_ref_is_still_dropped_and_the_rest_sent(data_dir, bad):
    row, tg = _bad_line(data_dir, bad)
    assert row["outcome"] == "sent", (bad, dict(row))
    assert json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}
    sent = json.dumps(tg.texts())
    assert "rug" not in sent and "tuner" in sent
    assert "rug and the tuner" not in json.dumps(dict(row))


@pytest.mark.parametrize("rel", [["todoist:61"], ["TODOIST:61"], ["Todoist:61 "], ["ｔｏｄｏｉｓｔ:61"],
                                 ["todoist:061"]], ids=["exact", "upper", "title-space", "full-width", "zero"])
def test_a_dropped_line_whose_related_refs_name_a_shown_ref_refuses(data_dir, rel):
    row, tg = _bad_line(data_dir, "todoist:99", rel)
    assert (row["outcome"], row["reason"]) == ("failed", "invalid:unknown_ref"), (rel, dict(row))
    assert tg.calls == []


@pytest.mark.parametrize("rel", [["todoist:99"], ["TODOIST:99"], ["ｔｏｄｏｉｓｔ:99"]])
def test_a_kept_line_whose_related_refs_name_the_dropped_ref_refuses(data_dir, rel):
    row, tg = _brief(data_dir, [("todoist:99", "The rug and the tuner both need you today.", None),
                                (ERRAND2["ref"], "Book the Marrowby piano tuner today.", rel)])
    assert (row["outcome"], row["reason"]) == ("failed", "invalid:unknown_ref"), (rel, dict(row))


def test_unrelated_related_refs_still_drop_only_the_bad_line(data_dir):
    row, tg = _bad_line(data_dir, "todoist:99", ["todoist:611", "TODOIST:6"])
    assert row["outcome"] == "sent" and json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}, dict(row)


def test_unit_drop_unknown_lines_uses_one_normalised_form():
    refs = {"todoist:61": {}, "todoist:62": {}, "cal:0a1b2c3d4e5f6a7b": {}}
    keep = {"ref": "todoist:62", "why": "y"}
    for bad in ("todoist:61-todoist:99", "ｔｏｄｏｉｓｔ:61", "todoist:061", "CAL:0A1B2C3D4E5F6A7B",
                "cal:0a1b2c3d4e5f6a7b-todoist:99"):
        assert rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "x"}, keep]}, refs) is None, bad
    for bad in ("todoist:611", "todoist:61-3", "cal:0a1b2c3d4e5f6a7", "todoist:99"):
        assert rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "x"}, keep]}, refs) == (
            {"items": [keep]}, 1), bad


def test_embedded_search_cost_on_huge_refs():
    """Reviewer GC5, with the new joined-ref shapes added: no catastrophic backtracking."""
    refs = {f"todoist:{n}": {} for n in range(40)}
    worst = 0.0
    for bad in ("todoist:31" + "a" * 200_000, ("todoist:31a" * 20_000), "_" * 200_000 + "x",
                ("9" * 50_000 + ":") * 4, ("todoist:" + "1" * 10) * 10_000, "a:" + "b" * 200_000 + "-todoist:3x",
                ("ab:cd-" * 40_000) + "todoist:3x", ("-todoist:3x" * 20_000), " " * 100_000 + ":" + "0" * 100_000,
                ("a" * 100_000 + ":") * 2 + "-todoist:3x"):
        t = time.perf_counter()
        rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "x"}]}, refs)
        worst = max(worst, time.perf_counter() - t)
    assert worst < 5.0, worst
