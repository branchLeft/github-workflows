"""The agents' own check before the account move: every repository and worktree is landed or pushed.

Run as the present account while the agents can still reach that home. It prints the same lines
as card 17 step 4 (the folders searched, then one OK or LOOK line per repository), then one count line for what is left in
`~/.worktrees`. Zero LOOK and zero folders left in `~/.worktrees` is what the cards ask for
before card 9. It changes nothing.

    python3 agent_repo_check.py [--home PATH] [--folders NAME ...] [--limit SECONDS] [--list-worktrees]

Exit status: 0 when every line is OK and no worktree is left, 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

GIT = "/usr/bin/git"
MAX_DEPTH = 5
NAMED = ("branchLeft", "Developer", "Documents", "Desktop", "code", "src", "projects")


def git(repo: Path, *args: str) -> tuple[int, str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_SYSTEM": "/dev/null"}
    done = subprocess.run(
        [GIT, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
        capture_output=True, text=True, env=env, check=False)
    return done.returncode, done.stdout


def repositories(home: Path, folders: list[str]) -> list[Path]:
    """Every folder holding a `.git` (a folder or a file) down to five levels inside the named
    folders of the home. It never starts at the home itself, so it never reads `Library`."""
    found: list[Path] = []
    for name in folders:
        top = home / name
        if not top.is_dir():
            continue
        base_depth = len(top.parts)
        for root, dirs, files in os.walk(top):
            here = Path(root)
            if ".git" in dirs or ".git" in files:
                found.append(here)
                dirs[:] = []
                continue
            if len(here.parts) - base_depth >= MAX_DEPTH - 1:
                dirs[:] = []
    return sorted(set(found))


def check(repo: Path) -> tuple[str, str]:
    why: list[str] = []
    rc, dirty = git(repo, "status", "--porcelain")
    if rc != 0:
        why.append("git-failed")
    rc, refs = git(repo, "for-each-ref", "--format=%(refname:short)|%(upstream)|%(upstream:track)",
                   "refs/heads")
    if rc != 0:
        why.append("git-failed")
    ahead = next((ln for ln in refs.splitlines()
                  if ln.count("|") >= 2 and (ln.split("|")[1] == "" or "ahead" in ln)), "")
    rc, stash = git(repo, "stash", "list")
    if rc != 0:
        why.append("git-failed")
    if dirty.strip():
        why.append("uncommitted")
    if ahead:
        why.append(f"unpushed({ahead})")
    if stash.strip():
        why.append("stash")
    return ("LOOK" if why else "OK"), "".join(" " + w for w in why)


def worktree_folders(home: Path) -> list[str]:
    folder = home / ".worktrees"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", default=str(Path.home()))
    parser.add_argument("--limit", type=float, default=600.0)
    parser.add_argument("--progress", type=int, default=20)
    parser.add_argument("--list-worktrees", action="store_true")
    parser.add_argument("--folders", nargs="*", default=list(NAMED),
                        help="the folders of the home to search (default: %s)" % " ".join(NAMED))
    args = parser.parse_args(argv)
    home = Path(args.home)
    start = time.monotonic()
    looks = 0
    checked = 0
    present = [f for f in args.folders if (home / f).is_dir()]
    print(f"searched in the home: {' '.join(present)} (nothing else in the home is searched)")
    for repo in repositories(home, args.folders):
        if time.monotonic() - start > args.limit:
            print(f"LOOK  stopped after {args.limit:.0f} seconds, {checked} repositories checked; "
                  "run it again", flush=True)
            looks += 1
            break
        verdict, why = check(repo)
        checked += 1
        looks += verdict == "LOOK"
        print(f"{verdict}  {repo}{why}", flush=True)
        if checked % args.progress == 0:
            print(f"... {checked} repositories checked, {time.monotonic() - start:.0f} s", flush=True)
    left = worktree_folders(home)
    print(f"checked {checked} repositories")
    print(f"left in .worktrees: {len(left)}")
    if args.list_worktrees:
        for name in left:
            print(f"  {name}")
    print(f"LOOK lines: {looks}")
    return 0 if looks == 0 and not left else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
