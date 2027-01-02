# Ruby Spaces

A Space is a small tracker you describe in a sentence: subscriptions, clients, a packing list, quiz cards. Ruby lays it
out, and you fill it in. On a Mac you can ask Ruby for a draft or start in **Ruby Controls → Spaces**. You don’t need a terminal to create your first tracker.

You review and confirm Space designs and manual entry edits before saving. A Space only stores and shows what you put in
it, with two optional exceptions: [Tech News](#tech-news) shows public headlines, and a Space can show a read-only list
of [your goals or research](#show-your-goals-or-research). It never sends messages, sets reminders or buys anything.

| Where | What you can do there |
| --- | --- |
| [Ruby Controls](#use-spaces-in-ruby-controls) in Hermes Desktop | Create your first local tracker on a new Mac setup, manage Spaces and choose Tech News settings |
| [The signed-in browser page](#use-spaces-in-a-browser) | Nearly everything, on a small screen |
| [Chat with Ruby](#ask-in-chat) | Ask for something and get a draft or a link. Chat can't see or change what you saved |
| [The terminal](#make-your-first-space) | Optional local setup, re-enabling a disabled store, browser enrollment, chat links and source permissions |

Spaces is a preview, and it is checked on macOS only. Treat Linux and Windows as unsupported for now.

- [Turn it on](#turn-it-on)
- [Make your first Space](#make-your-first-space)
- [What you can say](#what-you-can-say)
- [Edit without describing](#edit-without-describing)
- [Tech News](#tech-news)
- [Use Spaces in Ruby Controls](#use-spaces-in-ruby-controls)
- [Use Spaces in a browser](#use-spaces-in-a-browser)
- [Ask in chat](#ask-in-chat)
- [Show your goals or research](#show-your-goals-or-research)
- [Privacy](#privacy)
- [Back up and update](#back-up-and-update)
- [Turn it off](#turn-it-off)
- [Limits and refusals](#limits-and-refusals)
- [What was checked](#what-was-checked)

## Turn it on

**On a new setup, start in Ruby Controls on the Mac that runs Ruby.** Say “Help me track my subscriptions” in chat, or go straight to **Spaces**. If Ruby offers a tracker, you can decline. Nothing is saved to Spaces by accepting a suggestion in chat.

Ruby can offer a draft when you mention a recurring problem like “I keep forgetting when my subscriptions renew.” The chat model decides whether to ask. “Not interested” tells Ruby not to suggest another tracker in that conversation. This isn’t a permanent setting. In Goals, **Not now** dismisses the suggestion until Controls reopens. For a draft alone, even with links configured, ask for a draft without a link. The draft tool uses only the description. On tracker requests and suggestion turns, the feedback plugin leaves out its usual open-offer list so it does not mix other reminders into a layout.

1. Open **Ruby Controls → Spaces**. Choose a starter layout or describe the tracker. Try “Track my job applications” or “Help me track home renovation expenses”. You can paste a description from chat, such as “Track subscriptions with name, monthly cost and renewal date”.
2. Select **Review Space** for a typed description. Check the title and fields. Cancel if they aren’t what you want, or choose **Create Space** to save the tracker on this Mac. If the review expires or the workspace changes, review it again.
3. Add an entry and review it before saving. Browser access, data connections and news updates are separate choices.

If you previously disabled Spaces, this flow won’t re-enable it. Use the operator steps below. If Ruby is paused, don’t remove the pause just to try a tracker.

### Optional terminal setup

Run the commands in a terminal on the computer that runs Ruby. They are written for a macOS or Linux shell and need
Python 3.11 or newer. The Python that comes with Hermes works. Each setup below defines a short `spaces` command that
lasts until you close the terminal.

**With Ruby installed** (see the [Quickstart](QUICKSTART.md)):

```bash
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
RUBY_HOME=~/.hermes/profiles/ruby
spaces() { HERMES_HOME="$RUBY_HOME" "$HERMES_PY" "$RUBY_HOME/scripts/ruby_spaces.py" "$@"; }
```

**From a source checkout, with a throwaway profile.** This doesn't touch your real Spaces. Run it from the folder that
contains `core/`:

```bash
HERMES_PY=~/.hermes/hermes-agent/venv/bin/python
RUBY_HOME="$(cd "$(mktemp -d)" && pwd -P)/profiles/ruby"
mkdir -p "$RUBY_HOME/workspace"
spaces() { HERMES_HOME="$RUBY_HOME" "$HERMES_PY" core/ruby_spaces.py "$@"; }
```

The profile path must end in `profiles/ruby` and contain no symbolic links, which is why `pwd -P` is there. Ruby
ignores `RUBY_DATA` here.

Then, with either setup:

```bash
spaces enable
spaces status
```

`status` should show `"enabled": true`. `spaces help` lists every command.

## Make your first Space

`TOKEN`, `SPACE_ID`, `REV` and `ROW_ID` are placeholders. Replace them with the `token`, `id` and `rev` values from Ruby's
answers. `REV` is a plain number, without quotes.

1. Describe it. Nothing is saved yet:

   ```bash
   spaces describe --text "Track subscriptions with name, monthly cost and renewal date"
   ```

   The answer has a `summary`, the exact `change` and a `token`.

2. If the review looks right, confirm it within two minutes:

   ```bash
   spaces confirm --token=TOKEN
   ```

   Keep the `=`, because a token can start with a dash. The answer gives the Space's `id` and its revision, `rev`.
   To drop a review instead, use `spaces cancel --token=TOKEN`.

3. Add an entry, then confirm its token the same way:

   ```bash
   spaces preview <<'JSON'
   {"kind": "add", "id": "SPACE_ID", "rev": REV,
    "values": {"name": "Example Music", "monthly_cost": 1299, "renewal_date": "2027-01-15"}}
   JSON
   ```

   Amounts are whole cents, so `1299` is 12.99.

4. Look at it:

   ```bash
   spaces list
   spaces show --id SPACE_ID
   ```

Space edits raise `rev`. Tech News uses a separate feed version. Use the latest one, or Ruby answers `stale` and changes nothing. `show` returns up to 50
entries at a time; add `--offset 50` for the next page.

## What you can say

Ruby reads descriptions with fixed rules, not an AI model. If any part isn't clear, she refuses the whole request
instead of guessing. The same rules apply in Ruby Controls and in the browser.

### A new Space

Name the thing, then list what each entry holds.

| Say | You get |
| --- | --- |
| `Track books with title, author and date read (date)` | Three fields, a table and a form |
| `Track clients with name, stage (New, Talking, Won), value (money) and follow-up date, shown as a board by stage` | A board with one column for each stage |
| `Track workouts with exercise, reps, weight and date, with a chart of weight by date` | A chart |
| `Track chores with chore, done and notes. Show a checklist and progress` | A checklist and a progress bar |
| `Track invoices with client, amount and paid. Show total of amount` | A running total |
| `Flashcards with question and answer` | A quiz |
| `Create a space called "Home projects" with task, room (Kitchen, Garden), cost and done` | Your own title |

These short names start from a ready-made layout: `client pipeline`, `subscriptions`, `research on batteries`,
`packing list`, `Spanish quiz` and `scorekeeper`.

**Field types.** Ruby guesses the type from the name: "renewal date" is a date, "cost" is money, "done" is yes/no,
"quantity" is a number and "notes" is long text. Anything else is text, so "value" and "date read" are text unless you
say otherwise. Put the type in brackets to be sure:

`(text)` `(note)` `(number)` `(money)` `(date)` `(yes/no)` or a list of choices such as `(New, Talking, Won)`

**Views.** Table, form, checklist, notes, board, chart, total, counter, progress and quiz. A board needs a field with
choices. A chart needs a number or money field.

Put a name in double quotes if it contains "and" or a comma.

### A change to a Space

```bash
spaces redesign --id SPACE_ID --rev REV --text "Add category (Home, Work) and show total of monthly cost"
```

Then confirm the token. These work on the subscriptions Space above:

| Say | Result |
| --- | --- |
| `Add a due date` | A new field |
| `Add Family to category` | One more choice, once the category field exists |
| `Add a chart of monthly cost by name` | A new view |
| `Rename Name to Service` | A new label; entries stay |
| `Call it Bills` | A new title |
| `Move the form to the top` | A new order |
| `Remove the table` | One view fewer; entries stay |

### What Ruby refuses

| Request | Answer |
| --- | --- |
| `Track invoices with client and amount and email me when one is overdue` | `unsupported`: Spaces can't act |
| `Track my mood every day` | `unsupported`: Spaces has no schedule |
| `Track things` | `needs_fields`: say what each entry holds |
| `Remove monthly cost` (as a change) | `would_lose_data`: words can't remove a field |
| `Show it as a board` (without a choice field) | `needs_options` |

## Edit without describing

`spaces preview` takes one change as JSON. Confirm each preview separately. Except for `create`, each needs the
Space's `id` and latest `rev`. Get `ROW_ID` from `spaces show`.

```json
{"kind": "add", "id": "SPACE_ID", "rev": REV, "values": {"name": "Example Cloud", "monthly_cost": 299}}
{"kind": "update", "id": "SPACE_ID", "rev": REV, "row": "ROW_ID", "values": {"monthly_cost": 1399}}
{"kind": "update", "id": "SPACE_ID", "rev": REV, "row": "ROW_ID", "values": {"renewal_date": null}}
{"kind": "remove", "id": "SPACE_ID", "rev": REV, "row": "ROW_ID"}
{"kind": "undo", "id": "SPACE_ID", "rev": REV}
{"kind": "preferences", "id": "SPACE_ID", "rev": REV, "pinned": true, "visibility": "weekdays"}
{"kind": "duplicate", "id": "SPACE_ID", "rev": REV}
{"kind": "archive", "id": "SPACE_ID", "rev": REV}
{"kind": "restore", "id": "SPACE_ID", "rev": REV}
```

- **Values:** use the field's `key` from `show`. Dates look like `"2027-01-15"`, yes/no is `true` or `false`, and a choice
  must match exactly. Every field is optional. In an update, `null` clears a field.
- **Undo** reverses only the latest change made by hand. There is no redo.
- **Visibility** is `always`, `weekdays`, `weekends` or `hidden`. It decides what the Controls and browser pages list
  first. It doesn't protect anything, and `spaces list` still shows every Space that isn't archived.
- **Archive** hides a Space and keeps its entries. `spaces list --archived` shows archived Spaces.

To keep your words out of the shell history, save the JSON in a file and run `spaces preview < change.json`. The change
`{"kind": "describe", "text": "..."}` does the same as `spaces describe`.

**Reuse a layout.** Export it:

```bash
spaces export --id SPACE_ID
```

Then put the `definition` from the answer into `{"kind": "create", "definition": ...}` and preview that. A template never
contains entries. It does contain your title, field names and choices. Ruby refuses to export those if she spots an
email address or a long number, but she can't recognize people's names. Read it before you share it.

## Tech News

Tech News is a Space that shows public technology headlines, with your bookmarks and a short “What matters to you today”.

1. In **Spaces**, type “Make a Space about tech news” in the box at the top and press **Ask Ruby**. Pick the coverage, then
   review and confirm.
2. Press **Refresh** (`refresh`) to queue a request for up to an hour. This authorizes the [worker](NEWS-WORKER.md)
   to fetch public feeds and optional pictures, even if daily updates and the morning brief are off. It doesn't
   turn either on. The worker runs only if you start or schedule it.
3. Add or remove a local bookmark (`save` or `unsave`) with one press. Like Refresh, these actions need no review
   token. On trusted Desktop and in the approved signed-in browser, Ruby checks access and the current feed version.
   If the feed has changed, reload it before trying again.
4. Open **News settings** in Ruby Controls or **Coverage and updates** in the browser to change coverage, topics,
   daily updates, the brief or the time zone. Review the settings Ruby returns and confirm in the same session
   within two minutes. A change to the feed or Space means you need a new review.

| Coverage | What you get |
| --- | --- |
| Daily top headlines | The main stories from TechCrunch, The Verge and Ars Technica |
| AI only | The AI feeds of TechCrunch and The Verge, keeping only stories whose own text is about AI. Some can still be off topic |
| AI and startups | AI, startup and funding stories from the same two sites |
| Big Tech, gadgets and deals | Engadget and the technology and gadget feeds of The Verge and Ars Technica |

Changing the coverage clears the current headlines and the last morning brief. Your bookmarks stay.

**What matters to you today.** Add up to eight short topics or project names. Ruby compares those words, and topics that
at least two of your bookmarks share, with the headlines. She does this on your computer with fixed rules. Your topics
aren't sent to the news sites, to chat or to an AI model, and she doesn't read your other chats for it. The reasons are
suggestions, not checked facts.

**Daily update and morning brief.** Both are off until you turn them on, and either one asks for fresh headlines at about
07:00. Check the time zone for that schedule before you save. The brief stays in the Space; it isn't sent to your phone
or chat. It also needs the worker to run with [`--inbox`](NEWS-WORKER.md#the-morning-brief). Times on the page follow the
device you read on.

**What leaves your computer.** The worker downloads feeds, and small pictures if Pillow is installed, from a fixed list of
publishers. They see your internet address and that a feed reader asked. Without a picture, the page shows a built-in
illustration. Opening a story takes you to the publisher's own site.

## Use Spaces in Ruby Controls

Open **Ruby Controls** in the Hermes desktop app on the computer that runs Ruby. **Spaces** appears between
**Goals & routines** and **Style**. If you turned Spaces on while the page was open, reopen the page.

You can ask in plain words, start from a template, build a Space by hand or paste a template. Review and confirm
Space edits and manual entries. For one-press news actions, see [Tech News](#tech-news). These limits apply:

- Re-enabling a disabled store, turning Spaces off, approving the browser account, chat links and connecting goals or research work only in the
  terminal.
- A desktop app connected to Ruby on another computer through a remote sign-in is refused.
- Controls checks Ruby's files against the versions it was released with. Update Ruby and Controls together, and keep
  the checkout you installed from in place. An edited or mismatched file closes Spaces in Controls.

## Use Spaces in a browser

The browser page is laid out for small screens, but it hasn't been checked on a real phone. It needs three things: a
Hermes dashboard that **requires sign-in** and serves the `ruby` profile, the current Ruby Controls plugin, and your
sign-in approved as the owner. Being signed in to Hermes isn't enough. The full setup, with its requirements, is in
[Open Spaces from a chat link](SPACES-MOBILE.md#before-you-start). In short:

**1. Find your sign-in details.** In the browser, sign in to Hermes, then open `/api/auth/me` on the same address. Note
`provider`, `user_id` and `org_id`.

**2. Approve that one sign-in,** in the terminal:

```bash
spaces owner --provider basic --user-id YOUR_USERNAME
```

That is the form for Hermes' username and password sign-in. Other sign-ins also have an issuer, and some have an
organization. Only the username and password sign-in has been checked with Spaces:

```bash
spaces owner --provider self-hosted --issuer "https://login.example.org" --org-id "ORG_ID" --user-id "USER_ID"
```

All four values must match your sign-in exactly. Leave out `--org-id` if `org_id` is empty. `/api/auth/me` doesn't show
the issuer. For `self-hosted` it is normally the issuer address in your Hermes sign-in settings, and for `nous` it is the
Nous portal address. Ruby can't tell you that a value is wrong: the command succeeds, and the page stays closed.

**3. Open the page,** after signing in:

```text
https://YOUR-HERMES-ADDRESS/api/plugins/ruby-controls/spaces/mobile
```

If you're signed out, you see an error instead of a sign-in page. Sign in to Hermes, then open the address again in the
same browser.

- There is one owner. Approving another sign-in replaces the first. `spaces owner --clear` closes the page to everyone.
- Anyone who can use that sign-in can read and change your Spaces, and can reach other Controls features and
  Hermes pages. Conversation Memory rejects browser sessions. [What to do if you lose a phone](SPACES-MOBILE.md#if-a-phone-is-lost)
- On this page you change a layout with words or by pasting a template, not field by field.
- If the connection drops while you confirm, check the Space before you try again. It may already be saved.

<a name="ask-ruby"></a>
<a name="draft-in-chat"></a>

## Ask in chat

Chat never opens or changes your saved Spaces, because Hermes doesn't tell Ruby who sent a message. What you get depends on
whether you set up links.

**Without links,** ask in plain language for a tracker in Ruby chat. If your chat doesn’t offer the tool, use `/spaces` followed by a description for a draft layout:

```text
/spaces a subscription tracker with name, monthly cost and renewal date
```

Chat does not save the tracker. Copy the description into **Ruby Controls → Spaces** on the Mac running Ruby, review the proposed layout and confirm there. A browser needs separate setup.

**With links,** you can use your own words, with or without `/spaces`. Ruby shows what she understood and gives you a link
to your signed-in page, where you review and confirm:

- “I want a space about tech news”
- “Open Tech News”
- “Add Netflix at $24.99 a month to Subscriptions”
- “Add a chart of cost to Subscriptions”

Links need your own private HTTPS address and a few setup steps: [Open Spaces from a chat link](SPACES-MOBILE.md).

Ruby understands one request at a time, in English. Your message and her answer may stay in the chat's history. In ordinary
chat they also go to the chat model set for the `ruby` profile, which may be hosted. Leave private details out.

## Show your goals or research

A Space can also show a read-only list from Ruby. Connect one source to one Space:

```bash
spaces grant --id SPACE_ID --rev REV --source goals
spaces revoke --id SPACE_ID --rev REV --source goals
```

These two act at once, without a review, and both raise `rev`. The source is `goals` or `research`. A Space shows one
source, so granting the second replaces the first.

- Goals must be on in Ruby. Research also needs research mode on with the web allowed, and shows only web research for a
  goal that may be shown. Otherwise the answer is `source_unavailable`.
- Only a title and a short status appear, for up to 50 items. Goals marked as work are left out, and so are titles Ruby
  recognizes as work. She can miss some.
- Ruby reads the source each time you open the Space and doesn't copy its text into Spaces. If she can't check the source
  safely at that moment, the list is missing.
- Anyone who can open the Space sees the list, including the approved browser owner. Copies and templates don't carry the
  connection.

## Privacy

Use the same physical workspace path and capitalization in the terminal and in Hermes. A differently spelled
path may be treated as a move, even on a case-insensitive Mac. If you see `wrong_profile`, check the path before
running `enable` again: enabling a moved store clears the approved browser identity and source grants.

If you lose access while editing, the page discards open forms, including unsaved typing, when it receives
the refusal. It cannot retract content already seen, copied or captured. A paused device may display its last
view until the next request. Close it before handing your device to someone else.

A pause ends pending reviews and one-time proposal links, even if nobody opens Spaces during the pause.
After resuming, ask for a new proposal. A saved bookmark still works after you sign in. Your entries, grants,
saved stories and news preferences are unchanged. A review started after a timed pause has already expired
remains usable when Ruby later clears that expired pause, subject to its normal time limit and sign-in checks.

A messaging STOP is not a lock on saved Spaces. Use HOLD to pause access or disable Spaces to revoke source
grants. Scheduled refresh follows Ruby’s available check-in slots and skips quiet or fenced periods. Opening a
Space rechecks its source. A normal check-in result alone does not verify that a source refreshed.

- **Where it is:** `workspace/spaces/state.sqlite3` in the `ruby` profile. File permissions limit it to your account on
  the computer, but it is **not encrypted**. Any program running as you can read it or run these commands, including an AI agent with
  terminal access.
- **What leaves the computer:** Spaces uses no AI model and sends nothing, apart from the requests of the
  [Tech News worker](#tech-news) if you run it. The browser page sends your Spaces to the
  signed-in browser through your Hermes address, so use HTTPS. If you ask an AI agent to run `spaces show`, its model
  sees your entries.
- **Secrets:** Ruby refuses text that looks like a password, key or token. The check misses some, so don't store secrets
  in a Space.
- **Deleting:** you can remove entries but not a whole Space. Undo keeps a removed entry until your next change to that
  Space. Uninstalling Ruby moves the file to `ruby-archive`; it doesn't erase it.

## Back up and update

Before you update, stop the [news worker's schedule](NEWS-WORKER.md#schedule-it) and everything that serves the `ruby`
profile. Then copy the whole `workspace/spaces` folder to a private place. It holds your Spaces, headlines, bookmarks and
the last brief. Update Ruby and Ruby Controls together.

After you change something with a newer version, going back to an older one can need the matching copy of the data too. A
copy also brings back old permissions, so follow
[Go back to an earlier version](SPACES-MOBILE.md#go-back) even if you never used links.

## Turn it off

```bash
spaces disable
```

This closes Spaces everywhere, cancels open reviews and disconnects goals and research. Your Spaces and the approved
browser owner are kept for the next `spaces enable`. Connect goals or research again if you want them.

While Ruby is paused or on [HOLD](RECOVERY.md#2-freeze-ruby-hold), Spaces can't be read or changed. `status`, `disable`, `revoke` and
`owner --clear` still work.

## Limits and refusals

Up to 50 Spaces, including archived ones, with 2,000 entries each. A Space has up to 24 fields and 12 views. Text holds
2,000 characters and a note 8,000.

A refusal looks like `{"ok":false,"code":"stale"}`. A ticket or review can be used up even on refusal.

| Code | What to do |
| --- | --- |
| `disabled` | Run `spaces enable` |
| `held` | Ruby is on HOLD; lift it first |
| `stale` | Reload the feed for news actions; for Space edits, run `spaces show` and use the new `rev` |
| `expired`, `unknown_token` | Review the change again |
| `already_applied` | It was saved the first time; don't repeat it |
| `ambiguous`, `unsupported`, `needs_fields` | Say it more simply, or name the fields |
| `data_loss`, `would_lose_data` | The change would drop filled-in values |
| `secret` | Take out the password, key or token |
| `not_enrolled` | Approve this sign-in with `spaces owner` |
| `wrong_profile`, `no_workspace`, `unsafe_path` | For `wrong_profile` in a browser, first reopen the dashboard link without a `?profile=` query. Otherwise check `RUBY_HOME` and exact capitalization before re-enabling: a moved workspace loses grants and browser approval |
| `usage` | A flag is missing or misspelled; see `spaces help` |

## What was checked

The terminal commands, JSON changes and example phrases in this guide were run on macOS against throwaway profiles with
invented data and no network. The installed setup was checked with a copy of the files the installer ships, not by
running the installer.

The browser page was opened on a Mac in a phone-sized window with a real Hermes 1.1.2 username and password sign-in and
no saved Spaces. [Details](SPACES-MOBILE.md#what-was-checked)

Not checked for this guide: a real phone, a live Ruby install, real news sites, Linux and Windows. The Controls section
describes what the code does.
