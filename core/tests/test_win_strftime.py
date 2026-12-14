"""Portable date wording: no glibc/BSD ``%-`` strftime flag anywhere in product code (the Windows CRT raises
``ValueError: Invalid format string`` for it), and the generic action and handling-marker wording stays exactly
``Mon Nov 30`` / ``Tue Dec 1`` / ``Mon 9:05 AM`` (no zero padding) under a strftime that rejects ``%-`` as MSVC does.
Runs on every platform; synthetic dates only."""
from __future__ import annotations

import ast
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from ruby import actions, handling

CORE = Path(__file__).resolve().parents[1]
FLAG = re.compile(r"%-[A-Za-z]")


def _strict(self, fmt):
    if FLAG.search(fmt):
        raise ValueError("Invalid format string")   # what datetime.strftime raises on Windows
    return super(type(self), self).strftime(fmt)


WinDate = type("WinDate", (date,), {"strftime": _strict})
WinDateTime = type("WinDateTime", (datetime,), {"strftime": _strict})


def _sources():
    return [*sorted((CORE / "ruby").rglob("*.py")), *sorted(CORE.glob("*.py")), *sorted((CORE / "plugins").rglob("*.py"))]


def test_no_dash_flag_in_any_product_strftime_format():
    hits = []
    for p in _sources():
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            fmts = []
            if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "strftime" and n.args:
                fmts.append(n.args[0])
            if isinstance(n, ast.FormattedValue) and n.format_spec is not None:
                fmts.extend(v for v in n.format_spec.values if isinstance(v, ast.Constant))
            hits += [f"{p.relative_to(CORE).as_posix()}:{n.lineno}" for f in fmts
                     if isinstance(f, ast.Constant) and isinstance(f.value, str) and FLAG.search(f.value)]
    assert hits == []


@pytest.mark.parametrize("dates,want", [(["2026-11-30"], "Mon Nov 30"), (["2026-12-01"], "Tue Dec 1"),
                                        (["2026-12-01", "2026-11-30"], "Mon Nov 30–Tue Dec 1"),
                                        (["2026-12-09", "2026-12-10"], "Wed Dec 9–Thu Dec 10")],
                         ids=["nov30", "dec1", "span", "span-single-digits"])
def test_action_dates_are_unpadded_under_a_windows_strftime(monkeypatch, dates, want):
    monkeypatch.setattr(actions, "date", WinDate)
    plan = [{"id": str(i), "due_date": d} for i, d in enumerate(dates)]
    assert actions.describe("todoist.reschedule", plan) == f"move {len(plan)} Todoist task{'s' * (len(plan) > 1)} to {want}"
    assert actions.applied("todoist.reschedule", plan).endswith(f"now due {want}")


@pytest.mark.parametrize("until,want", [("2026-11-23T09:05:00-05:00", "Mon 9:05 AM"),
                                        ("2026-11-23T18:00:00-05:00", "Mon 6:00 PM"),
                                        ("2026-11-24T00:30:00-05:00", "Tue 12:30 AM"),
                                        ("2026-11-24T12:05:00-05:00", "Tue 12:05 PM"),
                                        ("2026-11-24T23:59:00-05:00", "Tue 11:59 PM")],
                         ids=["9am", "6pm", "half-past-midnight", "noon", "11pm"])
def test_handling_marker_time_is_unpadded_under_a_windows_strftime(monkeypatch, until, want):
    monkeypatch.setattr(handling, "datetime", WinDateTime)
    row = {"until": until, "state": "doing", "item_ref": "todoist:1", "note": None}
    assert handling.describe(row) == f"todoist:1: you're on it; I won't bring it up until {want}"
    done = {**row, "state": "done", "note": "errand"}
    assert handling.describe(done) == (f"todoist:1: you said it's done; I won't bring it up until it's closed, or "
                                       f"{want} at the latest (errand)")
