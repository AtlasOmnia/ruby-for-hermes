"""ruby_model — Hermes plugin (opt-in) that gives Ruby's scheduled tick the Hermes model access Hermes owns.

One supported extension point, nothing else (no tools, hooks, chat commands, platform actions or Hermes core edits):

- ``ctx.register_cli_command("ruby-model", ...)``: ``hermes ruby-model tick`` runs one Ruby tick in this process with
  ``ctx.llm`` (``agent.plugin_llm.PluginLlm``, which Hermes binds to this plugin's id and to the trust policy under
  ``plugins.entries.ruby_model.llm``) and ``ctx.profile_name``, through the installed package's
  ``ruby.hermes_host.serve``. The ``[ruby] Tick`` no-agent cron script reaches it through Hermes' own CLI entry point
  (``ruby.hermes_host._delegate``) when a model choice is saved. ``hermes ruby-model dream`` runs one overnight fire
  the same way (``ruby.hermes_host.serve_dream``), only after the user gave the dream its own permission in Ruby.

The command exists only while the user has enabled the plugin for the profile (``plugins.enabled``) and Hermes loads
plugins in-process (with ``plugins.isolation: host`` Hermes skips ``register_cli_command``). Without it the tick runs
with no model capability and refuses the saved model choice (``host_capability_missing``).

The Ruby package is the profile's installed ``<HERMES_HOME>/scripts/ruby`` (never a path from the environment or a
setting). ``register`` only registers the command: nothing is imported, read or called until it runs.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

PLUGIN = "ruby_model"
COMMAND = "ruby-model"


def _setup(parser) -> None:
    sub = parser.add_subparsers(dest="ruby_model_action")
    sub.add_parser("tick", help="Run one Ruby tick with the model chosen in Ruby (prints nothing)")
    sub.add_parser("dream", help="Run one overnight dream fire with that model, if you allowed it (prints nothing)")


def _host_module(home: Path):
    """``ruby.hermes_host`` of the profile's installed package; ``None`` when it is not installed there, or when this
    process already imported a ``ruby`` package from anywhere else."""
    pkg = (home / "scripts" / "ruby").resolve()
    if not (pkg / "hermes_host.py").is_file():
        return None
    loaded = sys.modules.get("ruby")
    if loaded is None:
        sys.path.insert(0, str(pkg.parent))
        loaded = importlib.import_module("ruby")
    if Path(getattr(loaded, "__file__", "") or "").resolve().parent != pkg:
        return None
    return importlib.import_module("ruby.hermes_host")


def _run(ctx, args) -> int:
    entry = {"tick": "serve", "dream": "serve_dream"}.get(getattr(args, "ruby_model_action", None))
    if entry is None or ctx.plugin_id != PLUGIN:
        print("usage: hermes ruby-model tick|dream", file=sys.stderr)
        return 2
    from hermes_constants import get_hermes_home
    hh = _host_module(Path(get_hermes_home()))
    if hh is None or not callable(getattr(hh, entry, None)):
        print("ruby-model: Ruby is not installed in this Hermes profile", file=sys.stderr)
        return 1
    return getattr(hh, entry)(ctx.llm, profile=ctx.profile_name)


def register(ctx) -> None:
    ctx.register_cli_command(COMMAND, "Ruby: run one tick or overnight fire with the model chosen in Ruby", _setup,
                             lambda args: _run(ctx, args),
                             description="Ruby's scheduled tick with Hermes-owned model access (ctx.llm).")
