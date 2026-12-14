"""R6 r2 -- owner decision 3 (owner, 2026-12-05): WORK content goes by iMessage ONLY.

Any outbound Ruby text whose content derives from a WORK-lane record is sent with ``imessage_only`` at the one send
boundary (``sender.send_text``), from the lane / provenance the caller holds (offer row, brief items, day-plan block,
follow-up item, digest line source), never from the text. Then the Telegram fallback is never offered; a definitive
iMessage no-send is HELD (``held:work_imessage_only``): known unsent, not a delivery, its budget slot given back, and a
later tick may offer it again (no duplicate). A Telegram-only profile never sends it. The SMS-row stop is unchanged.
Mixed messages (the morning brief): one message, one channel -- any WORK line makes the whole message iMessage-only.
Non-WORK texts keep iMessage first with the Telegram fallback. Synthetic binding, fake imsg, invented data.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from conftest import et
from imsg_helpers import NOT_STARTED, FakeImsg, sms_status, write_binding
from judge_helpers import decision, mail, task
from rhythm_helpers import Routed, rdoc, run as rrun, setup as rsetup
from send_helpers import Boom, FakeTelegram
from ruby import caps, digest, paths, sender, store
from ruby.dayplan import driver
from test_imsg_channel import T0, _deliver, _delivery, world  # noqa: F401  (world = fixture)
from test_r6_work_offer import pilot, prun  # noqa: F401  (pilot = fixture)
from test_tick_judge import T0 as TICK_T0


def _offer(conn, lane, text="Submit the staffing grid — due today.", ref="todoist:7"):
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane=lane, item_ref=ref, text=text, now=T0,
                             band="weekday", expires_at=T0 + timedelta(hours=8))
    return oid


# ---------------------------------------------------------------- the send boundary (deliver_offer)

def test_work_offer_with_imessage_down_is_held_never_telegram(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    oid = _offer(conn, "work")
    tg = Boom()
    assert _deliver(conn, world, oid, transport=tg) == "refused:held_work_imessage_only"
    assert tg.calls == []                                                       # no Telegram call at all
    assert _delivery(conn, oid)["status"] == "not_sent"                         # known unsent: not a delivery
    assert conn.execute("SELECT state, state_reason FROM offers WHERE id = ?", (oid,)).fetchone()[:] == \
        ("expired", sender.HELD_WORK)
    assert conn.execute("SELECT count(*) FROM send_ledger WHERE counted = 1").fetchone()[0] == 0   # slot given back
    assert not sender.delivered_today(conn, "Submit the staffing grid — due today.", T0)       # a retry is no duplicate
    assert not paths.hold_path(world.data).exists()


def test_work_offer_retried_later_goes_out_over_imessage_once(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn, "work"), transport=tg) == "refused:held_work_imessage_only"
    world.fake.set({"send": {"ok": "G2"}})                  # iMessage is back (the fake runs one process per send)
    later = T0 + timedelta(minutes=30)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="work", item_ref="todoist:7",
                             text="Submit the staffing grid — due today.", now=later, band="weekday",
                             expires_at=later + timedelta(hours=8))
    assert _deliver(conn, world, oid, transport=tg, now=later) == "confirmed"
    assert len(world.fake.texts()) == 2 and tg.calls == [] and _delivery(conn, oid)["transport"] == "imessage"


def test_personal_offer_with_imessage_down_still_falls_back_to_telegram(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": NOT_STARTED}})
    conn = store.open_store(world.data)
    oid = _offer(conn, "personal", text="Renew the library card today.", ref="todoist:1")
    tg = FakeTelegram()
    assert _deliver(conn, world, oid, transport=tg) == "confirmed"
    assert len(tg.calls) == 1 and _delivery(conn, oid)["transport"] == "telegram"


def test_work_offer_with_imessage_up_goes_by_imessage(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"ok": "G1"}})
    conn = store.open_store(world.data)
    oid = _offer(conn, "work")
    tg = Boom()
    assert _deliver(conn, world, oid, transport=tg) == "confirmed" and tg.calls == []
    assert world.fake.texts()[0].startswith("RUBY [H") and _delivery(conn, oid)["transport"] == "imessage"


def test_work_offer_ambiguous_imessage_stays_unconfirmed_never_telegram(world):
    from imsg_helpers import MAY_HAVE
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"error": MAY_HAVE}})
    conn = store.open_store(world.data)
    tg = Boom()
    assert _deliver(conn, world, _offer(conn, "work"), transport=tg) == "unconfirmed" and tg.calls == []


def test_work_offer_sms_row_still_stops(world):
    write_binding(world.home, world.fake, fallback="telegram")
    world.fake.set({"send": {"ok": "G9"}, "status": {"G9": sms_status("G9")}})
    conn = store.open_store(world.data)
    tg = Boom()
    _deliver(conn, world, _offer(conn, "work"), transport=tg)
    assert paths.hold_path(world.data).exists() and tg.calls == []           # the existing SMS-detection stop


def test_telegram_only_profile_never_sends_work_but_still_sends_personal(world):
    conn = store.open_store(world.data)                     # no imsg.json: Telegram is the only channel
    tg = Boom()
    assert _deliver(conn, world, _offer(conn, "work"), transport=tg) == "refused:held_work_imessage_only"
    assert tg.calls == []
    tg2 = FakeTelegram()
    assert _deliver(conn, world, _offer(conn, "personal", text="Renew the card.", ref="todoist:1"), transport=tg2,
                    now=T0 + timedelta(minutes=40)) == "confirmed"
    assert len(tg2.calls) == 1


def test_send_text_flag_is_the_only_switch():
    creds = sender.Credentials(token="t", chat_id="1")
    tg = Boom()
    res = sender.send_text(creds, "x", tg, imessage_only=True)
    assert (res.confirmed, res.reason, res.state) == (False, sender.HELD_WORK, "held") and tg.calls == []


# ---------------------------------------------------------------- the real tick (pilot): held, then retried

def test_tick_work_offer_held_when_imessage_down_and_sent_on_a_later_tick(pilot):
    pilot.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    item = task(7, "2026-11-23", lane="work", title="Submit the staffing grid")
    d = decision("offer", "todoist:7", "The staffing grid is due today.", lane="work")
    r1 = prun(TICK_T0, {"todoist": [item]}, [d], tg)
    assert (r1["decision"], r1["reason"], r1["outcome"]) == ("offer", "send_refused:held_work_imessage_only", "dropped")
    pilot.set({"send": {"ok": "G2"}})                       # iMessage is back; a new record makes the tick judge again
    more = task(8, "2026-11-24", title="Return the drill")
    r2 = prun(TICK_T0 + timedelta(minutes=30), {"todoist": [item, more]}, [d], tg)
    assert (r2["decision"], r2["reason"]) == ("offer", "sent")                 # no cooldown, no duplicate refusal
    assert len(pilot.texts()) == 2 and tg.calls == []


# ---------------------------------------------------------------- mixed message: the morning brief

MON = (2026, 11, 23)
WORK_MAIL = mail(5, "Resident incident review", lane="work")
TASK = task(1, "2026-11-23", title="Renew library card")


def _brief(data_dir, tmp_path, monkeypatch, scenario, lines, recs):
    rsetup(data_dir)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set(scenario)
    tg = FakeTelegram()
    rrun(et(*MON, 8, 0), recs, Routed(rhythm_docs=[rdoc("brief", lines)]), tg)
    conn = store.open_store(data_dir)
    try:
        row = dict(conn.execute("SELECT * FROM rhythm_runs ORDER BY id DESC LIMIT 1").fetchone())
    finally:
        conn.close()
    return row, tg, fake


def test_mixed_brief_with_imessage_down_is_held_whole_never_telegram(data_dir, tmp_path, monkeypatch):
    row, tg, fake = _brief(data_dir, tmp_path, monkeypatch, {"send": {"error": NOT_STARTED}},
                           [("mail:5", "Resident incident review needs a reply."),
                            ("todoist:1", "Renew the library card today.")], {"mail": [WORK_MAIL], "todoist": [TASK]})
    assert (row["outcome"], row["reason"], row["state"]) == ("refused", f"send_refused:{sender.HELD_WORK}", None)
    assert row["consumed"] == 0                                # the slot is not used up: a later tick tries again
    assert tg.calls == []                                      # neither the WORK line nor the personal line
    assert "Resident incident review" in fake.texts()[0]       # iMessage was tried with the whole brief


def test_held_brief_is_tried_again_by_a_later_tick_and_sent_once(data_dir, tmp_path, monkeypatch):
    lines = [("mail:5", "Resident incident review needs a reply."), ("todoist:1", "Renew the library card today.")]
    rsetup(data_dir)
    fake = FakeImsg(tmp_path / "imsgfake", monkeypatch)
    write_binding(data_dir.parent, fake, fallback="telegram")
    fake.set({"send": {"error": NOT_STARTED}})
    tg = Boom()
    recs = {"mail": [WORK_MAIL], "todoist": [TASK]}
    rrun(et(*MON, 8, 0), recs, Routed(rhythm_docs=[rdoc("brief", lines)]), tg)
    fake.set({"send": {"ok": "G2"}})
    rrun(et(*MON, 8, 10), recs, Routed(rhythm_docs=[rdoc("brief", lines)]), tg)
    conn = store.open_store(data_dir)
    try:
        rows = [dict(r) for r in conn.execute("SELECT outcome, consumed FROM rhythm_runs WHERE slot = 'brief' "
                                              "ORDER BY id")]
    finally:
        conn.close()
    assert [(r["outcome"], r["consumed"]) for r in rows] == [("refused", 0), ("sent", 1)]
    assert len(fake.texts()) == 2 and tg.calls == []           # tried, then sent once; Telegram never


def test_personal_only_brief_with_imessage_down_still_uses_telegram(data_dir, tmp_path, monkeypatch):
    row, tg, _ = _brief(data_dir, tmp_path, monkeypatch, {"send": {"error": NOT_STARTED}},
                        [("todoist:1", "Renew the library card today.")], {"todoist": [TASK]})
    assert row["outcome"] == "sent" and len(tg.calls) == 1


def test_mixed_brief_with_imessage_up_is_one_imessage(data_dir, tmp_path, monkeypatch):
    row, tg, fake = _brief(data_dir, tmp_path, monkeypatch, {"send": {"ok": "G1"}},
                           [("mail:5", "Resident incident review needs a reply."),
                            ("todoist:1", "Renew the library card today.")], {"mail": [WORK_MAIL], "todoist": [TASK]})
    assert row["outcome"] == "sent" and tg.calls == [] and len(fake.texts()) == 1


# ---------------------------------------------------------------- the other surfaces: provenance, not text

def test_dayplan_texts_carry_no_work_content_so_only_a_titled_work_block_would_be_imessage_only(data_dir):
    """Judgement call (READY): a WORK block is stored pointer-only with no title / why (``day_blocks`` CHECK), shown
    only as "WORK — focus time" + its time, so day-plan texts keep the fallback; a WORK block WITH a title would not."""
    conn = store.open_store(data_dir)
    try:
        assert driver._work_derived(conn, None, {"lane": "work", "pointer_only": 0})
        assert not driver._work_derived(conn, None, {"lane": "work", "pointer_only": 1})
        assert not driver._work_derived(conn, None, {"lane": "personal", "pointer_only": 0})
        assert not driver._work_derived(conn, {"plan_id": "p-none"}, None)
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'day_blocks'").fetchone()[0]
        assert "CHECK (pointer_only = 0 OR (title IS NULL AND why IS NULL))" in ddl
    finally:
        conn.close()


def test_followup_about_a_work_item_is_held_on_a_telegram_only_profile(data_dir, monkeypatch):
    from ruby import followups
    monkeypatch.setattr(driver, "live_ok", lambda data, cfg: True)
    from send_helpers import write_env
    write_env(data_dir.parent)
    conn = store.open_store(data_dir)
    try:
        tg = Boom()
        out = followups.send_support(conn, data=data_dir, cfg={}, transport=tg, text="Still on the staffing grid?",
                                     kind="checkin", ref="todoist:7", now=et(*MON, 14, 0),
                                     item={"lane": "work", "source": "todoist", "ref": "todoist:7"}, records=[],
                                     label="WORK")
        assert out["outcome"] == "refused" and out["reason"] == sender.HELD_WORK and tg.calls == []
        assert conn.execute("SELECT count(*) FROM send_ledger").fetchone()[0] == 0          # slot given back
    finally:
        conn.close()


def test_digest_line_provenance(data_dir):
    conn = store.open_store(data_dir)
    try:
        u = store.create_offer(conn, tag="H1", lane="work", item_ref="mail:5", text="x", now=T0, band="weekday",
                               expires_at=T0 + timedelta(hours=1), shadow=True)
        # R6 r3 recorded pin edit (review R2 finding 2): a personal line is Telegram-capable only when its tick snapshot
        # shows no WORK content; without a snapshot it is unknown -> iMessage only (fail closed)
        store.save_snapshot(conn, "t-personal", T0, "weekday", [TASK], [])
        p = store.create_offer(conn, tag="H2", lane="personal", item_ref="todoist:1", text="y", now=T0,
                               band="weekday", expires_at=T0 + timedelta(hours=1), shadow=True, tick_id="t-personal")
        n = store.create_offer(conn, tag="H3", lane="personal", item_ref="todoist:1", text="z", now=T0,
                               band="weekday", expires_at=T0 + timedelta(hours=1), shadow=True)
        assert digest._work_line(conn, "offer", u, None) and not digest._work_line(conn, "offer", p, None)
        assert digest._work_line(conn, "offer", n, None)
        assert digest._work_line(conn, "offer", 99999, None)                         # unknown provenance: iMessage only
        assert not digest._work_line(conn, "summary", None, None)
    finally:
        conn.close()
