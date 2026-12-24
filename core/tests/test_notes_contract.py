"""Issue #40: the notes source contract. A made-up app that meets only the minimum works with no other change.

Invented data only: in-memory readers, no real notes app, account or network.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from collector_helpers import NOW
from conftest import et
from ruby import dream, judge_tick, snapshot, store, tick
from ruby.collectors import base, config as ccfg, notes_contract as nc

MINIMAL = nc.Declaration("jotter", True, "title and text", "last change", "jotter id", "notebook",
                         "raises on failure, [] when empty")


class Jotter:
    """A made-up notes app that offers exactly the minimum (id, title, text, modified, folder)."""
    declaration = MINIMAL

    def __init__(self, items=None, fail=None):
        self.items, self.fail, self.calls = items if items is not None else [], fail, 0

    def read(self, cfg, now):
        self.calls += 1
        if self.fail:
            raise base.CollectorError(self.fail)
        return list(self.items)


def item(ident, title="Plan", folder="Family", age_h=1.0, text="body of the plan", **over):
    return {"id": ident, "title": title, "text": text, "modified": (NOW - timedelta(hours=age_h)).isoformat(),
            "folder": folder, **over}


def section(**over):
    doc = {"schema": "ruby-collectors/v1", "notes": {"jotter": {"contract": "ruby-notes/v1",
                                                                "folders": {"Family": "personal"}, **over}}}
    return ccfg.parse(doc)["notes_jotter"]


@pytest.fixture
def jotter(monkeypatch):
    app = Jotter()
    monkeypatch.setattr(nc, "_registered", {})
    nc.register("jotter", lambda: app)
    return app


def test_older_readers_are_described_by_the_contract():
    assert nc.missing(nc.OBSIDIAN) == [] and nc.missing(nc.APPLE) == []
    assert nc.OBSIDIAN.folder and nc.APPLE.folder
    assert nc.missing(MINIMAL) == []
    assert nc.missing(MINIMAL._replace(read_only=False)) == ["read_only"]
    assert nc.missing(MINIMAL._replace(stable_id=" ", modified="")) == ["modified", "stable_id"]
    assert nc.missing(MINIMAL._replace(folder=None)) == []     # no folder is allowed: every note counts as work
    assert nc.missing({"kind": "x"}) == list(nc.MINIMUM)
    assert nc.is_source("notes_obsidian") and nc.is_source("notes_jotter") and not nc.is_source("notes_")


def test_made_up_app_runs_through_the_real_tick_and_nothing_of_its_text_is_kept(data_dir, jotter):
    jotter.items = [item("j1", title="JOT_TITLE_MARK", text="JOT_BODY_MARK private plan"),
                    item("j2", title="Old", folder=None, age_h=400)]
    cfg_doc = {"schema": "ruby-collectors/v1", "calendar": {},
               "notes": {"jotter": {"contract": "ruby-notes/v1", "folders": {"Family": "personal"}}}}
    (data_dir / "collectors.json").write_text(json.dumps(cfg_doc))
    real = snapshot.default_collectors(ccfg.parse(cfg_doc))
    assert "notes_jotter" in real
    from test_snapshot import fakes
    fns, _ = fakes(notes_jotter=real["notes_jotter"])
    rec = tick.run(now=et(2026, 11, 23, 9, 0), collectors=fns)
    assert rec["decision"] == "ran_noop"
    srcs = {c["source"]: c for c in rec["coverage"]["sources"]}
    assert srcs["notes_jotter"] == {"source": "notes_jotter", "ok": True, "error": None, "n": 2}
    assert jotter.calls == 1
    # a judged tick stores its snapshot: the app's own records, saved the way the tick saves them
    snap = snapshot.build(ccfg.parse(cfg_doc), NOW, collectors=fns)
    assert {r["source"] for r in snap["records"]} >= {"notes_jotter"} and jotter.calls == 2
    conn = store.open_store(data_dir)
    store.save_snapshot(conn, "judged", NOW, "weekday", snap["records"], [])
    conn.commit()
    conn.close()
    raw = b"".join(p.read_bytes() for p in data_dir.rglob("*") if p.is_file())
    for leak in (b"JOT_BODY_MARK", b"JOT_TITLE_MARK", b"private plan"):
        assert leak not in raw


def test_records_match_the_older_notes_records(jotter):
    jotter.items = [item("j1"), item("j2", folder=None), item("j3", folder="Elsewhere")]
    res = nc.collect("jotter", section(), NOW)
    assert res.coverage == {"source": "notes_jotter", "ok": True, "error": None, "n": 3}
    lanes = sorted(((r["folder"], r["lane"], r["pointer_only"]) for r in res.records), key=str)
    assert lanes == [("Elsewhere", "work", True), ("Family", "personal", False), (None, "work", True)]
    one = next(r for r in res.records if r["folder"] == "Family")
    assert one["ref"].startswith("note:jotter:") and one["untrusted_content"] is True and one["body"] == "body of the plan"
    assert set(one) == {"lane", "source", "ref", "fetched_at", "title", "title_hash", "folder", "modified", "body",
                        "body_status", "body_truncated", "pointer_only", "untrusted_content"}


def test_notes_without_a_folder_count_as_work_or_are_skipped_when_unmapped_is_ignore(jotter):
    jotter.items = [item("j1", folder=None), item("j2", folder=[]), item("j3", folder="Family")]
    lanes = sorted(r["lane"] for r in nc.collect("jotter", section(unmapped_lane="personal"), NOW).records)
    assert lanes == ["personal", "work", "work"]
    kept = nc.collect("jotter", section(unmapped_lane="ignore"), NOW).records
    assert [r["folder"] for r in kept] == ["Family"]


def test_labels_in_two_lanes_take_the_strict_one_and_an_ignored_label_skips_the_note(jotter):
    jotter.items = [item("j1", folder=["Family", "Office"]), item("j2", folder=["Family", "Hidden"]),
                    item("j3", folder=["Family", "Home"])]
    cfg = section(folders={"Family": "personal", "Home": "personal", "Office": "business", "Hidden": "ignore"})
    got = sorted((r["folder"], r["lane"]) for r in nc.collect("jotter", cfg, NOW).records)
    assert got == [("Family / Home", "personal"), ("Family / Office", "work")]


def test_no_notes_and_could_not_read_are_different(jotter):
    assert nc.collect("jotter", section(), NOW).coverage == {"source": "notes_jotter", "ok": True, "error": None,
                                                             "n": 0}
    jotter.fail = "connection_expired"
    assert nc.collect("jotter", section(), NOW).coverage == {"source": "notes_jotter", "ok": False,
                                                             "error": "connection_expired", "n": 0}
    jotter.fail = None
    for bad in ({"id": "", "title": "x", "text": "", "modified": NOW.isoformat()},
                {"id": "a", "title": "x", "text": "", "modified": "2026-11-23T09:00:00"},    # no zone
                {"id": "a", "title": "x", "text": 5, "modified": NOW.isoformat()},
                {"id": "a", "title": "x", "text": "", "modified": NOW.isoformat(), "exported": "23 Nov"},
                "not a note"):
        jotter.items = [item("ok1"), bad]
        res = nc.collect("jotter", section(), NOW)
        assert (res.coverage["ok"], res.coverage["error"], res.records) == (False, "bad_item", []), bad
    jotter.items = [item("same"), item("same")]
    assert nc.collect("jotter", section(), NOW).coverage["error"] == "bad_item"
    jotter.read = lambda cfg, now: {"notes": []}
    assert nc.collect("jotter", section(), NOW).coverage["error"] == "bad_output"


def test_unknown_or_unfit_reader_is_never_read(monkeypatch):
    monkeypatch.setattr(nc, "_registered", {})
    assert nc.collect("jotter", section(), NOW).coverage["error"] == "app_unknown"
    writer = Jotter([item("j1")])
    writer.declaration = MINIMAL._replace(read_only=False)
    assert nc.collect("jotter", section(), NOW, reader=writer).coverage["error"] == "contract_unmet"
    assert writer.calls == 0
    other = Jotter([item("j1")])
    other.declaration = MINIMAL._replace(kind="other")
    assert nc.collect("jotter", section(), NOW, reader=other).coverage["error"] == "contract_unmet"
    with pytest.raises(ValueError):
        nc.register("keep", Jotter)
    with pytest.raises(ValueError):
        nc.register("Bad Kind", Jotter)


def test_existing_size_limits_apply(jotter):
    jotter.items = [item(f"j{i}", title="T" * 300, text="word " * 1000, age_h=i + 1) for i in range(8)]
    res = nc.collect("jotter", section(per_note_chars=100, total_chars=250, limit=5), NOW)
    assert len(res.records) == 5
    assert sorted(len(r["body"] or "") for r in res.records if r["body_status"] == "ok") == [50, 100, 100]
    assert sum(r["body_status"] == "budget_exhausted" for r in res.records) == 2
    assert all(len(r["title"]) <= 160 for r in res.records)
    assert all(r["body_truncated"] for r in res.records if r["body_status"] == "ok")


def test_recent_notes_first_with_a_few_older_ones(jotter):
    jotter.items = [item("new", age_h=2), *[item(f"old{i}", age_h=100 + i) for i in range(5)]]
    res = nc.collect("jotter", section(since_h=24, recent=2), NOW)
    assert len(res.records) == 3


def test_work_notes_never_go_to_a_hermes_model(jotter):
    jotter.items = [item("w1", folder="Office"), item("n1", folder=None), item("p1")]
    recs = nc.collect("jotter", section(folders={"Family": "personal", "Office": "work"}), NOW).records
    leave = {r["folder"]: judge_tick._may_leave(r) for r in recs}
    assert leave == {"Office": False, None: False, "Family": True}
    assert [dream._may_leave(r) for r in recs if r["lane"] == "work"] == [False, False]


def test_a_copy_carries_its_export_date(jotter):
    jotter.items = [item("k1", exported="2026-11-20")]
    rec = nc.collect("jotter", section(), NOW).records[0]
    assert rec["exported"] == "2026-11-20"


def test_read_only_fence_never_passes_another_tool():
    sent = []
    fence = nc.ReadOnlyTools({"list_notes"}, lambda tool, args: sent.append((tool, args)) or {"ok": True})
    assert fence("list_notes", {"q": 1}) == {"ok": True}
    for tool in ("delete_note", "LIST_NOTES", "list_notes ", None, 3):
        with pytest.raises(base.CollectorError, match="tool_not_allowed"):
            fence(tool, {})
    with pytest.raises(base.CollectorError, match="arguments_invalid"):
        fence("list_notes", ["x"])
    assert sent == [("list_notes", {"q": 1})]
