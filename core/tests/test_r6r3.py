"""R6 r3 -- review R2 (Ruby R6 r2) findings, closed in code. Probes L1-L3, T1-T3, H1 and R1 of that review
are reused here as regression tests (invented data, fakes only; nothing is sent anywhere).

Finding 1 (owner decision 2): a WORK calendar event's LOCATION never leaves. The model never sees it: every place field
of every WORK-lane record is stripped before any prompt serializes it (``validate.model_view`` in
``prompt.render_record``: tick, rhythm, day plan, bench). Defense in depth: ``work_location`` compares EVERY text with the
places of ALL WORK-lane records (exact tokens / phrases; acronyms case-sensitive; short names handled).
Finding 2 (owner decision 3): iMessage only is decided by what the MODEL SAW -- a prompt that rendered any WORK-lane /
local_only record or learned fact taints every text written from that call (tick offers + their fallback wordings,
rhythm messages, digest lines from saved snapshots); unknown taint = WORK (fail closed). Fixed texts keep the fallback.
Finding 3: a held tick nudge re-arms the wake gate, so the next tick asks again (no 3 h wait, no duplicate).
Finding 4: a safety stop during a user pause takes the pause's place and outlives it.
Finding 6: a held digest line gives its budget slot back. Finding 7: the onboarding line rides a delivered text only.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
from judge_helpers import cal, decision, mail, make_router, ready_script, task, travel, collectors
from send_helpers import Boom, FakeTelegram
from ruby import controls, digest, dream, paths, phone, prompt, safety, sender, store, tick, validate
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture: pilot mode + fake iMessage, Telegram fallback)
from test_tick_judge import T0  # Monday 2026-11-23 09:00 ET

EVENT = cal("L", "2026-11-23T09:45:00-05:00", lane="work", title="Corrective action review",
            location="Lakeside wing Room 214")
TRAVEL = travel("L", "2026-11-23T09:20:00-05:00", lane="work")           # the leave-by record of that WORK event
WORK_TASK = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
BODY = "Marisol Quintero in room 214 fell before the huddle; Dr. Okafor wants the form by 3 PM."
WORK_MAIL = mail(12, "Fall incident report", lane="work", body=BODY)
PERSONAL = task(1, "2026-11-23", title="Renew library card")
DENTIST = cal("P", "2026-11-23T16:00:00-05:00", title="Dentist checkup", location="Maple Dental Studio")
RECS = [EVENT, TRAVEL, WORK_TASK, WORK_MAIL, PERSONAL]


def _v(text, item, records=None):
    v = validate.validate(text, kind="offer", item=item, records=RECS if records is None else records,
                          lane_label="WORK")
    return (v.ok, v.rule)


def _q(data_dir, sql):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def _user_prompts(transport) -> str:
    return "\n".join(m["content"] for p in transport.posts() for m in p[2]["messages"] if m["role"] == "user")


# ---------------------------------------------------------------- finding 1: the model never sees a WORK place

def test_r3_model_view_strips_every_place_field_of_work_records_only():
    rec = dict(EVENT, address="12 Harbor View Rd", venue="Lakeside", geo={"lat": 1, "lon": 2})
    view = validate.model_view(rec)
    assert not set(validate.PLACE_FIELDS) & set(view) and view["title"] == "Corrective action review"
    assert rec["location"] == "Lakeside wing Room 214"                     # code keeps its own full copy
    assert validate.model_view(DENTIST) is DENTIST                          # other lanes unchanged
    assert validate.model_view(PERSONAL) is PERSONAL


def test_r3_tick_prompt_never_shows_a_work_event_place(pilot):
    pilot.set({"send": {"ok": "G1"}})
    r, transport, c = make_router(ready_script(decision("silent")))
    tick.run(now=T0, collectors=collectors({"calendar": [EVENT, DENTIST], "travel": [TRAVEL]}), judge_router=r,
             clock=c.monotonic, transport=Boom())
    user = _user_prompts(transport)
    assert "Corrective action review" in user
    assert "Lakeside" not in user and "214" not in user                     # neither the event nor its leave-by
    assert "Maple Dental Studio" in user                                    # a personal event keeps its place
    assert '"depart_by": "2026-11-23T09:20:00-05:00"' in user              # travel time still shown (code-computed)


def test_r3_rhythm_prompt_never_shows_a_work_event_place(data_dir, tmp_path, monkeypatch):
    from rhythm_helpers import Routed, rdoc, run as rrun, setup as rsetup
    rsetup(data_dir)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"ok": "G1"}})
    r = Routed(rhythm_docs=[rdoc("brief", [("cal:L", "Corrective action review at 9:45.")])])
    rrun(et(2026, 11, 23, 8, 0), {"calendar": [EVENT, DENTIST], "travel": [TRAVEL]}, r, Boom())
    user = r.rhythm_user()
    assert "Corrective action review" in user and "Lakeside" not in user and "214" not in user
    assert "Maple Dental Studio" in user


# ---------------------------------------------------------------- finding 1: the validator, every text (probe L1)

@pytest.mark.parametrize("text,item", [
    ("Corrective action review in the Lakeside wing, Room 214, at 9:45.", EVENT),       # the event itself
    ("Leave by 9:20 for the review in the Lakeside wing, Room 214.", TRAVEL),             # its leave-by record
    ("Submit the staffing grid before the 9:45 review in Lakeside wing Room 214.", WORK_TASK),
    ("Fall report: bring it to the 9:45 review in Lakeside wing Room 214.", WORK_MAIL),
    ("Renew the library card after the review in Lakeside wing Room 214.", PERSONAL),     # a personal item too
    ("Renew the library card, then head to Room 214.", PERSONAL),
    ("Lakeside first, then the library card.", PERSONAL),
], ids=["own_event", "leave_by", "other_work_task", "work_mail", "personal", "room_number", "place_word"])
def test_r3_l1_a_work_place_is_refused_in_every_text(text, item):
    assert _v(text, item) == (False, "work_location")


def test_r3_l1_without_the_place_every_text_passes():
    assert _v("Corrective action review at 9:45 AM.", EVENT) == (True, None)
    assert _v("Leave by 9:20 for the corrective action review.", TRAVEL) == (True, None)
    assert _v("Submit the staffing grid before the 9:45 review.", WORK_TASK) == (True, None)
    assert _v(BODY, WORK_MAIL, records=[WORK_MAIL, PERSONAL]) == (True, None)   # mail body may leave (owner decision 2)


@pytest.mark.parametrize("place,text", [
    ("ED", "Corrective action review in the ED at 9:45."),
    ("OR 2", "Corrective action review in OR 2 at 9:45."),
    ("4B", "Corrective action review on 4B at 9:45."),
    ("ICU", "Corrective action review in the ICU at 9:45."),
    ("5 West", "Corrective action review on 5 West at 9:45."),
    ("Meeting Room", "Corrective action review in the meeting room at 9:45."),
])
def test_r3_short_place_names_are_refused_for_the_event_and_for_other_items(place, text):
    ev = dict(EVENT, location=place)
    assert _v(text, ev, records=[ev]) == (False, "work_location")
    other = text.replace("Corrective action review", "Renew the library card before the review")
    assert _v(other, PERSONAL, records=[ev, PERSONAL]) == (False, "work_location")


@pytest.mark.parametrize("place,text", [
    ("ED", "Ed from the library called about the card."),                 # acronyms compare case-sensitively
    ("OR 2", "Pick 1 or 2 errands for tonight."),                         # "or 2" is not "OR 2"
    ("Meeting Room", "Make room in the trunk for the library books."),    # a generic word alone
    ("5 West", "Head west after the library."),
    ("Office 3", "Drop the forms at the office."),
    ("Room 12", "Renew the library card, it takes 12 minutes."),          # 1-2 digit numbers alone
])
def test_r3_common_words_are_not_false_positives_for_other_items(place, text):
    ev = dict(EVENT, location=place)
    assert _v(text, PERSONAL, records=[ev, PERSONAL]) == (True, None)


def test_r3_words_of_the_event_title_may_be_named():
    # R6 r5 (review R4 finding 1; recorded pin edit): only the title of the event the text is filed under exempts, and
    # never for that event's own place (r3/r4: any shown record's title exempted its own place)
    ev = dict(EVENT, title="Lakeside planning", location="Lakeside wing Room 214")
    other = dict(EVENT, ref="cal:B", title="Lakeside planning", location="Board room 3")
    assert _v("Lakeside planning at 9:45.", other, records=[ev, other, PERSONAL]) == (True, None)
    assert _v("Lakeside planning at 9:45.", PERSONAL, records=[ev, PERSONAL]) == (False, "work_location")
    assert _v("Lakeside planning at 9:45.", ev, records=[ev, PERSONAL]) == (False, "work_location")
    assert _v("Lakeside planning in Room 214.", PERSONAL, records=[ev, PERSONAL]) == (False, "work_location")


def test_r3_personal_event_places_are_not_this_rule():
    assert _v("Dentist checkup at Maple Dental Studio at 4 PM.", DENTIST, records=[DENTIST]) == (True, None)


# ---------------------------------------------------------------- finding 1: the real tick (probes L2, L3)

def test_r3_l2_leave_by_nudge_naming_the_work_place_is_never_sent(pilot, data_dir):
    pilot.set({"send": {"ok": "G1"}})
    d = decision("offer", "travel:cal:L", "Leave by 9:20 for the review in the Lakeside wing, Room 214.", lane="work",
                 trigger="leave_by", time_critical=True)
    rec = prun(T0, {"calendar": [EVENT], "travel": [TRAVEL]}, [d], Boom())
    assert rec["render_from_rule"] == "work_location"                          # the model's wording was refused
    sent = " ".join(pilot.texts()) + " ".join(r["text"] for r in _q(data_dir, "SELECT text FROM offers"))
    assert "Lakeside" not in sent and "214" not in sent


def test_r3_l3_other_work_task_naming_the_event_place_is_never_sent(pilot, data_dir):
    pilot.set({"send": {"ok": "G1"}})
    d = decision("offer", "todoist:7", "Submit the staffing grid before the 9:45 review in Lakeside wing Room 214.",
                 lane="work")
    rec = prun(T0, {"calendar": [EVENT], "todoist": [WORK_TASK]}, [d], Boom())
    assert (rec["render_step"], rec["render_from_rule"]) == ("title_due", "work_location")
    assert pilot.texts() and all("Lakeside" not in t and "214" not in t for t in pilot.texts())


# ---------------------------------------------------------------- finding 2: what the model saw (probes T1-T3)

@pytest.mark.parametrize("related", [None, ["mail:12"]], ids=["no_related_refs", "related_refs_work_mail"])
def test_r3_t1_personal_item_text_from_a_work_prompt_is_held_never_telegram(pilot, data_dir, related):
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    d = decision("offer", "todoist:1", "Renew the library card. Also: " + BODY, lane="personal")
    if related is not None:
        d["related_refs"] = related
    rec = prun(T0, {"todoist": [PERSONAL], "mail": [WORK_MAIL]}, [d], tg)
    assert rec["reason"] == "send_refused:held_work_imessage_only" and tg.calls == []
    assert _q(data_dir, "SELECT lane, state, state_reason FROM offers") == [
        {"lane": "personal", "state": "expired", "state_reason": sender.HELD_WORK}]
    assert _q(data_dir, "SELECT transport, status FROM deliveries") == [{"transport": "imessage", "status": "not_sent"}]
    assert _q(data_dir, "SELECT count(*) n FROM send_ledger")[0]["n"] == 0             # slot given back


def test_r3_t1_even_a_plain_personal_text_from_a_work_prompt_is_imessage_only(pilot):
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    rec = prun(T0, {"todoist": [PERSONAL], "mail": [WORK_MAIL]},
               [decision("offer", "todoist:1", "Renew the library card today.", lane="personal")], tg)
    assert rec["reason"] == "send_refused:held_work_imessage_only" and tg.calls == []


def test_r3_t2_control_same_text_filed_under_the_work_mail_is_held(pilot, data_dir):
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    rec = prun(T0, {"todoist": [PERSONAL], "mail": [WORK_MAIL]}, [decision("offer", "mail:12", BODY, lane="work")], tg)
    assert rec["reason"] == "send_refused:held_work_imessage_only" and tg.calls == []
    assert _q(data_dir, "SELECT count(*) n FROM send_ledger")[0]["n"] == 0


def test_r3_personal_only_prompt_keeps_the_telegram_fallback(pilot):
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = FakeTelegram()
    rec = prun(T0, {"todoist": [PERSONAL]}, [decision("offer", "todoist:1", "Renew the library card today.")], tg)
    assert rec["reason"] == "sent" and len(tg.calls) == 1


def test_r3_t3_brief_line_about_a_personal_item_from_a_work_prompt_is_held_whole(data_dir, tmp_path, monkeypatch):
    from rhythm_helpers import Routed, run as rrun, setup as rsetup
    rsetup(data_dir)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    doc = {"slot": "brief", "items": [{"ref": "todoist:1", "why": "Renew the library card; " + BODY,
                                       "related_refs": ["mail:12"]}]}
    rrun(et(2026, 11, 23, 8, 0), {"mail": [WORK_MAIL], "todoist": [PERSONAL]}, Routed(rhythm_docs=[doc]), tg)
    row = _q(data_dir, "SELECT outcome, reason, consumed FROM rhythm_runs ORDER BY id DESC LIMIT 1")[0]
    assert row == {"outcome": "refused", "reason": f"send_refused:{sender.HELD_WORK}", "consumed": 0}
    assert tg.calls == [] and len(fake.texts()) == 1


def test_r3_prompt_taint_counts_rendered_records_and_facts():
    p = prompt.build([PERSONAL], T0, band="weekday", facts=[])
    assert p.work_taint is False
    assert prompt.build([PERSONAL, WORK_MAIL], T0, band="weekday", facts=[]).work_taint is True
    fact = {"fact": "Works the Tuesday huddle", "category": "work", "topic": "", "inferred": 0, "lane": "work",
            "local_only": 1}
    assert prompt.build([PERSONAL], T0, band="weekday", facts=[fact]).work_taint is True
    assert prompt.build([PERSONAL], T0, band="evening", facts=[fact]).work_taint is False   # fact not shown there


def test_r3_deliver_offer_unknown_taint_is_treated_as_work(data_dir):
    from send_helpers import write_env
    from ruby.validate import Verdict
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)                                          # Telegram is the only channel
    conn = store.open_store(data_dir)
    try:
        def mk(tid=None):
            return store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref="todoist:1",
                                      text=f"Renew the library card ({tid}).", now=T0, band="weekday", tick_id=tid,
                                      expires_at=T0 + timedelta(hours=3))
        tg = Boom()
        assert sender.deliver_offer(conn, mk(), data=data_dir, now=T0, transport=tg,
                                    revalidate=lambda x: Verdict(True)) == "refused:held_work_imessage_only"
        store.save_snapshot(conn, "t-work", T0, "weekday", [PERSONAL, WORK_MAIL], [])
        assert sender.deliver_offer(conn, mk("t-work"), data=data_dir, now=T0, transport=tg,
                                    revalidate=lambda x: Verdict(True)) == "refused:held_work_imessage_only"
        assert tg.calls == []
        store.save_snapshot(conn, "t-pers", T0, "weekday", [PERSONAL], [])
        tg2 = FakeTelegram()
        assert sender.deliver_offer(conn, mk("t-pers"), data=data_dir, now=T0, transport=tg2,
                                    revalidate=lambda x: Verdict(True)) == "confirmed" and len(tg2.calls) == 1
    finally:
        conn.close()


def test_r3_rhythm_digest_line_taint_comes_from_the_saved_prompt(data_dir):
    conn = store.open_store(data_dir)
    try:
        def run_row(pk, run_id, version, items, clear=0):
            conn.execute("INSERT INTO rhythm_runs(id, run_id, local_date, slot, day_type, mode, outcome, items, "
                         "prompt_version, clear_day, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (pk, run_id, "2026-11-23", "brief", "weekday", "shadow", "shadow", json.dumps(items), version,
                          clear, store.iso(T0)))
        item = [{"ref": "todoist:1", "lane": "personal", "status": "item"}]
        run_row(1, "r-work", "rhythm-v2", item)
        store.save_snapshot(conn, "rhythm-r-work", T0, "weekday", [PERSONAL, WORK_MAIL], [])
        run_row(2, "r-pers", "rhythm-v2", item)
        store.save_snapshot(conn, "rhythm-r-pers", T0, "weekday", [PERSONAL], [])
        run_row(3, "r-fact", "rhythm-v2", item)
        store.save_snapshot(conn, "rhythm-r-fact", T0, "weekday", [PERSONAL], [{"fact": "x", "lane": "work"}])
        run_row(4, "r-old", "rhythm-v1", item)
        store.save_snapshot(conn, "rhythm-r-old", T0, "weekday", [PERSONAL], [])
        run_row(5, "r-gone", "rhythm-v2", item)
        run_row(6, "r-clear", "rhythm-v2", [], clear=1)
        assert digest._work_line(conn, "rhythm", None, 1) and not digest._work_line(conn, "rhythm", None, 2)
        assert digest._work_line(conn, "rhythm", None, 3)                 # a WORK fact in the prompt
        assert digest._work_line(conn, "rhythm", None, 4)                 # before facts were saved: unknown = WORK
        assert digest._work_line(conn, "rhythm", None, 5)                 # no snapshot: unknown = WORK
        assert not digest._work_line(conn, "rhythm", None, 6)             # the fixed clear-day line
    finally:
        conn.close()


# ---------------------------------------------------------------- finding 3: a held nudge is retried (probe R1)

def test_r3_r1_held_nudge_is_retried_on_the_next_tick_once(pilot, data_dir):
    item = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
    d = decision("offer", "todoist:7", "The staffing grid is due today.", lane="work")
    tg = Boom()
    pilot.set({"send": {"error": NOT_STARTED}})
    seen = [prun(T0, {"todoist": [item]}, [d], tg)["reason"]]
    for minutes in (30, 60, 120):
        pilot.set({"send": {"ok": "G%d" % minutes}})
        seen.append(prun(T0 + timedelta(minutes=minutes), {"todoist": [item]}, [d], tg)["reason"])
    assert seen == ["send_refused:held_work_imessage_only", "sent", "no_change", "no_change"]
    assert len(pilot.texts()) == 2 and tg.calls == []                    # one held try, one send, never twice
    assert [r["state"] for r in _q(data_dir, "SELECT state FROM offers ORDER BY id")] == ["expired", "confirmed"]


def test_r3_r1_still_down_each_tick_tries_again_and_holds(pilot, data_dir):
    item = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
    d = decision("offer", "todoist:7", "The staffing grid is due today.", lane="work")
    pilot.set({"send": {"error": NOT_STARTED}})
    reasons = [prun(T0 + timedelta(minutes=m), {"todoist": [item]}, [d], Boom())["reason"] for m in (0, 30)]
    assert reasons == ["send_refused:held_work_imessage_only"] * 2
    assert _q(data_dir, "SELECT count(*) n FROM deliveries WHERE status != 'not_sent'")[0]["n"] == 0


def test_r3_held_leave_by_nudge_is_retried_before_the_event(pilot):
    d = decision("offer", "travel:cal:L", "Time to leave for the corrective action review.", lane="work",
                 trigger="leave_by", time_critical=True)
    recs = {"calendar": [EVENT], "travel": [TRAVEL]}
    pilot.set({"send": {"error": NOT_STARTED}})
    at = et(2026, 11, 23, 9, 20)
    assert prun(at, recs, [d], Boom())["reason"] == "send_refused:held_work_imessage_only"
    pilot.set({"send": {"ok": "G2"}})
    assert prun(at + timedelta(minutes=10), recs, [d], Boom())["reason"] == "sent"        # 9:30, event at 9:45


# ---------------------------------------------------------------- finding 4: a safety stop outlives a pause (H1)

def test_r3_h1_safety_stop_during_a_pause_survives_the_pause_running_out(data_dir):
    from test_dream import FIRE, run as dream_run
    p_at, stop_at, tick_at = et(2026, 11, 23, 15, 30), et(2026, 11, 23, 15, 45), et(2026, 11, 23, 16, 31)
    paths.set_mode(data_dir, "pilot", by="test", now=p_at - timedelta(days=30))
    controls.control(data_dir, "pause_1h", now=p_at)
    c = store.open_store(data_dir)
    try:
        safety.stop(c, data_dir, "hold_violation", stop_at)
        c.commit()
    finally:
        c.close()
    assert (data_dir / "HOLD").read_text().startswith("auto-stop:hold_violation ")
    tick.run(now=tick_at)
    assert (data_dir / "HOLD").exists() and phone.read_hold(data_dir) == "other"
    assert dream.hold_blocks_core(data_dir, FIRE) and dream_run(data_dir)["outcome"] == "held"
    assert phone.lift_phone_hold(data_dir) == "refused"                   # resume from the phone cannot lift it
    assert controls.control(data_dir, "resume", now=tick_at)["outcome"] == "refused"


def test_r3_safety_stop_never_overwrites_an_operator_hold(data_dir):
    (data_dir / "HOLD").write_text("rubyctl hold by operator\n")
    c = store.open_store(data_dir)
    try:
        safety.stop(c, data_dir, "hold_violation", T0)
        c.commit()
    finally:
        c.close()
    assert (data_dir / "HOLD").read_text() == "rubyctl hold by operator\n"


# ---------------------------------------------------------------- finding 6: a held digest line gives its slot back

def test_r3_held_digest_lines_give_their_slot_back(data_dir):
    from test_digest import T_DIGEST, T_MORN, seed_offer
    from send_helpers import write_env
    write_env(data_dir.parent)                                          # Telegram only: WORK-tainted lines are held
    conn = store.open_store(data_dir)
    try:
        seed_offer(conn, T_MORN, text="Renew the library card today.", records=[PERSONAL, WORK_MAIL])
        seed_offer(conn, T_MORN + timedelta(hours=1), text="Return the drill today.", records=[PERSONAL, WORK_MAIL])
        tg = Boom()
        out = digest.run(conn, data_dir, T_DIGEST, trigger="scheduled", transport=tg, silent_samples=0)
        # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
        # was: not_shown == 2): the WORK-tainted lines are left out before the digest is composed, not reported as held
        assert out["posted"] == 0 and out["not_shown"] == 0 and tg.calls == []
        assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 0      # no slot used
        seed_offer(conn, T_MORN + timedelta(hours=2), text="Water the plants today.", records=[PERSONAL])
        tg2 = FakeTelegram()
        out = digest.run(conn, data_dir, T_DIGEST + timedelta(minutes=5), trigger="manual", transport=tg2,
                         silent_samples=0)
        assert out["posted"] == 1 and len(tg2.calls) == 1
        assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 1      # the reserved slot, once
    finally:
        conn.close()


# ---------------------------------------------------------------- finding 7: the onboarding line

def test_r3_onboarding_line_stays_pending_when_the_first_text_is_held(pilot, data_dir):
    item = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
    d = decision("offer", "todoist:7", "The staffing grid is due today.", lane="work")
    pilot.set({"send": {"error": NOT_STARTED}})
    prun(T0, {"todoist": [item]}, [d], Boom())
    conn = store.open_store(data_dir)
    try:
        assert conn.execute("SELECT onboarding FROM deliveries").fetchone()[0] == 0
        assert sender.needs_onboarding(conn)
    finally:
        conn.close()
    pilot.set({"send": {"ok": "G2"}})
    prun(T0 + timedelta(minutes=30), {"todoist": [item]}, [d], Boom())
    assert sender.ONBOARDING in pilot.texts()[-1]
