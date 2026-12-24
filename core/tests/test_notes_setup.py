"""Issue #40: the Notes block's core (status, preview before connecting, save through the shared writer).

Synthetic private workspaces and invented folders only. Nothing is read over the network; nothing asks for a password.
"""
from __future__ import annotations

import inspect
import json

import pytest

from ruby import notes_setup as ns
from test_notes_keep import keep_note


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "workspace"
    d.mkdir(mode=0o700)
    return d


def seed(data, doc):
    p = data / "collectors.json"
    p.write_text(json.dumps(doc))
    p.chmod(0o600)
    return p


def test_status_lists_every_app_and_why_onenote_cannot_connect(data):
    st = ns.status(data)
    assert st["contract"] == "ruby-notes-setup/v1" and len(st["revision"]) == 64
    assert [a["kind"] for a in st["apps"]] == ["obsidian", "apple", "notion", "evernote", "keep", "keepworkspace"]
    assert not any(a["enabled"] for a in st["apps"])
    assert st["not_possible"][0]["kind"] == "onenote" and "Microsoft" in st["not_possible"][0]["why"]
    assert not (data / "collectors.json").exists()      # reading status writes nothing


def test_nothing_asks_for_a_password():
    for fn in (ns.save, ns.preview):
        assert not {"password", "token", "secret", "api_key"} & set(inspect.signature(fn).parameters)
    assert "password" not in json.dumps(ns.HOW).lower()


def test_preview_lists_vault_folders_and_how_each_is_treated(data, tmp_path):
    vault = tmp_path / "vault"
    for d in ("Family", "Family/Trips", "Office", "Office/Clients/Deep", ".obsidian", "Misc"):
        (vault / d).mkdir(parents=True)
    pv = ns.preview(data, "obsidian", folders={"Family": "personal", "Office": "work", "Misc": "ignore"},
                    unmapped_lane="business", location=str(vault))
    rows = {r["folder"]: r["treated"] for r in pv["rows"]}
    assert rows == {"(top of the folder)": "business", "Family": "personal", "Family/Trips": "personal",
                    "Misc": "not read", "Office": "work", "Office/Clients": "work"}
    assert pv["other"] == "business" and pv["listed"] is True
    with pytest.raises(ValueError, match="does not exist"):
        ns.preview(data, "obsidian", folders={}, unmapped_lane="work", location=str(tmp_path / "nope"))
    assert not (data / "collectors.json").exists()


def test_preview_lists_keep_labels_from_the_export(data, tmp_path):
    keep = tmp_path / "Takeout" / "Keep"
    keep.mkdir(parents=True)
    keep_note(keep, "A", labels=["Family"], created=1)
    keep_note(keep, "B", labels=["Office", "Family"], created=2)
    keep_note(keep, "C", created=3)
    pv = ns.preview(data, "keep", folders={"Family": "personal"}, unmapped_lane="work",
                    location=str(tmp_path / "Takeout"))
    assert pv["rows"] == [{"folder": "Family", "treated": "personal"}, {"folder": "Office", "treated": "work"}]
    assert pv["no_folder"] == "work"
    with pytest.raises(ValueError, match="No Google Keep notes"):
        ns.preview(data, "keep", folders={}, unmapped_lane="work", location=str(tmp_path))


def test_preview_for_remote_apps_shows_the_rules_without_reading(data):
    pv = ns.preview(data, "notion", folders={"Home": "personal", "Archive": "ignore"}, unmapped_lane="ignore",
                    location="notion")
    assert pv["listed"] is False and pv["no_folder"] == "not read" and pv["other"] == "not read"
    assert pv["rows"] == [{"folder": "Archive", "treated": "not read"}, {"folder": "Home", "treated": "personal"}]
    with pytest.raises(ValueError, match="OneNote"):
        ns.preview(data, "onenote", folders={}, unmapped_lane="work")


def test_save_changes_only_that_app_and_keeps_hand_written_settings(data, tmp_path):
    seed(data, {"_comment": "hand written", "weather": {"lat": 1, "lon": 2},
                "notes": {"apple": {"folders": {"Family": "personal"}, "since_h": 48}}})
    rev = ns.status(data)["revision"]
    st = ns.save(data, "keep", enabled=True, folders={"Family": "personal"}, unmapped_lane="work",
                 location=str(tmp_path), revision=rev)
    doc = json.loads((data / "collectors.json").read_text())
    assert doc["_comment"] == "hand written" and doc["weather"] == {"lat": 1, "lon": 2}
    assert doc["notes"]["apple"] == {"folders": {"Family": "personal"}, "since_h": 48}
    assert doc["notes"]["keep"] == {"enabled": True, "folders": {"Family": "personal"}, "unmapped_lane": "work",
                                    "export_dir": str(tmp_path)}
    assert [a["kind"] for a in st["apps"] if a["enabled"]] == ["apple", "keep"]
    with pytest.raises(ValueError, match="changed"):     # a stale page never overwrites
        ns.save(data, "keep", enabled=False, folders={}, unmapped_lane="work", location=str(tmp_path), revision=rev)
    with pytest.raises(ValueError, match="server"):
        ns.save(data, "notion", enabled=True, folders={}, unmapped_lane="work", location="not a name!",
                revision=st["revision"])
    with pytest.raises(ValueError):
        ns.save(data, "obsidian", enabled=True, folders={"A": "secret"}, unmapped_lane="work", location="/x",
                revision=st["revision"])
    assert json.loads((data / "collectors.json").read_text()) == doc


# ---------------------------------------------------------------- notes switched off for every app (revA1 F1)

def _apps(st):
    return {a["kind"]: a for a in st["apps"]}


def _sources(doc):
    from ruby.collectors import config
    cfg = config.parse(doc)
    return sorted(s for s in cfg if config.is_notes_source(s) and config.enabled(cfg, s))


ALL_OFF = {"notes": {"enabled": False, "apple": {"folders": {"Family": "personal"}},
                     "obsidian": {"enabled": False, "vault": "/invented/vault"},
                     "notion": {"server": "notion", "unmapped_lane": "ignore"},
                     "museum": {"contract": "ruby-notes/v1", "folders": {}}}}


def test_status_names_the_all_notes_switch(data):
    seed(data, ALL_OFF)
    st = ns.status(data)
    assert st["all_off"] is True and "every notes app" in st["all_off_why"]
    apps = _apps(st)
    assert apps["apple"]["enabled"] is False and apps["apple"]["held"] is True     # saved on, held by the switch
    assert apps["obsidian"]["held"] is False and apps["keep"]["held"] is False
    seed(data, {"notes": {"apple": {}}})
    assert ns.status(data)["all_off"] is False and ns.status(data)["all_off_why"] is None


def test_preview_lists_every_other_app_that_would_wake_and_reads_none_of_them(data, tmp_path, monkeypatch):
    seed(data, ALL_OFF)
    from ruby.collectors import notes_apple, notes_mcp, notes_obsidian

    def never(*a, **k):
        raise AssertionError("another notes app was read")
    for mod in (notes_apple, notes_obsidian):
        monkeypatch.setattr(mod, "collect", never)
    monkeypatch.setattr(notes_mcp, "_worker", never)
    keep = tmp_path / "Takeout" / "Keep"
    keep.mkdir(parents=True)
    keep_note(keep, "A", labels=["Family"], created=1)
    pv = ns.preview(data, "keep", folders={}, unmapped_lane="work", location=str(tmp_path / "Takeout"))
    assert pv["all_off"] is True
    assert pv["wake"] == [{"kind": "apple", "label": "Apple Notes"}, {"kind": "museum", "label": "museum"},
                          {"kind": "notion", "label": "Notion"}]       # obsidian is off on its own: not listed
    pv = ns.preview(data, "apple", folders={}, unmapped_lane="work")
    assert [w["kind"] for w in pv["wake"]] == ["museum", "notion"]   # never the chosen app itself


def test_all_off_turn_on_without_the_confirmation_is_refused_and_writes_nothing(data, tmp_path):
    p = seed(data, ALL_OFF)
    before = p.read_bytes()
    rev = ns.status(data)["revision"]
    for confirm in (None, [], ["apple"], ["apple", "notion"], ["apple", "museum", "notion", "obsidian"]):
        with pytest.raises(ValueError, match="switched off for every notes app"):
            ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                    revision=rev, confirm_off=confirm)
        assert p.read_bytes() == before


def test_all_off_turn_on_with_the_confirmation_is_one_write_and_wakes_nothing_else(data, tmp_path, monkeypatch):
    p = seed(data, ALL_OFF)
    from ruby import provider_setup
    writes = []
    real = provider_setup._write_bytes
    monkeypatch.setattr(provider_setup, "_write_bytes", lambda *a: writes.append(a[1]) or real(*a))
    st = ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                 revision=ns.status(data)["revision"], confirm_off=["notion", "apple", "museum"])
    assert writes == ["collectors.json"]                                   # one write
    doc = json.loads(p.read_text())
    assert doc["notes"]["enabled"] is True
    assert doc["notes"]["keep"]["enabled"] is True
    assert doc["notes"]["apple"] == {"folders": {"Family": "personal"}, "enabled": False}
    assert doc["notes"]["notion"] == {"server": "notion", "unmapped_lane": "ignore", "enabled": False}
    assert doc["notes"]["museum"] == {"contract": "ruby-notes/v1", "folders": {}, "enabled": False}
    assert doc["notes"]["obsidian"] == {"enabled": False, "vault": "/invented/vault"}
    assert [a["kind"] for a in st["apps"] if a["enabled"]] == ["keep"] and st["all_off"] is False
    assert _sources(doc) == ["notes_keep"]                                  # the tick reads only the chosen app
    from datetime import datetime, timezone
    from ruby.collectors import config, notes, notes_apple, notes_obsidian

    def never(*a, **k):
        raise AssertionError("the learned-profile scan woke another notes app")
    monkeypatch.setattr(notes_apple, "collect", never)
    monkeypatch.setattr(notes_obsidian, "collect", never)
    assert notes.memory_records(config.parse(doc), datetime(2027, 1, 4, 15, tzinfo=timezone.utc)) == []
    cfg = config.parse(doc)
    from ruby import snapshot
    assert [s for s in snapshot.note_apps(cfg) if config.enabled(cfg, s)] == ["notes_keep"]


def test_all_off_with_no_other_saved_app_turns_on_the_chosen_one(data, tmp_path):
    p = seed(data, {"notes": {"enabled": False}})
    st = ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                 revision=ns.status(data)["revision"])
    assert _apps(st)["keep"]["enabled"] is True and st["all_off"] is False
    assert _sources(json.loads(p.read_text())) == ["notes_keep"]


def test_turning_an_app_off_never_touches_the_all_notes_switch(data, tmp_path):
    p = seed(data, ALL_OFF)
    ns.save(data, "apple", enabled=False, folders={}, unmapped_lane="work", revision=ns.status(data)["revision"])
    doc = json.loads(p.read_text())
    assert doc["notes"]["enabled"] is False and doc["notes"]["notion"] == ALL_OFF["notes"]["notion"]
    with pytest.raises(ValueError, match="nothing to confirm"):
        ns.save(data, "apple", enabled=False, folders={}, unmapped_lane="work", revision=ns.status(data)["revision"],
                confirm_off=["notion"])


# ---------------------------------------------------------------- a strict firewall (revA1 F3)

FW = {"schema": "ruby-firewall/v1", "environment": "production", "strict": True}


def test_strict_firewall_refusal_names_the_source_and_offers_its_declaration(data, tmp_path):
    p = seed(data, {"firewall": FW})
    before = p.read_bytes()
    with pytest.raises(ValueError) as refused:
        ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                revision=ns.status(data)["revision"])
    assert refused.value.declare == {"source": "notes_keep", "environment": "production"}
    assert "notes_keep" in str(refused.value) and "production" in str(refused.value)
    assert "collectors.json" not in str(refused.value).split("firewall", 1)[1]   # no file to edit by hand
    assert len(str(refused.value)) <= 300
    assert p.read_bytes() == before


def test_the_confirmed_declaration_and_the_settings_go_in_together(data, tmp_path, monkeypatch):
    p = seed(data, {"firewall": {**FW, "sources": {"bills": "production"}}, "bills": {"path": "/invented/b.md"}})
    from ruby import provider_setup
    writes = []
    real = provider_setup._write_bytes
    monkeypatch.setattr(provider_setup, "_write_bytes", lambda *a: writes.append(a[1]) or real(*a))
    st = ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                 revision=ns.status(data)["revision"], declare={"source": "notes_keep", "environment": "production"})
    assert writes == ["collectors.json"]
    doc = json.loads(p.read_text())
    assert doc["firewall"] == {**FW, "sources": {"bills": "production", "notes_keep": "production"}}
    assert doc["notes"]["keep"]["enabled"] is True and _apps(st)["keep"]["enabled"] is True


@pytest.mark.parametrize("declare", [{"source": "notes_obsidian", "environment": "production"},   # another source
                                     {"source": "notes_keep", "environment": "demo"},             # another environment
                                     {"source": "notes_keep", "environment": "production", "x": 1},
                                     "notes_keep"])
def test_a_declaration_that_does_not_match_the_offer_is_refused(data, tmp_path, declare):
    p = seed(data, {"firewall": FW})
    before = p.read_bytes()
    with pytest.raises(ValueError):
        ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                revision=ns.status(data)["revision"], declare=declare)
    assert p.read_bytes() == before


def test_no_declaration_is_offered_or_written_when_the_block_is_otherwise_refused(data, tmp_path):
    from ruby import collectors_setup as cs
    offer = {"source": "notes_keep", "environment": "production"}
    # the firewall already places notes_keep in another environment: refused, but not for a missing declaration
    p = seed(data, {"firewall": {**FW, "sources": {"notes_keep": "demo"}}})
    before, rev = p.read_bytes(), ns.status(data)["revision"]
    for declare in (None, offer, {"source": "notes_keep", "environment": "demo"}):
        with pytest.raises(ValueError) as refused:
            ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path), revision=rev,
                    declare=declare)
        assert getattr(refused.value, "declare", None) is None
    assert p.read_bytes() == before
    # two undeclared sources in one write (the shared writer with ``also``): nothing is offered or declared
    p = seed(data, {"firewall": FW, "notes": {"enabled": False, "obsidian": {"vault": "/invented/vault"}}})
    before, rev = p.read_bytes(), cs.revision(data)
    for declare in (None, offer):
        with pytest.raises(ValueError) as refused:
            cs.update(data, "notes.keep", {"export_dir": str(tmp_path)}, expected_revision=rev,
                      also={"notes": {"enabled": True}}, declare=declare)
        assert getattr(refused.value, "declare", None) is None
    assert p.read_bytes() == before
    seed(data, {})                                       # no firewall: a declaration is never written
    with pytest.raises(ValueError, match="nothing to declare"):
        ns.save(data, "keep", enabled=True, folders={}, unmapped_lane="work", location=str(tmp_path),
                revision=ns.status(data)["revision"], declare=offer)


def test_bills_and_weather_get_the_same_offer(data, tmp_path):
    from ruby import collectors_local_setup as cls
    reg = tmp_path / "bills.md"
    reg.write_text("bills-register/v1\n|payee|category|due_rule|next_due|amount|autopay|status|source|last_seen|\n"
                   "|---|---|---|---|---|---|---|---|---|\n")
    p = seed(data, {"firewall": FW})
    with pytest.raises(ValueError) as refused:
        cls.save_bills(data, str(reg), True, cls.status(data)["revision"])
    assert refused.value.declare == {"source": "bills", "environment": "production"}
    st = cls.save_bills(data, str(reg), True, cls.status(data)["revision"], declare=refused.value.declare)
    assert st["bills"]["path"] == str(reg) and json.loads(p.read_text())["firewall"]["sources"] == {"bills": "production"}
    # weather reads the live Open-Meteo service: production by structure, so nothing to declare in production ...
    st = cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                          revision=st["revision"])
    assert "weather" not in json.loads(p.read_text())["firewall"]["sources"]
    # ... while a weather test seam (base_url) in a demo environment is undeclared until confirmed
    seed(data, {"firewall": {**FW, "environment": "demo"}, "weather": {"base_url": "http://127.0.0.1:9/x",
                                                                               "enabled": False}})
    with pytest.raises(ValueError) as refused:
        cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                         revision=cls.status(data)["revision"])
    assert refused.value.declare == {"source": "weather", "environment": "demo"}
    cls.save_weather(data, lat=1, lon=2, city="Invented", temperature_unit="celsius", enabled=True,
                     revision=cls.status(data)["revision"], declare=refused.value.declare)
    assert json.loads(p.read_text())["firewall"]["sources"] == {"weather": "demo"}
