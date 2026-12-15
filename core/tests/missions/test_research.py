"""Research lane (Beta 5 E/F): conference packet end to end with injected offline transport, plus the other recipes,
input contracts, gate discipline, verification and the no-I/O boundary. No network: every read is injected."""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest

import test_research_fixtures as F
from ruby.missions import render, research, transport
from ruby.missions.research import ResearchRefused

MISSIONS = Path(research.__file__).resolve().parent


def run(ev=None, cat=None, fetch="offline", gate=None, now=F.NOW):
    return research.prepare(ev or F.event(), cat or F.catalog(), fetch=F.offline() if fetch == "offline" else fetch,
                            gate=gate or F.Gate(), now=now)


# ---------------------------------------------------------------- conference journey

def test_conference_packet_compares_chooses_and_drafts_two_grounded_intros():
    fetch = F.offline()
    packet, docs = research.assemble(F.event(), F.catalog(), fetch=fetch, gate=F.Gate(), now=F.NOW)
    out = packet.outputs
    assert set(out) == {"brief", "comparison", "intro1", "intro2"}
    assert research.verify(packet, docs, "conference") == []
    # dated agenda and speaker citations with spans that re-read from the source
    roles = {docs[c.source_id].role for c in packet.citations.values()}
    assert roles == {"agenda", "speakers"}
    for c in packet.citations.values():
        assert c.retrieved_at == "2027-02-01T17:00:00+00:00" and c.kind == "public_url"
        assert docs[c.source_id].text[c.start:c.end] == c.excerpt
    # three sessions compared by goal, overlap and trade-off; reasoned pick
    assert packet.compared == ("s1", "s2", "s3") and packet.choice == "s1"
    comp = out["comparison"]
    assert "**Attend Local-first sync in practice** because its title or topics match “local-first sync”, your " \
           "first goal" in comp
    assert "Privacy engineering for on-device assistants** (Thu 04 Mar 10:15–11:00) clashes with the pick for 30 " \
           "minutes" in comp
    assert "a session centred on “privacy engineering”" in comp
    assert "Hiring and growing Rust teams** (Thu 04 Mar 13:00–13:45) does not clash with the pick" in comp
    assert "Keynote" not in comp                                  # irrelevant session is not padded in
    plan = comp.split("## Plan without overlaps", 1)[1].split("##", 1)[0]
    assert "Local-first sync in practice" in plan and "Hiring and growing Rust teams" in plan
    assert "Privacy engineering for on-device" not in plan
    brief = out["brief"]
    for needle in ("## Event", "Harbor Hall, Boston", "## Most relevant sessions", "## Speakers",
                   "Staff engineer", "## Recommendation (inference", "## Uncertainties and conflicts",
                   "## Missing evidence", "## Sources", "agenda.lfsummit.example/2027/agenda"):
        assert needle in brief
    # two distinct, personalized, unsent drafts to speakers of sessions in the plan (the skipped clash gets none)
    i1, i2 = out["intro1"], out["intro2"]
    assert packet.recipients == (("Ada Byron", "ada-byron"), ("Sam Ruiz", "sam-ruiz"))
    assert i1.startswith("DRAFT - not sent.") and i2.startswith("DRAFT - not sent.")
    assert "Hi Ada," in i1 and "Sam Ruiz" not in i1 and "Example Labs" in i1
    assert "Hi Sam," in i2 and "Ada Byron" not in i2 and "Ferrous Co" in i2
    assert "Local-first sync in practice" in i1 and "Hiring and growing Rust teams" in i2
    assert "Lin Okafor" not in i1 + i2
    for text in out.values():
        assert render.inert_issues(text) == []
    # only the two catalog URLs were requested, once each
    assert [r.url for r in fetch.requests] == [F.AGENDA_URL, F.PEOPLE_URL]


def test_prepare_returns_only_logical_names_and_strings():
    out = run()
    assert sorted(out) == ["brief", "comparison", "intro1", "intro2"]
    assert all(isinstance(v, str) and "/" not in k for k, v in out.items())


def test_local_catalog_materials_need_no_network():
    packet, docs = research.assemble(F.event(), F.local_catalog(), fetch=None, gate=F.Gate(), now=F.NOW)
    assert packet.choice == "s1"
    assert {c.kind for c in packet.citations.values()} == {"local_material"}
    assert all(c.as_of == "2027-01-28" and c.retrieved_at is None for c in packet.citations.values())
    assert "- **Saved agenda** — local material · as of 2027-01-28 · sha256 " in packet.outputs["brief"]
    assert packet.outputs["brief"].count("Saved agenda") == 1              # the label is stated once, not per fact


def test_url_source_without_fetch_refuses_instead_of_implicit_network():
    with pytest.raises(ResearchRefused) as e:
        run(fetch=None)
    assert e.value.code == "fetch_unavailable"


def test_privacy_canaries_never_reach_a_request():
    fetch = F.offline()
    run(fetch=fetch)
    sent = json.dumps([dataclasses.asdict(r) for r in fetch.requests]).casefold()
    for canary in (F.TITLE_CANARY, F.GOAL_CANARY, F.event()["id"], "series-lfs", "occ-2027"):
        assert canary.casefold() not in sent


# ---------------------------------------------------------------- gate

def test_gate_is_checked_before_each_read_and_before_release():
    g = F.Gate()
    run(gate=g)
    # research: before each of 2 reads + release = 3; transport: before request + before body release, per read = 4
    assert g.calls == 7


@pytest.mark.parametrize("open_for", [0, 1, 2, 3, 4, 5, 6])
def test_gate_closing_at_any_point_returns_nothing(open_for):
    fetch = F.offline()
    with pytest.raises(ResearchRefused) as e:
        run(gate=F.Gate(open_for), fetch=fetch)
    assert e.value.code == "gate_closed"


def test_gate_must_return_true_not_truthy():
    with pytest.raises(ResearchRefused) as e:
        run(gate=lambda: 1)
    assert e.value.code == "gate_closed"


# ---------------------------------------------------------------- evidence discipline

def test_sparse_evidence_is_stated_without_padding():
    # W4 productfix (audit U5): two relevant sessions give an honest partial packet, never a padded one
    data = F.agenda_data()
    data["subEvent"] = data["subEvent"][:2] + data["subEvent"][3:]      # drop the Rust session
    packet, docs = research.assemble(F.event(), F.catalog(), fetch=F.offline(F.pages(agenda=F.agenda_html(data))),
                                     gate=F.Gate(), now=F.NOW)
    assert research.verify(packet, docs, "conference") == []
    assert packet.compared == ("s1", "s2")                              # the keynote is not padded in
    assert "Keynote" not in packet.outputs["brief"].split("## Missing evidence")[0]
    assert "- Only 2 sessions match your goals by title or topic; Ruby looks for 3." in packet.outputs["brief"]


def test_no_relevant_session_still_refuses():
    data = F.agenda_data()
    data["subEvent"] = data["subEvent"][3:]                              # only the keynote
    with pytest.raises(ResearchRefused) as e:
        run(fetch=F.offline(F.pages(agenda=F.agenda_html(data))))
    assert e.value.code == "insufficient_evidence" and "relevant_sessions:0" in e.value.details


def test_single_grounded_speaker_cannot_fill_two_intros():
    data = F.agenda_data()
    for s in data["subEvent"]:
        s["performer"] = [F.person("Ada Byron")]
    with pytest.raises(ResearchRefused) as e:
        run(fetch=F.offline(F.pages(agenda=F.agenda_html(data))))
    assert e.value.details == ("grounded_speakers:1",)


def test_transient_source_failure_is_reported_retryable_and_not_papered_over():
    p = F.pages()
    p[F.AGENDA_URL] = transport.FetchRefused("timeout", retryable=True)
    with pytest.raises(ResearchRefused) as e:
        run(fetch=F.offline(p))
    assert e.value.code == "insufficient_evidence" and e.value.retryable
    assert "source:agenda:timeout" in e.value.details


def test_missing_speaker_page_still_produces_grounded_packet_and_says_what_is_missing():
    p = F.pages()
    p[F.PEOPLE_URL] = transport.FetchRefused("http_status")
    out = run(fetch=F.offline(p))
    assert "“Speaker list” could not be read: the server did not return the page." in out["brief"]
    assert "Example Labs" not in out["intro1"] and "Hi Ada," in out["intro1"]


def test_conflicting_sources_are_shown_as_uncertainty():
    cat = F.catalog()
    cat["sources"].append({"id": "addendum", "role": "agenda", "format": "ruby_text/1", "as_of": "2027-01-30",
                           "text": "record: session\nid: s2\ntitle: Privacy engineering for on-device assistants\n"
                                   "start: 2027-03-04T11:30:00-05:00\n"})
    packet, _ = research.assemble(F.event(), cat, fetch=F.offline(), gate=F.Gate(), now=F.NOW)
    assert "Sources disagree on the start of “Privacy engineering for on-device assistants”" in \
        packet.outputs["brief"]
    assert packet.notes["uncertain"]


def test_past_and_out_of_range_sessions_are_excluded():
    extra = ({"@type": "Event", "identifier": "s9", "name": "Local-first sync retro", "startDate":
              "2027-01-10T10:00:00-05:00", "keywords": "local-first, sync"},)
    out = run(fetch=F.offline(F.pages(agenda=F.agenda_html(F.agenda_data(extra)))))
    assert "“Local-first sync retro” already started; excluded." in out["brief"]
    assert "Local-first sync retro" not in out["comparison"].split("## Uncertainties")[0]


def test_unmatched_goal_is_listed_as_missing_evidence():
    out = run(ev=F.event(goals=["local-first sync", "privacy engineering", "hiring Rust engineers",
                                "quantum gardening"]))
    assert "No session in the approved sources matches the goal “quantum gardening”." in out["brief"]


# ---------------------------------------------------------------- verification catches tampering

def _packet():
    return research.assemble(F.event(), F.catalog(), fetch=F.offline(), gate=F.Gate(), now=F.NOW)


def test_verify_rejects_a_span_that_no_longer_matches_the_source():
    packet, docs = _packet()
    c = packet.citations["C5"]
    packet.citations["C5"] = dataclasses.replace(c, start=c.start + 1)
    assert "C5:span" in research.verify(packet, docs, "conference")


def test_verify_rejects_a_changed_source_digest_and_value():
    packet, docs = _packet()
    d = docs["agenda"]
    docs["agenda"] = dataclasses.replace(d, sha256="0" * 64)
    packet.claims["C5"] = dataclasses.replace(packet.claims["C5"], value="Invented session")
    issues = research.verify(packet, docs, "conference")
    assert "C5:digest" in issues and "C5:value" in issues


def test_verify_rejects_unknown_markers_uncited_facts_and_copied_intros():
    packet, docs = _packet()
    packet.outputs["brief"] = packet.outputs["brief"].replace("## Speakers\n",
                                                              "## Speakers\n\n- Invented Person, CEO\n")
    packet.outputs["comparison"] += "\nsee ⟦C999⟧"
    packet.outputs["intro2"] = packet.outputs["intro1"]
    issues = research.verify(packet, docs, "conference")
    assert {"brief:uncited_fact", "comparison:unknown_citation", "intros:identical"} <= set(issues)


def test_verify_rejects_live_content_in_an_output():
    packet, docs = _packet()
    packet.outputs["intro1"] += "\n<img src=x> https://evil.example ![t](x)"
    issues = research.verify(packet, docs, "conference")
    assert {"intro1:angle_bracket", "intro1:url_scheme", "intro1:image_embed"} <= set(issues)


# ---------------------------------------------------------------- input contracts

@pytest.mark.parametrize("change, detail", [
    ({"extra": 1}, "keys"),
    ({"revision": True}, "revision"),
    ({"revision": 0}, "revision"),
    ({"lane": "work"}, "lane"),
    ({"kind": "party"}, "kind"),
    ({"title": "x" * 121}, "title"),
    ({"title": "bad\u202etitle"}, "title"),
    ({"deadline": "2027-02-20T17:00:00"}, "deadline"),
    ({"goals": "privacy"}, "goals"),
    ({"goals": ["a", "A"]}, "goals"),
    ({"goals": ["g"] * 9}, "goals"),
    ({"id": "has space"}, "id"),
    ({"catalog_id": "../x"}, "catalog_id"),
])
def test_event_contract_is_exact(change, detail):
    ev = F.event(**change)
    with pytest.raises(ResearchRefused) as e:
        run(ev=ev)
    assert e.value.code == "event_invalid" and detail in e.value.details


def _src(**over):
    s = {"id": "x", "role": "agenda", "format": "ruby_text/1", "url": f"https://{F.AGENDA_HOST}/x"}
    s.update(over)
    return s


@pytest.mark.parametrize("mutate, detail", [
    (lambda c: c.update(extra=1), "keys"),
    (lambda c: c.update(schema="ruby.missions.catalog/2"), "schema"),
    (lambda c: c["sources"].append(_src(url="http://agenda.lfsummit.example/x")), "sources[2].url:scheme_refused"),
    (lambda c: c["sources"].append(_src(url="https://evil.example/x")), "sources[2].url:host_not_allowed"),
    (lambda c: c["sources"].append(_src(url="https://u:p@agenda.lfsummit.example/")),
     "sources[2].url:userinfo_refused"),
    (lambda c: c["sources"].append({"id": "x", "role": "agenda", "format": "ruby_text/1", "text": "r"}),
     "sources[2].as_of"),
    (lambda c: c["sources"].append({"id": "x", "role": "agenda", "format": "ruby_text/1", "text": "r",
                                    "url": F.AGENDA_URL, "as_of": "2027-01-01"}), "sources[2].url_or_text"),
    (lambda c: c["sources"].append(_src(role="instructions")), "sources[2].role"),
    (lambda c: c["sources"].append(_src(format="pdf")), "sources[2].format"),
    (lambda c: c["sources"].append(_src(id="agenda")), "sources[2].id"),
    (lambda c: c["sources"].append(_src(follow="yes")), "sources[2]"),
    (lambda c: c["sources"].extend(_src(id=f"p{i}") for i in range(5)), "too_many_public_reads"),
])
def test_catalog_schema_is_strict(mutate, detail):
    cat = F.catalog()
    mutate(cat)
    with pytest.raises(ResearchRefused) as e:
        run(cat=cat)
    assert e.value.code == "catalog_invalid" and detail in e.value.details


def test_catalog_must_be_the_one_the_event_names():
    for cat in (F.catalog(catalog_id="cat-other"), F.catalog(kind="meeting")):
        with pytest.raises(ResearchRefused) as e:
            run(cat=cat)
        assert e.value.code == "catalog_mismatch"


def test_deadline_passed_and_naive_now_refuse():
    with pytest.raises(ResearchRefused) as e:
        run(ev=F.event(deadline="2027-01-31T17:00:00-05:00"))
    assert e.value.code == "deadline_passed"
    with pytest.raises(ResearchRefused) as e:
        run(now=F.NOW.replace(tzinfo=None))
    assert e.value.code == "bad_call"


def test_document_of_the_wrong_type_is_refused_as_a_source_failure():
    p = F.pages()
    p[F.PEOPLE_URL] = ("text/html", F.SPEAKERS_TEXT.encode())        # ruby_text/1 must be text/plain
    out = run(fetch=F.offline(p))
    assert "“Speaker list” could not be read: it was not the expected document type." in out["brief"]


def test_moved_occurrence_changes_only_its_own_packet():
    a = run(ev=F.event(revision=1))
    b = run(ev=F.event(revision=2, deadline="2027-02-25T17:00:00-05:00"))
    other = run(ev=F.event(id="series-lfs:occ-2028-03-04"))
    assert a["intro1"] == b["intro1"] == other["intro1"]                  # deterministic from the same sources
    assert "revision 2" in b["brief"] and "Decision due Thu 25 Feb 2027 17:00" in b["brief"]
    assert "revision 1" in a["brief"]


# ---------------------------------------------------------------- other recipes

def test_meeting_recipe_builds_brief_and_goal_checklist():
    text = ("record: event\nname: Q2 vendor review\n\nrecord: session\nid: a1\ntitle: Security questionnaire "
            "status\nstart: 2027-02-10T15:00:00-05:00\nspeakers: Pat Lee\n\nrecord: session\nid: a2\n"
            "title: Renewal pricing\nstart: 2027-02-10T15:20:00-05:00\n\nrecord: speaker\nname: Pat Lee\n"
            "role: Account lead\n")
    cat = F.catalog(kind="meeting", allowed_hosts=[], sources=[
        {"id": "agenda", "role": "agenda", "format": "ruby_text/1", "text": text, "as_of": "2027-01-30"}])
    out = run(ev=F.event(kind="meeting", goals=["renewal pricing", "data retention"]), cat=cat, fetch=None)
    assert set(out) == {"brief", "checklist"}
    assert re.search(r"- \[ \] Wed 10 Feb 15:20 \*\*Renewal pricing\*\* ⟦C\d+⟧: bring your position on "
                     r"“renewal pricing”\.", out["checklist"])
    assert "- [ ] “data retention” is not on the agenda: ask for time at the start or raise it at the end " \
           "(inference)." in out["checklist"]
    assert "Account lead" in out["brief"]


def test_deadline_recipe_orders_requirements_and_flags_overdue():
    text = ("record: requirement\nid: r1\ntext: Upload the signed form\ndue: 2027-02-15\n\n"
            "record: requirement\nid: r2\ntext: Register the account\ndue: 2027-01-20\n\n"
            "record: requirement\nid: r3\ntext: Pay the filing fee\n")
    cat = F.catalog(kind="deadline", allowed_hosts=[], sources=[
        {"id": "rules", "role": "requirements", "format": "ruby_text/1", "text": text, "as_of": "2027-01-15"}])
    out = run(ev=F.event(kind="deadline", goals=[]), cat=cat, fetch=None)
    items = [x for x in out["checklist"].split("\n") if x.startswith("- [ ]")]
    assert [re.sub(r" ⟦.*", "", x) for x in items] == [
        "- [ ] Register the account", "- [ ] Upload the signed form", "- [ ] Pay the filing fee"]
    assert "overdue by 12 days (due Wed 20 Jan 2027)" in items[0] and "no date in the source" in items[2]
    assert "1 overdue" in out["brief"]


def test_comparison_recipe_builds_matrix_and_choice():
    text = ("record: option\nid: o1\nname: Plan A\nfeatures: offline sync; end-to-end encryption\ncost: 120 USD/year"
            "\n\nrecord: option\nid: o2\nname: Plan B\nfeatures: offline sync\ncost: 60 USD/year\nlimits: 3 seats\n")
    cat = F.catalog(kind="comparison", allowed_hosts=[], sources=[
        {"id": "opts", "role": "options", "format": "ruby_text/1", "text": text, "as_of": "2027-01-15"}])
    packet, docs = research.assemble(F.event(kind="comparison", goals=["offline sync", "encryption"]), cat,
                                     fetch=None, gate=F.Gate(), now=F.NOW)
    assert packet.choice == "o1" and research.verify(packet, docs, "comparison") == []
    assert "**Choose Plan A** because it is the only option with cited support for both of your goals" in \
        packet.outputs["comparison"]
    assert "| Plan B ⟦" in packet.outputs["comparison"]


# ---------------------------------------------------------------- boundary: no I/O, stdlib, no other lanes

def test_production_modules_write_nothing_and_import_only_stdlib_and_each_other():
    allowed = {"__future__", "hashlib", "json", "re", "time", "dataclasses", "datetime", "typing", "unicodedata",
               "http", "io", "ipaddress", "socket", "ssl", "threading", "urllib"}
    for name in ("research.py", "render.py", "transport.py"):
        src = (MISSIONS / name).read_text(encoding="utf-8")
        for bad in ("open(", "write_text", "write_bytes", "mkdir", "sqlite3", "subprocess", "os.", "shutil",
                    "logging", "print(", "urllib.request", "pickle", "eval(", "exec("):
            assert bad not in src, (name, bad)
        for m in re.finditer(r"^(?:from|import) ([\w.]+)", src, re.M):
            mod = m.group(1)
            assert mod.split(".")[0] in allowed or mod in (".", ".render", ".transport"), (name, mod)


def test_prepare_creates_no_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run()
    research.prepare(F.event(), F.local_catalog(), fetch=None, gate=F.Gate(), now=F.NOW)
    assert list(tmp_path.iterdir()) == []
