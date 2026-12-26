# Proactive intelligence: offline day preview

A meeting gets cancelled. Could the newly free time fit an activity the user cares about? This experiment looks for possible connections, protects time for existing tasks and suggests opportunities from a **fictional local list**. It does not browse the web, send messages, update tasks or use an AI model.

## Run the example

From the root of this development branch, with Python 3.11 or newer in a POSIX shell:

```sh
cd core
python3 -B -m ruby.day_preview < docs/day-preview.jsonl
```

No setup or credentials are required. Use only invented data. Each output line corresponds to one input snapshot:

1. `links` flags a possible match between a pottery task and a calendar notice. It does not mark anything complete.
2. A cancellation opens an hour. `leads` proposes a 30-minute watercolor lesson that fits alongside existing obligations.
3. The same opportunity is still in `current` but is not announced again.
4. The user withdraws the interest. `withdrawn` removes the opportunity.

The program reads one complete snapshot per line, not a live calendar. State lasts only for this process. A new process starts a new day with no prior findings. The separate `selective_*` research modules explore supporting evidence for a single target. The day preview never promotes a guessed match to a verified link or passes it to a model.

## Contributing

Useful examples include ambiguous task names, recurring events, conflicting references and short gaps between meetings. Include a minimal fictional input and the expected outcome. Please do not post actual calendars, messages, account identifiers or credentials.

## Input and output reference

**Trusted synthetic fixtures only.** Input labels are not permissions. This is not an authorization system. Do not connect this preview to live data. Each line is a JSON object with exactly: origin synthetic, lane personal, owner, authorized true, coverage complete, observed, now, until, items. One observation time for the whole snapshot, in UTC seconds. `observed` must not be later than the snapshot’s `now` or more than 900 seconds before it. The demo uses the supplied timestamps. Time never goes backwards. [now,until) is a declared waking window up to 24h. The author must encode any sleep, breaks, travel and unavailable periods as active events. Complete coverage is assumed, not detected. Invalid input closes the entire stream, discarding all findings, not just the affected source. 65536 bytes per line including newline, unique JSON keys.

Items: exact id, owner, kind, status, title, start, end, minutes, rev. IDs/owner: 1–32 lowercase ASCII alphanumerics/underscore, opaque, not derived from text. Owner and kinds immutable. 64 IDs lifetime: every snapshot must repeat all previous IDs with explicit terminal rows; changes require higher revision. Terminal records final. Numbers are integers, 1..2147483647 except zero minutes for events and interests. start before end. Titles 1–160 printable nonblank characters without angle brackets or scrubber-detected secrets. Never put real data here. Output includes IDs, status codes and times, not original prose.

* task open → done/dropped; minutes 1–480. Start is eligibility, end deadline. `due` marks unchanged future starts crossed while open, not overdue. Overdue demand counts against the remaining day. `overloaded` proves a shortage via cumulative demand or an individual nonfitting task; false is not proof of feasibility. A conservative first-fit reservation protects contiguous time for all open tasks due by until, including future starts. If that fails, withhold leads even if overload is uncertain. Tasks due beyond the horizon are excluded.
* event active → cancelled. `gaps` means no known calendar blocker, before task reservations. `freed` is actual released time inside both horizons after other events. `links` changes report only possible matches, never identity, proof, instructions or outbound subjects. Possible matches are never treated as verified links. Only events ending after now are considered, including cancelled evidence. Event start must be no later than task deadline and event end after task start. Shared reference or conservative English word overlap, with ambiguity protection. One unrelated new record can change term distinctiveness. `retired` drops old links.
* interest explicit → withdrawn; resource available → withdrawn, minutes 1–480. Discovery scans supplied local opportunities, not the web. Any withdrawn interest vetoes related positive statements for this stream. Uses English lexical overlap and conservative exclusion cues, not semantic understanding. False positives and missed synonyms remain possible. A blocked topic or overlapping task/event can hide valid leads. Up to three nonoverlapping leads, newly freed slots first, then strength, coverage, time and IDs. `leads` are newly active interest/resource pairs; `withdrawn` removes pairs. `current` replaces the entire preview every line, including clock shifts. `state` describes finding changes, not every change of time or capacity. There are no notifications.