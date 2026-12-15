"""Apple Notes collector (spec §4 notes rule): read-only through the Notes app's scripting interface (JXA via
``osascript -l JavaScript``), the supported local route on macOS. Never writes, never opens ``NoteStore.sqlite``.

The script reads, per account and folder, every note's id + modification date in one Apple Event each, picks the
notes modified within ``since_h`` plus up to ``recent`` older most-recent ones (at most ``limit``), and only for
those reads name, ``passwordProtected`` and — for unlocked notes only — ``plaintext`` (pre-cut to the per-note
cap). Locked notes are skipped. Folder -> lane from ``folders`` (``"Account/Folder"`` or ``"Folder"``,
case-insensitive); unmapped folders fall to ``unmapped_lane`` (default the strictest lane); ``exclude_folders``
(default ``Recently Deleted``) are never read. The whole read is bounded by ``timeout_s``.

First run needs the macOS Automation permission (System Settings → Privacy & Security → Automation → allow the
process that runs Ruby to control **Notes**). Without it the source reports ``automation_denied``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime

from . import base, notes

SOURCE = "notes_apple"
KIND = "apple"

SCRIPT = r"""
function run(argv) {
  var p = JSON.parse(argv[0]);
  var app = Application('Notes');
  var cands = [];
  var accounts = app.accounts();
  for (var a = 0; a < accounts.length; a++) {
    var acct = accounts[a];
    var aname = acct.name();
    var folders = acct.folders();
    for (var f = 0; f < folders.length; f++) {
      var folder = folders[f];
      var fname = folder.name();
      if (p.exclude.indexOf(String(fname).toLowerCase()) >= 0) continue;
      var ids = folder.notes.id();
      var dates = folder.notes.modificationDate();
      for (var i = 0; i < ids.length; i++) {
        cands.push({id: ids[i], ms: dates[i] ? dates[i].getTime() : 0, folder: fname, account: aname});
      }
    }
  }
  cands.sort(function (x, y) { return y.ms - x.ms; });
  var picked = [], older = 0;
  for (var k = 0; k < cands.length && picked.length < p.limit; k++) {
    if (cands[k].ms >= p.since_ms) { picked.push(cands[k]); }
    else if (older < p.recent) { picked.push(cands[k]); older++; }
  }
  var out = [];
  for (var j = 0; j < picked.length; j++) {
    var c = picked[j];
    var n = app.notes.byId(c.id);
    var locked = n.passwordProtected();
    var body = null;
    if (!locked) { body = String(n.plaintext() || '').slice(0, p.max_chars); }
    out.push({id: c.id, name: n.name(), folder: c.folder, account: c.account,
              modified: new Date(c.ms).toISOString(), locked: locked, body: body});
  }
  return JSON.stringify({notes: out});
}
"""


class OsaError(Exception):
    def __init__(self, returncode: int, stderr: str):
        super().__init__(f"osascript exited {returncode}")
        self.returncode, self.stderr = returncode, stderr or ""


def default_run(args: list, timeout: float) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise OsaError(proc.returncode, proc.stderr)
    return proc.stdout


def _body(name: str, text: str | None) -> str | None:
    if text is None:
        return None
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[0].strip() == (name or "").strip():
        lines = lines[1:]
    return " ".join(" ".join(lines).split())


def collect(cfg: dict, now: datetime, *, run=None) -> base.Result:
    if run is None and sys.platform != "darwin":
        return base.failed(SOURCE, "unsupported_platform")
    run = run or default_run

    def body() -> base.Result:
        base.admit(cfg)
        exclude = [str(x).casefold() for x in cfg.get("exclude_folders", [])]
        params = {"since_ms": int((now.timestamp() - float(cfg.get("since_h", 24)) * 3600) * 1000),
                  "recent": int(cfg.get("recent", 10)), "limit": int(cfg.get("limit", 50)),
                  "max_chars": int(cfg.get("per_note_chars", 1500)) + 400, "exclude": exclude}
        args = ["osascript", "-l", "JavaScript", "-e", SCRIPT, json.dumps(params)]
        try:
            out = run(args, float(cfg.get("timeout_s", 20)))
        except subprocess.TimeoutExpired as exc:
            raise base.CollectorError("timeout") from exc
        except OsaError as exc:
            denied = "-1743" in exc.stderr or "not authorized" in exc.stderr.casefold()
            raise base.CollectorError("automation_denied" if denied else "osascript_failed") from exc
        except OSError as exc:
            raise base.CollectorError("osascript_unavailable") from exc
        try:
            items = json.loads(out)["notes"]
            if not isinstance(items, list):
                raise TypeError
        except (ValueError, KeyError, TypeError) as exc:
            raise base.CollectorError("bad_output") from exc
        default = cfg.get("unmapped_lane", base.STRICT_LANE)
        cands = []
        for it in items:
            if not isinstance(it, dict) or it.get("locked") or not it.get("id"):
                continue
            folder, account = str(it.get("folder") or ""), str(it.get("account") or "")
            if folder.casefold() in exclude:
                continue
            try:
                mod = datetime.fromisoformat(str(it.get("modified")).replace("Z", "+00:00"))
                if mod.tzinfo is None:
                    continue
            except ValueError:
                continue
            lane = base.resolve_lane([f"{account}/{folder}", folder], cfg.get("folders", {}), default)
            if lane == base.IGNORE:
                continue
            cands.append({**it, "folder": folder, "lane": lane, "mod": mod, "mtime": mod.timestamp()})
        fetched = base.stamp(now)
        state = notes.budget(cfg)
        records = []
        for c in notes.select(cands, now, cfg):
            name = str(c.get("name") or "")
            records.append(notes.make_record(
                source=SOURCE, kind=KIND, key=str(c["id"]), lane=c["lane"], title=name, folder=c["folder"] or None,
                modified=c["mod"], text=_body(name, c.get("body")), budget_state=state, cfg=cfg, fetched=fetched))
        records.sort(key=lambda r: r["ref"])
        return base.Result(records, base.coverage(SOURCE, True, None, len(records)))

    return base.guarded(SOURCE, body)
