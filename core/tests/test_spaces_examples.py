"""Examples on the shipped surfaces must work with the shipped builder."""
import re
from pathlib import Path

import pytest

from ruby.spaces import builder, session

ROOT = Path(__file__).resolve().parents[2]
MOBILE = (ROOT / "controls/dashboard/spaces_mobile.js").read_text(encoding="utf-8")
DESKTOP = (ROOT / "controls/desktop/plugin.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("text", session.EXAMPLES)
def test_chat_help_examples_build(text):
    assert "Here is a draft" in session.draft(text)


@pytest.mark.parametrize("text", re.findall(r"'([^']+)'", re.search(r"const SPACE_EXAMPLES = \[(.*?)\]", DESKTOP)[1]))
def test_desktop_examples_build(text):
    builder.build(text)


@pytest.mark.parametrize("text", re.findall(r"\['[^']+', '([^']+)'\]", re.search(r"const EXAMPLES = \[(.*?)\n  \]", MOBILE, re.S)[1]))
def test_phone_examples_build(text):
    builder.build(text)


def test_phone_quiz_example_makes_a_quiz():
    text = re.search(r"\['Quiz cards', '([^']+)'\]", MOBILE)[1]
    assert "quiz" in [w["type"] for w in builder.build(text)["widgets"]]


def test_phone_change_hint_builds():
    hint = re.search(r"For example: add a due date, or ([^.]+)", MOBILE)[1]
    base = builder.build("Track subscriptions with name, cost and renewal date")
    builder.build(hint, base)


def test_client_example_tracks_money():
    text = re.search(r"\['Client pipeline', '([^']+)'\]", MOBILE)[1]
    assert any(f["type"] == "money" for f in builder.build(text)["fields"])
