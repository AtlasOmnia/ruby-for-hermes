# Open Spaces from a chat link

Ask Ruby in chat to “add Netflix at $24.99 a month to Subscriptions”, and she can answer with a link. You open it, sign
in, check the change and confirm it there. Chat can store a temporary proposal but cannot apply the edit.

This is optional, off by default, and for people who already run Hermes behind their own private HTTPS address. Without
it, [Spaces](SPACES.md) works the same in Ruby Controls, in the terminal and on the signed-in page.

> **What this version supports.** One setup, described below. [Parts of it](#what-was-checked) were checked on a Mac in a
> phone-sized browser window. Nothing was checked on a real phone, and chat links aren't supported on Linux or Windows
> yet. They open Spaces only. This is not a phone version of Ruby Controls.

- [Before you start](#before-you-start)
- [Set it up](#set-it-up)
- [Use a link](#use-a-link)
- [Check, change or remove the address](#check-change-or-remove-the-address)
- [If a phone is lost](#if-a-phone-is-lost)
- [What the link and the sign-in give away](#what-the-link-and-the-sign-in-give-away)
- [Update, or go back to an earlier version](#update-or-go-back-to-an-earlier-version)
- [If something doesn't work](#if-something-doesnt-work)
- [What was checked](#what-was-checked)

## Before you start

**Dashboard access extends beyond Spaces.** A signed-in browser can reach other Ruby Controls features and Hermes'
own pages, such as sessions and configuration. Conversation Memory rejects browser sessions.
Approving an account for Spaces protects Spaces only. Use this only if you are the only person who signs in.

Ruby doesn't create an address, a certificate, a proxy, an account or a network rule. You need all of this first:

| Part | What it must be |
| --- | --- |
| Hermes | Version 1.1.2. Other versions haven't been checked with chat links |
| Ruby and Ruby Controls | Beta 16.1, both installed from the same source |
| Dashboard | One dashboard process, started for the `ruby` profile alone, listening on `127.0.0.1` |
| Sign-in | Hermes' username and password sign-in (`basic`), and no other. Other sign-in providers haven't been checked |
| Address | A full host name that reaches the computer only over your private network, with a certificate your browser already trusts |
| `dashboard.public_url` | Exactly the same address you will give Ruby, character for character |
| HTTPS front end (a reverse proxy you run) | Passes the original `Host`, including any port, and sends `X-Forwarded-Proto: https`. No path prefix |

The front end must also:

- refuse plain HTTP instead of passing it on, and never redirect to another address;
- refuse any request with a `profile` parameter in its address, because Hermes uses it to switch profiles;
- add no sign-in headers of its own.

Give this dashboard a host name of its own. Browsers share cookies between ports on one host name, so a second
dashboard on the same name can mix up the two sign-ins.

## Set it up

Steps 1, 4 and 5 run on the computer that runs Ruby. `spaces` is the short command from
[Turn it on](SPACES.md#turn-it-on).

1. **Turn on Spaces, set a password and start the dashboard.** Set `dashboard.public_url` in the `ruby` profile's
   `config.yaml` first:

   ```yaml
   dashboard:
     public_url: https://ruby.example.net
   ```

   ```bash
   spaces enable
   hermes -p ruby dashboard password
   hermes -p ruby dashboard --isolated --no-open --host 127.0.0.1 --port 9119
   ```

   `--isolated` matters: without it Hermes opens the dashboard shared by all your profiles. Use a long password that you
   use nowhere else. Hermes 1.1 calls `hermes dashboard` deprecated; it still works, and the newer Webapp hasn't been
   checked with Spaces.

2. **Sign in from the browser you will use.** Open `https://ruby.example.net/login`. Then open `/api/auth/me` on the same
   address and note `user_id`. `provider` should say `basic` and `org_id` should be empty.

3. **Open the Spaces page once.** It should say “This sign-in can't open Spaces”, because the account isn't approved yet:

   ```text
   https://ruby.example.net/api/plugins/ruby-controls/spaces/mobile
   ```

4. **Approve that one account,** then reload the page. You should now see your list of Spaces, even if it is empty:

   ```bash
   spaces owner --provider basic --user-id YOUR_USERNAME
   ```

5. **Let chat hand out links to that address:**

   ```bash
   spaces links set --origin https://ruby.example.net --trust-private-origin --share-host-with-chat --verified-browser
   ```

   Each flag is something only you can confirm. Ruby doesn't test the address over the network:

   | Flag | You confirm that |
   | --- | --- |
   | `--trust-private-origin` | The address is yours, private and served over trusted HTTPS |
   | `--share-host-with-chat` | The host name may appear in chat, so your chat service and your chat model can see it |
   | `--verified-browser` | You signed in and saw your list of Spaces in the browser you will use |

   Ruby refuses if Spaces is off or no account is approved.

**Which addresses work.** Write the address in lowercase, starting with `https://`, with nothing after the host name or
port. Leave out the port if it is 443. Another port is fine, except 9443, which is reserved for the
[older format](#an-address-from-an-earlier-preview). Ruby refuses IP addresses in any notation, names with a single part
such as `https://ruby`, internationalized names (`xn--`), and anything with a user name, path, `?` or `#`.

## Use a link

**Sign in first, then open the link in the same browser.** If you are signed out, the link shows a short error instead of
a sign-in page. Sign in at your dashboard address, go back to the chat and open the link again. A signed-out try doesn't
use the link up.

A chat app may open links in its own small browser. That browser can have separate cookies, so it can be signed out while
your usual browser is signed in. Open the link in the browser where you signed in.

| You ask | The link |
| --- | --- |
| “Open Tech News” or “Open my Spaces” | Always works, and you can bookmark it. It changes nothing and holds nothing about you |
| Anything that makes or changes something | Works once, for 15 minutes |

Only the approved account can redeem a proposal in the browser. The trusted Desktop path can also redeem it without
browser enrollment. Neither path treats the ticket as confirmation. On the signed-in page, [Tech News](SPACES.md#tech-news)
saving or removing a bookmark is local and takes one press. One press of **Refresh** queues a request for up to an hour.
A separately run worker can then fetch feeds and optional pictures from publishers even with daily updates and the
morning brief off. None of these actions requires a review token.

When a proposal resolves to a review, the page shows the exact change. You have two minutes to confirm it, in that same signed-in
session. If the time runs out, choose **Review again**, or ask Ruby for a new link.

A waiting link or review stops working when you turn Spaces off, change or clear the approved account, send Ruby a STOP or put
her on hold. Signing out or restarting the dashboard also ends an open review. Ask again; nothing was saved. If the connection
drops just as you confirm, check the Space before you try again, because the change may already be saved.

## Check, change or remove the address

```bash
spaces links status
spaces links remove
```

`status` says `"ok": true` and a `mode`: `dashboard` for the setup above, `legacy` for the
[older format](#an-address-from-an-earlier-preview) or `off`. It never prints the address. When the saved file can't be
used, it answers `"ok": false` with a `code`.

To change the address, repeat step 5 with the new one and add `--replace`. Without it, Ruby keeps the saved address and
refuses.

`remove` stops new links only. Anyone signed in with the approved account can still open the page. To close the page, run
`spaces owner --clear` or `spaces disable`.

The address is kept in `workspace/controls/spaces_chat.json` in the `ruby` profile. Both the file and its folder must
belong to you, with no access for anyone else. Ruby doesn't loosen or repair permissions. On a Mac or Linux:

```bash
chmod 700 "$RUBY_HOME/workspace/controls"
chmod 600 "$RUBY_HOME/workspace/controls/spaces_chat.json"
```

### An address from an earlier preview

Earlier previews used a hand-written file with `base_url`, a separate Spaces server and port 9443. That file still works
with that server, and `status` calls it `legacy`. It isn't the setup on this page, and Ruby never switches from one to the
other by itself.

Ruby is now stricter about it: a file or folder that other accounts can read is refused, where earlier previews accepted
it. Chat then says that links aren't set up. Run `spaces links status` for the reason and use the two `chmod` commands
above.

## If a phone is lost

Clearing the account closes Spaces. It doesn't sign the phone out of Hermes, and that sign-in can renew itself for up to 30
days at a time. Do all three:

```bash
spaces owner --clear
spaces links remove
hermes -p ruby dashboard password
```

Then restart the dashboard. A new password ends every sign-in, on every device. When you are ready, sign in again and
approve the account again. If you can't do this right away, stop the dashboard.

## What the link and the sign-in give away

| Who | What they can see |
| --- | --- |
| Your chat service | Your message, Ruby's preview of it, your host name and the whole link |
| The chat model set for the `ruby` profile in Hermes | The same, when you ask in ordinary words. It may be a hosted model |
| Your HTTPS front end | Everything between your browser and the dashboard, because it handles the encryption. Its logs usually keep the paths you open and when. The one-time code in a link isn't in those paths |
| The Spaces page | Your Spaces, once you are signed in with the approved account |

- **A link is not a key.** Someone else who has it still needs your sign-in. Use a private chat anyway, because the link
  shows your host name and the preview repeats your words.
- **Chat can't see what you saved.** Ruby builds the preview from your message alone. She doesn't know in chat whether a
  Space or entry exists.
- **Previews stay in the chat history.** Leave passwords and private details out of the message. Ruby refuses text that
  looks like a password or key, but she can miss some.
- **The page keeps nothing for later.** It asks the browser not to store it. It can't take back what was already on screen,
  copied or captured.

## Update, or go back to an earlier version

### Update

1. Stop the [news worker's schedule](NEWS-WORKER.md#schedule-it), the dashboard and the gateway for the `ruby` profile.
   Close Hermes Desktop.
2. Copy `workspace/spaces` and `workspace/controls` to a private folder.
3. Follow [Upgrading](USER-GUIDE.md#upgrading): Ruby first, then Ruby Controls, from the same source. Keep that source
   folder in place afterwards. If the two don't match, Spaces stays closed.
4. If you restored Controls, reinstalled, or are returning from a version without Spaces, run `spaces links remove`
   **after** the last copy. Run `spaces links status` and require `"mode": "off"` before restarting chat in those cases.
   On an ordinary in-place update, check the status against your current choice. Open the page once before sharing links.

An update turns nothing on: not Spaces, not links and not the news schedule.

### Go back

There is no automatic way back, and a backup brings back more than your entries. It also holds the permissions of that
day: an account you have since removed, a source you have disconnected, a change that was waiting. **Never let Ruby or the
dashboard run on a restored copy until you have cleared those.**

1. With the current version still installed, close everything:

   ```bash
   spaces links remove
   spaces owner --clear
   spaces disable
   ```

2. Put Ruby on hold with `rubyctl.py hold`. Do not mix old and new running processes: an old copy can lift a hold without invalidating requests. Keep the private `spaces/.review-epoch` file with its matching store and discard pending approvals and proposal links before reopening. Stop the dashboard, the gateway, Hermes Desktop, Ruby's scheduled jobs and the
   news schedule. Leave them off until the last step.
3. Keep a private copy of how things are now. You may need it, and it is the only record of what you changed since the
   backup.
4. Go back to the earlier version of Ruby and then Ruby Controls, both from the same source, as in
   [Recovery](RECOVERY.md#6-go-back-to-an-earlier-ruby-version). Restore the data copied with that version only if it needs
   it. If you swap whole folders, two renames are not one step: after an interruption, check that each folder is in its
   place before you start anything. Exclude `workspace/controls/spaces_chat.json` and `spaces_chat.json.part` from
   every restore. An old address alone can put a private host back in chat even without a store or with Spaces off.
   This does not grant access to entries.
5. **Don't restore Hermes' sign-in state.** Keep today's `dashboard_auth/basic-revoked-sessions.json`,
   `webapp/basic-auth-key` and `dashboard.basic_auth` in `config.yaml`, all in the `ruby` profile. Older copies make
   signed-out devices and an old password work again. If you already restored them, or aren't sure, set a new password
   with `hermes -p ruby dashboard password`.
6. If you restored any data, run `rubyctl.py hold` again first, because the backup may not contain the hold. Then, if the
   earlier version includes Spaces, clear what came back. Repeat removal even if you did step 1. Do not restart chat
   unless the links status succeeds with `"mode": "off"`:

   ```bash
   spaces links remove
   spaces links status
   spaces disable
   spaces owner --clear
   spaces status
   spaces news-run
   ```

   `disable` also cancels open reviews and disconnects goals and research. `status` must say `"enabled": false`. On hold,
   `news-run` fetches nothing and cancels waiting refreshes. Then move the folder
   `workspace/spaces/handoff`, if there is one, out of the profile to a private place. There is no command for that. Look
   through Ruby's other permissions too, such as allowed changes, relay approvals and connections, because the backup
   brings those back as well.
7. Run `rubyctl.py verify` and `rubyctl.py status`. Both should be fine, with `hold: ON`.
8. Only now lift the hold with `rubyctl.py unhold`, with everything else still stopped. Then, in this order:
   - Run `spaces enable`. Connect goals or research again if you want them.
   - Start the dashboard, sign in and approve the account as if for the first time. Check that a device you removed stays out.
   - Check the daily update and morning brief in each Tech News Space, then start the news schedule and the rest.

If you can't confirm one of these steps, put Ruby back on hold and leave the dashboard stopped.

Beta 15.5 and older have no Spaces. They ignore the `workspace/spaces` folder and have no `spaces` command, so step 1 has to
happen before you go back. Check that neither address file is present after restoration. On the next upgrade with
Spaces, keep chat stopped, run `spaces links remove`, verify `spaces links status` reports `"mode": "off"`, then run
`spaces disable` and `spaces owner --clear` before opening the page. Only share an address again by repeating step 5 of setup.

## If something doesn't work

| What you see | What to do |
| --- | --- |
| Chat says private links aren't set up | Run `spaces links status`. If it says `off`, do [step 5](#set-it-up). If it gives a code, check the permissions above |
| A short error with `401` or `Unauthorized` | You are signed out in this browser. Sign in, then open the link again |
| `not_enrolled`, or “This sign-in can't open Spaces” | Approve this exact account with `spaces owner`. Ruby can't tell you that a value is wrong |
| `wrong_origin`, or the page opens but nothing saves | The front end changes `Host`, or `dashboard.public_url` isn't exactly your address |
| `not_ruby_profile` | The dashboard serves another profile. Start it with `hermes -p ruby dashboard --isolated` |
| “This link has run out or was already used” | Ask Ruby again. Change links work once, for 15 minutes |
| “Ruby is on hold” | Resume on the computer that runs Ruby. Request a fresh link for any pending change. |
| `resume_failed` | Check hold status, disk space and private file permissions before retrying. Never remove `HOLD` or `spaces/.review-epoch` by hand. If the file is damaged, keep writers offline and use the matched backup and revocation procedure above. |
| Spaces is missing or closed after an update | Install Ruby and Ruby Controls from the same source, and keep that folder |
| Ruby Controls in Hermes Desktop can't open Spaces through this address | Use Hermes Desktop on the computer that runs Ruby. A shared session token isn't accepted for Spaces on a dashboard with sign-in |
| `status` warns about an untested Hermes version | It is a warning, not a failure. [What it means](HERMES-COMPATIBILITY.md) |

Never post your address, a link, a user name or the contents of `spaces_chat.json` in an issue.

## What was checked

On a Mac, with Hermes 1.1.2, a throwaway `ruby` profile, a test certificate and a phone-sized Chromium window: signing in
with a user name and password, being refused before approval, opening the page and an empty list after approval, and being
refused again after signing out. In that run the part of the link after `#` stayed out of page addresses and headers.

Going back was rehearsed on a Mac with invented data, up to a Ruby that is on hold with Spaces off. Starting it again after
that was not part of the rehearsal.

Not checked in that setup: following a link from a real chat through to a saved change.

Not checked at all: a real iPhone or Android phone, a chat app's own browser, a real private network and certificate, Linux,
Windows, other sign-in providers, and a dashboard that serves several profiles.
