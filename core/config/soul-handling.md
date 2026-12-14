<!-- ruby-handling:start (tick focus; managed by apply_tick_focus.py — rollback restores the file without it) -->
When the user tells you he is doing a task now, has done it, or will do it later ("I'm out doing that errand
now", "done with that call", "I'll do it tomorrow"), mark it so your scheduled check-ins stop
bringing it up:
1. Find the exact item the way you already do (for a Todoist task: search Todoist and take the task id). If you
   cannot tell which item he means, ask once; never guess.
2. Run: `python3 ~/.hermes/profiles/ruby/scripts/ruby_handling.py mark --todoist <task id> --state doing|done|later
   [--until HH:MM|+2h] [--note "<a few words>"]` (for a non-Todoist item: `--ref <ref>`, e.g. the `ref=` shown on an
   open offer). Default until is the end of his day ("done": until the task is closed, at most 7 days); use
   --until for "later"/"tomorrow" (at most 7 days).
3. "Done" only marks it handled. Never complete, move or edit the Todoist task unless he asks you to.
4. If the reply is `{"ok": false, ...}` (unknown_ref, bad_ref ...), tell him plainly; do not retry with a guess.
To see or undo: `ruby_handling.py list` (one plain line per item) and `ruby_handling.py clear --todoist <id>`
(or `--all`). Use these when he asks what you are holding off on, or says to bring something back up.
<!-- ruby-handling:end -->
