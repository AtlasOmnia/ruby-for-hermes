#!/usr/bin/env python3
"""Install and operate the optional ruby-calendar profile. Never starts a service."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sys

REPO = Path(__file__).resolve().parent
PROFILE = "ruby-calendar"
PACKAGE = ("ruby/__init__.py", "ruby/missions/__init__.py", "ruby/missions/permissions.py", "ruby/win_io.py", "ruby/paths.py",
           *("ruby/calendar/" + name + ".py" for name in
             ("__init__", "apply", "authority", "google_adapter", "host", "journal", "protocol", "queue",
              "setup", "titles", "worker")))
ACCESS = ("Google's calendar.app.created scope lets Ruby make her own calendars and change events only on those. "
          "It is not a grant for other calendars. Ruby further restricts writes to this profile's separate calendar "
          "and journalled blocks. Reading a calendar does not grant this access.")
OPS = {"install": (), "upgrade": (), "uninstall": (), "check_google": (), "create": ("zone",),
       "choices": (), "select": ("choice", "zone"), "on": (), "off": (), "remove_all": ("include_changed",),
       "delete_calendar": ()}


def _shared_dir(path: Path, name: str) -> None:
    """A Hermes folder shared with Hermes and other profiles: the one shared check (``check_shared_dir``)."""
    from ruby.missions import permissions as P
    P.check_shared_dir(path, name)


def profile_path(home):
    from ruby.missions import permissions as P
    home = Path(home).expanduser().absolute()
    # A redirected home must never select another profile's credentials or jobs.
    for path in (*reversed(home.parents), home):
        if path.is_symlink():
            raise ValueError("redirected_home")
    P.check_hermes_folders(home)                           # Hermes' shared folders: nobody else can modify them
    p = home / "profiles" / PROFILE
    for path in (p, p / "workspace", p / "scripts"):       # Ruby's own: owner-only
        if path.exists() or path.is_symlink():
            P.check_dir(path, private=True)
    return p


@contextlib.contextmanager
def _cron(p):
    """Hermes' cron store inside Ruby's own profile. Whatever Hermes makes there (``cron/``, ``backups/``, its lock)
    is owner-only whatever the caller's umask: Controls and launchd usually run with 022."""
    old = os.umask(0o077)
    try:
        import rubyctl
        cj = rubyctl.cron_api(p)
        with cj.use_cron_store(p):
            yield cj
    finally:
        os.umask(old)


def _source(rel):
    path = REPO / rel
    if rel == "scripts/ruby_calendar.py" and not path.exists():
        path = REPO / "ruby_calendar.py"  # installed Ruby's optional-profile payload
    return path


def _copy(p):
    from ruby.missions import permissions as P
    hashes = {}
    for rel in (*PACKAGE, "scripts/ruby_calendar.py"):
        dest = p / "scripts" / ("ruby_calendar.py" if rel.startswith("scripts/") else rel)
        missing, parent = [], dest.parent
        while not parent.exists():
            missing.append(parent)
            parent = parent.parent
        for directory in reversed(missing):
            P.make_private_dir(directory)
        P.check_dir(dest.parent, private=True)
        if dest.exists() or dest.is_symlink():
            P.check_file(dest, private=True)
        shutil.copyfile(_source(rel), dest)
        dest.chmod(0o600)
        hashes[str(dest.relative_to(p))] = hashlib.sha256(dest.read_bytes()).hexdigest()
    return hashes


def install(home):
    """New profile only. No task credentials, model, agent, launch job or permission prompt."""
    from ruby.missions import permissions as P
    from ruby.calendar import queue, setup
    p = profile_path(home)
    if p.exists() or p.is_symlink():
        raise ValueError("calendar_profile_exists")
    state = p.parent.parent / "state"
    if not state.exists():
        P.make_private_dir(state)
    _shared_dir(state, "state")                 # Hermes' shared folder; the queue inside is Ruby's, owner-only
    queue.ensure(state / "ruby-requests")       # created 0700; its folders are set 0700 (unchanged)
    if not p.parent.exists():
        P.make_private_dir(p.parent)
    P.make_private_dir(p)
    for name in ("scripts", "workspace"):
        P.make_private_dir(p / name)
    hashes = _copy(p)
    (p / "config.yaml").write_text("# No-agent calendar worker; no task tokens.\ntoolsets: []\n", encoding="utf-8")
    (p / "config.yaml").chmod(0o600)
    import rubyctl
    job = {"key": "poll", "name": "[ruby-calendar] Poll", "schedule": "* 8-22 * * *",
           "script": "ruby_calendar.py", "enabled_toolsets": [], "deliver": "local", "no_agent": True}
    with _cron(p) as cj:
        record = rubyctl._create_job(cj, job, "local", paused=True)
    setup.save(p / "workspace" / "calendar-manifest.json", {"files": hashes, "job_id": record["id"]})
    return p


def verify(home, *, upgrading=False):
    from ruby.calendar import setup
    p = profile_path(home)
    manifest = setup.read(p / "workspace" / "calendar-manifest.json")
    expected = {"scripts/" + rel for rel in PACKAGE} | {"scripts/ruby_calendar.py"}
    recorded = set(manifest["files"])
    previous = expected - {"scripts/ruby/paths.py"}  # the exact round-one package closure
    if recorded != expected and not (upgrading and recorded == previous):
        raise ValueError("installed_file_set_changed")
    from ruby.missions import permissions as P
    for rel, digest in manifest["files"].items():
        path = p / rel
        P.check_dir(path.parent, private=True)
        P.check_file(path, private=True)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("installed_file_changed")
    with _cron(p) as cj:
        job = cj.get_job(manifest["job_id"])
    if not job or job.get("name") != "[ruby-calendar] Poll" or job.get("script") != "ruby_calendar.py":
        raise ValueError("calendar_job_changed")
    if job.get("no_agent") is not True or job.get("enabled_toolsets") != [] or job.get("deliver") != "local":
        raise ValueError("calendar_job_changed")
    return {"installed": True, "job_id": manifest["job_id"], "enabled": bool(job.get("enabled")),
            **setup.status(p / "workspace")}


def upgrade(home):
    """Refuse local edits; replace only manifest-listed code, retaining settings, choice, credentials and job state."""
    from ruby.calendar import setup
    verify(home, upgrading=True)
    p = profile_path(home)
    manifest = setup.read(p / "workspace" / "calendar-manifest.json")
    setup.save(p / "workspace" / "calendar-manifest.json", {**manifest, "files": _copy(p)})
    return verify(home)


def poll(home, on):
    from ruby.calendar import worker
    report = verify(home)
    p = profile_path(home)
    if on:
        worker.load_config(p / "workspace" / "calendar.json")
        from ruby.calendar import setup
        receipt = setup.read(p / "workspace" / "google-checked.json")
        if receipt != {"scope": "calendar.app.created", "verified": True}:
            raise ValueError("google_sign_in_not_checked")
    with _cron(p) as cj:
        (cj.resume_job if on else cj.pause_job)(report["job_id"])
        live = cj.get_job(report["job_id"])
    if bool(live.get("enabled")) != on:
        raise ValueError("calendar_job_unconfirmed")
    return {"enabled": on}


def uninstall(home):
    """Remove the job and installed files, never contact Google. Keep recovery material in a private archive."""
    from ruby.calendar import setup
    from ruby.missions import permissions as P
    p = profile_path(home)
    manifest = setup.read(p / "workspace" / "calendar-manifest.json")
    with _cron(p) as cj:
        cj.remove_job(manifest["job_id"])
        if cj.get_job(manifest["job_id"]) is not None:
            raise ValueError("calendar_job_unconfirmed")
    P.check_tree(p)
    archive = p.parent.parent / "calendar-archive"
    if not archive.exists():
        P.make_private_dir(archive)
    P.check_dir(archive, private=True)
    import secrets
    target = archive / ("removed-" + secrets.token_hex(8))
    # Preserve the creation journal and OAuth files for recovery without opening any credential.
    from ruby import win_io
    win_io.replace(p, target)
    shutil.rmtree(target / "scripts")
    return {"uninstalled": not p.exists(), "calendar_deleted": False,
            "message": "Profile and poll job removed. Google calendar unchanged. Recovery files kept in calendar-archive."}


def state(home):
    from ruby.calendar import setup, worker
    if os.name == "nt":
        return {"kind": "calendar", "installed": False, "enabled": False, "supported": False,
                "state": "unsupported", "message": worker.WINDOWS_MESSAGE, "access": ACCESS,
                "choices": [], "revision": "windows-unsupported"}
    from ruby.missions import permissions as P
    try:
        p = profile_path(home)
    except P.SharedFolderUnsafe as exc:
        return _unsafe_view(exc)
    out = {"kind": "calendar", "installed": p.exists(), "enabled": False, "access": ACCESS,
           "state": "not_installed", "message": "Optional Ruby calendar profile is not installed.", "choices": []}
    if p.exists():
        try:
            out.update({k: v for k, v in verify(home).items() if k != "job_id"})
        except Exception:
            out.update(state="unknown", message="Ruby calendar setup could not be checked; no changes are allowed.")
    out["oauth_command"] = " ".join(shlex.quote(str(x)) for x in
        (sys.executable, REPO / "calendarctl.py", "--home", p.parent.parent, "oauth", "--", "--client-secret")) + ' "$GOOGLE_CLIENT_SECRET"'
    out["oauth_next"] = "Follow the terminal's sign-in steps, then press Check Google sign-in. Never paste a code or secret here."
    # No token/secret is read or fingerprinted. Only setup and job state take part in this review.
    out["revision"] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()
    return out


def _unsafe_view(exc) -> dict:
    """The page's plain refusal when a shared Hermes folder can be changed by others: it names the folder and how
    to fix it, offers no action, and changes nothing."""
    what = {"home": "Hermes folder", "profiles": "Hermes profiles folder", "state": "Hermes state folder"}[exc.name]
    out = {"kind": "calendar", "installed": False, "enabled": False, "supported": False, "state": "unsafe_folder",
           "folder": exc.name, "access": ACCESS, "choices": [],
           "message": (f"Ruby calendar setup is off because your {what} ({exc.path}) can be changed by other users of "
                       "this Mac. Make it writable only by you (for example: chmod go-w on that folder), then reload "
                       "this page. Ruby changed nothing.")}
    out["revision"] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()
    return out


@contextlib.contextmanager
def _google_profile(home):
    p = profile_path(home)
    previous = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(p)
    try:
        yield p
    finally:
        if previous is None:
            os.environ.pop("HERMES_HOME", None)
        else:
            os.environ["HERMES_HOME"] = previous


@contextlib.contextmanager
def cleanup_context(home):
    from ruby.calendar import worker, journal
    with _google_profile(home) as p:
        cfg = worker.load_config(p / "workspace" / "calendar.json")
        lock = worker._Lock(cfg["data_dir"])
        try:
            if not lock.acquire():
                raise ValueError("busy")
            conn = journal.open_journal(cfg["data_dir"])
            try:
                worker.apply.recover(conn, worker._now())
                yield conn, worker._context(cfg, None, None)
            finally:
                conn.close()
        finally:
            lock.close()


def preview(home, op):
    _validate_op(op)
    view = state(home)
    messages = {"install": "Install a separate, optional calendar profile with its poll job off.",
                "upgrade": "Replace calendar worker code; keep settings, calendar choice and poll state.",
                "uninstall": "Remove the calendar profile code and poll job. Keep the Google calendar; archive recovery files.",
                "check_google": "Check the terminal sign-in for exactly app-created calendar access.",
                "create": "Make a separate Ruby calendar with the Google access described below.",
                "choices": "Read the name of this profile's verified Ruby-created calendar.",
                "select": "Choose this named Ruby calendar for future accepted plans. Nothing is added now.",
                "on": "Turn the poll job on. Every block still needs your exact go reply.",
                "off": "Turn the poll job off. Existing Google calendar events are unchanged.",
                "delete_calendar": "Delete only this profile's Ruby-created calendar, and only if a fresh read finds it empty."}
    review = {"revision": view["revision"], "message": messages.get(op["action"], view["message"]), "access": ACCESS}
    if op["action"] == "remove_all":
        from ruby.calendar import setup
        with cleanup_context(home) as (conn, ctx):
            review.update(setup.cleanup_preview(conn, ctx))
        review["message"] = (f"Remove {len(review['ready'])} unchanged Ruby blocks, past and future. "
                             f"{len(review['changed'])} edited or uncertain Ruby blocks need a second explicit choice. "
                             f"{review['left']} not provably Ruby's will be left; {review['unknown']} could not be checked.")
    return review


def _validate_op(op):
    if (not isinstance(op, dict) or not isinstance(op.get("action"), str)
            or op["action"] not in OPS or set(op) != {"action", *OPS[op["action"]]}):
        raise ValueError("invalid:field")
    if "zone" in op:
        from zoneinfo import ZoneInfo
        if not isinstance(op["zone"], str) or len(op["zone"]) > 64:
            raise ValueError("invalid:zone")
        ZoneInfo(op["zone"])
    if "choice" in op and (type(op["choice"]) is not int or op["choice"] != 1):
        raise ValueError("calendar_choice")
    if "include_changed" in op and type(op["include_changed"]) is not bool:
        raise ValueError("invalid:field")


def _sources(home):
    """The existing private reply binding, not an identity supplied by a page or a model."""
    from ruby import sender, issuer
    creds = sender.load_credentials(Path(home) / "profiles" / "ruby")
    if creds.channel == "imessage":
        return [{"chat_id": issuer._pointer(creds.chat_id), "user_id": issuer._pointer(creds.imsg.allowed_sender)}]
    if creds.channel == "telegram" and creds.chat_id.isdecimal() and int(creds.chat_id) > 0:
        return [{"chat_id": creds.chat_id, "user_id": creds.chat_id}]
    raise ValueError("private_reply_binding_required")


def perform(home, op, *, expected=None):
    _validate_op(op)
    from ruby.calendar import setup, worker, host
    if os.name == "nt":
        raise ValueError(worker.WINDOWS_MESSAGE)
    action = op["action"]
    if expected is not None and action != "remove_all" and expected != state(home)["revision"]:
        raise ValueError("setup_changed_review_again")
    if action == "install":
        install(home)
        return state(home)
    if action == "upgrade":
        upgrade(home)
        return state(home)
    if action == "uninstall":
        return uninstall(home)
    if action in ("on", "off"):
        return poll(home, action == "on")
    with _google_profile(home) as p:
        ws = p / "workspace"
        if action == "check_google":
            host.service()  # requires the exact narrow scope; nothing credential-shaped is returned
            setup.save(ws / "google-checked.json", {"scope": "calendar.app.created", "verified": True})
            return {"checked": True, "message": "Google sign-in checked: only app-created calendar access."}
        if action == "create":
            return setup.create(ws, host.service(), zone=op["zone"], allow=True)
        if action == "choices":
            return {"choices": setup.choices(ws, host.service())}
        if action == "select":
            ruby = p.parent / "ruby" / "workspace"
            cid = setup.select(ws, host.service(), choice=op["choice"], ruby_workspace=ruby,
                               queue_root=p.parent.parent / "state" / "ruby-requests", sources=_sources(home),
                               zone=op["zone"], allow=True)
            from ruby.dayplan import driver
            driver.set_calendar(ruby, cid, by="calendar-setup", now=worker._now())
            return {"selected": True, "message": "Ruby calendar selected. Nothing is added until your exact go reply."}
        if action == "delete_calendar":
            # Stop future polls, then share the worker lock so no running poll can insert after the empty check.
            poll(home, False)
            cfg_path = ws / "calendar.json"
            data_dir = worker.load_config(cfg_path)["data_dir"] if cfg_path.exists() else ws / "journal"
            lock = worker._Lock(data_dir)
            try:
                if not lock.acquire():
                    raise ValueError("busy")
                owned = setup.read(ws / "owned-calendar.json")
                result = setup.delete_empty_calendar(ws, host.service(), allow=True)
                from ruby.dayplan import driver
                driver.clear_calendar(p.parent / "ruby" / "workspace", owned["calendar_id"],
                                      by="calendar-remove", now=worker._now())
                return result
            finally:
                lock.close()
    if action == "remove_all":
        with cleanup_context(home) as (conn, ctx):
            result = setup.remove_all(conn, ctx, now=worker._now(), include_changed=op["include_changed"], expected=expected)
            try:
                service = ctx.adapter._service
                ws = profile_path(home) / "workspace"
                setup.choices(ws, service)
                page = service.events().list(calendarId=ctx.calendar_id, maxResults=1, showDeleted=False).execute()
                empty = not page.get("items") and not page.get("nextPageToken")
            except Exception:
                empty = False
            return {**result, "can_delete": empty and not result["unconfirmed"]}
    raise ValueError("invalid:action")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--home", "--hermes-home", type=Path, default=None)
    sub = parser.add_subparsers(dest="op", required=True)
    for verb in ("install", "upgrade", "uninstall", "verify", "status", "run", "on", "off", "check-google", "list"):
        sub.add_parser(verb)
    oauth = sub.add_parser("oauth", help="Terminal only; never paste credentials into Controls")
    oauth.add_argument("args", nargs=argparse.REMAINDER)
    for verb in ("create", "select"):
        command = sub.add_parser(verb)
        command.add_argument("--zone", default="UTC")
        command.add_argument("--allow-google-calendar-write", action="store_true")
        if verb == "select":
            command.add_argument("choice", type=int, choices=[1])
            command.add_argument("--chat-id")
            command.add_argument("--user-id")
    cleanup = sub.add_parser("remove-all")
    cleanup.add_argument("--confirm-remove-ruby-blocks", action="store_true")
    cleanup.add_argument("--confirm-count", type=int)
    cleanup.add_argument("--revision")
    cleanup.add_argument("--include-edited-ruby-blocks", action="store_true")
    deletion = sub.add_parser("delete-calendar")
    deletion.add_argument("--confirm-empty-ruby-calendar", action="store_true")
    undo = sub.add_parser("undo")
    undo.add_argument("token")
    args = parser.parse_args(argv)
    try:
        from ruby.calendar import worker
        if os.name == "nt":
            print(worker.WINDOWS_MESSAGE, file=sys.stderr)
            return 2
        import rubyctl
        from ruby.calendar import setup, host
        home = args.home or rubyctl.default_hermes_home()
        profile_path(home)
        if args.op == "status":
            print(json.dumps(state(home), sort_keys=True))
        elif args.op == "verify":
            print(json.dumps(verify(home), sort_keys=True))
        elif args.op == "oauth":
            with _google_profile(home):
                rest = args.args[1:] if args.args[:1] == ["--"] else args.args
                return host.oauth(rest)
        elif args.op in ("run", "undo"):
            with _google_profile(home) as p:
                return worker.main([] if args.op == "run" else ["undo", args.token], config_path=p / "workspace" / "calendar.json")
        elif args.op == "remove-all":
            op = {"action": "remove_all", "include_changed": args.include_edited_ruby_blocks}
            view = preview(home, op)
            print(json.dumps(view, sort_keys=True))
            if not args.confirm_remove_ruby_blocks:
                print("Review the count above, then repeat with --confirm-remove-ruby-blocks --confirm-count N --revision REV. Edited blocks require --include-edited-ruby-blocks too.")
                return 0
            if args.confirm_count != view["count"] or args.revision != view["revision"]:
                raise ValueError("cleanup_changed_review_again")
            result = perform(home, op, expected=view["revision"])
            print(json.dumps(result, sort_keys=True))
            if result.get("can_delete"):
                print("The Ruby-created calendar is empty. To delete it: delete-calendar --confirm-empty-ruby-calendar.")
            return 1 if result["unconfirmed"] or result["refused"] else 0
        else:
            action = {"check-google": "check_google", "list": "choices", "delete-calendar": "delete_calendar"}.get(args.op, args.op)
            if action in ("create", "select") and not args.allow_google_calendar_write:
                raise ValueError("write_permission_required")
            if action == "delete_calendar" and not args.confirm_empty_ruby_calendar:
                raise ValueError("calendar_delete_confirmation_required")
            op = {"action": action}
            if action in ("create", "select"):
                op["zone"] = args.zone
            if action == "select":
                op["choice"] = args.choice
                if args.chat_id or args.user_id:
                    if not (args.chat_id and args.user_id):
                        raise ValueError("private_reply_binding_required")
                    with _google_profile(home) as p:
                        cid = setup.select(p / "workspace", host.service(), choice=args.choice,
                            ruby_workspace=p.parent / "ruby" / "workspace", queue_root=p.parent.parent / "state" / "ruby-requests",
                            sources=[{"chat_id": args.chat_id, "user_id": args.user_id}], zone=args.zone, allow=True)
                        from ruby.dayplan import driver
                        driver.set_calendar(p.parent / "ruby" / "workspace", cid, by="calendar-setup", now=worker._now())
                    print("Ruby calendar selected. Nothing is added until your exact go reply.")
                    return 0
            print(json.dumps(perform(home, op), sort_keys=True))
        return 0
    except Exception as exc:
        # Fixed codes only, never an arbitrary provider error, token or path.
        code = str(exc) if isinstance(exc, ValueError) and (str(exc) in ("redirected_home",) or
               all(c.isalnum() or c in "_:" for c in str(exc))) else type(exc).__name__
        print("ruby-calendar: " + code, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
