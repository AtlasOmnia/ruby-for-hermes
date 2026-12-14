"""External sidecar file-drop intake contract tests (synthetic files only)."""
from __future__ import annotations

import importlib
import json
import uuid

import pytest


def _intake():
    try:
        return importlib.import_module("ruby.intake")
    except ImportError:
        return None


def test_intake_config_uses_versioned_source_contract():
    intake = _intake()
    assert intake is not None, "file-drop intake module is not implemented"
    cfg = intake.parse_config({
        "schema": "ruby-intake/v1",
        "sources": {
            "sample": {
                "max_per_day": 3,
                "live": "deadline_only",
                "counts_toward_precision": False,
                "mute_namespace": "sample-items",
            }
        },
    })
    assert cfg["sources"]["sample"] == {
        "max_per_day": 3,
        "live": "deadline_only",
        "counts_toward_precision": False,
        "mute_namespace": "sample-items",
    }


def test_intake_config_rejects_unsafe_names_and_unknown_fields():
    intake = _intake()
    assert intake is not None, "file-drop intake module is not implemented"
    source = {
        "max_per_day": 1,
        "live": "any",
        "counts_toward_precision": True,
        "mute_namespace": "sample",
    }
    for name in ("../escape", "..", "UPPER", "with/slash"):
        with pytest.raises(intake.ConfigError):
            intake.parse_config({"schema": "ruby-intake/v1", "sources": {name: source}})
    with pytest.raises(intake.ConfigError):
        intake.parse_config({"schema": "ruby-intake/v1", "sources": {"sample": {**source, "extra": 1}}})
    with pytest.raises(intake.ConfigError):
        intake.parse_config({"schema": "wrong", "sources": {}})


def test_absent_config_disables_intake_without_creating_drop_root(tmp_path):
    intake = _intake()
    assert intake is not None, "file-drop intake module is not implemented"
    load_config = getattr(intake, "load_config", None)
    assert callable(load_config), "intake config loader is not implemented"
    data = tmp_path / "workspace"
    data.mkdir()
    assert load_config(data) is None
    assert not (data / "intake").exists()


def _config(max_per_day=10, live="any", counts=True):
    return {
        "schema": "ruby-intake/v1",
        "sources": {
            "sample": {
                "max_per_day": max_per_day,
                "live": live,
                "counts_toward_precision": counts,
                "mute_namespace": "sample-items",
            }
        },
    }


def _item(item_id, *, source="sample", item_ref="task:one", lane="personal", text="A synthetic task",
          expires_at="2026-11-24T14:00:00-05:00", **overrides):
    item = {
        "schema": "ruby-intake-item/v1",
        "id": item_id,
        "source": source,
        "item_ref": item_ref,
        "lane": lane,
        "kind": "deadline",
        "text": text,
        "due": "2026-11-23",
        "expires_at": expires_at,
        "deadline": True,
    }
    item.update(overrides)
    return item


def _write_item(data, filename, doc):
    drop = data / "intake" / "sample"
    drop.mkdir(parents=True, exist_ok=True)
    (drop / filename).write_text(json.dumps(doc))
    return drop


def test_atomic_pickup_accepts_complete_item_and_ignores_tmp(data_dir):
    intake = _intake()
    assert intake is not None
    ingest = getattr(intake, "ingest", None)
    assert callable(ingest), "file-drop ingestion is not implemented"
    import json
    import uuid

    from conftest import et
    from ruby import store

    item_id = str(uuid.uuid4())
    (data_dir / "intake.json").write_text(json.dumps(_config()))
    drop = _write_item(data_dir, f"{item_id}.json", _item(item_id, detail_ref="opaque:1"))
    pending_id = str(uuid.uuid4())
    (drop / f"{pending_id}.json.tmp").write_text("partial")
    conn = store.open_store(data_dir)
    ingest(data_dir, conn, et(2026, 11, 23, 9, 0))
    row = conn.execute("SELECT item_ref, lane, source, kind, text, due, expires_at, payload FROM candidates").fetchone()
    assert row["item_ref"] == "task:one" and row["lane"] == "personal" and row["source"] == "ext:sample"
    assert row["kind"] == "deadline" and row["text"] == "A synthetic task"
    assert json.loads(row["payload"])["detail_ref"] == "opaque:1"
    assert (drop / "done" / f"{item_id}.json").is_file()
    assert (drop / f"{pending_id}.json.tmp").read_text() == "partial"
    assert not (drop / f"{item_id}.json").exists()
    conn.close()


def test_daily_limit_counts_accepted_items_per_local_day(data_dir):
    from conftest import et
    from ruby import store

    (data_dir / "intake.json").write_text(json.dumps(_config(max_per_day=1)))
    drop = data_dir / "intake" / "sample"
    drop.mkdir(parents=True)
    ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    for index, item_id in enumerate(ids):
        (drop / f"{item_id}.json").write_text(json.dumps(_item(item_id, item_ref=f"task:{index}")))
    conn = store.open_store(data_dir)
    stats = _intake().ingest(data_dir, conn, et(2026, 11, 23, 9, 0))
    assert stats["accepted"] == 1 and stats["rejected"] == 1
    assert conn.execute("SELECT count(*) FROM candidates WHERE source='ext:sample'").fetchone()[0] == 1
    reason_files = list((drop / "rejected").glob("*.reason.txt"))
    assert len(reason_files) == 1 and reason_files[0].read_text().strip() == "daily_limit"
    conn.close()


def test_rejects_work_oversize_missing_expiry_and_symlink(data_dir, tmp_path):
    from conftest import et
    from ruby import store

    (data_dir / "intake.json").write_text(json.dumps(_config()))
    drop = data_dir / "intake" / "sample"
    drop.mkdir(parents=True)
    rejected = [
        _item(str(uuid.uuid4()), lane="work"),
        _item(str(uuid.uuid4()), text="x" * 321),
        {k: v for k, v in _item(str(uuid.uuid4())).items() if k != "expires_at"},
        _item(str(uuid.uuid4()), expires_at="2026-12-08T14:00:00-05:00"),
    ]
    for item in rejected:
        (drop / f"{item['id']}.json").write_text(json.dumps(item))
    link_id = str(uuid.uuid4())
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(_item(link_id)))
    (drop / f"{link_id}.json").symlink_to(outside)
    conn = store.open_store(data_dir)
    stats = _intake().ingest(data_dir, conn, et(2026, 11, 23, 9, 0))
    assert stats["accepted"] == 0 and stats["rejected"] == 5
    assert conn.execute("SELECT count(*) FROM candidates WHERE source LIKE 'ext:%'").fetchone()[0] == 0
    reasons = {p.read_text().strip() for p in (drop / "rejected").glob("*.reason.txt")}
    assert {"invalid_lane", "invalid_text", "invalid_fields", "expiry_too_far", "symlink"} <= reasons
    assert outside.is_file()
    conn.close()
