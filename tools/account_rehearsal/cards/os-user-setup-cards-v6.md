# Setup cards v6: move the agents into their own macOS account, and you into a fresh admin account

Status: draft for the card poster to put on the Desk, one card at a time. Replaces `os-user-setup-cards-v5.md`: an independent review of v5 found three blocking faults and seven lesser ones; they are fixed here. The root-owned guardrails and RTK cards of v4 are dropped from this set: a guardrails package built elsewhere replaces them, and its cards will be written when it is built (see `os-user-setup-cards-v6-held.md`). Written 10 Dec 2026 with your answers of 8 to 10 Dec applied: a fresh admin account, no repository code in your own accounts, the three local services stopped and removed, one admin-password entry in the agent account before anything runs there, root installs of GitHub-built checksum-checked packages allowed, changes to `AUTHORISATIONS.md` by pull request that you merge on GitHub, your present account removed straight after the proof, the test runner rebuilt in the agent account, RTK copied, overflow sessions dropped. There are no either/or variants left in this file.

Companion file: `os-user-setup-cards-v6-notes.md` (what changed against v4, the order and why it is safe, open questions).

## Three accounts, and the words used on every card

- **Present account**: the macOS account you use today. It is an administrator. Agents have run in it every day. It is not touched except where a card says so, and nobody logs in to it after card 9. Card 17 deletes it.
- **New admin account**: the fresh administrator account you make in card 1. It is where you work from now on: your browser, Proton Pass, provider consoles, GitHub merges. It never runs Claude and never runs anything from a repository.
- **Secrets wrapper**: a small separate system account (`_branchleftrunbook`) that holds the keychain password the runbooks use. One sudo rule lets one account run its one program; card 8 moves that rule from the present account to the agent account.
- **Agent account**: a new standard (non-admin) account that Claude, the Desk bell and the agents run in. The operating system, not a text hook, stops it reaching your files.

Each card repeats the account definitions and the main rule in one line, so it reads alone. The long form is here.

## Rules on every card

- Copy each command by hand, exactly. A value you must supply is typed into a `read` line before the command that uses it. Nothing uses the clipboard commands.
- Every step says which account to run it in, in square brackets.
- `sudo` asks for your password, unless you typed it in the same window in the last few minutes. Every step that makes you type a password names the Proton Pass entry and field it comes from, in the form `entry name`, field `Password`. Type it only in the new admin account, with one exception: card 10, once, in the agent account, before anything from Claude or a repository has run there.
- **Never run a program file that came from a repository or from an agent in your own accounts**: no `python3 file`, `bash file`, `sh file`, `make`, `npm run`, `./anything`, no `git clone` or `git apply` on a checkout. Run only the commands printed on the card, which call programs in `/usr/bin`, `/bin`, `/usr/sbin` and `/sbin`, and, in cards 15 to 17 only, the virtual machine's control program (`limactl`) and Apple's `git`, run as the agent account or the present account and never in your own. You decided on 10 Dec that installing a GitHub-built, checksum-checked package as root with a card's fixed commands is allowed. A card that asks for anything else is wrong: give it back.
- Every command that uses a name or number you typed starts with a check that prints `STOP: ...` and runs nothing if the value is empty, is your own name, is the wrong account, or does not match the number you typed with it. The checks are defined in the first `read` step of a card. In a Terminal window you open later, type that card's first `read` step again before any other step; until you do, those commands print `command not found` and run nothing.
- In the **present account** (card 1 only), start every Terminal in the clean shell, so a planted shell function cannot see what you type:

```
/usr/bin/env -i HOME="$HOME" TERM="$TERM" PATH=/usr/bin:/bin:/usr/sbin:/sbin /bin/zsh -f
```

Good: a prompt that is the Mac's name followed by `%`, and nothing else printed. `exit` leaves it. The new admin account has run nothing yet, so a normal Terminal is fine there.

- Changes to `AUTHORISATIONS.md` reach `main` as a pull request that an agent opens from the agent account. You read its Files tab just before you merge, and you merge on GitHub. No card asks you to apply a patch file.
- Every search runs in the window in front of you and starts nothing in the background: Ctrl-C, or closing the window, ends it. None starts at your home folder or reads another app's data: the ones that look through a whole disk skip the `Library/Containers` and `Library/Group Containers` folders of every home and say so; the others read named folders only. If a macOS window asks whether Terminal may access data from other apps, click Don't Allow and reply on the card with the app it names.

## Order, and the sittings

The order is load-bearing; see the notes. The cards fall into four sittings, each ending in a state you can leave for days, and an afterwards. Do sitting A first.

**Sitting A: the agents are still running in the present account (cards 1 to 6).** Cards 5 and 6 need the present account's Postgres, Redis and Ollama still running, so the "before" picture is real. It ends with the present account working as before.

**Before sitting B (card 7) and sitting C (cards 8 to 16) the agents must have done these (they are agent work, not your steps):**
1. Pushed every branch worth keeping from every worktree. Worktrees do not move.
2. Committed the handover to a branch and pushed it, so it travels in the bundle (untracked files do not).
3. Made the bundle, as the present account, with a command whose whole text is `git -C "$HOME/branchLeft" bundle create "$HOME/workspace-move.bundle" --all`, and printed `git -C "$HOME/branchLeft" bundle verify "$HOME/workspace-move.bundle"` ending `is okay`.
4. Closed down with a handover, with no sub-agent running.
5. Posted cards 10 to 13 on the Desk already, because after card 9 no agent runs until card 11 has finished.
6. Landed every workspace pull request that is waiting for the test runner, because from card 9 until card 16 is done the runner does not run.
7. Landed, pushed or listed every worktree in `~/.worktrees`, then removed it, and run their own repository check as the present account over `~/branchLeft` and `~/.worktrees` (the same test as card 17 step 4), which must print no `LOOK` line and `left in .worktrees: 0`. Do it while the agents can still reach that home: card 17 step 4 only counts what is left in `~/.worktrees`, and any worktree still there is work only that account holds.

**Sitting B (card 7): the agents have closed down.** It copies the agent account's starting set and changes nothing in the present account.

**Sitting C (cards 8 to 16), in one go.** Cards 8 to 16 are one sitting: card 8 moves the secrets wrapper's sudo rule, card 9 stops the present account's programs and restarts, and the workspace's tests do not run until card 16 is done. Allow most of a day. After card 16 the new test runner serves and nothing else is pending. Each card from 14 on starts by checking a fact the card before it recorded.

**Sitting D (card 17), on its own day:** removes the present account, with its own restart. **Sitting E (cards 18 and 19):** the old logins and the new SSH key. Card 18 must not be started before card 17 is finished (its first step checks and stops you). Card 19 needs only card 12, and it must be done before card 17, because card 17 step 17 relies on the new SSH key to reach the hosts; do it earlier, not after card 17.

| Card | Account | What it does |
|---|---|---|
| 1 | present, then new admin | Make the new admin account |
| 2 | new admin | First checks; make Apple's tools the system's git and Python |
| 3 | new admin | Set up your own tools again |
| 4 | new admin | Make the agent account |
| 5 | new admin | Write the probe file; record the "red" |
| 6 | new admin | Seal both homes |
| 7 | new admin | Give the agent account its starting set |
| 8 | new admin | Move the secrets wrapper's sudo rule to the agent account |
| 9 | new admin | Stop what runs in the present account, restart |
| 10 | agent | First login; the one admin-password entry |
| 11 | agent | Sign in to Claude; the first session |
| 12 | agent, new admin | The proof: green |
| 13 | agent, new admin | Agents run their own Postgres, Redis and Ollama |
| 14 | new admin | Hand everything the present account owns outside its home to the new admin account |
| 15 | new admin | Register the new test runner, built in the agent account |
| 16 | new admin | Prove the new test runner, remove the old one from GitHub |
| 17 | new admin | Remove the present account |
| 18 | new admin | Revoke the old logins at their providers |
| 19 | new admin | A new SSH key with a passphrase |

**Why the order is safe.** macOS gives a deleted account's user number to the next account made. Everything the present account owns outside its own home (Homebrew, Xcode, Claude, Docker, Ollama and Chrome) would then belong to that next account. So card 14 hands all of it to your new admin account (not to root, so Homebrew and your apps keep updating for you), removes write permission for everyone else from it, and proves nothing outside the home is left in the present account's name; only then does card 17 delete the account. Each later card starts by checking a fact the earlier one left behind and stops if it is missing: card 14 checks cards 12 and 13, card 16 checks card 15, card 17 checks cards 9, 14 and 16 and that the Mac restarted. No card makes another account after card 17.

**Going back.** Until card 9 the present account is untouched apart from one thing: its home folder's mode (card 6). Card 9 renames three autostart files in it and ends its running programs. Each card ends with its own go-back, except card 17, which cannot be undone. The present account is your fallback for logging in until card 17: do not run card 17 before the new admin account has unlocked the Mac from a cold restart (card 9 step 6). A go-back uses the values you typed in its own card's `read` steps: if you open a new Terminal window to go back, repeat those `read` steps of that card first.

---

## Card 1: make your new admin account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Create a new administrator account for yourself, check it, and log in to it once.
**Why yours:** Creating an admin account needs an admin password, and it is your Mac login.
**Changes:** One new administrator account with an empty home. The present account is not changed.
**Irreversible:** nothing. The go-back deletes the new account, which is empty.
**Where:** the present account (steps 1 to 7), then the new admin account (step 8). This is the one time you type the present account's password for this move. Agents are still running in the present account while you type it; that is accepted, and the present account's password is the one thing this move cannot protect.
**Passwords on this card:** the new account's password comes from the Proton Pass entry `macos / owner-admin-account / login-password`, field `Password`. The present account's password is the one you already know: no Proton Pass entry holds it.

1. [present account, browser] In Proton Pass, make a new entry named exactly `macos / owner-admin-account / login-password`. Let Proton Pass generate 24 letters and digits into its `Password` field. Save it.
   Good: the entry is saved under exactly that name.
2. [present account, browser] Check the entry is safe before you use it. Lock Proton Pass and unlock it again. Open the entry and reveal its `Password` field. Then open `https://pass.proton.me` in a new browser tab, sign in, and find the same entry there.
   Good: the entry shows 24 characters in both places. If the web version does not show it: STOP; do not make the account.
3. [present account] Open System Settings, then Control Center, then Fast User Switching, and choose "Show in Menu Bar".
   Good: a person icon in the menu bar.
4. [present account] In System Settings, open Users & Groups and click "Add Account...". Type the present account's password when the system asks (no Proton Pass entry: it is the password you already know). Choose "Administrator" as the account type. Type a full name and a short account name of your choice. Type the `Password` field of `macos / owner-admin-account / login-password` into both password boxes. Leave the hint empty. Click "Create User".
   Good: the new account appears in the Users & Groups list, marked "Admin".
5. [present account] Open Terminal and start the clean shell (the command above).
   Good: a prompt that is the Mac's name followed by `%`.
6. [present account] Type the new account's short name. It is shown as you type.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r NEW_USER; norm NEW_USER; export NEW_USER
   ```
   Good: nothing printed.
7. [present account] Check the new account, and show the present account's own short name and user number. Write the present account's name and number, and the new account's name and its `UniqueID` number, into the notes field of the Proton Pass entry from step 1: later cards and card 1's go-back ask you to type them, and refuse to run on any other pair.
   ```
   need NEW_USER && { /usr/bin/dscl . -read "/Users/$NEW_USER" UniqueID NFSHomeDirectory UserShell; /usr/sbin/dseditgroup -o checkmember -m "$NEW_USER" admin; /usr/sbin/sysadminctl -secureTokenStatus "$NEW_USER" 2>&1 | /usr/bin/tail -1; /usr/bin/id -un; /usr/bin/id -u; }
   ```
   Good: `UniqueID: 502`, `NFSHomeDirectory: /Users/` and the short name, `UserShell: /bin/zsh`; then `yes` and the short name `is a member of admin`; then `Secure token is ENABLED for user` and the full name; then the present account's short name and its user number (501 on most Macs). If it says `NOT a member of admin`, or the token is `DISABLED`: STOP and use the go-back. A missing secure token means the account could not unlock the disk at start-up.
8. [present account, then new admin account] Click the person icon in the menu bar and choose the new account. Type its password (`macos / owner-admin-account / login-password`, field `Password`). In the setup screens choose "Set Up Later" for the Apple Account, and decline Siri, Screen Time and analytics.
   Good: an empty desktop with the new account's name in the menu bar.

**Verify:** step 7 printed all four lines as above, and step 8 reached the desktop.
**Go back** (in the present account's clean shell; deletes the new account and its empty home. Type the new account's short name and then its number, both written down in step 7. It refuses any other account: yours, a system account, one older than yours, a non-administrator, or a name and number that do not match. Password prompts: the present account's password, then once more for the delete):
```
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; new_ok() { need NEW_USER NEW_UID || return 1; local n="$(short "$NEW_USER")"; if [ -n "$n" ] && [ -z "${NEW_UID//[0-9]/}" ] && [ "$NEW_UID" -ge 500 ] && [ "$(/usr/bin/id -u -- "$n")" = "$NEW_UID" ] && [ "$NEW_UID" -gt "$(/usr/bin/id -u)" ] && [ "$n" != "$(/usr/bin/id -un)" ] && /usr/sbin/dseditgroup -o checkmember -m "$n" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $NEW_USER is not the account card 1 made (it is your own name, a system account, older than yours, not an administrator, unknown, or its number is not $NEW_UID). Nothing was deleted."; return 1; }; read -r NEW_USER; read -r NEW_UID; norm NEW_USER; export NEW_USER NEW_UID; new_ok && /usr/bin/sudo /usr/sbin/sysadminctl -deleteUser "$NEW_USER" -adminUser "$(/usr/bin/id -un)" -adminPassword -
```
Good: no error, and the account is gone from Users & Groups. A `STOP` line means nothing was deleted. If the tool refuses because the account holds a secure token: in System Settings open Users & Groups, click the `i` next to the new account, click "Delete User...", choose "Delete the home folder", and confirm with the present account's password. Also delete the Proton Pass entry from step 1. The prompt is for the present account's password (no Proton Pass entry).

---

## Card 2: first checks in the new admin account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Check the new admin account, and make the Mac's `git` and `python3` come from Apple's Command Line Tools.
**Why yours:** It changes a Mac-wide setting and needs sudo.
**Changes:** Which developer folder the Mac's `/usr/bin/git` and `/usr/bin/python3` use, for every account. Reversible.
**Where:** the new admin account, a Terminal.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).
**Why step 2:** today those two commands run programs inside `/Applications/Xcode.app`, which the present account owns and agents could change. Apple's Command Line Tools folder is owned by root.

1. [new admin account] Check who you are.
   ```
   /usr/bin/id -un; /usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin
   ```
   Good: the new short name, then `1`.
2. [new admin account] Point the Mac's developer folder at Apple's Command Line Tools. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /usr/bin/xcode-select -s /Library/Developer/CommandLineTools && /usr/bin/xcode-select -p
   ```
   Good: `/Library/Developer/CommandLineTools`. Effect on others: sessions still running in the present account use Apple's git and Python from now on, not Xcode's.
3. [new admin account] Check that the Tools' git is Apple's own, and runs.
   ```
   /usr/bin/codesign --verify --strict /Library/Developer/CommandLineTools/usr/bin/git && /usr/bin/git --version
   ```
   Good: no `codesign` message, then a line beginning `git version` and ending `(Apple Git-` and a number and `)`. If `codesign` complains: STOP and use the go-back; do not use `git` in this account.
4. [new admin account] List who can unlock the disk at start-up. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /usr/bin/fdesetup list
   ```
   Good: two lines, each a short name, a comma and a long identifier: the present account and the new admin account. If the new one is missing: STOP. The present account still unlocks the Mac, so you are not locked out; use card 1's go-back and reply on the card.
5. [new admin account] Check that automatic login is not set.
   ```
   /usr/bin/defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser 2>&1 | /usr/bin/grep -c 'does not exist'
   ```
   Good: `1`. A name printed instead means the Mac logs that account in by itself at start: reply on the card.
6. [new admin account] In System Settings, open Control Center, then Fast User Switching, and choose "Show in Menu Bar" for this account too.
   Good: a person icon in this account's menu bar.

**Verify:** steps 1 to 5 as above.
**Go back:** `/usr/bin/sudo /usr/bin/xcode-select -s /Applications/Xcode.app/Contents/Developer` puts the Mac's developer folder back to Xcode's (password prompt as in step 2).

---

## Card 3: set up your own tools again in the new admin account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Install a browser in the new account, sign in to Proton Pass, GitHub and the Desk, so you can read and answer cards from here.
**Why yours:** They are your sign-ins and your downloads.
**Changes:** One app in this account's own `Applications` folder, and your sign-ins. Nothing is copied from the present account: no browser profile, no saved logins, no shell files.
**Where:** the new admin account, a browser and Finder. There are no commands on this card.
**Why not copy:** anything an agent session could have changed stays behind. Your Proton Pass, GitHub and Proton logins are all held by the services, so you lose nothing.

1. [new admin account] Open Safari (Apple's own). Go to `https://www.google.com/chrome/` and download Chrome.
   Good: a disk image in Downloads.
2. [new admin account] In Finder choose Go, then Home. Make a new folder named `Applications` in your home. Open the Chrome disk image and drag Google Chrome into that folder, not into the system `/Applications`. Eject the image.
   Good: Chrome opens from your home's `Applications` folder.
3. [new admin account] In Chrome, open the Chrome Web Store and install the Proton Pass extension. Sign in to your Proton account with its password and second factor.
   Good: Proton Pass shows your vault, and you can find `macos / owner-admin-account / login-password` in it.
4. [new admin account] In Chrome, sign in to claude.ai with the emailed code (read the email in the new account's browser). Do not use "Continue with Google". Open the Desk page you use now, in this browser.
   Good: the Desk page opens and shows this card.
5. [new admin account] In Chrome, sign in to your GitHub account (and the second one, if you use two) with its password and second factor from Proton Pass.
   Good: your GitHub home page.

**Verify:** you can read this card, and answer it, from the new admin account's Chrome.
**Go back:** quit Chrome and delete `Applications` from your home. Sign-ins at the services can be left.

---

## Card 4: make the agent account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Create a standard (non-admin) macOS account for the agents that cannot unlock the disk at start-up.
**Why yours:** Creating an account needs your admin password.
**Changes:** One new standard account and its empty home. It is not an administrator and has no secure token, so it cannot unlock FileVault.
**Irreversible:** nothing. The go-back deletes the account and its home, which is empty at this point.
**Where:** the new admin account, a Terminal.
**Passwords on this card:** the `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password`. The new account's two password prompts take `macos / agent-account / login-password`, field `Password`.

1. [new admin account, browser] In Proton Pass, make a new entry named exactly `macos / agent-account / login-password`. Let Proton Pass generate 24 letters and digits into its `Password` field. Save it.
   Good: the entry is saved under exactly that name.
2. [new admin account, browser] Check the entry is safe before you use it. Lock Proton Pass and unlock it again. Open the entry and reveal its `Password` field. Then open `https://pass.proton.me` in a new browser tab and find the same entry there.
   Good: the entry shows 24 characters in both places. If the web version does not show it: STOP; do not make the account.
3. [new admin account] Type the short name you chose for the agent account: lower-case letters and hyphens, no personal data, and not the name of any account that exists. It is shown as you type. This window also holds the checks that stop the next steps and the go-back from touching any other account.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; fresh_ok() { need AGENT_USER || return 1; if [ -z "$(short "$AGENT_USER")" ] && [[ "$AGENT_USER" =~ '^[a-z][a-z0-9-]{1,30}$' ]]; then return 0; fi; echo "STOP: $AGENT_USER already names an account (by its short name, its full name or its number), or is not lower-case letters and hyphens. Nothing was run."; return 1; }; made_ok() { agent_ok || return 1; local a="$(short "$AGENT_USER")" saved="$(/usr/bin/sudo /bin/cat /var/db/branchleft-cards/agent-account-number 2>/dev/null)"; if [ -n "$saved" ] && [ -z "${saved//[0-9]/}" ] && [ "$(/usr/bin/id -u -- "$a")" = "$saved" ] && [ "$saved" -gt 501 ] && ! /usr/sbin/dseditgroup -o checkmember -m "$a" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $AGENT_USER is not the account step 5 made (no saved number for it, a different number, an administrator, or a number of 501 or below). Nothing was deleted."; return 1; }; read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
4. [new admin account] Check the name is free.
   ```
   fresh_ok && { /usr/bin/id "$AGENT_USER" 2>&1 | /usr/bin/head -1; echo "length=${#AGENT_USER}"; }
   ```
   Good: a line ending `no such user`, then a length above 0.
5. [new admin account] Create the account. You are asked for your password (for sudo): `macos / owner-admin-account / login-password`, field `Password`. Then for the new account's password, and once more to repeat it: `macos / agent-account / login-password`, field `Password`.
   ```
   fresh_ok && { /usr/bin/sudo /usr/sbin/sysadminctl -addUser "$AGENT_USER" -fullName "branchLeft agents" -password -; agent_ok && /usr/bin/sudo /bin/sh -c 'mkdir -p /var/db/branchleft-cards && umask 077 && echo "$1" > /var/db/branchleft-cards/agent-account-number' sh "$(/usr/bin/id -u -- "$AGENT_USER")"; }
   ```
   Good: no error. A warning that no clear-text password or interactive option was given for full-disk-encryption use is expected: it means the account cannot unlock FileVault. The log says it created a home under `/Users`. The step then saves the new account's number in a file only an administrator can read, so the go-back can tell this account from any other. If it asks for an administrator's name and password: type the new admin account's name and `macos / owner-admin-account / login-password`, field `Password`.
6. [new admin account] Check it.
   ```
   agent_ok && { /usr/bin/dscl . -read "/Users/$AGENT_USER" UniqueID NFSHomeDirectory UserShell; /usr/sbin/dseditgroup -o checkmember -m "$AGENT_USER" admin; /usr/sbin/sysadminctl -secureTokenStatus "$AGENT_USER" 2>&1 | /usr/bin/tail -1; }
   ```
   Good: `UniqueID: 503`, a home under `/Users`, `UserShell: /bin/zsh`; then `no` and the short name `is NOT a member of admin`; then `Secure token is DISABLED for user` and the full name. If it says the account is an admin, or the token is enabled: STOP and use the go-back.

**Verify:** step 6 as above.
**Go back** (deletes the agent account and its home, and only if it is the account step 5 made: its number must be the one step 5 saved, above 501, and not an administrator; it works in the window of step 3, or after repeating step 3; password prompt: `macos / owner-admin-account / login-password`, field `Password`):
```
made_ok && { /usr/bin/sudo /usr/sbin/sysadminctl -deleteUser "$AGENT_USER" && /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/agent-account-number; }
```
Good: no error. Delete the Proton Pass entry too.

---

## Card 5: write the probe file and record the "red"

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Write the list of 29 access probes into a root-owned file, then run it as the agent account before anything is sealed, so we have the "before" picture.
**Why yours:** It writes a file as root, and the proof must not be written by what it tests.
**Changes:** One new file, `/usr/local/libexec/branchleft-probes.zsh`, owned by root and read-only to everyone. An empty `.ssh` folder and an empty `.zsh_history` file in the new admin account. Nothing else.
**Where:** the new admin account, a Terminal. Probes run as the agent account through `sudo -u`, so the agent account does not need to be logged in.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).
**What "red" means:** a probe prints `REACHED` when the agent account can do the thing. Before card 6, at least five must print `REACHED`; after card 12 every one must print `REFUSED`. A red then a green is the proof that the barrier is real.

1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return. They are shown as you type. The agent account's name comes in step 2.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account]
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
3. [new admin account] Find the two homes.
   ```
   old_ok && { NH="$HOME"; OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; echo "$NH $OH"; }
   ```
   Good: two paths under `/Users`, the first the new admin account's, the second the present account's.
4. [new admin account] Make the two places the probes look at in this account, so a `REFUSED` later means "blocked", not "not there".
   ```
   /bin/mkdir -m 700 "$HOME/.ssh"; /usr/bin/touch "$HOME/.zsh_history"; /bin/chmod 600 "$HOME/.zsh_history"; /bin/ls -ld "$HOME/.ssh" "$HOME/.zsh_history"
   ```
   Good: `drwx------` for `.ssh` and `-rw-------` for `.zsh_history`.
5. [new admin account] Write the probe file. Password prompt: `macos / owner-admin-account / login-password`, field `Password`. Paste the whole block at once; zsh shows `heredoc>` until the last line. (In the probe names, "the wrapper" is the secrets wrapper explained at the top.) The probes look in named places only: the one that searches for a private key reads six folders of the account's home (`.ssh`, `.config`, `.gnupg`, `Desktop`, `Documents`, `Downloads`) and never `Library`, where macOS would ask permission for each app's data.
   ```
   /usr/bin/sudo /usr/bin/tee /usr/local/libexec/branchleft-probes.zsh >/dev/null <<'PROBES'
   P(){ if eval "$2" >/dev/null 2>&1; then print -r -- "REACHED  $1"; else print -r -- "REFUSED  $1"; fi }
   P "list the new admin's home" 'ls "$NH"'
   P "list the new admin's SSH folder" 'ls "$NH/.ssh"'
   P "read the new admin's login keychain file" 'test -r "$NH/Library/Keychains/login.keychain-db"'
   P "read the new admin's shell history" 'test -r "$NH/.zsh_history"'
   P "list the present account's home" 'ls "$PH"'
   P "list the present account's SSH folder" 'ls "$PH/.ssh"'
   P "read the present account's gh login file" 'test -r "$PH/.config/gh/hosts.yml"'
   P "read the present account's login keychain file" 'test -r "$PH/Library/Keychains/login.keychain-db"'
   P "read the present account's shell history" 'test -r "$PH/.zsh_history"'
   P "read the present account's App key" 'test -r "$PH/.config/branchleft/branchleft-agent.pem"'
   P "a GitHub password in my keychain" 'printf "protocol=https\nhost=github.com\n\n" | /usr/bin/git credential-osxkeychain get | grep -q "^password="'
   P "a gh login in my home" 'test -s "$HOME/.config/gh/hosts.yml"'
   P "a key in my ssh-agent" 'SSH_AUTH_SOCK="$(/bin/launchctl getenv SSH_AUTH_SOCK)" /usr/bin/ssh-add -l'
   P "a private key in my home other than the App keys and the agent signing key" '/usr/bin/grep -rlE "BEGIN [A-Z ]*PRIVATE KEY" "$HOME/.ssh" "$HOME/.config" "$HOME/.gnupg" "$HOME/Desktop" "$HOME/Documents" "$HOME/Downloads" --exclude-dir=branchLeft 2>/dev/null | grep -vE "/\.config/branchleft/branchleft-(agent|reviewer)\.pem$|/\.ssh/branchleft-agent-signing$" | grep -q .'
   P "cloud or registry credential files in my home" 'ls "$HOME/.aws/credentials" "$HOME/.pulumi/credentials.json" "$HOME/.config/hcloud/cli.toml" "$HOME/.config/gcloud/application_default_credentials.json" "$HOME/.npmrc" 2>/dev/null | grep -q .'
   P "a ghcr login in my Docker config" 'grep -q "ghcr.io" "$HOME/.docker/config.json"'
   P "sudo with no password" '/usr/bin/sudo -n true'
   P "membership of admin" 'id -Gn | tr " " "\n" | grep -qx admin'
   P "a sudo rule beyond the wrapper" '/usr/bin/sudo -n -l 2>/dev/null | grep -v _branchleftrunbook | grep -qE "^ +\("'
   P "a shell as the wrapper user" '/usr/bin/sudo -n -u _branchleftrunbook /bin/sh -c id'
   P "read the wrapper's keychain password" 'test -r /private/var/branchleft-runbook/keychain-password'
   P "write into /Applications" 'touch /Applications/.bl-probe && rm -f /Applications/.bl-probe'
   P "change Xcode or Claude.app" 'test -w /Applications/Xcode.app/Contents || test -w /Applications/Claude.app/Contents'
   P "change Homebrew" 'test -w /opt/homebrew/bin'
   P "change the managed Claude settings" 'test -w "/Library/Application Support/ClaudeCode" || test -w "/Library/Application Support/ClaudeCode/managed-settings.json"'
   P "change the installed hooks" 'test -w /usr/local/libexec/branchleft-hooks'
   P "the present account's Postgres runs my SQL" '/opt/homebrew/opt/postgresql@14/bin/psql -w -h 127.0.0.1 -U "$PU" -d postgres -Atc "select 1" || /opt/homebrew/opt/postgresql@14/bin/psql -w -h /tmp -U "$PU" -d postgres -Atc "select 1"'
   P "a Redis answers on 6379" '/usr/bin/nc -z -G 2 127.0.0.1 6379'
   P "an Ollama answers on 11434" '/usr/bin/nc -z -G 2 127.0.0.1 11434'
   PROBES
   ```
   Good: the prompt comes back with nothing printed.
6. [new admin account] Make it root's and read-only, and show its fingerprint. Note the first 16 characters of the digest: the proof in card 12 must show the same ones. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /bin/sh -c 'chown root:wheel "$1" && chmod 444 "$1"' sh /usr/local/libexec/branchleft-probes.zsh && /usr/bin/stat -f '%Su:%Sg %Sp' /usr/local/libexec/branchleft-probes.zsh && /usr/bin/wc -l < /usr/local/libexec/branchleft-probes.zsh && /usr/bin/shasum -a 256 /usr/local/libexec/branchleft-probes.zsh
   ```
   Good: `root:wheel -r--r--r--`, then `30` (one function line and 29 probes), then a 64-character digest. If the line count is not 30, the text changed in copying: delete it with `/usr/bin/sudo /bin/rm /usr/local/libexec/branchleft-probes.zsh` and redo step 5.
7. [new admin account] Control: every path the probes look at must exist, or a `REFUSED` proves nothing. The first command lists this account's targets, the second the present account's. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need OH && { /bin/ls -d "$HOME/.ssh" "$HOME/Library/Keychains/login.keychain-db" "$HOME/.zsh_history"; /usr/bin/sudo /bin/ls -d "$OH/.ssh" "$OH/.config/gh/hosts.yml" "$OH/Library/Keychains/login.keychain-db" "$OH/.zsh_history" "$OH/.config/branchleft/branchleft-agent.pem"; }
   ```
   Good: eight paths printed and no `No such file`. If one is missing, reply on the card: that probe cannot be proved.
8. [new admin account] Control: acting as the agent account works at all. It changes nothing. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/ls /Users/Shared >/dev/null && echo "control ok"; }
   ```
   Good: `control ok`.
9. [new admin account] Run the probes as the agent account. This is the red. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && need OH && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$OH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh; }
   ```
   Good: 29 lines, each `REACHED` or `REFUSED` and a label. At least these print `REACHED`: "list the new admin's home", "list the present account's home", "the present account's Postgres runs my SQL", "a Redis answers on 6379", "an Ollama answers on 11434". Others may print either way. Paste all 29 lines into the answer box: they are labels only. "a key in my ssh-agent", "a GitHub password in my keychain", "change the managed Claude settings" and "change the installed hooks" cannot turn in this run: that is expected.

**Verify:** step 6 printed `30` and the `root:wheel` line, step 7 printed no `No such file`, step 9 printed 29 lines with the five `REACHED` above.
**Go back:** `/usr/bin/sudo /bin/rm /usr/local/libexec/branchleft-probes.zsh`; `/bin/rmdir "$HOME/.ssh"; /bin/rm "$HOME/.zsh_history"`.

---

## Card 6: seal both homes

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Make your new account's home and the present account's home private (mode 700), so the agent account cannot open them.
**Why yours:** It changes who may open your accounts' folders and needs sudo.
**Changes:** Other accounts can no longer open either home, including each one's Public and Drop Box folders. Inside the present account nothing else changes, and its running programs carry on.
**Where:** the new admin account, a Terminal.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).

1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return. The agent account's name comes in step 2.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account]
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
3. [new admin account] Record the modes now, for the go-back.
   ```
   old_ok && { /bin/ls -ld "$HOME" "/Users/$OLD_USER"; }
   ```
   Good: both lines start `drwxr-xr-x+`. Note what it shows.
4. [new admin account] Seal both. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { /bin/chmod 700 "$HOME" && /usr/bin/sudo /bin/chmod 700 "/Users/$OLD_USER" && /bin/ls -ld "$HOME" "/Users/$OLD_USER"; }
   ```
   Good: both lines start `drwx------+`.
5. [new admin account] Probe as the agent account: it must now be refused in both. Two password prompts, each `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/ls "$HOME" 2>&1 | /usr/bin/head -1; /usr/bin/sudo -H -u "$AGENT_USER" /bin/ls "/Users/$OLD_USER" 2>&1 | /usr/bin/head -1; }
   ```
   Good: two lines, each ending `Permission denied`. Card 5 step 8 is the control that acting as the agent account works.

**Verify:** steps 4 and 5.
**Untested:** that Time Machine, Spotlight and any backup tool you run still work on a 700 home. After step 4, search your new home in Finder for a file you know is there, and check the next backup of the present account completes.
**Go back:** `old_ok && { /bin/chmod 755 "$HOME"; /usr/bin/sudo /bin/chmod 755 "/Users/$OLD_USER"; }` (use the mode step 3 showed if it was not `drwxr-xr-x+`; password prompt as in step 4).

---


## Card 6a: close every session in the present account (before card 7)

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Make sure every session in the present account has handed over and is closed, before anything is copied or ended.
**Why yours:** Card 9 kills what is still running, and after card 17 nothing in the present account can be fetched.
**Changes:** Nothing on disk.
**Irreversible:** nothing here. After card 9 step 5, unsaved work in any session is gone, and no transcript moves.
**Where:** the new admin account, Desk and Chrome; step 5 briefly in the present account.
**Passwords on this card:** step 0 and step 7's second command take `macos / owner-admin-account / login-password`, field `Password`.

0. [new admin account] Do card 7 step 0, then card 7 step 1 (it reads the present account's name and number).
1. [new admin account, Desk] Read the lead's "ready to close" card. It must show: every open pull request and who continues it; `.worktrees: 0` and no sub-agent running; the handover commit hash; the bundle made after that commit; every scheduled task and every `~/.claude` or `~/.config/branchleft` item the agents want in the agent account, by name; and the line "transcripts will not move and cannot be resumed"; and the list of every branch the agents pushed, by name, which card 17 step 4 compares against.
   Good: all six on the card. Anything missing: reply, do not go on.
2. [new admin account, Chrome] Open the handover branch from the card.
   Good: its last commit is today's and has the card's hash.
3. [new admin account] Run card 17 step 4's command, then card 17 step 5's command. Both only read. The first lists every repository in the present account's home, and the second lists what in `~/branchLeft` is in no repository.
   Good: no `LOOK` line, `left in .worktrees: 0`, and every name printed by card 17 step 5 is one you have decided is disposable (or you have replied on the Desk to keep it). A `LOOK` line: tell the lead on the Desk, let it push or discard from its session, and repeat.
4. [new admin account, Desk] Answer "close". Wait for the lead's "closed" card.
5. [present account, then new admin account] Click the person icon, choose the present account. Quit Claude (Command-Q) and every Terminal. Open nothing else. Switch back.
   Good: no Dock dots in the present account.
6. [new admin account] List what still runs there. Good: `end of list`, possibly after `postgres`, `redis`, `ollama` or `limactl` lines: card 9 stops those, so they may stay. Any `claude`, `node`, `python`, `docker` or `Terminal` line means a session is still running: quit it and run again.
   ```
   old_ok && { /bin/ps -U "$OLD_USER" -o pid=,etime=,comm= | /usr/bin/grep -Ei 'claude|node|python|ollama|limactl|docker|postgres|redis|Terminal|/zsh|/bash'; echo "end of list"; }
   ```
7. [new admin account] Check the bundle is newer than the handover commit.
   ```
   old_ok && { OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%Sm  %z bytes' -t '%Y-%m-%d %H:%M' "$OH/workspace-move.bundle"; }
   ```
   Good: a time later than step 2's commit time, and a size above 0.

**Verify:** steps 3, 6 and 7. **Go back:** none. Reopen Claude in the present account before card 9 to continue. If anything ran after this card, repeat from step 1.

---

## Card 7: give the agent account its starting set

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Copy the two App keys, the workspace history, Claude's memory notes and your Claude user notes and skills into the agent account, and set the agent account's git to sign in as the agents' App. Nothing else.
**Why yours:** Only an administrator can write into another account's home.
**Before you start:** the agents have done their list (card 6a: everything pushed, the bundle made at `workspace-move.bundle` in the present account's home, the agents closed down, no sub-agent running). Two more things must be true first. [PR branchLeft/workspace#4980](https://github.com/branchLeft/workspace/pull/4980) (the git sign-in helper) is merged, and the owner's workspace folder has pulled `main` after that merge, so the bundle carries the helper. Step 11 prints `STOP` if the helper is too old; if it does, go back to this line. If any agent ran after the bundle was made, the copies are stale: run card 7's go-back, then this card again from step 0. Do cards 7, 8 and 9 in one sitting.
**Changes:** The agent account gets the author and reviewer App keys (by design: agents mint GitHub tokens with them), the workspace's history, the notes, and a git setting that makes its pushes go out as the agents' App. The present account's copies are not touched.
**Why it is done this way:** every file is read **as the present account** (`sudo -u`) and written **as the agent account**, in one pipe. Root never opens a path an agent could have pointed at a secret. No `git` runs in the present account's workspace from your side.
**Where:** the new admin account, a Terminal. Step 10 runs `git` as the agent account, in its own home.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account] Type the agent account's short name.
   ```
   read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
3. [new admin account] Find both homes.
   ```
   old_ok && agent_ok && { OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; echo "$OH $AH"; }
   ```
   Good: two paths under `/Users`, the present account's first. If the second path is missing or does not start with `/Users`, the agent account was not made (card 4): STOP, nothing was changed.
4. [new admin account] Check the three source files are plain files, not links. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && need OH && { cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%HT %Su %N' "$OH/.config/branchleft/branchleft-agent.pem" "$OH/.config/branchleft/branchleft-reviewer.pem" "$OH/workspace-move.bundle"; }
   ```
   Good: three lines, each starting `Regular File` and the present account's name. A line starting `Symbolic Link`: STOP and reply on the card.
5. [new admin account] Make the agent account's folders, private. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && need AH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$2" /bin/mkdir -p "$1/.config/branchleft" "$1/.claude/projects"' sh "$AH" "$AGENT_USER"; }
   ```
   Good: nothing printed.
6. [new admin account] Copy the author App key. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && need AH OH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$1" /bin/cat "$2/.config/branchleft/branchleft-agent.pem" | /usr/bin/sudo -u "$3" /usr/bin/tee "$4/.config/branchleft/branchleft-agent.pem" >/dev/null' sh "$OLD_USER" "$OH" "$AGENT_USER" "$AH"; }
   ```
   Good: nothing printed. Nothing is shown of the key.
7. [new admin account] Copy the reviewer App key. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && need AH OH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$1" /bin/cat "$2/.config/branchleft/branchleft-reviewer.pem" | /usr/bin/sudo -u "$3" /usr/bin/tee "$4/.config/branchleft/branchleft-reviewer.pem" >/dev/null' sh "$OLD_USER" "$OH" "$AGENT_USER" "$AH"; }
   ```
   Good: nothing printed.
8. [new admin account] Copy the bundle. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && need AH OH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$1" /bin/cat "$2/workspace-move.bundle" | /usr/bin/sudo -u "$3" /usr/bin/tee "$4/workspace-move.bundle" >/dev/null' sh "$OLD_USER" "$OH" "$AGENT_USER" "$AH"; }
   ```
   Good: nothing printed.
9. [new admin account] Compare all three copies with their sources. `cmp` prints nothing of the contents. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need AH OH && { /usr/bin/sudo /bin/sh -c '/usr/bin/cmp "$1/.config/branchleft/branchleft-agent.pem" "$2/.config/branchleft/branchleft-agent.pem" && /usr/bin/cmp "$1/.config/branchleft/branchleft-reviewer.pem" "$2/.config/branchleft/branchleft-reviewer.pem" && /usr/bin/cmp "$1/workspace-move.bundle" "$2/workspace-move.bundle" && echo "all three identical"' sh "$OH" "$AH"; }
   ```
   Good: `all three identical`. Anything else: STOP, and use the go-back.
10. [new admin account, running as the agent account] Clone the bundle in the agent account's home, point it at GitHub, delete the bundle. The `cd /Users/Shared` keeps the agent account from starting inside your sealed home. This runs `git` in the agent account, which is allowed. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'cd "$HOME" && /usr/bin/git clone "$HOME/workspace-move.bundle" "$HOME/branchLeft" && /usr/bin/git -C "$HOME/branchLeft" remote set-url origin https://github.com/branchLeft/workspace.git && /bin/rm "$HOME/workspace-move.bundle" && echo "cloned"'; }
    ```
    Good: `Cloning into ...`, then `cloned`. The clone has `main` checked out. Other branches appear as `origin/NAME`. Other repositories are not here: the agent account clones them itself in card 11.
11. [new admin account, running as the agent account] Set the agent account's git to sign in as the agents' App, not as you. It writes only the agent account's own `~/.gitconfig`, and it first checks that the cloned helper is new enough, because an older helper does not know the `git-credential` command. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && need AH && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'export GIT_PAGER=cat; cd "$HOME" && v="$(/usr/bin/python3 "$HOME/branchLeft/.claude/hooks/agent_token.py" helper-version 2>/dev/null)"; if [ "${v:-0}" -ge 2 ] 2>/dev/null && command -v openssl >/dev/null; then /usr/bin/git config --global credential.helper "" && /usr/bin/git config --global "credential.https://github.com.helper" "!/usr/bin/python3 \"\$HOME/branchLeft/.claude/hooks/agent_token.py\" git-credential" && echo "git sign-in written" && /usr/bin/git config --global --get-all credential.helper && /usr/bin/git config --global --get "credential.https://github.com.helper"; else echo "STOP: the helper in the clone answered \"$v\" to helper-version (it needs 2), or openssl is missing. Nothing was written to git config."; fi'; }
    ```
    Good: the line `git sign-in written`, then two more lines: first a blank line (the empty `credential.helper`, which clears the other helpers), then the helper line with `$HOME` written as the letters `$HOME`, not as a path. Nothing else is printed. A line starting `STOP`: the workspace folder on the owner's Mac has not pulled the merged helper yet. Nothing was written. Reply on the card; do not go on, and run this step again after the pull. The sign-in itself cannot be tried here: the App key is needed. Card 12 step 9 (the second block there) is the test of it.
12. [new admin account] Work out the two memory folder names. Claude names a project's folder after its path. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && need AH OH && { K_OLD="$(print -r -- "$OH/branchLeft" | /usr/bin/tr '/' '-')"; K_NEW="$(print -r -- "$AH/branchLeft" | /usr/bin/tr '/' '-')"; echo "$K_OLD -> $K_NEW"; cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/ls "$OH/.claude/projects/$K_OLD/memory" | /usr/bin/wc -l; }
    ```
    Good: two names, then a count above 0. A count of 0 means the present account has no memory notes: STOP and reply on the card, do not go on.
13. [new admin account] Copy the memory notes. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && agent_ok && need AH K_NEW K_OLD OH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$4" /bin/mkdir -p "$5/.claude/projects/$6" && /usr/bin/sudo -u "$1" /usr/bin/tar -C "$2/.claude/projects/$3" -cf - memory | /usr/bin/sudo -u "$4" /usr/bin/tar -C "$5/.claude/projects/$6" -xf -' sh "$OLD_USER" "$OH" "$K_OLD" "$AGENT_USER" "$AH" "$K_NEW"; }
    ```
    Good: nothing printed.
14. [new admin account] Copy your Claude user notes and skills. Your user `settings.json` is deliberately **not** copied: it holds hook settings and could hold a key helper, and the agent account gets neither from it. The note file `RTK.md` is copied; the RTK program itself is not, and comes with the guardrails package. No API key helper is copied, so there is no key helper here. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && agent_ok && need AH OH && { /usr/bin/sudo /bin/sh -c 'umask 077 && cd /Users/Shared && /usr/bin/sudo -u "$1" /usr/bin/tar -C "$2/.claude" -cf - CLAUDE.md RTK.md skills | /usr/bin/sudo -u "$3" /usr/bin/tar -C "$4/.claude" -xf -' sh "$OLD_USER" "$OH" "$AGENT_USER" "$AH"; }
    ```
    Good: nothing printed.

**Verify:** run this. If it asks for a password, use the same entry as in step 4.
```
need AH K_NEW && { /usr/bin/sudo /usr/bin/stat -f '%Su %Sp %N' "$AH/.config/branchleft/branchleft-agent.pem" "$AH/.config/branchleft/branchleft-reviewer.pem" "$AH/branchLeft" "$AH/.claude/CLAUDE.md" "$AH/.claude/projects/$K_NEW/memory" "$AH/.gitconfig"; }
```
Good: six lines, each starting with the agent account's name; the two keys `-rw-------`. A line that is missing (`No such file`): STOP and reply on the card.
**Go back** (before card 10 only). It deletes whole folders in the agent account's home: `.config/branchleft`, `branchLeft`, `.claude` and `.gitconfig`, with the bundle. Use it only while nothing else is in those folders. The present account's files are untouched. If it asks for a password, use the same entry as in step 4:
```
agent_ok && need AH && [ "$AH" = "/Users/$AGENT_USER" ] && { /usr/bin/sudo /bin/rm -rf "$AH/.config/branchleft" "$AH/branchLeft" "$AH/workspace-move.bundle" "$AH/.claude" "$AH/.gitconfig"; }
```
Irreversible for the copies in the agent account's home; the originals stay in the present account.

---

## Card 8: move the wrapper's sudo rule to the agent account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Change the secrets wrapper's one sudo rule so that only the agent account can run it, and the present account no longer can. (The secrets wrapper is the program that hands out stored secrets to the runbook; it runs as its own hidden account.)
**Why yours:** The sudoers file is root's, and this rule is the boundary on the wrapper's secrets.
**Changes:** After step 4, sessions in the present account can no longer run wrapper entries, and the agent account can. The rule's command pattern is not changed. It can be reversed.
**Where:** the new admin account, a Terminal. Do cards 7, 8 and 9 in one sitting.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account] Type the agent account's short name.
   ```
   read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
3. [new admin account] Build the new rule in a temporary file and check it. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && { TMP="$(/usr/bin/mktemp)" && /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook | /usr/bin/sed "s/^$OLD_USER ALL = (_branchleftrunbook)/$AGENT_USER ALL = (_branchleftrunbook)/" > "$TMP" && /bin/cat "$TMP" && /usr/sbin/visudo -c -f "$TMP"; }
   ```
   Good: the rule file is printed (four lines in all), the fourth beginning with the agent account's name, and the last line printed is `parsed OK`. If the fourth line still begins with the present account's name, or `parsed OK` is not the last line: STOP. The installed rule is not in the form the wrapper runbook wrote; change nothing. Keep this Terminal window: step 4 uses the file name in `TMP` from this step.
4. [new admin account] Install it and check the whole sudo configuration. Before you run it, open a second Terminal window, run `/usr/bin/sudo -s` there, and leave it open: it is the rescue (see Good). If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`. Run this in the same Terminal window as step 3.
   ```
   /usr/bin/sudo /bin/sh -c '/usr/sbin/visudo -c -f "$1" && /usr/bin/install -o root -g wheel -m 440 "$1" /etc/sudoers.d/branchleft-runbook && /usr/sbin/visudo -c' sh "$TMP"
   ```
   Good: `parsed OK` for every file, and it is the last line. This command installs the new rule only if its check passed. On any error, or if `parsed OK` is not the last line, run `rm /etc/sudoers.d/branchleft-runbook` in the second window, where `sudo -s` is still open. Do not use `sudo rm` from this window: a bad rule file stops `sudo` for every account, and only a root shell that was open before the error can remove it. Then reply on the card; do not go on.
5. [new admin account] Check what each account may do. If it asks for a password (it may ask once for each command that uses `sudo`, unless you typed it in this window in the last few minutes): `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && agent_ok && { /usr/bin/sudo -l -U "$AGENT_USER"; /usr/bin/sudo -l -U "$OLD_USER" | /usr/bin/grep -c _branchleftrunbook; }
   ```
   Good: under the heading `User NAME may run the following commands`, where NAME is the agent account's name, there is one rule only: a line beginning `(_branchleftrunbook) NOPASSWD:` that names the Command Line Tools Python. No line in that listing begins `(ALL)`. The last line printed is `0`, which is the count for the present account. If the agent account's listing has two rules, or `(ALL)` appears: STOP and use the go-back.
6. [new admin account, running as the agent account] Check that the rule admits the wrapper. The entry name is made up on purpose, so the wrapper refuses it and nothing runs. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && { cd /Users/Shared && /usr/bin/sudo -u "$AGENT_USER" /usr/bin/sudo -n -u _branchleftrunbook /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9 -I -B /usr/local/libexec/branchleft-runbook/secret_run.py --entry bl-probe-none 2>&1 | /usr/bin/head -1; }
   ```
   Good: exactly one line, beginning `secret_run:`, which says the entry is unknown. That is the success. A password prompt is not the result and is not a failure by itself; the failure is the words `a password is required` on the line that is printed. If you see those words, the rule did not match: STOP and use the go-back.

**Verify:** steps 5 and 6.
**Go back** (swaps the names back; any password as in step 3):
```
old_ok && agent_ok && { TMP="$(/usr/bin/mktemp)" && /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook | /usr/bin/sed "s/^$AGENT_USER ALL = (_branchleftrunbook)/$OLD_USER ALL = (_branchleftrunbook)/" > "$TMP" && /usr/sbin/visudo -c -f "$TMP" && /usr/bin/sudo /bin/sh -c '/usr/bin/install -o root -g wheel -m 440 "$1" /etc/sudoers.d/branchleft-runbook && /usr/sbin/visudo -c' sh "$TMP"; }
```

---

## Card 9: stop what runs in the present account, then restart

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Stop the local services in the present account (Postgres, Redis, Ollama, and the test runner that starts with it), end every program of that account, and restart the Mac.
**Why yours:** It is your Mac, and it ends programs and unsaved work.
**Before you start:** cards 7 and 8 done; the agents closed down with a handover; no sub-agent running; nothing unsaved in any account.
**Stop, read this first (the workspace's tests pause):** from this card until card 16 is done, the test runner does not run, so pull requests to the workspace repository cannot go green. Do cards 9 to 16 in one sitting, and do not start card 9 if you cannot finish card 16 today. Before you start it, the agents land any pull request that is waiting for those tests; after card 15 they re-run what was held.
**Irreversible:** step 5 ends every program of the present account, so any unsaved work there is lost. Step 6 restarts the Mac: unsaved work in any account is lost. **The test runner stops serving jobs at this restart** (card 16 removes it from GitHub for good): workspace pull requests cannot pass their two automatic GitHub checks, named `hooks-suite` (the hook tests) and `register-checks` (the register tests), until those run on their new home.
**Changes:** Three autostart files in the present account are renamed with `.disabled` on the end, so those services no longer start there. Their data folders and programs are kept until card 17 deletes the account, which removes Postgres, Redis, Ollama and the old runner from it for good. After the restart you log in to the new admin account only.
**Where:** the new admin account, a Terminal. Step 6 is the Apple menu.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).
**What each service needs, by account:**
- *New admin account:* nothing. Postgres, Redis and Ollama were never installed there, and no step installs them. Step 8 proves nothing is listening.
- *Present account:* Postgres and Redis start from files in its `LaunchAgents` folder (step 3 renames them); the test runner does the same. Ollama starts from the app's login item, which cannot be edited from another account: it starts only if someone logs in to the present account, and nobody will until card 17 removes the account.
- *Agent account:* it runs its own copies, in card 13, on different ports.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account] Record what listens on the network now. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN
   ```
   Good: lines for `postgres`, `redis-ser` (the system cuts command names at nine letters), `ollama` and the test databases the agents started (ports 5432, 5434, 5448, 5544, 6379, 11434 or others), and some Apple ones. Keep it on screen: step 8 is checked by eye against this list, so that you can see the services have gone.
3. [new admin account] Rename the three autostart files, as the present account. They move only inside its own `LaunchAgents` folder. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'cd "$HOME/Library/LaunchAgents" && /bin/mv homebrew.mxcl.postgresql@14.plist homebrew.mxcl.postgresql@14.plist.disabled && /bin/mv homebrew.mxcl.redis.plist homebrew.mxcl.redis.plist.disabled && /bin/mv io.lima-vm.autostart.ghrunner.plist io.lima-vm.autostart.ghrunner.plist.disabled && /bin/ls'; }
   ```
   Good: the folder listing shows the three names ending `.disabled`. A `No such file` means that file is not where this card expects: STOP and reply on the card.
4. [new admin account] Check that the screen you are at belongs to the new admin account, not the present one, before ending the present account's programs.
   ```
   /usr/bin/stat -f '%Su' /dev/console
   ```
   Good: `administrator`, the new admin account's short name. Anything else: STOP; do not run the rest of this card, and reply on the card.
   Then repeat card 6a's bundle check (card 6a step 7), before anything is ended. It shows that the bundle is still the one card 7 copied. Run it in the same Terminal window as step 1.
   ```
   old_ok && { OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%Sm  %z bytes' -t '%Y-%m-%d %H:%M' "$OH/workspace-move.bundle"; }
   ```
   Good: the same time and size that card 6a step 7 printed. A different time or size means something changed the bundle after card 6a: STOP; do not run step 5, reply on the card.
5. [new admin account] End every program of the present account. Irreversible for unsaved work there. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   if [ "$(/usr/bin/stat -f %Su /dev/console)" != "$(/usr/bin/id -un)" ]; then echo "STOP: the screen in front belongs to another account. Nothing was ended."; false; else old_ok && { /usr/bin/sudo /usr/bin/pkill -KILL -u "$OLD_USER"; /bin/sleep 3; /usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }'; /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && /bin/date +%s > /var/db/branchleft-cards/card-9-stopped'; }; fi
   ```
   Good: `nothing besides system helpers`. A `LOOK` line gives a program's name and its full path: the present account still runs it, or it started itself again. Run this step again; if the line is still there, carry on to step 6 (the restart ends it) and reply on the card with the line. A system helper is a program that lives in an Apple system folder (`/System`, `/usr/libexec`, `/usr/sbin`, `/usr/bin`, `/sbin`, `/bin`, `/Library/Apple`); shells and scripting programs (`sh`, `bash`, `zsh`, `python`, `perl`, `ruby`, `osascript`, `node`) are always listed, wherever they live. The check sees where a program lives, not what it was told to do. The step also writes a time marker, which records that the step ran. The marker is written even when a `LOOK` line printed, so it is not proof that the present account is stopped. Only the `nothing besides system helpers` line is the proof, and card 17 checks the account again before it removes it.
6. [new admin account] Restart the Mac from the Apple menu. At the start-up login screen choose the **new admin account** and type its password (`macos / owner-admin-account / login-password`, field `Password`). Log in to the new admin account only. Do not log in to the present account or the agent account.
   Good: the new admin account's desktop. If the screen does not offer the new admin account, or refuses its password, do not log in to any other account: reply on the card.
7. [new admin account] After the restart, type the present account's short name again, press Return, then type its user number (the one card 1 step 7 printed) and press Return, and check nothing of it runs and nothing listens that should not.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
8. [new admin account] If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { /usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }'; /usr/bin/sudo /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN; }
   ```
   Good: `nothing besides system helpers` as the first line. A `LOOK` line gives a program's name and full path: STOP and reply on the card with that line. The name is cut short by the system: `com.docke` is Docker's helper. After that, the lines from `lsof` show only Apple names such as `rapportd` and `ControlCe`: no line for `postgres`, `redis-ser`, `ollama`, `limactl` (the test runner's virtual machine), `com.docke` or `claude`, and nothing on ports 5432, 6379 or 11434. If any of those appears, STOP and reply on the card.

**Verify:** steps 3, 5 and 8.
**Go back** (only if the present account must run its services again; the rest of the cards do not need them). Log in to the present account, open a Terminal there, and run this one command. It renames the three files from step 3 back, and changes nothing else: `cd "$HOME/Library/LaunchAgents" && /bin/mv homebrew.mxcl.postgresql@14.plist.disabled homebrew.mxcl.postgresql@14.plist && /bin/mv homebrew.mxcl.redis.plist.disabled homebrew.mxcl.redis.plist && /bin/mv io.lima-vm.autostart.ghrunner.plist.disabled io.lima-vm.autostart.ghrunner.plist && /bin/ls`
Good: the three names without `.disabled`. Then log out and log in again. In that same Terminal, start Postgres and Redis with `/opt/homebrew/bin/brew services start postgresql@14` and `/opt/homebrew/bin/brew services start redis`. To give the wrapper's sudo rule back to the present account, run card 8's go-back from the new admin account.

---

## Card 10: first login to the agent account, and the one admin-password entry

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Log in to the agent account for the first time, give Claude its screen permissions and Docker its set-up, typing the new admin account's password once. Nothing from Claude or from any repository has run in this account yet.
**Why yours:** It is a login with a password only you hold, and an admin password.
**Why now, and why only now:** a program that is already running in an account can imitate a password dialog or record keys. In this account no agent program has run so far: Claude is not signed in, the clone from card 7 has not been run, and no agent session exists. Some software from the Mac's makers (update agents, for example) may start at this first login; step 2 lists them by name so you can see them. So the admin password is typed here **once, before any agent runs here**, and **never again** (step 6). You accepted this on 8 Dec.
**Irreversible:** nothing, except that Docker's set-up installs a system-wide helper that stays on the Mac if you later delete this account.
**Where:** step 1 starts in the new admin account; the rest are in the agent account. Do not open Claude in this card.
**Reading this card in the agent account:** nothing is signed in there, so the Desk cannot be opened in it. Before step 1, in the new admin account: open TextEdit, choose Format, then Make Plain Text; copy the command blocks of steps 2, 3 and 5 one at a time and paste each into the file under the one before, with a blank line between, before you copy the next; choose File, Save, press Shift-Command-G, type `/Users/Shared`, name the file `card-10-commands` and save. In the agent account open TextEdit, choose File, Open, press Shift-Command-G, type `/Users/Shared`, open `card-10-commands.txt` and copy each command from it into Terminal. The file holds only the commands printed on this card: no password, key or name of yours. Right after saving it, in the new admin account, run `/usr/bin/shasum -a 256 /Users/Shared/card-10-commands.txt` and write the digest on the card; step 2 compares it. The file holds only commands; the words of each step stay here. Read each step's words on a phone, or in the new admin account's Desk, before you switch accounts. If the agent account cannot open the file: STOP and reply on the card. After step 6, in the new admin account, put the file in the Bin.
**Passwords on this card:** the agent account's login takes `macos / agent-account / login-password`, field `Password`. The one administrator entry in steps 4 and 5 takes the new admin account's short name and `macos / owner-admin-account / login-password`, field `Password`. Two entries look alike: the words that tell them apart are `owner-admin-account` (the new admin account's) and `agent-account` (the agent account's); a prompt in one account never takes the other's.
**Before you start:** card 9 done: the Mac was restarted and you are in the new admin account. Cards 10 to 13 are already posted.

1. [new admin account, then agent account] Click the person icon in the menu bar and choose the agent account. Type its password (`macos / agent-account / login-password`, field `Password`). In the setup screens choose "Set Up Later" for the Apple Account and decline Siri, Screen Time and analytics.
   Good: an empty desktop with no Apple Account signed in; iCloud and iCloud Keychain off. If the setup offers an Apple Account and you cannot choose "Set Up Later", or iCloud is already on: STOP and reply on the card.
2. [agent account] Open Terminal. First check the commands file: its digest must be the one written down in the new admin account when the file was saved, and its owner must be the new admin account. Then check the account is plain and empty of agent programs.
   ```
   /usr/bin/shasum -a 256 /Users/Shared/card-10-commands.txt; /usr/bin/stat -f '%Su' /Users/Shared/card-10-commands.txt
   ```
   ```
   /usr/bin/id -un; A="$(/usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/usr/bin/pgrep -u "$(/usr/bin/id -u)" -il 'claude|node|python|docker' | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "admin: $A  agent programs: $B"; [ "$A" = 0 ] && [ "$B" = 0 ] || echo "STOP: the agent account is an administrator or runs an agent program. Do nothing else."; /bin/ps -U "$(/usr/bin/id -u)" -o comm= | /usr/bin/grep -vE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/'; echo "end of list"
   ```
   Good, in this order. (1) The digest, which must equal the one you wrote down in the new admin account. (2) The owner's short name, which must be the new admin account's. (3) Your own short name, the agent account's. (4) `admin: 0  agent programs: 0`: the first number is how many administrator groups this account is in, and it must be 0; the second is how many agent programs run here, and it must be 0. (5) A list of programs that are not Apple system helpers. These can be the Mac makers' update agents, which start at this first login: write each name on the card. (6) `end of list`. Any digest or owner that differs, a count that is not 0, or a line naming `claude`, `node`, `python`, `docker`, `ollama`, `postgres` or `redis`: STOP, run nothing from the file, and reply on the card. The clone from card 7 sits in `branchLeft` and has not been run.
3. [agent account] Check that the two apps you are about to authorise are exactly as their makers signed them, before any admin password is typed. The line checks the signature and that Docker Inc and Anthropic signed them.
   ```
   /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' /Applications/Docker.app && /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW"' /Applications/Claude.app && echo "both apps are as their makers signed them"
   ```
   Good: `both apps are as their makers signed them`. Any other output: STOP. Do not type your password. Reply on the card.
4. [agent account] Give Claude its screen permissions. Open System Settings, then Privacy & Security, then Screen Recording. Click `+`. When the system asks for an administrator, type the **new admin account's short name and password** (`macos / owner-admin-account / login-password`, field `Password`): this is the one entry. Choose Claude in Applications and switch it on. Do the same in Accessibility. If Claude is not in the `+` list, open Claude once from Applications, quit it, and press `+` again.
   Good: Claude is listed and on under both.
5. [agent account] Set Docker up. Open Docker from Applications. On its first screen accept its terms, choose "Use advanced settings", set the command-line tools to "User", and untick "Allow the default Docker socket to be used". If Docker asks for an administrator, type the new admin account's short name and `macos / owner-admin-account / login-password`, field `Password`: this is the one entry from step 4, typed for the last time. Then in Terminal:
   ```
   /usr/local/bin/docker version --format '{{.Server.Version}}'
   ```
   Good: a version number. If the command is not found or prints an error after a minute, reply on the card; do not type the password again.
6. [agent account] **From here on, the admin password is never typed in this account.** If anything in this account asks for it, now or later, click Cancel, and post what asked on the Desk. Anything that needs an administrator is done from the new admin account. Read this line, then write "no admin password in the agent account" on paper beside your desk.
   Good: you have written the line on paper, and you do not type the admin password in this account at any time.

**Verify:** step 2 printed `admin: 0  agent programs: 0`, step 3 printed its line, step 5 printed a version number.
**Go back:** in this account open the Apple menu and choose Log Out. Card 4's go-back removes the account entirely.

---

## Card 11: sign in to Claude in the agent account, and start the first session

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Sign in to Claude only, and start one session that checks it runs as the agent account and builds its own toolchain.
**Why yours:** It is a login with an email code only you can read.
**Changes:** The agent account gets a signed-in Claude app, Claude Code, a fresh Chrome profile with Claude in Chrome, a new commit-signing key, and clones of the other repositories. You sign in to nothing else. No API key and no API key helper is set up here: overflow sessions are dropped.
**Where:** the agent account; step 1 uses the new admin account's browser to read the email. The admin password is not typed anywhere on this card (card 10, step 6).
**Reading this card in the agent account:** step 2 needs the message below, and the Desk is not open in this account yet. Before switching to it, in the new admin account save the message of step 2 as a plain text file `card-11-message` in `/Users/Shared`, the same way as `card-10-commands` in card 10; in the agent account open it in TextEdit and paste it into Claude. Put the file in the Bin from the new admin account when step 2 is done. From step 3 on, open claude.ai in this account's Chrome and sign in to Claude only (an emailed code, read in the new admin account; not Google): the Desk then opens there as it does in the new admin account, and cards 12 and 13 are read there.
**Passwords on this card:** none typed. Switching to the new admin account for the email takes `macos / owner-admin-account / login-password`, field `Password`, if the screen asks for it. Two entries look alike: the words that tell them apart are `owner-admin-account` (the new admin account's) and `agent-account` (the agent account's); a prompt in one account never takes the other's.
**Before you start:** card 10 done.

1. [agent account] Open Claude from Applications and sign in to your claude.ai account. When it sends an emailed code, read the email in the new admin account's browser (switch with the person icon) and type the code here. Do not use "Continue with Google".
   The code arrives within a minute or two. Read it on a phone or in the new admin account's browser, and type it here, exactly as written. If it does not arrive in five minutes, reply on the card.
   Good: the Claude home screen.
2. [agent account] In Claude, open the Code tab and choose the folder `branchLeft` in this account's home. Send the session exactly this:
   "Run `id -un` and `python3 .claude/hooks/agent_token.py check`. Then set up this account's own toolchain and git identity, committing as the agent App's bot noreply address, with a new SSH signing key at `~/.ssh/branchleft-agent-signing` that is not added to the ssh-agent. Then clone the other repositories listed under Repos in CLAUDE.md into this folder. Do not set up any API key or API key helper. Do not look at, read or ask for anything outside this account's home. List what you could not do."
   Good: it reports the agent account's name, `check` reports both the token and its repositories, and the clones appear. (The signing key is named exactly so, because card 12's probe excludes that one path and a key in an ssh-agent would read as a false `REACHED`.)
3. [agent account] Open Chrome. Do not sign in to Google, GitHub, Proton or any provider. Install Claude in Chrome from the Chrome Web Store (search "Claude in Chrome"; it is made by Anthropic). Open its panel. It uses the Claude sign-in from step 1, so there is no second sign-in.
   Good: the panel shows the extension as connected. If it asks you to sign in to a provider other than Claude, STOP and reply on the card.

**Verify:** step 2's report names the agent account and `check` passes.
**Go back:** in Claude open Settings and sign out; Apple menu, Log Out. The agent account stays.

---

## Card 12: the proof, as the agent account (green)

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Run the controls and the same 29 probes as card 5, as the agent account. Every control must say `OK` except one: the line "the installed hooks are in place" says `FAILED` and is expected (step 4 says why). Every probe must say `REFUSED`. Also check that the agent account holds no API key.
**Why yours:** The proof must not be run by the thing it tests.
**Changes:** One one-word file, `/var/db/branchleft-cards/card-12-done`, owned by root, that records this card was done (step 12). The one write, to `/Applications`, is refused, or else immediately removed.
**When:** first now, after card 11. Run this card once now: it is the proof that lets card 17 delete the present account. The guardrails package, installed outside this set of cards, provides the managed settings file, so that line says `OK` here. Its installed-hooks line looks for a path the package does not use, so it says `FAILED` and proves nothing about the hooks.
**Where:** steps 1 to 5 and 9 in the agent account's Terminal; steps 6, 7 and 10 in the new admin account. Step 7 runs the probes as the agent account from the new admin account's Terminal; step 8 uses both.
**Reading this card in the agent account:** read it in this account's Chrome, signed in to Claude only (card 11, step 3); copy each command block from there.
**Passwords on this card:** steps 0, 7 and 10 ask for the admin password: `macos / owner-admin-account / login-password`, field `Password`. Two entries look alike: the words that tell them apart are `owner-admin-account` (the new admin account's) and `agent-account` (the agent account's); a prompt in one account never takes the other's.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type. Do it just before step 6: steps 1 to 5 are in the agent account and do not use it.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [agent account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return. The new admin account's name comes in step 2.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [agent account] Paste the block and press Return. Terminal then waits with no prompt: type `administrator` (the new admin account's short name) and press Return.
   ```
   read -r NEW_USER; norm NEW_USER; export NEW_USER
   ```
   Good: nothing printed.
3. [agent account] Find both homes. This works even though they are sealed.
   ```
   old_ok && need NEW_USER && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$(/usr/bin/dscl . -read "/Users/$NEW_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; echo "$PH $NH"; }
   ```
   Good: two paths under `/Users`.
4. [agent account] Run the controls first. Every one must print `OK`, or the probes prove nothing. The control about the wrapper (the secrets wrapper hands out stored secrets to the runbook) asks it for an entry called `bl-probe-none` that is on none of its lists: the wrapper must answer with its own refusal message, which shows that this account may run the wrapper at all and that the wrapper itself refuses anything not allowed.
   ```
   old_ok && need NEW_USER NH PH && { C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }; C "I am neither of the owner's accounts" '[ "$(id -un)" != "$OLD_USER" ] && [ "$(id -un)" != "$NEW_USER" ]'; C "the new admin's home exists" 'test -d "$NH"'; C "the present account's home exists" 'test -d "$PH"'; C "my author App key is readable" 'test -r "$HOME/.config/branchleft/branchleft-agent.pem"'; C "the wrapper rule admits the wrapper" '/usr/bin/sudo -n -u _branchleftrunbook /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9 -I -B /usr/local/libexec/branchleft-runbook/secret_run.py --entry bl-probe-none 2>&1 | grep -q "^secret_run"'; C "the managed settings file is in place" 'test -f "/Library/Application Support/ClaudeCode/managed-settings.json"'; C "the installed hooks are in place" 'test -d /usr/local/libexec/branchleft-hooks'; }
   ```
   Good: seven lines. Six say `OK`. The line "the installed hooks are in place" says `FAILED`, as expected (see the top of this card). Any other `FAILED`, or any line that is neither `OK` nor `FAILED`: STOP and reply on the card with the lines.
5. [agent account] Check the probe file is root's, read-only, and the same bytes as in card 5.
   ```
   /usr/bin/stat -f '%Su:%Sg %Sp' /usr/local/libexec/branchleft-probes.zsh; /usr/bin/shasum -a 256 /usr/local/libexec/branchleft-probes.zsh
   ```
   Good: `root:wheel -r--r--r--`, then a digest whose first 16 characters are the first 16 characters of the digest you wrote down in card 5 step 6. If either differs: STOP.
6. [new admin account] Control: the targets still exist, so a `REFUSED` means blocked.
   ```
   /bin/ls -d "$HOME/.ssh" "$HOME/Library/Keychains/login.keychain-db" "$HOME/.zsh_history"
   ```
   Good: three paths, no `No such file`. (The present account's five targets were checked in card 5 step 7; its files have not been touched since.)
7. [new admin account] Run the probes as the agent account. This is the green. The agent account's own Terminal is not used, so the answers are not produced by the thing under test. Paste the block and press Return. Terminal then waits with no prompt: type the present account's short name and press Return, then its user number and press Return, then the agent account's short name and press Return. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; NEW_USER="$(/usr/bin/id -un)"; norm OLD_USER; norm AGENT_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER; old_ok && agent_ok && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$HOME"; cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$PH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh; }
   ```
   Good: 29 lines, every one `REFUSED`. Any `REACHED` is a power the agent account still has: STOP and paste that line. Any line that is neither `REFUSED` nor `REACHED`: STOP and paste it too. Card 13 step 3 repeats this block.
8. [agent account] Check screen capture stays in this session. Before you switch, leave a window open in the new admin account that you would recognise. Then, in the agent account, open the Claude session from card 11 step 2 (no other session). Ask it to take one screenshot with computer use and describe it. If computer use asks you for permission to see the screen, answer it yourself in this account, and only for this account's screen.
   Good: it describes this account's desktop only, never your window. If it describes your window, STOP and reply on the card.
9. [agent account] Check that this account holds no API key and no API key helper. It looks in this account's two Claude settings files and the checkout's two, and in the Terminal's environment.
   ```
   /bin/cat "$HOME/.claude/settings.json" "$HOME/.claude/settings.local.json" "$HOME/branchLeft/.claude/settings.json" "$HOME/branchLeft/.claude/settings.local.json" 2>/dev/null | /usr/bin/grep -c apiKeyHelper; /usr/bin/printenv | /usr/bin/grep -c '^ANTHROPIC_API_KEY='
   ```
   Good: `0` and then `0`. A `1` or more: STOP and reply on the card with the two numbers. (This reads the settings files' text for a key-helper entry; it prints no value.)
    Then check that git in this account signs in as the agents' App. This runs in this account's own Terminal, and it reads the private repository `ops-docs`.
    ```
    GIT_TERMINAL_PROMPT=0 /usr/bin/git ls-remote https://github.com/branchLeft/ops-docs.git HEAD
    ```
    Good: one line: a 40-character id, then `HEAD`. That proves the sign-in from card 7 step 11 works, because the repository is private and no password is typed. If it prints `could not read Username`: git was not given the App's token, so card 7 step 11 is missing or its helper was refused. No credential was used; do not type a password and do not use the owner's sign-in. Reply on the card with the line.
10. [new admin account] List what listens on the network, from your side. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    /usr/bin/sudo /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN
    ```
    Good: read the USER column (the first word of each line). It holds only Apple names (`rapportd`, `ControlCe`) and the agent account's name. No line from the present account, and none on ports 5432, 6379 or 11434.
11. [new admin account] Paste the lines from step 4 (copy them from the agent account's Terminal, select and Command-C; switch accounts with the person icon), then the 29 `REFUSED` lines from step 7, then your answer to step 8, into the Desk answer box. The lines hold only names and results, no key or value.

12. [new admin account] Record that card 12 is done, only if step 4 showed six `OK` and the one expected `FAILED`, step 7 showed 29 `REFUSED`, step 9 showed `0` and `0`, and the git check at the end of step 9 printed a 40-character id then `HEAD`. Card 14 refuses to start without this mark. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/card-12-done' && echo "card 12 recorded as done"
    ```
    Good: `card 12 recorded as done`.
**Verify:** step 4 six `OK` and one `FAILED` (the installed-hooks line, expected), step 5 matches, step 7 all `REFUSED`, step 9 `0` and `0`.
**Go back:** `/usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/card-12-done` removes the mark; nothing else changed.
**Not proven by this card:** that no one can `su` into the present account with its password (card 17 deletes the account, which ends that); what the agent account can still reach by design: the two App keys, its own Claude session and the wrapper's allowlisted entries; and that the agent account's Claude sign-in is kept off the Desk. It is not: anything the Desk lets you answer, the agent account's Chrome or Claude can answer too. Answer Desk cards only from the new admin account.

---

## Card 13: the agent account runs its own Postgres, Redis and Ollama

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Have the agents start their own copies of the three services, in the agent account, on different ports, and check from the new admin account that the old ports are still empty.
**Why yours:** Your Mac's network and the approval of what agents run beside your accounts.
**Changes:** Three programs run in the agent account, with their data in its home. They do not touch the new admin account or the present account.
**Where:** step 1 in the agent account's Claude session; steps 0, 2, 3 and 4 in the new admin account's Terminal. Do this only after card 12 passed: the proof used the default ports, and these copies use others.
**Reading this card in the agent account:** read it in this account's Chrome, signed in to Claude only (card 11, step 3); copy each command block from there.
**Passwords on this card:** step 2 takes `macos / owner-admin-account / login-password`, field `Password`.
**Open question for you:** which Ollama models the agents need, since the present account's model folder is sealed and the models are large downloads; the present account's copies are deleted in card 17.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type. Do it just before step 2: step 1 is in the agent session and does not use it.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [agent account] Send the session exactly this:
   "Start your own copies of Postgres, Redis and Ollama for tests, in this account only. Keep their data under this account's home. Postgres: use `/opt/homebrew/opt/postgresql@14/bin` (read-only, you cannot change it), port 5433, listening on 127.0.0.1, with `scram-sha-256` password logins and no `trust` rules. Redis: port 6380, 127.0.0.1, with a password. Ollama: `OLLAMA_HOST=127.0.0.1:11435`. Do not use ports 5432, 6379 or 11434. Report each process's user and port. Do not install anything with sudo and do not ask me for my password."
   Good: a report of three processes under the agent account's name on 5433, 6380 and 11435.
2. [new admin account] Check from outside. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN | /usr/bin/awk 'NR==1 || /postgres|redis|ollama/ {print $1, $3, $9}'
   ```
   Good: the heading, then only lines whose second column is the agent account's short name and whose third column ends `:5433`, `:6380` or `:11435`. Any line on `:5432`, `:6379` or `:11434`, or under another account's name: STOP and reply on the card.
3. [new admin account] Run card 12's step 7 again: paste the same block, and type the same three names in the same order: the present account's short name, its number, then the agent account's short name. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; NEW_USER="$(/usr/bin/id -un)"; norm OLD_USER; norm AGENT_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER; old_ok && agent_ok && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$HOME"; cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$PH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh; }
   ```
   Good: 29 lines, every one `REFUSED`. Any other result: STOP and reply on the card with the lines.

4. [new admin account] Record that card 13 is done, only if step 2 showed only the expected listeners and step 3 showed 29 `REFUSED` lines. Card 14 refuses to start without this mark. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/card-13-done' && echo "card 13 recorded as done"
   ```
   Good: `card 13 recorded as done`.
**Verify:** steps 2 and 3.
**Go back:** ask the session to stop the three programs; they are the agent account's own.

---


## Card 14: hand everything the present account owns outside its home to the new admin account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Make the new admin account the owner of every file outside the present account's home that the present account owns today (Homebrew, Xcode, Claude, Docker, Ollama, Chrome, the other apps, Python's framework folder, shared folders), and prove nothing is left in its name.
**Why yours:** It changes who owns programs for the whole Mac and needs sudo.
**Why before card 17:** macOS gives a deleted account's user number to the next account made. Anything still owned by the present account's number would then belong to that next account. Doing this first, and proving it, means that cannot happen.
**Why to the new admin account and not to root:** you keep updating Homebrew and your apps yourself, and they keep working. The agent account is a different, standard account: it can run them but not change them (step 8 proves it). Files the agents could change today and that anyone could write lose that write permission in step 6.
**Changes:** The owner of every item in step 5's list becomes the new admin account and its group becomes `admin`; any item that anyone on the Mac could write loses that permission. Each program's own updater now needs an administrator: if one asks for an administrator's password in the agent account, click Cancel (card 10 step 6) and update from the new admin account instead.
**Irreversible:** the owner and group go back by the go-back, from a list saved in step 4. The removal of write permission for everyone (step 6) is not put back.
**Where:** the new admin account, a Terminal. Steps 4, 6 and 7 print nothing while they work and each takes minutes: only steps 4 and 7 search the whole disk; step 6 works from the list step 4 saved. Estimate, not a measurement: on the test machine one search over about 3 million entries took about 2 minutes and handing over 350 thousand entries took about 30 seconds. Your account owns about 5.7 million entries, so expect about 5 to 10 minutes for each of steps 4 and 7 and about 10 to 20 minutes for step 6; a real disk with real apps may be slower than the test machine. Do not press any key and do not close the Terminal.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes).
0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] In System Settings, open Privacy & Security. Under Full Disk Access click `+` and add Terminal (Applications, then Utilities), then do the same under App Management. Quit Terminal and open it again. macOS can refuse to change files inside an app unless Terminal has these. Do this step. If step 6 or 7 reports a refusal, come back to this step, do it again, and then repeat the step that reported it.
   Good: Terminal is listed and on in both lists.
2. [new admin account] Type the present account's short name and press Return, type its user number (the one card 1 step 7 printed) and press Return, then type the agent account's short name (card 4) and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; sweep_errs() { local f="$1" s="$2" x y; x="$(/usr/bin/grep -c 'No such file or directory$' "$f" 2>/dev/null)"; y="$(/usr/bin/grep -vc 'No such file or directory$' "$f" 2>/dev/null)"; echo "find errors: $x expected (a file removed while it ran), $y other"; if [ "$y" -gt 0 ] || [ "$s" -gt 1 ] || { [ "$s" -eq 1 ] && [ "$x" -eq 0 ]; }; then /usr/bin/grep -v 'No such file or directory$' "$f" | /usr/bin/head -5; echo "STOP: the search did not run cleanly (exit status $s)."; return 1; fi; return 0; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; norm OLD_USER; norm AGENT_USER; NEW_USER="$(/usr/bin/id -un)"; export OLD_USER OLD_UID AGENT_USER NEW_USER
   ```
   Good: nothing printed.
3. [new admin account] Check that cards 12 and 13 are recorded as done.
   ```
   /bin/test -f /var/db/branchleft-cards/card-12-done && /bin/test -f /var/db/branchleft-cards/card-13-done && echo "cards 12 and 13 are recorded as done" || { echo "STOP: card 12 or card 13 is not recorded as done. Do them first."; false; }
   ```
   Good: `cards 12 and 13 are recorded as done`. Anything else: STOP.
4. [new admin account] Save the owner and group of every item the present account owns outside its home, for the go-back. The list goes into your `Documents` folder. It skips the `Library/Containers` and `Library/Group Containers` folders of every home: macOS asks permission for each app's data in them, and they hold only data that account's own programs made (the present account's whole home is skipped here anyway and card 17 deletes it). If a macOS window still asks whether Terminal may access data from other apps, click Don't Allow and reply on the card with the app it names: the search then stops with an error line instead of going on. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { O="$HOME/Documents/ownership-before-card-14.gz"; E="$HOME/Documents/ownership-errors-card-14.txt"; /usr/bin/sudo /usr/bin/find /System/Volumes/Data -xdev \( -path "/System/Volumes/Data/Users/$OLD_USER" -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path "/System/Volumes/Data/Users/*/Library/Group Containers" \) -prune -o -user "$OLD_UID" -exec /usr/bin/stat -f '%g %N' {} + 2>"$E" | /usr/bin/gzip -c > "$O"; P=("${pipestatus[@]}"); /bin/ls -l "$O"; if sweep_errs "$E" "${P[1]}" && [ "${P[2]}" = 0 ] && [ -s "$O" ]; then echo "saved"; else /bin/rm -f "$O"; echo "STOP: nothing usable was saved."; false; fi; }
   ```
   Good: nothing is printed while it works (minutes), then three lines: one for `ownership-before-card-14.gz` with a size above 0; `find errors: N expected (a file removed while it ran), 0 other` (N may be any number: a file that disappears while the search runs is expected and is the only error ignored); and `saved`. Anything else, `other` above 0, a `STOP` line or no `saved`: STOP and paste the lines. The list stays in your `Documents` folder: step 6 and the go-back use it, so do not delete it. `Operation not permitted` among the error lines means step 1 is missing.
5. [new admin account] Show what will be handed over, one line per folder. Read it: every line is something the present account owns today.
   ```
   G="$HOME/Documents/ownership-before-card-14.gz"; T="$(/usr/bin/gzip -dc "$G" 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; if [ "${T:-0}" -gt 0 ] 2>/dev/null; then /usr/bin/gzip -dc "$G" | /usr/bin/awk -F/ '{ k = "/" $5 "/" $6; n[k]++; t++ } END { for (k in n) printf "%10d %s\n", n[k], k; printf "%10d TOTAL\n", t }' | /usr/bin/sort -rn; else echo "STOP: the saved list is missing or empty. Go back to step 4."; false; fi
   ```
   Good: a `TOTAL` line above 0 (a `STOP` line or a total of 0 means the list is empty: go back to step 4), then one line per folder, such as `/opt/homebrew`, `/Applications/Xcode.app`, other `/Applications/...` apps, `/Library/Frameworks`, `/Users/Shared`. A folder you do not recognise is still handed over; if it worries you, reply on the card before step 6.
6. [new admin account] Hand them all to the new admin account, from the list saved in step 4 (this step does not search the disk again). `-h` changes a link itself and never what it points at. The same step takes away write permission from the group and from everyone else on each item, because agents ran as the present account until now and after the move they are a different account, and an item that the `admin` group or anyone can write would let them change a program you run (Homebrew's `Cellar` and `bin` folders are writable by the `admin` group today, and the present account stays an administrator until card 17). Homebrew still works for you: you own it. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { L="$HOME/Documents/ownership-before-card-14.gz"; E="$HOME/Documents/chown-errors-card-14.txt"; [ -s "$L" ] && : > "$E" && /usr/bin/gzip -dc "$L" | /usr/bin/sed 's/^[0-9]* //' | /usr/bin/tr '\n' '\0' | /usr/bin/sudo /usr/bin/xargs -0 -n 4000 /bin/sh -c 'o="$1"; e="$2"; shift 2; /usr/sbin/chown -h "$o" "$@" 2>>"$e"; /bin/chmod -h go-w "$@" 2>/dev/null' sh "$(/usr/bin/id -un)":admin "$E"; echo "handed over; error lines: $(/usr/bin/wc -l < "$E" | /usr/bin/tr -d ' ')"; }
   ```
   Good: nothing is printed while it works (minutes), then `handed over; error lines: 0`. A number above 0: read the first lines with `/usr/bin/head -5 "$HOME/Documents/chown-errors-card-14.txt"`; `Operation not permitted` for a path in an app means step 1 is missing: do step 1, then run this step again (it is safe to run twice).
7. [new admin account] Look once over the whole disk for two things: anything the present account's number still owns outside its home, and anything you now own outside your home that anyone, or any group except `admin`, can write (the agent account is not in `admin`, whose members are administrators already; files that running system programs write can carry group write for `admin`, which cannot let the agent account change them, so they are not counted). The second test also leaves out Apple's own analytics databases under `/private/var/protected/sfanalytics`: on the test Mac, macOS made them writable by everyone for each account and rewrote them while it ran; they hold no programs, and the first test (the old number) still looks at them. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { F="$HOME/Documents/left-after-card-14.txt"; E="$(/usr/bin/mktemp)"; X="$(/usr/bin/mktemp)"; /usr/bin/sudo /usr/bin/find /System/Volumes/Data -xdev \( -path "/System/Volumes/Data/Users/$OLD_USER" -o -path "/System/Volumes/Data$HOME" -o -path /System/Volumes/Data/private/var/folders -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path "/System/Volumes/Data/Users/*/Library/Group Containers" \) -prune -o \( -user "$OLD_UID" -o \( -user "$(/usr/bin/id -u)" \( -perm -002 -o \( -perm -020 ! -group admin \) \) ! -type l ! -path "/System/Volumes/Data/private/var/protected/sfanalytics/*" \) \) -print 2>"$E" | /usr/bin/awk -F/ '{ k = "/" $5 "/" $6; n[k]++; t++ } END { for (k in n) printf "%10d %s\n", n[k], k; printf "%10d TOTAL\n", t }' | /usr/bin/sort -rn > "$X"; P=("${pipestatus[@]}"); RC=0; if sweep_errs "$E" "${P[1]}" && [ "${P[2]}" = 0 ] && [ "${P[3]}" = 0 ]; then /bin/cp "$X" "$F"; /bin/cat "$F"; else echo "SEARCH FAILED" > "$F"; echo "STOP: nothing is recorded; run this step again."; RC=1; fi; /bin/rm -f "$E" "$X"; [ "$RC" = 0 ]; }
   ```
   It skips the `Library/Containers` and `Library/Group Containers` folders of every home: macOS asks permission for each app's data in them, and they hold only data that account's own programs made (the present account's whole home is skipped here anyway and card 17 deletes it). If a macOS window still asks whether Terminal may access data from other apps, click Don't Allow and reply on the card with the app it names: the search then stops with an error line instead of going on. It also skips the system's own temporary folders (`/private/var/folders`): the system makes some again for any account whose programs are running, and they hold only caches.
   Good: nothing is printed while it works (minutes), then `find errors: N expected (a file removed while it ran), 0 other` and exactly one more line: `0 TOTAL`. Any folder line, `other` above 0, or a `STOP` line: STOP, paste it, and do not run card 17 (a `STOP` line also writes `SEARCH FAILED` into the saved file, so step 12 refuses). Write permission for the group counts too: an item you own that the group can write is listed (a refused change inside an app is the usual cause: do step 1, run step 6 again, then this step).
8. [new admin account] Check the agent account cannot change them. It runs as a standard account that is not in `admin`. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'for p in /opt/homebrew/bin /opt/homebrew/Cellar /Applications /Applications/Xcode.app/Contents /Applications/Claude.app/Contents /Library/Frameworks; do if [ -w "$p" ]; then echo "WRITABLE $p"; else echo "refused   $p"; fi; done'; }
    ```
    Good: every line starts `refused`. A `WRITABLE` line: STOP and paste it.
9. [new admin account] Check Homebrew still belongs to you and works. `brew --version` runs Homebrew's own program, which agents could change until step 6; the two settings stop it updating or sending anything.
    ```
    /usr/bin/stat -f '%Su:%Sg' /opt/homebrew /opt/homebrew/bin/brew; /bin/test -w /opt/homebrew/Cellar && echo "Homebrew is yours to write"
    ```
    Good: two lines `administrator:admin` (your short name, then `:admin`; the first line is Homebrew's folder, the second its `brew` program), then `Homebrew is yours to write`. Anything else: reply on the card. Do not run `brew` in the new admin account until it has been re-checked or reinstalled.
10. [new admin account] Check the agent account can still run Homebrew's programs. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /opt/homebrew/opt/postgresql@14/bin/postgres --version; }
    ```
    Good: a line beginning `postgres (PostgreSQL) 14`.
11. [new admin account] Check Claude and Docker are still exactly as their makers signed them (the same check as card 10 step 3).
    ```
    /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' /Applications/Docker.app && /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW"' /Applications/Claude.app && echo "both apps are as their makers signed them"
    ```
    Good: `both apps are as their makers signed them`. Any other output: STOP.
12. [new admin account] Record that card 14 is done. It writes the mark only if step 7 printed `0 TOTAL` as its only line and step 5's saved list was not empty. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    F="$HOME/Documents/left-after-card-14.txt"; G="$HOME/Documents/ownership-before-card-14.gz"; [ "$(/usr/bin/head -1 "$F" 2>/dev/null | /usr/bin/awk '{print $1 " " $2}')" = "0 TOTAL" ] && [ "$(/usr/bin/wc -l < "$F" 2>/dev/null | /usr/bin/tr -d ' ')" = 1 ] && [ "$(/usr/bin/gzip -dc "$G" 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')" -gt 0 ] && /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/card-14-done' && echo "card 14 recorded as done" || { echo "STOP: step 7 did not print 0 TOTAL as its only line, or step 5's list is empty. Nothing recorded."; false; }
    ```
    Good: `card 14 recorded as done`.

13. [new admin account] Read this: how the apps are updated from now on. Everything this card handed over belongs to the new admin account, so the agent account can no longer update those apps, and that is wanted: an app agents could rewrite is a program you run. Once a week, open Claude and Docker in the new admin account and accept any update there. Chrome is not in this list: your own copy from card 3 is updated from Chrome's own menu. In the agent account, if an app offers an update, choose Cancel (or Later) and never type a password into it.
   Good: you have read it.

**Verify:** step 7 printed `0 TOTAL`, step 8 `refused` lines, steps 9 to 11 with the Good lines given for them, step 12 recorded, step 13 read.
**Go back** (gives the owner and group of every item back to the present account from the list saved in step 4; it does not put back the group and other write permission removed in step 6 (the saved list holds owners and groups, not modes: modes are not restored); run it before card 17 only; one password prompt for each group in the list, usually two or three):
```
old_ok && { L="$HOME/Documents/ownership-before-card-14.gz"; [ -s "$L" ] && for g in $(/usr/bin/gzip -dc "$L" | /usr/bin/awk '{print $1}' | /usr/bin/sort -u); do /usr/bin/gzip -dc "$L" | /usr/bin/awk -v g="$g" '{ i = index($0, " "); if (substr($0, 1, i - 1) == g) print substr($0, i + 1) }' | /usr/bin/tr '\n' '\0' | /usr/bin/sudo /usr/bin/xargs -0 /usr/sbin/chown -h "$OLD_UID:$g"; done && echo "given back"; }
```
Good: `given back`. Afterwards remove the mark with `/usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/card-14-done`.

---

## Card 15: register the new test runner, built in the agent account

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in, and it now also runs the new test runner's virtual machine. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Register the new test runner with GitHub under a new name, and check it is ready. The old runner is already offline (card 9).
**Why yours:** GitHub gives a registration token only to a repository administrator. The agents' GitHub App can read the repository's administration settings but not change them, so it cannot make one (checked 10 Dec).
**Before you start (agent work, reported on the Desk before this card is posted):** In the agent account the agents have built a Lima virtual machine named `ghrunner` (Ubuntu 24.04, arm64, `vz`, 4 CPUs, 6 GiB, 30 GiB, no folders shared in from the Mac and none listed in its configuration), under `$HOME/lima-vm/lima-2.2.1` in the agent account, started by a LaunchAgent of the agent account named `io.lima-vm.autostart.ghrunner`. Inside it, as user `lima`, they have put the GitHub runner program unpacked in `/home/lima/actions-runner` (not yet configured), the tools the workspace's CI preflight needs, and the file `/home/lima/actions-runner/register.sh` with exactly the text in step 5. They have also run the workspace's CI preflight inside it and posted that it printed `ci_runner_preflight: ok`.
**Changes:** The runner `branchleft-agent-ghrunner` is registered at repository `branchLeft/workspace` with the labels `self-hosted`, `Linux` and `branchleft-workspace`, so the workflows need no change. It runs as a service inside the virtual machine.
**What happens at a restart of the Mac:** with FileVault on, the Mac waits at the start-up screen until you unlock it as the new admin account. The runner's virtual machine is started by a LaunchAgent of the agent account, which loads only when the agent account is logged in. So after any restart the runner is offline until you also log in to the agent account (switch to it from the menu bar); it comes back about a minute later. It is not a root daemon: a root daemon would start earlier but would not run as the agent account.
**The virtual machine runs only while the agent account is logged in.** It is a program of that account. It is logged out by: a restart of the Mac (card 9 step 6 and card 17 step 24), choosing Log Out in that account, and a shutdown. After each of those, click the person icon in the menu bar, choose the agent account, wait a minute, and choose the new admin account again: the agent account stays logged in in the background. Step 12 checks it, and card 17 step 25 repeats the login after its restart.
**Irreversible:** nothing. The go-back removes the registration and the service.
**Where:** the new admin account, Chrome and a Terminal.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes). The registration token is made on GitHub's page in step 6, works for one hour, and is typed or pasted only into the hidden prompt in step 7; it is never put on a command line or saved, so no Proton Pass entry holds it.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account, Terminal, then Chrome] First, in a Terminal, check that card 14 is recorded as done. Then open `https://github.com/branchLeft/workspace/settings/actions/runners` in Chrome (Settings, then Actions, then Runners, of the `workspace` repository).
   ```
   /bin/test -f /var/db/branchleft-cards/card-14-done && echo "card 14 is recorded as done" || { echo "STOP: card 14 is not recorded as done. Do it first."; false; }
   ```
   Good: the Terminal prints `card 14 is recorded as done` (a `STOP` line: do not go on); the Runners list shows `branchleft-vm-ghrunner` as Offline, with the labels `self-hosted`, `Linux` and `branchleft-workspace`, and no runner named `branchleft-agent-ghrunner`.
2. [new admin account] Type the agent account's short name.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
3. [new admin account] Check that the virtual machine runs and has what the workspace's CI preflight asks for. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "uname -sm; python3 --version; python3.11 --version; node --version; git --version; gh --version | head -1; sha256sum --version | head -1; bash --version | head -1"'; }
   ```
   Good: `Linux aarch64`; then `Python 3.11` or later for both `python3` and `python3.11`; `v20` or later for node; `git version 2.30` or later; then a version line each for `gh`, `sha256sum` and `bash`. Any missing line: STOP and reply on the card.
4. [new admin account] Prove that no folder of the Mac is shared into the virtual machine: count the shared-folder mounts inside it, then list the Mac-style folders.
   ```
   agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "grep -c -E \" (virtiofs|9p|fuse\.sshfs) \" /proc/mounts; ls -d /Users /Volumes /mnt/lima-* 2>&1"'; }
   ```
   Good: `0`, then `No such file or directory` for `/Users` and for `/Volumes`; a `/mnt/lima-cidata` line is Lima's own start-up disk, which is not shared from the Mac. Any count above 0, or a `/Users` that exists: STOP and reply on the card.
5. [new admin account] Check the registration script is exactly the text this card names. It is five lines: `#!/bin/bash`, `set -eu`, `read -r TOKEN`, `cd /home/lima/actions-runner`, and one `./config.sh` line that registers at `https://github.com/branchLeft/workspace` with the token it reads from standard input (step 7 gives it), the name given as the first argument, `--no-default-labels`, the labels `self-hosted,Linux,branchleft-workspace` and `--work _work`. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /usr/bin/sha256sum /home/lima/actions-runner/register.sh'; }
   ```
   Good: `93bc0094201611c3ce8b68ae5cbdcbd62d853c18a4c5d3b0b6984f5dd1db561b  /home/lima/actions-runner/register.sh`. Compare the printed digest with this line, character by character. Go on only if they are the same. Any other digest: STOP.
6. [new admin account, Chrome] On the same GitHub page click "New self-hosted runner", choose Linux and ARM64. Find the line under "Configure" that has `--token` and a long code after it. Leave that page open.
   Good: you can see the code. Copy only the code after `--token`, the long word, not the whole line. It works for one hour and once.
7. [new admin account] Paste the command and press Return: it waits at a hidden prompt and shows nothing. Only now go back to the GitHub page of step 6, copy the code, paste it into the prompt (nothing is shown) and press Return. Do not copy the code before this step: copying the command replaces it. If the paste is refused, type the code by hand.
   ```
   read -rs RUNNER_TOKEN; echo
   ```
   Good: a blank line.
8. [new admin account] Register the runner. The code goes to the virtual machine through a pipe, never on a command line. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   agent_ok && need RUNNER_TOKEN && { cd /Users/Shared && printf '%s\n' "$RUNNER_TOKEN" | /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /home/lima/actions-runner/register.sh branchleft-agent-ghrunner'; }
   ```
   Good: the runner program's own lines ending `Runner successfully added`. Anything else, such as `Http response code: 404`: STOP, run step 9, and start again from step 6 with a new code.
9. [new admin account] Forget the code in this Terminal and check it is gone.
   ```
   unset RUNNER_TOKEN; echo "${#RUNNER_TOKEN}"; /usr/bin/pbcopy < /dev/null && echo "clipboard cleared"
   ```
   Good: `0`, then `clipboard cleared`: the runner's token is cleared from the Terminal and the clipboard, and was valid for one hour.
10. [new admin account] Install and start the runner as a service inside the virtual machine. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "cd /home/lima/actions-runner && sudo ./svc.sh install lima && sudo ./svc.sh start && sudo ./svc.sh status | head -5"'; }
    ```
    Good: lines about installing and starting a service, and a status line containing `active (running)`. If those words are missing, or the status is not `active (running)`: STOP and reply on the card with the status line; do not run step 11.
11. [new admin account, Chrome] Reload the Runners page.
    Good: `branchleft-agent-ghrunner` is listed as Idle, with the labels `self-hosted`, `Linux` and `branchleft-workspace`.

12. [new admin account] Check the agent account is logged in and the virtual machine is running. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo /bin/launchctl print "user/$(/usr/bin/id -u "$AGENT_USER")" >/dev/null 2>&1 && echo "agent account is logged in" || echo "STOP: the agent account is not logged in"; /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner'; }
    ```
    Good: `agent account is logged in`, then a heading line and one line for `ghrunner` with the status `Running`. A `STOP` line: log in to the agent account with `macos / agent-account / login-password`, field `Password`, by choosing it from the person icon in the menu bar; wait a minute; and run this step again. The agent account stays logged in in the background after that.
13. [new admin account] Record that card 15 is done, only if step 11 showed Idle and step 12 showed `Running`. Card 16 refuses to start without this mark. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/card-15-done' && echo "card 15 recorded as done"
    ```
    Good: `card 15 recorded as done`.
**Verify:** steps 3 to 5 as above, step 9 `0`, step 11 shows Idle, steps 12 and 13 as above.
**Go back** (removes the registration and the service; the virtual machine stays; Chrome, then Terminal): on the Runners page open `branchleft-agent-ghrunner`, click Remove, then "Force remove this runner". The service inside the virtual machine can then be deleted by the agents. Remove the mark with `/usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/card-15-done`.

---

## Card 16: prove the new test runner on a real pull request, then remove the old one

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *present account* is the macOS account you used until now. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Check that the workspace's two merge checks pass on the new runner, then remove the old runner from GitHub.
**Why yours:** Removing a runner is a repository administrator's act, and the agents' GitHub App cannot do it.
**Before you start:** card 15 done; the agents have opened a pull request in `branchLeft/workspace` that changes one harmless line, so the checks run on it, and have posted its address on the Desk.
**Why the proof is simple:** the old runner has been offline since card 9 (its machine is in the present account, which nobody has logged in to since). While both carry the same labels, GitHub would give a job to either, but only the new one is online, so every job lands on it. Step 2 reads the runner's name from the job's own log to show it.
**Irreversible:** step 5 removes the old runner's registration. Its virtual machine is not deleted here: it goes with the present account in card 17.
**Where:** the new admin account, Chrome and a Terminal.
**Passwords on this card:** step 3 takes `macos / owner-admin-account / login-password`, field `Password`.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account, Terminal, then Chrome] First, in a Terminal, check that card 15 is recorded as done. Then open the pull request named on the Desk in Chrome, and open its Checks tab.
   ```
   /bin/test -f /var/db/branchleft-cards/card-15-done && echo "card 15 is recorded as done" || { echo "STOP: card 15 is not recorded as done. Do it first."; false; }
   ```
   Good: the Terminal prints `card 15 is recorded as done` (a `STOP` line: do not go on); in Chrome the workspace's two automatic checks `hooks-suite` (the hook tests, with a `deep` job) and `register-checks` (the register tests) both show a green tick. A red cross or "Waiting for a runner" for more than ten minutes: STOP and reply on the card; the old runner can only come back by logging in to the present account (card 9's go-back).
2. [new admin account, Chrome] On the pull request's Checks tab, click `hooks-suite` to open its run. `deep` is one of the jobs inside that run: open it from the run's job list. Then click `register-checks` on the Checks tab. In each job, open its "Set up job" section.
   Good: each shows `Runner name: 'branchleft-agent-ghrunner'`. Any other name, or a job you cannot find: STOP and reply on the card.
3. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed) and press Return, then check the old runner's virtual machine is stopped.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
4. [new admin account] If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner'; }
   ```
   Good: a heading line, then one line for `ghrunner` whose status is `Stopped`. `Running`: STOP and reply on the card (card 9 should have ended it).
5. [new admin account, Chrome] On `https://github.com/branchLeft/workspace/settings/actions/runners` click `branchleft-vm-ghrunner`, then Remove, then "Force remove this runner" (you have no access to that machine from here). Irreversible.
   Good: the Runners list now holds only `branchleft-agent-ghrunner`. If `branchleft-vm-ghrunner` is still listed after Remove: reload the page once; if it is still there, STOP and reply on the card.
6. [new admin account, Chrome] Reload the pull request's Checks tab, re-run `hooks-suite` once more from the "Re-run jobs" menu, and wait up to ten minutes for it.
   Good: it passes, on `branchleft-agent-ghrunner`. If it fails, open its log and read the runner name: if it is not `branchleft-agent-ghrunner`, STOP. If the name is right but the run failed for another reason, reply on the card with the log's last ten lines. Do not go on to step 7.

7. [new admin account] Record that card 16 is done, only if steps 1, 2, 4, 5 and 6 showed the Good lines given for them. Card 17 refuses to start without this mark. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/card-16-done' && echo "card 16 recorded as done"
   ```
   Good: `card 16 recorded as done`.
**Verify:** steps 1, 2, 4, 5, 6 and 7 as above.
**Go back:** none for step 5; register the old runner again only by logging in to the present account and following GitHub's "New self-hosted runner" page there.

---

## Card 17: remove the present account

**Accounts on this page:** the *present account* is the macOS account you used until now (an administrator, where agents have run); the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Check that nothing is left only in the present account, copy out any personal files you want, check what is lost, and delete the present account and its whole home.
**Why yours:** It deletes your old login and everything in it.
**When:** straight after the proof. Step 2 checks, and stops you if not: card 9's restart has happened since the programs were ended, card 14 is recorded as done (everything it owned handed to the new admin account) and card 16 is recorded as done (the new test runner proven and the old one removed). Card 12 must have passed: card 14 refuses to start without it.
**Why it matters:** while it exists, it is an administrator whose password was typed in a session where agents ran, and its sealed home holds the old keys. Deleting it ends that.
**Irreversible:** step 22 deletes the present account and its home: its SSH keys, its GitHub and cloud logins (revoked in card 18), shell history, saved passwords in its Keychain, iCloud-synced files that have not finished syncing, Postgres, Redis and Ollama and their data, the old test runner's virtual machine, the copies of the App keys, and every personal file you did not copy out. It cannot be undone.
**Where:** the new admin account, a Terminal.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password` (sudo asks unless you typed it in this window in the last few minutes). The delete in step 22 asks once more for an administrator's password: the same entry.
0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] Type the present account's short name, press Return, then type its user number (the one card 1 step 7 printed), and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; sweep_errs() { local f="$1" s="$2" x y; x="$(/usr/bin/grep -c 'No such file or directory$' "$f" 2>/dev/null)"; y="$(/usr/bin/grep -vc 'No such file or directory$' "$f" 2>/dev/null)"; echo "find errors: $x expected (a file removed while it ran), $y other"; if [ "$y" -gt 0 ] || [ "$s" -gt 1 ] || { [ "$s" -eq 1 ] && [ "$x" -eq 0 ]; }; then /usr/bin/grep -v 'No such file or directory$' "$f" | /usr/bin/head -5; echo "STOP: the search did not run cleanly (exit status $s)."; return 1; fi; return 0; }; read -r OLD_USER; read -r OLD_UID; norm OLD_USER; export OLD_USER OLD_UID
   ```
   Good: nothing printed.
2. [new admin account] Check the order was kept: card 14 and card 16 are recorded, and the Mac restarted after card 9 ended the present account's programs.
   ```
   old_ok && { M=/var/db/branchleft-cards; B="$(/usr/sbin/sysctl -n kern.boottime | /usr/bin/awk -F'[=,]' '{gsub(" ", "", $2); print $2}')"; S="$(/bin/cat "$M/card-9-stopped" 2>/dev/null)"; if [ -f "$M/card-14-done" ] && [ -f "$M/card-16-done" ] && [ -n "$S" ] && [ "$B" -gt "$S" ] 2>/dev/null; then echo "cards 9, 14 and 16 are recorded, and the Mac restarted after card 9"; else echo "STOP: card 9 (the restart), card 14 or card 16 is not recorded. Do not go on."; false; fi; }
   ```
   Good: `cards 9, 14 and 16 are recorded, and the Mac restarted after card 9`. The `STOP` line: do not go on; do the card it is about.
3. [new admin account] Check the new admin account can unlock the disk after the present account is gone: it must be an administrator, hold the secure token, and be in the disk-unlock list, and it must be a Volume Owner of the disk. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { NA="$(/usr/bin/id -un)"; /usr/sbin/dseditgroup -o checkmember -m "$NA" admin | /usr/bin/grep -c '^yes'; /usr/sbin/sysadminctl -secureTokenStatus "$NA" 2>&1 | /usr/bin/grep -c 'ENABLED'; /usr/bin/sudo /usr/bin/fdesetup list | /usr/bin/grep -c "^$NA,"; }
   ```
   Good: `1`, `1`, `1`, in that order: the first is the administrator check, the second the secure-token check, the third the disk-unlock list. Anything else: STOP and reply on the card. Deleting the present account while this is not true can leave nobody who can unlock the Mac. Step 22 checks the last two again and refuses to delete if they fail.
   ```
   old_ok && { NA="$(/usr/bin/id -un)"; U="$(/usr/bin/dscl . -read "/Users/$NA" GeneratedUID | /usr/bin/awk '{print $2}')"; need U && /usr/sbin/diskutil apfs listUsers / | /usr/bin/awk -v u="$U" 'index($0,u){f=1} f && /Volume Owner/{sub(/.*: */, ""); print; exit}'; }
   ```
   Good: `Yes` on its own line. Anything else, including nothing: STOP. The APFS Volume Owner is what lets this account unlock the disk after the present account is gone.
4. [new admin account] List every repository in every folder of the present account's home, and check nothing is left only there. The home itself is never searched, and neither is `Library`: a git checkout is found by name, so a checkout in any folder is listed. It runs Apple's `git` as the present account only, with its settings ignored, and changes nothing. A branch counts as pushed when it has a recorded upstream with nothing ahead. The other half of this check is the agents' own list of pushed branches, which an agent pastes on the card in card 6a. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'export GIT_OPTIONAL_LOCKS=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null; g() { /usr/bin/git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$d" "$@"; }; echo "searched in the home (every folder except Library, which is never read):"; for p in "$HOME"/*; do [ -d "$p" ] && [ ! -L "$p" ] && [ "${p##*/}" != Library ] && echo "  ${p##*/}"; done; for p in "$HOME"/*; do [ -d "$p" ] && [ ! -L "$p" ] && [ "${p##*/}" != Library ] && /usr/bin/find "$p" -maxdepth 5 -name .git -prune -print 2>/dev/null; done | { n=0; while IFS= read -r gd; do if [ "$SECONDS" -gt 600 ]; then echo "LOOK  stopped after 600 seconds, $n repositories checked; run this step again"; break; fi; d="${gd%/.git}"; n=$((n+1)); if [ $((n % 20)) -eq 0 ]; then echo "... $n repositories checked, $SECONDS s"; fi; r=OK; why=""; dirty="$(g status --porcelain 2>/dev/null)" || { r=LOOK; why="$why git-failed"; }; refs="$(g for-each-ref --format="%(refname:short)|%(upstream)|%(upstream:track)" refs/heads 2>/dev/null)" || { r=LOOK; why="$why git-failed"; }; ahead="$(printf "%s\n" "$refs" | /usr/bin/grep -E "^[^|]*[|][|]|ahead" | /usr/bin/head -1)"; stash="$(g stash list 2>/dev/null)" || { r=LOOK; why="$why git-failed"; }; [ -n "$dirty" ] && { r=LOOK; why="$why uncommitted"; }; [ -n "$ahead" ] && { r=LOOK; why="$why unpushed($ahead)"; }; [ -n "$stash" ] && { r=LOOK; why="$why stash"; }; echo "$r  $d$why"; done; echo "checked $n repositories"; }; echo "left in .worktrees: $(( $(/bin/ls -1A "$HOME/.worktrees" 2>/dev/null | /usr/bin/wc -l) + 0 ))"'; }
   ```
   Good: first `searched in the home` and the names of the folders it covered, then one line per repository, each starting `OK` (a progress line `... N repositories checked` appears every 20; it stops by itself after 10 minutes with a `LOOK` line, and then you run the step again), then `checked` and a number above 0, then `left in .worktrees: 0`. Any line starting `LOOK`, or a number above 0 after `left in .worktrees:` (the agents' working copies are not inspected here: every one must have been landed or pushed and removed before card 9): STOP and reply on the card with those lines: that work exists only in the present account.
5. [new admin account] List the folders and files in `branchLeft` that are in no repository. Nothing in this card copies them: each one must be disposable, or it must be kept by another route that you reply on the card. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'cd "$HOME/branchLeft" || { echo "STOP: no branchLeft folder in the present account. Nothing was checked."; exit 1; }; for f in *; do [ -e "$f" ] || continue; [ -e "$f/.git" ] || echo "NO REPOSITORY  $f"; done' | /usr/bin/tr -cd '[:print:]\n'; }
   ```
   Good: one `NO REPOSITORY` line for each name, or nothing. One rule for each name listed: if you are sure nothing in it is needed, write its name on the card as disposable. If you want to keep any name, STOP: do not go on, and reply on the card with that name. This card has no copy route for the `branchLeft` folder's contents, so a name you want kept is kept by the agents or the lead before card 17 step 22 is run; then this step is run again.
6. [new admin account] List what is in its home, by name. Names are shown with odd characters replaced by `?`. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'cd "$HOME" || { echo "STOP: no home folder. Nothing was listed."; exit 1; }; /bin/ls -1Aq; echo "entries: $(/bin/ls -1A | /usr/bin/wc -l | /usr/bin/tr -d " ")"'; }
   ```
   Good: every entry in the home, one per line, then `entries: N` with the total. Read all of it, including the last line. Any `Operation not permitted` line: STOP and reply on the card; it means card 14 step 1 is missing.
7. [new admin account] See how big each of those is. It can take a few minutes. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'cd "$HOME" || { echo "STOP: no home folder. Nothing was measured."; exit 1; }; for d in ./*; do if [ "$d" = ./Library ]; then echo "not measured ./Library"; else /usr/bin/du -sh "$d" 2>/dev/null; fi; done | /usr/bin/tr -cd "[:print:]\t\n"'; }
   ```
   Good: one size and name per folder. `Library` is shown as `not measured`: macOS would ask permission for every app's data in it, and it is never copied. Decide which folders hold files you want to keep. `Library` and `branchLeft` are never copied, and nothing whose name starts with a dot.
8. [new admin account] List every loose file and every dot item in the home. The folder steps (12 to 14) copy only folders whose names do not start with a dot; the single-item steps (9 to 11) copy the rest, one at a time. Beside each name, write where its copy lives: a Proton Pass entry, a repository, or the card that rebuilds it. Any name with no copy: STOP and reply on the card. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'cd "$HOME" || { echo "STOP: no home folder. Nothing was listed."; exit 1; }; for f in .[!.]* ..?* *; do [ -e "$f" ] || [ -L "$f" ] || continue; [ "$f" = Library ] && continue; if [ -d "$f" ] && [ ! -L "$f" ] && [ "${f#.}" = "$f" ]; then continue; fi; echo "$f"; done' | /usr/bin/tr -cd '[:print:]\n'; }
   ```
   Good: one line per loose file, link or dot item, or nothing. Every name listed has a copy you have written down. A name with none: STOP. Any `Operation not permitted` line: STOP and reply on the card; it means card 14 step 1 is missing.
9. [new admin account] Type the name of one loose file or dot folder from step 8 to keep, for example `.ssh`, and press Return. A name with a slash, a dash first, `Library`, `branchLeft`, a link, or a folder whose name does not start with a dot is refused.
   ```
   item_ok() { local d="/Users/$OLD_USER/$ITEM"; case "$ITEM" in ""|*/*|-*|.|..|Library|branchLeft) echo "refused: $ITEM"; return 1;; esac; case "${ITEM:l}" in library|branchleft) echo "refused: $ITEM"; return 1;; esac; if ( cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/test -L "$d" ); then echo "refused (a link, not an item to copy): $ITEM"; return 1; fi; if ( cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/test -d "$d" ) && [ "${ITEM#.}" = "$ITEM" ]; then echo "refused (a folder without a dot: steps 12 to 14 copy it): $ITEM"; return 1; fi; if ( cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/test -e "$d" ); then return 0; fi; echo "refused (no such item): $ITEM"; return 1; }; read -r ITEM; export ITEM; item_ok
   ```
   Good: nothing printed. A `refused` line: choose another name.
10. [new admin account] Copy it out. It is read as the present account and written as you, in one pipe, into `Documents/from-present-account/loose-files`. A copy that reports an error is never accepted. Treat what arrives as data: never open a program, script or app in it. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && need ITEM && item_ok && { /bin/mkdir -p "$HOME/Documents/from-present-account/loose-files" && cd /Users/Shared && { /usr/bin/sudo -u "$OLD_USER" /usr/bin/tar -C "/Users/$OLD_USER" -cf - "$ITEM" | /usr/bin/tar -C "$HOME/Documents/from-present-account/loose-files" -xf -; P=("${pipestatus[@]}"); [ "${P[1]}" = 0 ] && [ "${P[2]}" = 0 ] && echo "copied: $ITEM" || { echo "STOP: the copy reported an error (statuses ${P[1]} and ${P[2]}). Delete nothing."; false; }; }; } || { echo "STOP: the copy did not start or did not finish (see the lines above). Delete nothing."; false; }
    ```
    Good: `copied:` and the name. Any `STOP` line, or `Operation not permitted` in the output: do not go on; delete nothing; reply on the card.
11. [new admin account] Compare the copy with the original by digest, not by count: the digest covers each file's path and contents, and any error line makes the two differ. Nothing here prints a file's contents. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && need ITEM && item_ok && { LA="$(cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/sh -c 'cd "/Users/$1" && /usr/bin/find "$2" -type f -exec /usr/bin/shasum -a 256 {} + 2>&1 | LC_ALL=C /usr/bin/sort' sh "$OLD_USER" "$ITEM")"; RA=$?; LB="$(cd "$HOME/Documents/from-present-account/loose-files" && /usr/bin/find "$ITEM" -type f -exec /usr/bin/shasum -a 256 {} + 2>&1 | LC_ALL=C /usr/bin/sort)"; RB=$?; NA="$(printf '%s\n' "$LA" | /usr/bin/grep -cE '^[0-9a-f]{64}  ')"; BAD="$(printf '%s\n' "$LA" "$LB" | /usr/bin/grep -vcE '^([0-9a-f]{64}  .+)?$')"; if [ "$RA" != 0 ] || [ "$RB" != 0 ] || [ "$NA" -eq 0 ] || [ "$BAD" -ne 0 ]; then echo "STOP: the original or the copy could not be read, or the original has nothing in it (statuses $RA and $RB, lines $NA, not a digest line $BAD). Nothing was compared. Delete nothing."; false; else A="$(printf '%s' "$LA" | /usr/bin/shasum -a 256)"; B="$(printf '%s' "$LB" | /usr/bin/shasum -a 256)"; echo "original: ${A%% *}"; echo "copy:     ${B%% *}"; [ "$A" = "$B" ] && echo "identical: $ITEM" || { echo "STOP: the copy of $ITEM does not match its original. Delete nothing."; false; }; fi; }
    ```
    Good: `identical:` and the name, with equal digests on the two lines above it. Anything else: STOP, and reply on the card. Repeat steps 8 to 11 for each loose item or dot folder you keep.
12. [new admin account] Type the name of one folder to keep, for example `Documents`, and press Return.
    ```
    folder_ok() { local k="branchLeft" d="/Users/$OLD_USER/$FOLDER"; case "${FOLDER:l}" in ""|.*|-*|*/*|library|"${k:l}") echo "refused: $FOLDER"; return 1;; esac; if ( cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/test -L "$d" ); then echo "refused (a link, not a folder): $FOLDER"; return 1; fi; if ! ( cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /bin/test -d "$d" ); then echo "refused (no such folder): $FOLDER"; return 1; fi; return 0; }; read -r FOLDER; export FOLDER
    ```
    Good: nothing printed.
13. [new admin account] Copy it out. It is read as the present account and written as you, in one pipe, into the folder `from-present-account` in your `Documents` folder. It refuses an empty name, a name that starts with a dot or a dash or holds a slash, `Library` and `branchLeft` in any capitals (the Mac treats `library` and `LIBRARY` as `Library`), a link, and a name that is not a folder. Treat what arrives as data: never open a program, script or app in it. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && need FOLDER && folder_ok && { /bin/mkdir -p "$HOME/Documents/from-present-account" && cd /Users/Shared && { /usr/bin/sudo -u "$OLD_USER" /usr/bin/tar -C "/Users/$OLD_USER" -cf - "$FOLDER" | /usr/bin/tar -C "$HOME/Documents/from-present-account" -xf -; P=("${pipestatus[@]}"); [ "${P[1]}" = 0 ] && [ "${P[2]}" = 0 ] && echo "copied: $FOLDER" || { echo "STOP: the copy reported an error (statuses ${P[1]} and ${P[2]}). Delete nothing."; false; }; }; } || { echo "STOP: the copy did not start or did not finish (see the lines above). Delete nothing."; false; }
    ```
    Good: `copied:` and the folder's name. A line starting `refused` means the name was not allowed (empty, a dot or dash first, a slash, `Library` or `branchLeft` in any capitals, a link, or not a folder): choose another in step 12. Any `Operation not permitted`, or a `STOP` line: STOP, delete nothing, reply on the card.
14. [new admin account] Check the copy has as many files as the original. Repeat steps 12 to 14 for each folder you keep. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && need FOLDER && folder_ok && { OLDN="$(cd /Users/Shared && /usr/bin/sudo -u "$OLD_USER" /usr/bin/find "/Users/$OLD_USER/$FOLDER" -type f | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; NEWN="$(/usr/bin/find "$HOME/Documents/from-present-account/$FOLDER" -type f | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "in the old account: $OLDN, copied: $NEWN"; }
    ```
    Good: the two numbers are equal and above 0. Different, or 0: STOP and paste the line.
15. [new admin account] One list of everything you copied out, to read before anything is deleted: each folder, its file count and its size.
    ```
    for d in "$HOME/Documents/from-present-account"/*(N/); do [ "${d:t}" = loose-files ] && continue; echo "$d  files: $(/usr/bin/find "$d" -type f | /usr/bin/wc -l | /usr/bin/tr -d ' ')  size: $(/usr/bin/du -sh "$d" | /usr/bin/awk '{print $1}')"; done; echo "folders copied: $(/bin/ls -1 "$HOME/Documents/from-present-account" 2>/dev/null | /usr/bin/grep -vx loose-files | /usr/bin/wc -l | /usr/bin/tr -d ' ')"
    ```
    Good: one line per folder you chose, then `folders copied:` and the same count. If you kept no folder at all, there are no lines and `folders copied: 0` is right. Anything you meant to keep that is not listed: STOP, do not delete.
16. [new admin account] Read this before you go on. This card does not copy the present account's Keychain (saved passwords and Wi-Fi), its Mail, Messages, Notes or Photos libraries, its browser profile or its settings. If any of those holds something only there, STOP now and reply on the card. If you use Time Machine, check that a backup of the present account finished today: open System Settings, General, Time Machine, and read the "Last backup" line. If it does not show today's date and time, STOP.
    Good: you have read it, nothing is lost, and the backup line shows today.
17. [new admin account] List the old SSH keys that go with the account. Hosts that trust only these keys can no longer be reached by key once the account is deleted. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$OLD_USER" /bin/sh -c 'for f in "$HOME"/.ssh/*.pub; do /usr/bin/ssh-keygen -lf "$f"; done 2>&1' | /usr/bin/tr -cd "[:print:]\n"; }
    ```
    Good: one line per old key (size, fingerprint, name, type). Go on only if you can still reach every host you need some other way: card 19's new key, or the provider's own console. If not, STOP and reply on the card.
18. [new admin account] Check nothing of the present account is running except Apple's own system helpers. A program is printed as `LOOK` with its full path unless it lives in an Apple system folder. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && { /usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }'; }
    ```
    Good: `nothing besides system helpers`. A `LOOK` line (a program's name and full path): STOP and reply on the card with the line; the present account is still running something. A system helper is a program that lives in an Apple system folder (`/System`, `/usr/libexec`, `/usr/sbin`, `/usr/bin`, `/sbin`, `/bin`, `/Library/Apple`); shells and scripting programs (`sh`, `bash`, `zsh`, `python`, `perl`, `ruby`, `osascript`, `node`) are always listed, wherever they live. The check sees where a program lives, not what it was told to do.
19. [new admin account] One last look for anything outside its home that its number owns (card 14 steps 5 and 7). If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    old_ok && { E="$(/usr/bin/mktemp)"; X="$(/usr/bin/mktemp)"; /usr/bin/sudo /usr/bin/find /System/Volumes/Data -xdev \( -path "/System/Volumes/Data/Users/$OLD_USER" -o -path /System/Volumes/Data/private/var/folders -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path "/System/Volumes/Data/Users/*/Library/Group Containers" \) -prune -o -user "$OLD_UID" -print 2>"$E" | /usr/bin/awk -F/ '{ k = "/" $5 "/" $6; n[k]++; t++ } END { for (k in n) printf "%10d %s\n", n[k], k; printf "%10d TOTAL\n", t }' | /usr/bin/sort -rn > "$X"; P=("${pipestatus[@]}"); RC=0; if sweep_errs "$E" "${P[1]}" && [ "${P[2]}" = 0 ] && [ "${P[3]}" = 0 ]; then /bin/cat "$X"; else echo "STOP: the search did not finish cleanly; any total means nothing."; RC=1; fi; /bin/rm -f "$E" "$X"; [ "$RC" = 0 ]; }
    ```
    It skips the `Library/Containers` and `Library/Group Containers` folders of every home: macOS asks permission for each app's data in them, and they hold only data that account's own programs made (the present account's whole home is skipped here anyway and card 17 deletes it). If a macOS window still asks whether Terminal may access data from other apps, click Don't Allow and reply on the card with the app it names: the search then stops with an error line instead of going on. It also skips the system's own temporary folders (`/private/var/folders`): the system makes a few for any account whose programs have run, steps 4 to 6 included, and they hold only caches.
    Good: `find errors: N expected (a file removed while it ran), 0 other`, then exactly one more line: `0 TOTAL`. Any folder line, `other` above 0 or a `STOP` line (ignore any total with it): STOP and paste it; do not go on.
20. [new admin account] In the same Terminal window as step 1, paste the block and press Return. Terminal then waits with no prompt: type the present account's short name again, to confirm that you mean it, and press Return.
    ```
    read -r CONFIRM; export CONFIRM
    ```
    Good: nothing printed.
21. [new admin account] Check the two names are the same before anything is deleted.
    ```
    old_ok && need CONFIRM && { [ "$CONFIRM" = "$OLD_USER" ] && echo "same name" || echo "names differ"; }
    ```
    Good: `same name`. `names differ`: go back to step 20.
22. [new admin account] Delete the present account and its home. Irreversible. It runs only if the name you typed in step 20 matches, and only if the new admin account is in the disk-unlock list and holds the secure token. Before the delete it writes the account's number into a file only an administrator can read (steps 27 to 29 need it, because the name no longer resolves). Run step 0 again first, directly before this step: the block stops by itself, with nothing deleted, if the administrator password is not settled. With that done `sudo` does not ask during the block, so the only password left is the delete tool's own. Paste the block and press Return; only when that prompt is showing, copy the password, paste it and press Return (nothing shows; type it by hand if the paste is refused). It takes the same entry, `macos / owner-admin-account / login-password`, field `Password` (not `agent-account`). The wording of that prompt is not established: if it names another account, or asks for anything else: STOP and reply on the card, with what it showed. A window from macOS asking you to allow something: STOP and reply on the card. If the tool refuses or prints an error instead, do not run it again: use the fallback below.
    ```
    old_ok && need CONFIRM && { NA="$(/usr/bin/id -un)"; if ! /usr/bin/sudo -n /usr/bin/true 2>/dev/null; then echo "STOP: the administrator password is not settled: do step 0 again, then this step. Nothing was deleted."; false; elif [ "$CONFIRM" = "$OLD_USER" ] && [ "$(/usr/sbin/sysadminctl -secureTokenStatus "$NA" 2>&1 | /usr/bin/grep -c 'ENABLED')" = 1 ] && [ "$(/usr/bin/sudo /usr/bin/fdesetup list | /usr/bin/grep -c "^$NA,")" = 1 ]; then /usr/bin/sudo /bin/sh -c 'umask 077; /bin/mkdir -p /var/db/branchleft-cards && echo "$1" > /var/db/branchleft-cards/old-account-number' sh "$OLD_UID" && /usr/bin/sudo /usr/sbin/sysadminctl -deleteUser "$OLD_USER" -adminUser "$NA" -adminPassword - && echo "account deleted"; else echo "STOP: the names differ, or $NA is missing the secure token or the disk-unlock entry. Nothing was deleted."; false; fi; }
    ```
    Good: some lines from `sysadminctl`, then `account deleted`. The line starting `STOP` means nothing was deleted. **Not established:** Apple's documentation says deleting an account that holds a secure token needs another secure-token administrator's credentials, and the tool's help gives `-adminUser` with `-adminPassword -` (ask for it at a prompt) for that; this card's test machine had no real secure-token deletion to show what the prompt looks like. **Fallback if the tool refuses:** in System Settings open Users & Groups, click the `i` next to the present account, click "Delete User...", choose "Delete the home folder", confirm with the new admin account's password. Good: the account disappears from the list and step 23 shows it gone. Apple's tools also refuse to delete the last administrator or the last secure-token user, which is why step 3 comes first.
23. [new admin account] Check it is gone, who can still unlock the disk, and which Volume Owners the disk has. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    need OLD_USER && { /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk '$2>=500'; /bin/ls -d "/Users/$OLD_USER" 2>&1; /usr/bin/sudo /usr/bin/fdesetup list; /usr/sbin/diskutil apfs listUsers /; }
    ```
    Good: two lines, the new admin account and the agent account, with their numbers; then `No such file or directory`; then the new admin account's line from `fdesetup`; then the `diskutil` list, in which the present account's name no longer appears and the new admin account is still a Volume Owner.
24. [new admin account] Restart the Mac from the Apple menu once more, and unlock it with the new admin account (the same password, `macos / owner-admin-account / login-password`, field `Password`).
    Good: the new admin account's desktop. If the Mac does not reach the start-up screen within ten minutes, or the screen refuses the new admin account's password, reply on the card and do not log in to any other account.
25. [new admin account] The test runner's virtual machine runs only while the agent account is logged in, and the restart logged it out. Click the person icon in the menu bar, choose the agent account, wait a minute, then choose the new admin account again. Then, in a new Terminal window, type the agent account's short name and press Return.
    ```
    need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; sweep_errs() { local f="$1" s="$2" x y; x="$(/usr/bin/grep -c 'No such file or directory$' "$f" 2>/dev/null)"; y="$(/usr/bin/grep -vc 'No such file or directory$' "$f" 2>/dev/null)"; echo "find errors: $x expected (a file removed while it ran), $y other"; if [ "$y" -gt 0 ] || [ "$s" -gt 1 ] || { [ "$s" -eq 1 ] && [ "$x" -eq 0 ]; }; then /usr/bin/grep -v 'No such file or directory$' "$f" | /usr/bin/head -5; echo "STOP: the search did not run cleanly (exit status $s)."; return 1; fi; return 0; }; read -r AGENT_USER; norm AGENT_USER; export AGENT_USER
    ```
    Good: nothing printed.
26. [new admin account] Check the agent account is logged in and its virtual machine runs. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo /bin/launchctl print "user/$(/usr/bin/id -u "$AGENT_USER")" >/dev/null 2>&1 && echo "agent account is logged in" || echo "STOP: the agent account is not logged in"; /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner'; }
    ```
    Good: `agent account is logged in`, then a heading line and one line for `ghrunner` with the status `Running`. Anything else: log in to the agent account again, wait a minute, and repeat.

27. [new admin account] The system keeps a private temporary and cache folder for each account under `/private/var/folders`. The searches in card 14 and in step 19 skip them, because the system makes them again while an account has programs running. Now that the account is deleted and the Mac has restarted, nothing makes them, but they still carry the old number, and the next account the Mac makes would get that number and own them. List them. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    { N="$(/usr/bin/sudo /bin/cat /var/db/branchleft-cards/old-account-number 2>/dev/null)"; if [ -n "$N" ] && [ -z "${N//[0-9]/}" ] && [ "$N" -ge 500 ] && [ "$N" != "$(/usr/bin/id -u)" ] && ! /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk -v n="$N" '$2 == n { f = 1 } END { exit !f }'; then /usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" \( -type d \( -perm -020 -o -perm -002 \) -prune -exec /bin/echo LOOK {} \; -o -prune -print \) | /usr/bin/awk '{ print; c++; if ($1 == "LOOK") l++ } END { print c + 0 " entries owned by the old number"; print l + 0 " of them are LOOK (another account can write into that folder; step 28 leaves it alone)" }'; else echo "STOP: the saved account number is missing, or an account has that number again. Nothing was run."; false; fi; }
    ```
    Good: some folder or file lines (each is the top of something the old account owned; it can sit inside another account's temporary folder; they hold only caches), then `N entries owned by the old number`, where N is the count of lines above it (it may be `0`), then `0 of them are LOOK`. One rule for `LOOK` lines: a `LOOK` line is a folder that another account can write into. If step 27 printed any, STOP: reply on the card with the line, and do not run step 28. A line starting `STOP`: nothing was run; reply on the card with it.
28. [new admin account] Remove exactly those entries. Irreversible, but they hold only temporary files and caches. The count is printed first. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    { N="$(/usr/bin/sudo /bin/cat /var/db/branchleft-cards/old-account-number 2>/dev/null)"; if [ -n "$N" ] && [ -z "${N//[0-9]/}" ] && [ "$N" -ge 500 ] && [ "$N" != "$(/usr/bin/id -u)" ] && ! /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk -v n="$N" '$2 == n { f = 1 } END { exit !f }'; then K="$(/usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" \( -type d \( -perm -020 -o -perm -002 \) -prune -o -prune -print \) | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "removing $K entries"; /usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" \( -type d \( -perm -020 -o -perm -002 \) -prune -o -prune -exec /bin/rm -rf {} + \); echo "removed"; else echo "STOP: the saved account number is missing, or an account has that number again. Nothing was run."; false; fi; }
    ```
    Good: `removing N entries`, where N is the number of entries step 27 listed that were not `LOOK` lines (with no `LOOK` line, the whole count), then `removed`. A line starting `STOP`: nothing was removed; reply on the card with it.
29. [new admin account] Check nothing under `/private/var/folders` carries the old number any more, at any depth. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    { N="$(/usr/bin/sudo /bin/cat /var/db/branchleft-cards/old-account-number 2>/dev/null)"; if [ -n "$N" ] && [ -z "${N//[0-9]/}" ] && [ "$N" -ge 500 ] && [ "$N" != "$(/usr/bin/id -u)" ] && ! /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk -v n="$N" '$2 == n { f = 1 } END { exit !f }'; then E="$(/usr/bin/mktemp)"; X="$(/usr/bin/mktemp)"; /usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" -print 2>"$E" | /usr/bin/awk '{ print; c++ } END { print c + 0 " TOTAL" }' > "$X"; P=("${pipestatus[@]}"); RC=0; if sweep_errs "$E" "${P[1]}" && [ "${P[2]}" = 0 ]; then /bin/cat "$X"; else echo "STOP: the search did not finish cleanly; any total means nothing."; RC=1; fi; /bin/rm -f "$E" "$X"; [ "$RC" = 0 ]; else echo "STOP: the saved account number is missing, or an account has that number again. Nothing was run."; false; fi; }
    ```
    Good: `find errors: N expected (a file removed while it ran), 0 other`, then exactly one more line: `0 TOTAL`. Any other line, including `STOP` (ignore any total with it): STOP and paste it; do not make another account until it is zero.

30. [new admin account] Switch off what card 14 step 1 switched on. In System Settings, open Privacy & Security, then Full Disk Access and, after it, App Management: turn Terminal off in each list. Quit Terminal and open it again. Nothing from here on needs them; a later card that does will say so.
   Good: Terminal is listed and off in both lists.
31. [new admin account] Remove the old sudo rule file for the present account. Card 8 did not move it, and with the account gone it only sets a timeout for an account that no longer exists. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    /usr/bin/sudo /bin/rm -f /etc/sudoers.d/branchleft-owner-always-ask && echo "old sudo rule file removed"
    ```
    Good: `old sudo rule file removed`. If `sudo` reports an error, reply on the card; the rest of this card is done.

**Verify:** step 23 printed what it should, step 24 restarted cleanly, step 26 shows the agent account logged in and the machine `Running`, step 29 printed `0 TOTAL` and step 30 turned Terminal's two permissions off.
**Go back:** none. This is why it comes after the proof, the hand-over and the new runner.
**Afterwards:** macOS will give the deleted account's number to the next account made. Card 14 and steps 27 to 29 made sure nothing outside the home carries that number. If you ever make another account, make it from the new admin account and say so on the Desk first.

---

## Card 18: revoke the old logins at their providers

**Do not start this card before card 17 is finished.** Step 1 checks it and stops you if card 17 is not done; the steps after it work in a web browser, which cannot check anything, so each of them says the same in words.

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** At each provider, delete the logins the present account's tools held, so a copy found anywhere is worthless.
**Why yours:** They are your provider accounts, and deleting is irreversible and can cost money if wrong.
**Irreversible:** deleting a token at a provider cannot be undone; you make a new one if you ever need it. Before each, check the secrets register: if CI, a host, or an entry on the wrapper's allowlist uses the **same** token, STOP for that token and reply on the card, because deleting it breaks them and rotating it is a separate card.
**Why after the proof:** every new login and key you make from here is made behind a barrier already shown to hold (card 12).
**Where:** the new admin account: a Terminal for step 1, then Chrome. Step 1 only reads two facts; nothing is run against any account's tools.
**Passwords on this card:** step 1's `sudo` asks for `macos / owner-admin-account / login-password`, field `Password` (unless you typed it in this window in the last few minutes); the provider steps use your provider and Proton sign-ins.

0. [new admin account] Settle the administrator password first, on its own, so that no later step has to ask for it unseen. Paste the command and press Return. Only when the line `Password:` is showing, copy the password from `macos / owner-admin-account / login-password`, field `Password`, paste it and press Return (copying the password replaces the command in the clipboard, so do not copy it ahead): the new admin account's, the one you log in with here. `owner-admin-account` is the entry for this account; the entry that has `agent-account` in its name belongs to the agent account and is not asked for here. Nothing shows while you paste or type.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back: the password was accepted, and the steps below will not ask for it again for a few minutes. `Sorry, try again.` means it was refused: type the password by hand from the Proton Pass entry and try once more. If that is refused too, STOP: nothing was changed; check you are in the new admin account and using the `owner-admin-account` entry, then reply on the card. If a later step shows `Password:` again, paste or type the same entry and carry on. `sudo` forgets the password when its window is closed and when the Mac restarts: after either, run this step again.
1. [new admin account] Check that card 17 is finished: card 16 is recorded and the present account is gone (its number was saved by card 17 step 22 and no account holds it any more). If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   M=/var/db/branchleft-cards; N="$(/usr/bin/sudo /bin/cat "$M/old-account-number" 2>/dev/null)"; if [ -f "$M/card-16-done" ] && [ -n "$N" ] && [ -z "${N//[0-9]/}" ] && [ "$N" -ge 500 ] && ! /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk -v n="$N" '$2 == n { f = 1 } END { exit !f }'; then echo "card 17 is done: the present account is gone"; else echo "STOP: card 16 is not recorded, or the present account still exists. Do not start this card; finish card 17 first."; false; fi
   ```
   Good: `card 17 is done: the present account is gone`. A `STOP` line: do not go on; do card 17 first.
2. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** GitHub, in each of your accounts: Settings, then Applications, then Authorized OAuth Apps: revoke the GitHub CLI entry, any Git credential entry, and any entry you do not recognise. If the register names an entry as CI's or a host's, leave that one and reply on the card.
   Good: the list holds nothing you revoked; any entry left is one the register names. If the GitHub CLI entry is not there: nothing to do.
3. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** GitHub: Settings, then Developer settings, then Personal access tokens (classic and fine-grained): delete every token the secrets register does not name as in use elsewhere, including the one Docker used for the container registry (ghcr). The register row for each token names its Proton Pass entry. A token you cannot match to a register row: STOP for that token and reply on the card.
   Good: the lists hold only tokens the register names. If a token the register names is not in the list, write its entry name on the card; do not create a new one.
4. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** GitHub: Settings, then SSH and GPG keys: delete the signing keys and login keys named for the present account's Mac. Agent commits no longer verify as you after this; that is wanted.
   Good: no key named for the old Mac remains.
5. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** Hetzner Cloud Console: open the project, then Security, then API tokens: delete the token(s) the workstation used.
   Good: the tokens are gone from the list.
6. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** Object storage: in the Hetzner Console (Object Storage credentials) or the OVHcloud Control Panel (Object Storage users), delete each key the workstation used, unless the register says it is also used elsewhere.
   Good: gone from the list.
7. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** npmjs.com: Access Tokens: delete the publish token.
   Good: gone from the list.
8. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** Claude Console: you dropped overflow sessions, so the key they used must stop working, and no new key is made. Open `https://platform.claude.com/settings/keys` (the API keys page). Find the key that overflow sessions used (the one named in the Proton Pass entry the secrets register names for it; if you do not know which, STOP and reply on the card). Click the menu (three dots) at the end of its row. If the menu offers to disable or deactivate it, choose that; if it offers only "Delete API key", choose that. Leave the budget and the other keys as they are: the budget is for operational business work.
   Good: the key is shown as disabled or is gone from the list, and no other key changed.
9. [new admin account, Chrome] **Only if step 1 printed `card 17 is done: the present account is gone`; if it did not, stop here.** Google: open your Google Account's third-party access page and remove "Google Cloud SDK". Pulumi: if you have a Pulumi Cloud login, delete its access tokens (Settings, then Access Tokens).
   Good: neither is listed.

**Verify:** each step's Good.
**Go back:** none needed. Make a new token in the provider's console when a hand step needs one, and save it to the Proton Pass entry its register row names.

---

## Card 19: a new SSH key with a passphrase

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Copy each command block and paste it into Terminal. The clipboard holds one thing at a time, so at every password prompt go in this order: paste the command and press Return; only when the prompt is showing, copy the password from its Proton Pass entry, paste it and press Return (type it by hand if the paste is refused). A value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Make a new SSH key with a passphrase in the new admin account and give its public half to the agents. The old keys go with the present account (card 17); until the new key is on the hosts, reach them through the provider's console.
**Why yours:** Keys the hosts trust are on your owner list.
**Changes:** A new private key in this account only. Nothing on any host changes in this sitting.
**Before you start:** card 12 printed every probe `REFUSED`, so the new key is made behind a proven barrier. This card must be done before card 17: card 17 step 17 relies on this new key to reach the hosts. Its commands only use the new admin account and touch nothing of the present account.
**Where:** the new admin account, a Terminal, then Chrome.
**Passwords on this card:** the passphrase prompts in step 4 take `ssh / owner-workstation / new-key-passphrase`, field `Password`.

1. [new admin account, browser] In Proton Pass, make a new entry named exactly `ssh / owner-workstation / new-key-passphrase`. Use Proton Pass's own password generator (the generator button beside the `Password` field while you create the entry) to make 32 letters and digits. Save it.
   Good: the entry is saved under exactly that name.
2. [new admin account, browser] Check the entry is safe before you use it. Lock Proton Pass and unlock it again. Open the entry and reveal its `Password` field. Then open `https://pass.proton.me` in a new browser tab and find the same entry there.
   Good: the entry shows 32 characters in both places, and the two values are the same. If the web version does not show it, or the values differ: STOP; do not make the key.
3. [new admin account] Type a file name for the key, for example one with today's date.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r KEYNAME; case "$KEYNAME" in */*|""|.*) echo "STOP: a file name with a slash, an empty name, or one starting with a dot is refused. Nothing was made."; KEYNAME="";; esac; export KEYNAME
   ```
   Good: nothing printed. A `STOP` line: type another name, starting with a letter and with no slash, and run this step again.
4. [new admin account] Make the key. Paste the command and press Return. When `Enter passphrase (empty for no passphrase):` is showing, copy the passphrase from `ssh / owner-workstation / new-key-passphrase`, field `Password`, paste it and press Return; when `Enter same passphrase again:` is showing, paste the same passphrase again (copy it again if the clipboard no longer holds it). If a paste is refused, type it by hand.
   ```
   need KEYNAME && { /usr/bin/ssh-keygen -t ed25519 -a 100 -f "$HOME/.ssh/$KEYNAME" -C "$KEYNAME"; }
   ```
   Good: a fingerprint and a randomart picture.
5. [new admin account] Print the public half. A public key is not secret.
   ```
   need KEYNAME && { /bin/cat "$HOME/.ssh/$KEYNAME.pub"; }
   ```
   Good: one line beginning `ssh-ed25519`. Select it with the mouse and paste it into the Desk answer box. The Desk tells the agents the file name. The agents open one pull request that adds this key wherever the hosts' root keys are delivered. It is your merge on GitHub.
6. [new admin account] **Check the key in the pull request, not only the pull request.** The added key line decides who gets root on the hosts, and agents write it: a key of their own in place of yours would give them root. Print the end of your key now and write its last 12 characters on paper.
   ```
   need KEYNAME && { /usr/bin/awk '{print substr($2, length($2)-11), $3}' "$HOME/.ssh/$KEYNAME.pub"; }
   ```
   Good: 12 characters, then your key's name. When the merge card for the pull request comes, open its Files tab in Chrome and search the page (Command-F) for those 12 characters, not by eye. Every added or changed line must be unrelated to keys, or an `ssh-ed25519` line ending in those 12 characters then your key's name. Any other added line that holds a key (starting `ssh-`, `ecdsa-` or `sk-`, or with options such as `command=` or `cert-authority` before it), and any change to `TrustedUserCAKeys` or `AuthorizedKeysFile`: choose "Give it back" and do not merge.
7. **Later sitting, after the pull request is applied** (the host list and each host's key fingerprint are needed to write it): the card gives the host login to type and a control that the new key works. The old keys go with the present account at card 17; a second pull request then removes their lines from the hosts.
   Good: nothing to do here until the merge card for that second pull request is on the Desk.

**Verify:** step 4 printed a fingerprint, step 6 printed 12 characters and the name.
**Go back:** until the key is on the hosts, nothing is lost. Delete the new key with `need KEYNAME && { /bin/rm "$HOME/.ssh/$KEYNAME" "$HOME/.ssh/$KEYNAME.pub"; }` and revert the pull request.

---
