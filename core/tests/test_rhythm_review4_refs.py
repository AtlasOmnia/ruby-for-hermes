"""Issue #3 review fixes, round 4 (review4-misc B1, P3-c): the morning brief's normalised embedded-ref rule only ADDS
refusals compared with the previous candidate (182111b).

B1    a shown ref with a spaced joiner and words around it (``todoist:61 - rug``, ``Rug pickup: todoist:61``) was
      refused on 182111b (the space is not a ref character), but the normalised form glued it to a word and dropped
      the line silently. The 182111b casefold check now runs beside the normalised one as an OR.
P3-c  the bad ref is normalised once per line, not once per shown ref.

A different, unshown ref (review2/3/4 G9-style controls) is still dropped as a separable line and the rest sent. The
reviewer's probe (``evidence/review4-misc/probes/test_r4_misc.py``: B1, B2, B3) is ported here. Invented data only.
"""
from __future__ import annotations

import json
import random
import re
import unicodedata

import pytest

from test_rhythm_review3_refs import ERRAND2, _bad_line
from ruby import rhythm


# ---------------------------------------------------------------- the 182111b rule, frozen (the reference)
# ``git show 182111b:core/ruby/rhythm.py`` ``_REF_CHARS`` .. ``drop_unknown_lines``, identical except the ``_OLD_`` /
# function names and the docstring left out.
_OLD_REF_CHARS = r"\w:-"
_OLD_EMBED_BEFORE = rf"(?:(?<![{_OLD_REF_CHARS}])|(?<=[\d_]))"
_OLD_EMBED_AFTER = rf"(?=$|[^{_OLD_REF_CHARS}]|_|[^\W\d_]\w*:)"


def drop_182111b(data, refs):
    items = data.get("items")
    if not isinstance(items, list):
        return data, 0
    known = [not isinstance(it, dict) or (isinstance(it.get("ref"), str) and it["ref"] in refs) for it in items]
    if all(known):
        return data, 0
    bad_refs = set()
    for it, ok in zip(items, known):
        if ok:
            continue
        ref = it.get("ref")
        if not isinstance(ref, str) or any(re.search(_OLD_EMBED_BEFORE + re.escape(r.casefold()) + _OLD_EMBED_AFTER,
                                                     ref.casefold()) for r in refs):
            return None
        rel = it.get("related_refs")
        if any(isinstance(r, str) and r in refs for r in (rel if isinstance(rel, list) else [])):
            return None
        bad_refs.add(ref)
    kept = [it for it, ok in zip(items, known) if ok]
    for it in kept:
        rel = it.get("related_refs") if isinstance(it, dict) else None
        if any(isinstance(r, str) and r in bad_refs for r in (rel if isinstance(rel, list) else [])):
            return None
    return {**data, "items": kept}, len(items) - len(kept)


# ---------------------------------------------------------------- B1 on the real rhythm path
# shown refs: todoist:61 (rug), todoist:62 (tuner). Every shape here was refused on 182111b.
SPACED = ["todoist:61 - rug", "todoist:61 - Collect rug", "Rug pickup: todoist:61", "rug - todoist:61",
          "todoist:61 :", "todoist:61 -", "todoist:61\uff0drug", "todoist:61 \u2013 rug",          # reviewer B1
          "todoist:61 : rug", "rug: todoist:61", "Rug - todoist:61 - today", "todoist:61 -rug", "rug- todoist:61",
          "TODOIST:61 - rug", "todoist:61\uff1a rug", "todoist:61\uff1aRug pickup"]
DIFFERENT = ["todoist:610", "todoist: 610", "todoist:0610", "reminder:061", "todoist:6 1", "TODOIST:99",  # reviewer B2
             "todoist:611", "todoist:61-3", "x-todoist:61", "todoist:6", "todoist:99 - rug"]


@pytest.mark.parametrize("bad", SPACED)
def test_a_shown_ref_with_a_spaced_joiner_and_words_refuses_the_whole_brief(data_dir, bad):
    row, tg = _bad_line(data_dir, bad)
    assert (row["outcome"], row["reason"], row["consumed"]) == ("failed", "invalid:unknown_ref", 0), (bad, dict(row))
    assert tg.calls == []


@pytest.mark.parametrize("bad", DIFFERENT)
def test_a_different_ref_is_still_dropped_alone_and_the_rest_sent(data_dir, bad):
    row, tg = _bad_line(data_dir, bad)
    assert row["outcome"] == "sent", (bad, dict(row))
    assert json.loads(row["dropped"])["model_lines"] == {"unknown_ref": 1}
    sent = json.dumps(tg.texts())
    assert "rug" not in sent and "tuner" in sent
    assert "rug and the tuner" not in json.dumps(dict(row))


def test_unit_spaced_shapes_refuse_and_kept_lines_stay_exact():
    refs = {"todoist:61": {}, "todoist:62": {}, "cal:00f3a1b2c3d4e5f6": {}, "cal:0f3a1b2c3d4e5f60": {}}
    keep = {"ref": ERRAND2["ref"], "why": "k"}
    for bad in SPACED + ["cal:00f3a1b2c3d4e5f6 - dentist", "Dentist: CAL:00F3A1B2C3D4E5F6"]:
        assert rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "x"}, keep]}, refs) is None, bad
    for bad in ["cal:0f3a1b2c3d4e5f6", "CAL:00F3A1B2C3D4E5F6", "todoist:061", "todoist:62 ", "x"]:   # reviewer B3
        out = rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "w"}, keep]}, refs)
        assert out is None or [i["ref"] for i in out[0]["items"]] == ["todoist:62"], bad


# ---------------------------------------------------------------- "only adds refusals": randomized differential

SHOWN = ["todoist:61", "todoist:62", "todoist:7", "cal:00f3a1b2c3d4e5f6", "cal:9e04b7c1d2a3f5e6", "reminder:4",
         "mail:a1b2c3", "task_0a1b:7"]
OTHER = ["todoist:99", "todoist:610", "todoist:6", "reminder:41", "cal:0f3a1b2c3d4e5f60", "mail:a1b2c", "x"]
WORDS = ["rug", "Collect rug", "Rug pickup", "the tuner", "Dentist", "today", "Hask", "Corvane order", "1", "0"]
JOINS = [" - ", " -", "- ", "-", ": ", " :", ":", " : ", " ", "  ", "\uff0d", "\u2013", " \u2013 ", "\uff1a", ", ",
         " & ", "/", "_", ".", "\t", ""]


def _disguise(rnd, ref):
    s = ref
    k = rnd.random()
    if k < 0.15:
        s = s.upper()
    elif k < 0.25:
        s = s.title()
    elif k < 0.32:
        s = "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" and rnd.random() < 0.5 else c for c in s)
    if rnd.random() < 0.15:
        s = s.replace(":", rnd.choice([": ", " :", ":0", ":00"]), 1)
    return s


def _ref(rnd):
    base = rnd.choice(SHOWN) if rnd.random() < 0.6 else rnd.choice(OTHER)
    parts = [_disguise(rnd, base)]
    for _ in range(rnd.choice([0, 0, 1, 1, 2])):
        extra = rnd.choice(WORDS) if rnd.random() < 0.6 else _disguise(rnd, rnd.choice(SHOWN + OTHER))
        j = rnd.choice(JOINS)
        parts = [extra, j, *parts] if rnd.random() < 0.5 else [*parts, j, extra]
    s = "".join(parts)
    if rnd.random() < 0.1:
        s = rnd.choice([" ", "  ", "\u200b"]) + s
    if rnd.random() < 0.1:
        s += rnd.choice([" ", " -", " :", "\u200b", "."])
    return s


def _line(rnd):
    ref = _ref(rnd) if rnd.random() < 0.97 else rnd.choice([None, 61, ["todoist:61"]])
    rel = None
    if rnd.random() < 0.35:
        rel = [_ref(rnd) if rnd.random() < 0.5 else rnd.choice(SHOWN + OTHER) for _ in range(rnd.randint(0, 3))]
    return {"ref": ref, "why": "w", "related_refs": rel}


def test_normalised_rule_only_adds_refusals_to_182111b_on_random_brief_lines():
    rnd = random.Random(3104)
    refs = {r: {} for r in SHOWN}
    stats = {"old_refused": 0, "new_refused": 0, "added_refusals": 0, "same": 0}
    for _ in range(20_000):
        items = [_line(rnd) for _ in range(rnd.randint(1, 4))]
        if rnd.random() < 0.7:
            items.insert(rnd.randrange(len(items) + 1), {"ref": rnd.choice(SHOWN), "why": "k",
                                                         "related_refs": rnd.choice([None, [_ref(rnd)]])})
        data = {"slot": "brief", "items": items}
        old, new = drop_182111b(data, refs), rhythm.drop_unknown_lines(data, refs)
        stats["old_refused"] += old is None
        stats["new_refused"] += new is None
        if old is None:
            assert new is None, ("182111b refused, now kept", items)
        elif new is None:
            stats["added_refusals"] += 1
        else:
            assert new == old, ("a different set of lines kept", items, old, new)
            stats["same"] += 1
    print("differential vs 182111b:", stats)
    assert stats["old_refused"] > 2000 and stats["added_refusals"] > 200 and stats["same"] > 2000, stats


def test_the_frozen_reference_is_the_182111b_rule():
    """Sanity: the reference refuses every reviewer B1 shape and drops every G9-style control, as 182111b did."""
    refs = {"todoist:61": {}, "todoist:62": {}}
    keep = {"ref": "todoist:62", "why": "k"}
    for bad in SPACED:
        assert drop_182111b({"items": [{"ref": bad, "why": "x"}, keep]}, refs) is None, bad
    for bad in ["todoist:610", "todoist: 610", "reminder:061", "TODOIST:99"]:
        assert drop_182111b({"items": [{"ref": bad, "why": "x"}, keep]}, refs) == ({"items": [keep]}, 1), bad
    assert unicodedata.normalize("NFKC", "\uff0d") == "-"


# ---------------------------------------------------------------- P3-c: the bad ref is normalised once per line

def test_the_bad_ref_is_normalised_once_per_line_not_once_per_shown_ref(monkeypatch):
    refs = {f"todoist:{n}": {} for n in range(50)}
    seen = []
    real = rhythm._ref_key

    def counting(ref):
        seen.append(ref)
        return real(ref)

    monkeypatch.setattr(rhythm, "_ref_key", counting)
    bad = "todoist:999 - a line about something unknown"
    out = rhythm.drop_unknown_lines({"items": [{"ref": bad, "why": "x"}, {"ref": "todoist:3", "why": "k"}]}, refs)
    assert out == ({"items": [{"ref": "todoist:3", "why": "k"}]}, 1)
    assert seen.count(bad) == 1, seen.count(bad)
