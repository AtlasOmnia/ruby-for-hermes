# Quickstart: practice mode

Optional: after setup, try [prep work with offline example data](MISSIONS.md). No message delivery is required.

These instructions are for macOS. On Linux or in Docker, use the [Linux guide](LINUX.md). On Windows 11, use the [Windows guide](WINDOWS.md), a practice preview.

This guide installs Ruby in practice mode, where Ruby prepares offers and briefs and stores them instead of sending
them. (The evening digest, a review of what Ruby would have sent, is still posted in practice mode to a Telegram
chat you configured; leave Telegram unconfigured while you practise.) Start
with Part A, a throwaway Hermes home that you delete afterwards. Move on to Part B (your real `ruby` profile) only when
you are comfortable with the commands and with [RECOVERY.md](RECOVERY.md).

Run every command from the repository root (the directory that contains `core/` and `controls/`).

## Before you start

- macOS with Hermes installed.
- `rubyctl.py` must run under Hermes' own Python, because it uses Hermes' cron store API and its YAML reader (PyYAML or `ruamel.yaml`):

  ```
  HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
  "$HERMES_PY" --version          # 3.11 or newer
  ```

  If Hermes lives somewhere else, point `HERMES_PY` at its venv and set `HERMES_AGENT_DIR` to the Hermes checkout.
- Install runs one Hermes CLI command for you: `hermes plugins enable ruby_feedback`, with `HERMES_HOME` set to the
  `ruby` profile only. `RUBY_HERMES_BIN` overrides which `hermes` binary is used. The first time a plugin is
  enabled, that command needs internet access: Hermes downloads files for its plugin environment.

## Part A: practice in a throwaway Hermes home

For a **no-install preview**, try the [sample briefing](../demo/README.md) instead. Steps 1–2 below only prepare a temporary profile and preview the install. **Stop before step 3** if you want to avoid dependency changes. The temporary profile is not a sandbox: enabling the plugin can update your installed Hermes dependency environment and download files. Use a separate test installation for a fully isolated rehearsal.

1. Create the throwaway home and an empty `ruby` profile directory in it:

   ```
   SANDBOX="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/ruby-practice.XXXXXX")" && pwd -P)"
   mkdir -p "$SANDBOX/hermes/profiles/ruby"
   ```

   `pwd -P` matters: rubyctl refuses a Hermes home reached through a symbolic link (`REFUSED: redirected Hermes
   home`), and macOS temporary directories sit under `/var`, which is one. Without the profile directory, install
   refuses with `REFUSED: profile 'ruby' does not exist`.

2. See what install would do. Nothing is written:

   ```
   "$HERMES_PY" core/rubyctl.py install --dry-run --hermes-home "$SANDBOX/hermes"
   ```

   The plan ends with the config line `mode shadow (practice mode, install default; ...)` and three jobs
   (`[ruby] Tick`, `[ruby] Shadow digest`, `[ruby] Dream`), each `PAUSED until explicit opt-in`.

3. Install:

   ```
   "$HERMES_PY" core/rubyctl.py install --hermes-home "$SANDBOX/hermes"
   ```

   Expect `jobs: created PAUSED (practice default)`, `hold: off`, `mode shadow (ramp week1; set by install-default
   ...)`, `plugin ruby_feedback: enabled` and finally `VERIFY OK`.

   This step needs internet access the first time (see [Before you start](#before-you-start)); offline it ends
   with `plugin enable failed` and `VERIFY FAILED`.

   If you see `plugin enable failed` or `VERIFY FAILED`, stop here. Files and paused jobs may already exist. Keep them paused. To remove the partial practice install, preview with `"$HERMES_PY" core/rubyctl.py uninstall --dry-run --hermes-home "$SANDBOX/hermes"`, check that it targets the temporary profile, then repeat without `--dry-run`.

4. Look around (all read-only):

   ```
   "$HERMES_PY" core/rubyctl.py status --hermes-home "$SANDBOX/hermes"
   "$HERMES_PY" core/rubyctl.py mode --hermes-home "$SANDBOX/hermes"
   "$HERMES_PY" core/rubyctl.py rhythm status --hermes-home "$SANDBOX/hermes"
   ```

   With no Telegram credentials, `status` ends with `telegram admin check skipped: no Telegram credentials / home
   chat`. The daily messages (morning brief, midday check, wrap-up) ship `off`
   ([how to turn it on](USER-GUIDE.md#turn-on-the-daily-messages)). `status` also prints `firewall: environment none (legacy), strict None, store bound no, live output no_policy`:
   no `firewall` block is configured, which is normal on a new install.

5. Run one tick by hand, the way the paused `[ruby] Tick` job would:

   ```
   P="$SANDBOX/hermes/profiles/ruby"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   sqlite3 "$P/workspace/ruby.db" "SELECT decision, reason FROM ticks"
   ```

   With no sources and no model configured, the tick records `ran_noop|s1_skeleton` and does nothing else.

6. Practise the emergency stop (details in [RECOVERY.md](RECOVERY.md)):

   ```
   "$HERMES_PY" core/rubyctl.py hold --hermes-home "$SANDBOX/hermes"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   sqlite3 "$P/workspace/ruby.db" "SELECT decision, reason FROM ticks"
   "$HERMES_PY" core/rubyctl.py unhold --hermes-home "$SANDBOX/hermes"
   ```

   While the hold is on, the tick records `held|HOLD` and changes nothing else.

Steps 7–9 try [commitments](USER-GUIDE.md#deadlines-and-commitments-in-the-morning-brief),
[lasting corrections](USER-GUIDE.md#corrections-ruby-keeps) and [demo data](USER-GUIDE.md#keeping-demo-data-apart-opt-in). They use
fictional data, write only to the throwaway home, send nothing and call no model. Each command prints JSON.

7. Tell Ruby about commitments. The list feeds the morning brief's **Also today** and **This week** lines:

   ```
   CMT() { PYTHONPATH=core "$HERMES_PY" -m ruby.planning_commitments --data "$P/workspace" "$@"; }
   CMT add "Return the library books" --due "$(date -v+2d +%F)"
   CMT add "Send the signed lease" --waiting --due "$(date -v+3d +%F)"
   CMT add "Return the library books" --due "$(date -v+4d +%F)"
   CMT list
   CMT done told:return-the-library-books
   ```

   The first `add` prints `"created": true`. The same title again is the same item, and the new date counts as a
   reschedule (`"rescheduled": true`). `--waiting` records something someone owes you, shown as "Waiting on: …".
   Use `dismiss <key>` to quiet an item for its current date (`--forever` closes it), `quiet <key> --until <ISO
   time>` to pause it, and `link <key> todoist:<id>` to tie it to a source task. Ruby's own follow-ups can't be
   added here.

8. Report a correction and approve it:

   ```
   LRN() { PYTHONPATH=core "$HERMES_PY" -m ruby.planning_learn --data "$P/workspace" "$@"; }
   LRN report too_early --day-type weekday --hour 8
   LRN show <rule_id>
   LRN approve <rule_id> --digest <digest>
   LRN status
   LRN retire <rule_id>
   ```

   `report` prints `"effect": "proposed"` and a `rule_id`. `show` prints the rule's fixed wording and a 12-character
   `digest`. `approve` accepts only that digest (any other prints `digest_mismatch`) and sets the status to
   `verifying`. The other corrections are `unwanted_source --source <source>`, `too_many --max <1-5>` and
   `incomplete_unflagged --source <source>`. Chat, reactions, your notes under **What Ruby should bring up** and the model can't approve a rule.

9. Mark the workspace as demo data. This writes a `collectors.json` that holds only a policy and no sources:

   ```
   cat > "$P/workspace/collectors.json" <<'EOF'
   {"schema": "ruby-collectors/v1",
    "firewall": {"schema": "ruby-firewall/v1", "environment": "demo", "strict": true, "sources": {}}}
   EOF
   "$HERMES_PY" core/rubyctl.py firewall status --hermes-home "$SANDBOX/hermes"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   "$HERMES_PY" core/rubyctl.py firewall status --hermes-home "$SANDBOX/hermes"
   rm "$P/workspace/collectors.json"
   HERMES_HOME="$P" "$HERMES_PY" "$P/scripts/ruby_tick.py"
   sqlite3 "$P/workspace/ruby.db" "SELECT decision, reason FROM ticks ORDER BY id DESC LIMIT 1"
   ```

   The first status shows `firewall: environment demo, strict True, store bound no, live output
   refused:non_production_environment`: nothing from this workspace can be sent. The tick binds `ruby.db` to demo,
   so the second status shows `store bound demo`. With the block removed, the last tick records
   `held|firewall_store_policy_missing`. To recover, put the same block back; a bound store can't be switched to
   another environment, so use a new workspace instead.

10. Uninstall and delete the throwaway home:

    ```
    "$HERMES_PY" core/rubyctl.py uninstall --dry-run --hermes-home "$SANDBOX/hermes"
    "$HERMES_PY" core/rubyctl.py uninstall --hermes-home "$SANDBOX/hermes"
    rm -rf "$SANDBOX"
    ```

    Uninstall ends with `UNINSTALL OK: verified Ruby jobs and package removed; plugin not enabled` after archiving
    Ruby's state under `profiles/ruby/ruby-archive/removed-<timestamp>/`.

To see what a prepared morning brief looks like without connecting anything, run the [demo](../demo/README.md).

## Part B: your real `ruby` profile, still in practice mode

1. Create the profile with Hermes (`hermes profile create ruby`). Ruby never creates profiles itself.

2. Dry run, install and check. Without `--hermes-home`, rubyctl uses `~/.hermes`:

   ```
   "$HERMES_PY" core/rubyctl.py install --dry-run
   "$HERMES_PY" core/rubyctl.py install
   "$HERMES_PY" core/rubyctl.py status
   ```

   Install copies Ruby's scripts into `~/.hermes/profiles/ruby/scripts/`, creates the three jobs paused in that
   profile's cron store and enables `ruby_feedback` for that profile only. The root cron store and root plugins
   directory are never touched. A second install is refused; for a newer checkout, follow
   [Upgrading](USER-GUIDE.md#upgrading).

   Install doesn't ask questions while it runs. If you have never saved Ruby's settings, it prints
   `time zone: not chosen yet`, names your computer's own time zone the way Ruby Controls fills it in (or says it
   can't read it or can't use it) and says where to choose it: in Ruby Controls,
   under **Setup → First goal and topics → Open** (filled in with that zone, if you have no goals or notes yet) or under
   **Schedule**. Nothing is saved until you confirm it there.
   Until then Ruby uses `America/New_York`. After you save another zone, run
   `"$HERMES_PY" core/rubyctl.py reschedule` so the evening digest and overnight jobs follow it
   ([Change Ruby's time zone](USER-GUIDE.md#change-rubys-time-zone)).

3. Configure what Ruby may read. Each file lives in `~/.hermes/profiles/ruby/workspace/`; start from the examples in
   `core/config/` (`collectors.example.json`, `router.example.json`, `judge.example.json`, ...). A missing file means
   that part is off. The model router must be on loopback or an allow-listed private IP address. Before copying the
   examples, check these limits in [core/README.md](../core/README.md):

   - **Model:** the default client expects a llama.cpp router (`GET /models`, `GET /slots`, `POST /v1/chat/completions`).
     For Ollama, LM Studio or vLLM on the same machine, use the [opt-in `openai-local` recipes](LOCAL-INFERENCE.md#recipes-for-ollama-and-lm-studio);
     each was run by hand against a real server with invented data
     ([what was run](LOCAL-INFERENCE.md#what-was-run-against-real-servers)). The overnight run uses the model in that mode only if you
     [allow it](LOCAL-INFERENCE.md#let-the-overnight-dream-use-this-server).
     Without `router.json` Ruby stays model-free and still runs in practice.
   - **Apple Calendar, Reminders and travel** need the separate [Almanac Mac app](https://github.com/AtlasOmnia/almanac#build-and-try-it). Review each under
     [the Almanac card in Controls → Setup](PROVIDERS.md#almanac-on-macos). Without it, omit `reminders`
     and `travel`. Omit `calendar` too unless using Google Calendar. An unreadable calendar skips the tick.
   - **Gmail, Google Calendar and Todoist:** see [optional hosted readers](CONNECTORS.md). No Google Contacts.
   - **Proactive Google brief:** off after install. To try it, follow
     [the opt-in steps](CONNECTORS.md#google-proactive-brief-beta-4-opt-in-off-by-default); it uses its own
     `google_brief.json`, not `collectors.json`, and shows lines only in your private terminal.

   Optional: once the sources are in place, you can mark this workspace as production. Ruby then
   refuses demo or test inputs, and its store is tied to production:

   ```
   "$HERMES_PY" core/rubyctl.py firewall provision --dry-run
   "$HERMES_PY" core/rubyctl.py firewall provision
   "$HERMES_PY" core/rubyctl.py firewall status
   ```

   This adds a strict `production` `firewall` block to `collectors.json` (declaring a configured bills file or
   Obsidian vault as production) and binds `ruby.db`. It refuses a source pointed at a test endpoint or a
   non-production block. After that, keep the `firewall` block whenever you edit `collectors.json`. If you remove
   it, or copy an example file over it, every tick is held (`held|firewall_store_policy_missing`) until you put it
   back. `install --production` does the same at install time, before any sources exist.

4. Let the jobs run, still in practice mode. Job ids are printed by `rubyctl.py status`:

   ```
   HERMES_HOME=~/.hermes/profiles/ruby hermes cron resume <job id>
   ```

   In practice mode Ruby still prepares and stores messages only. The evening digest (what Ruby would have
   sent) can only reach a messaging channel you configured; leave Telegram unconfigured while you explore.

5. Going live is a separate decision: read "Live mode safety" in [core/README.md](../core/README.md) first, then
   `"$HERMES_PY" core/rubyctl.py mode pilot`. Going back is `mode shadow`.

## Ruby Controls (optional)

Ruby Controls is a desktop settings page for the `ruby` profile. To use it, follow
[Using Ruby Controls](../README.md#using-ruby-controls). Installing it, how it saves (Ruby checks every change before
anything is written) and its rollback are described in [controls/README.md](../controls/README.md). It never changes
Ruby's mode, permissions, sources or grants.
