#!/usr/bin/env python3
"""Install and manage the isolated ruby-prep Hermes profile (the no-agent prep worker).

Modelled on ``handsctl.py``. The profile runs one no-agent script job (``jobs/prep.json``) with no toolsets and no
Hermes agent; the job is created PAUSED unless ``--activate``. F3: the worker searches and reads pages through
Hermes' own web tools, with the providers the USER chose for this profile in Hermes (``web:`` in its config.yaml,
set with ``hermes -p ruby-prep tools``). That section is the user's: prepctl never writes, overwrites or prints it,
and never reads a key. ``verify`` reports only whether a search and a page-text provider are configured.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import rubyctl  # Ruby's Hermes cron API and install helpers.
from handsctl import (_backup_file, _ensure_directory, _inside, _prune_empty_package, _read_profile_jobs,
                      _unique_path)
from ruby.prep.adapters import web_providers  # stdlib-only module: the worker's own reading of the web: section

PROFILE = "ruby-prep"
JOB_FIELDS = ("name", "script", "deliver", "enabled_toolsets", "no_agent")
# The profile config prepctl writes when the profile has none: no model block, no toolsets, no MCP servers. Once
# written it is the user's file: Hermes' own tool setup adds the web: section (and may rewrite the file); install
# keeps an existing config.yaml and upgrade never touches it.
CONFIG_TEXT = ("# No-agent prep worker profile created by prepctl.\n"
               "# No Hermes agent, no toolsets, no MCP: the worker's one model call is made in code, without tools.\n"
               "# Choose its web search and page-text providers with Hermes' own setup: hermes -p ruby-prep tools.\n"
               "# That web section is yours; prepctl never writes or overwrites it.\n"
               "toolsets: []\n")
SETUP_HINT = (f"run Hermes' own tool setup for this profile, `hermes -p {PROFILE} tools`, and choose a web search "
              "provider and a page-text provider")
ENTRY = "ruby_prep.py"
# T7b: the worker's whole import closure (tests/test_prepctl.py checks it, lazy imports included). Ruby-side prep
# modules (collect.py, store.py) need Ruby's store and sender and never ship to the worker profile.
PACKAGE = ("ruby/__init__.py", "ruby/gpulease.py", "ruby/schedule.py", "ruby/hours.py", "ruby/hands/__init__.py",
           "ruby/hands/authority.py", "ruby/hands/protocol.py", "ruby/hands/queue.py", "ruby/prep/__init__.py",
           "ruby/prep/protocol.py", "ruby/prep/health.py", "ruby/prep/worker.py", "ruby/prep/adapters.py", "ruby/prep/heartbeat.py")
REQUIRED = ("scripts/ruby_prep.py", *PACKAGE)
# The prep queue Ruby writes into and the worker answers from (Hands queue layout; PREP-PROTOCOL.md).
QUEUE_NAMES = ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
               "grants/voided")


def spec() -> dict:
    return json.loads((REPO / "jobs" / "prep.json").read_text(encoding="utf-8"))


def paths(home: Path) -> dict[str, Path]:
    home = Path(home).expanduser().resolve()
    profile = home / "profiles" / PROFILE
    workspace = profile / "workspace"
    return {
        "home": home,
        "profile": profile,
        "scripts": profile / "scripts",
        "workspace": workspace,
        "manifest": workspace / "prep-manifest.json",
        "queue": workspace / "queue",
        "cron": profile / "cron",
        "jobs_json": profile / "cron" / "jobs.json",
        "config": profile / "config.yaml",
        "archive": profile / "prep-archive",
        "upgrade_backups": workspace / "upgrade-backups",
    }


def sources() -> dict[str, Path]:
    """The worker entry point and its package closure (:data:`PACKAGE`), worker and adapters included."""
    out = {ENTRY: REPO / "scripts" / ENTRY}
    for rel in PACKAGE:
        out[rel] = REPO / rel
    return out


def _queue_dirs(P: dict[str, Path]) -> dict[str, Path]:
    return {name: P["queue"] / name for name in QUEUE_NAMES}


def _missing_sources() -> list[str]:
    return [rel for rel in REQUIRED if not (REPO / rel).is_file()]


def targets(P: dict[str, Path]) -> dict[str, Path]:
    return {str(P["scripts"] / rel): src for rel, src in sources().items()}


def _save(P: dict[str, Path], manifest: dict) -> None:
    P["manifest"].write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _config_is_prepctls(P: dict[str, Path]) -> bool:
    """config.yaml is still exactly what prepctl wrote (used by uninstall to keep a copy of a changed one)."""
    path = P["config"]
    try:
        return path.is_file() and not path.is_symlink() and path.read_text(encoding="utf-8") == CONFIG_TEXT
    except (OSError, UnicodeDecodeError):
        return False


def _web_status(P: dict[str, Path]) -> tuple[dict, str | None]:
    """``({"search": bool, "extract": bool}, problem)`` from the profile config's ``web:`` section, read with the
    worker's own rule (:func:`ruby.prep.adapters.web_providers`). Names and values are never returned or printed."""
    none = {"search": False, "extract": False}
    path = P["config"]
    if path.is_symlink() or not path.is_file():
        return none, f"config.yaml missing or not a regular file: {path}"
    try:
        from ruby.yamlcompat import safe_load
        doc = safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 -- any parse failure: Hermes could not read it either
        return none, f"config.yaml unreadable ({type(exc).__name__}): {path}"
    if not isinstance(doc, dict):
        return none, f"config.yaml is not a mapping: {path}"
    found = web_providers(doc.get("web"))
    return {key: bool(found[key]) for key in ("search", "extract")}, None


def _web_lines(report: dict) -> list[str]:
    return [f"web {label} provider: {'configured' if report[f'web_{field}_configured'] else 'NOT configured'}"
            for label, field in (("search", "search"), ("page-text", "page_text"))]


def _web_reason(report: dict) -> str | None:
    missing = [label for label, field in (("search", "search"), ("page-text", "page_text"))
               if not report[f"web_{field}_configured"]]
    if not missing:
        return None
    return f"web {' and '.join(missing)} provider NOT configured for {PROFILE}: {SETUP_HINT}"


def _verify_report(home: Path) -> dict:
    P = paths(home)
    web, config_problem = _web_status(P)
    report = {"installed": P["manifest"].is_file(), "ok": False, "reasons": [],
              "web_search_configured": web["search"], "web_page_text_configured": web["extract"],
              "files": 0, "profile_job_count": None, "expected_profile_job_count": None}
    if not report["installed"]:
        report["reasons"].append("not installed")
        return report
    try:
        manifest = json.loads(P["manifest"].read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest is not an object")
    except (OSError, ValueError) as exc:
        report["reasons"].append(f"manifest unreadable ({type(exc).__name__})")
        return report

    bad: list[str] = []
    recorded = manifest.get("files", {})
    if not isinstance(recorded, dict):
        recorded = {}
        bad.append("manifest files field is invalid")
    report["files"] = len(recorded)
    for name, expected in recorded.items():
        path = Path(name)
        if not _inside(P["profile"], path):
            bad.append(f"file path outside profile: {name}")
        elif not path.is_file() or path.is_symlink() or rubyctl.sha(path) != expected:
            bad.append(f"file missing/changed: {name}")
    bad.extend(f"source missing: {rel}" for rel in _missing_sources())
    expected_files = set(targets(P))
    if set(recorded) != expected_files:
        bad.append("installed file set differs from repo package: "
                   f"missing {sorted(expected_files - set(recorded))}, extra {sorted(set(recorded) - expected_files)}")

    for name, directory in _queue_dirs(P).items():
        if directory.is_symlink() or not directory.is_dir():
            bad.append(f"queue directory missing: {name}")
    if config_problem:
        bad.append(config_problem)

    try:
        want_jobs = {job["key"]: job for job in spec()["jobs"]}
        cj = rubyctl.cron_api(P["profile"])
        with cj.use_cron_store(P["profile"]):
            existing = cj.list_jobs(include_disabled=True)
            for key, want in want_jobs.items():
                jid = (manifest.get("jobs") or {}).get(key)
                job = cj.get_job(jid) if jid else None
                if job is None:
                    bad.append(f"job missing: {key} {jid}")
                    continue
                for field in JOB_FIELDS:
                    if field in want and job.get(field) != want[field]:
                        bad.append(f"job {jid} {field}={job.get(field)!r} want {want[field]!r}")
                expr = (job.get("schedule") or {}).get("expr")
                if expr != want["schedule"]:
                    bad.append(f"job {jid} schedule={expr!r} want {want['schedule']!r}")
        baseline = manifest.get("baseline_job_ids", [])
        if not isinstance(baseline, list):
            baseline = []
            bad.append("manifest baseline_job_ids field is invalid")
        report["profile_job_count"] = len(existing)
        report["expected_profile_job_count"] = len(baseline) + len(want_jobs)
        if len(existing) != report["expected_profile_job_count"]:
            bad.append(f"profile job count {len(existing)} != expected {report['expected_profile_job_count']}")
        if set(manifest.get("jobs") or {}) != set(want_jobs):
            bad.append(f"manifest job set differs: expected {sorted(want_jobs)}")
    except Exception as exc:  # Diagnostics report failure rather than lose the verification result.
        bad.append(f"cron/spec verification error ({type(exc).__name__})")

    web_reason = _web_reason(report)
    if web_reason:
        bad.append(web_reason)
    report["reasons"] = bad
    report["ok"] = not bad
    return report


def _print_verify(report: dict) -> int:
    if not report["installed"]:
        print("not installed")
        return 1
    print(f"installed: {report['files']} files in {PROFILE}/scripts")
    if report["profile_job_count"] is not None:
        print(f"profile job count {report['profile_job_count']} (expected {report['expected_profile_job_count']})")
    print("\n".join(_web_lines(report)))
    if report["ok"]:
        print("VERIFY OK")
        return 0
    print("VERIFY FAILED:\n  " + "\n  ".join(report["reasons"]))
    return 1


def verify(home: Path, as_json: bool = False) -> int:
    report = _verify_report(home)
    if as_json:
        print(json.dumps(report, indent=1, sort_keys=True))
        return 0 if report["ok"] else 1
    return _print_verify(report)


def _skeleton_problems(P: dict[str, Path]) -> list[str]:
    bad: list[str] = []
    for path in (P["profile"], P["scripts"], P["workspace"], P["cron"], P["queue"], *_queue_dirs(P).values()):
        if path.is_symlink():
            bad.append(f"refusing symlink directory: {path}")
        elif path.exists() and not path.is_dir():
            bad.append(f"not a directory: {path}")
        elif not _inside(P["home"], path):
            bad.append(f"path resolves outside Hermes home: {path}")
    if P["manifest"].is_symlink():
        bad.append(f"refusing symlink manifest: {P['manifest']}")
    if P["config"].is_symlink():
        bad.append(f"refusing symlink config: {P['config']}")
    elif P["config"].exists() and not P["config"].is_file():
        bad.append(f"config.yaml is not a regular file: {P['config']}")
    return bad


def install(home: Path, dry: bool = False, activate: bool = False) -> int:
    """Install the ruby-prep worker. Its poll job is created PAUSED unless ``activate`` (explicit opt-in)."""
    P = paths(home)
    S = spec()
    missing = _missing_sources()
    if missing:
        print("REFUSED: prep worker source missing: " + ", ".join(missing))
        return 2
    if P["manifest"].exists():
        print(f"REFUSED: already installed (manifest {P['manifest']}). Use upgrade, or uninstall first.")
        return 2
    problems = _skeleton_problems(P)
    file_targets = targets(P)
    for name, source in file_targets.items():
        target = Path(name)
        if not _inside(P["profile"], target) or target.is_symlink():
            problems.append(f"unsafe target path: {target}")
        elif target.exists() and rubyctl.sha(target) != rubyctl.sha(source):
            problems.append(f"file exists and differs: {target}")
    try:
        existing_jobs = _read_profile_jobs(P["profile"])
    except (OSError, ValueError) as exc:
        print(f"REFUSED: cannot read profile cron store ({type(exc).__name__})")
        return 2
    tagged = [job.get("id") for job in existing_jobs if str(job.get("name", "")).startswith(S["tag"])]
    if tagged:
        problems.append(f"jobs already carry the {S['tag']} tag: {tagged}")
    if problems:
        print("REFUSED:\n  " + "\n  ".join(problems))
        return 2

    plan = [f"create directory {path}" for path in (P["profile"], P["scripts"], P["workspace"], P["cron"])
            if not path.exists()]
    plan += [f"create queue directory {path} (0700)" for path in (P["queue"], *_queue_dirs(P).values())
             if not path.exists()]
    plan += [f"copy {source.relative_to(REPO)} -> {target}" for target, source in file_targets.items()]
    plan.append("config: keep the existing config.yaml (yours, web: section included)" if P["config"].exists()
                else f"write no-agent config.yaml (no model, no toolsets, no MCP; the web: section is yours to add "
                     f"with Hermes' own setup): {P['config']}")
    plan += [f"create job {job['name']!r} ({job['schedule']}, deliver {job['deliver']}, "
             f"no_agent {job.get('no_agent')}, toolsets {job.get('enabled_toolsets')}, "
             f"{'active (explicit opt-in)' if activate else 'PAUSED until opt-in'})" for job in S["jobs"]]
    if dry:
        print("DRY RUN\n  " + "\n  ".join(plan) + f"\n  baseline jobs in profile store: {len(existing_jobs)}")
        return 0

    manifest = {
        "installed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repo": str(REPO), "commit": rubyctl.repo_commit(), "hermes_home": str(P["home"]), "profile": PROFILE,
        "created_profile": not P["profile"].exists(), "config_written": False, "cron_snapshot": None,
        "baseline_job_ids": sorted((job.get("id") for job in existing_jobs), key=str),
        "files": {}, "jobs": {}, "upgrade_backups": [],
    }
    try:
        for directory in (P["profile"], P["scripts"], P["workspace"]):
            _ensure_directory(directory)
        _save(P, manifest)  # First durable record makes every following step recoverable by uninstall.
        for directory in (P["queue"], *_queue_dirs(P).values()):
            _ensure_directory(directory, 0o700)
        _ensure_directory(P["cron"])
        if P["jobs_json"].is_file():
            backup_dir = P["cron"] / "backups"
            _ensure_directory(backup_dir)
            snapshot = backup_dir / f"jobs-before-ruby-prep-{rubyctl.stamp()}.json"
            shutil.copy2(P["jobs_json"], snapshot)
            manifest["cron_snapshot"] = str(snapshot)
            _save(P, manifest)
        if not P["config"].exists():
            P["config"].write_text(CONFIG_TEXT, encoding="utf-8")
            manifest["config_written"] = True
            _save(P, manifest)
        for name, source in file_targets.items():
            target = Path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            manifest["files"][name] = rubyctl.sha(target)
            _save(P, manifest)
        cj = rubyctl.cron_api(P["profile"])
        with cj.use_cron_store(P["profile"]):
            for job in S["jobs"]:
                record = rubyctl._create_job(cj, job, S.get("failure_deliver"), paused=not activate)
                manifest["jobs"][job["key"]] = record["id"]
                _save(P, manifest)
    except Exception as exc:
        print(f"INSTALL INCOMPLETE: {type(exc).__name__}: {exc}")
        return 1

    print(f"WEB PROVIDER STEP (yours; prepctl never writes the web: section or reads a key): {SETUP_HINT}. "
          "Any key that provider needs stays in Hermes' own files for that profile.")
    if not activate:
        print("job: created PAUSED; resume it explicitly when ready: "
              + "; ".join(rubyctl.with_profile_home(P["profile"], f"hermes cron resume {jid}")
                          for jid in manifest["jobs"].values()))
    report = _verify_report(P["home"])
    _print_verify(report)
    # A fresh install is complete when only the user's web provider step is left.
    return 0 if [r for r in report["reasons"] if r != _web_reason(report)] == [] else 1


def upgrade(home: Path, dry: bool = False, force: bool = False) -> int:
    P = paths(home)
    if not P["manifest"].is_file():
        print("REFUSED: upgrade requires an existing manifest-based install")
        return 2
    missing = _missing_sources()
    if missing:
        print("REFUSED: prep worker source missing: " + ", ".join(missing))
        return 2
    try:
        manifest = json.loads(P["manifest"].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"REFUSED: manifest unreadable ({type(exc).__name__})")
        return 2
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        print("REFUSED: manifest files field is invalid")
        return 2

    current = targets(P)
    hashes = {name: rubyctl.sha(source) for name, source in current.items()}
    conflicts: list[str] = []
    actions: list[str] = []
    for name in current:
        target = Path(name)
        if not _inside(P["profile"], target) or target.is_symlink():
            conflicts.append(f"unsafe target path: {target}")
            continue
        expected = manifest["files"].get(name)
        if target.exists():
            actual = rubyctl.sha(target)
            if expected and actual != expected and not force:
                conflicts.append(f"edited since install: {target}")
            elif not expected and actual != hashes[name] and not force:
                conflicts.append(f"unmanaged file differs: {target}")
            actions.append(f"replace {target}" if actual != hashes[name] else f"keep {target}")
        else:
            actions.append(f"copy {current[name]} -> {target}")
    retired = [name for name in manifest["files"] if name not in current]
    for name in retired:
        if not _inside(P["profile"], Path(name)):
            conflicts.append(f"retired file path outside profile: {name}")
        else:
            actions.append(f"retire {name}")
    try:
        existing_ids = {job.get("id") for job in _read_profile_jobs(P["profile"])}
    except (OSError, ValueError) as exc:
        print(f"REFUSED: cannot read profile cron store ({type(exc).__name__})")
        return 2
    jobs = spec()["jobs"]
    actions += [f"create queue directory {path} (0700)" for path in (P["queue"], *_queue_dirs(P).values())
                if not path.exists()]
    actions += [f"create job {job['name']!r} (PAUSED)" for job in jobs
                if (manifest.get("jobs") or {}).get(job["key"]) not in existing_ids]
    if conflicts:
        print("REFUSED:\n  " + "\n  ".join(conflicts) + "\n  (re-run with --force to back up and replace)")
        return 2
    if dry:
        print("DRY RUN UPGRADE\n  " + "\n  ".join(actions))
        return 0

    try:
        ts = rubyctl.stamp()
        backup_root = _unique_path(P["upgrade_backups"], ts)
        for directory in (P["queue"], *_queue_dirs(P).values()):
            _ensure_directory(directory, 0o700)
        cron_snapshot = None
        if P["jobs_json"].is_file():
            backup_dir = P["cron"] / "backups"
            _ensure_directory(backup_dir)
            cron_snapshot = backup_dir / f"jobs-before-ruby-prep-upgrade-{ts}.json"
            shutil.copy2(P["jobs_json"], cron_snapshot)
        for name, source in current.items():
            target = Path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and rubyctl.sha(target) != hashes[name]:
                _backup_file(backup_root, P["profile"], target)
            if not target.exists() or rubyctl.sha(target) != hashes[name]:
                shutil.copy2(source, target)
            manifest["files"][name] = rubyctl.sha(target)
            _save(P, manifest)
        for name in retired:
            path = Path(name)
            if path.exists():
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"refusing to retire non-regular file: {path}")
                _backup_file(backup_root, P["profile"], path)
                path.unlink()
            manifest["files"].pop(name, None)
            _save(P, manifest)
        cj = rubyctl.cron_api(P["profile"])
        with cj.use_cron_store(P["profile"]):
            current_ids = {job.get("id") for job in cj.list_jobs(include_disabled=True)}
            for job in jobs:
                if (manifest.get("jobs") or {}).get(job["key"]) not in current_ids:
                    record = rubyctl._create_job(cj, job, spec().get("failure_deliver"), paused=True)
                    manifest.setdefault("jobs", {})[job["key"]] = record["id"]
                    current_ids.add(record["id"])
                    _save(P, manifest)
        upgraded_at = datetime.now().astimezone().isoformat(timespec="seconds")
        manifest.setdefault("upgrade_backups", []).append(
            {"at": upgraded_at, "cron_snapshot": str(cron_snapshot) if cron_snapshot else None,
             "files": str(backup_root) if backup_root.exists() else None})
        manifest.update(repo=str(REPO), commit=rubyctl.repo_commit(), upgraded_at=upgraded_at)
        _save(P, manifest)
    except Exception as exc:
        print(f"UPGRADE INCOMPLETE: {type(exc).__name__}: {exc}")
        return 1
    print(f"upgrade backups: {backup_root if backup_root.exists() else 'none (no file changed)'}; "
          f"cron snapshot: {cron_snapshot}")
    return verify(P["home"])


def uninstall(home: Path, dry: bool = False) -> int:
    """Remove the job and every installed file (config.yaml too when prepctl wrote it); archive the workspace.
    The owner's ``.env`` is never read for its value, moved or removed."""
    P = paths(home)
    if not P["manifest"].is_file():
        print("nothing to uninstall (no manifest)")
        return 0
    try:
        manifest = json.loads(P["manifest"].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"REFUSED: manifest unreadable ({type(exc).__name__})")
        return 2
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        print("REFUSED: manifest files field is invalid")
        return 2
    for name in manifest["files"]:
        if not _inside(P["profile"], Path(name)):
            print(f"REFUSED: manifest file path outside profile: {name}")
            return 2
    archive = _unique_path(P["archive"], f"removed-{rubyctl.stamp()}")
    job_ids = list((manifest.get("jobs") or {}).values())
    remove = list(manifest["files"]) + ([str(P["config"])] if manifest.get("config_written") else [])
    state = sorted(P["workspace"].iterdir()) if P["workspace"].is_dir() else []
    if dry:
        print("DRY RUN\n  remove jobs " + ", ".join(map(str, job_ids))
              + "\n  remove files:\n    " + "\n    ".join(remove)
              + "\n  archive workspace entries:\n    " + "\n    ".join(str(path) for path in state)
              + f"\n  archive destination: {archive}\n  keep {P['profile'] / '.env'} (the owner's file)")
        return 0

    try:
        if P["archive"].is_symlink() or not _inside(P["profile"], P["archive"]):
            raise ValueError(f"unsafe archive path: {P['archive']}")
        cj = rubyctl.cron_api(P["profile"])
        with cj.use_cron_store(P["profile"]):
            for job_id in job_ids:
                if cj.get_job(job_id) is not None:
                    cj.remove_job(job_id)
        archive.mkdir(parents=True)
        expected = dict(manifest["files"])
        if manifest.get("config_written") and P["config"].is_file() and not P["config"].is_symlink():
            if not _config_is_prepctls(P):
                kept = archive / "modified-files" / "config.yaml"
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(P["config"], kept)
            P["config"].unlink()
        for name, digest in expected.items():
            path = Path(name)
            if not path.is_file() or path.is_symlink():
                continue
            if rubyctl.sha(path) != digest:
                kept = archive / "modified-files" / path.relative_to(P["profile"])
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, kept)
            path.unlink()
        _prune_empty_package(P["scripts"] / "ruby")
        for item in state:
            if item.exists() or item.is_symlink():
                shutil.move(str(item), str(archive / item.name))

        with cj.use_cron_store(P["profile"]):
            remaining = cj.list_jobs(include_disabled=True)
        owned = [job.get("id") for job in remaining
                 if job.get("id") in job_ids or str(job.get("name", "")).startswith(spec()["tag"])]
        files_left = [name for name in remove if Path(name).exists()]
        package_left = (P["scripts"] / "ruby").exists()
        print(f"archived prep workspace -> {archive}")
        if owned or files_left or package_left:
            print(f"UNINSTALL INCOMPLETE: jobs {owned}, files {files_left}, package dirs remain={package_left}")
            return 1
        print("UNINSTALL OK: no ruby-prep jobs or installed files remain")
        return 0
    except Exception as exc:
        print(f"UNINSTALL INCOMPLETE: {type(exc).__name__}: {exc}")
        return 1


def prep_cmd(home: Path, rest: list[str], dry: bool, as_json: bool, force: bool, activate: bool = False) -> int:
    usage = ("usage: prepctl.py install|upgrade|verify|uninstall [--hermes-home HOME] [--dry-run] [--json] "
             "[--force] [--activate]")
    if len(rest) != 1 or rest[0] not in ("install", "upgrade", "verify", "uninstall"):
        print(usage)
        return 2
    verb = rest[0]
    if activate and verb != "install":
        print("--activate applies to install only (use `hermes cron resume` on an existing install)")
        return 2
    if verb == "install":
        return install(home, dry, activate)
    if verb == "upgrade":
        return upgrade(home, dry, force)
    if verb == "verify":
        return verify(home, as_json)
    return uninstall(home, dry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rest", nargs="*", help="install|upgrade|verify|uninstall")
    parser.add_argument("--hermes-home", default=str(rubyctl.default_hermes_home()))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", dest="as_json", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--activate", action="store_true",
                        help="install: create the poll job active instead of paused (explicit opt-in)")
    args = parser.parse_args(argv)
    home = Path(args.hermes_home).expanduser().absolute()
    if args.rest != ["verify"] and (refusal := rubyctl._redirected_home(home)):   # as rubyctl: before any path is used
        print(refusal)
        return 2
    return prep_cmd(home.resolve(), args.rest, args.dry_run, args.as_json,
                    args.force, args.activate)


if __name__ == "__main__":
    raise SystemExit(main())
