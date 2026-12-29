# test_codeowners.py

Checks `.github/CODEOWNERS` against a fixed table of sample paths and a few structural rules. It reads the file only and edits nothing on disk. It uses the standard library only.

```bash
python3 tools/test_codeowners.py                      # .github/CODEOWNERS
python3 tools/test_codeowners.py --codeowners PATH    # another copy of the file
```

It exits 0 when every check passes and 1 otherwise, printing each wrong path or broken rule.

## What it holds

- A last-match-wins matcher with GitHub's semantics. A pattern whose last segment has a wildcard does not reach into subdirectories unless it ends in `/`. A line that names no owner removes ownership.
- One table of sample paths, each with its class and whether the owner must hold it. The owner holds only what defines a barrier on agents and the owner's own prose: this file, ruleset and branch-protection names, agent instructions, the reusable workflows and composite actions other repos call to judge a merge, an image, an apply or a publish, the scripts and settings they run, the release workflows and tools, the signer list, the published pre-commit hook definitions, the scan and standards exemption files, and the README and licence text. Every released class has a sample too: the tests, fixtures, test helpers and prose of a gate, workflow prose, release fragments, lint and format settings, lockfiles and version pins, and the paths that guard nothing here.

- Every file under `.github/workflows/` other than a `.md` file or one named in `RELEASED_WORKFLOWS` must be owned, so a new workflow file is owner-owned from the day it is added. Deleting the directory line turns the check red.
- A read of every file under `.github/workflows/` and `.github/actions/*/action.yml` against the hold rule: a file that is a reusable workflow, names a secret other than `GITHUB_TOKEN`, carries an `environment:`, grants any write permission, has no explicit permissions block, or declares secrets on `workflow_call` must be owned. A file that matches and is not owned turns the check red, so a new workflow cannot be released by accident. The `codeowners-self` workflow runs when anything under those directories changes.

## Structural checks

- No catch-all line.
- Every line names exactly the owner team, or no owner at all to release a path. A shared line never goes without the owner.
- No work-item reference (`#` followed by digits) anywhere in the file.
- The last seven lines are the shared set from the standards template, in template order, with `/.github/workflows/docs-lint.yml` last.

## Sabotage

Every default run also breaks a copy of the file in memory and requires the checks to turn red:

- delete each line in turn, which must make a sample or a structural check fail
- append a catch-all
- append a line that names no owner for `/.github/actions/`
- move the shared `/.github/workflows/docs-lint.yml` line to the top

The sabotage is skipped when the file itself is red.

## Changing the table

A path that moves from owned to released, or back, is an ownership change: edit the table and `.github/CODEOWNERS` in the same pull request and say why in its description. The check runs as the `codeowners-self` workflow on every pull request.
