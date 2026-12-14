"""Atomic request-queue contract tests."""
from __future__ import annotations

import importlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)


def queue():
    return importlib.import_module("ruby.hands.queue")


def doc(request_id="request_0001"):
    return {"v": 1, "request_id": request_id, "action_type": "todoist.reschedule",
            "params": {"tasks": []}}


def test_enqueue_requires_existing_real_incoming_directory(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    with pytest.raises(q.QueueUnavailable):
        q.enqueue(root, doc())
    q.ensure(root)
    incoming = root / "incoming"
    incoming.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    incoming.symlink_to(outside, target_is_directory=True)
    with pytest.raises(q.QueueUnavailable):
        q.enqueue(root, doc())


def test_enqueue_and_claim_are_atomic_and_dot_temps_are_ignored(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    tmp = root / "incoming" / ".request_0002.leftover.tmp"
    tmp.write_text(json.dumps(doc("request_0002")), encoding="utf-8")
    path = q.enqueue(root, doc("request_0001"))
    assert path.parent == root / "incoming"
    assert list((root / "incoming").glob("*.tmp")) == [tmp]
    claimed = q.claim(root)
    assert [rid for _, rid in claimed] == ["request_0001"]
    assert q.load(claimed[0][0]) == doc("request_0001")
    q.finish(root, claimed[0][0])
    assert q.claim(root) == []
    assert tmp.exists()  # a crash-left dotfile is harmless and intentionally ignored


def test_enqueue_is_idempotent_across_queue_lifecycle(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    first = q.enqueue(root, doc())
    before = (first.stat().st_mtime_ns, first.read_bytes())
    assert q.enqueue(root, {**doc(), "params": {"tasks": ["replacement"]}}) == first
    assert (first.stat().st_mtime_ns, first.read_bytes()) == before

    processing = root / "processing" / "request_0002.json"
    processing.write_text(json.dumps(doc("request_0002")), encoding="utf-8")
    assert q.enqueue(root, doc("request_0002")) == processing
    done = root / "done" / "request_0003.json"
    done.write_text(json.dumps(doc("request_0003")), encoding="utf-8")
    assert q.enqueue(root, doc("request_0003")) == done
    response = root / "responses" / "request_0004.json"
    response.write_text(json.dumps({"request_id": "request_0004"}), encoding="utf-8")
    assert q.enqueue(root, doc("request_0004")) == response


def test_claim_recovers_processing_files_and_ignores_symlinks(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    recovered = root / "processing" / "request_0002.json"
    recovered.write_text(json.dumps(doc("request_0002")), encoding="utf-8")
    outside = tmp_path / "external.json"
    outside.write_text(json.dumps(doc("request_0003")), encoding="utf-8")
    (root / "incoming" / "request_0003.json").symlink_to(outside)
    (root / "incoming" / ".hidden.json").write_text(json.dumps(doc("request_0004")), encoding="utf-8")
    incoming = root / "incoming" / "request_0001.json"
    incoming.write_text(json.dumps(doc("request_0001")), encoding="utf-8")
    claimed = q.claim(root)
    assert [rid for _, rid in claimed] == ["request_0001", "request_0002"]
    assert all(path.parent == root / "processing" for path, _ in claimed)
    # A crashed processing file is deliberately recovered until its owner finishes it.
    assert [rid for _, rid in q.claim(root)] == ["request_0001", "request_0002"]


def test_claim_returns_oversized_regular_files_for_executor_rejection(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    source = root / "incoming" / "request_0001.json"
    source.write_bytes(b"{" + b" " * (64 * 1024) + b"}")
    assert [(p.name, rid) for p, rid in q.claim(root)] == [("request_0001.json", "request_0001")]
    assert q.load(root / "processing" / source.name) is None


def test_response_write_is_atomic_bounded_and_request_id_matched(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    value = {"v": 1, "request_id": "request_0001", "ok": True}
    path = q.write_response(root, "request_0001", value)
    assert path == root / "responses" / "request_0001.json"
    assert q.read_response(root, "request_0001") == value
    assert not list((root / "responses").glob(".*.tmp"))
    wrong = root / "responses" / "request_0002.json"
    wrong.write_text(json.dumps({"request_id": "request_0001"}), encoding="utf-8")
    assert q.read_response(root, "request_0002") is None
    oversized = root / "responses" / "request_0003.json"
    oversized.write_bytes(b" " * (64 * 1024 + 1))
    assert q.read_response(root, "request_0003") is None
    bad_json = root / "responses" / "request_0004.json"
    bad_json.write_text("not json", encoding="utf-8")
    assert q.read_response(root, "request_0004") is None
    link = root / "responses" / "request_0005.json"
    link.symlink_to(path)
    assert q.read_response(root, "request_0005") is None


def test_finish_moves_claim_to_done_and_prune_only_removes_old_history(tmp_path):
    q = queue()
    root = tmp_path / "queue"
    q.ensure(root)
    incoming = q.enqueue(root, doc())
    claimed = q.claim(root)[0][0]
    destination = q.finish(root, claimed)
    assert destination == root / "done" / "request_0001.json"
    assert not incoming.exists() and destination.exists()

    response = q.write_response(root, "request_0001", {"request_id": "request_0001"})
    stale_done = root / "done" / "old.json"
    stale_response = root / "responses" / "old.json"
    stale_done.write_text("{}", encoding="utf-8")
    stale_response.write_text("{}", encoding="utf-8")
    old = (NOW - timedelta(days=8)).timestamp()
    os.utime(stale_done, (old, old))
    os.utime(stale_response, (old, old))
    q.prune(root, NOW, days=7)
    assert not stale_done.exists() and not stale_response.exists()
    assert destination.exists() and response.exists()
