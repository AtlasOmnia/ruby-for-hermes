"""A time-sensitive selection must get a clean retry even at the NOT NOW cap."""
from contextlib import closing
from datetime import timedelta
import re

import pytest

from judge_helpers import decision
from test_preview_judgment import Fixture, NOW, NORMAL, WORK, db, fire, world
from ruby import handling, prompt, store
from ruby.router import RouterResult


@pytest.mark.parametrize("count,ordinary,case", [
    (40, 0, "cite"), (41, 0, "cite"), (41, 1, "cite"), (42, 1, "both"),
    (41, 41, "cite"), (41, 0, "primary"), (41, 0, "repeat"), (41, 0, "changed"),
])
def test_deadline_under_holds(world, db, monkeypatch, count, ordinary, case):
    refs = [f"scan:{i:02}" for i in range(1, count + 1)]
    deadline = "scan:z"
    items = {ref: WORK for ref in refs}
    items[deadline] = dict(NORMAL, deadline=True, routine=False)
    with closing(store.open_store(world.data)) as conn, conn:
        for ref in refs[:ordinary]:
            handling.mark(conn, ref, now=NOW, require_known=False)
    targets = refs[-2:] if case == "both" else refs[-1:]
    calls = []

    def complete(self, messages, *args, **kwargs):
        text = messages[-1]["content"]
        named = set(re.findall(r"^- (scan:\w+): ", text, re.M))
        if not calls and ordinary == count:
            # Ordinary holds follow collection order, not lexical ref order.
            targets[:] = sorted(set(refs) - named)
        calls.append((named, text))
        missing = [ref for ref in targets if ref not in named]
        pick = deadline
        if case == "primary" and missing:
            pick = missing.pop()
        if case == "changed":
            items[targets[0]] = NORMAL
        answer = decision("offer", pick, "Would you like help reviewing your checklist?")
        answer["related_refs"] = targets if case == "repeat" else missing
        return RouterResult("ok", answer)

    monkeypatch.setattr(Fixture, "complete", complete)
    result, offers, _ = fire(world, db, items, due={deadline: store.iso(NOW + timedelta(minutes=25))})
    assert len(calls) == (1 if count == 40 or case == "changed" else 2), result
    for named, text in calls:
        assert len(named) == prompt.NOT_NOW_MAX and deadline not in named
        assert "family_work" not in text and "Defer routine" not in text
    assert (targets[-1] in calls[0][0]) == (count == 40)
    if case != "changed":
        assert set(targets) <= calls[-1][0]
        if ordinary < count:
            assert f"- {targets[-1]}: held back by code" in calls[-1][1]
    assert offers == ([] if case in ("repeat", "changed") else [(deadline, 1)]), result
