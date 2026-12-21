import json
import pytest
from ruby.collectors import config


@pytest.fixture
def profile(tmp_path, monkeypatch):
    home = tmp_path / "profiles" / "ruby"
    data = home / "workspace"
    data.mkdir(parents=True, mode=0o700)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("RUBY_DATA", raising=False)
    return data


def run(*args):
    from ruby.integrations import main
    return main(list(args))


def preview(capsys, *args):
    assert run(*args) == 0
    text = capsys.readouterr().out
    assert "--confirm " in text
    return text.split("--confirm ")[-1].strip()


MAIL = ("gmail", "demo-mail", "work")
TASK = ("todoist", "demo-tasks", "personal")


def test_setup_two_sources_and_disconnect(profile, capsys):
    for args in (MAIL, TASK):
        before = {p.name: p.read_bytes() for p in profile.iterdir()}
        code = preview(capsys, *args)
        assert before == {p.name: p.read_bytes() for p in profile.iterdir()}
        assert run(*args, "--confirm", code) == 0
        assert run(*args, "--confirm", code) != 0
    cfg = config.load(profile)
    for args, key in ((TASK, "todoist"), (MAIL, "mail")):
        assert config.enabled(cfg, key) and cfg[key]["provider"] == "hermes"
        assert (cfg[key]["account"], cfg[key]["connector_lane"]) == args[1:]
    capsys.readouterr()
    assert run() == 0
    text = capsys.readouterr().out
    assert "Gmail: enabled" in text and "Todoist: enabled" in text and "demo-" not in text
    code = preview(capsys, "disable", "gmail")
    assert run("disable", "gmail", "--confirm", code) == 0
    cfg = config.load(profile)
    assert not config.enabled(cfg, "mail") and config.enabled(cfg, "todoist")
    assert cfg["mail"]["account"] == MAIL[1]


@pytest.mark.parametrize("change", [("gmail", "another", "work"), ("gmail", "demo-mail", "personal"), TASK])
def test_no_retarget(profile, capsys, change):
    code = preview(capsys, *MAIL)
    assert run(*change, "--confirm", code) != 0
    assert not list(profile.iterdir())


@pytest.mark.parametrize("doc", [{"reminders":{}}, {"todoist":{}}, {"firewall":{"environment":"demo"}}, {"todoist":{"enabled":False}}, {"timeouts_s":None}])
def test_refuse_conflict_or_damage(profile, doc):
    path = config.path(profile)
    path.write_text(json.dumps(doc))
    assert run(*TASK) != 0
    assert path.read_text() == json.dumps(doc)


def test_change_between_steps(profile, capsys):
    code = preview(capsys, *TASK)
    config.path(profile).write_text('{"calendar":{}}')
    assert run(*TASK, "--confirm", code) != 0
    assert config.path(profile).read_text() == '{"calendar":{}}'
    code = preview(capsys, *TASK)
    (profile / "todoist-disconnected").touch(mode=0o600)
    assert run(*TASK, "--confirm", code) != 0
    assert not config.enabled(config.load(profile), "todoist")


def test_refuse_bad_profile_and_alias(profile, monkeypatch):
    for alias in ("ruby", "default", "a/b", "My Account"):
        assert run("gmail", alias, "work") != 0
    monkeypatch.setenv("RUBY_DATA", str(profile.parent))
    assert run(*MAIL) != 0
    assert not list(profile.iterdir())

def test_snapshot_reads_only_confirmed_aliases(profile, capsys, monkeypatch):
    from collector_helpers import NOW
    from ruby import snapshot
    from ruby.collectors import hosted_read
    calls = []

    def dispatch(tool, args):
        calls.append((tool, args["connector_alias"]))
        result = {"FETCH_EMAILS": {"messages": []}, "FIND_TASKS": {"tasks": []}}[tool.split("__")[-1]]
        return json.dumps({"response": result, "account": args["connector_alias"]}), frozenset()

    monkeypatch.setattr(hosted_read, "_host_dispatch", dispatch)
    for args in (MAIL, TASK, ("disable", "gmail"), MAIL):
        assert run(*args, "--confirm", preview(capsys, *args)) == 0
        assert not calls
        cfg = config.load(profile)
        assert cfg is not None
        result = snapshot.build(cfg, NOW)
        assert result["coverage"] and all(row["ok"] for row in result["coverage"])
        expected = set()
        if config.enabled(cfg, "mail"):
            expected.add(("connectors__gmail__FETCH_EMAILS", MAIL[1]))
        if config.enabled(cfg, "todoist"):
            expected.add(("connectors__todoist_mcp__FIND_TASKS", TASK[1]))
        assert set(calls) == expected
        calls.clear()

@pytest.mark.parametrize("args,key,options", [
    (MAIL, "mail", {"since_h": 6, "limit": 25}),
    (TASK, "todoist", {"horizon_h": 12}),
])
def test_resume_preserves_options_and_rejects_replacement(profile, capsys, args, key, options):
    source, alias, lane = args
    path = config.path(profile)
    section = {"provider": "hermes", "account": alias, "connector_lane": lane, **options}
    path.write_text(json.dumps({key: section}))
    off = ("disable", source)
    assert run(*off, "--confirm", preview(capsys, *off)) == 0
    assert json.loads(path.read_text())[key] == {**section, "enabled": False}
    assert run(source, "other", lane) != 0
    assert run(source, alias, "business") != 0
    assert run(*args, "--confirm", preview(capsys, *args)) == 0
    assert json.loads(path.read_text())[key] == {**section, "enabled": True}


# Google accounts whose Hermes results carry a no-training label: every ordinary read is refused
# (``data_use_restricted``, see tests/test_hosted_google_no_training.py). The setup output must say what to do.
ANCHOR = "docs/CONNECTORS.md#if-google-reads-fail-with-data_use_restricted"
GCAL = {"provider": "hermes", "account": "demo-cal", "connector_lane": "work"}
GMAIL = {"provider": "hermes", "account": "demo-mail", "connector_lane": "work"}


def status_text(profile, capsys, doc):
    config.path(profile).write_text(json.dumps(doc))
    capsys.readouterr()
    assert run() == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("doc", [{"calendar": GCAL}, {"mail": GMAIL}, {"mail": GMAIL, "calendar": GCAL}])
def test_status_says_what_to_do_when_google_reads_are_refused(profile, capsys, doc):
    text = status_text(profile, capsys, doc)
    assert ("Google Calendar: enabled" in text) == ("calendar" in doc)
    assert "data_use_restricted" in text and "no-training" in text
    assert "holds every scheduled check" in text
    assert "python -m ruby.integrations disable gmail" in text
    assert "python -m ruby.integrations disable calendar" in text
    assert ANCHOR in text
    assert "demo-" not in text


@pytest.mark.parametrize("doc", [{}, {"todoist": {"provider": "hermes", "account": "demo-tasks",
                                                  "connector_lane": "work"}},
                                 {"calendar": {**GCAL, "enabled": False}}])
def test_status_without_an_enabled_google_reader_has_no_google_advice(profile, capsys, doc):
    text = status_text(profile, capsys, doc)
    assert "data_use_restricted" not in text


def test_disable_calendar_turns_off_only_the_hosted_calendar(profile, capsys):
    path = config.path(profile)
    path.write_text(json.dumps({"calendar": GCAL, "mail": GMAIL}))
    off = ("disable", "calendar")
    code = preview(capsys, *off)
    assert json.loads(path.read_text())["calendar"] == GCAL          # the preview writes nothing
    assert run(*off, "--confirm", code) == 0
    cfg = config.load(profile)
    assert not config.enabled(cfg, "calendar") and config.enabled(cfg, "mail")
    assert json.loads(path.read_text())["calendar"] == {**GCAL, "enabled": False}
    assert run(*off) != 0                                              # nothing enabled left to turn off


def test_disable_calendar_refuses_a_calendar_that_is_not_hosted(profile):
    path = config.path(profile)
    doc = {"calendar": {"lanes": {}}}
    path.write_text(json.dumps(doc))
    assert run("disable", "calendar") != 0
    assert json.loads(path.read_text()) == doc


def test_calendar_cannot_be_enabled_through_this_command(profile):
    assert run("calendar", "demo-cal", "work") != 0
    assert not list(profile.iterdir())


def test_gmail_preview_names_the_refusal_and_where_to_go(profile, capsys):
    preview(capsys, *MAIL)
    assert run(*MAIL) == 0
    text = capsys.readouterr().out
    assert "data_use_restricted" in text and ANCHOR in text
    preview(capsys, *TASK)
    assert run(*TASK) == 0
    assert "Google" not in capsys.readouterr().out


def test_the_advice_anchor_exists_in_the_connector_guide():
    import re
    from conftest import REPO
    guide = REPO.parent / "docs" / "CONNECTORS.md"
    if not guide.is_file():
        pytest.skip("docs/CONNECTORS.md is not part of this checkout")
    slugs = set()
    for line in guide.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            slugs.add(re.sub(r"[^\w\- ]", "", title).replace(" ", "-"))
    assert ANCHOR.split("#", 1)[1] in slugs
