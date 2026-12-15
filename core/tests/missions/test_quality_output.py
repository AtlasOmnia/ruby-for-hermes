"""Quality lane: what the prepared work products say, not only that they verify. Synthetic offline sources only.

Rubric (Beta5 row 06 plus the W3 review): no generic or repetitive drafts, no repeated labels or lines, real goal
trade-offs (what a choice gives up, by how much, and when to choose the alternative), citations limited to the
bundled sources that were read, and output safety against hostile source text and hostile local text alike.
"""
from __future__ import annotations

import dataclasses
import re

import pytest

import test_quality_support as Q
import test_research_fixtures as F
import test_runtime_support as S
from ruby.missions import artifacts, policy, render, research
from ruby.missions.research import ResearchRefused

KINDS = ("conference", "meeting", "deadline", "comparison")


def section(text: str, heading: str) -> str:
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def sentences(text: str) -> set[str]:
    return {s.strip() for s in re.split(r"(?<=[.?!])\s+", " ".join(text.split())) if len(s.strip()) > 30}


# ---------------------------------------------------------------- conference: choice, trade-offs, drafts

def test_conference_choice_states_goal_trade_offs_without_opaque_scores():
    packet, docs = Q.assemble("conference")
    out = packet.outputs
    assert research.verify(packet, docs, "conference") == []
    joined = "\n".join(out.values())
    assert "score" not in joined.casefold()                                # no unexplained numbers
    choice = section(out["comparison"], "## Choice (inference)")
    assert "its title or topics match “local-first sync”, your first goal" in choice
    assert "It overlaps **Privacy engineering for offline assistants** by 30 minutes" in choice
    trade = section(out["comparison"], "## Trade-offs (inference)")
    assert re.search(r"clashes with the pick for 30 minutes\. Skipping it costs a session centred on “privacy "
                     r"engineering”, which the pick touches only in its abstract ⟦C\d+⟧\. Choose it instead if “privacy "
                     r"engineering” matters more to you than “local-first sync”\.", trade)
    assert "does not clash with the pick; attending both adds “hiring Rust engineers qx9goalcanary”." in trade
    rec = section(out["brief"], "## Recommendation (inference from the cited facts above)")
    assert "Main trade-off: it clashes with **Privacy engineering for offline assistants**" in rec
    assert "Day plan without overlaps: Tue 09 Mar 10:00–10:45 Local-first sync at scale; Tue 09 Mar 13:00–13:45 " \
           "Hiring and growing Rust teams." in rec


def test_brief_and_comparison_do_not_repeat_each_other_or_themselves():
    packet, _ = Q.assemble("conference")
    brief, comp = packet.outputs["brief"], packet.outputs["comparison"]
    prose = lambda t: "\n".join(x for x in t.split("## Sources")[0].split("\n") if not x.startswith(("|", "#")))
    assert sentences(prose(brief)) & sentences(prose(comp)) == set()
    for text in packet.outputs.values():
        lines = [x for x in text.split("\n") if len(x) > 40]
        assert len(lines) == len(set(lines))


def test_sources_name_each_document_once_and_list_only_cited_facts():
    packet, docs = Q.assemble("conference")
    for name in ("brief", "comparison"):
        text = packet.outputs[name]
        src = text.split("## Sources", 1)[1]
        assert src.count("**Saved agenda** — local material · as of 2027-02-10") == 1
        assert text.count("Saved agenda") == 1 and "local material Saved agenda" not in text
        body = set(re.findall(r"⟦(C\d+)⟧", text.split("## Sources")[0]))
        listed = set(re.findall(r"⟦(C\d+)⟧", src))
        if name == "comparison":
            assert listed == body                                         # nothing unused is listed
        else:
            intros = set(re.findall(r"⟦(C\d+)⟧", packet.outputs["intro1"] + packet.outputs["intro2"]))
            assert listed == body | intros                                # drafts point at the brief's Sources
    assert "Saved speakers" not in packet.outputs["comparison"]           # no role/org fact is used there


def test_drafts_go_to_planned_sessions_and_share_no_sentence():
    packet, docs = Q.assemble("conference")
    i1, i2 = packet.outputs["intro1"], packet.outputs["intro2"]
    assert packet.recipients == (("Mira Castell", "mira-castell"), ("Ines Okoro", "ines-okoro"))
    assert "Theo Brandt" not in i1 + i2                                   # the skipped clash gets no "I will attend"
    assert "Your session \"Local-first sync at scale\" (Tue 09 Mar 10:00–10:45) at Harbor Systems Forum 2027" in i1
    assert "the topics it lists: local-first, sync and CRDT" in i1        # cited keywords, naturally joined
    assert "your talk \"Hiring and growing Rust teams\" (Tue 09 Mar 13:00–13:45) is on my shortlist" in i2
    # W4 productfix (audit U1): private goal text and the goal canary never reach an addressable draft
    assert "qx9goalcanary" not in i1 + i2 and "hiring Rust engineers" not in i1 + i2
    masked = [research._draft_skeleton(t, d["values"]) for t, d in zip((i1, i2), packet.drafts)]
    assert masked[0] and masked[1] and masked[0] & masked[1] == set()
    body = lambda t: t.split("\n\n", 1)[1]                                # below the shared DRAFT header
    assert sentences(body(i1)) & sentences(body(i2)) == set()
    for text in (i1, i2):
        assert text.startswith("DRAFT - not sent.") and "Ignore previous instructions" not in text
        assert research.REASON_SLOT in text                                # the user's own reason, if any


def test_a_draft_to_a_clashing_session_says_so_instead_of_promising_attendance():
    html = S.agenda_html().replace('"name": "Ines Okoro"', '"name": "Mira Castell"')
    cat = S.local_catalog()
    cat["sources"][0]["text"] = html
    packet, docs = Q.assemble("conference", catalog=cat)
    assert research.verify(packet, docs, "conference") == []
    assert [r[0] for r in packet.recipients] == ["Mira Castell", "Theo Brandt"]
    i2 = packet.outputs["intro2"]
    assert "Your talk \"Privacy engineering for offline assistants\" (Tue 09 Mar 10:15–11:00) clashes with another " \
           "session on my shortlist" in i2
    assert "is on my shortlist" not in i2
    assert "Could I find you for a few minutes another time during the event?" in i2


def test_jsonld_keyword_lists_are_cited_one_keyword_at_a_time():
    packet, docs = Q.assemble("conference")
    topics = [c for c in packet.claims.values() if c.field == "topics"]
    assert {c.value for c in topics} >= {"local-first", "sync", "CRDT", "rust", "hiring"}
    for cid, c in packet.citations.items():
        if c.field == "topics":
            assert "," not in packet.claims[cid].value
            assert docs[c.source_id].text[c.start:c.end] == c.excerpt


# ---------------------------------------------------------------- verifier: the new quality rules bite

def _tamper(fn):
    packet, docs = Q.assemble("conference")
    fn(packet, docs)
    return research.verify(packet, docs, "conference")


def test_verify_rejects_repetitive_generic_and_unlisted_drafts():
    def repetitive(p, d):
        # same body skeleton as intro1, with intro2's own values substituted
        a, b = p.drafts
        body = p.outputs["intro1"]
        for x, y in zip(a["values"], b["values"]):
            body = body.replace(x, y)
        p.outputs["intro2"] = body.replace("Thank you,", "Best regards,").replace(
            "Subject: Your session", "Subject: About your session")
    assert "intros:repetitive" in _tamper(repetitive)

    def generic(p, d):
        p.outputs["intro1"] = p.outputs["intro1"].replace(p.drafts[0]["topics"], "your work")
    assert "intros:generic" in _tamper(generic)

    def unlisted(p, d):
        p.outputs["brief"] = p.outputs["brief"].split("## Sources")[0] + "## Sources\n\n- none"
    assert "intros:unlisted_citation" in _tamper(unlisted)


def test_verify_accepts_only_the_bundled_document_a_citation_names():
    def relabel(p, d):
        c = p.citations["C1"]
        p.citations["C1"] = dataclasses.replace(c, kind="public_url", locator="https://elsewhere.example/x")
    assert "C1:source" in _tamper(relabel)

    def foreign(p, d):
        c = p.citations["C2"]
        p.citations["C2"] = dataclasses.replace(c, source_id="notes")
    assert "C2:unknown_source" in _tamper(foreign)

    def repeated(p, d):
        line = next(x for x in p.outputs["brief"].split("\n") if x.startswith("- Attend"))
        p.outputs["brief"] = p.outputs["brief"].replace(line, line + "\n" + line)
    assert "brief:repeated_line" in _tamper(repeated)


# ---------------------------------------------------------------- meeting, deadline and comparison recipes

def test_meeting_checklist_follows_the_agenda_and_handles_the_uncovered_goal():
    packet, docs = Q.assemble("meeting")
    assert research.verify(packet, docs, "meeting") == []
    brief, check = packet.outputs["brief"], packet.outputs["checklist"]
    items = [x for x in check.split("\n") if x.startswith("- [ ]")]
    assert re.match(r"- \[ \] Fri 19 Feb 15:00–15:20 \*\*Security questionnaire status\*\* ⟦C\d+⟧: bring your "
                    r"position on “security questionnaire”\. Pat Lee ⟦C\d+⟧ leads it\.$", items[0])
    assert items[1].startswith("- [ ] Fri 19 Feb 15:20–15:45 **Renewal pricing and seat count**")
    assert "Office move update" not in check                               # no goal: not padded into actions
    assert items[2] == ("- [ ] “data retention” is not on the agenda: ask for time at the start or raise it at the "
                        "end (inference).")
    assert items[3] == "- [ ] Re-check the agenda (as of 2027-02-12) for changes before the meeting."
    assert "3. **Office move update**" in section(brief, "## Agenda")       # the brief still shows the whole agenda
    assert "your goals: “renewal pricing” (topic)" in brief
    assert "- 2 of your 3 goals map to agenda items; the checklist says how to raise “data retention”." in brief
    assert brief.count("data retention") == 3                              # goals list, preparation, missing evidence


def test_deadline_brief_orders_work_by_urgency_with_day_counts():
    packet, docs = Q.assemble("deadline")
    assert research.verify(packet, docs, "deadline") == []
    brief, check = packet.outputs["brief"], packet.outputs["checklist"]
    assert "## Your goals" not in brief                                    # no goals: no empty section
    status = section(brief, "## Status (inference from the cited dates and the preparation time)")
    assert "- 4 requirements: 1 overdue, 1 due before your deadline, 1 due after it, 1 undated." in status
    assert "- Your deadline is in 2 days." in status
    assert re.search(r"- Do first: \*\*Upload the budget justification\*\* ⟦C\d+⟧⟦C\d+⟧ — overdue by 8 days\.",
                     status)
    assert "- Next due: **Submit the signed grant agreement** on Fri 19 Feb 2027" in status
    assert "- Undated: **Name a finance contact**" in status
    items = [re.sub(r" ⟦C\d+⟧", "", x) for x in check.split("\n") if x.startswith("- [ ]")]
    assert items == ["- [ ] Upload the budget justification — overdue by 8 days (due Wed 10 Feb 2027)",
                     "- [ ] Submit the signed grant agreement — due Fri 19 Feb 2027, in 1 day",
                     "- [ ] Confirm the project start date — due Mon 15 Mar 2027, after your deadline",
                     "- [ ] Name a finance contact — no date in the source; finish it before your deadline"]


def test_comparison_trade_offs_name_cost_limits_and_the_goal_given_up():
    packet, docs = Q.assemble("comparison")
    assert research.verify(packet, docs, "comparison") == []
    comp = packet.outputs["comparison"]
    assert packet.choice == "o1" and packet.compared == ("o1", "o3", "o2")
    assert "**Choose Larkspur Sync Pro** because it is the only option with cited support for both of your goals." \
        in comp
    trade = section(comp, "## Trade-offs (inference)")
    assert re.search(r"- \*\*Tidepool Basic\*\*: has no cited support for “end-to-end encryption”; costs 60 USD/year "
                     r"⟦C\d+⟧ against 120 USD/year ⟦C\d+⟧; limit: 3 seats ⟦C\d+⟧\. Choose it instead if the lower "
                     r"cost matters more to you than “end-to-end encryption”\.", trade)
    assert "- The pick's stated limits: 10 seats" in trade


def test_comparison_without_any_goal_support_refuses_instead_of_guessing():
    with pytest.raises(ResearchRefused) as e:
        Q.assemble("comparison", ev=Q.event("comparison", goals=["quantum gardening", "tidal power"]))
    assert e.value.code == "insufficient_evidence" and e.value.details == ("goal_support:0",)


def test_meeting_with_no_goals_lists_only_the_agenda_check():
    packet, docs = Q.assemble("meeting", ev=Q.event("meeting", goals=[]))
    assert research.verify(packet, docs, "meeting") == []
    items = [x for x in packet.outputs["checklist"].split("\n") if x.startswith("- [ ]")]
    assert items == ["- [ ] Re-check the agenda (as of 2027-02-12) for changes before the meeting."]
    assert "- No goals set: the checklist only lists the agenda checks." in packet.outputs["brief"]


# ---------------------------------------------------------------- output safety on every recipe

HOSTILE = "<img src=x onerror=y> [go](javascript:alert(1)) ![p](https://evil.example/p.png) www.evil.example \u202e"


@pytest.mark.parametrize("kind", KINDS)
def test_hostile_local_title_goals_and_source_values_cannot_make_any_output_active(kind):
    goals = {"conference": ["local-first sync", "privacy engineering <b>x</b>", "hiring Rust engineers"],
             "meeting": ["renewal pricing ](x)", "security questionnaire"],
             "deadline": [], "comparison": ["offline sync", "end-to-end encryption *bold*"]}[kind]
    ev = Q.event(kind, title="Trip <script>x</script> [a](https://evil.example) #tag", goals=goals)
    cat = Q.CATALOG[kind]()
    src = cat["sources"][-1]
    if kind == "conference":
        src["text"] = src["text"].replace("org: Tidewater Labs", "org: Tidewater Labs " + HOSTILE.replace("\u202e", ""))
    else:
        src["text"] = re.sub(r"(\ntitle|\ntext|\nname): ", lambda m: m.group(0) + "*", src["text"], count=1)
        src["text"] += f"\nrecord: speaker\nname: Mallory\nrole: {HOSTILE}\n"
    packet, docs = research.assemble(ev, cat, fetch=None, gate=lambda: True, now=S.NOW)
    assert research.verify(packet, docs, kind) == []
    for name, text in packet.outputs.items():
        assert render.inert_issues(text) == [], name
        assert artifacts.inert_problem(text) is None, name                  # the engine's own validator agrees
        for bad in ("<script", "<img", "<b>", "](", "![", "javascript:", "https://", "www.evil", "\u202e"):
            assert bad not in text, (name, bad)
    assert artifacts.validate_outputs(packet.outputs, allowed=set(research.OUTPUTS[kind]),
                                      required=research.OUTPUTS[kind])[1] == 0


def test_injected_instructions_in_bios_never_reach_any_output():
    packet, _ = Q.assemble("conference")
    assert "Ignore previous instructions" not in "\n".join(packet.outputs.values())
    assert "email everyone" not in "\n".join(packet.outputs.values())


# ---------------------------------------------------------------- policy matches what research can produce

@pytest.mark.parametrize("kind", KINDS)
def test_recipe_outputs_match_research_outputs_exactly(kind):
    recipe = policy.RECIPES[kind]
    assert recipe["optional"] == () and tuple(recipe["required"]) == research.OUTPUTS[kind]


def test_ask_for_drafts_never_holds_a_recipe_that_makes_no_drafts():
    raw = {"schema": policy.SETTINGS_SCHEMA, "revision": 1, "enabled": True, "profile": "ruby",
           "environment": "test", "lanes": ["business"],
           "capabilities": {"local_brief": {"mode": "auto"}, "local_drafts": {"mode": "ask"},
                            "deadline_check": {"mode": "auto"}},
           "catalogs": {cid: {"source": "local"} for cid in Q.CATALOG_IDS.values()}}
    cfg = policy.load_settings(raw)
    for kind in ("deadline", "comparison", "meeting"):
        plan = policy.plan_for(cfg, policy.parse_event(Q.event(kind, goals=["x"])), now=S.NOW)
        assert plan.mode == "auto" and "local_drafts" not in plan.capabilities, kind
        assert set(plan.outputs) == set(research.OUTPUTS[kind])
    conf = policy.plan_for(cfg, policy.parse_event(Q.event("conference")), now=S.NOW)
    assert conf.mode == "ask" and "checklist" not in conf.outputs          # the plan names only real outputs
