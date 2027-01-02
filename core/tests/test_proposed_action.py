"""S10 repair: Ruby finds problems herself. There is no behaviour-specific acting code; the judge (and the dream
``connect`` stage) may attach an optional, generic ``proposed_action`` to an offer, which code validates
deterministically (allowlisted type, per-type param schema, lane, budget, per-type level) before anything happens.

practice -> the offer/digest says what Ruby *would* do, nothing executes; ask -> one-tap 👍 executes through hands;
act -> executes first, then reports with undo. Dream-connect actions are stored overnight and only acted on by a
daytime tick. Every record is invented; Todoist is ``fake_todoist.FakeTodoist`` on 127.0.0.1, Telegram is fake.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import re
from datetime import date, timedelta

import pytest

from acting_helpers import T0, incoming, overdue_records, queue_dirs, rec
from conftest import REPO
from fake_todoist import FakeTodoist
from send_helpers import FakeTelegram, write_env
from ruby import acting, judge, paths, prompt, store
from ruby.hands import executor, protocol

try:
    from ruby import actions
except ImportError:  # RED on the pre-repair base: the module does not exist yet
    actions = None

TYPE = "todoist.reschedule"
TODAY = date(2026, 11, 27)  # T0 is Friday 2026-11-27 09:00 ET


@pytest.fixture
def qroot(data_dir, tmp_path, monkeypatch):
    root = queue_dirs(tmp_path / "hands" / "workspace" / "queue")
    monkeypatch.setenv("RUBY_HANDS_QUEUE", str(root))
    return root


@pytest.fixture
def pilot(data_dir, qroot):
    paths.set_mode(data_dir, "pilot", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    return data_dir


def pa(action_type=TYPE, tasks=None, reason_ref="todoist:100"):
    tasks = tasks if tasks is not None else [{"ref": "todoist:100", "due_date": "2026-11-30"},
                                             {"ref": "todoist:101", "due_date": "2026-12-01"}]
    return {"action_type": action_type, "params": {"tasks": tasks}, "reason_ref": reason_ref}


def refs_of(records):
    return {r["ref"]: r for r in records}


# ---------- the triage behaviour is gone ----------

# GLiDE scores records; it is not the removed acting feature. Pin each reviewed
# line in its own file, including strings and docstrings, in order and once.
# A new call (even a duplicate of a reviewed call) must trigger review.
_GLIDE_LINES = {
    "ruby/chat_controls.py": [
        'triage_mode,',
        '"triage": triage_mode,',
    ],
    "ruby/glide_triage.py": [
        '"""GLiDE 9B local first-stage triage & per-task selector (opt-in, off by default).',
        'When ``controls/triage_mode.json`` sets ``mode == "glide9_triage"``, this module scores each visible item',
        'from . import secrets, triage_mode',
        'f"http://{endpoint}/triage",',
        'raise ValueError("invalid_triage_score")',
        'cfg = triage_mode.load(data)',
        'if cfg["mode"] != "glide9_triage":',
        'return {"decision": "skip", "reason": "triage_off"}',
    ],
    "ruby/judge_tick.py": [
        'from . import adaptive_goals, adaptive_goals_mode, glide_triage, triage_mode',
        'if triage_mode.load(data)["mode"] == "glide9_triage":',
        'triage_res = glide_triage.evaluate(data, list(p.refs.values()), now=cur())',
        'if triage_res.get("decision") == "silent":',
        '_finish(rec, "gated_silent", f"glide_triage:{triage_res.get(\'reason\')}", "silent", cur())',
        'sel_ref = triage_res.get("selected_ref")',
        'hint = (f"\\n\\nTRIAGE SELECTION: Local GLiDE 9B selected record {sel_ref} "',
        'f"(score={triage_res.get(\'p_escalate\')}) as the item needing a check-in now. "',
    ],
    "ruby/triage_mode.py": [
        '"""Opt-in GLiDE 9B local triage tier settings — off by default.',
        '``<workspace>/controls/triage_mode.json``::',
        '"schema": "ruby-triage-mode/v1",',
        '- ``off`` (default): existing Ruby check-in path; no triage worker is contacted.',
        '- ``glide9_triage``: calls the local GLiDE 9B (8-bit) decision worker first (~230 ms on RTX 5070 Ti); if',
        'SCHEMA = "ruby-triage-mode/v1"',
        'DIR, FILE = "controls", "triage_mode.json"',
        'MODES = ("off", "glide9_triage")',
        '"""Return validated triage_mode dict. Absent or invalid = fail-closed defaults (mode=\'off\')."""',
        'raise ValueError("triage_mode_key")',
        'raise ValueError("triage_mode_value")',
    ],
    "rubyctl.py": [
        '"checkins": "own", "research": "own", "adaptive-goals": "own", "autonomy": "own", "triage": "own",',
        'def triage_cmd(argv: list[str]) -> int:',
        '"""``triage [status] | mode off|glide9_triage | threshold <0.05-0.80> | endpoint <host:port> | fail-open on|off``."""',
        'from ruby import controls, triage_mode',
        'usage = ("usage: rubyctl.py triage [status] | mode off|glide9_triage | threshold <0.05-0.80> | "',
        'if not triage_mode.valid(k, val):',
        'triage_mode.save(data, k, val)',
        'state = triage_mode.load(data)',
        'print(json.dumps({"ok": True, "triage": state}, sort_keys=True))',
        'print(f"Triage: mode {state[\'mode\']}, threshold {state[\'threshold\']:.2f}, "',
        'if sys.argv[1:2] == ["triage"]:',
        'return triage_cmd(sys.argv[2:])',
    ],
}


def _unexpected_triage(path, text):
    if path == "ruby/task_sources.py":
        # Only the reviewed Hermes Kanban status set is data, not an acting path.
        literal = 'open_values=frozenset({"triage", "todo", "scheduled", "ready", "running", "blocked", "review"})'
        text = text.replace(literal, "", 1)
    pattern = re.compile("triage", re.I)
    actual = [line.strip() for line in text.splitlines() if pattern.search(line)]
    return actual != _GLIDE_LINES.get(path, [])


@pytest.mark.parametrize("extra", ["from ruby import triage", "acting.Triage()", "glide_triage.act()",
                                   "triage_mode.execute()", "triage_res = glide_triage.evaluate(data, list(p.refs.values()), now=cur())"])
def test_triage_guard_rejects_new_paths(extra):
    path = "ruby/judge_tick.py"
    reviewed = "\n".join(_GLIDE_LINES[path])
    assert not _unexpected_triage(path, reviewed)
    assert _unexpected_triage(path, reviewed + "\n" + extra)
    assert _unexpected_triage("ruby/acting.py", reviewed)


def test_no_triage_module_or_call_path():
    assert importlib.util.find_spec("ruby.triage") is None
    code = [*sorted((REPO / "ruby").rglob("*.py")), REPO / "rubyctl.py", *sorted((REPO / "plugins").rglob("*.py")),
            *sorted((REPO / "scripts").rglob("*.py")), *sorted((REPO / "config").glob("*")),
            *sorted((REPO / "jobs").glob("*"))]
    # The one exemption is the read-only, operator-run mail dry run (ruby/mail_triage.py via ruby_mail_triage.py,
    # 2026-12-13 overnight integration). It is not acting code: it imports no acting / hands / sender / actions /
    # store module and nothing in ruby/, plugins, scripts, config, jobs or rubyctl.py refers to it, so the S10
    # acting-triage behaviour stays gone and no tick, job or plugin can reach the dry run.
    dry_run = REPO / "ruby" / "mail_triage.py"
    hits = [str(p.relative_to(REPO)) for p in code if p != dry_run
            and _unexpected_triage(p.relative_to(REPO).as_posix(), p.read_text(encoding="utf-8"))]
    assert hits == []
    for module in (dry_run, REPO / "ruby" / "glide_triage.py", REPO / "ruby" / "triage_mode.py"):
        if module == dry_run and not module.exists():
            continue
        mods = set()
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                mods.add(node.module or "")
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
        roots = {mod.removeprefix("ruby.").split(".")[0] for mod in mods}
        assert roots.isdisjoint({"acting", "hands", "sender", "actions", "store", "executor"}), mods
    assert "acting.json" not in paths.STATE_NAMES and not (REPO / "config" / "acting.example.json").exists()


def test_store_proposals_are_generic(data_dir):
    conn = store.open_store(data_dir)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(proposals)")}
    assert {"work_count", "kept_count"}.isdisjoint(cols)
    assert {"reason_ref", "candidate_id", "action_type", "plan", "level"} <= cols
    assert "action_outcome" in {r["name"] for r in conn.execute("PRAGMA table_info(ticks)")}


def test_v10_store_migrates_forward_keeping_rows(data_dir):
    path = data_dir / "ruby.db"
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = store.connect(path)
    for version in range(1, 11):
        for statement in store.MIGRATIONS[version - 1].split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("INSERT INTO proposals(kind, action_type, level, local_date, status, origin_lane, task_count, "
                 "work_count, kept_count, plan, created_at, updated_at) VALUES ('old_kind', ?, 'practice', "
                 "'2026-11-27', 'practiced', 'personal', 1, 2, 1, '[]', ?, ?)", (TYPE, store.iso(T0), store.iso(T0)))
    conn.close()
    conn = store.open_store(data_dir)
    assert store.schema_version(conn) == store.SCHEMA_VERSION
    row = conn.execute("SELECT * FROM proposals").fetchone()
    assert row["kind"] == "legacy" and row["action_type"] == TYPE and row["status"] == "practiced"


# ---------- prompt + schema: generic catalogue ----------

def test_judge_schema_has_optional_proposed_action_and_prompt_describes_actions_generically():
    props = prompt.SCHEMA["properties"]
    assert "proposed_action" in props and "proposed_action" not in prompt.SCHEMA["required"]
    for t in protocol.ALLOWLIST:
        assert t in prompt.RULES
    assert set(actions.SPECS) == set(protocol.ALLOWLIST)
    assert not re.search(r"overdue|triage|keep \d|business day", prompt.RULES, re.I)
    assert prompt.PROMPT_VERSION == "judge-v7"  # S14 deferrals, S14.2 related_refs, S14.4 threads


def test_judge_passes_proposed_action_only_on_offers():
    from judge_helpers import decision, make_router, ready_script
    recs = overdue_records(2, 0)
    p = prompt.build(recs, T0, band="weekday", facts=[])
    d = {**decision("offer", item_ref="todoist:100", text="Two chores are overdue."), "proposed_action": pa()}
    r, _, _ = make_router(ready_script(d))
    j = judge.judge(r, p, 60)
    assert j.outcome == "ok" and j.proposed_action == pa()
    q = {**decision("question", item_ref="todoist:100", text="Do chores matter?"), "proposed_action": pa()}
    r, _, _ = make_router(ready_script(q))
    assert judge.judge(r, p, 60).proposed_action is None


# ---------- deterministic checks ----------

def test_check_happy_path_builds_text_free_plan_from_records():
    recs = overdue_records(3, 0)
    c = actions.check(pa(), refs=refs_of(recs), item=recs[0], today=TODAY)
    assert c.ok and c.code == "ok" and c.action_type == TYPE and c.origin_lane == "personal"
    assert c.plan == [{"id": "100", "seen": recs[0]["fp"], "due_date": "2026-11-30"},
                      {"id": "101", "seen": recs[1]["fp"], "due_date": "2026-12-01"}]
    assert c.reason_ref == "todoist:100"
    assert "would" not in actions.describe(TYPE, c.plan) and "2 Todoist tasks" in actions.describe(TYPE, c.plan)
    pr = actions.check(pa("todoist.set_priority", [{"ref": "todoist:102", "priority": "p1"}]), refs=refs_of(recs),
                       item=recs[0], today=TODAY)
    assert pr.ok and pr.plan == [{"id": "102", "seen": recs[2]["fp"], "priority": 4}]


@pytest.mark.parametrize("action,code", [
    (pa("todoist.delete_task"), "never:delete"),
    (pa("gmail.send"), "never:email_send"),
    (pa("todoist.add_comment"), "not_allowlisted"),
    (pa("calendar.move"), "not_allowlisted"),
    ("move them", "schema"),
    ({"action_type": TYPE}, "schema"),
    ({**pa(), "note": "x"}, "schema"),
])
def test_check_rejects_non_allowlisted_types_and_bad_shape(action, code):
    recs = overdue_records(3, 0)
    c = actions.check(action, refs=refs_of(recs), item=recs[0], today=TODAY)
    assert not c.ok and c.code == code and c.plan == []


@pytest.mark.parametrize("tasks,code", [
    ([], "params:tasks"),
    ([{"ref": "todoist:100"}], "params:task_keys"),
    ([{"ref": "todoist:100", "due_date": "2026-11-30", "title": "x"}], "params:task_keys"),
    ([{"ref": "todoist:555", "due_date": "2026-11-30"}], "params:unknown_ref"),
    ([{"ref": "cal:e1", "due_date": "2026-11-30"}], "params:not_a_task"),
    ([{"ref": "todoist:100", "due_date": "30/11/2026"}], "params:due_date"),
    ([{"ref": "todoist:100", "due_date": "2026-11-20"}], "params:due_date_past"),
    ([{"ref": "todoist:100", "due_date": "2027-06-01"}], "params:due_date_far"),
    ([{"ref": "todoist:100", "due_date": "2026-11-30"}, {"ref": "todoist:100", "due_date": "2026-12-01"}],
     "params:duplicate_task"),
])
def test_check_rejects_bad_params(tasks, code):
    recs = overdue_records(3, 0) + [rec_cal()]
    c = actions.check(pa(tasks=tasks), refs=refs_of(recs), item=recs[0], today=TODAY)
    assert not c.ok and c.code == code


def rec_cal():
    from acting_helpers import cal
    return cal("e1", "Team lunch")


def test_check_rejects_bad_priority_and_unknown_reason_ref():
    recs = overdue_records(2, 0)
    bad = actions.check(pa("todoist.set_priority", [{"ref": "todoist:100", "priority": 9}]), refs=refs_of(recs),
                        item=recs[0], today=TODAY)
    assert bad.code == "params:priority"
    why = actions.check(pa(reason_ref="mail:zzz"), refs=refs_of(recs), item=recs[0], today=TODAY)
    assert why.code == "unknown_reason_ref"


def test_check_rejects_work_lane_and_local_only_origin():
    recs = overdue_records(2, 2)  # todoist:900/901 are WORK
    work_task = actions.check(pa(tasks=[{"ref": "todoist:900", "due_date": "2026-11-30"}]), refs=refs_of(recs),
                             item=recs[0], today=TODAY)
    assert not work_task.ok and work_task.code == "lane:work"
    work_item = actions.check(pa(), refs=refs_of(recs), item=recs[2], today=TODAY)
    assert work_item.code == "lane:work"
    work_reason = actions.check(pa(reason_ref="todoist:900"), refs=refs_of(recs), item=recs[0], today=TODAY)
    assert work_reason.code == "lane:work"
    local = dict(recs[1], local_only=True)
    lo = actions.check(pa(), refs={**refs_of(recs), "todoist:101": local}, item=recs[0], today=TODAY)
    assert lo.code == "lane:local_only"
    lo_item = actions.check(pa(), refs=refs_of(recs), item=dict(recs[0], local_only=True), today=TODAY)
    assert lo_item.code == "lane:local_only"


def test_check_rejects_over_budget():
    recs = overdue_records(3, 0)
    b = actions.BUDGETS[TYPE]
    over_req = actions.check(pa(), refs=refs_of(recs), item=recs[0], today=TODAY,
                             used={"requests": b["requests_per_day"], "tasks": 0})
    assert over_req.code == "budget"
    over_tasks = actions.check(pa(), refs=refs_of(recs), item=recs[0], today=TODAY,
                               used={"requests": 0, "tasks": b["tasks_per_day"] - 1})
    assert over_tasks.code == "budget"
    assert actions.check(pa(), refs=refs_of(recs), item=recs[0], today=TODAY,
                         used={"requests": 0, "tasks": b["tasks_per_day"] - 2}).ok


def test_brain_budget_counts_todays_proposals(pilot):
    conn = store.open_store(pilot)
    recs = overdue_records(3, 0)
    for _ in range(actions.BUDGETS[TYPE]["requests_per_day"]):
        acting.create_proposal(conn, kind="judge", action_type=TYPE, level="practice",
                               plan=[{"id": "100", "seen": recs[0]["fp"], "due_date": "2026-11-30"}],
                               origin_lane="personal", offer_id=None, now=T0)
    c = acting.check_proposed(conn, pa(), refs=refs_of(recs), item=recs[0], cfg=paths.load_config(pilot), data=pilot,
                              now=T0)
    assert not c.ok and c.code == "budget"
    assert acting.check_proposed(conn, pa(), refs=refs_of(recs), item=recs[0], cfg=paths.load_config(pilot),
                                 data=pilot, now=T0 + timedelta(days=1)).ok


def test_check_proposed_carries_the_per_type_level(pilot):
    conn = store.open_store(pilot)
    recs = overdue_records(3, 0)
    cfg = paths.load_config(pilot)
    assert acting.check_proposed(conn, pa(), refs=refs_of(recs), item=recs[0], cfg=cfg, data=pilot,
                                 now=T0).level == "practice"
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=1), override=True)
    assert acting.check_proposed(conn, pa(), refs=refs_of(recs), item=recs[0], cfg=cfg, data=pilot,
                                 now=T0).level == "ask"
    other = pa("todoist.set_priority", [{"ref": "todoist:100", "priority": "p2"}])
    assert acting.check_proposed(conn, other, refs=refs_of(recs), item=recs[0], cfg=cfg, data=pilot,
                                 now=T0).level == "practice"


# ---------- end to end through the tick ----------

def _tick(pilot, records, decision_doc, tg=None, now=T0):
    from judge_helpers import MODEL, collectors, make_router, ready_script
    from ruby import tick
    ccfg = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
            **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
    (pilot / "collectors.json").write_text(json.dumps(ccfg))
    (pilot / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    r, transport, c = make_router(ready_script(decision_doc))
    tg = tg if tg is not None else FakeTelegram()
    row = tick.run(now=now, collectors=collectors({"todoist": records}), judge_router=r, clock=c.monotonic,
                   transport=tg)
    return row, tg, transport


def offer_doc(action=None, text="Two chores are a week overdue; they were due on 2026-11-20."):
    from judge_helpers import decision
    d = decision("offer", item_ref="todoist:100", text=text, trigger="overdue")
    if action is not None:
        d["proposed_action"] = action
    return d


def test_proposed_dates_cannot_ground_the_original_deadline(pilot, qroot):
    doc = offer_doc(pa(), text="Two chores have been overdue for a week; Monday and Tuesday look open.")
    row, tg, _ = _tick(pilot, overdue_records(3, 0), doc)
    # F12: the refused claim was the whole text: a judged silence before any action (was: failed)
    assert (row["reason"], row["outcome"]) == ("guard_unsupported", "dropped")
    assert "action_outcome" not in row and not tg.calls and incoming(qroot) == []
    assert store.open_store(pilot).execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_practice_offer_says_would_and_never_executes_even_on_thumbs_up(pilot, qroot):
    # R6 r3 recorded pin edit: no WORK records in this prompt (was 3 personal + 2 WORK). A prompt that shows WORK records
    # makes its text iMessage-only (owner decision 3, review R2 finding 2) and this harness is Telegram-only; the WORK
    # records played no part in the practice line (the plan names todoist:100 / 101 only)
    row, tg, transport = _tick(pilot, overdue_records(3, 0), offer_doc(pa()))
    assert row["decision"] == "offer" and row["action_outcome"] == "practice"
    assert len(tg.calls) == 1 and "would move 2 Todoist tasks" in tg.texts()[0]
    sent = " ".join(m["content"] for m in transport.posts()[-1][2]["messages"])
    assert '"fp"' not in sent
    conn = store.open_store(pilot)
    p = conn.execute("SELECT * FROM proposals").fetchone()
    assert (p["kind"], p["level"], p["status"], p["reason_ref"]) == ("judge", "practice", "practiced", "todoist:100")
    assert "Two chores" not in p["plan"]
    acting.on_label(conn, p["offer_id"], "useful", ["👍"], T0 + timedelta(minutes=5))
    with pytest.raises(acting.ActingError):
        acting.request(conn, pilot, p["id"], T0)
    assert incoming(qroot) == []


def test_ask_offer_is_one_reply_and_go_executes_via_hands(pilot, qroot):
    """S17 (v0.18.0): 👍 is feedback only; the reply ``go`` to the offer message applies it."""
    from ruby import feedback
    from send_helpers import CHAT
    conn = store.open_store(pilot)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=1), override=True)
    row, tg, _ = _tick(pilot, overdue_records(3, 0), offer_doc(pa()))
    assert row["action_outcome"] == "ask" and "Reply go and I'll" in tg.texts()[0] and "React 👍 and" not in \
        tg.texts()[0]
    p = conn.execute("SELECT * FROM proposals").fetchone()
    assert p["status"] == "offered" and incoming(qroot) == []
    assert json.loads(p["evidence_sources"]) == ["todoist"] and p["taint"] == "none"
    acting.on_label(conn, p["offer_id"], "useful", ["❤"], T0 + timedelta(minutes=5))
    acting.on_label(conn, p["offer_id"], "useful", ["👍"], T0 + timedelta(minutes=6))
    assert incoming(qroot) == []  # reactions are feedback only
    mid = conn.execute("SELECT message_ref FROM deliveries WHERE offer_id = ?", (p["offer_id"],)).fetchone()[0]
    out = feedback.record_text_feedback(conn, home_chat_id=CHAT, chat_id=CHAT, chat_type="private", from_bot=False,
                                        reply_to_message_id=mid, text="go", now=T0 + timedelta(minutes=7),
                                        sender_id=CHAT, allowed_users={CHAT}, message_id="970")
    assert out["request"] == "requested"
    req = incoming(qroot)[0]
    assert req["action_type"] == TYPE and req["level"] == "ask" and req["why_ref"] == f"proposal:{p['id']}"
    assert [t["id"] for t in req["params"]["tasks"]] == ["100", "101"]


def test_rejected_action_still_sends_the_plain_offer(pilot, qroot):
    row, tg, _ = _tick(pilot, overdue_records(3, 2),
                       offer_doc(pa(tasks=[{"ref": "todoist:900", "due_date": "2026-11-30"}])))
    # #38 part 1 recorded pin edit (issue #38 item 1: on Telegram a WORK / local-only item is left out per item before composition;
    # was: rejected:lane:work, then held as work_imessage_only): the WORK task was never shown, so the action naming it is
    # an unknown ref; the plain offer is sent without it. Still a plain offer.
    assert row["decision"] == "offer" and row["action_outcome"] == "rejected:params:unknown_ref"
    assert row["reason"] == "sent" and len(tg.texts()) == 1
    conn = store.open_store(pilot)
    assert "Todoist tasks" not in conn.execute("SELECT text FROM offers").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0
    assert incoming(qroot) == []
    assert not paths.hold_path(pilot).exists()  # nothing reached hands: a rejection, not a violation


def test_shadow_mode_action_is_a_practice_line_in_the_shadow_offer(data_dir, qroot):
    paths.set_mode(data_dir, "shadow", by="t", now=T0 - timedelta(days=30))
    write_env(data_dir.parent)
    conn = store.open_store(data_dir)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=1), override=True)
    row, tg, _ = _tick(data_dir, overdue_records(3, 0), offer_doc(pa()))
    assert tg.calls == [] and row["action_outcome"] == "practice"
    o = conn.execute("SELECT text, shadow FROM offers").fetchone()
    assert o["shadow"] == 1 and "would move 2 Todoist tasks" in o["text"]


def test_act_offer_request_has_no_grant_so_hands_refuses_and_nothing_moves(pilot, qroot, tmp_path, monkeypatch):
    """S17 (protocol v2): the executor ignores the request ``level``; an act-level request carries no user grant,
    so hands refuses it (``no_grant``), nothing moves and no report is sent. PLAN-R3 T3/T4 (RC10, recorded edit): the
    judge path handles ``act`` as ``ask``, so the tick sends the ask-level offer, enqueues no request, the executor has
    nothing to run and nothing moves."""
    hands_data = tmp_path / "hands" / "workspace"
    with FakeTodoist() as fake:
        (hands_data / "hands.json").write_text(json.dumps({"todoist_base_url": fake.base_url,
                                                           "ruby_workspace": str(pilot),
                                                           "grant_source": {"chat_id": "424242",
                                                                            "user_ids": ["424242"]}}))
        monkeypatch.setenv("TODOIST_API_TOKEN", fake.token)
        records = []
        for i in range(3):
            t = fake.add(str(100 + i), content=f"Chore number {i}", due_date="2026-11-20")
            records.append(rec(100 + i, t["content"], fp=protocol.fingerprint(t)))
        before = json.loads(json.dumps(fake.tasks))
        conn = store.open_store(pilot)
        acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
        acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=1), override=True)
        row, tg, _ = _tick(pilot, records, offer_doc(pa()))
        assert row["action_outcome"] == "act_as_ask" and len(tg.calls) == 1
        assert "Reply go and I'll move 2 Todoist tasks" in tg.texts()[0]
        assert incoming(qroot) == []
        executor.run_once(now=T0 + timedelta(minutes=1), data=hands_data)
        assert fake.tasks == before and not any(m == "POST" for m, _, _ in fake.requests)
        acting.collect(conn, pilot, paths.load_config(pilot), T0 + timedelta(minutes=31), transport=tg)
        p = conn.execute("SELECT * FROM proposals").fetchone()
        assert (p["level"], p["status"], p["offer_id"]) == ("ask", "offered", row["offer_id"]) and len(tg.calls) == 1


# ---------- dream connect: stored overnight, acted on only by a daytime tick ----------

NIGHT = "2026-11-26"
FIRE = T0.replace(hour=1, minute=0)  # Friday 01:00 ET, inside the window of the night of Thursday 11-26


def _dream_setup(conn, records):
    from ruby import learned
    learned.upsert_inferred(conn, fact="Prefers chores batched on Mondays", category="routine", topic="chores",
                            source="memory", evidence_ref="memory:p:M#1", lane="personal",
                            now=T0.replace(day=26, hour=10), confidence=0.7)
    store.save_snapshot(conn, "tick-dream-src", T0.replace(day=26, hour=18), "evening", records, [])


def _dream(data_dir, doc):
    from judge_helpers import make_router, ready_script
    from ruby import dream
    r, t, clock = make_router(ready_script(doc))
    return dream.run(FIRE, router=r, calendar_fn=lambda now, days: [], clock=clock.monotonic, sleep=clock.sleep), t


def test_dream_connect_action_is_stored_and_never_executed_overnight(pilot, qroot, monkeypatch):
    monkeypatch.setenv("RUBY_DATA", str(pilot))
    conn = store.open_store(pilot)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
    acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=2), override=True)
    records = overdue_records(3, 2)
    _dream_setup(conn, records)
    fid = conn.execute("SELECT id FROM learned_facts").fetchone()[0]
    action = {"action_type": TYPE, "params": {"tasks": [{"ref": "T1", "due_date": "2026-11-30"},
                                                        {"ref": "T2", "due_date": "2026-11-30"}]},
              "reason_ref": None}
    doc = {"candidates": [{"text": "Monday is chore day; two overdue chores could move there.",
                           "refs": [f"F{fid}", "T1"], "kind": "plan", "due": None, "confidence": 0.8,
                           "proposed_action": action},
                          {"text": "A WORK task could move too.", "refs": [f"F{fid}", "T2"], "kind": "plan",
                           "due": None, "confidence": 0.5,
                           "proposed_action": {"action_type": "todoist.delete", "params": {"tasks": []},
                                               "reason_ref": None}}]}
    out, t = _dream(pilot, doc)
    assert out["outcome"] == "done"
    body = json.dumps([c for c in t.calls if c[0] == "POST"][0][2])
    assert "Facility" not in body and "todoist:900" not in body  # WORK tasks never reach the dream prompt
    assert incoming(qroot) == [] and conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0
    rows = conn.execute("SELECT payload FROM candidates WHERE source = 'dream_connect' ORDER BY id").fetchall()
    stored = [json.loads(r["payload"]).get("proposed_action") for r in rows]
    assert stored[0]["action_type"] == TYPE
    assert [x["ref"] for x in stored[0]["params"]["tasks"]] == ["todoist:100", "todoist:101"]
    assert len(stored) == 2 and stored[1] is None  # a rejected action never rides along
    st = json.loads(conn.execute("SELECT counts FROM dream_stages WHERE stage = 'connect'").fetchone()[0])
    assert st["actions"] == {"stored": 1, "rejected": {"never:delete": 1}}


def test_dream_module_never_imports_acting_or_hands():
    names = set()
    for node in ast.walk(ast.parse((REPO / "ruby" / "dream.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {a.name for a in node.names} | {str(node.module or "").split(".")[-1]}
    assert not names & {"acting", "hands", "queue", "executor", "todoist"}


@pytest.fixture
def morning_dream_action(pilot, qroot, monkeypatch):
    monkeypatch.setenv("RUBY_DATA", str(pilot))
    conn = store.open_store(pilot)
    acting.set_level(conn, TYPE, "ask", by="j", now=T0 - timedelta(days=30), override=True)
    acting.set_level(conn, TYPE, "act", by="j", now=T0 - timedelta(days=2), override=True)
    records = overdue_records(3, 0)
    _dream_setup(conn, records)
    fid = conn.execute("SELECT id FROM learned_facts").fetchone()[0]
    action = {"action_type": TYPE, "params": {"tasks": [{"ref": "T1", "due_date": "2026-11-30"}]},
              "reason_ref": None}
    doc = {"candidates": [{"text": "Monday is chore day; an overdue chore could move there.",
                           "refs": [f"F{fid}", "T1"], "kind": "plan", "due": None, "confidence": 0.8,
                           "proposed_action": action}]}
    _dream(pilot, doc)
    cand = conn.execute("SELECT id, item_ref FROM candidates WHERE source = 'dream_connect'").fetchone()
    assert incoming(qroot) == []
    return conn, records, cand


def test_dream_suggestion_does_not_prove_a_deadline(pilot, qroot, morning_dream_action):
    from judge_helpers import decision
    conn, records, cand = morning_dream_action
    d = decision("offer", item_ref=cand["item_ref"], text="Monday is chore day; one overdue chore fits there.",
                 trigger="plan")
    row, tg, _ = _tick(pilot, records, d, now=T0)
    # F12: the refused claim was the whole text: a judged silence before any action (was: failed)
    assert (row["reason"], row["outcome"]) == ("guard_unsupported", "dropped")
    assert "action_outcome" not in row and not tg.calls and incoming(qroot) == []
    assert conn.execute("SELECT count(*) FROM proposals").fetchone()[0] == 0


def test_morning_tick_offers_stored_dream_action_at_most_at_ask(pilot, qroot, morning_dream_action):
    from judge_helpers import decision
    conn, records, cand = morning_dream_action
    d = decision("offer", item_ref=cand["item_ref"], text="One chore could move to Monday.",
                 trigger="plan")  # the judge offers the candidate; its stored action rides the same checks
    row, tg, _ = _tick(pilot, records, d, now=T0)
    # S17 taint: a dream-connect item has no closed provenance (fail closed: external) -> capped at ask, no request
    assert row["action_outcome"] == "ask"
    assert incoming(qroot) == []
    p = conn.execute("SELECT kind, candidate_id, level, taint, plan FROM proposals").fetchone()
    assert (p["kind"], p["candidate_id"], p["level"], p["taint"]) == ("dream_connect", cand["id"], "ask", "external")
    assert json.loads(p["plan"]) == [{"id": "100", "seen": records[0]["fp"], "due_date": "2026-11-30"}]
