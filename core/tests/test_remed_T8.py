"""T8 remediation: Obsidian vault collection classifies by what is actually read.

Synthetic temporary vaults only. Covers in-vault aliases (symlinks, hard links, case and Unicode-normalisation
spellings) across work, excluded, ignored and personal paths, plus targets swapped between scan and read.
"""
from __future__ import annotations

import json
import os
import unicodedata
from datetime import timedelta

import pytest

from collector_helpers import NOW
from ruby.collectors import config as ccfg, notes, notes_obsidian

FOLDERS = {"Personal": "personal", "Work": "work", "Skip": "ignore"}
EXCLUDE = [".obsidian/*", "Private/*"]


def write(vault, rel, text, age_h=1.0):
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    t = (NOW - timedelta(hours=age_h)).timestamp()
    os.utime(p, (t, t))
    return p


def collect(vault, **over):
    sec = {"vault": str(vault), "folders": FOLDERS, "exclude": EXCLUDE, "since_h": 24 * 30, **over}
    return notes_obsidian.collect(ccfg.parse({"schema": "ruby-collectors/v1", "notes": {"obsidian": sec}})
                                  ["notes_obsidian"], NOW)


def lanes_for(res, marker):
    return [r["lane"] for r in res.records if marker in (r.get("body") or "")]


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "vault"
    v.mkdir()
    write(v, "Personal/ordinary.md", "ORDINARY_PERSONAL")
    write(v, "Work/ordinary.md", "ORDINARY_WORK")
    write(v, "root.md", "ORDINARY_ROOT")
    return v


def assert_ordinary(res):
    assert lanes_for(res, "ORDINARY_PERSONAL") == ["personal"]
    assert lanes_for(res, "ORDINARY_WORK") == ["work"]
    assert lanes_for(res, "ORDINARY_ROOT") == ["work"]  # unmapped root -> strict lane
    assert res.coverage["ok"] is True


def test_personal_alias_of_work_note_never_weakens_lane(vault):
    write(vault, "Work/plan.md", "WORK_PLAN_BODY")
    os.symlink(vault / "Work" / "plan.md", vault / "Personal" / "plan-link.md")
    os.symlink("../Work/plan.md", vault / "Personal" / "relative-link.md")
    res = collect(vault)
    assert lanes_for(res, "WORK_PLAN_BODY") == ["work"]  # one record, the target's (strict) lane
    assert all(r["folder"] != "Personal" or r["lane"] == "personal" for r in res.records)
    assert_ordinary(res)


def test_alias_to_ignored_excluded_or_hidden_note_is_withheld(vault):
    write(vault, "Skip/ignored.md", "IGNORED_BODY")
    write(vault, "Private/secret.md", "EXCLUDED_BODY")
    write(vault, ".trash/old.md", "HIDDEN_BODY")
    write(vault, "Personal/data.txt", "NON_MD_BODY")
    for name, target in (("a.md", "Skip/ignored.md"), ("b.md", "Private/secret.md"), ("c.md", ".trash/old.md"),
                         ("d.md", "Personal/data.txt")):
        os.symlink(vault / target, vault / "Personal" / name)
    res = collect(vault)
    blob = json.dumps(res.records)
    for gone in ("IGNORED_BODY", "EXCLUDED_BODY", "HIDDEN_BODY", "NON_MD_BODY"):
        assert gone not in blob
    assert_ordinary(res)


def test_hard_link_alias_takes_strictest_and_excluded_wins(vault):
    write(vault, "Work/hl.md", "HARDLINK_WORK_BODY")
    os.link(vault / "Work" / "hl.md", vault / "Personal" / "hl.md")
    write(vault, "Private/x.md", "HARDLINK_EXCLUDED_BODY")
    os.link(vault / "Private" / "x.md", vault / "Personal" / "x.md")
    res = collect(vault)
    assert set(lanes_for(res, "HARDLINK_WORK_BODY")) == {"work"}
    assert "HARDLINK_EXCLUDED_BODY" not in json.dumps(res.records)
    assert_ordinary(res)


def test_case_and_unicode_spellings_of_excluded_or_mapped_folders(vault):
    write(vault, "private/lower.md", "CASE_EXCLUDED_BODY")
    nfd = unicodedata.normalize("NFD", "Privé")
    write(vault, f"{nfd}/accent.md", "NFD_EXCLUDED_BODY")
    write(vault, unicodedata.normalize("NFD", "Café") + "/menu.md", "NFD_WORK_BODY")
    res = collect(vault, exclude=EXCLUDE + [unicodedata.normalize("NFC", "Privé/*")],
                  folders={**FOLDERS, unicodedata.normalize("NFC", "Café"): "work"}, unmapped_lane="personal")
    blob = json.dumps(res.records)
    assert "CASE_EXCLUDED_BODY" not in blob and "NFD_EXCLUDED_BODY" not in blob
    assert lanes_for(res, "NFD_WORK_BODY") == ["work"]
    assert lanes_for(res, "ORDINARY_PERSONAL") == ["personal"] and lanes_for(res, "ORDINARY_WORK") == ["work"]


def _swap_during_read(monkeypatch, swap):
    real_select = notes.select

    def select(items, now, cfg, **kw):
        out = real_select(items, now, cfg, **kw)
        swap()  # after classification, before the body is read
        return out

    monkeypatch.setattr(notes, "select", select)


def test_target_swapped_to_symlink_after_scan_is_not_read(vault, monkeypatch):
    write(vault, "Work/secret.md", "SWAP_WORK_BODY")
    victim = write(vault, "Personal/swap.md", "BENIGN_BEFORE_SWAP")

    def swap():
        victim.unlink()
        os.symlink(vault / "Work" / "secret.md", victim)

    _swap_during_read(monkeypatch, swap)
    res = collect(vault)
    assert lanes_for(res, "SWAP_WORK_BODY") == ["work"]
    assert all("SWAP_WORK_BODY" not in (r.get("body") or "") for r in res.records if r["lane"] == "personal")
    assert lanes_for(res, "ORDINARY_WORK") == ["work"]


def test_target_replaced_or_parent_swapped_after_scan_is_not_read(vault, tmp_path, monkeypatch):
    write(vault, "Private/excluded.md", "SWAP_EXCLUDED_BODY")
    victim = write(vault, "Personal/replace.md", "BENIGN_REPLACE")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ordinary.md").write_text("OUTSIDE_SWAP_BODY")

    def swap():
        os.replace(vault / "Private" / "excluded.md", victim)  # different inode under the classified path
        (vault / "Work").rename(tmp_path / "Work.moved")
        os.symlink(outside, vault / "Work")                    # parent directory now escapes the vault

    _swap_during_read(monkeypatch, swap)
    res = collect(vault)
    blob = json.dumps(res.records)
    assert "SWAP_EXCLUDED_BODY" not in blob and "OUTSIDE_SWAP_BODY" not in blob
    assert lanes_for(res, "ORDINARY_PERSONAL") == ["personal"]
