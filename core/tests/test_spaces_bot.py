"""Ruby Spaces in ordinary chat: draft discovery, the separate ``ruby_spaces`` link tool and ``/spaces``.

``conversation`` (words to intent) and ``handoff`` (the one-time request) have their own suites. Here they are explicit
doubles, in the process and, for the installed plugin, as files in a disposable profile. The link setup is read by the
real ``links`` from a real file, except where a test names its own stand-in. The Hermes test loads the
plugin with the real plugin manager and tool registry of the checkout in ``HERMES_CORE``."""
from __future__ import annotations

import inspect
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

import rubyctl
from child_env import child_env
from ruby.missions import permissions
from ruby.spaces import bot, session

BASE = "https://ruby.example.ts.net:9443"
ORIGIN, PAGE = "https://reader.example.test", "/api/plugins/ruby-controls/spaces/mobile"
TICKET = "0123456789abcdef" * 2
LINK = f"{BASE}/mobile#request={TICKET}"
LABELS = ["Daily top headlines", "AI only", "AI and startups focus", "Big Tech, gadgets and deals"]
ADD = {"action": "add", "target": "Subscriptions", "values": {"Name": "Netflix", "Cost": "24.99"}}

DOUBLES = {
    "conversation": '''
def parse(text):
    if "CANARY" in text:
        raise ValueError("unsupported")
    if text == "open my tech news page":
        return {"action": "open", "target": "tech news page"}
    if text == "open Tech News":
        return {"action": "open", "target": "Tech News"}
    if text == "open my Spaces":
        return {"action": "list"}
    if "specifically AI" in text:
        return {"action": "news", "focus": "ai_only"}
    if "tech news" in text:
        return {"action": "news"}
    if text.startswith("show my "):
        return {"action": "open", "target": text[8:].capitalize()}
    if text.startswith("make "):
        return {"action": "create", "text": text[5:]}
    return {"action": "ask", "text": text}

def validate(intent):
    if type(intent) is not dict or "action" not in intent or "CANARY" in repr(intent):
        raise ValueError("invalid_intent")
    return dict(intent)

def resolve(ctx, intent):
    raise AssertionError("chat must never resolve a request")
''',
    "handoff": f'''
def propose(data, intent, now):
    return "{TICKET}"

def take(ctx, ticket):
    raise AssertionError("chat must never redeem a request")
'''}


def configure(data: Path, text=None, mode=0o600) -> Path:
    """The link setup as its owner would have it: a private folder, and a private file unless ``mode`` says otherwise."""
    path = data / "controls" / "spaces_chat.json"
    permissions.make_private_dir(path.parent)
    path.write_text(json.dumps({"base_url": BASE}) if text is None else text, encoding="utf-8")
    path.chmod(mode)
    return path


@pytest.fixture
def data(tmp_path) -> Path:
    path = Path(os.path.realpath(tmp_path)) / "profiles" / "ruby" / "workspace"
    path.parent.mkdir(parents=True)
    permissions.make_private_dir(path)
    return path


@pytest.fixture
def ports(monkeypatch):
    """The doubles in place of the two sibling modules; ``ports.sent`` holds every proposed request."""
    box = types.SimpleNamespace(sent=[], error=None, ticket=TICKET)
    for name, source in DOUBLES.items():
        module = types.ModuleType(f"ruby.spaces.{name}")
        exec(source, module.__dict__)
        monkeypatch.setitem(sys.modules, module.__name__, module)
        setattr(box, name, module)

    def propose(where, intent, now):
        assert isinstance(where, Path) and type(now) is int
        if box.error:
            raise box.error
        box.sent.append(intent)
        return box.ticket

    box.handoff.propose = propose
    return box


@pytest.fixture
def ready(data, ports):
    configure(data)
    return data


class Host:
    """The two registration calls with the parameters Hermes 633a2d9b gives them."""

    def __init__(self):
        self.tools, self.commands, self.hooks = [], [], []

    def register_tool(self, name, toolset, schema, handler, check_fn=None, requires_env=None, is_async=False,
                      description="", emoji="", override=False, default_platforms=(), strict_args=False,
                      validate_args=None):
        assert override is False
        self.tools.append(types.SimpleNamespace(name=name, toolset=toolset, schema=schema, handler=handler,
                                                check_fn=check_fn))

    def register_command(self, name, handler, description="", args_hint="", argument_mode=None, busy_policy=None):
        self.commands.append((name, handler))

    def register_hook(self, name, callback):
        self.hooks.append(name)


@pytest.fixture
def tool(ready):
    host = Host()
    bot.register(host, ready)
    item, = host.tools
    return lambda **args: json.loads(item.handler(args, task_id="t", session_id="s", user_task="u"))


# --- the owner's page -------------------------------------------------------------------------------------------------

def test_only_the_exact_configuration_is_used(data):
    assert bot.page_url(data) == ""
    path = configure(data)
    assert bot.page_url(data) == f"{BASE}/mobile"
    for origin in (ORIGIN, f"{ORIGIN}:8443"):
        path.write_text(json.dumps({"dashboard_origin": origin}), encoding="utf-8")
        assert bot.page_url(data) == origin + PAGE


@pytest.mark.parametrize("url", [
    "http://ruby.example:9443", "https://ruby.example", "https://ruby.example:443", "https://ruby.example:9443/",
    "https://ruby.example:9443/x", "https://ruby.example:9443?a=1", "https://ruby.example:9443#x",
    "https://me:pw@ruby.example:9443", "https://ruby.example:9443\n", " https://ruby.example:9443",
    "https://ruby..example:9443", "https://-ruby.example:9443", "https://r\u00fcby.example:9443", "https://:9443",
    "https://" + "a." * 130 + "b:9443", "javascript:9443", "", None, 7, [BASE]])
def test_any_other_address_is_refused(data, url):
    configure(data, json.dumps({"base_url": url}))
    assert bot.page_url(data) == ""


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", json.dumps([["base_url", BASE]]), json.dumps({"base_url": BASE, "token": "x"}),
    json.dumps({"url": BASE}), f'{{"base_url": "{BASE}", "base_url": "{BASE}"}}',
    json.dumps({"base_url": BASE}) + " " * 5000, "[" * 3000,
    json.dumps({"base_url": BASE, "dashboard_origin": ORIGIN})])
def test_any_other_document_is_refused(data, text):
    configure(data, text)
    assert bot.page_url(data) == ""


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes, links and pipes")
def test_the_file_must_be_the_owners_own_plain_file(data):
    path = configure(data)
    assert bot.page_url(data) == f"{BASE}/mobile"
    for mode in (0o644, 0o620, 0o602):
        path.chmod(mode)
        assert bot.page_url(data) == ""
    path.chmod(0o600)
    path.parent.chmod(0o755)
    assert bot.page_url(data) == ""
    path.parent.chmod(0o700)
    path.unlink()
    elsewhere = data / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "spaces_chat.json").write_text(json.dumps({"base_url": BASE}))
    path.symlink_to(elsewhere / "spaces_chat.json")
    assert bot.page_url(data) == ""
    path.unlink()
    os.mkfifo(path, 0o600)
    assert bot.page_url(data) == ""
    path.unlink()
    path.parent.rmdir()
    path.parent.symlink_to(elsewhere)
    assert bot.page_url(data) == ""


@pytest.mark.parametrize("found", [("", ""), (ORIGIN, ""), ("", PAGE), (ORIGIN,), None, OSError("CANARY /private/path")])
def test_anything_but_a_whole_address_means_no_link_and_no_reason(data, ports, monkeypatch, found):
    """``links`` is a stand-in here, then missing altogether."""
    def destination(where):
        assert where == data
        if isinstance(found, Exception):
            raise found
        return found

    links = types.ModuleType("ruby.spaces.links")
    links.destination = destination
    for module in (links, None):
        monkeypatch.setitem(sys.modules, "ruby.spaces.links", module)
        assert bot.page_url(data) == "" and bot.ready(data) is False
        for intent in (ADD, {"action": "list"}):
            reply = bot.respond(data, intent)
            assert reply["url"] == "" and bot._NO_LINK in reply["message"] and "CANARY" not in reply["message"]
    assert ports.sent == []


# --- replies ----------------------------------------------------------------------------------------------------------

def test_a_reply_has_no_way_to_receive_who_is_asking():
    assert list(inspect.signature(bot.respond).parameters) == ["data", "intent"]


def test_news_without_coverage_asks_and_prepares_nothing(ready, ports):
    reply = bot.respond(ready, {"action": "news"})
    assert set(reply) == {"message", "choices", "url"}
    assert reply["choices"] == LABELS and reply["url"] == "" and ports.sent == []


@pytest.mark.parametrize("focus, label", list(zip(("top", "ai_only", "ai_startups", "gadgets"), LABELS)))
def test_news_with_coverage_previews_the_page_without_inventing_headlines(ready, ports, focus, label):
    reply = bot.respond(ready, {"action": "news", "focus": focus})
    assert ports.sent == [{"action": "news", "focus": focus}] and reply["url"] == LINK and reply["choices"] == []
    text = reply["message"]
    assert label in text and "7:00" in text and "brief" in text and "No headlines" in text
    assert TICKET not in text and "http" not in text
    assert "once, for 15 minutes" in text and "Space doesn't expire" in text and "open Tech News" in text
    assert len(text) < 600                                 # one phone screen


READS = [({"action": "list"}, f"{BASE}/mobile"), ({"action": "open", "target": "Tech News"}, f"{BASE}/mobile#tech-news"),
         ({"action": "open", "target": " my tech  news space"}, f"{BASE}/mobile#tech-news")]


@pytest.mark.parametrize("intent, url", READS)
def test_a_plain_read_gets_the_same_link_every_time_and_looks_nothing_up(ready, ports, monkeypatch, intent, url):
    for name in ("service", "storage", "handoff"):
        monkeypatch.setitem(sys.modules, f"ruby.spaces.{name}", None)
    reply = bot.respond(ready, intent)
    assert reply == bot.respond(ready, intent) and (reply["url"], reply["choices"], ports.sent) == (url, [], [])
    assert all(part in reply["message"] for part in ("Sign in", "bookmark", "can't see"))
    assert "15 minutes" not in reply["message"] and "http" not in reply["message"]
    assert [p.name for p in ready.iterdir()] == ["controls"]


@pytest.mark.parametrize("intent, url", READS)
def test_a_plain_read_without_a_usable_address_has_no_link(data, ports, intent, url):
    for text in (None, json.dumps({"base_url": "https://evil.example/x#"})):
        if text:
            configure(data, text)
        reply = bot.respond(data, intent)
        assert reply["url"] == "" and bot._NO_LINK in reply["message"] and ports.sent == []


def test_a_dashboard_link_is_the_origin_the_fixed_page_and_a_fragment(data, ports):
    configure(data, json.dumps({"dashboard_origin": ORIGIN}))
    expected = [(intent, url.replace(f"{BASE}/mobile", ORIGIN + PAGE)) for intent, url in READS]
    for intent, url in [*expected, (ADD, f"{ORIGIN}{PAGE}#request={TICKET}")]:
        reply = bot.respond(data, intent)
        assert reply["url"] == url and ORIGIN not in reply["message"] and TICKET not in reply["message"]
        assert bot.reply(data, "open my Spaces").split("\n")[-1] == ORIGIN + PAGE      # alone on its line
    assert ports.sent == [ADD]


def test_every_link_says_to_sign_in_first_in_the_same_browser(ready):
    for intent in (ADD, {"action": "news", "focus": "top"}, *(intent for intent, _ in READS)):
        text = bot.respond(ready, intent)["message"]
        assert "Sign in first, then open the link in that same browser" in text and "open it again" in text
    assert "Sign in first" in bot.reply(ready, "help")


@pytest.mark.parametrize("target", ["Tech News archive", "Tech News#request=1", "//evil.example/tech news", "Tech", "News"])
def test_any_other_name_keeps_the_one_time_link(ready, ports, target):
    assert bot.respond(ready, {"action": "open", "target": target})["url"] == LINK and len(ports.sent) == 1


def test_a_saved_space_request_is_repeated_but_never_looked_up(ready, ports, monkeypatch):
    monkeypatch.setitem(sys.modules, "ruby.spaces.service", None)
    monkeypatch.setitem(sys.modules, "ruby.spaces.storage", None)
    reply = bot.respond(ready, ADD)
    assert ports.sent == [ADD] and reply["url"] == LINK
    assert all(part in reply["message"] for part in ("Subscriptions", "Netflix", "24.99", "Nothing has been changed"))
    assert [p.name for p in ready.iterdir()] == ["controls"]


@pytest.mark.parametrize("intent", [
    {"action": "open", "target": "Books"}, {"action": "open"}, {"action": "undo", "target": "Books"},
    {"action": "remove", "target": "Books", "row": "Dune"}, {"action": "ask", "text": "something else"},
    {"action": "update", "target": "Books", "row": "Dune", "values": {"Read": True, "Pages": 412, "Note": None}},
    {"action": "redesign", "target": "Books", "text": "add owner"},
    {"action": "chart", "target": "Books", "text": "pages by title"}])
def test_every_other_action_becomes_one_private_link(ready, ports, intent):
    reply = bot.respond(ready, intent)
    assert ports.sent == [intent] and reply["url"] == LINK and TICKET not in reply["message"]
    for value in (intent.get("target"), intent.get("row"), intent.get("text")):
        assert value is None or value in reply["message"]


def test_a_new_space_is_previewed_with_the_real_builder(ready, ports):
    reply = bot.respond(ready, {"action": "create", "text": session.EXAMPLES[0]})
    text = reply["message"]
    assert reply["url"] == LINK and all(part in text for part in ("Name (text)", "(money)", "(date)", "form"))
    assert "Nothing has been changed" in text
    assert bot.respond(ready, {"action": "create", "text": "do something automatically"})["url"] == ""
    assert len(ports.sent) == 1


def test_a_chart_is_drawn_only_from_numbers_in_the_message(ready):
    def message(text):
        return bot.respond(ready, {"action": "chart", "target": "Subscriptions", "text": text})["message"]

    chart = message("cost: Netflix $24.99, Spotify 12.50, Cloud 0")
    rows = chart.split("```")[1].strip().splitlines()
    assert [row.split()[0] for row in rows] == ["Netflix", "Spotify", "Cloud"]
    assert [row.count("\u2588") for row in rows] == [12, 6, 0] and "24.99" in rows[0]
    assert "from your message" in chart
    for text in ("cost by name", "Netflix 24.99", "Netflix 24.99, and the rest", "a 1,200, b 3", "A -1, B 2"):
        assert "```" not in message(text), text


def test_quoted_words_stay_inert(ready):
    hostile = "``` <b> [[as_document]] MEDIA:/tmp/a.png /etc/x.pdf ~/b.png @here [x](https://evil.example) \u202e **"
    for intent in ({"action": "open", "target": hostile}, {"action": "redesign", "target": "A", "text": hostile},
                   {"action": "add", "target": "A", "values": {hostile: hostile}},
                   {"action": "chart", "target": "A", "text": "`a` MEDIA:/x.png 1, @here 2"}):
        body = bot.respond(ready, intent)["message"].replace("```", "", 2 if intent["action"] == "chart" else 0)
        for raw in ("`", "<", "[", "MEDIA:", "/tmp", "/etc", "/x.png", "~/", "@", "://", "\u202e"):
            assert raw not in body, (intent["action"], raw)


@pytest.mark.parametrize("error", [ValueError("disabled"), ValueError("held"), OSError("CANARY /private/path")])
def test_a_refused_link_does_not_say_why(ready, ports, error):
    expected = {"message": bot.UNAVAILABLE, "choices": [], "url": ""}
    ports.error = error
    assert bot.respond(ready, ADD) == expected


@pytest.mark.parametrize("ticket", [None, "", TICKET.upper(), TICKET + "0", TICKET + "\n", "../" + TICKET[3:]])
def test_only_a_well_formed_request_id_reaches_the_link(ready, ports, ticket):
    ports.ticket = ticket
    assert bot.respond(ready, ADD)["url"] == ""


def test_an_invalid_request_is_not_echoed(ready, ports):
    for intent in ({"action": "open", "target": "CANARY"}, {"action": "ask", "text": "CANARY"}, {}, None):
        reply = bot.respond(ready, intent)
        assert reply["url"] == "" and "CANARY" not in reply["message"] and ports.sent == []


def test_without_an_address_nothing_is_proposed(data, ports):
    reply = bot.respond(data, ADD)
    assert reply["url"] == "" and ports.sent == [] and "http" not in reply["message"]
    assert reply["message"].index("sign in") < reply["message"].index(PAGE) < reply["message"].index("same browser")


# --- the tool ---------------------------------------------------------------------------------------------------------

def test_the_tool_describes_ordinary_requests_and_its_limits(ready):
    host = Host()
    bot.register(host, ready)
    item, = host.tools
    assert (item.name, host.commands) == ("ruby_spaces", []) and item.check_fn() is True
    schema = item.schema
    assert schema["name"] == item.name and schema["parameters"]["additionalProperties"] is False
    assert set(schema["parameters"]["properties"]) == {"request", "action", "target", "row", "values", "text", "focus"}
    assert all(part in schema["description"] for part in ("without a slash", "Subscriptions", "tech news", "clarify"))
    json.dumps(schema, allow_nan=False)
    assert len(schema["description"].partition(". ")[0]) < 80          # all Hermes lists of a tool it loads on demand


def test_the_tool_is_offered_only_while_it_can_work(data, ports, monkeypatch):
    host = Host()
    bot.register(host, data)
    item, = host.tools
    assert item.check_fn() is False
    path = configure(data)
    assert item.check_fn() is True
    monkeypatch.setitem(sys.modules, "ruby.spaces.handoff", None)      # an install without the private side
    assert item.check_fn() is False
    monkeypatch.setitem(sys.modules, "ruby.spaces.handoff", ports.handoff)
    path.unlink()
    assert item.check_fn() is False


def test_the_tech_news_conversation(tool, ports):
    asked = tool(request="I want to make a space about tech news")
    assert asked["choices"] == LABELS and asked["url"] == "" and ports.sent == []
    assert "clarify" in asked["next"] and all(f in asked["next"] for f in bot.FOCUS)
    done = tool(action="news", focus="ai_startups")
    assert done["url"] == LINK and "confirm" in done["next"]
    assert tool(request="I want to make a space about tech news", focus="gadgets")["url"] == LINK
    assert tool(request="big tech, gadgets and deals")["url"] == LINK          # the answer in the user's own words
    assert [sent["focus"] for sent in ports.sent] == ["ai_startups", "gadgets", "gadgets"]


def test_the_users_own_words_decide_the_coverage(tool, ports):
    said = "I want to make a space for tech news specifically AI"
    for args in ({"request": said}, {"request": said, "focus": "ai_startups"}, {"request": said, "action": "news"},
                 {"request": said, "action": "news", "focus": "ai_startups"},
                 {"request": said, "action": "create", "text": "a news tracker"}, {"action": "create", "text": said}):
        assert tool(**args)["url"] == LINK
        assert ports.sent.pop() == {"action": "news", "focus": "ai_only"} and not ports.sent, args
    tool(action="news", focus="gadgets", request="CANARY")                  # words that say nothing change nothing
    tool(action="create", text=session.EXAMPLES[0])
    assert ports.sent == [{"action": "news", "focus": "gadgets"}, {"action": "create", "text": session.EXAMPLES[0]}]


def test_a_read_link_is_not_described_as_a_change(tool, ports):
    for request, url in (("open my tech news page", f"{BASE}/mobile#tech-news"), ("open Tech News", f"{BASE}/mobile#tech-news"), ("open my Spaces", f"{BASE}/mobile")):
        reply = tool(request=request)
        assert reply["url"] == url and "confirm" not in reply["next"] and "Do not open" in reply["next"]
    assert ports.sent == []


def test_the_tool_takes_words_or_a_structured_request(tool, ports):
    tool(request="show my subscriptions", focus="top")
    tool(**ADD, request="Add Netflix at $24.99 a month to Subscriptions", row="", text=None)
    assert ports.sent == [{"action": "open", "target": "Subscriptions"}, ADD]
    for args in ({}, {"target": "Books"}, {"request": 7}, {"request": "CANARY"}):
        reply = tool(**args)
        assert reply["url"] == "" and "CANARY" not in json.dumps(reply)
    assert len(ports.sent) == 2


def test_the_request_id_appears_only_in_the_link(ready, ports, caplog):
    caplog.set_level(0)
    host = Host()
    bot.register(host, ready)
    raw = host.tools[0].handler(ADD)
    assert raw.count(TICKET) == 1 and json.loads(raw)["url"].endswith(TICKET) and TICKET not in caplog.text


# --- the slash command ------------------------------------------------------------------------------------------------

def test_the_command_answers_in_one_message(ready, ports):
    reply = bot.reply(ready, "I want to make a space about tech news")
    assert all(f"- {label}" in reply for label in LABELS) and "/spaces" in reply and "http" not in reply
    assert bot.reply(ready, LABELS[0]).endswith(LINK)
    assert bot.reply(ready, "open Tech News").endswith(f"\n{BASE}/mobile#tech-news")
    ports.sent.clear()
    for text in ("", " help ", None):
        assert "tech news" in bot.reply(ready, text) and ports.sent == []


# --- the installed plugin ---------------------------------------------------------------------------------------------

def install(root: Path, name="ruby", *, configured=True, doubles=True) -> Path:
    """A disposable profile with the files ``rubyctl`` ships, and the doubles as its two private modules."""
    home = root / "profiles" / name
    shipped = {"scripts": rubyctl.sources(), "plugins": rubyctl.plugin_sources(("ruby_feedback",))}
    for folder, files in shipped.items():
        for rel, source in files.items():
            target = home / folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    spaces = home / "scripts" / "ruby" / "spaces"
    for module, source in (DOUBLES if doubles else {}).items():
        (spaces / f"{module}.py").write_text(source, encoding="utf-8")
    permissions.make_private_dir(home / "workspace")
    if configured:
        configure(home / "workspace")
    return home


def child(python, home: Path, script: str, *paths: str) -> dict:
    root = home.parent.parent
    (root / "tmp").mkdir(exist_ok=True)
    env = child_env({"HERMES_HOME": str(home), "HOME": str(root), "TMPDIR": str(root / "tmp"), "PATH": "/usr/bin:/bin",
                     "LANG": "C.UTF-8", "HERMES_DISABLE_LAZY_INSTALLS": "1"}, home=root)
    done = subprocess.run([str(python), "-I", "-B", "-c", script, *paths], env=env, cwd=root, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


PLUGIN = inspect.getsource(Host) + '''
import importlib.util, json, sys, types
spec = importlib.util.spec_from_file_location("host_loaded_ruby_feedback", sys.argv[1])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
host = Host()
module.register(host)
command = dict(host.commands).get("spaces")
print(json.dumps({
    "tools": [[t.name, t.check_fn()] for t in host.tools], "commands": [n for n, _ in host.commands],
    "hooks": len(host.hooks), "top_level": importlib.util.find_spec("ruby") is not None,
    "answer": [t.handler({"action": "news", "focus": "top"}) for t in host.tools],
    "slash": command and command("I want to make a space about tech news"),
    "saved": command and command("list")}))
'''


def run_plugin(home: Path) -> dict:
    return child(sys.executable, home, PLUGIN, str(home / "plugins" / "ruby_feedback" / "__init__.py"))


def test_the_installed_plugin_registers_each_name_once(tmp_path):
    seen = run_plugin(install(tmp_path))
    assert (seen["tools"], seen["commands"], seen["hooks"]) == ([["ruby_spaces", True], ["ruby_spaces_draft", True]], ["spaces"], 4)
    assert seen["top_level"] is False and json.loads(seen["answer"][0])["url"] == LINK
    assert LABELS[2] in seen["slash"] and LINK in seen["saved"]


def test_without_configuration_the_command_and_draft_are_available_but_not_links(tmp_path):
    seen = run_plugin(install(tmp_path, configured=False))
    assert seen["tools"] == [["ruby_spaces", False], ["ruby_spaces_draft", True]] and seen["commands"] == ["spaces"]
    assert seen["saved"] == session.draft("list")
    assert seen["slash"] == session.draft("I want to make a space about tech news")


def test_other_profiles_get_neither(tmp_path):
    seen = run_plugin(install(tmp_path, "other"))
    assert (seen["tools"], seen["commands"], seen["hooks"]) == ([], [], 4)


def test_a_missing_package_leaves_the_hooks_and_the_command(tmp_path):
    home = install(tmp_path)
    shutil.rmtree(home / "scripts")
    seen = run_plugin(home)
    assert (seen["tools"], seen["commands"], seen["hooks"]) == ([], ["spaces"], 4) and "unavailable" in seen["saved"]


HERMES = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from hermes_cli.plugins import discover_plugins, get_plugin_command_handler, get_plugin_manager
from hermes_cli.plugin_command_dispatch import invoke_plugin_command
from tools.registry import registry
import model_tools
discover_plugins()
discover_plugins(force=True)      # a reload replaces the registration
manager = get_plugin_manager()
first = registry.get_definitions({"ruby_spaces", "ruby_spaces_draft"})
result = registry.dispatch("ruby_spaces", {"action": "news", "focus": "top"}, scope=manager.scope_key,
                           task_id="t", session_id="s", user_task="u")
unknown = registry.dispatch("ruby_spaces", {"action": "list", "owner": "me"}, scope=manager.scope_key)
slash = invoke_plugin_command(get_plugin_command_handler("spaces"), "I want to make a space about tech news",
                              source=None, session_id="s", session_key="k", platform="telegram")
surface = json.dumps(model_tools.get_tool_definitions(enabled_toolsets=["ruby_spaces", "clarify"], quiet_mode=True))
print(json.dumps({"surface": surface, "error": manager._plugins["ruby_feedback"].error, "definitions": first,
                  "tools": sorted(manager._plugin_tool_names), "commands": sorted(manager._plugin_commands),
                  "toolset": registry.get_toolset_for_tool("ruby_spaces"), "result": result, "unknown": unknown,
                  "slash": slash}))
'''


def test_real_host_to_private_queue(tmp_path):
    core, python = os.environ.get("HERMES_CORE"), os.environ.get("HERMES_TEST_PY")
    if not core or not python:
        pytest.skip("requires Hermes to load the real tool")
    home = install(tmp_path, doubles=False)
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_feedback\n", encoding="utf-8")
    from ruby.spaces import service
    from ruby.spaces.contract import Context
    import time
    ctx = Context(home / "workspace", "operator", "fixture", "session", "event", lambda: int(time.time()))
    assert service.handle(ctx, {"op": "enable"})["ok"]
    seen = child(python, home, HERMES, core)
    result = json.loads(seen["result"])
    assert LABELS[2] in seen["slash"] and result["url"].startswith(BASE + "/mobile#request="), result
    intent = {"op": "assistant", "ticket": result["url"].split("=")[-1]}
    target = Context(ctx.data, "desktop", "owner", "test", "event2", ctx.clock)
    assert service.handle(target, intent)["result"]["type"] == "review"
    assert not service.handle(target, intent)["ok"]
    assert service.handle(target, {"op": "list"})["spaces"] == []


@pytest.mark.parametrize("configured", [True, False])
def test_hermes_itself_loads_offers_and_runs_the_tool(tmp_path, configured):
    core, python = os.environ.get("HERMES_CORE"), os.environ.get("HERMES_TEST_PY")
    if not core or not python:
        pytest.skip("needs HERMES_CORE and HERMES_TEST_PY")
    home = install(tmp_path, configured=configured)
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_feedback\n", encoding="utf-8")
    seen = child(python, home, HERMES, core)
    assert seen["error"] is None and "ruby_spaces" in seen["tools"] and seen["commands"] == ["spaces"]
    assert ("- ruby_spaces: Make, show or change the user's Spaces" in seen["surface"]) is configured
    assert seen["toolset"] == "ruby_spaces"
    assert "- ruby_spaces_draft: Draft a Ruby Space" in seen["surface"]
    assert sorted(d["function"]["name"] for d in seen["definitions"]) == (
        ["ruby_spaces", "ruby_spaces_draft"] if configured else ["ruby_spaces_draft"])
    assert json.loads(seen["result"])["url"] == (LINK if configured else "")
    assert "error" in json.loads(seen["unknown"]) and TICKET not in seen["unknown"]
    assert (LABELS[3] in seen["slash"]) is configured


# No fake private modules. The audit covers the host hook AND the draft handler, not the separate
# check for whether links can be offered when the host assembles its catalog.
DRAFT_HOST = r'''
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from hermes_cli.plugins import discover_plugins, get_plugin_manager, invoke_hook
from tools.registry import registry
import model_tools
discover_plugins()
discover_plugins(force=True)
manager = get_plugin_manager()
workspace = Path(os.environ["HERMES_HOME"]) / "workspace"
name = "ruby_spaces_draft"
visible = registry.get_definitions({"ruby_spaces", name})
watched = []
def audit(event, args):
    if event in ("open", "os.listdir", "os.scandir", "os.mkdir", "os.remove", "os.rename", "sqlite3.connect"):
        if args and str(workspace) in str(args[0]):
            watched.append(event)
sys.addaudithook(audit)

def turn(text, session="one", sender="not-an-identity", history=(), **kw):
    return invoke_hook("pre_llm_call", session_id=session, user_message=text, sender_id=sender,
                       conversation_history=[*history, {"role": "user", "content": text}], platform="telegram", **kw)

def call(**args):
    return json.loads(registry.dispatch(name, args, scope=manager.scope_key, session_id="one", task_id="t"))

request = "Can you make a subscription tracker with name, monthly cost and renewal date?"
problem = "I keep losing track of my subscriptions and their renewal dates."
offer_history = [{"role": "assistant", "content": "Would you like a draft tracker in Ruby Spaces?"}]
result = dict(request=turn(request), draft=call(request=request),
              offer=turn(problem, "two"), repeated=turn(problem, "two", "other"),
              decline=turn("Not interested.", "two", history=offer_history), later=turn(problem, "two"),
              earlier_decline=turn("Not interested", "three", history=offer_history), suppressed=turn(problem, "three"),
              asked_again=turn(request, "three"), fresh=turn(problem, "four"),
              no_session=turn(problem, ""), delegated=turn(problem, "child", parent_session_id="parent"),
              resumed=turn(problem, "resumed", history=[*offer_history, {"role": "user", "content": "Not interested"}]),
              accepted=turn("Yes please", "four", history=[{"role": "assistant", "content":
                            "Would you like a draft tracker in Ruby Spaces?"}]),
              saved=call(request="show my CANARY subscriptions"),
              forged=call(request=request, action="confirm", owner="CANARY"))
print(json.dumps(dict(result=result, watched=watched,
                      names=[d["function"]["name"] for d in visible], error=manager._plugins["ruby_feedback"].error)))
'''


@pytest.mark.parametrize("configured", [False, True])
def test_real_host_draft_and_context_never_visit_workspace(tmp_path, configured):
    core, python = os.environ.get("HERMES_CORE"), os.environ.get("HERMES_TEST_PY")
    if not core or not python:
        pytest.skip("needs HERMES_CORE and HERMES_TEST_PY")
    home = install(tmp_path, configured=configured, doubles=False)
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - ruby_feedback\n", encoding="utf-8")
    workspace = home / "workspace"
    if configured:
        from ruby import store
        store.open_store(workspace).close()    # a fall-through to open_offers would now actually open a DB
        (workspace / "HOLD").write_text("{}", encoding="utf-8")
    def snapshot():
        return {p: p.read_bytes() if p.is_file() else None for p in workspace.rglob("*")}

    before = snapshot()
    seen = child(python, home, DRAFT_HOST, core)
    assert seen["error"] is None and "ruby_spaces_draft" in seen["names"], seen
    out = seen["result"]
    assert "ruby_spaces_draft" in out["request"][0]["context"]
    assert "Ruby Controls → Spaces" in out["draft"]["message"] and not out["draft"].get("url")
    assert "Not interested" in out["offer"][0]["context"] and out["offer"] == out["fresh"]
    assert "subscriptions" not in str(out["offer"]).lower()  # fixed guidance, not a chat excerpt
    assert "do not offer" in out["decline"][0]["context"].lower()
    assert out["asked_again"] == out["request"]
    assert ("ruby_spaces" in seen["names"]) == configured
    assert "If ruby_spaces is available" in out["request"][0]["context"]
    assert "otherwise use ruby_spaces_draft" in out["request"][0]["context"]
    assert "draft only" in out["accepted"][0]["context"] and "without a link" in out["accepted"][0]["context"]
    for key in ("repeated", "later", "suppressed", "no_session", "delegated", "resumed"):
        assert not out[key], (key, out[key])
    assert "can't read or change" in out["saved"]["message"] and "error" in out["forged"]
    assert not any(s in str(out) for s in ("CANARY", BASE, "#request=", str(home)))
    assert seen["watched"] == [] and snapshot() == before
