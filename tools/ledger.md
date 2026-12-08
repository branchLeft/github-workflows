# The ledger

A scheduled job that compares what reached each repository's default branch with what the delivery route produces, and reports every exception. It is a detective control: it reads GitHub, which the actors it checks cannot rewrite, and it records what it finds without judging whether it was legitimate. A person decides.

The reusable workflow is [`.github/workflows/ledger.yml`](../.github/workflows/ledger.yml). The code is [`ledger.py`](ledger.py), typed, stdlib only, checked with `mypy --strict`. The rules are pure functions over fetched JSON, so [`test_ledger.py`](test_ledger.py) needs no network, and [`test_ledger_sabotage.py`](test_ledger_sabotage.py) breaks each guard in a copy and requires the tests red, then requires the intact tool green. Both run in `ledger-self.yml`.

## The route

A commit on a default branch came from a pull request that

- was merged by an allowed account (the agent App's bot, or an owner account),
- has an `APPROVED` review by the reviewer bot, or by an owner account, whose `commit_id` equals the pull request's final head commit, and
- had no failed check at that head.

Dependabot pull requests follow the same approval rule. The ledger reports whatever left that route.

## The checks

Each exception is one record: repository, kind, commit sha, pull request number (or none), who, when, URL, and one line saying what was found.

| Kind | Reported when |
| --- | --- |
| `no-pull-request` | A commit on the default branch inside the window has no merged pull request into that branch (`GET /commits/{sha}/pulls`). An open or unmerged pull request that holds the commit is not a route. The record carries the author login, the committer login, and whether GitHub marks the commit verified. It does not say whether the commit was legitimate. |
| `unapproved-merge` | A merged pull request has no qualifying approval at its final head. A reviewer's latest decisive review counts: a later change request or a dismissal withdraws an approval, a comment does not, and an approval of an earlier head is not an approval of this one. |
| `unexpected-merger` | A pull request was merged by an account that is not in the allowed list, or whose merger is not recorded. A login ending in `[bot]` is accepted only as a `Bot` account, and by numeric id when `merger-bot-ids` is set. |
| `red-at-merge` | The head commit has a check run that ended `failure`, `cancelled`, `timed_out` or `startup_failure`, or a combined commit status of `failure` or `error`. `neutral`, `skipped`, `stale` and `success` are fine. A check that has not completed is not red. |
| `deployment-by-unexpected-actor` | A run of a configured deploy workflow, on the default branch inside the window, has an environment approval in state `approved` given by an account outside the allowed list. |
| `unreadable` | Anything the ledger tried to read and could not, or could read but not understand: an API error, a shape it does not know, a repository the token cannot see, a deployment approval the API does not expose. It is never skipped and never read as clean. |

The reviewer bot is identified by login, numeric user id and type `Bot` together. A user account with the bot's login cannot exist, and a bot with the right login but another id is not the reviewer.

The allowed list for deployment approvals is the allowed mergers, the owner logins, and the reviewer bot. There is no separate input.

## What each deployment approval looks like to the API

This is the part that is only partly visible, so it is stated plainly.

| How the run was gated | What the ledger can read | What it reports |
| --- | --- | --- |
| Required reviewers on the environment | `GET /actions/runs/{id}/approvals` lists each approver, the state and the environments. | An `approved` approval by an account outside the allowed list is `deployment-by-unexpected-actor`. A `rejected` one is not an approval and is ignored. |
| A custom deployment protection rule (an App approves) | The approvals list is empty, even for a run that was approved. The deployment's own record names the actor that triggered the run, not the approver. | `unreadable`: the run deployed to an environment whose approver the API does not list. |
| Required reviewers, yet an empty approvals list on a run that started | Nothing. An administrator bypass is not listed either. | `unreadable`. |
| Branch policy or a wait timer only | Nothing to read, because no approval was needed. | Nothing. The run is counted. |

For a run with an empty approvals list the ledger reads `GET /deployments?sha=` for the run's commit, the statuses of each deployment to find the ones that belong to this run and that reached `in_progress`, `success` or `inactive` (the states that only appear once the gate has let the job start), and then `GET /environments/{name}` for the environment's protection rules. A rule type it does not recognise is treated as one whose approver is hidden. A deployment still `waiting` has nothing to read yet and is not reported.

The consequence: a repository whose gated environments use a custom protection rule will show one `unreadable` record per such run, every night, until the approver is made visible some other way. That is deliberate. A clean result there would be a statement the ledger cannot back.

## What it cannot see

- **What an agent read.** The ledger sees what reached a branch and who touched it. Reading a file, a secret or a log leaves no trace in these endpoints.
- **An exception made inside an actor's permissions.** A merge by an allowed account, with a qualifying approval, green checks and a pull request that should not have been written, is clean. The ledger checks the route, not the judgement.
- **Approvals GitHub does not expose.** See the table above. Custom protection rule approvals and administrator bypasses are invisible, and are reported as `unreadable` rather than passed.
- **Anything outside the window.** The window is 26 hours by default so a nightly run overlaps the one before it. A commit older than the window is not read, and a run that was skipped for longer than the window leaves a gap.
- **A check's result at the instant of the merge.** It reads the latest result for the head commit when it runs. A check re-run after the merge can turn a red into a green, or the reverse.
- **A merge with no checks at all.** A head with no check runs and no status is not an exception here.
- **Force pushes and rewritten history.** The commit list is what the default branch holds when the ledger reads it.
- **Whether a pull request's head is the code that was reviewed.** It checks the approval's commit against the final head, not the diff between them.
- **Repositories it was not given, and repositories the token cannot read.** The second is reported as `unreadable`; the first is invisible.
- **The audit log.** It answers 404 on this plan, so nothing here depends on it.

## Inputs

All have defaults, so a caller passes only what differs.

| Input | Default | Meaning |
| --- | --- | --- |
| `repos` | the caller's repository | `owner/name`, separated by commas, spaces or new lines. |
| `window-hours` | `26` | How far back to read. More than 0, at most 744. |
| `allowed-mergers` | `branchleft-agent[bot]` | Logins that may merge, separated by commas. Compared without regard to case. |
| `merger-bot-ids` | empty | Numeric ids of the bots in `allowed-mergers`. When set, a bot merger needs one of them. |
| `reviewer-bot-login` | `branchleft-reviewer[bot]` | The bot whose approval the route requires. |
| `reviewer-bot-id` | the id of that bot | Its numeric user id. |
| `owner-logins` | empty | Owner accounts. Their approval counts, and they may approve a deployment. Pass them from the caller; they are not committed here. |
| `deploy-workflows` | `{}` | A JSON object of repository to deploy workflow file names, for example `{"owner/name": ["deploy.yml"]}`. A repository listed here must also be in `repos`. |
| `open-issue` | `false` | Open or update one issue when there is an exception. See below. |
| `timeout-minutes` | `30` | Bound of the job. |

| Secret | Meaning |
| --- | --- |
| `ledger_token` | Optional. A read-only token for the listed repositories. Without it the job's own token reads only the caller's repository. |
| `issues_token` | Optional, with `open-issue`. A token that can write issues in the workspace repository and nothing else. |

## The output

- **A JSON file**, the artifact `ledger-report`, kept 30 days: the window, the totals (`repos`, `commits`, `pull_requests`, `deployments`, `exceptions`), one entry per repository, and every exception.
- **A job summary.** With exceptions, a table of them. Without, the plain line `No exceptions in N commits, M pull requests, K deployments across R repos`, followed by a table of what each repository contributed. A clean result shows what was looked at: a repository that quietly returned zero commits is visible. A deployment is a run of a configured deploy workflow.
- **The exit status.** 0 for no exception and nothing unreadable, 1 for at least one record of any kind (`unreadable` included), 2 for a malformed call, which is a refusal and never a pass.

A repository the ledger cannot read is one `unreadable` record. A failure on one commit, pull request or run is one `unreadable` record and the rest are still read.

## The issue

With `open-issue: true`, a step after the audit opens or updates one issue titled `Ledger: N exception(s) on YYYY-MM-DD`, listing the records. The issue goes in the workspace repository, never in the caller's: the organisation standard CI-15 says a workflow opens issues only there, through a credential scoped to it, and that a workflow never holds `issues: write`. So the step runs with the `issues_token` secret, and the job's permissions are read scopes only. A second run on the same day for the same caller edits the issue it opened. With no exception no issue is opened, and the red job is the signal on its own.

The record text is built from logins, shas and numbers only. Commit messages and pull request titles are not copied into the issue.

## How a caller wires a nightly schedule

Add one caller to the repository, pinned to an exact tag (see the README on versioning).

```yaml
name: ledger

on:
  schedule:
    - cron: '17 2 * * *'
  workflow_dispatch:

permissions: {}

jobs:
  ledger:
    permissions:
      actions: read
      checks: read
      contents: read
      deployments: read
      pull-requests: read
      statuses: read
    uses: branchLeft/github-workflows/.github/workflows/ledger.yml@vX.Y.Z
    with:
      owner-logins: owner-one,owner-two
      deploy-workflows: '{"owner/name": ["deploy.yml"]}'
    secrets:
      ledger_token: ${{ secrets.LEDGER_TOKEN }}
```

- A called workflow cannot hold more permission than its caller grants, so the caller grants the six read scopes above. `actions: read` is also what the job uses to find the commit it was called at, so it refuses to run without it.
- A schedule runs on the default branch only, and GitHub turns a schedule off after a long stretch with no activity in a public repository. A red or missing nightly run is the signal either way.
- A pin by tag must be a signed annotated tag, as for the other reusable workflows here.
- The job reads through the API only and checks nothing of the caller out.

### A private repository, and other repositories

The job's own token can read only the repository it runs in. A caller in a private repository, such as the workspace, therefore reads that repository with no secret, and a caller that lists other repositories, public or private, passes `ledger_token`: a fine-grained token or an App installation token with read access to contents, pull requests, checks, commit statuses, actions and deployments, and to whatever the environments endpoint needs for that token type. A repository the token cannot read is `unreadable`, never skipped.

A public repository's pull requests, reviews and checks are readable by any token. A private repository's are not, so a ledger run from outside it needs the token.

## Running it by hand

```bash
read -rs GH_TOKEN; export GH_TOKEN
python3 tools/ledger.py audit \
  --repos "owner/name" --window-hours 72 \
  --allowed-mergers "branchleft-agent[bot],owner-one" \
  --reviewer-login "branchleft-reviewer[bot]" --reviewer-id 334340710 \
  --owners "owner-one" --json-out ledger.json --summary-out summary.md
```

It reads only. `summary-out` is appended to, so a fresh path is a fresh summary.

## What the tests prove

[`test_ledger.py`](test_ledger.py) holds a fixture for each exception kind, each shown red (the record is reported) beside a neighbour that is green, and a clean fixture that is green. One fixture is the shape found in a private repository: four commits pushed straight to its default branch by an owner account, with no pull request, which must come out as four `no-pull-request` records. The network client is tested against a local server for pagination, a redirect, a foreign next link, a retried server error and a body that is not JSON.

[`test_ledger_sabotage.py`](test_ledger_sabotage.py) lists each guard with the edit that breaks it. Every edit must turn the tests red, an edit that no longer matches the source fails the run as stale, and the unedited tool must be green.
