# Strategy, resumable work and curiosity

What if you have three hours a week to improve your finances? This example compares a review of recurring expenses with taking extra shifts. Change the fictional time allowance to eight hours and see which options now fit. A second example uses a language-learning goal. A third checks a favorite musician against two performers with the same name.

## Run the examples

From the root of this branch with Python 3.11 or newer:

```sh
cd lab
python3 -B demo.py
python3 -B demo.py --json
```

No installation, accounts, model or network access required. The first command prints the briefs. The second includes worksheets, comparisons and evidence references. Each run uses temporary local SQLite files and removes them on exit. Use fictional data only.

To try the time change, edit `answer` in a copy of `finance.json` from `3` to `8` and run the demo from that copy of the lab. The language example should not change.

## What the code does

- **Strategy:** validates scripted options for an accepted goal, checks prerequisites, and flags missing information. Selecting a strategy does not start work.
- **Execution:** simulates a separate owner approval, saves a worksheet, closes and reopens the database, then compares options after an answer. A prepared brief does not mean the user has achieved the goal.
- **Curiosity:** checks a scripted interpretation against a fictional statement, builds a question, compares supplied listings and excludes a namesake. The same statement marked as forwarded produces no proposal. Withdrawing the interest removes the note.

The [day preview](../core/docs/day-preview.md) is a separate experiment. Neither preview sends messages, schedules jobs or changes installed Ruby. The lab does not infer real authorship, browse the web or measure AI judgment. The `ruby3.*` schema names are experimental record formats, not a release number or a supported API.

## Developer checks

From `lab` in a disposable Python environment that already has pytest:

```sh
python3 -B -m pytest -q -p no:cacheprovider
```

The recovery tests intentionally terminate their own child processes. Tested on macOS. The fixture host supplies trusted metadata and must call `execution.sync_goal` with a higher revision on every goal change. Dismissal suppresses the whole entity in that notebook. Numeric wording checks cover numerals and some English quantities only. Restoring an entire old database can roll back counters and permissions. This prototype is not a secure store for personal information.
