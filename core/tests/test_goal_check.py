"""Goal check at entry (``ruby.goal_check`` and the entry ``ruby_goal_check.py``): one model call when a goal is typed
in Ruby Controls, and code checks before anything is shown. A real ``ruby.router.Router`` over a scripted transport
(no network); the entry runs as a subprocess with a synthetic ``HERMES_HOME`` and a stand-in model server on a
loopback port the test opens itself. Invented goals only."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from child_env import bridge_env
from conftest import ET, REPO
from router_helpers import FakeClock, completion_doc, models_doc, slots_doc
from ruby import goal_check, goal_help, router, store

MODEL = "daily/test-model"
NOW = datetime(2026, 12, 28, 19, 30, tzinfo=ET)          # a Monday, three days before the year ends
FAKE_SECRET = "token=abc123fake"                          # an invented credential-shaped string
WORK_TITLE = "Quarterly Falcon review"                    # an invented protected work item


def clear():
    return {"verdict": "clear", "title": "", "target": None, "questions": []}


def rewrite(title, target=None):
    return {"verdict": "rewrite", "title": title, "target": target, "questions": []}


def ask(*questions):
    return {"verdict": "ask", "title": "", "target": None, "questions": list(questions)}


class Model:
    """Ruby's own router over a scripted transport: ``answer`` (or the raw reply text), a busy slot or a dead link."""

    def __init__(self, answer=None, *, raw=None, busy=False, down=False):
        self.answer, self.raw, self.busy, self.down = answer, raw, busy, down
        self.posts: list[dict] = []
        self.kwargs: list[dict] = []
        clock = FakeClock()
        self._router = router.Router({"model": MODEL, "poll_interval_s": 1}, transport=self._transport,
                                     clock=clock.monotonic, sleep=clock.sleep)

    def _transport(self, method, url, body, connect_timeout, total_timeout, headers=None):
        if self.down:
            raise ConnectionRefusedError("no model server")
        if url.endswith("/models"):
            return 200, models_doc([(MODEL, "loaded")])
        if "/slots" in url:
            return 200, slots_doc([self.busy])
        self.posts.append(body)
        return 200, completion_doc(self.raw if self.raw is not None else self.answer, model=MODEL)

    def complete(self, *args, **kwargs):
        self.kwargs.append(kwargs)
        return self._router.complete(*args, **kwargs)


class Unchecked:
    """A router stand-in whose reply skips the router's own schema check, to prove the code checks stand alone."""

    def __init__(self, data):
        self.data, self.calls = data, 0

    def complete(self, *args, **kwargs):
        self.calls += 1
        return router.RouterResult("ok", data=self.data)


@pytest.fixture
def ws(tmp_path):
    goal_help.save(tmp_path, "check", True)
    return tmp_path


def review(ws, model, title, **over):
    fields = {"title": title, **{k: v for k, v in over.items() if k in ("target", "why")}}
    return goal_check.review(ws, fields, model, now=NOW, work_check=over.get("work_check"))


def shown_text(result) -> str:
    return json.dumps(result)


# ---------------------------------------------------------------- off, and what the model is sent

def test_switch_off_shows_nothing_and_builds_no_router(tmp_path, monkeypatch):
    def boom(_data):
        raise AssertionError("a router was built with the switch off")
    monkeypatch.setattr(goal_check, "_make_router", boom)
    assert goal_check.review(tmp_path, {"title": "Read more books"}, now=NOW) == (None, "off")
    assert goal_check.check(tmp_path, {"title": "Read more books"}, now=NOW) is None
    goal_help.save(tmp_path, "fact", True)                  # another key does not turn the check on
    goal_help.save(tmp_path, "offers", True)
    model = Model(ask("How much?"))
    assert review(tmp_path, model, "Read more books") == (None, "off") and model.posts == []
    code = ("import sys; from ruby import goal_check as g; "
            f"assert g.check({str(tmp_path / 'never')!r}, {{'title': 'Read more books'}}) is None; "
            "assert 'ruby.router' not in sys.modules, 'router imported with the switch off'")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", f"import sys; sys.path.insert(0, {str(REPO)!r}); {code}"],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-600:]


def test_one_call_restricted_by_default_with_only_what_he_typed(ws):
    model = Model(clear())
    assert review(ws, model, "Save $3,200 for a used piano", target="2027-08-31", why="For the school hall") \
        == (None, "clear")
    assert len(model.posts) == 1 and len(model.kwargs) == 1
    kw = model.kwargs[0]
    assert "restricted" not in kw and "thinking" not in kw and "max_tokens" not in kw   # the router's defaults
    assert kw["schema_name"] == "ruby_goal_check" and kw["deadline_s"] == goal_check.WAIT_S
    body = model.posts[0]
    assert body["response_format"]["json_schema"]["schema"] == goal_check.SCHEMA
    system, user = (m["content"] for m in body["messages"])
    assert json.loads(user) == {"today": "2026-12-28 (Monday)", "goal": "Save $3,200 for a used piano",
                                "finish_by": "2027-08-31", "why_it_matters": "For the school hall"}
    for gap in ("No finish line", "No starting figure", "An undefined word", "An ambiguous place name",
                "two different years"):
        assert gap in system
    assert "No advice and no opinion" in system and "Never invent" in system


def test_the_schema_allows_at_most_two_short_questions_and_a_title_within_the_goal_limit():
    props = goal_check.SCHEMA["properties"]
    assert props["verdict"]["enum"] == ["clear", "rewrite", "ask"]
    assert props["questions"]["maxItems"] == 2 and props["questions"]["items"]["maxLength"] == 140
    assert props["title"]["maxLength"] == 120 and goal_check.SCHEMA["additionalProperties"] is False


# ---------------------------------------------------------------- a clearer wording

def test_a_wording_in_his_own_figures_is_shown(ws):
    model = Model(rewrite("Save $3,200 for a used piano by 31 August", "2027-08-31"))
    got, why = review(ws, model, "save 3200 dollars, used piano, by August 31")
    assert why == "rewrite"
    assert got == {"verdict": "rewrite", "title": "Save $3,200 for a used piano by 31 August", "target": "2027-08-31"}


def test_a_wording_keeps_the_date_he_typed_and_an_unchanged_one_is_nothing(ws):
    got, _ = review(ws, Model(rewrite("Run a 10 km race")), "run a 10k race", target="2027-05-01")
    assert got == {"verdict": "rewrite", "title": "Run a 10 km race", "target": "2027-05-01"}
    assert review(ws, Model(rewrite("Run a 10k race", "2027-05-01")), "Run a 10k race", target="2027-05-01") \
        == (None, "clear")


@pytest.mark.parametrize("title, typed", [
    ("Read 24 books", "read more books"),                         # a figure he never typed
    ("Read twenty books", "read more books"),                        # the same, spelled out
    ("Plant 15 new trees in the community orchard", "plant more trees in the community orchard"),
    ("Save 3,500 for a piano", "save 3,200 for a piano"),        # a different figure
    ("Walk the dog twice a day", "walk the dog more"),
])
def test_an_invented_figure_is_never_shown_and_one_fixed_question_stands_in(ws, title, typed):
    got, why = review(ws, Model(rewrite(title)), typed)
    assert why == "new_figure" and got == {"verdict": "ask", "questions": [goal_check.ASK_FIGURE]}
    assert not re.search(r"\d", shown_text(got)) and "twenty" not in shown_text(got) and "twice" not in shown_text(got)


@pytest.mark.parametrize("title, target, typed", [
    ("Save for a used piano", "2027-04-15", "save for a used piano in the spring"),   # a date he never typed
    ("Save for a used piano in April", None, "save for a used piano in the spring"),  # a month in the wording
    ("Plant more trees", "2026-12-31", "plant more trees by the end of the year"),            # the model picked a year
    ("Finish the shed", "2028-06-30", "finish the shed by June 30"),          # his day and month, not the next one
    ("Finish the shed", "2027-06-30", "finish the shed by June 30 2028"),     # he typed another year
    ("Finish the shed by Friday", None, "finish the shed soon"),
    ("Finish the shed by 30 June 2027", None, "finish the shed by 30 June"),  # a year in the wording he did not type
])
def test_an_invented_date_is_never_shown_and_one_fixed_question_stands_in(ws, title, target, typed):
    got, why = review(ws, Model(rewrite(title, target)), typed)
    assert why == "new_date" and got == {"verdict": "ask", "questions": [goal_check.ASK_DATE]}
    assert "20" not in shown_text(got) and "April" not in shown_text(got) and "Friday" not in shown_text(got)


@pytest.mark.parametrize("target, typed", [
    ("2027-06-30", "finish the shed by June 30"),               # no year typed: the next 30 June, worked out in code
    ("2027-06-30", "finish the shed by the 30th of June"),
    ("2026-12-31", "finish the shed by 31 Dec"),                # still ahead this year
    ("2028-03-01", "finish the shed by March 1, 2028"),         # the year he typed
    ("2027-09-15", "finish the shed, due 2027-09-15"),          # an ISO date in his text
])
def test_his_own_date_moves_into_finish_by(ws, target, typed):
    got, why = review(ws, Model(rewrite("Finish the shed", target)), typed)
    assert why == "rewrite" and got == {"verdict": "rewrite", "title": "Finish the shed", "target": target}


def test_a_title_over_the_limit_or_a_bad_date_is_refused(ws):
    long = "Read " + "many " * 30 + "books"
    assert len(long) > 120
    assert review(ws, Model(rewrite(long)), "read books") == (None, "invalid_output")       # the router's schema
    assert review(ws, Unchecked(rewrite(long)), "read books") == (None, "bad_wording")      # and the code on its own
    assert review(ws, Unchecked(rewrite("Read books", "2027-02-30")), "read books") == (None, "bad_wording")
    assert review(ws, Unchecked(rewrite("Read books", "next June")), "read books") == (None, "bad_wording")
    assert review(ws, Unchecked(rewrite("   ")), "read books") == (None, "bad_wording")
    assert review(ws, Unchecked(rewrite("Read\x1b[31m books")), "read books") == (None, "bad_wording")


# ---------------------------------------------------------------- questions

def test_one_or_two_questions_are_shown_as_asked(ws):
    q1, q2 = "How many trees are in the orchard today?", "Do you mean the end of 2026 or the end of 2027?"
    got, why = review(ws, Model(ask(q1, q2)), "plant more trees in the community orchard by the end of the year")
    assert why == "ask" and got == {"verdict": "ask", "questions": [q1, q2]}
    assert review(ws, Model(ask(q1)), "plant more trees")[0] == {"verdict": "ask", "questions": [q1]}


def test_more_than_two_questions_are_refused_not_trimmed(ws):
    three = ask("How many now?", "How many by when?", "Which kind of tree?")
    assert review(ws, Model(three), "plant more trees") == (None, "invalid_output")          # the router's schema
    assert review(ws, Unchecked(three), "plant more trees") == (None, "too_many_questions")  # and the code on its own
    assert review(ws, Unchecked(ask()), "plant more trees") == (None, "invalid_output")
    assert review(ws, Unchecked(ask("x" * 141)), "plant more trees") == (None, "bad_question")
    assert review(ws, Unchecked(ask("How many?", 7)), "plant more trees") == (None, "invalid_output")


@pytest.mark.parametrize("question", [
    "Do you want to read 25 books by 1 March 2027?",          # an amount and a day he never typed
    "Is 40 pages a day what you have in mind?",
    "Do you mean twenty books?",                              # the same, spelled out
    "Do you mean the 3rd or the 30th?",
])
def test_a_question_with_a_figure_he_did_not_type_is_not_shown(ws, question):
    assert review(ws, Model(ask(question)), "read more books before the book fair") == (None, "new_figure")
    assert review(ws, Model(ask("Which books do you mean?", question)), "read more books") == (None, "new_figure")


@pytest.mark.parametrize("question, typed", [
    ("Do you mean the end of 2026 or the end of 2027?", "read more books by the end of the year"),   # two years to choose
    ("How many books, and by which date?", "read more books"),                                       # no figure at all
    ("Are the 12 books the ones on the school list?", "read 12 books"),                              # his own figure
    ("Is 1,200 pages the whole list?", "read 1200 pages"),
    ("Do you mean all twenty books?", "read the twenty books on the list"),                          # his own, spelled out
    ("Which one do you mean, and is it a weekly count?", "read more books"),                         # everyday words
])
def test_a_question_with_no_figure_of_its_own_is_shown(ws, question, typed):
    assert review(ws, Model(ask(question)), typed) == ({"verdict": "ask", "questions": [question]}, "ask")


@pytest.mark.parametrize("question", [
    "Is 15 new trees a realistic number for one year?",
    "Have you considered a smaller target first?",
    "Would it be better to aim for the summer?",
    "I suggest counting trees weekly. How many do you have?",
])
def test_a_question_that_judges_or_advises_is_not_shown(ws, question):
    assert review(ws, Model(ask(question)), "plant 15 new trees by October 31") == (None, "judgement")


def test_a_word_he_typed_himself_is_not_a_judgement(ws):
    q = "What would make the budget realistic: a monthly figure or a yearly one?"
    got, why = review(ws, Model(ask(q)), "set a realistic budget")
    assert why == "ask" and got["questions"] == [q]


# ---------------------------------------------------------------- nothing shown, never blocked

@pytest.mark.parametrize("model, why", [
    (Model(clear()), "clear"),
    (Model(ask("How much?"), busy=True), "busy_timeout"),
    (Model(ask("How much?"), down=True), "offline"),
    (Model(raw="I think this goal is fine."), "invalid_output"),
    (Model(raw='{"verdict": "ask", "questions": ["How much?"]}'), "invalid_output"),     # fields missing
    (Model({"verdict": "advise", "title": "", "target": None, "questions": []}), "invalid_output"),
    (Unchecked("clear"), "invalid_output"),
    (Unchecked({"verdict": "maybe"}), "invalid_output"),
])
def test_clear_busy_offline_and_invalid_replies_show_nothing(ws, model, why):
    assert review(ws, model, "read more books") == (None, why)


def test_no_route_and_a_router_that_raises_show_nothing(ws):
    assert goal_check.review(ws, {"title": "read more books"}, now=NOW) == (None, "no_route")        # no router.json
    (ws / "router.json").write_text("{not json")
    assert goal_check.review(ws, {"title": "read more books"}, now=NOW) == (None, "no_route")

    class Broken:
        def complete(self, *a, **k):
            raise RuntimeError("boom")
    assert review(ws, Broken(), "read more books") == (None, "internal:RuntimeError")


def test_the_request_is_bounded_and_fallback_entries_too(ws):
    (ws / "router.json").write_text(json.dumps({
        "schema": "ruby-router/v1", "model": MODEL, "base_url": "http://127.0.0.1:9", "total_timeout_s": 600,
        "fallbacks": [{"label": "second", "base_url": "http://127.0.0.1:10", "model": MODEL, "total_timeout_s": 300}]}))
    r = goal_check._make_router(ws)
    assert r.cfg["total_timeout_s"] == goal_check.REQUEST_S
    assert [ep.cfg["total_timeout_s"] for _label, ep in r.chain] == [goal_check.REQUEST_S, goal_check.REQUEST_S]
    assert goal_check.WAIT_S + goal_check.REQUEST_S < 60


@pytest.mark.parametrize("fields", [
    {"title": ""}, {"title": "x" * 121}, {"title": "read more books", "target": "June"}, {"title": "a\x07b"}, {}, None,
    {"title": "read more books", "why": "y" * 501},
])
def test_what_the_save_would_refuse_is_never_sent_to_the_model(ws, fields):
    model = Model(ask("How much?"))
    assert goal_check.review(ws, fields, model, now=NOW) == (None, "bad_input") and model.posts == []


def test_a_secret_is_neither_sent_nor_shown(ws):
    model = Model(ask("How much?"))
    assert review(ws, model, f"Rotate {FAKE_SECRET} by June 30") == (None, "secret") and model.posts == []
    assert review(ws, Model(rewrite(f"Read more books {FAKE_SECRET}")), "read more books") == (None, "secret")
    assert review(ws, Model(ask(f"Is {FAKE_SECRET} yours?")), "read more books") == (None, "secret")


def test_a_protected_work_phrase_is_neither_sent_nor_shown(ws):
    def work_check(text):
        if WORK_TITLE.lower() in text.lower():
            raise ValueError("work_content")
    model = Model(ask("How much?"))
    assert review(ws, model, f"Prepare the {WORK_TITLE}", work_check=work_check) == (None, "work_content")
    assert model.posts == []
    assert review(ws, Model(rewrite(f"Read more books before the {WORK_TITLE}")), "read more books", work_check=work_check) \
        == (None, "work_content")
    assert review(ws, Model(ask(f"Before or after the {WORK_TITLE}?")), "read more books", work_check=work_check) \
        == (None, "work_content")
    assert review(ws, Model(ask("How many books?")), "read more books", work_check=work_check)[1] == "ask"


# ---------------------------------------------------------------- never on a run

IMPORTS = re.compile(r"^\s*(?:from\s+\S*\s+import\s+.*\bgoal_check\b|import\s+.*\bgoal_check\b|from\s+\S*goal_check\s+import)",
                     re.M)


def test_only_the_entry_imports_the_goal_check():
    """Never on a run: no tick, digest, dream, overnight stage, mission or routine reaches ``ruby.goal_check``."""
    importers = sorted(p.relative_to(REPO).as_posix() for p in REPO.rglob("*.py")
                       if "tests" not in p.relative_to(REPO).parts and IMPORTS.search(p.read_text(encoding="utf-8")))
    assert importers == ["ruby_goal_check.py"]
    assert not any(IMPORTS.search(p.read_text(encoding="utf-8").replace("ruby_goal_check", ""))
                   for p in REPO.glob("ruby_*.py") if p.name != "ruby_goal_check.py")
    # Loaded for real too (the mission and routine entries refuse to be imported; the scan above covers them).
    runs = ("ruby_tick", "ruby_digest", "ruby_dream", "ruby_anticipate", "ruby_goals", "ruby_controls_goals")
    code = (f"import sys; sys.path.insert(0, {str(REPO)!r}); import importlib\n"
            f"for name in {runs!r}:\n    importlib.import_module(name)\n"
            "hit = sorted(m for m in sys.modules if 'goal_check' in m)\nassert not hit, hit\n")
    p = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-800:]


def test_the_entry_ships_with_ruby():
    import rubyctl
    src = rubyctl.sources()
    assert src["ruby_goal_check.py"] == REPO / "ruby_goal_check.py"
    assert "ruby/goal_check.py" in src and "ruby/goal_help.py" in src


# ---------------------------------------------------------------- the entry, as Ruby Controls starts it

class _Server(BaseHTTPRequestHandler):
    answer: dict = {}
    posts: list = []

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        self._send(models_doc([(MODEL, "loaded")]) if self.path.endswith("/models") else slots_doc([False]))

    def do_POST(self):  # noqa: N802
        type(self).posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._send(completion_doc(type(self).answer, model=MODEL))

    def log_message(self, *a):
        pass


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "profiles" / "ruby"
    w = h / "workspace"
    w.mkdir(parents=True)
    conn = store.open_store(w)
    store.save_snapshot(conn, "t-goal-check", NOW, "weekday", [
        {"ref": "cal:w1", "source": "calendar", "lane": "work", "title": WORK_TITLE, "start": "2026-12-29T15:00:00+00:00"}], [])
    conn.close()
    return h


@pytest.fixture
def server(home):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    _Server.answer, _Server.posts = clear(), []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (home / "workspace" / "router.json").write_text(json.dumps({
        "schema": "ruby-router/v1", "model": MODEL, "base_url": f"http://127.0.0.1:{srv.server_port}"}))
    yield _Server
    srv.shutdown()
    srv.server_close()


def entry(home, payload, cmd="check", env_home=None):
    env = {"HERMES_HOME": str(env_home or home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_NOW": NOW.isoformat()}
    p = subprocess.run([sys.executable, "-I", "-B", str(REPO / "ruby_goal_check.py"), cmd], input=json.dumps(payload),
                       capture_output=True, text=True, env=bridge_env(env), timeout=60)
    assert p.returncode == 0 and p.stderr == "", p.stderr[-600:]
    return json.loads(p.stdout)


def test_entry_off_by_default_calls_nothing(home, server):
    assert entry(home, {"title": "read more books"}) == {"ok": True, "check": None, "outcome": "off"}
    assert server.posts == []
    assert sorted(p.name for p in (home / "workspace").iterdir() if p.name != "ruby.db" and not p.name.startswith("ruby.db-")) \
        == ["router.json"]                                          # nothing written


def test_entry_end_to_end_and_it_saves_nothing(home, server):
    goal_help.save(home / "workspace", "check", True)
    before = (home / "workspace" / "ruby.db").read_bytes()
    server.answer = rewrite("Save $3,200 for a used piano", "2027-08-31")
    out = entry(home, {"title": "save 3200 dollars, used piano, by August 31", "why": "For the school hall"})
    assert out == {"ok": True, "outcome": "rewrite",
                   "check": {"verdict": "rewrite", "title": "Save $3,200 for a used piano", "target": "2027-08-31"}}
    assert len(server.posts) == 1
    assert json.loads(server.posts[0]["messages"][-1]["content"])["today"] == "2026-12-28 (Monday)"
    server.answer = ask("How many books, and by which date?")
    assert entry(home, {"title": "read more books"})["check"] == {"verdict": "ask", "questions": ["How many books, and by which date?"]}
    server.answer = rewrite("Read 24 books by March")
    out = entry(home, {"title": "read more books"})
    assert out["outcome"] == "new_figure" and out["check"]["questions"] == [goal_check.ASK_FIGURE]
    assert (home / "workspace" / "ruby.db").read_bytes() == before
    assert not (home / "workspace" / "goals").exists()


def test_entry_uses_the_bridges_work_tripwire(home, server):
    goal_help.save(home / "workspace", "check", True)
    server.answer = ask("How much?")
    assert entry(home, {"title": f"Prepare the {WORK_TITLE} by June 30"}) == {"ok": True, "check": None, "outcome": "work_content"}
    assert server.posts == []
    server.answer = ask(f"Is this before the {WORK_TITLE}?")
    assert entry(home, {"title": "read more books"}) == {"ok": True, "check": None, "outcome": "work_content"}


def test_entry_with_no_model_answers_at_once_with_nothing(home):
    goal_help.save(home / "workspace", "check", True)
    assert entry(home, {"title": "read more books"}) == {"ok": True, "check": None, "outcome": "no_route"}
    (home / "workspace" / "router.json").write_text(json.dumps({
        "schema": "ruby-router/v1", "model": MODEL, "base_url": "http://127.0.0.1:9", "connect_timeout_s": 0.5}))
    assert entry(home, {"title": "read more books"}) == {"ok": True, "check": None, "outcome": "offline"}


def test_entry_refuses_other_profiles_commands_and_fields(home, tmp_path):
    other = tmp_path / "profiles" / "assistant"
    (other / "workspace").mkdir(parents=True)
    assert entry(home, {"title": "x"}, env_home=other) == {"ok": False, "code": "wrong_profile"}
    assert entry(home, {"title": "x"}, cmd="status") == {"ok": False, "code": "unknown_command"}
    assert entry(home, {"title": "x", "category": "health"}) == {"ok": False, "code": "invalid:field"}
    assert entry(home, {"title": 7}) == {"ok": False, "code": "invalid:field", "field": "title"}
    assert entry(home, {"title": "x" * 2001}) == {"ok": False, "code": "invalid:field", "field": "title"}
    assert entry(home, ["read more books"]) == {"ok": False, "code": "bad_json"}
