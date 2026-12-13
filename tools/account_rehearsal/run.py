"""Rehearse the account-move cards' command blocks, in card order, against stand-ins.

  run.py check FIXTURE          every block has a check, every step without a command a reason
  run.py rehearse FIXTURE       the rehearsal, on a throwaway macOS machine only
"""
# ruff: noqa: TRY003

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import guards
from model import Block, Fixture, Outcome, load_fixture
from shell import Terminal
from specs import (Check, Ctx, Spec, call, empty, exact, git_sign_in_spec, has, lacks, make_specs,
                   nlines, nonzero_total, rc0, stopped, total_of)
from standins import COMMIT, WORK_PATH, Machine, home, make_password
from vmstandin import STANDIN_VM

STEP0_CARDS = ('7', '8', '9', '12', '13', '14', '15', '16', '17', '18')

NOT_REHEARSABLE = {
    "1.1": "Proton Pass entry in a browser", "1.2": "Proton Pass web page in a browser",
    "1.3": "System Settings toggle (Control Center)",
    "1.4": "System Settings Add Account sheet; the stand-in is made by sysadminctl from a "
           "script, so its home, secure token and UID come from that, not from the pane",
    "1.8": "Fast User Switching and the first-login setup screens",
    "2.6": "System Settings toggle (Control Center)",
    "3.1": "browser download of Chrome", "3.2": "Finder and a disk image",
    "3.3": "Chrome Web Store and a Proton sign-in", "3.4": "claude.ai and Desk sign-in",
    "3.5": "GitHub sign-in",
    "4.1": "Proton Pass entry in a browser", "4.2": "Proton Pass web page in a browser",
    "9.6": "a restart: stood in for by closing and reopening the new admin terminal, which "
           "loses its variables; FileVault unlock and launchd respawn are not rehearsable",
    "14.1": "System Settings panes (Full Disk Access and App Management); a hosted runner has "
            "neither. What they guard against, a refused change inside an app, is rehearsed by "
            "making one file immutable (the rows marked control in card 14)",
    "10.1": "the first GUI login of the agent account; stood in for by a terminal as that "
            "account",
    "10.4": "System Settings panes and an administrator dialog",
    "10.6": "read-and-acknowledge text only",
    "11.1": "Claude sign-in with an emailed code", "11.2": "a Claude Code session",
    "11.3": "Chrome and Claude in Chrome",
    "12.8": "a Claude session using computer use on a screen",
    "12.11": "pasting into the Desk answer box",
    "13.1": "a Claude session starting services; stood in for by listeners of the same names "
            "on the three ports, started as the agent account",
    "15.6": "GitHub's New self-hosted runner page in a browser; the token is made there",
    "15.11": "GitHub Settings page in a browser",
    "16.2": "GitHub job log page in a browser",
    "16.5": "GitHub Settings page in a browser", "16.6": "GitHub pull request page in a browser",
    "17.16": "read-and-acknowledge text only",
    "17.30": "System Settings switches (Full Disk Access and App Management)",
    "14.13": "read-and-acknowledge text only",
    "17.24": "a restart and the FileVault unlock",
    "18.2": "provider console", "18.3": "provider console", "18.4": "provider console",
    "18.5": "provider console", "18.6": "provider console", "18.7": "provider console",
    "18.8": "Claude Console in a browser", "18.9": "provider console",
    "19.1": "Proton Pass entry in a browser", "19.2": "Proton Pass web page in a browser",
    "19.7": "a later sitting that is a different card",
    "6a.1": "the lead's Desk card, read in a browser", "6a.2": "a handover branch, read in Chrome",
    "6a.4": "a Desk answer, given in a browser",
    "6a.5": "quitting Claude and Terminal from the Dock and the person menu",



}
REHEARSED_AS = {"1.5": "0.shell", "6a.0": "7.0", "6a.3": "17.4"}
SPECIAL = {"0.shell", "10.3", "10.5"}
SESSION_OF = {"present account": "present", "new admin account": "admin", "agent account": "agent"}
STATUS_ORDER = ("PASS", "PASS*", "FAIL", "NOT REHEARSABLE")


@dataclass
class Row:
    ident: str
    card: str
    verdict: str
    account: str
    detail: str
    primary: bool = True


@dataclass
class Runner:
    fixture: Fixture
    ctx: Ctx
    specs: dict[str, Spec]
    machine: Machine
    terminals: dict[str, Terminal] = field(default_factory=dict)
    rows: list[Row] = field(default_factory=list)

    # ------------------------------------------------------------------ sessions
    def terminal(self, which: str) -> Terminal:
        user = {"present": self.ctx.present, "admin": self.ctx.admin, "agent": self.ctx.agent}[which]
        existing = self.terminals.get(which)
        if existing is not None and existing.alive():
            return existing
        term = Terminal(user, home(user), self.ctx.pw[which], self.ctx.admin,
                        self.ctx.secrets, WORK_PATH)
        self.terminals[which] = term
        return term

    def end_terminal(self, which: str) -> None:
        term = self.terminals.pop(which, None)
        if term is not None:
            term.close()

    # ------------------------------------------------------------------ recording
    def record(self, ident: str, card: str, verdict: str, account: str, detail: str,
               primary: bool = True) -> None:
        self.rows.append(Row(ident, card, verdict, account, detail, primary))

    def judge(self, outcome: Outcome, checks: tuple[Check, ...]) -> tuple[str, str]:
        self.ctx.notes.clear()
        problems: list[str] = []
        if outcome.timed_out:
            problems.append("timed out waiting for the next prompt")
        if outcome.dead:
            problems.append("the terminal closed")
        for check in checks:
            problem = check(outcome, self.ctx)
            if problem:
                problems.append(problem)
        if problems:
            return "FAIL", "; ".join(problems)
        if self.ctx.notes:
            return "PASS*", "; ".join(self.ctx.notes)
        return "PASS", ""

    def show(self, ident: str, account: str, block: Block | None, text: str,
             outcome: Outcome, verdict: str, detail: str) -> None:
        print(f"::group::[{ident}] as {account}: {verdict}", flush=True)
        if block is not None and block.good:
            print(f"card says: {block.good}", flush=True)
        print(f"$ {text}", flush=True)
        for line in outcome.out.splitlines()[:120]:
            print(f"  | {line}", flush=True)
        print(f"  exit={outcome.rc} prompts answered={outcome.prompts}", flush=True)
        if detail:
            print(f"  {verdict}: {detail}", flush=True)
        print("::endgroup::", flush=True)
        if verdict == "FAIL":
            print(f"::error::[{ident}] {detail}", flush=True)

    # ------------------------------------------------------------------ blocks
    def account_of(self, block: Block, forced: str | None) -> str:
        if forced:
            return forced
        for key, which in SESSION_OF.items():
            if block.tag.startswith(key):
                return which
        return "admin"

    def block(self, bid: str, account: str | None = None, *, typed: str | None = None,
              key: str | None = None, label: str | None = None, primary: bool = True,
              text: str | None = None, spec: Spec | None = None) -> Outcome:
        card_of = bid.split(".", maxsplit=1)[0]
        done = self.__dict__.setdefault("step0_done", set())
        if primary and card_of in STEP0_CARDS and not bid.endswith(".0") and card_of not in done:
            done.add(card_of)
            self.block(f"{card_of}.0", "admin")
        block = self.fixture.blocks[bid]
        which = self.account_of(block, account)
        use = spec or self.specs[key or bid]
        body = text if text is not None else block.text
        value = None
        if use.typed is not None or typed is not None:
            name = typed or use.typed or ""
            value = "\n".join(self.ctx.values.get(part, part) for part in name.split("+"))
        # "" types an empty line (a blank passphrase); it is never stored in ctx.pw, because every
        # value there is a secret the log scrubs, and an empty secret would scrub every character.
        answers = tuple("" if a == "" else self.ctx.pw[a] for a in use.answers)
        ident = label or bid
        print(f"\n=== [{ident}] card {block.card} step {block.step}, as {which} ===", flush=True)
        print(f"block text:\n{body}", flush=True)
        outcome = self.terminal(which).run(body, answers=answers, typed=value,
                                           timeout=use.timeout)
        self.ctx.good = block.good
        verdict, detail = self.judge(outcome, use.checks)
        self.show(ident, which, block, body, outcome, verdict, detail)
        self.record(ident, block.card, verdict, which, detail or " ".join(outcome.prompts), primary)
        return outcome

    def not_rehearsable(self, step: str) -> None:
        card = step.split(".", maxsplit=1)[0]
        self.record(step, card, "NOT REHEARSABLE", "-", NOT_REHEARSABLE[step])
        print(f"[{step}] NOT REHEARSABLE: {NOT_REHEARSABLE[step]}", flush=True)

    def side(self, ident: str, card: str, passed: bool, detail: str, note: bool = False) -> None:
        verdict = "PASS*" if (passed and note) else ("PASS" if passed else "FAIL")
        print(f"[{ident}] extra check: {verdict}: {detail}", flush=True)
        if not passed:
            print(f"::error::[{ident}] {detail}", flush=True)
        self.record(ident, card, verdict, "-", detail, primary=False)

    # ------------------------------------------------------------------ helpers for checks
    def gone(self, ident: str, card: str, name: str, text: str) -> None:
        _, out = self.machine.sh(f"is {name} gone", f"dscl . -read /Users/{name} 2>&1 | head -2; "
                                 f"ls -ld /Users/{name} 2>&1; dscl . -list /Groups | grep -c "
                                 f"'^{name}$'", check=False)
        no_record = "does not exist" in out or "eDSRecordNotFound" in out
        no_home = "No such file" in out
        self.side(ident, card, no_record and no_home,
                   f"{text}: account record gone={no_record}, home gone={no_home}")


def heredoc_digest(text: str) -> str:
    lines = text.splitlines()
    body = lines[1:-1]
    return hashlib.sha256(("\n".join(body) + "\n").encode()).hexdigest()


def visible_prompt(raw: str) -> list[str]:
    lines = []
    for ln in raw.replace("\r\n", "\n").split("\n"):
        seg = ln.split("\r")[-1].rstrip()
        if seg.strip():
            lines.append(seg)
    return lines


def probe_labels(block: Block) -> list[str]:
    return re.findall(r'^P "([^"]+)"', block.text, re.MULTILINE)


# ===================================================================== the scenario
def sec_setup1(r: Runner) -> None:
    """The stand-in machine, the rules block and card 1."""
    c, m = r.ctx, r.machine
    m.facts()
    m.developer_modes()
    m.sudo_rules()
    m.add_account(c.present, "rehearsal present", "present", admin=True)
    _, uid = m.sh("the present account's UID", f"dscl . -read /Users/{c.present} UniqueID",
                  check=False)
    c.uid_delta = int(uid.split()[-1]) - 501 if uid.split()[-1].isdigit() else 1
    c.expect["present_uid"] = uid.split()[-1]
    c.values["OLD_UID"] = uid.split()[-1]
    m.xcode()
    m.wrapper()
    m.present_home()
    m.services_present()
    m.signed_apps()
    _, ctl = m.sh("control: an admin account is asked for a password, as on the owner's Mac",
                  f"sudo -n -u {c.present} /usr/bin/sudo -n true; echo rc=$?", check=False)
    if "password is required" not in ctl:
        raise SystemExit("stand-in broken: an admin account was not asked for a password")
    _, console = m.sh("who owns the console", "/usr/bin/stat -f '%Su' /dev/console", check=False)
    c.console_user = console.strip()
    c.probe_labels = probe_labels(r.fixture.blocks["5.5"])

    # ---- the rules block and card 1
    present = r.terminal("present")
    shown = visible_prompt(present.run_nested(r.fixture.blocks["0.shell"].text))
    bare = "bare `%`" in r.fixture.blocks["0.shell"].good
    ok = shown == ["%"] if bare else (
        len(shown) == 1 and re.fullmatch(r"\S+%", shown[0]) is not None)
    r.record("0.shell", "0", "PASS" if ok else "FAIL", "present",
             "" if ok else f"the clean shell printed {shown!r}, the card says a bare % prompt")
    print(f"[0.shell] clean shell printed {shown!r}", flush=True)
    for step in ("1.1", "1.2", "1.3", "1.4"):
        r.not_rehearsable(step)
    m.add_account(c.admin, "rehearsal admin", "admin", admin=True)
    m.admin_home()
    r.record("1.5", "1", "PASS" if ok else "FAIL", "present",
             "the clean shell block of the rules, as 0.shell")
    r.block("1.6", "present")
    r.block("1.7", "present")
    m.add_account("rehearsal-scratch1", "scratch one", "scratch1", admin=True)
    _, su = m.sh("the scratch account's number", "id -u rehearsal-scratch1", show=False)
    scratch_uid = su.strip()
    _, ru = m.sh("the runner's own account's number (older than the present account's)",
                 "id -u runner", show=False)
    present_uid = c.expect["present_uid"]
    stops = Spec((stopped(), has(r"^STOP: ")), (), "x")
    for case, typed in (("empty", "EMPTY+EMPTY"), ("its own account", f"{c.present}+{present_uid}"),
                        ("root with 0", "root+0"),
                        ("an older account (the runner's)", f"runner+{ru.strip()}"),
                        ("the right name with another number", f"rehearsal-scratch1+{int(scratch_uid) + 1}"),
                        ("an account that does not exist", "no-such-account-xyz+999"),
                        ("the full name of your own account", "rehearsal present+" + present_uid)):
        before = m.fingerprint()
        r.block("1.gb", "present", typed=typed, label=f"1.gb (control: {case})", primary=False,
                spec=stops)
        r.side(f"1.gb (control: {case}) nothing changed", "1", m.fingerprint() == before,
               "the machine's fingerprint (accounts, owners, marks, homes) is as it was")
    # green: an upper-case spelling of the right account passes as its short name
    r.block("1.gb", "present", typed=f"REHEARSAL-SCRATCH1+{scratch_uid}",
            label="1.gb (a scratch admin account, its short name typed in upper case)")
    r.gone("1.gb.x", "1", "rehearsal-scratch1", "card 1 go-back: deletes the account and its home")
    r.block("1.6", "present", label="1.6 (typed again after the go-back)", primary=False)
    r.not_rehearsable("1.8")


def sec_2_4(r: Runner) -> None:
    """Cards 2, 3 and 4."""
    c, m = r.ctx, r.machine
    r.terminal("admin")
    r.block("2.1")
    r.block("2.2")
    r.block("2.3")
    r.block("2.4")
    r.block("2.5")
    r.not_rehearsable("2.6")
    _, git = m.sh("which git and python now", "/usr/bin/xcode-select -p; /usr/bin/python3 "
                  "--version; /usr/bin/xcrun --find git", check=False)
    r.side("2.x", "2", "/Library/Developer/CommandLineTools" in git, f"the Mac's developer folder is now Apple's tools: {git!r}")
    for step in ("3.1", "3.2", "3.3", "3.4", "3.5", "4.1", "4.2"):
        r.not_rehearsable(step)

    # ---- card 4: names that already exist are refused before anything is made
    nofail = Spec((rc0(), empty()), (), "x")
    for case, name in (("the present account's name", c.present),
                       ("the present account's name in upper case", c.present.upper()),
                       ("the full name of the present account", "rehearsal present"),
                       ("root", "root")):
        before = m.fingerprint()
        r.block("4.3", typed=name, label=f"4.3 (control: {case})", primary=False, spec=nofail)
        r.block("4.4", label=f"4.4 (control: {case})", primary=False,
                spec=Spec((stopped(), has(r"^STOP: ")), ()))
        r.block("4.5", label=f"4.5 (control: {case})", primary=False,
                spec=Spec((stopped(), has(r"^STOP: ")), ()))
        r.side(f"4.5 (control: {case}) nothing was made", "4", m.fingerprint() == before,
               "the machine's fingerprint (accounts, owners, marks, homes) is as it was")
    r.block("4.3")
    r.block("4.4")
    r.block("4.5")
    _, marker = m.sh("the number step 5 saved", f"sudo cat {MARKS}/agent-account-number; "
                     f"sudo ls -l {MARKS}/agent-account-number; id -u {c.agent}", check=False)
    mlines = marker.splitlines()
    r.side("4.x1", "4", bool(mlines) and mlines[0] == mlines[-1] and "-rw-------" in marker,
           f"step 5 saved the new account's number in a file only root can read: {marker!r}")
    r.block("4.6")
    _, home_view = m.sh("the agent account's home as sysadminctl made it",
                        f"ls -lde {home(c.agent)}", check=False)
    r.side("4.x", "4", True, f"agent home after sysadminctl: {home_view}", note=True)
    term = r.terminal("admin")
    stop4 = Spec((stopped(), has(r"^STOP: ")), ("admin",))
    for case, name in (("the present account (an administrator, not made by this card)", c.present),
                       ("the account you are logged in to", c.admin),
                       ("an account that does not exist", "no-such-account-xyz"),
                       ("the agent account in upper case, which is the right account", None)):
        if name is None:
            continue
        term.run(f"AGENT_USER='{name}'; export AGENT_USER", timeout=60.0)
        before = m.fingerprint()
        r.block("4.gb", label=f"4.gb (control: {case})", primary=False, spec=stop4)
        r.side(f"4.gb (control: {case}) nothing deleted", "4", m.fingerprint() == before,
               "the machine's fingerprint (accounts, owners, marks, homes) is as it was")
    term.run(f"AGENT_USER='{c.agent}'; export AGENT_USER", timeout=60.0)
    _, agent_uid = m.sh("the agent account's number", f"id -u {c.agent}", show=False)
    m.sh("pretend step 5 saved another number", f"echo {int(agent_uid) + 7} | sudo tee "
         f"{MARKS}/agent-account-number >/dev/null")
    before = m.fingerprint()
    r.block("4.gb", label="4.gb (control: the saved number is not this account's number)",
            primary=False, spec=stop4)
    r.side("4.gb (control: the saved number is not this account's number) nothing deleted", "4",
           m.fingerprint() == before, "the machine's fingerprint (accounts, owners, marks, "
           "homes) is as it was")
    m.sh("put the number step 5 saved back", f"echo {agent_uid.strip()} | sudo tee "
         f"{MARKS}/agent-account-number >/dev/null")
    hide_marker(r, "agent-account-number", lambda: r.block(
        "4.gb", label="4.gb (control: no number was saved by step 5)", primary=False, spec=stop4))
    _, still4 = m.sh("the agent account still exists after the refusals", f"id -u {c.agent}",
                     check=False)
    r.side("4.gb (controls) the agent account is still there", "4", still4.strip().isdigit(),
           f"id -u {c.agent}: {still4.strip()!r}")
    r.block("4.gb", label="4.gb (the card's go-back, on the agent account just made)")
    r.gone("4.gb.x", "4", c.agent, "card 4 go-back: deletes the account and its home")
    r.block("4.3", label="4.3 (typed again after the go-back)", primary=False)
    r.block("4.5", label="4.5 (again after the go-back)", primary=False)
    r.block("4.6", label="4.6 (again after the go-back)", primary=False)


def sec_5_6(r: Runner) -> None:
    """Cards 5 and 6."""
    c, m = r.ctx, r.machine
    r.block("5.1")
    r.block("5.2")
    r.block("5.3")
    r.block("5.4")
    r.block("5.5")
    out = r.block("5.6")
    digest = next((ln.split()[0] for ln in out.lines if re.match(r"^[0-9a-f]{64}\s", ln)), "")
    c.digest16 = digest[:16]
    want = heredoc_digest(r.fixture.blocks["5.5"].text)
    r.side("5.x", "5", digest == want,
            f"the file written by the pasted heredoc has the digest of the card's lines: "
            f"{digest[:16]} against {want[:16]}")
    r.block("5.7")
    r.block("5.8")
    r.block("5.9")

    # ---- card 6
    r.block("6.1")
    r.block("6.2")
    r.block("6.3")
    r.block("6.4")
    r.block("6.5")
    r.block("6.gb.i1", "admin", label="6.gb (the card's go-back)", primary=False)
    _, modes6 = m.sh("the two homes after the card 6 go-back",
                     f"ls -ld {home(c.admin)} {home(c.present)}", check=False)
    r.side("6.x", "6", all(ln.startswith("drwxr-xr-x") for ln in modes6.splitlines()
                           if ln.startswith("d")) and modes6.count("drwxr-xr-x") == 2,
           f"after the go-back both homes are 755: {modes6!r}")
    r.block("6.4", label="6.4 (sealed again)", primary=False)


def sec_7(r: Runner) -> None:
    """Card 7."""
    c, m = r.ctx, r.machine
    r.block("7.1")
    # card 6a steps 6 and 7 need the present account's name and number, which card 7 step 1 set
    r.block("6a.6")
    r.block("6a.7")
    for step in ("7.2", "7.3", "7.4", "7.5", "7.6", "7.7", "7.8"):
        r.block(step)
    _, modes = m.sh("modes and owners of what the pipes wrote",
                    f"sudo find {home(c.agent)}/.config {home(c.agent)}/workspace-move.bundle "
                    f"-maxdepth 2 -exec stat -f '%Su:%Sg %Sp %N' {{}} +", check=False)
    bad = [ln for ln in modes.splitlines() if not ln.startswith(f"{c.agent}:")]
    files = [ln for ln in modes.splitlines() if " -rw" in ln or " -r" in ln]
    r.side("7.x1", "7", not bad and all(" -rw-------" in ln for ln in files) and bool(files),
            f"files made by `sudo -u A cat | sudo -u B tee` under umask 077: {modes!r}")
    for step in ("7.9", "7.10"):
        r.block(step)
    git_sign_in(r)
    for step in ("7.12", "7.13", "7.14", "7.v"):
        r.block(step)
    _, modes2 = m.sh("modes of the tar-copied folders",
                     f"sudo find {home(c.agent)}/.claude -maxdepth 4 -exec stat -f "
                     f"'%Su:%Sg %Sp %N' {{}} +", check=False)
    bad2 = [ln for ln in modes2.splitlines() if not ln.startswith(f"{c.agent}:")]
    r.side("7.x2", "7", not bad2 and "memory" in modes2,
            f"files made by `sudo -u A tar | sudo -u B tar`: {modes2!r}")
    r.block("7.gb", "admin", label="7.gb (the card's go-back)", primary=False)
    _, left = m.sh("what the go-back left", f"sudo ls -A {home(c.agent)}", check=False)
    _, config_left = m.sh("what the go-back left in .config", f"sudo ls -A {home(c.agent)}/.config",
                          check=False)
    r.side("7.x3", "7", all(x not in left for x in ("workspace", ".claude", ".gitconfig")) and not
           config_left.strip(),
           f"after the go-back the agent home holds: {left!r}; its .config holds: {config_left!r}")
    # card 7 step 11 is not repeated: the clone it reads is made again from the bundle, and its
    # helper is the stand-in's old one until the helper is replaced, which only the first pass did
    for step in ("7.5", "7.6", "7.7", "7.8", "7.9", "7.10", "7.12", "7.13", "7.14"):
        r.block(step, label=f"{step} (again after the go-back)", primary=False)


def git_sign_in(r: Runner) -> None:
    """Card 7 step 11, with the helper first too old, then current, as merging the helper's pull
    request would make it."""
    c, m = r.ctx, r.machine
    helper = f"{home(c.agent)}/workspace/.claude/hooks/agent_token.py"
    r.block("7.11")
    _, before = m.sh("nothing written to the agent account's git config by the refusal",
                     f"sudo test -e {home(c.agent)}/.gitconfig && echo written || echo nothing written",
                     check=False)
    r.side("7.x4", "7", before.strip().splitlines()[-1:] == ["nothing written"],
           f"after the refusal: {before.strip()!r}")
    m.sh("the stand-in for merging the helper pull request: the clone's helper answers 2 to "
         "helper-version",
         f"sudo -H -u {c.agent} /bin/sh -c 'echo \"print(2)\" > {helper}'")
    r.block("7.11", spec=git_sign_in_spec(c), label="7.11 (again, with the helper current)")
    _, cfg = m.sh("the sign-in as the agent account's git config holds it",
                  f"sudo -H -u {c.agent} /usr/bin/git config --global --get-all credential.helper; "
                  f"sudo -H -u {c.agent} /usr/bin/git config --global --get "
                  f"credential.https://github.com.helper", check=False)
    lines = cfg.splitlines()
    r.side("7.x5", "7", len(lines) >= 2 and lines[0] == "" and lines[1].startswith(
        '!/usr/bin/python3 "$HOME/workspace/.claude/hooks/agent_token.py" git-credential'),
           f"read back with git config: {lines!r}")


def sec_8_9(r: Runner) -> None:
    """Cards 8 and 9."""
    c, m = r.ctx, r.machine
    for step in ("8.1", "8.2", "8.3", "8.4"):
        r.block(step)
    # refusal: a rule file that fails the syntax check is never installed, and sudo still works
    bad_rule = "/Users/Shared/rehearsal-bad-rule"
    m.sh("write a rule file that fails the syntax check", f"echo 'Defaults ((((' > {bad_rule}")
    bad_text = r.fixture.blocks["8.4"].text.replace('sh "$TMP"', f'sh "{bad_rule}"')
    assert bad_text != r.fixture.blocks["8.4"].text, "8.4 no longer ends with sh \"$TMP\""
    r.block("8.4", text=bad_text, label="8.4 (refusal: an invalid rule file is not installed)",
            primary=False, spec=Spec((call(lambda o, cc: None if o.rc != 0 else
                                           "the check passed an invalid file"),
                                      has(r"syntax error")), ("admin",)))
    sudo_ok = r.terminal("admin").run("/usr/bin/sudo -v && echo sudo still works",
                                      answers=(r.ctx.pw["admin"],), typed=None, timeout=60.0)
    r.side("8.x3", "8", sudo_ok.rc == 0 and "sudo still works" in sudo_ok.out,
           f"after the refused install sudo still runs: rc {sudo_ok.rc}")
    m.sh("remove the scratch rule file", f"rm -f {bad_rule}")
    for step in ("8.5", "8.6"):
        r.block(step)
    r.block("8.gb", "admin", label="8.gb (the card's go-back)", primary=False)
    _, rule = m.sh("the rule after the go-back", "sudo cat /etc/sudoers.d/rehearsal-runbook",
                   check=False)
    r.side("8.x", "8", re.search(rf"^{re.escape(c.present)} ALL = \(_rehearsalwrap\)", rule, re.MULTILINE)
            is not None, f"the present account holds the rule again: {rule.splitlines()[-1:]!r}")
    for step in ("8.3", "8.4", "8.5", "8.6"):
        r.block(step, label=f"{step} (again after the go-back)", primary=False)

    # ---- card 9
    for step in ("9.1", "9.2", "9.3", "9.4", "9.4.2"):
        r.block(step)
    # step 5 stops when the screen in front belongs to another account: the runner's console is
    # its own login, so the card refuses here and nothing is ended; then the same step with only
    # that console check taken out, so the kill itself is rehearsed
    guard = ('if [ "$(/usr/bin/stat -f %Su /dev/console)" != "$(/usr/bin/id -un)" ]; then echo '
             '"STOP: the screen in front belongs to another account. Nothing was ended."; false; else ')
    text95 = r.fixture.blocks["9.5"].text
    assert guard in text95 and "; }; fi" in text95, "9.5 no longer has the console guard"
    r.block("9.5", text=text95, label="9.5 (refusal: the screen in front belongs to another account)",
            spec=Spec((has(r"^STOP: the screen in front belongs to another account"),), ("admin",)))
    bare95 = text95.replace(guard, "").replace("; }; fi", "; }")
    r.block("9.5", text=bare95, label="9.5 (the kill, with the console check taken out: the runner has no screen)")
    m.sh("what still runs as the present account after the kill",
         f"/bin/ps -U {c.present} -o pid,ppid,stat,etime,command; "
         f"/usr/bin/pgrep -l -u {c.present}", check=False)
    _, mark = m.sh("the stopped mark card 9 step 5 left", "sudo cat /var/db/rehearsal-cards/"
                   "card-9-stopped; sudo ls -l /var/db/rehearsal-cards/card-9-stopped", check=False)
    r.side("9.x1", "9", re.match(r"^\d{10}\n-rw-r--r--\s+1 root\s+wheel", mark) is not None,
           f"the mark holds the time in seconds and belongs to root: {mark!r}")
    r.not_rehearsable("9.6")
    r.end_terminal("present")
    r.end_terminal("admin")
    r.terminal("admin")
    for step in ("9.7", "9.8"):
        r.block(step)
    process_controls(r, "9", "9.8")


def sec_10_13(r: Runner) -> None:
    """Cards 10 to 13."""
    c, m = r.ctx, r.machine
    r.not_rehearsable("10.1")
    r.terminal("agent")
    # the card's commands file, as the new admin account saved it: its digest is step 2's first check
    m.sh("save the card 10 commands file as the new admin account",
         f"sudo sh -c 'echo rehearsal > /Users/Shared/card-10-commands.txt && chown {c.admin} /Users/Shared/card-10-commands.txt'")
    r.block("10.2")
    r.block("10.2.2")
    run_codesign(r)
    r.not_rehearsable("10.4")
    docker = r.block("10.5", spec=Spec((lambda o, cc: None,)))
    if docker.out.strip()[:1].isdigit():
        r.rows[-1].verdict = "PASS"
    else:
        r.rows[-1].verdict = "NOT REHEARSABLE"
        r.rows[-1].detail = (f"Docker is not installed on the runner; the command printed "
                             f"{docker.out!r}")
    r.not_rehearsable("10.6")
    for step in ("11.1", "11.2", "11.3"):
        r.not_rehearsable(step)
    m.agent_work()
    for step in ("12.1", "12.2", "12.3", "12.4", "12.5", "12.6", "12.7"):
        r.block(step)
    r.not_rehearsable("12.8")
    r.block("12.9")
    r.block("12.9.2")
    api_key_control(r)
    r.block("12.10")
    r.not_rehearsable("12.11")
    r.block("12.12")
    r.block("12.gb.i1", primary=False, label="12.gb (the go-back removes the mark)")
    r.block("12.12", primary=False, label="12.12 (again after the go-back)")
    r.not_rehearsable("13.1")
    m.services_agent()
    r.block("13.2")
    r.block("13.3")
    r.block("13.4")


def fresh_terminal(r: Runner, which: str) -> Terminal:
    """A new shell as one account that has typed nothing yet: no values, no definitions."""
    user = {"present": r.ctx.present, "admin": r.ctx.admin, "agent": r.ctx.agent}[which]
    return Terminal(user, home(user), r.ctx.pw[which], r.ctx.admin, r.ctx.secrets, WORK_PATH)


def sec_guards(r: Runner) -> None:
    """Every block that uses a typed value, run once with every value empty; then the wrong accounts.

    A block that passes is one that printed a STOP line, ended with a failure, and left the
    fingerprint of the machine (accounts, owners, modes, the marks, the homes) as it was.
    """
    c, m = r.ctx, r.machine
    first = r.fixture.blocks["4.3"].text
    definitions = first[:first.index("read -r")]
    terms: dict[str, Terminal] = {}

    def term(which: str) -> Terminal:
        if which not in terms:
            terms[which] = fresh_terminal(r, which)
            terms[which].run(definitions, timeout=60.0)
        return terms[which]

    def attempt(ident: str, card: str, which: str, text: str, note: str) -> None:
        before = m.fingerprint()
        reads = text.count("read -r")
        out = term(which).run(text, typed="\n" * (reads - 1) if reads else None, timeout=120.0)
        after = m.fingerprint()
        problems = []
        if out.rc == 0:
            problems.append("the block ended with success")
        if "STOP: " not in out.out:
            problems.append(f"no STOP line (printed {out.lines[:2]!r})")
        if "command not found" in out.out:
            problems.append("the guard was not defined")
        if not before or before != after:
            problems.append("the machine's fingerprint changed")
        verdict = "FAIL" if problems else "PASS"
        detail = "; ".join(problems) or f"{note}: STOP line printed, nothing changed"
        print(f"[{ident}] {verdict}: {detail}", flush=True)
        if problems:
            print(f"::error::[{ident}] {detail}", flush=True)
        r.record(ident, card, verdict, which, detail, primary=False)

    try:
        # H5: every value empty
        todo = guards.blocks_needing_empty_run(r.fixture)
        print(f"{len(todo)} blocks use a typed or derived value", flush=True)
        for block, names in todo:
            attempt(f"{block.id} (empty)", block.card, r.account_of(block, None), block.text,
                    "every value empty: " + " ".join(names))
        # H1: the blocks that change or delete, with the wrong account named
        ids = {n: m.sh(f"the number of {n}", f"id -u {n}", show=False)[1].strip()
               for n in (c.admin, c.agent, c.present)}
        cases = [("empty", "", "", c.agent),
                 ("root with 0", "root", "0", c.agent),
                 ("its own account", c.admin, ids[c.admin], c.agent),
                 ("its own account in upper case", c.admin.upper(), ids[c.admin], c.agent),
                 ("its own account's full name", "rehearsal admin", ids[c.admin], c.agent),
                 ("the agent account in upper case", c.agent.upper(), ids[c.agent], c.agent),
                 ("the agent account's full name", "rehearsal agents", ids[c.agent], c.agent),
                 ("a number that is not digits", c.present, ids[c.present] + "x", c.agent),
                 ("the agent account", c.agent, ids[c.agent], c.agent),
                 ("the agent account, not typed in this window", c.agent, ids[c.agent], ""),
                 ("an account that does not exist", "no-such-account-xyz", "999", c.agent),
                 ("the present account with another account's number", c.present, ids[c.admin],
                  c.agent)]
        for case, name, number, agent in cases:
            term("admin").run(f"OLD_USER='{name}'; OLD_UID='{number}'; AGENT_USER='{agent}'; "
                              f"NEW_USER='{c.admin}'; CONFIRM='{name}'; "
                              "export OLD_USER OLD_UID AGENT_USER NEW_USER CONFIRM", timeout=60.0)
            for target in ("6.4", "9.5", "14.6", "17.22"):
                block = r.fixture.blocks[target]
                attempt(f"{target} (H1 control: {case})", block.card, "admin", block.text,
                        f"the present account's name is {case}")
        # the checks themselves: wrong spellings stop, the right account's upper-case spelling
        # passes as its short name and is used as that name afterwards
        for case, line in (("old_ok: the present account in upper case, right number",
                            f"OLD_USER='{c.present.upper()}'; OLD_UID='{ids[c.present]}'; "
                            f"AGENT_USER='{c.agent}'; NEW_USER='{c.admin}'; norm OLD_USER; "
                            "old_ok && echo \"PASSED as $OLD_USER\""),
                           ("old_ok: the present account's full name, right number",
                            f"OLD_USER='rehearsal present'; OLD_UID='{ids[c.present]}'; "
                            f"AGENT_USER='{c.agent}'; NEW_USER='{c.admin}'; norm OLD_USER; "
                            "old_ok && echo \"PASSED as $OLD_USER\"")):
            out = term("admin").run(line, timeout=60.0)
            good = f"PASSED as {c.present}" in out.out
            print(f"[agent/old green: {case}] {'PASS' if good else 'FAIL'}: {out.lines[-2:]!r}", flush=True)
            r.record(f"old_ok control: {case}", "0", "PASS" if good else "FAIL", "admin",
                     f"the right account passes under its short name: {out.lines[-1:]!r}",
                     primary=False)
        for case, line in (("agent_ok: your own account in upper case",
                            f"AGENT_USER='{c.admin.upper()}'; OLD_USER='{c.present}'; NEW_USER='{c.admin}'"),
                           ("agent_ok: the present account in upper case",
                            f"AGENT_USER='{c.present.upper()}'; OLD_USER='{c.present}'; NEW_USER='{c.admin}'"),
                           ("agent_ok: root", f"AGENT_USER='root'; OLD_USER='{c.present}'; NEW_USER='{c.admin}'"),
                           ("agent_ok: the new admin account in upper case, not yours",
                            f"AGENT_USER='{c.admin.upper()}'; OLD_USER='{c.present}'; NEW_USER='{c.admin}'")):
            before = m.fingerprint()
            out = term("admin").run(line + "; agent_ok && echo PASSED", timeout=60.0)
            good = "PASSED" not in out.out and "STOP: " in out.out and m.fingerprint() == before
            print(f"[{case}] {'PASS' if good else 'FAIL'}: {out.lines[-1:]!r}", flush=True)
            r.record(f"agent_ok control: {case}", "0", "PASS" if good else "FAIL", "admin",
                     f"stops: {out.lines[-1:]!r}", primary=False)
    finally:
        for t in terms.values():
            t.close()


def sec_19(r: Runner) -> None:
    """Card 19, the new SSH key."""
    r.not_rehearsable("19.1")
    r.not_rehearsable("19.2")
    for step in ("19.3", "19.4", "19.5", "19.6"):
        r.block(step)
    r.not_rehearsable("19.7")


def sec_14(r: Runner) -> None:
    """Card 14, the hand-over."""
    m = r.machine
    m.lima_standins()
    m.plant_owned_by_present()
    hand_over(r)


def sec_15_16(r: Runner) -> None:
    """Cards 15 and 16, the runner."""
    runner_cards(r)


def sec_17_18(r: Runner) -> None:
    """Cards 17 and 18, the removal of the present account, and the hazard it must not cause."""
    removal(r)
    uid_reuse(r)
    r.block("17.31")


def sec_gobacks(r: Runner) -> None:
    """The go-backs that were not rehearsed in place, in reverse card order."""
    c, m = r.ctx, r.machine
    r.block("19.3", "admin", primary=False, label="19.3 (typed again for the go-back)")
    r.block("19.gb.i1", "admin", primary=False, label="19.gb (the card's go-back)")
    r.block("5.gb.i1", "admin", primary=False, label="5.gb (the card's go-back, first command)")
    r.block("5.gb.i2", "admin", primary=False, label="5.gb (the card's go-back, second command)")
    r.block("2.gb.i1", "admin", primary=False, label="2.gb (the card's go-back)")
    _, back = m.sh("developer folder after the card 2 go-back", "/usr/bin/xcode-select -p",
                   check=False)
    r.side("2.x2", "2", "Xcode" in back, f"after the go-back xcode-select -p prints {back!r}")


def run_codesign(r: Runner, bid: str = "10.3") -> None:
    c = r.ctx
    team_d, team_c = c.expect.get("team_Docker"), c.expect.get("team_Claude")
    block = r.fixture.blocks[bid]
    if not team_d or not team_c:
        r.record(bid, block.card, "NOT REHEARSABLE", "agent",
                 "Docker.app and Claude.app are not on the runner and no other app signed by "
                 "a third party was found to stand in for them")
        return
    text = block.text.replace("9BNSXJN65R", team_d).replace("Q6L2SF6YDW", team_c)
    spec = Spec((lambda o, cc: None if o.lines == ["both apps are as their makers signed them"]
                 else f"printed {o.lines!r}",))
    r.block(bid, text=text, spec=spec, label=bid)
    r.rows[-1].verdict = "PASS*" if r.rows[-1].verdict == "PASS" else r.rows[-1].verdict
    r.rows[-1].detail = ("stand-in apps signed by other makers; the card's two Team IDs were "
                         "replaced by theirs. " + r.rows[-1].detail)
    wrong = block.text.replace("9BNSXJN65R", "ZZZZZZZZZZ").replace("Q6L2SF6YDW", team_c)
    spec2 = Spec((lambda o, cc: None if "both apps" not in o.out and o.rc != 0
                  else "a wrong Team ID was accepted",))
    r.block(bid, text=wrong, spec=spec2, label=f"{bid} (control: a wrong Team ID)", primary=False)


def api_key_control(r: Runner) -> None:
    """Card 12 step 9 must be able to say 1: plant a key helper and a key variable, then remove."""
    c, m = r.ctx, r.machine
    m.sh("plant a key-helper entry in the agent account's settings (control)",
         "/bin/mkdir -p $HOME/.claude && print -r -- '{\"apiKeyHelper\": \"x\"}' > "
         "$HOME/.claude/settings.local.json", user=c.agent)
    block = r.fixture.blocks["12.9"]
    text = block.text.replace("/usr/bin/printenv", "ANTHROPIC_API_KEY=x /usr/bin/printenv")
    r.block("12.9", text=text, spec=Spec((exact(r"^1$", r"^1$"),)),
            label="12.9 (control: a key helper and a key variable are planted)", primary=False)
    m.sh("remove the planted settings file", "/bin/rm -f $HOME/.claude/settings.local.json",
         user=c.agent)
    r.block("12.9", label="12.9 (again, after the control)", primary=False)


def parse_calls(text: str) -> list[dict[str, list[str]]]:
    """The stand-in limactl's log: one entry per call, its arguments and the process list."""
    calls: list[dict[str, list[str]]] = []
    part = ""
    for line in text.splitlines():
        if line == "ARGV":
            calls.append({"argv": [], "ps": []})
            part = "argv"
        elif line == "PS":
            part = "ps"
        elif line == "END":
            part = ""
        elif calls and part == "argv":
            calls[-1]["argv"].append(line[1:-1] if line.startswith("<") and line.endswith(">")
                                     else line)
        elif calls and part == "ps":
            calls[-1]["ps"].append(line)
    return calls


def lima_log(r: Runner) -> str:
    _, out = r.machine.sh("what the stand-in limactl logged",
                          f"sudo cat {home(r.ctx.agent)}/standin-limactl.log 2>&1", check=False,
                          show=False)
    return out


def clear_lima_log(r: Runner) -> None:
    r.machine.sh("clear the stand-in limactl log", f"sudo rm -f {home(r.ctx.agent)}/standin-limactl.log",
                 show=False)


def inner_command(block: Block) -> str:
    found = re.search(r'/bin/bash -c "(.*)"\'(?:; \})?$', block.text.strip())
    return found.group(1).replace('\\"', '"') if found else ""


MARKS = "/var/db/rehearsal-cards"
# What card 14 hands over, as planted: owner is the present account; the group is what the
# owner's Mac gives it (Xcode: staff with group write; Homebrew, Chrome, frameworks: admin).
OLD_ITEMS = {
    "/opt/homebrew": "admin",
    "/Applications/Xcode.app/Contents/Developer/usr/bin/tool": "staff",
    "/Applications/Ollama.app": "staff",
    "/Applications/Slack.app": "staff",
    "/Applications/Zoom.app": "staff",
    "/Applications/Google Chrome.app": "admin",
    "/Library/Frameworks/Rehearsal.framework": "admin",
    "/Users/Shared/shared-by-present": "staff",
    "/Users/Shared/loose-file.txt": "staff",
}


def hide_marker(r: Runner, name: str, action: Callable[[], object]) -> None:
    """Move one mark away, run the action (a control that must stop), put the mark back."""
    # the mark is written by its card earlier in the real order; a section that starts later
    # finds it absent, so the control writes it first (a rehearsal seed, not the card's own step)
    r.machine.sh(f"record {name} as it stands before a control, if it is absent (rehearsal seed)",
                 f"sudo sh -c 'test -e {MARKS}/{name} || touch {MARKS}/{name}'")
    r.machine.sh(f"hide the mark {name} for a control",
                 f"sudo mv {MARKS}/{name} {MARKS}/{name}.hold")
    try:
        action()
    finally:
        r.machine.sh(f"put the mark {name} back", f"sudo mv {MARKS}/{name}.hold {MARKS}/{name}")


def stat_items(r: Runner, label: str) -> dict[str, tuple[str, str]]:
    paths = " ".join(shlex.quote(p) for p in OLD_ITEMS)
    _, out = r.machine.sh(label, f"sudo stat -f '%Su:%Sg|%Sp|%N' {paths}", check=False)
    found: dict[str, tuple[str, str]] = {}
    for line in out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            found[parts[2]] = (parts[0], parts[1])
    return found


def runner_cards(r: Runner) -> None:
    """Cards 15 and 16: what can be run on a hosted macOS machine, up to the virtual machine."""
    c, m = r.ctx, r.machine
    hide_marker(r, "card-14-done", lambda: r.block(
        "15.1", label="15.1 (control: card 14 is not recorded)", primary=False,
        spec=Spec((stopped(),), ())))
    r.block("15.1")
    r.block("15.2")
    for step in ("15.3", "15.4"):
        clear_lima_log(r)
        r.block(step)
        calls = parse_calls(lima_log(r))
        want = ["shell", "ghrunner", "/bin/bash", "-c", inner_command(r.fixture.blocks[step])]
        got = calls[-1]["argv"] if calls else []
        r.side(f"{step}.x", "15", got == want,
               f"limactl was given exactly these arguments, the command as one argument: {got!r}")
    r.block("15.5")
    r.not_rehearsable("15.6")
    clear_lima_log(r)
    r.block("15.7")
    r.block("15.8")
    calls = parse_calls(lima_log(r))
    leaked = "<throwaway>" in lima_log(r)
    r.side("15.8.x1", "15", bool(calls) and not leaked,
           "the registration code was on no command line anywhere on the machine when limactl "
           f"ran (process list of {len(calls[-1]['ps']) if calls else 0} lines searched)")
    _, args = m.sh("what the stand-in runner's config.sh was given",
                   f"sudo cat {STANDIN_VM}/actions-runner/config-args.txt", check=False)
    digest = hashlib.sha256(c.pw["token"].encode()).hexdigest()
    want_args = ["arg --unattended", "arg --url", "arg https://github.com/branchLeft/workspace",
                 "arg --token", f"token-sha256 {digest}", "arg --name",
                 "arg rehearsal-agent-ghrunner", "arg --no-default-labels", "arg --labels",
                 "arg self-hosted,Linux,branchleft-workspace", "arg --work", "arg _work"]
    r.side("15.8.x2", "15", args.splitlines() == want_args,
           f"config.sh got the card's options and the registration code intact: {args!r}")
    r.block("15.9")
    r.block("15.10")
    r.not_rehearsable("15.11")
    _, login = m.sh("is the stand-in agent account logged in (a login session exists)",
                    f"sudo launchctl print user/$(id -u {c.agent}) 2>&1 | head -3", check=False)
    print(f"[15.12] launchd domain of the agent account: {login!r}", flush=True)
    r.block("15.12")
    r.block("15.13")
    r.block("15.gb.i1", primary=False, label="15.gb (the go-back removes the mark)")
    r.block("15.13", primary=False, label="15.13 (again after the go-back)")

    hide_marker(r, "card-15-done", lambda: r.block(
        "16.1", label="16.1 (control: card 15 is not recorded)", primary=False,
        spec=Spec((stopped(),), ())))
    r.block("16.1")
    r.not_rehearsable("16.2")
    r.block("16.3")
    r.block("16.4")
    for step in ("16.5", "16.6"):
        r.not_rehearsable(step)
    r.block("16.7")


def small_root(text: str) -> str:
    """The same command over a small prepared tree instead of the whole disk (a control)."""
    return text.replace("find /System/Volumes/Data -xdev",
                        "find /Applications /Library/Frameworks /Users/Shared -xdev")


WRONG = ("wrong", "wrong", "wrong")
FIND_ERRORS = r"^find errors: \d+ expected \(a file removed while it ran\), 0 other$"


def sudo_k(text: str) -> str:
    """The block run after the shell forgets its sudo password (so a wrong answer is refused)."""
    return "/usr/bin/sudo -k; " + text


def with_find_error(text: str) -> str:
    """The same block with one extra test that makes find itself fail (an illegal mode)."""
    for old in (" -exec /usr/bin/stat", ' -print 2>"$E"'):
        if old in text:
            return text.replace(old, " -perm junk" + old, 1)
    raise SystemExit("no place to make find fail in this block")


def with_vanished_path(text: str) -> str:
    """The same block with one more start path that does not exist (a file removed while it ran)."""
    return text.replace("/Users/Shared -xdev", "/Users/Shared /Users/Shared/zz-gone-xyz -xdev", 1)


def sweep_controls(r: Runner, bid: str, small: str, label: str, gone_ok: Spec, timeout: float) -> None:
    """Steps whose search can fail: sudo refused and a find that errors both stop, a find that only
    lost a file is allowed and said."""
    stop = Spec((stopped(), has(r"^STOP: the search did not (run|finish) cleanly"),
                 lacks(r"^\s*\d+ TOTAL$")), WRONG, None, timeout)
    r.block(bid, text=sudo_k(small), primary=False, spec=stop,
            label=f"{label} (control: sudo is refused, so the search is not taken for 0)")
    r.block(bid, text=with_find_error(small), primary=False,
            spec=Spec((stopped(), has(r"^find errors: 0 expected .*, [1-9]\d* other$"),
                       lacks(r"^\s*\d+ TOTAL$")), ("admin",), None, timeout),
            label=f"{label} (control: find itself fails, so the search is not taken for 0)")
    r.block(bid, text=with_vanished_path(small), primary=False, spec=gone_ok,
            label=f"{label} (control: a file removed while it ran is allowed and said)")


def settle(r: Runner) -> None:
    """Step 0 again, directly before step 17 (the password is then settled for the block)."""
    r.block("17.0", primary=False, label="17.0 (directly before step 17)")


def timed(r: Runner, ident: str, fn: Callable[[], object]) -> float:
    start = time.monotonic()
    fn()
    seconds = time.monotonic() - start
    print(f"[{ident}] took {seconds:.0f} s", flush=True)
    return seconds


def ends_with_window(r: Runner) -> None:
    """A whole-disk search must not outlive its window: Ctrl-C ends it, and closing the window does."""
    c, m = r.ctx, r.machine
    pattern = "find /System/Volumes/Data -xde[v]"
    # Ctrl-C: the harness sends it when the time limit passes
    out = r.terminal("admin").run(r.fixture.blocks["14.7"].text, answers=(c.pw["admin"],),
                                  timeout=8.0)
    time.sleep(3)
    _, left = m.sh("what is still searching after Ctrl-C", f"pgrep -fl '{pattern}' || echo none",
                   check=False)
    r.side("14.x8", "14", out.timed_out and left.strip() == "none",
           f"after Ctrl-C no search is left running: timed out={out.timed_out}, {left.strip()!r}")
    # closing the window: a search started by sudo from a fresh shell, the shell then closed
    term = fresh_terminal(r, "admin")
    term._send(f"print -r -- {shlex.quote(c.pw['admin'])} | /usr/bin/sudo -S -p '' "
               "/usr/bin/find /System/Volumes/Data -xdev -name zz-no-such-name-xyz")
    time.sleep(8)
    _, running = m.sh("the search runs before the window is closed", f"pgrep -fl '{pattern}' | wc -l",
                      check=False)
    term.close()
    time.sleep(8)
    _, after = m.sh("what is still searching after the window was closed",
                    f"pgrep -fl '{pattern}' || echo none", check=False)
    r.side("14.x9", "14", running.strip() not in ("", "0") and after.strip() == "none",
           f"closing the window ends the search: {running.strip()} process lines while it ran, "
           f"afterwards {after.strip()!r}")


def hand_over(r: Runner) -> None:
    """Card 14: two whole-disk searches (steps 4 and 7); the controls search a small tree."""
    c, m = r.ctx, r.machine
    a, p = c.admin, c.present
    big = 2400.0
    r.not_rehearsable("14.1")
    r.block("14.2")
    hide_marker(r, "card-13-done", lambda: r.block(
        "14.3", label="14.3 (control: card 13 is not recorded)", primary=False,
        spec=Spec((stopped(),), ())))
    r.block("14.3")
    # the reds before anything changes (a small tree): Xcode is writable by the agent account,
    # and the check finds items
    r.block("14.8", label="14.8 (control, before the hand-over: Xcode is writable by the "
            "agent account)", primary=False,
            spec=Spec((has(r"^WRITABLE /Applications/Xcode\.app/Contents$"),), ("admin",)))
    r.block("14.7", text=small_root(r.fixture.blocks["14.7"].text),
            label="14.7 (control, before the hand-over, small tree: the check finds items)",
            primary=False, spec=Spec((call(nonzero_total),), ("admin",), None, big))
    # how big the disk is, for the notes: one whole-disk count
    seconds_count = timed(r, "count", lambda: m.sh(
        "count every entry on the data volume (a measurement, not a card step)",
        "sudo find /System/Volumes/Data -xdev 2>/dev/null | wc -l > /private/tmp/entries.txt",
        check=False, timeout=2400.0))
    _, entries = m.sh("the count", "cat /private/tmp/entries.txt", check=False)
    # M1, red: a failed sudo or a failed find is never taken for a saved list (small trees)
    small4 = small_root(r.fixture.blocks["14.4"].text)
    GONE_FILE = f"{home(a)}/Documents/ownership-before-card-14.gz"
    sweep_controls(r, "14.4", small4, "14.4", Spec(
        (rc0(), has(FIND_ERRORS.replace("\\d+ expected", "1 expected")), has(r"^saved$")),
        ("admin",), None, big), big)
    m.sh("the saved list is absent after the refused runs", f"sudo ls {GONE_FILE} 2>&1; true",
         check=False)
    # the vanished-path control saves a small list; take it away so step 5 is shown the failure
    m.sh("remove the small list the last control saved", f"sudo rm -f {GONE_FILE}")
    r.block("14.5", label="14.5 (control: there is no saved list)", primary=False,
            spec=Spec((stopped(), has(r"^STOP: the saved list is missing or empty")), ()))
    # step 4: the first whole-disk search
    seconds_save = timed(r, "14.4", lambda: r.block("14.4"))
    _, listed = m.sh("the saved list: its first lines and the count",
                     f"sudo /usr/bin/gzip -dc {home(a)}/Documents/ownership-before-card-14.gz "
                     "| head -3; sudo /usr/bin/gzip -dc "
                     f"{home(a)}/Documents/ownership-before-card-14.gz | wc -l", check=False)
    r.side("14.x0", "14", re.search(r"^\d+ /System/Volumes/Data/", listed, re.MULTILINE)
           is not None, f"the saved list holds a group number and a path per line: {listed!r}")
    summary = r.block("14.5")
    listed_n = total_of(summary) or 0
    # the refused change: an immutable file stands in for App Management's refusal
    m.sh("make one file the present account owns immutable, as a refused change inside an app "
         "(control)", "sudo chflags uchg /Applications/Ollama.app/Contents/MacOS/ollama")
    seconds_hand = timed(r, "14.6", lambda: r.block(
        "14.6", text=r.fixture.blocks["14.6"].text.replace("go-w", "o-w"),
        label="14.6 (control: one change is refused, so the error count is above 0; and only "
        "`o-w` is taken off, as the old card did)",
        primary=False, spec=Spec((rc0(), has(r"^handed over; error lines: [1-9]\d*$")),
                                 ("admin",), None, big)))
    red_modes = stat_items(r, "modes after a hand-over that takes off only o-w")
    group_w = [p for p, (_, mode) in red_modes.items() if mode[5:6] == "w"]
    r.side("14.x6", "14", True, "RED, the old `o-w` only: group write stays on "
           f"{group_w!r} (homebrew's folders are writable by the `admin` group, which the present "
           "account stays in until card 17)" if group_w else "no planted item had group write on "
           "this machine, so the `o-w` red is not shown here", note=not group_w)
    _, errs = m.sh("what the error file holds",
                   f"sudo cat {home(a)}/Documents/chown-errors-card-14.txt", check=False)
    r.side("14.x1", "14", "Operation not permitted" in errs,
           f"the refused change is written to the error file: {errs!r}")
    # the whole-disk red: the refused change is still in the present account's name
    seconds_red = timed(r, "14.7 red", lambda: r.block(
        "14.7", label="14.7 (control, whole disk: the refused change is still in the present "
        "account's name, so the search is not 0)", primary=False,
        spec=Spec((call(nonzero_total),), ("admin",), None, big)))
    r.block("14.12", label="14.12 (control: refuses to record while the search is not 0)",
            primary=False, spec=Spec((stopped(),), ("admin",)))
    _, mark = m.sh("the mark is absent after the refusal",
                   f"sudo ls {MARKS}/card-14-done 2>&1", check=False)
    r.side("14.x2", "14", "No such file" in mark, f"no card-14-done mark after a non-zero "
           f"search: {mark!r}")
    small7 = small_root(r.fixture.blocks["14.7"].text)
    LEFT = f"{home(a)}/Documents/left-after-card-14.txt"
    r.block("14.7", text=sudo_k(small7), primary=False, label="14.7 (control: sudo is refused, so the "
            "search is not taken for 0)", spec=Spec((stopped(), has(r"^STOP: the search did not run cleanly"),
                                                     lacks(r"^\s*\d+ TOTAL$")), WRONG, None, big))
    _, failed = m.sh("what step 7 left in its file", f"sudo cat {LEFT}", check=False)
    r.side("14.x7", "14", failed.strip() == "SEARCH FAILED",
           f"after the refused search the saved file says {failed.strip()!r}")
    r.block("14.12", label="14.12 (control: refuses to record after a search that failed)",
            primary=False, spec=Spec((stopped(),), ("admin",)))
    r.block("14.7", text=with_find_error(small7), primary=False,
            label="14.7 (control: find itself fails, so the search is not taken for 0)",
            spec=Spec((stopped(), has(r"^find errors: 0 expected .*, [1-9]\d* other$"),
                       lacks(r"^\s*\d+ TOTAL$")), ("admin",), None, big))
    r.block("14.7", text=with_vanished_path(small7), primary=False,
            label="14.7 (control: a file removed while it ran is allowed and said)",
            spec=Spec((rc0(), has(r"^find errors: 1 expected .*, 0 other$"), call(nonzero_total)),
                      ("admin",), None, big))
    ends_with_window(r)
    m.sh("end any whole-disk search a test above left behind",
         "sudo pkill -f 'find /System/Volumes/Data -xde[v]' || true", check=False)
    m.sh("take the immutable flag off (what step 1's permissions do on the owner's Mac)",
         "sudo chflags nouchg /Applications/Ollama.app/Contents/MacOS/ollama")
    r.block("14.6")
    m.sh("what the error file holds after the working run",
         f"sudo cat {home(a)}/Documents/chown-errors-card-14.txt", check=False)
    m.sh("an item of the present account inside a Containers folder, which the sweeps skip",
         f"sudo mkdir -p /Users/Shared/Library/Containers/app && sudo touch "
         f"/Users/Shared/Library/Containers/app/data && sudo chown -R {p} /Users/Shared/Library/Containers")
    m.sh("what the same tests find under /private/var (the first entries)",
         f"sudo find /private/var -xdev -path /private/var/folders -prune -o \\( -user $(id -u {p}) -o "
         f"\\( -user $(id -u {a}) \\( -perm -002 -o -perm -020 \\) ! -type l \\) \\) -ls 2>/dev/null | head -30",
         check=False)
    small_pruned = small7.replace("/System/Volumes/Data/Users/*", "/Users/*")
    r.block("14.7", text=small_pruned, primary=False,
            label="14.7 (control, small tree: the planted item inside a Containers folder is skipped)",
            spec=Spec((rc0(), has(FIND_ERRORS), has(r"^\s*0 TOTAL$")), ("admin",), None, big))
    unpruned = small7.replace(' -o -path "/System/Volumes/Data/Users/*/Library/Containers" -o -path '
                              '"/System/Volumes/Data/Users/*/Library/Group Containers"', "")
    r.block("14.7", text=unpruned, primary=False,
            label="14.7 (control: the Containers folders are not skipped, so the planted item is found)",
            spec=Spec((call(nonzero_total),), ("admin",), None, big))
    seconds_green = timed(r, "14.7", lambda: r.block("14.7"))
    m.sh("take the planted Containers item away", "sudo rm -rf /Users/Shared/Library")
    trap_file = f"{home(a)}/Documents/trap-target.txt"
    _, owners = m.sh("the link targets outside the six, and the links themselves",
                     f"sudo stat -f '%Su:%Sg %N' {trap_file} /Users/Shared/trap-dir "
                     "/Users/Shared/trap-dir/inside.txt "
                     "/Applications/Xcode.app/Contents/trap-file "
                     "/Applications/Xcode.app/Contents/trap-dir", check=False)
    lines = owners.splitlines()
    ok = (len(lines) == 5 and all(ln.startswith(f"{a}:staff ") for ln in lines[:3])
          and all(ln.startswith(f"{a}:admin ") for ln in lines[3:]))
    r.side("14.x3", "14", ok, "chown -h changed the two links in Xcode and not what they "
           f"point at (the targets keep their group): {owners!r}")
    after = stat_items(r, "owners and modes of what card 14 handed over")
    bad = [f"{path}: {after.get(path)!r}" for path in OLD_ITEMS
           if path not in after or after[path][0] != f"{a}:admin" or after[path][1][8:9] == "w"
           or after[path][1][5:6] == "w"]
    r.side("14.x4", "14", not bad, "the extra apps, the framework folder, the shared folder, "
           "the loose file and Xcode all belong to the new admin account, group admin, and none "
           f"is writable by the group or by everyone: {bad!r}")
    r.block("14.8")
    r.block("14.9")
    r.block("14.10")
    run_codesign(r, "14.11")
    saved_list = f"{home(a)}/Documents/ownership-before-card-14.gz"
    m.sh("keep the saved list", f"sudo cp {saved_list} {saved_list}.keep")
    m.sh("an empty saved list (control)", f": | gzip -c > {saved_list}", user=a)
    r.block("14.5", label="14.5 (control: the saved list is empty)", primary=False,
            spec=Spec((stopped(), has(r"^STOP: the saved list is missing or empty")), ()))
    r.block("14.12", label="14.12 (control: refuses to record while the saved list is empty)",
            primary=False, spec=Spec((stopped(),), ("admin",)))
    m.sh("put the saved list back", f"sudo cp {saved_list}.keep {saved_list} && sudo rm {saved_list}.keep")
    r.block("14.12")
    # the check for items anyone can write can fail too (small tree)
    m.sh("make one item the new admin account owns writable by everyone (control)",
         "sudo chmod o+w /Users/Shared/loose-file.txt")
    r.block("14.7", text=small_root(r.fixture.blocks["14.7"].text),
            label="14.7 (control, small tree: an item anyone can write is found)", primary=False,
            spec=Spec((call(nonzero_total),), ("admin",), None, big))
    m.sh("take the permission off again", "sudo chmod o-w /Users/Shared/loose-file.txt")
    m.sh("make the same file writable by group staff (the agent account is in it)",
         "sudo chgrp staff /Users/Shared/loose-file.txt && sudo chmod g+w /Users/Shared/loose-file.txt")
    r.block("14.7", text=small_root(r.fixture.blocks["14.7"].text),
            label="14.7 (control, small tree: an item the agent account's group can write is found)",
            primary=False, spec=Spec((call(nonzero_total),), ("admin",), None, big))
    m.sh("make the same file writable by group admin only (the agent account is not in it)",
         "sudo chgrp admin /Users/Shared/loose-file.txt")
    r.block("14.7", text=small_root(r.fixture.blocks["14.7"].text),
            label="14.7 (control, small tree: an item only the admin group can write is not counted)",
            primary=False, spec=Spec((rc0(), has(FIND_ERRORS), has(r"^\s*0 TOTAL$")), ("admin",), None, big))
    m.sh("take the group permission off again", "sudo chmod g-w /Users/Shared/loose-file.txt")
    # what it cost, for the notes
    r.side("14.t1", "14", True,
           f"TIMING on the runner: the data volume holds {entries.strip()} entries; one whole-disk "
           f"count took {seconds_count:.0f} s; step 4 (whole-disk search, save the list of "
           f"{listed_n} entries) took {seconds_save:.0f} s; step 6 (hand over the same "
           f"{listed_n} entries from the list) took {seconds_hand:.0f} s; step 7 (whole-disk "
           f"check) took {seconds_green:.0f} s ({seconds_red:.0f} s in the red case)", note=True)
    r.block("14.gb", primary=False)
    back = stat_items(r, "owners after the go-back")
    bad_back = [f"{path}: {back.get(path)!r}" for path, grp in OLD_ITEMS.items()
                if path not in back or back[path][0] != f"{p}:{grp}"]
    r.side("14.x5", "14", not bad_back, "after the go-back each item is the present account's "
           f"again, with its old group: {bad_back!r}")
    m.sh("remove the mark, as the card says after the go-back",
         f"sudo rm -f {MARKS}/card-14-done")
    r.block("14.6", primary=False, label="14.6 (again after the go-back)")
    r.block("14.7", text=small_root(r.fixture.blocks["14.7"].text), primary=False,
            label="14.7 (again after the go-back, small tree)",
            spec=Spec((rc0(), has(FIND_ERRORS), has(r"^\s*0 TOTAL$"), nlines(2)), ("admin",), None, big))
    r.block("14.12", primary=False, label="14.12 (again after the go-back)")


def try_secure_token(r: Runner) -> bool:
    """Give the stand-in new admin account a secure token, if this runner lets us."""
    c, m = r.ctx, r.machine
    found: str | None = None
    for candidate in ("", "runner", "admin"):
        rc, _ = m.sh(f"does the runner's own account take the password {candidate!r}",
                     f"dscl /Local/Default -authonly runner {shlex.quote(candidate)}", check=False)
        if rc == 0:
            found = candidate
            break
    if found is None:
        m.sh("reset the runner account's password so its token can be used (throwaway machine)",
             f"sudo dscl . -passwd /Users/runner {shlex.quote(c.pw['runner'])}", check=False)
        found = c.pw["runner"]
    m.sh("give the stand-in new admin account a secure token, with the runner account as the "
         "token-holding administrator",
         f"sudo sysadminctl -secureTokenOn {c.admin} -password {shlex.quote(c.pw['admin'])} "
         f"-adminUser runner -adminPassword {shlex.quote(found)} 2>&1", check=False)
    _, status = m.sh("the new admin account's secure token and disk-unlock entry now",
                     f"sysadminctl -secureTokenStatus {c.admin} 2>&1; sudo fdesetup list 2>&1",
                     check=False)
    return "Secure token is ENABLED" in status and f"{c.admin}," in status


def probe_token_delete(r: Runner) -> None:
    """What `sysadminctl -deleteUser` asks for when the account holds a secure token."""
    c, m = r.ctx, r.machine
    scratch = "rehearsal-scratch3"
    m.add_account(scratch, "scratch three", "scratch2", admin=False)
    m.sh("give the scratch account a secure token",
         f"sudo sysadminctl -secureTokenOn {scratch} -password {shlex.quote(c.pw['scratch2'])} "
         f"-adminUser {c.admin} -adminPassword {shlex.quote(c.pw['admin'])} 2>&1; "
         f"sysadminctl -secureTokenStatus {scratch} 2>&1", check=False)
    _, first = m.sh("delete it with no administrator named", f"sudo sysadminctl -deleteUser "
                    f"{scratch} 2>&1; echo rc=$?; dscl . -read /Users/{scratch} UniqueID 2>&1 | "
                    "head -1", check=False)
    _, second = m.sh("delete it naming the token-holding administrator and its password",
                     f"sudo sysadminctl -deleteUser {scratch} -adminUser {c.admin} "
                     f"-adminPassword {shlex.quote(c.pw['admin'])} 2>&1; echo rc=$?; "
                     f"dscl . -read /Users/{scratch} UniqueID 2>&1 | head -1", check=False)
    r.side("17.x6", "17", True, "WHAT THE DELETE ASKS FOR when the account holds a secure token "
           f"(read on the runner): without an administrator named: {first!r}; naming one with its "
           f"password: {second!r}", note=True)


VAR_PLANTED = "/private/var/folders/zz/rehearsal17hash"
VAR_OPEN = "/private/var/folders/zz/rehearsal17open"


def process_controls(r: Runner, card: str, bid: str) -> None:
    """The path rule for leftover programs: one from a scratch folder and a shell are named with
    their paths, a program of /bin alone is counted as a system helper (the hole, shown)."""
    c, m = r.ctx, r.machine
    scratch = "/Users/Shared/scratch-prog"
    m.sh("a small program built in a scratch folder (a control: a program from outside the "
         "system folders)",
         f"sudo install -d -m 755 {scratch} && printf '%s\\n' 'unsigned int sleep(unsigned int);' "
         "'int main(void) { for (;;) sleep(600); }' | sudo "
         "/Library/Developer/CommandLineTools/usr/bin/clang -x c - -isysroot "
         "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk "
         f"-o {scratch}/scratchprog && "
         f"sudo chmod 755 {scratch}/scratchprog")
    m.start_background(c.present, [f"{scratch}/scratchprog", "600"])
    m.start_background(c.present, ["/bin/zsh", "-f", "-c", "/bin/sleep 600; true"])
    m.sh("what runs as the present account (the controls)",
         f"/bin/ps -U {c.present} -o pid=,comm=", check=False)
    r.block(bid, label=f"{bid} (control: a program from outside the system folders, and a shell, "
            "are named with their paths)", primary=False,
            spec=Spec((has(rf"^LOOK scratchprog {re.escape(scratch)}/scratchprog$"),
                       has(r"^LOOK zsh /bin/zsh$"), lacks(r"^LOOK sleep /bin/sleep$"),
                       lacks(r"nothing besides")), ("admin",), None, 120.0))
    m.sh("end the controls",
         f"sudo pkill -KILL -u {c.present} -x scratchprog; sudo pkill -KILL -u {c.present} -x zsh; "
         f"sudo pkill -KILL -u {c.present} -x sleep", check=False)
    m.start_background(c.present, ["/bin/sleep", "600"])
    r.block(bid, label=f"{bid} (control: a program of /bin alone is counted as a system helper)",
            primary=False, spec=Spec((has(r"^nothing besides system helpers$"),), ("admin",),
                                     None, 120.0))
    r.side(f"{bid}.x9", card, True, "A program started by the present account from a system "
           "folder (here /bin/sleep) is counted as a system helper, so it passes; the card says "
           "the check sees where a program lives and not what it was told to do. Shells and "
           "scripting programs are named wherever they live (the zsh control above).", note=True)
    m.sh("end the control and remove the scratch program",
         f"sudo pkill -KILL -u {c.present} -x sleep; sudo rm -rf {scratch}", check=False)


def clean_var_folders(r: Runner) -> None:
    """Card 17 steps 22 to 24: the old number's folders under /private/var/folders, after the
    delete and the restart. Red: left alone, the next account with the number owns them."""
    c, m = r.ctx, r.machine

    def uid_of(name: str) -> str:
        _, out = m.sh(f"the number of {name}", f"dscl . -read /Users/{name} UniqueID",
                      check=False, show=False)
        return out.split()[-1] if out.split() else ""

    _, saved = m.sh("the number step 17 saved before the delete",
                    f"sudo cat {MARKS}/old-account-number; sudo ls -l {MARKS}/old-account-number",
                    check=False)
    lines = saved.splitlines()
    number = lines[0].strip() if lines else ""
    r.side("17.x7", "17", re.fullmatch(r"\d+", number) is not None and "-rw-------" in saved
           and "root" in saved, f"step 17 saved the number in a file only root can read: {saved!r}")
    # controls: no saved number, and a number an account holds, delete nothing
    hide_marker(r, "old-account-number", lambda: r.block(
        "17.28", label="17.23 (control: no saved number, nothing is removed)", primary=False,
        spec=Spec((stopped(), has(r"^STOP: the saved account number is missing")), ("admin",))))
    _, admin_uid = m.sh("the new admin account's number", f"id -u {c.admin}", check=False,
                        show=False)
    m.sh("pretend the saved number is one an account holds",
         f"echo {admin_uid.strip()} | sudo tee {MARKS}/old-account-number >/dev/null")
    r.block("17.28", label="17.23 (control: an account holds the saved number, nothing is "
            "removed)", primary=False,
            spec=Spec((stopped(), has(r"^STOP: the saved account number is missing, or an account")),
                      ("admin",)))
    m.sh("put the real number back", f"echo {number} | sudo tee {MARKS}/old-account-number "
         f">/dev/null; sudo chmod 600 {MARKS}/old-account-number")
    _, still = m.sh("the planted folder is still there after the refusals",
                    f"sudo ls -ld {VAR_PLANTED}; sudo stat -f '%u' {VAR_PLANTED}", check=False)
    r.side("17.x9", "17", VAR_PLANTED in still and number in still.split(),
           f"after the two refusals the folder is still there, owned by {number}: {still!r}")
    # RED: left alone, the next account with that number owns them
    m.add_account("rehearsal-next", "next one", "scratch2", admin=False)
    got = uid_of("rehearsal-next")
    forced = got != number
    if forced:
        m.sh("give the next account the freed number, as macOS does on the owner's Mac",
             f"sudo dscl . -create /Users/rehearsal-next UniqueID {number}")
    _, who = m.sh("who owns the folder now", f"stat -f '%Su' {VAR_PLANTED}", check=False)
    r.side("17.x8", "17", who.strip() == "rehearsal-next",
           f"RED, left alone: the next account got number {got}"
           + (f" and was given {number} by script" if forced else "")
           + f"; the temporary folder of the old account is now owned by {who.strip()!r}: the "
             "next account inherited it", note=forced)
    m.sh("delete the next account", "sudo /usr/sbin/sysadminctl -deleteUser rehearsal-next",
         check=False)
    # a folder another account can write into: listed as LOOK, not entered, not removed
    m.sh("a folder of the old number that anyone can write into, with a file inside (control)",
         f"sudo mkdir -p {VAR_OPEN} && sudo touch {VAR_OPEN}/inner && "
         f"sudo chown -R {number} {VAR_OPEN} && sudo chmod 777 {VAR_OPEN}")
    # GREEN: steps 22 to 24
    listed = r.block("17.27", spec=Spec((rc0(), has(r"^/private/var/folders/zz/rehearsal17hash$"),
                                         has(rf"^LOOK {VAR_OPEN}$"),
                                         has(r"^[1-9]\d* entries owned by the old number$"),
                                         has(r"^1 of them are LOOK ")), ("admin",)),
                         label="17.22 (the open folder is listed as LOOK)")
    removed = r.block("17.28")
    _, left_open = m.sh("the open folder and its file are still there",
                        f"sudo ls -ld {VAR_OPEN} {VAR_OPEN}/inner", check=False)
    r.side("17.x12", "17", VAR_OPEN in left_open and f"{VAR_OPEN}/inner" in left_open
           and "No such" not in left_open,
           f"step 23 left the folder another account can write into, and what is in it: {left_open!r}")
    r.block("17.29", label="17.24 (control: the open folder is still there, so the total is not 0)",
            primary=False, spec=Spec((rc0(), has(FIND_ERRORS), call(nonzero_total)), ("admin",)))
    m.sh("read the LOOK line and remove the open folder by hand, as the card says to",
         f"sudo rm -rf {VAR_OPEN}")
    text24 = r.fixture.blocks["17.29"].text
    r.block("17.29", text=sudo_k(text24.replace("X=\"$(/usr/bin/mktemp)\"; /usr/bin/sudo /usr/bin/find",
                                                "X=\"$(/usr/bin/mktemp)\"; /usr/bin/sudo -k; "
                                                "/usr/bin/sudo /usr/bin/find")),
            primary=False, label="17.24 (control: sudo is refused, so the search is not taken for 0)",
            spec=Spec((stopped(), has(r"^STOP: the search did not finish cleanly"),
                       lacks(r"^\d+ TOTAL$")), ("admin", "wrong", "wrong", "wrong"), None, 300.0))
    r.block("17.29", text=with_find_error(text24), primary=False,
            label="17.24 (control: find itself fails, so the search is not taken for 0)",
            spec=Spec((stopped(), has(r"^find errors: 0 expected .*, [1-9]\d* other$"),
                       lacks(r"^\d+ TOTAL$")), ("admin",)))
    r.block("17.29")
    n1 = re.search(r"^(\d+) entries owned by the old number$", listed.out, re.MULTILINE)
    n2 = re.search(r"^removing (\d+) entries$", removed.out, re.MULTILINE)
    r.side("17.x10", "17", bool(n1 and n2 and int(n1.group(1)) - 1 == int(n2.group(1))),
           f"step 23 removed the number of entries step 22 listed less the one LOOK folder: "
           f"{n1 and n1.group(1)}, {n2 and n2.group(1)}")
    m.add_account("rehearsal-next2", "next two", "scratch2", admin=False)
    if uid_of("rehearsal-next2") != number:
        m.sh("give the next account the freed number",
             f"sudo dscl . -create /Users/rehearsal-next2 UniqueID {number}")
    _, owned = m.sh("what the next account with that number owns under /private/var/folders "
                    "from before it was made (older than two minutes)",
                    "sudo find /private/var/folders -xdev -user rehearsal-next2 -mmin +2 2>/dev/null "
                    "| wc -l", check=False)
    _, fresh = m.sh("what the system made for the new account itself while it was made",
                    "sudo find /private/var/folders -xdev -user rehearsal-next2 2>/dev/null | wc -l",
                    check=False)
    r.side("17.x11", "17", owned.strip() == "0", f"GREEN, steps 22 to 24 done: the next account "
           f"with number {number} owns {owned.strip()} entries from before it was made under "
           f"/private/var/folders ({fresh.strip()} the system made for it as it was made)")
    m.sh("delete the next account", "sudo /usr/sbin/sysadminctl -deleteUser rehearsal-next2",
         check=False)


def removal(r: Runner) -> None:
    """Card 17, with every refusal tried before its working run."""
    c, m = r.ctx, r.machine
    m.sh("what the tool's own help says about -deleteUser (macOS " + "version in this log)",
         "sw_vers -productVersion; sysadminctl -help 2>&1 | grep -n -i 'deleteUser\\|adminPassword'",
         check=False)
    m.plant_repos()
    m.sh("a link to a folder, and a leftover agents' working copy folder (controls)",
         "ln -sf /etc $HOME/linkdir && mkdir -p $HOME/.worktrees/leftover "
         "$HOME/Library/Containers/app/repo/.git $HOME/other/repo/.git", user=c.present)
    m.sh("a hidden file and a link in the folder to copy, to count",
         "print -r -- hidden > $HOME/Documents/.hidden-note && ln -sf /etc/hosts "
         "$HOME/Documents/link-to-hosts", user=c.present)
    r.block("17.1")
    # M5: the order is enforced; each missing fact stops the card
    r.block("17.2", label="17.2 (control: the Mac has not restarted since card 9)",
            primary=False, spec=Spec((stopped(),), ()))
    m.sh("make card 9's mark older than the Mac's start, as a restart does",
         f"B=$(sysctl -n kern.boottime | awk -F'[=,]' '{{gsub(\" \", \"\", $2); print $2}}'); "
         f"sudo sh -c \"echo $((B - 100)) > {MARKS}/card-9-stopped\"")
    for mark in ("card-14-done", "card-16-done"):
        hide_marker(r, mark, lambda mark=mark: r.block(
            "17.2", label=f"17.2 (control: {mark} is not recorded)", primary=False,
            spec=Spec((stopped(),), ())))
    r.block("17.2")
    # H2, red: the new admin account holds no secure token and no disk-unlock entry
    r.block("17.3")
    r.block("17.3.2")
    # M1: the table of repositories, red then green
    m.sh("what git says to the present account when started from the new admin account, as the card starts it (raw)",
         f"cd /Users/Shared && sudo -H -u {c.present} /bin/sh -c 'env | /usr/bin/grep -E \"^(TMPDIR|DEVELOPER_DIR|SDKROOT|HOME|PATH)=\"; /usr/bin/git -c core.fsmonitor=false -C \"$HOME/code/clean\" status --porcelain 2>&1 | /usr/bin/head -5; /usr/bin/git -C \"$HOME/code/clean\" stash list 2>&1 | /usr/bin/head -5'", check=False)
    r.block("17.4", label="17.4 (control: work that exists only in the present account)",
            primary=False,
            spec=Spec((rc0(), has(r"^checked 6 repositories$"), has(r"^OK  .*/code/clean$"),
                       has(r"^LOOK  .*/code/dirty uncommitted$"),
                       has(r"^LOOK  .*/code/unpushed unpushed\("),
                       has(r"^LOOK  .*/code/stash stash$"),
                       has(r"^LOOK  .*/workspace unpushed\("), has(r"^left in \.worktrees: 1$"),
                       has(r"^  code$"),
                       # a folder outside the old list is searched now, and its broken repository is reported
                       has(r"^LOOK  .*/other/repo git-failed"),
                       lacks(r"Containers")), ()))
    text4 = r.fixture.blocks["17.4"].text
    r.block("17.4", text=text4.replace('"$SECONDS" -gt 600', '"$SECONDS" -gt -1'), primary=False,
            label="17.4 (control: the time limit stops it and says so)",
            spec=Spec((has(r"^LOOK  stopped after 600 seconds, 0 repositories checked"),
                       has(r"^checked 0 repositories$")), ()))
    r.block("17.4", text=text4.replace("$((n % 20))", "$((n % 2))"), primary=False,
            label="17.4 (control: a progress line)",
            spec=Spec((has(r"^\.\.\. 2 repositories checked, \d+ s$"),), ()))
    # the agents' own check, run as the present account, says what the card says
    script = Path(__file__).with_name("agent_repo_check.py")
    m.sh("put the agents' check where the present account can read it",
         f"sudo install -m 755 {shlex.quote(str(script))} /Users/Shared/agent_repo_check.py")
    rc_s, out_s = m.sh("the agents' own check, as the present account (before the repositories "
                       "are put right)", "/usr/bin/python3 /Users/Shared/agent_repo_check.py --folders workspace code",
                       user=c.present, check=False)
    s_lines = sorted(ln for ln in out_s.splitlines() if re.match(r"^(OK|LOOK)  ", ln))
    r.side("17.x13", "17", rc_s == 1 and any(ln.startswith("LOOK  ") for ln in s_lines)
           and "left in .worktrees: 1" in out_s and len(s_lines) == 5,
           f"RED, the agents' check finds the work only the present account holds: {s_lines!r}")
    m.sh("remove the leftover working copy folder", "rmdir $HOME/.worktrees/leftover $HOME/.worktrees",
         user=c.present)
    m.sh("remove the planted folder outside the old list, which is a broken repository (the control above)",
         "rm -rf $HOME/other", user=c.present)
    m.heal_repos()
    r.block("17.4")
    # refusal: uncommitted work in a folder outside the old list is reported, not passed over
    m.sh("a repository with uncommitted work in a folder outside the old list (refusal)",
         "mkdir -p $HOME/Scratch/dirty && cd $HOME/Scratch/dirty && git init -q && "
         "git -c user.email=r@r -c user.name=r commit -q --allow-empty -m init && echo changed > f.txt",
         user=c.present)
    r.block("17.4", label="17.4 (refusal: uncommitted work in a folder outside the old list)",
            primary=False, spec=Spec((has(r"^LOOK  .*/Scratch/dirty uncommitted"),), ("admin",)))
    m.sh("remove the scratch repository", "rm -rf $HOME/Scratch", user=c.present)
    rc_g, out_g = m.sh("the agents' own check after the repositories are put right",
                       "/usr/bin/python3 /Users/Shared/agent_repo_check.py --folders workspace code", user=c.present,
                       check=False)
    r.side("17.x14", "17", rc_g == 0 and "left in .worktrees: 0" in out_g
           and "LOOK lines: 0" in out_g and "checked 5 repositories" in out_g,
           f"GREEN, the agents' check prints no LOOK and nothing left: {out_g.splitlines()[-3:]!r}")
    r.block("17.5")
    r.block("17.6")
    r.block("17.7")
    r.block("17.8")
    # the loose files and dot items, one at a time: copied, then checked by digest
    r.block("17.9", typed="ITEM")
    r.block("17.10")
    r.block("17.11")
    # refusal: a loose file that was never copied has no copy to match
    r.block("17.9", typed="UNCOPIED", label="17.9 (input: a loose file never copied)", primary=False)
    r.block("17.11", label="17.11 (refusal: a loose file left uncopied)",
            spec=Spec((has(r"^STOP: the original or the copy could not be read"), lacks(r"^identical:")),
                      ("admin",)))
    # refusal: a copy that fails half-way, because one file in a dot folder cannot be read
    m.sh("a dot folder with a file nobody can read (refusal)",
         f"mkdir -p {home(c.present)}/.halfcopy && echo locked > {home(c.present)}/.halfcopy/locked && "
         f"chmod 000 {home(c.present)}/.halfcopy/locked", user=c.present)
    r.block("17.9", typed="HALFCOPY", label="17.9 (input: a dot folder with an unreadable file)",
            primary=False)
    r.block("17.10", label="17.10 (refusal: a copy that fails half-way)",
            spec=Spec((has(r"^STOP: the copy reported an error"),), ("admin",)))
    m.sh("let the unreadable file be read again", f"chmod 644 {home(c.present)}/.halfcopy/locked",
         user=c.present)
    # M2: an empty folder name, and names that are refused
    r.block("17.12", typed="EMPTY", label="17.7 (control: nothing typed)", primary=False,
            spec=Spec((rc0(), empty()), (), "EMPTY"))
    r.block("17.13", label="17.8 (control: refuses an empty name)", primary=False,
            spec=Spec((stopped(), has(r"STOP: FOLDER is empty")), ("admin",)))
    r.block("17.15", label="17.10 (control: nothing copied yet)", primary=False,
            spec=Spec((rc0(), exact(r"^folders copied: 0$")), (), None, 300.0))
    for bad in (".ssh", "Library", "library", "LIBRARY", "workspace", "WORKSPACE", "a/b", "-x",
                "linkdir", "no-such-folder"):
        r.block("17.12", typed=bad, primary=False, label=f"17.7 (control: the name {bad!r})",
                spec=Spec((rc0(), empty()), (), bad))
        r.block("17.13", primary=False, label=f"17.8 (control: refuses {bad!r})",
                spec=Spec((has(r"^refused"), lacks(r"^copied")), ("admin",)))
    r.block("17.12")
    r.block("17.13")
    r.block("17.14")
    _, listing = m.sh("what arrived in the new admin's Documents",
                      f"sudo ls -lRA {home(c.admin)}/Documents", check=False)
    r.side("17.x1", "17", "notes.txt" in listing and ".hidden-note" in listing and
           "link-to-hosts" in listing and "linkdir" not in listing
           and "ibrary" not in listing, f"the copied folder holds: {listing!r}")
    r.block("17.15")
    r.not_rehearsable("17.16")
    r.block("17.17")
    # M3: the allow-list, red then green
    process_controls(r, "17", "17.18")
    m.sh("what still runs as the present account", f"/usr/bin/pgrep -l -u {c.present}",
         check=False)
    r.block("17.18")
    # H3: the final sweep, red then green
    m.sh("a temporary folder the system made for the present account (programs of an account make "
         "them): step 14 skips it and step 22 deals with it",
         f"sudo mkdir -p {VAR_PLANTED}/T && sudo chown -R {c.present} {VAR_PLANTED}")
    m.sh("an item left in the present account's name outside its home (control)",
         f"sudo install -d -o {c.present} -m 755 /Users/Shared/left-behind")
    r.block("17.19", text=small_root(r.fixture.blocks["17.19"].text),
            label="17.14 (control, small tree: something is still in the present account's name)",
            primary=False, spec=Spec((call(nonzero_total),), ("admin",), None, 2400.0))
    small14 = small_root(r.fixture.blocks["17.19"].text)
    sweep_controls(r, "17.19", small14, "17.19", Spec(
        (rc0(), has(r"^find errors: 1 expected .*, 0 other$"), call(nonzero_total)), ("admin",), None,
        2400.0), 2400.0)
    m.sh("remove the control item", "sudo rmdir /Users/Shared/left-behind")
    seconds_final = timed(r, "17.19", lambda: r.block("17.19"))
    r.side("17.t1", "17", True, f"TIMING on the runner: step 14's whole-disk search took "
           f"{seconds_final:.0f} s", note=True)
    # sudo remembers a password for a few minutes on the owner's Mac; the rehearsal turns that on for step 17
    m.install_sudoers("zz-rehearsal-admin", ["Defaults timestamp_timeout=5", "%admin ALL = (ALL) ALL",
                                              "runner ALL = (ALL) NOPASSWD: ALL"])
    # the confirmation: a wrong name, then the right one
    r.block("17.20", typed="not-the-name", primary=False, label="17.15 (control: a wrong name)")
    r.block("17.21", primary=False, label="17.16 (control: a wrong name)",
            spec=Spec((exact(r"^names differ$"),), ()))
    settle(r)
    r.block("17.22", primary=False, label="17.17 (control: a wrong name deletes nothing)",
            spec=Spec((stopped(),), ("admin",)))
    r.block("17.20")
    r.block("17.21")
    r.block("17.22", text=sudo_k(r.fixture.blocks["17.22"].text), primary=False,
            label="17.17 (control: the password is not settled, so nothing is asked and nothing is deleted)",
            spec=Spec((stopped(), has(r"^STOP: the administrator password is not settled"),
                       lacks(r"account deleted")), ()))
    # H2, red: right name, but no secure token and no disk-unlock entry: nothing deleted
    settle(r)
    r.block("17.22", primary=False, label="17.17 (control: the new admin account has no secure "
            "token and no disk-unlock entry, so nothing is deleted)",
            spec=Spec((stopped(), has(r"missing the secure token or the disk-unlock entry")),
                      ("admin",)))
    _, still = m.sh("the account is still there after the refusals",
                    f"dscl . -read /Users/{c.present} UniqueID", check=False)
    r.side("17.x2", "17", "UniqueID" in still, f"after the refusals the account exists: {still!r}")
    gate_stop = Spec((stopped(), has(r"^STOP: card 16 is not recorded, or the present account still "
                                     r"exists")), ("admin",))
    r.block("18.1", primary=False, spec=gate_stop,
            label="18.1 (control: card 17 has not run: nothing is saved and the account exists)")
    m.sh("pretend card 17 saved the number of an account that still exists",
         f"sudo sh -c 'umask 077; echo {c.expect['present_uid']} > {MARKS}/old-account-number'")
    r.block("18.1", primary=False, spec=gate_stop,
            label="18.1 (control: the saved number belongs to an account that still exists)")
    m.sh("take the pretend number away", f"sudo rm -f {MARKS}/old-account-number")
    # H2, green: a real secure token if the runner allows it, the card's own tests replaced if not
    granted = try_secure_token(r)
    if granted:
        probe_token_delete(r)
    text = r.fixture.blocks["17.22"].text
    if granted:
        r.block("17.3", label="17.3 (the new admin account now holds a secure token)",
                primary=False, spec=Spec((exact(r"^1$", r"^1$", r"^1$"),), ("admin",)))
        settle(r)
        r.block("17.22", spec=Spec((rc0(), has(r"^account deleted$")), ("admin", "admin"), None,
                                   300.0))
        r.side("17.x3", "17", True, "the new admin account held a secure token and a disk-unlock "
               "entry on this machine, so the delete ran with the card's own tests", note=False)
    else:
        swapped = re.sub(r'\[ "\$\(/usr/sbin/sysadminctl -secureTokenStatus "\$NA".*?= 1 \]',
                         "true", text, count=1)
        swapped = re.sub(r'\[ "\$\(/usr/bin/sudo /usr/bin/fdesetup list.*?= 1 \]', "true",
                         swapped, count=1)
        settle(r)
        r.block("17.22", text=swapped, spec=Spec((rc0(), has(r"^account deleted$")),
                                                 ("admin", "admin"), None, 300.0),
                label="17.17 (the two token tests replaced by true: this machine's token could "
                "not be granted)")
        r.rows[-1].verdict = "PASS*" if r.rows[-1].verdict == "PASS" else r.rows[-1].verdict
        r.rows[-1].detail = ("NOT REHEARSED: a delete of an account while a secure-token "
                             "administrator signs it. The card's own two tests were shown to stop "
                             "the delete (control row above); this run only shows the delete "
                             "command itself works with `-adminUser` and a typed password. "
                             + r.rows[-1].detail)
    r.gone("17.x4", "17", c.present, "card 17: deletes the present account and its home")
    m.install_sudoers("zz-rehearsal-admin", ["Defaults timestamp_timeout=0", "%admin ALL = (ALL) ALL",
                                              "runner ALL = (ALL) NOPASSWD: ALL"])
    r.block("17.23")
    r.not_rehearsable("17.24")
    r.end_terminal("admin")
    r.block("17.25")
    r.block("17.26")
    clean_var_folders(r)
    hide_marker(r, "card-16-done", lambda: r.block(
        "18.1", primary=False, spec=gate_stop,
        label="18.1 (control: card 16 is not recorded, though the account is gone)"))
    hide_marker(r, "old-account-number", lambda: r.block(
        "18.1", primary=False, spec=gate_stop,
        label="18.1 (control: no saved number, so card 17 is not shown to have run)"))
    r.block("18.1")
    for step in ("18.2", "18.3", "18.4", "18.5", "18.6", "18.7", "18.8", "18.9"):
        r.not_rehearsable(step)


def uid_reuse(r: Runner) -> None:
    """Show the hazard card 14 prevents, then the card's order closing it, on scratch accounts."""
    m = r.machine

    def uid_of(name: str) -> str:
        _, out = m.sh(f"the number of {name}", f"dscl . -read /Users/{name} UniqueID", check=False,
                      show=False)
        return out.split()[-1] if out.split() else ""

    def remove(name: str) -> None:
        m.sh(f"delete the scratch account {name}", f"sudo /usr/sbin/sysadminctl -deleteUser {name}",
             check=False)

    # the red: nothing handed over, then a new account
    m.add_account("rehearsal-red1", "red one", "scratch2", admin=False)
    red1 = uid_of("rehearsal-red1")
    m.sh("a folder outside the home, owned by the scratch account",
         f"sudo install -d -o rehearsal-red1 -g staff -m 755 /Users/Shared/red-owned && "
         f"sudo -u rehearsal-red1 /bin/sh -c 'echo x > /Users/Shared/red-owned/file'")
    remove("rehearsal-red1")
    m.add_account("rehearsal-red2", "red two", "scratch2", admin=False)
    red2 = uid_of("rehearsal-red2")
    _, who = m.sh("who owns the folder now", "stat -f '%Su %u' /Users/Shared/red-owned",
                  check=False)
    reused = red1 == red2 and who.startswith("rehearsal-red2")
    r.side("17.x4", "17", True, f"RED, no hand-over: first account number {red1}, next account "
           f"{red2}; the folder the first one owned is now owned by: {who!r}; the next account "
           f"inherited it: {reused}", note=True)
    remove("rehearsal-red2")
    # the green: the card's order, hand over first, then delete, then a new account
    m.add_account("rehearsal-green1", "green one", "scratch2", admin=False)
    green1 = uid_of("rehearsal-green1")
    m.sh("a folder outside the home, owned by the scratch account",
         "sudo install -d -o rehearsal-green1 -g staff -m 755 /Users/Shared/green-owned")
    _, swept = m.sh("the sweep of card 14 finds it",
                    f"sudo find /System/Volumes/Data/Users/Shared -xdev -user {green1} -print "
                    "2>/dev/null", check=False)
    m.sh("hand it to the new admin account, as card 14 does",
         f"sudo chown -R -h {m.ctx.admin}:admin /Users/Shared/green-owned")
    remove("rehearsal-green1")
    m.add_account("rehearsal-green2", "green two", "scratch2", admin=False)
    green2 = uid_of("rehearsal-green2")
    _, who2 = m.sh("who owns the folder now", "stat -f '%Su' /Users/Shared/green-owned",
                   check=False)
    handed_to = m.ctx.admin
    _, after = m.sh("the sweep of card 14, for the new account's number, on all of the Data volume",
                    f"sudo find /System/Volumes/Data -xdev -path /System/Volumes/Data/Users/"
                    f"rehearsal-green2 -prune -o -user {green2} -print 2>/dev/null | head -20",
                    check=False)
    r.side("17.x5", "17", "green-owned" in swept and who2.strip() == handed_to
           and "green-owned" not in after,
           f"GREEN, the card's order: the sweep found the folder ({swept.strip()!r}); after the "
           f"hand-over and deletion the next account (number {green2}, first was {green1}) does "
           f"not own it: owner now {who2.strip()!r}. What the new account owns outside its home "
           f"is only the system's own caches made for it: {after.strip()!r}")
    remove("rehearsal-green2")
    m.sh("clean up the scratch folders", "sudo rm -rf /Users/Shared/red-owned "
         "/Users/Shared/green-owned", check=False)


# ===================================================================== check and main
def coverage_problems(fixture: Fixture, specs: dict[str, Spec]) -> list[str]:
    problems: list[str] = []
    ids = set(fixture.blocks)
    for bid in sorted(ids - set(specs) - SPECIAL):
        problems.append(f"block {bid} has no check")
    for key in sorted(set(specs) - ids):
        problems.append(f"check {key} names no block in the fixture")
    with_block = {f"{b.card}.{b.step}" for b in fixture.blocks.values()}
    for step in fixture.steps:
        ident = f"{step.card}.{step.step}"
        if ident not in with_block and ident not in NOT_REHEARSABLE and ident not in REHEARSED_AS:
            problems.append(f"step {ident} has no command and no reason")
    known = {f"{s.card}.{s.step}" for s in fixture.steps}
    for ident in sorted(set(NOT_REHEARSABLE) | set(REHEARSED_AS)):
        if ident not in known:
            problems.append(f"reason for {ident}, which is not a step of the cards")
    return problems


def new_ctx() -> Ctx:
    names = {"present": "rehearsal-present", "admin": "rehearsal-admin", "agent": "rehearsal-agent"}
    pw = {k: make_password() for k in ("present", "admin", "agent", "pp", "scratch1", "scratch2")}
    pw["token"] = make_password(29)
    pw["wrong"] = make_password()
    pw["runner"] = make_password()
    xcode = "/Applications/Xcode.app"
    return Ctx(present=names["present"], admin=names["admin"], agent=names["agent"],
               xcode=xcode, pw=pw,
               values={"NEW_USER": names["admin"], "OLD_USER": names["present"],
                       "AGENT_USER": names["agent"], "KEYNAME": "rehearsal-key",
                       "COMMIT": COMMIT, "FOLDER": "Documents", "CONFIRM": names["present"], "EMPTY": "", "OLD_UID": "",
                       "ITEM": "loose-note.txt", "UNCOPIED": "loose-uncopied.txt", "HALFCOPY": ".halfcopy",
                       "RUNNER_TOKEN": pw["token"]})


def summary(rows: list[Row], fixture: Fixture) -> int:
    lines = ["# Account-move cards rehearsal", "",
             f"card file sha256 `{fixture.source_sha256}`, {fixture.fenced} fenced command blocks",
             "", "| id | card | account | result | detail |", "|---|---|---|---|---|"]
    for row in rows:
        detail = row.detail.replace("|", "\\|").replace("\n", " ")[:400]
        mark = "" if row.primary else " (extra)"
        lines.append(f"| {row.ident}{mark} | {row.card} | {row.account} | {row.verdict} | {detail} |")
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        if row.primary:
            counts.setdefault(row.card, {}).setdefault(row.verdict, 0)
            counts[row.card][row.verdict] += 1
    lines += ["", "| card | " + " | ".join(STATUS_ORDER) + " |", "|---|---|---|---|---|"]
    for card in sorted(counts, key=lambda c: (int(c.rstrip('a')), c)):
        lines.append(f"| {card} | " + " | ".join(str(counts[card].get(s, 0))
                                                   for s in STATUS_ORDER) + " |")
    text = "\n".join(lines)
    print(text, flush=True)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    failed = [row for row in rows if row.verdict == "FAIL"]
    print(f"\n{len(failed)} failed: {[row.ident for row in failed]}", flush=True)
    return 1 if failed else 0


# Each section is one step of the workflow, so a card's result links to its own step. The state
# (throwaway names and passwords, digests, rows) passes between them through a folder.
SECTIONS = {
    "setup1": sec_setup1, "cards2to4": sec_2_4, "cards5to6": sec_5_6, "card7": sec_7,
    "cards8to9": sec_8_9, "cards10to13": sec_10_13, "guards": sec_guards, "card19": sec_19, "card14": sec_14, "cards15to16": sec_15_16, "cards17to18": sec_17_18,
    "gobacks": sec_gobacks,
}


def state_dir() -> Path:
    path = Path(os.environ.get("REHEARSAL_STATE", "/private/tmp/rehearsal-state"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_rows(path: Path) -> list[Row]:
    if not path.exists():
        return []
    return [Row(**item) for item in json.loads(path.read_text())]


def save_rows(path: Path, rows: list[Row]) -> None:
    path.write_text(json.dumps([row.__dict__ for row in rows]))


def rehearse_section(fixture: Fixture, name: str) -> int:
    state = state_dir()
    ctx_path, rows_path = state / "ctx.json", state / "rows.json"
    ctx = new_ctx() if name == "setup1" else Ctx.from_json(ctx_path.read_text())
    specs = make_specs(ctx)
    runner = Runner(fixture, ctx, specs, Machine(ctx))
    runner.rows = load_rows(rows_path)
    before = len(runner.rows)
    runner.machine.mask()
    code = 0
    try:
        SECTIONS[name](runner)
    except SystemExit as exc:
        print(f"::error::section {name} stopped: {exc}", flush=True)
        runner.record(f"section {name}", "0", "FAIL", "-", f"stopped: {exc}")
        code = 1
    finally:
        if name == "gobacks":
            runner.machine.stop_background()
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
        ctx = new_ctx()
        problems = coverage_problems(fixture, make_specs(ctx)) + guards.problems(fixture)
        for problem in problems:
            print(problem)
        print(f"{len(fixture.blocks)} blocks, {len(fixture.steps)} steps, "
              f"{len(problems)} problems")
        return 1 if problems else 0
    if sys.platform != "darwin":
        raise SystemExit("the rehearsal runs only on a throwaway macOS machine")
    if mode == "section":
        return rehearse_section(fixture, argv[3])
    if mode == "summary":
        return summary(load_rows(state_dir() / "rows.json"), fixture)
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
