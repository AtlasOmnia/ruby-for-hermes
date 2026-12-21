"""Real offline ticks, scripted model decisions and reopened shadow stores."""
import json
from contextlib import closing

from judge_helpers import decision
from test_loop_ledger import at, world
from ruby import store, tick
from ruby.router import RouterResult

NOW = at(1, 6)
REF = "scan:trail"


class Script:
    def __init__(self, answer):
        self.answer = answer

    def wait_ready(self, *args, **kwargs):
        return RouterResult("ok")

    def complete(self, messages, *args, **kwargs):
        assert REF in messages[-1]["content"]
        return RouterResult("ok", self.answer)


def fire(world, wording, *, due="2027-01-06", lane="personal", local=False, source="Trail walk", **extra):
    with closing(store.open_store(world.data)) as db, db:
        # M1: a scan due date is shown only with its ``confirmed_due`` proof (Beta 10.5 ``schedule_evidence``)
        db.execute("INSERT INTO candidates(item_ref,lane,source,status,kind,text,due,payload,local_only,created_at) "
                   "VALUES (?,?,'session_scan','open','follow_up',?,?,?,?,?)",
                   (REF, lane, source, due, json.dumps({"confirmed_due": due}) if due else None, local,
                    store.iso(NOW)))
    answer = dict(decision("offer", REF, wording, lane=lane), **extra)
    rec = tick.run(now=NOW, judge_router=Script(answer), clock=lambda: 0)
    with closing(store.open_store(world.data)) as db:
        assert not db.execute("SELECT 1 FROM deliveries").fetchone()
        assert not db.execute("SELECT 1 FROM proposals").fetchone()
        rows = list(map(tuple, db.execute("SELECT text,shadow,time_critical FROM offers")))
        asked = list(map(tuple, db.execute("SELECT state FROM commitments")))
    return rec, rows, asked


def test_rejected_action_text_names_no_action(world):
    proposal = dict(action_type="todoist.set_priority", reason_ref=REF,
                    params={"tasks": [{"ref": REF, "priority": "p1"}]})
    rec, rows, _ = fire(world, "Trail walk today. Want me to bump its priority?", proposed_action=proposal)
    assert rec["action_outcome"].startswith("rejected:") and "error:" not in rec["action_outcome"]
    assert rows == [("Trail walk today.", 1, 0)]
    assert rec["guard_codes"] == ("unbound_action",)


def test_unproposed_action_offer_in_text_removed(world):
    rec, rows, _ = fire(world, "I can reschedule it. Bring boots.")
    assert rows == [("Bring boots.", 1, 0)]
    assert rec["reason"] == "shadow_prepared"


def test_dated_offer_never_dropped_by_guard(world):
    rec, rows, _ = fire(world, "Shall I move it? I'll cancel it.")
    assert rec["reason"] == "shadow_prepared"
    assert rows == [("Reminder: Trail walk — due today.", 1, 0)]
    assert rec["guard_codes"] == ("unbound_action", "reminder") and not rec.get("render_step")


def test_ask_when_with_question_is_single_question(world):
    rec, rows, asked = fire(world, "Ready for the walk?", ask_when=True)
    assert rows == [("Ready for the walk?", 1, 0)]
    assert not asked and rec["guard_codes"] == ("ask_skipped",)


def test_model_time_critical_never_persists(world):
    rec, rows, _ = fire(world, "Bring boots.", due=None, time_critical=True)
    assert rec["reason"] == "shadow_prepared" and rows == [("Bring boots.", 1, 0)]


def test_work_fallback_uses_pointer(world):
    rec, rows, asked = fire(world, "Shall I send it?", lane="work", ask_when=True)
    assert rows == [("A WORK item needs you today — check WORK mail/calendar.", 1, 0)]
    assert not asked and rec["reason"] == "shadow_prepared"


def test_local_only_still_refused(world):
    rec, rows, asked = fire(world, "I can move it.", local=True, ask_when=True)
    assert rec["reason"] == "validator:pointer_only_template" and not rows and not asked


def test_reminder_must_pass_validator(world):
    rec, rows, _ = fire(world, "I can move it.", source="I already booked it")
    assert rec["reason"] == "validator:completed_action_claim" and not rows


def test_unsupported_pressure_removed(world):
    rec, rows, _ = fire(world, "Last chance! Bring boots.", due=None)
    assert rows == [("Bring boots.", 1, 0)] and rec["guard_codes"] == ("pressure",)

def test_shadow_scan_uses_neutral_work_pointer_even_without_removal(world):
    rec, rows, asked = fire(world, "Check the payroll file.", lane="work", source="Payroll file",
                            due=None, ask_when=True)
    assert rec["reason"] == "shadow_prepared" and not asked
    assert rows == [("Check WORK mail/calendar.", 1, 0)]


def test_shadow_stacked_questions_do_not_invite_another(world):
    rec, rows, asked = fire(world, "Ready? Need a hand?", ask_when=True)
    assert rec["reason"] == "shadow_prepared" and not asked
    assert rows == [("Reminder: Trail walk — due today.", 1, 0)]

from test_proposed_action import qroot


def test_valid_action_records_one_practice_proposal_only(data_dir, qroot):
    from test_proposed_action import T0, _tick, offer_doc, pa, acting, TYPE, paths, write_env, overdue_records, timedelta
    paths.set_mode(data_dir, 'shadow', by='t', now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    with closing(store.open_store(data_dir)) as db:
        acting.set_level(db, TYPE, 'ask', by='j', now=T0 - timedelta(days=1), override=True)
    rec, tg, _ = _tick(data_dir, overdue_records(3, 0), offer_doc(pa(), text='Two chores are overdue.'))
    assert rec['action_outcome'] == 'practice' and not tg.calls
    with closing(store.open_store(data_dir)) as db:
        assert db.execute('SELECT count(*) FROM proposals').fetchone()[0] == 1
        assert not db.execute('SELECT 1 FROM deliveries UNION ALL SELECT 1 FROM send_ledger').fetchone()
        row, = db.execute('SELECT text,shadow FROM offers')
        assert row[1] == 1 and 'would move 2 Todoist tasks' in row[0]
