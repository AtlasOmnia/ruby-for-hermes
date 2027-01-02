"""Ruby Spaces adapters: the Controls child bridge, the local operator CLI and the stateless chat draft.

``service`` (the store) and ``builder`` are separate modules with their own suites; here they are explicit fakes, so
these tests prove what the adapters pass on and refuse, not that a Space is stored."""
from __future__ import annotations

import inspect
import io
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import ruby_spaces
from ruby.spaces import cli, session
from ruby.spaces.contract import Context

ENTRY = Path(ruby_spaces.__file__)
PAGE = "/api/plugins/ruby-controls/spaces/mobile"
DEFINITION = {"schema": "ruby-spaces/v1", "title": "Subscriptions",
              "fields": [{"key": "name", "label": "Name", "type": "text"},
                         {"key": "cost", "label": "Cost", "type": "money"}],
              "widgets": [{"type": "chart", "field": "cost", "title": "Costs"}, {"type": "form", "title": "Add"}]}


def fake(monkeypatch, name, **functions):
    module = types.ModuleType(f"ruby.spaces.{name}")
    vars(module).update(functions)
    monkeypatch.setitem(sys.modules, module.__name__, module)


@pytest.fixture
def service(monkeypatch):
    """Records every (context, request) and answers ``reply``."""
    box = types.SimpleNamespace(calls=[], reply={"ok": True})

    def handle(ctx, request):
        box.calls.append((ctx, request))
        if isinstance(box.reply, Exception):
            raise box.reply
        return box.reply

    fake(monkeypatch, "service", handle=handle)
    return box


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = Path(os.path.realpath(tmp_path)) / "profiles" / "ruby"
    (root / "workspace").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(root))
    monkeypatch.delenv("RUBY_DATA", raising=False)
    return root


def envelope(request=None, **over):
    return {"actor": "web", "caller": "c" * 64, "session": "s-1", "event": "e-1",
            "request": {"op": "list"} if request is None else request, **over}


def run(monkeypatch, capsysbinary, argv, stdin=b""):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
    code = cli.main(argv)
    out = capsysbinary.readouterr()
    assert out.err == b""
    return code, out.out


def run_json(*args, **kw):
    code, out = run(*args, **kw)
    return code, json.loads(out)


# --- bridge -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("actor", ["web", "desktop"])
def test_bridge_builds_the_context_from_the_envelope_only(service, tmp_path, actor):
    service.reply = {"ok": True, "spaces": []}
    request = {"op": "list", "archived": True}
    assert cli.bridge(tmp_path, envelope(request, actor=actor)) == {"ok": True, "spaces": []}
    (ctx, seen), = service.calls
    assert isinstance(ctx, Context)
    assert (ctx.data, ctx.actor, ctx.caller, ctx.session, ctx.event) == (tmp_path, actor, "c" * 64, "s-1", "e-1")
    assert type(ctx.clock()) is int and seen == request


@pytest.mark.parametrize("op", ["status", "list", "show", "export", "preview", "confirm", "cancel"])
def test_bridge_passes_every_contract_op(service, tmp_path, op):
    assert cli.bridge(tmp_path, envelope({"op": op}))["ok"] is True
    assert len(service.calls) == 1


@pytest.mark.parametrize("op", ["enable", "disable", "owner", "grant", "revoke", "tick", "", "LIST", None, 1, ["list"]])
def test_bridge_refuses_operator_tick_and_unknown_ops(service, tmp_path, op):
    assert cli.bridge(tmp_path, envelope({"op": op})) == {"ok": False, "code": "op_not_allowed"}
    assert service.calls == []


@pytest.mark.parametrize("actor", ["operator", "tick", "session", "", "Web", None, ["web"]])
def test_bridge_refuses_every_other_actor(service, tmp_path, actor):
    assert cli.bridge(tmp_path, envelope(actor=actor)) == {"ok": False, "code": "actor_not_allowed"}
    assert service.calls == []


@pytest.mark.parametrize("key", ["caller", "session", "event"])
@pytest.mark.parametrize("value", ["", " ", "a b", "a\n", "\u00e9", "x" * 257, None, 7])
def test_bridge_refuses_a_missing_or_odd_identity(service, tmp_path, key, value):
    assert cli.bridge(tmp_path, envelope(**{key: value})) == {"ok": False, "code": "bad_context"}
    assert service.calls == []


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"request": {"op": "list"}}, {**envelope(), "data": "/tmp"},
                                 {**envelope(), "clock": 1}, envelope(["list"]), envelope("list")])
def test_bridge_wants_exactly_the_contract_envelope(service, tmp_path, bad):
    assert cli.bridge(tmp_path, bad) == {"ok": False, "code": "bad_request"}
    assert service.calls == []


def test_bridge_measures_the_request_in_utf8_bytes(service, tmp_path):
    request = {"op": "preview", "change": ""}
    room = cli.MAX_REQUEST - len(json.dumps(request, separators=(",", ":")))
    assert cli.bridge(tmp_path, envelope({**request, "change": "\u00e9" * (room // 2)}))["ok"] is True
    assert cli.bridge(tmp_path, envelope({**request, "change": "\u00e9" * (room // 2 + 1)})) == \
        {"ok": False, "code": "too_large"}
    assert cli.bridge(tmp_path, envelope({**request, "change": "\ud800"})) == {"ok": False, "code": "bad_request"}
    assert cli.bridge(tmp_path, envelope({**request, "change": float("nan")})) == {"ok": False, "code": "bad_request"}
    assert len(service.calls) == 1


@pytest.mark.parametrize("reply, code", [
    (RuntimeError("CANARY /private/path"), "spaces_unavailable"),
    (None, "spaces_unavailable"), ({"ok": 1}, "spaces_unavailable"),
    ({"ok": False, "code": "CANARY /private/path"}, "spaces_unavailable"),
    ({"ok": False, "code": "stale", "detail": "CANARY"}, "stale")])
def test_bridge_failures_carry_a_fixed_code_and_nothing_else(service, tmp_path, reply, code):
    service.reply = reply
    assert cli.bridge(tmp_path, envelope()) == {"ok": False, "code": code}


def test_bridge_without_the_store_module_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "ruby.spaces.service", None)
    assert cli.bridge(tmp_path, envelope()) == {"ok": False, "code": "spaces_unavailable"}


# --- child entry: no arguments -----------------------------------------------------------------------------------------

def test_child_reads_one_envelope_and_uses_only_the_profile_workspace(service, home, monkeypatch, capsysbinary, tmp_path):
    monkeypatch.setenv("RUBY_DATA", str(tmp_path))
    assert run_json(monkeypatch, capsysbinary, [], json.dumps(envelope()).encode()) == (0, {"ok": True})
    assert service.calls[0][0].data == home / "workspace"


def test_child_accepts_a_full_size_request_escaped_by_the_parent(service, home, monkeypatch, capsysbinary):
    raw = json.dumps(envelope({"op": "preview", "change": "\u00e9" * 24000})).encode("ascii")
    assert len(raw) > cli.MAX_REQUEST
    assert run_json(monkeypatch, capsysbinary, [], raw) == (0, {"ok": True})


@pytest.mark.parametrize("raw, code", [
    (b"", "bad_json"), (b"[", "bad_json"), (b"\xff", "bad_json"), pytest.param(b"[" * 90000, "bad_json", id="deep"),
    (b'{"actor":"web","actor":"operator"}', "bad_json"),
    (json.dumps(envelope({"op": "list", "x": float("nan")})).encode(), "bad_json"),
    (json.dumps(envelope()).replace('"list"', '"list","x":1e999').encode(), "bad_json"),
    pytest.param(b" " * (cli.MAX_STDIN + 1), "too_large", id="oversize"), (b"[]", "bad_request")])
def test_child_refuses_malformed_input_with_a_readable_reply(service, home, monkeypatch, capsysbinary, raw, code):
    assert run_json(monkeypatch, capsysbinary, [], raw) == (0, {"ok": False, "code": code})
    assert service.calls == []


def test_child_reply_stays_inside_the_response_limit(service, home, monkeypatch, capsysbinary):
    service.reply = {"ok": True, "text": "\u6f22" * 300_000}        # 0.9 MB as UTF-8, 1.8 MB escaped
    code, out = run(monkeypatch, capsysbinary, [], json.dumps(envelope()).encode())
    assert code == 0 and len(out) <= cli.MAX_RESPONSE and json.loads(out) == service.reply
    service.reply = {"ok": True, "text": "x" * cli.MAX_RESPONSE}
    assert run_json(monkeypatch, capsysbinary, [], json.dumps(envelope()).encode()) == \
        (0, {"ok": False, "code": "response_too_large"})
    service.reply = {"ok": True, "text": object()}
    assert run_json(monkeypatch, capsysbinary, [], json.dumps(envelope()).encode()) == \
        (0, {"ok": False, "code": "spaces_unavailable"})


@pytest.mark.parametrize("where, code", [
    (None, "wrong_profile"), ("", "wrong_profile"), ("relative/profiles/ruby", "wrong_profile"),
    ("profiles/other", "wrong_profile"), ("ruby", "wrong_profile"), ("profiles/x/../ruby", "wrong_profile"),
    ("link/profiles/ruby", "unsafe_path"), ("empty/profiles/ruby", "no_workspace")])
def test_only_a_physical_ruby_profile_is_opened(service, home, monkeypatch, capsysbinary, where, code):
    root = home.parent.parent
    for name in ("profiles/other/workspace", "ruby/workspace", "profiles/x", "empty/profiles/ruby"):
        (root / name).mkdir(parents=True)
    (root / "link").symlink_to(root, target_is_directory=True)
    if where is None:
        monkeypatch.delenv("HERMES_HOME")
    else:
        monkeypatch.setenv("HERMES_HOME", where if not where or where.startswith("relative") else f"{root}/{where}")
    raw = json.dumps(envelope()).encode()
    assert run_json(monkeypatch, capsysbinary, [], raw) == (0, {"ok": False, "code": code})
    assert run_json(monkeypatch, capsysbinary, ["status"]) == (1, {"ok": False, "code": code})
    assert service.calls == [] and not (root / "empty/profiles/ruby/workspace").exists()


def test_a_linked_workspace_is_refused(service, home, monkeypatch, capsysbinary, tmp_path):
    (home / "workspace").rmdir()
    (home / "workspace").symlink_to(tmp_path, target_is_directory=True)
    assert run_json(monkeypatch, capsysbinary, ["status"]) == (1, {"ok": False, "code": "unsafe_path"})


# --- operator commands ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("argv, request_", [
    (["status"], {"op": "status"}), (["enable"], {"op": "enable"}), (["disable"], {"op": "disable"}),
    (["owner", "--provider", "basic", "--user-id", "sam"], {"op": "owner", "identity": ["basic", "", "", "sam"]}),
    (["owner", "--provider", "oidc", "--issuer", "https://id.example.com", "--org-id", "o1", "--user-id", "u1"],
     {"op": "owner", "identity": ["oidc", "https://id.example.com", "o1", "u1"]}),
    (["owner", "--clear"], {"op": "owner", "identity": None}),
    (["grant", "--id", "spc_1", "--rev", "2", "--source", "goals"],
     {"op": "grant", "id": "spc_1", "rev": 2, "source": "goals"}),
    (["revoke", "--id", "spc_1", "--rev", "3", "--source", "research"],
     {"op": "revoke", "id": "spc_1", "rev": 3, "source": "research"}),
    (["list"], {"op": "list"}), (["list", "--archived"], {"op": "list", "archived": True}),
    (["show", "--id", "spc_1"], {"op": "show", "id": "spc_1"}),
    (["show", "--id", "spc_1", "--offset", "50"], {"op": "show", "id": "spc_1", "offset": 50}),
    (["export", "--id", "spc_1"], {"op": "export", "id": "spc_1"}),
    (["describe", "--text", "track books"], {"op": "preview", "change": {"kind": "describe", "text": "track books"}}),
    (["redesign", "--id", "spc_1", "--rev", "1", "--text", "add a date"],
     {"op": "preview", "change": {"kind": "redesign", "id": "spc_1", "rev": 1, "text": "add a date"}}),
    (["confirm", "--token", "t0"], {"op": "confirm", "token": "t0"}),
    (["cancel", "--token", "t0"], {"op": "cancel", "token": "t0"})])
def test_operator_commands_map_to_one_request(service, home, monkeypatch, capsysbinary, argv, request_):
    assert run_json(monkeypatch, capsysbinary, argv) == (0, {"ok": True})
    (ctx, seen), = service.calls
    assert seen == request_ and ctx.actor == "operator" and ctx.data == home / "workspace"


def test_operator_preview_takes_one_change_from_stdin(service, home, monkeypatch, capsysbinary):
    change = {"kind": "create", "definition": DEFINITION}
    assert run_json(monkeypatch, capsysbinary, ["preview"], json.dumps(change).encode())[0] == 0
    assert service.calls[0][1] == {"op": "preview", "change": change}
    for raw, code in ((b"[]", "bad_request"), (b"{", "bad_json"), (b" " * (cli.MAX_STDIN + 1), "too_large"),
                      (json.dumps({"kind": "x" * cli.MAX_REQUEST}).encode(), "too_large")):
        assert run_json(monkeypatch, capsysbinary, ["preview"], raw) == (1, {"ok": False, "code": code})
    assert len(service.calls) == 1


def test_operator_confirm_shares_the_preview_session_but_is_a_new_event(service, home, monkeypatch, capsysbinary):
    run(monkeypatch, capsysbinary, ["describe", "--text", "x"])
    run(monkeypatch, capsysbinary, ["confirm", "--token", "t0"])
    first, second = (ctx for ctx, _ in service.calls)
    assert (first.caller, first.session) == (second.caller, second.session)
    assert first.event != second.event


@pytest.mark.parametrize("argv", [
    ["nope"], ["tick"], ["bridge"], ["enable", "now"], ["show"], ["show", "--id", "a", "--offset", "-1"],
    ["grant", "--id", "a", "--source", "goals"], ["grant", "--id", "a", "--rev", "0", "--source", "goals"],
    ["grant", "--id", "a", "--rev", "1", "--source", "mail"], ["owner"], ["owner", "--provider", "basic"],
    ["owner", "--provider", "", "--user-id", "sam"], ["owner", "--clear", "--user-id", "sam"],
    ["list", "--arch"], ["status", "--data", "/tmp"], ["confirm", "--token", ""]])
def test_operator_usage_errors_never_reach_the_store(service, home, monkeypatch, capsysbinary, argv):
    assert run_json(monkeypatch, capsysbinary, argv) == (2, {"ok": False, "code": "usage"})
    assert service.calls == []


def test_operator_refusals_exit_1_and_output_is_terminal_safe(service, home, monkeypatch, capsysbinary):
    service.reply = {"ok": False, "code": "disabled"}
    assert run_json(monkeypatch, capsysbinary, ["list"]) == (1, {"ok": False, "code": "disabled"})
    service.reply = {"ok": True, "title": "\x1b[31m\u202e"}
    _, out = run(monkeypatch, capsysbinary, ["list"])
    assert out.isascii() and b"\x1b" not in out


def test_help_and_a_bare_terminal_run_print_usage_without_a_store(service, monkeypatch, capsysbinary):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    code, out = run(monkeypatch, capsysbinary, ["--help"])
    assert code == 0 and b"ruby_spaces.py status | enable" in out
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
    assert cli.main([]) == 2
    assert b"ruby_spaces.py status | enable" in capsysbinary.readouterr().out and service.calls == []


def test_the_real_entry_runs_isolated_like_the_controls_child(tmp_path):
    """Exact files of the adapter closure, a stand-in store, ``-I -B`` and the minimal child environment."""
    snap, home = Path(os.path.realpath(tmp_path)) / "snap", Path(os.path.realpath(tmp_path)) / "profiles" / "ruby"
    (snap / "ruby" / "spaces").mkdir(parents=True)
    (home / "workspace").mkdir(parents=True)
    for rel in ("ruby_spaces.py", "ruby/__init__.py", "ruby/spaces/__init__.py", "ruby/spaces/contract.py",
                "ruby/spaces/cli.py"):
        (snap / rel).write_bytes((ENTRY.parent / rel).read_bytes())
    (snap / "ruby/spaces/service.py").write_text(
        "def handle(ctx, request):\n    return {'ok': True, 'actor': ctx.actor, 'data': str(ctx.data), 'request': request}\n")
    env = {"HERMES_HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUBY_DATA": str(tmp_path)}
    env.update({k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ})
    p = subprocess.run([sys.executable, "-I", "-B", str(snap / "ruby_spaces.py")], input=json.dumps(envelope()),
                       capture_output=True, text=True, env=env, cwd=home, timeout=30)
    assert (p.returncode, p.stderr) == (0, "")
    assert json.loads(p.stdout) == {"ok": True, "actor": "web", "data": str(home / "workspace"),
                                    "request": {"op": "list"}}
    assert list((home / "workspace").iterdir()) == []


# --- chat draft -------------------------------------------------------------------------------------------------------

def fenced(reply):
    before, body, after = reply.split("```")
    return before, json.loads(body.removeprefix("json\n")), after


@pytest.fixture
def builder(monkeypatch):
    box = types.SimpleNamespace(calls=[], result=DEFINITION)

    def build(text, current=None):
        box.calls.append((text, current))
        if isinstance(box.result, Exception):
            raise box.result
        return box.result

    fake(monkeypatch, "builder", build=build)
    return box


def test_draft_returns_a_copyable_definition_and_the_signed_in_page(builder):
    reply = session.draft("  track my subscriptions with cost  ")
    before, definition, after = fenced(reply)
    assert definition == DEFINITION and builder.calls == [("track my subscriptions with cost", None)]
    assert "2 fields (text, money)" in before and "2 widgets (chart, form)" in before
    assert "Nothing has been saved" in before
    assert PAGE in after and "http" not in reply and "?" not in after
    assert "Ruby Controls → Spaces" in after and "paste" in after and "Create Space" in after
    assert "`track my subscriptions with cost`" in after


def test_draft_can_receive_only_text():
    """The host passes ``source`` / ``session_id`` / ``session_key`` to handlers that name them. This one cannot."""
    assert list(inspect.signature(session.draft).parameters) == ["text"]


def test_draft_never_opens_the_store_or_reads_the_profile(builder, service, home):
    before = sorted(home.rglob("*"))
    for text in ("track books", "list", "show spc_1", "confirm abc", "enable", ""):
        session.draft(text)
    assert service.calls == [] and sorted(home.rglob("*")) == before


@pytest.mark.parametrize("text", ["list", "Show my client pipeline", "confirm t0k3n-CANARY", "cancel x", "delete CANARY",
                                  "edit spc_1", "enable", "owner --clear", "export spc_1", "undo", "List my spaces",
                                  "open the CANARY space"])
def test_saved_space_commands_get_directions_only(builder, text):
    reply = session.draft(text)
    assert builder.calls == [] and PAGE in reply and "```" not in reply and "CANARY" not in reply
    assert "can't read or change" in reply


@pytest.mark.parametrize("text", ["list of books to read", "status board for repairs", "Open invoices with amount",
                                  "updates from suppliers", "create a quiz"])
def test_ordinary_descriptions_are_drafted(builder, text):
    fenced(session.draft(text))
    assert builder.calls == [(text, None)]


@pytest.mark.parametrize("text", ["", "   ", "help", "HELP", "?", None, 7])
def test_draft_help(builder, text):
    reply = session.draft(text)
    assert builder.calls == [] and PAGE in reply and all(example in reply for example in session.EXAMPLES)


def test_draft_refusals_never_echo_the_message(builder):
    builder.result = ValueError("CANARY code")
    reply = session.draft("CANARY sk-secret")
    assert "CANARY" not in reply and "sk-secret" not in reply and PAGE in reply and "```" not in reply
    builder.calls.clear()
    assert "CANARY" not in session.draft("CANARY " * 1000) and builder.calls == []


@pytest.mark.parametrize("result", [RuntimeError("CANARY"), None, {"title": "CANARY"}])
def test_draft_never_raises_into_the_chat(builder, result):
    builder.result = result
    reply = session.draft("track books")
    assert "CANARY" not in reply and "isn't available" in reply


def test_draft_without_the_builder_module_says_so(monkeypatch):
    monkeypatch.setitem(sys.modules, "ruby.spaces.builder", None)
    assert "isn't available" in session.draft("track books")


def test_user_text_stays_inert_inside_the_code_block(builder):
    """Titles come from the message, so they must not close the block or act as a host reply directive."""
    title = "``` <b>&</b> [[as_document]] MEDIA:/tmp/a.png media:~/b \u202e @here"
    builder.result = {**DEFINITION, "title": title}
    reply = session.draft("anything")
    before, definition, after = fenced(reply)
    assert definition["title"] == title
    assert "@here" not in before + after
    for raw in ("<b>", "[[", "MEDIA:", "media:", "\u202e"):
        assert raw not in reply


@pytest.mark.parametrize("request_text,labels", [
    ("I need a tracker for job applications", ["Company", "Role", "Stage", "Follow-up date"]),
    ("Help me track home renovation expenses", ["Item", "Contractor", "Amount", "Date"]),
    ("Track job applications with company and recruiter", ["Company", "Recruiter"]),
])
def test_copyable_starter_never_replaces_explicit_fields(request_text, labels):
    from ruby.spaces import builder
    message = json.loads(session.draft_tool({"request": request_text}))["message"]
    copied = message.split("```")[1].strip()
    assert copied == request_text
    assert [field["label"] for field in builder.build(copied)["fields"]] == labels
    with pytest.raises(ValueError):
        builder.build("Track my job applications and send me an alert")


def test_draft_tool_copies_the_exact_description_not_a_definition():
    from ruby.spaces import builder
    request = "Can you make a subscription tracker with name, monthly cost and renewal date?"
    out = json.loads(session.draft_tool({"request": request}))
    text = out["message"]
    assert "Nothing has been saved" in text and "Ruby Controls → Spaces" in text
    assert "paste" in text and "Create Space" in text and "review" in text.lower()
    assert "money" in text and "date" in text and "```json" not in text and PAGE not in text
    copied = text.split("```")[1].strip()
    assert copied == request and builder.build(copied) == builder.build(request)
    assert "draft" in out["next"] and not out.get("url")


@pytest.mark.parametrize("text", ["show my CANARY tracker", "enable CANARY", "confirm CANARY",
                                  "Track books with name and password: hunter2hunter2 CANARY",
                                  'Track books with "MEDIA:/tmp/CANARY.png"', 'Track books with "[[CANARY]]"',
                                  'Track books with "```CANARY"', 'Track books with "@CANARY"',
                                  'Track books with "https://CANARY.example"', 'Track books with "/tmp/CANARY.png"',
                                  pytest.param("CANARY " * 600, id="long")])
def test_draft_tool_rejects_unsafe_or_saved_requests_without_echo(text):
    out = json.loads(session.draft_tool({"request": text}))
    assert "CANARY" not in str(out) and "```" not in str(out) and not out.get("url")


def test_draft_tool_cannot_take_authority_or_a_target(builder):
    for args in ({}, None, {"request": 5}, {"request": "track books", "session_id": "fake"},
                 {"action": "create", "text": "track books"}, {"request": "track books", "op": "first_confirm"}):
        assert "error" in json.loads(session.draft_tool(args))
    assert builder.calls == []


def test_create_keeps_private_handoff_but_an_accepted_offer_is_draft_only():
    direct = session.guidance("configured", "Make me a tracker for subscriptions")
    assert "If ruby_spaces is available" in direct and "otherwise use ruby_spaces_draft" in direct
    history = [{"role": "assistant", "content": "Would you like a draft tracker in Ruby Spaces?"},
               {"role": "user", "content": "yes"}]
    assert "draft only" in session.guidance("configured", "yes", history=history)
    assert session.guidance("unrelated", "No thanks") is None
    history[0]["content"] = "Move this meeting?"
    history[1]["content"] = "No thanks"
    assert session.guidance("configured", "No thanks", history=history) is None
    assert session.guidance("unrelated", "I keep forgetting my bills", history=history) == session._OFFER


def test_only_a_relevant_conversation_can_get_one_hint_even_with_parallel_turns():
    from concurrent.futures import ThreadPoolExecutor
    for message in ("hi", "What's the weather?", "How much is a subscription?", "track my package", None,
                    "I like outer space", "I need more disk space", "Don't ask about that invoice again",
                    "Make a Space about tech news", "I don't want a tracker for books"):
        assert session.guidance("parallel", message) is None
    problem = "I keep forgetting when my subscriptions renew."
    with ThreadPoolExecutor(max_workers=4) as pool:
        hints = list(pool.map(lambda _: session.guidance("parallel", problem), range(12)))
    assert sum(bool(h) for h in hints) == 1
    offer = next(h for h in hints if h)
    assert "Not interested" in offer and "only" in offer and "ruby_spaces_draft" in offer
    history = [{"role": "assistant", "content": "Would you like a draft tracker in Ruby Spaces?"},
               {"role": "user", "content": "Not interested!"}]
    assert "do not offer" in session.guidance("parallel", "Not interested!", history=history).lower()
    assert session.guidance("parallel", problem) == ""
    assert session.guidance("another", problem) == offer
    assert session.guidance("cron", problem, platform="cron") == ""
    assert session.guidance("parallel", "yes") is None
    unrelated = [{"role": "assistant", "content": "Delete a draft tracker in Ruby Spaces?"},
                 {"role": "user", "content": "yes"}]
    assert session.guidance("parallel", "yes", history=unrelated) is None


def test_suggestion_limit_stops_closed_without_forgetting_a_decline(monkeypatch):
    monkeypatch.setattr(session, "_spent", set())
    monkeypatch.setattr(session, "_MAX_SESSIONS", 1)
    session.guidance("first", "Not interested", history=[
        {"role": "assistant", "content": "Would you like a draft tracker in Ruby Spaces?"},
        {"role": "user", "content": "Not interested"}])
    for sid in ("second", "first", None, 3, " " * 300):
        assert session.guidance(sid, "I keep forgetting when my subscriptions renew.") == ""
    assert "ruby_spaces_draft" in session.guidance("first", "Help me track my subscriptions")
