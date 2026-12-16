"""Controls v4 sameness (review P0.2 / P0.3): v1-v3 settings resolved by the new one-resolver code give exactly the
answers of the v3 code (``e4c247b``), over a week-long 30-minute grid plus both 2026 DST days; ``status`` /
``preview`` / ``describe`` bytes are identical. The golden file was produced by running ``tests/sameness_grid.py``
against the untouched ``e4c247b`` tree (see its docstring); this test recomputes it with the code under test."""
import json
from datetime import timedelta
from pathlib import Path

import pytest

import sameness_grid as g

GOLD = json.loads((Path(__file__).parent / "fixtures" / "controls_v4_sameness.json").read_text())
# The v3 ``describe`` carries ``contract_sha256``. The golden file (``e4c247b``) holds the hash of the pre-release
# ``controls-contract-v3.md``; the public-release text edit of that file (wording only) re-pinned it. This is the only
# byte allowed to differ, and both values are literal here, so any other change to the v3 description, or another
# edit to the v3 contract file, still fails this test.
E4C247B_CONTRACT_V3_SHA256 = "77b65d462cdac042e7f4b87884f2470a7e99f2d889788ebb9dc5afee2ead8947"
RELEASE_CONTRACT_V3_SHA256 = "bbe1fee2969a13b42362d3c92c0ab29c073a9d9393df99e2978a895a472ec1fc"


@pytest.fixture(scope="module")
def now_result(tmp_path_factory, monkeypatch_module=None):
    return g.compute()


def test_grid_covers_a_week_and_both_dst_days():
    ts = GOLD["times"]
    assert len(ts) >= 7 * 48 + 46 + 48
    assert any(t.startswith("2026-03-08") for t in ts) and any(t.startswith("2026-11-01") for t in ts)
    assert len(GOLD["scenarios"]) == len(g.scenarios()) >= 14


def test_describe_bytes_identical(now_result):
    from ruby import controls
    v3 = "ruby-controls/v3"
    assert set(now_result["describe"]) == set(GOLD["describe"])
    for contract, digest in GOLD["describe"].items():
        if contract != v3:
            assert now_result["describe"][contract] == digest, contract
    d3 = controls.describe(v3)
    assert g._sha(d3) == now_result["describe"][v3]
    assert d3["contract_sha256"] == RELEASE_CONTRACT_V3_SHA256 == controls.CONTRACT_V3_SHA256
    assert g._sha({**d3, "contract_sha256": E4C247B_CONTRACT_V3_SHA256}) == GOLD["describe"][v3]


@pytest.mark.parametrize("name", sorted(g.scenarios()))
def test_effective_identical_over_grid(now_result, name, tmp_path):
    if name == "invalid_file":
        # A corrupt file has no knowable clock; enforce the new invariant at every instant.
        from ruby import controls
        data = g._setup(tmp_path, *g.scenarios()[name])
        for at in g.grid():
            eff = controls.effective(data, at)
            assert eff.fail_closed and not controls.floor_open(eff, at) and not controls.tick_gate(data, at)
        return
    old, new = GOLD["scenarios"][name]["rows"], now_result["scenarios"][name]["rows"]
    bad = [GOLD["times"][i] for i, (a, b) in enumerate(zip(old, new)) if a != b]
    assert len(old) == len(new) and bad == [], f"{name}: first differing times {bad[:5]}"


@pytest.mark.parametrize("name", sorted(g.scenarios()))
def test_status_and_preview_bytes_identical(now_result, name, tmp_path):
    if name == "invalid_file":
        from ruby import controls
        data = g._setup(tmp_path, *g.scenarios()[name])
        for at in g.sparse(g.grid()):
            status = controls.status(data, at)
            assert status["settings_state"] == "invalid" and status["next_check"] is None
        assert now_result["scenarios"][name]["preview"] == GOLD["scenarios"][name]["preview"] == {}
        return
    assert now_result["scenarios"][name]["status"] == GOLD["scenarios"][name]["status"]
    assert now_result["scenarios"][name]["preview"] == GOLD["scenarios"][name]["preview"]


@pytest.mark.parametrize("name", ["v1_close", "v3_owner", "absent", "v3_hold_mid_window"])
def test_legacy_tick_gate_equals_the_old_cron_grid(tmp_path, name):
    """With the v4 full-day grid, a v1-v3 profile does work exactly at the fires of the old ``*/30 8-22`` cron."""
    from ruby import controls
    doc, extra = g.scenarios()[name]
    data = g._setup(tmp_path, doc, extra)
    for t in (t for t in g.grid()):
        loc = t.astimezone(g.ET)
        old_cron_fires = 8 <= loc.hour <= 22
        assert controls.tick_gate(data, t) is old_cron_fires, t


def test_legacy_send_floor_matches_old_grid(tmp_path):
    from ruby import controls
    data = g._setup(tmp_path, g.scenarios()["v3_owner"][0], None)
    for t in g.grid():
        eff = controls.effective(data, t)
        assert controls.floor_open(eff, t) is (8 <= t.astimezone(g.ET).hour <= 22), t


def test_resolver_and_v3_states_agree(tmp_path):
    """One resolver: for every v1-v3 scenario the resolver's Max equals the v3 boost / schedule states."""
    from ruby import controls
    for name, (doc, extra) in g.scenarios().items():
        root = tmp_path / name
        data = g._setup(root, doc, extra)
        for t in g.grid()[::3]:
            e = controls.effective(data, t)
            assert e.max_on is (e.boost_state == "active" or e.schedule_state == "active"), (name, t)


def test_upgrade_never_rewrites_files(tmp_path):
    from ruby import controls
    for name, (doc, extra) in g.scenarios().items():
        root = tmp_path / name
        data = g._setup(root, doc, extra)
        f = data / "controls" / "settings.json"
        before = f.read_bytes() if f.exists() else None
        for t in g.grid()[::24]:
            controls.effective(data, t)
            controls.status(data, t)
        assert (f.read_bytes() if f.exists() else None) == before
