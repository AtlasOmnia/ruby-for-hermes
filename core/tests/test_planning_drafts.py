"""Grounded recipe drafts (``ruby.planning_drafts`` + the Ideas draft boundary ``ideas.build_result``): every figure is
verified from a source record, calculated from such figures, an explicitly labelled estimate or a visible missing
placeholder with a follow-up. Synthetic data only; no network, no live profile."""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import REPO
from ruby import goals, ideas, planning_drafts as md, store

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 11, 23, 9, 0, tzinfo=ET)
FIX = REPO / "tests" / "fixtures"


def draft(**sources):
    d = md.Draft("bill-watcher", NOW)
    for ref, rec in sources.items():
        d.source(ref, rec)
    return d


def code(fn):
    with pytest.raises(md.DraftError) as exc:
        fn()
    return exc.value.code


# ---------------------------------------------------------------- draft API

def test_verified_figures_are_read_from_the_source_record():
    d = draft(power={"payee": "Example Power Co", "amount": 112.4, "next_due": "2026-11-25"})
    d.verified("payee", "power", "payee")
    d.verified("amt", "power", "amount", "money")
    d.verified("due", "power", "next_due", "date")
    d.line("{payee}: due {due}, {amt}.")
    assert d.render() == "Example Power Co: due 2026-11-25, $112.40."
    assert code(lambda: d.verified("x", "nowhere", "amount", "money")) == "unknown_source"
    assert code(lambda: d.verified("payee", "power", "payee")) == "duplicate_fact"
    assert code(lambda: d.line("{unknown}")) == "unknown_fact"
    assert code(lambda: md.Draft("custom", datetime(2026, 11, 23, 9))) == "naive_now"


def test_fabricated_figures_are_refused_at_the_draft():
    d = draft(power={"payee": "Example Power Co", "amount": 112.4})
    d.verified("payee", "power", "payee")
    for literal in ("{payee}: $40 due today.", "{payee} is 3 days late.", "About 2 bills.", "Due in five (5) days."):
        assert code(lambda t=literal: d.line(t)) == "unsupported_number"
    assert code(lambda: d.estimate("e", 30, "about 30 from last month")) == "unsupported_number"
    assert code(lambda: d.missing("m", "amount for 2 bills", "Add it.")) == "unsupported_number"
    assert code(lambda: d.verified("p2", "power", "amount", "int")) == "bad_value"   # a float is not a count
    assert d.render() == ""   # nothing refused ever reached the draft


def test_calculations_are_recomputed_and_a_wrong_claim_refused():
    d = draft(a={"amount": 112.4, "due": "2026-11-25"}, b={"amount": 85.0}, c={"amount": 30.0})
    d.verified("a", "a", "amount", "money")
    d.verified("b", "b", "amount", "money")
    d.calculated("total", "sum", ["a", "b"], claimed=197.4)
    d.calculated("n", "count", ["a", "b"])
    d.verified("due", "a", "due", "date")
    d.verified("today", "clock", "now", "date")
    d.calculated("days", "days_between", ["today", "due"])
    d.line("{n} bills total {total}; the first is due in {days} day{days?s}.")
    assert d.render() == "2 bills total $197.40; the first is due in 2 days."
    assert code(lambda: d.calculated("t2", "sum", ["a", "b"], claimed=200.0)) == "calculation_mismatch"
    assert code(lambda: d.calculated("t3", "count", ["a", "a"])) == "duplicate_input"
    assert code(lambda: d.calculated("t4", "average", ["a", "b"])) == "unknown_op"
    assert code(lambda: d.calculated("t5", "sum", [])) == "empty_input"
    d.estimate("guess", 30.0, "amount on an entry you haven't confirmed")
    assert code(lambda: d.calculated("t6", "sum", ["a", "guess"])) == "estimate_input"
    d.verified("gone", "c", "missing_field", "money", label="amount", follow_up="Add the amount.")
    assert code(lambda: d.calculated("t7", "sum", ["a", "gone"])) == "missing_input"


def test_estimates_are_explicitly_labelled_and_need_a_basis():
    d = draft(gym={"payee": "Example Gym"})
    d.verified("payee", "gym", "payee")
    d.estimate("amt", 30, "amount on an entry you haven't confirmed")
    d.line("{payee}: {amt}.")
    assert d.render() == "Example Gym: about $30.00 (estimate: amount on an entry you haven't confirmed)."
    assert code(lambda: d.estimate("e2", 30, " ")) == "no_basis"
    assert code(lambda: d.estimate("e3", float("nan"), "a basis")) == "bad_value"


def test_missing_data_is_a_placeholder_with_a_follow_up():
    d = draft(gym={"payee": "Example Gym", "amount": None, "due": "soon"}, other={"payee": "Unused"})
    d.verified("payee", "gym", "payee")
    d.verified("amt", "gym", "amount", "money", label="amount",
               follow_up="Add the amount for {payee} in your Bills Register.")
    d.verified("due", "gym", "due", "date", label="due date", follow_up="Give {payee} a due date like YYYY-MM-DD.")
    d.verified("unused", "other", "amount", "money", label="amount", follow_up="Never shown.")
    d.line("{payee}: due {due}, {amt}.")
    out = d.render()
    assert out.splitlines() == [
        "Example Gym: due [missing: due date], [missing: amount].",
        "Follow-up: Add the amount for Example Gym in your Bills Register.",
        "Follow-up: Give Example Gym a due date like YYYY-MM-DD."]
    assert "Never shown" not in out   # follow-ups only for placeholders the draft actually shows
    assert code(lambda: d.verified("x", "gym", "amount", "money")) == "missing_follow_up"
    assert code(lambda: d.missing("y", "amount", " ")) == "missing_follow_up"


def test_render_keeps_whole_lines_and_follow_ups_within_limit():
    d = draft(r={"t": "x" * 30, "amount": 123456.78})
    d.verified("t", "r", "t")
    d.verified("amt", "r", "amount", "money")
    d.missing("gap", "count", "Ask Ruby to check again.")
    for _ in range(5):
        d.line("{t} {amt}")
    d.line("Kept: {gap}.", keep=True)
    out = d.render(limit=120)
    assert len(out) <= 120 and "\u2026" in out and out.endswith("Follow-up: Ask Ruby to check again.")
    assert "Kept: [missing: count]." in out
    assert all(line.endswith("$123456.78") for line in out.splitlines() if line.startswith("x"))  # never cut a figure


def test_unsupported_flags_figures_not_from_the_draft():
    d = draft(r={"amount": 85.0, "due": "2026-11-24"})
    d.verified("amt", "r", "amount", "money")
    d.verified("due", "r", "due", "date")
    d.line("Phone: due {due}, {amt}.")
    assert md.unsupported("Phone bill of $85.00 due 2026-11-24.", d) == []
    assert md.unsupported("Phone bill of $95.00 due 2026-11-24, 3 left.", d) == ["95.00", "3"]


def test_ledger_is_lazy_idempotent_valueless_and_never_commits(tmp_path):
    conn = sqlite3.connect(tmp_path / "caller.db")
    conn.execute("CREATE TABLE caller (x)")
    conn.commit()
    conn.execute("INSERT INTO caller VALUES (1)")   # the caller's open transaction
    d = draft(power={"payee": "Example Power Co", "amount": 112.4})
    d.verified("payee", "power", "payee")
    d.verified("amt", "power", "amount", "money")
    d.line("{payee}: {amt}.")
    text = d.render()
    md.record(conn, d, text)
    md.record(conn, d, text)
    assert conn.in_transaction
    rows = conn.execute("SELECT recipe, rendered_at, facts FROM planning_drafts_ledger").fetchall()
    assert len(rows) == 1 and rows[0][0] == "bill-watcher" and rows[0][1] == "2026-11-23T09:00:00-05:00"
    assert "Example Power" not in rows[0][2] and "112" not in rows[0][2]
    assert ["amt", "verified", "power.amount"] in json.loads(rows[0][2])
    conn.rollback()
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'planning_drafts_ledger'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM caller").fetchone()[0] == 0


# ---------------------------------------------------------------- the real Ideas draft boundary

@pytest.fixture
def ws(tmp_path):
    ws = tmp_path / "profiles" / "ruby" / "workspace"
    ws.mkdir(parents=True)
    conn = store.open_store(ws)
    conn.executescript(goals.DDL)
    conn.close()
    return ws


def routine(**kw):
    return {"id": "r00000001", "recipe": "custom", "title": "Evening reflection", "description": "", "time": "09:00",
            "days": "daily", "enabled": True, "job_id": "abc123def456", **kw}


def test_bill_draft_calculates_total_estimates_unconfirmed_and_asks_for_missing(ws):
    reg = ws / "bills.md"
    reg.write_text((FIX / "bills_register.md").read_text()
                   + "| Example Water | utilities | monthly day 26 | 2026-11-26 | | no | active | email | |\n")
    (ws / "collectors.json").write_text(json.dumps({"bills": {"path": str(reg)}}))
    txt = ideas.build_result(ws, routine(recipe="bill-watcher"), NOW)
    assert "3 bills overdue or due within 7 days" in txt
    assert "Example Power Co: due 2026-11-25, $112.40." in txt
    assert "- Example Water: due 2026-11-26, [missing: amount]." in txt
    assert "Listed amounts total $197.40 across 2 bills with an amount." in txt          # 112.40 + 85.00
    assert "- Example Gym (proposed): about $30.00 (estimate: amount on an entry you haven't confirmed)." in txt
    assert txt.rstrip().endswith("Follow-up: Add the amount for Example Water in your Bills Register.")
    assert "Nothing was paid or changed." in txt and "12345678" not in txt


def test_bill_draft_unconfigured_register_gives_follow_up(ws):
    txt = ideas.build_result(ws, routine(recipe="bill-watcher"), NOW)
    assert "isn't set up" in txt and "Follow-up:" in txt and "collectors.json" in txt


def test_morning_draft_without_a_check_marks_counts_missing(ws):
    txt = ideas.build_result(ws, routine(recipe="morning-plan", description="Stretch 10 minutes"),
                             datetime(2026, 12, 14, 7, 30, tzinfo=ET))
    assert txt.startswith("Morning summary for Monday 14 December (read-only).")
    assert "[missing: calendar and task counts]" in txt and "Follow-up:" in txt
    assert "\nYour note: \u201cStretch 10 minutes\u201d.\nFollow-up:" in txt   # owner's words quoted as data


def test_savings_draft_asks_for_missing_target(ws):
    c = sqlite3.connect(ws / "ruby.db")
    c.execute("INSERT INTO goals (slug, title, category, momentum, created_at, updated_at) VALUES "
              "('save', 'Save 1000', 'finance', 'at_risk', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')")
    c.commit()
    c.close()
    txt = ideas.build_result(ws, routine(recipe="savings-check-in"), NOW)
    assert "- Save 1000: at risk, target [missing: target date]; last progress never logged." in txt
    assert "Follow-up: Set a target date for Save 1000 under Goals." in txt


def test_fabricated_figure_in_a_builder_is_withheld_at_the_boundary(ws, monkeypatch):
    def lying(d, conn, data, r, now):
        d.line("You saved $500 this month.")
    monkeypatch.setitem(ideas.BUILDERS, "custom", lying)
    txt = ideas.build_result(ws, routine(recipe="custom", description="x"), NOW)
    assert "500" not in txt and "withheld" in txt and "unsupported_number" in txt

    def paraphrase(d, conn, data, r, now):   # a later edit of the rendered text cannot add a figure either
        d.source("x", {"n": 2})
        d.verified("n", "x", "n", "int")
        d.line("{n} goals.")
        d.lines.append("And 7 more.")
    monkeypatch.setitem(ideas.BUILDERS, "custom", paraphrase)
    txt = ideas.build_result(ws, routine(recipe="custom", description="x"), NOW)
    assert "7 more" not in txt and "withheld" in txt


@pytest.mark.parametrize("recipe", sorted(ideas.CAPABILITIES))
def test_every_recipe_renders_through_the_grounded_draft(ws, recipe, monkeypatch):
    seen = []
    real = md.Draft.render

    def spy(self, limit=None):
        out = real(self, limit)
        seen.append(md.unsupported(out, self))
        return out
    monkeypatch.setattr(md.Draft, "render", spy)
    shutil.copy2(FIX / "bills_register.md", ws / "bills.md")
    (ws / "collectors.json").write_text(json.dumps({"bills": {"path": str(ws / "bills.md")}}))
    txt = ideas.build_result(ws, routine(recipe=recipe, description="Walk 20 minutes"), NOW)
    assert txt and seen == [[]]
