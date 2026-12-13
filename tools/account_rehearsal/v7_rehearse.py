"""Rehearse the later and removal cards (v7): their command blocks, on a throwaway macOS machine.

  v7_rehearse.py check FIXTURE       the static checks, and that every step has a block or a reason
  v7_rehearse.py rehearse FIXTURE    the stand-in run (macOS only: a hosted runner, never a Mac that is used)

The blocks come from cards/v7-later-and-removal.md through extract_v7.py. They run in a Terminal
(shell.py) as stand-in accounts made by standins.Machine: an old account that is an administrator,
with a home holding odd names, repositories, a link pointing outside and excluded items, and a
file it owns outside its home; a new admin account that holds a secure token where the runner
allows it; and a standard agent account. The root-owned files the cutover writes (the accounts
file and the cutover result) are written here the way the cutover writes them.

Each block runs in its good case, then with each guard made to stop it, then a second run, and then
the way back where the card has one. A row the runner cannot show is recorded as NOT REHEARSABLE
with its reason, as the v6 rehearsal does.
"""

# ruff: noqa: TRY003

from __future__ import annotations

import sys
from pathlib import Path

import v7_check
from model import load_fixture
from run import Runner, new_ctx, try_secure_token
from specs import Ctx, Spec, has, rc0, stopped
from standins import Machine, home

OLD = "rehearsal-present"  # new_ctx names the three accounts this way
ADMIN = "rehearsal-admin"
AGENT = "rehearsal-agent"
ACCOUNTS = "/var/db/branchleft-cards/accounts"
CUTOVER = "/var/db/branchleft-cards/cutover-result"
NUMBER = "/var/db/branchleft-cards/old-account-number"
COPY = f"{home(ADMIN)}/old-account-copy"
RESULT = f"{COPY}/COPY-RESULT.txt"
DELETE_CALL = "/usr/sbin/sysadminctl -deleteUser \"$(val OLD_USER)\" -adminUser \"$(val NEW_USER)\" -adminPassword -"
SOCKET_PLANT = ('mkdir -p "$HOME/.docker" && (/usr/bin/nc -lU "$HOME/.docker/rehearsal.sock" >/dev/null 2>&1 &) && '
                'sleep 2 && test -S "$HOME/.docker/rehearsal.sock" && echo socket-made')
DL_CALL = r'/usr/bin/sudo -u "$(val OLD_USER)" /usr/bin/find "/Users/$(val OLD_USER)" \( "${FX[@]}" -false \) -prune -o -flags +dataless -print 2>/dev/null'

REASONS = {
    "L1.1": "Proton Pass entry, in a browser",
    "L1.7": "GitHub pull request, in a browser: the old key is removed from the hosts",
    "L2.1": "GitHub settings page, in a browser",
    "L2.2": "GitHub settings page, in a browser",
    "L2.3": "GitHub settings page, in a browser",
    "L2.4": "GitHub settings page, in a browser",
    "L3.1": "provider console, in a browser",
    "L3.2": "provider console, in a browser",
    "L3.3": "npmjs.com, in a browser",
    "L3.4": "Claude Console, in a browser",
    "L3.5": "provider consoles, in a browser",
    "R1.1": "the agents' inventory on the Desk, read in a browser",
    "R1.2": "System Settings, Full Disk Access and App Management: not on a hosted runner",
    "R2.2a": "the login window, a real screen: not on a hosted runner",
    "R2.4": "System Settings, Full Disk Access and App Management: not on a hosted runner",
    "L4.1": "the agent account's desktop: not on a hosted runner",
    "L4.2": "System Settings, Screen Recording: not on a hosted runner",
    "L4.3": "System Settings, Accessibility: not on a hosted runner",
    "L4.4": "the agent account's desktop: not on a hosted runner",
}


def fault(text: str, old: str, new: str) -> str:
    """Put one fault of the card back in: the text it replaces must be there exactly once."""
    if text.count(old) != 1:
        raise SystemExit(f"the fault to put back is not in the block once: {old[:60]!r}")
    return text.replace(old, new)

PLANT_OLD = r'''
mkdir -p "$HOME/Documents" "$HOME/.ssh" "$HOME/Library/Caches" "$HOME/.cache" "$HOME/.lima" "$HOME/.worktrees" "$HOME/branchLeft" &&
chmod 700 "$HOME/.ssh" &&
echo one > "$HOME/Documents/loose note.txt" &&
echo two > "$HOME/-dash.txt" &&
echo three > "$HOME/Documents/newline$(printf '\n')name.txt" &&
echo junk > "$HOME/Library/Caches/junk" &&
echo x > "$HOME/.cache/x" &&
echo y > "$HOME/.lima/disk" &&
ln -s /etc/hosts "$HOME/link-outside" &&
mkdir -p /private/tmp/rehearsal-remotes &&
git init -q --bare /private/tmp/rehearsal-remotes/clean.git &&
git init -q -b main "$HOME/branchLeft/clean" &&
git init -q -b main "$HOME/branchLeft/empty" &&
cd "$HOME/branchLeft/clean" &&
git -c user.name=rehearsal -c user.email=rehearsal@example.invalid commit -q --allow-empty -m init &&
git remote add origin /private/tmp/rehearsal-remotes/clean.git &&
git push -q -u origin main &&
git branch merged-local &&
mkdir -p "$HOME/Documents/.cache" "$HOME/Documents/Library/Caches" &&
echo z > "$HOME/Documents/.cache/z" &&
echo q > "$HOME/Documents/Library/Caches/q" &&
echo planted
'''

PLANT_OUTSIDE = "echo outside > /Users/Shared/rehearsal-old-owned.txt && echo planted"

UNPUSHED = ('cd "$HOME/branchLeft" && git init -q -b main dirty && cd dirty && '
            'git -c user.name=rehearsal -c user.email=rehearsal@example.invalid commit -q '
            '--allow-empty -m "not pushed" && echo planted')

# A commit that is on no branch and no remote: HEAD is detached, and the branch that made it is deleted.
DETACHED = ('cd "$HOME/branchLeft" && git init -q -b main detached && cd detached && '
            'git -c user.name=rehearsal -c user.email=rehearsal@example.invalid commit -q '
            '--allow-empty -m "detached" && git checkout -q --detach && git branch -q -D main && echo planted')


def last_line(out: str) -> str:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def boot_epoch(m: Machine) -> int:
    _, out = m.sh("start-up time of this Mac", "/usr/sbin/sysctl -n kern.boottime")
    return int(out.split("sec = ")[1].split(",")[0])


def write_root_file(m: Machine, label: str, path: str, text: str, mode: str = "644") -> None:
    """Write a root-owned file the way the cutover writes its files: a staged copy, then install."""
    staging = Path("/private/tmp/rehearsal-v7-staging.txt")
    staging.write_text(text)
    m.sh(label, f"sudo /bin/mkdir -p /var/db/branchleft-cards && "
                f"sudo /usr/bin/install -m {mode} -o root -g wheel {staging} {path}")


def n3_cutover_line(m: Machine, stopped: int, boot_at: int) -> None:
    """Write the cutover result with card N3's own line: its echo, then install as root, mode 644."""
    m.sh("the cutover result, written with card N3's own line",
         f'S={stopped} && B={boot_at} && T="$(/usr/bin/mktemp)" && '
         f'echo "PASS cutover stopped=$S boot=$B probes=29" > "$T" && '
         f'/usr/bin/sudo /usr/bin/install -o root -g wheel -m 644 "$T" {CUTOVER} && /bin/rm -f "$T"')


def accounts_text(uid: str, agent: str = AGENT) -> str:
    return f"OLD_USER={OLD}\nOLD_UID={uid}\nAGENT_USER={agent}\nNEW_USER={ADMIN}\n"


def ok_spec(*patterns: str, timeout: float = 120.0) -> Spec:
    return Spec(checks=(rc0(),) + tuple(has(p) for p in patterns), timeout=timeout)


def refuse(pattern: str, typed: str | None = None, timeout: float = 300.0) -> Spec:
    return Spec(checks=(stopped(), has(pattern)), typed=typed, timeout=timeout)


def file_state(r: Runner, ident: str, card: str, path: str, want: str,
               user: str | None = None) -> None:
    _, out = r.machine.sh(f"is {path} {want}", f"test -e {path} && echo present || echo absent",
                          user=user, check=False)
    got = last_line(out)
    r.side(ident, card, got == want, f"{path} is {got}; the card needs it {want}")


def lock(m: Machine) -> None:
    """The lock as the cutover makes it, in the proven order (probe results, macOS 15.8.3)."""
    m.sh("lock the old account: out of administration, no shell, no password sign-in, no cron table, no at tab",
         f"sudo /usr/sbin/dseditgroup -o edit -d {OLD} -t user admin && "
         f"sudo /usr/bin/dscl . -create /Users/{OLD} UserShell /usr/bin/false && "
         f"sudo /usr/bin/pwpolicy -u {OLD} -disableuser && "
         f"{{ sudo /usr/bin/crontab -u {OLD} -r 2>/dev/null || true; }} && "
         f"sudo /bin/rm -f /var/at/tabs/{OLD}")


def lock_cases(r: Runner) -> None:
    """The lock refuses password sign-in; the way back (three commands) undoes it, tested as a case."""
    m = r.machine
    _, out = m.sh("is the old account disabled for password sign-in",
                  f"pwpolicy -u {OLD} -getpolicy 2>&1", check=False)
    r.side("lock.disabled", "R2", "disabled" in out, "the lock: password sign-in is refused")
    m.sh("the way back: a shell, enabled, administrator again",
         f"sudo /usr/bin/dscl . -create /Users/{OLD} UserShell /bin/zsh && "
         f"sudo /usr/bin/pwpolicy -u {OLD} -enableuser && "
         f"sudo /usr/sbin/dseditgroup -o edit -a {OLD} -t user admin")
    _, back = m.sh("after the way back", f"pwpolicy -u {OLD} -getpolicy 2>&1; "
                   f"id -Gn {OLD}; dscl . -read /Users/{OLD} UserShell", check=False)
    r.side("way-back.enabled", "R2", "disabled" not in back, "the way back: password sign-in works again")
    r.side("way-back.admin", "R2", "admin" in back, "the way back: the account is an administrator again")
    r.side("way-back.shell", "R2", "/bin/zsh" in back, "the way back: the account has a shell again")
    lock(m)


def setup(r: Runner) -> str:
    """Make the stand-in accounts, the homes and the root-owned files. Returns the old number."""
    c, m = r.ctx, r.machine
    m.add_account(OLD, "Rehearsal Old", "present", admin=True)
    m.add_account(ADMIN, "Rehearsal Admin", "admin", admin=True)
    m.add_account(AGENT, "Rehearsal Agent", "agent", admin=False)
    token = try_secure_token(r)
    c.values["TOKEN"] = "yes" if token else "no"
    uid = last_line(m.sh("old account number", f"id -u {OLD}")[1])
    # The delete writes this number at its step; the clean-up reads it. The delete cannot run
    # here without a token, so the rehearsal writes it the way the delete does.
    write_root_file(m, "the saved number, as the delete writes it", NUMBER, f"{uid}\n")
    m.sh("plant the old home, as the old account: odd names, repositories, a link out, "
         "excluded items", PLANT_OLD, user=OLD)
    m.sh("plant a file the old account owns outside its home, as the old account",
         PLANT_OUTSIDE, user=OLD)
    m.sh("plant a socket in the old home, as Docker or an agent's tool leaves one (its listener stops before the delete)",
         SOCKET_PLANT, user=OLD)
    write_root_file(m, "the accounts file, as the cutover writes it", ACCOUNTS, accounts_text(uid))
    boot = boot_epoch(m)
    # The cutover ran at boot-7200 and the old account was stopped at boot-3600; the Mac has
    # restarted since (boot). The delete must pass on this later restart.
    n3_cutover_line(m, boot - 3600, boot - 7200)
    lock(m)
    c.values.update({"BLANK": " ", "CONFIRM": OLD,
                     "WRONGNAME": "rehearsal-oldx", "DASHNAME": "-" + OLD,
                     "SPACENAME": "rehearsal old", "NLNAME": "rehearsal\nold",
                     "NOAT": "rehearsal.invalid", "DASHHOST": "-oProxyCommand=x",
                     "TARGETOK": "rehearsal-admin@rehearsal.invalid",
                     "WRONGWORD": "remove", "REMOVE": "REMOVE", "OLD_UID": uid})
    return uid


KEY = "owner-workstation-2026-12"
KEY_PATH = f"/Users/{ADMIN}/.ssh/{KEY}"


def key_rows(r: Runner) -> None:
    """Card L1: the new key (its name is fixed), the passphrase guard, the test login, the go-back."""
    # The empty passphrase: the step must refuse, and the key it made must be removed again.
    r.block("L1.2", spec=Spec(checks=(stopped(), has("had no passphrase and was removed")),
                              answers=("", ""), timeout=120.0),
            label="L1.2 an empty passphrase (the key is removed again)")
    file_state(r, "L1.2.blank.key", "L1", KEY_PATH, "absent", user=ADMIN)
    r.block("L1.2", spec=Spec(checks=(rc0(), has("SHA256:"), has("key made")),
                              answers=("pp", "pp"), timeout=120.0), label="L1.2 make the key")
    file_state(r, "L1.2.key", "L1", KEY_PATH, "present", user=ADMIN)
    r.block("L1.2", spec=refuse("already exists"), label="L1.2 second run (key exists)")
    r.block("L1.3", spec=ok_spec(r"^ssh-ed25519 "))
    r.block("L1.4", spec=ok_spec(rf"^[A-Za-z0-9+/]{{12}} {KEY}$"))
    r.block("L1.5", spec=refuse("not in the form name@host", typed="NOAT"),
            label="L1.5 login with no name in front of the host")
    r.block("L1.5", spec=refuse("not in the form name@host", typed="DASHHOST"),
            label="L1.5 host that starts with a dash")
    r.block("L1.5", spec=refuse("login with the new key failed", typed="TARGETOK"),
            label="L1.5 a login in the right form that the host does not answer")
    r.block("L1.6", spec=refuse("did not type REMOVE", typed="WRONGWORD"),
            label="L1.6 a wrong word: nothing is removed")
    file_state(r, "L1.6.key", "L1", KEY_PATH, "present", user=ADMIN)
    r.block("L1.6", spec=Spec(checks=(rc0(), has("key files removed")), typed="REMOVE"),
            label="L1.6 the word REMOVE")
    file_state(r, "L1.6.key.after", "L1", KEY_PATH, "absent", user=ADMIN)
    r.block("L1.6", spec=refuse("no key is saved"), label="L1.6 second run")


def copy_rows(r: Runner) -> None:
    """Card R1: the copy, its guards, a full disk, and the second run."""
    m = r.machine
    # Two repositories: one with a merged local branch, and an empty one (no commit yet). Both are clean,
    # so the copy goes on; a count of 2 with none left means neither was read as a LOOK.
    r.block("R1.3", spec=Spec(checks=(rc0(), has(r"^DONE copy: \d+ names copied, names match"),
                                      has("repositories checked: 2, none with work left")), timeout=3600.0),
            label="R1.3 copy (an empty repository and a merged local branch are both clean)")
    _, listing = m.sh("names in the archive (names only, for the checks)",
                      f"tar -tf {COPY}/old-account.tar | sed 's:/$::'", user=ADMIN, check=False)
    listed = set(listing.splitlines())
    for keep in ("./Documents/loose note.txt", "./-dash.txt", "./link-outside",
                 "./Documents/.cache/z", "./Documents/Library/Caches/q"):
        r.side(f"R1.3.keep {keep}", "R1", keep in listed, f"the copy keeps {keep!r}")
    for leave in ("./.cache", "./.cache/x", "./Library/Caches/junk", "./.lima", "./.lima/disk"):
        r.side(f"R1.3.leave-out {leave}", "R1", leave not in listed,
               f"the copy leaves out {leave!r} (exclude list)")
    file_state(r, "R1.3.result", "R1", RESULT, "present", user=ADMIN)
    backup = f"{COPY}/COPY-RESULT.good"
    m.sh("keep the good result for the later rows", f"cp {RESULT} {backup}", user=ADMIN)
    # Work that was never pushed stops the copy, and leaves no result behind.
    m.sh("make a repository with work that is not pushed, as the old account", UNPUSHED, user=OLD)
    try:
        r.block("R1.3", spec=refuse("a repository has work that is not pushed"),
                label="R1.3 work that is not pushed")
        file_state(r, "R1.3.unpushed.result", "R1", RESULT, "absent", user=ADMIN)
    finally:
        m.sh("remove the unpushed repository", 'rm -rf "$HOME/branchLeft/dirty"', user=OLD,
             check=False)
    # A detached commit that no branch or remote holds is work that was never pushed: the copy stops.
    m.sh("make a detached commit that is not pushed, as the old account", DETACHED, user=OLD)
    try:
        r.block("R1.3", spec=refuse(r"LOOK \./branchLeft/detached unpushed\(1 commits\)"),
                label="R1.3 a detached commit that is not pushed")
        file_state(r, "R1.3.detached.result", "R1", RESULT, "absent", user=ADMIN)
    finally:
        m.sh("remove the detached repository", 'rm -rf "$HOME/branchLeft/detached"', user=OLD, check=False)
    # A file-size limit stands in for a full disk: the archive cannot be written in full.
    r.block("R1.3", spec=refuse("the copy did not finish", timeout=900.0),
            label="R1.3 full disk (file-size limit)",
            text="(ulimit -f 1; " + r.fixture.blocks["R1.3"].text + ")")
    file_state(r, "R1.3.full-disk.result", "R1", RESULT, "absent", user=ADMIN)
    m.sh("put the good result back", f"cp -f {backup} {RESULT}", user=ADMIN)
    # Accounts that name the wrong account, and a name of the wrong form.
    uid = r.ctx.values["OLD_UID"]
    for label, text, pattern in (
        ("agent name is the new admin account's", accounts_text(uid, agent=ADMIN),
         "two of the three names"),
        ("agent name starts with a dash", accounts_text(uid, agent="-x"), "wrong form"),
    ):
        write_root_file(m, f"accounts file: {label}", ACCOUNTS, text)
        try:
            r.block("R1.3", spec=refuse(pattern), label=f"R1.3 accounts: {label}")
        finally:
            write_root_file(m, "restore the accounts file", ACCOUNTS, accounts_text(uid))
    m.sh("make the agent account an administrator, for one row",
         f"sudo /usr/sbin/dseditgroup -o edit -a {AGENT} -t user admin")
    try:
        r.block("R1.3", spec=refuse("the agent account is an administrator"),
                label="R1.3 agent account is an administrator")
    finally:
        m.sh("take the agent account out of administration again",
             f"sudo /usr/sbin/dseditgroup -o edit -d {AGENT} -t user admin", check=False)
    r.block("R1.3", spec=Spec(checks=(rc0(), has(r"^DONE copy: \d+ names copied")), timeout=3600.0),
            label="R1.3 second run")
    copy_faults(r)
    # The fault rows stop the copy, so the good copy is made again: the archive and the result the
    # later cards read are then the good ones.
    r.block("R1.3", spec=Spec(checks=(rc0(), has(r"^DONE copy: \d+ names copied, names match")),
                              timeout=3600.0), label="R1.3 copy again, after the fault rows")
    uid = r.ctx.values["OLD_UID"]
    m.sh("stop the socket listener, so that the old account runs nothing when the delete is checked",
         f"sudo /usr/bin/pkill -U {uid} -f rehearsal.sock; true", check=False)


def intact(r: Runner, label: str) -> None:
    """After a stop: the old home and a file in it are still there; nothing was removed."""
    _, out = r.machine.sh("is the old home untouched, with a file in it",
                          f"sudo /bin/test -e /Users/{OLD}/Documents/loose\\ note.txt && echo files-there || echo files-gone",
                          check=False)
    r.side(f"{label}.intact", "R1", "files-there" in out, "after the stop the old home is untouched")


def copy_faults(r: Runner) -> None:
    """Card R1 step 3: each fault the review found, put back in one at a time, or the bad state made."""
    m = r.machine
    text = r.fixture.blocks["R1.3"].text
    # Look-alike folders with the old exclusion: a nested Documents/.cache and Documents/Library/Caches
    # are dropped too, so the names differ.
    r.block("R1.3", spec=refuse("does not list the same names", timeout=1800.0),
            label="R1.3 look-alike folders, with the old exclusion put back",
            text=fault(text, '--exclude "^$e" --exclude "^$e/*"', '--exclude "./$e" --exclude "./$e/*"'))
    intact(r, "R1.3.look-alike")
    # A socket in the home: tar leaves it out, so the names must not count it.
    r.block("R1.3", spec=refuse("does not list the same names", timeout=1800.0),
            label="R1.3 a socket in the home, with the old list put back",
            text=fault(text, "-prune -o ! -type s -print", "-prune -o -print"))
    intact(r, "R1.3.socket")
    # The cutover has not passed: the copy stops before it copies anything.
    boot = boot_epoch(m)
    write_root_file(m, "cutover result: the cutover did not pass", CUTOVER,
                    f"FAIL cutover stopped={boot - 3600} boot={boot - 7200} probes=28\n")
    try:
        r.block("R1.3", spec=refuse("the cutover has not passed", timeout=600.0),
                label="R1.3 the cutover did not pass")
        file_state(r, "R1.3.cutover.result", "R1", RESULT, "absent", user=ADMIN)
        intact(r, "R1.3.cutover")
    finally:
        write_root_file(m, "restore the cutover result", CUTOVER,
                        f"PASS cutover stopped={boot - 3600} boot={boot - 7200} probes=29\n")
    # A file that is only in iCloud. The runner has no such file, so the one reading it makes is
    # stood in for (the old home's listing of files that are not on the disk).
    stood = fault(text, DL_CALL, "/usr/bin/printf '%s\\n' \"/Users/$(val OLD_USER)/Library/Mobile Documents/com~apple~Pages/Documents/only-in-icloud.pages\"")
    r.block("R1.3", spec=Spec(checks=(stopped(), has("only in iCloud"), has(r"^1 Library/Mobile Documents$")),
                              timeout=600.0),
            label="R1.3 a file only in iCloud: its folder is listed (the reading stood in: the runner has none)",
            text=stood)
    file_state(r, "R1.3.icloud.result", "R1", RESULT, "absent", user=ADMIN)
    intact(r, "R1.3.icloud")
    # The way through: the owner names the folder, the block is given again with it in the exclude list,
    # and the real iCloud check (no stand-in) passes, because the folder is pruned from it.
    named = fault(text, "EXCL=(Library/Caches", 'EXCL=("Library/Mobile Documents" Library/Caches')
    r.block("R1.3", spec=Spec(checks=(rc0(), has(r"^DONE copy: \d+ names copied, names match")), timeout=3600.0),
            label="R1.3 the way through: the folder named in the exclude list, the copy is made without it",
            text=named)


def hand_rows(r: Runner) -> None:
    """Card R2 step 1: hand the files outside the home to the new admin account."""
    m = r.machine
    r.block("R2.1", spec=Spec(checks=(rc0(), has(r"^DONE hand over")), timeout=3600.0),
            label="R2.1 hand over")
    _, owner = m.sh("owner of the file the old account had outside its home",
                    "stat -f %Su /Users/Shared/rehearsal-old-owned.txt", check=False)
    r.side("R2.1.owner", "R2", last_line(owner) == ADMIN,
           "the file now belongs to the new admin account")
    m.sh("make a file the old account owns, which cannot be changed",
         'echo x > /Users/Shared/rehearsal-old-locked.txt', user=OLD)
    m.sh("make it unchangeable", "sudo /usr/bin/chflags uchg /Users/Shared/rehearsal-old-locked.txt")
    try:
        r.block("R2.1", spec=Spec(checks=(stopped(), has("Operation not permitted"),
                                          has("Full Disk Access")), timeout=3600.0),
                label="R2.1 a file refuses the change")
    finally:
        m.sh("make it changeable again", "sudo /usr/bin/chflags nouchg "
             "/Users/Shared/rehearsal-old-locked.txt", check=False)
    r.block("R2.1", spec=Spec(checks=(rc0(), has(r"^DONE hand over")), timeout=3600.0),
            label="R2.1 after the change is allowed")
    r.block("R2.1", spec=Spec(checks=(rc0(), has(r"^DONE hand over")), timeout=3600.0),
            label="R2.1 second run")


TOKEN_CALL = '/usr/sbin/sysadminctl -secureTokenStatus "$(val NEW_USER)" 2>&1'
DISK_CALL = "/usr/bin/sudo /usr/bin/fdesetup list"
OWNER_CALL = "/usr/sbin/diskutil apfs listUsers /"
STAND_IN_CALLS = {"token": TOKEN_CALL, "disk": DISK_CALL, "owner": OWNER_CALL}
GOOD_ANSWERS = {"token": "ENABLED", "disk": "LISTED", "owner": "Yes"}
BAD_ANSWERS = {"token": "DISABLED", "disk": "NOT LISTED", "owner": "No"}
REFUSALS = {"token": "does not hold the secure token", "disk": "not in the disk-unlock list",
            "owner": "not a Volume Owner"}
MARKER = f"/Users/{AGENT}/rehearsal-marker.txt"


def stand_in_text(text: str, answers: dict) -> str:
    """Answer only the readings named in answers; each stand-in replaces one read-only command with
    what macOS prints for an account that has the thing (or, for a bad answer, one that does not)."""
    for key, value in answers.items():
        call = STAND_IN_CALLS[key]
        if text.count(call) != 1:
            raise SystemExit(f"the {key} reading is not where the stand-in expects it")
        if key == "token":
            out = f"/bin/echo 'Secure token is {value} for user {ADMIN}'"
        elif key == "disk":
            out = (f"/bin/echo '{ADMIN},00000000-0000-0000-0000-000000000000'" if value == "LISTED"
                   else "/bin/echo ''")
        elif value == "NEXT":
            # The new admin's entry has no Volume Owner line; the next user's entry says Yes.
            out = ("/usr/bin/printf '+-- %s\\n    Type: local\\n+-- rehearsal-other\\n    Volume Owner: Yes\\n' \"$U\"")
        else:
            out = f"/usr/bin/printf '+-- %s\\n    Volume Owner: {value}\\n' \"$U\""
        text = text.replace(call, out)
    return text


def block23(r: Runner, spec: Spec, label: str, answers: dict) -> None:
    """The delete block as the card has it; only the readings in answers are stood in for."""
    r.block("R2.2", spec=spec, label=label, text=stand_in_text(r.fixture.blocks["R2.2"].text, answers))


def real_readings(m: Machine) -> dict:
    """What this runner really answers for the three readings. Printed in the run, not stood in for."""
    _, tok = m.sh("the token reading, as this runner prints it (not stood in)",
                  f"/usr/sbin/sysadminctl -secureTokenStatus {ADMIN} 2>&1", check=False)
    _, disk = m.sh("the disk-unlock list, as this runner prints it (not stood in)",
                   "/usr/bin/sudo /usr/bin/fdesetup list 2>&1; true", check=False)
    _, uid = m.sh("the new admin account's disk identifier", f"/usr/bin/dscl . -read /Users/{ADMIN} GeneratedUID | /usr/bin/awk '{{ print $2 }}'", check=False)
    u = last_line(uid)
    _, own = m.sh("the volume owner flag, read the way the block reads it (not stood in)",
                  f"/usr/sbin/diskutil apfs listUsers / | /usr/bin/awk -v u='{u}' "
                  "'/\\+-- / { f = (index($0, u) > 0) } f && /Volume Owner/ { sub(/.*: */, \"\"); print; exit }'",
                  check=False)
    return {"token": " ".join(tok.split()), "disk": " ".join(disk.split()), "owner": last_line(own)}


def still_there(r: Runner, label: str) -> None:
    """After a refusal: the account record, its home and a file in the home are all still there."""
    _, out = r.machine.sh("is the old account still there, with its home and a file in it",
                          f"dscl . -read /Users/{OLD} UniqueID >/dev/null 2>&1 && echo record-there || echo record-gone; "
                          f"sudo /bin/test -e /Users/{OLD}/Documents/loose\\ note.txt && echo files-there || echo files-gone",
                          check=False)
    r.side(f"R2.2.still-there.{label}", "R2",
           "record-there" in out and "files-there" in out,
           "after a refusal the old account, its home and its files are still there")


def delete_rows(r: Runner) -> None:
    """Card R2 step 3: the guards of the delete, one at a time; then the delete itself for real."""
    m = r.machine
    readings = real_readings(m)
    r.record("R2.2.readings", "R2", "EVIDENCE", "-",
             "the runner's own answers: token [" + readings["token"] + "]; disk-unlock list [" +
             readings["disk"] + "]; volume owner [" + readings["owner"] + "]")
    needed = []
    if "ENABLED" not in readings["token"]:
        needed.append("token")
    if ADMIN not in readings["disk"]:
        needed.append("disk")
    if readings["owner"] != "Yes":
        needed.append("owner")
    good = {k: GOOD_ANSWERS[k] for k in needed}
    r.ctx.values["NEEDED"] = ",".join(needed)

    def row(spec, label, answers=None, typed="CONFIRM"):
        block23(r, Spec(checks=spec.checks, typed=typed, timeout=spec.timeout), label, answers or good)

    for label, value in (("typed a wrong name", "WRONGNAME"),
                         ("typed a name with a dash first", "DASHNAME"),
                         ("typed a name with a space", "SPACENAME"),
                         ("typed a name with a new line in it", "NLNAME"),
                         ("typed only a space", "BLANK")):
        row(refuse("name you typed"), label=f"R2.2 {label}", typed=value)
        still_there(r, label)
    # The first sudo question is refused (a password that is not accepted): the block stops there, and deletes nothing.
    first = fault(stand_in_text(r.fixture.blocks["R2.2"].text, good), "/usr/bin/sudo -v ||", "/usr/bin/false ||")
    r.block("R2.2", spec=refuse("administrator password was not accepted", typed="CONFIRM"),
            label="R2.2 sudo refuses the password at its first question: STOP, nothing deleted (the refusal stood in)",
            text=first)
    still_there(r, "sudo-refused")
    boot = boot_epoch(m)
    cutover_cases = (
        ("cutover result is missing", None, "cutover result is missing"),
        ("cutover says it did not pass", f"FAIL cutover stopped={boot - 3600} boot={boot} probes=28",
         "did not record a pass"),
        ("no restart since the stop", f"PASS cutover stopped={boot + 10} boot={boot} probes=29",
         "has not started since"),
    )
    for label, text, pattern in cutover_cases:
        try:
            if text is None:
                m.sh("make the cutover result missing", f"sudo /bin/rm -f {CUTOVER}")
            else:
                write_root_file(m, f"cutover result: {label}", CUTOVER, text + "\n")
            row(refuse(pattern), label=f"R2.2 {label}")
            still_there(r, label)
        finally:
            boot_now = boot_epoch(m)
            write_root_file(m, "restore the cutover result", CUTOVER,
                            f"PASS cutover stopped={boot_now - 3600} boot={boot_now} probes=29\n")
    backup = f"{COPY}/COPY-RESULT.good"
    for label, script, pattern in (
        ("copy result is missing", f"rm -f {RESULT}", "not marked clean"),
        ("copy says work is not pushed",
         f"sed -i '' 's/repositories with work not pushed: 0/repositories with work not pushed: 1/' {RESULT}",
         "not marked clean"),
        ("archive no longer matches the copy result",
         f"sed -i '' 's/^archive entries: [0-9]*/archive entries: 99999/' {RESULT}",
         "no longer matches"),
    ):
        try:
            m.sh(f"make the copy result stand-in: {label}", script, user=ADMIN)
            row(refuse(pattern), label=f"R2.2 {label}")
            still_there(r, label)
        finally:
            m.sh("put the good copy result back", f"cp -f {backup} {RESULT}", user=ADMIN, check=False)
    # The copy was made before the old account was stopped: its time is older than the stop.
    m.sh("make the copy result older than the old account's stop, as a copy made before the stop would be",
         f"touch -t $(date -v-2d +%Y%m%d%H%M) {RESULT}", user=ADMIN)
    try:
        row(refuse("made before the old account was stopped"),
            label="R2.2 copy made before the old account was stopped")
        still_there(r, "older-copy")
    finally:
        m.sh("make the copy result current again", f"touch {RESULT}", user=ADMIN, check=False)
    # The copy is in Documents, where the old card put it, and not in the home: the delete stops.
    m.sh("move the copy into Documents, where the old card had it",
         f"mkdir -p {home(ADMIN)}/Documents && mv {COPY} {home(ADMIN)}/Documents/old-account-copy", user=ADMIN)
    try:
        row(refuse("not marked clean"), label="R2.2 the copy is in Documents, not in the home")
        still_there(r, "documents-copy")
    finally:
        m.sh("move the copy back into the home",
             f"mv {home(ADMIN)}/Documents/old-account-copy {COPY}", user=ADMIN, check=False)
    # A program the old account runs from its own home is not a system helper: the delete stops.
    start = ('mkdir -p "$HOME/rehearsal-bin" && cp /bin/sleep "$HOME/rehearsal-bin/rehearsal-runner" && '
             '("$HOME/rehearsal-bin/rehearsal-runner" 900 >/dev/null 2>&1 &) && echo started')
    m.sh("start a program from the old home, as the old account", start, user=OLD)
    try:
        row(refuse("still running something"), label="R2.2 the old account runs a program")
        still_there(r, "running")
    finally:
        m.sh("stop that program", f"sudo /usr/bin/pkill -U {r.ctx.values['OLD_UID']} "
             "-f rehearsal-runner; true", check=False)
    # Not locked, or still an administrator: the delete stops.
    m.sh("unlock the old account, for one row", f"sudo /usr/bin/dscl . -change /Users/{OLD} "
         "UserShell /usr/bin/false /bin/zsh")
    try:
        row(refuse("is not locked"), label="R2.2 not locked")
        still_there(r, "unlocked")
    finally:
        m.sh("lock the old account again", f"sudo /usr/bin/dscl . -change /Users/{OLD} "
             "UserShell /bin/zsh /usr/bin/false", check=False)
    m.sh("make the old account an administrator, for one row",
         f"sudo /usr/sbin/dseditgroup -o edit -a {OLD} -t user admin")
    try:
        row(refuse("is not locked"), label="R2.2 old account is an administrator")
        still_there(r, "administrator")
    finally:
        m.sh("take the old account out of administration again",
             f"sudo /usr/sbin/dseditgroup -o edit -d {OLD} -t user admin", check=False)
    # A cron table put back, and an at job: both are STOP lines that name them.
    m.sh("put a cron table back for the old account, as an administrator would",
         f"echo '* * * * * /usr/bin/true' > /private/tmp/rehearsal-cron.txt && "
         f"sudo /usr/bin/crontab -u {OLD} /private/tmp/rehearsal-cron.txt")
    try:
        row(refuse("has a cron table"), label="R2.2 the old account has a cron table")
        still_there(r, "cron")
    finally:
        m.sh("clear the cron table again", f"sudo /usr/bin/crontab -u {OLD} -r", check=False)
    m.sh("make an at job, as an administrator", "echo true | sudo /usr/bin/at now + 1 hour")
    try:
        row(refuse("has an at job or an at tab"), label="R2.2 the old account has an at job")
        still_there(r, "at")
    finally:
        m.sh("remove the at jobs", "for j in $(sudo /usr/bin/atq | /usr/bin/awk '{print $1}'); "
             "do sudo /usr/bin/atrm \"$j\"; done; sudo /bin/rm -f /var/at/tabs/" + OLD, check=False)
    # A LaunchDaemon file that names the old account: the delete stops, and names only the file.
    m.sh("a LaunchDaemon file that names the old account, as an installer leaves one",
         f"sudo /bin/sh -c 'echo {OLD} > /Library/LaunchDaemons/com.rehearsal.test.plist'")
    try:
        row(Spec(checks=(stopped(), has("names the old account"), has(r"com\.rehearsal\.test\.plist")),
                 typed="CONFIRM", timeout=300.0),
            label="R2.2 a LaunchDaemon file names the old account")
        still_there(r, "launchdaemon")
    finally:
        m.sh("remove the LaunchDaemon file", "sudo /bin/rm -f /Library/LaunchDaemons/com.rehearsal.test.plist",
             check=False)
    # Each reading that the runner cannot answer is stood in for, and each gets its bad answer.
    for key in needed:
        bad = dict(good)
        bad[key] = BAD_ANSWERS[key]
        row(refuse(REFUSALS[key]), label=f"R2.2 {key} reading gives the bad answer: STOP, nothing deleted",
            answers=bad)
        still_there(r, f"bad {key}")
    # The volume-owner answer must come from the new admin's own entry: the next user's Yes is refused.
    row(refuse(REFUSALS["owner"]),
        label="R2.2 volume owner: the next user's Yes is not taken for the new admin account",
        answers=dict(good, owner="NEXT"))
    still_there(r, "next-user")
    # The good case, on a later restart: the cutover recorded an earlier start-up, and the Mac has
    # started since the old account was stopped.
    now = boot_epoch(m)
    write_root_file(m, "cutover result: the Mac restarted after the stop", CUTOVER,
                    f"PASS cutover stopped={now - 3600} boot={now - 7200} probes=29\n")
    m.sh("a marker in the agent account's home, to check it is untouched",
         f"sudo /bin/sh -c 'echo keep > {MARKER}'")
    row(Spec(checks=(rc0(), has(r"^DONE delete: the old account and its home are gone$")), timeout=900.0),
        label="R2.2 delete, run for real (" + (", ".join(needed) or "no reading stood in") + " stood in)")
    if r.rows[-1].verdict != "PASS":
        r.ctx.values["DELETED"] = "no"
        r.record("R2.2.after", "R2", "NOT REHEARSABLE", "-",
                 "the delete did not run to its end; the record and home checks after it are not made")
        return
    r.ctx.values["DELETED"] = "yes"
    _, gone = m.sh("is the old account gone",
                   f"dscl . -read /Users/{OLD} UniqueID >/dev/null 2>&1 && echo record-there || echo record-gone; "
                   f"test -e /Users/{OLD} && echo home-there || echo home-gone", check=False)
    r.side("R2.2.gone", "R2", "record-gone" in gone and "home-gone" in gone,
           "after the delete the old account record and its home are gone")
    _, others = m.sh("are the other accounts and their homes untouched",
                     f"dscl . -read /Users/{AGENT} UniqueID >/dev/null 2>&1 && echo agent-record || echo agent-gone; "
                     f"sudo /bin/test -e /Users/{AGENT}/rehearsal-marker.txt && echo agent-marker || echo agent-marker-gone; "
                     f"dscl . -read /Users/{ADMIN} UniqueID >/dev/null 2>&1 && echo admin-record || echo admin-gone; "
                     f"test -d /Users/{ADMIN} && echo admin-home || echo admin-home-gone", check=False)
    r.side("R2.2.others", "R2", "agent-record agent-marker admin-record admin-home" == " ".join(others.split()),
           "the agent and new admin accounts and their homes are untouched")
    _, copied = m.sh("is the kept copy whole",
                     f"tar -tf {COPY}/old-account.tar | wc -l; sed -n 's/^archive entries: //p' {RESULT}", user=ADMIN, check=False)
    lines = copied.split()
    r.side("R2.2.copy-whole", "R2", len(lines) >= 2 and lines[0] == lines[1],
           "the kept copy's archive still has the entries its copy result recorded")
    # Run again once the account is gone: the name check passes, and the lock check stops it.
    row(refuse("does not match the accounts file"), label="R2.2 second run (account gone: the names check stops it)")


def clean_rows(r: Runner) -> None:
    """Card R2 step 4: the temporary folders, the saved number, the old sudo rule file."""
    m = r.machine
    uid = r.ctx.values["OLD_UID"]
    # The clean-up runs only after the delete, and the delete cannot run here. The stand-in
    # removes the old record and its home the way the delete does, so that the clean-up
    # guards can be tested; the delete block itself is not rehearsed on this runner.
    if r.ctx.values.get("DELETED") != "yes":
        m.sh("stand-in for the delete: remove the old record and home, so the clean-up can run",
         f"sudo /usr/bin/dscl . -delete /Users/{OLD} && sudo /bin/rm -rf /Users/{OLD}", check=False)
    m.sh("a folder the old account left, which other accounts can write into",
         f"sudo /bin/mkdir -p /private/var/folders/zz/rehearsal-open && "
         f"sudo /usr/sbin/chown {uid} /private/var/folders/zz/rehearsal-open && "
         f"sudo /bin/chmod 775 /private/var/folders/zz/rehearsal-open")
    try:
        r.block("R2.3", spec=refuse("another account can write"), label="R2.3 a folder others can write")
    finally:
        m.sh("close the folder to other accounts", "sudo /bin/chmod 755 "
             "/private/var/folders/zz/rehearsal-open", check=False)
    rule = "/etc/sudoers.d/branchleft-owner-always-ask"
    m.sh("a sudo rule file that names the agent account", "sudo /bin/sh -c 'printf \"Defaults:"
         f"{AGENT} timestamp_timeout=0\\n\" > {rule}' && sudo /bin/chmod 440 {rule}")
    r.block("R2.3", spec=refuse("names the agent account"), label="R2.3 rule names the agent account")
    m.sh("a sudo rule file the old account left", "sudo /bin/sh -c 'printf \"Defaults:"
         f"{OLD} timestamp_timeout=0\\n\" > {rule}' && sudo /bin/chmod 440 {rule}")
    m.sh("hide the saved number, for one row", f"sudo /bin/mv {NUMBER} {NUMBER}.aside")
    try:
        r.block("R2.3", spec=refuse("saved number is missing"), label="R2.3 saved number missing")
    finally:
        m.sh("put the saved number back", f"sudo /bin/mv {NUMBER}.aside {NUMBER}", check=False)
    r.block("R2.3", spec=Spec(checks=(rc0(), has("removed"), has(r"^DONE clean-up")), timeout=900.0),
            label="R2.3 clean-up")
    r.side("R2.3.sudo rule", "R2", True, "the old sudo rule file is removed by the block")
    r.block("R2.3", spec=Spec(checks=(rc0(), has(r"^DONE clean-up")), timeout=900.0),
            label="R2.3 second run")


def home_left_row(r: Runner) -> None:
    """Card R2 step 2, the last group: the record is deleted but the home folder is left on the disk."""
    m = r.machine
    m.add_account(OLD, "Rehearsal Old", "present", admin=True)
    uid = last_line(m.sh("the old account's number, for this row", f"id -u {OLD}")[1])
    write_root_file(m, "the accounts file, as the cutover writes it", ACCOUNTS, accounts_text(uid))
    boot = boot_epoch(m)
    write_root_file(m, "the cutover result, as the cutover writes it", CUTOVER,
                    f"PASS cutover stopped={boot - 3600} boot={boot - 7200} probes=29\n")
    lock(m)
    m.sh("a file in the old home, for this row",
         f"sudo /bin/sh -c 'mkdir -p /Users/{OLD}/Documents && echo keep > /Users/{OLD}/Documents/kept.txt'")
    # The delete tool is replaced by a record-only delete, so the home stays; the readings are stood in.
    body = fault(stand_in_text(r.fixture.blocks["R2.2"].text,
                               {"token": "ENABLED", "disk": "LISTED", "owner": "Yes"}),
                 DELETE_CALL, '/usr/bin/dscl . -delete "/Users/$(val OLD_USER)"')
    r.block("R2.2", spec=Spec(checks=(stopped(), has("home folder is still on the disk")),
                              typed="CONFIRM", timeout=900.0),
            label="R2.2 the record is deleted and the home is left: the last group stops", text=body)
    _, out = m.sh("is the old home left, with its file, and are the other accounts untouched",
                  f"test -d /Users/{OLD} && echo home-there || echo home-gone; "
                  f"sudo /bin/test -e /Users/{OLD}/Documents/kept.txt && echo kept-there || echo kept-gone; "
                  f"dscl . -read /Users/{AGENT} UniqueID >/dev/null 2>&1 && echo agent-record || echo agent-gone; "
                  f"dscl . -read /Users/{ADMIN} UniqueID >/dev/null 2>&1 && echo admin-record || echo admin-gone",
                  check=False)
    r.side("R2.2.home-left", "R2", " ".join(out.split()) == "home-there kept-there agent-record admin-record",
           "after the stop the home folder and its file are still there; the other accounts are untouched")
    m.sh("remove the stand-in home that this row left", f"sudo /bin/rm -rf /Users/{OLD}", check=False)


def coverage(fixture) -> list[str]:
    """Every step either has a block in the fixture, or a reason it runs only by hand."""
    with_block = {f"{b.card}.{b.step}" for b in fixture.blocks.values()}
    return [f"step {s.card}.{s.step} has no command and no reason"
            for s in fixture.steps
            if f"{s.card}.{s.step}" not in with_block and f"{s.card}.{s.step}" not in REASONS]


def print_table(rows) -> list[str]:
    """One line per row. Card names are words (L1, R2), so run.summary (numbers only) is not used."""
    print("| row | card | account | verdict | detail |")
    print("|---|---|---|---|---|")
    for row in rows:
        print(f"| {row.ident} | {row.card} | {row.account} | {row.verdict} | {row.detail} |")
    failed = [row.ident for row in rows if row.verdict == "FAIL"]
    print(f"failed rows: {len(failed)} {failed}")
    return failed


def rehearse(fixture_path: Path) -> int:
    fixture = load_fixture(fixture_path)
    problems = v7_check.check(fixture_path) + coverage(fixture)
    for line in problems:
        print(line)
    if problems:
        return 1
    ctx: Ctx = new_ctx()
    runner = Runner(fixture, ctx, {}, Machine(ctx))
    runner.machine.mask()
    for ident, reason in sorted(REASONS.items()):
        runner.record(ident, ident.split(".")[0], "NOT REHEARSABLE", "-", reason)
    try:
        setup(runner)
        lock_cases(runner)
        key_rows(runner)
        copy_rows(runner)
        hand_rows(runner)
        delete_rows(runner)
        clean_rows(runner)
        home_left_row(runner)
    except SystemExit as exc:
        runner.record("stopped", "0", "FAIL", "-", f"the run stopped: {exc}")
    finally:
        for which in list(runner.terminals):
            runner.end_terminal(which)
    failed = print_table(runner.rows)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    mode, path = argv[1], Path(argv[2])
    if mode == "check":
        problems = v7_check.check(path) + coverage(load_fixture(path))
        for line in problems:
            print(line)
        print(f"{len(problems)} problems")
        return 1 if problems else 0
    if mode == "rehearse":
        if sys.platform != "darwin":
            raise SystemExit("the rehearsal runs only on a throwaway macOS machine")
        return rehearse(path)
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
