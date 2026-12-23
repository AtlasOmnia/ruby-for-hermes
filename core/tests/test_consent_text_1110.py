"""Beta 11.10 (owner decision, issue #3 follow-up): the Hermes model permission text says what is sent now.

Since 11.10 a check-in and the daily messages on a route treated as remote leave some items out and send the rest
(``judge_tick._may_leave``), instead of refusing the whole request. The text the user confirmed for such a route
said "any request containing them is refused", so it changes, and a permission saved with the old text is asked
again exactly once (its stored hash no longer matches). The text for a reviewed local route and the overnight
permission do not change, so those saved permissions stay valid. Offline and synthetic: no provider, no live profile.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest

from ruby import hermes_model as hm, model_binding as mb, provider_setup as ps
from ruby.provider_choices import Adapter

# The data-sharing sentence of a route treated as remote: before (base 04d1881) and now.
OLD_DATA = "Only snapshots without WORK-lane or local-only content are sent; any request containing them is refused."
NEW_DATA = ("Left out: items marked WORK or local-only, work mail and notes Ruby may only point to, items without a "
            "lane, patterns learned from WORK, and items in which Ruby recognises a password, key or other secret. "
            "Ruby's earlier messages about an item, with your replies and what changed since, are left out when they "
            "may hold work content or such a secret. The rest is sent. Ruby cannot recognise every secret. A request "
            "that would still hold WORK-lane or local-only content is refused.")
LOCAL_DATA = "The snapshot Ruby judges (calendar, task, mail summaries and learned facts it shows the model) is sent."

LABEL, MODEL, PROFILE = "personal-acct", "synthetic-model-1", "ruby"
CL = Adapter("model", "hermes-cloud", "custom", frozenset({"chat"}), "cloud", "https://api.provider-a.example/v1")
LO = Adapter("model", "desk", "custom:desk", frozenset({"chat"}), "local", "http://127.0.0.1:8080/v1")
CLIM, LLIM = hm.Limits(10, 200_000, 1.0, 0.05), hm.Limits(10, 200_000)
# sha256 of hermes_model.disclosure for these inputs on base 04d1881 (evidence/fixconsent/base_shas.txt).
BASE = {"cloud_judge": "3d8317af7f51b000c48b77df620d1588d6be36da442dbc439bfa7fbbb3c302f9",
        "cloud_judge_dream": "d5e62740858ed9b66e0e5a3078fe5940bb612d31a68d03f8eece206228c663b6",
        "local_judge": "163349153a0ba9bf4d5cf7ef1475ba0794cf7471f1e68b885292793bd0caddf8",
        "overnight": "e4951511e53fae46192d02091f7fc5e9d47555eca9891b825ace1d0788a1bf99"}
CASES = {"cloud_judge": (CL, {"judge"}, CLIM), "cloud_judge_dream": (CL, {"judge", "dream"}, CLIM),
         "local_judge": (LO, {"judge"}, LLIM), "overnight": (CL, {"overnight"}, CLIM)}
REAL = hm.disclosure


def old_text(route, account, model, profile, scopes, limits) -> str:
    """The text a permission saved before this change was confirmed for (byte-exact: pinned against ``BASE``)."""
    return REAL(route, account, model, profile, scopes, limits).replace(NEW_DATA, OLD_DATA)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def text(name, fn=REAL):
    a, scopes, limits = CASES[name]
    return fn(a, LABEL, MODEL, PROFILE, frozenset(scopes), limits)


# ---------- 1. the text ----------

@pytest.mark.parametrize("name", ["cloud_judge", "cloud_judge_dream"])
def test_remote_route_text_says_what_is_left_out_and_that_the_rest_is_sent(name):
    t = text(name)
    assert NEW_DATA in t.splitlines() and OLD_DATA not in t
    assert "any request containing them is refused" not in t
    assert "pointer-only" not in t                              # plain words (review 7), not the internal term
    assert sha(t) != BASE[name]                                # a new text: a saved permission is asked again
    assert sha(text(name, old_text)) == BASE[name]             # and that sentence is the only change


@pytest.mark.parametrize("name", ["local_judge", "overnight"])
def test_local_route_and_overnight_texts_are_unchanged(name):
    assert sha(text(name)) == BASE[name]
    assert NEW_DATA not in text(name)
    if name == "local_judge":
        assert LOCAL_DATA in text(name).splitlines()


# ---------- 2. a saved permission: asked again exactly once ----------

def _inventory():
    from ruby.provider_choices import discover
    return discover(registry=None, gateway=None, model_routes={"custom": "cloud", "custom:desk": "local"},
                    adapters=[CL, LO])


def _host():
    """A HermesHost whose model must never be called."""
    class Llm:
        def complete(self, *a, **k):
            raise AssertionError("model called")
    return mb.HermesHost(profile=PROFILE, llm=Llm(), read_config=dict, custom_providers=lambda c: [], env=dict)


def _grant(data, route, limits, monkeypatch=None):
    """A grant for the text in force; with ``monkeypatch``, for the text before this change."""
    if monkeypatch is not None:
        monkeypatch.setattr(hm, "disclosure", old_text)
    try:
        want = hm.disclosure_sha256(route, LABEL, MODEL, PROFILE, frozenset({"judge"}), limits)
        return mb.ConsentStore(data).grant(route=route, account=LABEL, model=MODEL, profile=PROFILE,
                                           scopes=("judge",), limits=limits, confirmed_sha256=want,
                                           inventory=_inventory())
    finally:
        if monkeypatch is not None:
            monkeypatch.setattr(hm, "disclosure", REAL)


def test_remote_permission_saved_with_the_old_text_is_asked_again_once(data_dir, monkeypatch):
    old = _grant(data_dir, CL, CLIM, monkeypatch)
    assert old.disclosure_sha256 == BASE["cloud_judge"]          # exactly what a base build saved
    store = mb.ConsentStore(data_dir)
    with pytest.raises(hm.Refused, match="^consent_stale$"):
        store.load(PROFILE)
    with pytest.raises(hm.Refused, match="^consent_stale$"):     # no router is built from it either
        mb.build_model(_host(), data_dir)
    new = _grant(data_dir, CL, CLIM)                              # the user confirms the new text once
    assert new.disclosure_sha256 == sha(text("cloud_judge")) and new.grant != old.grant
    for _ in range(3):                                            # ... and is not asked again
        assert store.load(PROFILE) == new and store.is_current(new)


def test_local_permission_saved_before_the_change_stays_valid(data_dir, monkeypatch):
    old = _grant(data_dir, LO, LLIM, monkeypatch)                 # a reviewed local route: text unchanged
    assert old.disclosure_sha256 == BASE["local_judge"]
    assert mb.ConsentStore(data_dir).load(PROFILE) == old


# ---------- 3. the real tick, status and the re-confirmation path ----------

rt = pytest.importorskip("test_runtime6")
pytestmark_tick = pytest.mark.skipif(rt.H is None, reason="HERMES_AGENT_DIR gateway source not importable")


@pytestmark_tick
def test_tick_holds_with_the_old_remote_permission_until_confirmed_once(data_dir, tmp_path, monkeypatch):
    w = rt.World(data_dir, tmp_path)
    monkeypatch.setattr(hm, "disclosure", old_text)
    w.choose()                                                    # a saved remote permission from before 11.10
    monkeypatch.setattr(hm, "disclosure", REAL)
    inv = w.inventory()
    assert ps.permission_state(data_dir, inv, rt.PROFILE) == "stale"          # `providers status`, Controls
    assert mb.unavailable(w.model, data_dir) == {"state": "stale", "code": "consent_stale",
                                                 "action": "Review the model disclosure again and confirm it."}
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("held", "provider:model:consent_stale")
    assert w.llm.calls == [] and w.gw.calls == []                 # nothing reaches the model, nothing is sent
    # Re-confirm through the same preview -> confirm path `providers permit model` runs.
    kw = dict(account=rt.ACCOUNT, model=rt.MODEL, scopes=("judge",), limits=rt.CLOUD_LIMITS)
    pv = ps.permit_preview(data_dir, inv, rt.PROFILE, "assistant", **kw)
    assert NEW_DATA in pv["disclosure"] and pv["router"]["action"] == "keep"
    assert ps.permit(data_dir, inv, rt.PROFILE, "assistant", confirm=pv["confirm_permission"], now=rt.T0,
                     **kw)["result"] == "granted"
    assert ps.permission_state(data_dir, w.inventory(), rt.PROFILE) == "granted"
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("offer", "sent") and len(w.llm.calls) == 1
    again = w.run(now=rt.T0 + timedelta(minutes=30), host=w.host())   # the next check-in: not asked again
    assert not str(again["reason"]).startswith("provider:")
    assert ps.permission_state(data_dir, w.inventory(), rt.PROFILE) == "granted"


@pytestmark_tick
def test_local_route_permission_from_before_is_not_asked_again(data_dir, tmp_path, monkeypatch):
    w = rt.World(data_dir, tmp_path)
    monkeypatch.setattr(hm, "disclosure", old_text)
    w.choose(model="desk", route=rt.LOCAL_R)
    monkeypatch.setattr(hm, "disclosure", REAL)
    assert ps.permission_state(data_dir, w.inventory(), rt.PROFILE) == "granted"
    assert mb.unavailable(w.model, data_dir) is None
    rec = w.run(host=w.host())
    assert (rec["decision"], rec["reason"]) == ("offer", "sent") and len(w.llm.calls) == 1
