# Recovery: stopping, pausing and rolling back Ruby

Every command here runs from the repository root with Hermes' Python, and acts on the `ruby` profile only:

```
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
```

Add `--hermes-home <dir>` to any `rubyctl.py` command to act on a Hermes home other than `~/.hermes` (for example the
throwaway home from [QUICKSTART.md](QUICKSTART.md)). The levels below go from least to most invasive. Start at the top.

## 1. Stop sending, keep everything else

Back to practice mode. Ruby keeps working but prepares and stores messages instead of sending them:

```
"$HERMES_PY" core/rubyctl.py mode shadow
"$HERMES_PY" core/rubyctl.py mode            # shows: mode shadow (...; set by <you> at <time>)
```

Every mode switch is stamped and appended to `~/.hermes/profiles/ruby/workspace/mode-history.jsonl`.

## 2. Freeze Ruby: HOLD

```
"$HERMES_PY" core/rubyctl.py hold            # writes workspace/HOLD
"$HERMES_PY" core/rubyctl.py status          # shows: hold: ON
"$HERMES_PY" core/rubyctl.py unhold          # removes workspace/HOLD
```

While `HOLD` exists, each tick records `held` and changes nothing else, and the shadow digest does nothing.

Ruby can also put itself on HOLD and back to practice mode (a lane or privacy violation at the send gate, a send into
the wrong chat, a duplicate send). `rubyctl.py status` then shows `hold: ON` and the mode is `shadow`. After you have
looked at the cause, resume with `unhold`, and only then, if you want live messages again, `mode pilot`.

## 3. iMessage service stop

When iMessage is bound and a message went out as SMS/RCS (or downgraded), Ruby writes
`workspace/imsg/SERVICE_STOP`. While that file exists every send is refused on every channel, and each refusal is
listed in `workspace/imsg/SERVICE_STOP.refused.jsonl` (time, reason, reference; never the message body).
`unhold` does not clear it. Only you remove it, by deleting the file, after you have checked the cause.

## 4. Pause the scheduled jobs

Job ids are printed by `rubyctl.py status` (`jobs {'tick': ..., 'digest': ..., 'dream': ...}`). Pausing uses Hermes'
own cron command for the `ruby` profile:

```
HERMES_HOME=~/.hermes/profiles/ruby hermes cron pause <job id>
HERMES_HOME=~/.hermes/profiles/ruby hermes cron resume <job id>
```

A paused job never runs. If you use the [check monitor](USER-GUIDE.md#get-an-alert-when-checks-stop), turn it off first:
it reports a paused job as stopped checks. Missed fires are not replayed after a resume (`catch_up` is off for every Ruby job).

## 5. Undo Ruby Controls settings

Delete `~/.hermes/profiles/ruby/workspace/controls/settings.json`. At its next tick Ruby returns to its installed
behaviour. To remove the plugin itself, see "Install / rollback" in [controls/README.md](../controls/README.md).

## 6. Go back to an earlier Ruby version

**If you have used Spaces**, follow [the rollback checklist](SPACES-MOBILE.md#go-back) before running the commands
below. Keep chat, the dashboard and scheduled work stopped. Exclude `workspace/controls/spaces_chat.json` and its
`.part` file from restores. A saved address can reappear in chat even with no Spaces store. After the last restore,
run `spaces links remove` and require `spaces links status` to report `"mode": "off"` before restarting chat. If the
older version has no Spaces command, verify both files are absent and repeat the remove/status check on the next
Spaces-capable upgrade before chat starts. Set an address again only by explicit choice.

**If Ruby cannot verify `workspace/spaces`**, install, upgrade, enable and uninstall can refuse. Keep Ruby on HOLD
and stop all consumers (dashboard, chat, gateway, scheduled jobs and news workers). Wait for running work to exit.
Check the physical workspace and ownership without following links. Never remove `HOLD` or `.review-epoch` by hand.

- **Interrupted first enable, no backup.** Only if you can independently establish that the name was absent before
  this attempt, the attempt created the private directory, and it is empty or contains only a private, single-link
  regular zero-byte `state.sqlite3`, the owner can manually rename the whole directory to a new,
  unused location outside the workspace on the same filesystem, under an owner-only parent. Preserve it intact;
  do not overwrite, merge or delete anything. Verify the original name is absent. Retry the intended lifecycle
  operation with consumers stopped. For a fresh enable, resolve the interruption first and use normal Resume only
  when safe and authorized: `enable` itself refuses on HOLD. Keep other consumers stopped until setup is verified.
- **Lost database, surviving `.review-epoch`:** `spaces status`, `spaces disable` and `spaces owner --clear`
  return `recovery_required` when the store is missing or empty and the epoch remains. This is **not** a revocation.
  Other storage errors are not receipts either. Prefer a verified matching backup: restore the private store and
  epoch together with consumers stopped, then repeat the [rollback checklist](SPACES-MOBILE.md#go-back), including
  fresh disable, owner clearance, link removal, news cancellation and handoff retirement **after** the last restore.
  If there is no matching backup, see below.
- **Known interrupted news check on a verified installation:** keep consumers stopped and an indefinite HOLD on.
  Use the [fixed checkout against the existing profile](NEWS-WORKER.md#recover-an-interrupted-news-check)
  before retrying an upgrade or uninstall. Do not delete check files yourself.
- **Anything else or unknown ownership:** leave it in place. A name or file size alone proves nothing. A zero-byte
  news database, journals, `.review-epoch.*.tmp` or `briefs/*.part` are not the first-enable case. Do not adopt,
  move or delete unknown state or change permissions to pass a check. Without a verified recovery path, stay stopped.

**What Resume and automatic expiry check.** When `.review-epoch` survives, Ruby checks `state.sqlite3` before
advancing the epoch and removing HOLD. A missing file, link, empty file, short header, incomplete page, missing
page relative to the header, or unrelated database without the expected markers leaves both files in place.
This is a check on **removing the marker**, not an extension of a timed pause. Keep consumers stopped during recovery.

Ruby reads at most 192 KiB from the start of the single-link regular file, without opening SQLite or taking a
Spaces lock. On POSIX an isolated local Python child reads the bytes so closing its descriptor cannot drop the
caller's SQLite locks. The check expects a rollback-format SQLite header, user version 1, matching change counters,
whole pages matching the declared file size, the initial `store` schema signature and a single leaf cell on page
2 or 3 with a 64-hex identifier followed by this workspace path's digest near the start of the cell. It can refuse
while a file is changing, if the reader cannot run, or for an unfamiliar layout. Retry only after quiescing writers
and verifying the store. Do not substitute a placeholder, edit the header or remove an unexpected file to get past it.

This screen **does not prove a matched restore**. It does not check the entire schema, other pages, journal,
all permissions or backup history. A stale same-workspace copy, forged markers or damage elsewhere can pass.
The epoch contains no database identity. With an unexpected nonempty file and no verified matching backup,
stay stopped: the absent-file procedure below does not apply.

**Retire a known orphan without a backup (offline, owner only)**

Use this only if `state.sqlite3` is **absent**, you independently recognize the whole private tree as this profile’s
Spaces data, and you accept starting over with no Spaces entries or permissions. A missing mount, an unfamiliar
file, a damaged epoch or uncertainty about ownership means stop. This procedure cannot revoke a lost database.
Never put the retired tree, an old database or sign-in state back into service. Keep today’s session revocations,
authentication keys and password settings. If a matching copy turns up later, treat it as still enabled and follow
the full stopped restore and revocation checklist above before any use.

Keep every consumer and automatic restart stopped throughout. In a private terminal use the matching checkout’s
repository root and Hermes Python. Export `HERMES_HOME` and `RUBY_HOME` as the same physical `.../profiles/ruby` **profile**,
not the parent Hermes root. Use [the Spaces command](SPACES.md#turn-it-on) for this same profile. Confirm HOLD
is on; if needed use `rubyctl.py hold` with the correct Hermes root. Run `spaces links remove` and require
`spaces links status` to say `"mode": "off"`. Do not clear a separate safety stop to do this.

Set `ARCHIVE` to a **new**, absolute directory name under a trusted, owner-only directory outside Hermes on the
same filesystem. Ensure exclusive access and no links or nested mounts. Check both paths at the prompt. Type
`RETIRE` only to authorize this one whole-directory rename, including hidden files, news and handoffs. Nothing
is copied into a new store. The HOLD lock covers the rename, not other writers; stopping them is essential.

<!-- offline-orphan -->
```bash
"$HERMES_PY" -I -B -c '
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "core"))
from ruby import hold_lock
from ruby.missions import permissions
from ruby.spaces import cli, policy, storage

def require(ok):
    if not ok:
        raise SystemExit("Stopped; check both locations and keep consumers offline")

def absent(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False

data = cli.workspace()
storage.check_workspace(data)
source = data / "spaces"
archive = Path(sys.argv[1])
require(archive.is_absolute() and archive.resolve() == archive and absent(archive))
require(data.parents[2] not in archive.parents)
permissions.check_dir(archive.parent)
print(source, "->", archive / "spaces")
require(input("Retire this lost store? Type RETIRE: ") == "RETIRE")
with hold_lock.writing(data):
    require(permissions.check_file(data / "HOLD", private=False))
    count = permissions.check_tree(source)
    require(absent(source / "state.sqlite3") and policy.checked_review_file(source / ".review-epoch"))
    require(source.stat().st_dev == archive.parent.stat().st_dev)
    require(permissions.make_private_dir(archive))
    require(absent(archive / "spaces"))
    source.rename(archive / "spaces")
    require(absent(source) and permissions.check_tree(archive / "spaces") == count)
print("Retired; HOLD remains on")
' "$ARCHIVE"
```

If interrupted or refused, keep consumers stopped and inspect both paths. Never overwrite, merge, delete or retry
blindly. Verify the intact private archive, absent original folder and unchanged HOLD. With no store, repeat
`spaces disable`, `spaces owner --clear`, `spaces status` (disabled) and `spaces links status` (off). These results
apply only to the empty active location. Keep news scheduling off. Only after all checks and separate authorization,
use `rubyctl.py unhold`; leave Spaces off unless explicitly enabled and set up again with fresh choices. Recheck
links after any lifecycle operation before restarting chat.

`upgrade` replaces Ruby's installed files with the ones from the checkout you run it from, backs up every file it
replaces under `workspace/upgrade-backups/<timestamp>/` and snapshots the profile's cron store under
`cron/backups/`. It never changes the mode. To go back, run `upgrade` from the earlier checkout:

```
"$HERMES_PY" <earlier-checkout>/core/rubyctl.py upgrade --dry-run
"$HERMES_PY" <earlier-checkout>/core/rubyctl.py upgrade
```

`upgrade` refuses when an installed file was edited by hand since install; `--force` backs such files up and replaces
them. After copying the files it runs `verify`. If that ends with `VERIFY FAILED: profile job count ...`, the files
are installed and the profile holds cron jobs added after Ruby was installed; see
[If verify fails after an upgrade](USER-GUIDE.md#if-verify-fails-after-an-upgrade).

## 7. Uninstall

```
"$HERMES_PY" core/rubyctl.py uninstall --dry-run
"$HERMES_PY" core/rubyctl.py uninstall
```

Uninstall disables `ruby_feedback` through `hermes plugins disable` before removing its files, removes exactly the jobs
and files listed in Ruby's install manifest, and moves Ruby's state (database, configs, mode history, manifest) to
`~/.hermes/profiles/ruby/ruby-archive/removed-<timestamp>/`. Other files in the profile are left alone, and the
profile itself is not deleted. That includes `workspace/controls/` (Ruby Controls settings) and, if iMessage was
bound, `workspace/imsg/`: delete them yourself if you want them gone.

Before uninstall, run `spaces links remove` and verify `spaces links status` reports `"mode": "off"` where Spaces is
available. Uninstall leaves Controls settings in place. On reinstall repeat both commands **after** restoring settings,
before starting chat, even if you do not plan to enable Spaces. If either command fails, leave chat stopped.

### Reinstalling with the archived state

To keep Ruby's history across a reinstall, copy the state back before installing. Do not copy `manifest.json` (install
refuses while one exists) or the `ideas/` directory (install refuses while unarchived Ideas state exists; its routine
jobs were removed by uninstall):

```
A=~/.hermes/profiles/ruby/ruby-archive/removed-<timestamp>
W=~/.hermes/profiles/ruby/workspace
cp "$A/config.json" "$A/mode-history.jsonl" "$A"/ruby.db* "$W/"
"$HERMES_PY" core/rubyctl.py install
"$HERMES_PY" core/rubyctl.py mode
```

Copy any other configs you had (`collectors.json`, `router.json`, `judge.json`, ...) the same way. `ruby.db*` also
picks up the database's `-wal` / `-shm` companions when the archive has them. Install keeps an
existing `config.json` as it is, so check the mode it reports: an archived `pilot` stays `pilot` (the jobs are still
created paused).

## 8. Last resort

The install manifest (`workspace/manifest.json`, or `manifest.json` in the archive) records `cron_snapshot`: a copy of
the `ruby` profile's cron store taken just before Ruby's first install, if the profile had one. Restore it only by
hand, with Hermes stopped for that profile.
