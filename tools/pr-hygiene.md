# pr-hygiene

A reusable workflow, `.github/workflows/pr-hygiene.yml`, holds four required checks on a pull request. GitHub's own status and mergeability decide whether a pull request may merge, so what a merge script used to hold becomes a required status context. The logic is in [`pr_hygiene.py`](pr_hygiene.py), with its pure helpers in [`pr_hygiene_markers.py`](pr_hygiene_markers.py) and [`pr_hygiene_review.py`](pr_hygiene_review.py). They are stdlib only and checked with `mypy --strict`.

## The four checks

Each check is its own job, so each is a separately requirable status context. A caller whose job is named `pr-hygiene` gets these contexts:

| Context | Passes when |
|---|---|
| `pr-hygiene / names-issue` | the title or body names a `branchLeft/workspace` issue as a trailer |
| `pr-hygiene / owner-decision-label` | no owner-decision label is on the pull request |
| `pr-hygiene / reviewer-approval` | the reviewer App approved the current head, or an owner account opened the pull request |
| `pr-hygiene / no-inline-markers` | the diff adds no inline allow or ignore marker, or an owner account approved the current head |

Exit codes of the tool: 0 passes, 1 fails, 2 refuses. A refusal is never a pass: any API error, unexpected shape or missing field fails the job, and the message names the fix.

### names-issue

A trailer is `Refs` or `Closes` (also `Fixes`, `Resolves`) followed by `org/repo#N`, `repo#N`, a bare `#N` or an issue URL, optionally as a Markdown link. Only the workspace repository counts; a bare `#N` counts only when the pull request is in the workspace. Text inside fenced code, quotes, back-ticks, HTML comments and indented blocks does not count. Dependabot pull requests pass.

The check also reads the named issue and requires that it exists and is not a pull request. The workspace repository is private, so a caller outside it must pass `issues_read_token`; without it the read fails and the check refuses. It never passes on the trailer's syntax alone.

### owner-decision-label

Fails while a label that marks the pull request as waiting for the owner is on it. Matching ignores case. The default list is `needs-rob-judgment,owner:decision`; the input `owner-decision-labels` replaces it, and a blank input is the default, never an empty list.

### reviewer-approval

By author of the pull request:

- The author App's bot user: the reviewer App's latest standing review (approved, changes requested or dismissed; a comment does not move it) must be an approval whose `commit_id` is the pull request's current head. A later change request, a dismissal or an approval of an older head fails.
- One of the owner's accounts (`owner-accounts`): passes, because the ruleset's own approval rule governs.
- Dependabot: treated like the author App's, because the merge script treats it like any other pull request. The input `dependabot-requires-reviewer` set to `false` exempts it.
- Anyone else fails.

A bot is identified by its numeric user id and `type` of `Bot`, never by login: `agent-bot-id` and `reviewer-bot-id` are bot user ids, not App ids. A person is identified by login and `type` of `User`.

### no-inline-markers

Fails when a line the diff adds carries an inline marker that switches a check off: a standards clause allow, the docs-lint and opv-lint line disables, and the secret and infrastructure scanner ignores (gitleaks, bandit, hadolint, KICS, trivy, semgrep). The list is `INLINE_MARKERS` in [`pr_hygiene_markers.py`](pr_hygiene_markers.py). Code-quality allows (the Python no-qa and type-ignore comments, eslint, shellcheck and the like) are not on it. Each pattern is written so its own source does not match it, and a test holds that for every file this check ships.

Only added lines are read, so a marker already in a file does not fail a change that leaves it. A file whose patch GitHub omits (a very large diff) is compared whole against its base, and an unreadable file is refused, never skipped. The check passes with a marker when one of the owner's accounts has an approving review on the current head and has not withdrawn it.

## Inputs

All inputs are optional and take their defaults when blank.

| Input | Default | Used by |
|---|---|---|
| `owner-decision-labels` | `needs-rob-judgment,owner:decision` | owner-decision-label |
| `agent-bot-id` | `326212494` | reviewer-approval |
| `reviewer-bot-id` | `334340710` | reviewer-approval |
| `owner-accounts` | the owner's two accounts | reviewer-approval, no-inline-markers |
| `dependabot-requires-reviewer` | `true` | reviewer-approval |

A malformed bot id or flag is refused, not defaulted. The one secret, `issues_read_token`, is optional and read only by names-issue.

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

permissions: {}

jobs:
  pr-hygiene:
    permissions:
      contents: read
      pull-requests: read
    uses: branchLeft/github-workflows/.github/workflows/pr-hygiene.yml@vX.Y.Z
```

The caller rules, the base-commit pin, concurrency and the secret's exposure are in the `pr-hygiene.yml` section of the repository README and apply unchanged.

For a merge queue, each job reports success at once on a `merge_group` event: the pull request was already checked on the way into the queue, and the queue's own checks cover what the merge produces.

## What it cannot enforce

- **Two agents holding both Apps' keys are indistinguishable server-side.** The approval is evidence that the reviewer App's identity approved, not that an independent process did.
- **An approval's `commit_id` can move.** GitHub moves an approval onto a later head after a merge of the base branch into the branch. The ruleset's last-push approval rule closes that, and this check is a second line beside it.
- **An issue's existence, for a caller with no secret.** Such a caller is refused, not passed, so the secret is the price of the check.
- **The base of a whole-file comparison is the base branch tip**, not the merge base, so a marker removed on the base after the branch point can fail a patchless file. That fails closed.

## Unverified

- Whether a check run produced by a `pull_request_review` workflow attaches to the pull request's head commit and so satisfies a required status context. GitHub's documentation for the event gives the merge ref and its merge commit and does not say where the run attaches. The test that settles it: open a pull request in a repo whose ruleset requires `pr-hygiene / reviewer-approval`, let the check fail for want of an approval, approve as the reviewer App, and read whether the required context turns green on the pull request without a new push.
- Whether the `merge_group` run's jobs satisfy the ruleset's required contexts in a real merge queue.

## Tests

[`test_pr_hygiene.py`](test_pr_hygiene.py), [`test_pr_hygiene_review.py`](test_pr_hygiene_review.py), [`test_pr_hygiene_markers.py`](test_pr_hygiene_markers.py) and [`test_pr_hygiene_cli.py`](test_pr_hygiene_cli.py) need no network. The last runs the tool end to end against a local stand-in for the API. [`test_pr_hygiene_sabotage.py`](test_pr_hygiene_sabotage.py) breaks each guard in a copy and requires the matching test red, then requires the intact tree green. `pr-hygiene-self.yml` runs all of it.
