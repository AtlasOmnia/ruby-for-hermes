"""Bounded, observational dashboard adapter to Ruby's current policy and shared forecast.

Never call controls.status/open_existing: those legacy paths can initialize/migrate a store.
No model, collector, provider, network, acknowledgement, schema or journal mutation. WAL
without existing SHM is unavailable. A kernel write-denied worker enforces the native IO
boundary even if SHM disappears after a check. CLI also has an audit fence; the worker
has a SQLite read authorizer, instruction bound and five-second process lifetime;
the dashboard additionally imposes a wall-clock timeout. Only fixed metadata leaves this API.
"""
from __future__ import annotations
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "ruby"


from .sqlite_observer import ReadOnlyConnection, allows_audit_spawn


def open_readonly(path):
    path = Path(path)
    if not path.is_file():
        return None
    with path.open("rb") as f:
        header = f.read(100)
    if header[:16] != b"SQLite format 3\0":
        raise sqlite3.DatabaseError("invalid database")
    if header[18:20] == b"\x02\x02" and not Path(str(path) + "-shm").is_file():
        raise sqlite3.OperationalError("wal_shm_unavailable")
    c = ReadOnlyConnection(path)
    c.row_factory = sqlite3.Row
    return c


def snapshot(data, now):
    from . import controls, caps, followups, support_budget as sb
    data = Path(data)
    if now.tzinfo is None:
        raise ValueError("aware time required")
    eff = controls.effective(data, now)
    norm, state, code = controls.read_settings(data)
    ack = controls.read_effective(data)
    loaded = bool(norm and ack and ack.get("revision") == norm["revision"]
                  and ack.get("settings_digest") == controls.digest(norm))
    out = {"schema":"ruby-observed-support/v1", "support_budget":controls._support_view(eff),
           "settings_state":state, "loaded":loaded,
           "max_active":followups.active(data,now),
           "behavior":sb.behavior_unknown("provider_error"), "counters":None,
           "store":{"state":"absent", "code":"no_store"}}
    c = None
    try:
        c = open_readonly(data / "ruby.db")
        if c is None:
            return out
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"followups", "support_events", "support_state", "send_ledger"} <= tables:
            out["store"] = {"state":"missing_schema", "code":"missing_schema"}
            return out
        out["counters"] = caps.global_used(c,now)
        # Direct shared observational function, NOT a dynamically supplied provider or controls.status.
        out["behavior"] = sb.normalize_behavior(followups.status_view(c,data,now))
        out["store"] = {"state":"ok", "code":None}
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        out["store"] = {"state":"unavailable", "code":"read_error"}
        out["behavior"] = sb.behavior_unknown("provider_error")
        out["counters"] = None
    finally:
        if c is not None:
            c.close()
    return out


def _read_only_audit(event, args):
    if event == "subprocess.Popen" and allows_audit_spawn(args):
        return
    if event == "open":
        mode, flags = args[1], args[2]
        if (isinstance(mode,str) and any(x in mode for x in "wax+")) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND)):
            raise PermissionError("observational runtime")
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn")) or event in {
            "os.system", "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.chmod", "os.link", "os.symlink", "os.truncate"}:
        raise PermissionError("observational runtime")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.addaudithook(_read_only_audit)
    print(json.dumps(snapshot(Path(sys.argv[1]), datetime.fromisoformat(sys.argv[2])), separators=(",",":")))
