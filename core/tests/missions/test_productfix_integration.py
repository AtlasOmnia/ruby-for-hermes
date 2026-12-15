"""Productfix lane (W4): the product fixes through the real worker, engine and research in disposable workspaces.

Interference: two conference missions in one workspace (one with a keyword-stuffed agenda, each with its own private
goal canary) must not leak goals into any draft or into each other's packets, and the stuffed agenda must not move
the other mission's choice. A sparse two-goal mission must now complete with an honest partial packet. Synthetic
local catalogs only; no network, no real profile.
"""
from __future__ import annotations

import sys
from datetime import timedelta

import pytest

import test_runtime_support as S
from ruby.missions import configuration as C, engine, worker

from test_productfix_output import STUFFED, catalog_with

STUFFED_CID = "cat-hsf-stuffed"
OTHER_CANARY = "zz8goalcanary"
OTHER_GOALS = ["privacy engineering", f"local-first sync {OTHER_CANARY}"]


@pytest.fixture(autouse=True)
def no_bridge(monkeypatch):
    monkeypatch.delitem(sys.modules, C.BRIDGE_MODULE, raising=False)


def packets(data) -> dict[str, dict[str, str]]:
    doc = C.load(data)
    out = {}
    for m in engine.status(data)["missions"]:
        info = engine.inspect(data, m["mission_id"])
        out[info["occurrence_id"]] = {
            a["name"]: engine.read_artifact(data, C.engine_settings(doc), a["artifact_id"], now=S.NOW)["text"]
            for a in info["artifacts"] if a["state"] == "listed"}
    return out


def test_two_conference_missions_share_no_goal_text_and_stuffing_moves_nothing(tmp_path):
    stuffed = catalog_with(h4=STUFFED)
    stuffed["catalog_id"] = STUFFED_CID
    data = S.make_ws(tmp_path)
    S.enroll(data, catalogs=[S.local_catalog(), stuffed],
             records=[S.record("one", series="hsfa"),
                      S.record("two", series="hsfb", catalog_id=STUFFED_CID, title="Zz8 second trip",
                               goals=OTHER_GOALS)])
    run = worker.run(data, now=S.NOW)
    assert len(run["completed"]) == 2, run
    got = packets(data)
    assert set(got) == {"hsfa:one", "hsfb:two"}
    a, b = got["hsfa:one"], got["hsfb:two"]
    for texts in (a, b):
        assert set(texts) == {"brief", "comparison", "intro1", "intro2"}
        for name in ("intro1", "intro2"):
            for canary in (S.GOAL_CANARY, OTHER_CANARY, S.TITLE_CANARY, "Zz8 second trip", "Ravi Lund"):
                assert canary not in texts[name], (name, canary)
            assert "Your goals are not quoted in this draft" in texts[name]
    assert OTHER_CANARY not in "\n".join(a.values()) and "Zz8" not in "\n".join(a.values())
    assert S.GOAL_CANARY not in "\n".join(b.values()) and S.TITLE_CANARY not in "\n".join(b.values())
    assert "Hi Mira," in a["intro1"]
    # the stuffed keynote mentions every goal in its abstract, yet b's choice rests on a title match
    assert "**Attend Privacy engineering for offline assistants**" in b["comparison"]
    assert "Keynote" not in b["brief"].split("## Recommendation")[1].split("## Uncertainties")[0]
    nxt = worker.run(data, now=S.NOW + timedelta(minutes=10))
    assert nxt.get("completed", []) == []                       # idempotent: nothing re-prepared


def test_a_sparse_conference_completes_with_an_honest_partial_packet(tmp_path):
    data = S.make_ws(tmp_path)
    S.enroll(data, records=[S.record("one", series="hsfs", goals=["local-first sync", "privacy engineering"])])
    run = worker.run(data, now=S.NOW)
    assert len(run["completed"]) == 1, run
    texts = packets(data)["hsfs:one"]
    assert set(texts) == {"brief", "comparison", "intro1", "intro2"}
    assert "- Only 2 sessions match your goals by title or topic; Ruby looks for 3." in texts["brief"]
    assert "Hiring and growing Rust teams" not in texts["brief"].split("## Missing evidence")[0]
