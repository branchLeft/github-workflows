# The ledger

A scheduled job that compares what reached each repository's default branch with what the delivery route produces, and reports every exception. It is a detective control: it reads GitHub, which the actors it checks cannot rewrite, and it records what it finds without judging whether it was legitimate. A person decides.

The reusable workflow is [`.github/workflows/ledger.yml`](../.github/workflows/ledger.yml). The code is eight typed modules checked with `mypy --strict`, standard library only:

| Module | Holds |
| --- | --- |
| [`ledger_model.py`](ledger_model.py) | The record kinds, the errors and the accessors that read a field out of JSON without trusting it. No rules, no I/O. |
| [`ledger_rules.py`](ledger_rules.py) | The rules over what was read: the feed, the approvals, the merger, the deployments, the owner paths. Pure, no network. |
| [`ledger_owners.py`](ledger_owners.py) | Which paths a CODEOWNERS file gives to an owner, and refusal of a file it cannot read. Pure. |
| [`codeowners_match.py`](codeowners_match.py) | The CODEOWNERS matcher: last match wins, and a line that names no owner clears ownership. Shared with `test_codeowners.py`. Pure. |
| [`ledger_checks.py`](ledger_checks.py) | The checks as of the merge, and whether an environment is gated. Pure. |
| [`ledger_http.py`](ledger_http.py) | The GitHub REST client: paging, rate-limit backoff, no redirects, the token sent only to the API. |
| [`ledger_read.py`](ledger_read.py) | The reader that fetches what the rules need. A read that fails becomes an `unreadable` record. |
| [`ledger.py`](ledger.py) | The command line, the configuration checks and the report. |

[`test_ledger.py`](test_ledger.py) needs no network, and [`test_ledger_sabotage.py`](test_ledger_sabotage.py) breaks each guard in a copy and requires the tests red, then requires the intact tool green. Both run in `ledger-self.yml`.

## The route

A commit on a default branch came from a pull request that

- was merged by an allowed account (the agent App's bot, or an owner account), matched by login, account type and numeric id,
- has an `APPROVED` review by the reviewer bot, or by an owner account, whose `commit_id` equals the pull request's final head commit and which was submitted no later than the merge, and
- had checks at that head, none of them red or unfinished at the moment of the merge.

Dependabot pull requests follow the same approval rule. The ledger reports whatever left that route.

A merge by the digest App (`branchleft-digest[bot]`, by login, type and numeric id) is expected, with no approval, only when its pull request is a non-draft pull request by the App into the default branch whose diff is exactly the Dockerfile's one `ARG GHOST_BASE=ghost:<tag>@sha256:<digest>` line replaced by another on the same major, plus `widgets/pins.json` and modified files under `widgets/dist/`, with its required checks ran and none red at the merge. Any other merge by the App is reported as before.

An act of an owner is the owner's own, and is noted rather than reported, when `owner-ids` names the owner. Two acts are noted, each with its link, and the run stays green for them:

- a merge without approval (`merged by the owner without another approval`), with the pull request's title, author, merged head and the last approval given before the merge, so an approval of an earlier head shows;
- a push with no pull request (`pushed by the owner with no pull request`), with the commits, their authors and committers, and how many are verified. A push in which any commit is not verified stays an exception.

Each note is counted on the summary's first line (`N change(s) by your own account: check it was yours` or `check they were yours`), in the JSON `totals` under `owner_acts`, and in the per-repository table, so the owner sees every such act at a glance. A login alone is not proof, so with no `owner-ids` they stay exceptions. A rewrite of the branch is an exception whoever made it.

## The primary source: the branch's activity feed

The ledger does not trust commit dates, which the author of a commit chooses. Its primary source is the feed GitHub writes for the branch, `GET /repos/{owner}/{repo}/activity?ref=refs/heads/{default}`. Each entry has a type, an actor, and the `before` and `after` commits of the ref.

| Entry type | What the ledger does |
| --- | --- |
| `push` | A `no-pull-request` record naming the actor and the commits between `before` and `after`, read from the compare endpoint. Four commits pushed one at a time are four records; one push of four is one record that names all four. |
| `force_push`, `branch_deletion`, `branch_creation` | A `history-rewritten` record naming the actor. A deleted and re-created branch is two records. |
| `pr_merge`, `merge_queue_merge` | The merge commit is looked up in its pull requests (`GET /commits/{sha}/pulls`), compared with the pull request's `merge_commit_sha`, and the pull request goes through the checks below. |
| any other type | `unreadable`: the ledger does not guess what an entry it does not know means. |

The chain must be continuous. Each entry's `before` must equal the previous entry's `after`, and the newest `after` must equal the branch's current head (read again once if the branch moved while the feed was read). A gap, or a feed that stops short of the head, is an `unreadable` record, because something moved the branch that the feed does not show.

The commit list for the window is read as a cross-check only. A commit it lists that the feed does not account for is looked up the same way as a merge entry: no merged pull request into the branch makes it a `no-pull-request` record. Before such a record is written the feed is read once more, because a merge may have landed while the run was reading; an entry that appears then is judged as any other.

An empty feed for the window, while the commit list holds commits in it, is `unreadable`, not clean: the feed is lagging or incomplete.

## The checks

Each exception is one record: repository, kind, commit sha, pull request number (or none), who, when, URL, and one line saying what was found.

| Kind | Reported when |
| --- | --- |
| `no-pull-request` | A `push` entry in the feed, a merge entry with no merged pull request into the branch, a merge commit that is not its pull request's `merge_commit_sha`, or a listed commit the feed does not account for. An open or unmerged pull request that holds the commit is not a route. The record names the actor and the authors, committers and verified count. It does not say whether the commit was legitimate. An owner's own push is a note instead, see [the route](#the-route). |
| `history-rewritten` | A `force_push`, `branch_deletion` or `branch_creation` entry. |
| `unapproved-merge` | A merged pull request has no qualifying approval at its final head, given no later than `merged_at`. A reviewer's latest decisive review counts: a later change request or a dismissal withdraws an approval, a comment does not, an approval of an earlier head is not an approval of this one, and an approval submitted after the merge approves nothing that was merged. An owner's own merge is a note instead, see [the route](#the-route). |
| `unexpected-merger` | A pull request was merged by an account that is not allowed, or whose merger is not recorded. A login ending in `[bot]` is accepted only as a `Bot`, any other only as a `User`, and a numeric id must match when ids are given. Owner accounts are allowed mergers. |
| `red-at-merge` | A check the branch's rules **require** (see below) was red as of `merged_at`: its latest attempt that started no later than the merge (per name and app, over every run read for the head with `filter=all`) had not completed by the merge ("pending at merge"), or ended `failure`, `cancelled`, `timed_out` or `startup_failure`. A re-run after the merge cannot hide it. A required context with no run and no status at the merge is red too ("required check missing"). In a repository whose rules use a merge queue, the required checks run on the merge group's commit and not on the pull request's head, so they are read at the pull request's `merge_commit_sha` as of `merged_at` instead; a queued pull request with no `merge_commit_sha` is `unreadable`. A commit status counts the same way: the latest per context at the merge, red unless `success`; a status that failed only after the merge is red. `neutral`, `skipped`, `stale` and `success` are fine. A check that is not required never raises this record; the summary counts them instead. |
| `no-checks` | The head had no check run and no status at the merge, and nothing was red. |
| `deployment-without-approval` | A run of a configured deploy workflow deployed to an environment that is gated, and no `approved` entry of that run's approvals covers that environment. |
| `deployment-by-unexpected-actor` | An `approved` approval of a run is by an account outside the allowed list: the reviewer bot, the allowed mergers and the owners, each by login, type and numeric id. |
| `deployment-off-branch` | A run deployed to an environment, gated or not, at a commit that is not on the default branch. Runs are matched by the default branch and by manual dispatch, and the head commit is compared with the branch. |
| `environment-ungated` | An environment the caller says must be gated has neither required reviewers nor an enabled custom protection rule. |
| `unapproved-owner-path` | In a private repository, an agent's merge touched a path that CODEOWNERS gives to an owner, and no owner approved the merged head before the merge. See [owner paths](#owner-paths-in-a-private-repository). |
| `unreadable` | Anything the ledger tried to read and could not, or could read but not understand: an API error, a shape it does not know, a repository the token cannot see, a gap in the feed, a listing GitHub counts longer than it returns (a filtered search is capped at 1,000 results). After bounded retries of a rate limit, the repository is one `unreadable` record. It is never skipped and never read as clean. |

### Which checks are required

The required checks are read from `GET /repos/{o}/{r}/rules/branches/{default}`: the union of the contexts of every `required_status_checks` rule that applies to the branch. The route is "the checks the branch's rules require were green", so only those are judged. A check that is not required (an advisory lint, a job still running when an owner merged, a matrix job cancelled before it expanded) is not an exception.

A private repository on a GitHub plan without branch rules answers the rules read with HTTP 403 and GitHub's message that the plan must be upgraded. That exact answer, from a private repository (its repository read says `private: true`), means the repository has no rules: the report notes `GitHub enforces no merge rules here: the plan has none`, and every check run at the merged head is judged, as in the fallback below. Every other rule still runs there. Any other 403, and that same answer from a public repository or from any other endpoint, is `unreadable`.

If no list can be read, every check is judged and the report says so (a note under the summary table, and `notes` in the JSON): when the rules endpoint answers an error the repository also gets an `unreadable` record; when the branch has no `required_status_checks` rule there is only the note. In that fallback a run cancelled before its matrix expanded (its name still holds the unexpanded template) is ignored, and a check unfinished at the merge is red only if it had not ended `success` by the time of reading.

The reviewer bot is identified by login, numeric user id and type `Bot` together. A user account with the bot's login cannot exist, and a bot with the right login but another id is not the reviewer.

## Owner paths in a private repository

GitHub enforces CODEOWNERS on a public repository, but not on a private one on a plan without the feature. So in a private repository the ledger judges it for an agent's merges:

- The rule applies when an agent App (an allowed merger, not an owner) merged a pull request into the default branch. An owner's own merge is not judged here; it is a note, as above.
- The paths the pull request touched are read from its files listing, a rename counting both names. The CODEOWNERS file is read at the pull request's **base commit**, from `.github/CODEOWNERS`, then `CODEOWNERS`, then `docs/CODEOWNERS`, the first one found. None at any of them gives no finding.
- The last matching line decides, and a line that names no owner clears ownership. The matcher is [`codeowners_match.py`](codeowners_match.py), which the CODEOWNERS self-check also uses. A line the matcher cannot read, a file GitHub will not inline, or a base commit that cannot be read is `unreadable`, never clean.
- A touched path that CODEOWNERS gives to an owner needs an approval by an owner account at the merged head, the latest decisive review given no later than the merge, as for the reviewer. The reviewer App's approval does not count here. The record names the repository, the pull request and how many owned paths it touched; it names neither a path nor a title.
- Public repositories are not read for owners at all.

The job already holds the scopes this reads (`contents: read` for the file, `pull-requests: read` for the listing), so it needs no new permission. It does not read team membership, which would need an organisation scope: the owner's known logins and ids in `owner-logins` and `owner-ids` are used instead, so those two inputs must name the owner accounts.

## Deployments and gating

Whether an environment is gated is read from two endpoints, because neither shows all of it:

- `GET /repos/{o}/{r}/environments/{env}`: its `protection_rules` (required reviewers, wait timer, branch policy) and `can_admins_bypass`.
- `GET /repos/{o}/{r}/environments/{env}/deployment_protection_rules`: its custom deployment protection rules, which the first endpoint does not list.

An environment is gated when it has required reviewers, any rule type this tool does not recognise, or an enabled custom rule. A branch policy or a wait timer alone is not a gate. When a custom rule approves a deployment (an App), the approval is recorded in the run's approvals list with the environments it covered, like a reviewer's, so it is readable.

For each run of a configured deploy workflow in the window, the ledger reads the run's approvals (`GET /actions/runs/{id}/approvals`), then the deployments of the run's commit and their statuses to find the environments this run's jobs actually started in (a status that names the run and reached `in_progress`, `success` or `inactive`). A deployment still `waiting` has nothing to read yet and is not reported.

| Situation | Result |
| --- | --- |
| Gated environment, an `approved` entry covers it, approver allowed | Clean. |
| Gated environment, an `approved` entry covers it, approver not allowed | `deployment-by-unexpected-actor`. |
| Gated environment, no `approved` entry covers it | `deployment-without-approval`, noting whether administrators can bypass. |
| Environment not gated | Nothing. The run is counted. |
| Either environment endpoint errors | `unreadable`. |

A night with ordinary, approved deployments is green. The ledger does not read approvals it cannot see as clean, and it does not call a normal approval unreadable.

## What it cannot see

- **What an agent read.** The ledger sees what reached a branch and who touched it. Reading a file, a secret or a log leaves no trace in these endpoints.
- **An exception made inside an actor's permissions.** A merge by an allowed account, with a qualifying approval, green checks and a pull request that should not have been written, is clean. The ledger checks the route, not the judgement.
- **An approval that left no record.** An administrator bypass of an environment is not listed in the approvals; the ledger reports the deployment as unapproved and notes that administrators could bypass, but cannot tell a bypass from an approval it did not receive.
- **An act under the owner's own sign-in.** An agent on the owner's machine that uses the owner's stored git or `gh` sign-in acts as the owner's account, and GitHub cannot tell that from the owner. Such a push or merge is shown as the owner's note, not an exception. The count on the first line is there so the owner can see it and say that it was not them.
- **Who pushed a pull request's head.** The ledger reads the activity feed only for the default branch, never a pull request's branch, so it cannot see who pushed the head; GitHub's feed for that branch names the pusher. A merge by the owner's account through auto-merge, of a head pushed after the owner's approval, is therefore an owner's note, and it cannot be told from the owner pressing merge without an approval. The note shows the last approval and the head it was given at, so the gap is visible; the tool does not guess.
- **Anything outside the window, and the feed's own limits.** The window is 26 hours by default so a nightly run overlaps the one before it. The feed is asked for the smallest period that holds the window, and a run that was skipped for longer than the window leaves a gap nobody reads.
- **A deployment waiting for approval (`action_required`).** A run held at its gate has no deployment yet and is not judged. The run is listed while its `created` time is within `run-lookback-hours` of the window's start, and it is read on each night it was last updated inside the window: the night it is approved, starts, finishes or is re-run. A run held at its gate for longer than the lookback is not listed at all, so an approval given after that is missed.
- **A re-run of an old run.** A re-run (attempt 2) of a run created before the lookback is outside the `created` filter, and it shares the first attempt's approval record. A deployment made that way is not seen.
- **Whether a pull request's head is the code that was reviewed.** It checks the approval's commit against the final head, not the diff between them.
- **Repositories it was not given, and repositories the token cannot read.** The second is reported as `unreadable`; the first is invisible.
- **The audit log.** It answers 404 on this plan, so nothing here depends on it.
- **Team membership behind an owner path.** An approval counts when its account is one of `owner-logins` and `owner-ids`. Membership of the owning team is not read, so a team member the owner list does not name cannot approve an owned path, and a listed owner who left the team still can.

## Inputs

All have defaults, so a caller passes only what differs.

| Input | Default | Meaning |
| --- | --- | --- |
| `repos` | the caller's repository | `owner/name`, separated by commas, spaces or new lines. |
| `window-hours` | `26` | How far back to read. More than 0, at most 744. |
| `run-lookback-hours` | the larger of `240` and `window-hours` | How far before the window a deploy workflow's runs are listed by creation. At least `window-hours`, at most 2160. A run is read only if it was last updated inside the window. |
| `allowed-mergers` | `branchleft-agent[bot]` | Logins that may merge, separated by commas. Compared without regard to case. |
| `allowed-merger-ids` | the id of that bot | Numeric ids of the accounts in `allowed-mergers`. When set, a merger needs one of them. |
| `reviewer-bot-login` | `branchleft-reviewer[bot]` | The bot whose approval the route requires. |
| `reviewer-bot-id` | the id of that bot | Its numeric user id. |
| `owner-logins` | empty | Owner accounts. Their approval counts, they may merge, and they may approve a deployment. Pass them from the caller; they are not committed here. |
| `owner-ids` | empty | Numeric ids of the owner accounts. When set, an owner needs one of them. Pass them from the caller. |
| `deploy-workflows` | `{}` | A JSON object of repository to deploy workflow file names, for example `{"owner/name": ["deploy.yml"]}`. A repository listed here must also be in `repos`. |
| `gated-environments` | `{}` | A JSON object of repository to environment names that must be gated, for example `{"owner/name": ["production"]}`. One found ungated is `environment-ungated`. |
| `timeout-minutes` | `30` | Bound of the job. |

| Secret | Meaning |
| --- | --- |
| `ledger_token` | Optional. A read-only token for the listed repositories. Without it the job's own token reads only the caller's repository. |

The job holds read scopes only and writes nothing to any repository. The red run is the signal.

## The output

- **A JSON file**, the artifact `ledger-report`, kept 30 days: the window, the totals (`repos`, `commits`, `pull_requests`, `deployments`, `exceptions`), one entry per repository (with its activity entries), and every exception.
- **A job summary.** With exceptions, a table of them. Without, the plain line `No exceptions in N commits, M pull requests, K deployments across R repos`, followed by a table of what each repository contributed. With an owner's own acts, the first line ends with their count, for example `2 changes by your own account: check they were yours.`, and the JSON `totals` carries `owner_acts`. A clean result shows what was looked at: a repository that quietly returned zero entries is visible. A deployment is a run of a configured deploy workflow.
- **The exit status.** 0 for no exception and nothing unreadable, 1 for at least one record of any kind (`unreadable` included), 2 for a malformed call, which is a refusal and never a pass.

A repository the ledger cannot read is one `unreadable` record. A failure on one entry, pull request or run is one `unreadable` record and the rest are still read.

### Rate limits

A `429`, or a `403` that carries `Retry-After` or says the budget is spent, is waited out as GitHub asks (capped at two minutes a wait) and retried up to three times. A `403` for a missing permission is not a rate limit and is not retried. If the limit is still there after the retries, that repository ends with one `unreadable` record and the next repository is read. Server errors are retried twice.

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
      owner-ids: '1001,1002'
      deploy-workflows: '{"owner/name": ["deploy.yml"]}'
      gated-environments: '{"owner/name": ["production"]}'
    secrets:
      ledger_token: ${{ secrets.LEDGER_TOKEN }}
```

- A called workflow cannot hold more permission than its caller grants, so the caller grants the six read scopes above. `actions: read` is also what the job uses to find the commit it was called at, so it refuses to run without it.
- A schedule runs on the default branch only, and GitHub turns a schedule off after a long stretch with no activity in a public repository. A red or missing nightly run is the signal either way.
- A pin by tag must be a signed annotated tag, or the unsigned tag the release App cuts for a release. The unsigned one is accepted only when its commit is verified by GitHub, is on main, and is the release merge of that version (its subject is `Release vX.Y.Z` and its `CHANGELOG.md` has the `## vX.Y.Z` heading). The tagger's name is not read, since anyone can type it. `tools/test_release_pin.py` proves each refusal.
- The job reads through the API only and checks nothing of the caller out.

### A private repository, and other repositories

The job's own token can read only the repository it runs in. A caller in a private repository, such as the workspace, therefore reads that repository with no secret, and a caller that lists other repositories, public or private, passes `ledger_token`: a fine-grained token or an App installation token with read access to contents, pull requests, checks, commit statuses, actions, deployments and environments. A repository the token cannot read is `unreadable`, never skipped.

A public repository's pull requests, reviews and checks are readable by any token. A private repository's are not, so a ledger run from outside it needs the token.

## Running it by hand

```bash
read -rs GH_TOKEN; export GH_TOKEN
python3 tools/ledger.py audit \
  --repos "owner/name" --window-hours 72 \
  --allowed-mergers "branchleft-agent[bot]" --allowed-merger-ids 326212494 \
  --reviewer-login "branchleft-reviewer[bot]" --reviewer-id 334340710 \
  --owners "owner-one" --owner-ids 1001 \
  --deploy-workflows '{"owner/name": ["deploy.yml"]}' \
  --gated-environments '{"owner/name": ["production"]}' \
  --json-out ledger.json --summary-out summary.md
```

It reads only. `summary-out` is appended to, so a fresh path is a fresh summary.

## What the tests prove

[`test_ledger.py`](test_ledger.py) holds a fixture for each exception kind, each shown red (the record is reported) beside a neighbour that is green, and a clean fixture that is green. The fixtures include the ways a route can be laundered: a back-dated commit pushed straight to the branch, four commits pushed one by one, a force push, a deleted and re-created branch, a gap in the feed, an approval submitted after the merge, a merge with no check, a check still running at the merge, a failing re-run after it, a deployment with no approval on an environment that shows only a branch policy at its first endpoint, and an approval by an account outside the allowed list. The network client is tested against a local server for pagination, a redirect, a foreign next link, a retried server error, a rate limit with `Retry-After`, a permission `403` that is not retried, and a body that is not JSON.

[`test_ledger_sabotage.py`](test_ledger_sabotage.py) lists each guard with the edit that breaks it. Every edit must turn the tests red, an edit that no longer matches the source fails the run as stale, and the unedited tool must be green.
