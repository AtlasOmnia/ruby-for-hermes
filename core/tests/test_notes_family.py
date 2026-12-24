"""Issue #40: every notes source ``notes_<kind>`` is treated as a note by the rest of Ruby (and the new kinds parse).

Uses only modules that already existed at the base, so these tests show the base behaviour they change. Invented
data only.
"""
from __future__ import annotations

import pytest

from collector_helpers import NOW
from ruby import findings, patterns, saferender, snapshot, stated_deadline, store
from ruby.collectors import base, config as ccfg


def _note(source, lane="personal", **over):
    return base.record(lane, source, f"note:{source[6:]}:abc123abc123", "2026-11-23T14:00:00+00:00",
                       title="JOTTER_TITLE_MARK", title_hash="t" * 12, folder="JOTTER_FOLDER_MARK",
                       modified="2026-11-23T08:00:00-05:00", body="JOTTER_BODY_MARK", body_status="ok",
                       body_truncated=False, pointer_only=lane == "work", untrusted_content=True, **over)


def test_saved_snapshot_drops_text_of_any_notes_app(data_dir):
    conn = store.open_store(data_dir)
    store.save_snapshot(conn, "t1", NOW, "weekday", [_note("notes_jotter"), _note("notes_keep")], [])
    raw = conn.execute("SELECT records FROM tick_snapshots").fetchone()[0]
    conn.close()
    for leak in ("JOTTER_BODY_MARK", "JOTTER_TITLE_MARK", "JOTTER_FOLDER_MARK"):
        assert leak not in raw
    assert "tttttttttttt" in raw and "note:jotter:abc123abc123" in raw


def test_decision_hash_ignores_note_text_for_any_notes_app():
    a, b = _note("notes_jotter"), _note("notes_jotter")
    b.update(body="another body", title="another title")
    assert snapshot.decision_hash([a]) == snapshot.decision_hash([b])
    b["modified"] = "2026-11-23T08:30:00-05:00"
    assert snapshot.decision_hash([a]) != snapshot.decision_hash([b])


def test_wording_and_labels_call_any_notes_app_notes():
    rec = _note("notes_jotter")
    assert findings.LABELS.get("notes_jotter") is None
    assert findings.label("notes_jotter") == "notes" and findings.label("weather") == "weather"
    assert patterns.norm_source("notes_jotter") == "notes"
    assert stated_deadline.is_note("notes_jotter") and stated_deadline.is_note("notes_apple")
    assert not stated_deadline.is_note("todoist")
    texts = [t for _, t in saferender.offer_ladder(dict(rec, lane="work"), "WORK", NOW)]
    assert texts and all("check WORK notes" in t for t in texts[1:]), texts


def test_new_kinds_parse_and_old_refusals_stay(tmp_path):
    cfg = ccfg.parse({"schema": "ruby-collectors/v1", "notes": {
        "notion": {"server": "notion", "folders": {"Home": "personal"}},
        "evernote": {"server": "evernote"},
        "keep": {"export_dir": str(tmp_path)},
        "jotter": {"contract": "ruby-notes/v1", "folders": {"Family": "personal"}}}})
    assert cfg["notes_notion"]["limit"] == 20 and cfg["notes_notion"]["unmapped_lane"] == "work"
    assert cfg["notes_keep"]["export_dir"] == str(tmp_path)
    assert cfg["notes_jotter"]["folders"] == {"Family": "personal"} and cfg["notes_jotter"]["per_note_chars"] == 1500
    with pytest.raises(ccfg.ConfigError, match="unknown kinds"):
        ccfg.parse({"notes": {"cloudnotes": {}}})
    with pytest.raises(ccfg.ConfigError, match="OneNote cannot be connected"):
        ccfg.parse({"notes": {"onenote": {}}})
    with pytest.raises(ccfg.ConfigError, match="server"):
        ccfg.parse({"notes": {"notion": {}}})
    with pytest.raises(ccfg.ConfigError, match="absolute path"):
        ccfg.parse({"notes": {"keep": {"export_dir": "relative/Takeout"}}})
    with pytest.raises(ccfg.ConfigError, match="unknown settings"):
        ccfg.parse({"notes": {"evernote": {"server": "evernote", "password": "x"}}})
    with pytest.raises(ccfg.ConfigError, match="at most"):
        ccfg.parse({"notes": {"notion": {"server": "notion", "limit": 200}}})
    with pytest.raises(ccfg.ConfigError, match="lanes must be"):
        ccfg.parse({"notes": {"keep": {"export_dir": str(tmp_path), "folders": {"A": "secret"}}}})
    off = ccfg.parse({"notes": {"notion": {"enabled": False}}})
    assert not ccfg.enabled(off, "notes_notion")


def test_existing_notes_settings_parse_exactly_as_before(tmp_path):
    doc = {"schema": "ruby-collectors/v1", "notes": {"obsidian": {"vault": str(tmp_path), "folders": {"W": "work"}},
                                                     "apple": {"folders": {"Family": "personal"}}}}
    cfg = ccfg.parse(doc)
    assert set(k for k in cfg if k.startswith("notes")) == {"notes_obsidian", "notes_apple"}
    assert cfg["notes_obsidian"] == {**ccfg.DEFAULTS["notes_obsidian"], "vault": str(tmp_path), "folders": {"W": "work"}}
    assert cfg["notes_apple"] == {**ccfg.DEFAULTS["notes_apple"], "folders": {"Family": "personal"}}
    assert snapshot.note_apps(cfg) == []
