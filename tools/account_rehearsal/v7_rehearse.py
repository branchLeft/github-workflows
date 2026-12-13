"""Rehearse the v7 cutover blocks on a throwaway macOS machine, against stand-ins.

Usage: v7_rehearse.py check FIXTURE           static checks (v7_check.py), any machine
       v7_rehearse.py section FIXTURE NAME    one workflow step's blocks; macOS only
       v7_rehearse.py summary FIXTURE         the result table, from the state folder

The machinery is the v6 rehearsal's: the same Runner, Terminal, Machine stand-ins, state folder and
result rows. What is new is which blocks run, what each must print, and what the stand-in stands
in for: the two apps' maker identifiers (the stand-in apps are links to signed apps on the image),
and the drop folder the agents would make. The names are typed once, in N1 step 2, and kept in
/var/db/branchleft-cards/accounts; every later block reads that file. A block that needs a real
restart or a real login is listed as NOT REHEARSABLE with its reason, and is never counted as passed.
"""
# ruff: noqa: TRY003

from __future__ import annotations

import sys
from pathlib import Path

import v7_check
from model import Fixture, load_fixture
from run import Runner, load_rows, new_ctx, save_rows, state_dir, summary
from specs import Ctx, Spec, has, lacks, rc0, stopped
from standins import Machine

NOT_REHEARSABLE_V7 = {
    "N1.7": "Docker's own first screen and its administrator prompt (the stand-in Docker is a link)",
    "N1.8": "the claude.ai sign-in and the emailed code",
    "N2.1": "GitHub's Runners page and the token page",
    "N2.3": "GitHub's Runners page",
    "N3.6": "a real restart and the start-up unlock",
    "N3.8": "a real login of the agent account and its virtual machine after a restart",
}

# The stand-in apps are links to apps another maker signed, found on the image; the card's maker
# identifiers are replaced by theirs in the rehearsed text only. The card text is not changed.
# Chrome is the image's own Google Chrome: its team identifier is read from it, not borrowed.
MAKER_SWAPS = {
    "9BNSXJN65R": "DOCKER_TEAM",
    "Q6L2SF6YDW": "CLAUDE_TEAM",
    "EQHXZ8M8AV": "CHROME_TEAM",
}

# The rehearsal maps the card's /var/db/branchleft-cards to this folder (map.json), so the stand-in
# commands name the mapped path too.
NAMES_FILE = "/var/db/rehearsal-cards/accounts"
STOPS = Spec((stopped(), has(r"^STOP: ")), ())


def not_rehearsable(runner: Runner, bid: str) -> None:
    """A step the stand-in cannot run: a row with its reason, never a pass."""
    reason = NOT_REHEARSABLE_V7[bid]
    runner.record(bid, bid.split(".")[0], "NOT REHEARSABLE", "-", reason)
    print(f"[{bid}] NOT REHEARSABLE: {reason}", flush=True)


def swapped(text: str, ctx: Ctx) -> str:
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
               f"sudo install -d -m 700 /Users/Shared/branchleft-handover && "
               f"echo 'bundle stand-in' | sudo tee /Users/Shared/branchleft-handover/"
               f"workspace-move.bundle >/dev/null && "
               f"sudo chmod 644 /Users/Shared/branchleft-handover/workspace-move.bundle && "
               f"sudo chown -R {ctx.present}:staff /Users/Shared/branchleft-handover; ls -l /Users/Shared")
    machine.sh("the guardrails folder and the managed settings file the proof's controls look for",
               "sudo install -d -m 755 /usr/local/libexec/branchleft-guardrails && "
               "sudo install -d -m 755 '/Library/Application Support/ClaudeCode' && "
               "sudo sh -c 'echo {} > \"/Library/Application Support/ClaudeCode/managed-settings.json\"'")
    machine.start_background(ctx.present, ["/bin/sh", "-c", "exec sleep 3600"])


def names_stops(runner: Runner, bid: str, label: str) -> None:
    """N1 step 2 with a typed value that must stop it: empty, the agent name is the present account's
    own, an account that does not exist."""
    r = runner
    cases = (
        ("empty names", "EMPTY+EMPTY+EMPTY+EMPTY"),
        ("the agent name is the present account's own",
         f"{r.ctx.present}+{r.ctx.values['OLD_UID']}+{r.ctx.present}+{r.ctx.admin}"),
        ("an account that does not exist", "no-such-account-xyz+999+no-such-account-xyz+no-such-account-xyz"),
    )
    for case, typed in cases:
        before = r.machine.fingerprint()
        r.block(bid, "admin", typed=typed, label=f"{label} (control: {case})", primary=False,
                spec=STOPS)
        r.side(f"{label} (control: {case}) nothing changed", bid.split(".")[0],
               r.machine.fingerprint() == before, "the machine's fingerprint is as it was")


def names_file_control(r: Runner, bid: str) -> None:
    """The names file must be root:wheel 644. With it open to all, the block must stop and change nothing."""
    r.machine.sh("the names file opened to all (control set-up)", f"sudo chmod 666 {NAMES_FILE}")
    before = r.machine.fingerprint()
    stops = Spec((stopped(), has(r"names file is missing or is not root:wheel 644")), ())
    r.block(bid, "admin", label=f"{bid} (control: the names file is not root:wheel 644)",
            primary=False, spec=stops)
    r.side(f"{bid} (control: names file) nothing changed", bid.split(".")[0],
           r.machine.fingerprint() == before, "the machine's fingerprint is as it was")
    r.machine.sh("the names file put back as the card keeps it", f"sudo chmod 644 {NAMES_FILE}")


def without_console(r: Runner, bid: str) -> str:
    """The stand-in's console belongs to the runner's own login, not to the admin account. As v6 did
    for its step 9.5, the rehearsed run takes that one guard line out; console_control runs it with
    the guard in place, which must stop, so the guard itself is still rehearsed."""
    text = r.fixture.blocks[bid].text
    kept = [line for line in text.splitlines() if "/dev/console" not in line]
    assert len(kept) == len(text.splitlines()) - 1, f"{bid} no longer has one console guard line"
    return swapped("\n".join(kept), r.ctx)


def console_control(r: Runner, bid: str, nothing: str) -> None:
    stops = Spec((stopped(), has(r"^STOP: the screen in front belongs to another account")), ())
    r.block(bid, "admin", label=f"{bid} (control: the screen in front is another account's)",
            primary=False, spec=stops)
    print(f"[{bid}] control expects the console STOP ({nothing})", flush=True)


def run_section(runner: Runner, name: str) -> None:
    r = runner
    names = f"{r.ctx.present}+{r.ctx.values['OLD_UID']}+{r.ctx.agent}+{r.ctx.admin}"
    if name == "setup":
        standins(r.ctx, r.machine)
        r.record("setup", "0", "PASS", "-", "stand-ins made")
    elif name == "names":
        names_stops(r, "N1.2", "N1.2")
        r.block("N1.2", "admin", typed=names)
        # The names are typed once: a second run must stop before anything is written.
        r.block("N1.2", "admin", label="N1.2 (control: typed again, the names are already kept)",
                primary=False, typed=names,
                spec=Spec((stopped(), has(r"STOP: the names are already kept")), ()))
    elif name == "keys":
        r.block("N1.3", "admin")
        r.block("N1.3", "admin", label="N1.3 (the second run)", primary=False)
    elif name == "agent":
        r.block("N1.5", "agent")
        r.block("N1.6", "agent")
        not_rehearsable(r, "N1.7")
        not_rehearsable(r, "N1.8")
    elif name == "register":
        r.block("N2.2", "admin", typed="EMPTY", label="N2.2 (control: no code)",
                primary=False, spec=STOPS)
        r.block("N2.2", "admin", typed="RUNNER_TOKEN")
        not_rehearsable(r, "N2.1")
        not_rehearsable(r, "N2.3")
    elif name == "checks":
        names_file_control(r, "N3.2")
        console_control(r, "N3.2", "Nothing was changed")
        r.block("N3.2", "admin", text=without_console(r, "N3.2"))
    elif name == "moves":
        r.block("N3.3", "admin")
        r.block("N3.3.2", "admin", label="N3.3 go-back (swaps the names back)")
        r.block("N3.3", "admin", label="N3.3 (again after the go-back)", primary=False)
    elif name == "stop":
        console_control(r, "N3.4", "Nothing was ended")
        r.block("N3.4", "admin", text=without_console(r, "N3.4"))
        r.block("N3.4", "admin", label="N3.4 (the second run)", primary=False,
                text=without_console(r, "N3.4"))
    elif name == "proof":
        # Part of the proof runs: with the old account still an administrator (the lock is OPEN, so it
        # is not yet written here) the block must stop at its first check, and write no result.
        r.block("N3.7", "admin", label="N3.7 (control: the old account is still an administrator)",
                primary=False, spec=STOPS)
        not_rehearsable(r, "N3.6")
        not_rehearsable(r, "N3.8")
    elif name == "gobacks":
        r.block("N1.gb", "admin")
        r.block("N2.gb", "admin")
    else:
        raise SystemExit(f"no section {name}")


def specs_v7(ctx: Ctx) -> dict[str, Spec]:
    names_pass = (rc0(), has(r"names kept"))
    return {
        "N1.0": Spec((rc0(),), ("admin",)),
        "N1.2": Spec((*names_pass, has(r"agent account: admin groups 0, programs running 0"),
                      has(r"Docker is as its maker signed it")), ("admin",)),
        "N1.3": Spec((rc0(), has(r"drop folder: no key-like file"),
                      has(r"both keys copied; their digests match the originals"),
                      has(r"Claude copy is as its maker signed it"),
                      has(r"Chrome copy is as its maker signed it"), lacks(r"PRIVATE KEY")),
                     ("admin",)),
        "N1.5": Spec((rc0(), has(r"^admin: 0  agent programs: 0$"), has(r"^end of list$")), ()),
        "N1.6": Spec((rc0(), has(r"both apps are as their makers signed them")), ()),
        "N2.2": Spec((rc0(), has(r"Runner successfully added"), has(r"active \(running\)"),
                      has(r"PASS: runner added")), ("admin",), None, 900.0),
        "N3.2": Spec((rc0(), has(r"left in \.worktrees: 0"), has(r"CHECKS PASSED")), ("admin",)),
        "N3.3": Spec((rc0(), has(r"rule moved to the agent account"),
                      has(r"agent account holds the rule")), ("admin",)),
        "N3.3.2": Spec((rc0(),), ("admin",)),
        "N3.4": Spec((rc0(), has(r"nothing besides system helpers"),
                      has(r"PASS: the old account runs nothing")), ("admin",)),
        "N1.gb": Spec((rc0(), has(r"N1 go-back done")), ("admin",)),
        "N2.gb": Spec((rc0(), has(r"N2 go-back done")), ("admin",)),
    }


class V7Runner(Runner):
    """The v6 Runner, with each block's maker identifiers swapped for the stand-in's."""

    def block(self, bid: str, account: str | None = None, **kwargs):  # type: ignore[override]
        if "text" not in kwargs or kwargs["text"] is None:
            kwargs["text"] = swapped(self.fixture.blocks[bid].text, self.ctx)
        return super().block(bid, account, **kwargs)


def rehearse_section_v7(fixture: Fixture, name: str) -> int:
    state = state_dir()
    ctx_path, rows_path = state / "ctx.json", state / "rows.json"
    ctx = new_ctx() if name == "setup" else Ctx.from_json(ctx_path.read_text())
    runner = V7Runner(fixture, ctx, specs_v7(ctx), Machine(ctx))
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
