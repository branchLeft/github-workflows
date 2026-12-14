# Account move, part 2: the cutover (cards N1, N2, N3)

Three cards, one afternoon for N2 and N3, and N1 any day before. Hands-on time for the three: about 31 minutes (N1 about 14, N2 about 4 and a half, N3 about 12). Waiting for the Mac, a restart or a login is not counted. Each card's Desk title is "Account move, part 2: N of 3", followed by its name.

**Words used on every card.** The *old account* is the macOS account the agents have used until now (an administrator; the present account). The *new admin account* is the one you work from. The *agent account* is the standard account Claude runs in, and it also runs the test runner's virtual machine. The *virtual machine* is the closed-off Linux computer inside the Mac where our checks run. A *bundle* is one repository's history copied into one file. The *cron table* is the list of jobs that start by themselves at set times. A *sudo rule* says which account may run which program as administrator. The *start-up screen* is the screen where the Mac asks which account to log in to after a restart. The *.worktrees* folder, in the old account's home, holds the agents' working copies.

**How to run a block.** Copy the whole grey block, paste it into Terminal in the account the step names, and press Return. Each block runs in its own subshell and stops at the first failure with one line that starts `STOP:`; a block that passes ends with a line that starts `PASS` or `DONE`. If the prompt shows `>` after you paste, the block was cut short: press Control-C and paste the whole block again. A block that asks for a password takes the Proton Pass entry the step names, field `Password`. Two entries look alike: `owner-admin-account` (the new admin account's) and `agent-account` (the agent account's). A prompt in one account never takes the other's.

**Rules on all three cards.** Nothing here runs a program from a repository. Every block calls only programs in `/usr/bin`, `/bin`, `/usr/sbin` and `/sbin` by their full path, plus `limactl` inside the agent account's virtual machine (N2 step 2 and N3 step 5). N3 step 4 also runs the Command Line Tools Python and two root-owned files in `/usr/local/libexec`, the wrapper script and the test script. Nothing copies a secret from one account into another by hand. The keys are copied by a root block in N1 and never shown. Never type the admin password in the agent account.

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

**Ask:** Set up the agent account's first login, its copies of Claude and Chrome, and Docker, in one sitting of about 14 minutes; any day before N3.
**Stops working:** nothing. The agents carry on in the old account meanwhile.
**Stop for the night:** after step 5. Steps 6 and 7 can wait a day.
**Way back:** the go-back at the end of this card removes the keys and the two copied apps from the agent account. The names file stays, so nothing is typed again. Nothing in the old account changes. Step 5's closing is not undone by the go-back: what was closed is listed in `/var/db/branchleft-cards/closed-folders`; to open one of those folders again, reply on the Desk. Docker's own helper program, its background service and its links in `/usr/local/bin` stay on the Mac after the go-back; Docker is not in the agent account.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run on a runner, not on a real Mac. They were not run on macOS 14.3.1, the owner's Mac's version. The test run used other folder names and stand-ins for the three apps (Docker, Claude and Chrome).

1. [new admin account] Paste the block and press Return. It writes the four names once, to `/var/db/branchleft-cards/accounts`, and every later step reads them from there. Nothing is typed. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`. To change a name, run `/usr/bin/sudo /bin/rm /var/db/branchleft-cards/accounts` and paste this step again.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; OLD_USER=__OLD_USER__; OLD_UID=__OLD_UID__; AGENT_USER=__AGENT_USER__; NEW_USER=__NEW_USER__; norm OLD_USER; norm AGENT_USER; norm NEW_USER; export OLD_USER OLD_UID AGENT_USER NEW_USER
   [ "$(/usr/bin/id -un)" = "$NEW_USER" ] && /usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -qx admin || { echo "STOP: this is not the new admin account. Nothing was changed."; exit 1; }
   old_ok && agent_ok || exit 1
   [ ! -e /var/db/branchleft-cards/accounts ] || { echo "STOP: the names are already kept. Nothing was changed."; exit 1; }
   A="$(/usr/bin/id -Gn -- "$AGENT_USER" | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/bin/ps -U "$(/usr/bin/id -u -- "$AGENT_USER")" -o comm= | /usr/bin/grep -cvE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/')"; echo "agent account: admin groups $A, programs running $B"
   [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: the agent account is an administrator or has a program running. Nothing was changed."; exit 1; }
   /usr/bin/codesign --verify --deep -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' /Applications/Docker.app || { echo "STOP: Docker is not as its maker signed it. Nothing was changed."; exit 1; }
   echo "Docker is as its maker signed it"
   /usr/bin/sudo /bin/sh -c 'F=/var/db/branchleft-cards; /bin/mkdir -p "$F" && /bin/chmod 755 "$F" && printf "OLD_USER=%s\nOLD_UID=%s\nAGENT_USER=%s\nNEW_USER=%s\n" "$1" "$2" "$3" "$4" > "$F/accounts.tmp" && /usr/sbin/chown root:wheel "$F/accounts.tmp" && /bin/chmod 644 "$F/accounts.tmp" && /bin/mv "$F/accounts.tmp" "$F/accounts" && echo "names kept"' sh "$OLD_USER" "$OLD_UID" "$AGENT_USER" "$NEW_USER" || exit 1
   )
   ```
   Good: `agent account: admin groups 0, programs running 0`, then `Docker is as its maker signed it`, then `names kept`. Any `STOP:` line: nothing was changed; reply on the Desk with the line.

2. [new admin account] Paste the block and press Return. It copies the two key files and the two apps into the agent account, and checks first that the drop folder holds no key; that scan reads plain-text files only. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
   OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   /usr/bin/sudo /bin/sh -s "$OH" "$AH" "$AGENT_USER" "$OLD_USER" <<'KEYS'
   OH="$1"; AH="$2"; AU="$3"; OU="$4"; K="$OH/.config/branchleft"; D=/Users/Shared/branchleft-handover; G="$(/usr/bin/id -gn "$AU")"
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
   for n in branchleft-agent.pem branchleft-reviewer.pem; do T2="$(/usr/bin/mktemp)" || exit 1; /usr/bin/sudo -u "$OU" /bin/cat -- "$K/$n" > "$T2" && [ -s "$T2" ] && /usr/bin/install -o "$AU" -g "$G" -m 600 "$T2" "$AH/.config/branchleft/$n" || { /bin/rm -f "$T2"; echo "STOP: a key could not be copied. Nothing else was copied."; exit 1; }; a="$(/usr/bin/shasum -a 256 "$T2" | /usr/bin/awk '{print $1}')"; /bin/rm -f "$T2"; b="$(/usr/bin/shasum -a 256 "$AH/.config/branchleft/$n" | /usr/bin/awk '{print $1}')"; [ -n "$a" ] && [ "$a" = "$b" ] || { echo "STOP: a key copy differs from its source. Nothing else was copied."; exit 1; }; done
   echo "both keys copied; their digests match the originals"
   for app in Claude Chrome; do case "$app" in Claude) SRC=/Applications/Claude.app; REQ=Q6L2SF6YDW; DST="$AH/Applications/Claude.app";; Chrome) SRC="/Applications/Google Chrome.app"; REQ=EQHXZ8M8AV; DST="$AH/Applications/Google Chrome.app";; esac; /usr/bin/codesign --verify --deep -R="anchor apple generic and certificate leaf[subject.OU] = \"$REQ\"" "$SRC" || { echo "STOP: $app is not as its maker signed it. Nothing else was copied."; exit 1; }; /bin/mkdir -p "$AH/Applications" && /usr/bin/ditto "$SRC" "$DST" && /usr/sbin/chown -R "$AU:$G" "$DST" || exit 1; /usr/bin/codesign --verify --deep -R="anchor apple generic and certificate leaf[subject.OU] = \"$REQ\"" "$DST" || { echo "STOP: the copy of $app is not as its maker signed it."; exit 1; }; echo "$app copy is as its maker signed it"; done
   KEYS
   )
   ```
   Good: `drop folder: no key-like file`, `both keys copied; their digests match the originals`, `Claude copy is as its maker signed it`, `Chrome copy is as its maker signed it`. Nothing else is printed: no key, no digest. A `STOP:` line: read it, reply on the Desk, and do not go on.

   The drop folder's access rule is proven on macOS 15.8.3: a folder with an access rule (made with `chmod +a`) that lets the agent account read, search and delete lets it read and delete everything in it, including files added later, and keeps a third account out. This block does not change the folder.

3. [new admin account] Paste the block and press Return. It installs Docker for the agent account, using Docker's own install program from this admin account. The block first checks that Docker is as its maker signed it, and runs the install program in the same step. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`, here and nowhere else. For a moment a program in the old account could swap Docker's installer before it runs; you may pause the agents first if you want to rule that out. Pasting the block accepts Docker's Subscription Service Agreement for the agent account, at https://www.docker.com/legal/docker-subscription-service-agreement/.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
   [ -x /Applications/Docker.app/Contents/MacOS/install ] || { echo "STOP: Docker's own install program is not in Docker.app. Nothing was installed."; exit 1; }
   /usr/bin/sudo -v || exit 1
   /usr/bin/sudo /bin/sh -c '/usr/bin/codesign --verify --deep -R="anchor apple generic and certificate leaf[subject.OU] = \"9BNSXJN65R\"" /Applications/Docker.app && exec /Applications/Docker.app/Contents/MacOS/install --accept-license --user="$1"' sh "$AGENT_USER" || { echo "STOP: Docker is not as its maker signed it, or its install program failed. Reply on the Desk with its last line."; exit 1; }
   /usr/bin/grep -qw -- "$AGENT_USER" /Library/LaunchDaemons/com.docker.socket.plist && ! /usr/bin/grep -qw -- "$OLD_USER" /Library/LaunchDaemons/com.docker.socket.plist || { echo "STOP: Docker is installed, but its helper file still names the old account, or does not name the agent account. Reply on the Desk with this line; the removal stops on it."; exit 1; }
   echo "PASS: Docker installed for the agent account"
   )
   ```
   Good: `PASS: Docker installed for the agent account`. Any `STOP:` line: reply on the Desk; the cutover does not wait for Docker.

4. [agent account] Click the person icon in the menu bar (or lock the screen and choose Switch User) and choose the agent account. Type its password, `macos / agent-account / login-password`, field `Password`. In the set-up screens choose "Set Up Later" for the Apple Account and decline Siri, Screen Time and analytics.
   Good: an empty desktop. If a set-up screen offers an Apple Account and you cannot choose "Set Up Later", STOP and reply on the Desk.

5. [new admin account] Click the person icon in the menu bar (or lock the screen and choose Switch User), choose the new admin account and type its password, `macos / owner-admin-account / login-password`, field `Password`. Open Terminal and paste the block. It first checks that the agent account is not an administrator and runs no program. Then it looks, once, for the program folders the agent account can change, under `/Applications`, `/Library`, `/opt`, `/usr/local` and `/private/etc`, and closes them to the other accounts: it takes the write right away from the group and everyone else, and removes any access entry that gives write to everyone, staff or the agent account. It changes nothing but those, one batch at a time. Before it closes anything, it adds to the list of what it is about to close in `/var/db/branchleft-cards/closed-folders`; it never replaces that list. It also keeps the baseline that the cutover checks against, as a root-owned file, `/var/db/branchleft-cards/writable-baseline`, with its digest beside it. On a normal Mac it takes about three minutes, longer with many programs; nothing prints meanwhile. A password prompt may come back once if the walk is long: type `macos / owner-admin-account / login-password` again, field `Password`. It prints the seconds it took. The go-back in card N1 does not open the closed folders again. If a program in the old account is refused an installation after this, this step is why: reply on the Desk.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
   cd /Users/Shared || exit 1
   export LC_ALL=C
   [ "$(/usr/bin/id -un)" = "$NEW_USER" ] && /usr/bin/id -Gn | /usr/bin/tr ' ' '\n' | /usr/bin/grep -qx admin || { echo "STOP: this is not the new admin account. Nothing was changed."; exit 1; }
   AU="$(/usr/bin/id -u -- "$AGENT_USER")"
   A="$(/usr/bin/id -Gn -- "$AGENT_USER" | /usr/bin/tr ' ' '\n' | /usr/bin/grep -cx admin)"; B="$(/bin/ps -U "$AU" -o comm= | /usr/bin/grep -cvE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/')"; echo "admin: $A  agent programs: $B"
   [ "$A" = 0 ] && [ "$B" = 0 ] || { echo "STOP: the agent account is an administrator or runs a program. Nothing was changed."; exit 1; }
   /bin/ps -U "$AU" -o comm= | /usr/bin/grep -vE '^/(System|usr/libexec|usr/sbin|usr/bin|sbin|bin)/'
   echo "end of list"
   echo "looking for folders that other accounts can change; about three minutes, longer with many programs; nothing prints meanwhile"
   BADW='^(/Applications/|/usr/local/(bin|sbin|lib|libexec)|/opt/homebrew|/Library/(LaunchDaemons|LaunchAgents|PrivilegedHelperTools|Application Support/ClaudeCode)|/private/etc)'
   /usr/bin/sudo -v || exit 1
   S0="$(/bin/date +%s)"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/writable-baseline /var/db/branchleft-cards/writable-baseline.sha256
   T="$(/usr/bin/mktemp -d)" || { echo "STOP: no temporary folder could be made. Nothing was changed."; exit 1; }
   FULL="$T/full"; LIST="$T/list"; ACLS="$T/acls"; REC="$T/record"; RELIST="$T/relist"; BASE="$T/baseline"; ERR="$T/err"
   /usr/bin/printf "" > "$REC"
   /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/find /Applications /Library /opt /usr/local /private/etc -xdev ! -type l -exec /bin/sh -c 'for p; do test -w "$p" && echo "$p"; done' sh {} + 2>/dev/null | /usr/bin/sort > "$FULL"
   S1="$(/bin/date +%s)"
   /usr/bin/grep -E "$BADW" "$FULL" > "$LIST"
   N0="$(/usr/bin/grep -c . "$LIST")"
   echo "walk: $((S1 - S0)) seconds; $(/usr/bin/grep -c . "$FULL") writable paths; $N0 in the program folders"
   /usr/bin/printf "" > "$RELIST"
   if [ "$N0" = 0 ]; then
   echo "nothing to close: no program folder is writable to the agent account"
   else
   /usr/bin/tr '\n' '\0' < "$LIST" | /usr/bin/xargs -0 -n 2000 /usr/bin/stat -f '%Sp %N' >> "$REC" 2>/dev/null
   /usr/bin/tr '\n' '\0' < "$LIST" | /usr/bin/xargs -0 -n 2000 /bin/ls -lde 2>/dev/null | /usr/bin/awk -v a="$AGENT_USER" 'function flush(   j) { for (j = m; j >= 1; j--) print ix[j] " " cur; m = 0 } /^[^ ]/ { flush(); cur = ""; if (match($0, /^[^ ]+ +[0-9]+ +[^ ]+ +[^ ]+ +[0-9]+ +[A-Za-z]+ +[0-9]+ +[0-9:]+ /)) cur = substr($0, RSTART + RLENGTH); next } /^ +[0-9]+: / && cur != "" { w = $2; if ((w == "everyone" || w == "group:everyone" || w == "staff" || w == "group:staff" || w == a || w == "user:" a) && $3 == "allow" && $0 ~ /(add_file|add_subdirectory|write|append|delete_child)/) { v = $1; sub(/:$/, "", v); ix[++m] = v } } END { flush() }' > "$ACLS"
   for x in ${(f)"$(/bin/cat "$ACLS")"}; do
   if [ -n "$x" ]; then
   i="${x%% *}"; p="${x#* }"
   echo "access entry $i removed: $p" >> "$REC"
   fi
   done
   /usr/bin/sudo /bin/sh -c '/bin/cat "$1" >> "$2" && /bin/chmod 644 "$2"' sh "$REC" /var/db/branchleft-cards/closed-folders || { echo "STOP: the list of what was closed could not be kept. Nothing was closed. Reply on the Desk with this line."; exit 1; }
   /usr/bin/tr '\n' '\0' < "$LIST" | /usr/bin/sudo /usr/bin/xargs -0 -n 2000 /bin/chmod go-w 2>"$ERR"
   for x in ${(f)"$(/bin/cat "$ACLS")"}; do
   if [ -n "$x" ]; then
   i="${x%% *}"; p="${x#* }"
   /usr/bin/sudo /bin/chmod -a# "$i" "$p" < /dev/null
   fi
   done
   /usr/bin/tr '\n' '\0' < "$LIST" | /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/xargs -0 -n 2000 /bin/sh -c 'for p; do test -w "$p" && echo "$p"; done' sh > "$RELIST" 2>/dev/null
   fi
   S2="$(/bin/date +%s)"
   R="$(/usr/bin/grep -c . "$RELIST")"
   if [ "$R" != 0 ]; then
   REFUSED=0
   for p in ${(f)"$(/bin/cat "$RELIST")"}; do
   O="$(/usr/bin/stat -f %Su -- "$p")"
   M="$(/usr/bin/stat -f %Sp -- "$p")"
   F="$(/usr/bin/stat -f %Sf -- "$p")"
   G="$(/bin/ls -lde -- "$p" | /usr/bin/grep -E '(add_file|add_subdirectory|write|append|delete_child)' | /usr/bin/grep -c allow)"
   if [ "$O" = "$AGENT_USER" ]; then
   echo "still writable, owned by the agent account: $p"
   elif [ "$G" != 0 ]; then
   echo "still writable through an access entry: $p"
   elif [ "$(echo "$F" | /usr/bin/grep -c -E 'uchg|schg')" != 0 ]; then
   echo "still writable, locked by a file flag (uchg or schg; chflags clears it): $p"
   elif [ "$(echo "$M" | /usr/bin/awk '{ if (substr($0, 6, 1) == "w" || substr($0, 9, 1) == "w") print "yes" }')" = yes ]; then
   echo "macOS refused the change to: $p"
   REFUSED=$((REFUSED + 1))
   else
   echo "still writable for another reason: $p $M"
   fi
   done
   /usr/bin/head -2 "$ERR"
   /bin/rm -rf "$T"
   echo "STOP: $R path(s) stay writable to the agent account. Folders listed above stay closed; no baseline was kept. If this block was stopped part way, paste it again: it is safe to repeat. Reply on the Desk with the lines above."
   [ "$REFUSED" = 0 ] || echo "STOP: macOS refused the change to the folders listed above. In System Settings, Privacy & Security, App Management, allow Terminal, then paste this block again."
   exit 1
   fi
   if [ "$N0" != 0 ]; then
   /usr/bin/awk '{ k = $0; if (match($0, /^\/Applications\/[^\/]*\.app/)) k = substr($0, 1, RLENGTH); else sub(/\/[^\/]*$/, "", k); n[k]++ } END { for (x in n) print "closed to other accounts: " x " (" n[x] " items)" }' "$LIST" | /usr/bin/sort
   echo "closing and checks: $((S2 - S1)) seconds for $N0 paths"
   echo "PASS: program folders closed to other accounts; the list is now empty"
   else
   echo "PASS: nothing to close; the list is empty"
   fi
   /usr/bin/comm -23 "$FULL" "$LIST" > "$BASE"
   /usr/bin/sudo /bin/sh -c 'F=/var/db/branchleft-cards; /usr/bin/install -o root -g wheel -m 644 "$1" "$F/writable-baseline" && /usr/bin/shasum -a 256 "$F/writable-baseline" | /usr/bin/cut -d " " -f 1 > "$F/writable-baseline.sha256.tmp" && /usr/sbin/chown root:wheel "$F/writable-baseline.sha256.tmp" && /bin/chmod 644 "$F/writable-baseline.sha256.tmp" && /bin/mv "$F/writable-baseline.sha256.tmp" "$F/writable-baseline.sha256"' sh "$BASE" || { echo "STOP: the baseline could not be kept. Reply on the Desk with this line."; exit 1; }
   echo "baseline kept: $(/usr/bin/grep -c . "$BASE") writable paths"
   /usr/bin/sudo -H -u "$AGENT_USER" /bin/mkdir -p "$AH/branchLeft" && echo "folder branchLeft ready"
   echo "seconds for the whole block: $(( $(/bin/date +%s) - S0 ))"
   /bin/rm -rf "$T"
   )
   ```
   Good: `admin: 0  agent programs: 0`, `end of list`, `looking for folders that other accounts can change; about three minutes, longer with many programs; nothing prints meanwhile`, a `walk:` line, one `closed to other accounts:` line for each app or folder with its count of items, `PASS: program folders closed to other accounts; the list is now empty`, `baseline kept: N writable paths`, `folder branchLeft ready`, and the seconds. A second run says `nothing to close` and changes no permission. Any `STOP:` line: nothing is switched and no baseline is kept; reply on the Desk with its lines.

6. [agent account] Open Docker from Applications and accept its terms. Wait up to three minutes. If Docker asks for an administrator, press Cancel and carry on: do not type the admin password here, and say on the Desk that Docker asked. Good: Docker's window says it is running. Not proven on a real Mac: whether Docker's first start asks for an administrator. Whatever it says, the cutover does not wait for Docker; if it has not started, say so on the Desk and carry on.

7. [agent account] Open Claude from your own Applications folder and sign in to your claude.ai account. The emailed code is read in the new admin account's mail and typed here; nothing is copied between the two accounts. Then in Claude, open the Code tab, choose the folder `branchLeft` in this account's home, and send the one line `reply with the word ready`.
   Good: Claude answers with the word `ready`. Anything else: reply on the Desk.

**Verify:** step 1 printed `names kept`; step 2 printed the copy lines; step 3 printed `PASS: Docker installed for the agent account`; step 5 printed `PASS: program folders closed to other accounts` (or `nothing to close`), then `baseline kept` and `folder branchLeft ready`; step 6 said whether Docker started; step 7 answered `ready`.

**Go back** (run from the new admin account; removes the keys and the two copies from the agent account and changes nothing else; the names file stays):
```
(
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && old_ok && agent_ok || exit 1
AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
/usr/bin/sudo /bin/sh -c '/bin/rm -f "$1/.config/branchleft/branchleft-agent.pem" "$1/.config/branchleft/branchleft-reviewer.pem" && /bin/rm -rf "$1/Applications/Claude.app" "$1/Applications/Google Chrome.app" && [ ! -e "$1/.config/branchleft/branchleft-agent.pem" ] && [ ! -e "$1/.config/branchleft/branchleft-reviewer.pem" ] && [ ! -e "$1/Applications/Claude.app" ] && [ ! -e "$1/Applications/Google Chrome.app" ] && echo "N1 go-back done: keys and copies removed"' sh "$AH"
)
```
Good: `N1 go-back done: keys and copies removed`.

**Minutes (hands-on):** step 1 one; step 2 two; step 3 two; step 4 two; step 5 two (one block; the closing takes about three minutes, not counted); step 6 two; step 7 three. Total about fourteen. Waiting, not counted: the closing (about three minutes) and Docker's first start (up to three minutes), plus the Apple set-up screens. The longest single wait is about three minutes.

---

## Card N2: Account move, part 2: 2 of 3, register the new test runner

**Ask:** Register the new test runner with GitHub under its new name, and check it runs as a service; any time after N1, and before N3.
**Stops working:** nothing. The old runner stays online; both runners take jobs.
**Stop for the night:** anywhere.
**Way back:** on the Runners page of the workspace repository, open `branchleft-agent-ghrunner`, click Remove, then "Force remove this runner". Then the go-back block at the end of this card stops the service and removes its mark.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run, not on a real Mac; GitHub's pages were not run. The test run used other folder names and stand-ins for the three apps (Docker, Claude and Chrome). Not tested on macOS 14.3.1.

1. [new admin account, Chrome] Open `https://github.com/branchLeft/workspace/settings/actions/runners`, click "New self-hosted runner", and choose Linux and ARM64. Find the line under "Configure" with `--token` and a long code. Leave the page open: the code is copied at step 2.

2. [new admin account, Terminal, then Chrome] Paste the block and press Return. It asks for the code: go to Chrome, copy the long word after `--token`, come back to Terminal and paste it at the hidden prompt. The code from GitHub works for one hour; if it took longer, get a new one from step 1. Then it asks for the admin password: `macos / owner-admin-account / login-password`, field `Password`.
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
   Good: `Runner successfully added`, then `active (running)`, then `pasteboard emptied`, then `PASS: runner added and its service is active`. The block also empties the pasteboard afterwards, so the code is not left there. Any `STOP:` line: nothing else is done; read it on the Desk.

**Go back** (from the new admin account; removes the service and its mark; the registration is removed on the Runners page as above):
```
(
need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok || exit 1
   cd /Users/Shared || exit 1
/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" shell ghrunner /bin/bash -c "cd /home/lima/actions-runner && sudo ./svc.sh stop; sudo ./svc.sh uninstall"'
/usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/n2-done && echo "N2 go-back done: service and mark removed; remove the registration on the Runners page"
)
```
Good: `N2 go-back done: service and mark removed; remove the registration on the Runners page`.

**Minutes (hands-on):** step 1 one and a half; step 2 about three. Total about four and a half. Waiting, not counted: about two to three minutes for the runner to register and its service to start.

---

## Card N3: Account move, part 2: 3 of 3, the cutover

**Ask:** Lock the old account, move its sudo rule to the agent account, stop its programs, restart, and prove the result, in about twelve minutes of your time.
**Stops working:** from "close" (step 1) until the agent account is logged in again (step 5): agents do not run. CI from step 2, when the old account's programs end, until step 5 (about six minutes after the restart, while the agent account's virtual machine starts).
**Stop for the night:** only after step 5 is done. A STOP is not a place to leave it: either finish the card, or run the go-back.
**Removal:** the old account is removed within three days of this card, by the removal cards, which say so. Until then it is locked and its files are kept. If step 4 stops on the old account's lock (its shell, its disabled state, its sudo rule or a waiting job), the old account is removed the same day, and the removal cards say so.
**Tested:** the commands on this card were run on macOS 15.8.3 in a test run, not on a real Mac. The test run used other folder names and stand-ins for the three apps (Docker, Claude and Chrome). Not tested on macOS 14.3.1; a restart, a login window and a LaunchAgent after the lock were not tested.

**If a line starts with STOP, or anything looks different:** nothing gets worse by waiting. Copy the line, switch to the agent account, open Claude (you tested it in N1 step 7), paste the line and say which step you are at. If Claude does not open there, run the go-back in N3 step 2 and log in to the old account: the agents work there as before.

1. [Desk] Read the lead's one-line "ready to close" card. It must say: all work pushed; `.worktrees: 0`; the bundle made; agents stopped. Answer "close". Wait for the lead's "closed" card.
   Good: the lead says `closed`. Anything else: do not go on.

2. [new admin account] Before you paste: save your work in the old account first; anything unsaved is lost. Then switch to the old account and choose Log Out from the Apple menu. If macOS says something is not saved, choose Cancel, save it, and log out again. Then switch back to this account and paste the block and press Return. It checks first and changes nothing if a check fails. Then it saves the old account's cron table, moves the sudo rule to the agent account, locks the old account, ends its programs and writes the stop time. You type the old account's password once, at its lock screen, to log it out; nothing else of the old account is typed. The admin password is typed once, if it asks: `macos / owner-admin-account / login-password`, field `Password`. Each STOP line says what has been done and what has not.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   old_ok || exit 1
   agent_ok || exit 1
   [ -f /var/db/branchleft-cards/n2-done ] || { echo "STOP: card N2 is not done. Nothing was changed."; exit 1; }
   [ "$(/usr/bin/stat -f %Su /dev/console)" = "$(/usr/bin/id -un)" ] || { echo "STOP: the screen in front belongs to another account. Nothing was changed."; exit 1; }
   for p in Finder Dock; do /usr/bin/pgrep -u "$OLD_UID" -x "$p" >/dev/null; c=$?; [ "$c" = 0 ] && { echo "STOP: the old account is still signed in. Switch to it, choose Log Out from the Apple menu, come back and paste this block again. Nothing was changed."; exit 1; }; [ "$c" = 1 ] || { echo "STOP: the sign-in check could not be read. Nothing was changed."; exit 1; }; done
   echo "old account is signed out"
   /usr/sbin/sysadminctl -secureTokenStatus "$NEW_USER" 2>&1 | /usr/bin/grep -q 'Secure token is ENABLED' || { echo "STOP: the new admin account has no Secure Token, so the start-up screen may not offer it after the restart. Nothing was changed."; exit 1; }
   G="$(/usr/bin/dscl . -read "/Users/$NEW_USER" GeneratedUID | /usr/bin/awk '{print $2}')"
   [ -n "$G" ] && /usr/sbin/diskutil apfs listUsers / | /usr/bin/awk -v g="$G" 'index($0, g) { f = 1; next } f && /^\|? *$/ { f = 0 } f && /Volume Owner: Yes/ { ok = 1 } END { exit !ok }' || { echo "STOP: the new admin account is not a Volume Owner on the disk's unlock list. Nothing was changed."; exit 1; }
   echo "new admin account: Secure Token and Volume Owner"
   /usr/bin/sudo -v || exit 1
   AHP="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   for k in branchleft-agent.pem branchleft-reviewer.pem; do [ "$(/usr/bin/sudo /usr/bin/stat -f '%HT %Su' "$AHP/.config/branchleft/$k" 2>/dev/null)" = "Regular File $AGENT_USER" ] || { echo "STOP: card N1 is not done: a key is missing in the agent account. Nothing was changed."; exit 1; }; done
   echo "both keys are in the agent account"
   OH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   WL="$(/usr/bin/sudo -u "$OLD_USER" /bin/ls -A "$OH/.worktrees" 2>&1)"
   case "$WL" in *"No such file"*|"") W=0;; *) W="$(echo "$WL" | /usr/bin/wc -l | /usr/bin/tr -d ' ')";; esac
   echo "left in .worktrees: $W"
   [ "$W" = 0 ] || { echo "STOP: a worktree, or a .DS_Store file that Finder wrote, is still in the old account's .worktrees folder. Nothing was changed. The lead pushes or discards any worktree and the agents post again; delete a .DS_Store file yourself and paste this block again."; exit 1; }
   BS="$(/usr/bin/sudo -u "$OLD_USER" /usr/bin/stat -f '%z' "$OH/workspace-move.bundle" 2>/dev/null)"
   [ -n "$BS" ] && [ "$BS" -gt 0 ] 2>/dev/null || { echo "STOP: the bundle is missing or empty. Nothing was changed."; exit 1; }
   echo "CHECKS PASSED: nothing has been changed yet"
   T="$(/usr/bin/mktemp)" || { echo "STOP: no temporary file could be made. Nothing was changed."; exit 1; }
   trap '/bin/rm -f "$T" "$T.in"' EXIT
   /usr/bin/sudo /bin/cat /etc/sudoers.d/branchleft-runbook > "$T.in" || { echo "STOP: the sudo rule file could not be read. Nothing was changed."; exit 1; }
   /usr/bin/sed "s/^$OLD_USER ALL = (_branchleftrunbook)/$AGENT_USER ALL = (_branchleftrunbook)/" "$T.in" > "$T" || { echo "STOP: the new sudo rule could not be made. Nothing was changed."; exit 1; }
   /usr/sbin/visudo -c -f "$T" >/dev/null || { echo "STOP: the new sudo rule fails its check. Nothing was changed."; exit 1; }
   /usr/bin/sudo /bin/sh -s "$T" "$OLD_USER" "$AGENT_USER" <<'RULE' || { echo "STOP: the sudo rule was not moved and the old rule is in place. Nothing else was changed; ask Claude in the agent account."; exit 1; }
   F=/etc/sudoers.d/branchleft-runbook
   B=/var/db/branchleft-cards/runbook-rule-before-cutover
   if /usr/bin/grep -q "^$3 ALL = (_branchleftrunbook)" "$F" && ! /usr/bin/grep -q "^$2 ALL = (_branchleftrunbook)" "$F"; then echo "rule already on the agent account"; exit 0; fi
   /usr/bin/grep -q "^$2 ALL = (_branchleftrunbook)" "$F" || exit 1
   /bin/cp -p "$F" "$B" || exit 1
   /usr/bin/install -o root -g wheel -m 440 "$1" "$F.new" || { /bin/rm -f "$F.new"; exit 1; }
   if /usr/sbin/visudo -c -f "$F.new" >/dev/null && /bin/mv -f "$F.new" "$F" && /usr/sbin/visudo -c >/dev/null; then echo "rule moved to the agent account"; exit 0; fi
   /bin/rm -f "$F.new"
   /bin/cp -p "$B" "$F.new" && /bin/mv -f "$F.new" "$F"; /bin/rm -f "$F.new"
   /usr/sbin/visudo -c >/dev/null
   exit 1
   RULE
   [ "$(/usr/bin/sudo -l -U "$AGENT_USER" | /usr/bin/grep -c '^ *(_branchleftrunbook)')" = 1 ] && [ "$(/usr/bin/sudo -l -U "$OLD_USER" | /usr/bin/grep -c '^ *(_branchleftrunbook)')" = 0 ] && echo "agent account holds the rule; the old account does not" || { echo "STOP: the rule is not on the agent account alone. The lock has not been done; the go-back below puts the old rule back. Ask Claude in the agent account."; exit 1; }
   /bin/rm -f "$T" "$T.in"
   /usr/bin/sudo /usr/sbin/dseditgroup -o edit -d "$OLD_USER" -t user admin || { echo "STOP: the rule is moved; the old account could not be taken out of the admin group. Nothing else was locked; ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /usr/bin/dscl . -create "/Users/$OLD_USER" UserShell /usr/bin/false || { echo "STOP: the rule is moved and the old account is out of the admin group; its shell could not be changed. Ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -disableuser || { echo "STOP: the rule is moved; the old account could not be disabled. Ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /bin/sh -c 'umask 077; /usr/bin/crontab -u "$1" -l > /var/db/branchleft-cards/old-crontab 2>/dev/null; /usr/sbin/chown root:wheel /var/db/branchleft-cards/old-crontab; /bin/chmod 600 /var/db/branchleft-cards/old-crontab' sh "$OLD_USER" || { echo "STOP: the rule is moved and the old account is locked, but its cron table could not be saved, so nothing was removed from it. Ask Claude in the agent account."; exit 1; }
   echo "old account's cron table kept"
   /usr/bin/sudo /usr/bin/crontab -u "$OLD_USER" -r 2>/dev/null; /usr/bin/sudo /bin/rm -f "/var/at/tabs/$OLD_USER"
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -getpolicy 2>&1 | /usr/bin/grep -q 'disabled' || { echo "STOP: the rule is moved, the old account is out of the admin group and has no shell, but it is not shown as disabled. Ask Claude in the agent account."; exit 1; }
   echo "old account is locked; its files are kept"
   /usr/bin/sudo /bin/sh -c '/bin/mkdir -p /var/db/branchleft-cards && /bin/date +%s > /var/db/branchleft-cards/cutover-stopped' || { echo "STOP: the account is locked but the stop time could not be kept. Run the go-back, then this block again."; exit 1; }
   /usr/bin/sudo /usr/bin/pkill -KILL -u "$OLD_USER"
   /bin/sleep 3
   L="$(/usr/bin/sudo /bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|sbin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$L"
   echo "$L" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the rule is moved, the account is locked and the stop time is kept, but it still runs the program on the LOOK line. Restart the Mac now (step 3); step 4 checks again. Ask Claude in the agent account with that line if step 4 stops."; exit 1; }
   echo "PASS: the old account runs nothing; stop time kept"
   )
   ```
   Good: `old account is signed out`, `new admin account: Secure Token and Volume Owner`, `both keys are in the agent account`, `CHECKS PASSED`, `old account's cron table kept`, `rule moved to the agent account`, `agent account holds the rule; the old account does not`, `old account is locked; its files are kept`, `nothing besides system helpers`, then `PASS: the old account runs nothing; stop time kept`. Any `STOP:` line: read what it says was done; the go-back below undoes the rule and the lock.

   **Go back** (from the new admin account; undoes the rule, the lock and the removed cron table; the old account can sign in and administer again, and the programs that were ended are not started again):
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file || exit 1
   need OLD_USER OLD_UID || exit 1
   [ "$(/usr/bin/id -u -- "$OLD_USER")" = "$OLD_UID" ] || { echo "STOP: the old account's number changed. Nothing was changed."; exit 1; }
   /usr/bin/sudo /bin/sh -c 'B=/var/db/branchleft-cards/runbook-rule-before-cutover; F=/etc/sudoers.d/branchleft-runbook; [ -f "$B" ] || exit 1; /bin/cp -p "$B" "$F.new" && /bin/mv -f "$F.new" "$F" && /usr/sbin/visudo -c >/dev/null' || { echo "STOP: the saved sudo rule could not be put back. Nothing else was changed; ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -enableuser || { echo "STOP: the rule is back; the old account could not be enabled. Ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /usr/bin/dscl . -create "/Users/$OLD_USER" UserShell /bin/zsh || { echo "STOP: the rule is back and the account is enabled; its shell could not be restored. Ask Claude in the agent account."; exit 1; }
   /usr/sbin/dseditgroup -o checkmember -m "$OLD_USER" admin 2>/dev/null | /usr/bin/grep -q '^yes' || /usr/bin/sudo /usr/sbin/dseditgroup -o edit -a "$OLD_USER" -t user admin || { echo "STOP: the rule is back and the account is enabled; it could not be put back in the admin group. Ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /bin/sh -c 'if [ -s "$1" ]; then /usr/bin/crontab -u "$2" "$1"; fi' sh /var/db/branchleft-cards/old-crontab "$OLD_USER" || { echo "STOP: the rule and the account are back, but the saved cron table could not be put back. Ask Claude in the agent account."; exit 1; }
   /usr/bin/sudo /bin/rm -f /var/db/branchleft-cards/cutover-stopped /var/db/branchleft-cards/cutover-result
   echo "N3 go-back done: rule and lock undone; the old account's programs are not brought back"
   )
   ```
   Good: `N3 go-back done: rule and lock undone; the old account's programs are not brought back`.

3. [new admin account] Restart the Mac from the Apple menu. If a window says other users are logged in, click Restart. At the start-up screen choose the **new admin account** and type its password, `macos / owner-admin-account / login-password`, field `Password`. That is the password you typed a few minutes ago to switch back to this account, so it is known to work, and step 2 checked that this account can unlock the disk. Log in to the new admin account only. If the password is refused, check Caps Lock (the password field shows a Caps Lock symbol in the corner of the login window when it is on) and check that the keyboard is set to the right language. Apple's help says a reset message can appear after up to three tries; if none appears, restart the Mac and try again. If the reset appears, it asks for your Apple Account email or phone number and its password, and may ask for a verification code sent to your other devices. Apple's page is [If you forgot your Mac login password](https://support.apple.com/en-us/102633). On your phone, Claude at claude.ai can help you through this.
   Good: the new admin account's desktop. If this account is not shown at all, restart once and look again; if it is still not there, stop here and ask Claude on your phone.

4. [new admin account] Paste the block and press Return. It proves the cutover in one run: that the Mac restarted after the stop, that the old account is out of the admin group, locked (no shell, disabled, no sudo rule, no waiting job) and runs nothing, that its cron table is empty, that the agent account's checks hold, that no folder of this Mac is shared into the virtual machine, and that the 29 checks of the test script all refuse. "29 of 29" proves the files and their rights; the agent account's own sign-ins are covered by the agents' settings check. Good looks like the lines listed after the block, ending in `PASS cutover`. All eight agent-account checks say OK. The last of them, "the guard on commands the agents run is installed", shows that the guard's two files are in place, root's, and not writable by others, and that the managed settings file names their folder. The last part searches the whole of the program folders and prints nothing for up to five minutes. Do not press anything. Control-C stops it safely, before anything is written, and you can paste it again. It writes the result line only if every check passes. If it asks for a password, type `macos / owner-admin-account / login-password`, field `Password`.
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
   /usr/bin/sudo /usr/bin/crontab -u "$OLD_USER" -l 2>&1 | /usr/bin/grep -q 'no crontab' || { echo "STOP: the old account still has a cron table. Nothing is proved; ask Claude in the agent account."; exit 1; }
   echo "old account has no cron table: yes"
   S2="$(/usr/bin/sudo /usr/bin/pwpolicy -u "$OLD_USER" -getpolicy 2>&1)"; U="$(/usr/bin/sudo /usr/bin/dscl . -read "/Users/$OLD_USER" UserShell | /usr/bin/awk '{print $2}')"
   [ "$U" = /usr/bin/false ] || { echo "STOP: the old account's shell is not /usr/bin/false. Nothing is proved."; exit 1; }
   echo "$S2" | /usr/bin/grep -q 'disabled' || { echo "STOP: the old account is not shown as disabled. Nothing is proved."; exit 1; }
   /usr/bin/sudo -l -U "$OLD_USER" 2>&1 | /usr/bin/grep -q 'not allowed to run sudo' || { echo "STOP: the old account still has a sudo rule. Nothing is proved."; exit 1; }
   if /usr/bin/sudo /bin/ls /var/at/jobs 2>/dev/null | /usr/bin/grep -q .; then echo "STOP: a job waits in /var/at/jobs. Nothing is proved."; exit 1; fi
   echo "old account: locked, no shell, no sudo rule, no waiting job"
   [ "$(/bin/ps -ax -o pid= | /usr/bin/wc -l | /usr/bin/tr -d ' ')" -gt 50 ] || { echo "STOP: the program list could not be read. Nothing is proved."; exit 1; }
   R="$(/bin/ps -U "$OLD_USER" -o pid=,comm= | /usr/bin/awk '{ sub(/^ +/, ""); sub(/^[0-9]+ +/, ""); p = $0; n = p; sub(/.*\//, "", n); s = (p ~ /^\/(System|usr\/libexec|usr\/sbin|sbin|Library\/Apple)\//); if (n ~ /^(sh|bash|zsh|dash|ksh|csh|tcsh|fish|perl|ruby|osascript|node)$/ || n ~ /^(python|perl|ruby|node)/) s = 0; if (!s && !(p in seen)) { seen[p] = 1; print "LOOK " (n == "" ? "(no name)" : n) " " (p == "" ? "(no readable path)" : p); bad = 1 } } END { if (!bad) print "nothing besides system helpers" }')"
   echo "$R" | /usr/bin/grep -qx 'nothing besides system helpers' || { echo "STOP: the old account runs a program: $R. Nothing is proved."; exit 1; }
   echo "old account runs nothing: yes"
   C="$(/usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NEWU="$NEW_USER" OLDU="$OLD_USER" NHOME="$HOME" PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')" /bin/zsh -f <<'CONTROLS'
   C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }
   C "I am neither of the owner's accounts" '[ "$(id -un)" != "$OLDU" ] && [ "$(id -un)" != "$NEWU" ]'
   C "the new admin's home exists" 'test -d "$NHOME"'
   C "the old account's home exists" 'test -d "$PH"'
   C "my author and reviewer App keys are readable" 'test -r "$HOME/.config/branchleft/branchleft-agent.pem" && test -r "$HOME/.config/branchleft/branchleft-reviewer.pem"'
   C "the sudo rule admits the agents' runbook" '/usr/bin/sudo -n -u _branchleftrunbook /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9 -I -B /usr/local/libexec/branchleft-runbook/secret_run.py --entry bl-probe-none 2>&1 | /usr/bin/grep -q "^secret_run"'
   C "the managed settings file is in place" 'test -f "/Library/Application Support/ClaudeCode/managed-settings.json"'
   C "the guard on commands the agents run is installed" 'G=/usr/local/libexec/branchleft-guardrails; [ "$(/usr/bin/stat -f %HT "$G/commit.txt")" = "Regular File" ] && [ "$(/usr/bin/stat -f %Su "$G/commit.txt")" = root ] && [ "$(/usr/bin/stat -f %HT "$G/tripwire.py")" = "Regular File" ] && [ "$(/usr/bin/stat -f %Su "$G/tripwire.py")" = root ] && [ -r "$G/commit.txt" ] && [ -r "$G/tripwire.py" ] && [ -z "$(/usr/bin/find "$G/commit.txt" "$G/tripwire.py" -perm -002 -print)" ] && /usr/bin/grep -q branchleft-guardrails "/Library/Application Support/ClaudeCode/managed-settings.json"'
   C "the guardrails package is in place" 'test -d /usr/local/libexec/branchleft-guardrails'
   CONTROLS
   )"
   echo "$C"
   echo "$C" | /usr/bin/awk '/^OK /{ok++} /^FAILED/{f++} END { exit !(ok == 8 && f == 0) }' || { echo "STOP: the agent account's checks are not 8 OK. Nothing is proved; ask Claude in the agent account with the lines."; exit 1; }
   echo "agent account checks: 8 OK"
   A="$(/usr/bin/stat -f '%Su:%Sg %Sp' /usr/local/libexec/branchleft-probes.zsh)"; D="$(/usr/bin/shasum -a 256 /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{print substr($1,1,16)}')"
   [ "$A" = "root:wheel -r--r--r--" ] && [ "$D" = "ac9d93ec79429b0e" ] || { echo "STOP: the test script is not root's, read-only, with the recorded digest. Nothing is proved."; exit 1; }
   echo "test script: root, read-only, recorded digest"
   LS="$(/usr/bin/sudo /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN)" || { echo "STOP: the listener list could not be read. Nothing is proved."; exit 1; }
   echo "$LS" | /usr/bin/grep -q LISTEN || { echo "STOP: the listener list is empty; that is not a result. Nothing is proved."; exit 1; }
   P="$(echo "$LS" | /usr/bin/awk -v o="$OLD_USER" 'NR > 1 && ($3 == o || index($0, ":5432 ") || index($0, ":6379 ") || index($0, ":11434 ")) { print }')"
   [ -z "$P" ] || { echo "STOP: the old account or a service port listens: $P. Nothing is proved."; exit 1; }
   echo "no listener of the old account, and no service port"
   AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"
   VMY="$(/usr/bin/sudo /bin/cat "$AH/.lima/ghrunner/lima.yaml")" && [ -n "$VMY" ] && printf '%s\n' "$VMY" | /usr/bin/grep -q '^mounts:' && printf '%s\n' "$VMY" | /usr/bin/awk '/^mounts:/ { m = 1; next } m && /^[A-Za-z]/ { m = 0 } m && /location:/ { n++ } END { exit (n > 0) }' && /usr/bin/sudo /bin/sh -c '[ ! -e "$1/override.yaml" ] && [ ! -e "$1/default.yaml" ]' sh "$AH/.lima/_config" || { echo "STOP: the virtual machine's configuration is not readable as root, has no mounts line, or shares a folder of this Mac with it. Nothing is proved."; exit 1; }
   echo "virtual machine: no folder of this Mac is shared into it"
   agent_ok && { PH="$(/usr/bin/dscl . -read "/Users/$OLD_USER" NFSHomeDirectory | /usr/bin/awk '{print $2}')"; NH="$HOME"; cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/env -i HOME="/Users/$AGENT_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin NH="$NH" PH="$PH" PU="$OLD_USER" /bin/zsh -f /usr/local/libexec/branchleft-probes.zsh | /usr/bin/awk '{ print } /^(REFUSED|REACHED)  /{ n++ } /^REFUSED  /{ r++ } !/^(REFUSED|REACHED)  /{ o++ } END { if (n == 29 && r == 29 && o == 0) { print "29 of 29 refused" } else { print "STOP: the probes did not all say REFUSED (" r+0 " refused of " n+0 " probe lines, " o+0 " other lines). Do not go on."; exit 1 } }'; } || exit 1
   W="$(/usr/bin/sudo -H -u "$AGENT_USER" /usr/bin/find /Applications /Library /opt /usr/local /private/etc -xdev ! -type l -exec /bin/sh -c 'for p; do test -w "$p" && echo "$p"; done' sh {} + 2>/dev/null | /usr/bin/sort)"
   [ -n "$W" ] || { echo "STOP: the writable list is empty; that is not a result. Nothing is proved."; exit 1; }
   BADW="$(printf '%s\n' "$W" | /usr/bin/grep -E '^(/Applications/|/usr/local/(bin|sbin|lib|libexec)|/opt/homebrew|/Library/(LaunchDaemons|LaunchAgents|PrivilegedHelperTools|Application Support/ClaudeCode)|/private/etc)')"
   [ -z "$BADW" ] || { printf '%s\n' "$BADW" | /usr/bin/head -5; echo "STOP: the agent account can write where programs are kept. Nothing is proved; ask Claude in the agent account with these lines."; exit 1; }
   echo "writable check: nothing under the program folders"
   BLF=/var/db/branchleft-cards/writable-baseline
   [ "$(/usr/bin/stat -f '%Su %Sp' "$BLF" 2>/dev/null)" = "root -rw-r--r--" ] && [ "$(/usr/bin/shasum -a 256 "$BLF" | /usr/bin/cut -d ' ' -f 1)" = "$(/bin/cat /var/db/branchleft-cards/writable-baseline.sha256)" ] || { echo "STOP: the writable baseline is missing, is not root's, or has changed since card N1 step 5. Nothing is proved. Ask Claude in the agent account with this line."; exit 1; }
   BL="$(/bin/cat "$BLF")"
   [ -n "$BL" ] || { echo "STOP: the writable baseline from card N1 step 5 is empty. Nothing is proved."; exit 1; }
   BF="$(/usr/bin/mktemp)" && printf '%s\n' "$BL" | /usr/bin/sort > "$BF" || exit 1
   NEWP="$(printf '%s\n' "$W" | /usr/bin/sort | /usr/bin/comm -13 "$BF" -)"
   /bin/rm -f "$BF"
   NC="$(printf '%s' "$NEWP" | /usr/bin/grep -c .)"
   echo "writable paths new since the baseline: $NC"
   [ "$NC" = 0 ] || { printf '%s\n' "$NEWP" | /usr/bin/head -5; echo "STOP: $NC path(s) became writable since the baseline. Nothing is proved; ask Claude in the agent account with these lines."; exit 1; }
   echo "writable check: no new writable path"
   T="$(/usr/bin/mktemp)" && echo "PASS cutover stopped=$S boot=$B probes=29" > "$T" && /usr/bin/sudo /usr/bin/install -o root -g wheel -m 644 "$T" /var/db/branchleft-cards/cutover-result && /bin/rm -f "$T" && echo "PASS: cutover-result written" && /bin/cat /var/db/branchleft-cards/cutover-result
   )
   ```
   Good: `restarted after the stop: yes`, `old account has no cron table: yes`, `old account: locked, no shell, no sudo rule, no waiting job`, `old account runs nothing: yes`, `agent account checks: 8 OK`, `test script: root, read-only, recorded digest`, `no listener of the old account, and no service port`, `virtual machine: no folder of this Mac is shared into it`, `29 of 29 refused`, `writable check: nothing under the program folders`, `writable paths new since the baseline: 0`, `writable check: no new writable path`, then a line that starts `PASS cutover` and `PASS: cutover-result written`. Any `STOP:` line: nothing is proved, and the old result is gone; ask Claude in the agent account with the line.

   Note for the reader: the agent account's checks run from this window; no shell of the agent account is opened.

5. [new admin account] Click the person icon in the menu bar (or lock the screen and choose Switch User), choose the agent account, type `macos / agent-account / login-password`, field `Password`, and wait three minutes. Then choose the new admin account again, type `macos / owner-admin-account / login-password` if it asks, and paste the block. If it says the virtual machine is not Running yet, wait three more minutes and paste it again; it is safe to run twice.
   ```
   (
   need() { local v; for v in "$@"; do if [ -z "${(P)v}" ]; then echo "STOP: $v is empty. Nothing was run."; return 1; fi; done; }; short() { /usr/bin/id -un -- "$1" 2>/dev/null; }; norm() { local s; s="$(short "${(P)1}")"; if [ -n "$s" ]; then typeset -g "$1=$s"; fi; }; old_ok() { need OLD_USER OLD_UID || return 1; local o="$(short "$OLD_USER")" a="$(short "$AGENT_USER")" n="$(short "$NEW_USER")"; if [ -n "$o" ] && [ -z "${OLD_UID//[0-9]/}" ] && [ "$OLD_UID" -ge 500 ] && [ "$o" != "$(/usr/bin/id -un)" ] && [ "$o" != "$a" ] && [ "$o" != "$n" ] && [ "$(/usr/bin/id -u -- "$o")" = "$OLD_UID" ] && /usr/sbin/dseditgroup -o checkmember -m "$o" admin 2>/dev/null | /usr/bin/grep -q '^yes'; then return 0; fi; echo "STOP: $OLD_USER is not the present account (it is your own name, the agent account's or the new admin account's, a system account, not an administrator, unknown, or its number is not $OLD_UID). Nothing was run."; return 1; }; agent_ok() { need AGENT_USER || return 1; local a="$(short "$AGENT_USER")" o="$(short "$OLD_USER")" n="$(short "$NEW_USER")"; if [ -n "$a" ] && [ "$(/usr/bin/id -u -- "$a")" -ge 500 ] && [ "$a" != "$(/usr/bin/id -un)" ] && [ "$a" != "$o" ] && [ "$a" != "$n" ]; then return 0; fi; echo "STOP: $AGENT_USER is not the agent account (it is your own name, the present account's or the new admin account's, a system account, or unknown). Nothing was run."; return 1; }; read_names_file() { F=/var/db/branchleft-cards/accounts; [ -f "$F" ] && [ "$(/usr/bin/stat -f '%Su:%Sg %Lp' "$F")" = "root:wheel 644" ] || { echo "STOP: the names file is missing or is not root:wheel 644. Nothing was changed."; return 1; }; [ "$(/usr/bin/wc -l < "$F" | /usr/bin/tr -d ' ')" = 4 ] || { echo "STOP: the names file does not have four lines. Nothing was changed."; return 1; }; OLD_USER="$(/usr/bin/awk -F= '$1=="OLD_USER"{print $2}' "$F")"; OLD_UID="$(/usr/bin/awk -F= '$1=="OLD_UID"{print $2}' "$F")"; AGENT_USER="$(/usr/bin/awk -F= '$1=="AGENT_USER"{print $2}' "$F")"; NEW_USER="$(/usr/bin/awk -F= '$1=="NEW_USER"{print $2}' "$F")"; [ -n "$OLD_USER" ] && [ -n "$OLD_UID" ] && [ -n "$AGENT_USER" ] && [ -n "$NEW_USER" ] || { echo "STOP: the names file is missing a name. Nothing was changed."; return 1; }; export OLD_USER OLD_UID AGENT_USER NEW_USER; }; read_names_file && agent_ok || exit 1
   U="$(/usr/bin/id -u -- "$AGENT_USER")"
   /usr/bin/sudo /bin/launchctl print "gui/$U" >/dev/null 2>&1 || { echo "STOP: the agent account is not logged in. Log it in, then paste this block again."; exit 1; }
   echo "agent account is logged in"
   /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c '"$HOME/lima-vm/lima-2.2.1/bin/limactl" list ghrunner' | /usr/bin/grep -q Running || { echo "STOP: the virtual machine is not Running yet. Wait three minutes and paste this block again; if it is still not Running after ten, ask Claude in the agent account."; exit 1; }
   echo "virtual machine is Running"
   )
   ```
   Good: `agent account is logged in`, then `virtual machine is Running`. On the Runners page, `branchleft-agent-ghrunner` shows Idle; the old runner is removed after the agents' first green pull request, not on this card.

6. [Desk] Tick the card done. You copy nothing: the agents read the result from the Mac themselves.
   Good: the card shows as done.

**Verify:** step 2 `PASS: the old account runs nothing; stop time kept`; step 4 prints a line that starts `PASS cutover`; step 5 `virtual machine is Running`.

**Minutes (hands-on):** step 1 two; step 2 four; step 3 one; step 4 two; step 5 two; step 6 one. Total about twelve. Waiting, not counted: the restart and unlock two to four minutes; the proof's walk two to five minutes; the agent account's login and its virtual machine three to six minutes. The longest single wait is the proof's walk, up to five minutes.

---

## What the tests proved

The places that were open are now filled from the test run on macOS 15.8.3 (the rehearsal's most recent run on macOS 15.8.3, named in the pull request): the lock (N3 step 2, with its files kept), the drop folder's access rule (N1 step 2), Docker's install from the admin side (N1 step 3, with its first start a look in N1 step 6), and the writable check (N3 step 4, with its baseline taken in N1 step 5).

Not tested, and so claimed on no card: macOS 14.3.1, the owner's Mac's version (the test run's macOS 13 and 14 jobs never ran); the login window; a LaunchAgent after the lock; `at` after the lock; Docker's first start.

---

## More: what cannot be rehearsed on a test Mac, and why

- The first login window, Apple Account set-up screens, Siri, Screen Time and analytics (N1 step 4): a real login window and set-up screens are not on the test Mac.
- Chrome and Claude first-run sign-ins, and the email code (N1 step 7): the sign-in pages and the mail are outside the test Mac.
- Docker's install from the admin side (N1 step 3) and its first start (N1 step 6): the test Mac's Docker is a link, and the runner cannot start Docker.
- The restart and the start-up unlock (N3 step 3): a real restart with FileVault is not run on the test Mac.
- The disk readings of N3 step 2 (the Secure Token and the Volume Owner): the runner's disk readings cannot be given, so the rehearsal stands in for both readings, with two small programs that print the reading the test sets; the card's lines are unchanged.
- The Runners page and the token copy (N2 step 1): GitHub's pages are outside the test Mac.
- The lock's login window, Lock Screen and LaunchAgent effects (N3 step 2): not on the test Mac; the lock's commands are rehearsed.
- The agent account's login and virtual machine (N3 step 5): a real login is not on the test Mac.
- The App Management check (N1 step 5): macOS's permission for Terminal to change another app is not on the test Mac. The test covers the access entries and a folder the agent account owns; a folder that macOS refuses to change is not tested.
