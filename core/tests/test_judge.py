"""Judgment call (spec §6, ruby/judge.py): schema-constrained router call with pinned sampler; malformed output,
unknown item_ref, overlength and control text are failures (never an offer)."""
from __future__ import annotations

import json

import pytest

from conftest import et
from judge_helpers import decision, make_router, ready_script, task
from router_helpers import completion_doc
from ruby import judge, prompt

NOW = et(2026, 11, 23, 9, 0)
REC = task(1, "2026-11-23")


def run(*completions, records=(REC,)):
    r, t, _ = make_router(ready_script(*completions))
    p = prompt.build(list(records), NOW, band="weekday", facts=[])
    return judge.judge(r, p, deadline_s=60), t


def test_valid_offer():
    j, t = run(decision("offer", "todoist:1", "Your library card renewal is due today."))
    assert (j.outcome, j.decision, j.item_ref, j.reason) == ("ok", "offer", "todoist:1", None)
    assert j.text == "Your library card renewal is due today." and j.lane == "personal"


def test_silent_is_ok():
    j, _ = run(decision("silent"))
    assert (j.outcome, j.decision, j.item_ref, j.text) == ("ok", "silent", None, None)


def test_request_is_schema_constrained_with_pinned_sampler():
    _, t = run(decision("silent"))
    body = t.posts()[0][2]
    assert body["temperature"] == 0.2 and body["max_tokens"] <= 4096
    assert body["response_format"]["type"] == "json_schema"
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema == judge.SCHEMA
    assert set(schema["required"]) == {"decision", "item_ref", "trigger", "lane", "time_critical", "text"}
    assert schema["properties"]["decision"]["enum"] == ["silent", "offer", "question"]


@pytest.mark.parametrize("content", ["not json", json.dumps({"decision": "maybe"}),
                                     json.dumps({**decision("offer", "todoist:1", "x"), "extra": 1})])
def test_schema_rejection_is_counted_failure(content):
    r, t, _ = make_router(ready_script((200, completion_doc(content))))
    j = judge.judge(r, prompt.build([REC], NOW, band="weekday", facts=[]), deadline_s=60)
    assert (j.outcome, j.reason) == ("invalid", "schema") and j.decision is None


def test_unknown_item_ref_rejected():
    j, _ = run(decision("offer", "todoist:999", "Something is due."))
    assert (j.outcome, j.reason) == ("invalid", "unknown_item_ref")


def test_missing_item_ref_or_text_rejected():
    assert run(decision("offer", None, "Something is due."))[0].reason == "missing_item_ref"
    assert run(decision("question", "todoist:1", ""))[0].reason == "missing_text"


def test_overlength_rejected_and_limit_inclusive():
    assert run(decision("offer", "todoist:1", "a" * 320))[0].outcome == "ok"
    j, _ = run(decision("offer", "todoist:1", "a" * 321))
    assert (j.outcome, j.reason) == ("invalid", "overlength")


@pytest.mark.parametrize("text", ["Due today\x07", "Due\ntoday", "Due\u202etoday", "[H12] Due today",
                                  "<think>Due today"])
def test_control_text_rejected(text):
    j, _ = run(decision("offer", "todoist:1", text))
    assert (j.outcome, j.reason) == ("invalid", "control_chars")


def test_lane_and_time_critical_come_from_code_not_model():
    j, _ = run(decision("offer", "todoist:1", "Due today.", lane="work", time_critical=True))
    assert j.lane == "personal" and j.lane_mismatch is True
    assert j.model_time_critical is True


def test_router_unavailable_is_not_invalid():
    r, _, _ = make_router({"GET /models": [OSError("down")]})
    j = judge.judge(r, prompt.build([REC], NOW, band="weekday", facts=[]), deadline_s=60)
    assert j.outcome == "offline" and j.decision is None


def test_judge_config_defaults_and_validation(tmp_path):
    cfg = judge.load_config(tmp_path)
    assert cfg["max_silence_h"] == 3 and cfg["rejudge_after_s"] == 300
    assert cfg["deadlines_s"] == {"weekday": 1500, "evening": 3000, "weekend": 4800}
    (tmp_path / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", "bogus": 1}))
    with pytest.raises(judge.ConfigError):
        judge.load_config(tmp_path)
    (tmp_path / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1",
                                                     "deadlines_s": {"weekday": 2000}}))
    with pytest.raises(judge.ConfigError):   # a deadline must end before the next tick
        judge.load_config(tmp_path)


def test_example_config_parses():
    from conftest import REPO
    cfg = judge.parse_config(json.loads((REPO / "config" / "judge.example.json").read_text()))
    assert cfg == {**judge.DEFAULTS}
