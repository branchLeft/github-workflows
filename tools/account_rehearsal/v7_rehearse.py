"""Rehearse the v7 cutover blocks on a throwaway macOS machine, against stand-ins.

Usage: v7_rehearse.py check FIXTURE           static checks (v7_check.py), any machine
       v7_rehearse.py section FIXTURE NAME    one workflow step's blocks; macOS only
       v7_rehearse.py summary FIXTURE         the result table, from the state folder

The machinery is the v6 rehearsal's: the same Runner, Terminal, Machine stand-ins, state folder and
result rows. What is new is which blocks run, what each must print, and what the stand-in stands
in for: the two apps' maker identifiers (the stand-in apps are links to signed apps on the image),
the image's own Google Chrome, the drop folder the agents would make, and the two disk readings the
runner cannot give (Secure Token and Volume Owner), which print what the test sets. A block that
needs a real restart, a real login or GitHub's pages is listed as NOT REHEARSABLE with its reason,
and is never counted as passed. Every STOP case must print its whole STOP sentence.
"""
# ruff: noqa: TRY003

from __future__ import annotations

import difflib
import hashlib
import os
import re
import shlex
import sys
import time
from collections.abc import Callable
from pathlib import Path

import standins as shared
import v7_check
from model import Fixture, Outcome, load_fixture
from run import Runner, load_rows, new_ctx, save_rows, state_dir, summary
from specs import Ctx, Spec, has, lacks, rc0, stopped
from standins import CLT_PY, Machine, home

NOT_REHEARSABLE_V7 = {
    "N1.3": "Docker's install program: the test Mac's Docker is a link to another app, not Docker's own install",
    "N2.1": "GitHub's Runners page and the token page",
    "N3.5": "a real login of the agent account and its virtual machine after a restart",
}

# The stand-in apps are links to apps another maker signed, found on the image; the card's maker
# identifiers are replaced by theirs in the rehearsed text only. The card text is not changed.
# Chrome is the image's own Google Chrome: its team identifier is read from it, not borrowed.
MAKER_SWAPS = {
    "9BNSXJN65R": "DOCKER_TEAM",
    "Q6L2SF6YDW": "CLAUDE_TEAM",
    "EQHXZ8M8AV": "CHROME_TEAM",
}

NAMES_FILE = "/var/db/rehearsal-cards/accounts"
NAME_TOKENS = ("__OLD_USER__", "__OLD_UID__", "__AGENT_USER__", "__NEW_USER__")
STOPS = Spec((stopped(), has(r"^STOP: ")), ())
PROOF = "N3.4"
WRAP_USER = "_branchleftrunbook"
STOP_FILE = "/var/db/rehearsal-cards/cutover-stopped"  # the card's path, renamed by map-v7.json
RESULT_FILE = "/var/db/rehearsal-cards/cutover-result"
RULE_FILE = "/etc/sudoers.d/rehearsal-runbook"  # the card's branchleft-runbook, renamed by map-v7.json
RULE_BEFORE = "/var/db/rehearsal-cards/runbook-rule-before-cutover"
PROBE_PATH = "/usr/local/libexec/branchleft-probes.zsh"
PROBE_DIGEST = "ac9d93ec79429b0e"  # the digest the proof block expects of this file
CARD_V6 = Path(__file__).resolve().parent / "cards" / "os-user-setup-cards-v6.md"
PROOF_TIMEOUT = 1500.0
# The proof block's walk over the program folders as the agent account: 236 s, 239 s and 257 s in the
# passing runs of run 49193762971, and 202 s when the 180 s limit ended it. 540 s is about twice the slowest.
WALK_TIMEOUT = 540.0
READINGS ="/private/tmp/rehearsal-readings"
READINGS_SRC = "/private/tmp/rehearsal-readings-src"
OLD_CRON = "/var/db/rehearsal-cards/old-crontab"  # the card's /var/db/branchleft-cards, renamed
CRON_LINE = "17 3 * * * /usr/bin/true"

# The whole sentence of each STOP the proof and the cutover can print for one check.
T_NOT_ADMIN = "STOP: the old account is still an administrator, or its number changed. Nothing is proved."
T_SUDO = "STOP: the old account still has a sudo rule. Nothing is proved."
T_JOB = "STOP: a job waits in /var/at/jobs. Nothing is proved."
T_CONTROLS = ("STOP: the agent account's checks are not 8 OK. Nothing is proved; "
              "ask Claude in the agent account with the lines.")
T_PROBE = "STOP: the test script is not root's, read-only, with the recorded digest. Nothing is proved."
T_VM = ("STOP: the virtual machine's configuration is not readable as root, has no mounts line, or shares "
        "a folder of this Mac with it. Nothing is proved.")
T_WRITABLE_NEW = "STOP: 1 path(s) became writable since the baseline. Nothing is proved; ask Claude in the agent account with these lines."
T_PROGRAM_FOLDER = ("STOP: the agent account can write where programs are kept. Nothing is proved; ask Claude in "
                    "the agent account with these lines.")
T_PROBES = "STOP: the probes did not all say REFUSED (28 refused of 29 probe lines, 0 other lines). Do not go on."
T_LOG_OUT = ("If you logged in to it after the restart, log it out and paste this block again. "
             "Nothing is proved.")
T_PROGRAM = "STOP: the old account runs a program: LOOK rehearsal-case-program /private/tmp/rehearsal-case-program. " + T_LOG_OUT
T_PROGRAM_BIN = "STOP: the old account runs a program: LOOK sleep /bin/sleep. " + T_LOG_OUT
T_NOT_RESTARTED = "STOP: the Mac has not restarted since the stop in card N3 step 2. Nothing is proved."
T_SCREEN = "STOP: the screen in front belongs to another account. Nothing is proved."
T_KEYS_MISSING = "STOP: card N1 is not done: a key is missing in the agent account. Nothing was changed."
T_FINDER = ("STOP: the old account is still signed in. Switch to it, choose Log Out from the Apple menu, come back "
            "and paste this block again. Nothing was changed.")
T_NO_TOKEN = ("STOP: the new admin account has no Secure Token, so the start-up screen may not offer it after the "
              "restart. Nothing was changed.")
T_NO_OWNER = "STOP: the new admin account is not a Volume Owner on the disk's unlock list. Nothing was changed."
T_RULE_NOT_MOVED = ("STOP: the sudo rule was not moved and the old rule is in place. Nothing else was changed; "
                    "ask Claude in the agent account.")
T_BASELINE = ("STOP: the writable baseline is missing, is not root's, or has changed since card N1 step 5. "
              "Nothing is proved. Ask Claude in the agent account with this line.")
T_KEY_MISSING_N1 = "STOP: a key is missing or is not a plain file. Nothing was copied."
T_KEY_COPY = "STOP: a key could not be copied. Nothing else was copied."
T_PLIST = ("STOP: Docker is installed, but its helper file still names the old account, or does not name the "
           "agent account. Reply on the Desk with this line; the removal stops on it.")
PLIST_PATH = "/Library/LaunchDaemons/com.docker.socket.plist"  # the card's path, as the block names it
PLIST_STAND = "/private/tmp/rehearsal-plist/com.docker.socket.plist"  # a made-up file for the rehearsal
PLIST_PASS = Spec((rc0(), lacks(r"^STOP: ")), ("admin",), None, 180.0)
# N1 step 5: the closing (admin) and the baseline (agent), and the cases of each.
PROGRAM_APP = "/Applications/Rehearsal Case App.app"  # made up: a space in its name, mode 777, an access entry
OWNED_APP = "/Applications/Rehearsal Owned.app"  # made up: owned by the agent account, so its owner can write
BASELINE_FILE = "/var/db/rehearsal-cards/writable-baseline"  # root's record, written by card N1 step 5 (renamed)
BASELINE_SAVED = "/private/tmp/rehearsal-baseline-saved"
RECORD_FILE = "/var/db/rehearsal-cards/closed-folders"  # root's record of what the closings closed (renamed)


def record_lines(r: Runner, label: str) -> int:
    """The number of lines in the closed-folders record (0 if it is absent or empty)."""
    _, out = r.machine.sh(label, f"sudo /bin/sh -c '/usr/bin/wc -l < {RECORD_FILE}' 2>/dev/null || echo 0",
                          check=False, show=False)
    return int(out.strip().splitlines()[-1] or 0)


def record_has(r: Runner, text: str) -> bool:
    """Whether the closed-folders record holds a line with this text."""
    _, out = r.machine.sh(f"the record holds {text} (case)",
                          f"sudo /usr/bin/grep -c -F '{text}' {RECORD_FILE} 2>/dev/null || echo 0",
                          check=False, show=False)
    return int(out.strip().splitlines()[-1] or 0) > 0
# The one admin block also keeps the baseline and makes the folder; map-v7.json renames branchLeft to workspace.
BASELINE_LINES = (has(r"^admin: 0  agent programs: 0$"), has(r"^end of list$"),
                  has(r"^looking for folders that other accounts can change; about three minutes, longer with many programs; nothing prints meanwhile$"),
                  has(r"^walk: [0-9]+ seconds;"), has(r"^closing and checks: [0-9]+ seconds"),
                  has(r"^baseline kept: [0-9]+ writable paths$"), has(r"^folder workspace ready$"),
                  has(r"^seconds for the whole block: [0-9]+$"))
CLOSED_OK = Spec((rc0(), has(r"^closed to other accounts: /Applications/"),
                  has(r"^PASS: program folders closed to other accounts; the list is now empty$"), lacks(r"^STOP"),
                  *BASELINE_LINES), ("admin",), None, 600.0)
NOTHING_TO_CLOSE = Spec((rc0(), has(r"^nothing to close: no program folder is writable"),
                         has(r"^PASS: nothing to close; the list is empty$"), lacks(r"^STOP"),
                         has(r"^looking for folders that other accounts can change; about three minutes, longer with many programs; nothing prints meanwhile$"),
                         has(r"^baseline kept: [0-9]+ writable paths$"), has(r"^folder workspace ready$")),
                        ("admin",), None, 600.0)
SETUP_APP = ("sudo /bin/sh -c 'A=\"/Applications/Rehearsal Case App.app\"; mkdir -p \"$A/Contents/MacOS\" && "
             "chmod 777 \"$A\" \"$A/Contents\" && chmod 755 \"$A/Contents/MacOS\" && "
             "echo one > \"$A/Contents/Info.plist\" && chmod 644 \"$A/Contents/Info.plist\" && "
             "chmod +a \"everyone allow write\" \"$A/Contents/Info.plist\" && "
             "echo two > \"$A/Contents/MacOS/tool\" && chmod 755 \"$A/Contents/MacOS/tool\"'")

SYSADMIN_STANDIN = """#!/bin/sh
# Rehearsal stand-in for the Secure Token reading, which the runner cannot give.
if [ -f /private/tmp/rehearsal-readings/no-token ]; then echo "Secure token is DISABLED for user $2"; else echo "Secure token is ENABLED for user $2"; fi
"""

DISKUTIL_STANDIN = """#!/bin/sh
# Rehearsal stand-in for the disk's unlock list (Volume Owner), which the runner cannot give.
G="$(/usr/bin/dscl . -read /Users/__ADMIN__ GeneratedUID | /usr/bin/awk '{print $2}')"
echo "APFS Logical Volume Users:"
echo "+-- $G"
if [ -f /private/tmp/rehearsal-readings/no-volume-owner ]; then echo "|   Volume Owner: No"; else echo "|   Volume Owner: Yes"; fi
echo "|"
echo "+-- 00000000-0000-0000-0000-000000000000"
echo "|   Volume Owner: No"
"""


def not_rehearsable(runner: Runner, bid: str) -> None:
    """A step the stand-in cannot run: a row with its reason, never a pass."""
    reason = NOT_REHEARSABLE_V7[bid]
    runner.record(bid, bid.split(".")[0], "NOT REHEARSABLE", "-", reason)
    print(f"[{bid}] NOT REHEARSABLE: {reason}", flush=True)


def exact_stop(text: str, timeout: float = WALK_TIMEOUT) -> Spec:
    """The block printed exactly this STOP line, the whole sentence, and ended with a failure."""
    return Spec((stopped(), has("^" + re.escape(text) + "$")), ("admin",), None, timeout)


def listener_stop(port: int) -> Spec:
    """The whole sentence of the service-port check: its prefix, the listener's line, its last words."""
    pattern = rf"^STOP: the old account or a service port listens: .*:{port} \(LISTEN\).*Nothing is proved\."

    def check(o: Outcome, c: Ctx) -> str | None:
        return None if re.search(pattern, o.out, re.MULTILINE | re.DOTALL) else f"no whole STOP sentence /{pattern}/"

    return Spec((stopped(), check), ("admin",), None, PROOF_TIMEOUT)


def names_for(ctx: Ctx) -> dict[str, str]:
    """The four tokens the card's block carries, filled with this machine's accounts."""
    return {
        "__OLD_USER__": ctx.present,
        "__OLD_UID__": ctx.values["OLD_UID"],
        "__AGENT_USER__": ctx.agent,
        "__NEW_USER__": ctx.admin,
    }


def fill(text: str, values: dict[str, str]) -> str:
    for token, value in values.items():
        text = text.replace(token, value)
    return text


def swapped(text: str, ctx: Ctx) -> str:
    text = fill(text, names_for(ctx))
    for card_id, key in MAKER_SWAPS.items():
        text = text.replace(card_id, ctx.values.get(key, card_id))
    return text


def standins(ctx: Ctx, machine: Machine) -> None:
    """The accounts, apps, drop folder and processes the v7 blocks act on, as stand-ins."""
    machine.facts()
    machine.developer_modes()
    machine.sudo_rules()
    machine.add_account(ctx.present, "rehearsal present", "present", admin=True)
    _, uid = machine.sh("the present account's number", f"dscl . -read /Users/{ctx.present} UniqueID")
    ctx.values["OLD_UID"] = uid.split()[-1]
    machine.add_account(ctx.admin, "rehearsal admin", "admin", admin=True)
    machine.admin_home()
    machine.add_account(ctx.agent, "rehearsal agent", "agent", admin=False)
    machine.wrapper()
    machine.present_home()
    machine.signed_apps()
    ctx.values["DOCKER_TEAM"] = ctx.expect.get("team_Docker", "")
    ctx.values["CLAUDE_TEAM"] = ctx.expect.get("team_Claude", "")
    machine.lima_standins()
    # The image's own Google Chrome is what the card copies. Its maker's team identifier is read
    # here, so the card's check is rehearsed against the real signature.
    _, chrome = machine.sh("Google Chrome on the image: its maker's team identifier",
                           "codesign -dv '/Applications/Google Chrome.app' 2>&1 | "
                           "sed -n 's/^TeamIdentifier=//p'", check=False)
    ctx.values["CHROME_TEAM"] = chrome.strip()
    # The image's Chrome carries extended attributes, which codesign refuses ("resource fork,
    # Finder information, or similar detritus"). A copy without them keeps the maker's signature.
    machine.sh("Google Chrome on the image: a copy without extended attributes, same signature",
               "sudo ditto --norsrc --noextattr --noqtn '/Applications/Google Chrome.app' "
               "/private/tmp/chrome-clean.app && sudo rm -rf '/Applications/Google Chrome.app' && "
               "sudo mv /private/tmp/chrome-clean.app '/Applications/Google Chrome.app' && "
               "codesign --verify --deep --strict '/Applications/Google Chrome.app' && "
               "echo 'Google Chrome copy verifies'")
    machine.sh("the drop folder as the agents stage it: mode 700, the non-secret set and digests",
               "sudo install -d -m 700 /Users/Shared/branchleft-handover && "
               "echo 'bundle stand-in' | sudo tee /Users/Shared/branchleft-handover/"
               "workspace-move.bundle >/dev/null && "
               "sudo chmod 644 /Users/Shared/branchleft-handover/workspace-move.bundle && "
               f"sudo chown -R {ctx.present}:staff /Users/Shared/branchleft-handover; ls -l /Users/Shared")
    # Stand-ins for the guard: the package folder with its two files (root's, 644), and the managed settings
    # file naming that folder. The real package is installed by its own install program, not by this card.
    machine.sh("the guard's package and the managed settings file that names it (stand-ins)",
               "sudo install -d -m 755 /usr/local/libexec/branchleft-guardrails && "
               "sudo sh -c 'echo commit > /usr/local/libexec/branchleft-guardrails/commit.txt && "
               "echo tripwire > /usr/local/libexec/branchleft-guardrails/tripwire.py' && "
               "sudo chown root:wheel /usr/local/libexec/branchleft-guardrails/commit.txt "
               "/usr/local/libexec/branchleft-guardrails/tripwire.py && "
               "sudo chmod 644 /usr/local/libexec/branchleft-guardrails/commit.txt "
               "/usr/local/libexec/branchleft-guardrails/tripwire.py && "
               "sudo install -d -m 755 '/Library/Application Support/ClaudeCode' && "
               "sudo sh -c 'echo /usr/local/libexec/branchleft-guardrails > "
               "\"/Library/Application Support/ClaudeCode/managed-settings.json\"'")
    machine.start_background(ctx.present, ["/bin/sh", "-c", "exec sleep 3600"])


def prepared(runner: Runner, bid: str, values: dict[str, str]) -> str:
    """The block's text with its names filled by the given values, then the maker identifiers."""
    return swapped(fill(runner.fixture.blocks[bid].text, values), runner.ctx)


def names_stops(runner: Runner, bid: str, label: str) -> None:
    """The names step with values that must stop it: empty, the agent name is the old account's own,
    and an account that does not exist. Nothing may change in any of them."""
    r = runner
    cases = (
        ("empty names", {t: "" for t in NAME_TOKENS}),
        ("the agent name is the old account's own", {"__AGENT_USER__": r.ctx.present}),
        ("an account that does not exist", {"__OLD_USER__": "no-such-account-xyz",
                                            "__AGENT_USER__": "no-such-account-xyz",
                                            "__OLD_UID__": "999"}),
    )
    for case, values in cases:
        before = r.machine.fingerprint()
        r.block(bid, "admin", text=prepared(r, bid, {**names_for(r.ctx), **values}),
                label=f"{label} (control: {case})", primary=False, spec=STOPS)
        r.side(f"{label} (control: {case}) nothing changed", bid.split(".")[0],
               unchanged(r, before), "the machine's fingerprint is as it was")


def names_file_control(r: Runner, bid: str) -> None:
    """The names file must be root:wheel 644. With it open to all, the block must stop and change nothing."""
    r.machine.sh("the names file opened to all (control set-up)", f"sudo chmod 666 {NAMES_FILE}")
    before = r.machine.fingerprint()
    stops = Spec((stopped(), has(r"names file is missing or is not root:wheel 644")), ())
    r.block(bid, "admin", label=f"{bid} (control: the names file is not root:wheel 644)",
            primary=False, spec=stops)
    r.side(f"{bid} (control: names file) nothing changed", bid.split(".")[0],
           unchanged(r, before), "the machine's fingerprint is as it was")
    r.machine.sh("the names file put back as the card keeps it", f"sudo chmod 644 {NAMES_FILE}")


def without_console(r: Runner, bid: str) -> str:
    """The stand-in's screen belongs to the runner's own login, not to the admin account. As v6 did
    for its step 9.5, the rehearsed run takes that one guard line out; console_control runs it with
    the guard in place, which must stop, so the guard itself is still rehearsed."""
    text = r.fixture.blocks[bid].text
    kept = [line for line in text.splitlines() if "/dev/console" not in line]
    assert len(kept) == len(text.splitlines()) - 1, f"{bid} no longer has one screen guard line"
    return swapped("\n".join(kept), r.ctx)


def console_control(r: Runner, bid: str) -> None:
    stops = Spec((stopped(), has(r"^STOP: the screen in front belongs to another account")), ())
    r.block(bid, "admin", label=f"{bid} (control: the screen in front is another account's)",
            primary=False, spec=stops)


def drop_folder_controls(r: Runner) -> None:
    """The key check of N1 step 2: a key under a harmless name must stop it; a memory note whose
    name is not a key name must pass, and the card's copies are then made."""
    spec_stop = Spec((stopped(), has(r"look like keys in the drop folder")), ())
    r.machine.sh("a key hidden under a harmless name (control set-up)",
                 "sudo sh -c 'echo \"-----BEGIN RSA PRIVATE KEY-----\" > "
                 "/Users/Shared/branchleft-handover/notes.txt'")
    before = r.machine.fingerprint()
    r.block("N1.2", "admin", label="N1.2 (control: a key under a harmless name)", primary=False,
            spec=spec_stop)
    r.side("N1.2 (control: key under a harmless name) nothing copied", "N1",
           unchanged(r, before), "the machine's fingerprint is as it was")
    r.machine.sh("the hidden key removed again (control tear-down)",
                 "sudo rm -f /Users/Shared/branchleft-handover/notes.txt")
    r.machine.sh("a memory note named as the starting set has it (control set-up)",
                 "sudo sh -c 'echo \"a memory note about tokens\" > "
                 "/Users/Shared/branchleft-handover/reference-github-app-tokens.md'")


def fileinfo_standin(r: Runner) -> None:
    """An app copy that carries a Finder information attribute, as the owner's copy may. The card's
    check must still pass it, because it no longer asks for strict verification."""
    r.machine.sh("the image's Google Chrome carries a com.apple.FinderInfo attribute (control set-up)",
                 "sudo xattr -wx com.apple.FinderInfo " + "00" * 32 + " '/Applications/Google Chrome.app' && "
                 "echo 'FinderInfo set on the stand-in Chrome'")


def plist_text(r: Runner) -> str:
    """The Docker block's names line and its helper-file line, by themselves, with the made-up file's path."""
    lines = r.fixture.blocks["N1.3"].text.split("\n")
    pre = next(ln for ln in lines if "read_names_file() {" in ln)
    check = next(ln for ln in lines if PLIST_PATH in ln).replace(PLIST_PATH, PLIST_STAND)
    return "(\n" + pre + "\n" + check + "\n)\n"


def plist_controls(r: Runner) -> None:
    """Card N1 step 3's helper-file line, rehearsed by itself on four made-up files: both names, only the old
    account's name, only the agent's name, and no file. Only the agent's name passes; the others stop."""
    text = plist_text(r)
    cases = [
        ("both names", [r.ctx.present, r.ctx.agent], exact_stop(T_PLIST)),
        ("only the old account's name", [r.ctx.present], exact_stop(T_PLIST)),
        ("only the agent account's name", [r.ctx.agent], PLIST_PASS),
        ("no helper file", None, exact_stop(T_PLIST)),
    ]
    for name, names, spec in cases:
        if names is None:
            r.machine.sh("the made-up helper file: none (control set-up)", f"sudo rm -rf {shlex.quote(os.path.dirname(PLIST_STAND))}")
        else:
            body = "".join(f"<string>{n}</string>\n" for n in names)
            r.machine.sh(f"the made-up helper file: {name} (control set-up)",
                         f"sudo mkdir -p {os.path.dirname(PLIST_STAND)} && "
                         f"sudo /bin/sh -c 'printf \"%s\" \"$1\" > {PLIST_STAND}' sh {shlex.quote(body)}")
        try:
            r.block("N1.3", "admin", label=f"N1.3 (the helper file line: {name})", primary=False,
                    text=text, spec=spec)
        finally:
            r.machine.sh("the made-up helper file removed (control tear-down)",
                         f"sudo rm -rf {os.path.dirname(PLIST_STAND)}", check=False)


def key_controls(r: Runner) -> None:
    """Two red rows for the key copy. A key that is a link to a root-only file stops at the plain-file
    check and copies nothing. A key the old account cannot read stops at its copy, with Permission denied.
    The copy runs as the old account, so a root-only file can never be copied through a link."""
    old, agent = r.ctx.present, r.ctx.agent
    key = f"{home(old)}/.config/branchleft/branchleft-agent.pem"
    keep = "/private/tmp/rehearsal-agent-key-keep"
    rootonly = "/private/tmp/rehearsal-rootonly.pem"
    agent_key = f"{home(agent)}/.config/branchleft/branchleft-agent.pem"
    r.machine.sh("the agent's copies removed, so a control shows what it copies (control set-up)",
                 f"sudo rm -f {agent_key}")
    r.machine.sh("a root-only file that the old account cannot read (control set-up)",
                 f"sudo sh -c 'echo rehearsal-root-only > {rootonly} && chmod 600 {rootonly}'")
    r.machine.sh("the old account's key set aside, and a link to the root-only file in its place (control set-up)",
                 f"sudo mv {key} {keep} && sudo ln -s {rootonly} {key}")
    try:
        before = r.machine.fingerprint()
        r.block("N1.2", "admin", label="N1.2 (control: the old account's key is a link to a root-only file)",
                primary=False, spec=exact_stop(T_KEY_MISSING_N1))
        r.side("N1.2 (control: key is a link) nothing copied", "N1",
               unchanged(r, before), "the machine's fingerprint is as it was")
        _, out = r.machine.sh("the agent's key after the link control: is there a copy",
                              f"sudo test -e {agent_key} && echo PRESENT || echo ABSENT", show=False)
        r.side("N1.2 (control: key is a link): no copy made", "N1", out.strip() == "ABSENT", out.strip())
    finally:
        r.machine.sh("the old account's key put back (control tear-down)",
                     f"sudo rm -f {key} && sudo mv {keep} {key}")
    r.machine.sh("the old account's key made unreadable to the old account (control set-up)",
                 f"sudo chmod 000 {key}")
    try:
        r.block("N1.2", "admin", label="N1.2 (control: the old account cannot read its own key)", primary=False,
                spec=Spec((stopped(), has(r"^" + re.escape(T_KEY_COPY) + "$"), has(r"Permission denied")),
                          ("admin",)))
        _, out = r.machine.sh("the agent's key after the unreadable control: is there a copy",
                              f"sudo test -e {agent_key} && echo PRESENT || echo ABSENT", show=False)
        r.side("N1.2 (control: unreadable key): no copy made", "N1", out.strip() == "ABSENT", out.strip())
    finally:
        r.machine.sh("the old account's key readable again (control tear-down)", f"sudo chmod 600 {key}")
        r.machine.sh("the root-only control file removed", f"sudo rm -f {rootonly}", check=False)


def prepare_apple_helper(r: Runner) -> None:
    """Starts a program of the agent account that is an Apple helper: its path is under /bin, the
    folder the card's count leaves out. The card must not stop for it."""
    r.machine.start_background(r.ctx.agent, ["/bin/sleep", "3600"])


def end_apple_helper(r: Runner) -> None:
    r.machine.sh("the agent account's helper ended (control tear-down)",
                 f"sudo pkill -KILL -u {r.ctx.agent}", check=False)


def copy_keys_back(r: Runner, label: str) -> None:
    """Stand-in for card N1 step 2's key copy, which the N1 go-back before the cutover undoes: the
    keys are copied back from the present account's copies, as root, with the owner and mode set."""
    agent, old = r.ctx.agent, r.ctx.present
    agent_home, old_home = home(agent), home(old)
    r.machine.sh(label,
                 f"sudo /bin/sh -c 'install -d -o {agent} -g staff -m 700 {agent_home}/.config "
                 f"{agent_home}/.config/branchleft && for n in branchleft-agent.pem "
                 f"branchleft-reviewer.pem; do install -o {agent} -g staff -m 600 "
                 f"{old_home}/.config/branchleft/$n {agent_home}/.config/branchleft/$n; done'"
                 f" && sudo ls -l {agent_home}/.config/branchleft")


def install_readings(r: Runner) -> None:
    """The two disk readings the runner cannot give, as stand-ins that print what a flag file says."""
    src = Path(READINGS_SRC)
    src.mkdir(parents=True, exist_ok=True)
    (src / "sysadminctl").write_text(SYSADMIN_STANDIN, encoding="utf-8")
    (src / "diskutil").write_text(DISKUTIL_STANDIN.replace("__ADMIN__", r.ctx.admin), encoding="utf-8")
    r.machine.sh("the two disk readings the runner cannot give: stand-ins that print what a flag file says",
                 f"sudo install -d -m 755 {READINGS} && sudo install -o root -m 755 {READINGS_SRC}/sysadminctl "
                 f"{READINGS}/sysadminctl && sudo install -o root -m 755 {READINGS_SRC}/diskutil "
                 f"{READINGS}/diskutil && sudo rm -f {READINGS}/no-token {READINGS}/no-volume-owner")


def flag(r: Runner, name: str, on: bool) -> None:
    path = f"{READINGS}/{name}"
    r.machine.sh(f"the reading flag {name} {'set' if on else 'cleared'} (control set-up)",
                 f"sudo touch {path}" if on else f"sudo rm -f {path}", check=False)


def n32_text(r: Runner) -> str:
    """Card N3 step 2 as the rehearsal runs it: no screen guard (the runner's screen is its own) and
    the two disk readings read from the stand-ins."""
    text = without_console(r, "N3.2")
    return text.replace("/usr/sbin/sysadminctl", f"{READINGS}/sysadminctl").replace(
        "/usr/sbin/diskutil", f"{READINGS}/diskutil")


def rule_digest(r: Runner, label: str) -> str:
    _, out = r.machine.sh(label, f"sudo shasum -a 256 {RULE_FILE} | awk '{{print $1}}'", show=False)
    return out.strip()


def cron_setup(r: Runner) -> None:
    old = r.ctx.present
    r.machine.sh("the old account's cron table: one job (control set-up)",
                 f"sudo sh -c 'echo \"{CRON_LINE}\" > /private/tmp/rehearsal-cron && "
                 f"/usr/bin/crontab -u {old} /private/tmp/rehearsal-cron && rm -f /private/tmp/rehearsal-cron' && "
                 f"sudo /usr/bin/crontab -u {old} -l")


def cron_gone_and_saved(r: Runner, label: str) -> None:
    old = r.ctx.present
    _, out = r.machine.sh(label,
                          f"sudo /usr/bin/crontab -u {old} -l 2>&1 | grep -q 'no crontab' && echo GONE || echo LEFT; "
                          f"sudo test -s {OLD_CRON} && echo SAVED || echo NOT-SAVED", check=False, show=False)
    got = out.strip().splitlines()
    r.side(label, "N3", got == ["GONE", "SAVED"], f"got {got}")


def account_state(r: Runner, label: str, admin: str) -> None:
    """The old account is the owner's personal account after the move: it must stay usable. Read: in the
    admin group or not, its shell, whether the directory calls it disabled, and one command run as it."""
    old = r.ctx.present
    _, out = r.machine.sh(label, f"dseditgroup -o checkmember -m {old} admin 2>/dev/null | cut -d' ' -f1; "
                          f"dscl . -read /Users/{old} UserShell | awk '{{print $2}}'; "
                          f"sudo pwpolicy -u {old} -getpolicy 2>&1 | grep -qi disabled && echo DISABLED || echo ENABLED; "
                          f"sudo su - {old} -c 'echo RUNS' 2>/dev/null | tail -1", check=False, show=False)
    got = out.split()
    r.side(label, "N3", got == [admin, "/bin/zsh", "ENABLED", "RUNS"], f"got {got}")


def cron_back(r: Runner, label: str) -> None:
    old = r.ctx.present
    _, out = r.machine.sh(label, f"sudo /usr/bin/crontab -u {old} -l 2>&1", check=False, show=False)
    r.side(label, "N3", CRON_LINE in out, out.strip()[:120])


def n32_stop(r: Runner, label: str, text: str, stop_text: str) -> None:
    before = r.machine.fingerprint()
    r.block("N3.2", "admin", label=label, primary=False, text=text, spec=exact_stop(stop_text))
    r.side(f"{label}: nothing changed", "N3", unchanged(r, before),
           "the machine's fingerprint is as it was")


def finder_control(r: Runner) -> None:
    """The old account still signed in (a stand-in Finder program of the old account): the block must
    stop before it changes anything. Its stand-in is a copy of sleep named Finder."""
    old = r.ctx.present
    folder = "/private/tmp/rehearsal-case-finder"
    r.machine.sh("the old account's stand-in Finder (control set-up)",
                 f"sudo mkdir -p {folder} && sudo install -o {old} -m 755 /bin/sleep {folder}/Finder")
    r.machine.start_background(old, [f"{folder}/Finder", "3600"])
    try:
        n32_stop(r, "N3.2 (control: the old account still signed in, a stand-in Finder)", n32_text(r), T_FINDER)
    finally:
        r.machine.sh("the stand-in Finder ended (control tear-down)",
                     f"sudo pkill -KILL -f {folder}/Finder; sudo rm -rf {folder}", check=False)


def mid_stop(r: Runner, pre: str) -> None:
    """The rule cannot be moved in (the folder is immutable), so the move stops after the saved copy was
    taken. The folder, not the rule file, is locked: a locked file would be copied with its flag by cp -p.
    Pasted twice: the saved copy must still be the original rule; the owner's fix then lets it move."""
    r.machine.sh("the sudoers folder made unchangeable (a stand-in for a move that fails part way)",
                 "sudo chflags uchg /etc/sudoers.d")
    try:
        n32_stop(r, "N3.2 (control: the move stops part way, the first paste)", n32_text(r), T_RULE_NOT_MOVED)
        r.side("N3.2 (after the first paste): the rule is still the original", "N3",
               rule_digest(r, "the rule's digest after the first paste") == pre, "the digest is as before")
        n32_stop(r, "N3.2 (control: the move stops part way, pasted again)", n32_text(r), T_RULE_NOT_MOVED)
        r.side("N3.2 (after the second paste): the saved rule is the original", "N3",
               rule_digest(r, "the saved rule's digest after the second paste")
               == r.machine.sh("the saved copy's digest", f"sudo shasum -a 256 {RULE_BEFORE} | awk '{{print $1}}'",
                               show=False)[1].strip(), "the saved copy matches the rule before the cutover")
    finally:
        r.machine.sh("the sudoers folder made changeable again (the owner's fix)",
                     "sudo chflags nouchg /etc/sudoers.d", check=False)


def cutover_section(r: Runner) -> None:
    """Card N3 step 2: each check of the block is made bad on its own, then the block runs and its go-back."""
    install_readings(r)
    # The keys were taken back by the N1 go-back before this section, so the block must stop for them.
    before = r.machine.fingerprint()
    r.block("N3.2", "admin", label="N3.2 (control: no keys in the agent account)", primary=False,
            text=n32_text(r), spec=exact_stop(T_KEYS_MISSING))
    r.side("N3.2 (control: no keys) nothing changed", "N3", unchanged(r, before),
           "the machine's fingerprint is as it was")
    copy_keys_back(r, "the agent account's keys copied back (stand-in for card N1 step 2, which the go-back took away)")
    names_file_control(r, "N3.2")
    console_control(r, "N3.2")
    finder_control(r)
    flag(r, "no-token", True)
    try:
        n32_stop(r, "N3.2 (control: no Secure Token)", n32_text(r), T_NO_TOKEN)
    finally:
        flag(r, "no-token", False)
    flag(r, "no-volume-owner", True)
    try:
        n32_stop(r, "N3.2 (control: not a Volume Owner)", n32_text(r), T_NO_OWNER)
    finally:
        flag(r, "no-volume-owner", False)
    cron_setup(r)
    pre = rule_digest(r, "the sudo rule's digest before the cutover")
    mid_stop(r, pre)
    r.block("N3.2", "admin", label="N3.2", text=n32_text(r))
    cron_gone_and_saved(r, "N3.2: the old account's cron table is removed and saved, not empty")
    account_state(r, "N3.2: the old account is usable and not an administrator", "no")
    r.block("N3.2.2", "admin", label="N3.2 go-back (puts the rule and the administrator right back)")
    r.side("N3.2 go-back: the rule is the original, byte for byte", "N3",
           rule_digest(r, "the rule's digest after the go-back") == pre, "the digest is as before the cutover")
    cron_back(r, "N3.2 go-back: the old account's cron table is back")
    account_state(r, "N3.2 go-back: the old account is an administrator again", "yes")
    r.block("N3.2", "admin", label="N3.2 (again after the go-back)", primary=False, text=n32_text(r))


# ------------------------------------------------------------------ card N3 step 4: the proof
PROOF_OK = (
    rc0(), has(r"^restarted after the stop: yes$"), has(r"^old account has no cron table: yes$"),
    has(r"^old account: not an administrator, no sudo rule, no waiting job$"),
    has(r"^old account runs nothing: yes$"),
    has(r"^agent account checks: 8 OK$"),
    has(r"^test script: root, read-only, recorded digest$"),
    has(r"^no listener of the old account, and no service port$"),
    has(r"^virtual machine: no folder of this Mac is shared into it$"),
    has(r"^29 of 29 refused$"), has(r"^writable check: nothing under the program folders$"),
    has(r"^writable paths new since the baseline: 0$"),
    has(r"^writable check: no new writable path$"),
    has(r"^PASS cutover stopped=\d+ boot=\d+ probes=29$"),
    has(r"^PASS: cutover-result written$"),
)


def boot_seconds(r: Runner) -> int:
    _, out = r.machine.sh("the runner's boot time", "/usr/sbin/sysctl -n kern.boottime")
    match = re.search(r"sec = (\d+)", out)
    if match is None:
        raise SystemExit(f"no boot time in {out!r}")
    return int(match.group(1))


def stop_time(r: Runner, value: int, label: str) -> None:
    r.machine.sh(label, f"sudo /bin/sh -c 'echo {value} > {STOP_FILE}' && sudo cat {STOP_FILE}")


def probe_body() -> str:
    """The probe file as the v6 card writes it: the lines of its heredoc, without the card's indent."""
    lines = CARD_V6.read_text(encoding="utf-8").split("\n")
    start = next(i for i, ln in enumerate(lines)
                 if "<<'PROBES'" in ln and "branchleft-probes.zsh" in ln) + 1
    body: list[str] = []
    for ln in lines[start:]:
        if ln.strip() == "PROBES":
            break
        body.append(ln[3:] if ln.startswith("   ") else ln)
    return "\n".join(body) + "\n"


def install_probes(r: Runner, label: str) -> None:
    body = probe_body()
    digest = hashlib.sha256(body.encode()).hexdigest()[:16]
    if digest != PROBE_DIGEST:
        raise SystemExit(f"the probe file in the card has digest {digest}, not {PROBE_DIGEST}")
    tmp = Path("/private/tmp/rehearsal-probes-body")
    tmp.write_text(body, encoding="utf-8")
    r.machine.sh(label, f"sudo install -o root -g wheel -m 444 {tmp} {PROBE_PATH} && rm -f {tmp} && "
                 f"ls -l {PROBE_PATH} && shasum -a 256 {PROBE_PATH}")


def lima_config(r: Runner, text: str, label: str) -> None:
    """The virtual machine's configuration file in the agent account's home (a stand-in for limactl's)."""
    r.machine.sh(label, f"mkdir -p $HOME/.lima/ghrunner && printf '%b' '{text}' > "
                 "$HOME/.lima/ghrunner/lima.yaml && ls -l $HOME/.lima/ghrunner/lima.yaml",
                 user=r.ctx.agent)


def clt_python(r: Runner) -> None:
    link = os.path.realpath(sys.executable)
    r.machine.sh("the Command Line Tools python3.9 that the runbook's sudo rule runs: a link to this "
                 "rehearsal's python, unless the image has one",
                 f"test -x {CLT_PY} || {{ sudo mkdir -p {os.path.dirname(CLT_PY)} && "
                 f"sudo ln -s {link} {CLT_PY}; }}; ls -l {CLT_PY} && {CLT_PY} --version")


def result_check(r: Runner, label: str, stop: int, boot: int) -> None:
    _, out = r.machine.sh(f"{label}: the result file's owner, mode and line",
                          f"sudo stat -f '%Su:%Sg %Lp' {RESULT_FILE} && sudo cat {RESULT_FILE}",
                          check=False)
    got = out.strip().splitlines()
    want = ["root:wheel 644", f"PASS cutover stopped={stop} boot={boot} probes=29"]
    r.side(f"{label}: result file", "N3", got == want, f"file as {got}; the card expects {want}")


def proof_run(r: Runner, label: str, primary: bool, stop: int, boot: int) -> None:
    r.block(PROOF, "admin", label=label, primary=primary, text=without_console(r, PROOF),
            spec=Spec(PROOF_OK, ("admin",), None, PROOF_TIMEOUT))
    result_check(r, label, stop, boot)


def proof_case(r: Runner, label: str, spec: Spec, setup: Callable[[], object],
               teardown: Callable[[], object]) -> None:
    """One check made bad on its own: the block must STOP with its whole sentence, and no result file is left."""
    r.machine.sh(f"{label}: a result file from an earlier run (control set-up)",
                 f"sudo /bin/sh -c 'echo stale > {RESULT_FILE}'")
    try:
        setup()
        r.block(PROOF, "admin", label=f"N3.4 case: {label}", primary=False,
                text=without_console(r, PROOF), spec=spec)
    finally:
        teardown()
    _, out = r.machine.sh(f"{label}: is there a result file",
                          f"sudo test -e {RESULT_FILE} && echo PRESENT || echo ABSENT", show=False)
    r.side(f"N3.4 case: {label}: no result file", "N3", out.strip() == "ABSENT", out.strip())


def proof_section(r: "V7Runner") -> None:
    r.keep_going = True  # every case runs, so one red case does not hide the cases after it
    old, agent = r.ctx.present, r.ctx.agent
    program = "/private/tmp/rehearsal-case-program"
    agent_key = f"{home(agent)}/.config/branchleft/branchleft-agent.pem"
    agent_home = home(agent)
    # Control: the stop time that card N3 step 2 wrote is after this boot, so the block must stop at
    # its restart check and write no result.
    r.block(PROOF, "admin", label="N3.4 (control: no restart since the stop, so it stops)",
            primary=False, spec=exact_stop(T_NOT_RESTARTED))
    # The only stand-in for the restart: a stop time an hour before this runner's boot.
    boot = boot_seconds(r)
    stop = boot - 3600
    stop_time(r, stop, "the restart stand-in: the stop time is an hour before this runner's boot")
    console_control(r, PROOF)
    install_probes(r, "the probe file: the card's own content, root, read-only")
    lima_config(r, "mounts: []\\n", "the VM's configuration: no folder mounts (a stand-in for limactl's file)")
    clt_python(r)
    # A real Mac always has system listeners; this keeps the card's listener list non-empty on the runner.
    r.machine.standin_binaries()
    r.machine.listen(agent, "redis-server", 7002)
    time.sleep(2)

    proof_run(r, "N3.4 (the proof, first run)", True, stop, boot)
    proof_run(r, "N3.4 (the proof, second run)", False, stop, boot)
    lima_config(r, "images:\\n- location: https://example.invalid/image.img\\nmounts: []\\n",
                "the VM's configuration: an image location under images, no mounts (a stand-in file)")
    proof_run(r, "N3.4 (the proof, an image location under images but no mounts)", False, stop, boot)
    lima_config(r, "mounts: []\\n", "the VM's configuration: no folder mounts again")

    def run_program(argv: list[str]) -> Callable[[], None]:
        def start() -> None:
            r.machine.start_background(old, argv)
        return start

    def stop_old() -> None:
        r.machine.sh("the old account's programs ended (case tear-down)",
                     f"sudo pkill -KILL -u {old}; sudo rm -f {program}", check=False)

    def install_program() -> None:
        r.machine.sh("a program of the old account, from outside the system folders (case set-up)",
                     f"sudo install -o {old} -m 755 /bin/sleep {program}")

    proof_case(r, "a program of the old account runs", exact_stop(T_PROGRAM),
               lambda: (install_program(), run_program([program, "3600"])()), stop_old)
    proof_case(r, "a program of the old account in a system folder (/bin/sleep)", exact_stop(T_PROGRAM_BIN),
               run_program(["/bin/sleep", "600"]), stop_old)
    proof_case(r, "still an administrator", exact_stop(T_NOT_ADMIN),
               lambda: r.machine.sh("the old account put back in the admin group (case set-up)",
                                    f"sudo dseditgroup -o edit -a {old} -t user admin"),
               lambda: r.machine.sh("the old account out of the admin group again (case tear-down)",
                                    f"sudo dseditgroup -o edit -d {old} -t user admin", check=False))
    proof_case(r, "a sudo rule of the old account", exact_stop(T_SUDO),
               lambda: r.machine.sh("a sudo rule for the old account (case set-up)",
                                    f"sudo sh -c 'echo \"{old} ALL = (root) NOPASSWD: /usr/bin/true\" > "
                                    f"/etc/sudoers.d/rehearsal-old-rule && chmod 440 /etc/sudoers.d/rehearsal-old-rule "
                                    f"&& visudo -c >/dev/null'"),
               lambda: r.machine.sh("the sudo rule for the old account removed (case tear-down)",
                                    "sudo rm -f /etc/sudoers.d/rehearsal-old-rule && sudo visudo -c >/dev/null",
                                    check=False))
    proof_case(r, "a waiting job", exact_stop(T_JOB),
               lambda: r.machine.sh("a job waits in /var/at/jobs (case set-up)",
                                    "sudo mkdir -p /var/at/jobs && sudo sh -c 'echo rehearsal > /var/at/jobs/rehearsal-job'"),
               lambda: r.machine.sh("the waiting job removed (case tear-down)",
                                    "sudo rm -f /var/at/jobs/rehearsal-job", check=False))
    proof_case(r, "a control fails (the agent account's App key is unreadable)", exact_stop(T_CONTROLS),
               lambda: r.machine.sh("the agent account's App key unreadable (case set-up)",
                                    f"sudo chmod 000 {agent_key}"),
               lambda: r.machine.sh("the agent account's App key readable again (case tear-down)",
                                    f"sudo chmod 600 {agent_key}", check=False))
    proof_case(r, "the probe file changed by one byte", exact_stop(T_PROBE),
               lambda: r.machine.sh("one byte added to the probe file (case set-up)",
                                    f"sudo /bin/sh -c 'printf \" \" >> {PROBE_PATH}'"),
               lambda: install_probes(r, "the probe file put back as the card has it (case tear-down)"))

    def listen_port() -> None:
        r.machine.standin_binaries()
        r.machine.listen(agent, "redis-server", 5432)
        # Wait until the stand-in listens; if it never does, show its own error text, not a silent pass.
        for _ in range(30):
            _, found = r.machine.sh("the stand-in listener on 5432 (case set-up)",
                                    "sudo /usr/sbin/lsof -nP -iTCP:5432 -sTCP:LISTEN", check=False, show=False)
            if "LISTEN" in found:
                return
            time.sleep(1)
        _, err = r.machine.sh("the stand-in listener's own error text (case set-up)",
                              "cat /private/tmp/rehearsal-listen-5432.log 2>&1; sudo ps -axo user,command | grep -i redis-server",
                              check=False)
        raise SystemExit(f"the stand-in listener on 5432 did not start: {err.strip()[:400]}")

    proof_case(r, "a service port listens (5432, of the agent account)", listener_stop(5432),
               listen_port,
               lambda: r.machine.sh("the listener on the service port ended (case tear-down)",
                                    "sudo pkill -KILL -f '127.0.0.1 5432'", check=False))
    proof_case(r, "a folder of this Mac shared into the VM", exact_stop(T_VM),
               lambda: lima_config(r, 'mounts:\\n- location: "/Users/Shared"\\n',
                                   "a folder of this Mac shared into the VM (case set-up)"),
               lambda: lima_config(r, "mounts: []\\n", "no shared folder (case tear-down)"))
    proof_case(r, "an override file in the VM's configuration folder", exact_stop(T_VM),
               lambda: r.machine.sh("an override file for the VM (case set-up)",
                                    f"sudo mkdir -p {agent_home}/.lima/_config && "
                                    f"sudo sh -c 'echo override > {agent_home}/.lima/_config/override.yaml'"),
               lambda: r.machine.sh("the override file removed (case tear-down)",
                                    f"sudo rm -rf {agent_home}/.lima/_config", check=False))
    proof_case(r, "a new writable path", exact_stop(T_WRITABLE_NEW),
               lambda: r.machine.sh("a new writable folder under /Library (case set-up)",
                                    "sudo /bin/sh -c 'mkdir -p /Library/rehearsal-case-writable && "
                                    "chmod 777 /Library/rehearsal-case-writable'"),
               lambda: r.machine.sh("the new writable folder removed (case tear-down)",
                                    "sudo rm -rf /Library/rehearsal-case-writable", check=False))
    # Made after the baseline, so the block's own program-folder check must stop it (not the new-path check).
    proof_case(r, "a writable path under a program folder, made after the baseline", exact_stop(T_PROGRAM_FOLDER),
               lambda: r.machine.sh("a writable folder under /Applications, made after the baseline (case set-up)",
                                    "sudo sh -c 'mkdir -p /Applications/rehearsal-case-after-baseline && "
                                    "chmod 777 /Applications/rehearsal-case-after-baseline'"),
               lambda: r.machine.sh("the folder removed (case tear-down)",
                                    "sudo rm -rf /Applications/rehearsal-case-after-baseline", check=False))
    proof_case(r, "one probe says REACHED", exact_stop(T_PROBES),
               lambda: r.machine.sh("Applications writable by others (case set-up)", "sudo chmod o+w /Applications"),
               lambda: r.machine.sh("Applications not writable by others again (case tear-down)",
                                    "sudo chmod o-w /Applications", check=False))
    proof_case(r, "the guard on commands the agents run is missing (its commit.txt is gone)", exact_stop(T_CONTROLS),
               lambda: r.machine.sh("the guard's commit.txt moved aside (case set-up)",
                                    "sudo mv /usr/local/libexec/branchleft-guardrails/commit.txt "
                                    "/private/tmp/rehearsal-commit.txt"),
               lambda: r.machine.sh("the guard's commit.txt put back (case tear-down)",
                                    "sudo mv /private/tmp/rehearsal-commit.txt "
                                    "/usr/local/libexec/branchleft-guardrails/commit.txt", check=False))
    proof_case(r, "the writable baseline changed after card N1 step 5 (one line added as root)",
               exact_stop(T_BASELINE),
               lambda: r.machine.sh("the baseline saved, and one line added to it (case set-up)",
                                    f"sudo /bin/sh -c 'cp -p {BASELINE_FILE} {BASELINE_SAVED} && "
                                    f"echo /private/tmp/rehearsal-added >> {BASELINE_FILE}'"),
               lambda: r.machine.sh("the baseline put back as it was (case tear-down)",
                                    f"sudo /bin/sh -c 'cp -p {BASELINE_SAVED} {BASELINE_FILE} && "
                                    f"rm -f {BASELINE_SAVED}'", check=False))
    proof_run(r, "N3.4 (after the cases: the state is as it was)", False, stop, boot)


def snapshot(r: Runner, label: str) -> tuple[dict[str, str], list[str]]:
    """The octal mode of each item of the made-up app, and the access entries of its Info.plist."""
    script = (f"find '{PROGRAM_APP}' -exec /usr/bin/stat -f '%Lp %N' {{}} + ; "
              f"/bin/ls -lde '{PROGRAM_APP}/Contents/Info.plist'")
    _, out = r.machine.sh(label, script, show=False)
    modes = {m.group(2): m.group(1) for m in re.finditer(r"^(\d{3,4}) (.+)$", out, re.MULTILINE)}
    return modes, re.findall(r"^ +\d+: .*$", out, re.MULTILINE)


def closed_as_expected(before: dict[str, str], after: dict[str, str]) -> str | None:
    """Only the group and other write bits went, and nothing else changed its mode."""
    if set(before) != set(after):
        return "the items changed: " + ", ".join(sorted(set(before) ^ set(after)))
    for path, mode in before.items():
        if after[path] != "%o" % (int(mode, 8) & ~0o022):
            return f"{path}: mode {mode} became {after[path]}"
    return None


def program_folders(r: Runner) -> None:
    """N1 step 5 on the image as it is, a second run, and the cases: an owned folder, a made-up app."""
    agent = r.ctx.agent
    agent_home = home(agent)
    # The access entries of the program folders GitHub's image opens, as the closing will meet them.
    r.machine.sh("the ACLs of the program folders GitHub's image opens (ls -led, before the closing)",
                 "ls -led /Applications/Xcode.app /Applications/Docker.app /Applications/Ollama.app "
                 "/Applications/Xcode.app/Contents 2>&1; true", check=False)
    # The image as it is: its program folders are writable to the agent account, so the closing changes them.
    r.block("N1.5", "admin")
    r.block("N1.5", "admin", label="N1.5 (the second run changes nothing)", primary=False, spec=NOTHING_TO_CLOSE)
    before_owned = record_lines(r, "the record's line count before the owned folder's stop (case)")
    # Case: a folder the agent account owns stays writable whatever the mode, so the closing must stop.
    r.machine.sh("a folder the agent account owns (case set-up)",
                 f"sudo /bin/sh -c 'mkdir -p \"{OWNED_APP}\" && chmod 755 \"{OWNED_APP}\" && "
                 f"chown {agent} \"{OWNED_APP}\"'")
    r.block("N1.5", "admin", label="N1.5 (a folder the agent account owns: it stops)", primary=False,
            spec=Spec((stopped(), has(r"^still writable, owned by the agent account: /Applications/Rehearsal Owned\.app$"),
                       has(r"^STOP: 1 path\(s\) stay writable")), ("admin",), None, 600.0))
    _, out = r.machine.sh("the baseline after the owned folder's stop (case)",
                          f"sudo /bin/sh -c 'test -e {BASELINE_FILE} && echo PRESENT || echo ABSENT'",
                          show=False)
    r.side("N1.5 (owned folder): no baseline kept", "N1", out.strip() == "ABSENT", out.strip())
    r.machine.sh("the owned folder removed (case tear-down)", f"sudo rm -rf \"{OWNED_APP}\"", check=False)
    # Case: a run stopped after the closing, pasted again with nothing left to close, ends in PASS and the
    # record still holds what the stopped run wrote (the owned folder) and what the first run wrote.
    r.block("N1.5", "admin", label="N1.5 (pasted again after the stop: PASS, nothing left to close)",
            primary=False, spec=NOTHING_TO_CLOSE)
    after_owned = record_lines(r, "the record's line count after the stopped run pasted again (case)")
    r.side("N1.5 (stopped, then pasted again): the record is complete", "N1",
           before_owned > 0 and after_owned >= before_owned and record_has(r, "Rehearsal Owned.app"),
           f"{before_owned} lines before the stop, {after_owned} after the paste")
    # Case: a 777 app with a space in its name and an access entry is closed; its other modes do not change.
    r.machine.sh("an app with a space in its name, mode 777, and an access entry (case set-up)", SETUP_APP)
    before, _ = snapshot(r, "the made-up app's modes before the closing (case)")
    r.block("N1.5", "admin", label="N1.5 (an app with a space in its name, mode 777, an access entry)", primary=False,
            spec=Spec((rc0(), has(r"^closed to other accounts: /Applications/Rehearsal Case App\.app \(3 items\)$"),
                       has(r"^PASS: program folders closed to other accounts; the list is now empty$"),
                       lacks(r"^STOP")), ("admin",), None, 600.0))
    after, acl = snapshot(r, "the made-up app's modes after the closing (case)")
    problem = closed_as_expected(before, after)
    r.side("N1.5 (made-up app): only the write bits of other accounts went", "N1", problem is None,
           problem or f"{len(before)} items")
    no_entry = not any("allow" in line and "write" in line for line in acl)
    r.side("N1.5 (made-up app): the access entry is gone", "N1", no_entry, " ".join(acl) or "none")
    before_second = record_lines(r, "the record's line count before the second run (case)")
    r.block("N1.5", "admin", label="N1.5 (the second run changes nothing, made-up app)", primary=False,
            spec=NOTHING_TO_CLOSE)
    after_second = record_lines(r, "the record's line count after the second run (case)")
    r.side("N1.5 (a second run keeps the first list)", "N1",
           before_second > 0 and after_second >= before_second and record_has(r, "Rehearsal Case App.app"),
           f"{before_second} lines before the second run, {after_second} after")
    again, _ = snapshot(r, "the made-up app's modes after the second run (case)")
    r.side("N1.5 (made-up app): the second run changes no mode", "N1", again == after,
           "same modes" if again == after else "modes changed by the second run")
    r.machine.sh("the made-up app removed (case tear-down)", f"sudo rm -rf \"{PROGRAM_APP}\"", check=False)
    # The baseline is needed by the proof: take it again on the image as it now is.
    # The baseline is needed by the proof: the closing writes it again, now that the made-up app is gone.
    r.block("N1.5", "admin", label="N1.5 (the baseline taken again for the proof)", primary=False,
            spec=NOTHING_TO_CLOSE)


def run_section(runner: Runner, name: str) -> None:
    r = runner
    if name == "setup":
        standins(r.ctx, r.machine)
        r.record("setup", "0", "PASS", "-", "stand-ins made")
    elif name == "names":
        names_stops(r, "N1.1", "N1.1")
        # An Apple helper of the agent account runs while the card's count is taken: the card must not stop.
        prepare_apple_helper(r)
        r.block("N1.1", "admin", label="N1.1 (an Apple helper of the agent account is running)")
        end_apple_helper(r)
        # The names are kept once: a second run must stop before anything is written.
        r.block("N1.1", "admin", label="N1.1 (control: run again, the names are already kept)",
                primary=False, spec=Spec((stopped(), has(r"STOP: the names are already kept")), ()))
    elif name == "keys":
        drop_folder_controls(r)
        fileinfo_standin(r)
        r.block("N1.2", "admin", label="N1.2 (an app with a Finder information attribute)")
        key_controls(r)
        r.block("N1.2", "admin", label="N1.2 (the second run)", primary=False)
        plist_controls(r)
        not_rehearsable(r, "N1.3")
    elif name == "agent":
        program_folders(r)
    elif name == "register":
        r.block("N2.2", "admin", typed="EMPTY", label="N2.2 (control: no code)",
                primary=False, spec=STOPS)
        r.block("N2.2", "admin", typed="RUNNER_TOKEN")
        not_rehearsable(r, "N2.1")
        # The card's N1 go-back only works while the old account is still an administrator, so it
        # runs here, before the cutover, as the card allows; after the cutover it would refuse.
        r.block("N1.gb", "admin")
    elif name == "cutover":
        cutover_section(r)
    elif name == "proof":
        proof_section(r)
        not_rehearsable(r, "N3.5")
    elif name == "gobacks":
        r.block("N2.gb", "admin")
    else:
        raise SystemExit(f"no section {name}")


def specs_v7(ctx: Ctx) -> dict[str, Spec]:
    return {
        "N1.1": Spec((rc0(), has(r"^names kept$"), has(r"^agent account: admin groups 0, programs running 0$"),
                      has(r"^Docker is as its maker signed it$")), ("admin",)),
        "N1.2": Spec((rc0(), has(r"drop folder: no key-like file"),
                      has(r"both keys copied; their digests match the originals"),
                      has(r"Claude copy is as its maker signed it"),
                      has(r"Chrome copy is as its maker signed it"), lacks(r"PRIVATE KEY")),
                     ("admin",)),
        "N1.5": CLOSED_OK,
        "N2.2": Spec((rc0(), has(r"Runner successfully added"), has(r"active \(running\)"),
                      has(r"PASS: runner added")), ("admin",), None, 900.0),
        "N3.2": Spec((rc0(), has(r"^old account is signed out$"),
                      has(r"^new admin account: Secure Token and Volume Owner$"),
                      has(r"^both keys are in the agent account$"), has(r"^CHECKS PASSED: nothing has been changed yet$"),
                      has(r"^old account's cron table kept$"), has(r"^rule moved to the agent account$"),
                      has(r"^agent account holds the rule; the old account does not$"),
                      has(r"^old account is an ordinary account now; its files are kept$"),
                      has(r"^nothing besides system helpers$"),
                      has(r"^PASS: the old account runs nothing; stop time kept$")), ("admin",)),
        "N3.2.2": Spec((rc0(), has(r"^N3 go-back done: rule and administrator right are back; the old account's programs are not brought back$")),
                       ("admin",)),
        "N1.gb": Spec((rc0(), has(r"N1 go-back done")), ("admin",)),
        "N2.gb": Spec((rc0(), has(r"N2 go-back done")), ("admin",)),
    }


class V7Machine(Machine):
    """The stand-ins the v7 cards assume: the card's own names where the proof reads them."""

    HOME_MODE = "700"  # a macOS user's home folder is private to its owner, as the probes assume

    def wrapper(self) -> None:
        # The probe file excludes the wrapper's sudo rule by the card's own account name.
        shared.WRAP = WRAP_USER
        super().wrapper()

    def present_home(self) -> None:
        super().present_home()
        # The probe file excludes the two App keys by the card's own path and names.
        self.sh("the present account's App keys at the card's own path, as the probe file names them",
                """
umask 022
/bin/mkdir -p "$HOME/.config/branchleft"
/usr/bin/openssl genrsa -out "$HOME/.config/branchleft/branchleft-agent.pem" 2048 2>/dev/null
/usr/bin/openssl genrsa -out "$HOME/.config/branchleft/branchleft-reviewer.pem" 2048 2>/dev/null
/bin/chmod 600 "$HOME/.config/branchleft/"*.pem
ls -l "$HOME/.config/branchleft"
""", user=self.ctx.present)


def unchanged(r: Runner, before: str) -> bool:
    """True when the machine's fingerprint is as it was; otherwise print each line that differs."""
    after = r.machine.fingerprint()
    if after == before:
        return True
    print("the machine's fingerprint changed; differing lines (before, then after):", flush=True)
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", n=0, lineterm=""):
        print(f"  {line}", flush=True)
    return False


class V7Runner(Runner):
    """The v6 Runner, with each block's names and maker identifiers filled for the stand-in's."""

    keep_going = False  # True in the proof section: a timed-out case is a FAIL row and the next case runs

    def block(self, bid: str, account: str | None = None, **kwargs):  # type: ignore[override]
        if "text" not in kwargs or kwargs["text"] is None:
            kwargs["text"] = swapped(self.fixture.blocks[bid].text, self.ctx)
        outcome = super().block(bid, account, **kwargs)
        if outcome.timed_out:
            # A block still running at its limit keeps changing the machine: end its processes. Outside the
            # proof section the section stops here, so that no later section runs on a half-changed Mac.
            # In the proof section the case's tear-down runs (proof_case's finally) and the next case goes on.
            ended: list[int] = []
            for term in list(self.terminals.values()):
                ended += term.kill_tree()
            self.terminals.clear()
            print(f"[{bid}] timed out: ended {len(ended)} process(es)", flush=True)
            if not self.keep_going:
                print("the section stops here", flush=True)
                raise SystemExit(f"timed out waiting for the next prompt in [{bid}]")
        return outcome


def rehearse_section_v7(fixture: Fixture, name: str) -> int:
    state = state_dir()
    ctx_path, rows_path = state / "ctx.json", state / "rows.json"
    ctx = new_ctx() if name == "setup" else Ctx.from_json(ctx_path.read_text())
    runner = V7Runner(fixture, ctx, specs_v7(ctx), V7Machine(ctx))
    runner.rows = load_rows(rows_path)
    before = len(runner.rows)
    runner.machine.mask()
    code = 0
    try:
        run_section(runner, name)
    except SystemExit as exc:
        print(f"::error::section {name} stopped: {exc}", flush=True)
        runner.record(f"section {name}", "0", "FAIL", "-", f"stopped: {exc}")
        code = 1
    finally:
        for which in list(runner.terminals):
            runner.end_terminal(which)
        ctx_path.write_text(ctx.to_json())
        ctx_path.chmod(0o600)
        save_rows(rows_path, runner.rows)
    failed = [row.ident for row in runner.rows[before:] if row.verdict == "FAIL"]
    print(f"\nsection {name}: {len(runner.rows) - before} rows, failed: {failed}", flush=True)
    return 1 if (failed or code) else 0


def main(argv: list[str]) -> int:
    mode, fixture_path = argv[1], Path(argv[2])
    fixture = load_fixture(fixture_path)
    if mode == "check":
        return v7_check.main(["v7_check.py", str(fixture_path)])
    if sys.platform != "darwin":
        raise SystemExit("the rehearsal runs only on a throwaway macOS machine")
    if mode == "section":
        return rehearse_section_v7(fixture, argv[3])
    if mode == "summary":
        return summary(load_rows(state_dir() / "rows.json"), fixture)
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
