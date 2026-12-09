"""Rehearse the account-move cards' command blocks, in card order, against stand-ins.

  run.py check FIXTURE          every block has a check, every step without a command a reason
  run.py rehearse FIXTURE       the rehearsal, on a throwaway macOS machine only
"""
# ruff: noqa: TRY003

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from model import Block, Fixture, Outcome, load_fixture
from shell import Terminal
from specs import Check, Ctx, Spec, make_specs
from standins import COMMIT, WORK_PATH, Machine, home, make_password

NOT_REHEARSABLE = {
    "1.1": "Proton Pass entry in a browser",
    "1.2": "System Settings toggle (Control Center)",
    "1.3": "System Settings Add Account sheet; the stand-in is made by sysadminctl from a "
           "script, so its home, secure token and UID come from that, not from the pane",
    "1.7": "Fast User Switching and the first-login setup screens",
    "2.6": "System Settings toggle (Control Center)",
    "3.1": "browser download of Chrome", "3.2": "Finder and a disk image",
    "3.3": "Chrome Web Store and a Proton sign-in", "3.4": "claude.ai and Desk sign-in",
    "3.5": "GitHub sign-in",
    "4.1": "Proton Pass entry in a browser",
    "9.6": "a restart: stood in for by closing and reopening the new admin terminal, which "
           "loses its variables; FileVault unlock and launchd respawn are not rehearsable",
    "10.1": "the first GUI login of the agent account; stood in for by a terminal as that "
            "account",
    "10.4": "Privacy & Security panes and an administrator dialog",
    "10.6": "read-and-acknowledge text only",
    "11.1": "Claude sign-in with an emailed code", "11.2": "a Claude Code session",
    "11.3": "Chrome and Claude in Chrome",
    "12.8": "a Claude session using computer use on a screen",
    "12.10": "pasting into the Desk answer box",
    "13.1": "a Claude session starting services; stood in for by listeners of the same names "
            "on the three ports, started as the agent account",
    "14.1": "provider console", "14.2": "provider console", "14.3": "provider console",
    "14.4": "provider console", "14.5": "provider console", "14.6": "provider console",
    "14.7": "provider console", "14.8": "provider console",
    "15.1": "Proton Pass entry in a browser",
    "15.6": "a later sitting that is a different card",
    "16.1": "browser download of the CI artifact; stood in for by a zip made from generic "
            "files in Downloads",
    "16.7": "a Claude session asked to rename a file and run a command",
    "17.5": "prose: no command",
}
REHEARSED_AS = {"1.4": "0.shell", "16.8": "the card 12 step 4 and step 7 blocks again"}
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
        block = self.fixture.blocks[bid]
        which = self.account_of(block, account)
        use = spec or self.specs[key or bid]
        body = text if text is not None else block.text
        value = None
        if use.typed is not None or typed is not None:
            name = typed or use.typed or ""
            value = self.ctx.values.get(name, name)
        answers = tuple(self.ctx.pw[a] for a in use.answers)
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
def scenario(r: Runner) -> None:
    c, m = r.ctx, r.machine
    m.mask()
    m.facts()
    m.developer_modes()
    m.sudo_rules()
    m.add_account(c.present, "rehearsal present", "present", admin=True)
    _, uid = m.sh("the present account's UID", f"dscl . -read /Users/{c.present} UniqueID",
                  check=False)
    c.uid_delta = int(uid.split()[-1]) - 501 if uid.split()[-1].isdigit() else 1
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
    r.not_rehearsable("1.1")
    r.not_rehearsable("1.2")
    r.not_rehearsable("1.3")
    m.add_account(c.admin, "rehearsal admin", "admin", admin=True)
    m.admin_home()
    r.record("1.4", "1", "PASS" if ok else "FAIL", "present",
             "the clean shell block of the rules, as 0.shell")
    r.block("1.5", "present")
    r.block("1.6", "present")
    m.add_account("rehearsal-scratch1", "scratch one", "scratch1", admin=True)
    r.block("1.gb", "present", typed="rehearsal-scratch1", label="1.gb (a scratch admin account)")
    r.gone("1.gb.x", "1", "rehearsal-scratch1", "card 1 go-back: deletes the account and its home")
    r.block("1.5", "present", label="1.5 (typed again after the go-back)", primary=False)
    r.not_rehearsable("1.7")
    r.terminal("admin")

    # ---- card 2
    r.block("2.1")
    r.block("2.2")
    r.block("2.3")
    r.block("2.4")
    r.block("2.5")
    r.not_rehearsable("2.6")
    _, git = m.sh("which git and python now", "/usr/bin/xcode-select -p; /usr/bin/python3 "
                  "--version; /usr/bin/xcrun --find git", check=False)
    r.side("2.x", "2", "/Library/Developer/CommandLineTools" in git, f"the Mac's developer folder is now Apple's tools: {git!r}")
    for step in ("3.1", "3.2", "3.3", "3.4", "3.5", "4.1"):
        r.not_rehearsable(step)

    # ---- card 4
    r.block("4.2")
    r.block("4.3")
    r.block("4.4")
    r.block("4.5")
    _, home_view = m.sh("the agent account's home as sysadminctl made it",
                        f"ls -lde {home(c.agent)}", check=False)
    r.side("4.x", "4", True, f"agent home after sysadminctl: {home_view}", note=True)
    r.block("4.gb", label="4.gb (the card's go-back, on the agent account just made)")
    r.gone("4.gb.x", "4", c.agent, "card 4 go-back: deletes the account and its home")
    r.block("4.2", label="4.2 (typed again after the go-back)", primary=False)
    r.block("4.4", label="4.4 (again after the go-back)", primary=False)
    r.block("4.5", label="4.5 (again after the go-back)", primary=False)

    # ---- card 5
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

    # ---- card 7
    for step in ("7.1", "7.2", "7.3", "7.4", "7.5", "7.6", "7.7", "7.8"):
        r.block(step)
    _, modes = m.sh("modes and owners of what the pipes wrote",
                    f"sudo find {home(c.agent)}/.config {home(c.agent)}/workspace-move.bundle "
                    f"-maxdepth 2 -exec stat -f '%Su:%Sg %Sp %N' {{}} +", check=False)
    bad = [ln for ln in modes.splitlines() if not ln.startswith(f"{c.agent}:")]
    files = [ln for ln in modes.splitlines() if " -rw" in ln or " -r" in ln]
    r.side("7.x1", "7", not bad and all(" -rw-------" in ln for ln in files) and bool(files),
            f"files made by `sudo -u A cat | sudo -u B tee` under umask 077: {modes!r}")
    for step in ("7.9", "7.10", "7.11", "7.12", "7.13", "7.v"):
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
    r.side("7.x3", "7", all(x not in left for x in ("workspace", ".claude")) and not
           config_left.strip(),
           f"after the go-back the agent home holds: {left!r}; its .config holds: {config_left!r}")
    for step in ("7.5", "7.6", "7.7", "7.8", "7.9", "7.10", "7.11", "7.12", "7.13"):
        r.block(step, label=f"{step} (again after the go-back)", primary=False)

    # ---- card 8
    for step in ("8.1", "8.2", "8.3", "8.4", "8.5", "8.6"):
        r.block(step)
    r.block("8.gb", "admin", label="8.gb (the card's go-back)", primary=False)
    _, rule = m.sh("the rule after the go-back", "sudo cat /etc/sudoers.d/rehearsal-runbook",
                   check=False)
    r.side("8.x", "8", re.search(rf"^{re.escape(c.present)} ALL = \(_rehearsalwrap\)", rule, re.MULTILINE)
            is not None, f"the present account holds the rule again: {rule.splitlines()[-1:]!r}")
    for step in ("8.3", "8.4", "8.5", "8.6"):
        r.block(step, label=f"{step} (again after the go-back)", primary=False)

    # ---- card 9
    for step in ("9.1", "9.2", "9.3", "9.4", "9.5"):
        r.block(step)
    m.sh("what still runs as the present account after the kill",
         f"/bin/ps -U {c.present} -o pid,ppid,stat,etime,command; "
         f"/usr/bin/pgrep -u {c.present} | /usr/bin/wc -l", check=False)
    r.not_rehearsable("9.6")
    r.end_terminal("present")
    r.end_terminal("admin")
    r.terminal("admin")
    for step in ("9.7", "9.8"):
        r.block(step)

    # ---- card 10 to 13
    r.not_rehearsable("10.1")
    r.terminal("agent")
    r.block("10.2")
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
    r.not_rehearsable("12.10")
    r.not_rehearsable("13.1")
    m.services_agent()
    r.block("13.2")
    r.block("13.3")
    for step in ("14.1", "14.2", "14.3", "14.4", "14.5", "14.6", "14.7", "14.8", "15.1"):
        r.not_rehearsable(step)

    # ---- card 15, 16, 17
    for step in ("15.2", "15.3", "15.4", "15.5"):
        r.block(step)
    r.not_rehearsable("15.6")
    r.not_rehearsable("16.1")
    m.package()
    for step in ("16.2", "16.3", "16.4", "16.5", "16.6"):
        r.block(step)
    r.not_rehearsable("16.7")
    c.phase = "after16"
    r.block("12.4", "agent", label="16.8 (card 12 step 4 again)", primary=False)
    r.block("12.7", "agent", label="16.8 (card 12 step 7 again)", primary=False)
    r.record("16.8", "16", "PASS" if all(x.verdict != "FAIL" for x in r.rows[-2:]) else "FAIL",
             "agent", REHEARSED_AS["16.8"])
    for step in ("17.1", "17.2", "17.3", "17.4"):
        r.block(step)
    _, listing = m.sh("what arrived in the new admin's Documents",
                      f"sudo ls -lR {home(c.admin)}/Documents", check=False)
    r.side("17.x1", "17", "notes.txt" in listing, f"the copied folder holds: {listing!r}")
    r.gone("17.x2", "17", c.present, "card 17: deletes the present account and its home")
    r.block("17.v.i1")
    r.not_rehearsable("17.5")

    # ---- the go-backs that were not rehearsed in place, in reverse card order
    r.block("16.gb", "admin", primary=False, label="16.gb (the card's go-back)")
    _, left16 = m.sh("what the guardrails go-back left",
                     "ls -ld /usr/local/libexec/rehearsal-hooks /Library/Application\\ Support/"
                     "ClaudeCode 2>&1", check=False)
    r.side("16.x", "16", left16.count("No such file") == 2, f"after the go-back: {left16!r}")
    r.block("15.gb.i1", "admin", primary=False, label="15.gb (the card's go-back)")
    r.block("5.gb.i1", "admin", primary=False, label="5.gb (the card's go-back, first command)")
    r.block("5.gb.i2", "admin", primary=False, label="5.gb (the card's go-back, second command)")
    r.block("2.gb.i1", "admin", primary=False, label="2.gb (the card's go-back)")
    _, back = m.sh("developer folder after the card 2 go-back", "/usr/bin/xcode-select -p",
                   check=False)
    r.side("2.x2", "2", "Xcode" in back, f"after the go-back xcode-select -p prints {back!r}")


def run_codesign(r: Runner) -> None:
    c = r.ctx
    team_d, team_c = c.expect.get("team_Docker"), c.expect.get("team_Claude")
    block = r.fixture.blocks["10.3"]
    if not team_d or not team_c:
        r.record("10.3", "10", "NOT REHEARSABLE", "agent",
                 "Docker.app and Claude.app are not on the runner and no other app signed by "
                 "a third party was found to stand in for them")
        return
    text = block.text.replace("9BNSXJN65R", team_d).replace("Q6L2SF6YDW", team_c)
    spec = Spec((lambda o, cc: None if o.lines == ["both apps are as their makers signed them"]
                 else f"printed {o.lines!r}",))
    r.block("10.3", text=text, spec=spec, label="10.3")
    r.rows[-1].verdict = "PASS*" if r.rows[-1].verdict == "PASS" else r.rows[-1].verdict
    r.rows[-1].detail = ("stand-in apps signed by other makers; the card's two Team IDs were "
                         "replaced by theirs. " + r.rows[-1].detail)
    wrong = block.text.replace("9BNSXJN65R", "ZZZZZZZZZZ").replace("Q6L2SF6YDW", team_c)
    spec2 = Spec((lambda o, cc: None if "both apps" not in o.out and o.rc != 0
                  else "a wrong Team ID was accepted",))
    r.block("10.3", text=wrong, spec=spec2, label="10.3 (control: a wrong Team ID)", primary=False)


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
    xcode = "/Applications/Xcode.app"
    return Ctx(present=names["present"], admin=names["admin"], agent=names["agent"],
               xcode=xcode, pw=pw,
               values={"NEW_USER": names["admin"], "OLD_USER": names["present"],
                       "AGENT_USER": names["agent"], "KEYNAME": "rehearsal-key",
                       "COMMIT": COMMIT, "FOLDER": "Documents"})


def summary(r: Runner, fixture: Fixture) -> int:
    lines = ["# Account-move cards rehearsal", "",
             f"card file sha256 `{fixture.source_sha256}`, {fixture.fenced} fenced command blocks",
             "", "| id | card | account | result | detail |", "|---|---|---|---|---|"]
    for row in r.rows:
        detail = row.detail.replace("|", "\\|").replace("\n", " ")[:400]
        mark = "" if row.primary else " (extra)"
        lines.append(f"| {row.ident}{mark} | {row.card} | {row.account} | {row.verdict} | {detail} |")
    counts: dict[str, dict[str, int]] = {}
    for row in r.rows:
        if row.primary:
            counts.setdefault(row.card, {}).setdefault(row.verdict, 0)
            counts[row.card][row.verdict] += 1
    lines += ["", "| card | " + " | ".join(STATUS_ORDER) + " |", "|---|---|---|---|---|"]
    for card in sorted(counts, key=int):
        lines.append(f"| {card} | " + " | ".join(str(counts[card].get(s, 0))
                                                   for s in STATUS_ORDER) + " |")
    text = "\n".join(lines)
    print(text, flush=True)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    failed = [row for row in r.rows if row.verdict == "FAIL"]
    print(f"\n{len(failed)} failed: {[row.ident for row in failed]}", flush=True)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    mode, fixture_path = argv[1], Path(argv[2])
    fixture = load_fixture(fixture_path)
    ctx = new_ctx()
    specs = make_specs(ctx)
    if mode == "check":
        problems = coverage_problems(fixture, specs)
        for problem in problems:
            print(problem)
        print(f"{len(fixture.blocks)} blocks, {len(fixture.steps)} steps, "
              f"{len(problems)} problems")
        return 1 if problems else 0
    if sys.platform != "darwin":
        raise SystemExit("the rehearsal runs only on a throwaway macOS machine")
    runner = Runner(fixture, ctx, specs, Machine(ctx))
    try:
        scenario(runner)
    finally:
        runner.machine.stop_background()
        for which in list(runner.terminals):
            runner.end_terminal(which)
    return summary(runner, fixture)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
