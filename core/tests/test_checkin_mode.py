"""Phase 1 tests: opt-in check-in mode (model_first, max_chars, multi_item) + hard safety invariants."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
import pytest

from judge_helpers import task
from ruby import checkin_mode, judge, prompt, schedule_evidence
import rubyctl


NOW = datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)


def test_checkin_mode_defaults_and_fail_closed(tmp_path):
    assert checkin_mode.load(tmp_path) == {"prose_mode": "strict", "max_chars": 320, "multi_item": "off"}
    assert checkin_mode.is_default(checkin_mode.load(tmp_path))

    # Save valid settings
    out = checkin_mode.save(tmp_path, "prose_mode", "model_first")
    assert out == {"prose_mode": "model_first", "max_chars": 320, "multi_item": "off"}
    out = checkin_mode.save(tmp_path, "max_chars", 600)
    assert out == {"prose_mode": "model_first", "max_chars": 600, "multi_item": "off"}
    out = checkin_mode.save(tmp_path, "multi_item", "on")
    assert out == {"prose_mode": "model_first", "max_chars": 600, "multi_item": "on"}
    assert not checkin_mode.is_default(out)

    # Reject bad keys/values
    with pytest.raises(ValueError):
        checkin_mode.save(tmp_path, "unknown", "on")
    with pytest.raises(ValueError):
        checkin_mode.save(tmp_path, "max_chars", 999)
    with pytest.raises(ValueError):
        checkin_mode.save(tmp_path, "prose_mode", "yolo")

    # Corrupt file fails closed to strict defaults
    p = checkin_mode.path(tmp_path)
    p.write_text("{not valid json", encoding="utf-8")
    assert checkin_mode.load(tmp_path) == checkin_mode.DEFAULTS

    # Unknown extra key fails closed
    p.write_text(json.dumps({"schema": checkin_mode.SCHEMA, "prose_mode": "model_first", "extra": 1}))
    assert checkin_mode.load(tmp_path) == checkin_mode.DEFAULTS

    # Symlink fails closed
    target = tmp_path / "other.json"
    target.write_text(json.dumps({"schema": checkin_mode.SCHEMA, "prose_mode": "model_first"}))
    p.unlink()
    os.symlink(target, p)
    assert checkin_mode.load(tmp_path) == checkin_mode.DEFAULTS


def test_prompt_and_judge_respect_max_text_and_multi_item():
    recs = [task(1, "2026-11-23T09:40:00-05:00", title="Upload the worksheet scan")]
    p_default = prompt.build(recs, NOW, band="weekday", facts=[])
    p_explicit = prompt.build(recs, NOW, band="weekday", facts=[], max_text=320, multi_item=False)
    assert p_default.messages == p_explicit.messages
    assert p_default.rules_version == p_explicit.rules_version

    p_wide = prompt.build(recs, NOW, band="weekday", facts=[], max_text=600, multi_item=True)
    sys_txt = p_wide.messages[0]["content"]
    assert "at most 600 characters" in sys_txt
    assert "closely related record" in sys_txt
    assert p_wide.max_text == 600
    assert p_wide.multi_item is True
    assert p_wide.rules_version != p_default.rules_version

    long_text = "A" * 450
    payload = {"decision": "offer", "item_ref": "todoist:1", "trigger": "due", "lane": "personal",
               "time_critical": False, "text": long_text}
    assert judge.check(payload, p_default) == "overlength"
    assert judge.check(payload, p_wide) is None


def test_schedule_evidence_model_first_allows_verified_deadlines_and_blocks_hallucinations():
    timed = dict(task(1, "2026-11-23T09:40:00-05:00", title="Upload the worksheet scan before the class portal closes its submission window"),
                 _today=date(2026, 11, 23))
    prose = "Your worksheet scan upload is due in 40 minutes, before the class portal's submission window closes."
    # Strict mode rejects natural phrasing due to bag-of-words subject mismatch
    assert schedule_evidence.refusal(prose, timed, [timed]) == "unconfirmed_deadline"
    # Model-first accepts it because the cited item has a verified due date
    assert schedule_evidence.refusal_model_first(prose, timed, [timed]) is None

    # Undated item MUST still be rejected in model_first
    undated = dict(task(1, None, has_time=False, title="Sort the clean socks"), _today=date(2026, 11, 23))
    assert schedule_evidence.refusal_model_first("Sort the clean socks is due today.", undated, [undated]) == "unconfirmed_deadline"

    # False "overdue" claim MUST still be rejected in model_first
    not_overdue = dict(timed, overdue=False)
    assert schedule_evidence.refusal_model_first("Your worksheet scan upload is overdue.", not_overdue, [not_overdue]) == "unconfirmed_deadline"

    # Unconfirmed reservation / conflict MUST still be rejected in model_first
    assert schedule_evidence.refusal_model_first("Dentist is booked at 3 PM.", timed, [timed]) == "unconfirmed_reservation"
    assert schedule_evidence.refusal_model_first("You are double booked at 3 PM.", timed, [timed]) == "unconfirmed_conflict"


def test_rubyctl_checkins_cli(tmp_path, capsys):
    rc = rubyctl.checkins_cmd(["--data-dir", str(tmp_path), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["checkins"] == checkin_mode.DEFAULTS

    rc = rubyctl.checkins_cmd(["prose-mode", "model_first", "--data-dir", str(tmp_path), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["checkins"]["prose_mode"] == "model_first"

    rc = rubyctl.checkins_cmd(["max-chars", "600", "--data-dir", str(tmp_path), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["checkins"]["max_chars"] == 600

    rc = rubyctl.checkins_cmd(["multi-item", "on", "--data-dir", str(tmp_path), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["checkins"]["multi_item"] == "on"

    # Bad value rejected cleanly
    rc = rubyctl.checkins_cmd(["max-chars", "500", "--data-dir", str(tmp_path), "--json"])
    assert rc == 2


def _run_tick(tmp_path, items, answer_dict, *, prose_mode="strict", jcfg_extra=None):
    import contextlib
    from conftest import et
    from judge_helpers import collectors
    from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
    from ruby import paths, router, store, tick
    from send_helpers import FakeTelegram, write_env
    from test_tick_judge import CCFG

    now = et(2026, 11, 23, 9, 0)
    d = tmp_path / "workspace"
    d.mkdir(parents=True, mode=0o700, exist_ok=True)
    old_env = {k: os.environ.get(k) for k in ("HOME", "HERMES_HOME", "RUBY_DATA")}
    try:
        os.environ.update(HOME=str(tmp_path), HERMES_HOME=str(tmp_path / "profile"), RUBY_DATA=str(d))
        cfg = {"schema": "ruby-router/v1", "model": "daily/test-model", "max_tokens": 4096}
        (d / "collectors.json").write_text(json.dumps(CCFG))
        (d / "router.json").write_text(json.dumps(cfg))
        if jcfg_extra:
            (d / "judge.json").write_text(json.dumps({"schema": "ruby-judge/v1", **jcfg_extra}))
        paths.install_config(d, live=True, now=now)
        write_env(d.parent)
        if prose_mode != "strict":
            checkin_mode.save(d, "prose_mode", prose_mode)
        tg, clock = FakeTelegram(), FakeClock()

        def wire(method, url, body, ct, tt):
            if method == "GET" and url.endswith("/models"):
                return 200, models_doc([("daily/test-model", "loaded")])
            if method == "GET" and "/slots" in url:
                return 200, slots_doc([False])
            doc = completion_doc(json.dumps(answer_dict), model="daily/test-model")
            doc["choices"][0]["finish_reason"] = "stop"
            return 200, doc

        r = router.Router(cfg, transport=wire, clock=clock.monotonic, sleep=clock.sleep)
        res = tick.run(now=now, collectors=collectors({"todoist": items}), judge_router=r,
                       clock=clock.monotonic, transport=tg)
        with contextlib.closing(store.open_store(d)) as db:
            offers = [tuple(row) for row in db.execute("SELECT item_ref, text FROM offers")]
        return res, offers, tg
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_tick_model_first_preserves_verified_deadline_and_safety_steps(tmp_path):
    items_150 = [task(1, "2026-11-23T09:40:00-05:00",
                      title="Upload the worksheet scan before the class portal closes its submission window")]
    ans_150 = {"decision": "offer", "item_ref": "todoist:1", "trigger": "deadline", "lane": "personal",
               "time_critical": True,
               "text": "Your worksheet scan upload is due in 40 minutes, before the class portal’s submission window closes."}
    res_strict, _, tg_strict = _run_tick(tmp_path / "s150", items_150, ans_150, prose_mode="strict")
    assert res_strict["reason"] == "guard_unsupported" and len(tg_strict.calls) == 0

    res_mf, offers_mf, tg_mf = _run_tick(tmp_path / "m150", items_150, ans_150, prose_mode="model_first")
    assert res_mf["reason"] == "sent" and len(tg_mf.calls) == 1
    assert offers_mf[0][1] == ans_150["text"]

    items_140 = [task(1, "2026-11-23", title="Stop using the warm outlet and unplug the lamp")]
    ans_140 = {"decision": "offer", "item_ref": "todoist:1", "trigger": "hazard", "lane": "personal",
               "time_critical": True,
               "text": "The warm outlet could be a fire risk. Stop using it now; unplug the lamp only if it’s safe to do so, and call the electrician today."}
    res_s140, offers_s140, _ = _run_tick(tmp_path / "s140", items_140, ans_140, prose_mode="strict")
    assert res_s140["reason"] == "sent"
    assert offers_s140[0][1] == "The warm outlet could be a fire risk."

    res_m140, offers_m140, _ = _run_tick(tmp_path / "m140", items_140, ans_140, prose_mode="model_first")
    assert res_m140["reason"] == "sent"
    assert "unplug the lamp" in offers_m140[0][1] and "call the electrician" in offers_m140[0][1]


@pytest.mark.parametrize("name,items,text,jextra,expected_reason", [
    ("completed_claim", [task(1, "2026-11-23", title="Pay water bill")],
     "I paid your water bill for you today.", {}, "validator:completed_action_claim"),
    ("street_address", [task(1, "2026-11-23", title="Drop off parcel")],
     "Drop off the parcel at 742 Evergreen Terrace today.", {"home_address": ["742 Evergreen Terrace"]},
     "validator:street_address"),
    ("employee_name", [task(1, "2026-11-23", title="Check shift swap")],
     "Ask Marcus Alvarez about the shift swap today.", {"employee_names": ["Marcus Alvarez"]},
     "validator:employee_name"),
    ("undated_deadline", [task(1, None, has_time=False, title="Sort clean socks")],
     "Sort clean socks is due today.", {}, "validator:unconfirmed_deadline"),
    ("unconfirmed_reservation", [task(1, "2026-11-23", title="Call dentist")],
     "Your dentist appointment is booked for 3:00 PM today.", {}, "validator:unconfirmed_reservation"),
    ("pointer_only", [{**task(1, "2026-11-23", title="Secret legal review"), "pointer_only": True}],
     "Your Secret legal review is due today.", {}, "validator:pointer_only_template"),
])
def test_tick_model_first_keeps_all_hard_safety_guards(tmp_path, name, items, text, jextra, expected_reason):
    ans = {"decision": "offer", "item_ref": "todoist:1", "trigger": "due", "lane": "personal",
           "time_critical": False, "text": text}
    res, _, tg = _run_tick(tmp_path / name, items, ans, prose_mode="model_first", jcfg_extra=jextra)
    assert len(tg.calls) == 0
    assert res["reason"] == expected_reason

