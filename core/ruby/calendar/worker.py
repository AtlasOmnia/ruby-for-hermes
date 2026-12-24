"""No-agent, separately permissioned Ruby calendar worker."""
from __future__ import annotations

try:
    import fcntl
except ImportError:  # Windows can import the CLI and worker, then receives a plain refusal.
    fcntl = None
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from . import apply, journal, protocol, queue, titles  # noqa: E402
from . import authority as authority_mod  # noqa: E402
from .google_adapter import CalendarAdapter  # noqa: E402

WINDOWS_MESSAGE = "Ruby calendar writes are not supported on Windows; use macOS or Linux."

PROFILE = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
DEFAULT_CONFIG = PROFILE / "workspace" / "calendar.json"
DEFAULT_QUEUE = PROFILE.parent.parent / "state" / "ruby-requests"
DEFAULT_DATA = PROFILE / "workspace" / "journal"
CONFIG_KEYS = {"calendar_id", "queue_root", "data_dir", "budgets", "hold_file", "stop_file", "grant_sources",
               "standing_policies", "time_zone"}



class ConfigError(ValueError):
    pass


def load_config(path=None) -> dict:
    path = Path(path or os.environ.get("RUBY_CAL_CONFIG") or DEFAULT_CONFIG).expanduser()
    from ..missions import permissions
    try:
        permissions.check_dir(path.parent, private=True)
        payload = permissions.read_private_file(path, limit=65536)
        if payload is None:
            raise ConfigError("config_missing")
        raw = json.loads(payload.decode("utf-8"))
    except ConfigError:
        raise
    except FileNotFoundError as exc:
        raise ConfigError("config_missing") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, permissions.UnsafeStorage) as exc:
        raise ConfigError("config_invalid") from exc
    if not isinstance(raw, dict) or set(raw) - CONFIG_KEYS:
        raise ConfigError("config_unknown_key")
    calendar_id = raw.get("calendar_id")
    if not isinstance(calendar_id, str) or protocol.CALENDAR_ID_RE.fullmatch(calendar_id) is None:
        raise ConfigError("config_calendar_id")
    budgets = dict(apply.DEFAULT_BUDGETS)
    supplied = raw.get("budgets", {})
    if not isinstance(supplied, dict) or set(supplied) - set(budgets):
        raise ConfigError("config_budgets")
    for key, value in supplied.items():
        # Config may only LOWER the hard caps in code.
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= budgets[key]:
            raise ConfigError("config_budgets")
        budgets[key] = value
    hold_file = _marker_path(raw.get("hold_file"), "config_hold_file")
    stop_file = _marker_path(raw.get("stop_file"), "config_stop_file")
    try:
        sources = authority_mod.parse_sources(raw.get("grant_sources"))
        time_zone = authority_mod.load_time_zone(raw["time_zone"]) if "time_zone" in raw else None
        policies = authority_mod.parse_policies(raw.get("standing_policies", []))
    except authority_mod.AuthorityConfigError as exc:
        raise ConfigError(exc.code) from exc
    if policies and time_zone is None:
        raise ConfigError("config_time_zone")
    return {
        "config_path": path,
        "workspace": path.parent,
        "calendar_id": calendar_id,
        "queue_root": Path(raw.get("queue_root") or DEFAULT_QUEUE).expanduser(),
        "data_dir": Path(raw.get("data_dir") or DEFAULT_DATA).expanduser(),
        "budgets": budgets,
        "hold_file": hold_file,
        "stop_file": stop_file,
        "grant_sources": sources,
        "standing_policies": policies,
        "time_zone": time_zone,
    }


def _marker_path(value, code) -> Path:
    """HOLD/STOP marker paths are required and absolute (no default: the executor must know where to look)."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ConfigError(code)
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ConfigError(code)
    return path


def build_authority(cfg) -> authority_mod.Authority:
    path = cfg.get("config_path")
    return authority_mod.Authority(queue_root=cfg["queue_root"], hold_file=cfg["hold_file"],
                                   stop_file=cfg["stop_file"], sources=cfg["grant_sources"],
                                   policies=cfg["standing_policies"], time_zone=cfg["time_zone"],
                                   refresh=(lambda: load_config(path)["grant_sources"]) if path else None,
                                   folders=(lambda: _folders_safe(path)) if path else None)


def _folders_safe(path: Path) -> bool:
    """Hermes' shared folders around this installed profile (``<home>/profiles/<name>/workspace/calendar.json``) pass
    the check calendar setup uses. Another layout has none."""
    from ..missions import permissions
    profiles = Path(path).absolute().parent.parent.parent
    if profiles.name != "profiles":
        return True
    try:
        permissions.check_hermes_folders(profiles.parent)
    except (ValueError, permissions.UnsafeStorage, OSError):
        return False
    return True


def _now(now=None) -> datetime:
    if now is not None:
        return protocol.require_aware(now)
    override = os.environ.get("RUBY_CAL_NOW")
    if override:
        parsed = protocol.parse_aware(override)
        if parsed is None:
            raise ValueError("invalid RUBY_CAL_NOW")
        return parsed
    return datetime.now(timezone.utc)


def _default_service_factory(cfg):
    from .host import service
    from .setup import read, MARKER
    owned = read(cfg.get("workspace", DEFAULT_CONFIG.parent) / "owned-calendar.json")
    if owned.get("calendar_id") != cfg["calendar_id"]:
        raise ConfigError("calendar_not_owned")
    client = service()
    live = client.calendars().get(calendarId=cfg["calendar_id"]).execute()
    if live.get("id") != cfg["calendar_id"] or live.get("description") != MARKER:
        raise ConfigError("calendar_not_owned")
    return client


def _default_resolver_factory(cfg):
    # No task token enters the calendar profile. Public worker always uses fixed titles.
    return None


class _Lock:
    def __init__(self, data_dir: Path):
        from ..missions import permissions
        if fcntl is None:
            raise ValueError(WINDOWS_MESSAGE)
        data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        permissions.check_dir(data_dir, private=True)
        target = data_dir / "run.lock"
        if target.exists() or target.is_symlink():
            permissions.check_file(target, private=True)
        self._fd = os.open(target, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            permissions.check_fd(self._fd, private=True)
        except Exception:
            os.close(self._fd)
            raise

    def acquire(self) -> bool:
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def close(self):
        os.close(self._fd)


def _context(cfg, service_factory, resolver_factory, authority=None) -> apply.Context:
    service = (service_factory or _default_service_factory)(cfg)
    resolver = (resolver_factory or _default_resolver_factory)(cfg)
    return apply.Context(adapter=CalendarAdapter(service, cfg["calendar_id"]), calendar_id=cfg["calendar_id"],
                         resolver=resolver, budgets=cfg["budgets"], authority=authority or build_authority(cfg))


def _void_on_stop(conn, root, authority, now, counts) -> None:
    """A STOP marker not seen before: void every pending request and grant once (no credentials needed)."""
    epoch, new = authority.observe_stop(conn, now)
    if not new:
        return
    for path, request_id in queue.void_incoming(root):
        if protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
            counts["unroutable"] = counts.get("unroutable", 0) + 1
            continue
        doc = queue.load(path)
        record = doc if isinstance(doc, dict) and doc.get("request_id") == request_id else {
            "request_id": request_id, "action_type": "unknown", "params": {}}
        resp = apply._existing(conn, request_id, now) or apply._terminal(
            conn, record, request_id, "refused", "stopped", now)
        queue.write_response(root, request_id, resp)
        counts[resp["status"]] = counts.get(resp["status"], 0) + 1
    authority_mod.void_grants(authority)


class _NoCallAdapter:
    """Used for an item seen under HOLD: no credentials are loaded and no external call can be made. If the HOLD
    lifts in the instant before apply re-checks it, the request fails closed instead of writing."""

    def _refuse(self, *args, **kwargs):
        from .google_adapter import AdapterError
        raise AdapterError("held_no_adapter")

    get = insert = patch = delete = _refuse


def _held_context(cfg, authority) -> apply.Context:
    return apply.Context(adapter=_NoCallAdapter(), calendar_id=cfg["calendar_id"], resolver=None,
                         budgets=cfg["budgets"], authority=authority)


def _area_for(resp) -> str:
    code = resp.get("code")
    return "held" if code == "held" else "voided" if code == "stopped" else "done"


def drain(cfg, *, now, service_factory=None, resolver_factory=None) -> dict | None:
    """Process everything pending once. Returns None when there was nothing to do (no credentials touched)."""
    root = queue.check(cfg["queue_root"])
    authority = build_authority(cfg)
    if not queue.pending(root) and not authority.stop_present():
        queue.prune(root, now)
        return None
    lock = _Lock(cfg["data_dir"])
    try:
        if not lock.acquire():
            return None
        conn = journal.open_journal(cfg["data_dir"])
        try:
            apply.recover(conn, now)
            ctx = None
            counts: dict[str, int] = {}
            _void_on_stop(conn, root, authority, now, counts)
            for path, request_id, _recovered in queue.claim(root):
                if protocol.REQUEST_ID_RE.fullmatch(request_id) is None:
                    queue.discard(root, path)
                    counts["unroutable"] = counts.get("unroutable", 0) + 1
                    continue
                doc = queue.load(path)
                if doc is None or doc.get("request_id") != request_id:
                    record = {"request_id": request_id, "action_type": "unknown", "params": {}}
                    resp = apply._existing(conn, request_id, now) or apply._terminal(
                        conn, record, request_id, "rejected",
                        "schema:unreadable" if doc is None else "schema:request_id", now)
                elif doc.get("action_type") != protocol.UNDO and authority.hold_active():
                    resp = apply.process(conn, _held_context(cfg, authority), doc, now=now)
                else:
                    if ctx is None:
                        ctx = _context(cfg, service_factory, resolver_factory, authority)
                    resp = apply.process(conn, ctx, doc, now=now)
                queue.write_response(root, request_id, resp)
                queue.finish(root, path, _area_for(resp))
                counts[resp["status"]] = counts.get(resp["status"], 0) + 1
            queue.prune(root, now)
            return counts
        finally:
            conn.close()
    finally:
        lock.close()


def undo_cli(cfg, token, *, now, service_factory=None, resolver_factory=None) -> dict:
    lock = _Lock(cfg["data_dir"])
    try:
        if not lock.acquire():
            return {"status": "failed", "code": "busy"}
        conn = journal.open_journal(cfg["data_dir"])
        try:
            apply.recover(conn, now)
            ctx = _context(cfg, service_factory, resolver_factory)
            rid = "cli-undo-" + secrets.token_hex(8)
            return apply.undo(conn, ctx, token, rid=rid, now=now)
        finally:
            conn.close()
    finally:
        lock.close()


def main(argv=None, *, config_path=None, now=None, service_factory=None, resolver_factory=None,
         out=None, err=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    out = out or sys.stdout
    err = err or sys.stderr
    if os.name == "nt":
        print(WINDOWS_MESSAGE, file=err)
        return 2
    try:
        cfg = load_config(config_path)
        current = _now(now)
        if not argv:
            counts = drain(cfg, now=current, service_factory=service_factory, resolver_factory=resolver_factory)
            if counts:
                summary = " ".join(f"{key}={counts[key]}" for key in sorted(counts))
                print(f"ruby-calendar: {summary}", file=out)
            return 0
        if len(argv) == 2 and argv[0] == "undo":
            resp = undo_cli(cfg, argv[1], now=current, service_factory=service_factory,
                            resolver_factory=resolver_factory)
            print(f"ruby-calendar undo: {resp['status']} {resp['code']}", file=out)
            return 0 if resp["status"] == "undone" else 1
        print("usage: ruby_calendar.py [undo <token>]", file=err)
        return 2
    except (ConfigError, queue.QueueUnavailable) as exc:
        print(f"ruby-calendar: {exc if isinstance(exc, ConfigError) else 'queue_unavailable'}", file=err)
        return 2
    except Exception as exc:  # noqa: BLE001 - fixed code only, never payloads
        print(f"ruby-calendar: error:{type(exc).__name__}", file=err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
