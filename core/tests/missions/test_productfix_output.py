"""Productfix lane (W4): choice integrity, private goal text, attendance, grounding, sparse packets and honest gaps.

Replays the product audit's probes (evidence/audit-product.md T1, U1, U3, U4, U5 and the Low output items) on the
synthetic conference, meeting, deadline and comparison sources. Offline, in memory, invented material only.
"""
from __future__ import annotations

import json
import re

import pytest

import test_quality_support as Q
import test_runtime_support as S
from ruby.missions import render, research
from ruby.missions.research import ResearchRefused

STUFFED = "Opening keynote on local-first sync, privacy engineering and hiring Rust engineers."
ATTENDANCE = ("I will be at", "I will attend", "I plan to attend", "I am attending", "I'll be at", "see you there",
              "I have committed", "is on my plan")


def section(text: str, heading: str) -> str:
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def catalog_edit(fn) -> dict:
    """The sample conference catalog with its JSON-LD agenda edited by ``fn(data)``."""
    html = S.agenda_html()
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
                      .replace("<\\/", "</"))
    fn(data)
    blob = json.dumps(data, indent=1).replace("</", "<\\/")
    cat = S.local_catalog()
    cat["sources"][0]["text"] = ("<!doctype html><html><head><title>Agenda</title>"
                                 f"<script type=\"application/ld+json\">{blob}</script></head><body></body></html>")
    return cat


def catalog_with(**descriptions) -> dict:
    """The sample conference with session descriptions replaced (h1..h4 -> new abstract)."""
    def edit(data):
        for s in data["subEvent"]:
            if s["identifier"] in descriptions:
                s["description"] = descriptions[s["identifier"]]
    return catalog_edit(edit)


def add_speaker(session_id: str, name: str):
    def edit(data):
        next(s for s in data["subEvent"] if s["identifier"] == session_id)["performer"].append(
            {"@type": "Person", "name": name})
    return edit


def conference(goals=None, catalog=None):
    ev = Q.event("conference", **({"goals": goals} if goals is not None else {}))
    return research.assemble(ev, catalog or S.local_catalog(), fetch=None, gate=lambda: True, now=S.NOW)


# ---------------------------------------------------------------- T1: abstracts cannot steer the choice

def test_keyword_stuffed_keynote_abstract_moves_neither_the_choice_nor_a_recipient():
    clean, _ = conference()
    packet, docs = conference(catalog=catalog_with(h4=STUFFED))
    assert research.verify(packet, docs, "conference") == []
    assert packet.choice == clean.choice == "h1"
    assert packet.recipients == clean.recipients == (("Mira Castell", "mira-castell"), ("Ines Okoro", "ines-okoro"))
    joined = "\n".join(packet.outputs.values())
    assert "Ravi Lund" not in packet.outputs["intro1"] + packet.outputs["intro2"]
    assert "only session that covers all 3" not in joined
    assert "Keynote" not in section(packet.outputs["brief"], "## Recommendation")


def test_stuffing_the_abstract_of_a_tied_session_cannot_break_the_tie():
    packet, docs = conference(catalog=catalog_with(h2="Local-first sync, CRDT sync and hiring Rust engineers too."))
    assert research.verify(packet, docs, "conference") == []
    assert packet.choice == "h1"                       # ties on title/topic fit go to your goal order, not abstracts


def test_a_pick_resting_only_on_listed_keywords_is_flagged_and_its_unknown_speaker_gets_no_draft():
    # known limit: keyword stuffing (not abstracts) can still raise a session; the brief must say so plainly
    def edit(data):
        next(s for s in data["subEvent"] if s["identifier"] == "h4")["keywords"] = "local-first, sync, privacy, hiring"
    packet, docs = conference(catalog=catalog_edit(edit))
    assert research.verify(packet, docs, "conference") == []
    assert packet.choice == "h4"
    unc = section(packet.outputs["brief"], "## Uncertainties and conflicts")
    assert "matches your goals only through its listed keywords, not its title" in unc
    assert "Ravi Lund" not in packet.outputs["intro1"] + packet.outputs["intro2"]      # no speaker record: no draft
    assert "No speaker record for Ravi Lund" in section(packet.outputs["brief"], "## Missing evidence")


def test_abstract_only_sessions_never_become_the_pick_or_a_draft_recipient():
    # no title or topic matches the goals at all; only abstracts mention them
    with pytest.raises(ResearchRefused) as e:
        conference(goals=["gardening tools", "tidal energy"],
                   catalog=catalog_with(h1="Gardening tools everywhere.", h2="Tidal energy for phones."))
    assert e.value.code == "insufficient_evidence" and e.value.details == ("relevant_sessions:0",)


def test_every_abstract_basis_is_cited_where_it_is_stated():
    packet, docs = conference()
    for name in ("brief", "comparison"):
        text = packet.outputs[name]
        hits = re.findall(r"\(abstract only( ⟦C\d+⟧)?\)", text)
        assert hits, name
        for line in text.split("\n"):
            for cid in re.findall(r"abstract only ⟦(C\d+)⟧", line):
                assert packet.citations[cid].field == "abstract"
        assert "abstract only)" not in text                       # never an uncited weak basis
    reason = section(packet.outputs["comparison"], "## Choice (inference)")
    assert "did not decide the choice" in reason


def _tamper(fn, kind="conference", **kw):
    packet, docs = conference(**kw) if kind == "conference" else Q.assemble(kind)
    fn(packet, docs)
    return research.verify(packet, docs, kind)


def test_verify_rejects_an_uncited_weak_basis_and_a_weak_or_outranked_choice():
    def uncite(p, d):
        for k in ("brief", "comparison"):
            p.outputs[k] = re.sub(r"abstract only ⟦C\d+⟧", "abstract only", p.outputs[k])
    assert "choice:uncited_basis" in _tamper(uncite)

    def weak_pick(p, d):
        p.basis["h1"] = tuple(b for b in p.basis["h1"] if b[1] == "weak")
    assert "choice:weak_basis" in _tamper(weak_pick)

    def outranked(p, d):
        p.basis["h3"] = p.basis["h3"] + p.basis["h1"]          # a compared session claims more title/topic fit
    assert "choice:outranked" in _tamper(outranked)

    def weak_recipient(p, d):
        p.basis["h3"] = ()
    assert "intros:weak_basis" in _tamper(weak_recipient)


# ---------------------------------------------------------------- U1: no private goal text in drafts

def test_drafts_never_quote_private_goals_or_the_goal_canary():
    packet, docs = conference()
    assert research.verify(packet, docs, "conference") == []
    for name, d in zip(("intro1", "intro2"), packet.drafts):
        text = packet.outputs[name]
        assert S.GOAL_CANARY not in text and "hiring Rust engineers" not in text
        outside = text
        for v in sorted(d["values"], key=len, reverse=True):
            outside = outside.replace(v, "§")                              # cited source values are public
        for g in S.GOALS:
            assert g.casefold() not in outside.casefold(), (name, g)
        assert not research._private_leak(text, packet.goals, docs, d["values"])
        assert "Your goals are not quoted in this draft" in text
        assert research.REASON_SLOT in text                        # the user's own reason goes in a marked slot
    assert S.GOAL_CANARY in packet.outputs["brief"]                # the local brief still lists your goals


def test_verify_rejects_a_draft_that_quotes_a_goal():
    def leak(p, d):
        p.outputs["intro2"] = p.outputs["intro2"].replace(research.REASON_SLOT,
                                                          "hiring Rust engineers qx9goalcanary matters to me.")
    assert "intros:private_text" in _tamper(leak)

    def leak_word(p, d):
        p.outputs["intro1"] = p.outputs["intro1"].replace(research.REASON_SLOT, "Also qx9goalcanary.")
    assert "intros:private_text" in _tamper(leak_word)


def test_private_text_check_ignores_goals_made_of_the_drafts_own_wording():
    _, docs = conference()
    text = "I would like to hear how the team at Ferrite Works approaches the topics your talk covers: Rust."
    assert research._private_leak(text, ["the team"], docs, ("Ferrite Works", "Rust")) is False
    assert research._private_leak(text + " Also qx9goalcanary.", [S.GOALS[2]], docs, ("Ferrite Works",)) is True


# ---------------------------------------------------------------- U4: drafts read as sendable, imply no attendance

def test_drafts_imply_no_attendance_and_read_naturally():
    packet, docs = conference()
    i1, i2 = packet.outputs["intro1"], packet.outputs["intro2"]
    for text in (i1, i2):
        for phrase in ATTENDANCE:
            assert phrase.casefold() not in text.casefold(), phrase
    assert "Hi Mira,\n" in i1 and "Hi Ines,\n" in i2                    # first-name salutation
    assert "To: Mira Castell (Principal engineer, Tidewater Labs)" in i1
    assert "as a principal engineer at Tidewater Labs" in i1              # article, lowercase role
    assert "as an engineering director at Ferrite Works" in i2
    assert "Rust and hiring" in i2 and "rust and hiring" not in i2        # the title's casing for a keyword
    assert "local-first, sync and CRDT" in i1                            # natural list joining


def test_every_time_a_draft_states_is_cited():
    packet, docs = conference()
    for name, d in zip(("intro1", "intro2"), packet.drafts):
        text = packet.outputs[name]
        cids = set(re.findall(r"⟦(C\d+)⟧", text.split("Grounding:", 1)[1]))
        fields = {packet.citations[c].field for c in cids}
        assert {"start", "end", "title", "name", "topics"} <= fields, (name, fields)


def test_salutation_falls_back_to_the_full_name_for_titles_and_single_names():
    assert research._greeting("Dr. Mira Castell") == "Dr. Mira Castell"
    assert research._greeting("Prof Ines Okoro") == "Prof Ines Okoro"
    assert research._greeting("Theo") == "Theo"
    assert research._greeting("Mira Castell") == "Mira"
    assert research._with_article("Engineering director") == "an engineering director"
    assert research._with_article("CTO") == "a CTO"
    assert research._with_article("UX lead") == "a UX lead"
    assert research._with_article("SRE lead") == "an SRE lead"


# ---------------------------------------------------------------- speaker grounding

def test_a_speaker_with_a_record_is_preferred_and_one_without_is_reported():
    packet, docs = conference(catalog=catalog_edit(add_speaker("h1", "Ola Nwosu")))
    assert research.verify(packet, docs, "conference") == []
    assert "Ola Nwosu" in packet.outputs["brief"]
    assert [r[0] for r in packet.recipients] == ["Mira Castell", "Ines Okoro"]
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "No speaker record for Ola Nwosu, so their role and organisation are unknown." in missing


# ---------------------------------------------------------------- U5: sparse material gets an honest partial packet

def test_two_goal_conference_yields_a_verified_partial_packet():
    packet, docs = conference(goals=["local-first sync", "privacy engineering"])
    assert research.verify(packet, docs, "conference") == []
    assert packet.compared == ("h1", "h2")
    brief = packet.outputs["brief"]
    assert "- Only 2 sessions match your goals by title or topic; Ruby looks for 3." in \
        section(brief, "## Missing evidence")
    assert "Keynote" not in section(brief, "## Most relevant sessions")    # no padding
    assert [r[0] for r in packet.recipients] == ["Mira Castell", "Theo Brandt"]
    assert "clashes with another session" in packet.outputs["intro2"]      # Theo's session clashes with the pick


def test_one_relevant_session_with_two_speakers_is_still_useful():
    packet, docs = conference(goals=["hiring Rust engineers"], catalog=catalog_edit(add_speaker("h3", "Theo Brandt")))
    assert research.verify(packet, docs, "conference") == []
    assert packet.compared == ("h3",)
    assert "- Only 1 session matches your goals by title or topic; Ruby looks for 3." in packet.outputs["brief"]


def test_one_relevant_session_with_one_speaker_still_refuses_two_drafts():
    with pytest.raises(ResearchRefused) as e:
        conference(goals=["hiring Rust engineers"])
    assert e.value.details == ("grounded_speakers:1",)


def test_verify_rejects_a_sparse_packet_that_hides_how_sparse_it_is():
    def hide(p, d):
        p.outputs["brief"] = re.sub(r"- Only 2 sessions match[^\n]*\n", "", p.outputs["brief"])
    assert "sparse:undisclosed" in _tamper(hide, goals=["local-first sync", "privacy engineering"])


# ---------------------------------------------------------------- U3: missing evidence names the visible gaps

def test_conference_missing_evidence_names_empty_event_days():
    packet, _ = conference()
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "- No sessions are listed for Wed 10 Mar 2027, so the agenda may be incomplete." in missing
    assert "- none" not in missing


def test_comparison_missing_evidence_names_every_unstated_cell():
    packet, docs = Q.assemble("comparison")
    assert research.verify(packet, docs, "comparison") == []
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "- “Vendor sheet” does not state whether Cedar Local supports “offline sync”; confirm with the vendor." \
        in missing
    assert ("- “Vendor sheet” does not state whether Tidepool Basic supports “end-to-end encryption”; confirm with "
            "the vendor.") in missing


def test_meeting_missing_evidence_names_blank_participant_fields():
    packet, docs = Q.assemble("meeting")
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "- No organisation is given for Dana Cho." in missing


def test_deadline_missing_evidence_names_undated_requirements():
    packet, docs = Q.assemble("deadline")
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "- “Funder checklist” gives no due date for “Name a finance contact”." in missing


def test_empty_missing_evidence_does_not_claim_completeness():
    text = "record: requirement\nid: r1\ntext: Submit the form\ndue: 2027-02-19\n"
    packet, _ = Q.assemble("deadline", catalog=Q.deadline_catalog(text))
    missing = section(packet.outputs["brief"], "## Missing evidence")
    assert "- none noticed; Ruby checks only the sources listed under Sources." in missing


# ---------------------------------------------------------------- Low: headers say what the time means

def test_headers_name_the_kind_of_time():
    assert "Prepare by Fri 19 Feb 2027 14:00" in Q.assemble("meeting")[0].outputs["brief"]
    assert "Decision due" not in Q.assemble("meeting")[0].outputs["brief"]
    assert "Your deadline Sat 20 Feb 2027 12:00" in Q.assemble("deadline")[0].outputs["brief"]
    assert "Decision due Sun 21 Feb 2027 09:00" in Q.assemble("comparison")[0].outputs["brief"]
    assert "Decision due Sat 20 Feb 2027 17:00" in conference()[0].outputs["brief"]


# ---------------------------------------------------------------- hostile values in the new draft fields

def test_hostile_speaker_fields_stay_inert_in_greeting_role_and_topics():
    cat = S.local_catalog()
    cat["sources"][1]["text"] = cat["sources"][1]["text"].replace(
        "role: Principal engineer", "role: <b>Principal</b> engineer ](javascript:x) https://evil.example")
    html = cat["sources"][0]["text"].replace('"keywords": "local-first, sync, CRDT"',
                                             '"keywords": "local-first, sync, ![p](https://evil.example/p.png)"')
    cat["sources"][0]["text"] = html
    packet, docs = conference(catalog=cat)
    assert research.verify(packet, docs, "conference") == []
    for name, text in packet.outputs.items():
        assert render.inert_issues(text) == [], name
        for bad in ("<b>", "](", "![", "https://", "javascript:"):
            assert bad not in text, (name, bad)


def test_role_casing_is_kept_when_lowercasing_would_change_an_acronym():
    cat = S.local_catalog()
    cat["sources"][1]["text"] = cat["sources"][1]["text"].replace("role: Principal engineer", "role: CTO")
    packet, _ = conference(catalog=cat)
    assert "as a CTO at Tidewater Labs" in packet.outputs["intro1"]


def test_draft_packet_records_contain_no_goal_text_in_values():
    packet, _ = conference()
    for d in packet.drafts:
        assert all(S.GOAL_CANARY not in v for v in d["values"])
        assert set(d) >= {"session", "title", "topics", "values", "greeting"}


def test_tampered_basis_with_a_foreign_citation_is_rejected():
    def foreign(p, d):
        b = p.basis["h1"]
        p.basis["h1"] = tuple((g, k, ("C999",)) for g, k, _ in b)
    assert "choice:weak_basis" in _tamper(foreign)

    def wrong_field(p, d):
        loc = next(c for c, x in p.citations.items() if x.field == "start")
        p.basis["h1"] = tuple((g, k, (loc,)) for g, k, _ in p.basis["h1"])
    assert "choice:weak_basis" in _tamper(wrong_field)
