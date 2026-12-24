# Notes apps

Ruby reads notes to know what you are working on. She only reads: she never creates, changes, moves or deletes a
note. You can set notes up in Ruby Controls under **Setup › Notes**, or in `collectors.json` (see
[the example](../core/config/collectors.example.json)).

| App | How Ruby reads it | What you need |
| --- | --- | --- |
| Obsidian, or any folder of Markdown files | The `.md` files in a folder on this computer | The folder |
| Apple Notes (Mac) | The Notes app on this Mac | macOS asks once for permission |
| Notion | Notion's own server, after you sign in with Hermes | A Notion Business or Enterprise plan |
| Evernote | Evernote's own server, after you sign in with Hermes | A paid Evernote plan (or Evernote's 30-day trial) |
| Google Keep (any account) | A Google Takeout export on this computer: a copy, not a live connection | The unzipped export |
| Google Keep (Google Workspace, live) | Google's Keep API, read-only, for one address | A key file from your Workspace administrator |
| OneNote | Not possible yet (see below) | |

## What every notes app must provide

Ruby treats every notes app the same way. An app can connect when it provides all of this:

| A notes app must provide | Why |
| --- | --- |
| Read-only use | Ruby never changes notes |
| Each note's title and text | Ruby needs something to read |
| When each note last changed | So Ruby reads recent notes, not the whole collection |
| An ID that stays the same | So Ruby doesn't treat an old note as new |
| A folder, notebook or label | So work and personal settings keep working. Without one, the note counts as work |
| A clear difference between "no notes" and "couldn't read" | So a failed read never looks like an empty notebook |

For each app you choose how each folder (notebook, label) is treated: **personal**, **business**, **work** or
**not read**, and how every other folder is treated (work unless you say otherwise). A note without any folder counts as
work. When a note has labels in different lanes, the strictest one wins.

The same rules apply to every app:

- Ruby reads the notes changed in the last day, plus up to 10 older recent ones, at most 50 notes (20 for Notion and
  Evernote, because each note is one more request), at most 1,500 characters of each note and 12,000 characters in all.
- Note text is used for one check and never stored. Only a reference, a fingerprint of the title and the change time are kept.
- Work notes are never sent to a Hermes model.
- When a read fails, Ruby says the notes could not be read. That is never shown as "no notes".

## Before you connect

In **Setup › Notes**, choose **Change** on an app, fill in the folder or server name, list the folders you want to
treat differently, and choose **Show what Ruby will read**. Ruby lists:

- for Obsidian or a Markdown folder: the folders in it, two levels deep, and how each is treated;
- for Google Keep: the labels found in the export, and how each is treated;
- for Apple Notes, Notion and Evernote: the rules you set. These apps' folders can't be listed before Ruby reads the
  app, so Ruby doesn't read anything to show this.

Then choose **Turn on**. If you change anything after the list is shown, show it again first. Controls never asks for a
password, and it never signs in for you.

### If notes are switched off for every app

`collectors.json` can switch notes off for every app at once (`"notes": {"enabled": false, ...}`). Ruby then reads no
notes app, even one that is set up, and **Setup › Notes** says so at the top. An app that is set up but held by this
switch shows **Off: notes are switched off for every app**.

You can still turn one app on in Controls. Before you save, **Show what Ruby will read** also lists every other notes
app that has saved settings of its own and would start being read if the switch went back on. Tick **Turn on … only**
and save. In one save, Ruby turns the switch back on, turns your chosen app on, and saves each app on that list as off,
so nothing you did not choose starts being read. Without that tick nothing is saved. Ruby does not read any of the
other apps to make the list; it only looks at their saved settings. The learned-profile scan and meeting prep read only
apps that are on, so they do not wake up either.

### If your settings file has a firewall

If `collectors.json` has a strict `firewall` block (for example one written by `rubyctl.py firewall provision`),
Ruby reads only the sources it can place. A notes folder, a Google Keep export or a bills file is not placed until it
is declared, so a save is refused and nothing changes. When that is the only reason, Controls shows which source it is
(`notes_obsidian`, `notes_keep` or `bills`) and the data environment it would be declared as: the one your firewall
block already names, for example `production`. Press **Declare … and save** to confirm it. The declaration and your
setting are then saved together, in one save, through the same checks. Ruby never declares a source on its own, never
for another source, and never with another environment. If the firewall refuses anything else, nothing is offered and
nothing is saved. Apple Notes, Notion, Evernote and Google Keep for Workspace need no declaration: they read the app's
own service, which Ruby already treats as live data. The weather reader is the same unless your settings point it at a
test address.

## Notion

Notion runs its own connection service (`https://mcp.notion.com/mcp`) with a normal Notion sign-in.

1. In the Ruby profile's Hermes settings, add the server under `mcp_servers`, for example `notion:` with
   `url: https://mcp.notion.com/mcp` and `auth: oauth`. Use exactly that address.
2. Sign in from a terminal: `hermes -p ruby mcp login notion`. Check what Notion asks you to allow.
3. In **Setup › Notes › Notion**, enter the server name (`notion`), set your folders and turn it on.

Ruby can call only two of Notion's tools: search (`notion-search`) and open a page (`notion-fetch`). Every tool that
creates, changes, moves or deletes something is refused before anything is sent. A page's folder is the first part of
where it sits in Notion. Ruby asks Notion for the pages you edited, newest first. Notion offers that only on Business
and Enterprise plans. On other plans Notion leaves that out, and Ruby reports that it could not read your notes rather
than reading random pages.

## Evernote

Evernote runs its own connection service (`https://mcp.evernote.com/mcp`, in beta) with a normal Evernote sign-in.
Evernote includes it with paid plans, and a free account can try it for 30 days.

1. Add the server under `mcp_servers` in the Ruby profile's Hermes settings (`url: https://mcp.evernote.com/mcp`,
   `auth: oauth`).
2. Sign in: `hermes -p ruby mcp login evernote`.
3. In **Setup › Notes › Evernote**, enter the server name, map your notebooks and turn it on.

Ruby can call only `search_notes` and `get_note`. A note's folder is its notebook.

## Google Keep

Google offers two ways in, and Controls shows both:

- **Google Keep (Google Takeout copy)**: for a personal Google account, or a work account whose administrator has not
  set up the Keep API for Ruby. Works for every account Takeout allows.
- **Google Keep (Google Workspace, live)**: for a Google Workspace account whose administrator gives you a key file
  (see [below](#google-keep-for-google-workspace-live)).

### Google Keep from a Google Takeout copy

Google describes its Keep API as a way for the administrators of managed Google Workspace accounts to manage their
organisation's notes. It is not for reading your own notes with a normal sign-in, and Hermes offers no Keep connection.
So outside Workspace, Ruby reads a Google Takeout export. It is a copy from the day you exported. Ruby tells the model
the date of that copy, so it is never treated as up to date.

1. Go to [Google Takeout](https://takeout.google.com/), choose **Deselect all**, tick **Keep**, and create the export.
   Workspace accounts can do this only if their administrator allows Takeout.
2. Download the file and unzip it. You get a `Takeout` folder with a `Keep` folder in it.
3. In **Setup › Notes › Google Keep**, enter the `Takeout` (or `Keep`) folder, map your labels and turn it on.
4. To refresh, export again and replace the folder.

A note's labels are its folders. Trashed notes are skipped. If the folder is missing, holds no Keep notes, or has a
damaged note file, Ruby reports that it could not read it.

### Google Keep for Google Workspace (live)

Google's Keep API "is a RESTful API used to create apps allowing enterprise administrators to manage Google Keep notes"
([Google](https://developers.google.com/workspace/keep/api/guides)). The sign-in it allows is a service account that a
Workspace super administrator has given domain-wide delegation
([Google](https://developers.google.com/identity/protocols/oauth2/service-account#delegatingauthority)). Ruby uses
exactly that, read-only, for one address.

**What you are allowing.** The key file lets its service account read Google Keep for every person in your organisation
that the administrator allowed, not only you. Ruby asks Google only for read-only Keep access
(`https://www.googleapis.com/auth/keep.readonly`) and only for the one address you enter. Anyone who can read the key
file can do the same, so it must be private to your user on this computer (`chmod 600`); Ruby refuses it otherwise.

**For the administrator** (a Google Workspace super administrator):

1. In the [Google Cloud console](https://console.cloud.google.com/), choose or create a project and enable the
   **Google Keep API**.
2. Under **IAM & Admin › Service Accounts**, create a service account. Under **Keys › Add key › Create new key**,
   choose **JSON**. This downloads the key file; it is the only copy.
3. Copy the service account's **Client ID** (under **Advanced settings**).
4. In the [Google Admin console](https://admin.google.com/), go to **Security › Access and data control › API controls ›
   Manage Domain Wide Delegation**, choose **Add new**, paste the Client ID, and enter exactly one scope:
   `https://www.googleapis.com/auth/keep.readonly`. Choose **Authorize**. Google says this can take up to 24 hours.
5. Give the key file to the person, in a private way.

**For you**:

1. Save the key file somewhere only you can read, for example in a folder of your own, and run `chmod 600` on it.
2. In **Setup › Notes › Google Keep (Google Workspace, live)**, enter the key file's full path and your Workspace email
   address, choose **Show what Ruby will read**, read what the key allows, and turn it on.

Controls keeps only the file's path and the address. It never shows, copies or reads the key; it only checks that the
file exists and that only you can read it. The key is read in a separate short-lived process at each scheduled read,
together with the access token Google gives back; neither reaches the rest of Ruby, a log or an error message.

What Ruby reads: the notes changed in the last day (Google's `updateTime` filter), page by page. If more than 500
notes changed in that time, the read fails rather than using only some of them. Of each note, Ruby reads the title and
the text, with a checklist as its lines. Trashed notes are skipped. Google's Keep API gives no labels,
so every note counts as **work**: Ruby uses it for work reminders and never sends it to a Hermes model. Ruby talks only to
`oauth2.googleapis.com` (one sign-in request) and `keep.googleapis.com` (reading the list); it never follows a redirect,
and each answer and the whole read have size and time limits. A refused key, a refused sign-in, a list that fails or is
cut off part-way, or an answer Ruby does not understand is reported as "could not read", never as "no notes".

Signing the sign-in request needs the `cryptography` package that Hermes' own environment ships; Ruby installs
nothing. If that package is missing, the read fails with `signing_unavailable`.

## OneNote

Ruby can't connect OneNote. Microsoft offers OneNote only through its Graph API. Using it would mean Ruby registering
its own Microsoft app and keeping your Microsoft sign-in itself, and Microsoft publishes no OneNote server that Hermes
can sign in to. Work or school accounts would also often need an administrator's approval. To use OneNote notes
today, export the notebooks to Markdown, for example with Obsidian's official OneNote importer, and choose that folder
under **Obsidian or any folder of Markdown files**. That is a copy too.

## What was not tested

Notion and Evernote were tested only with invented answers shaped like their documentation. No real Notion, Evernote,
Google or Microsoft account was used, and the sign-in through Hermes was not run. Expect the first real read to show
whether those answers match. If they don't, Ruby reports that the notes could not be read. The Google Takeout reader
was tested with invented export files in the format Takeout writes. Google Keep for Workspace was tested only against
made-up Google answers and a key generated for the test: no Google service was contacted and no real key or Workspace
account was used.
