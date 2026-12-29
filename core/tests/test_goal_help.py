"""Goal help settings (``ruby.goal_help``, ``controls/goal_help.json``) and its terminal switch
``rubyctl goals help check|fact|offers on|off``: all off unless the file says otherwise, and never an error.
Synthetic workspaces only."""
from __future__ import annotations

import json
import os

import pytest

from ruby import goal_help

OFF = {"check": False, "fact": False, "offers": False}


def write(ws, doc):
    (ws / "controls").mkdir(exist_ok=True)
    (ws / "controls" / "goal_help.json").write_text(doc if isinstance(doc, str) else json.dumps(doc))


def test_interface_and_everything_off_without_a_file(tmp_path):
    assert goal_help.SCHEMA == "ruby-goal-help/v1" and goal_help.KEYS == ("check", "fact", "offers")
    assert goal_help.load(tmp_path) == OFF and goal_help.load(str(tmp_path)) == OFF
    assert goal_help.load(tmp_path / "no-such-workspace") == OFF
    assert not (tmp_path / "controls").exists()          # reading creates nothing


def test_a_valid_file_turns_on_only_what_it_names(tmp_path):
    write(tmp_path, {"schema": "ruby-goal-help/v1", "check": "on", "fact": "off", "offers": "off"})
    assert goal_help.load(tmp_path) == {"check": True, "fact": False, "offers": False}
    write(tmp_path, {"schema": "ruby-goal-help/v1", "offers": "on"})   # a missing key is off
    assert goal_help.load(tmp_path) == {"check": False, "fact": False, "offers": True}


@pytest.mark.parametrize("doc", [
    "", "not json", "[]", '"on"',
    {"check": "on"},                                                       # no schema
    {"schema": "ruby-goal-help/v2", "check": "on"},                        # another schema
    {"schema": "ruby-goal-help/v1", "check": True},                        # not "on" / "off"
    {"schema": "ruby-goal-help/v1", "check": "on", "fact": "maybe"},       # one bad value spoils the file
    {"schema": "ruby-goal-help/v1", "check": "on", "drafts": "on"},        # an unknown key
    {"schema": "ruby-goal-help/v1", "check": "on", "pad": "x" * 5000},     # oversize
])
def test_an_invalid_file_is_all_off_and_never_raises(tmp_path, doc):
    write(tmp_path, doc)
    assert goal_help.load(tmp_path) == OFF


@pytest.mark.skipif(os.name != "posix", reason="symlinks")
def test_a_linked_file_or_folder_is_all_off(tmp_path):
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps({"schema": "ruby-goal-help/v1", "check": "on"}))
    (tmp_path / "controls").mkdir()
    (tmp_path / "controls" / "goal_help.json").symlink_to(real)
    assert goal_help.load(tmp_path) == OFF
    other = tmp_path / "other"
    (other / "real").mkdir(parents=True)
    (other / "real" / "goal_help.json").write_text(real.read_text(encoding="utf-8"))
    (other / "controls").symlink_to(other / "real")
    assert goal_help.load(other) == OFF


def test_save_sets_one_key_keeps_the_others_and_repairs_an_invalid_file(tmp_path):
    assert goal_help.save(tmp_path, "check", True) == {"check": True, "fact": False, "offers": False}
    doc = json.loads((tmp_path / "controls" / "goal_help.json").read_text(encoding="utf-8"))
    assert doc == {"schema": "ruby-goal-help/v1", "check": "on", "fact": "off", "offers": "off"}
    assert goal_help.save(tmp_path, "offers", True) == {"check": True, "fact": False, "offers": True}
    assert goal_help.save(tmp_path, "check", False) == {"check": False, "fact": False, "offers": True}
    assert [p.name for p in (tmp_path / "controls").iterdir()] == ["goal_help.json"]   # no temp file left behind
    write(tmp_path, "garbage")
    assert goal_help.save(tmp_path, "fact", True) == {"check": False, "fact": True, "offers": False}
    with pytest.raises(ValueError):
        goal_help.save(tmp_path, "drafts", True)


# ---------------------------------------------------------------- rubyctl goals help ...

def ctl(ws, *words, capsys):
    import rubyctl
    capsys.readouterr()
    rc = rubyctl.goals_cmd(["help", *words, "--data-dir", str(ws)])
    return rc, capsys.readouterr().out


def test_rubyctl_switch_and_status_line(tmp_path, capsys):
    (tmp_path / "manifest.json").write_text("{}")
    rc, out = ctl(tmp_path, capsys=capsys)
    lines = out.splitlines()
    assert rc == 0 and lines[0] == "Goal help: check off, fact off, offers off"
    # ``goals help`` alone explains all three switches, each with its state, and how to turn one on
    assert [ln.split(":")[0] for ln in lines[1:4]] == ["  check (off)", "  fact (off)", "  offers (off)"]
    assert "clearer wording" in lines[1] and "one plain fact" in lines[2] and "starts nothing herself" in lines[3]
    assert "up to a minute" in lines[1] and "saved as you typed it" in lines[1]
    assert "Ruby checks the sum, not the words in front of it, so read the working in the brackets." in lines[2]
    # everything a brief holds is named, not only the title: the model-written task and the result path are in it too
    assert ("the goal's title, the task, the column names and the box labels in Ruby's words (which can repeat details "
            "you wrote under that goal)") in lines[3]
    assert "what you typed" in lines[3] and "your computer user name" in lines[3]
    assert "cloud model sends all of that there" in lines[3]
    assert "goals help check|fact|offers on|off" in lines[4]
    assert "overnight stage line in dream.json" in lines[5] and "core/config/dream.example.json" in lines[5]
    assert "one goal-help entry in external_stages" in lines[5] and "If there is none yet, copy it" in lines[5]   # never a second
    assert "local model route" in lines[6] and "Hermes model route" in lines[6]
    assert "older Ruby" in lines[7] and "remove the goal-help line from dream.json" in lines[7] and len(lines) == 8
    assert ctl(tmp_path, "status", capsys=capsys)[1] == out
    assert not (tmp_path / "controls").exists()          # a status read writes nothing
    rc, out = ctl(tmp_path, "check", "on", capsys=capsys)
    assert rc == 0 and out.splitlines()[0] == "Goal help: check on, fact off, offers off"
    assert "clearer wording" in out and "dream.json" not in out and len(out.splitlines()) == 2      # the check needs no stage
    assert goal_help.load(tmp_path) == {"check": True, "fact": False, "offers": False}
    rc, out = ctl(tmp_path, "status", "--json", capsys=capsys)
    assert rc == 0 and json.loads(out) == {"ok": True, "goal_help": {"check": True, "fact": False, "offers": False}}
    for key in ("fact", "offers"):
        rc, out = ctl(tmp_path, key, "on", capsys=capsys)       # "on" is not all it takes: the stage line is named too
        assert rc == 0 and out.splitlines()[1].startswith(f"{key} is on: ") and len(out.splitlines()) == 3
        assert "overnight stage line in dream.json" in out.splitlines()[2] and "dream.example.json" in out.splitlines()[2]
        assert "dream.json" not in ctl(tmp_path, key, "off", capsys=capsys)[1]
        assert ctl(tmp_path, key, "on", capsys=capsys)[0] == 0
    assert goal_help.load(tmp_path) == {"check": True, "fact": True, "offers": True}
    rc, out = ctl(tmp_path, "check", "off", capsys=capsys)
    assert rc == 0 and out.splitlines() == ["Goal help: check off, fact on, offers on", "check is off."]


def test_rubyctl_refuses_bad_words_and_a_workspace_without_ruby(tmp_path, capsys):
    rc, out = ctl(tmp_path, "check", "on", capsys=capsys)
    assert rc == 2 and "not_installed" in out and not (tmp_path / "controls").exists()
    (tmp_path / "manifest.json").write_text("{}")
    for words in (("check",), ("check", "maybe"), ("drafts", "on"), ("check", "on", "now")):
        rc, out = ctl(tmp_path, *words, capsys=capsys)
        assert rc == 2 and out.startswith("usage: rubyctl.py goals help"), words
    assert goal_help.load(tmp_path) == OFF and not (tmp_path / "controls").exists()
