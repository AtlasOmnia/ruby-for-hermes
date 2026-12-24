"""Use Hermes' Google Workspace client and OAuth flow, isolated to ruby-calendar.

Only calendar.app.created is requested; there is no broad-scope fallback. The
installed Google skill's default is broader, so its SCOPES are narrowed in memory
before its own OAuth flow runs. No token is copied from any other profile.
"""
from __future__ import annotations

import contextlib
import importlib.util
import os
from pathlib import Path
import sys

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"


def load(name):
    home = Path(os.environ.get("HERMES_HOME", ""))
    if not home.is_absolute() or home.name != "ruby-calendar":
        raise ValueError("calendar_profile_required")
    agent = Path(os.environ.get("HERMES_AGENT_DIR", ""))
    if not agent.is_absolute():
        raise ValueError("hermes_agent_required")
    sys.path.insert(0, str(agent))
    from ..paths import attach_hermes_packages
    if not attach_hermes_packages(agent):
        raise ValueError("hermes_google_interpreter_mismatch")
    scripts = agent / "optional-skills" / "productivity" / "google-workspace" / "scripts"
    path = scripts / (name + ".py")
    if not path.is_file():
        raise ValueError("hermes_google_skill_missing")
    sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location("ruby_calendar_google_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SCOPES = [SCOPE]
    return module


def service():
    # The host owns credential refresh/storage and its Google optional dependencies.
    # Keep host diagnostics off the machine-readable worker result stream.
    with contextlib.redirect_stdout(sys.stderr):
        api = load("google_api")
        try:
            credentials = api.get_credentials()
        except SystemExit:
            raise ValueError("google_sign_in_required") from None
        scopes = set(credentials.granted_scopes or credentials.scopes or ())
        if scopes != {SCOPE}:
            raise ValueError("calendar_narrow_scope_required")
        # Use Hermes' own builder, not a second OAuth implementation.
        # Pin the checked credentials for this service build; do not reload a different scope.
        api.get_credentials = lambda: credentials
        return api.build_service("calendar", "v3")


def oauth(argv):
    setup = load("setup")
    old = sys.argv
    try:
        sys.argv = ["google-workspace/setup.py", *argv]
        return setup.main()
    finally:
        sys.argv = old
