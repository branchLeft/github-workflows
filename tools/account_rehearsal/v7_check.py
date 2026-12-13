"""Static checks of the later and removal cards (v7), run before any block is rehearsed.

  v7_check.py FIXTURE.json   every block: zsh syntax, the posted rules, a name tested before use

Rules (from the decisions for the cards): no comment lines, no tabs, no `...`, no word for the
clipboard, no history expansion (a `!` followed by anything but a space or `=`), no program
called by its bare name (only zsh builtins, and programs by full path), and every block that
uses an account name tests the accounts file first (old_ok, agent_ok or need NEW_USER).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BARE = (
    "sudo find tar tr sed awk grep wc head sort cat cmp mkdir rm chmod chown ssh ssh-keygen git "
    "dscl dseditgroup sysadminctl fdesetup diskutil sysctl stat id ps df du xargs ls visudo cp "
    "mktemp shasum"
).split()
BUILTIN_OK = {"echo", "printf", "read", "true", "false", "test", "print", "export", "typeset",
              "local", "exit", "cd", "return", "for", "do", "done", "if", "then", "else", "fi",
              "while", "unset"}
NAME_REF = re.compile(r"val (OLD_USER|OLD_UID|AGENT_USER|NEW_USER)\b|\$\{?(OLD_USER|OLD_UID|AGENT_USER|NEW_USER)\b")
TYPED = re.compile(r"read -r (\w+)")


def strip_quotes(text: str) -> str:
    """Blank out the text inside single and double quotes, so only what the shell runs is checked."""
    out, quote = [], None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            out.append(" ")
        elif ch in "'\"":
            quote = ch
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def bare_commands(text: str) -> list[str]:
    found = []
    for word in BARE:
        for m in re.finditer(r"(?:^|[\s;&|(){}])" + re.escape(word) + r"(?=[\s;&|)}]|$)", strip_quotes(text), re.M):
            found.append(word)
    return found


def bang_problems(text: str) -> list[str]:
    bad = []
    for m in re.finditer(r"!(?=\S)", strip_quotes(text)):
        nxt = text[m.end():m.end() + 1]
        if nxt not in ("=", "("):
            bad.append("history-like !" + nxt)
    return bad


def syntax(text: str) -> str | None:
    with tempfile.NamedTemporaryFile("w", suffix=".zsh", delete=False) as handle:
        handle.write(text + "\n")
        path = handle.name
    proc = subprocess.run(["/bin/zsh", "-n", path], capture_output=True, text=True, check=False)
    Path(path).unlink()
    return None if proc.returncode == 0 else (proc.stderr or "zsh -n failed").strip()


GUARDS = ("old_ok && ", "agent_ok && ", "need NEW_USER && ")


def name_problem(text: str) -> str | None:
    """The first use of an account name in the block body must come after a test of the names."""
    # The preamble defines the tests and mentions the names inside read_accounts, before the
    # definitions of old_ok and agent_ok; only the body that follows them is checked.
    anchor = text.find("agent_ok() {")
    if anchor < 0:
        return None
    body = text[anchor:]
    first = NAME_REF.search(body)
    if first is None:
        return None
    guard_at = [body.find(g) for g in GUARDS if body.find(g) >= 0]
    if not guard_at or min(guard_at) > first.start():
        return "uses an account name before the test that checks it"
    return None


def selftest(fixture: Path) -> str | None:
    """Take the guard off the block that refers to the accounts most, and show the check names it."""
    data = json.loads(fixture.read_text())
    target = next((b for b in data["blocks"] if b["id"] == "R1.3"), None)
    if target is None:
        return "the self-test block R1.3 is not in the fixture"
    cut = "{ old_ok && agent_ok && need NEW_USER; } && "
    if cut not in target["text"]:
        return "the guard to take off is not in R1.3, so the self-test cannot run"
    target["text"] = target["text"].replace(cut, "", 1)
    sabotaged = Path(tempfile.mkstemp(suffix=".json")[1])
    sabotaged.write_text(json.dumps(data))
    named = [p for p in check(sabotaged) if p.startswith("[R1.3]") and "before the test" in p]
    sabotaged.unlink()
    return None if named else "the check did not notice the guard taken off R1.3"


def check(fixture: Path) -> list[str]:
    data = json.loads(fixture.read_text())
    problems: list[str] = []
    for block in data["blocks"]:
        bid, text = block["id"], block["text"]
        if not block["good"]:
            problems.append(f"[{bid}] has no Good line")
        for line in text.splitlines():
            if line.lstrip().startswith("#"):
                problems.append(f"[{bid}] a comment line")
        if "\t" in text:
            problems.append(f"[{bid}] a tab")
        if "..." in text:
            problems.append(f"[{bid}] contains ...")
        if "clipboard" in text.lower():
            problems.append(f"[{bid}] contains the word clipboard")
        for word in bare_commands(text):
            problems.append(f"[{bid}] runs {word} by its bare name, not by full path")
        for hit in bang_problems(text):
            problems.append(f"[{bid}] {hit}")
        err = syntax(text)
        if err:
            problems.append(f"[{bid}] zsh -n: {err.splitlines()[0]}")
        pr = name_problem(text)
        if pr:
            problems.append(f"[{bid}] {pr}")
    return problems


def main(argv: list[str]) -> int:
    fixture = Path(argv[1])
    problems = check(fixture)
    for line in problems:
        print(line)
    missed = selftest(fixture)
    if missed:
        problems.append(f"self-test: {missed}")
        print(f"self-test: {missed}")
    else:
        print("self-test: with the guard taken off R1.3 the check names it (red, as it must)")
    print(f"{len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
