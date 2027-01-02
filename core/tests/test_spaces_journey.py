"""Ruby Spaces end to end: a ``/spaces`` chat draft, then the operator commands on a disposable ``profiles/ruby``.

Nothing is faked but the host's registration context. The profile holds the files ``rubyctl`` ships; the plugin runs in
a child process that cannot import a top-level ``ruby``, and every command is its own ``ruby_spaces.py`` process.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import rubyctl
from child_env import child_env
from ruby.spaces import session, templates

PAGE = "/api/plugins/ruby-controls/spaces/mobile"
SAMPLES = [
    *session.EXAMPLES,
    "Track books with title, author, rating and finished",
    "a packing list",
    "a quiz",
    "client pipeline",
    "Create a plant log with name, watered, notes and next feeding date. Show a checklist of watered",
    'Track repairs with "Parts & labor" (money), "Media: kind", "`Room` <3" and "[[Café]]"',
]
FULL = {"schema": "ruby-spaces/v1", "title": "Everything",
        "fields": [{"key": "name", "label": "Name", "type": "text"}, {"key": "memo", "label": "Memo", "type": "note"},
                   {"key": "score", "label": "Score", "type": "number"},
                   {"key": "cost", "label": "Cost", "type": "money"},
                   {"key": "due", "label": "Due", "type": "date"}, {"key": "done", "label": "Done", "type": "bool"},
                   {"key": "stage", "label": "Stage", "type": "enum", "options": ["New", "Won"]}],
        "widgets": [{"type": "table", "title": "All"}, {"type": "form", "title": "Add"}]}
ROW = {"name": "Alpha", "memo": "one\ntwo", "score": 0, "cost": 1299, "due": "2026-12-31", "done": False,
       "stage": "New"}

# The host calls ``register(ctx)`` once and later the handler with the raw text. ``register_command`` has the signature
# of Hermes' ``PluginContext``.
HOST = """
import importlib.util, json, os, sys
class Context:
    def __init__(self):
        self.commands, self.hooks = {}, []
    def register_hook(self, name, callback):
        self.hooks.append(name)
    def register_command(self, name, handler, description="", args_hint="", argument_mode=None, busy_policy=None):
        self.commands[name] = handler
job = json.load(sys.stdin)
spec = importlib.util.spec_from_file_location("host_loaded_ruby_feedback", job["plugin"])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
ctx = Context()
module.register(ctx)
if job["later_home"]:
    os.environ["HERMES_HOME"] = job["later_home"]
replies = [ctx.commands["spaces"](text) for text in job["texts"]]
spaces = {n: m.__file__ for n, m in sys.modules.items() if ".spaces." in n}
json.dump({"commands": sorted(ctx.commands), "hooks": len(ctx.hooks), "replies": replies, "spaces": spaces,
           "top_level": "ruby" in sys.modules or importlib.util.find_spec("ruby") is not None}, sys.stdout)
"""


def given(review: dict) -> str:
    """One argument, so a token that starts with "-" cannot fail an unrelated test by chance; the two-argument form the
    help documents has its own test below."""
    return f"--token={review['token']}"


class Profile:
    def __init__(self, root: Path, name: str = "ruby", *, package: bool = True):
        self.home = root / "profiles" / name
        self.data = self.home / "workspace"
        self.data.mkdir(parents=True, mode=0o700)
        shipped = {"scripts": rubyctl.sources() if package else {},
                   "plugins": rubyctl.plugin_sources(("ruby_feedback",))}
        for folder, files in shipped.items():
            for rel, source in files.items():
                target = self.home / folder / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

    def popen(self, *argv: str) -> subprocess.Popen:
        env = child_env({"HERMES_HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, home=self.home)
        return subprocess.Popen([sys.executable, "-I", "-B", *argv], env=env, cwd=self.home, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    # -- chat

    def host(self, *texts: str, later_home: Path | None = None) -> dict:
        child = self.popen("-c", HOST)
        plugin = self.home / "plugins" / "ruby_feedback" / "__init__.py"
        out, err = child.communicate(json.dumps({"plugin": str(plugin), "texts": texts,
                                                 "later_home": str(later_home) if later_home else None}), timeout=60)
        assert (child.returncode, err) == (0, "")
        return json.loads(out)

    def draft(self, text: str) -> dict:
        reply, = self.host(text)["replies"]
        assert reply.count("```") == 2, reply
        return json.loads(reply.split("```")[1].removeprefix("json\n"))

    # -- operator commands

    def start(self, *argv: str) -> subprocess.Popen:
        return self.popen(str(self.home / "scripts" / "ruby_spaces.py"), *argv)

    @staticmethod
    def finish(child: subprocess.Popen, stdin: str = "") -> dict:
        out, err = child.communicate(stdin, timeout=60)
        reply = json.loads(out)
        assert err == "" and child.returncode == (0 if reply["ok"] else 1), (child.returncode, out, err)
        return reply

    def cli(self, *argv: str, stdin: str = "") -> dict:
        return self.finish(self.start(*argv), stdin)

    def ok(self, *argv: str, stdin: str = "") -> dict:
        reply = self.cli(*argv, stdin=stdin)
        assert reply["ok"], (argv, reply)
        return reply

    def code(self, *argv: str, stdin: str = "") -> str:
        reply = self.cli(*argv, stdin=stdin)
        assert set(reply) == {"ok", "code"} and reply["ok"] is False, (argv, reply)
        return reply["code"]

    def review(self, kind: str, **change) -> dict:
        return self.ok("preview", stdin=json.dumps({"kind": kind, **change}))

    def refused(self, kind: str, **change) -> str:
        return self.code("preview", stdin=json.dumps({"kind": kind, **change}))

    def confirm(self, review: dict) -> dict:
        return self.ok("confirm", given(review))

    def change(self, kind: str, **change) -> dict:
        return self.confirm(self.review(kind, **change))

    def show(self, sid: str) -> dict:
        return self.ok("show", "--id", sid)["space"]

    def files(self) -> dict:
        return {str(p.relative_to(self.data)): p.read_bytes() for p in self.data.rglob("*") if p.is_file()}


def exact(value) -> str:
    """Equal only with equal JSON types: ``False`` is not ``0`` and ``1299`` is not ``1299.0``."""
    return json.dumps(value, sort_keys=True)


@pytest.fixture
def root(tmp_path) -> Path:
    return Path(os.path.realpath(tmp_path))


@pytest.fixture
def ruby(root) -> Profile:
    return Profile(root)


@pytest.fixture
def full(ruby):
    """(profile, id of a Space with one row, that row's id); the Space is at revision 2."""
    ruby.ok("enable")
    sid = ruby.change("create", definition=FULL)["id"]
    ruby.change("add", id=sid, rev=1, values=ROW)
    return ruby, sid, ruby.show(sid)["rows"][0]["id"]


# --- chat -------------------------------------------------------------------------------------------------------------

def test_the_plugin_registers_spaces_and_runs_the_installed_package_under_a_private_name(ruby):
    seen = ruby.host(SAMPLES[0])
    assert seen["commands"] == ["spaces"] and seen["hooks"] == 4
    assert seen["top_level"] is False
    names = {name.split(".spaces.")[1]: name for name in seen["spaces"]}
    assert {"session", "builder", "schema", "templates"} <= set(names)
    assert not {"service", "storage", "cli"} & set(names)
    assert all(name.startswith("_ruby_feedback_runtime_") for name in names.values())
    installed = ruby.home / "scripts" / "ruby" / "spaces"
    assert {Path(path).parent for path in seen["spaces"].values()} == {installed}
    assert "Nothing has been saved" in seen["replies"][0] and PAGE in seen["replies"][0]
    assert ruby.files() == {}


def test_spaces_is_registered_and_answers_only_for_the_ruby_profile(root, ruby):
    other = Profile(root, "other")
    assert other.host()["commands"] == []
    reply, = ruby.host(SAMPLES[0], later_home=other.home)["replies"]
    assert "unavailable" in reply and "```" not in reply and str(root) not in reply
    bare = Profile(root / "bare", package=False)
    reply, = bare.host(SAMPLES[0])["replies"]
    assert "unavailable" in reply and "```" not in reply and str(root) not in reply


def test_chat_neither_shows_nor_touches_saved_spaces(full):
    ruby, sid, row = full
    waiting = ruby.review("update", id=sid, rev=2, row=row, values={"name": "Beta"})
    before = ruby.files()
    texts = ["list", "status", "show Everything", f"show {sid}", f"export {sid}", "edit Everything", "undo",
             f"confirm {waiting['token']}", f"cancel {waiting['token']}", "disable", "delete Everything", "help"]
    for text, reply in zip(texts, ruby.host(*texts)["replies"], strict=True):
        assert PAGE in reply and "```" not in reply, text
        assert not any(private in reply for private in ("Everything", "Alpha", sid, waiting["token"])), text
    assert ruby.files() == before
    assert ruby.confirm(waiting) == {"ok": True, "id": sid, "rev": 3}      # chat did not use the review up


# --- draft, then create -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", SAMPLES)
def test_a_draft_is_created_exactly_as_chat_showed_it(ruby, text):
    draft = ruby.draft(text)
    assert ruby.refused("create", definition=draft) == "disabled" and ruby.files() == {}
    ruby.ok("enable")
    pasted = ruby.review("create", definition=draft)
    assert pasted["change"] == {"kind": "create", "definition": draft} and draft["title"] in pasted["summary"]
    described = ruby.ok("describe", "--text", text)                       # "describe it the same way there"
    assert described["change"] == pasted["change"]
    assert ruby.ok("list")["spaces"] == []                                # reviews save no Space
    made = ruby.confirm(pasted)
    assert made["rev"] == 1
    space = ruby.show(made["id"])
    assert (space["title"], space["definition"]) == (draft["title"], draft)
    assert (space["rows"], space["projection"]) == ([], None)
    ruby.ok("cancel", given(described))
    assert ruby.code("confirm", given(described)) == "cancelled"
    assert [item["id"] for item in ruby.ok("list")["spaces"]] == [made["id"]]


# --- edit and clear ---------------------------------------------------------------------------------------------------

def test_typed_values_are_added_edited_and_shown_as_reviewed(full):
    ruby, sid, row = full
    space = ruby.show(sid)
    assert space["rev"] == 2 and space["total"] == 1 and exact(space["rows"][0]["values"]) == exact(ROW)
    review = ruby.review("update", id=sid, rev=2, row=row, values={"cost": 505, "done": True, "stage": "Won"})
    assert all(part in review["summary"] for part in ("5.05", "12.99", "Stage: Won", "Done: yes"))
    assert exact(ruby.show(sid)) == exact(space)
    assert ruby.confirm(review)["rev"] == 3
    assert exact(ruby.show(sid)["rows"][0]["values"]) == exact({**ROW, "cost": 505, "done": True, "stage": "Won"})


@pytest.mark.parametrize("key, empty", [*((key, None) for key in ROW), ("name", ""), ("memo", "")])
def test_clearing_one_field_keeps_the_others_and_undo_brings_it_back(full, key, empty):
    ruby, sid, row = full
    review = ruby.review("update", id=sid, rev=2, row=row, values={key: empty})
    assert "empty" in review["summary"]
    ruby.confirm(review)
    assert exact(ruby.show(sid)["rows"]) == exact([{"id": row, "values": {k: v for k, v in ROW.items() if k != key}}])
    ruby.change("undo", id=sid, rev=3)
    assert exact(ruby.show(sid)["rows"]) == exact([{"id": row, "values": ROW}])


def test_a_field_can_leave_the_layout_only_once_it_is_cleared(full):
    ruby, sid, row = full
    less = {**FULL, "fields": [field for field in FULL["fields"] if field["key"] != "memo"]}
    assert ruby.refused("revise", id=sid, rev=2, definition=less) == "data_loss"
    ruby.change("update", id=sid, rev=2, row=row, values={"memo": None})
    review = ruby.review("revise", id=sid, rev=3, definition=less)
    assert "Memo" in review["summary"]
    ruby.confirm(review)
    kept = {key: value for key, value in ROW.items() if key != "memo"}
    space = ruby.show(sid)
    assert space["definition"] == less and exact(space["rows"][0]["values"]) == exact(kept)
    ruby.change("undo", id=sid, rev=4)
    space = ruby.show(sid)
    assert space["definition"] == FULL and exact(space["rows"][0]["values"]) == exact(kept)


def test_a_layout_described_in_words_keeps_every_entry(full):
    ruby, sid, _ = full
    words = ("redesign", "--id", sid, "--text", "Add owner and rename cost to Price", "--rev")
    made = ruby.confirm(ruby.ok(*words, "2"))
    space = ruby.show(sid)
    assert [(f["key"], f["label"]) for f in space["definition"]["fields"]][-1] == ("owner", "Owner")
    assert {f["key"]: f["label"] for f in space["definition"]["fields"]}["cost"] == "Price"
    assert exact(space["rows"][0]["values"]) == exact(ROW)
    assert ruby.code(*words, "2") == "stale"
    assert ruby.code("redesign", "--id", sid, "--rev", "3", "--text", "Remove the memo field") == "would_lose_data"
    assert ruby.show(sid)["rev"] == made["rev"] == 3


# --- stale and repeated confirmations ---------------------------------------------------------------------------------

def test_the_second_of_two_reviews_is_stale_and_changes_nothing(full):
    ruby, sid, row = full
    first, second = (ruby.review("update", id=sid, rev=2, row=row, values={"name": name}) for name in ("One", "Two"))
    ruby.confirm(first)
    after = ruby.show(sid)
    assert ruby.code("confirm", given(second)) == "stale"
    assert ruby.code("confirm", given(second)) == "unknown_token"
    assert ruby.code("confirm", given(first)) == "already_applied"
    for kind, change in (("add", {"values": {}}), ("remove", {"row": row}), ("undo", {}), ("archive", {}),
                         ("duplicate", {}), ("revise", {"definition": FULL})):
        assert ruby.refused(kind, id=sid, rev=2, **change) == "stale", kind
    assert exact(ruby.show(sid)) == exact(after) and after["rows"][0]["values"]["name"] == "One"


@pytest.mark.parametrize("same, loser", [(True, "already_applied"), (False, "stale")])
def test_confirmations_at_the_same_time_apply_once(full, same, loser):
    ruby, sid, _ = full
    first = ruby.review("add", id=sid, rev=2, values={"name": "One"})
    second = first if same else ruby.review("add", id=sid, rev=2, values={"name": "Two"})
    running = [ruby.start("confirm", given(review)) for review in (first, second)]
    replies = [ruby.finish(child) for child in running]
    assert sorted(reply.get("code", "applied") for reply in replies) == sorted(["applied", loser])
    space = ruby.show(sid)
    assert (space["rev"], space["total"]) == (3, 2)


@pytest.mark.parametrize("command", ["confirm", "cancel"])
def test_a_token_that_starts_with_a_dash_is_read_as_a_token(ruby, command):
    """The store's tokens are URL-safe base64, so one in 64 starts with "-". The help says ``--token T``."""
    ruby.ok("enable")
    token = "-" + "A" * 42
    assert ruby.code(command, f"--token={token}") == "unknown_token"
    assert ruby.code(command, "--token", token) == "unknown_token"


# --- templates --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, words", [("business", "client pipeline"), ("subscription", "subscription tracker"),
                                         ("research", "research watch"), ("custom", "packing list"), ("quiz", "quiz"),
                                         ("scores", "scorekeeper")])
def test_a_built_in_template_reaches_chat_and_a_saved_space_unchanged(ruby, name, words):
    draft, template = ruby.draft(words), templates.example(name)
    assert (draft["fields"], draft["widgets"]) == (template["fields"], template["widgets"])
    ruby.ok("enable")
    sid = ruby.change("create", definition=draft)["id"]
    assert ruby.ok("export", "--id", sid)["definition"] == draft


def test_a_template_moves_the_layout_to_another_profile_without_entries_or_rights(root, full):
    ruby, sid, _ = full
    ruby.change("preferences", id=sid, rev=2, pinned=True, visibility="weekdays")
    exported = ruby.ok("export", "--id", sid)
    assert exported == {"ok": True, "definition": FULL}
    review = ruby.review("create", definition=exported["definition"])
    other = Profile(root / "second")
    assert other.refused("create", definition=exported["definition"]) == "disabled"
    other.ok("enable")
    assert other.code("confirm", given(review)) == "unknown_token"
    assert other.code("show", "--id", sid) == "not_found"
    made = other.change("create", definition=exported["definition"])["id"]
    space = other.show(made)
    assert made != sid and (space["definition"], space["rows"], space["pinned"], space["visibility"]) == (
        FULL, [], False, "always")
    assert [item["id"] for item in ruby.ok("list")["spaces"]] == [sid]


def test_a_copy_has_its_own_entries(full):
    ruby, sid, row = full
    copy = ruby.change("duplicate", id=sid, rev=2)["id"]
    twin = ruby.show(copy)
    assert copy != sid and twin["title"] == "Everything (copy)" and twin["rows"][0]["id"] != row
    assert exact(twin["rows"][0]["values"]) == exact(ROW)
    ruby.change("update", id=copy, rev=1, row=twin["rows"][0]["id"], values={"name": "Changed"})
    assert ruby.show(sid)["rows"][0]["values"]["name"] == "Alpha" and ruby.show(sid)["rev"] == 2


def test_a_template_with_contact_details_is_not_exported(ruby):
    ruby.ok("enable")
    sid = ruby.change("create", definition={**FULL, "title": "Calls to sam@example.com"})["id"]
    assert ruby.code("export", "--id", sid) == "private_content"


# --- undo -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["add", "update", "remove", "revise", "preferences", "archive"])
def test_undo_reverses_the_last_change_once(full, kind):
    ruby, sid, row = full
    change = {"add": {"values": {"name": "Second"}}, "update": {"row": row, "values": {"cost": None, "name": "Beta"}},
              "remove": {"row": row}, "revise": {"definition": {**FULL, "title": "Renamed"}},
              "preferences": {"pinned": True, "visibility": "hidden"}, "archive": {}}[kind]

    def state():
        return exact({key: value for key, value in ruby.show(sid).items() if key not in ("rev", "updated")})

    before = state()
    assert ruby.change(kind, id=sid, rev=2, **change)["rev"] == 3
    changed = state()
    assert changed != before
    review = ruby.review("undo", id=sid, rev=3)
    assert state() == changed                                             # a review alone undoes nothing
    assert ruby.confirm(review)["rev"] == 4
    assert state() == before
    assert ruby.refused("undo", id=sid, rev=4) == "nothing_to_undo"


def test_undo_of_a_restore_archives_again(full):
    ruby, sid, _ = full
    ruby.change("archive", id=sid, rev=2)
    assert ruby.ok("list")["spaces"] == [] and ruby.refused("add", id=sid, rev=3, values={}) == "archived"
    ruby.change("restore", id=sid, rev=3)
    ruby.change("undo", id=sid, rev=4)
    assert [item["id"] for item in ruby.ok("list", "--archived")["spaces"]] == [sid]
    assert exact(ruby.show(sid)["rows"][0]["values"]) == exact(ROW)
