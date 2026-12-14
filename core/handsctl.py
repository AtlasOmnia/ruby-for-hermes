#!/usr/bin/env python3
"""Install and manage the isolated ruby-hands Hermes profile."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import rubyctl  # Reuse Ruby's Hermes cron API and install helpers.

PROFILE = "ruby-hands"
QUEUE_NAMES = ("incoming", "processing", "done", "responses", "held", "voided", "grants", "grants/used",
               "grants/voided")   # S17: held / voided requests and the grant store (protocol v2)
JOB_FIELDS = ("name", "script", "deliver", "enabled_toolsets", "no_agent")
CREDENTIAL_KEY = "TODOIST_API_TOKEN"


def spec() -> dict:
    return json.loads((REPO / "jobs" / "hands.json").read_text())


def paths(home: Path) -> dict[str, Path]:
    home = Path(home).expanduser().resolve()
    profile = home / "profiles" / PROFILE
    workspace = profile / "workspace"
    return {
        "home": home,
        "profile": profile,
        "scripts": profile / "scripts",
        "workspace": workspace,
        "manifest": workspace / "hands-manifest.json",
        "queue": workspace / "queue",
        "cron": profile / "cron",
        "jobs_json": profile / "cron" / "jobs.json",
        "config": profile / "config.yaml",
        "archive": profile / "hands-archive",
        "upgrade_backups": workspace / "upgrade-backups",
    }


def sources() -> dict[str, Path]:
    """Return only the executor entry point and its small package closure."""
    out = {
        "ruby_hands.py": REPO / "scripts" / "ruby_hands.py",
        "ruby/__init__.py": REPO / "ruby" / "__init__.py",
    }
    for src in sorted((REPO / "ruby" / "hands").glob("*.py")):
        if "__pycache__" not in src.parts:
            out[src.relative_to(REPO).as_posix()] = src
    return out


def _missing_sources() -> list[Path]:
    required = (REPO / "scripts" / "ruby_hands.py", REPO / "ruby" / "__init__.py",
                REPO / "ruby" / "hands" / "__init__.py")
    return [path for path in required if not path.is_file()]


def targets(P: dict[str, Path]) -> dict[str, Path]:
    return {str(P["scripts"] / rel): src for rel, src in sources().items()}


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def _read_profile_jobs(profile: Path) -> list[dict]:
    """Read the per-profile cron JSON without initializing or mutating the store."""
    path = profile / "cron" / "jobs.json"
    if not path.exists():
        return []
    doc = json.loads(path.read_text())
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs", []), list):
        raise ValueError(f"invalid profile cron store: {path}")
    return doc.get("jobs", [])


def _save(P: dict[str, Path], manifest: dict) -> None:
    P["manifest"].write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")


def _unique_path(root: Path, stem: str) -> Path:
    path = root / stem
    index = 1
    while path.exists():
        path = root / f"{stem}-{index:02d}"
        index += 1
    return path


def _queue_dirs(P: dict[str, Path]) -> dict[str, Path]:
    return {name: P["queue"] / name for name in QUEUE_NAMES}


def _credential_present(profile: Path) -> bool:
    env = profile / ".env"
    if not env.is_file():
        return False
    try:
        with env.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                key = line.partition("=")[0].strip()
                if key.startswith("export "):
                    key = key[7:].strip()
                if key == CREDENTIAL_KEY:
                    return True
    except OSError:
        return False
    return False


def _verify_report(home: Path) -> dict:
    P = paths(home)
    report = {"installed": P["manifest"].is_file(), "ok": False, "reasons": [],
              "credential_present": _credential_present(P["profile"]),
              "files": 0, "profile_job_count": None, "expected_profile_job_count": None}
    if not report["installed"]:
        report["reasons"].append("not installed")
        return report

    try:
        manifest = json.loads(P["manifest"].read_text())
        if not isinstance(manifest, dict):
            raise ValueError("manifest is not an object")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        report["reasons"].append(f"manifest unreadable ({type(exc).__name__})")
        return report

    bad: list[str] = []
    recorded_files = manifest.get("files", {})
    if not isinstance(recorded_files, dict):
        recorded_files = {}
        bad.append("manifest files field is invalid")
    report["files"] = len(recorded_files)
    for file_name, expected_hash in recorded_files.items():
        path = Path(file_name)
        if not _inside(P["profile"], path):
            bad.append(f"file path outside profile: {file_name}")
        elif not path.is_file() or path.is_symlink() or rubyctl.sha(path) != expected_hash:
            bad.append(f"file missing/changed: {file_name}")

    missing_sources = _missing_sources()
    if missing_sources:
        bad.extend(f"source missing: {path.relative_to(REPO)}" for path in missing_sources)
    expected_files = set(targets(P))
    recorded_paths = set(recorded_files)
    if recorded_paths != expected_files:
        bad.append("installed file set differs from repo package: "
                   f"missing {sorted(expected_files - recorded_paths)}, "
                   f"extra {sorted(recorded_paths - expected_files)}")

    try:
        S = spec()
        want_jobs = {job["key"]: job for job in S["jobs"]}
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
            total = len(existing)
        baseline_ids = manifest.get("baseline_job_ids", [])
        if not isinstance(baseline_ids, list):
            baseline_ids = []
            bad.append("manifest baseline_job_ids field is invalid")
        expected_total = len(baseline_ids) + len(want_jobs)
        report["profile_job_count"] = total
        report["expected_profile_job_count"] = expected_total
        if total != expected_total:
            bad.append(f"profile job count {total} != expected {expected_total}")
        if set((manifest.get("jobs") or {})) != set(want_jobs):
            bad.append(f"manifest job set differs: expected {sorted(want_jobs)}")
    except Exception as exc:  # Diagnostics should report failure rather than lose the verification result.
        bad.append(f"cron/spec verification error ({type(exc).__name__})")

    for name, directory in _queue_dirs(P).items():
        if not directory.is_dir() or directory.is_symlink():
            bad.append(f"queue directory missing: {name}")

    report["reasons"] = bad
    report["ok"] = not bad
    return report


def _credential_line(report: dict) -> str:
    if report["credential_present"]:
        return f"credential: {CREDENTIAL_KEY} present"
    return f"credential: {CREDENTIAL_KEY} MISSING (<credential step>)"


def _print_verify(report: dict) -> int:
    if not report["installed"]:
        print("not installed")
        return 1
    print(f"installed: {report['files']} files in ruby-hands/scripts")
    if report["profile_job_count"] is not None:
        expected = report["expected_profile_job_count"]
        baseline = expected - 1 if expected is not None else "?"
        print(f"profile job count {report['profile_job_count']} (baseline {baseline} + 1 = {expected})")
    print(_credential_line(report))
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


def _ensure_directory(path: Path, mode: int | None = None) -> None:
    if path.is_symlink():
        raise ValueError(f"refusing symlink directory: {path}")
    path.mkdir(parents=True, exist_ok=True, mode=mode or 0o755)
    if not path.is_dir():
        raise ValueError(f"not a directory: {path}")
    if mode is not None:
        os.chmod(path, mode)


def _check_skeleton(P: dict[str, Path]) -> list[str]:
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
    if P["config"].is_symlink() and not P["config"].exists():
        bad.append(f"refusing dangling config symlink: {P['config']}")
    return bad


def install(home: Path, dry: bool = False, activate: bool = False) -> int:
    """Install the ruby-hands executor. Its poll job is created PAUSED unless ``activate`` (explicit opt-in)."""
    P = paths(home)
    S = spec()
    missing = _missing_sources()
    if missing:
        print("REFUSED: hands executor source missing: " + ", ".join(str(p.relative_to(REPO)) for p in missing))
        return 2
    if P["manifest"].exists():
        print(f"REFUSED: already installed (manifest {P['manifest']}). Use upgrade, or uninstall first.")
        return 2

    bad = _check_skeleton(P)
    if bad:
        print("REFUSED:\n  " + "\n  ".join(bad))
        return 2
    if not _inside(P["home"], P["profile"]):
        print(f"REFUSED: profile path resolves outside Hermes home: {P['profile']}")
        return 2

    file_targets = targets(P)
    problems = []
    for target_name, source in file_targets.items():
        target = Path(target_name)
        if not _inside(P["profile"], target) or target.is_symlink():
            problems.append(f"unsafe target path: {target}")
        elif target.exists() and rubyctl.sha(target) != rubyctl.sha(source):
            problems.append(f"file exists and differs: {target}")

    try:
        existing_jobs = _read_profile_jobs(P["profile"])
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"REFUSED: cannot read profile cron store ({type(exc).__name__})")
        return 2
    tagged = [job.get("id") for job in existing_jobs if str(job.get("name", "")).startswith(S["tag"])]
    if tagged:
        problems.append(f"jobs already carry the {S['tag']} tag: {tagged}")
    if problems:
        print("REFUSED:\n  " + "\n  ".join(problems))
        return 2

    created_profile = not P["profile"].exists()
    plan = [f"create directory {path}" for path in
            (P["profile"], P["scripts"], P["workspace"], P["cron"], P["queue"], *_queue_dirs(P).values())
            if not path.exists()]
    plan += [f"copy {source.relative_to(REPO)} -> {target}" for target, source in file_targets.items()]
    plan.append("config: keep existing config.yaml" if P["config"].exists()
                else f"write minimal no-model config.yaml: {P['config']}")
    plan += [f"create job {job['name']!r} ({job['schedule']}, deliver {job['deliver']}, "
             f"no_agent {job.get('no_agent')}, {'active (explicit opt-in)' if activate else 'PAUSED until opt-in'})"
             for job in S["jobs"]]
    if dry:
        print("DRY RUN\n  " + "\n  ".join(plan) + f"\n  baseline jobs in profile store: {len(existing_jobs)}")
        return 0

    manifest = {
        "installed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repo": str(REPO),
        "commit": rubyctl.repo_commit(),
        "hermes_home": str(P["home"]),
        "profile": PROFILE,
        "created_profile": created_profile,
        "config_written": False,
        "cron_snapshot": None,
        "baseline_job_ids": sorted((job.get("id") for job in existing_jobs), key=str),
        "files": {},
        "jobs": {},
        "upgrade_backups": [],
    }

    try:
        _ensure_directory(P["profile"])
        _ensure_directory(P["scripts"])
        _ensure_directory(P["workspace"])
        _save(P, manifest)  # First durable record makes every following install step recoverable.
        _ensure_directory(P["cron"])
        _save(P, manifest)
        _ensure_directory(P["queue"])
        _save(P, manifest)
        for directory in _queue_dirs(P).values():
            _ensure_directory(directory, 0o700)
            _save(P, manifest)

        if P["jobs_json"].is_file():
            backup_dir = P["cron"] / "backups"
            _ensure_directory(backup_dir)
            _save(P, manifest)
            snapshot = backup_dir / f"jobs-before-ruby-hands-{rubyctl.stamp()}.json"
            shutil.copy2(P["jobs_json"], snapshot)
            manifest["cron_snapshot"] = str(snapshot)
            _save(P, manifest)

        if not P["config"].exists():
            P["config"].write_text(
                "# No-agent hands executor profile created by rubyctl.\n"
                "# No model is needed for this profile.\n"
                "toolsets: []\n"
            )
            manifest["config_written"] = True
            _save(P, manifest)

        for target_name, source in file_targets.items():
            target = Path(target_name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            manifest["files"][target_name] = rubyctl.sha(target)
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

    print("CREDENTIAL STEP (the owner or their optional assistant; rubyctl never copies credentials): add "
          f"{CREDENTIAL_KEY}=<your Todoist API token> to {P['profile']}/.env and run "
          f"chmod 600 {P['profile']}/.env")
    print("Ruby's actions stay at level practice until `rubyctl level set`.")
    if not activate:
        print("job: created PAUSED (practice default); resume it explicitly with `hermes cron resume` when ready.")
    return verify(P["home"])


def _backup_file(backup_root: Path, profile: Path, source: Path) -> Path:
    if not _inside(profile, source):
        raise ValueError(f"refusing to back up path outside profile: {source}")
    target = backup_root / source.relative_to(profile)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target


def upgrade(home: Path, dry: bool = False, force: bool = False) -> int:
    P = paths(home)
    if not P["manifest"].is_file():
        print("REFUSED: upgrade requires an existing manifest-based install")
        return 2
    missing = _missing_sources()
    if missing:
        print("REFUSED: hands executor source missing: " + ", ".join(str(p.relative_to(REPO)) for p in missing))
        return 2
    try:
        manifest = json.loads(P["manifest"].read_text())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"REFUSED: manifest unreadable ({type(exc).__name__})")
        return 2
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        print("REFUSED: manifest files field is invalid")
        return 2

    current = targets(P)
    conflicts: list[str] = []
    actions: list[str] = []
    source_hashes = {target: rubyctl.sha(source) for target, source in current.items()}
    for target_name in current:
        target = Path(target_name)
        if not _inside(P["profile"], target) or target.is_symlink():
            conflicts.append(f"unsafe target path: {target}")
            continue
        expected = manifest["files"].get(target_name)
        if target.exists():
            actual = rubyctl.sha(target)
            if expected and actual != expected and not force:
                conflicts.append(f"edited since install: {target}")
            elif not expected and actual != source_hashes[target_name] and not force:
                conflicts.append(f"unmanaged file differs: {target}")
            actions.append(f"replace {target}" if actual != source_hashes[target_name] else f"keep {target}")
        else:
            actions.append(f"copy {current[target_name]} -> {target}")

    retired = [name for name in manifest["files"] if name not in current]
    for name in retired:
        path = Path(name)
        if not _inside(P["profile"], path):
            conflicts.append(f"retired file path outside profile: {path}")
        else:
            actions.append(f"retire {path}")

    try:
        existing_jobs = _read_profile_jobs(P["profile"])
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"REFUSED: cannot read profile cron store ({type(exc).__name__})")
        return 2
    existing_ids = {job.get("id") for job in existing_jobs}
    jobs = spec()["jobs"]
    recorded_jobs = manifest.get("jobs", {})
    missing_jobs = [job for job in jobs if recorded_jobs.get(job["key"]) not in existing_ids]
    actions += [f"create job {job['name']!r}" for job in missing_jobs]

    if conflicts:
        print("REFUSED:\n  " + "\n  ".join(conflicts) + "\n  (re-run with --force to back up and replace)")
        return 2
    if dry:
        print("DRY RUN UPGRADE\n  " + "\n  ".join(actions))
        return 0

    try:
        ts = rubyctl.stamp()
        backup_root = P["upgrade_backups"] / ts
        cron_snapshot = None
        if P["jobs_json"].is_file():
            backup_dir = P["cron"] / "backups"
            _ensure_directory(backup_dir)
            cron_snapshot = backup_dir / f"jobs-before-ruby-hands-upgrade-{ts}.json"
            shutil.copy2(P["jobs_json"], cron_snapshot)

        for target_name, source in current.items():
            target = Path(target_name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and rubyctl.sha(target) != source_hashes[target_name]:
                _backup_file(backup_root, P["profile"], target)
            if not target.exists() or rubyctl.sha(target) != source_hashes[target_name]:
                shutil.copy2(source, target)
            manifest["files"][target_name] = rubyctl.sha(target)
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
                if manifest.get("jobs", {}).get(job["key"]) not in current_ids:
                    record = rubyctl._create_job(cj, job, spec().get("failure_deliver"))
                    manifest.setdefault("jobs", {})[job["key"]] = record["id"]
                    current_ids.add(record["id"])
                    _save(P, manifest)

        upgraded_at = datetime.now().astimezone().isoformat(timespec="seconds")
        backups = manifest.setdefault("upgrade_backups", [])
        backups.append({"at": upgraded_at,
                        "cron_snapshot": str(cron_snapshot) if cron_snapshot else None,
                        "files": str(backup_root) if backup_root.exists() else None})
        manifest.update(repo=str(REPO), commit=rubyctl.repo_commit(), upgraded_at=upgraded_at)
        _save(P, manifest)
    except Exception as exc:
        print(f"UPGRADE INCOMPLETE: {type(exc).__name__}: {exc}")
        return 1

    if backup_root.exists():
        print(f"upgrade backups: {backup_root}; cron snapshot: {cron_snapshot}")
    else:
        print(f"upgrade backups: none (no file changed); cron snapshot: {cron_snapshot}")
    return verify(P["home"])


def _count_files(directory: Path) -> int:
    try:
        if not stat.S_ISDIR(directory.lstat().st_mode):
            return 0
        return sum(1 for entry in directory.iterdir() if stat.S_ISREG(entry.lstat().st_mode))
    except OSError:
        return 0


def _queue_counts(P: dict[str, Path]) -> dict[str, int]:
    return {name: _count_files(directory) for name, directory in _queue_dirs(P).items()}


def _action_counts(database: Path) -> dict:
    empty = {"counts": [], "note": "no actions yet"}
    if not database.is_file():
        return empty
    connection = None
    try:
        connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        connection.execute("PRAGMA query_only = ON")
        columns = {row[1] for row in connection.execute("PRAGMA table_info(actions)")}
        if not {"action_type", "status", "created_at"}.issubset(columns):
            return empty
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
        rows = connection.execute(
            "SELECT action_type, status, COUNT(*) FROM actions "
            "WHERE datetime(created_at) >= datetime(?) GROUP BY action_type, status "
            "ORDER BY action_type, status", (cutoff,)
        ).fetchall()
        counts = [{"action_type": row[0], "status": row[1], "count": row[2]} for row in rows]
        return {"counts": counts, "note": None if counts else "no actions yet"}
    except sqlite3.Error as exc:
        return {"counts": [], "note": f"actions unavailable ({type(exc).__name__})"}
    finally:
        if connection is not None:
            connection.close()


def status(home: Path, as_json: bool = False) -> int:
    P = paths(home)
    verification = _verify_report(P["home"])
    actions = _action_counts(P["workspace"] / "hands.db")
    queue = _queue_counts(P)
    report = {
        "installed": verification["installed"],
        "verification": {"ok": verification["ok"], "reasons": verification["reasons"]},
        "credential_present": verification["credential_present"],
        "actions": actions,
        "queue": queue,
    }
    if as_json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        if verification["installed"]:
            _print_verify(verification)
        else:
            print("not installed")
        if actions["note"]:
            print(actions["note"])
        else:
            print("actions (last 24h):")
            for row in actions["counts"]:
                print(f"  {row['action_type']} / {row['status']}: {row['count']}")
        print("queue: " + " ".join(f"{name}={count}" for name, count in queue.items()))
    if not verification["installed"]:
        return 0
    return 0 if verification["ok"] else 1


def _prune_empty_package(package: Path) -> None:
    if not package.exists() or package.is_symlink():
        return
    for pycache in sorted(package.rglob("__pycache__"), key=lambda path: len(path.parts), reverse=True):
        if pycache.is_dir() and not pycache.is_symlink():
            shutil.rmtree(pycache)
    directories = sorted((path for path in package.rglob("*") if path.is_dir() and not path.is_symlink()),
                         key=lambda path: len(path.parts), reverse=True)
    for directory in directories:
        try:
            directory.rmdir()
        except OSError:
            pass
    try:
        package.rmdir()
    except OSError:
        pass


def uninstall(home: Path, dry: bool = False) -> int:
    P = paths(home)
    if not P["manifest"].is_file():
        print("nothing to uninstall (no manifest)")
        return 0
    try:
        manifest = json.loads(P["manifest"].read_text())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"REFUSED: manifest unreadable ({type(exc).__name__})")
        return 2
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        print("REFUSED: manifest files field is invalid")
        return 2
    for file_name in manifest["files"]:
        if not _inside(P["profile"], Path(file_name)):
            print(f"REFUSED: manifest file path outside profile: {file_name}")
            return 2

    archive = _unique_path(P["archive"], f"removed-{rubyctl.stamp()}")
    job_ids = list((manifest.get("jobs") or {}).values())
    state_names = ("hands.db", "hands.db-wal", "hands.db-shm", "queue", "hands.json",
                   "hands-manifest.json", "upgrade-backups")
    state = [P["workspace"] / name for name in state_names if (P["workspace"] / name).exists()]
    if dry:
        print("DRY RUN\n  remove jobs " + ", ".join(map(str, job_ids))
              + "\n  remove files:\n    " + "\n    ".join(manifest["files"])
              + "\n  archive:\n    " + "\n    ".join(str(path) for path in state)
              + f"\n  archive destination: {archive}")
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
        for file_name, expected_hash in manifest["files"].items():
            path = Path(file_name)
            if not path.exists():
                continue
            if path.is_symlink() or not path.is_file():
                continue
            if rubyctl.sha(path) != expected_hash:
                kept = archive / "modified-files" / path.relative_to(P["profile"])
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, kept)
            path.unlink()

        _prune_empty_package(P["scripts"] / "ruby")
        for item in state:
            destination = archive / item.name
            if item.exists():
                shutil.move(str(item), str(destination))

        with cj.use_cron_store(P["profile"]):
            remaining_jobs = cj.list_jobs(include_disabled=True)
        tagged_or_owned = [job.get("id") for job in remaining_jobs
                           if job.get("id") in job_ids
                           or str(job.get("name", "")).startswith(spec()["tag"])]
        files_left = [name for name in manifest["files"] if Path(name).exists()]
        package_left = (P["scripts"] / "ruby" / "hands").exists() or (P["scripts"] / "ruby").exists()
        print(f"archived hands state -> {archive}")
        if tagged_or_owned or files_left or package_left:
            print(f"UNINSTALL INCOMPLETE: jobs {tagged_or_owned}, files {files_left}, "
                  f"package dirs remain={package_left}")
            return 1
        print("UNINSTALL OK: no ruby-hands jobs or files remain")
        return 0
    except Exception as exc:
        print(f"UNINSTALL INCOMPLETE: {type(exc).__name__}: {exc}")
        return 1


def hands_cmd(home: Path, rest: list[str], dry: bool, as_json: bool, force: bool, activate: bool = False) -> int:
    """Dispatch a ruby-hands management command for the supplied Hermes home."""
    usage = ("usage: handsctl.py install|upgrade|status|verify|uninstall [--hermes-home HOME] [--dry-run] [--json] "
             "[--force] [--activate]")
    if not rest or len(rest) != 1 or rest[0] not in ("install", "upgrade", "status", "verify", "uninstall"):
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
    if verb == "status":
        return status(home, as_json)
    if verb == "verify":
        return verify(home, as_json)
    return uninstall(home, dry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rest", nargs="*", help="install|upgrade|status|verify|uninstall")
    parser.add_argument("--hermes-home", default=str(Path.home() / ".hermes"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", dest="as_json", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--activate", action="store_true",
                        help="install: create the poll job active instead of paused (explicit opt-in)")
    args = parser.parse_args(argv)
    return hands_cmd(Path(args.hermes_home).expanduser().resolve(), args.rest,
                     args.dry_run, args.as_json, args.force, args.activate)


if __name__ == "__main__":
    raise SystemExit(main())
