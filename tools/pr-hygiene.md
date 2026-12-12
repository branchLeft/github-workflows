# pr-hygiene

A reusable workflow, `.github/workflows/pr-hygiene.yml`, holds three required checks on a pull request. GitHub's own status and mergeability decide whether a pull request may merge, so what a merge script used to hold becomes a required status context. The logic is in [`pr_hygiene.py`](pr_hygiene.py), with its pure helpers in [`pr_hygiene_markers.py`](pr_hygiene_markers.py) and [`pr_hygiene_review.py`](pr_hygiene_review.py). They are stdlib only and checked with `mypy --strict`.

The reviewer-approval check was removed on the owner's ruling that CODEOWNERS already achieves what it did. It also stayed red after an agent's approval, because it ran before that approval was given.

## The three checks

Each check is its own job, so each is a separately requirable status context. A caller whose job is named `pr-hygiene` gets these contexts:

| Context | Passes when |
|---|---|
| `pr-hygiene / names-issue` | the title or body names a `branchLeft/workspace` issue as a trailer (and, when the caller passes `issues_read_token`, that issue exists) |
| `pr-hygiene / owner-decision-label` | no owner-decision label is on the pull request |
| `pr-hygiene / no-inline-markers` | the diff adds no inline allow or ignore marker, or an owner account approved the current head |

Exit codes of the tool: 0 passes, 1 fails, 2 refuses. A refusal is never a pass: any API error, unexpected shape or missing field fails the job, and the message names the fix.

### names-issue

A trailer is `Refs` or `Closes` (also `Fixes`, `Resolves`) followed by `org/repo#N`, `repo#N`, a bare `#N` or an issue URL, optionally as a Markdown link. Only the workspace repository counts; a bare `#N` counts only when the pull request is in the workspace. Text inside fenced code, quotes, back-ticks, HTML comments and indented blocks does not count. Dependabot pull requests pass.

The grammar is the workspace merge script's own parser, `.claude/hooks/ties.py`, ported rule for rule. [`test_pr_hygiene_ties.py`](test_pr_hygiene_ties.py) holds it to that parser with the cases of the parser's own tests and a table whose every answer was printed by the parser itself.

By default the check is a form check. The workspace repository is private, so the job's own token cannot read an issue in it from another repository, and no token is stored in a caller to do so. With no `issues_read_token` the check passes when a trailer names a workspace issue in the grammar above, and says so in its output:

```text
PASS names-issue: names branchLeft/workspace#N; form only: existence not checked (no token)
```

A pull request that names no workspace issue fails either way. When a caller does pass `issues_read_token`, the check also reads the named issue and requires that it exists and is not a pull request; an issue it cannot read is a refusal, never a pass. A blank token is no token.

### owner-decision-label

Fails while a label that marks the pull request as waiting for the owner is on it. Matching ignores case. The default list is `needs-rob-judgment,owner:decision`; the input `owner-decision-labels` replaces it, and a blank input is the default, never an empty list.

### no-inline-markers

Fails when a line the diff adds carries an inline marker that switches a check off: a standards clause allow, the docs-lint and opv-lint line disables, and the secret and infrastructure scanner ignores (gitleaks, bandit, hadolint, KICS, trivy, semgrep). The list is `INLINE_MARKERS` in [`pr_hygiene_markers.py`](pr_hygiene_markers.py). Code-quality allows (the Python no-qa and type-ignore comments, eslint, shellcheck and the like) are not on it. Each pattern is written so its own source does not match it, and a test holds that for every file this check ships.

Only added lines are read, so a marker already in a file does not fail a change that leaves it. A file whose patch GitHub omits (a very large diff) is compared whole against its base, and an unreadable file is refused, never skipped. A patch that shows fewer added or removed lines than the file's `additions` and `deletions` is cut short: the file is too large to read in full, so it cannot be shown free of markers and counts against the pull request like a marker does.

Either problem is cleared when one of the owner's accounts (by id) has an approving review on the current head and has not withdrawn it; the failure message says so. An owner's approval made in the web interface carries no `Reviewed-head:` line, so this clearance is by `commit_id` alone.

## Inputs

All inputs are optional and take their defaults when blank.

| Input | Default | Used by |
|---|---|---|
| `owner-decision-labels` | `needs-rob-judgment,owner:decision` | owner-decision-label |
| `owner-account-ids` | the numeric user ids of the owner's two accounts | no-inline-markers |
| `owner-accounts` | the owner's two logins, for messages only | no-inline-markers |

A malformed owner id is refused, not defaulted. The owner is identified by numeric user id and `type` of `User`; the logins in `owner-accounts` are used in messages only, because a renamed or deleted account frees its login for someone else. The bot id inputs of the removed check are gone: a caller that still passes `agent-bot-id`, `reviewer-bot-id` or `dependabot-requires-reviewer` must delete those lines. The one secret, `issues_read_token`, is optional and read only by names-issue; without it names-issue checks the trailer's form only.

## How a caller wires it

The caller job is named `pr-hygiene`. It runs on both event families, so that an approval or a dismissal arriving after the last push re-runs the checks:

```yaml
name: pr-hygiene

on:
  pull_request:
    types: [opened, synchronize, reopened, edited, labeled, unlabeled, ready_for_review]
  pull_request_review:
    types: [submitted, dismissed]
  merge_group:
  push:
    branches: [main]

permissions: {}

jobs:
  pr-hygiene:
    # No pull request exists on a push, so there is nothing for these checks to read.
    if: github.event_name != 'push'
    permissions:
      contents: read
      pull-requests: read
    uses: branchLeft/github-workflows/.github/workflows/pr-hygiene.yml@vX.Y.Z
```

The caller rules, the base-commit pin, concurrency and the secret's exposure are in the `pr-hygiene.yml` section of the repository README and apply unchanged.

### Why the caller names a push trigger and skips the job on it

The standards gate `CI-3` ("a gate that runs on a pull request also runs on push to `main`", checked by `tools/check-workflows.sh` in the standards repository) reads a workflow file as text. A file with a `pull_request:` key and no `push:` key is a finding; the gate does not read `if:` conditions or job names. Its reason is that a gate which only runs on pull requests misses a regression that reaches `main` another way.

These three checks read one pull request's title, body, labels, reviews and diff, so on a push to `main` there is nothing for them to check. The form that satisfies the gate and says what is true is to declare the `push` trigger and skip the job on it with `if: github.event_name != 'push'`: the run list shows the job skipped on `main` rather than hiding that it was never offered. The gate's text rule is not changed by this repository. A caller that wants the example without the skip needs the standards gate to exempt a workflow whose only gates read a pull request, which is a change to that gate.

### Caller rules

- **The caller's ruleset must require an approval** (`required_approving_review_count` of at least 1) and should dismiss stale approvals on push. The owner's clearance in no-inline-markers is by `commit_id`, so it relies on the ruleset, not on this check, for an approval to exist and to be current. Agent review is governed by the ruleset and CODEOWNERS, not by these checks.
- **A merge queue is checked on the way in.** For a `merge_group` event each job reports success at once. The ruleset must require these contexts on the pull request before it can be queued, and a label or a dismissal after it is queued is not seen.
- **Key the caller's concurrency group on `github.event.pull_request.number || github.ref`**, as the README shows, so a `merge_group` run does not share an empty key with every other queue entry.

## What you will see after an approval

A review event (`submitted` or `dismissed`) runs the caller again, all three jobs, so the checks read the live title, body, labels and marker state after a review. No job is skipped on a review event, on purpose. A skipped job counts as passing for a required check, so a skipped run that landed after an earlier failure could shadow that failure; running them again reports the truth. `no-inline-markers` must run on a review in any case, because an owner's approval is what clears it.

## What it cannot enforce

- **A patch's line counts are the only proof it is whole.** A patch that shows as many added and removed lines as the file reports is read as complete.
- **An issue's existence, for a caller with no secret.** Such a caller passes on the trailer's form, so a pull request naming a workspace issue number that does not exist passes there. The output says "form only". The secret is the price of the existence check.
- **The base of a whole-file comparison is the base branch tip**, not the merge base, so a marker removed on the base after the branch point can fail a patchless file. That fails closed.

## Unverified

- Whether the `merge_group` run's jobs satisfy the ruleset's required contexts in a real merge queue. The test: a scratch repository with a merge queue on, one pull request queued, and a read of whether the queue accepts the quick-pass jobs as the required contexts. No caller has a merge queue yet.
- Whether GitHub truncates a patch or omits it for a very large file. The test: read a pull request with a very large file through the files API and compare the patch's line counts with `additions` and `deletions`. The check handles both, so this changes what is reported, not whether a cut-short patch can pass.
- The form-only `names-issue` path and the `issues_read_token` path under a real call. The first real caller runs (two repositories, one pull request each) exercised the whole workflow on GitHub: four contexts were produced, the checker was fetched at the pin, and a review event's number was read from its nested payload. Those runs predate the form check, so they saw `names-issue` refuse for want of a readable issue; neither path has run on GitHub since.

## Tests

[`test_pr_hygiene.py`](test_pr_hygiene.py), [`test_pr_hygiene_review.py`](test_pr_hygiene_review.py), [`test_pr_hygiene_markers.py`](test_pr_hygiene_markers.py), [`test_pr_hygiene_cli.py`](test_pr_hygiene_cli.py), [`test_pr_hygiene_ties.py`](test_pr_hygiene_ties.py) and [`test_pr_hygiene_workflow.py`](test_pr_hygiene_workflow.py) need no network. The cli and workflow tests run the tool end to end against a local stand-in for the API; the workflow test takes each job's check step and its `env:` from `pr-hygiene.yml` itself. [`test_pr_hygiene_sabotage.py`](test_pr_hygiene_sabotage.py) breaks each guard in a copy and requires the matching test red, then requires the intact tree green. `pr-hygiene-self.yml` runs all of it.
