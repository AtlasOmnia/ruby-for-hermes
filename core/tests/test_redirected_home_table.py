"""Every rubyctl / handsctl / prepctl subcommand is classified, and every state-changing one refuses a redirected
``--hermes-home`` (one that resolves elsewhere, e.g. through a symlink) before it touches anything.

* ``TABLE`` is the full rubyctl subcommand table. ``refuse`` rows must refuse through a redirected home with both
  sides byte-for-byte unchanged; ``read`` rows keep working there and change nothing; ``hold`` / ``unhold`` stay
  exempt on purpose (a stop must always work).
* A plain (not redirected) home is never refused for any row, and the read-only and usage outcomes keep their exit
  codes.
* A command or verb added to an argument parser without a row here fails ``test_every_parser_choice_is_classified``;
  a verb the hand-written dispatchers do not know is refused through a redirected home (fail closed).

Synthetic temporary homes only; the real ``hermes`` CLI is never run (``test_rubyctl.fake_hermes``); offline."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO
from ruby.calendar.worker import WINDOWS_MESSAGE
from test_rubyctl import fake_hermes

STRIP = {"PYTHONPATH", "HERMES_HOME", "RUBY_DATA", "RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "RUBY_PACKAGE_DIR"}

MAIN = "REFUSED: redirected Hermes home"   # rubyctl's refusal line (exit 2)
JSON = "redirected_home"                   # the JSON front ends (notices api, relay): {"error": ...}, exit 2
OWN = "unredirected home"                  # context / providers: their parser's error, exit 2
# Windows refuses every calendar command, for any home, before it looks at one (tests/test_i45_portable.py), exit 2
CALENDAR = WINDOWS_MESSAGE if os.name == "nt" else JSON
UNSAFE = '"error"'                         # practice: its own workspace check (HERMES_HOME, no option), exit 2

TOKEN = "u" + "0" * 31
CAL = "example@group.calendar.google.com"

# (kind, marker, plain exit code or None when it depends on the host, argv)
#   kind: "refuse" state-changing (or already refusing): refused through a redirected home
#         "read"   read-only: follows a redirected home as before, writes nothing
#         "exempt" hold / unhold
TABLE = [
    # --- installer and scheduler
    ("refuse", MAIN, None, ("install",)),
    ("refuse", MAIN, None, ("upgrade",)),
    ("refuse", MAIN, None, ("reschedule",)),
    ("refuse", MAIN, None, ("uninstall",)),
    ("refuse", MAIN, None, ("status",)),
    ("refuse", MAIN, None, ("verify",)),
    ("exempt", MAIN, 0, ("hold",)),
    ("exempt", MAIN, 0, ("unhold",)),
    # --- hands (handsctl through rubyctl) and missions
    ("refuse", MAIN, None, ("hands", "install")),
    ("refuse", MAIN, None, ("hands", "upgrade")),
    ("refuse", MAIN, None, ("hands", "status")),
    ("refuse", MAIN, None, ("hands", "verify")),
    ("refuse", MAIN, None, ("hands", "uninstall")),
    ("refuse", MAIN, None, ("hands", "undo", TOKEN)),
    ("refuse", MAIN, None, ("hands", "reminders", "status")),
    ("refuse", MAIN, None, ("hands", "reminders", "on")),
    ("refuse", MAIN, None, ("hands", "reminders", "off")),
    ("refuse", MAIN, None, ("missions",)),
    ("refuse", MAIN, None, ("missions", "status")),
    ("refuse", MAIN, None, ("missions", "enable")),
    ("refuse", MAIN, None, ("missions", "disable")),
    ("refuse", MAIN, None, ("missions", "remove")),
    ("refuse", MAIN, None, ("missions", "recover")),
    # --- own option sets
    ("refuse", MAIN, 2, ("imessage", "setup")),
    ("refuse", CALENDAR, None, ("calendar", "status")),
    ("refuse", CALENDAR, None, ("calendar", "install")),
    ("refuse", CALENDAR, None, ("calendar", "upgrade")),
    ("refuse", CALENDAR, None, ("calendar", "uninstall")),
    ("refuse", CALENDAR, None, ("calendar", "verify")),
    ("refuse", CALENDAR, None, ("calendar", "remove-all")),
    ("refuse", CALENDAR, None, ("calendar", "on")),
    ("refuse", CALENDAR, None, ("calendar", "off")),
    ("refuse", MAIN, None, ("goals", "list")),
    ("refuse", MAIN, None, ("goals", "on")),
    ("refuse", MAIN, None, ("goals", "off")),
    ("refuse", MAIN, None, ("notes", "status")),
    ("refuse", MAIN, None, ("notes", "on")),
    ("refuse", MAIN, None, ("notes", "off")),
    ("refuse", MAIN, None, ("goals", "create", "--title", "Run a 10k", "--category", "health")),
    ("refuse", MAIN, 0, ("checkins",)),
    ("refuse", MAIN, 0, ("checkins", "status")),
    ("refuse", MAIN, 0, ("checkins", "prose-mode", "model_first")),
    ("refuse", MAIN, 0, ("checkins", "max-chars", "600")),
    ("refuse", MAIN, 0, ("checkins", "multi-item", "on")),
    ("refuse", MAIN, 0, ("research",)),
    ("refuse", MAIN, 0, ("research", "status")),
    ("refuse", MAIN, 0, ("research", "mode", "offer_only")),
    ("refuse", MAIN, 0, ("research", "sources", "local_docs")),
    ("refuse", MAIN, 0, ("research", "daily-runs", "3")),
    ("refuse", MAIN, 0, ("research", "max-budget", "1")),
    ("refuse", MAIN, 0, ("research", "auto-deliver", "on")),
    ("refuse", MAIN, 0, ("research", "jobs")),
    ("refuse", MAIN, 0, ("adaptive-goals",)),
    ("refuse", MAIN, 0, ("adaptive-goals", "status")),
    ("refuse", MAIN, 0, ("adaptive-goals", "mode", "suggest")),
    ("refuse", MAIN, 0, ("adaptive-goals", "max-days", "3")),
    ("refuse", MAIN, 0, ("adaptive-goals", "step-down", "on")),
    ("refuse", MAIN, 0, ("adaptive-goals", "spawn-prep", "on")),
    ("refuse", MAIN, 0, ("adaptive-goals", "list")),
    ("refuse", MAIN, 2, ("adaptive-goals", "approve", "missing")),
    ("refuse", MAIN, 2, ("adaptive-goals", "decline", "missing")),
    ("refuse", MAIN, 2, ("adaptive-goals", "revert", "missing")),
    ("refuse", MAIN, 0, ("autonomy",)),
    ("refuse", MAIN, 0, ("autonomy", "status")),
    ("refuse", MAIN, 0, ("autonomy", "drafts", "ask")),
    ("refuse", MAIN, 0, ("autonomy", "tasks-calendar", "ask")),
    ("refuse", MAIN, 0, ("autonomy", "browser", "read_only")),
    ("refuse", MAIN, 0, ("autonomy", "scans", "on")),
    ("refuse", MAIN, 0, ("autonomy", "scan-categories", "price_watch")),
    ("refuse", MAIN, 0, ("autonomy", "risk-review", "on")),
    ("refuse", MAIN, 0, ("autonomy", "actions")),
    ("refuse", MAIN, 0, ("autonomy", "opportunities")),
    ("refuse", MAIN, 2, ("autonomy", "approve", "missing")),
    ("refuse", MAIN, 2, ("autonomy", "undo", "missing")),
    ("refuse", MAIN, 0, ("triage",)),
    ("refuse", MAIN, 0, ("triage", "status")),
    ("refuse", MAIN, 0, ("triage", "mode", "glide9_triage")),
    ("refuse", MAIN, 0, ("triage", "threshold", "0.25")),
    ("refuse", MAIN, 0, ("triage", "endpoint", "127.0.0.1:31826")),
    ("refuse", MAIN, 0, ("triage", "fail-open", "on")),
    ("refuse", OWN, None, ("channels", "status")),
    ("refuse", OWN, None, ("channels", "select")),
    ("refuse", OWN, None, ("channels", "work-on")),
    ("refuse", OWN, None, ("channels", "work-off")),
    ("refuse", OWN, None, ("channels", "disconnect")),
    ("refuse", OWN, None, ("context", "status")),
    ("refuse", OWN, None, ("context", "enable")),
    ("refuse", OWN, None, ("providers",)),
    ("refuse", OWN, None, ("providers", "status")),
    ("refuse", OWN, None, ("providers", "preview")),
    ("refuse", OWN, None, ("providers", "select")),
    ("refuse", OWN, None, ("providers", "change")),
    ("refuse", OWN, None, ("providers", "disconnect")),
    ("refuse", OWN, None, ("providers", "resume-collector")),
    ("refuse", OWN, None, ("providers", "permit")),
    ("refuse", OWN, None, ("providers", "revoke")),
    ("refuse", OWN, None, ("providers", "rollback")),
    ("refuse", MAIN, None, ("apple", "status")),
    ("refuse", MAIN, None, ("apple", "setup")),   # without --ask it only explains (never asks macOS)
    ("refuse", MAIN, None, ("notices", "status")),
    ("refuse", MAIN, None, ("notices", "select", "telegram", "--confirm", "0000")),
    ("refuse", MAIN, None, ("notices", "disconnect", "--revision", "r0")),
    ("refuse", MAIN, None, ("notices", "resume", "--revision", "r0")),
    ("refuse", MAIN, None, ("notices", "review")),
    ("refuse", MAIN, None, ("notices", "feedback", "T1", "helpful")),
    ("refuse", JSON, None, ("notices", "api")),
    ("refuse", MAIN, None, ("monitor", "status")),
    ("refuse", MAIN, None, ("monitor", "enable", "--to", "telegram")),
    ("refuse", MAIN, None, ("monitor", "test")),
    ("refuse", MAIN, None, ("monitor", "disable")),
    ("refuse", JSON, None, ("relay", "status")),
    ("refuse", JSON, None, ("relay", "enable")),
    ("refuse", JSON, None, ("relay", "disable")),
    ("refuse", JSON, None, ("relay", "disconnect")),
    ("refuse", JSON, None, ("relay", "take")),
    ("refuse", JSON, None, ("relay", "confirm")),
    ("refuse", JSON, None, ("relay", "decline")),
    ("refuse", JSON, None, ("relay", "feedback")),
    ("refuse", JSON, None, ("relay", "history")),
    ("refuse", UNSAFE, 0, ("practice", "inspect")),
    ("refuse", UNSAFE, 0, ("practice", "opt-in")),
    ("refuse", UNSAFE, None, ("practice", "pause")),
    ("refuse", UNSAFE, None, ("practice", "correct", "0" * 64)),
    ("refuse", UNSAFE, None, ("practice", "forget", "0" * 64)),
    ("refuse", UNSAFE, None, ("practice", "revoke")),
    # --- the store commands: state-changing forms
    ("refuse", MAIN, 0, ("mode", "pilot")),
    ("refuse", MAIN, 0, ("mode", "shadow")),
    ("refuse", MAIN, None, ("level", "set", "todoist.reschedule", "practice")),
    ("refuse", MAIN, 0, ("rhythm", "set-mode", "shadow")),
    ("refuse", MAIN, 0, ("rhythm", "unmute", "brief")),
    ("refuse", MAIN, 0, ("dayplan", "set-mode", "shadow")),
    ("refuse", MAIN, 0, ("dayplan", "set-calendar", CAL)),
    ("refuse", MAIN, 0, ("dayplan", "titles", "calendar", "protected")),
    ("refuse", MAIN, 0, ("dayplan", "pick")),
    ("refuse", MAIN, 2, ("dayplan", "pick", "task_0000000000000000:t1")),
    ("refuse", MAIN, 0, ("lookups", "on")),
    ("refuse", MAIN, 0, ("lookups", "off")),
    ("refuse", MAIN, 0, ("suggestions", "on")),
    ("refuse", MAIN, 0, ("suggestions", "off")),
    ("refuse", MAIN, None, ("firewall", "provision")),
    ("refuse", MAIN, None, ("firewall", "provision", "--dry-run")),
    ("refuse", MAIN, 1, ("facts", "forget", "1")),
    ("refuse", MAIN, 0, ("patterns", "list")),
    ("refuse", MAIN, 0, ("patterns", "export", "{tmp}/pack.json")),
    ("refuse", MAIN, 2, ("patterns", "import", "{tmp}/missing.json")),
    ("refuse", MAIN, 1, ("patterns", "retire", "p-none")),
    ("refuse", MAIN, None, ("patterns", "learn-gym", "{tmp}/missing.jsonl")),
    ("refuse", MAIN, 0, ("patterns", "reaudit")),
    ("refuse", MAIN, 0, ("patterns", "reaudit", "--apply")),
    ("refuse", MAIN, 0, ("patterns", "deny-audit")),
    ("refuse", MAIN, None, ("digest",)),
    ("refuse", MAIN, 0, ("bench-export",)),
    # --- the store commands: read-only forms
    ("read", MAIN, 0, ("mode",)),
    ("read", MAIN, 0, ("level",)),
    ("read", MAIN, 0, ("rhythm",)),
    ("read", MAIN, 0, ("rhythm", "status")),
    ("read", MAIN, 0, ("dayplan",)),
    ("read", MAIN, 0, ("lookups",)),
    ("read", MAIN, 0, ("lookups", "status")),
    ("read", MAIN, 0, ("suggestions",)),
    ("read", MAIN, 0, ("suggestions", "status")),
    ("read", MAIN, 0, ("dayplan", "status")),
    ("read", MAIN, 0, ("dayplan", "show")),
    ("read", MAIN, 0, ("dayplan", "titles")),
    ("read", MAIN, 0, ("firewall", "status")),
    ("read", MAIN, 0, ("facts", "list")),
    ("read", MAIN, 1, ("facts", "show", "1")),
    ("read", MAIN, 0, ("dream", "status")),
    ("read", MAIN, 0, ("dream", "run", "--dry-run")),
    ("read", MAIN, 2, ("dream", "run")),
    ("read", MAIN, 0, ("questions", "list")),
    ("read", MAIN, 0, ("asks", "list")),
    ("read", MAIN, 0, ("intake", "list")),
    ("read", MAIN, 0, ("intake", "status")),
    ("read", MAIN, 0, ("deferrals",)),
    ("read", MAIN, 1, ("bench", "--baseline-only")),
]

# The verbs of the hand-written dispatchers (no parser choices to read them from), as their code lists them.
HAND_VERBS = {
    "checkins": {None, "status", "prose-mode", "max-chars", "multi-item"},
    "research": {None, "status", "mode", "sources", "daily-runs", "max-budget", "auto-deliver", "jobs"},
    "adaptive-goals": {None, "status", "mode", "max-days", "step-down", "spawn-prep", "list", "approve", "decline", "revert"},
    "autonomy": {None, "status", "drafts", "tasks-calendar", "browser", "scans", "scan-categories", "risk-review", "actions", "opportunities", "approve", "undo"},
    "triage": {None, "status", "mode", "threshold", "endpoint", "fail-open"},
    "facts": {"list", "show", "forget"},
    "mode": {None, "pilot", "shadow"},
    "level": {None, "set"},
    "rhythm": {None, "status", "set-mode", "unmute"},
    "dayplan": {None, "status", "show", "titles", "set-mode", "set-calendar", "pick"},
    "lookups": {None, "status", "on", "off"},
    "suggestions": {None, "status", "on", "off"},
    "firewall": {"status", "provision"},
    "dream": {"status", "run"},
    "patterns": {"list", "export", "import", "retire", "learn-gym", "reaudit", "deny-audit"},
    "questions": {"list"},
    "asks": {"list"},
    "intake": {"list", "status"},
    "hands": {"install", "upgrade", "status", "verify", "uninstall", "undo", "reminders"},
    "missions": {None, "status", "enable", "disable", "remove", "recover"},
}


def row_id(row) -> str:
    return "-".join(a for a in row[3] if not a.startswith("{"))[:40]


def of_kind(kind: str) -> list:
    return [pytest.param(r, id=row_id(r)) for r in TABLE if r[0] == kind]


def tree(root: Path) -> dict:
    """Every entry under *root* with its bytes (links recorded, never followed)."""
    out = {}
    for dp, dns, fns in os.walk(root):
        for n in dns + fns:
            p = Path(dp) / n
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
            elif p.is_dir():
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", p.read_bytes())
    return out


def make_home(root: Path, practice: bool = False) -> Path:
    """A real home with Ruby's store and the hands / prep profile skeletons; *practice* makes the workspace the
    strict synthetic one ``rubyctl practice`` accepts."""
    from ruby import store
    real = root / "real-home"
    ws = real / "profiles" / "ruby" / "workspace"
    ws.mkdir(parents=True)
    conn = store.open_store(ws)
    conn.close()
    (ws / "notes.txt").write_text("unrelated agent file")
    if practice:
        (ws / "collectors.json").write_text(json.dumps({"schema": "ruby-collectors/v1", "firewall": {
            "environment": "synthetic", "strict": True, "sources": {}}}))
    for name in ("ruby-hands", "ruby-prep"):
        for rel in ("scripts", "workspace", "cron"):
            (real / "profiles" / name / rel).mkdir(parents=True)
    out = root / "outside"
    out.mkdir()
    (out / "sentinel.bin").write_bytes(bytes(range(256)))
    return real


def both_sides(root: Path, sidecars: bool = True) -> dict:
    """The real home, the outside sentinel and the link itself: everything a refused command must leave alone.
    ``sidecars=False`` leaves out SQLite's own ``ruby.db-wal`` / ``ruby.db-shm`` (a read-only open of a WAL store
    may leave them, empty of data, beside it)."""
    link = root / "link-home"
    real = {k: v for k, v in tree(root / "real-home").items() if sidecars or not k.endswith(("ruby.db-wal", "ruby.db-shm"))}
    return {"real": real, "outside": tree(root / "outside"),
            "link": os.readlink(link) if link.is_symlink() else None}


def run(script: str, home: Path, tools: Path, args: tuple, *, tmp: Path,
        home_option: str = "--hermes-home") -> subprocess.CompletedProcess:
    tools.mkdir(parents=True, exist_ok=True)
    exe, log = fake_hermes(tools)
    env = {k: v for k, v in os.environ.items() if k not in STRIP}
    env.update({"RUBY_HERMES_BIN": str(exe), "FAKE_HERMES_LOG": str(log)})
    argv = [a.replace("{tmp}", str(tmp)) for a in args]
    if argv[:1] == ["practice"]:   # no --hermes-home: the profile comes from HERMES_HOME
        env["HERMES_HOME"] = str(home / "profiles" / "ruby")
    else:
        argv += [home_option, str(home)]
    return subprocess.run([sys.executable, "-B", str(REPO / script), *argv], capture_output=True, text=True,
                          input="", timeout=120, cwd=str(tools), env=env)


def refused(out: str) -> bool:
    """Did the command refuse the home as redirected (any of the three front-end wordings)?"""
    return any(marker in out for marker in (MAIN, JSON, OWN))


def redirected(tmp_path: Path, practice: bool = False) -> tuple[Path, Path]:
    real = make_home(tmp_path, practice)
    link = tmp_path / "link-home"
    link.symlink_to(real, target_is_directory=True)
    return real, link


# ---------------------------------------------------------------- rubyctl: a redirected home

@pytest.mark.parametrize("row", of_kind("refuse"))
def test_state_changing_command_refuses_a_redirected_home(tmp_path, row):
    _kind, marker, _rc, args = row
    _real, link = redirected(tmp_path, practice=args[0] == "practice")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    before = both_sides(tmp_path)
    r = run("rubyctl.py", link, tmp_path / "tools", args, tmp=scratch)
    assert r.returncode == 2 and marker in r.stdout + r.stderr, r.stdout + r.stderr
    assert both_sides(tmp_path) == before
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("row", of_kind("read"))
def test_read_only_command_still_follows_a_redirected_home_and_writes_nothing(tmp_path, row):
    _kind, _marker, rc, args = row
    _real, link = redirected(tmp_path)
    before = both_sides(tmp_path, sidecars=False)
    r = run("rubyctl.py", link, tmp_path / "tools", args, tmp=tmp_path)
    assert not refused(r.stdout + r.stderr) and r.returncode == rc, r.stdout + r.stderr
    assert both_sides(tmp_path, sidecars=False) == before


@pytest.mark.parametrize("args,filename,key", [
    (("checkins", "prose-mode", "model_first"), "checkin_mode.json", "prose_mode"),
    (("research", "mode", "offer_only"), "research_mode.json", "mode"),
    (("adaptive-goals", "mode", "suggest"), "adaptive_goals.json", "mode"),
    (("autonomy", "drafts", "ask"), "autonomy_mode.json", "drafts"),
    (("triage", "mode", "glide9_triage"), "triage_mode.json", "mode"),
])
def test_settings_home_alias_refuses_redirect_but_plain_write_persists(tmp_path, args, filename, key):
    real, link = redirected(tmp_path)
    target = real / "profiles" / "ruby" / "workspace" / "controls" / filename
    assert not target.exists()
    before = both_sides(tmp_path)
    r = run("rubyctl.py", link, tmp_path / "tools", args, tmp=tmp_path, home_option="--home")
    assert r.returncode == 2 and MAIN in r.stdout, r.stdout + r.stderr
    assert both_sides(tmp_path) == before
    r = run("rubyctl.py", real, tmp_path / "tools", args, tmp=tmp_path, home_option="--home")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(target.read_text(encoding="utf-8"))[key] == args[-1]


def test_hold_and_unhold_stay_exempt(tmp_path):
    real, link = redirected(tmp_path)
    hold = real / "profiles" / "ruby" / "workspace" / "HOLD"
    r = run("rubyctl.py", link, tmp_path / "tools", ("hold",), tmp=tmp_path)
    assert r.returncode == 0 and "HOLD on" in r.stdout and hold.exists(), r.stdout + r.stderr
    r = run("rubyctl.py", link, tmp_path / "tools", ("unhold",), tmp=tmp_path)
    assert r.returncode == 0 and "HOLD off" in r.stdout and not hold.exists(), r.stdout + r.stderr


UNKNOWN = sorted(c for c, verbs in HAND_VERBS.items()
                 if any(r[0] == "refuse" and r[3][0] == c for r in TABLE) and c not in ("hands", "missions"))


@pytest.mark.parametrize("cmd", UNKNOWN)
def test_an_unclassified_verb_is_refused_through_a_redirected_home(tmp_path, cmd):
    _real, link = redirected(tmp_path)
    before = both_sides(tmp_path)
    r = run("rubyctl.py", link, tmp_path / "tools", (cmd, "verb-added-later", "x"), tmp=tmp_path)
    assert r.returncode == 2 and MAIN in r.stdout, r.stdout + r.stderr
    assert both_sides(tmp_path) == before


def test_an_explicit_data_dir_does_not_come_from_the_home(tmp_path):
    """As for goals / context / providers / hands undo: with --data-dir the store is not found through the home."""
    real, link = redirected(tmp_path)
    ws = real / "profiles" / "ruby" / "workspace"
    r = run("rubyctl.py", link, tmp_path / "tools", ("mode", "shadow", "--data-dir", str(ws)), tmp=tmp_path)
    assert r.returncode == 0 and "REFUSED" not in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------------- rubyctl: a plain home behaves as before

@pytest.mark.parametrize("row", [pytest.param(r, id=row_id(r)) for r in TABLE])
def test_a_plain_home_is_never_refused_as_redirected(tmp_path, row):
    _kind, _marker, rc, args = row
    real = make_home(tmp_path, practice=args[0] == "practice")
    r = run("rubyctl.py", real, tmp_path / "tools", args, tmp=tmp_path)
    out = r.stdout + r.stderr
    assert not refused(out), out
    if rc is not None:
        assert r.returncode == rc, out


# ---------------------------------------------------------------- nothing is left unclassified

def parser_choices(script: str) -> dict:
    """{"function:argument": choices} for every positional ``add_argument`` with choices, plus the literal
    pre-dispatch names (``sys.argv[1:2] == ["name"]``) under ``"argv"``, read from the source."""
    mod = ast.parse((REPO / script).read_text(encoding="utf-8"))
    out: dict = {"argv": set()}
    for fn in [n for n in ast.walk(mod) if isinstance(n, ast.FunctionDef)]:
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument"
                    and node.args and isinstance(node.args[0], ast.Constant) and not node.args[0].value.startswith("-")):
                for kw in node.keywords:
                    if kw.arg == "choices" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        out[f"{fn.name}:{node.args[0].value}"] = {e.value for e in kw.value.elts}
            if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript)
                    and ast.unparse(node.left) == "sys.argv[1:2]" and isinstance(node.comparators[0], ast.List)):
                out["argv"].update(e.value for e in node.comparators[0].elts)
    return out


def test_every_parser_choice_is_classified():
    import rubyctl
    found = parser_choices("rubyctl.py")
    # a new positional with choices anywhere in rubyctl must be added here and to TABLE
    assert set(found) == {"argv", "main:cmd", "notices_main:verb", "notices_main:label", "relay_main:verb",
                          "practice_main:op", "providers_cmd:verb", "imessage_cmd:verb", "apple_main:verb", "channels_main:verb"}
    top = found["main:cmd"] | found["argv"]
    rows = {r[3] for r in TABLE}
    assert top == {a[0] for a in rows}, "a rubyctl command has no row in TABLE (or a row names no command)"
    assert top == set(rubyctl.HOME_POLICY), "a rubyctl command has no redirected-home policy"
    nested = {"channels": found["channels_main:verb"], "imessage": found["imessage_cmd:verb"], "notices": found["notices_main:verb"], "relay": found["relay_main:verb"], "apple": found["apple_main:verb"],
              "practice": found["practice_main:op"], "providers": found["providers_cmd:verb"] | {None}}
    for cmd, verbs in {**nested, **HAND_VERBS}.items():
        have = {a[1] if len(a) > 1 else None for a in rows if a[0] == cmd}
        assert set(verbs) - have == set() and have - set(verbs) - {None} == set(), (cmd, set(verbs) ^ have)
    assert set(HAND_VERBS["missions"]) - {None} == set(rubyctl.MISSION_VERBS)


def test_the_policy_matches_the_table():
    """The table's kinds are what rubyctl's own policy says for each top-level command."""
    import rubyctl
    for cmd, policy in rubyctl.HOME_POLICY.items():
        kinds = {r[0] for r in TABLE if r[3][0] == cmd}
        if policy == "exempt":
            assert kinds == {"exempt"}, cmd
        elif policy in ("refuse", "own"):
            assert kinds == {"refuse"}, cmd
        else:   # the read-only forms of a store command
            assert "read" in kinds and "exempt" not in kinds, cmd
            for kind, _m, _rc, args in [r for r in TABLE if r[3][0] == cmd]:
                rest = [a for a in args[1:] if not a.startswith("--")]
                assert rubyctl._reads_only(cmd, rest) is (kind == "read"), args


# ---------------------------------------------------------------- handsctl / prepctl run on their own

DIRECT = [
    ("handsctl.py", "refuse", ("install",)), ("handsctl.py", "refuse", ("upgrade",)),
    ("handsctl.py", "refuse", ("uninstall",)), ("handsctl.py", "refuse", ("install", "--dry-run")),
    ("handsctl.py", "refuse", ("missions", "enable", "--profile", "ruby", "--lane", "personal")),
    ("handsctl.py", "refuse", ("missions", "disable")),
    ("handsctl.py", "refuse", ("verb-added-later",)),
    ("handsctl.py", "read", ("status",)), ("handsctl.py", "read", ("verify",)),
    ("handsctl.py", "read", ("missions", "status")),
    ("prepctl.py", "refuse", ("install",)), ("prepctl.py", "refuse", ("upgrade",)),
    ("prepctl.py", "refuse", ("uninstall",)), ("prepctl.py", "refuse", ("install", "--dry-run")),
    ("prepctl.py", "refuse", ("verb-added-later",)),
    ("prepctl.py", "read", ("verify",)),
]


@pytest.mark.parametrize("script,kind,args", DIRECT, ids=lambda v: v if isinstance(v, str) else "-".join(v))
def test_handsctl_and_prepctl_through_a_redirected_home(tmp_path, script, kind, args):
    _real, link = redirected(tmp_path)
    before = both_sides(tmp_path)
    r = run(script, link, tmp_path / "tools", args, tmp=tmp_path)
    if kind == "refuse":
        assert r.returncode == 2 and MAIN in r.stdout, r.stdout + r.stderr
    else:
        assert not refused(r.stdout + r.stderr), r.stdout + r.stderr
    assert both_sides(tmp_path) == before


@pytest.mark.parametrize("script,kind,args", DIRECT, ids=lambda v: v if isinstance(v, str) else "-".join(v))
def test_handsctl_and_prepctl_on_a_plain_home_are_never_refused_as_redirected(tmp_path, script, kind, args):
    real = make_home(tmp_path)
    r = run(script, real, tmp_path / "tools", args, tmp=tmp_path)
    assert not refused(r.stdout + r.stderr), r.stdout + r.stderr


def test_the_direct_verbs_are_the_ones_classified():
    """handsctl / prepctl dispatch by hand: the verb tuples in their dispatchers are the classified ones."""
    def verbs(script: str, fn_name: str) -> set:
        mod = ast.parse((REPO / script).read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(mod) if isinstance(n, ast.FunctionDef) and n.name == fn_name)
        tuples = [n for n in ast.walk(fn) if isinstance(n, ast.Compare) and isinstance(n.ops[0], ast.NotIn)
                  and isinstance(n.comparators[0], ast.Tuple)]
        return {e.value for t in tuples for e in t.comparators[0].elts}
    classified = {s: {a[0] for sc, _k, a in DIRECT if sc == s} - {"verb-added-later"} for s in ("handsctl.py", "prepctl.py")}
    assert verbs("handsctl.py", "hands_cmd") | {"missions"} == classified["handsctl.py"]
    assert verbs("prepctl.py", "prep_cmd") == classified["prepctl.py"]
