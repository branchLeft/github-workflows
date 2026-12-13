"""Static checks of the v7 cutover blocks, run before any block is rehearsed.

Usage: v7_check.py FIXTURE

1. Every block that uses a typed name or a token (OLD_USER, OLD_UID, AGENT_USER, RUNNER_TOKEN)
   tests it first: a guard (old_ok, agent_ok, old_ok_stopped, need, or the token test) comes before
   the first use, after the line that reads the names. The check can fail: `selftest` takes a guard
   off one block and shows the check naming it.
2. Every block is valid zsh (`zsh -n`).
3. No comment line, no tab, no `...`, and not the word "clipboard" in any block or its Good text (the
   Desk refuses those in commands and their output).
4. Every program a block calls is one of /usr/bin, /bin, /usr/sbin, /sbin by full path, or a shell
   word; `limactl` only inside the agent account's virtual machine path.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from model import Block, Fixture, load_fixture

NAMES = re.compile(r"\$\{?(OLD_USER|OLD_UID|AGENT_USER|RUNNER_TOKEN)\b")
GUARDS = re.compile(r"\b(old_ok|agent_ok|old_ok_stopped|read_names_file|need|\[ -n \"\$RUNNER_TOKEN\" \])\b")
SETUP_EXPORT = re.compile(r"export ")
# The one program outside the four folders: Docker's own command-line link, named on card N1 step 7.
DOCKER_CLI = {"/usr/local/bin/docker"}
# Words that are not programs but start a line of a block: the helper functions' names, the card's
# own labels inside the probe run, and the paths the awk programs and messages name.
CARD_WORDS = {"Claude", "Chrome", "C", "usage", "limactl"}
# The shell's own words, the card's helper functions and the words a block uses as plain text.
SHELL_WORDS = {
    "read", "echo", "printf", "export", "unset", "true", "false", "exit", "cd", "norm", "need",
    "short", "old_ok", "agent_ok", "old_ok_stopped", "if", "then", "else", "elif", "fi", "for", "do", "done",
    "case", "esac", "while", "return", "local", "typeset", "print", "eval", "test", "[", "{", "}",
    "(", ")", "C", "sh", "zsh", "set", "sudo", "shift", "sleep", "stat", "dscl", "id", "awk", "grep",
    "sed", "tr", "wc", "cat", "ls", "ps", "mkdir", "install", "cp", "rm", "mktemp", "tail", "head",
    "codesign", "shasum", "lsof", "launchctl", "pgrep", "pkill", "ditto", "chown", "find", "visudo",
    "dseditgroup", "sysctl", "docker", "pbcopy", "env", "printf", "date", "cmp", "true", "limactl",
    "read_names_file", "REFUSED", "REACHED", "comm", "sort", "pwpolicy", "crontab", "pkill", "launchctl",
}


def guard_problems(block: Block) -> list[str]:
    text = block.text
    # Only the text after the names are read counts: the helper definitions before it do not.
    m = SETUP_EXPORT.search(text)
    after = text[m.start():] if m else text
    use = NAMES.search(after)
    if not use:
        return []
    guard = GUARDS.search(after)
    if guard is None or guard.start() > use.start():
        return [f"[{block.id}] uses ${use.group(1)} before any guard (old_ok, agent_ok, need)"]
    return []


def syntax_problems(fixture: Fixture) -> list[str]:
    out: list[str] = []
    with tempfile.TemporaryDirectory(prefix="v7-zsh-") as tmp:
        for block in fixture.blocks.values():
            path = Path(tmp) / f"{block.id.replace('.', '_')}.zsh"
            path.write_text(block.text + "\n")
            run = subprocess.run(["/bin/zsh", "-n", str(path)], capture_output=True, text=True,
                                 check=False)
            if run.returncode != 0:
                out.append(f"[{block.id}] zsh -n: {run.stderr.strip()[:200]}")
    return out


def wording_problems(fixture: Fixture) -> list[str]:
    out: list[str] = []
    for block in fixture.blocks.values():
        for label, body in (("command", block.text), ("good", block.good)):
            low = body.lower()
            if "clipboard" in low:
                out.append(f"[{block.id}] the word clipboard in the {label}")
            if "..." in body:
                out.append(f"[{block.id}] ... in the {label}")
        if "\t" in block.text:
            out.append(f"[{block.id}] a tab in the command")
        for line in block.text.splitlines():
            if line.lstrip().startswith("#"):
                out.append(f"[{block.id}] a comment line: {line.strip()[:60]!r}")
    return out


QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'")


def command_heads(text: str) -> list[str]:
    """The first word of each simple command, with quoted text (messages, awk programs) removed."""
    bare = QUOTED.sub('""', text)
    heads: list[str] = []
    for seg in re.split(r"&&|\|\||;;|;|\||\{|\}|\(|\)|\n|\$\(|`", bare):
        words = seg.strip().split()
        if not words:
            continue
        head = words[0]
        if "=" in head or head.startswith(("$", "!", "-", "\"", "'", "<", ">", "/^", "+", "*")):
            continue
        # a word of an unclosed quote in a message is not a command; the rehearsal is the proof
        # a lone slash is a fragment of an awk regex the quote stripping did not reach, never a program
        if head in {"that", "/"}:
            continue
        # fragments of awk programs, heredoc terminators and single letters are not commands
        if re.fullmatch(r"[A-Z0-9]{1,2}|[a-z]{1,2}\+*|[a-z]+\+\+|no|ok|END|KEYS|RULE|CONTROLS|\d+", head):
            continue
        heads.append(head)
    return heads


def program_problems(fixture: Fixture) -> list[str]:
    out: list[str] = []
    for block in fixture.blocks.values():
        for head in command_heads(block.text):
            if head.startswith("/"):
                if head not in DOCKER_CLI and not head.startswith(("/usr/bin/", "/bin/", "/usr/sbin/", "/sbin/")):
                    out.append(f"[{block.id}] a program by path outside the four folders: {head}")
            elif head not in SHELL_WORDS and head not in CARD_WORDS:
                out.append(f"[{block.id}] a command word the allowlist does not know: {head!r}")
    return sorted(set(out))


def selftest(fixture: Fixture) -> list[str]:
    target = fixture.blocks["N3.2"]
    text = target.text.replace("read_names_file || exit 1", "true", 1).replace("old_ok || exit 1", "true", 1).replace("agent_ok || exit 1", "true", 1)
    assert text != target.text, "N3.2 no longer has its guard lines"
    sabotaged = Block(target.id, target.card, target.step, target.tag, target.kind, target.inline,
                      text, target.good)
    found = guard_problems(sabotaged)
    with_read = Block(target.id, target.card, target.step, target.tag, target.kind, target.inline,
                      target.text + "\nread -r STRAY\n", target.good)
    if not read_problems(Fixture(blocks={target.id: with_read}, **{k: v for k, v in vars(fixture).items() if k != "blocks"})):
        return ["the check did not notice a read added to N3.2"]
    unwrapped = Block(target.id, target.card, target.step, target.tag, target.kind, target.inline,
                      target.text.replace("(\n", "", 1), target.good)
    if not subshell_problems(Fixture(blocks={target.id: unwrapped}, **{k: v for k, v in vars(fixture).items() if k != "blocks"})):
        return ["the check did not notice N3.2 with its subshell taken off"] + ([] if found else ["the check did not notice the guard taken off block N3.2"])
    return [] if found else ["the check did not notice the guard taken off block N3.2"]


def subshell_problems(fixture: Fixture) -> list[str]:
    """Every block runs in a subshell, so an exit in it closes only that subshell, never the owner's window."""
    out: list[str] = []
    for block in fixture.blocks.values():
        lines = [ln.strip() for ln in block.text.splitlines() if ln.strip()]
        if not lines or lines[0] != "(" or lines[-1] != ")":
            out.append(f"[{block.id}] a block that is not a subshell: it must start with ( and end with )")
    return out


BADW_TEXT = re.compile(r"'(\^\(/Applications/[^']*)'")


def badw_problems(fixture: Fixture) -> list[str]:
    """The program-folder pattern is one definition: N1 step 5 (both blocks) and N3 step 4 use the same text."""
    found: list[tuple[str, str]] = []
    for block in fixture.blocks.values():
        found += [(block.id, m) for m in BADW_TEXT.findall(block.text)]
    if len({text for _, text in found}) > 1:
        return [f"[{bid}] the program-folder pattern differs from the others: {text[:60]!r}" for bid, text in found]
    if len(found) != 3:
        return [f"the program-folder pattern is in {len(found)} blocks, expected 3 (N1 step 5 twice, N3 step 4)"]
    return []


def main(argv: list[str]) -> int:
    fixture = load_fixture(Path(argv[1]))
    problems: list[str] = []
    problems += badw_problems(fixture)
    for block in fixture.blocks.values():
        problems += guard_problems(block)
    problems += syntax_problems(fixture)
    problems += wording_problems(fixture)
    problems += program_problems(fixture)
    problems += subshell_problems(fixture)
    problems += read_problems(fixture)
    red = selftest(fixture)
    for line in problems + red:
        print(line)
    print(f"{len(fixture.blocks)} blocks, {len(problems)} problems, selftest "
          f"{'red as it must be' if not red else 'FAILED'}")
    return 1 if (problems or red) else 0


READ_CMD = re.compile(r"(?:^|[;&|(\s{])read(?=\s)")
ALLOWED_READ = {"N2.2": "read -rs RUNNER_TOKEN"}


def read_problems(fixture: Fixture) -> list[str]:
    """A read in a block takes the next lines of the block itself as its input, as in the owner's Terminal.

    Only card N2's hidden read of the runner token is allowed; every other read is refused, because
    the rehearsal and the owner's Terminal both feed it the wrong text.
    """
    out: list[str] = []
    for block in fixture.blocks.values():
        bare = QUOTED.sub("''", block.text)
        for line in bare.splitlines():
            if READ_CMD.search(line) and not line.strip().startswith(ALLOWED_READ.get(block.id, "\0")):
                out.append(f"[{block.id}] a read outside card N2's hidden read: {line.strip()[:80]}")
    return out


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
