"""S6 user questions (spec §11): ≤ 1/day inside the band caps, never overnight, never the same question (normalized
key) or the same item twice in 30 days, never when an answer already settles it; a SQLite state machine
(asked -> answered | expired); the user's Telegram reply to the question message is captured locally by the
``ruby_feedback`` plugin (no model turn) and stored as a learned fact ``source=answer`` that overrides inferred facts.
All data invented."""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO, et
from judge_helpers import MODEL, collectors, decision, make_router, ready_script, task
from send_helpers import CHAT, FakeTelegram, write_env
from ruby import digest, learned, paths, questions, rollup, sender, store, tick

CCFG = {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
        **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}
T0 = et(2026, 11, 23, 9, 0)  # Monday, weekday band
TASK = task(1, "2026-11-23", title="Renew library card")
QTEXT = "Want reminders for errands like this one?"


def qdecision(ref="todoist:1", text=QTEXT, category="preference", topic="errand-reminders"):
    d = decision("question", ref, text)
    d.update(question_category=category, question_topic=topic)
    return d


@pytest.fixture
def setup(data_dir):
    def _setup(mode="shadow", creds=False):
        (data_dir / "collectors.json").write_text(json.dumps(CCFG))
        (data_dir / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
        paths.set_mode(data_dir, mode, by="test", now=T0)
        if creds:
            write_env(data_dir.parent)
        return data_dir
    return _setup


def run(now, recs, script, transport=None):
    r, t, c = make_router(script)
    return tick.run(now=now, collectors=collectors(recs), judge_router=r, clock=c.monotonic, transport=transport)


def rows(data_dir, sql, *args):
    conn = store.open_store(data_dir)
    try:
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


# ---------- state machine + key ----------

def test_question_key_is_normalized():
    k = questions.question_key
    assert k("Want reminders for errands like this one?") == k("want REMINDERS, for errands like this one")
    assert k("Want reminders for errands like this one?") == k("For errands like this one — want reminders?")
    assert k("Want reminders for errands?") != k("Want reminders for site visits?")


def test_shadow_question_is_recorded_as_asked_with_key_and_topic(setup):
    data = setup()
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    assert (rec["decision"], rec["reason"]) == ("question", "shadow_prepared")
    q = rows(data, "SELECT * FROM questions")
    assert len(q) == 1
    q = q[0]
    assert (q["state"], q["shadow"], q["item_ref"], q["lane"], q["category"], q["topic"]) == (
        "asked", 1, "todoist:1", "personal", "preference", "errand-reminders")
    assert q["qkey"] == questions.question_key(QTEXT) and q["offer_id"] == rec["offer_id"]
    assert q["expires_at"] == store.iso(T0 + questions.ANSWER_WINDOW)
    assert rows(data, "SELECT * FROM deliveries") == []                       # shadow: never sent live


def test_budget_one_per_day_and_resets_next_day(setup):
    data = setup()
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    other = task(2, "2026-11-23", title="Return the drill")
    rec = run(T0 + timedelta(minutes=30), {"todoist": [TASK, other]},
              ready_script(qdecision("todoist:2", "Should I remind you about returns?", topic="returns")))
    assert (rec["reason"], rec["outcome"]) == ("question_budget", "dropped")
    nxt = et(2026, 11, 24, 9, 0)
    rec = run(nxt, {"todoist": [TASK, dict(other, due="2026-11-24")]},
              ready_script(qdecision("todoist:2", "Should I remind you about returns?", topic="returns")))
    assert rec["reason"] == "shadow_prepared"
    assert len(rows(data, "SELECT id FROM questions")) == 2


def test_never_overnight():
    conn = store.connect(Path(":memory:"))
    store.migrate(conn)
    assert questions.block_reason(conn, text=QTEXT, item_ref="todoist:1", category="preference", topic="x",
                                  now=et(2026, 11, 24, 2, 0)) == "overnight"
    assert questions.block_reason(conn, text=QTEXT, item_ref="todoist:1", category="preference", topic="x",
                                  now=et(2026, 11, 24, 23, 30)) == "overnight"
    assert questions.block_reason(conn, text=QTEXT, item_ref="todoist:1", category="preference", topic="x",
                                  now=et(2026, 11, 24, 10, 0)) is None


def test_same_normalized_question_not_repeated_within_30_days(setup):
    setup()
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    other = task(2, "2026-11-26", title="Return the drill")
    reworded = qdecision("todoist:2", "For errands like this one, want reminders?", topic="errand-reminders-2")
    rec = run(T0 + timedelta(days=3), {"todoist": [other]}, ready_script(reworded))
    assert rec["reason"] == "question_repeat"
    later = task(3, "2026-12-24", title="Pick up the parcel")
    rec = run(T0 + timedelta(days=31), {"todoist": [later]},
              ready_script(qdecision("todoist:3", "For errands like this one, want reminders?", topic="t3")))
    assert rec["reason"] == "shadow_prepared"


def test_same_item_not_asked_twice_within_30_days(setup):
    setup()
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    rec = run(T0 + timedelta(days=2), {"todoist": [dict(TASK, due="2026-11-25")]},
              ready_script(qdecision(text="Should library tasks get a morning heads-up?", topic="library")))
    assert rec["reason"] == "question_item_repeat"


def test_not_asked_when_an_answer_already_settles_it(setup):
    data = setup()
    conn = store.open_store(data)
    learned.add_answer(conn, fact="Wants errand reminders the evening before", category="preference",
                       topic="errand-reminders", now=T0 - timedelta(days=40))
    conn.close()
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    assert (rec["decision"], rec["reason"]) == ("question", "question_answered")
    assert rows(data, "SELECT id FROM questions") == []


def test_pilot_question_counts_inside_band_cap(setup):
    data = setup(mode="pilot")
    conn = store.open_store(data)
    for i in range(4):  # week-1 weekday cap = 4
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed",
                           now=T0 - timedelta(hours=2), band="weekday")
    conn.close()
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    assert (rec["decision"], rec["reason"]) == ("question", "cap_reached")
    assert rows(data, "SELECT id FROM questions") == []


def test_pilot_question_consumes_the_band_cap(setup):
    data = setup(mode="pilot", creds=True)
    conn = store.open_store(data)
    for i in range(3):
        store.create_offer(conn, tag=f"X{i}", lane="personal", item_ref=f"seed:{i}", text="seed",
                           now=T0 - timedelta(hours=2), band="weekday")
    conn.close()
    tg = FakeTelegram()
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()), transport=tg)
    assert (rec["decision"], rec["reason"]) == ("question", "sent")
    other = task(2, "2026-11-23", title="Return the drill")
    rec = run(T0 + timedelta(minutes=60), {"todoist": [TASK, other]},
              ready_script(decision("offer", "todoist:2", "Return the drill today.")), transport=tg)
    assert rec["reason"] == "cap_reached"


# ---------- reply capture ----------

def _live_question(setup):
    data = setup(mode="pilot", creds=True)
    tg = FakeTelegram()
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()), transport=tg)
    assert rec["reason"] == "sent"
    msg = rows(data, "SELECT chat_id, message_ref FROM deliveries")[0]
    return data, msg["chat_id"], msg["message_ref"]


def test_reply_to_question_is_stored_as_answer_fact_overriding_inferred(setup):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    _, inferred_id = learned.upsert_inferred(conn, fact="Probably likes errand nudges", category="preference",
                                             topic="errand-reminders", source="session", evidence_ref="s:1",
                                             lane="personal", now=T0, confidence=0.5)
    out = questions.record_reply(conn, home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False,
                                 reply_to_message_id=mid, text="Yes, the evening before please",
                                 now=T0 + timedelta(minutes=10))
    assert out and out["question_id"] == 1 and out["fact_id"] is None          # a status reply: closes, no fact
    q = conn.execute("SELECT * FROM questions").fetchone()
    assert (q["state"], q["answered_at"], q["answer_via"]) == ("answered", store.iso(T0 + timedelta(minutes=10)),
                                                               "reply")
    assert q["answer_fact_id"] is None and learned.get(conn, inferred_id)["superseded_by"] is None
    out = questions.record_reply(conn, home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False,
                                 reply_to_message_id=mid, text="I prefer reminders",       # explicit preference
                                 now=T0 + timedelta(minutes=11))
    q = conn.execute("SELECT * FROM questions").fetchone()
    fact = learned.get(conn, q["answer_fact_id"])
    assert out["fact_id"] == fact["id"]
    assert (fact["source"], fact["inferred"], fact["category"], fact["topic"]) == ("answer", 0, "preference",
                                                                                 "errand-reminders")
    assert fact["fact"] == "I prefer reminders" and len(fact["fact"]) <= learned.FACT_MAX_CHARS
    assert learned.get(conn, inferred_id)["superseded_by"] == fact["id"]
    active = [r["id"] for r in learned.active_facts(conn)]
    assert fact["id"] in active and inferred_id not in active
    status, _ = learned.upsert_inferred(conn, fact="Maybe dislikes errand nudges", category="preference",
                                        topic="errand-reminders", source="profile:default", evidence_ref="ask:1",
                                        lane="personal", now=T0 + timedelta(hours=1), confidence=0.9)
    assert status == "suppressed_answer"
    off = conn.execute("SELECT state FROM offers WHERE kind = 'question'").fetchone()
    assert off["state"] == "resolved"
    conn.close()


@pytest.mark.parametrize("over", [
    {"chat_id": "999"},                         # another chat
    {"home_chat_id": "999"},                    # not Ruby's home chat
    {"from_bot": True},
    {"reply_to_message_id": "77777"},           # not a question message
    {"reply_to_message_id": None},              # not a reply
    {"text": "   "},
    {"text": "/stop"},                          # a command is never an answer
])
def test_reply_ignored_unless_it_is_the_user_answering_a_question(setup, over):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    args = dict(home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False, reply_to_message_id=mid,
                text="Yes please", now=T0 + timedelta(minutes=5))
    args.update(over)
    assert questions.record_reply(conn, **args) is None
    assert conn.execute("SELECT state FROM questions").fetchone()["state"] == "asked"
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0
    conn.close()


USER = "5550001"      # invented: the user's Telegram id (on TELEGRAM_ALLOWED_USERS)
MEMBER = "5550002"    # invented: another member of the home group


def _group_args(chat, mid, **over):
    args = dict(home_chat_id=chat, chat_id=chat, chat_type="group", from_bot=False, reply_to_message_id=mid,
                text="Yes please", now=T0 + timedelta(minutes=5), sender_id=USER, allowed_users={USER})
    args.update(over)
    return args


def test_group_home_reply_from_allowed_user_is_captured(setup):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    out = questions.record_reply(conn, **_group_args(chat, mid))
    assert out and out["question_id"] == 1
    q = conn.execute("SELECT state, answer_via FROM questions").fetchone()
    assert (q["state"], q["answer_via"]) == ("answered", "reply")
    conn.close()


@pytest.mark.parametrize("over", [
    {"sender_id": MEMBER},                                   # home group, another member
    {"sender_id": None},                                     # home group, no sender identity
    {"allowed_users": set()},                                # no allowlist: nobody is "the user"
    {"allowed_users": {"*"}},                                # a wildcard allowlist does not identify the user
    {"chat_id": "-100777", "home_chat_id": "-100777"},       # another group (not where the question was sent)
    {"chat_id": "-100777"},                                  # a group other than the home chat
    {"reply_to_message_id": None},                           # home group, not a reply
    {"reply_to_message_id": "77777"},                        # home group, reply to the wrong message
    {"from_bot": True},                                      # a bot sender (even with an allowed id)
    {"chat_type": "channel"},                                # channels carry no sender identity
])
def test_group_reply_ignored_unless_allowed_user_replies_in_home_group(setup, over):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    assert questions.record_reply(conn, **_group_args(chat, mid, **over)) is None
    assert conn.execute("SELECT state FROM questions").fetchone()["state"] == "asked"
    assert conn.execute("SELECT count(*) FROM learned_facts").fetchone()[0] == 0
    conn.close()


def test_forum_thread_home_reply_from_allowed_user_is_captured(setup):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    assert questions.record_reply(conn, **_group_args(chat, mid, chat_type="thread")) is not None
    conn.close()


def test_group_reply_to_shadow_digest_question_is_captured_only_from_the_user(setup):
    data = setup(creds=True)
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    conn = store.open_store(data)
    digest.run(conn, data, et(2026, 11, 23, 21, 0), trigger="manual", transport=FakeTelegram(first_id=500))
    item = conn.execute("SELECT chat_id, message_id FROM digest_items WHERE kind = 'question'").fetchone()
    assert questions.record_reply(conn, **_group_args(item["chat_id"], item["message_id"], sender_id=MEMBER,
                                                      now=et(2026, 11, 23, 21, 5))) is None
    assert questions.record_reply(conn, **_group_args(item["chat_id"], item["message_id"],
                                                      now=et(2026, 11, 23, 21, 6))) is not None
    assert conn.execute("SELECT answer_via FROM questions").fetchone()["answer_via"] == "digest_reply"
    conn.close()


def test_home_identity_reads_env_then_config_home_channel(tmp_path):
    home = tmp_path / "ruby"
    home.mkdir()
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=1:x\nTELEGRAM_ALLOWED_USERS= 5550001 , 5550003\n")
    (home / "config.yaml").write_text("platforms:\n  telegram:\n    home_channel:\n      platform: telegram\n"
                                      "      chat_id: '-100424242'\n      name: Home\n")
    assert questions.home_identity(home) == {"home_chat_id": "-100424242", "allowed_users": {"5550001", "5550003"}}
    (home / ".env").write_text("TELEGRAM_HOME_CHANNEL=-100999\nTELEGRAM_ALLOWED_USERS=5550001\n")
    assert questions.home_identity(home)["home_chat_id"] == "-100999"      # .env wins over config.yaml
    (home / ".env").unlink()
    (home / "config.yaml").unlink()
    assert questions.home_identity(home) == {"home_chat_id": None, "allowed_users": set()}


def test_negative_chat_id_is_never_treated_as_private():
    assert questions._is_the_user("-100424242", "dm", None, set()) is False
    assert questions._is_the_user("-100424242", "dm", USER, {USER}) is False   # a group must say it is a group
    assert questions._is_the_user("424242", "dm", None, set()) is True


def test_answer_after_expiry_or_second_answer_is_ignored(setup):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    late = T0 + questions.ANSWER_WINDOW + timedelta(minutes=1)
    assert questions.expire(conn, late) == 1
    assert questions.record_reply(conn, home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False,
                                  reply_to_message_id=mid, text="Yes", now=late) is None
    assert conn.execute("SELECT state FROM questions").fetchone()["state"] == "expired"
    conn.close()


def test_sweep_expires_unanswered_questions(setup):
    data, _, _ = _live_question(setup)
    conn = store.open_store(data)
    counts = sender.sweep(conn, T0 + questions.ANSWER_WINDOW + timedelta(seconds=1))
    assert counts["questions_expired"] == 1
    conn.close()


def test_reply_to_shadow_digest_question_is_captured(setup):
    data = setup(creds=True)
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    conn = store.open_store(data)
    tg = FakeTelegram(first_id=500)
    out = digest.run(conn, data, et(2026, 11, 23, 21, 0), trigger="manual", transport=tg)
    assert out["posted"] >= 1
    item = conn.execute("SELECT chat_id, message_id FROM digest_items WHERE kind = 'question'").fetchone()
    got = questions.record_reply(conn, home_chat_id=CHAT, chat_id=item["chat_id"], chat_type="dm",
                                 from_bot=False, reply_to_message_id=item["message_id"], text="No thanks",
                                 now=et(2026, 11, 23, 21, 5))
    assert got is not None
    q = conn.execute("SELECT state, answer_via FROM questions").fetchone()
    assert (q["state"], q["answer_via"]) == ("answered", "digest_reply")
    conn.close()


# ---------- plugin hook ----------

class FakeCtx:
    def __init__(self):
        self.hooks = {}

    def register_hook(self, name, cb):
        self.hooks.setdefault(name, []).append(cb)

    def __getattr__(self, name):
        raise AssertionError(f"plugin used ctx.{name}")


def load_plugin(monkeypatch, home: Path):
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("RUBY_PACKAGE_DIR", str(REPO / "ruby"))
    name = f"ruby_feedback_q_{id(home)}"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugins" / "ruby_feedback" / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    ctx = FakeCtx()
    mod.register(ctx)
    return mod, ctx


def event(chat, reply_to, text="Yes please", chat_type="dm", is_bot=False, platform="telegram", profile=None,
          user_id=None):
    src = SimpleNamespace(platform=SimpleNamespace(value=platform), chat_id=chat, chat_type=chat_type,
                          is_bot=is_bot, profile=profile, user_id=user_id)
    return SimpleNamespace(text=text, source=src, reply_to_message_id=reply_to, internal=False, message_id="900")


@pytest.fixture
def ruby_profile(tmp_path, monkeypatch):
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True)
    monkeypatch.setenv("RUBY_DATA", str(data))
    monkeypatch.delenv("RUBY_MODE", raising=False)
    monkeypatch.delenv("RUBY_NOW", raising=False)
    (data / "collectors.json").write_text(json.dumps(CCFG))
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    paths.set_mode(data, "pilot", by="test", now=T0)
    write_env(home)
    return home


def test_plugin_captures_reply_without_a_turn_and_lets_the_message_through(ruby_profile, monkeypatch):
    data = ruby_profile / "workspace"
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()), transport=FakeTelegram())
    assert rec["reason"] == "sent"
    mid = rows(data, "SELECT message_ref FROM deliveries")[0]["message_ref"]
    mod, ctx = load_plugin(monkeypatch, ruby_profile)
    assert "pre_gateway_dispatch" in ctx.hooks
    cb = ctx.hooks["pre_gateway_dispatch"][0]
    monkeypatch.setenv("RUBY_NOW", (T0 + timedelta(minutes=3)).isoformat())
    assert cb(event=event(CHAT, "424242000")) is None                    # unrelated message: untouched
    assert cb(event=event("31337", mid)) is None                          # stranger's chat: ignored
    assert rows(data, "SELECT state FROM questions")[0]["state"] == "asked"
    assert cb(event=event(CHAT, mid), gateway=object(), session_store=None) is None   # never skip / rewrite
    q = rows(data, "SELECT state, answer_fact_id FROM questions")[0]
    assert q["state"] == "answered" and q["answer_fact_id"] is None          # "Yes please" is status, not memory
    assert rows(data, "SELECT id FROM learned_facts") == []
    assert cb(event=None) is None and cb() is None                        # malformed: ignored, no raise


def test_plugin_captures_group_reply_only_from_the_allowed_user(ruby_profile, monkeypatch):
    data = ruby_profile / "workspace"
    with (ruby_profile / ".env").open("a") as fh:
        fh.write(f"TELEGRAM_ALLOWED_USERS={USER}\n")
    rec = run(T0, {"todoist": [TASK]}, ready_script(qdecision()), transport=FakeTelegram())
    assert rec["reason"] == "sent"
    mid = rows(data, "SELECT message_ref FROM deliveries")[0]["message_ref"]
    mod, ctx = load_plugin(monkeypatch, ruby_profile)
    cb = ctx.hooks["pre_gateway_dispatch"][0]
    monkeypatch.setenv("RUBY_NOW", (T0 + timedelta(minutes=3)).isoformat())
    assert cb(event=event(CHAT, mid, chat_type="group", user_id=MEMBER)) is None     # another member: ignored
    assert cb(event=event(CHAT, mid, chat_type="group", user_id=USER, is_bot=True)) is None   # a bot: ignored
    assert cb(event=event(CHAT, mid, chat_type="group")) is None                     # no sender id: ignored
    assert rows(data, "SELECT state FROM questions")[0]["state"] == "asked"
    assert cb(event=event(CHAT, mid, chat_type="group", user_id=USER)) is None       # the user: captured
    assert rows(data, "SELECT state FROM questions")[0]["state"] == "answered"


def test_plugin_reply_hook_inert_outside_ruby_profile(ruby_profile, tmp_path, monkeypatch):
    data = ruby_profile / "workspace"
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()), transport=FakeTelegram())
    mid = rows(data, "SELECT message_ref FROM deliveries")[0]["message_ref"]
    other = tmp_path / "profiles" / "business"
    other.mkdir(parents=True)
    mod, ctx = load_plugin(monkeypatch, other)
    assert ctx.hooks["pre_gateway_dispatch"][0](event=event(CHAT, mid)) is None
    assert rows(data, "SELECT state FROM questions")[0]["state"] == "asked"


# ---------- rollup + rubyctl ----------

def test_rollup_counts_questions_asked_and_answered(setup):
    data, chat, mid = _live_question(setup)
    conn = store.open_store(data)
    questions.record_reply(conn, home_chat_id=CHAT, chat_id=chat, chat_type="dm", from_bot=False,
                           reply_to_message_id=mid, text="Yes", now=T0 + timedelta(minutes=1))
    doc = rollup.build(conn, T0 + timedelta(minutes=2), {"mode": "pilot", "ramp": "week1"}, hold=False)
    conn.close()
    assert doc["productivity"]["questions_asked"] == 1 and doc["productivity"]["questions_answered"] == 1
    assert doc["findings"]["learned_facts_added"]["answered"] == 0        # a status "Yes" adds no learned fact


def test_rubyctl_questions_list(setup, capsys, monkeypatch):
    data = setup()
    run(T0, {"todoist": [TASK]}, ready_script(qdecision()))
    import rubyctl
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "questions", "list", "--data-dir", str(data), "--json"])
    assert rubyctl.main() == 0
    got = json.loads(capsys.readouterr().out)
    assert len(got) == 1 and got[0]["state"] == "asked" and got[0]["shadow"] == 1
    monkeypatch.setattr(sys, "argv", ["rubyctl.py", "questions", "list", "--data-dir", str(data)])
    assert rubyctl.main() == 0
    assert "asked" in capsys.readouterr().out


def test_prompt_question_categories_match_learned_categories():
    from ruby import prompt
    assert tuple(prompt.QUESTION_CATEGORIES) == tuple(learned.CATEGORIES)
    props = prompt.SCHEMA["properties"]
    assert "question_topic" in props and "question_category" in props
    assert "question_topic" not in prompt.SCHEMA["required"]               # optional: old outputs stay valid
