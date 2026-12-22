"""Opt-in ``judge.json`` ``english_only``: model wording that is not recognisably English is not sent. The checks on offers, promises, practice notes and reply
lines read English only, so the message is built from the record instead.

The tick tests drive the real tick entry point (``tick.run``) with a fake clock, a fake router transport (the fake
model) and a fake Telegram. Every text and record is invented.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from judge_helpers import bill, cal, decision, mail, ready_script, task, travel
from send_helpers import FakeTelegram
from test_day_suggestion import qroot  # noqa: F401
from test_r6_work_offer import WORK_TASK, _offer
from test_tick_judge import T0, run, setup  # noqa: F401  (setup = fixture)
from test_tuning_r2 import PERMIT, SHELVES, TEMPLATE, offer, one_tick, question, texts, world
from ruby import judge, judge_tick, offer_text

ON = {"english_only": True}

CARD = task(1, "2026-11-23", title="Renew library card")
LABELS = task(2, "2026-11-23", lane="business", title="Order the shelf labels")
SOON = cal("soon", "2026-11-23T09:30:00-05:00", title="Zahnarzt Dr. Beispiel")      # 30 minutes after T0
BIN_DAY = task(3, "2026-11-23", title="Müllabfuhr: Tonne an die Straße stellen")

# language -> (promise, offer, practice note, reply line), each something the English checks would have removed
UNREAD = {
    "German": ("Ich schreibe die Notiz an die Praxis.", "Soll ich dir die Notiz schreiben?",
               "(Übung: Ich würde die Aufgabe auf p1 setzen; nichts ändert sich.)",
               "Antworte mit go und ich verschiebe es auf Samstag."),
    "Spanish": ("Puedo escribir la nota para la clínica.", "¿Quieres que escriba la nota?",
                "(Práctica: cambiaría la tarea a p1; nada cambia.)", "Responde go y lo muevo al sábado."),
    "French": ("Je peux rédiger la note pour la clinique.", "Veux-tu que je rédige la note ?",
               "(Exercice : je mettrais la tâche en p1 ; rien ne change.)", "Réponds go et je le déplace à samedi."),
    "Portuguese": ("Posso escrever a nota para a clínica.", "Quer que eu escreva a nota?",
                   "(Prática: eu mudaria a tarefa para p1; nada muda.)", "Responda go e eu mudo para sábado."),
    "Italian": ("Posso scrivere la nota per la clinica.", "Vuoi che scriva la nota?",
                "(Prova: metterei l'attività a p1; non cambia nulla.)", "Rispondi go e lo sposto a sabato."),
    "Dutch": ("Ik kan de notitie voor de kliniek schrijven.", "Zal ik de notitie voor je schrijven?",
              "(Oefening: ik zou de taak op p1 zetten; er verandert niets.)",
              "Antwoord go en ik verplaats het naar zaterdag."),
    "Japanese": ("クリニックへのメモを書きます。", "メモを書きましょうか？",
                 "（練習：タスクをp1にします。何も変わりません。）", "goと返信すれば土曜日に移します。"),
    "Arabic": ("يمكنني كتابة الملاحظة للعيادة.", "هل تريد أن أكتب الملاحظة؟",
               "(تدريب: سأجعل المهمة p1؛ لا شيء يتغير.)", "رد go وسأنقلها إلى يوم السبت."),
}
ALL = [(lang, text) for lang, rows in UNREAD.items() for text in rows]
IDS = [f"{lang}-{kind}" for lang in UNREAD for kind in ("promise", "offer", "note", "reply")]


def judged(item, text, kind="offer", others=(), **extra):
    doc = {**decision(kind, item["ref"], text, lane=item["lane"]), **extra}
    if kind == "question":
        doc.update(question_category=extra.get("question_category", "preference"), question_topic="topic")
    records = {}
    for rec in (item, *others):
        records.setdefault({"almanac_travel": "travel"}.get(rec["source"], rec["source"]), []).append(rec)
    return run(T0, records, ready_script(doc))[0]


# ---------------------------------------------------------------- the message that is sent

@pytest.mark.parametrize("lang,text", ALL, ids=IDS)
@pytest.mark.parametrize("item,want", [
    (CARD, "Reminder: Renew library card — due today."), (LABELS, "Reminder: Order the shelf labels — due today."),
    (WORK_TASK, "A WORK item needs you today — check WORK tasks."),
], ids=["personal", "business", "work"])
def test_an_unread_wording_is_replaced_by_the_records_own_in_every_lane(setup, item, want, lang, text):
    data = setup(judge_cfg=ON)
    rec = judged(item, text)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared"), rec
    assert _offer(data)[0]["text"] == want and rec["guard_codes"][0] == "language"


@pytest.mark.parametrize("lang", UNREAD)
def test_an_unread_sentence_after_an_english_one_is_not_sent_either(setup, lang):
    data = setup(judge_cfg=ON)
    judged(CARD, "The library card is still open. " + UNREAD[lang][0])
    assert _offer(data)[0]["text"] == "Reminder: Renew library card — due today."


def test_the_text_that_leaves_in_pilot_mode_is_the_records_own(data_dir, qroot):
    world(data_dir, mode="pilot", judge_cfg=ON)
    tg = FakeTelegram()
    row, _ = one_tick(data_dir, offer(UNREAD["German"][0], ref="todoist:103"), {"todoist": [SHELVES]}, telegram=tg)
    assert row["outcome"] == "sent" and len(tg.calls) == 1, row
    assert texts(data_dir) == ["Reminder: Sort the garage shelves — due Sun Nov 29."]


def test_an_accepted_action_keeps_the_codes_own_note(data_dir):
    world(data_dir, judge_cfg=ON)
    row, _ = one_tick(data_dir, offer(UNREAD["Spanish"][3], priority="p1"), {"todoist": [PERMIT]})
    assert row["action_outcome"] == "practice", row
    text = texts(data_dir)[0]
    assert text.startswith("Reminder: File the November permit") and text.count("(Practice: I would set") == 1


def test_a_bill_is_named_by_its_payee(setup):
    data = setup(judge_cfg=ON)
    judged(bill("water", "2026-11-23"), UNREAD["Italian"][0])
    assert _offer(data)[0]["text"] == "Reminder: Water utility — due today."


# ---------------------------------------------------------------- silences stay, time-critical items too

@pytest.mark.parametrize("level", TEMPLATE)
def test_a_level_that_drops_a_message_whose_only_question_was_removed_still_does(data_dir, level):
    world(data_dir, level=level, judge_cfg=ON)
    row, _ = one_tick(data_dir, offer(UNREAD["Dutch"][1], ref="todoist:103"), {"todoist": [SHELVES]})
    assert (row["reason"], row["outcome"]) == ("guard_emptied", "dropped") and texts(data_dir) == [], row


@pytest.mark.parametrize("lang", UNREAD)
def test_an_unread_question_is_not_asked(setup, lang):
    data = setup(judge_cfg=ON)
    rec = judged(CARD, UNREAD[lang][1], "question")
    assert (rec["decision"], rec["reason"], rec["outcome"]) == ("question", "guard_language", "dropped"), rec
    assert _offer(data) == []


@pytest.mark.parametrize("kind", ["offer", "question"])
@pytest.mark.parametrize("lang,text", ALL, ids=IDS)
def test_a_time_critical_event_is_still_sent_with_its_time(setup, lang, text, kind):
    data = setup(judge_cfg=ON)
    rec = judged(SOON, text, kind)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared"), rec
    assert _offer(data)[0]["text"] == "Zahnarzt Dr. Beispiel — today at 9:30 AM."


def test_a_leave_by_is_still_sent_and_names_its_event(setup):
    data = setup(judge_cfg=ON)
    event = cal("trip", "2026-11-23T10:15:00-05:00", title="Zahnarzt Dr. Beispiel")
    rec = judged(travel("trip", "2026-11-23T08:55:00-05:00"), "Du musst jetzt los, ich schreibe der Praxis.",
                 others=[event])
    assert rec["outcome"] == "prepared", rec
    assert _offer(data)[0]["text"] == "Time to leave for Zahnarzt Dr. Beispiel."


@pytest.mark.parametrize("item", [
    mail(12, "Garden club minutes", body="The minutes are attached."),
    travel("trip", "2026-11-23T11:55:00-05:00"),          # not yet time to leave
], ids=["mail", "travel"])
def test_an_item_without_a_name_of_its_own_gets_no_empty_reminder(setup, item):
    data = setup(judge_cfg=ON)
    rec = judged(item, UNREAD["German"][0], others=[cal("trip", "2026-11-23T13:15:00-05:00")])
    assert (rec["reason"], rec["outcome"]) == ("guard_unnamed", "dropped") and _offer(data) == [], rec


def test_a_time_critical_health_question_never_names_the_item(setup):
    data = setup(judge_cfg=ON)
    rec = judged(SOON, UNREAD["German"][1], "question", question_category="health")
    assert rec["reason"] == "guard_language" and _offer(data) == [], rec


# ---------------------------------------------------------------- English is unchanged

@pytest.mark.parametrize("item,text", [
    (BIN_DAY, "Müllabfuhr: Tonne an die Straße stellen is still open."), (BIN_DAY, "The Müllabfuhr task is still open."),
    (CARD, "Library card: renew online?"), (CARD, "Quick win: the library card."),
    (mail(12, "Können wir den Termin verschieben?"), "The mail “Können wir den Termin verschieben?” needs a reply."),
    (mail(13, "明日の予約について"), "明日の予約について is still unread."),
])
def test_an_english_message_is_sent_as_written_even_with_a_title_in_another_language(setup, item, text):
    data = setup(judge_cfg=ON)
    rec = judged(item, text)
    assert "language" not in rec["guard_codes"] and _offer(data)[0]["text"] == text, rec


@pytest.mark.parametrize("text", [
    "", "Done yet?", "Trash night.", "Gym bag packed?", "Oil change overdue.", "Dentist at 3.", "Rent went out?",
    "Groceries, laundry, vacuum, dishes.", "Smoke detector batteries.", "Cello strings, rosin, tuner.",
    "Passport renewal forms need two photos.", "Lunch with Giuseppe at Trattoria Bellini.", "Jury duty notice came.",
    "The sushi order from Café Zoë is ready.", "Cat litter, wipes, detergent.", "Tomato seedlings want bigger pots.",
    "Dinner at Le Petit Jardin is confirmed.", "Swap the furnace filter — five minutes, tops.",
])
def test_short_english_is_recognised(text):
    assert offer_text.recognised_english(text, {})


def test_the_title_of_another_shown_record_may_be_in_any_language():
    text = "Müllabfuhr: Tonne an die Straße stellen comes first."
    assert offer_text.recognised_english(text, CARD, [CARD, BIN_DAY])
    assert not offer_text.recognised_english(text, CARD, [CARD])


def test_an_english_word_or_two_does_not_make_a_text_english():
    assert not offer_text.recognised_english("Ich kann das per email and fax für dich erledigen.", CARD)


@pytest.mark.parametrize("lang,text", ALL, ids=IDS)
def test_other_languages_are_not(lang, text):
    assert not offer_text.recognised_english(text, {})


# ---------------------------------------------------------------- off by default: nothing of it runs

def test_the_setting_is_off_by_default_and_a_boolean():
    assert judge.parse_config({})["english_only"] is False
    assert judge.parse_config(ON)["english_only"] is True
    for bad in (1, 0, "true", None, []):
        with pytest.raises(judge.ConfigError):
            judge.parse_config({"english_only": bad})


@pytest.mark.parametrize("cfg", [None, {}, {"english_only": False}])
@pytest.mark.parametrize("kind", ["offer", "question"])
def test_without_the_setting_nothing_of_it_runs_and_the_wording_is_kept(setup, monkeypatch, cfg, kind):
    def refuse(*a, **k):
        raise AssertionError("ran without the setting")
    monkeypatch.setattr(offer_text, "recognised_english", refuse)
    monkeypatch.setattr(judge_tick, "_unread", refuse)
    monkeypatch.setattr(judge_tick, "_record_wording", refuse)
    data = setup(judge_cfg=cfg)
    text = "Der Bibliotheksausweis ist heute dran." if kind == "offer" else "Soll der Bibliotheksausweis heute dran sein?"
    rec = judged(CARD, text, kind)
    assert (rec["decision"], rec["outcome"]) == (kind, "prepared") and "language" not in (rec.get("guard_codes") or ()), rec
    assert text in _offer(data)[0]["text"]


# ---------------------------------------------------------------- a dropped question and another item's wake

def checks(times, records):
    """The model asks the same unread question about the library card at every check -> reasons."""
    doc = {**decision("question", CARD["ref"], UNREAD["German"][1]), "question_category": "preference",
           "question_topic": "topic"}
    return [run(T0 + timedelta(minutes=m), {"todoist": records}, ready_script(doc))[0]["reason"] for m in times]


def test_a_dropped_question_does_not_postpone_a_task_with_a_time_later_today(setup):
    setup(judge_cfg=ON)
    bank = task(4, "2026-11-23T10:15:00-05:00", title="Call the bank")
    assert checks((0, 30, 60, 90, 120), [CARD, bank]) == ["guard_language"] * 4 + ["no_change"]


def test_a_dropped_question_is_not_asked_again_on_an_unchanged_day(setup):
    setup(judge_cfg=ON)
    assert checks((0, 30, 60), [CARD]) == ["guard_language", "no_change", "no_change"]


# ---------------------------------------------------------------- titles no wording may repeat

@pytest.mark.parametrize("title", ["Due diligence call", "Deadline review with Sam", "14 Elm Street viewing",
                                   "Now or never club"])
@pytest.mark.parametrize("kind", ["offer", "question"])
def test_an_event_within_the_hour_is_sent_without_a_title_that_cannot_be_repeated(setup, title, kind):
    data = setup(judge_cfg=ON)
    rec = judged(cal("soon", "2026-11-23T09:30:00-05:00", title=title), "Ich schreibe die Notiz an die Praxis.", kind)
    assert (rec["decision"], rec["outcome"]) == ("offer", "prepared"), rec
    assert _offer(data)[0]["text"] == "You have an event today at 9:30 AM."


@pytest.mark.parametrize("extra", [{"lane": "work"}, {"local_only": True}], ids=["work", "local_only"])
def test_a_leave_by_never_names_a_restricted_event(extra):
    event = cal("trip", "2026-11-23T10:15:00-05:00", title="Zahnarzt Dr. Beispiel", **extra)
    trip = travel("trip", "2026-11-23T08:55:00-05:00")
    assert judge_tick._record_wording(trip, {event["ref"]: event}, T0, True) == ""
    assert "Beispiel" not in judge_tick._untitled_wording(trip, T0)


@pytest.mark.parametrize("title", ["Visit 14 Elm Street", "Pay today or never", "Rent due Friday"])
def test_a_task_that_cannot_be_named_is_one_silence_not_a_request_at_every_check(setup, title):
    data = setup(judge_cfg=ON)
    item = task(5, "2026-11-23", title=title)
    assert offers((0, 30, 60), [item], item) == ["guard_unnamed", "no_change", "no_change"] and _offer(data) == []


# ---------------------------------------------------------------- a dropped offer and another item's wake

NAMELESS = mail(12, "Garden club minutes", body="The minutes are attached.")
BANK = task(4, "2026-11-23T10:15:00-05:00", title="Call the bank")


def offers(times, records, item):
    by = {}
    for rec in records:
        by.setdefault(rec["source"], []).append(rec)
    doc = decision("offer", item["ref"], UNREAD["German"][1], lane=item["lane"])
    return [run(T0 + timedelta(minutes=m), by, ready_script(doc))[0]["reason"] for m in times]


def test_a_dropped_offer_does_not_postpone_a_task_with_a_time_later_today(setup):
    setup(judge_cfg=ON)
    assert offers((0, 30, 60), [NAMELESS, BANK], NAMELESS) == ["guard_unnamed"] * 3


@pytest.mark.parametrize("cfg,want", [(None, ["guard_emptied", "no_change"]), (ON, ["guard_emptied"] * 2)])
def test_only_the_setting_keeps_the_wake_after_an_emptied_offer(data_dir, cfg, want):
    world(data_dir, level="balanced", judge_cfg=cfg)
    text = "Want me to write the note?" if cfg is None else UNREAD["German"][1]
    timed = {**BANK, "due": "2026-11-23T20:15:00-05:00"}
    doc = decision("offer", CARD["ref"], text)
    got = [run(T0 + timedelta(minutes=m), {"todoist": [CARD, timed]}, ready_script(doc))[0]["reason"] for m in (0, 60)]
    assert got == want


# ---------------------------------------------------------------- scripts whose vowel signs split words

@pytest.mark.parametrize("text", [
    "मैं आपके लिए नोट लिख दूँगा।", "मैं नोट लिख दूँ?", "আমি নোটটি লিখে দেব।", "ਮੈਂ ਤੁਹਾਡੇ ਲਈ ਨੋਟ ਲਿਖ ਦੇਵਾਂਗਾ।",
    "நான் குறிப்பை எழுதுகிறேன்.", "Я напишу записку врачу."])
def test_short_promises_in_other_scripts_are_not_english(text):
    assert not offer_text.recognised_english(text, {})


@pytest.mark.parametrize("text", ["Call Мария.", "Lunch with प्रिया at noon.", "Dinner at 鼎泰豐 tonight."])
def test_a_name_in_another_script_does_not_make_an_english_text_foreign(text):
    assert offer_text.recognised_english(text, {})
