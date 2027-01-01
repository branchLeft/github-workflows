# Release fragments

A caller pins this repo to a tag (`@v1.4.0`), so a change to what a caller runs is a release. Each such pull request adds one fragment here, and the release workflow turns the pending fragments into the next version and a changelog entry.

## Format

`.release/<slug>.md`, any slug that is not already taken:

```markdown
---
bump: minor
---
One line saying what a caller sees change.
```

- `bump` is the only front matter key: `major` (a caller must change its call), `minor` (new behaviour, same call), `patch` (a fix) or `none` (nothing a caller sees changes).
- The summary after the front matter is required and goes into `CHANGELOG.md`, so write it for a caller.
- This README is not a fragment.

## What needs a fragment

A pull request that changes any of these, or deletes one, adds a fragment:

- a reusable workflow, meaning a `.github/workflows/*.yml` file that declares `workflow_call`;
- a composite action under `.github/actions/`, except its tests, fixtures, docs and `_testing`;
- a tool under `tools/` that those workflows load, except test, proof and sabotage tooling and prose docs (the `*-rules.md` files count);
- `.pre-commit-hooks.yaml`.

`bump: none` is the opt-out for a change to one of these that a caller cannot see, such as a comment or a refactor. Self-test workflows, `README.md`, `docs/RUNBOOK.md` and CODEOWNERS need no fragment. The gate also refuses a malformed fragment in any pull request.

The gate counts only a fragment the pull request adds. Editing one that is already on `main` does not satisfy it.

## The release

`tools/release_next.py` reads the latest `v*` tag and the pending fragments. The highest bump wins, and a pending set that is all `none` releases nothing. `--version` prints the next tag, `--notes` its changelog entry, and `--apply` writes the entry to `CHANGELOG.md` and deletes the consumed fragments.

The release workflow runs `--apply` on a branch and opens a release pull request. Merging it cuts the tag: the `tag-release` job runs `tools/release_tag.py`, which tags the merge commit whose subject is `Release vX.Y.Z` when its `CHANGELOG.md` has the heading and the tag does not exist yet. The tag goes through the `branchleft-release` App, so it is not written by hand.

The API tag is unsigned. The org tag ruleset accepts the App's write, as it did for v2.3.0, and the reusable workflows accept an unsigned tag only when it is that version's release merge on main. The fallback, if the `tag-release` job is refused, is the hand tag, signed and annotated, on the merge commit:

```bash
git tag -s v1.5.0 -m "v1.5.0: <summary>" <merge commit>
git push origin v1.5.0
```

The workflow opens the release pull request with a token from the `branchleft-release` GitHub App, so CI runs on it, and its commit and pull request carry the login `branchleft-release[bot]`. The App's id is the variable `RELEASE_APP_ID` and its key is the secret `RELEASE_APP_PRIVATE_KEY`, both in the `release-pr` environment. That environment is limited to `main` and has no reviewer. The owner creates the App and the environment and places the key.
