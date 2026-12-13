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
| The virtual machine `ghrunner` and the CI preflight inside it | the preflight prints `ci_runner_preflight: ok` |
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

**Ask:** Set up the agent account's first login, its copies of Claude and Chrome, and Docker, in one sitting of about 19 minutes; any day before N3.
**Stops working:** nothing. The agents carry on in the old account meanwhile.
**Stop for the night:** after step 5 (Docker). Steps 6 and 7 can wait a day.
**Way back:** block N1.2's go-back (at the end of this card) removes the keys and the two copied apps from the agent account. Nothing in the old account changes.

0. [new admin account] Settle the administrator password first, on its own. Paste the command and press Return. When the line `Password:` is showing, type or paste `macos / owner-admin-account / login-password`, field `Password`.
   ```
   /usr/bin/sudo -v
   ```
   Good: nothing is printed and the prompt comes back.

1. [new admin account, Desk] Read the agents' "staged" card. It lists the drop folder's contents, the digest file and the agent account's name. Good: it says the drop folder is staged and has no key in it. Anything else: reply on the Desk and stop.

2. [new admin account] This is the only time the names are typed in the whole move. Type four names, each followed by Return, in this order: the old account's short name; its user number (the one card 1 step 7 printed); the agent account's short name; then this new admin account's short name. The block checks the names, checks that the agent account is not an administrator and has no program running, checks Docker's signature, and writes the four names once to `/var/db/branchleft-cards/accounts`. Every later block reads them from that file.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; read -r NEW_USER; norm OLD_USER; norm AGENT_USER; norm NEW_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER
   [ "$(/usr/bin/id -un)" = "$NEW_USER" ] && /usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -qx admin || { echo "STOP: this is not the new admin account. Nothing was changed."; exit 1; }
   old_ok && agent_ok || exit 1
   [ ! -e /var/db/branchleft-cards/accounts ] || { echo "STOP: the names are already kept. Nothing was changed; reply on the Desk."; exit 1; }
   A="$(/usr/bin/id -Gn -- "$AGENT_USER" | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/usr/bin/pgrep -u "$(/usr/bin/id -u -- "$AGENT_USER")" | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "agent account: admin groups $A, programs running $B"
   [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: the agent account is an administrator or has a program running. Nothing was changed."; exit 1; }
   /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' /Applications/Docker.app || { echo "STOP: Docker is not as its maker signed it. Nothing was changed."; exit 1; }
   echo "Docker is as its maker signed it"
   /usr/bin/sudo /bin/sh -c 'F=/var/db/branchleft-cards; /bin/mkdir -p "$F" && /bin/chmod 755 "$F" && printf "OLD_USER=%s\nOLD_UID=%s\nAGENT_USER=%s\nNEW_USER=%s\n" "$1" "$2" "$3" "$4" > "$F/accounts.tmp" && /usr/sbin/chown root:wheel "$F/accounts.tmp" && /bin/chmod 644 "$F/accounts.tmp" && /bin/mv "$F/accounts.tmp" "$F/accounts" && echo "names kept"' sh "$OLD_USER" "$OLD_UID" "$AGENT_USER" "$NEW_USER" || exit 1
   )
   ```
   Good: `agent account: admin groups 0, programs running 0`, then `Docker is as its maker signed it`, then `names kept`. Any `STOP:` line: nothing was changed; reply on the Desk with the line.

3. [new admin account] Copy the two App keys, and Claude and Chrome into the agent account's own Applications folder. This is a root block: the keys are copied from the old home, are never shown, and their digests are compared without being printed. Before anything is copied, the block checks that no file in the drop folder looks like a key, by name or by its text, and prints only the counts. The copies of Claude and Chrome are made from the new admin account's own apps, checked against their makers' signatures first, so they update themselves in the agent account. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok && { OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; /usr/bin/sudo /bin/sh -s "$OH" "$AH" "$AGENT_USER" <<'KEYS'
   OH="$1"; AH="$2"; AU="$3"; K="$OH/.config/branchleft"; D=/Users/Shared/branchleft-handover; G="$(/usr/bin/id -gn "$AU")"
   [ -d "$AH" ] && [ ! -L "$AH" ] || { echo "STOP: the agent account has no home folder. Nothing was copied."; exit 1; }
   [ -d "$D" ] && [ ! -L "$D" ] || { echo "STOP: the drop folder is missing or is a link. Nothing was copied."; exit 1; }
   N="$(/usr/bin/find "$D" -type f \( -name '*.pem' -o -name '*.key' -o -name '*.p12' -o -name 'id_*' -o -name '*.env' -o -name '*token*' -o -name '*secret*' \) | /usr/bin/wc -l | /usr/bin/tr -d ' ')"
   M="$(/usr/bin/grep -rl "PRIVATE KEY" "$D" | /usr/bin/wc -l | /usr/bin/tr -d ' ')"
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
   }
   ```
   Good: `drop folder: no key-like file`, `both keys copied; their digests match the originals`, `Claude copy is as its maker signed it`, `Chrome copy is as its maker signed it`. Nothing else is printed: no key, no digest. A `STOP:` line: read it, reply on the Desk, and do not go on. Nothing after the line was run.

   **OPEN (probe pending):** whether the access rule that lets the agent account read and delete in the drop folder can be removed from the folder once the agents have copied what they need, and how the agents show it. The block above does not change the drop folder at all; that question does not block this step.

4. [new admin account, then agent account] Click the person icon in the menu bar and choose the agent account. Type its password (`macos / agent-account / login-password`, field `Password`). In the set-up screens choose "Set Up Later" for the Apple Account and decline Siri, Screen Time and analytics.
   Good: an empty desktop; no Apple Account signed in; iCloud and iCloud Keychain off. If the set-up offers an Apple Account and you cannot choose "Set Up Later": STOP and reply on the Desk.

5. [agent account] Open Terminal. This checks the account is plain and empty of agent programs before anything else runs in it.
   ```
   /usr/bin/id -un; A="$(/usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/usr/bin/pgrep -u "$(/usr/bin/id -u)" -il 'claude|node|python|docker' | /usr/bin/wc -l | /usr/bin/tr -d ' ')"; echo "admin: $A  agent programs: $B"; [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: this account is an administrator or runs an agent program. Do nothing else."; false; }; /bin/ps -U "$(/usr/bin/id -u)" -o comm= | /usr/bin/grep -vE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/'; echo "end of list"
   ```
   Good: the first line is the agent account's short name; then `admin: 0  agent programs: 0`; then a list of programs that are not Apple's (the Mac makers' update agents may start at this first login; write their names on the Desk); then `end of list`.

6. [agent account] Check Claude and Chrome in your own Applications folder are as their makers signed them.
   ```
   /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "Q6L2SF6YDW"' "$HOME/Applications/Claude.app" && /usr/bin/codesign --verify --deep --strict -R='anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"' "$HOME/Applications/Google Chrome.app" && echo "both apps are as their makers signed them"
   ```
   Good: `both apps are as their makers signed them`. Any other output: STOP and reply on the Desk.

7. [agent account] Docker first run. This is the one time the admin password is typed in this account. Open Docker from Applications. Accept its terms, choose "Use advanced settings", set the command-line tools to "User", and untick "Allow the default Docker socket to be used". If Docker asks for an administrator, type the new admin account's short name and `macos / owner-admin-account / login-password`, field `Password`. Then run:
   ```
   /usr/local/bin/docker version --format '{{.Server.Version}}'
   ```
   Good: a version number. Then write on paper beside the desk: "admin password typed here once, card N1 step 7, and never again in this account". If the command is not found or errors after a minute: reply on the Desk; do not type the password again.
   **OPEN (probe pending):** whether Docker's first run can be done from the new admin account instead, so that no admin password is typed here at all. If the probe proves it, this step moves to the new admin account and this line is replaced. Until then, this is the one time.

8. [agent account] Claude sign-in. Open Claude from your own Applications folder and sign in to your claude.ai account. The emailed code is read in the new admin account's mail and typed here; nothing is copied between the two accounts.
   Good: Claude shows the signed-in screen. Then, in Claude, open the Code tab, choose the folder `branchLeft` in this account's home (or create it with the agents' instructions), and send the one line `reply with the word ready`.
   Good: Claude answers with the word `ready`. Anything else: reply on the Desk.

**Verify:** step 2 printed the names kept; step 3 printed the copy lines; step 5 printed `admin: 0  agent programs: 0`; step 6 printed its line; step 7 printed a version number; step 8 answered `ready`.

**Go back** (run from the new admin account; removes the keys and the two copies from the agent account and changes nothing else; the names file stays, so the names are not typed again):
```
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok && { AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; /usr/bin/sudo /bin/sh -c 'rm -f "$1/.config/branchleft/branchleft-agent.pem" "$1/.config/branchleft/branchleft-reviewer.pem" && rm -rf "$1/Applications/Claude.app" "$1/Applications/Google Chrome.app" && echo "N1 go-back done: keys and copies removed"' sh "$AH"; }
```
Good: `N1 go-back done: keys and copies removed`.

**Minutes (hands-on):** step 0 half a minute; step 1 one; step 2 two; step 3 three; step 4 three; step 5 one; step 6 one; step 7 four; step 8 three. Total about 19.

---

## Card N2: Account move, part 2: 2 of 3, register the new test runner

**Ask:** Register the new test runner with GitHub under its new name, and check it is running as a service; any time after the agents say the virtual machine and its preflight are ready, and before N3.
**Stops working:** nothing. The old runner stays online; both runners take jobs.
**Stop for the night:** anywhere.
**Way back:** on the Runners page of the workspace repository, open `branchleft-agent-ghrunner`, click Remove, then "Force remove this runner". Then the go-back block at the end of this card removes the service and its mark.

1. [new admin account, Chrome] Open `https://github.com/branchLeft/workspace/settings/actions/runners`, click "New self-hosted runner", and choose Linux and ARM64. Find the line under "Configure" that has `--token` and a long code after it. Leave that page open; do not copy the code yet.
   Good: the page shows the code. The code works for one hour and once.

2. [new admin account, Terminal, then Chrome] Paste the block and press Return. It reads the names from the names file, so you type nothing else. It then waits at a hidden prompt for the code. Only now go to Chrome, copy the code after `--token` (the long word only), come back to Terminal, paste it into the hidden prompt and press Return. The block then asks for the administrator password: `macos / owner-admin-account / login-password`, field `Password`. Type it by hand if the paste is refused.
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
   Good: the runner's lines end with `Runner successfully added`; then the service lines, with `active (running)`; then `pasteboard emptied`, then `PASS: runner added and its service is active`. Any `STOP:` line: nothing else is done; read it on the Desk.

3. [new admin account, Chrome] Reload the Runners page.
   Good: `branchleft-agent-ghrunner` is listed as Idle, with the labels `self-hosted`, `Linux` and `branchleft-workspace`; `branchleft-vm-ghrunner` is still listed and online, because the old runner is not removed yet.

**Verify:** step 2 printed `PASS`; step 3 shows Idle.

**Go back** (run from the new admin account; removes the service inside the virtual machine and the mark; the registration is removed on the Runners page as above):
```
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok && { /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "cd /home/lima/actions-runner && sudo ./svc.sh stop; sudo ./svc.sh uninstall"'; /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/n2-done && echo "N2 go-back done: service and mark removed; remove the registration on the Runners page"; }
```
Good: `N2 go-back done: service and mark removed; remove the registration on the Runners page`.

**Minutes (hands-on):** step 1 one and a half; step 2 about three; step 3 half a minute. Total about five.

---

## Card N3: Account move, part 2: 3 of 3, the cutover

**Ask:** Stop the old account's programs, move the wrapper's one sudo rule to the agent account, lock the old account, restart, and prove the result, in about 17 minutes of your time (the lock is OPEN and is counted in that estimate).
**Stops working:** from "close" (step 1) until the agent account is logged in again (step 8): agents do not run. The wrapper's entries from step 3 until the agent account is up. CI from the restart until step 8 (about six minutes: the virtual machine runs only while the agent account is logged in). Old transcripts cannot be resumed.
**Stop for the night:** after step 8 only. Before that, a STOP leaves the old account stopped but intact; the way back is at the end of each step.
**Way back:** each step says its own. The whole card's way back is: the wrapper's rule go-back (step 3), and the lock's go-back (step 5, OPEN) with a restart.
**Removal:** the old account is removed within three days of this card, by the removal cards, which say so. Until then it is locked and its files are kept.

1. [Desk] Read the lead's one-line "ready to close" card. It must say: all work pushed; `.worktrees: 0`; the bundle made; agents stopped. Answer "close". Wait for the lead's "closed" card.
   Good: the lead says `closed`. Anything else: do not go on.

2. [new admin account] Check that nothing is changed yet. This block changes nothing. It reads the names from the names file, checks that card N2 is done, that the screen in front is yours, that the old account has no worktrees left, and that its bundle is there.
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
   echo "bundle: $(/usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%Sm  %z bytes' -t '%Y-%m-%d %H:%M' "$OH/workspace-move.bundle")"
   echo "CHECKS PASSED: nothing has been changed"
   )
   ```
   Good: `left in .worktrees: 0`, a bundle line with a time and a size, and `CHECKS PASSED: nothing has been changed`. Any `STOP:` line: nothing has been changed; reply on the Desk; the lead fixes it and you start again at step 1.

3. [new admin account] Move the wrapper's one sudo rule to the agent account. The new rule is checked before it is installed, the old one is kept, and if the installed rule fails its check the old rule is put back inside the same root command. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   old_ok || exit 1
   agent_ok || exit 1
   T="$(/usr/bin/mktemp)" || exit 1
   /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook > "$T.in" || exit 1
   /usr/bin/sed "s/^$OLD_USER ALL = (_branchleftrunbook)/$AGENT_USER ALL = (_branchleftrunbook)/" "$T.in" > "$T" || exit 1
   /usr/sbin/visudo -c -f "$T" >/dev/null || { echo "STOP: the new rule fails its check. Nothing was installed."; exit 1; }
   /usr/bin/sudo /bin/sh -s "$T" <<'RULE'
   F=/etc/sudoers.d/branchleft-runbook
   B=/var/db/branchleft-cards/runbook-rule-before-cutover
   /bin/cp "$F" "$B" || exit 1
   /usr/bin/install -o root -g wheel -m 440 "$1" "$F" || exit 1
   if /usr/sbin/visudo -c >/dev/null; then echo "rule moved to the agent account"; exit 0; fi
   /bin/cp "$B" "$F" && /usr/sbin/visudo -c >/dev/null
   echo "STOP: the new rule failed the sudo check and the old rule is back. Nothing else changed; reply on the Desk."
   exit 1
   RULE
   /usr/bin/sudo -l -U "$AGENT_USER" | /usr/bin/grep -c _branchleftrunbook | /usr/bin/grep -qx 1 && echo "agent account holds the rule"
   )
   ```
   Good: `rule moved to the agent account`, then `agent account holds the rule`. Any `STOP:` line: the old rule is back; go on only after reply on the Desk.

   **Go back** (from the new admin account; swaps the names back):
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok && { T="$(/usr/bin/mktemp)" && /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook | /usr/bin/sed "s/^$AGENT_USER ALL = (_branchleftrunbook)/$OLD_USER ALL = (_branchleftrunbook)/" > "$T" && /usr/sbin/visudo -c -f "$T" && /usr/bin/sudo /bin/sh -c '/usr/bin/install -o root -g wheel -m 440 "$1" /etc/sudoers.d/branchleft-runbook && /usr/sbin/visudo -c' sh "$T"; }
   ```
   Good: `parsed OK` as the last line; the rule names the old account again.

4. [new admin account] Stop the old account's programs. Irreversible for any unsaved work in that account. The block reads the names from the names file, checks that the screen in front is yours, ends every program of the old account, and prints what, if anything, is still running. It writes the time it stopped only if nothing is left.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   old_ok || exit 1
   [ "$(/usr/bin/stat -f %Su /dev/console)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the screen in front belongs to another account. Nothing was ended."; exit 1; }
   /usr/bin/sudo -v || exit 1
   /usr/bin/sudo /usr/bin/pkill -KILL -u "$OLD_USER"
   /bin/sleep 3
   L="$(/usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$L"
   echo "$L" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the old account still runs the program on the LOOK line. Run this block again. Nothing is locked yet."; exit 1; }
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && /bin/date +%s > /var/db/branchleft-cards/cutover-stopped' || exit 1
   echo "PASS: the old account runs nothing; stop time kept"
   )
   ```
   Good: `nothing besides system helpers`, then `PASS: the old account runs nothing; stop time kept`. Any `LOOK` line: run this block again; if the line stays, reply on the Desk with it. Nothing is locked until the proof in step 7 passes.

5. [new admin account] **OPEN (probe pending): lock the old account.** The lock must make the old account impossible to log in to and unable to run a scheduled job, and it must not remove its files. This step has no command yet. Its block is written when the lock probe says which commands hold: removing the old account from the admin group, its login shell, its scheduled-job tables, and whether the login window can still take it by name. Until the probe is in, this card does not go past step 4.

6. [new admin account] Restart the Mac from the Apple menu. At the start-up screen choose the **new admin account** and type its password (`macos / owner-admin-account / login-password`, field `Password`). Log in to the new admin account only. Do not log in to the old account or the agent account.
   Good: the new admin account's desktop. If the screen does not offer the new admin account, or refuses its password, do not log in to any other account: reply on the Desk.

7. [new admin account] Prove the cutover, in one block. It reads the names from the names file and checks: the Mac restarted after the stop; the old account is out of the admin group and runs nothing; the agent account's controls hold; the probe file is root's, read-only and unchanged; no folder of this Mac is shared into the virtual machine; nothing from the old account listens and no service port is open; and the 29 probes all say `REFUSED`. It removes any old result first, so a PASS is never stale. It writes the one result line, `PASS cutover stopped=TIME boot=TIME probes=29`, only if every check passes, and nothing else writes it. If it asks for a password: `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   /usr/bin/sudo -v || exit 1
   /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/cutover-result
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   old_ok_stopped() { need OLD_USER OLD_UID || return 1; [ "$(/usr/bin/id -u -- "$OLD_USER")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$OLD_USER" admin 2>/dev/null | /usr/bin/grep -q '^no'; }
   old_ok_stopped || { echo "STOP: the old account is still an administrator, or its number changed. Nothing is proved."; exit 1; }
   agent_ok || exit 1
   S="$(/bin/cat /var/db/branchleft-cards/cutover-stopped 2>/dev/null)"
   B="$(/usr/sbin/sysctl -n kern.boottime | /usr/bin/awk -F'[ ,]+' '{print $4}')"
   [ -n "$S" ] && [ "$B" -gt "$S" ] 2>/dev/null || { echo "STOP: the Mac has not restarted since the stop in card N3 step 4. Nothing is proved."; exit 1; }
   echo "restarted after the stop: yes"
   [ "$(/usr/bin/stat -f %Su /dev/console)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the console belongs to another account. Nothing is proved."; exit 1; }
   R="$(/usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|usr\/bin|sbin|bin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$R" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the old account runs a program: $R. Nothing is proved."; exit 1; }
   echo "old account runs nothing: yes"
   C="$(/usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NEWU="$NEW_USER" OLDU="$OLD_USER" NHOME="$HOME" PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')" /bin/zsh -f <<'CONTROLS'
   C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }
   C "I am neither of the owner's accounts" '[ "$(id -un)" != "$OLDU" ] && [ "$(id -un)" != "$NEWU" ]'
   C "the new admin's home exists" 'test -d "$NHOME"'
   C "the present account's home exists" 'test -d "$PH"'
   C "my author App key is readable" 'test -r "$HOME/.config/branchleft/branchleft-agent.pem"'
   C "the wrapper rule admits the wrapper" '/usr/bin/sudo -n -u _branchleftrunbook /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9 -I -B /usr/local/libexec/branchleft-runbook/secret_run.py --entry bl-probe-none 2>&1 | /usr/bin/grep -q "^secret_run"'
   C "the managed settings file is in place" 'test -f "/Library/Application Support/ClaudeCode/managed-settings.json"'
   C "the installed hooks are in place" 'test -d /usr/local/libexec/branchleft-hooks'
   C "the guardrails package is in place" 'test -d /usr/local/libexec/branchleft-guardrails'
   CONTROLS
   )"
   echo "$C"
   echo "$C" | /usr/bin/awk '/^OK /{ok++} /^FAILED   the installed hooks are in place$/{h++} /^FAILED/{f++} END { exit !(ok == 7 && f == 1 && h == 1) }' || { echo "STOP: the controls are not 7 OK and the one expected FAILED. Nothing is proved; reply on the Desk with the lines."; exit 1; }
   echo "controls: 7 OK and the one expected FAILED (the installed hooks line)"
   A="$(/usr/bin/stat -f '%Su:%Sg %Sp' /usr/local/libexec/branchleft-probes.zsh)"; D="$(/usr/bin/shasum -a 256 /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{print substr($1,1,16)}')"
   [ "$A" = "root:wheel -r--r--r--" ] && [ "$D" = "ac9d93ec79429b0e" ] || { echo "STOP: the probe file is not root's, read-only, with the recorded digest. Nothing is proved."; exit 1; }
   echo "probe file: root, read-only, recorded digest"
   LS="$(/usr/sbin/lsof -nP -iTCP -sTCP:LISTEN)" || { echo "STOP: the listener list could not be read. Nothing is proved."; exit 1; }
   echo "$LS" | /usr/bin/grep -q LISTEN || { echo "STOP: the listener list is empty; that is not a result. Nothing is proved."; exit 1; }
   P="$(echo "$LS" | /usr/bin/awk -v o="$OLD_USER" 'NR > 1 && ($3 == o || index($0, ":5432 ") || index($0, ":6379 ") || index($0, ":11434 ")) { print }')"
   [ -z "$P" ] || { echo "STOP: the old account or a service port listens: $P. Nothing is proved."; exit 1; }
   echo "no listener of the old account, and no service port"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   LY="$AH/.lima/ghrunner/lima.yaml"
   /usr/bin/sudo /bin/sh -c 'test -f "$1" && n="$(/usr/bin/grep -c "location:" "$1")" && [ "$n" = 0 ]' sh "$LY" || { echo "STOP: the virtual machine's configuration is not readable as root, or a folder of this Mac is shared into it. Nothing is proved."; exit 1; }
   echo "virtual machine: no folder of this Mac is shared into it"
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^no'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read -r OLD_USER; read -r OLD_UID; read -r AGENT_USER; NEW_USER="$(/usr/bin/id -un)"; norm OLD_USER; norm AGENT_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER; old_ok && agent_ok && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$HOME"; cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$PH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{ print } /^(REFUSED|REACHED)  /{ n++ } /^REFUSED  /{ r++ } !/^(REFUSED|REACHED)  /{ o++ } END { if (n == 29 && r == 29 && o == 0) { print "PROBES: 29 REFUSED" } else { print "STOP: the probes did not all say REFUSED (" r " refused of " n " probe lines, " o " other lines). Do not go on."; exit 1 } }'; } || exit 1
   T="$(/usr/bin/mktemp)" && echo "PASS cutover stopped=$S boot=$B probes=29" > "$T" && /usr/bin/sudo /usr/bin/install -o root -g wheel -m 644 "$T" /var/db/branchleft-cards/cutover-result && echo "PASS: cutover-result written"
   )
   ```
   Good: `restarted after the stop: yes`, `old account runs nothing: yes`, `controls: 7 OK and the one expected FAILED (the installed hooks line)`, `probe file: root, read-only, recorded digest`, `no listener of the old account, and no service port`, `virtual machine: no folder of this Mac is shared into it`, `PROBES: 29 REFUSED`, then `PASS: cutover-result written` and the line `PASS cutover stopped=TIME boot=TIME probes=29`. Any `STOP:` line: nothing is proved, and the old result file is gone; reply on the Desk with it.

   **OPEN (probe pending): part C, the writable check on the programs folders.** Its command goes into this block, before the last line, when the probe says how to list writable files and what the clean Mac's baseline is. Until then this block must not be run: it would write the PASS without that part.

   Note for the reader: the controls run as the agent account from this window; no shell of the agent account is opened. The line `the installed hooks are in place` is expected to say FAILED: it looks in a folder the guardrails package does not use, so it proves nothing about hooks.

8. [new admin account] Log the agent account in, and check its virtual machine runs. Click the person icon in the menu bar, choose the agent account, type `macos / agent-account / login-password`, field `Password`, wait a minute, then choose the new admin account again. Then run:
   ```
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok && { /usr/bin/sudo /bin/launchctl print "user/$(/usr/bin/id -u -- "$AGENT_USER")" >/dev/null 2>&1 && echo "agent account is logged in" || { echo "STOP: the agent account is not logged in. Log it in, then run this again."; exit 1; }; /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner' | /usr/bin/grep -q Running && echo "virtual machine is Running" || { echo "STOP: the virtual machine is not Running. Reply on the Desk."; exit 1; }; }
   ```
   Good: `agent account is logged in`, then `virtual machine is Running`. On the Runners page, `branchleft-agent-ghrunner` shows Idle; the old runner is removed after the agents' first green pull request, not on this card.

9. [Desk] Reply with the result line from step 7 (`PASS cutover stopped=TIME boot=TIME probes=29`) and the two lines of step 8.
   Good: the Desk shows the reply.

**Verify:** step 2 `CHECKS PASSED`; step 3 `agent account holds the rule`; step 4 `PASS`; step 7 writes the result line; step 8 `virtual machine is Running`.

**Minutes (hands-on):** step 1 two; step 2 one and a half; step 3 one; step 4 one; step 6 two; step 7 two and a half; step 8 three; step 9 one. Total about fourteen, plus about three for the two OPEN steps (5 and the part C of 7), so about seventeen in all.

---

## OPEN: four places waiting for the probes

These four are marked on the cards and nowhere else. Each is filled from the probe file, `v7-probes.md` in the scratch folder, when it is there. Until then, the card that holds it does not go past the step.

1. **The lock (N3 step 5).** Which commands lock the old account so that a login by name and a scheduled job fail, with its files kept until removal.
2. **The drop folder (N1 step 3 and the agents' starting set).** Whether the access rule that lets the agent account read and delete in `/Users/Shared/branchleft-handover/` is kept on the folder after copies, and how the agents show it.
3. **Docker from the admin side (N1 step 7).** Whether Docker's first run can be done for the agent account from the new admin account, so that the admin password is never typed in the agent account. Default until proven: the one-time typing in N1 step 7.
4. **How to list writable files (N3 step 7, part C).** The command, and the baseline for a clean Mac, for the programs folders check. Part C is one more check inside the N3 step 7 proof block; until it is written, that block must not be run.

Also OPEN from the decisions and not a probe: N1 step 7's screen-control set-up (Screen Recording and Accessibility) is no longer in N1. It is an optional LATER card.

---

## More: what cannot be rehearsed on a test Mac, and why

- The first login window, Apple Account set-up screens, Siri, Screen Time and analytics (N1 step 4): a real login window and set-up screens are not on the test Mac.
- Chrome and Claude first-run sign-ins, and the email code (N1 step 8): the sign-in pages and the mail are outside the test Mac.
- Docker's first run and its terms (N1 step 7): Docker's own first screen and its administrator prompt are not reproduced.
- The restart and the start-up unlock (N3 step 6): a real restart with FileVault is not run on the test Mac.
- The Runners page, the token copy and the Idle check (N2 steps 1 and 3): GitHub's pages are outside the test Mac.
- The lock (N3 step 5, OPEN): not rehearsed until its block is written.
- The writable check (N3 step 7, part C, OPEN): not rehearsed until its block is written.
