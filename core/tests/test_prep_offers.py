"""Issue #27, second step: at most one overnight idea a day becomes an ordinary offer, opt-in and only over the bar.

Every case drives the real tick with a silent stand-in model, a fake Telegram and the real Controls bridge. Invented
records only."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from acting_helpers import incoming, queue_dirs
from child_env import bridge_env
from conftest import et
from judge_helpers import MODEL, cal, collectors, decision, mail, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import acting, feedback, host_relay, paths, prepreview as P, prepstore, sender, store, tick
from ruby.hands import protocol
from ruby.validate import Verdict

REPO = Path(__file__).resolve().parents[1]
CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 24, 10, 0)              # Tuesday, weekday band
DAY = timedelta(days=1)
PAGE = "PROACTIVE_PREFERENCES.md"
DENTIST = cal("d1", "2026-11-25T09:00:00-05:00", title="Dentist", recurring=False)
LIBRARY = task(7, "2026-11-25", title="Renew library card")
LUNCH = mail(3, "Saturday lunch")
SAY = {"cal:d1": "“Dentist” is tomorrow at 9:00 AM. A short checklist might help. I haven’t prepared anything.",
       "todoist:7": "“Renew library card” is due tomorrow. A short checklist might help. I haven’t prepared anything.",
       "mail:3": "You may still owe a reply to “Saturday lunch”. A short checklist might help. I haven’t prepared anything."}


def need(ref, kind="meeting", start="2026-11-25T09:00-05:00", *, score=1.0, lane="personal", work_seen=0, **over):
    return {"row_kind": "need", "status": "accepted", "lane": lane, "capability": "checklist", "commitment_type": kind,
            "commitment_key": ref, "commitment_start": start, "score": score, "work_seen": work_seen, **over}


N_DENTIST = need("cal:d1")
N_LIBRARY = need("todoist:7", "task", "2026-11-25T12:00-05:00", score=0.5,
                 descriptor="task due Wed 2026-11-25 · personal · checklist · evidence: mail")
N_LUNCH = need("mail:3", "reply", None, score=0.2, descriptor="reply reply owed · personal")


class World:
    def __init__(self, root):
        self.ws = root / "profiles" / "ruby" / "workspace"
        (self.ws / "controls").mkdir(parents=True)
        self.put("collectors.json", CCFG)
        self.put("router.json", {"schema": "ruby-router/v1", "model": MODEL})
        self.put("controls/prep.json", {"schema": "ruby-prep/v1", "mode": "log"})
        paths.set_mode(self.ws, "pilot", by="test", now=T0 - 60 * DAY)
        write_env(self.ws.parent)
        self.tg = FakeTelegram()
        self.sql("INSERT INTO deliveries (offer_id, transport, status, chat_id, attempted_at, onboarding) "
                 "SELECT id, 'telegram', 'confirmed', ?, created_at, 1 FROM offers", CHAT)

    def put(self, name, doc):
        (self.ws / name).write_text(json.dumps(doc))

    def sql(self, q, *a):
        conn = store.open_store(self.ws)
        try:
            return [tuple(r) for r in conn.execute(q, a)]
        finally:
            conn.close()

    def reviews(self, useful=20, not_useful=0):
        """One answered idea a night, the last one a week before T0."""
        conn = store.open_store(self.ws)
        answers = ["not_useful"] * not_useful + ["useful"] * useful
        for i, a in enumerate(answers):
            night = (date(2026, 11, 17) - timedelta(days=i)).isoformat()
            base = {"night": night, "created_at": f"{night}T05:00:00+00:00"}
            prepstore.write_night(conn, night, [{**base, **need(f"cal:old{i}")}],
                                  {**base, "row_kind": "night", "status": "done"})
            assert P.save(conn, conn.execute("SELECT max(id) FROM prep_needs WHERE row_kind = 'need'").fetchone()[0], a, T0 - DAY)
        assert P.count(conn)["met"] is (useful * 100 >= 70 * len(answers) and len(answers) >= 20)
        conn.close()
        return self

    def night(self, *needs, day=0):
        conn = store.open_store(self.ws)
        night = (T0.date() + timedelta(days=day - 1)).isoformat()
        base = {"night": night, "created_at": store.iso(et(2026, 11, 24, 0, 30) + day * DAY)}
        assert prepstore.write_night(conn, night, [{**base, **n} for n in needs],
                                     {**base, "row_kind": "night", "status": "done"})
        conn.close()
        return self

    def bridge(self, cmd, payload=None, now=T0):
        env = bridge_env({"HERMES_HOME": str(self.ws.parent), "RUBY_NOW": now.isoformat(), "PATH": "/usr/bin:/bin",
                          "LANG": "C.UTF-8"})
        p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_controls_goals.py"), cmd], capture_output=True,
                           input=json.dumps(payload or {}), text=True, env=env, timeout=60)
        assert p.returncode == 0 and p.stderr == "", p.stderr
        return json.loads(p.stdout)

    def on(self):
        r = self.bridge("prep_offers", {"on": True})
        assert r["ok"] and r["on"] is True, r
        return self

    def tick(self, now=T0, records=(DENTIST, LIBRARY, LUNCH), doc=None):
        by = {}
        for r in records:
            by.setdefault(r["source"], []).append(r)
        router, _, clock = make_router(ready_script(doc or decision("silent")))
        return tick.run(now=now, collectors=collectors(by), judge_router=router, clock=clock.monotonic, transport=self.tg)

    def said(self):
        """What left the machine, without the tag and the one-time first-text line."""
        return [t.split("] ", 1)[1].split("\n\n")[0] for t in self.tg.texts()]

    def offers(self):
        return self.sql("SELECT text, shadow, state FROM offers ORDER BY id")


@pytest.fixture
def world(tmp_path, monkeypatch):
    for k in ("HERMES_HOME", "RUBY_MODE", "RUBY_GPU_LEASE", "RUBY_NOW", "RUBY_PACKAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    w = World(tmp_path)
    monkeypatch.setenv("RUBY_DATA", str(w.ws))
    return w


@pytest.fixture
def ready(world):
    """The bar is met, the choice is on and three ideas came in last night."""
    return world.reviews().night(N_LUNCH, N_LIBRARY, N_DENTIST).on()


def nothing(w, rec, why=None):
    assert w.tg.calls == [] and w.offers() == [], (rec, w.offers())
    if why:
        assert rec["prep_offer"] == why


# ---------- the send itself ----------

def test_the_best_idea_goes_out_once_with_exactly_the_reviewed_sentence(ready):
    v = ready.bridge("prep_state", now=T0)
    ready.tick()
    assert ready.said() == [SAY["cal:d1"]]
    # the review reads its titles from the snapshots the check just saved: the same sentence, letter for letter
    shown = [i["text"] for i in ready.bridge("prep_state", now=T0 + timedelta(minutes=1))["prep"]["ideas"]]
    assert ready.said()[0] in shown and v["offers"] == {"on": True, "practice": False, "held": None}
    assert ready.offers() == [(SAY["cal:d1"], 0, "confirmed")]
    for h in range(1, 8):                    # the rest of the day: two more ideas wait, none goes
        ready.tick(T0 + timedelta(hours=h))
    assert len(ready.tg.calls) == 1 and len(ready.offers()) == 1


def test_each_kind_says_its_own_sentence(world):
    world.reviews().night(N_LUNCH).night(N_LIBRARY, day=1).on()
    world.tick()
    world.tick(T0 + DAY, records=(task(7, "2026-11-25", title="Renew library card"),))
    assert world.said() == [SAY["mail:3"], SAY["todoist:7"].replace("tomorrow", "today")]


def test_the_next_day_can_have_another_one_but_never_an_older_night(ready):
    ready.tick()
    ready.tick(T0 + DAY)
    assert len(ready.tg.calls) == 1, "last night's leftovers are not sent a day late"
    late = cal("d2", "2026-11-26T09:00:00-05:00", title="Piano tuner", recurring=False)
    ready.night(need("cal:d2", start="2026-11-26T09:00-05:00"), day=1)
    ready.tick(T0 + DAY + timedelta(hours=1), records=(late,))
    assert len(ready.said()) == 2 and ready.said()[1].startswith("“Piano tuner” is tomorrow at 9:00 AM. ")


def test_an_idea_of_the_coming_night_waits_for_its_own_morning(world):
    world.reviews().night(N_DENTIST, day=1).on()
    nothing(world, world.tick(), "none")


# ---------- the choice and the bar ----------

def test_off_by_default_and_reaching_the_bar_turns_nothing_on(world):
    world.reviews().night(N_DENTIST)
    s = world.bridge("prep_state")
    assert s["prep"]["met"] is True and s["offers"] == {"on": False, "practice": False, "held": None}
    nothing(world, world.tick(), "off")


def test_it_cannot_be_turned_on_below_the_bar_and_nothing_is_written(world):
    world.reviews(useful=13, not_useful=7).night(N_DENTIST)
    tables = world.sql("SELECT name FROM sqlite_master ORDER BY name")
    assert world.bridge("prep_offers", {"on": True}) == {"ok": False, "code": "prep_bar"}
    assert world.sql("SELECT name FROM sqlite_master ORDER BY name") == tables
    assert world.bridge("prep_state")["offers"] == {"on": False, "practice": False, "held": None}
    nothing(world, world.tick(), "off")


def test_a_forced_choice_still_sends_nothing_below_the_bar(world):
    world.reviews(useful=13, not_useful=7).night(N_DENTIST)
    from ruby import prep_offers
    conn = store.open_store(world.ws)
    conn.execute(prep_offers.CHOICE_DDL)
    conn.execute("INSERT INTO prep_offer_choice VALUES (1, 1, ?)", (store.iso(T0),))
    conn.close()
    nothing(world, world.tick(), "bar")


def test_when_the_bar_stops_being_met_nothing_is_sent_and_it_can_be_turned_off(world):
    world.reviews(useful=14, not_useful=6).night(N_DENTIST).on()
    one = world.sql("SELECT need_id FROM prep_reviews WHERE answer = 'useful' LIMIT 1")[0][0]
    assert world.bridge("prep_review", {"id": one, "answer": "not_useful"})["met"] is False
    nothing(world, world.tick(), "bar")
    r = world.bridge("prep_offers", {"on": False})
    assert (r["ok"], r["on"], r["met"]) == (True, False, False)


def test_the_bar_is_read_again_where_the_offer_is_stored(ready, monkeypatch):
    """An answer given while the sources are being read."""
    from ruby import prep_offers, snapshot
    real, n = snapshot.build, []

    def build(*a, **kw):
        n.append(1)
        if len(n) == 2:      # the idea's own read, after the check's
            ready.sql("UPDATE prep_reviews SET answer = 'not_useful'")
        return real(*a, **kw)
    monkeypatch.setattr(snapshot, "build", build)
    nothing(ready, ready.tick(), "bar")
    assert len(n) == 2 and prep_offers.TRIGGER


def test_turned_off_again_or_the_pass_off_sends_nothing(ready):
    ready.bridge("prep_offers", {"on": False})
    nothing(ready, ready.tick(), "off")
    ready.on()
    ready.put("controls/prep.json", {"schema": "ruby-prep/v1", "mode": "off"})
    assert ready.bridge("prep_state") == {"ok": True, "prep": {"on": False}}
    assert ready.bridge("prep_offers", {"on": True})["code"] == "prep_off"
    nothing(ready, ready.tick(T0 + timedelta(hours=1)), "off")


@pytest.mark.parametrize("payload", [{}, {"on": 1}, {"on": "true"}, {"on": None}, {"on": True, "force": True}])
def test_other_payloads_are_refused(world, payload):
    world.reviews()
    assert world.bridge("prep_offers", payload)["code"] == "invalid:field"


# ---------- the existing gates ----------

def test_practice_mode_stores_a_practice_offer_and_sends_nothing(ready):
    paths.set_mode(ready.ws, "shadow", by="test", now=T0)
    ready.tick()
    assert ready.tg.calls == [] and ready.offers() == [(SAY["cal:d1"], 1, "prepared")]
    assert ready.sql("SELECT count(*) FROM send_ledger") == [(0,)] and ready.sql("SELECT count(*) FROM deliveries") == [(0,)]
    ready.tick(T0 + timedelta(hours=1))
    assert ready.tg.calls == [] and len(ready.offers()) == 1


def test_on_hold_nothing_is_sent(ready):
    paths.hold_path(ready.ws).write_text("{}")
    rec = ready.tick()
    assert rec["decision"] == "held"
    nothing(ready, rec)


def test_a_hold_that_lands_while_the_sources_are_read_stops_it(ready, monkeypatch):
    from ruby import snapshot
    real, n = snapshot.build, []

    def build(*a, **kw):
        n.append(1)
        if len(n) == 2:
            paths.hold_path(ready.ws).write_text("{}")
        return real(*a, **kw)
    monkeypatch.setattr(snapshot, "build", build)
    nothing(ready, ready.tick(), "held")


def test_in_quiet_hours_nothing_is_sent(ready):
    nothing(ready, ready.tick(et(2026, 11, 24, 23, 30)))
    nothing(ready, ready.tick(et(2026, 11, 24, 6, 0)))


def test_the_hours_set_in_controls_hold_it(ready):
    from test_hours_floor import _save, v4
    _save(ready.ws, v4("12:00", "22:00"), T0 - timedelta(hours=1))
    rec = ready.tick()
    assert rec["decision"] == "off_hours"
    nothing(ready, rec)
    ready.tick(et(2026, 11, 24, 12, 30))
    assert ready.said() == [SAY["cal:d1"]], "the same idea goes once the hours open"


def test_a_quiet_time_inside_the_hours_holds_it(ready):
    """Do Not Disturb, as Ruby Controls saves it: the check itself does not run."""
    from test_hours_floor import _save, v4
    doc = v4("08:00", "22:00")
    doc["hours"]["quiet_extra"] = [{"days": ["mon", "tue", "wed", "thu", "fri"], "start": "09:00", "end": "12:00"}]
    _save(ready.ws, doc, T0 - timedelta(hours=1))
    rec = ready.tick()
    assert rec["reason"] == "controls_dnd"
    nothing(ready, rec)
    ready.tick(et(2026, 11, 24, 12, 30))
    assert ready.said() == [SAY["cal:d1"]]


def test_a_busy_meeting_holds_it(ready):
    from test_hours_floor import _save, v4
    doc = v4("08:00", "22:00")
    doc["hours"]["busy_suppression"] = True
    _save(ready.ws, doc, T0 - timedelta(hours=1))
    busy = cal("b1", "2026-11-24T09:30:00-05:00", title="Parent evening", end="2026-11-24T10:45:00-05:00")
    nothing(ready, ready.tick(records=(DENTIST, busy)))


def test_a_check_that_has_something_to_say_goes_first(ready):
    bill = task(9, "2026-11-24", title="Return the drill")
    doc = decision("offer", "todoist:9", "The drill is due back today.")
    rec = ready.tick(records=(DENTIST, bill), doc=doc)
    assert rec["reason"] == "sent" and rec["prep_offer"] == "not_quiet" and len(ready.tg.calls) == 1
    rec = ready.tick(T0 + timedelta(minutes=30), records=(DENTIST, bill))
    assert len(ready.tg.calls) == 1, rec


def test_the_daily_limit_holds_it(ready):
    for i in range(12):
        ready.sql("INSERT INTO send_ledger (at, local_date, surface, kind, counted) VALUES (?, '2026-11-24', 'x', 'ping', 1)",
                  store.iso(T0 - timedelta(hours=1, minutes=i)))
    nothing(ready, ready.tick(), "no_room")


def test_a_message_just_sent_by_another_part_of_ruby_holds_it(ready):
    ready.sql("INSERT INTO send_ledger (at, local_date, surface, kind, counted) VALUES (?, '2026-11-24', 'rhythm', 'brief', 0)",
              store.iso(T0 - timedelta(minutes=5)))
    nothing(ready, ready.tick(), "spacing")


def test_an_item_ruby_already_wrote_about_or_the_user_is_handling_is_left(world):
    world.reviews().night(N_LIBRARY).on()
    doc = decision("offer", "todoist:7", "Your library card renewal is due tomorrow.")
    world.tick(T0 - timedelta(hours=1), records=(LIBRARY,), doc=doc)
    assert len(world.tg.calls) == 1
    rec = world.tick(T0 + timedelta(hours=2), records=(LIBRARY,))
    assert len(world.tg.calls) == 1 and rec["prep_offer"] == "cooldown"


def test_a_thumbs_down_works_as_for_any_offer(ready):
    ready.tick()
    conn = store.open_store(ready.ws)
    feedback.record_reaction(conn, chat_id=CHAT, message_id=str(ready.tg.next_id), emojis=["\U0001F44E"], now=T0 + timedelta(minutes=5))
    conn.close()
    assert ready.sql("SELECT label FROM feedback") == [("not_useful",)]
    assert ready.sql("SELECT topic, shadow FROM offer_topics") == [("cal:d1", 0)]
    ready.night(N_DENTIST, day=1)
    rec = ready.tick(et(2026, 11, 25, 8, 0), records=(DENTIST,))
    assert len(ready.tg.calls) == 1 and rec["prep_offer"] == "muted"


def test_a_refused_or_lost_send_uses_up_the_day(ready):
    ready.tg.responses = [TimeoutError()]
    ready.tick()
    assert len(ready.tg.calls) == 1 and ready.offers()[0][2] == "unconfirmed"
    assert ready.tick(T0 + timedelta(hours=2))["prep_offer"] == "today" and len(ready.tg.calls) == 1


# ---------- what is never offered ----------

@pytest.mark.parametrize("change", [
    {"lane": "work"}, {"lane": "odd"}, {"local_only": True}, {"start": "2026-11-25T09:30:00-05:00"}, {"title": "Dentist moved"},
    {"title": "api key: sk-" + "Zq8" * 12}, {"all_day": True}, {"busy": False}, {"source": "reminders"}, {"ref": "cal:other"}])
def test_a_changed_item_is_left_out(world, change):
    """The item as it is now: the pass saw an ordinary personal event. Unchanged, the same set-up sends it."""
    world.reviews().night(N_DENTIST).on()
    conn = store.open_store(world.ws)
    store.save_snapshot(conn, "old", T0 - timedelta(hours=16), "weekday", [DENTIST], [])
    conn.close()
    nothing(world, world.tick(records=({**DENTIST, **change},)))
    if change != {"lane": "work"} and "lane" not in change and "local_only" not in change:
        world.tick(T0 + timedelta(hours=1), records=(DENTIST,))
        assert world.said() == [SAY["cal:d1"]]


@pytest.mark.parametrize("row", [need("cal:d1", lane="work"), need("scan:1", "scan_deadline"), need("cal:d1", status="rejected"),
                                 need("cal:d1", capability="none")])
def test_a_work_conversation_or_rejected_idea_is_never_offered(world, row):
    world.reviews().night(row).on()
    nothing(world, world.tick())


def test_an_item_that_was_work_in_any_stored_record_is_left_out(world):
    world.reviews().night(N_DENTIST).on()
    conn = store.open_store(world.ws)
    store.save_snapshot(conn, "old", T0 - timedelta(days=3), "weekday", [{**DENTIST, "lane": "work"}], [])
    conn.close()
    nothing(world, world.tick())


@pytest.mark.parametrize("seen", [1, None])
def test_an_idea_from_a_night_that_saw_work_never_goes_by_telegram(world, seen):
    """Unknown (an old row) counts as yes."""
    world.reviews().night(need("cal:d1", work_seen=seen)).on()
    nothing(world, world.tick(), "channel")


def test_such_an_idea_goes_by_imessage_and_never_falls_back(world, tmp_path, monkeypatch):
    from imsg_helpers import NOT_STARTED, FakeImsg, write_binding
    fake = FakeImsg(tmp_path / "imsg", monkeypatch)
    write_binding(world.ws.parent, fake, fallback="telegram")
    world.reviews().night(need("cal:d1", work_seen=1)).on()
    fake.set({"send": {"error": NOT_STARTED}})
    assert world.tick()["prep_offer"] == "refused:held_work_imessage_only" and world.tg.calls == []
    fake.set({"send": {"ok": "G1"}})
    assert world.tick(T0 + timedelta(hours=1))["prep_offer"] == "today", "one attempt a day"
    world.night(need("cal:d2", start="2026-11-26T09:00-05:00", work_seen=1), day=1)
    world.tick(T0 + DAY, records=(cal("d2", "2026-11-26T09:00:00-05:00", title="Piano tuner"),))
    assert world.tg.calls == [] and "Piano tuner" in fake.texts()[-1]


def test_what_is_done_started_or_answered_is_left_out(world):
    world.reviews().night(N_LIBRARY, N_LUNCH, need("cal:d3", start="2026-11-24T09:30-05:00")).on()
    gone = (cal("d3", "2026-11-24T09:30:00-05:00", title="Haircut"), {**LUNCH, "needs_reply": False})
    nothing(world, world.tick(records=gone), "none")
    nothing(world, world.tick(T0 + timedelta(hours=1), records=({**LIBRARY, "overdue": True},)))
    nothing(world, world.tick(T0 + timedelta(hours=2), records=({**LIBRARY, "due": "2026-11-26"},)))


@pytest.mark.parametrize("due,same", [("2026-11-25", True), ("2026-11-26", False), ("2026-11-24", False),
                                      ("2026-11-25T12:00:00-05:00", False), (None, False)])
def test_a_task_with_a_date_only_must_still_have_that_date(world, due, same):
    from ruby import prep_offers
    assert prep_offers._same(N_LIBRARY, {**LIBRARY, "due": due}, T0) is same


def test_an_idea_marked_not_useful_is_not_offered_and_the_next_one_is(ready):
    conn = store.open_store(ready.ws)
    first = conn.execute("SELECT id FROM prep_needs WHERE commitment_key = 'cal:d1'").fetchone()[0]
    assert P.save(conn, first, "not_useful", T0)
    conn.close()
    ready.tick()
    assert ready.said() == [SAY["todoist:7"]]


def test_it_waits_while_a_connected_source_cannot_be_read(ready, monkeypatch):
    from ruby import snapshot
    real, n = snapshot.build, []

    def build(*a, **kw):
        n.append(1)
        snap = real(*a, **kw)
        return {**snap, "coverage": [{**c, "ok": c["ok"] and not (len(n) == 2 and c["source"] == "mail")}
                                     for c in snap["coverage"]]}
    monkeypatch.setattr(snapshot, "build", build)
    nothing(ready, ready.tick(), "incomplete")
    ready.tick(T0 + timedelta(hours=1))
    assert ready.said() == [SAY["cal:d1"]]


def test_a_failed_calendar_read_sends_nothing(ready, monkeypatch):
    from ruby import snapshot
    real, n = snapshot.build, []

    def build(*a, **kw):
        n.append(1)
        return {**real(*a, **kw), **({"skip_tick": True} if len(n) == 2 else {})}
    monkeypatch.setattr(snapshot, "build", build)
    nothing(ready, ready.tick(), "skipped_source")


# ---------- "Never tell me about" ----------

def topics(*never, tell=(), extra=""):
    """The page as Ruby Controls writes it (``topicsText`` in plugin.js)."""
    parts = [f"{head}\n" + "\n".join(f"- {t}" for t in lines) for head, lines in
             (("## Tell me about", tell), ("## Never tell me about", never)) if lines]
    return "\n\n".join(parts + ([f"## Anything else Ruby should know\n{extra}"] if extra else [])) + "\n"


def test_a_topic_stops_the_idea_and_the_next_one_goes(ready):
    (ready.ws / PAGE).write_text(topics("Dentists", "Sports scores"))
    ready.tick()
    assert ready.said() == [SAY["todoist:7"]], "the switch of the notes is off: the list counts all the same"


def test_when_every_idea_is_about_a_topic_nothing_goes_and_the_day_stays_free(ready):
    (ready.ws / PAGE).write_text(topics("dentist", "library", "lunches"))
    nothing(ready, ready.tick(), "topic")
    (ready.ws / PAGE).unlink()
    ready.tick(T0 + timedelta(hours=1))
    assert ready.said() == [SAY["cal:d1"]], "no attempt was used up and nothing was stopped"


@pytest.mark.parametrize("page", [topics("Sports scores", tell=("Dentist", "Library"), extra="Mornings are for the dentist."),
                                  "", "\n", "## Never tell me about\n\n---\n"])
def test_other_topics_and_an_empty_page_change_nothing(ready, page):
    (ready.ws / PAGE).write_text(page)
    ready.tick()
    assert ready.said() == [SAY["cal:d1"]]


@pytest.mark.parametrize("damage", ["bytes", "long", "control", "folder", "link", "dangling", "locked"])
def test_a_page_that_cannot_be_read_sends_nothing(ready, damage):
    p = ready.ws / PAGE
    if damage == "folder":
        p.mkdir()
    elif damage in ("link", "dangling"):
        (ready.ws / "other.md").write_text(topics("Sports"))
        p.symlink_to(ready.ws / ("other.md" if damage == "link" else "gone.md"))
    else:
        p.write_bytes({"bytes": b"\xff\xfe", "long": b"- a\n" * 1001, "control": b"- a\x00", "locked": b"- a"}[damage])
    if damage == "locked":
        p.chmod(0)
        if os.access(p, os.R_OK):
            pytest.skip("this account reads every file")
    nothing(ready, ready.tick(), "topics_unreadable")


def test_a_topic_saved_while_the_sources_are_read_counts(ready, monkeypatch):
    from ruby import snapshot
    real, n = snapshot.build, []

    def build(*a, **kw):
        n.append(1)
        if len(n) == 2:
            (ready.ws / PAGE).write_text(topics("dentist", "library", "lunch"))
        return real(*a, **kw)
    monkeypatch.setattr(snapshot, "build", build)
    nothing(ready, ready.tick(), "topic")


def test_the_topics_are_read_again_where_the_offer_is_stored(ready, monkeypatch):
    from ruby import sender

    def late(*a, **kw):
        (ready.ws / PAGE).write_text(topics("dentist"))
        return False
    monkeypatch.setattr(sender, "delivered_today", late)
    nothing(ready, ready.tick(), "topic")
    assert not ready.sql("SELECT 1 FROM sqlite_master WHERE name = 'prep_idea_offers'")


def test_nothing_from_the_page_leaves_it(ready, caplog):
    (ready.ws / PAGE).write_text(topics("Dentist", "Zanzibar quilts"))
    router, transport, clock = make_router(ready_script(decision("silent")))
    by = {"calendar": [DENTIST], "todoist": [LIBRARY], "mail": [LUNCH]}
    rec = tick.run(now=T0, collectors=collectors(by), judge_router=router, clock=clock.monotonic, transport=ready.tg)
    assert ready.said() == [SAY["todoist:7"]] and rec["prep_offer"] == "confirmed"
    conn = store.open_store(ready.ws)
    kept = "\n".join(conn.iterdump())
    conn.close()
    files = b"".join(p.read_bytes() for p in ready.ws.parent.rglob("*") if p.is_file() and p.name != PAGE)
    shown = json.dumps(ready.bridge("prep_state", now=T0 + timedelta(minutes=1)))
    seen = (kept, files.decode("utf-8", "replace"), shown, str(rec), str(transport.posts()), str(ready.tg.calls), caplog.text)
    assert transport.posts() and not [s for s in seen if "zanzibar" in s.lower() or "quilt" in s.lower()]


def why(page, title="Dentist", kind="meeting", **rec):
    from ruby import prep_offers
    start = None if kind == "reply" else T0 + DAY
    text = P.sentence(kind, "checklist", title, start, True, T0.date())
    return prep_offers._about(page, {**rec, ("subject" if kind == "reply" else "title"): title}, kind, text)


@pytest.mark.parametrize("topic,title", [
    ("dentist", "DENTIST"), ("Dentists", "Dentist, 2nd floor"), ("party", "Two parties"), ("Classes", "Yoga class"), ("class", "Classes"),
    ("tax", "Taxes: call Ana"), ("Mom’s birthday", "Mom's lunch"), ("moms", "Mom’s lunch"), ("Sports scores", "Sports day"),
    ("anything about my ex, Sam", "Coffee with Sam"), ("check-ups", "Checkup"), ("checkup", "Check-up"), ("café", "Cafe visit"),
    ("Cafe", "Café visit"), ("piñatas", "Pinata"), ("Pinata", "Piñata for Leo"), ("IT", "Ask it desk"), ("The Who", "The Who live"), ("体育", "看体育新闻"), ("⚽", "⚽ with Leo"),
    ("Route 66", "Route map"), ("401k", "401k form"), ("TVs", "TV licence"), ("ＢＯＯＫ club", "Book return")])
def test_what_counts_as_a_topic(topic, title):
    assert why(topics(topic), title)


@pytest.mark.parametrize("topic,title", [
    ("art", "Party"), ("Party", "Art"), ("car", "Scarf fitting"), ("news", "New shoes"), ("The Who", "The dentist"),
    ("anything about the garden", "The dentist and the bank"), ("things to help me with", "Dentist"), ("It", "Item"),
    ("Football", "Foot doctor"), ("not before 9", "Dentist at 9")])
def test_what_does_not(topic, title):
    assert not why(topics(topic), title)


def test_the_kind_of_item_and_where_it_is_kept_count_too():
    assert why(topics("emails"), "Saturday", "reply") and why(topics("Replies"), "Saturday", "reply")
    assert why(topics("calendar events")) and not why(topics("emails"))
    assert why(topics("checklists")), "the words Ruby would say"
    assert why(topics("soccer"), "Practice", calendar="Soccer team") and why(topics("clinic"), location="Elm Clinic")
    assert why(topics("taxes"), "Call Ana", "task", project="Tax 2026") and not why(topics("prepared"))


@pytest.mark.parametrize("page,about", [
    ("# Tell me about\nDentist\n\n# Never tell me about\nSports\n\n# When\nNot when I see the dentist\n\n# How\nNo dentist jokes\n", False),
    ("# Never tell me about\nThe dentist\n\n# When\nMornings\n", True), ("## never tell me about: ##\n* dentist\n", True),
    (topics(tell=("Bills",), extra="Please don't bring up the dentist."), True), (topics(extra="I like my dentist."), False),
    ("Leave the dentist out of it.\n", True), ("Never tell me about: dentist, sports\n", True), ("## Private\nDentist\n", True),
    ("## Never tell me about\n### Health\n- dentist\n", True), ("I work from home.\n", False)])
def test_pages_written_in_other_ways(page, about):
    """Text outside the known parts is taken as something to leave out: when unsure, nothing is sent."""
    assert bool(why(page)) is about


# ---------- next to Ruby's other features ----------

def deliver(w, ref, text, now):
    """An ordinary message through the sender: ``(offer id, message id)``."""
    conn = store.open_store(w.ws)
    oid = store.create_offer(conn, tag=store.next_offer_tag(conn), lane="personal", item_ref=ref, text=text, now=now,
                             band="weekday", expires_at=now + timedelta(hours=8))
    assert sender.deliver_offer(conn, oid, data=w.ws, now=now, transport=w.tg, revalidate=lambda x: Verdict(True),
                                work_taint=False) == "confirmed"
    conn.close()
    return oid, str(w.tg.next_id)


@pytest.mark.parametrize("ideas", [False, True])
def test_go_still_approves_an_action_after_an_idea(world, tmp_path, monkeypatch, ideas):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    world.reviews().night(N_DENTIST)
    if ideas:
        world.on().tick()
    assert len(world.tg.calls) == ideas
    at = T0 + timedelta(hours=2)
    oid, mid = deliver(world, "todoist:101", "An invented chore is overdue. Reply go and I'll move 1 Todoist task to Mon Nov 30 "
                                             "(undo within 24 h).", at)
    conn = store.open_store(world.ws)
    acting.set_level(conn, "todoist.reschedule", "ask", by="t", now=T0 - DAY, override=True)
    seen = protocol.fingerprint({"id": "101", "content": "Invented chore", "due": {"date": "2026-11-20"}})
    acting.create_proposal(conn, kind="judge", action_type="todoist.reschedule", level="ask", offer_id=oid, now=at,
                           plan=[{"id": "101", "seen": seen, "due_date": "2026-11-30"}], origin_lane="personal",
                           reason_ref="todoist:101", evidence_sources=["todoist"])
    out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                        reply_to_message_id=mid, text="go", now=at + timedelta(minutes=2), sender_id=CHAT,
                                        allowed_users={CHAT}, message_id="980")
    conn.close()
    assert out["request"] == "requested" and len(incoming(root)) == 1


@pytest.mark.parametrize("first", ["idea", "lookup"])
def test_an_idea_and_a_web_lookup_work_in_either_order(ready, first):
    from ruby.prep import collect as pc

    def lookup(now):
        oid, mid = deliver(ready, "todoist:55", "The Lantern Choir tickets are still on your list.", now)
        conn = store.open_store(ready.ws)
        pc.bind_offer(conn, offer_id=oid, item={"ref": "todoist:55"}, params={"name": "The Lantern Choir", "city": "Riverton"}, now=now)
        conn.close()
        return mid
    mid = lookup(T0 - timedelta(hours=2)) if first == "lookup" else None
    ready.tick()
    assert SAY["cal:d1"] in ready.said()
    mid = mid or lookup(T0 + timedelta(hours=2))
    conn = store.open_store(ready.ws)
    assert pc._bound(conn, CHAT, mid)["state"] == "offered"
    conn.close()


BILL = task(77, "2026-11-24", title="Pay the piano tuner")


def slow_tick(w, now, records, doc=None):
    """A check whose calendar takes 3 seconds, as real ones do: an idea goes out a little later in its check."""
    router, _, clock = make_router(ready_script(doc or decision("silent")))
    by = {}
    for r in records:
        by.setdefault(r["source"], []).append(r)
    dates = by.pop("calendar", [])

    def calendar(i):
        clock.sleep(3)
        return dates
    return tick.run(now=now, collectors=collectors({**by, "calendar": calendar}), judge_router=router, clock=clock.monotonic,
                    transport=w.tg)


@pytest.mark.parametrize("level,start,most", [(None, 10, 60), ("balanced", 10, 120), ("active", 10, 60), ("close", 10, 60),
                                              ("quiet", 9.5, 180), ("balanced", 19, 120), ("close", 19, 60)])
def test_the_next_real_message_waits_only_the_usual_gap_after_an_idea(ready, level, start, most):
    if level:
        from test_hours_floor import _save, v4
        _save(ready.ws, v4(default=level), T0 - timedelta(hours=2))
    start = et(2026, 11, 24, int(start), int(start % 1 * 60))
    slow_tick(ready, start, (DENTIST, LUNCH))
    assert ready.said() == [SAY["cal:d1"]]
    say = decision("offer", "todoist:77", "The piano tuner is due to be paid today.")
    for m in range(30, most + 1, 30):
        rec = slow_tick(ready, start + timedelta(minutes=m), (DENTIST, LUNCH, BILL), say)
    assert len(ready.tg.calls) == 2, rec["reason"]


# ---------- a host relay collects the text later ----------

@pytest.fixture
def relay(world):
    from ruby.missions import permissions
    os.chmod(world.ws, 0o700)
    permissions.check_dir(world.ws)
    kw = dict(host="parent", platform="discord", target_sha256="a" * 64, now=T0 - DAY)
    host_relay.enable(world.ws, confirm=host_relay.enable(world.ws, **kw)["confirm_relay"], **kw)
    return world.reviews(useful=14, not_useful=6).night(N_DENTIST).on()


def take(w, now):
    conn = store.open_store(w.ws)
    try:
        return [t["text"] for t in host_relay.take(conn, data=w.ws, generation=1, now=now)]
    finally:
        conn.close()


CLINIC = {**DENTIST, "location": "Elm Clinic"}


@pytest.mark.parametrize("change", ["nothing", "other topic", "off", "bar", "pass off", "pass unreadable", "topic", "place", "notes unreadable"])
def test_what_changes_before_the_host_collects_it_counts(relay, change):
    assert relay.tick(records=(CLINIC,))["prep_offer"] == "unconfirmed"
    later = T0 + timedelta(minutes=10)
    if change == "off":
        assert relay.bridge("prep_offers", {"on": False}, now=later)["on"] is False
    elif change == "bar":
        one = relay.sql("SELECT need_id FROM prep_reviews WHERE answer = 'useful' LIMIT 1")[0][0]
        assert relay.bridge("prep_review", {"id": one, "answer": "not_useful"}, now=later)["met"] is False
    elif change == "pass off":
        relay.put("controls/prep.json", {"schema": "ruby-prep/v1", "mode": "off"})
    elif change == "pass unreadable":
        (relay.ws / "controls/prep.json").write_text("{")
    elif change in ("topic", "place", "other topic"):
        (relay.ws / PAGE).write_text(topics({"topic": "dentists", "place": "clinic", "other topic": "sports"}[change]))
    elif change == "notes unreadable":
        (relay.ws / PAGE).write_bytes(b"\xff\xfe")
    got = take(relay, T0 + timedelta(minutes=50))
    goes = change in ("nothing", "other topic")
    assert [SAY["cal:d1"] in t for t in got] == [True] * goes
    if not goes:
        assert relay.sql("SELECT status, error FROM deliveries WHERE transport LIKE 'native:%'") == [("not_sent", "native:idea_stopped")]
        assert relay.offers()[-1][2] == "expired"


def test_an_ordinary_relayed_message_does_not_depend_on_the_choice(relay):
    doc = decision("offer", "todoist:77", "The piano tuner is due to be paid today.")
    assert relay.tick(records=(BILL,), doc=doc)["reason"] == "unconfirmed"
    relay.bridge("prep_offers", {"on": False}, now=T0)
    (relay.ws / PAGE).write_text(topics("piano"))
    assert len(take(relay, T0 + timedelta(minutes=5))) == 1


# ---------- the page says why none arrives ----------

def held(w, now=T0):
    return w.bridge("prep_state", now=now + timedelta(minutes=1))["offers"]["held"]


def broken(name):
    from ruby.collectors import base
    return {name: lambda cfg, now: base.failed(name, "timeout")}


def tick_with(w, now, extra):
    router, _, clock = make_router(ready_script(decision("silent")))
    return tick.run(now=now, collectors={**collectors({"calendar": [DENTIST]}), **extra}, judge_router=router, clock=clock.monotonic,
                    transport=w.tg)


@pytest.mark.parametrize("source", ["weather", "calendar"])
def test_a_source_that_cannot_be_read_is_reported_until_an_idea_goes(ready, source):
    assert held(ready) is None
    tick_with(ready, T0, broken(source))
    assert held(ready) == "source" and ready.tg.calls == []
    assert held(ready, T0 + timedelta(hours=25)) is None, "yesterday's reason is not today's"
    tick_with(ready, T0 + timedelta(hours=1), {})
    assert ready.said() == [SAY["cal:d1"]] and held(ready, T0 + timedelta(hours=1)) is None


def test_work_seen_without_imessage_is_reported_and_forgotten_when_the_choice_changes(world):
    world.reviews().night(need("cal:d1", work_seen=1)).on()
    world.tick()
    assert held(world) == "work"
    doc = decision("offer", "todoist:77", "The piano tuner is due to be paid today.")
    assert world.tick(T0 + timedelta(hours=1), records=(DENTIST, BILL), doc=doc)["prep_offer"] == "not_quiet"
    assert held(world, T0 + timedelta(hours=1)) == "work", "a check that had something else to say learned nothing new"
    world.bridge("prep_offers", {"on": False})
    assert held(world) is None
    world.on()
    assert held(world) is None


def test_no_idea_and_a_topic_report_nothing(world):
    world.reviews().on()
    tick_with(world, T0, broken("weather"))
    assert held(world) is None, "there was no idea to hold back"
    world.night(N_DENTIST)
    (world.ws / PAGE).write_text(topics("dentist"))
    nothing(world, world.tick(T0 + timedelta(hours=1)), "topic")
    assert held(world, T0 + timedelta(hours=1)) is None


def test_practice_mode_is_reported_and_has_no_channel_to_wait_for(world):
    world.reviews().night(need("cal:d1", work_seen=1)).on()
    world.tick()
    paths.set_mode(world.ws, "shadow", by="test", now=T0)
    assert world.bridge("prep_state", now=T0)["offers"] == {"on": True, "practice": True, "held": None}


# ---------- boundaries ----------

def test_an_error_in_the_step_never_fails_the_check(ready, monkeypatch):
    from ruby import prep_offers

    def boom(*a, **kw):
        raise RuntimeError("Dentist")
    monkeypatch.setattr(prep_offers, "_ideas", boom)
    rec = ready.tick()
    assert rec["prep_offer"] == "error:RuntimeError" and rec["decision"] == "model_silent"


def test_an_older_ruby_ignores_the_new_tables(ready):
    ready.tick()
    assert ready.sql("PRAGMA user_version") == [(store.SCHEMA_VERSION,)]


def test_the_bridge_side_loads_nothing_that_can_send():
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import ruby.prep_offers; "
            "print(json.dumps(sorted(m for m in sys.modules if m.startswith('ruby'))))")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(REPO)], capture_output=True, text=True, timeout=60)
    from test_p1_anticipate import FORBIDDEN
    assert p.returncode == 0, p.stderr
    assert not [m for m in json.loads(p.stdout) if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)]


def test_the_addendum_is_pinned_and_the_first_one_is_unchanged(world):
    design = REPO / "docs" / "design"
    d = world.bridge("describe")
    sha = hashlib.sha256((design / "controls-contract-v5-prep-offers.md").read_bytes()).hexdigest()
    assert d["prep_offers_contract"] == {"schema": "ruby-controls/v5-prep-offers", "sha256": sha}
    assert d["prep_contract"]["sha256"] == "3f1ad31e981f79e66b514e7ed8468c8a07e2c12a995db9f81ac70e711731030e" \
        == hashlib.sha256((design / "controls-contract-v5-prep.md").read_bytes()).hexdigest()
