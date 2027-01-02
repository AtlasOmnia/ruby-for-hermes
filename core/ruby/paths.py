"""Runtime paths and config.

Data dir precedence: ``RUBY_DATA`` (tests) > ``$HERMES_HOME/workspace`` > ``~/.hermes/profiles/ruby/workspace``.
Under Hermes cron the tick runs in the ``ruby`` profile, so ``HERMES_HOME`` is the profile home
(``<root>/profiles/ruby``) and the data dir is ``<root>/profiles/ruby/workspace``. The profile home (where the
profile's ``.env`` lives) is always the data dir's parent.

Mode (S5; practice by default). A **fresh** ``rubyctl install`` writes ``config.json`` itself
(:func:`install_config`): ``shadow`` (practice), stamped ``mode_set_by: install-default`` plus ``installed_on``
(local date, drives the first-day guard); only the explicit ``install --live`` opt-in writes ``pilot`` at the
``week1`` ramp (``install --shadow`` states the default explicitly). An existing
``config.json`` is never rewritten by install or upgrade, and a data dir with **no** ``config.json`` (a legacy install)
still loads as ``shadow`` — nobody's mode is flipped silently. ``pilot`` is accepted only when ``config.json`` carries
the stamp written by rubyctl (:func:`set_mode` / :func:`install_config`: ``mode_set_by`` / ``mode_set_at`` /
``mode_set_via``); every switch is also appended to ``mode-history.jsonl``. The ``RUBY_MODE`` env override can only
*downgrade* to shadow. Automatic safety switches (``ruby.safety``) go through :func:`set_mode` too.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

from . import win_io

MODES = ("shadow", "pilot")
RAMPS = ("week1", "ceiling")
DEFAULT_CONFIG = {"mode": "shadow", "ramp": "week1"}  # no config.json at all (legacy install): practice mode
# What a fresh `rubyctl install` writes: practice (shadow) mode. Live (pilot at the week-1 ramp) is an explicit opt-in
# (`rubyctl install --live`, or `rubyctl mode pilot` later); nothing is ever sent before that choice.
INSTALL_DEFAULT = {"mode": "shadow", "ramp": "week1"}
INSTALL_LIVE = {"mode": "pilot", "ramp": "week1"}
INSTALL_DEFAULT_BY = "install-default"
INSTALL_SHADOW_BY = "install --shadow"
INSTALL_LIVE_BY = "install --live"

DB_NAME = "ruby.db"
# Names sufficient for workspace privacy tightening. The generic name spaces is not
# proof of ownership: rubyctl checks the actual store separately before archive.
STATE_NAMES = ("context", "ruby.db", "ruby.db-wal", "ruby.db-shm", "metrics", "HOLD", "GPU_LEASE", "config.json", "collectors.json",
               "scan.json", "router.json", "proactive-model.json", "judge.json", "digest.json", "asks.json", "dream.json",
               "mode-history.jsonl", "bench", "ideas", "mission_job", "missions", "mission_authority", "manifest.json",
               "upgrade-backups", "providers.json", "channels", "messages-disconnected", "reminders-disconnected", "todoist-disconnected", "router-switch.json",
               "native-notices.json", "native-notices.lock", "ticktick.json",
               "host-relay.json", "host-relay.sqlite3", "host-relay.sqlite3-journal",
               "hermes-model-consent.json", "hermes-model-consent.json.lock", "hermes-model-consent.json.tmp",
               "hermes-dream-consent.json", "hermes-dream-consent.json.lock", "hermes-dream-consent.json.tmp",
               "hermes-model-ledger.json", "hermes-model-ledger.json.lock", "hermes-model-ledger.json.tmp")
# Files earlier versions wrote that current code no longer reads; uninstall still archives them when present
# (0.12.0's optional behaviour config ``acting.json``, removed in 0.12.1).
LEGACY_STATE_NAMES = ("acting.json",)
MODE_STAMP = ("mode_set_by", "mode_set_at", "mode_set_via")


class ConfigError(ValueError):
    pass


def data_dir() -> Path:
    env = os.environ.get("RUBY_DATA")
    if env:
        return Path(env).expanduser()
    home = os.environ.get("HERMES_HOME")
    if home:
        return Path(home).expanduser() / "workspace"
    return Path.home() / ".hermes" / "profiles" / "ruby" / "workspace"


def profile_home(d: Path | None = None) -> Path:
    """The Hermes profile home that owns the data dir (its ``.env`` holds the bot token)."""
    return Path(d if d is not None else data_dir()).expanduser().parent


def _platform() -> str:
    return sys.platform


def _module_dir() -> Path | None:
    """The folder of an importable ``hermes_constants`` (found, never imported here), or None."""
    try:
        spec = importlib.util.find_spec("hermes_constants")
    except Exception:  # noqa: BLE001 -- a foreign import finder may raise anything
        return None
    return Path(spec.origin).parent if spec is not None and spec.has_location and spec.origin else None


def _is_agent_dir(p: Path | None) -> bool:
    try:
        return p is not None and p.is_absolute() and (p / "hermes_constants.py").is_file()
    except OSError:      # a folder this account may not look into
        return False


def hermes_agent_dir() -> Path:
    """The installed Hermes, whose own code the hosted readers, TickTick and the Ideas engine import.

    ``HERMES_AGENT_DIR`` when set, always. Else the first of these that holds ``hermes_constants.py``: ``hermes-agent``
    in the platform's default Hermes home (Windows ``%LOCALAPPDATA%\\hermes``, elsewhere ``~/.hermes``; with
    ``HERMES_DATA_DIR_SUFFIX`` first, then without); ``hermes-agent`` in the root of the profile ``HERMES_HOME`` names;
    on Linux the checkout around the running Python (the container: ``/opt/hermes/.venv``), as rubyctl does; an
    importable ``hermes_constants``. With none of them, the default folder: the caller's own check then reports Hermes
    as unavailable."""
    env = os.environ.get("HERMES_AGENT_DIR", "").strip()
    if env:
        return Path(env)
    if _platform() == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        base, name = (Path(local) if local else Path.home() / "AppData" / "Local"), "hermes"
    else:
        base, name = Path.home(), ".hermes"
    usual = base / name / "hermes-agent"
    found = [base / (name + os.environ.get("HERMES_DATA_DIR_SUFFIX", "")) / "hermes-agent", usual]
    home = os.environ.get("HERMES_HOME", "").strip()
    if home and Path(home).expanduser().parent.name == "profiles":
        found.append(Path(home).expanduser().parent.parent / "hermes-agent")
    if _platform() == "linux":
        found.append(Path(sys.prefix).parent)
    for p in found:
        if _is_agent_dir(p):
            return p
    p = _module_dir()
    return p if _is_agent_dir(p) else usual


_ATTACHED: list = []


def attach_hermes_packages(agent: Path) -> bool:
    """Give a bare interpreter (``sys.prefix == sys.base_prefix``) the packages Hermes needs; it carries none itself.
    Attaches the dependency environment Hermes selected for this checkout (``pm.environments.selected_venv``, the one
    its cron runs profile scripts on) the way Hermes' own ``pm/_venv_entry.py`` does: ``site.addsitedir`` of its
    site-packages, and only when that environment's Python version is this interpreter's (never mix compiled
    extensions; False then). A venv interpreter (the Hermes venv, a test environment) is used as it is. ``agent`` must
    already be on ``sys.path``. Kept here because this module needs no time zone data: Windows has none of its own, so
    modules that load a zone on import fail until these packages (``tzdata``) are attached."""
    if sys.prefix != sys.base_prefix or _ATTACHED:
        return True
    import site
    from pm.environments import selected_venv, site_packages, venv_python_version
    venv = selected_venv(agent)
    sp = site_packages(venv)
    if venv_python_version(venv) != tuple(sys.version_info[:2]) or not sp.is_dir():
        return False
    site.addsitedir(str(sp))
    _ATTACHED.append(str(sp))
    return True


def hold_path(d: Path) -> Path:
    return d / "HOLD"


def gpu_lease_path(d: Path) -> Path:
    env = os.environ.get("RUBY_GPU_LEASE")
    return Path(env).expanduser() if env else d / "GPU_LEASE"


def db_path(d: Path) -> Path:
    return d / DB_NAME


def metrics_path(d: Path) -> Path:
    return d / "metrics" / "daily.json"


def _read_config(d: Path) -> dict:
    path = d / "config.json"
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"config.json unreadable: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.json must be an object")
    return raw


def load_config(d: Path) -> dict:
    """``config.json`` in the data dir (optional) with a downgrade-only ``RUBY_MODE`` env override. Raises
    ConfigError; ``pilot`` without the ``rubyctl mode`` stamp is refused (fail closed)."""
    cfg = dict(DEFAULT_CONFIG)
    raw = _read_config(d)
    cfg.update({k: raw[k] for k in ("mode", "ramp") if k in raw})
    if cfg["mode"] not in MODES:
        raise ConfigError(f"mode must be one of {MODES}: {cfg['mode']!r}")
    if cfg["ramp"] not in RAMPS:
        raise ConfigError(f"ramp must be one of {RAMPS}: {cfg['ramp']!r}")
    if cfg["mode"] == "pilot" and not (raw.get("mode_set_via") == "rubyctl" and raw.get("mode_set_by")
                                       and raw.get("mode_set_at")):
        raise ConfigError("pilot mode must be set with `rubyctl mode pilot`")
    env = os.environ.get("RUBY_MODE")
    if env:
        if env != "shadow":
            raise ConfigError("RUBY_MODE may only force shadow")
        cfg["mode"] = "shadow"
    cfg.update({k: raw[k] for k in MODE_STAMP if k in raw})
    if "installed_on" in raw:
        cfg["installed_on"] = _check_day(raw["installed_on"])
    return cfg


def _check_day(value) -> str:
    try:
        if isinstance(value, str) and len(value) == 10:
            return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    raise ConfigError(f"installed_on must be a YYYY-MM-DD date: {value!r}")


def _write_config(d: Path, raw: dict) -> None:
    """Atomic, UTF-8 / LF on every platform, through :func:`ruby.win_io.replace`; a failed replace keeps the old
    ``config.json`` and removes the temp file. A path Windows cannot hold is refused before anything is written."""
    target = d / "config.json"
    win_io.check_path_length(target, reserve=14)        # ".config.json.<8 random>" beside it
    fd, tmp = tempfile.mkstemp(prefix=".config.json.", dir=str(d))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(raw, fh, indent=1, sort_keys=True)
        win_io.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _history(d: Path, entry: dict) -> None:
    with open(d / "mode-history.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry) + "\n")


def install_config(d: Path, *, shadow: bool = False, live: bool = False, now: datetime) -> tuple[str, dict]:
    """Fresh install only: write ``config.json`` = practice / shadow mode (``install-default``; ``install --shadow``
    says the same explicitly) or, only with ``live``, pilot at the week-1 ramp (``install --live``, an explicit
    opt-in), plus ``installed_on`` (local date). An existing ``config.json`` is kept byte for byte, whatever its
    mode, and returned as ``("kept", raw)``; a new one returns ``("written", raw)``."""
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    if shadow and live:
        raise ValueError("shadow and live are exclusive")
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    if (d / "config.json").exists():
        return "kept", _read_config(d)
    from .schedule import to_local
    at = now.isoformat(timespec="seconds")
    by = INSTALL_LIVE_BY if live else INSTALL_SHADOW_BY if shadow else INSTALL_DEFAULT_BY
    raw = {**(INSTALL_LIVE if live else INSTALL_DEFAULT), "mode_set_by": by,
           "mode_set_at": at, "mode_set_via": "rubyctl", "installed_on": to_local(now).date().isoformat()}
    _write_config(d, raw)
    _history(d, {"at": at, "mode": raw["mode"], "by": by, "via": "rubyctl install"})
    return "written", raw


def set_mode(d: Path, mode: str, *, by: str, now: datetime) -> dict:
    """The only supported mode switch (``rubyctl mode``): records who/when in ``config.json`` (atomic) and appends
    the change to ``mode-history.jsonl``. Other config keys are kept."""
    if mode not in MODES:
        raise ConfigError(f"mode must be one of {MODES}: {mode!r}")
    if not str(by or "").strip():
        raise ConfigError("mode change needs a non-empty 'by'")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    raw = _read_config(d)
    at = now.isoformat(timespec="seconds")
    raw.update(mode=mode, mode_set_by=str(by).strip(), mode_set_at=at, mode_set_via="rubyctl")
    raw.setdefault("ramp", DEFAULT_CONFIG["ramp"])
    _write_config(d, raw)
    _history(d, {"at": at, "mode": mode, "by": raw["mode_set_by"], "via": "rubyctl"})
    return raw


def set_ramp(d: Path, ramp: str, *, by: str, now: datetime) -> dict:
    """Set the delivery ramp, recording who/when atomically and appending history."""
    if ramp not in RAMPS:
        raise ConfigError(f"ramp must be one of {RAMPS}: {ramp!r}")
    if not str(by or "").strip():
        raise ConfigError("ramp change needs a non-empty 'by'")
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    raw = _read_config(d)
    at = now.isoformat(timespec="seconds")
    raw.update(ramp=ramp, ramp_set_by=str(by).strip(), ramp_set_at=at, ramp_set_via="rubyctl")
    _write_config(d, raw)
    _history(d, {"at": at, "ramp": ramp, "by": raw["ramp_set_by"], "via": "rubyctl"})
    return raw
