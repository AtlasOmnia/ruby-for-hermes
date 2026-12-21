"""Owner setup for existing Hermes connections. Never calls a provider or starts a job."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from . import almanac_setup, google_brief, paths, provider_setup as setup
from .collectors import config, hosted_read
from .missions import permissions

SOURCES = {"gmail": "mail", "todoist": "todoist"}
OFF_ONLY = {"calendar": "calendar"}   # a hosted Google Calendar is set up by hand; this command only turns it off
LABELS = {"mail": "Gmail", "calendar": "Google Calendar", "todoist": "Todoist"}
GOOGLE_HELP = "docs/CONNECTORS.md#if-google-reads-fail-with-data_use_restricted"
GOOGLE_REFUSED = (
    "Google through Hermes: if checks report data_use_restricted, Hermes marked this account's results no-training.",
    "Ruby's ordinary Gmail and Google Calendar readers refuse them by design, and a refused calendar holds every "
    "scheduled check.",
    "Turn them off with: python -m ruby.integrations disable gmail | python -m ruby.integrations disable calendar",
    f"For counts only, use the private Google brief instead: {GOOGLE_HELP}",
)


class Refused(ValueError):
    pass


def workspace():
    hosted_read._profile()
    home = Path(os.environ["HERMES_HOME"])
    data = home / "workspace"
    if (home.parts[-2:] != ("profiles", "ruby") or home.resolve(strict=True) != home
            or data != paths.data_dir() or data.resolve(strict=True) != data):
        raise Refused("Use the absolute profiles/ruby home and its own workspace.")
    setup._check_workspace(data)
    return data


def status(data):
    _, cfg, held, _ = almanac_setup._read(data)
    tasks = setup.ticktick_present(data) or "tasks" in setup.load(data)
    print("Ruby reader settings only — no account or delivery checks.")
    for key, label in LABELS.items():
        section = cfg.get(key)
        state = "not configured"
        if section is not None:
            state = "enabled" if config.enabled(cfg, key) else "disabled"
            if section.get("provider") != "hermes":
                state = "different reader configured"
        if key in held:
            state = "held"
        elif key == "todoist" and tasks:
            state = "another task provider selected"
        if key == "calendar" and section is not None and section.get("provider") != "hermes":
            continue   # an Almanac calendar is reported on the Almanac card, not here
        print(f"{label}: {state}")
    print("Apple Reminders (Mac):", "held" if "reminders" in held else
          "enabled in settings" if config.enabled(cfg, "reminders") else "not enabled")
    print("Choose a channel or set up Mac reminders in Ruby Controls -> Setup -> Connections.")
    print("For notice destinations run: python rubyctl.py notices status")
    print("For hosted readers: python -m ruby.integrations gmail|todoist ALIAS personal|business|work")
    print("For Gmail counts without saving a reader: see docs/CONNECTORS.md (private foreground check).")
    if any(cfg.get(key, {}).get("provider") == "hermes" and config.enabled(cfg, key) and key not in held
           for key in ("mail", "calendar")):
        for line in GOOGLE_REFUSED:
            print(line)


def plan(data, args):
    doc, cfg, held, revision = almanac_setup._read(data)
    disabling = args[0] == "disable"
    if disabling and len(args) == 2 and (args[1] in SOURCES or args[1] in OFF_ONLY):
        key = SOURCES.get(args[1]) or OFF_ONLY[args[1]]
        if cfg.get(key, {}).get("provider") != "hermes" or not config.enabled(cfg, key):
            raise Refused("No enabled hosted reader of that type.")
        doc[key]["enabled"] = False
    elif len(args) == 3 and args[0] in SOURCES:
        name, alias, lane = args
        key = SOURCES[name]
        if lane not in ("personal", "business", "work"):
            raise Refused("Choose personal, business or work for the whole account.")
        if key in held or doc.get("firewall", {}).get("environment", "production") != "production":
            raise Refused("This reader is held or the workspace is not for production inputs.")
        if key == "todoist" and (setup.ticktick_present(data) or "tasks" in setup.load(data) or
                                 (config.enabled(cfg, "reminders") and "reminders" not in held)):
            raise Refused("Another task reader is selected. Review Connections first.")
        section = {"provider": "hermes", "account": alias, "connector_lane": lane, "enabled": True}
        if key in doc:
            existing = doc[key]
            if existing.get("enabled") is not False or any(
                    existing.get(field) != section[field] for field in ("provider", "account", "connector_lane")):
                raise Refused("Reader already configured. No replacement; review collectors.json.")
            existing["enabled"] = True
        else:
            doc[key] = section
        config.parse(doc)
        if google_brief._is_profile(data, alias):
            raise Refused("Use a connector alias, not a profile name.")
    else:
        raise Refused("Use gmail|todoist ALIAS LANE or disable gmail|calendar|todoist.")
    body = (json.dumps(doc, indent=2, allow_nan=False) + "\n").encode()
    if len(body) > config.MAX_SETTINGS:
        raise Refused("Settings too large.")
    config.parse(config.decode(body))
    identity = json.dumps(["hosted-reader/v1", str(data), revision, args]).encode()
    return key, body, hashlib.sha256(identity).hexdigest()[:20]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("choice", nargs="*", help="gmail|todoist ALIAS LANE, or disable gmail|calendar|todoist")
    parser.add_argument("--confirm")
    a = parser.parse_args(argv)
    try:
        data = workspace()
        if not a.choice and a.confirm is None:
            status(data)
            return 0
        with setup._Locked(data):
            key, body, code = plan(data, a.choice)
            if a.confirm is None:
                if a.choice[0] == "disable":
                    print(f"Disable Ruby’s {LABELS[key]} reader only. Keeps saved data, grants and other readers.")
                else:
                    what = "unread inbox metadata including subjects" if key == "mail" else "tasks including titles"
                    print(f"Enable {LABELS[key]} via Hermes: {a.choice[1]}, entire account as {a.choice[2]}.")
                    print(f"Scheduled runs can read {what}, even in practice. Existing processing and delivery rules apply.")
                    print("Use only a trusted profile. Provider costs may apply.")
                    if key == "mail":
                        print("If its reads report data_use_restricted (a no-training label), this reader cannot "
                              f"be used for the account: {GOOGLE_HELP}")
                print("Repeat the same command with --confirm", code)
                return 0
            if a.confirm != code or workspace() != data or plan(data, a.choice) != (key, body, code):
                raise Refused("Choice or settings changed. Preview again.")
            setup._write_bytes(data, config.FILE_NAME, body)
            if permissions.read_private_file(config.path(data), limit=config.MAX_SETTINGS) != body:
                raise Refused("Could not verify settings. Inspect before retrying.")
            print(f"{LABELS[key]} settings saved. Account access not tested.")
            return 0
    except Refused as exc:
        print(str(exc))
    except (ValueError, OSError, RuntimeError, TypeError, AttributeError, OverflowError,
            permissions.UnsafeStorage, hosted_read.CollectorError):
        print("Cannot verify the Ruby workspace, settings or account alias. Check HERMES_HOME and collectors.json.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
