"""Mission policy, settings schema, event admission and inert output validation (criteria 02, 04, 06)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from ruby.missions import artifacts, engine, policy
from test_engine_support import NOW, OUTPUTS, Prep, event, make_data, run, settings


# ---------------------------------------------------------------- settings: default off, strict, fail closed

def test_absent_enable_is_disabled_and_creates_nothing(tmp_path):
    data = make_data(tmp_path)
    s = settings()
    del s["enabled"]
    prep = Prep()
    assert policy.load_settings(s).enabled is False
    assert run(data, s, [event()], prepare=prep) == {"status": "disabled"}
    assert prep.calls == [] and list(data.iterdir()) == []


@pytest.mark.parametrize("change,code", [
    ({"surprise": 1}, "settings_unknown_key"),
    ({"schema": "ruby.missions.settings/2"}, "settings_schema"),
    ({"revision": True}, "settings_revision"),
    ({"revision": 0}, "settings_revision"),
    ({"enabled": "yes"}, "settings_enabled"),
    ({"lanes": ["work"]}, "settings_lanes"),
    ({"caps": {"missions_per_day": 4}}, "settings_caps"),
    ({"caps": {"public_reads_per_mission": 7}}, "settings_caps"),
    ({"caps": {"invocation_seconds": 31}}, "settings_caps"),
    ({"caps": {"retries": 3}}, "settings_caps"),
    ({"caps": {"steps_per_mission": 13}}, "settings_caps"),
    ({"capabilities": {"local_brief": {"mode": "always"}}}, "settings_capabilities"),
    ({"capabilities": {"teleport": {"mode": "auto"}}}, "settings_capabilities"),
    ({"capabilities": {"local_brief": {"mode": "auto", "expires": "2026-12-20T00:00:00"}}}, "settings_capabilities"),
    ({"catalogs": {"cat x": {"source": "local"}}}, "settings_catalogs"),
    ({"catalogs": {"cat-1": {"source": "https://example.org"}}}, "settings_catalogs"),
    ({"profile": "../ruby"}, "settings_profile"),
], ids=lambda v: str(v)[:40])
def test_bad_config_refuses_whole_engine_before_any_write(tmp_path, change, code):
    data = make_data(tmp_path)
    prep = Prep()
    assert run(data, settings(**change), [event()], prepare=prep) == {"status": "refused", "reason": code}
    assert prep.calls == [] and list(data.iterdir()) == []


def test_caps_narrow_but_never_exceed_ceilings():
    cfg = policy.load_settings(settings(caps={"missions_per_day": 1, "retries": 0}))
    assert cfg.caps["missions_per_day"] == 1 and cfg.caps["retries"] == 0
    for key, ceiling in policy.CEILINGS.items():
        assert policy.load_settings(settings()).caps[key] <= ceiling
    tight = policy.load_settings(settings(caps={"steps_per_mission": len(policy.DAG) - 1}))
    assert policy.plan_for(tight, policy.parse_event(event()), now=NOW).reason == "step_cap"


# ---------------------------------------------------------------- decision matrix

@pytest.mark.parametrize("cap", sorted(policy.HARD_RESTRICTED))
@pytest.mark.parametrize("mode", policy.MODES)
@pytest.mark.parametrize("lane", policy.LANES)
def test_no_setting_lifts_a_hard_restriction(cap, mode, lane):
    cfg = policy.load_settings(settings(capabilities={cap: {"mode": mode}}, revision=3,
                                        public_disclosure={"acknowledged_revision": 3}))
    d = policy.decide(cfg, cap, lane, now=NOW)
    assert d.mode == "off" and d.reason == policy.HARD_RESTRICTED[cap]
    eff = policy.effective_permissions(settings(capabilities={cap: {"mode": mode}}), now=NOW)
    assert eff["capabilities"][cap]["lanes"][lane]["effective"] == "off"


@pytest.mark.parametrize("mode", policy.MODES)
@pytest.mark.parametrize("enabled_lanes", [[], ["personal"], ["business"], ["personal", "business"]])
@pytest.mark.parametrize("cap_lanes", [["personal"], ["business"], ["personal", "business"]])
def test_executable_capability_matrix(mode, enabled_lanes, cap_lanes):
    cfg = policy.load_settings(settings(lanes=enabled_lanes,
                                        capabilities={"local_brief": {"mode": mode, "lanes": cap_lanes}}))
    for lane in policy.LANES:
        d = policy.decide(cfg, "local_brief", lane, now=NOW)
        want = mode if (lane in enabled_lanes and lane in cap_lanes) else "off"
        assert d.mode == want, (lane, d)
        if lane not in enabled_lanes:
            assert d.reason == "lane_disabled"


def test_capability_expiry_and_disabled_engine():
    exp = (NOW + timedelta(hours=1)).isoformat()
    cfg = policy.load_settings(settings(capabilities={"local_brief": {"mode": "auto", "expires": exp}}))
    assert policy.decide(cfg, "local_brief", "personal", now=NOW).mode == "auto"
    assert policy.decide(cfg, "local_brief", "personal", now=NOW + timedelta(hours=1)).reason == "capability_expired"
    off = policy.load_settings(settings(enabled=False))
    assert policy.decide(off, "local_brief", "personal", now=NOW).reason == "missions_disabled"


def test_public_research_needs_disclosure_for_this_exact_revision():
    caps = {**settings()["capabilities"], "public_research": {"mode": "auto"}}
    cfg = policy.load_settings(settings(capabilities=caps, revision=2))
    assert policy.decide(cfg, "public_research", "personal", now=NOW).reason == "disclosure_not_acknowledged"
    cfg = policy.load_settings(settings(capabilities=caps, revision=2, public_disclosure={"acknowledged_revision": 1}))
    assert policy.decide(cfg, "public_research", "personal", now=NOW).reason == "disclosure_not_acknowledged"
    cfg = policy.load_settings(settings(capabilities=caps, revision=2, public_disclosure={"acknowledged_revision": 2}))
    assert policy.decide(cfg, "public_research", "personal", now=NOW).mode == "auto"
    cfg = policy.load_settings(settings(capabilities=caps, revision=2, public_disclosure={"acknowledged_revision": 2},
                                        catalogs={"cat-local": {"source": "local"}}))
    assert policy.decide(cfg, "public_research", "personal", now=NOW).reason == "no_public_source"


def test_plans_by_recipe_and_catalog():
    cfg = policy.load_settings(settings())
    ev = policy.parse_event(event())
    p = policy.plan_for(cfg, ev, now=NOW)
    assert p.mode == "auto" and set(p.required) == {"brief", "comparison", "intro1", "intro2"}
    assert p.capabilities == ("local_brief", "local_drafts")
    assert policy.plan_for(cfg, policy.parse_event(event(catalog_id="cat-unknown")), now=NOW).reason == \
        "catalog_not_approved"
    assert policy.plan_for(cfg, policy.parse_event(event(catalog_id="cat-pub")), now=NOW).reason == "capability_off"
    no_drafts = policy.load_settings(settings(capabilities={"local_brief": {"mode": "auto"},
                                                            "deadline_check": {"mode": "auto"}}))
    assert policy.plan_for(no_drafts, ev, now=NOW).mode == "off"          # conference needs intros
    dl = policy.plan_for(no_drafts, policy.parse_event(event(kind="deadline")), now=NOW)
    assert dl.mode == "auto" and "intro1" not in dl.outputs                # optional drafts excluded
    ask = policy.load_settings(settings(capabilities={"local_brief": {"mode": "auto"},
                                                      "local_drafts": {"mode": "ask"}}))
    assert policy.plan_for(ask, ev, now=NOW).mode == "ask"


# ---------------------------------------------------------------- event admission schema

@pytest.mark.parametrize("mutate,code", [
    (lambda e: e.update(attendees=["someone@example.org"]), "event_fields"),
    (lambda e: e.pop("goals"), "event_fields"),
    (lambda e: e.update(revision=0), "event_revision"),
    (lambda e: e.update(revision="2"), "event_revision"),
    (lambda e: e.update(lane="work"), "event_lane"),
    (lambda e: e.update(kind="purchase"), "event_kind"),
    (lambda e: e.update(title="x\u202eevil"), "event_title"),
    (lambda e: e.update(title="line\nbreak"), "event_title"),
    (lambda e: e.update(title="t" * 121), "event_title"),
    (lambda e: e.update(deadline="2026-12-16T09:00:00"), "event_deadline"),
    (lambda e: e.update(goals=["a", "a"]), "event_goals"),
    (lambda e: e.update(goals=["g"] * 9), "event_goals"),
    (lambda e: e.update(catalog_id="https://example.org/x"), "event_catalog"),
], ids=lambda v: v if isinstance(v, str) else "")
def test_event_fields_are_allowlisted(mutate, code):
    e = event()
    mutate(e)
    with pytest.raises(policy.EventError) as info:
        policy.parse_event(e)
    assert info.value.code == code


def test_event_list_completeness_and_ambiguity():
    with pytest.raises(policy.EventError):
        policy.parse_events({"id": "x"})
    with pytest.raises(policy.EventError):
        policy.parse_events([event(), {"revision": 1}])          # unidentified element: list not trustworthy
    valid, refused = policy.parse_events([event("a"), event("a", revision=2), event("b"), {**event("c"), "x": 1}])
    assert set(valid) == {"b"} and refused == {"a": "event_duplicate", "c": "event_fields"}


def test_extra_field_event_never_reaches_prepare_or_ledger(tmp_path):
    data = make_data(tmp_path)
    prep = Prep()
    bad = {**event("occ-x"), "notes": "private note canary QQQ-1"}
    out = run(data, settings(), [bad, event("occ-ok")], prepare=prep)
    assert out["refused"] == {"occ-x": "event_fields"}
    assert [c["id"] for c in prep.calls] == ["occ-ok"]
    assert set(prep.calls[0]) == policy.EVENT_KEYS
    raw = b"".join(p.read_bytes() for p in (data / "missions").rglob("*") if p.is_file())
    assert b"QQQ-1" not in raw and b"occ-x" not in raw


# ---------------------------------------------------------------- inert outputs

OK = OUTPUTS["conference"]
ALLOWED = set(policy.OUTPUT_NAMES)
REQ = ("brief", "comparison", "intro1", "intro2")


@pytest.mark.parametrize("patch,code", [
    ({"brief": "<script>alert(1)</script>"}, "active_markup"),
    ({"brief": "<!-- hidden -->"}, "active_markup"),
    ({"brief": "<img src=x onerror=y>"}, "active_markup"),
    ({"brief": "![pixel](https://example.org/p.png)"}, "embedded_image"),
    ({"brief": "[click](javascript:alert(1))"}, "active_link"),
    ({"brief": "see data:text/html;base64,AAAA"}, "active_link"),
    ({"brief": "file:///etc/passwd"}, "active_link"),
    ({"brief": "abc\u202edcba"}, "bidi_control"),
    ({"brief": "nul\x00byte"}, "control_character"),
    ({"brief": "esc\x1b[31m"}, "control_character"),
    ({"brief": "   "}, "empty"),
    ({"brief": "x" * (artifacts.MAX_OUTPUT_BYTES + 1)}, "too_large"),
    ({"brief": 7}, "not_text"),
    ({"../etc/passwd": "x"}, "unknown_name"),
    ({"brief.md": "x"}, "unknown_name"),
    ({"intro2": OK["intro1"]}, "drafts_not_distinct"),
    ({"brief": "\ud800"}, "not_utf8"),
])
def test_hostile_outputs_are_refused(patch, code):
    outputs = {**OK, **patch}
    with pytest.raises(artifacts.OutputError) as info:
        artifacts.validate_outputs(outputs, allowed=ALLOWED, required=REQ)
    assert info.value.code == code


def test_missing_required_and_withheld_optional():
    with pytest.raises(artifacts.OutputError) as info:
        artifacts.validate_outputs({k: v for k, v in OK.items() if k != "comparison"}, allowed=ALLOWED, required=REQ)
    assert info.value.code == "missing_required"
    enc, withheld = artifacts.validate_outputs({"brief": "b", "checklist": "c", "intro1": "i"},
                                               allowed={"brief", "checklist"}, required=("brief", "checklist"))
    assert set(enc) == {"brief", "checklist"} and withheld == 1
    with pytest.raises(artifacts.OutputError):
        artifacts.validate_outputs(["brief"], allowed=ALLOWED, required=())


def test_invalid_output_fails_without_writing_any_file(tmp_path):
    data = make_data(tmp_path)
    prep = Prep(outputs={**OK, "brief": "<iframe src=x>"})
    out = run(data, settings(), [event()], prepare=prep)
    assert len(out["failed"]) == 1
    st = engine.status(data)
    assert st["missions"][0]["status"] == "failed" and st["missions"][0]["reason"] == "invalid_output_active_markup"
    assert list((data / "missions" / "artifacts").iterdir()) == []
    assert run(data, settings(), [event()], now=NOW + timedelta(hours=1), prepare=prep)["admitted"] == []
    assert len(prep.calls) == 1                                   # deterministic failure: no retry


def test_effective_permissions_shape():
    eff = policy.effective_permissions(settings(), now=NOW)
    assert eff["ok"] and eff["enabled"] and eff["ceilings"] == policy.CEILINGS
    assert eff["capabilities"]["local_brief"]["lanes"]["personal"] == {"effective": "auto", "reason": "allowed"}
    assert eff["capabilities"]["purchase"]["lanes"]["business"]["reason"] == "never_delegated"
    assert policy.effective_permissions({"schema": "nope"}, now=NOW) == {"ok": False, "reason": "settings_missing_key",
                                                                          "capabilities": {}}
