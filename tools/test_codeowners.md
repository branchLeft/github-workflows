# test_codeowners.py

Checks `.github/CODEOWNERS` against a fixed table of sample paths and a few structural rules. It reads the file only and edits nothing on disk. It uses the standard library only.

```bash
python3 tools/test_codeowners.py                      # .github/CODEOWNERS
python3 tools/test_codeowners.py --codeowners PATH    # another copy of the file
```

It exits 0 when every check passes and 1 otherwise, printing each wrong path or broken rule.

## What it holds

- A last-match-wins matcher with GitHub's semantics. A pattern whose last segment has a wildcard does not reach into subdirectories unless it ends in `/`. A line that names no owner removes ownership.
- One table of sample paths, each with its class and whether the owner must hold it. Every kept class has a sample: everything under `.github/` (workflows, actions, Dependabot settings), `CODEOWNERS`, ruleset and branch-protection names, the signer list and trust directory, the published pre-commit hook definitions, the licence text, the scan and standards exemption files, and the README. The dropped paths have samples too: the lint tools, their tests and docs, `RUNBOOK.md`, and the format and ignore files.

## Structural checks

- No catch-all line.
- Every line names exactly the owner team.
- No work-item reference (`#` followed by digits) anywhere in the file.
- The last seven lines are the shared set from the standards template, in template order, with `/.github/workflows/docs-lint.yml` last. The `/.github/CODEOWNERS` and two workflow lines are redundant with the `/.github/` line; they stay because the standards sync check requires them.

## Sabotage

Every default run also breaks a copy of the file in memory and requires the checks to turn red:

- delete each line in turn, which must make a sample or a structural check fail
- append a catch-all
- append a line that names no owner for `/.github/actions/`
- move the shared `/.github/workflows/docs-lint.yml` line to the top

The sabotage is skipped when the file itself is red.

## Changing the table

A path that moves from owned to released, or back, is an ownership change: edit the table and `.github/CODEOWNERS` in the same pull request and say why in its description. The check runs as the `codeowners-self` workflow on every pull request that touches `.github/CODEOWNERS` or this script.
