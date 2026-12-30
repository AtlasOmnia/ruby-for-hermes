"""Tests for opt-in GLiDE 9B local triage tier (settings, gate, fail-open, tick short-circuit, CLI)."""
from __future__ import annotations

import json
import os
import pytest

from ruby import glide_triage, triage_mode
import rubyctl


def test_triage_mode_defaults_and_fail_closed(tmp_path):
    assert triage_mode.load(tmp_path) == {
        "mode": "off", "threshold": 0.20, "endpoint": "127.0.0.1:31825", "fail_open": "on",
    }
    assert triage_mode.save(tmp_path, "mode", "glide9_triage")["mode"] == "glide9_triage"
    assert triage_mode.save(tmp_path, "threshold", 0.25)["threshold"] == 0.25
    assert triage_mode.save(tmp_path, "endpoint", "10.0.0.2:31825")["endpoint"] == "10.0.0.2:31825"
    assert triage_mode.save(tmp_path, "fail_open", "off")["fail_open"] == "off"

    for k, bad in (
        ("mode", "cloud"),
        ("threshold", 0.99),
        ("threshold", 0.01),
        ("endpoint", "evil.example.com:443"),
        ("endpoint", "127.0.0.1:80"),
        ("fail_open", "maybe"),
    ):
        with pytest.raises(ValueError):
            triage_mode.save(tmp_path, k, bad)

    # Corrupt / symlink fails closed to mode="off"
    p = triage_mode.path(tmp_path)
    p.write_text("{bad", encoding="utf-8")
    assert triage_mode.load(tmp_path)["mode"] == "off"

    target = tmp_path / "other.json"
    target.write_text(json.dumps({"schema": triage_mode.SCHEMA, "mode": "glide9_triage"}))
    p.unlink()
    os.symlink(target, p)
    assert triage_mode.load(tmp_path)["mode"] == "off"


def test_glide_triage_gate_decisions_and_fail_open(tmp_path):
    recs = [{"ref": "todoist:1", "title": "Administer prescribed eye drops to the older dog", "due": "2026-12-30"}]
    # Off by default -> skip
    assert glide_triage.evaluate(tmp_path, recs, scorer=lambda _: 0.01)["decision"] == "skip"

    triage_mode.save(tmp_path, "mode", "glide9_triage")
    triage_mode.save(tmp_path, "threshold", 0.20)

    # Below threshold -> silent (short-circuits main model)
    low = glide_triage.evaluate(tmp_path, recs, scorer=lambda _: 0.03)
    assert low["decision"] == "silent" and low["reason"] == "glide_below_threshold"

    # At/above threshold -> escalate to main model with selected_ref
    high = glide_triage.evaluate(tmp_path, recs, scorer=lambda items: (0.79, items[0]["ref"]))
    assert high["decision"] == "escalate" and high["reason"] == "glide_escalate"
    assert high["selected_ref"] == "todoist:1"

    # Worker offline with fail_open=on -> escalates so urgent items are never lost
    def boom(_):
        raise ConnectionRefusedError("worker down")

    fo = glide_triage.evaluate(tmp_path, recs, scorer=boom)
    assert fo["decision"] == "escalate" and fo["reason"].startswith("glide_fail_open:")

    # Worker offline with fail_open=off -> silent
    triage_mode.save(tmp_path, "fail_open", "off")
    fc = glide_triage.evaluate(tmp_path, recs, scorer=boom)
    assert fc["decision"] == "silent" and fc["reason"].startswith("glide_unavailable:")


def test_rubyctl_triage_cli(tmp_path, capsys):
    assert rubyctl.triage_cmd(["--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["triage"]["mode"] == "off"

    assert rubyctl.triage_cmd(["mode", "glide9_triage", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["triage"]["mode"] == "glide9_triage"

    assert rubyctl.triage_cmd(["threshold", "0.25", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["triage"]["threshold"] == 0.25

    assert rubyctl.triage_cmd(["endpoint", "10.0.0.2:31825", "--data-dir", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["triage"]["endpoint"] == "10.0.0.2:31825"

    assert rubyctl.triage_cmd(["endpoint", "https://bad.com", "--data-dir", str(tmp_path), "--json"]) == 2
