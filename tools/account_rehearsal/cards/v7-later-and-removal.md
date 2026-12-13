# Account move, part 2: the later cards and the removal (v7)

These cards come after the cutover (the cards that move the agents into the agent account and stop the old account). Do them in this order:

1. L1, a new SSH key (before R2)
2. R1, copy out what you keep (within three days of the cutover)
3. R2, hand over, delete and clean up (within three days of the cutover)
4. L2, revoke the GitHub logins (after R2)
5. L3, revoke the other logins (after R2, any day)
6. L4, screen control for the agents (optional, any day after the cutover)

Every command block runs in its own shell, from the Terminal of the new admin account. The blocks read the names from the accounts file that the cutover wrote as root, and nothing else. The rules every block keeps: it stops at the first failure with one line that starts `STOP:` and says what to do; the last line of a good run starts `DONE`; it changes nothing after a `STOP`; and running it a second time either says it is done or does the same thing safely. If a line says `command not found`, you are in a new Terminal window: nothing has run; paste the block again.

What the blocks read from the cutover:

- `/var/db/branchleft-cards/accounts`, owned by root with mode 644, four lines: `OLD_USER=` (the old account's short name), `OLD_UID=` (its number), `AGENT_USER=` (the agent account's short name) and `NEW_USER=` (the new admin account's short name). Every block that uses names checks it.
- `/var/db/branchleft-cards/cutover-result`, owned by root with mode 644, one line: `PASS cutover stopped=EPOCH boot=EPOCH probes=29`. `stopped` is the time the old account was stopped; `boot` is the start-up time of the Mac at the cutover's last check, and it is kept for the record only. The delete needs the Mac to have started since the old account was stopped: the Mac's start-up time now must be later than `stopped`. A restart between the cutover and the removal is therefore fine.

**The lock, as the cutover makes it.** The cutover locks the old account with these commands, in this order, with NAME the old account's short name: `dseditgroup -o edit -d NAME -t user admin` (out of administration); `dscl . -create /Users/NAME UserShell /usr/bin/false` (no shell); `pwpolicy -u NAME -disableuser` (no password sign-in); `crontab -u NAME -r` (no cron table); `rm -f /var/at/tabs/NAME` (no at tab). After the lock the account cannot sign in with its password by Terminal, su or ssh. The login window is not tested here, so the owner looks at it once, after the restart (R2 step 3). A cron table put back by an administrator still runs as the locked account, so the delete checks for one. Whether a LaunchAgent still runs after the lock is not proven; the check for running processes of the account covers it. The way back is three commands: `dscl . -create /Users/NAME UserShell /bin/zsh`, `pwpolicy -u NAME -enableuser`, and `dseditgroup -o edit -a NAME -t user admin`. Afterwards password sign-in, su and ssh work again.

---

## Card L1: New SSH key

**Title:** Account move, part 2: 1 of 6
**Ask:** Make a new SSH key with a passphrase in the new admin account, and give its public half to the agents, so that the agents can open a pull request that adds it to the hosts.
**Why yours:** The keys that the hosts trust are on your owner list.
**What stops working:** nothing. The old key works until its account is deleted in R2.
**Changes:** a new private key in the new admin account only. Nothing on any host changes in this card.
**Stop for the night:** after step 5.
**Way back:** until the key is on the hosts nothing is lost. Step 8 deletes the new key and its name file.
**When:** before R2. The steps 6 and 7 come later, when the agents post the pull request and after it is merged.

0. [new admin account] Settle the administrator password first. Paste the command and press Return. When `Password:` shows, type or paste `macos / owner-admin-account / login-password`, field `Password`, and press Return.
   ```
   /usr/bin/sudo -v && echo "password accepted"
   ```
   Good: `password accepted`. `Sorry, try again.` means it was refused: type it by hand and try once more. Anything else: STOP and reply on the card.
1. [new admin account, browser] In Proton Pass, make a new entry named exactly `ssh / owner-workstation / new-key-passphrase`. Use Proton Pass's password generator to make 32 letters and digits. Save it.
   Good: the entry is saved under exactly that name.
2. [new admin account, browser] Lock Proton Pass and unlock it again. Open the entry and reveal its Password field. Then open pass.proton.me in a new tab and find the same entry.
   Good: 32 characters in both places, and the two values are the same. If they differ, or the web page does not show the entry: STOP. Do not make the key.
3. [new admin account] Type a name for the key. It starts with a letter and has only letters, digits, dot, dash or underscore, for example `workstation-2026-12`. Press Return. The name is saved in a file in your `.ssh` folder so that the later steps can read it.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( /bin/mkdir -p -m 700 "$HOME/.ssh" && { read -r KEYNAME; need KEYNAME && [[ "$KEYNAME" =~ '^[A-Za-z][A-Za-z0-9._-]*$' ]] && [ ! -e "$HOME/.ssh/$KEYNAME" ] && [ ! -e "$HOME/.ssh/$KEYNAME.pub" ] && /usr/bin/printf '%s\n' "$KEYNAME" > "$HOME/.ssh/v7-new-key-name" && echo "key name saved"; } || { echo "STOP: use a name that starts with a letter, with only letters, digits, dot, dash and underscore, and that is not already in your .ssh folder. Nothing was made."; false; } )
   ```
   Good: `key name saved`. Anything else: STOP. Run this step again and type another name.
4. [new admin account] Make the key. When `Enter passphrase` shows, type or paste `ssh / owner-workstation / new-key-passphrase`, field `Password`, and press Return. When `Enter same passphrase again` shows, do the same again.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( KEYNAME="$(/bin/cat "$HOME/.ssh/v7-new-key-name" 2>/dev/null)"; need KEYNAME && [[ "$KEYNAME" =~ '^[A-Za-z][A-Za-z0-9._-]*$' ]] && [ ! -e "$HOME/.ssh/$KEYNAME" ] && /usr/bin/ssh-keygen -t ed25519 -a 100 -f "$HOME/.ssh/$KEYNAME" -C "$KEYNAME" && echo "key made" ) || { echo "STOP: the key name is missing, or a key with that name already exists. Nothing was made."; false; }
   ```
   Good: a fingerprint, a picture of it, and `key made`.
5. [new admin account] Print the public half. A public key is not secret. Select the line and paste it into the Desk answer box.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( KEYNAME="$(/bin/cat "$HOME/.ssh/v7-new-key-name" 2>/dev/null)"; need KEYNAME && [ -s "$HOME/.ssh/$KEYNAME.pub" ] && /bin/cat "$HOME/.ssh/$KEYNAME.pub" ) || { echo "STOP: there is no public key to print. Run step 4 first."; false; }
   ```
   Good: one line beginning `ssh-ed25519`. The Desk tells the agents the file name, and they open one pull request that adds this key where the hosts' keys are delivered. You merge it on GitHub.
6. [new admin account, Chrome] When the merge card for that pull request comes, open its Files tab. Search the page (Command-F) for the 12 characters this step prints. Do not check by eye. Print them now only if you need them again.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( KEYNAME="$(/bin/cat "$HOME/.ssh/v7-new-key-name" 2>/dev/null)"; need KEYNAME && /usr/bin/awk '{ print substr($2, length($2) - 11), $3 }' "$HOME/.ssh/$KEYNAME.pub" ) || { echo "STOP: there is no public key to check. Run step 4 first."; false; }
   ```
   Good: 12 characters, then your key's name. In the pull request every added line must be unrelated to keys, or an `ssh-ed25519` line that ends in those 12 characters and then your key's name. Any other added line that holds a key (starting `ssh-`, `ecdsa-` or `sk-`, or with options such as `command=` or `cert-authority` in front), and any change to `TrustedUserCAKeys` or `AuthorizedKeysFile`: choose "Give it back" and do not merge.
7. [new admin account] After the merge, test the new key against the host name that the merge card gives. Type the host name and press Return.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( KEYNAME="$(/bin/cat "$HOME/.ssh/v7-new-key-name" 2>/dev/null)"; need KEYNAME && { read -r HOST; need HOST && [[ "$HOST" =~ '^[a-z0-9.-]+$' ]] && [[ "$HOST" != -* ]] && /usr/bin/ssh -o BatchMode=yes -o IdentitiesOnly=yes -i "$HOME/.ssh/$KEYNAME" -- "$HOST" true && echo "key login ok"; } ) || { echo "STOP: the host name is not in the right form, or the login with the new key failed. Nothing else was changed. Reply on the card with this line."; false; }
   ```
   Good: `key login ok`. A failed login: STOP and reply on the card. The old key still works until R2 deletes its account.
8. [new admin account] Go back, only if you decide not to use the key. It removes the new key and its name file from your `.ssh` folder. Then revert the pull request on GitHub.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; ( KEYNAME="$(/bin/cat "$HOME/.ssh/v7-new-key-name" 2>/dev/null)"; need KEYNAME && [[ "$KEYNAME" =~ '^[A-Za-z][A-Za-z0-9._-]*$' ]] && [ -e "$HOME/.ssh/$KEYNAME" ] && /bin/rm -f "$HOME/.ssh/$KEYNAME" "$HOME/.ssh/$KEYNAME.pub" "$HOME/.ssh/v7-new-key-name" && echo "key files removed" ) || { echo "STOP: no key is saved under that name. Nothing was removed."; false; }
   ```
   Good: `key files removed`.

**Verify:** step 4 printed a fingerprint; step 6 printed 12 characters and the name; step 7 printed `key login ok` after the merge.
**Minutes:** steps 0 to 5 on one day (about 8 minutes hands-on); steps 6 and 7 when the agents post the pull request and after the merge (about 5 minutes).
**Not rehearsed:** steps 1, 2 and 6 (Proton Pass and GitHub in a browser); step 7 needs a real host.

---

## Card R1: Copy out what you keep

**Title:** Account move, part 2: 2 of 6
**Ask:** Copy the old account's home, except what is on the exclude list, into one archive file in your Documents folder, and check that the archive lists the same names as the home.
**Why yours:** Nothing else copies your personal files out before the old account is deleted.
**What stops working:** nothing. The old account stays locked, and nothing in it changes.
**Changes:** a new folder `Documents/old-account-copy`, with the archive and a result file. It deletes nothing.
**Stop for the night:** after step 3.
**Way back:** delete the folder `Documents/old-account-copy`. Nothing else changes.
**When:** within three days of the cutover, and before R2.

1. [new admin account, browser] Read the agents' inventory of the old home and the exclude list on the Desk card. Step 3 prints the exclude list again before anything is copied.
   Good: you have read it, and the list in step 3 matches it. If it does not, STOP and reply on the card.
2. [new admin account, System Settings] Privacy and Security: under Full Disk Access click `+`, add Terminal (Applications, then Utilities), and do the same under App Management. Quit Terminal and open it again.
   Good: Terminal is listed and on in both lists.
3. [new admin account] Run the copy. It checks the names file and that the old account is locked out of administration. It checks the free space. It checks every repository in the old home for work that was never pushed. Then it copies, lists both sides and compares them. It prints the exclude list before it copies, and prints only the repositories that need a look. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   ( need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; val() { print -r -- "${(P)1}"; }; read_accounts() { local f=/var/db/branchleft-cards/accounts k v; [ "$(/usr/bin/stat -f '%Su %Lp' "$f" 2>/dev/null)" = "root 644" ] || { echo "STOP: the accounts file is missing, or is not owned by root with mode 644. Nothing was run."; return 1; }; for k in OLD_USER OLD_UID AGENT_USER NEW_USER; do v="$(/usr/bin/awk -F= -v k="$k" '$1 == k { n++; print substr($0, length(k) + 2) } END { exit (n == 1) ? 0 : 1 }' "$f")" || { echo "STOP: a name is missing or repeated in the accounts file. Nothing was run."; return 1; }; typeset -g "$k=$v"; done; [[ "$(val OLD_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val AGENT_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val NEW_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val OLD_UID)" =~ '^[0-9]+$' ]] || { echo "STOP: a name or number in the accounts file is in the wrong form. Nothing was run."; return 1; }; [ "$(val NEW_USER)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the accounts file does not name the account you are in. Nothing was run."; return 1; }; [ "$(val OLD_USER)" != "$(val AGENT_USER)" ] && [ "$(val OLD_USER)" != "$(val NEW_USER)" ] && [ "$(val AGENT_USER)" != "$(val NEW_USER)" ] || { echo "STOP: two of the three names are the same. Nothing was run."; return 1; }; [ "$(/usr/bin/id -u -- "$(val OLD_USER)" 2>/dev/null)" = "$(val OLD_UID)" ] && [ "$(val OLD_UID)" -ge 500 ] || { echo "STOP: the old account's number does not match the accounts file. Nothing was run."; return 1; }; /usr/bin/id -u -- "$(val AGENT_USER)" >/dev/null 2>&1 || { echo "STOP: the agent account does not exist. Nothing was run."; return 1; }; ! /usr/sbin/dseditgroup -o checkmember -m "$(val AGENT_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the agent account is an administrator. Nothing was run."; return 1; }; /usr/sbin/dseditgroup -o checkmember -m "$(val NEW_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the new admin account is not an administrator. Nothing was run."; return 1; }; }; old_ok() { read_accounts && need OLD_USER OLD_UID; }; agent_ok() { read_accounts && need AGENT_USER; } ; { old_ok && agent_ok && need NEW_USER; } && { EXCL=(Library/Caches Library/Logs Library/Developer/CoreSimulator Library/Developer/Xcode/DerivedData .Trash .cache .npm .cargo .rustup .gradle .lima .ollama); echo "Left out of the copy (the exclude list):"; for e in "${EXCL[@]}"; do echo "  $e"; done; FX=(); for e in "${EXCL[@]}"; do FX=("${FX[@]}" -path "/Users/$(val OLD_USER)/$e" -o); done; OUT="$HOME/Documents/old-account-copy"; /bin/mkdir -p "$OUT" && /bin/chmod 700 "$OUT" && /bin/rm -f "$OUT/COPY-RESULT.txt" "$OUT/old-account.tar" "$OUT/.names-source" "$OUT/.names-archive" "$OUT/tar-errors.txt"; } && { F="$(/bin/df -k "$HOME" | /usr/bin/awk 'NR == 2 { print $4 }')"; U="$(/usr/bin/sudo /usr/bin/du -sk "/Users/$(val OLD_USER)" | /usr/bin/awk '{ print $1 }')"; [ -n "$U" ] && [ "$F" -gt "$U" ] || { echo "STOP: not enough free space for the copy. Nothing was copied. Make room on this Mac, then run this step again."; false; }; } && { WALK='cd "$HOME" || { echo "STOP: no home folder."; exit 1; }; export GIT_OPTIONAL_LOCKS=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null; for p in ./* ./.[!.]*; do [ -d "$p" ] && [ ! -L "$p" ] && [ "$p" != ./Library ] && /usr/bin/find "$p" -maxdepth 5 -name .git -print 2>/dev/null; done | { n=0; while IFS= read -r gd; do d="${gd%/.git}"; n=$((n+1)); why=""; g() { /usr/bin/git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C "$d" "$@"; }; g status --porcelain >/dev/null 2>&1 || why="$why git-failed"; [ -n "$(g status --porcelain 2>/dev/null)" ] && why="$why uncommitted"; [ -n "$(g stash list 2>/dev/null)" ] && why="$why stash"; bad="$(g for-each-ref --format="%(upstream)@%(upstream:track)@%(refname:short)" refs/heads 2>/dev/null | /usr/bin/awk -F@ "length(\$1) == 0 || \$2 ~ /ahead|gone/ { printf \"%s \", \$3 }")"; [ -n "$bad" ] && why="$why unpushed($bad)"; if [ -z "$why" ]; then echo "OK"; else echo "LOOK $d$why"; fi; done; echo "checked $n repositories"; }; echo "left in .worktrees: $(/bin/ls -1A "$HOME/.worktrees" 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d " ")"'; WRES="$(/usr/bin/sudo -H -u "$(val OLD_USER)" /bin/sh -c "$WALK" 2>&1)"; NREPO="$(printf '%s\n' "$WRES" | /usr/bin/sed -n 's/^checked \([0-9][0-9]*\) repositories$/\1/p')"; { [ -n "$NREPO" ] || { echo "STOP: the repository check did not finish. Nothing was copied. Run this step again."; false; }; } && { LOOKS="$(printf '%s\n' "$WRES" | /usr/bin/grep -c '^LOOK')"; [ "$LOOKS" = 0 ] || { printf '%s\n' "$WRES" | /usr/bin/grep '^LOOK'; echo "STOP: a repository has work that is not pushed (listed above). Nothing was copied. Push or land it, then run this step again."; false; }; } && { printf '%s\n' "$WRES" | /usr/bin/grep -qx 'left in .worktrees: 0' || { echo "STOP: working copies are still in the old home. Nothing was copied."; false; }; } && echo "repositories checked: $NREPO, none with work left"; } && { TX=(); for e in "${EXCL[@]}"; do TX=("${TX[@]}" --exclude "./$e" --exclude "./$e/*"); done; /usr/bin/sudo -u "$(val OLD_USER)" /usr/bin/tar -C "/Users/$(val OLD_USER)" "${TX[@]}" -cf - . > "$OUT/old-account.tar" 2> "$OUT/tar-errors.txt"; P=$?; [ "$P" = 0 ] || { if /usr/bin/grep -q 'Operation not permitted' "$OUT/tar-errors.txt"; then echo "STOP: Terminal needs Full Disk Access and App Management (R1 step 2). Nothing is recorded; run this step again after that."; else echo "STOP: the copy did not finish (exit $P). Nothing is recorded; run this step again."; fi; false; }; } && { ENT="$(/usr/bin/tar -tf "$OUT/old-account.tar" 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; [ "$ENT" -gt 0 ] || { echo "STOP: the archive is empty or cannot be read. Nothing is recorded."; false; }; } && { /usr/bin/tar -tf "$OUT/old-account.tar" | /usr/bin/sed 's:/$::; s:^\./::' | /usr/bin/grep -v -e '^\.$' -e '^$' | LC_ALL=C /usr/bin/sort > "$OUT/.names-archive"; NA="$(/usr/bin/wc -l < "$OUT/.names-archive" | /usr/bin/tr -d ' ')"; /usr/bin/sudo -u "$(val OLD_USER)" /usr/bin/find "/Users/$(val OLD_USER)" \( "${FX[@]}" -false \) -prune -o -print 2>/dev/null | /usr/bin/sed "s:^/Users/$(val OLD_USER)/::; s:^/Users/$(val OLD_USER)\$::" | /usr/bin/grep -v -e '^$' | LC_ALL=C /usr/bin/sort > "$OUT/.names-source"; NS="$(/usr/bin/wc -l < "$OUT/.names-source" | /usr/bin/tr -d ' ')"; /usr/bin/cmp -s "$OUT/.names-source" "$OUT/.names-archive" || { echo "STOP: the copy does not list the same names as the home, minus the exclude list. Nothing is recorded."; false; }; } && { { echo "COPY CLEAN"; echo "archive entries: $ENT"; echo "names in the copy: $NA"; echo "names in the home, minus the exclude list: $NS"; echo "names match: yes"; echo "repositories checked: $NREPO"; echo "repositories with work not pushed: 0"; echo "archive: $OUT/old-account.tar"; } > "$OUT/COPY-RESULT.txt" && /bin/rm -f "$OUT/.names-source" "$OUT/.names-archive" "$OUT/tar-errors.txt" && echo "DONE copy: $NA names copied, names match, repositories clean"; } )
   ```
   Good: `DONE copy`, with the number of names matched. It takes many minutes on a real home. Any `STOP` line: nothing is deleted, the copy is not recorded, and you reply on the card with that line.
4. [new admin account, browser] Read this: the archive holds the home minus the exclude list, so your Keychain, Mail, Notes, Photos and browser profile are in it. After R2 the archive is the only copy of them. Check the Time Machine line: System Settings, General, Time Machine, `Last backup`. It shows today's date and time.
   Good: you have read it, and the Time Machine line shows today. If it does not, STOP and do not start R2.

**Verify:** step 3 printed `DONE copy`, and `Documents/old-account-copy/COPY-RESULT.txt` begins `COPY CLEAN`.
**Minutes:** about 12 hands-on (steps 1, 2 and 4 and the reading in step 3), and about 20 waiting on the copy.
**Not rehearsed:** step 2 (System Settings) and step 4 (browser). Step 3 is rehearsed on a stand-in home, including a full disk.

---

## Card R2: Hand over, delete and clean up the old account

**Title:** Account move, part 2: 3 of 6
**Ask:** Give the old account's files outside its home to the new admin account, delete the old account and its home, and remove what the old account left in the system's temporary folders.
**Why yours:** It deletes your old login and everything in its home.
**Irreversible:** step 3 deletes the old account and its home. Steps 0 to 2 can be stopped; from step 3 on, nothing can be put back.
**When:** within three days of the cutover. If the lock test in the probe results failed, do R1 and R2 on the same day as the cutover instead.
**Stop for the night:** after step 1 only.
**Way back:** none for the ownership change in step 1. The copy from R1 is the way back for the files in the home.

0. [new admin account] Settle the administrator password first, so that no later step has to ask for it unseen. Paste the command and press Return. When `Password:` shows, type or paste `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo -v && echo "password accepted"
   ```
   Good: `password accepted`.
1. [new admin account] Hand over to the new admin account every file outside the old home that the old account owns, and take group and other write away from each one. Then it searches again. If a file refuses the change, the block stops and says what to do. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   ( need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; val() { print -r -- "${(P)1}"; }; read_accounts() { local f=/var/db/branchleft-cards/accounts k v; [ "$(/usr/bin/stat -f '%Su %Lp' "$f" 2>/dev/null)" = "root 644" ] || { echo "STOP: the accounts file is missing, or is not owned by root with mode 644. Nothing was run."; return 1; }; for k in OLD_USER OLD_UID AGENT_USER NEW_USER; do v="$(/usr/bin/awk -F= -v k="$k" '$1 == k { n++; print substr($0, length(k) + 2) } END { exit (n == 1) ? 0 : 1 }' "$f")" || { echo "STOP: a name is missing or repeated in the accounts file. Nothing was run."; return 1; }; typeset -g "$k=$v"; done; [[ "$(val OLD_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val AGENT_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val NEW_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val OLD_UID)" =~ '^[0-9]+$' ]] || { echo "STOP: a name or number in the accounts file is in the wrong form. Nothing was run."; return 1; }; [ "$(val NEW_USER)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the accounts file does not name the account you are in. Nothing was run."; return 1; }; [ "$(val OLD_USER)" != "$(val AGENT_USER)" ] && [ "$(val OLD_USER)" != "$(val NEW_USER)" ] && [ "$(val AGENT_USER)" != "$(val NEW_USER)" ] || { echo "STOP: two of the three names are the same. Nothing was run."; return 1; }; [ "$(/usr/bin/id -u -- "$(val OLD_USER)" 2>/dev/null)" = "$(val OLD_UID)" ] && [ "$(val OLD_UID)" -ge 500 ] || { echo "STOP: the old account's number does not match the accounts file. Nothing was run."; return 1; }; /usr/bin/id -u -- "$(val AGENT_USER)" >/dev/null 2>&1 || { echo "STOP: the agent account does not exist. Nothing was run."; return 1; }; ! /usr/sbin/dseditgroup -o checkmember -m "$(val AGENT_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the agent account is an administrator. Nothing was run."; return 1; }; /usr/sbin/dseditgroup -o checkmember -m "$(val NEW_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the new admin account is not an administrator. Nothing was run."; return 1; }; }; old_ok() { read_accounts && need OLD_USER OLD_UID; }; agent_ok() { read_accounts && need AGENT_USER; } ; { old_ok && agent_ok && need NEW_USER; } && { E="$HOME/Documents/handover-errors.txt"; : > "$E"; /usr/bin/sudo /usr/bin/find /System/Volumes/Data -xdev \( -path "/System/Volumes/Data/Users/$(val OLD_USER)" -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path "/System/Volumes/Data/Users/*/Library/Group Containers" -o -path /System/Volumes/Data/private/var/protected/sfanalytics \) -prune -o -user "$(val OLD_UID)" -print0 2>> "$E" | /usr/bin/xargs -0 -r /usr/bin/sudo /bin/sh -c '/usr/sbin/chown -h "$0:admin" "$@" && /bin/chmod -h go-w "$@"' "$(val NEW_USER)" 2>> "$E"; true; } && { OPN="$(/usr/bin/grep -c 'Operation not permitted' "$E")"; [ "$OPN" = 0 ] || { echo "STOP: some files refuse the change (Operation not permitted). Give Terminal Full Disk Access and App Management (R1 step 2), then run this step again. Nothing is lost."; false; }; } && { OTHER="$(/usr/bin/grep -vc -e 'Operation not permitted' -e 'No such file or directory' "$E")"; [ "$OTHER" = 0 ] || { /usr/bin/head -3 "$E"; echo "STOP: the hand-over stopped with other errors (shown above). Run this step again only after you have read them."; false; }; } && { LEFT="$(/usr/bin/sudo /usr/bin/find /System/Volumes/Data -xdev \( -path "/System/Volumes/Data/Users/$(val OLD_USER)" -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path "/System/Volumes/Data/Users/*/Library/Group Containers" -o -path /System/Volumes/Data/private/var/protected/sfanalytics \) -prune -o -user "$(val OLD_UID)" -print 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; [ "$LEFT" = 0 ] || { echo "STOP: $LEFT things still belong to the old account outside its home. Run this step again; reply on the card if it stays."; false; }; } && { /bin/rm -f "$E"; echo "DONE hand over: nothing outside the old home is still in the old account's name"; } )
   ```
   Good: `DONE hand over`, with nothing left in the old account's name outside its home. `Operation not permitted`: give Terminal Full Disk Access and App Management (R1 step 2), then run this step again. It is safe to run again.
2. [new admin account, browser] Read this: how the apps are updated from now on. Everything step 1 handed over belongs to the new admin account, so the agent account can no longer update those apps, and that is wanted. Once a week, open Claude and Docker in the new admin account and accept any update there. In the agent account, choose Later on any update and never type a password into it.
   Good: you have read it.
3. [new admin account] Delete the old account and its home. Before you run it, look once at the login window after the restart, the restart the cutover needs anyway: the old account must not sign in there with its password. The login window is not rehearsed, so this look is the only check of it. If the old account signs in, STOP and reply on the card. The block checks everything first: the names file; the cutover result (the Mac has started since the old account was stopped); the copy result and its archive; the repository check; that the old account runs nothing but system helpers, has no cron table and no at job, and is locked out of administration; that the new admin account can unlock the disk; and that you typed the old account's name. Type the old account's short name and press Return. When it asks for the administrator password, type or paste `macos / owner-admin-account / login-password`, field `Password`, and press Return.
   ```
   ( need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: a value is missing. Nothing was run."; return 1; fi; done; }; val() { print -r -- "${(P)1}"; }; read_accounts() { local f=/var/db/branchleft-cards/accounts k v; [ "$(/usr/bin/stat -f '%Su %Lp' "$f" 2>/dev/null)" = "root 644" ] || { echo "STOP: the accounts file is missing, or is not owned by root with mode 644. Nothing was run."; return 1; }; for k in OLD_USER OLD_UID AGENT_USER NEW_USER; do v="$(/usr/bin/awk -F= -v k="$k" '$1 == k { n++; print substr($0, length(k) + 2) } END { exit (n == 1) ? 0 : 1 }' "$f")" || { echo "STOP: a name is missing or repeated in the accounts file. Nothing was run."; return 1; }; typeset -g "$k=$v"; done; [[ "$(val OLD_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val AGENT_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val NEW_USER)" =~ '^[a-z_][a-z0-9_-]*$' && "$(val OLD_UID)" =~ '^[0-9]+$' ]] || { echo "STOP: a name or number in the accounts file is in the wrong form. Nothing was run."; return 1; }; [ "$(val NEW_USER)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the accounts file does not name the account you are in. Nothing was run."; return 1; }; [ "$(val OLD_USER)" != "$(val AGENT_USER)" ] && [ "$(val OLD_USER)" != "$(val NEW_USER)" ] && [ "$(val AGENT_USER)" != "$(val NEW_USER)" ] || { echo "STOP: two of the three names are the same. Nothing was run."; return 1; }; [ "$(/usr/bin/id -u -- "$(val OLD_USER)" 2>/dev/null)" = "$(val OLD_UID)" ] && [ "$(val OLD_UID)" -ge 500 ] || { echo "STOP: the old account's number does not match the accounts file. Nothing was run."; return 1; }; /usr/bin/id -u -- "$(val AGENT_USER)" >/dev/null 2>&1 || { echo "STOP: the agent account does not exist. Nothing was run."; return 1; }; ! /usr/sbin/dseditgroup -o checkmember -m "$(val AGENT_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the agent account is an administrator. Nothing was run."; return 1; }; /usr/sbin/dseditgroup -o checkmember -m "$(val NEW_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the new admin account is not an administrator. Nothing was run."; return 1; }; }; old_ok() { read_accounts && need OLD_USER OLD_UID; }; agent_ok() { read_accounts && need AGENT_USER; } ; { old_ok && agent_ok && need NEW_USER; } && { read -r CONFIRM; need CONFIRM && [ "$CONFIRM" = "$(val OLD_USER)" ] || { echo "STOP: the name you typed is not the old account's name. Nothing was deleted."; false; }; } && { R=/var/db/branchleft-cards/cutover-result; [ "$(/usr/bin/stat -f '%Su %Lp' "$R" 2>/dev/null)" = "root 644" ] || { echo "STOP: the cutover result is missing, or is not owned by root with mode 644. Nothing was deleted."; false; }; } && { L="$(/bin/cat "$R")"; printf '%s\n' "$L" | /usr/bin/grep -qx 'PASS cutover stopped=[0-9][0-9]* boot=[0-9][0-9]* probes=29' || { echo "STOP: the cutover did not record a pass. Nothing was deleted. Finish the cutover first."; false; }; } && { S="$(printf '%s\n' "$L" | /usr/bin/sed 's/^PASS cutover stopped=\([0-9]*\) .*/\1/')"; B="$(printf '%s\n' "$L" | /usr/bin/sed 's/.* boot=\([0-9]*\) .*/\1/')"; NOW="$(/usr/sbin/sysctl -n kern.boottime | /usr/bin/sed -n 's/^{ sec = \([0-9][0-9]*\),.*/\1/p')"; [ -n "$NOW" ] && [ "$S" -lt "$NOW" ] || { echo "STOP: the Mac has not started since the old account was stopped. Nothing was deleted. Restart the Mac, then run the cutover check again."; false; }; } && { D="$HOME/Documents/old-account-copy"; CR="$D/COPY-RESULT.txt"; A="$D/old-account.tar"; [ -f "$CR" ] && /usr/bin/grep -qx 'COPY CLEAN' "$CR" && /usr/bin/grep -qx 'names match: yes' "$CR" && /usr/bin/grep -qx 'repositories with work not pushed: 0' "$CR" || { echo "STOP: the copy is not marked clean by R1 step 3. Nothing was deleted."; false; }; } && { E1="$(/usr/bin/sed -n 's/^archive entries: \([0-9][0-9]*\)$/\1/p' "$CR")"; [ -f "$A" ] && [ -n "$E1" ] && [ "$(/usr/bin/tar -tf "$A" 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')" = "$E1" ] || { echo "STOP: the archive no longer matches the copy result. Nothing was deleted."; false; }; } && { PROCS="$(/usr/bin/sudo /bin/ps -U "$(val OLD_USER)" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"; [ "$PROCS" = "nothing besides system helpers" ] || { echo "$PROCS"; echo "STOP: the old account is still running something (listed above). Nothing was deleted. Stop it, then run this step again."; false; }; } && { if /usr/bin/sudo /usr/bin/crontab -u "$(val OLD_USER)" -l >/dev/null 2>&1; then echo "STOP: the old account has a cron table. Nothing was deleted. Remove it, then run this step again."; false; fi; } && { AT="$(/usr/bin/sudo /usr/bin/atq 2>/dev/null)"; if [ -e "/var/at/tabs/$(val OLD_USER)" ] || [ -n "$AT" ]; then printf '%s\n' "$AT"; echo "STOP: the old account has an at job or an at tab (listed above). Nothing was deleted. Remove it, then run this step again."; false; fi; } && { [ "$(/usr/sbin/sysadminctl -secureTokenStatus "$(val NEW_USER)" 2>&1 | /usr/bin/grep -c ENABLED)" = 1 ] || { echo "STOP: the new admin account does not hold the secure token. Nothing was deleted."; false; }; } && { /usr/bin/sudo /usr/bin/fdesetup list | /usr/bin/grep -q "^$(val NEW_USER)," || { echo "STOP: the new admin account is not in the disk-unlock list. Nothing was deleted."; false; }; } && { U="$(/usr/bin/dscl . -read "/Users/$(val NEW_USER)" GeneratedUID | /usr/bin/awk '{ print $2 }')"; [ -n "$U" ] && /usr/sbin/diskutil apfs listUsers / | /usr/bin/awk -v u="$U" 'index($0, u) { f = 1 } f && /Volume Owner/ { sub(/.*: */, ""); print; exit }' | /usr/bin/grep -qx Yes || { echo "STOP: the new admin account is not a Volume Owner of the disk. Nothing was deleted."; false; }; } && { [ "$(/usr/bin/dscl . -read "/Users/$(val OLD_USER)" UserShell 2>/dev/null | /usr/bin/awk '{ print $2 }')" = /usr/bin/false ] && ! /usr/sbin/dseditgroup -o checkmember -m "$(val OLD_USER)" admin 2>/dev/null | /usr/bin/grep -q '^yes' || { echo "STOP: the old account is not locked (its shell or its administrator status). Nothing was deleted. Finish the cutover first."; false; }; } && { /usr/bin/sudo /bin/sh -c 'umask 022; /bin/mkdir -p /var/db/branchleft-cards && echo "$1" > /var/db/branchleft-cards/old-account-number' sh "$(val OLD_UID)" && /usr/bin/sudo /usr/sbin/sysadminctl -deleteUser "$(val OLD_USER)" -adminUser "$(val NEW_USER)" -adminPassword - || { echo "STOP: the delete tool refused, so the old account may still be there. Nothing more was run. Reply on the card with the lines above."; false; }; } && { if /usr/bin/dscl . -read "/Users/$(val OLD_USER)" >/dev/null 2>&1; then echo "STOP: the old account record is still there. Reply on the card with the lines above."; false; else echo "DONE delete: the old account is gone"; fi; } )
   ```
   Good: a few lines from the delete tool, then `DONE delete: the old account is gone`. A `STOP` line: nothing was deleted; reply on the card with that line. A window from macOS asking you to allow something: STOP and reply on the card.
4. [new admin account] Clean up what the old account left in the system's temporary folders, and remove the old sudo rule file if it is still there. It stops and lists any folder that other accounts can write into, and removes nothing then. It also stops, and removes nothing, if the old sudo rule file names the agent account. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   ( { N="$(/bin/cat /var/db/branchleft-cards/old-account-number 2>/dev/null)"; [ -n "$N" ] && [ -z "${N//[0-9]/}" ] && [ "$N" -ge 500 ] && [ "$N" != "$(/usr/bin/id -u)" ] && ! /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk -v n="$N" '$2 == n { f = 1 } END { exit !f }' || { echo "STOP: the saved number is missing, or an account has that number again. Nothing was run."; false; }; } && { F=/etc/sudoers.d/branchleft-owner-always-ask; if [ -e "$F" ]; then AG="$(/usr/bin/awk -F= '$1 == "AGENT_USER" { print $2 }' /var/db/branchleft-cards/accounts)"; [ -n "$AG" ] && ! /usr/bin/sudo /usr/bin/grep -q -- "$AG" "$F" || { echo "STOP: the old sudo rule file names the agent account. Nothing was removed. Reply on the card with this line."; false; }; fi; } && { LOOKS="$(/usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" \( -type d \( -perm -020 -o -perm -002 \) -print \) 2>/dev/null)"; [ -z "$LOOKS" ] || { printf '%s\n' "$LOOKS"; echo "STOP: another account can write into the folders listed above. Nothing was removed. Reply on the card with the list."; false; }; } && { K="$(/usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" -print 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "removing $K entries"; /usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" -prune -exec /bin/rm -rf {} + || { echo "STOP: the removal failed. Reply on the card."; false; }; } && { echo "removed"; } && { LEFT="$(/usr/bin/sudo /usr/bin/find /private/var/folders -xdev -user "$N" -print 2>/dev/null | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; [ "$LEFT" = 0 ] || { echo "STOP: $LEFT entries still carry the old number. Reply on the card."; false; }; } && { echo "0 entries left with the old number"; } && { F=/etc/sudoers.d/branchleft-owner-always-ask; if [ -e "$F" ]; then /usr/bin/sudo /bin/rm -f "$F"; fi; } && { /usr/bin/sudo /usr/sbin/visudo -c >/dev/null || { echo "STOP: the sudo rules did not check out. Reply on the card."; false; }; } && echo "DONE clean-up: nothing under the system temporary folders carries the old number" )
   ```
   Good: `removing N entries`, `removed`, and `DONE clean-up`. A `STOP` line: reply on the card with it; the rest of the card waits.
5. [new admin account, System Settings] Turn Terminal off again: Privacy and Security, Full Disk Access, then App Management. Quit Terminal and open it again.
   Good: Terminal is listed and off in both lists.

**Verify:** step 1 printed `DONE hand over`; step 3 printed `DONE delete`; step 4 printed `DONE clean-up`.
**Minutes:** about 12 hands-on (step 0 one minute, step 1 two minutes, step 2 one minute, step 3 five minutes including the login window look, step 4 two minutes, step 5 one minute). The waiting is the hand-over and the search, several minutes each on a real disk.
**More:** on a test Mac, the delete block was run for real against a throwaway old account with files in its home. Only the token reading was stood in for, with the line macOS prints for an account that has a token, because the test Mac's new admin account has none. On that test Mac the block stops at its disk-unlock check (the new admin account is not in the list that unlocks the disk), so the deletion itself has not yet been seen to run. That reading, and the disk-unlock list, are the first things to look at on a real Mac: if the token reading says DISABLED, the block stops and nothing is deleted.

**Not rehearsed:** the restart before the delete and the login window look belong to the cutover and the owner's own screen; the restart is not repeated here. The check for cron, at and processes runs straight before the delete, which is after the restart, so it is the after-restart check as well. Apple's own password window for the delete is rehearsed with a stand-in password, not the real window. Step 5 is System Settings.

---

## Card L2: Revoke the GitHub logins

**Title:** Account move, part 2: 4 of 6
**Ask:** At GitHub, delete the logins and keys that the old account's tools held. Leave any that the register names as CI's or a host's.
**Why yours:** They are your GitHub logins, and deleting is irreversible.
**What stops working:** any tool that uses a token you delete. If the register names it as CI's or a host's, you stop before it.
**Stop:** between entries. Nothing here has to be finished in one sitting.

1. [new admin account, Chrome] GitHub, Settings, then Applications, then Authorized OAuth Apps. Revoke the GitHub CLI entry, any Git credential entry, and any entry you do not recognise. An entry the register names as CI's or a host's: leave it and reply on the card.
   Good: the list holds nothing you revoked, except what the register names.
2. [new admin account, Chrome] GitHub, Settings, then Developer settings, then Personal access tokens (classic and fine-grained). Delete each token that the agents' table says is not in use. A token the table names as in use elsewhere: leave it. A token you cannot match to the table: STOP and reply on the card.
   Good: the lists hold only tokens the table names as in use.
3. [new admin account, Chrome] GitHub, Settings, then SSH and GPG keys. Delete the keys named for the old Mac. Agent commits will no longer be verified as you after this; that is wanted.
   Good: no key named for the old Mac remains.

**Minutes:** about 8 hands-on.
**Not rehearsed:** all three steps are GitHub pages in a browser.

---

## Card L3: Revoke the other logins

**Title:** Account move, part 2: 5 of 6
**Ask:** At each provider, delete the tokens and keys the old account's tools used. One provider per sitting is fine.
**Why yours:** They are your provider accounts, and deleting is irreversible; a wrong key can cost money.
**Before each one:** check the register. If CI, a host or the wrapper's allowlist uses the same token, STOP for that token and reply on the card.

1. [new admin account, Chrome] Hetzner Cloud Console: open the project, then Security, then API tokens. Delete the token or tokens the workstation used.
   Good: they are gone from the list.
2. [new admin account, Chrome] Object storage, in the Hetzner Console or the OVHcloud Control Panel: delete each key the workstation used, unless the register says it is used elsewhere.
   Good: gone from the list.
3. [new admin account, Chrome] npmjs.com, Access Tokens: delete the publish token.
   Good: gone from the list.
4. [new admin account, Chrome] Claude Console, the API keys page. Find the key the overflow sessions used. The register names its Proton Pass entry; if you do not know which key it is, STOP and reply on the card. Use its menu: disable it if the menu offers that, otherwise delete it. Leave every other key and the budget as they are.
   Good: the key is shown disabled, or it is gone from the list, and no other key changed.
5. [new admin account, Chrome] Google: your Google Account's third-party access page, remove Google Cloud SDK. Pulumi, if you have a login: delete its access tokens.
   Good: neither is listed.

**Minutes:** about 14 hands-on across the five providers.
**Not rehearsed:** every step is a provider console in a browser.

---

## Card L4 (optional): Screen control for the agents

**Title:** Account move, part 2: 6 of 6 (optional)
**Ask:** Let Claude in the agent account record the screen and control it with accessibility, so that the agents can check their own work on screen.
**Why yours:** It gives the agents' program more reach. You decide whether they have it.
**Skip it if:** you do not want the agents to use the screen. Then no administrator password is ever typed in the agent account.
**What it needs:** the administrator password typed in the agent account, once for each of the two settings (Screen Recording, then Accessibility).
**Stop for the night:** anywhere.
**Way back:** switch Claude off in both lists in System Settings, then remove it from both lists.

1. [agent account] Log in to the agent account (the person menu in the menu bar).
   Good: the agent account's desktop shows.
2. [agent account, System Settings] Privacy and Security, Screen Recording: switch Claude on. macOS asks for an administrator. Type the new admin account's name and press Return, then type or paste `macos / owner-admin-account / login-password`, field `Password`, and press Return.
   Good: Claude is listed and on.
3. [agent account, System Settings] Privacy and Security, Accessibility: switch Claude on. The same password is asked for again.
   Good: Claude is listed and on in both lists.
4. [agent account] Log out of the agent account and log in to the new admin account again.
   Good: the new admin account's desktop shows.

**Minutes:** about 5 hands-on.
**Not rehearsed:** System Settings panes and the administrator dialog cannot be run on a hosted runner.

---

## What the agents do before

These are the agents' jobs in the old account, before the card that needs them. The owner sees only the result on the Desk. Nothing here names a person's file, and nothing here is a secret.

**Inventory of the old home (names and sizes only).** The agents list every top-level name in the old home with its size, and a category: repository already pushed, cache or regenerable, or keep. For each dot item and loose file they write where its copy lives: a Proton Pass entry, a repository, or the card that rebuilds it. Done when: the Desk shows one line per name, a total, and no name without a copy.

Proposed exclude list. The default is keep: an item is left out only if it is on this list. The agents confirm each line against the real names before R1 uses it, and post any change on the Desk. R1 step 3 prints the list it uses.

- `Library/Caches`: regenerated by apps. Confirm.
- `Library/Logs`: logs. Confirm.
- `Library/Developer/CoreSimulator` and `Library/Developer/Xcode/DerivedData`: simulators and build output, regenerated. Confirm.
- `.Trash`: files already deleted.
- `.cache`, `.npm`, `.cargo`, `.rustup`, `.gradle`: download caches, regenerated.
- `.lima`: the old test runner's virtual machine. The agent account has its own.
- `.ollama`: downloaded model files, fetched again when needed. Confirm.
- Not excluded, but checked: `.worktrees` (must be empty at the walk), and every repository (the walk must show each one pushed).

**Repository walk (first look, before the cutover; second look in R1 step 3).** The agents run the same walk in the old account and post the result on the Desk: one `OK` or `LOOK` line for each repository, `checked N repositories`, and `left in .worktrees: 0`. Done when: no `LOOK` line remains, or each one is pushed or landed.

**Login table for L2 and L3.** One row for each login: where to revoke it, whether the register names it as CI's or a host's, its Proton Pass entry, and the step that revokes it. The agents fill the register columns from the secrets register; the owner checks each row before deleting it.

| Login | Where to revoke it | CI or host uses it (register) | Proton Pass entry | Card and step | Done when |
|---|---|---|---|---|---|
| GitHub CLI and Git credential (OAuth) | GitHub, Applications, Authorized OAuth Apps | to fill | to fill | L2 step 1 | gone from the list |
| GitHub personal access tokens, including the container registry token | GitHub, Developer settings | to fill per token | to fill per token | L2 step 2 | gone, or named as in use |
| GitHub SSH and GPG keys named for the old Mac | GitHub, SSH and GPG keys | to fill | none | L2 step 3 | gone |
| Hetzner Cloud API token | Hetzner Cloud Console, Security, API tokens | to fill | to fill | L3 step 1 | gone |
| Object storage keys (Hetzner or OVHcloud) | Object Storage credentials or users | to fill | to fill | L3 step 2 | gone |
| npm publish token | npmjs.com, Access Tokens | to fill | to fill | L3 step 3 | gone |
| Claude Console API key for overflow sessions | the API keys page | to fill | to fill | L3 step 4 | disabled or gone; no other key changed |
| Google Cloud SDK access | Google Account, third-party access | none | none | L3 step 5 | not listed |
| Pulumi access tokens | Pulumi Cloud, Settings, Access Tokens | to fill | to fill | L3 step 5 | gone |

**Checks the cutover needs from the agents.** The agents post the result of each one on the Desk before the cutover's sitting; the cutover does not start while one of them is open.

---

## How the blocks were checked

Nothing here is proven on macOS 14.3.1, the owner's Mac. The rehearsal runs on a hosted macOS 15 runner; the lock, cron and way-back facts are from the probe results on macOS 15.8.3.

Every block above is extracted from this file by program for the rehearsal. On the throwaway macOS runner each one is run against a stand-in home, a stand-in old account and a stand-in new admin account, with these rows: the good case; each guard stopping (an empty or wrong name, a missing or wrong accounts file, a name with a leading dash or a space, a name with a new line, a link pointing outside the home, an unpushed repository, a process running as the old account, a missing or stale cutover result, a copy whose names differ, and a full disk); the second run; and the way back where there is one.

What cannot be rehearsed on a hosted runner, and is marked not rehearsed on its card: the System Settings panes (Full Disk Access, App Management, Screen Recording, Accessibility), the browser steps, the Proton Pass entry, the restart, the real login window, the real disk unlock and secure token of the new admin account, and the host login with the new key.
