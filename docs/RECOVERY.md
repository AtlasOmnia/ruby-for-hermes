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
