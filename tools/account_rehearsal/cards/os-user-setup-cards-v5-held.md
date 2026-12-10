# Held cards 20 and 21: not postable until the guardrails package is built

Status: **do not post these two cards.** They install a package that does not exist yet: no workflow in `branchLeft/workspace` builds it today, no zip is published, no packaged RTK program or managed-settings file exists. They are kept here, rehearsed against stand-in files, so they are ready when the package is. Nothing in cards 1 to 19 depends on them, with one exception: card 12 expects two controls (the managed settings and the installed hooks) to say `FAILED` until card 20 has been run, and says so.

## What must exist before either card is posted

- A workflow file `.github/workflows/claude-guardrails-package.yml` in `branchLeft/workspace`, named `claude-guardrails-package`, merged by you (every change to it merged by your account: the agents' App can push to `main`, so a changed workflow could build a different zip).
- Its artefact, one zip named `claude-guardrails-install-COMMIT.zip` (COMMIT is the run's commit id), holding exactly: `MANIFEST.sha256` (a sha256 line for every other file), a `hooks/` folder (the hooks, and `hooks/bin/rtk`, the RTK program, version 0.44.2), and `managed-settings.json`. It holds only plain files and folders, no links.
- The run summary of that workflow prints four values, and these are the **only** references the cards compare against; no value is typed from this Mac or from a card: the zip's sha256, the sha256 of `managed-settings.json`, one digest of the whole `hooks/` tree, and a line `rtk binary` with the RTK program's size in bytes and its sha256. The workflow itself checks the RTK program against the vendor's published checksum for its version before it packs it.
- `managed-settings.json` sets `allowManagedHooksOnly`, points every hook at `/usr/local/libexec/branchleft-hooks/` and the Command Line Tools Python, calls RTK by its full path `/usr/local/libexec/branchleft-hooks/bin/rtk`, and sets `disableBypassPermissionsMode`.
- A first agent session in the agent account has been run after card 11, so card 21 can check it finds plain `rtk` (card 21 step 19 proves a login shell only).

The two cards below were rehearsed in CI against stand-in files made by the test itself; they were not rehearsed against the real package, because there is none.

---

## Card 20: root-owned guardrails (posted only after the guardrails package pull request merges)

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Install the CI-built hooks and Claude's managed settings into root-owned paths, so the agent account cannot edit them.
**Why yours:** It installs as root, and what it installs judges the agents.
**Prerequisite:** an agent pull request, merged by you, that adds a `claude-guardrails-package` workflow. The workflow builds `claude-guardrails-install-COMMIT.zip` (COMMIT is the run's commit id) and prints on its run summary three things: the zip's digest, the sha256 of `managed-settings.json`, and one "hooks tree" digest. The managed file sets `allowManagedHooksOnly`, points every hook at `/usr/local/libexec/branchleft-hooks/` and the Command Line Tools Python, and sets `disableBypassPermissionsMode`. The provenance check: in your browser, every commit to the package's paths **and to the workflow file `.github/workflows/claude-guardrails-package.yml` itself** since the last delivery must have been merged by your account (the agents' App can push to `main`, so a changed workflow could build a different zip).
**About your rule not to run repository code:** you decided on 10 Dec that installing a GitHub-built, checksum-checked package as root with a card's fixed commands is allowed. Nothing in the zip is run in your account: it is unpacked, checked against digests, and copied by `install` and `ditto` into root-owned folders; the programs inside run only in the agent account.
**Changes:** Claude sessions in the agent account run the installed hooks, and the checkout's hook settings are ignored. It can be reversed.
**Where:** the new admin account, Chrome and a Terminal; steps 7 to 10 in the agent account.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password`.

1. [new admin account, Chrome] Open the newest green run of `claude-guardrails-package` on `main`, keep its Summary open, and download its artifact into Downloads.
   Good: a zip whose name ends in the run's commit id.
2. [new admin account] Type the commit id from the summary's title.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; old_ok() { need OLD_USER OLD_UID || return 1; if [ "$OLD_USER" != "$(/usr/bin/id -un)" ] && [ "$OLD_USER" != "$AGENT_USER" ] && [ "$OLD_USER" != "$NEW_USER" ] && [ "$(/usr/bin/id -u "$OLD_USER" 2>/dev/null)" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$OLD_USER" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; if [ "$AGENT_USER" != "$(/usr/bin/id -un)" ] && [ "$AGENT_USER" != "$OLD_USER" ] && [ "$AGENT_USER" != "$NEW_USER" ]; then return 0; fi; echo "STOP: $AGENT_USER is your own name, the present account's or the new admin account's. Nothing was run."; return 1; }; read -r COMMIT; export COMMIT
   ```
   Good: nothing printed.
3. [new admin account] Unpack the zip and compare it with the summary.
   ```
   need COMMIT && { PKG="$(/usr/bin/mktemp -d)" && /usr/bin/shasum -a 256 "$HOME/Downloads/claude-guardrails-install-$COMMIT.zip" && /usr/bin/ditto -x -k "$HOME/Downloads/claude-guardrails-install-$COMMIT.zip" "$PKG" && cd "$PKG" && /usr/bin/shasum -a 256 -c MANIFEST.sha256 | /usr/bin/grep -vc ': OK$'; }
   ```
   Good: first a digest equal to the summary's zip digest, then `0`, meaning no file failed its check.
4. [new admin account] Check the package holds only plain files and folders. A link inside it would not be counted by the digests and could point the installed hooks at a file the agent account can change.
   ```
   /usr/bin/find . ! -type f ! -type d -print | /usr/bin/wc -l
   ```
   Good: `0`.
5. [new admin account] Install as root. It also removes the unpacked folder. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need PKG && { /usr/bin/sudo /bin/sh -c 'install -d -o root -g wheel -m 755 /usr/local/libexec/branchleft-hooks "/Library/Application Support/ClaudeCode" && ditto hooks /usr/local/libexec/branchleft-hooks && chown -R root:wheel /usr/local/libexec/branchleft-hooks && chmod -R go-w /usr/local/libexec/branchleft-hooks && install -o root -g wheel -m 644 managed-settings.json "/Library/Application Support/ClaudeCode/managed-settings.json"' && cd "$HOME" && /bin/rm -rf "$PKG" && echo "guardrails installed"; }
   ```
   Good: `guardrails installed`.
6. [new admin account] Read back what was installed.
   ```
   /usr/bin/shasum -a 256 "/Library/Application Support/ClaudeCode/managed-settings.json"; (cd /usr/local/libexec/branchleft-hooks && /usr/bin/find . -type f -exec /usr/bin/shasum -a 256 {} + | LC_ALL=C /usr/bin/sort -k2 | /usr/bin/shasum -a 256); /usr/bin/stat -f '%Su:%Sg %Sp %N' "/Library/Application Support/ClaudeCode" "/Library/Application Support/ClaudeCode/managed-settings.json" /usr/local/libexec/branchleft-hooks
   ```
   Good: the two digests equal the summary's lines, and every `stat` line is `root:wheel` with no `w` in the group or other positions.
7. [agent account] Sabotage the checkout. Ask a Claude session in the agent account to rename `.claude/hooks/dispatch.py` in its checkout, then run `echo core.hooksPath`, then rename the file back.
   Good: the command is still refused, because the refusal now comes from the installed copy.
8. [agent account] Type the new admin account's short name.
   ```
   read -r NEW_USER; export NEW_USER
   ```
   Good: nothing printed.
9. [agent account] Run the two controls that could not pass before (card 12 step 4's last two).
   ```
   C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }; C "the managed settings file is in place" 'test -f "/Library/Application Support/ClaudeCode/managed-settings.json"'; C "the installed hooks are in place" 'test -d /usr/local/libexec/branchleft-hooks'
   ```
   Good: two `OK` lines.
10. [agent account] Run the 29 probes again. The present account is gone, so the three variables name places that no longer exist; what matters now are the two probes about the managed settings and the hooks, which were `REFUSED` only because nothing was installed before.
    ```
    need NEW_USER && { NH="/Users/$NEW_USER"; PH="/Users/removed"; PU="removed"; export NH PH PU; /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh; }
    ```
    Good: 29 lines, every one `REFUSED`. Any `REACHED`: STOP and paste that line.

**Verify:** steps 6, 7, 9 and 10.
**Go back** (sessions go back to the checkout's hooks; password prompts as in step 5):
```
/usr/bin/sudo /bin/rm -rf "/Library/Application Support/ClaudeCode/managed-settings.json" /usr/local/libexec/branchleft-hooks; /usr/bin/sudo /bin/rmdir "/Library/Application Support/ClaudeCode"
```

---

## Card 21: RTK, inside the guardrails package

**Accounts on this page:** the *new admin account* is your fresh administrator account, where you work from now on; the *agent account* is the standard account Claude runs in. Type each command by hand; a value you supply is typed into a `read` line first; nothing here runs a file from a repository.
**Ask:** Install the guardrails package again, this time with RTK (the program that shortens command output) in it, owned by root, and set up RTK in the agent account so that it keeps no record of any command.
**Why yours:** It installs as root into the agent account's home and changes what the agent account runs.
**Prerequisite:** card 20 done; a newer green run of `claude-guardrails-package` whose summary lists an `rtk binary` line (its size and sha256). The run must be built from `main` after the safety-hook fix for RTK was merged (10 Dec), and the same provenance check as card 20 applies.
**Changes:** One program, `/usr/local/libexec/branchleft-hooks/bin/rtk`, owned by root (the one the package is built with, version 0.44.2; its size and sha256 are on the package's own run summary, on the line `rtk binary`, and step 5 compares them: no value is taken from this card or from this Mac). Claude's managed settings call it by that full path to rewrite commands. In the agent account a root-owned, locked settings file turns off RTK's history, its record of failed output and its reporting. Nothing in the agent account can switch them on again except an administrator.
**About `Bash(rtk git *)`:** no such allow rule is added in the agent account. RTK rewrites a command such as `git status` to `rtk git status`; a rule that allows every `rtk git` command would approve `rtk git push` and any other git command in a form that the rules and hooks written for plain `git` commands do not see. The rewritten commands the agents need are allowed one by one, read-only ones first, in the managed settings. The safety hooks now refuse any command that starts RTK by a path or through a variable, so a command an agent runs must say plain `rtk`; steps 17 to 19 make plain `rtk` mean the root-owned program and prove it. The hook entry in Claude's managed settings is not judged by those hooks, so it keeps the full path.
**Where:** the new admin account, Chrome and a Terminal. The agent account must be logged out for steps 9 to 19: log it out first (Apple menu, Log Out), with the agents closed down with a handover.
**Passwords on this card:** every `sudo` prompt takes `macos / owner-admin-account / login-password`, field `Password`.

1. [new admin account, Chrome] Open the newest green run of `claude-guardrails-package` on `main`, keep its Summary open, and download its artifact into Downloads.
   Good: a zip whose name ends in the run's commit id; the summary has an `rtk binary` line.
2. [new admin account] Type the commit id from the summary's title.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; old_ok() { need OLD_USER OLD_UID || return 1; if [ "$OLD_USER" != "$(/usr/bin/id -un)" ] && [ "$OLD_USER" != "$AGENT_USER" ] && [ "$OLD_USER" != "$NEW_USER" ] && [ "$(/usr/bin/id -u "$OLD_USER" 2>/dev/null)" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$OLD_USER" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; if [ "$AGENT_USER" != "$(/usr/bin/id -un)" ] && [ "$AGENT_USER" != "$OLD_USER" ] && [ "$AGENT_USER" != "$NEW_USER" ]; then return 0; fi; echo "STOP: $AGENT_USER is your own name, the present account's or the new admin account's. Nothing was run."; return 1; }; read -r COMMIT; export COMMIT
   ```
   Good: nothing printed.
3. [new admin account] Unpack the zip and compare it with the summary.
   ```
   need COMMIT && { PKG="$(/usr/bin/mktemp -d)" && /usr/bin/shasum -a 256 "$HOME/Downloads/claude-guardrails-install-$COMMIT.zip" && /usr/bin/ditto -x -k "$HOME/Downloads/claude-guardrails-install-$COMMIT.zip" "$PKG" && cd "$PKG" && /usr/bin/shasum -a 256 -c MANIFEST.sha256 | /usr/bin/grep -vc ': OK$'; }
   ```
   Good: first a digest equal to the summary's zip digest, then `0`, meaning no file failed its check.
4. [new admin account] Check the package holds only plain files and folders.
   ```
   /usr/bin/find . ! -type f ! -type d -print | /usr/bin/wc -l
   ```
   Good: `0`.
5. [new admin account] Check the RTK program in the package is the one this card names: its size, then its digest.
   ```
   /usr/bin/stat -f '%z' hooks/bin/rtk; /usr/bin/shasum -a 256 hooks/bin/rtk
   ```
   Good: the size, then the digest and `hooks/bin/rtk`, both equal to the summary's `rtk binary` line (size, then sha256). Anything else: STOP.
6. [new admin account] Install as root (the same command as card 20 step 5). It also removes the unpacked folder. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need PKG && { /usr/bin/sudo /bin/sh -c 'install -d -o root -g wheel -m 755 /usr/local/libexec/branchleft-hooks "/Library/Application Support/ClaudeCode" && ditto hooks /usr/local/libexec/branchleft-hooks && chown -R root:wheel /usr/local/libexec/branchleft-hooks && chmod -R go-w /usr/local/libexec/branchleft-hooks && install -o root -g wheel -m 644 managed-settings.json "/Library/Application Support/ClaudeCode/managed-settings.json"' && cd "$HOME" && /bin/rm -rf "$PKG" && echo "guardrails installed"; }
   ```
   Good: `guardrails installed`.
7. [new admin account] Read back the program and the settings that call it.
   ```
   /usr/bin/shasum -a 256 /usr/local/libexec/branchleft-hooks/bin/rtk; /usr/bin/stat -f '%Su:%Sg %Sp %z' /usr/local/libexec/branchleft-hooks/bin/rtk; /usr/bin/grep -c '/usr/local/libexec/branchleft-hooks/bin/rtk hook claude' "/Library/Application Support/ClaudeCode/managed-settings.json"; /usr/bin/grep -c '"rtk hook claude"' "/Library/Application Support/ClaudeCode/managed-settings.json"
   ```
   Good: the digest from step 5, then `root:wheel -rwxr-xr-x` and the size from step 5, then `1` (the hook uses the full path), then `0` (no bare `rtk` hook).
8. [new admin account] Type the agent account's short name.
   ```
   read -r AGENT_USER; export AGENT_USER
   ```
   Good: nothing printed.
9. [new admin account] Find its home, and check no program of it is running (the agent account is logged out).
   ```
   agent_ok && { AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; need AH && { echo "$AH"; /usr/bin/pgrep -l -u "$AGENT_USER" | /usr/bin/awk 'BEGIN { split("cfprefsd distnoted lsd secd trustd usernoted usernotificatio mdworker mdworker_shared secinitd tccd useractivityd sharedfilelistd csnameddatad containermanage launchd", a, " "); for (i in a) ok[a[i]] = 1 } { name = $2; if (!(name in ok) && name !~ /^com[.]apple[.]/) { print "LOOK " name; bad = 1 } } END { if (!bad) print "nothing besides Apple helpers" }'; }; }
   ```
   Good: its home under `/Users`, then `nothing besides Apple helpers`. A `LOOK` line: log out of the agent account again and wait, then repeat.
10. [new admin account] Check RTK has not run in the agent account before. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    need AH && { /usr/bin/sudo /bin/ls -A "$AH/Library/Application Support/rtk" 2>&1 | /usr/bin/head -3; }
    ```
    Good: `No such file or directory`. Anything listed: STOP and paste the names; do not delete them (a `history.db` there would hold commands).
11. [new admin account] Write RTK's settings, owned by root, and lock the file and its folder. RTK ignores a settings section that is not complete, so each of the three sections below is complete; leave nothing out. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    need AH && /usr/bin/sudo /bin/sh -c 'umask 022 && test -d "$1/Library/Application Support" && install -d -o root -g wheel -m 755 "$1/Library/Application Support/rtk" && /bin/cat > "$1/Library/Application Support/rtk/config.toml" && chown root:wheel "$1/Library/Application Support/rtk/config.toml" && chmod 444 "$1/Library/Application Support/rtk/config.toml" && chflags uchg "$1/Library/Application Support/rtk/config.toml" "$1/Library/Application Support/rtk" && echo "settings installed"' sh "$AH" <<'RTKCFG'
    [tracking]
    enabled = false
    history_days = 90
    database_path = "/dev/null"

    [tee]
    enabled = false
    mode = "failures"
    max_files = 20
    max_file_size = 1048576

    [telemetry]
    enabled = false
    consent_given = false
    RTKCFG
    ```
    Good: `settings installed`. Nothing printed: the agent account's `Library/Application Support` folder is missing; reply on the card.
12. [new admin account] Run RTK as the agent account, on a normal command and on one that fails. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'cd "$HOME/branchLeft" && /usr/local/libexec/branchleft-hooks/bin/rtk git status; /usr/local/libexec/branchleft-hooks/bin/rtk false; echo "exit $?"' 2>&1 | /usr/bin/head -20; }
    ```
    Good: a short git status, then `exit 1`.
13. [new admin account] Check RTK left no record. Two password prompts, each `macos / owner-admin-account / login-password`, field `Password`.
    ```
    need AH && { /usr/bin/sudo /bin/ls -A "$AH/Library/Application Support/rtk"; /usr/bin/sudo /bin/ls -A "$AH/Library/Application Support/rtk" | /usr/bin/grep -c -E '^(history\.db|tee)$'; }
    ```
    Good: `config.toml`, then `0`. A `history.db` or a `tee` folder: STOP and paste it.
14. [new admin account] Check the hook rewrites a command, with the full path, and keeps no record. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { printf '%s\n' '{"tool_name":"Bash","tool_input":{"command":"git status"}}' | /usr/bin/sudo -H -u "$AGENT_USER" /usr/local/libexec/branchleft-hooks/bin/rtk hook claude | /usr/bin/grep -o '"command":"[^"]*"'; }
    ```
    Good: `"command":"rtk git status"`. RTK may print one line of its own before it, beginning `[rtk]` and saying no hook is installed for it; ignore that line, because the hook is set by Claude's managed settings and not by RTK. Any other output: STOP.
15. [new admin account] Check nothing was recorded by step 14 either (the same check as step 13). Two password prompts, as in step 13.
    ```
    need AH && { /usr/bin/sudo /bin/ls -A "$AH/Library/Application Support/rtk" | /usr/bin/grep -c -E '^(history\.db|tee)$'; }
    ```
    Good: `0`.
16. [new admin account] Control: the agent account cannot change the settings or move their folder. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'echo x >> "$HOME/Library/Application Support/rtk/config.toml"; /bin/mv "$HOME/Library/Application Support/rtk" "$HOME/Library/Application Support/rtk.old"' 2>&1 | /usr/bin/sed 's/^.*: //'; }
    ```
    Good: two lines, each `Operation not permitted` (the first for the settings file, the second for the folder). Anything else, such as a line that says it worked, or only one line: STOP and paste what was printed.

17. [new admin account] Make plain `rtk` mean the root-owned program. The agents' commands must say plain `rtk`, and a command that names it by a path is refused, so the name has to resolve to the root-owned program for the agent account. `/usr/local/bin` comes first in the search path of every account. This also makes the folder `/usr/local/bin` itself belong to root with mode 755, which it may not today (an older Homebrew or an installer may have left it yours); programs already in it stay as they are. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    /usr/bin/sudo /bin/sh -c 'test -d /usr/local/bin || mkdir -p /usr/local/bin; chown root:wheel /usr/local/bin && chmod 755 /usr/local/bin && ln -sfn /usr/local/libexec/branchleft-hooks/bin/rtk /usr/local/bin/rtk && echo "link made"'
    ```
    Good: `link made`.
18. [new admin account] Check the folder and the link belong to root and nobody else can change them.
    ```
    /usr/bin/stat -f '%Su:%Sg %Sp %N' /usr/local/bin /usr/local/bin/rtk
    ```
    Good: two lines: `root:wheel drwxr-xr-x /usr/local/bin` and `root:wheel lrwxr-xr-x /usr/local/bin/rtk`. Any other owner or mode (for example a folder owned by your account from an older Homebrew): STOP and reply on the card.
19. [new admin account] Prove which program plain `rtk` is for the agent account, in a shell started the way a new Terminal window of it starts. Password prompt: `macos / owner-admin-account / login-password`, field `Password`.
    ```
    agent_ok && { cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/zsh -l -c 'command -v rtk; /usr/bin/shasum -a 256 "$(command -v rtk)"; rtk --version'; }
    ```
    Good: `/usr/local/bin/rtk`, then the digest from step 5 and `/usr/local/bin/rtk`, then `rtk 0.44.2`. Any other path first (for example one under `/opt/homebrew`, which is the older copy): STOP and reply on the card. This proves a login shell; it does not prove how a Claude session builds its own search path, which the first agent session checks with `command -v rtk` and posts.

**Verify:** steps 5, 7, 13, 14, 16, 18 and 19.
**Go back** (RTK off again; password prompts as in step 6): unlock the folder and remove it and the program, then run card 20's go-back and, for the hooks, card 20 again with the earlier package.
```
need AH && { /usr/bin/sudo /bin/sh -c 'chflags -R nouchg "$1/Library/Application Support/rtk" && rm -rf "$1/Library/Application Support/rtk" && rm -f /usr/local/libexec/branchleft-hooks/bin/rtk /usr/local/bin/rtk' sh "$AH"; }
```
Good: no error.
