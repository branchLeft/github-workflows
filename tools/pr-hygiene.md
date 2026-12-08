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

- The author App's bot user: the reviewer App's latest standing review (approved, changes requested or dismissed; a comment does not move it, and "latest" is by submission time, with the review id as the tie-break) must be an approval at the pull request's current head. Two things bind it to the head, and both must hold: the review's `commit_id` equals the head, and its body carries exactly one `Reviewed-head: <40 lowercase hex>` line (the label is case-sensitive, trailing blanks and a carriage return are allowed, nothing may precede it on its line) equal to the head. A later change request, a dismissal, or an approval of an older head fails.
- One of the owner's accounts (`owner-account-ids`): passes, because the caller's ruleset approval rule governs.
- Dependabot: treated like the author App's, because the merge script treats it like any other pull request. The input `dependabot-requires-reviewer` set to `false` exempts it.
- Anyone else fails.

A bot is identified by its numeric user id and `type` of `Bot`, never by login: `agent-bot-id` and `reviewer-bot-id` are bot user ids, not App ids. The owner is identified the same way, by numeric user id and `type` of `User`; the logins in `owner-accounts` are used in messages only, because a renamed or deleted account frees its login for someone else.

A review with no readable author (a deleted account) is ignored and is never an approval. A review whose author is readable but whose state, commit or time is not is ignored unless its author is the reviewer App (or, for no-inline-markers, an owner account), in which case the check refuses.

### no-inline-markers

Fails when a line the diff adds carries an inline marker that switches a check off: a standards clause allow, the docs-lint and opv-lint line disables, and the secret and infrastructure scanner ignores (gitleaks, bandit, hadolint, KICS, trivy, semgrep). The list is `INLINE_MARKERS` in [`pr_hygiene_markers.py`](pr_hygiene_markers.py). Code-quality allows (the Python no-qa and type-ignore comments, eslint, shellcheck and the like) are not on it. Each pattern is written so its own source does not match it, and a test holds that for every file this check ships.

Only added lines are read, so a marker already in a file does not fail a change that leaves it. A file whose patch GitHub omits (a very large diff) is compared whole against its base, and an unreadable file is refused, never skipped. A patch that shows fewer added or removed lines than the file's `additions` and `deletions` is cut short: the file is too large to read in full, so it cannot be shown free of markers and counts against the pull request like a marker does.

Either problem is cleared when one of the owner's accounts (by id) has an approving review on the current head and has not withdrawn it; the failure message says so. An owner's approval made in the web interface carries no `Reviewed-head:` line, so this clearance is by `commit_id` alone.

## Inputs

All inputs are optional and take their defaults when blank.

| Input | Default | Used by |
|---|---|---|
| `owner-decision-labels` | `needs-rob-judgment,owner:decision` | owner-decision-label |
| `agent-bot-id` | `326212494` | reviewer-approval |
| `reviewer-bot-id` | `334340710` | reviewer-approval |
| `owner-account-ids` | the numeric user ids of the owner's two accounts | reviewer-approval, no-inline-markers |
| `owner-accounts` | the owner's two logins, for messages only | reviewer-approval, no-inline-markers |
| `dependabot-requires-reviewer` | `true` | reviewer-approval |

A malformed bot id, owner id or flag is refused, not defaulted. The one secret, `issues_read_token`, is optional and read only by names-issue.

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

### Caller rules

- **The caller's ruleset must require an approval** (`required_approving_review_count` of at least 1) and should dismiss stale approvals on push. The owner-authored pass in reviewer-approval reads no review at all, and the owner's clearance in no-inline-markers is by `commit_id`; both rely on the ruleset, not on this check, for an approval to exist and to be current.
- **A merge queue is checked on the way in.** For a `merge_group` event each job reports success at once. The ruleset must require these contexts on the pull request before it can be queued, and a label or a dismissal after it is queued is not seen.
- **Key the caller's concurrency group on `github.event.pull_request.number || github.ref`**, as the README shows, so a `merge_group` run does not share an empty key with every other queue entry.

## What it cannot enforce

- **Two agents holding both Apps' keys are indistinguishable server-side.** The approval is evidence that the reviewer App's identity approved, not that an independent process did.
- **An approval's `commit_id` can move.** GitHub moves an approval onto a later head after a merge of the base branch into the branch. For the reviewer App this check also requires the `Reviewed-head:` line, which does not move. An owner's approval has no such line, so for it the ruleset's stale-approval dismissal is the second line.
- **A patch's line counts are the only proof it is whole.** A patch that shows as many added and removed lines as the file reports is read as complete.
- **An issue's existence, for a caller with no secret.** Such a caller is refused, not passed, so the secret is the price of the check.
- **The base of a whole-file comparison is the base branch tip**, not the merge base, so a marker removed on the base after the branch point can fail a patchless file. That fails closed.

## Unverified

- Whether a check run produced by a `pull_request_review` workflow attaches to the pull request's head commit and so satisfies a required status context. GitHub's documentation for the event gives the merge ref and its merge commit and does not say where the run attaches. The test that settles it: open a pull request in a repo whose ruleset requires `pr-hygiene / reviewer-approval`, let the check fail for want of an approval, approve as the reviewer App, and read whether the required context turns green on the pull request without a new push.
- Whether the `merge_group` run's jobs satisfy the ruleset's required contexts in a real merge queue. The test: the same scratch repository with a merge queue on, one pull request queued, and a read of whether the queue accepts the quick-pass jobs as the required contexts.
- Whether GitHub truncates a patch or omits it for a very large file. The test: read a pull request with a very large file through the files API and compare the patch's line counts with `additions` and `deletions`.
- How the workflow behaves under a real call. The end-to-end test runs each job's check step from the YAML against a stand-in for the API, but a local `uses:` of the workflow cannot pass in this repository's CI (the checker comes from the pin the caller's base commit names), so the first real caller's run is the first run of the whole workflow on GitHub.

## Tests

[`test_pr_hygiene.py`](test_pr_hygiene.py), [`test_pr_hygiene_review.py`](test_pr_hygiene_review.py), [`test_pr_hygiene_markers.py`](test_pr_hygiene_markers.py), [`test_pr_hygiene_cli.py`](test_pr_hygiene_cli.py) and [`test_pr_hygiene_workflow.py`](test_pr_hygiene_workflow.py) need no network. The last two run the tool end to end against a local stand-in for the API; the workflow test takes each job's check step and its `env:` from `pr-hygiene.yml` itself. [`test_pr_hygiene_sabotage.py`](test_pr_hygiene_sabotage.py) breaks each guard in a copy and requires the matching test red, then requires the intact tree green. `pr-hygiene-self.yml` runs all of it.
