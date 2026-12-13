# Account move, part 2: the cutover (cards N1, N2, N3)

Three cards, one afternoon for N2 and N3, and N1 any day before. Hands-on time for the three: about 43 minutes (N1 about 19, N2 about 6, N3 about 19). Waiting for the Mac, a restart or a login is not counted. Each card's Desk title is "Account move, part 2: N of 3", followed by its name.

**Words used on every card.** The *old account* is the macOS account the agents have used until now (an administrator; the present account). The *new admin account* is the one you work from. The *agent account* is the standard account Claude runs in, and it also runs the test runner's virtual machine.

**How to run a block.** Copy the whole grey block, paste it into Terminal in the account the step names, and press Return. Each block runs in its own subshell and stops at the first failure with one line that starts `STOP:`; a block that passes ends with a line that starts `PASS` or `DONE`. A block that asks for a password takes the Proton Pass entry the step names, field `Password`. A block that asks for names waits with no prompt: type each name and press Return. Two entries look alike: `owner-admin-account` (the new admin account's) and `agent-account` (the agent account's). A prompt in one account never takes the other's.

**Rules on all three cards.** Nothing here runs a program from a repository. Every block calls only programs in `/usr/bin`, `/bin`, `/usr/sbin` and `/sbin`, plus `limactl` inside the agent account's virtual machine (N2). One exception, named here and in N1 step 7: the Docker command-line program that Docker itself links into `/usr/local/bin`, used only to show that Docker answers. Nothing copies a secret from one account into another by hand. The keys are copied by a root block in N1 and never shown. Never type the admin password in the agent account.

---

## What the agents do before and after

The agents do all of this. It is not on the owner's cards. Each item says what shows it is done; the lead reads the proof on the Desk.

**Before N1 (in the old account, with no owner time):**

| Item | Done when |
|---|---|
| Everything pushed; waiting pull requests landed; `.worktrees` empty; handover on a pushed branch; bundle made | the lead's Desk card lists them; `ls -A ~/.worktrees` prints nothing |
| The drop folder `/Users/Shared/branchleft-handover/` made: mode 700, an access rule that lets the agent account read and delete, and the non-secret starting set in it (bundle, memory notes, `CLAUDE.md`, `RTK.md`, skills), with a file `SHA256SUMS` of their digests. No key goes in it. | `ls -le` on the folder shows the agent account's rule; `shasum -a 256 -c SHA256SUMS` in the folder prints OK for every file |
| Keep inventory of the old home: names, sizes and a category for each item; no contents | the inventory is on the Desk and lists the old home's top level |
| Provider register extract: each login, its page, whether CI or a host uses it | on the Desk, one row per login |
| Scheduled tasks and `~/.claude` or `~/.config/branchleft` items the lead wants, listed by name | on the Desk |

**Between N1 and N2 (in the agent account, after its first login and its Claude session starts):**

| Item | Done when |
|---|---|
| Copy the non-secret starting set from the drop folder into the agent account's home; check each digest against `SHA256SUMS`; delete the copies in the drop folder that the agent account has taken | `shasum -a 256 -c` against the copies prints OK for every file; the drop folder lists nothing |
| Toolchain, clones of the repositories, git sign-in as the agents' App | `git ls-remote` of the private `ops-docs` repository prints a 40-character id and `HEAD`, with no password typed |
| Postgres, Redis and Ollama on their own ports | the listener report shows the agent account's ports only and none of the old account's |
| The virtual machine `ghrunner` and the CI setup check inside it | the CI setup check prints its ok line |
| No API key anywhere in the agent account | the settings files and the environment hold no `apiKeyHelper` and no `ANTHROPIC_API_KEY` |
| Scheduled tasks and settings re-created | on the Desk |

**Between N2 and N3:**

| Item | Done when |
|---|---|
| Pull requests waiting for the test runner landed or listed on the Desk; the agents hold until N3 is done | the Desk lists each one |
| Old transcripts are not resumed; the lead says which work continues in the agent account | the lead's Desk card |

**After N3 (agents, no owner time):**

| Item | Done when |
|---|---|
| Agents resume in the agent account; the first pull request's `hooks-suite` job runs on the new runner | the job log names the runner `branchleft-agent-ghrunner` (agents read it from the API, not from the owner) |
| The runner's virtual machine running again after each login | `limactl list ghrunner` shows `Running` |
| Weekly update of the apps they use: none, because Claude and Chrome are in the agent account's own Applications folder and update themselves | the agents report the version after one week |

---

## Card N1: Account move, part 2: 1 of 3, bring the agent account to life

**Ask:** Set up the agent account's first login, its copies of Claude and Chrome, and Docker, in one sitting of about 15 minutes; any day before N3.
**Stops working:** nothing. The agents carry on in the old account meanwhile.
**Stop for the night:** after step 7. Steps 8 and 9 can wait a day.
**Way back:** the go-back at the end of this card removes the keys and the two copied apps from the agent account. The names file stays, so nothing is typed again. Nothing in the old account changes.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run on a runner, not on a real Mac. They were not run on macOS 14.3.1, the owner's Mac's version.

0. [new admin account] Settle the administrator password first, on its own. Paste the command and press Return. When `Password:` shows, type or paste `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   /usr/bin/sudo -v
   )
   ```
   Good: nothing is printed and the prompt comes back.

1. [Desk] Read the agents' "staged" card. Good: it says the drop folder is staged and holds no key. Anything else: reply on the Desk and stop.

2. [new admin account] Paste the block and press Return. It writes the four names once, to `/var/db/branchleft-cards/accounts`, and every later step reads them from there. Nothing is typed.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; OLD_USER=__OLD_USER__; OLD_UID=__OLD_UID__; AGENT_USER=__AGENT_USER__; NEW_USER=__NEW_USER__; norm OLD_USER; norm AGENT_USER; norm NEW_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER
   [ "$(/usr/bin/id -un)" = "$NEW_USER" ] && /usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -qx admin || { echo "STOP: this is not the new admin account. Nothing was changed."; exit 1; }
   old_ok && agent_ok || exit 1
   [ ! -e /var/db/branchleft-cards/accounts ] || { echo "STOP: the names are already kept. Nothing was changed."; exit 1; }
   A="$(/usr/bin/id -Gn -- "$AGENT_USER" | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/usr/bin/pgrep -u "$(/usr/bin/id -u -- "$AGENT_USER")" | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "agent account: admin groups $A, programs running $B"
   [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: the agent account is an administrator or has a program running. Nothing was changed."; exit 1; }
   /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' /Applications/Docker.app || { echo "STOP: Docker is not as its maker signed it. Nothing was changed."; exit 1; }
   echo "Docker is as its maker signed it"
   /usr/bin/sudo /bin/sh -c 'F=/var/db/branchleft-cards; /bin/mkdir -p "$F" && /bin/chmod 755 "$F" && printf "OLD_USER=%s\nOLD_UID=%s\nAGENT_USER=%s\nNEW_USER=%s\n" "$1" "$2" "$3" "$4" > "$F/accounts.tmp" && /usr/sbin/chown root:wheel "$F/accounts.tmp" && /bin/chmod 644 "$F/accounts.tmp" && /bin/mv "$F/accounts.tmp" "$F/accounts" && echo "names kept"' sh "$OLD_USER" "$OLD_UID" "$AGENT_USER" "$NEW_USER" || exit 1
   )
   ```
   Good: `agent account: admin groups 0, programs running 0`, then `Docker is as its maker signed it`, then `names kept`. Any `STOP:` line: nothing was changed; reply on the Desk with the line.

3. [new admin account] Paste the block and press Return. It copies the two key files and the two apps into the agent account, and checks first that the drop folder holds no key. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
   OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   /usr/bin/sudo /bin/sh -s "$OH" "$AH" "$AGENT_USER" <<'KEYS'
   OH="$1"; AH="$2"; AU="$3"; K="$OH/.config/branchleft"; D=/Users/Shared/branchleft-handover; G="$(/usr/bin/id -gn "$AU")"
   [ -d "$AH" ] && [ ! -L "$AH" ] || { echo "STOP: the agent account has no home folder. Nothing was copied."; exit 1; }
   [ -d "$D" ] && [ ! -L "$D" ] || { echo "STOP: the drop folder is missing or is a link. Nothing was copied."; exit 1; }
   N="$(/usr/bin/find "$D" -type f \( -name '*.pem' -o -name '*.key' -o -name '*.p12' -o -name 'id_*' -o -name '*.env' \) | /usr/bin/wc -l | /usr/bin/tr -d ' ')"
   M="$(/usr/bin/grep -rlE '^-----BEGIN .*PRIVATE KEY-----' "$D" | /usr/bin/wc -l | /usr/bin/tr -d ' ')"
   [ "$N" = 0 ] && [ "$M" = 0 ] || { echo "STOP: $N file(s) by name and $M by text look like keys in the drop folder. Nothing was handed over; the agents remove them and post again."; exit 1; }
   echo "drop folder: no key-like file"
   [ ! -L "$OH/.config" ] && [ ! -L "$K" ] || { echo "STOP: a folder on the way to the keys is a link. Nothing was copied."; exit 1; }
   for n in branchleft-agent.pem branchleft-reviewer.pem; do [ "$(/usr/bin/stat -f %HT "$K/$n" 2>/dev/null)" = "Regular File" ] || { echo "STOP: a key is missing or is not a plain file. Nothing was copied."; exit 1; }; done
   /usr/bin/install -d -o "$AU" -g "$G" -m 700 "$AH/.config" "$AH/.config/branchleft" || exit 1
   /bin/mkdir -p "$AH/Applications" && /usr/sbin/chown "$AU:$G" "$AH/Applications" || exit 1
   for n in branchleft-agent.pem branchleft-reviewer.pem; do /usr/bin/install -o "$AU" -g "$G" -m 600 "$K/$n" "$AH/.config/branchleft/$n" || exit 1; a="$(/usr/bin/shasum -a 256 "$K/$n" | /usr/bin/awk '{print $1}')"; b="$(/usr/bin/shasum -a 256 "$AH/.config/branchleft/$n" | /usr/bin/awk '{print $1}')"; [ -n "$a" ] && [ "$a" = "$b" ] || { echo "STOP: a key copy differs from its source. Nothing else was copied."; exit 1; }; done
   echo "both keys copied; their digests match the originals"
   for app in Claude Chrome; do case "$app" in Claude) SRC=/Applications/Claude.app; REQ=Q6L2SF6YDW; DST="$AH/Applications/Claude.app";; Chrome) SRC="/Applications/Google Chrome.app"; REQ=EQHXZ8M8AV; DST="$AH/Applications/Google Chrome.app";; esac; /usr/bin/codesign --verify --deep --strict -R="anchor apple generic and certificate leaf[subject.OU] = \"$REQ\"" "$SRC" || { echo "STOP: $app is not as its maker signed it. Nothing else was copied."; exit 1; }; /bin/mkdir -p "$AH/Applications" && /usr/bin/ditto "$SRC" "$DST" && /usr/sbin/chown -R "$AU:$G" "$DST" || exit 1; /usr/bin/codesign --verify --deep --strict -R="anchor apple generic and certificate leaf[subject.OU] = \"$REQ\"" "$DST" || { echo "STOP: the copy of $app is not as its maker signed it."; exit 1; }; echo "$app copy is as its maker signed it"; done
   KEYS
   )
   ```
   Good: `drop folder: no key-like file`, `both keys copied; their digests match the originals`, `Claude copy is as its maker signed it`, `Chrome copy is as its maker signed it`. Nothing else is printed: no key, no digest. A `STOP:` line: read it, reply on the Desk, and do not go on.

   The drop folder's access rule is proven on macOS 15.8.3: a folder with an access rule (made with `chmod +a`) that lets the agent account read, search and delete lets it read and delete everything in it, including files added later, and keeps a third account out. This block does not change the folder.

4. [new admin account] Paste the block and press Return. It installs Docker for the agent account, using Docker's own install program from this admin account. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`, here and nowhere else.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
   [ -x /Applications/Docker.app/Contents/MacOS/install ] || { echo "STOP: Docker's own install program is not in Docker.app. Nothing was installed."; exit 1; }
   /usr/bin/sudo -v || exit 1
   /usr/bin/sudo /Applications/Docker.app/Contents/MacOS/install --accept-license --user="$AGENT_USER" || { echo "STOP: Docker's install program failed. Reply on the Desk with its last line."; exit 1; }
   echo "PASS: Docker installed for the agent account"
   )
   ```
   Good: `PASS: Docker installed for the agent account`. Any `STOP:` line: reply on the Desk; the cutover does not wait for Docker.

5. [agent account] Click the person icon in the menu bar and choose the agent account. Type its password, `macos / agent-account / login-password`, field `Password`. In the set-up screens choose "Set Up Later" for the Apple Account and decline Siri, Screen Time and analytics.
   Good: an empty desktop. If a set-up screen offers an Apple Account and you cannot choose "Set Up Later", STOP and reply on the Desk.

6. [agent account] Open Terminal and paste the block. It checks this account has no administrator rights and no agent program running, lists the programs that are not Apple's, and keeps this account's list of the paths it can write, for the writable check at the cutover.
   ```
   (
   /usr/bin/id -un; A="$(/usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/usr/bin/pgrep -u "$(/usr/bin/id -u)" -il 'claude|node|python|docker' | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "admin: $A  agent programs: $B"
   [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: this account is an administrator or runs an agent program. Do nothing else."; exit 1; }
   /bin/ps -U "$(/usr/bin/id -u)" -o comm= | /usr/bin/grep -vE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/'
   echo "end of list"
   /bin/sh -c 'find /Applications /Library /opt /usr/local /private/etc -xdev ! -type l 2>/dev/null | while IFS= read -r p; do test -w "$p" && echo "$p"; done | /usr/bin/sort > "$HOME/.branchleft-writable-baseline"' && echo "baseline kept: $(/usr/bin/grep -c . "$HOME/.branchleft-writable-baseline") writable paths"
   )
   ```
   Good: the first line is the agent account's short name; then `admin: 0  agent programs: 0`; then a list of programs that are not Apple's (write their names on the Desk); then `end of list`; then `baseline kept`. This can take several minutes.

7. [agent account] Paste the block. It checks that Claude and Chrome in this account's own Applications folder are as their makers signed them.
   ```
   (
   /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW"' "$HOME/Applications/Claude.app" && /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"' "$HOME/Applications/Google Chrome.app" && echo "both apps are as their makers signed them"
   )
   ```
   Good: `both apps are as their makers signed them`. Any other output: reply on the Desk.

8. [agent account] Open Docker from Applications and accept its terms. Wait up to three minutes, then paste the block. If Docker asks for an administrator, press Cancel and carry on: do not type the admin password here, and say on the card that Docker asked.
   ```
   (
   /usr/local/bin/docker info --format '{{.ServerVersion}}' 2>&1 | /usr/bin/head -1
   )
   ```
   Good: a version number. Not proven on a real Mac: whether Docker's first start asks for an administrator. Whatever it says, the cutover does not wait for Docker; if it has not started, say so on the card and carry on.

9. [agent account] Open Claude from your own Applications folder and sign in to your claude.ai account. The emailed code is read in the new admin account's mail and typed here; nothing is copied between the two accounts. Then in Claude, open the Code tab, choose the folder `branchLeft` in this account's home, and send the one line `reply with the word ready`.
   Good: Claude answers with the word `ready`. Anything else: reply on the Desk.

**Verify:** step 2 printed `names kept`; step 3 printed the copy lines; step 4 printed `PASS: Docker installed for the agent account`; step 6 printed `baseline kept`; step 7 printed its line; step 8 printed a version number, or said it had not started; step 9 answered `ready`.

**Go back** (run from the new admin account; removes the keys and the two copies from the agent account and changes nothing else; the names file stays):
```
(
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
/usr/bin/sudo /bin/sh -c 'rm -f "$1/.config/branchleft/branchleft-agent.pem" "$1/.config/branchleft/branchleft-reviewer.pem" && rm -rf "$1/Applications/Claude.app" "$1/Applications/Google Chrome.app" && echo "N1 go-back done: keys and copies removed"' sh "$AH"
)
```
Good: `N1 go-back done: keys and copies removed`.

**Minutes (hands-on):** step 0 half a minute; step 1 one; step 2 one; step 3 two; step 4 two; step 5 two; step 6 one (plus the wait for the list, several minutes, while you do step 7 next); step 7 one; step 8 two; step 9 three. Total about fifteen.

---

## Card N2: Account move, part 2: 2 of 3, register the new test runner

**Ask:** Register the new test runner with GitHub under its new name, and check it runs as a service; any time after N1, and before N3.
**Stops working:** nothing. The old runner stays online; both runners take jobs.
**Stop for the night:** anywhere.
**Way back:** on the Runners page of the workspace repository, open `branchleft-agent-ghrunner`, click Remove, then "Force remove this runner". Then the go-back block at the end of this card stops the service and removes its mark.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run, not on a real Mac; GitHub's pages were not run. Not tested on macOS 14.3.1.

1. [new admin account, Chrome] Open `https://github.com/branchLeft/workspace/settings/actions/runners`, click "New self-hosted runner", and choose Linux and ARM64. Find the line under "Configure" with `--token` and a long code. Leave the page open: the code is copied at step 2.

2. [new admin account, Terminal, then Chrome] Paste the block and press Return. It asks for the code: go to Chrome, copy the long word after `--token`, come back to Terminal and paste it at the hidden prompt. Then it asks for the admin password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   agent_ok || exit 1
   read -rs RUNNER_TOKEN; echo
   [ -n "$RUNNER_TOKEN" ] || { echo "STOP: no code was given. Nothing was registered."; exit 1; }
   /usr/bin/sudo -v || { echo "STOP: the administrator password was refused. Nothing was registered."; exit 1; }
   cd /Users/Shared || exit 1
   R="$(printf '%s\n' "$RUNNER_TOKEN" | /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /home/lima/actions-runner/register.sh branchleft-agent-ghrunner 2>&1')"; RC=$?
   unset RUNNER_TOKEN
   echo "$R" | /usr/bin/tail -3
   [ "$RC" = 0 ] && echo "$R" | /usr/bin/grep -q 'Runner successfully added' || { echo "STOP: the runner was not added. Nothing else was done. Run the go-back, then this block again with a new code from step 1."; exit 1; }
   S="$(/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "cd /home/lima/actions-runner && sudo ./svc.sh install lima && sudo ./svc.sh start && sudo ./svc.sh status | head -5"')"
   echo "$S"
   echo "$S" | /usr/bin/grep -q 'active (running)' || { echo "STOP: the runner service is not active. Do not go on; reply on the Desk with the status line."; exit 1; }
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && echo done > /var/db/branchleft-cards/n2-done' || exit 1
   /usr/bin/pbcopy < /dev/null; echo "pasteboard emptied"
   echo "PASS: runner added and its service is active"
   )
   ```
   Good: `Runner successfully added`, then `active (running)`, then `pasteboard emptied`, then `PASS: runner added and its service is active`. Any `STOP:` line: nothing else is done; read it on the Desk.

3. [new admin account, Chrome] Reload the Runners page.
   Good: `branchleft-agent-ghrunner` is listed as Idle, with the labels `self-hosted`, `Linux` and `branchleft-workspace`; `branchleft-vm-ghrunner` is still listed and online, because the old runner is not removed yet.

**Go back** (from the new admin account; removes the service and its mark; the registration is removed on the Runners page as above):
```
(
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok || exit 1
/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "cd /home/lima/actions-runner && sudo ./svc.sh stop; sudo ./svc.sh uninstall"'
/usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/n2-done && echo "N2 go-back done: service and mark removed; remove the registration on the Runners page"
)
```
Good: `N2 go-back done: service and mark removed; remove the registration on the Runners page`.

**Minutes (hands-on):** step 1 one and a half; step 2 about three; step 3 half a minute. Total about five.

---

## Card N3: Account move, part 2: 3 of 3, the cutover

**Ask:** Lock the old account, move its sudo rule to the agent account, stop its programs, restart, and prove the result, in about twelve minutes of your time.
**Stops working:** from "close" (step 1) until the agent account is logged in again (step 5): agents do not run. CI from the restart until step 5 (about six minutes, while the agent account's virtual machine starts).
**Stop for the night:** after step 5 only. Before that, a STOP line in a block says what was done and what was not; the go-back at the end of this card undoes the rule and the lock.
**Removal:** the old account is removed within three days of this card, by the removal cards, which say so. Until then it is locked and its files are kept.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run, not on a real Mac. Not tested on macOS 14.3.1; a restart, a login window and a LaunchAgent after the lock were not tested.

1. [Desk] Read the lead's one-line "ready to close" card. It must say: all work pushed; `.worktrees: 0`; the bundle made; agents stopped. Answer "close". Wait for the lead's "closed" card.
   Good: the lead says `closed`. Anything else: do not go on.

2. [new admin account] Paste the block and press Return. It checks first and changes nothing if a check fails. Then it moves the sudo rule to the agent account, locks the old account, ends its programs and writes the stop time. No password of the old account is typed; the admin password is typed once, if it asks: `macos / owner-admin-account / login-password`, field `Password`. Each STOP line says what has been done and what has not.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   old_ok || exit 1
   agent_ok || exit 1
   [ -f /var/db/branchleft-cards/n2-done ] || { echo "STOP: card N2 is not done. Nothing was changed."; exit 1; }
   [ "$(/usr/bin/stat -f %Su /dev/console)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the screen in front belongs to another account. Nothing was changed."; exit 1; }
   /usr/bin/sudo -v || exit 1
   OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   WL="$(/usr/bin/sudo -u "$OLD_USER" /bin/ls -A "$OH/.worktrees" 2>&1)"
   case "$WL" in *"No such file"*|"") W=0;; *) W="$(echo "$WL" | /usr/bin/wc -l | /usr/bin/tr -d ' ')";; esac
   echo "left in .worktrees: $W"
   [ "$W" = 0 ] || { echo "STOP: a worktree is still in the old account. Nothing was changed; the lead pushes or discards it and the agents post again."; exit 1; }
   BS="$(/usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%z' "$OH/workspace-move.bundle" 2>/dev/null)"
   [ -n "$BS" ] && [ "$BS" -gt 0 ] 2>/dev/null || { echo "STOP: the bundle is missing or empty. Nothing was changed."; exit 1; }
   echo "CHECKS PASSED: nothing has been changed yet"
   T="$(/usr/bin/mktemp)" || exit 1
   /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook > "$T.in" || exit 1
   /usr/bin/sed "s/^$OLD_USER ALL = (_branchleftrunbook)/$AGENT_USER ALL = (_branchleftrunbook)/" "$T.in" > "$T" || exit 1
   /usr/sbin/visudo -c -f "$T" >/dev/null || { echo "STOP: the new sudo rule fails its check. Nothing was installed."; exit 1; }
   /usr/bin/sudo /bin/sh -s "$T" <<'RULE'
   F=/etc/sudoers.d/branchleft-runbook
   B=/var/db/branchleft-cards/runbook-rule-before-cutover
   /bin/cp "$F" "$B" || exit 1
   /usr/bin/install -o root -g wheel -m 440 "$1" "$F" || exit 1
   if /usr/sbin/visudo -c >/dev/null; then echo "rule moved to the agent account"; exit 0; fi
   /bin/cp "$B" "$F" && /usr/sbin/visudo -c >/dev/null
   echo "STOP: the new sudo rule failed its check; the old rule is back. Nothing else was changed; reply on the Desk."
   exit 1
   RULE
   [ "$(/usr/bin/sudo -l -U "$AGENT_USER" | /usr/bin/grep -c _branchleftrunbook)" = 1 ] && echo "agent account holds the rule" || { echo "STOP: the agent account does not hold the rule. The lock has not been done; reply on the Desk."; exit 1; }
   /usr/bin/sudo /usr/sbin/dseditgroup -o edit -d "$OLD_USER" -t user admin || { echo "STOP: the rule is moved; the old account could not be taken out of the admin group. Nothing else was locked; reply on the Desk."; exit 1; }
   /usr/bin/sudo /usr/bin/dscl . -create "/Users/$OLD_USER" UserShell /usr/bin/false || { echo "STOP: the rule is moved and the old account is out of the admin group; its shell could not be changed. Reply on the Desk."; exit 1; }
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -disableuser || { echo "STOP: the rule is moved; the old account could not be disabled. Reply on the Desk."; exit 1; }
   /usr/bin/sudo /usr/bin/crontab -u "$OLD_USER" -r 2>/dev/null; /usr/bin/sudo /bin/rm -f "/var/at/tabs/$OLD_USER"
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -getpolicy 2>&1 | /usr/bin/grep -q 'disabled' || { echo "STOP: the old account is not shown as disabled. Reply on the Desk."; exit 1; }
   echo "old account is locked; its files are kept"
   /usr/bin/sudo /usr/bin/pkill -KILL -u "$OLD_USER"
   /bin/sleep 3
   L="$(/usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$L"
   echo "$L" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the rule is moved and the account is locked, but it still runs the program on the LOOK line. Nothing else was changed; reply on the Desk with that line."; exit 1; }
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && /bin/date +%s > /var/db/branchleft-cards/cutover-stopped' || exit 1
   echo "PASS: the old account runs nothing; stop time kept"
   )
   ```
   Good: `CHECKS PASSED`, `rule moved to the agent account`, `agent account holds the rule`, `old account is locked; its files are kept`, `nothing besides system helpers`, then `PASS: the old account runs nothing; stop time kept`. Any `STOP:` line: read what it says was done; the go-back below undoes the rule and the lock.

   **Go back** (from the new admin account; undoes the rule and the lock; the old account is then as it was before this card):
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   need OLD_USER OLD_UID || exit 1
   [ "$(/usr/bin/id -u -- "$OLD_USER")" = "$OLD_UID" ] || exit 1
   /usr/bin/sudo /bin/sh -c 'B=/var/db/branchleft-cards/runbook-rule-before-cutover; F=/etc/sudoers.d/branchleft-runbook; [ -f "$B" ] || { echo "STOP: no saved rule to put back."; exit 1; }; /bin/cp "$B" "$F" && /usr/sbin/visudo -c >/dev/null' || exit 1
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -enableuser || exit 1
   /usr/bin/sudo /usr/bin/dscl . -create "/Users/$OLD_USER" UserShell /bin/zsh || exit 1
   /usr/bin/sudo /usr/sbin/dseditgroup -o edit -a "$OLD_USER" -t user admin || exit 1
   /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/cutover-stopped
   echo "N3 go-back done: rule and lock undone; the old account is as it was before the cutover"
   )
   ```
   Good: `N3 go-back done: rule and lock undone; the old account is as it was before the cutover`.

3. [new admin account] Restart the Mac from the Apple menu. At the start-up screen choose the **new admin account** and type its password, `macos / owner-admin-account / login-password`, field `Password`. Log in to the new admin account only.
   Good: the new admin account's desktop. If the screen does not offer it, or refuses its password, do not log in to any other account: reply on the Desk.

4. [new admin account] Paste the block and press Return. It proves the cutover in one run: that the Mac restarted after the stop, that the old account is out of the admin group and runs nothing, that its cron table is empty, that the agent account's checks hold, that no folder of this Mac is shared into the virtual machine, and that the 29 checks of the test script all refuse. It writes the result line only if every check passes. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   /usr/bin/sudo -v || exit 1
   /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/cutover-result
   need OLD_USER OLD_UID || exit 1
   [ "$(/usr/bin/id -u -- "$OLD_USER")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$OLD_USER" admin 2>/dev/null | /usr/bin/grep -q '^no' || { echo "STOP: the old account is still an administrator, or its number changed. Nothing is proved."; exit 1; }
   agent_ok || exit 1
   S="$(/bin/cat /var/db/branchleft-cards/cutover-stopped 2>/dev/null)"
   B="$(/usr/sbin/sysctl -n kern.boottime | /usr/bin/awk -F'[ ,]+' '{print $4}')"
   [ -n "$S" ] && [ "$B" -gt "$S" ] 2>/dev/null || { echo "STOP: the Mac has not restarted since the stop in card N3 step 2. Nothing is proved."; exit 1; }
   echo "restarted after the stop: yes"
   [ "$(/usr/bin/stat -f %Su /dev/console)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the screen in front belongs to another account. Nothing is proved."; exit 1; }
   /usr/bin/sudo /usr/bin/crontab -u "$OLD_USER" -l 2>&1 | /usr/bin/grep -q 'no crontab' || { echo "STOP: the old account still has a cron table. Nothing is proved; reply on the Desk."; exit 1; }
   echo "old account has no cron table: yes"
   R="$(/bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$R" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the old account runs a program: $R. Nothing is proved."; exit 1; }
   echo "old account runs nothing: yes"
   C="$(/usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NEWU="$NEW_USER" OLDU="$OLD_USER" NHOME="$HOME" PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')" /bin/zsh -f <<'CONTROLS'
   C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }
   C "I am neither of the owner's accounts" '[ "$(id -un)" != "$OLDU" ] && [ "$(id -un)" != "$NEWU" ]'
   C "the new admin's home exists" 'test -d "$NHOME"'
   C "the old account's home exists" 'test -d "$PH"'
   C "my author App key is readable" 'test -r "$HOME/.config/branchleft/branchleft-agent.pem"'
   C "the sudo rule admits the agents' runbook" '/usr/bin/sudo -n -u _branchleftrunbook /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9 -I -B /usr/local/libexec/branchleft-runbook/secret_run.py --entry bl-probe-none 2>&1 | /usr/bin/grep -q "^secret_run"'
   C "the managed settings file is in place" 'test -f "/Library/Application Support/ClaudeCode/managed-settings.json"'
   C "the installed hooks are in place" 'test -d /usr/local/libexec/branchleft-hooks'
   C "the guardrails package is in place" 'test -d /usr/local/libexec/branchleft-guardrails'
   CONTROLS
   )"
   echo "$C"
   echo "$C" | /usr/bin/awk '/^OK /{ok++} /^FAILED   the installed hooks are in place$/{h++} /^FAILED/{f++} END { exit !(ok == 7 && f == 1 && h == 1) }' || { echo "STOP: the agent account's checks are not 7 OK and the one expected FAILED. Nothing is proved; reply on the Desk with the lines."; exit 1; }
   echo "agent account checks: 7 OK and the one expected FAILED (the installed hooks line)"
   A="$(/usr/bin/stat -f '%Su:%Sg %Sp' /usr/local/libexec/branchleft-probes.zsh)"; D="$(/usr/bin/shasum -a 256 /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{print substr($1,1,16)}')"
   [ "$A" = "root:wheel -r--r--r--" ] && [ "$D" = "ac9d93ec79429b0e" ] || { echo "STOP: the test script is not root's, read-only, with the recorded digest. Nothing is proved."; exit 1; }
   echo "test script: root, read-only, recorded digest"
   LS="$(/usr/sbin/lsof -nP -iTCP -sTCP:LISTEN)" || { echo "STOP: the listener list could not be read. Nothing is proved."; exit 1; }
   echo "$LS" | /usr/bin/grep -q LISTEN || { echo "STOP: the listener list is empty; that is not a result. Nothing is proved."; exit 1; }
   P="$(echo "$LS" | /usr/bin/awk -v o="$OLD_USER" 'NR > 1 && ($3 == o || index($0, ":5432 ") || index($0, ":6379 ") || index($0, ":11434 ")) { print }')"
   [ -z "$P" ] || { echo "STOP: the old account or a service port listens: $P. Nothing is proved."; exit 1; }
   echo "no listener of the old account, and no service port"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   LY="$AH/.lima/ghrunner/lima.yaml"
   /usr/bin/sudo /bin/sh -c 'test -f "$1" && n="$(/usr/bin/grep -c "location:" "$1")" && [ "$n" = 0 ]' sh "$LY" || { echo "STOP: the virtual machine's configuration is not readable as root, or a folder of this Mac is shared into it. Nothing is proved."; exit 1; }
   echo "virtual machine: no folder of this Mac is shared into it"
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^no'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; NEW_USER="$(/usr/bin/id -un)"; norm OLD_USER; norm AGENT_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER; old_ok && agent_ok && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$HOME"; cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$PH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{ print } /^(REFUSED|REACHED)  /{ n++ } /^REFUSED  /{ r++ } !/^(REFUSED|REACHED)  /{ o++ } END { if (n == 29 && r == 29 && o == 0) { print "29 of 29 refused" } else { print "STOP: the probes did not all say REFUSED (" r " refused of " n " probe lines, " o " other lines). Do not go on."; exit 1 } }'; } || exit 1
   W="$(/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'find /Applications /Library /opt /usr/local /private/etc -xdev ! -type l 2>/dev/null | while IFS= read -r p; do test -w "$p" && echo "$p"; done | /usr/bin/sort')"
   [ -n "$W" ] || { echo "STOP: the writable list is empty; that is not a result. Nothing is proved."; exit 1; }
   B="$(/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c 'cat "$HOME/.branchleft-writable-baseline"' 2>/dev/null)"
   [ -n "$B" ] || { echo "STOP: the writable baseline from card N1 step 6 is missing. Nothing is proved."; exit 1; }
   BF="$(/usr/bin/mktemp)" && printf '%s\n' "$B" | /usr/bin/sort > "$BF" || exit 1
   NEWP="$(printf '%s\n' "$W" | /usr/bin/sort | /usr/bin/comm -13 "$BF" -)"
   /bin/rm -f "$BF"
   NC="$(printf '%s' "$NEWP" | /usr/bin/grep -c .)"
   echo "writable paths new since the baseline: $NC"
   [ "$NC" = 0 ] || { printf '%s\n' "$NEWP" | /usr/bin/head -5; echo "STOP: $NC path(s) became writable since the baseline. Nothing is proved; reply on the Desk with these lines."; exit 1; }
   echo "writable check: no new writable path"
   T="$(/usr/bin/mktemp)" && echo "PASS cutover stopped=$S boot=$B probes=29" > "$T" && /usr/bin/sudo /usr/bin/install -o root -g wheel -m 644 "$T" /var/db/branchleft-cards/cutover-result && echo "PASS: cutover-result written"
   )
   ```
   Good: `restarted after the stop: yes`, `old account has no cron table: yes`, `old account runs nothing: yes`, `agent account checks: 7 OK and the one expected FAILED (the installed hooks line)`, `test script: root, read-only, recorded digest`, `no listener of the old account, and no service port`, `virtual machine: no folder of this Mac is shared into it`, `29 of 29 refused`, `writable check: no new writable path`, then `PASS: cutover-result written`. Any `STOP:` line: nothing is proved, and the old result is gone; reply on the Desk with the line.

   Note for the reader: the agent account's checks run from this window; no shell of the agent account is opened. The line `the installed hooks are in place` is expected to say FAILED: it looks in a folder the guardrails package does not use, so it proves nothing about hooks.

5. [new admin account] Click the person icon in the menu bar, choose the agent account, type `macos / agent-account / login-password`, field `Password`, and wait a minute. Then choose the new admin account again and paste the block.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok || exit 1
   U="$(/usr/bin/id -u -- "$AGENT_USER")"
   /usr/bin/sudo /bin/launchctl print "gui/$U" >/dev/null 2>&1 || { echo "STOP: the agent account is not logged in. Log it in, then paste this block again."; exit 1; }
   echo "agent account is logged in"
   /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner' | /usr/bin/grep -q Running || { echo "STOP: the virtual machine is not Running. Reply on the Desk."; exit 1; }
   echo "virtual machine is Running"
   )
   ```
   Good: `agent account is logged in`, then `virtual machine is Running`. On the Runners page, `branchleft-agent-ghrunner` shows Idle; the old runner is removed after the agents' first green pull request, not on this card.

6. [Desk] Reply with the result line from step 4 (`PASS cutover stopped=TIME boot=TIME probes=29`) and the two lines of step 5.
   Good: the Desk shows the reply.

**Verify:** step 2 `PASS: the old account runs nothing; stop time kept`; step 4 writes the result line; step 5 `virtual machine is Running`.

**Minutes (hands-on):** step 1 two; step 2 three; step 3 two; step 4 two; step 5 two; step 6 one. Total about twelve.

---

## What the tests proved

The places that were open are now filled from the test run on macOS 15.8.3 (authoritative run 49143105684): the lock (N3 step 2, with its files kept), the drop folder's access rule (N1 step 3), Docker's install from the admin side (N1 step 4, with its first start a look in N1 step 8), and the writable check (N3 step 4, with its baseline taken in N1 step 6).

Not tested, and so claimed on no card: macOS 14.3.1, the owner's Mac's version (the test run's macOS 13 and 14 jobs never ran); the login window; a LaunchAgent after the lock; `at` after the lock; Docker's first start.

---

## More: what cannot be rehearsed on a test Mac, and why

- The first login window, Apple Account set-up screens, Siri, Screen Time and analytics (N1 step 5): a real login window and set-up screens are not on the test Mac.
- Chrome and Claude first-run sign-ins, and the email code (N1 step 9): the sign-in pages and the mail are outside the test Mac.
- Docker's install from the admin side (N1 step 4) and its first start (N1 step 8): the test Mac's Docker is a link, and the runner cannot start Docker.
- The restart and the start-up unlock (N3 step 3): a real restart with FileVault is not run on the test Mac.
- The Runners page, the token copy and the Idle check (N2 steps 1 and 3): GitHub's pages are outside the test Mac.
- The lock's login window, Lock Screen and LaunchAgent effects (N3 step 2): not on the test Mac; the lock's commands are rehearsed.
- The writable check's proof (N3 step 4, part C): the test run stops at the restart check before it; the baseline it compares with (N1 step 6) is rehearsed.
- The agent account's login and virtual machine (N3 step 5): a real login is not on the test Mac.
