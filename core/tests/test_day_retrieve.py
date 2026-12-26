"""Focused deterministic checks for ruby.day_retrieve.links (synthetic, fictional titles only)."""
import copy
import random

import pytest

from ruby.day_retrieve import links

NOW = 1_800_000_000
H = 3600


def task(id, title, start=NOW - 2 * H, end=NOW + 6 * H, status="open", minutes=30, rev=1):
    return {"id": id, "kind": "task", "title": title, "status": status, "start": start, "end": end,
            "minutes": minutes, "rev": rev, "owner": "own_a"}


def event(id, title, start=NOW + 4 * H, end=NOW + 5 * H, status="active", rev=1):
    return {"id": id, "kind": "event", "title": title, "status": status, "start": start, "end": end,
            "minutes": 0, "rev": rev, "owner": "own_a"}


def other(id, kind, title, status):
    minutes = 60 if kind == "resource" else 0
    return {"id": id, "kind": kind, "title": title, "status": status, "start": NOW - H, "end": NOW + 9 * H,
            "minutes": minutes, "rev": 1, "owner": "own_a"}


def snap(*items):
    return {"now": NOW, "until": NOW + 12 * H, "items": list(items)}


def test_exact_reference_code_links_despite_different_wording():
    s = snap(task("t1", "Collect receipts for KX-4471"), event("e1", "Kestrel walkthrough kx4471"),
             event("e2", "Lunch with Ferro"))
    assert links(s) == {"t1": {"reason": "reference", "event": "e1"}}


def test_ordinary_titles_link_by_two_distinguishing_terms_with_timing():
    s = snap(task("t1", "Prepare slides for Orlov greenhouse budget"),
             event("e1", "Orlov greenhouse budget review"), event("e2", "Dentist checkup"))
    assert links(s) == {"t1": {"reason": "similarity", "event": "e1"}}


def test_single_shared_term_abstains():
    s = snap(task("t1", "Prepare Orlov slides"), event("e1", "Orlov dinner"))
    assert links(s) == {"t1": {"reason": "none", "event": None}}


def test_generic_words_do_not_count():
    s = snap(task("t1", "Prepare notes for the weekly team sync meeting"),
             event("e1", "Weekly team sync meeting"))
    assert links(s) == {"t1": {"reason": "none", "event": None}}


def test_wrong_time_event_is_not_linked_and_right_occurrence_is_chosen():
    later = event("e_late", "Orlov greenhouse budget review", start=NOW + 30 * H, end=NOW + 31 * H)
    assert links(snap(task("t1", "Orlov greenhouse budget figures"), later)) == \
        {"t1": {"reason": "none", "event": None}}
    right = event("e_now", "Orlov greenhouse budget review")
    assert links(snap(task("t1", "Orlov greenhouse budget figures"), later, right)) == \
        {"t1": {"reason": "similarity", "event": "e_now"}}


def test_two_occurrences_in_window_tie_is_ambiguous():
    s = snap(task("t1", "Orlov greenhouse budget figures", end=NOW + 10 * H),
             event("e1", "Orlov greenhouse budget review"),
             event("e2", "Orlov greenhouse budget review", start=NOW + 8 * H, end=NOW + 9 * H))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}}


def test_strict_superset_of_shared_terms_wins_over_weaker_candidate():
    s = snap(task("t1", "Orlov greenhouse budget irrigation figures"),
             event("e1", "Orlov greenhouse budget irrigation review"),
             event("e2", "Orlov greenhouse tour", start=NOW + 2 * H, end=NOW + 3 * H))
    assert links(s) == {"t1": {"reason": "similarity", "event": "e1"}}


def test_competing_code_vetoes_lexical_match():
    s = snap(task("t1", "Fix KX-4471 Orlov greenhouse leak"), event("e1", "KX-4472 Orlov greenhouse leak triage"))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}}


def test_shared_code_at_wrong_time_is_ambiguous_not_linked():
    s = snap(task("t1", "Collect receipts for KX-4471"),
             event("e1", "KX-4471 walkthrough", start=NOW + 40 * H, end=NOW + 41 * H))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}}


def test_code_shared_by_two_timely_events_is_ambiguous():
    s = snap(task("t1", "Collect receipts for KX-4471"), event("e1", "KX-4471 walkthrough"),
             event("e2", "KX-4471 debrief", start=NOW + H, end=NOW + 2 * H))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}}


def test_one_event_reused_across_repeated_tasks_abstains_for_all():
    s = snap(task("t1", "Send Orlov greenhouse budget figures"),
             task("t2", "Send Orlov greenhouse budget figures", start=NOW - 30 * H, end=NOW - 20 * H + 30 * H),
             event("e1", "Orlov greenhouse budget review"))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}, "t2": {"reason": "ambiguous", "event": None}}


def test_sole_reference_claimant_keeps_event_over_similarity_claimant():
    s = snap(task("t1", "Collect KX-4471 Orlov greenhouse receipts"),
             task("t2", "Orlov greenhouse receipts photos"),
             event("e1", "KX-4471 Orlov greenhouse receipts"))
    assert links(s) == {"t1": {"reason": "reference", "event": "e1"}, "t2": {"reason": "ambiguous", "event": None}}


def test_eligibility_includes_overdue_and_excludes_future_done_dropped():
    s = snap(task("t_over", "Orlov greenhouse budget figures", start=NOW - 9 * H, end=NOW - H),
             task("t_future", "Orlov greenhouse budget figures", start=NOW + H),
             task("t_done", "Vintner Pell contract", status="done"),
             task("t_drop", "Vintner Pell contract", status="dropped"),
             event("e1", "Orlov greenhouse budget review", start=NOW - 3 * H, end=NOW - 2 * H))
    out = links(s)
    assert set(out) == {"t_over"}


def test_future_repeated_open_task_still_blocks_reuse():
    s = snap(task("t1", "Send Orlov greenhouse budget figures", end=NOW + 8 * H),
             task("t2", "Send Orlov greenhouse budget figures", start=NOW + 3 * H, end=NOW + 8 * H),
             event("e1", "Orlov greenhouse budget review"))
    assert links(s) == {"t1": {"reason": "ambiguous", "event": None}}


def test_cancelled_event_is_returned_as_evidence():
    s = snap(task("t1", "Orlov greenhouse budget figures"),
             event("e1", "Orlov greenhouse budget review", status="cancelled"))
    assert links(s) == {"t1": {"reason": "similarity", "event": "e1"}}


def test_time_and_date_tokens_are_not_reference_codes():
    s = snap(task("t1", "Call at 10am Jan5 about lease"), event("e1", "Standup 10am Jan5"))
    assert links(s) == {"t1": {"reason": "none", "event": None}}


def test_interests_and_resources_are_never_linked():
    s = snap(task("t1", "Orlov greenhouse budget figures"),
             other("i1", "interest", "Orlov greenhouse budget", "explicit"),
             other("r1", "resource", "Orlov greenhouse budget template", "available"))
    assert links(s) == {"t1": {"reason": "none", "event": None}}


def test_input_order_independent_unmutated_and_no_text_returned():
    items = [task("t1", "Collect receipts for KX-4471"), task("t2", "Orlov greenhouse budget figures"),
             task("t3", "Water ferns"), event("e1", "KX-4471 walkthrough"),
             event("e2", "Orlov greenhouse budget review", start=NOW + H, end=NOW + 2 * H),
             event("e3", "Ferro birthday"), other("i1", "interest", "Pottery glazing", "explicit")]
    base = snap(*items)
    frozen = copy.deepcopy(base)
    expected = links(base)
    assert base == frozen
    rng = random.Random(1226)
    for _ in range(20):
        shuffled = items[:]
        rng.shuffle(shuffled)
        assert links(snap(*shuffled)) == expected
    assert expected == {"t1": {"reason": "reference", "event": "e1"},
                        "t2": {"reason": "similarity", "event": "e2"},
                        "t3": {"reason": "none", "event": None}}
    titles = {i["title"] for i in items}
    for v in expected.values():
        assert v["event"] not in titles and v["reason"] not in titles


@pytest.mark.parametrize("bad", [
    {"now": NOW, "until": NOW + 90_000, "items": []},
    {"now": NOW, "until": NOW + H, "items": [task("t%d" % i, "x") for i in range(65)]},
    {"now": NOW, "until": NOW + H},
    {"now": NOW, "until": NOW + H, "items": [task("t1", "a"), event("t1", "b")]},
])
def test_out_of_contract_snapshot_is_rejected(bad):
    with pytest.raises(ValueError):
        links(bad)

@pytest.mark.parametrize('when',['10am-noon','noon-1pm','9am-ish','fri-2pm','mon-10am','2pm-EST','2026-W52','FY26-Q3','2pm-3pm','9am-5pm','14h30','2026-12-26T09:30:00Z','10:30am-11:30am','1h30m','9a-5p','2pmEST','2026-12-26T09:30:00.123Z'])
def test_time_not_reference(when):
    items = [task('t','Orlov greenhouse budget figures '+when),event('e','Dentist '+when),
             event('b','Orlov greenhouse budget review')]
    assert links(dict(now=NOW,until=NOW+8*H,items=items))['t']=={'reason':'similarity','event':'b'}

@pytest.mark.parametrize('code,other',[('INV-77-Q3','INV-78-Q3'),('KX-4471-v2','KX-4471-v3'),('H1-B','H1-C'),('#4471-2','#4471-3')])
def test_keep_compound_identity(code,other):
    items = [task('t','Orlov greenhouse invoice '+code),event('a','Vendor call '+code),
             event('b','Orlov greenhouse invoice '+other)]
    assert links(dict(now=NOW,until=NOW+8*H,items=items))['t']=={'reason':'reference','event':'a'}
