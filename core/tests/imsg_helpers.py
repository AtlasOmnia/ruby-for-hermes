"""Synthetic iMessage binding + fake ``imsg rpc`` child for Ruby's imsg channel tests. No real handle, chat, message,
chat.db or Messages access; the fake runs at the real subprocess boundary."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HANDLE = "synthetic.user@example.invalid"
CHAT_GUID = f"iMessage;-;{HANDLE}"
ROWID = 7


def _windows_launcher(tmp: Path) -> Path:
    """Windows cannot execute a ``#!`` file, and a ``.cmd``/``.bat`` wrapper would put cmd.exe (a shell) between the
    product and the fake. Build ``imsg.exe`` the way pip builds console scripts instead: distlib's console launcher (a
    real PE executable) + ``#!"<python>"`` + a zip whose ``__main__`` runs ``fake_imsg.py``. The product still starts
    it with ``subprocess.Popen([imsg_bin, "rpc", ...])`` and no shell; the launcher passes the arguments through."""
    try:
        from distlib.scripts import ScriptMaker, enquote_executable          # Hermes' own test dependency on Windows
    except ImportError:
        from pip._vendor.distlib.scripts import ScriptMaker, enquote_executable
    src = tmp / "imsg-src"
    src.mkdir(exist_ok=True)
    (src / "imsg").write_text(f"#!python\nimport runpy, sys\nsys.argv[0] = 'imsg'\n"
                              f"runpy.run_path({str(REPO / 'tests' / 'fake_imsg.py')!r}, run_name='__main__')\n")
    maker = ScriptMaker(str(src), str(tmp), add_launchers=True)
    maker.executable = enquote_executable(sys.executable)
    exe = tmp / "imsg.exe"
    made = maker.make("imsg")
    if [Path(p) for p in made] != [exe] or exe.read_bytes()[:2] != b"MZ":
        raise RuntimeError(f"fake imsg launcher was not built as {exe}: {made}")
    return exe


class FakeImsg:
    def __init__(self, tmp: Path, monkeypatch):
        tmp.mkdir(parents=True, exist_ok=True)
        self.scenario = tmp / "imsg-scenario.json"
        self.log = tmp / "imsg-log.jsonl"
        if os.name == "nt":
            self.bin = _windows_launcher(tmp)
        else:
            self.bin = tmp / "imsg"
            self.bin.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv[0] = 'imsg'\n"
                                f"runpy.run_path({str(REPO / 'tests' / 'fake_imsg.py')!r}, run_name='__main__')\n")
            self.bin.chmod(self.bin.stat().st_mode | stat.S_IXUSR)
        self.set({})
        monkeypatch.setenv("FAKE_IMSG_SCENARIO", str(self.scenario))
        monkeypatch.setenv("FAKE_IMSG_LOG", str(self.log))

    def set(self, doc: dict) -> None:
        self.scenario.write_text(json.dumps(doc))

    def calls(self, method: str | None = None) -> list:
        if not self.log.exists():
            return []
        rows = [json.loads(x) for x in self.log.read_text().splitlines() if x.strip()]
        return [r for r in rows if method is None or r["method"] == method]

    def texts(self) -> list:
        return [c["params"]["text"] for c in self.calls("send")]


def write_binding(profile_home: Path, fake: FakeImsg, **over) -> Path:
    doc = {"owner": "ruby", "chat_guid": CHAT_GUID, "chat_rowid": ROWID, "allowed_sender": HANDLE,
           "imsg_bin": str(fake.bin), "send_timeout_s": 10}
    doc.update(over)
    path = Path(profile_home) / "imsg.json"
    path.write_text(json.dumps(doc))
    return path


NOT_STARTED = {"code": -32603, "data": {"retry_safe": True, "disposition": "not_started", "transport": "applescript",
                                         "operation": "send", "detail": "x"}}
MAY_HAVE = {"code": -32001, "data": {"retry_safe": False, "disposition": "may_have_completed",
                                     "transport": "applescript", "operation": "send", "detail": "x"}}


def sms_status(guid):
    return {"ok": True, "guid": guid, "send_state": "delivered", "service": "SMS",
            "status_fields": {"is_sent": True, "is_delivered": True, "error": 0, "was_downgraded": False}}
