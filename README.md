# github-workflows

Shared, parameterized reusable GitHub Actions workflows for repos owned by
the `branchLeft` org. One workflow lives here per reusable capability; each
target repo keeps a thin caller workflow that just points at the pinned
version here.

## Why a separate repo

Keeping the actual logic in one place means a fix or improvement lands once
and every caller repo picks it up by bumping a tag, instead of copy-pasted
YAML drifting out of sync across `shared-infra`, `ghost-platform`,
`ghost-platform-docs`, `website`, `components`, and whatever comes next.

## Versioning

Callers should reference an exact tag (`@v1.0.6`), not `@main` — `main` is
the dev branch here and can change without warning. Tags are immutable
org-wide (a ruleset blocks moving or deleting them), so there's no
moving-`@v1`-forward convention — every change, including fixes, ships as a
new patch/minor tag:

```bash
read -r VERSION  # the new tag, for example v1.0.3
read -r CHANGE   # what changed, in a few words
read -r COMMIT   # the commit the tag goes on
git tag -s "$VERSION" -m "$VERSION: $CHANGE" "$COMMIT"
git push origin "$VERSION"
```

The tag ruleset requires signatures, so `-s` rather than `-a`.

Bumping every caller means a one-line PR per repo (`@v1.0.5` → `@v1.0.6` in
each caller workflow) rather than a single silent update — more PR noise, but
every caller's history shows exactly which version it's on and when it
changed.

A workflow here must never hardcode a tag of this repo internally. Tags are
immutable, so a literal ref inside a workflow pins callers to a revision that
has no relationship to the one they asked for. Nor can a workflow read its own
revision from `github.job_workflow_sha`: that context is empty inside a
reusable workflow, and an empty `ref:` makes `actions/checkout` take the
default branch, so the caller's pin would do nothing. `docs-lint.yml` reads the
pin from the caller's own workflow files instead
([`tools/resolve-pinned-ref.md`](tools/resolve-pinned-ref.md)) and fails if
there is none or more than one.

## Workflows

### `docs-lint.yml`

Enforces the mechanical parts of the org documentation standard over markdown
and code comments. Rules, suppression syntax and rationale:
[`tools/docs-lint-rules.md`](tools/docs-lint-rules.md).

**Caller usage** — add to the target repo as
`.github/workflows/docs-lint.yml`:

```yaml
name: docs-lint

on:
  pull_request:
  push:
    branches: [main]

jobs:
  docs-lint:
    uses: branchLeft/github-workflows/.github/workflows/docs-lint.yml@v1.0.6
```

No secrets, no write permission, no per-repo allow-list change — the job is
`actions/checkout` plus shell.

**Per-repo configuration** is by file, not by workflow input, so the same
caller block works everywhere:

- `.docs-lint.mode` — absent means enforce. A repo whose existing docs are not
  clean yet commits one containing `warn`, which makes the full-tree scan
  advisory while still failing on files the branch touched. Deleting the file
  is the flip to enforce.
- `.docs-lintignore` — tab-separated `glob`, rule ids, reason. Use it for
  files that legitimately match a rule, such as a document about the rules.

**`runs-on` is optional.** It is a JSON array of runner labels, passed as a string, and it defaults to `'["ubuntu-latest"]'`. A caller that needs its own runner for the job passes it, for example `runs-on: '["self-hosted","Linux","branchleft-gpd"]'`. A caller that passes nothing keeps GitHub-hosted `ubuntu-latest`. A runner of your own needs `bash`, `git` and `npx` (for markdownlint).

Adopting the gate in a repo that has never run it is therefore a two-file
change, and the ratchet means the first PR is green.

### Pinning, and the one thing that will bite an adopter

A reusable workflow that runs tooling from this repo resolves its own revision
by grepping the **caller's** checked-out `.github/workflows/` for the pin,
because nothing the runner exposes names it. It requires exactly one distinct
match and refuses on none or two.

**That grep is textual. A second pin in a comment counts.** Pasting a caller
block into a repo that already has a real caller — or leaving an old pin
commented out beside a new one — produces `found 2` and the job refuses. Keep
exactly one occurrence of the called workflow's string (for example
`image-scan.yml@`) in that directory.

### `opv-lint.yml`

Blocks a committed operational value in place of the reference the org
convention mandates: a concrete address or fixed hostname, an unsubstituted
placeholder in a copy-pasteable command, an access key id, or a credential
assigned directly instead of via `read`. Rules, suppression syntax and
rationale: [`tools/opv-lint-rules.md`](tools/opv-lint-rules.md). Shares its
scan/report/exemption machinery with `docs-lint.yml`
([`tools/lint-common.sh`](tools/lint-common.sh)) rather than a second
implementation of the same mechanism.

**Caller usage** — add to the target repo as
`.github/workflows/opv-lint.yml`, pinned to an exact tag (see Versioning; `git tag -l` in this repo lists them):

```yaml
name: opv-lint

on:
  pull_request:
  push:
    branches: [main]

jobs:
  opv-lint:
    uses: branchLeft/github-workflows/.github/workflows/opv-lint.yml@vX.Y.Z
```

No secrets, no write permission, no per-repo allow-list change.

**Per-repo configuration**, same shape as docs-lint:

- `.opv-lint.mode` — absent means enforce; a repo adopting the gate against
  existing violations commits one containing `warn` to ratchet in, exactly
  as `.docs-lint.mode` does.
- `.opv-lintignore` — tab-separated `glob`, rule ids, reason, for a file
  whose entire purpose is to document or test the pattern this check would
  otherwise flag.

This is the guard, not a sweep: adopting it in a repo carrying existing
violations is expected to turn CI red (or advisory, in warn mode) on the
instances already there, fixed caller by caller rather than in bulk.

### `pr-hygiene.yml`

Four required checks on a pull request. They mirror the workspace merge gates
(`branchLeft/workspace`, `.claude/hooks/programme_merge.py`), and the rule lives
in one place: [`tools/pr_hygiene.py`](tools/pr_hygiene.py). What each check
enforces, its inputs and what it cannot enforce are in
[`tools/pr-hygiene.md`](tools/pr-hygiene.md).

- **`names-issue`** passes when the title or body names a `branchLeft/workspace`
  issue as a trailer (`Refs`, or `Closes`, `Fixes` or `Resolves`). Only
  `workspace` counts: a reference to another repo does not. A bare `#N` counts
  only inside the workspace. Fenced, quoted, indented, back-ticked and
  HTML-comment text does not count. Dependabot pull requests pass. With no
  `issues_read_token` it checks that form alone and says so ("form only:
  existence not checked (no token)"); with the token it also requires that the
  issue exists and is not a pull request, and a read that fails is a refusal,
  never a pass.
- **`owner-decision-label`** fails while `needs-rob-judgment` or `owner:decision`
  is on the pull request. The match is case-insensitive.
- **`reviewer-approval`** passes when the reviewer App's latest review of the
  author App's pull request is an approval of the current head, by its
  `commit_id` and by exactly one `Reviewed-head:` line in its body, or when an
  owner account opened the pull request. Dependabot is held to the same approval.
  The owner is recognised by numeric user id, never by login.
- **`no-inline-markers`** fails when the diff adds an inline allow or ignore
  marker, or a file is too large to be read in full, unless an owner account
  approved the current head.

The pull request's title, body, labels and reviews are read live from the REST
API, so a label change or a late approval is seen on the re-run. Each check is
its own job, so a caller sees four check runs.

**Caller usage** — add to the target repo as
`.github/workflows/pr-hygiene.yml`. The caller job id is `pr-hygiene`, which
gives the check contexts `pr-hygiene / names-issue`,
`pr-hygiene / owner-decision-label`, `pr-hygiene / reviewer-approval` and
`pr-hygiene / no-inline-markers`:

```yaml
name: pr-hygiene

on:
  pull_request:
    types: [opened, edited, reopened, synchronize, labeled, unlabeled, ready_for_review]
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

The `labeled` and `unlabeled` types re-run the checks when an owner decision
label is added or removed, so that check goes green without a new push. The
`pull_request_review` types do the same for a late approval or a dismissal.

The `push` trigger and the `if:` are there for the standards gate `CI-3`, which
reads the file as text and wants a `push:` key beside `pull_request:`. The
checks read one pull request, so on a push to `main` the job is skipped. Why,
and what an approval looks like in the checks list (each context listed twice,
the later run the one that counts), is in
[`tools/pr-hygiene.md`](tools/pr-hygiene.md).

No secret is needed. The workspace is private, so a caller outside it cannot read
its issues without a token, and without one `names-issue` checks the trailer's
form only. To have it also confirm the issue exists, pass `issues_read_token`
under the job's `uses:` (`secrets:` with `issues_read_token: ${{ secrets.ISSUES_READ_TOKEN }}`);
it must read `branchLeft/workspace` issues. A fork's pull request gets no
secrets, so it gets the form check.

The script is [`tools/pr_hygiene.py`](tools/pr_hygiene.py), stdlib only, typed
and checked with `mypy --strict`, with its unit tests in
[`tools/test_pr_hygiene.py`](tools/test_pr_hygiene.py), both run by
`pr-hygiene-self.yml`. [`tools/test_pr_hygiene_sabotage.py`](tools/test_pr_hygiene_sabotage.py)
breaks each guard in a copy (the existence check, the refusal, the form check and its trailer grammar, the label set, the base-sha checkout,
the exactly-one pin check) and requires its check red, then requires the intact tree green. The script reads `GH_TOKEN`, `ISSUES_READ_TOKEN` (optional; without it names-issue checks form only),
`GITHUB_REPOSITORY` and `GITHUB_EVENT_PATH`. It exits 0 on pass, 1 on fail and 2
on refusal, and a refusal is never a pass. The checker is the revision the caller's base commit
pins, so a pull request cannot choose it. The workflow reads only the caller's
`.github/workflows` at the base commit, never the pull request's code, and never
puts the title, body or labels into a shell; the script reads them from the API.

**Caller rules (owner-set, read before adopting).**

- **The caller must be CODEOWNERS-owned.** The example above is `pull_request`, so
  the caller file is taken from the pull request's merge ref. A same-repo pull
  request could repoint `uses:` at an older tag whose `pr-hygiene.yml` predates
  these checks, and the base-commit pin does not cover the reusable workflow YAML.
  Put every caller's `.github/workflows/pr-hygiene.yml` under CODEOWNERS with the
  owner or a team, or use `pull_request_target` with the same base-commit reads.
- **A caller that passes `issues_read_token` exposes it to any same-repo pull
  request author on `pull_request`.** A pull request can edit the caller to print a
  secret. Make it a fine-grained token with `Issues: read` on `branchLeft/workspace`
  only, and nothing else. The default is to pass none.
- **Adopting the caller fails closed on the adoption pull request.** The base commit
  has no caller, so the pin count is 0 and the check refuses. A pin-bump pull request
  runs the checker at the old pin with the new workflow YAML. Both are expected; a
  refusal there is not a fault to route around.
- **Concurrency.** A slow older run can finish after a newer one and show a stale
  pass. Add to the caller job, so a newer push cancels the older run:

  ```yaml
  concurrency:
    group: pr-hygiene-${{ github.event.pull_request.number || github.ref }}
    cancel-in-progress: true
  ```

  The pull request number is empty on a `merge_group` run, so the group falls back
  to the ref: every queue entry keeps its own group and none cancels another. The
  workspace merge gates remain the backstop without it.
- **The caller's ruleset must require an approval.** `reviewer-approval` passes an
  owner-authored pull request, and `no-inline-markers` is cleared by an owner's
  approval, on the strength of the ruleset's own approval rule. A ruleset with
  `required_approving_review_count` of at least 1, and with stale approvals
  dismissed on push, is part of adopting these checks; without it an owner's
  pull request merges with no review and an owner's approval of an old head
  still counts.
- **A merge queue is checked on the way in.** On `merge_group` each job passes at
  once, so a label or a dismissal after the pull request is queued is not seen.
  The ruleset must require these contexts on the pull request before it can be
  queued.
- **Why the pin is resolved in each job, not shared.** The pin must be read from the
  base commit before any checker is fetched, so it cannot come from the checker it
  selects, and `tools/resolve-pinned-ref.sh` is for consumers that already hold a
  pinned checkout. Each job therefore repeats the step; the sabotage run covers both.
- **`fetch_json` never follows a redirect.** The token would otherwise be resent to
  whatever host the redirect names. A redirect is a failed read, so it is a refusal.

### `ansible-gated-apply.yml`

The CI for a repository whose Ansible roles reach hosts by the gated pull
(ANS-17): lint, Molecule, a check-mode plan of the exact commit on each host, and
an apply that waits for the deployment gate. The standard it applies is
`docs/stacks/ansible.md` in `branchLeft/standards` (ANS-4, ANS-5, ANS-6, ANS-10,
ANS-15, ANS-16, ANS-17) and `CI-7`, `CI-12`, `CI-13`.

**Nothing here holds a root shell.** The only host access is an SSH key whose
line in `authorized_keys` runs one forced command that takes one commit id. The
plan job holds the check key and the apply job holds the apply key. The host,
not this workflow, decides what that commit may do: it refuses a commit that is
not on its `main`, is older than the last applied, or is not signed by an
allowed key.

#### The jobs, and what each may do

| Job | Runs when | May do | Holds |
| --- | --- | --- | --- |
| `Discover the Ansible checks` | every run | validate the inputs, decide whether the run may reach a host, list the Molecule shards, fail on a `requirements.yml` that lists anything or a scenario that leaves Molecule's dependency step enabled | nothing |
| `Lint the Ansible inputs` | every run | install the hash lock, then yamllint, ansible-lint (production profile, `--strict`, `--offline`), mypy, ruff | nothing |
| `Molecule: <role>` | every run, one per role | the one step "Test the role": the caller's `role-test-command` if set, otherwise `molecule test` (with the idempotence step) then `molecule check`, on containers on the runner | nothing; fails if `DOCKER_HOST` is set (ANS-15) |
| `Plan the apply (check mode on each host)` | a push, a schedule or a manual run on the default branch of the repository itself (see "Which runs reach a host") | ask each host for a check-mode run of this commit (through the [`ssh-check-hosts`](#githubactionsssh-check-hosts) action), show the diff, decide `has_changes` | the check key, the host list and the known-hosts lines; `actions: read` |
| `Apply the planned commit (after approval)` | the same push, the plan succeeded, `has_changes` is not `false`, not a dry run | ask each host to apply the planned commit, then a second time to prove nothing is left | the apply key, the host list and the known-hosts lines, the environment's approval |
| `Ansible checks passed` | every run, even after a failure | go red unless every job ended as expected for this kind of run | nothing |

A pull request runs the first three and the gate only. The plan cannot run on a
pull request: the host takes only a commit that is on its `main`. With
`run-shards-on-delivery: false` the Molecule jobs never run on a delivery; see
"A delivery without the container tests".

The apply is skipped, visibly, when there is nothing to change: the first line of
the plan's job summary says so and no approval is requested. `has_changes` is
`false` only when every host answered with exit status 0, the summary line
`verdict=unchanged` and `changed=0` for this commit. Anything else is `true`, and
a host that failed, refused, did not answer, or gave an answer that could not be
read fails the plan job. A task that cannot run in check mode must make the host
report a change (ANS-10); that is the role's job, and this workflow believes the
host's count.

The apply job refuses unless all of these hold, and each is a step that fails the
job, not only a condition: it is a push, to the default branch, not in a fork,
not a dry run; the environment input is not empty and the plan-environment input
is neither empty nor the same; the commit is the one that was
planned; and the hosts are the hosts that were planned (a digest of the list).
The job does not compare the default branch head with the plan: an approved
apply lands its planned commit even when main has moved on. The host is the
authority on order. It refuses a commit older than the one it last applied, and
this job then fails with reason `rollback`, naming the planned commit. It also names the host's
last applied commit when the host's summary line ends with an optional ` floor=<40 hex digits>`
field; a host that does not send it is read as before, and the floor is read from its journal.

**A failed playbook names its task.** When a host answers `reason=playbook-failed`, the apply job
reads what the host wrote to standard error, through the script
`.github/actions/ssh-check-hosts/host_output_scan.py` (the same script the plan step scans each
diff with, see "What the scan reads"), and the log line gains the playbook from the host's summary
line and the task that failed: `Host 1, apply: verdict failed, reason playbook-failed, exit 30, task
<role> : <task name>; playbook=ansible/playbooks/<host>.yml.` The task is the text between the
brackets of the last `TASK` header before the first `fatal:` line, at most 160 characters; no other
word of the output is printed. The output goes to a private file that is read only for this, never
printed, uploaded or written to the job summary, and removed on every way out of the step. When the
script finds a secret pattern in it (or a line of the apply key), the line carries
`scan-hits=<pattern names>` and no task, as the plan's does. A host name or jump host name in the
task is replaced, and the line holds only letters, digits and `_ . / : ; , ( ) = -`. The job checks
out the shared actions at the commit the plan job resolved and verified (the plan job's output
`shared_sha`), so it reads no run record and holds no new trust; if the script cannot run, the line
is the one it was, with the playbook added.

**A list of several hosts can partly apply.** The apply job runs host 1, then host 2. The plan
job asks every host in check mode and the same floor check refuses there, but a host can move past
the planned commit between the plan and the apply. Then host 1 takes the planned commit and host 2
refuses with `rollback`: the hosts before a red host were applied. The job no longer compares the
default branch head with the plan, so this window is a little wider than when that check stopped a
stale run before any host was touched. The answer is to fix forward, as for any red host. A
pre-pass in the apply job that asks every host in check mode again after the approval, and refuses
before the first apply if any host answers `rollback`, would close it; that is a change to the
workflow, not made here.

#### How a repository calls it

Add one caller, pinned to an exact tag (see Versioning).

```yaml
name: ansible

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read
  actions: read

jobs:
  ansible:
    uses: branchLeft/github-workflows/.github/workflows/ansible-gated-apply.yml@vX.Y.Z
    with:
      environment: production
      plan-environment: ansible-plan
```

The plan job reads the host list, the known-hosts lines and the check key from the
`plan-environment` environment, and the apply job reads its own from `environment`.
GitHub reads an environment secret in a reusable workflow only for a name the caller
passes, and the environment's value then replaces the passed one. So the caller names
every secret it relies on, each as the same-named repository secret, which is unset:
`ssh_hosts: ${{ secrets.SSH_HOSTS }}`, `ssh_known_hosts: ${{ secrets.SSH_KNOWN_HOSTS }}`,
`ssh_check_key: ${{ secrets.SSH_CHECK_KEY }}` and so on in the `secrets:` of the `uses:`
job (the example above leaves them out for brevity). A name the caller leaves out resolves
empty in the job whatever the environment holds, and the plan fails with `The ssh_hosts
secret lists no host`. The required status check is the gate
job, shown on the caller as `ansible / Ansible checks passed`. The caller grants
`actions: read` because the plan job asks for it (see the next section); without
the grant the whole call fails at startup, on a pull request too.

#### Skipping the re-run after a merge queue

A caller whose merge queue already runs this workflow on the tree it then pushes
can set `skip-rerun-after-merge-group: true` and name the queue's gate check in
`merge-group-check-name` (for the example above, `ansible / Ansible checks
passed`). On a push to the default branch the lint and Molecule jobs are then
skipped, and the discover job first reads the check runs of the pushed commit
from the REST API with the workflow's own token. It requires a completed,
successful check run of that name, made by GitHub Actions, in a check suite of a
queue branch (`gh-readonly-queue/...`) for that same commit. If there is none,
or the API cannot be read or understood, the discover job fails, so the plan and
apply never run. The default, `false`, changes nothing, and a run that does not
deliver (a pull request, a queue entry, a fork) always runs lint and Molecule.
The gate job expects lint and Molecule skipped in a skipped run and passed in
every other. The API read needs no grant beyond `contents: read` on a public
repository; a private one cannot use this input, because the token cannot read
the check runs and the discover job refuses.

#### A delivery without the container tests

`run-shards-on-delivery` (default `true`, today's behaviour) is for a caller that runs
its container tests somewhere else, such as a nightly sweep of the default branch, and
wants a delivery to go from `discover` and `lint` straight to the plan. Set to `false`,
on a delivery (a push to the default branch of the repository itself, the only run that
reaches a host):

- No Molecule shard runs. The shard job is skipped.
- `lint` always runs, including when `skip-rerun-after-merge-group` would have skipped it
  on the merge queue's proof. Nothing is skipped on that proof then.
- The apply needs lint passed, and the plan, as before. It never starts on a lint that was
  skipped, failed or was cancelled.
- The gate `Ansible checks passed` keeps its name. It is green with the shard job skipped,
  and red when lint, the plan or the apply failed, was cancelled, or was skipped when it was to run.

A pull request, a merge queue entry, a fork and every other run that reaches no host are
unchanged and run the shards: the input is read only on a delivery, and the gate refuses
a run that reaches no host and skips either job.

**What this gives up.** A container test that would fail only on the merged tree is no
longer found before that delivery. It is found by whatever the caller runs on the
default branch instead; this workflow does not run that.

#### The order of the jobs

A delivery acquires a runner three times between the push and the approval:
`discover` first, then `lint`, the Molecule shards and the `plan` side by side,
then the `apply` (after its environment's approval). The plan needs only
`discover`, so it no longer waits for the shards, and the apply needs `discover`,
`lint`, every shard and the plan, each passed or (for lint and the shards, in a
run that skipped them) skipped. A caller's own preparation runs inside `discover`
through `prepare-command` and needs no job before the call.

The trade is that the plan's check-mode run can reach the hosts before the
container tests have passed. Each host restricts the plan's key to the check
command, and the apply never starts until lint, every shard and the plan have all
passed, so a role that fails Molecule is never applied. The order is not an input:
a caller that must keep the previous order pins the previous tag.

#### When one host fails its plan (`skip-failed-hosts`)

By default the plan is all-or-nothing: one host that fails its check fails the plan
job, no approval is requested, and no host is applied. The input `skip-failed-hosts`
(boolean, default `false`) lets a caller choose the other behaviour, so that one
broken host does not hold back the hosts that are healthy. A caller that does not set
it runs exactly what it ran before.

With `skip-failed-hosts: true`:

- Every host is judged exactly as before. Failed, refused, busy, unreachable, no
  answer, a diff withheld for a secret pattern and a diff too large to show all stay
  failures; none of them is ever applied.
- The plan job no longer fails because a host failed, as long as at least one host
  passed (its answer was clean, or it would change). The first line of the job
  summary reads `Partial plan: M of N hosts failed their plan and are skipped (kinds
  and counts); ...`, never a host name. A plan in which no host passed still fails.
- `has_changes` is about the hosts that passed: `true` when one of them would change
  (the apply then waits for the environment's approval and covers only those hosts),
  `false` when none would (no approval is requested).
- The plan job outputs `apply_hosts` (the places in the host list of the hosts to
  apply, as numbers, because a host name is a secret and a job output that holds one
  is dropped) and `failed_hosts` (a count).
- The apply guard checks the list of numbers: not empty, digits only, strictly
  ascending, none above the number of hosts. The host-list digest check is
  unchanged, so a number means the same host as at plan time. When
  `skip-failed-hosts` is `false`, the list must be every host, so a plan that was not
  opted in can never produce a partial apply.
- The apply step still counts every host of the list, so a host's key file (`id.NN`),
  its route and its number in the summary keep their meaning. A host that is not in
  the list is not asked at all (no SSH call), and the summary says `Host N: skipped,
  its plan failed.` The hosts that are listed get the unchanged apply and the second
  run that must change nothing.
- **The run still ends red.** The `Ansible checks passed` job fails while
  `failed_hosts` is above 0 in a delivery run, so a host that got nothing is never
  silent. The hosts that passed are delivered; the failed host gets the commit only
  when a later plan finds it healthy. The host refuses a commit older than its last
  applied one, so skipping a host never makes it move backwards.
- The drift check (`fail-on-changes`) ignores the input and judges every host as before.

#### The failed task and the repeat flag

A host whose playbook failed in the plan is named in the plan summary's Note column with the
task it failed on, and the apply summary's line for a host that was skipped says the same:
`Host N: skipped, its plan failed, task <name>.` When the same host failed on the same task in the
caller's previous run of this workflow, both lines add `(repeat: the previous run failed on this
task too)`. A task name is cleaned first: a host name, an address and any character outside letters,
digits, space and `_ . / : ; , ( ) = -` never reach a summary, a log line or the record.

- **The record.** The plan job keeps one run artifact, `ansible-plan-task-record`, holding
  `{"version":1,"hosts":{"host 2":"<task name>"}}`: the host label (its place in the host list) and
  the task name of each failed host, and nothing else. A run with no failed host keeps an empty
  record, so a later run has nothing to repeat. The artifact is kept 30 days.
- **The comparison.** Before the check, the plan job asks the run record for this run's workflow
  and branch and lists the latest earlier runs of that workflow on the default branch (at most
  ten), whatever started them: a push, a schedule or a manual run. The list is asked for by branch
  alone with no filter on the event, and each run in it is held to the default branch and to those
  three events before its record is read, so a run of any other branch or kind is never read.
  The first one that kept a record is read, and a host is a repeat when that record names the same
  task for the same host label. A run that kept no record (it never reached the plan, or its
  record expired) is passed over; a record that is found but unreadable stops the search.
- **Never a failure.** A missing, expired or unreadable previous record, or any error reading
  it, means no host is flagged and changes no verdict. The plan job's step for it cannot fail the
  job. The job needs the `actions: read` it already has.
- **Where it lives.** `.github/actions/ssh-check-hosts/ssh_task_record.py` (typed, tested in
  `tools/test_ssh_task_record.py`). The action's `previous-task-record` input takes the path of
  the previous record and `task-record-name` names the artifact to keep; both are empty by
  default, so the drift check reads and keeps none. The output `failed-tasks` is one JSON object
  of host number to note, which the apply job reads. A host's number is its place in the host
  list, so a record compares only runs with the same list.

#### Hosts at the same time

The plan step and the apply step ask every selected host at once, from the one job, and
wait for the last. The job takes as long as its slowest host, not the sum of them.

- Each host's call is a job of its own, a subshell of the step, so it holds exactly the
  values the step holds and no value is written to a file for it. It gets its own log and
  its own error file, and no host reads another's.
- A host's lines are printed as one group once it has ended, so the log is never
  interleaved; the groups are in the hosts list's order. A group holds the job's own
  messages and never the raw output of the host, which stays in a private file read only
  by the scan (see "What the scan reads").
- The job summary gets a table with one row for each host: its number, when it started
  and ended (UTC), the seconds it took and its result. The same table is in the log.
- The step is red if any host failed, after every host has ended. A host whose job did not
  run to its end is failed, never missing. `host-timeout-minutes` still stops each call.
- The plan step reports `done` for a host whose call ran to its end, whatever it answered:
  the answers are judged in the next step, which is also where `skip-failed-hosts` takes
  effect. The step itself is red only when a host's job did not run to its end.
- The apply of one host is still its apply and then the second run that must change
  nothing, in that order. Only the hosts are at once.
- Calls to the jump host start 0.2 seconds apart, so it is not asked for every connection
  in one instant. A jump host whose `MaxStartups` is below the number of hosts can still
  refuse a connection; the host that was refused fails with exit 255 and is reported.
- Without `continue-past-failed-apply` the hosts are asked in turn, as before, because
  the first failure must stop the hosts after it. See the next section.

##### A host that is a hop is applied last

An apply that cuts a host's SSH session while the host is a hop for other hosts (the jump
host, or the second hop) can lose the session of every host reached through it, and the step
then reports a host that finished as failed. So the apply, with `continue-past-failed-apply:
true`, applies the selected hosts in waves, each wave started at once and waited for to its end:

1. every selected host that is not a hop;
2. a selected host whose address is the second hop (`ssh_jump2_host`);
3. a selected host whose address is the first hop (`ssh_jump_host`).

- A host is a hop when its host part, after any `user@` and in lower case, equals the hop's.
  A host that is both is in wave 3. A hop that was not selected (its plan failed) is not
  applied, and the hosts reached through it stay in wave 1.
- A failure in a wave never stops the next: that input's contract is that every selected host
  is attempted. The table lists every selected host with its wave, in a last column.
- The step ordering fails closed. Nothing is a hop only when the secret of the hop is unset. A
  hop that is set and cannot be read, or a selected host that cannot be read while a hop is
  set, stops the step before a key is written or a host asked.
- Host names are secrets: the log gives each wave by count only (`wave 2: 1 host`).
- The plan has no waves. A plan is a check-mode run, which changes nothing on a host, so a
  host that is a hop cannot lose a session to it, and waves would only lengthen it.
- The ordering is made by `host_fanout.py waves` (`.github/actions/ssh-check-hosts`), from the
  step's own environment. A host's last result is not read back: a session cut by something
  else is still reported as a failed apply.

#### When one host fails its apply (`continue-past-failed-apply`)

By default the apply step stops at the first host whose apply fails (the call, or the
second run that must change nothing), and the hosts after it get nothing in that run. The
hosts are asked in turn then, so the order can hold.
With `continue-past-failed-apply: true` every listed host is asked at once (see "Hosts at the
same time"), the step records each host that failed and waits for the rest:

- Each host's verdict goes to the step summary: `Host N: applied, then a second run that
  changed nothing.` or `Host N: FAILED, <the reason the step prints>`. The same reason is
  an error line in the job log, and the closing error names every failed host by number.
- The step still ends red when any host failed, so the `Ansible checks passed` job is red.
- One exception to "a failure never stops the next wave": a host that applied and answered `health=red` (see "The health field of a reply line") stops the waves after its own.
- A host that was not listed by the plan (its plan failed or was withheld) is never asked,
  whatever this input says. This input and `skip-failed-hosts` are independent.
- Leave it `false` when a commit can depend on an order across hosts: a host after a
  failed one then runs without what the failed one should have done.

**The risk, and why it is off by default.** Skipping a failed host while applying the
others breaks any order across hosts that a commit assumes: a role on one host that
another host depends on. A caller whose commits can have such a dependency should leave
the input off. The approver reads the plan table, which shows which hosts are skipped,
before approving.

Named limits: without this input an apply that fails on one host still stops the hosts
after it (the first failure ends the run, as before); the hosts before it were applied.

#### The health field of a reply line

A host's one summary line may end with one more field, after `floor=` when that is there:

```text
pull-trigger verdict=V exit=N reason=R mode=M commit=SHA playbook=P changed=C health=H count=K
```

`H` is `green`, `red` or `known-red`; `K` is a number of one to six digits. The same two fields end the
`push-receiver` line and the `mode=step` line (after `step=`). Every reader accepts a line with the
field and a line without it, so a host can start sending it without turning a delivery red. The readers
are the apply job (a pulled and a pushed host), the `ssh-check-hosts` action (the plan, and so the drift
check, which calls it), and `ansible-gated-step.yml`.

- Without the field, every verdict, exit status, output and summary is what it was.
- `green` and `known-red` are applied. The step summary line then reads `Host N: applied (health green,
  count 0), then a second run that changed nothing.`
- `red` is a new verdict, **applied and unhealthy**. When the verdict itself is one the call accepts, the
  host's job ends with exit status
  12, a status no other failure of the step has, and the log says `Host N, apply: applied and unhealthy
  (health red, count K).` The host gets no second run, is never named in `applied_hosts` or
  `settled_hosts` (so its release is never tagged settled), and the step ends with status 12. Without
  `continue-past-failed-apply` the hosts after it are not asked; with it, the waves after the one it was in
  are not started (the hosts of a wave not started are reported as failed, "not started", and are never
  settled). A red on the second run is read the same way. Nothing else is done with it: no return, no page.
- A well-formed reply that says `health=red` stops every later wave whatever its exit status and verdict,
  also when the call refuses it (an exit 30 `failed` on the first ask, an exit 10 `applied` on the second
  run). The run then keeps the status of that refusal, which is 1, the host is never named settled, and
  the log says `A host answered health red, so no later wave was started`. A field that is not well
  formed stops nothing: it is refused as a malformed reply.
- Any other form is refused as a malformed reply is: an unknown word, a repeated field, a field without its
  count or with a count that is not 1 to 6 digits, text after it, or the field out of place. The log says
  `the host did not answer with one summary line`.
- Only the fixed words and the number are ever printed. The text the host sent is not.
- A check-mode reply (the plan and the drift check) never carries the field. One that does is refused, and
  the note says `the check answer carried a health field, which only an apply answer may carry`.

#### Which runs reach a host

A run reaches a host only when it is a `push`, a `schedule` or a `workflow_dispatch` run **on
the default branch of the repository itself**. A manual run of a branch or of a tag, a pull
request, a merge queue run, a fork and any other event run the checks and reach no host: the
discover job says `delivery=false`, and the plan and apply jobs each refuse again on their own.
For a schedule or a manual run the event must also say the repository is not a fork (a push is
held to "not a fork" as it always was). A schedule or a manual run has no commit before it, so
the caller's `prepare-command` is not run for it and, with one set, lint and Molecule run in
full unless the caller passes `run-shards-on-delivery: false` for that event. A schedule or a
manual run is a delivery, so that input holds there exactly as on a push: the Molecule shards
are skipped and lint still runs. A caller that wants the shards on a push and not on a schedule
passes an expression of its own that is true only for a push (`github.event_name == 'push'`);
nothing else has to be passed. It takes a group of its own for discover, lint and the Molecule
legs and the same plan and apply groups as a push, so plan and apply stay one at a time for
every event. A caller adds the
triggers it wants (`schedule:` or `workflow_dispatch:`) to its own workflow; nothing changes for
a caller that keeps only `push`.

#### Which hosts the apply covers, and what a run settled

`only-hosts` and `settled_hosts` let a caller that releases host by host use the same plan and
apply. Both name a host by the playbook its own answer gives (`ansible/playbooks/alpha.yml` is
`alpha`), because the host list is a secret and a job output that holds an address is dropped.

- **`only-hosts`** (input, empty by default). Empty: the apply covers every host that is clean
  or would change, exactly as a push always did. With names given, every host is still planned,
  but the apply covers only the named hosts whose plan was clean or would change. A host that
  would change and is not named is held back and never applied; it is listed, by name, in the
  workflow output `unnamed_changing_hosts`, so the caller sees the drift it left alone. A clean
  host that is not named is not applied either. A name that no host in the caller's own
  `ssh_hosts` answers with selects nothing: the list can only narrow what the plan found, never
  reach a host that is not listed. The log says how many names matched no host and how many
  hosts that would change were held back, and never prints a name. When every host that would
  change is held back, no approval is asked: the plan reports no change for the apply. Two hosts
  that answer with the same playbook name make the plan fail, because a name could not say
  which host is meant. The apply job accepts a partial list when this input is set, as it does
  with `skip-failed-hosts`; a malformed list, or one of spaces alone, stops the run in the
  discover job.
- **`settled_hosts`** (output). The names, separated by a space and sorted, of the hosts this
  run left at its commit. A host is named only if it individually passed: its apply and the
  second run both changed nothing more, or its plan was clean and it was not in the apply set.
  When the apply job ran at all, a host that planned clean and was in the apply set is named
  only if it was applied and passed, so a host that plans clean in check mode and then fails its
  apply is never named, whatever the run's colour. When the apply never ran (nothing to change,
  or it was not approved), every host whose plan was clean is named. A run that is red because
  one host failed still names the other hosts that passed their own apply; they did settle at
  this commit, and a caller that cuts anything from the list checks the result it needs first.
  It is empty for a run that reaches no host, for a dry run and when the plan did not pass. A
  name that two hosts answered with is left out.
- **`unnamed_changing_hosts`** (output). The names, separated by a space and sorted, of the
  hosts that would change at this commit and that `only-hosts` left out of the apply. Empty
  without `only-hosts`.

A caller that wants them reads `needs.<job>.outputs.settled_hosts` and passes `only-hosts`
from its own workflow; one that does neither is unchanged.

#### How the plan job loads the host check

The host check is the composite action `ssh-check-hosts`, shared with
`ansible-drift-check.yml`. A reusable workflow cannot name an action of its own
repository by a local path, because `uses: ./` resolves in the caller's
workspace. So the plan job checks this repository out into `.gw` at the commit
the caller pinned, and runs `./.gw/.github/actions/ssh-check-hosts` from there.
That step holds the check key, so the commit is established before the checkout
and nothing falls back to the default branch:

1. The commit is read from the run record, `referenced_workflows` of
   `GET /repos/{caller}/actions/runs/{run_id}`, which names the commit of each
   reusable workflow the run called. Exactly one commit must name this workflow's
   file in this repository, and it must be 40 lowercase hex digits. This is the
   reason for the `actions: read` grant. `github.job_workflow_sha` is not used:
   it is empty in a reusable workflow here, and an empty `ref` makes the checkout
   take the default branch.

   1a. A pin by tag must be a signed annotated tag. A caller pinned to a tag
   has `ref: refs/tags/...` in that record, and the id it names must then be a
   tag object with a verified signature, which is peeled to its commit. A
   lightweight tag names the commit itself, so no tag object answers for the id
   and there is no signature to test: the step refuses it and never reads the
   id as a plain commit. A sha or branch pin, a `ref` that is empty or absent,
   and this repository's own local call (`refs/heads/...`) are not affected
   here; a caller's sha or branch pin is refused by `CI-5` in `branchLeft/standards`
   (reusable workflows are pinned to an exact tag), not by this check.
2. The path `.gw` must not exist, so no file of the caller can sit where the
   action is read from.
3. After the checkout, `git rev-parse HEAD` in `.gw` must equal that commit and
   the action file must be there.

Any failure stops the job before the key is read.

| Input | Default | Meaning |
| --- | --- | --- |
| `environment` | required | The deployment environment the apply job runs in. Must not be empty. |
| `plan-environment` | required | The deployment environment the plan job runs in. Must not be empty or the same as `environment` (names are compared without regard to case, as GitHub reads them). It holds the check key, the host list and the known-hosts lines the plan reads, so they need not be repository secrets. Give it deployment branches limited to the default branch and no required reviewer: a plan runs unattended after every push, and the branch policy keeps the check key from a job on any other branch. A job that calls a reusable workflow cannot carry an `environment:` itself, which is why the environment is an input. |
| `working-directory` | `.` | Directory holding the Ansible directory, `.ansible-lint` and `.yamllint`. |
| `ansible-directory` | `ansible` | Directory, relative to `working-directory`, holding `requirements.txt` (the hash lock), `pyproject.toml` and, if there is one, a `requirements.yml` that holds only `collections: []`. |
| `role-directories` | `roles/*` | Globs, one per line, relative to `ansible-directory`; each match must hold `molecule/default/molecule.yml`. A repository with patterns too lists `patterns/*`. |
| `role-test-command` | empty | A `.py` file, relative to `ansible-directory`, run as `python <file> <role directory>` from `ansible-directory`; its exit status is the role's result. Set it to the entry point the caller's pull request gate runs, so a role that passes the gate runs the same steps at delivery. Empty runs `molecule test` then `molecule check`. |
| `python-paths` | `.` | Paths mypy and ruff check, relative to `ansible-directory`. Narrow it if a role keeps two modules of one name. |
| `dry-run` | `false` | Replace the SSH call with `dry-run-stub` and never run the apply job. It can only skip an apply, never perform one. |
| `dry-run-stub` | empty | With `dry-run`, the executable, relative to `working-directory`, that stands in for a host. |
| `push-playbook` | empty | With `ssh_push_hosts`, the playbook a pushed host's receiver is asked to run: a relative path of letters, digits, dot, underscore, dash and slash, with no `..`. See "Pushed hosts". |
| `push-delivery-name` | empty | With the `ssh_push_delivery` secret, the name a pushed host's receiver files its value under. |
| `push-dry-run-stub` | empty | With `dry-run` and `ssh_push_hosts`, the executable, relative to `working-directory`, that stands in for the receiver of a pushed host. It receives the destination, the mode, the commit and the playbook, and the bundle on standard input. |
| `run-shards-on-delivery` | `true` | `true`: the Molecule shards run on a delivery as on every other run. `false`: they never run on a delivery, lint always runs there, and the gate expects the shard job skipped. Every run that reaches no host runs them either way. See "A delivery without the container tests". |
| `prepare-command` | empty | A `.py` file of the caller's repository, relative to `working-directory`, that the discover job runs on a delivery as `python3 <file> --before <commit before the push> --sha <pushed commit>`, so the caller's preparation costs no runner of its own. It prints `shards=true` or `shards=false`, `tested=true` or `tested=false` and, optionally, a `directories<<END` block of `role-directories` globs to test instead of the input. With `skip-rerun-after-merge-group`, lint and Molecule are skipped only when it says `shards=false` and `tested=true`; a failed command or an answer without both lines counts as `shards=true` and `tested=false`, so a failure runs more. The checkout then takes the full history. See "The order of the jobs". |
| `skip-failed-hosts` | `false` | `false`: one host that fails its plan fails the plan and nothing is applied. `true`: the hosts that failed are left out, the apply (after approval) covers the hosts that passed, and the run ends red while any host was skipped. Leave it `false` when a commit can depend on an order across hosts. See "When one host fails its plan (`skip-failed-hosts`)". |
| `continue-past-failed-apply` | `false` | `false`: the apply stops at the first host whose apply fails. `true`: it records that host in the step summary, goes on to the remaining planned hosts, names every failed host, and still ends red. A host whose plan failed is never applied either way. See "When one host fails its apply (`continue-past-failed-apply`)". |
| `only-hosts` | empty | Empty: the apply covers every host that is clean or would change, as a push always did. Otherwise one line of host names separated by spaces (lowercase letters, digits, dash and underscore; at most 32 characters each, at most 64 names): the apply covers only the named hosts that are clean or would change; a host that would change and is not named is held back and listed in `unnamed_changing_hosts`. Every host is still planned. A host is named by the playbook its own answer gives, never by its address. See "Which hosts the apply covers, and what a run settled". |

The workflow has two outputs, `settled_hosts` and `unnamed_changing_hosts`; see the same section.
| `host-timeout-minutes` | 65 | One host call is stopped after this long (the host's own limit is one hour by default). |
| `plan-timeout-minutes` | 90 | Bound of the plan job. |
| `apply-timeout-minutes` | 180 | Bound of the apply job, not counting the wait for approval. |
| `shard-timeout-minutes` | 30 | Bound of each Molecule shard job, one per role. A role whose test runs longer than this is cancelled; raise it for a slow role. |

| Secret | Passed by | Meaning |
| --- | --- | --- |
| `ssh_hosts` | the plan environment and the deployment environment (the apply reads it too), or the caller | One `user@host` per line. A secret so the job log masks the names; the job summary shows `host 1`, `host 2` in this order. |
| `ssh_push_hosts` | the caller, optional | The hosts that are sent the commit instead of fetching it, one `user@host` per line, a subset of `ssh_hosts`. Needs `push-playbook`, the jump pair and a public repository. Empty leaves every host on the pull route. See "Pushed hosts". |
| `ssh_push_delivery` | an environment secret, optional; the caller passes it by this name | One value for the pushed hosts, sent by the apply job only, in front of the bundle. See "Pushed hosts". |
| `ssh_known_hosts` | the plan environment and the deployment environment, or the caller | The hosts' public keys in `known_hosts` form. Host key checking is on and the global file is not read. |
| `ssh_check_key` | the plan environment, or the caller | Private key of the plan job. On the host it may run the forced command in check mode only. |
| `ssh_apply_key` | not passed: an environment secret | Private key of the apply job. It is read because the apply job runs in the environment, so a job that has not passed the approval cannot read it. |
| `ssh_host_check_keys` | the caller, optional | One JSON object `{"user@host": "<private key text>"}`: the check key of each host that has one of its own. A host with no entry keeps `ssh_check_key`. See "Per-host keys". |
| `ssh_host_apply_keys` | an environment secret, optional; the caller may also pass it | The same shape, for the apply key of each host that has one of its own. A host with no entry keeps `ssh_apply_key`. See "Per-host keys". |
| `ssh_jump_host` | the caller, optional | A `user@host` that every host is reached through. Both or neither with `ssh_jump_key`. Its host-key line goes in `ssh_known_hosts`. |
| `ssh_jump_key` | the caller, optional | Private key for the jump host and nothing else, never the check key or the apply key. Both or neither with `ssh_jump_host`. |
| `ssh_jump2_host` | the caller, optional | A `user@host` that only the hosts in `ssh_jump2_hosts` are reached through, after `ssh_jump_host`: the second hop. All three of `ssh_jump2_host`, `ssh_jump2_key` and `ssh_jump2_hosts`, or none. Its host-key line goes in `ssh_known_hosts`. |
| `ssh_jump2_key` | the caller, optional | Private key for the second hop and nothing else, never the check key, the apply key or `ssh_jump_key`. |
| `ssh_jump2_hosts` | the caller, optional | The hosts reached through both hops, one `user@host` per line, each one a line of `ssh_hosts`. Every other host keeps the one hop. The list is part of the digest that ties the apply to the plan. |

A caller may pass the two jump secrets to reach hosts that have no public address
through a gateway host; the gateway host is only this input. The plan job hands both
to the `ssh-check-hosts` action and the apply step reaches each host through the
same jump, with the same strict options on every hop. One without the other fails
before any host is contacted and names the one that is missing; with neither,
nothing changes. What the host operator provides on the gateway is in "Reaching a
private host through a jump host" under `ssh-check-hosts` below, not restated here.
A host behind a second gateway is reached with the three `ssh_jump2_` secrets (see
"Reaching a host through two hops" under `ssh-check-hosts` below). They need the
first hop and are all three or none: a partial set fails before any host is
contacted and names what is missing.
The jump host is not part of the digest that ties the apply to the plan: the digest
binds the target hosts, which strict host-key checking pins.

#### Per-host keys

By default one check key and one apply key serve every host, so a leaked key
reaches every host. A host can have a key pair of its own instead, so that a leaked
key reaches that host only. Two optional secrets carry them, each one JSON object
whose keys are exact lines of `ssh_hosts` and whose values are the private key
text:

```json
{"deploy@host-two": "<the whole private key file, its line breaks written as \n>"}
```

- `ssh_host_check_keys` is a repository secret the caller passes, and is read by
  the plan job and by the nightly drift check (`ansible-drift-check.yml` takes it
  the same way, or a host that trusts only its own key fails the nightly check).
- `ssh_host_apply_keys` is a secret of the deployment environment, so its name
  there is `SSH_HOST_APPLY_KEYS` (names match without regard to case), and only the
  apply job reads it. It is declared as an optional `workflow_call` secret, so the
  caller can also pass it explicitly, as it passes the other secrets, and the value
  arrives by either path. GitHub's rule for reusable workflows
  ([Reusing workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows),
  the limitations and the secrets sections) is that an environment secret cannot be
  passed from the caller, because `workflow_call` has no `environment` keyword, but
  that a job of the reusable workflow which has the `environment` keyword reads the
  environment secret of a name the caller passes, and that environment secret wins
  over the passed one. The apply job has that keyword, so the environment path works
  once the caller passes the name, even with an empty value. A secret that is not found resolves to an
  empty string with no error, which is why the steps check for it (below). A value
  passed from the caller comes from a repository or organisation secret, which the
  environment's approval does not guard: pass it only as the fallback, and keep the
  value in the environment.
- A host with an entry is called with that key and no other, in the plan and in
  both runs of the apply. A host with no entry keeps the shared key, so a repository
  that sets neither secret behaves exactly as before: the same ssh arguments, the
  same files, the same removals.
- Build the value from the key files on your own machine, so a key is never typed
  or edited by hand. For one host, with the key in `./demo1_check_key`:
  `jq -cn --rawfile key ./demo1_check_key '{"deploy@host-two": $key}'`, whose
  output is one line, as a secret value should be. The trailing
  newline of the file is dropped when the key is used.
- Before any file is written or host asked, the steps refuse a value that is not a
  JSON object, an empty object, a key that is not a non-empty string, a key whose
  host is not a line of `ssh_hosts` (so a typo cannot silently fall back to the
  shared key), a key shared by two hosts, a key equal to the shared key, and a key
  equal to a jump key. No message holds a key.
- A host with no entry and no shared key fails with `A host has no key`, in the
  validate block, so before any key file is written and before any host is asked or
  applied: every host's key is judged up front, and the serial loop never reaches a
  host that cannot be called. With an entry for every host the shared key may be
  empty. With no map and no shared key the message is the one it always was. A key
  is compared with its CR characters and the whitespace at both ends removed, so
  CRLF line ends or a leading blank cannot hide a duplicate, the shared key or a
  jump key; the key is written in that form too.
- A key is written to a private file `id.NN` (`NN` being the host's place in
  `ssh_hosts`) and removed on every way out of the step, as the shared key is. Each
  line of a key is masked in the log, and the report step withholds a diff that
  quotes one, as it does for the shared key. A key is read from the environment
  inside `jq`, so it is never on a command line.
- The map is not part of the digest that ties the apply to the plan. It holds
  credentials, not targets; the host's forced command is what binds a key to the
  check or the apply mode.

The names of the secrets in a calling repository are its own choice. For
`branchLeft/shared-infra`, once it pins a release that carries this, the repository
secret `ANSIBLE_HOST_CHECK_KEYS` is passed as `ssh_host_check_keys` by both
`ansible-delivery.yml` and `ansible-drift-check.yml`, and the secret
`SSH_HOST_APPLY_KEYS` of its `ansible-hosts` environment is read by the apply job
under the name `ssh_host_apply_keys`; `ansible-delivery.yml` also passes it
explicitly, as `ssh_host_apply_keys: ${{ secrets.SSH_HOST_APPLY_KEYS }}`. Its shared `ANSIBLE_CHECK_KEY` and
`SSH_APPLY_KEY` stay for every host that has no entry.

#### Pushed hosts

A host can be one that never opens a connection of its own, so it cannot fetch a
commit. For such a host the runner does the opposite of a pull: it connects to the
host and sends the commit. This is the push route, and it is off unless the caller
passes the `ssh_push_hosts` secret. With the secret empty (the default) and
`push-playbook` and `push-dry-run-stub` unset, every job renders and runs what it
ran before: no step of the push route runs, no extra argument reaches `ssh`, and a
pulled host's call is byte for byte the call it was.

The owner's ruling is that CI pushes the build to such a host through the edge
host. The receiver on the host is built in `branchLeft/shared-infra`; this workflow
is the sender, and the two share the contract below.

**The contract with the receiver.** For each push host the runner connects through
the jump host (`ssh_jump_host` and `ssh_jump_key`, both required) with the key of
that job: the check key in the plan job and the drift check, the apply key in the
apply job. The remote command is exactly `<mode> <commit> <playbook>`, where
`<mode>` is `check` for the plan and the drift check and `apply` for the apply,
`<commit>` is the 40-digit commit id and `<playbook>` is the `push-playbook` input.
A git bundle of the checked-out commit (`git bundle create FILE HEAD
refs/remotes/origin/main`, with the whole history) is the standard input. The host fetches nothing and no fetch or pull
command is ever sent.

**A delivery.** When the `ssh_push_delivery` secret is set, the apply job (never
the plan or the drift check) puts it on standard input in front of the bundle: the
line `# branchleft delivery v1 <push-delivery-name> <length>`, the value, a line
end, then the bundle. It is 1 to 4096 printable ASCII characters with no space.
It is written by the shell's own `printf`, so it is in no argument list and no file
on the runner. A receiver that does not know the line refuses the whole upload, so
update the host before setting the secret.

The receiver answers with one summary line on standard
output, with the same fields as the pull trigger's line and the same exit statuses:

```text
push-receiver verdict=V exit=N reason=R mode=M commit=SHA playbook=P changed=C [floor=F] [health=H count=K]
```

The two last fields are optional; see "The health field of a reply line".

**How a pushed host is chosen and held to the plan.**

- `ssh_push_hosts` is a subset of `ssh_hosts`: one `user@host` per line, each also a
  line of `ssh_hosts`, none twice. The `ssh_hosts` list, its digest and the
  `ssh_known_hosts` lines are the ones a pull-only caller has. A push host that is
  not in `ssh_hosts`, a duplicate or an empty list fails the plan before any host is
  contacted.
- It is a secret, not an input, so the job log masks the names: a host name in a
  public caller's `with:` would publish it.
- `push-playbook` is one relative path for all push hosts: letters, digits, dot,
  underscore, dash and slash, starting with a letter, digit or underscore, with no
  `..`. It goes into the command sent to the host, so the apply job checks it again
  with the same expression. Set with no push list, it is ignored.
- The plan publishes `push_hosts_digest`, the SHA-256 of the validated push list.
  The apply job recomputes it from the same secret and refuses any difference: a
  push list the plan did not have, a plan list this run lacks, or another list. The
  digest is empty when the plan had no push list.
- Only a public repository is pushed from. A bundle carries the whole history of the
  repository to the host, and PRIN-1 makes public the default, so the plan, the
  drift check and the apply job refuse when `github.event.repository.private` is
  anything but `false`, an absent value included. The refusal is lifted by changing
  the code, not by an input.

**How the bundle is made.** The plan job, the drift job and the apply job each check
the caller's repository out with `fetch-depth: 0` and no credential kept, but only
when the push list is not empty (a step cannot read a secret in its condition, so a
first step reads it and says so in an output). The bundle is made once, before any
host is asked, from that checkout, after the step has checked that the repository is
not shallow and that `HEAD` is the commit being delivered. The same file is read from
its start for each push host, and again for the apply job's second run, so each call
gets the whole bundle. The apply job cannot call the action, so it holds a copy of
the snippet; a test holds the two equal.

**The release tags in the bundle.** A host that the receiver tells to require a
release tag (`require_release_tag`, shared-infra `docs/pull-signer-trust.md`, T8)
applies a commit only if an annotated tag `release/YYYYMMDD.N` that names it is
signed by a release key, and it reads that tag from the bundle, with no route to
GitHub. So the bundle is made with `HEAD` and every ref under `refs/tags/release/`
that is an annotated tag whose own `object` line is the commit being delivered and
whose `type` is `commit`. A lightweight tag, a tag of a tag, a tag on another commit
and a tag outside `release/` are left out. The sender judges no signature, name or
count: the receiver does, and refuses with `release-tag-missing` when no tag it
accepts is there. With no such tag the bundle is the commit and the tip of main (below),
so a host that does not require a tag is unaffected. The tag must already be in the
checkout (`fetch-depth: 0` fetches every tag), so a release is signed and pushed
before the delivery that is to carry it. The tag trigger of the delivery, the
release keys and the flag on a host are separate items; until the owner has signed a
release, nothing sets the flag.

**The tip of main in the bundle.** A pushed host has no route to GitHub and so no
main of its own. Its receiver (shared-infra `pull_trigger.py`, `require_ancestor_of_main`)
unpacks `refs/remotes/origin/main` from the bundle and refuses a commit that is not an
ancestor of it, and a bundle that carries none, as `not-on-main`, before it reads the
signature. So the bundle is always made with `HEAD` and `refs/remotes/origin/main`, the
tip of main as the full-history checkout (`fetch-depth: 0`) knows it. A checkout with no
such ref is refused before any host is asked, because the receiver would refuse the
commit. The sender does not judge the ancestry: the receiver does. A receiver from before
this ref was read ignores it, so a host that has not been updated is unaffected. This is
sent on every push, the plan, the drift check and both apply runs, so the apply's
second pass of the same commit is not refused for want of it.

**How a pushed host's answer is judged.** Each host is judged by its route and by the
one line its route speaks. A push host is accepted only with the `push-receiver`
line, whose `mode` is the one asked for; a `pull-trigger` line from a push host is
no answer. A pull host is accepted only with the `pull-trigger` line; a
`push-receiver` line from a pull host is no answer. The exit status, the commit, the
secret scan and the withholding of a diff are the same code for both routes.

**How a caller passes it.**

```yaml
    with:
      push-playbook: ansible/playbooks/pushed.yml
    secrets:
      ssh_hosts: ${{ secrets.ANSIBLE_HOSTS }}
      ssh_push_hosts: ${{ secrets.ANSIBLE_PUSH_HOSTS }}
      ssh_jump_host: ${{ secrets.ANSIBLE_JUMP_HOST }}
      ssh_jump_key: ${{ secrets.ANSIBLE_JUMP_KEY }}
```

Named limits of the push route:

- **ANS-17 does not yet approve it.** The standard says pushing from a CI runner
  was the alternative the owner did not choose. The owner's ruling above postdates
  it, and the amendment to the standard is tracked with the receiver. Nothing has
  run against a real host.
- **The bundle has no size limit.** The host call's timeout bounds it. A repository
  with a large history makes a large bundle on every call.
- **One playbook for all push hosts.** A second playbook for a second host is a
  second use of the workflow.
- **The receiver is trusted to take the commit from the command and the history from
  the bundle.** The sender checks that the bundle's `HEAD` is the commit; the check
  that it is on the host's `main` and not a rollback is the receiver's.
- **The judge does not require the echoed playbook to equal the one sent.** The line
  allows any playbook label and the receiver prints its own.
- **The dry run drives a stand-in.** The self-test hands a real bundle to
  `stub/push-receiver.sh`, which verifies it with git and answers; it proves the
  sender's side only.

#### Concurrency: a newer push never cancels a delivery that has started

Only job-level groups are used. A workflow-level group would queue a newer run
behind an older run that is waiting for approval.

- `discover`, `lint` and each `Molecule: <role>` leg have a group each, without
  cancelling. On a delivery run (a push to the default branch of the
  repository itself) the group name ends in `delivery`, so a check that has
  started runs out, and a busy main still reaches the plan. GitHub keeps one
  running and one pending job per group: a newer push replaces the pending job,
  so only the newest waiting run goes on after the one in flight. Every other
  run (pull request, merge queue, fork) gets a group named for its own run id
  and attempt, so it meets nothing here. A caller that wants an older
  pull-request run cancelled sets a workflow-level group of its own, as
  shared-infra's `ansible.yml` does. The leg's group holds its role name, so the
  legs do not replace one another.
- A run replaced while pending ends red, with the `Ansible checks passed` job
  saying that a job reported `cancelled`. That is deliberate: the run never
  planned or applied. The plan job starts only when `discover` succeeded and
  `lint` and `shard` each succeeded or were skipped.
- `plan` has one group per repository, `ansible-plan-<repository>`, without
  cancelling. A plan that has started runs out. A plan waiting behind it is
  replaced by a newer one, so overlapping plans do not meet the host's lock
  (busy, exit 21). The nightly drift check is in the same group.
- `apply` keeps its own group, per repository and environment, and is never
  cancelled. An apply that is waiting for approval is not replaced: a newer
  apply queues behind it, and the owner approves or rejects the older one first.

Named limits of this: a plan and an apply are in different groups, so a plan can
still meet an apply on the host lock. A nightly drift check that arrives while a
plan runs can replace a plan that is waiting, and a plan can replace a waiting
drift check, which then ends `cancelled`.

#### Setup the owner does once per repository

These are settings and keys, not a script, and the commands belong in the
runbook in `ghost-platform-docs`, not here.

1. A deployment environment with the name the caller passes: required reviewers
   set to the owner, self-review not allowed, and deployment branches limited to
   the default branch. A second environment, the `plan-environment` the caller
   passes, with deployment branches limited to the default branch and no
   required reviewer.
2. The apply key as a secret of the first environment, and the check key, the
   host list and the known-hosts lines as secrets of the plan environment (the
   host list and the known-hosts lines also in the first, which the apply job
   reads). Secrets of an environment are named as the workflow's secret inputs,
   without regard to case (`SSH_HOSTS`, `SSH_KNOWN_HOSTS`, `SSH_CHECK_KEY`).
   For a host that has a key
   pair of its own (see "Per-host keys"), its apply key goes in
   `ssh_host_apply_keys` in the same environment and its check key in
   `ssh_host_check_keys` as a repository secret, built from the key files with the
   `jq -cn` command given there. Have the caller pass every one of these names, for
   example `ssh_host_apply_keys: ${{ secrets.SSH_HOST_APPLY_KEYS }}` in the `secrets:`
   of the `uses:` job: a name the caller does not pass is empty in the job, and for
   a name it passes the environment secret wins.
3. On each host, the `authorized_keys` lines for the two keys, one with
   `--mode check` and one with `--mode apply` in the forced command, restricted
   to the runners' source and with no shell, forwarding or terminal. The line and
   the sudo variant are described in the `pull_trigger` role's README in
   `branchLeft/shared-infra`.
4. The caller workflow above, and the gate job as a required status check.

#### What it assumes of the host (the `pull_trigger` role)

The host side is a separate piece of work and the interface below is read from
the role's README as written for its pull request, not from a release. If that
README changes, so does this list.

- The remote command is the 40-digit commit id and nothing else; the mode is
  fixed by the key's forced command.
- Standard output is one line: `pull-trigger verdict=V exit=N reason=R mode=M
  commit=SHA playbook=P changed=C`, which may end with `health=H count=K` (see "The health field
  of a reply line"). Standard error is the playbook's output,
  with `--diff` in check mode.
- The exit status is 0 (unchanged), 10 (applied), 11 (check mode would change),
  20, 21, 30, 31 or 40 (refused, busy, failed, timed out, error). A second request
  of the same commit exits 0 when the apply left nothing to change.

#### Failure modes

| Seen as | Cause | What to do |
| --- | --- | --- |
| Plan job red, `Plan failed: N of M hosts not clean` first line | A host refused, was busy, failed, timed out, did not answer, or answered with a line this workflow cannot read or for another commit | Read the `::error::host N` line for that host in the job log (it names the kind and the reason), then the row in the job summary. No approval was requested. |
| Plan row says the diff matched a secret pattern | A line of the diff looks like a credential (see "What the scan reads" for the shapes that do not count), or holds the check key | Fix the task with `no_log: true` and `diff: false` (ANS-16). The diff is withheld and the job fails. The log and the summary section "where the withheld output is" name the task each pattern fell under (see "Where a withheld host's bytes are"). |
| Plan row says the diff is too large | More than 300 KB for a host or 900 KB in all | Split the change. The approver must be able to read the whole plan. The same section lists the 15 largest tasks by bytes. |
| Apply job red, reason `rollback` | The host already ran a newer commit on main than the one approved. The failure message names the planned commit, and names the host's last applied commit when the host's one summary line carries the optional `floor=` field. Without that field the message says the floor is in the host's journal, because the host's stderr is withheld from the public log: read it there. | Nothing to do on a linear main: the newer commit includes this one's changes. With a merge commit the floor can be a mainline commit that does not contain a planned side-branch commit, so check before relying on that. If that newer apply failed, fix forward with a new commit, as for any red host. |
| Apply job red, "applied and unhealthy", exit status 12 | A host applied and its reply said `health=red` | Nothing further is done by the workflow. The host is not settled and, with waves, the later waves were not started. Read the host's own journal. |
| Apply job red, "second run" | The apply left something to change, so the role is not idempotent (ANS-11) | Fix the role. The host is already at the applied state. |
| Apply job red on one host | Hosts after it were not touched; hosts before it were applied | Read the host's log, fix forward with a new commit. |
| Gate job red, "expected skipped" | A plan or apply ran in a run that cannot reach a host | A defect in a caller's use of the workflow. |

#### Named limits

- **The host route is not part of this workflow.** The role that installs the
  forced command is a separate pull request. Until it is delivered and a caller
  consumes this workflow, nothing has run against a real host. The first live
  use is a separate piece of work. The self-test runs the plan job with the host
  call stubbed.
- **The approval is GitHub's, and this workflow cannot see whether the
  environment has reviewers.** An environment with no reviewers lets the apply
  run at once. The workflow refuses an empty environment name but cannot read the
  environment's protection with its own token. The setting is checked by the
  ruleset and settings audit (CI-12), not here.
- **Runner addresses are not fixed.** A `from=` restriction on the key can only
  name the networks the runners come from, so it is as wide as GitHub-hosted
  runners unless the caller supplies its own.
- **The diff is public.** The job summary is readable by everyone who can read the
  repository, and the playbook's output reaches it. The scan is a backstop with a
  fixed list of patterns; the control is `no_log` and `diff: false` on a task that
  handles a secret (ANS-16). A pattern hit on a harmless line fails the job until
  the task hides its value, unless the line is one of the shapes listed under
  "What the scan reads".
- **The plan cannot show a change before the merge.** The host takes only a commit
  of its own `main`, so the plan runs after the merge and before the approval,
  which is the order ANS-17 describes. A pull request is checked by lint and
  Molecule only.
- **Check mode has limits (ANS-10).** `has_changes` is the host's count. A role
  whose tasks skip silently in check mode reports fewer changes than an apply
  would make; the standard makes that the role's defect.
- **Tools and collections install from the package index, by hash.**
  `requirements.txt` is a `uv pip compile --universal --generate-hashes` lock, and
  `pip install --require-hashes` refuses a package whose hash it does not list, so
  a caller whose file is unhashed fails at the install (ANS-4). Nothing is fetched
  from Galaxy: the collections come with the `ansible` package in the lock.
  Molecule has two ways to reach Galaxy, and the discover job closes both, with
  the one input named below left open. A
  scenario must set `dependency.enabled: false`. And Molecule's `prerun`, which is
  on by default and which the workflow leaves on because it is what makes a role
  resolve by its full name (with `prerun: false` the converge fails with "role not
  found"), installs from Galaxy every requirements file at six paths under the role
  directory (`requirements.yml`, `roles/`, `collections/`, `tests/`,
  `tests/integration/` and `tests/unit/` `requirements.yml`) and the dependencies
  of a `galaxy.yml`. So each of those requirements files that exists must hold only
  `collections: []`, and no `galaxy.yml` or `galaxy.yaml` may exist anywhere under
  the Ansible directory (wider than the places prerun looks, so that no copy of
  ansible-compat's search rules is needed). The search by name does not see
  through a link, and prerun resolves the role directory and every direct entry of
  it. So the role directory and each direct entry that is a link are refused when
  the link cannot be resolved, when it resolves outside the Ansible directory,
  when it resolves to a file named `galaxy.yml` or `galaxy.yaml`, or when it or its
  parent directory holds either file. Every role directory is also judged by its
  physical path, whether or not it is itself a link, because Molecule runs there:
  one reached through a linked parent directory that leaves the Ansible directory
  is refused. Links deeper in a role are left alone,
  because prerun does not read them and `shared-infra` has legitimate ones there.
  One input is not covered: a role directory whose physical path is directly
  under the Ansible directory (a link inside the tree can put one there), where
  prerun also reads a `galaxy.yml` two levels above it, outside the tree the
  discover job searches. The `requirements.yml` of the Ansible
  directory is held to the same shape, and ansible-lint runs `--offline`. Vendoring
  the packages is not built. A Galaxy route in ansible-compat or Molecule that a
  later release adds is not covered until this list is updated. The lock must pin the tools the
  workflow runs: `ansible`, `ansible-lint`, `molecule` with its Docker plugin,
  `yamllint`, `mypy` and `ruff`.
- **The `requirements.yml` rule is also in `shared-infra`**, in
  `ansible/checks/check_pins.py`, which a reusable workflow cannot import, so the
  rule has two homes and each names the other. Two differences are on purpose: this
  workflow passes an absent `requirements.yml` because it never reads one, and it
  reads only each shard's `molecule/default` scenario, the only one it runs.
- **One step tests a role, and no other step runs Molecule.** By default it is the
  plain `molecule test` and `molecule check` in each role directory; with
  `role-test-command` it is the caller's own entry point and nothing else. Either
  way `ROLE_TEST_RUN_ID` is set to a value unique to the run. A caller whose pull
  request gate runs any other sequence passes that entry point, because two
  entry points let a role pass one and fail the other. A test fails if a second
  Molecule step returns to the job.
- **A duplicate JSON key in the per-host key secrets silently takes the last
  value.** That is how `jq` reads an object, and the steps cannot tell the two
  apart. Build the secret with `jq -cn --rawfile`, as "Per-host keys" shows, and it
  has no duplicate. A key's host must be a line of `ssh_hosts`, but whether the
  host trusts that key is known only to the host: a wrong key is seen as an
  unreachable host in the plan, not before.
- **No change detection.** Every call runs every check; a caller cannot narrow
  it by path without making the gate job unreliable as a required check.
- **A schedule is not part of this workflow.** The nightly drift run of ANS-17 is
  its own workflow, `ansible-drift-check.yml`, below.

`tools/run_workflow_steps.py WORKFLOW JOB --input NAME=VALUE --step "Step name"`
runs the named steps of one job exactly as their `run:` text is written, in order,
under `bash -e`, in the job's default working directory. `--step-input STEP
NAME=VALUE` replaces one input for one step. It understands the expression
`${{ inputs.NAME }}`, and answers `github.token` and `github.repository` with fixed
stand-ins. Any other expression, a step with `uses`, `if`, `shell` or a
`working-directory` of its own, a missing step or input, or an expression in run
text, stops it with exit status 99 before any step runs. Otherwise it stops at the
first failing step and returns that step's status. A step's lines for `GITHUB_PATH`
and `GITHUB_ENV` reach the steps after it.

The self-test is `.github/workflows/ansible-gated-apply-self.yml`. It runs the
workflow over the fixture, and its job `lint-expected-fail` runs the workflow's
own install and ansible-lint steps (taken from the workflow file by
`tools/run_workflow_steps.py`, so the commands have one home) on
`.github/fixtures/ansible-gated-apply/lint-fail/`. It passes only when ansible-lint
fails with the rule, the one-failure summary and the exit status named in that
directory's README. It proves ansible-lint rejects bad input; it does not prove
yamllint, mypy or ruff. The tests of every shell step are
`tools/test_ansible_gated_apply.py`, which run the step text from the workflows and
the `ssh-check-hosts` action under bash with `ssh`, `gh`, `timeout` and `yq`
replaced by stubs (the real `yq` runs in the self-test's own run of the discover
job):

```bash
python3 -m unittest discover -s tools -p 'test_ansible_gated_apply.py' -v
```

### `ansible-drift-check.yml`

The nightly check that each host still matches the commit it was last given
(ANS-17). It asks each host, in check mode, what an apply of the default branch
head would change. It is red when any host would change or cannot say, and it
opens no issue: the red scheduled run is the signal (CI-15). **It applies nothing and cannot:** it holds the check
key only, takes no apply key, and runs in the one deployment environment the
caller names (`environment`, the same as the delivery's `plan-environment`: deployment
branches limited to the default branch, no required reviewer). The check key
is restricted on the host to the forced command in check mode, so even a changed
workflow could not apply with it.

It is one job, which holds no write permission, so no credential in it can write
an issue or anything else:

| Job | Runs when | May do | Holds |
| --- | --- | --- | --- |
| `Check every host for drift (check mode)` | a `schedule` or `workflow_dispatch` run on the default branch of the repository itself, not a fork | the guard, the pin of the shared actions (as in the plan job above), then the `ssh-check-hosts` action with `fail-on-changes` | the check key, the host list and the known-hosts lines; `contents: read` and `actions: read` |

An earlier version had a second job that opened or updated an issue in the calling
repository. It is removed: a workflow never holds `issues: write` (CI-15), and the
red run is the signal. A caller that still grants `issues: write` keeps working,
and should drop the grant.

The guard refuses every other event, a ref that is not the default branch, a fork,
a commit that is not 40 lowercase hex digits and a label that is not a plain word.
It reads `default_branch` and `fork` from the event payload: if a `schedule`
payload ever lacks them, the guard refuses every run, and the first scheduled run
of a caller shows which it is.

#### How a repository calls it

Add one caller, pinned to an exact tag (see Versioning), from a schedule and from
a manual run. The caller grants `contents: read` and `actions: read`.

```yaml
name: ansible-drift

on:
  schedule:
    - cron: '17 2 * * *'
  workflow_dispatch:

permissions:
  contents: read

jobs:
  drift:
    permissions:
      contents: read
      actions: read
    uses: branchLeft/github-workflows/.github/workflows/ansible-drift-check.yml@vX.Y.Z
    with:
      host-label: edge
      environment: ansible-plan
```

| Input | Default | Meaning |
| --- | --- | --- |
| `environment` | required | The deployment environment the check job runs in: letters, digits, dot, underscore and dash, at most 64 characters. It holds the check key, the host list and the known-hosts lines, so they need not be repository secrets. Give it deployment branches limited to the default branch and no required reviewer; use the delivery's `plan-environment`. |
| `host-label` | required | A short name for this set of hosts: letters, digits, dot, underscore and dash, at most 32 characters. It names no issue, since the check opens none. It is not a host name, because the hosts are secrets. |
| `host-timeout-minutes` | 65 | One host call is stopped after this long. A whole number from 1. |
| `push-playbook` | empty | With `ssh_push_hosts`, the playbook a pushed host's receiver is asked to check. See "Pushed hosts" under `ansible-gated-apply.yml`. |
| `ref` | empty | Empty: the hosts are asked about the commit the run is for, the head of the default branch. Otherwise the full commit id (40 lowercase hex digits) they are asked about instead, for a caller whose hosts are held at an earlier commit. The guard reads from GitHub that it is the head of the default branch or one of its ancestors (`ahead` in the comparison of the ref with the head) and refuses any other commit, an id it cannot read and anything that is not an id, before a host is asked. A pushed host's bundle is made from a checkout of that commit. The run still has to be a schedule or a manual run on the default branch. |
| `check-timeout-minutes` | 90 | Bound of the check job, from 10 to 350 (GitHub ends a job at 360). The hosts are asked at once and share this time less five minutes: a call is stopped at the smaller of `host-timeout-minutes` and what is left, and a host is not asked at all when none is left, and is judged `no-answer`. So a run of hung hosts ends red with an outcome; it does not wait for the job bound. |

Three secrets are the same secrets as the plan job's: `ssh_hosts`,
`ssh_known_hosts` and `ssh_check_key`. They are secrets of the `environment`
(named `SSH_HOSTS`, `SSH_KNOWN_HOSTS` and `SSH_CHECK_KEY`), and the caller passes each
name in its `secrets:` (`ssh_hosts: ${{ secrets.SSH_HOSTS }}` and so on), because GitHub
reads an environment secret only for a name the caller passes; none is declared required, and an empty one is refused by the check
(`The ssh_hosts secret lists no host`, `The ssh_check_key secret is empty`,
`The ssh_known_hosts secret is empty`). Two more are optional, both or
neither: `ssh_jump_host` and `ssh_jump_key`, which reach hosts that have no public
address through a gateway host (see "Reaching a private host through a jump host"
under `ssh-check-hosts` below). Three more, all three or none, add a second hop:
`ssh_jump2_host`, `ssh_jump2_key` and `ssh_jump2_hosts` (see "Reaching a host
through two hops" under `ssh-check-hosts` below). A further optional secret, `ssh_push_hosts`, puts a
subset of the hosts on the push route, which sends the commit as a bundle with the
command `check <commit> <playbook>` (see "Pushed hosts" under
`ansible-gated-apply.yml`); it needs `push-playbook` and checks the repository out
with its whole history, only when it is set. One more optional secret,
`ssh_host_check_keys`, gives a host a check key of its own (see "Per-host keys"
under `ansible-gated-apply.yml`); pass the same value the delivery workflow gets,
because a host that trusts only its own key refuses the shared key and the nightly
check would fail for it. There is no apply-key secret (so no `ssh_host_apply_keys`
either) and no dry run.

#### What the scan reads

The scan is one script, `.github/actions/ssh-check-hosts/host_output_scan.py`, which prints the
names of the patterns that matched and the task that failed and never a matched string. The plan
step reads each host's diff through it; the apply job reads the standard error of a host whose
playbook failed through it (see "A failed playbook names its task").

Each host's diff is read for seven patterns before it is shown. Six name a key or
a token by its own form (a private key block, an AWS access key, a GitHub token, a
Slack token, a payment key, a JWT) and read the diff whole. The seventh,
`credential-assignment`, finds a word such as `password`, `secret`, `token`,
`api_key` or `credential` followed by `:` or `=` and a value of four characters or
more. That form also occurs in text that holds no credential, so this pattern reads
a copy of the diff from which four shapes (and the named allowances, below the table)
have first been taken out, lower-cased:

| Shape taken out | Why it is not a credential | Example (synthetic) |
| --- | --- | --- |
| `NOPASSWD:`, after a word or the start of the line | The sudoers tag that lets a command run without a password. It is a permission. | `deploy ALL=(root) NOPASSWD: /usr/local/sbin/example-program` |
| `${NAME}`, `${NAME:?...}` and `$(cat PATH)` | A reference to where a value comes from, not the value. A `${NAME:-...}` or `${NAME:=...}` default and any other `$(...)` are read whole. | `EXAMPLE_TOKEN: ${EXAMPLE_TOKEN:?set it in /etc/example/app.env}` |
| A key that ends in `_file`, `_filename`, `_path` or `_dir` (also after `.` or `-`), with its `:` or `=` and a value that starts with `/` or `~` | The value is a location. | `password_file: /etc/example/db-password` |
| A value that is `true`, `false`, `null` or `none`, followed by `,`, `}`, `]` or the end of the line | A flag. | `"example_password": true,` |

One more thing is taken out of that copy: a **named allowance**. It is a pair of a
file path and one whole line of text, and it is listed in the `allowances` array of
`.github/actions/ssh-check-hosts/action.yml`, which the code owners approve, so a
new entry is a reviewed change to that file and nothing else adds one. A diff line is
blanked in the copy only when all of these hold: the line, after its `+`, `-` or
space and with its outer whitespace trimmed, is exactly the entry's text, in the
case written; and it sits under the diff header (`+++ after: <path>`) of a file
whose path is the entry's path or ends in `/` and the entry's path; and no
`--- before` line has started another file since. A line that adds, drops or
changes anything (another value, another name, a quote, a trailing comment, a
second assignment) is not the entry and is read whole, as is the same line in any
other file. The text shown to the approver is still the diff whole, so the owner
sees the allowed file's diff in full. The line is blanked, not the diff: a
credential anywhere else in the same diff still withholds all of it. A header is
text in the diff, so a file's own content can imitate one; the most that gains is
that the one fixed, public line is not read there. The line is one-line by design:
the scan reads a line at a time, so splitting a name from its value across two lines
is not an accepted way round it (shared-infra's `test_plan_diff_scan.py` fails a
copied file that does).

Current entries:

| File path (ends with) | Line | Why it is not a credential |
| --- | --- | --- |
| `hetzner/provision/branchleft-verify-image` | `export GH_TOKEN=placeholder-not-a-credential` | A fixed placeholder string, not a credential, that `gh` needs set to start when it verifies an attestation offline. The same line is in ghost-platform's `scripts/verify-image-attestation.sh`. |

To add an entry, put a `path|line` item in the array, add a row here, and add the
cases to the tests that show the new line passes in its file and is withheld in any
other file or with anything added.

Only the shape is removed. A credential later on the same line is still read, and
so is a key that only ends like a file key (`token_profile`), a file key whose value
is not a location (`EXAMPLE_TOKEN_FILE=<secret>`), or a value that only starts like
a flag. Prose such as `token: how to use it` still matches, and the
fix for it is to reword the text, as before. The text shown to the approver is the
diff whole, and the log never carries the text that matched. A shape that is not in
the table is still withheld until the task hides it (`no_log: true` and
`diff: false`, ANS-16) or this table gains a row, with a test that shows the row
lets through that shape alone.

#### Where a withheld host's bytes are

A host whose diff is withheld, for a pattern or for size, adds to the job log (lines that start
`host N: withheld,`) and to a job summary section "where the withheld output is":

- up to 15 lines `<bytes> TASK [<role> : <task name>]`, largest first, and one line of the bytes
  that belong to no TASK (the play banner, the recap, a handler's banner);
- for each pattern that matched, a line `<pattern name> in TASK [<role> : <task name>]`, at most 30.

It is built by `host_output_scan.py --report` from numbers, pattern names, fixed phrases and the
text of a `TASK [...]` header line, and from nothing else: no other line, value, path or diff text
is copied. A header counts only as a whole line `TASK [name]` and a run of stars. A name is cut
at 120 characters, and any character outside letters, digits, space and `_ . / : ; , ( ) = -` becomes
`?`. A name that itself reads as a secret is replaced by its number in the output. The scan that
withholds is unchanged and the caps are the same.

#### Which task changed

A host that would change (`kind=drift`) adds lines to the job log, after its `host N: kind=drift`
line, so a drift can be read through the API from the log and not only from the signed-in job summary:

```text
host 3: changed tasks: 1 task(s) with 1 changed result(s)
host 3: changed task: role=host_baseline; task=[Install the unattended upgrades package]; source=ansible/roles/host_baseline/tasks/main.yml:2; results=1
```

`.github/actions/ssh-check-hosts/changed_tasks.py` builds them. It finds the tasks that have a
`changed:` result under their `TASK [role : name]` header in the host's cleaned output, then reads the
role's `tasks/*.yml` from the caller's repository at the commit being checked (the contents API, with
the job's own `github.token`, at most five roles and 40 files each, in two minutes), and prints the
role, the name and the file and line that the repository itself holds. It never prints:

- the name the host rendered (a template can carry an address or a host name), a loop item, a diff
  line, a path built from a variable, or anything a module returned. They are read only to count and
  to look a name up;
- a source name that reads as a secret to the scan above (only its file and line);
- a role directory the repository does not list.

A rendered name is matched to every source name of its role that it equals or whose fixed text fits
it, and each template is shown as `...`. When one source name fits, it is printed. When more than one
fits (a fixed name and a template, or two templates), no name is chosen: the row reads
`task=[one of N source names]` with each file and line, up to three. A task that no source name
matches, or that fits more than three, or whose rendered name is longer than 120 characters, is
`unnamed task in role X`; one that is in no role is `unnamed task outside any role`. At most 10 task
rows are printed, and a last line says how many were not listed. The headline counts the results of
the tasks that have a header; results under no header (a handler) are in their own row.

It fails closed: no `TASK` header in the output, a source that cannot be read, a wrong argument, an
exception or a run that passes 30 seconds prints `host N: changed tasks: not read (K changed
result(s) counted)` and nothing else (K is not given when no changed result was found in the output).
Its failure is ignored by the step, so the verdict, the exit code, the approval digest and the job
summary are those of a run without it. It adds no job summary text.

#### What a red run means, and how to clear it

The job summary names what each host answered, as `host 1`, `host 2` in the order
of the list, and the first line says which kind of red it is. A host that would
change is **drift**; every other red is not drift and says what it is instead.

The job log carries the reason too, so a red run can be read without opening the
summary. The first line reads `N of M hosts not clean (` the count of each kind `)`.
Each host asked then gets one line, clean or not, in the order of the list:

```text
::error::host 2: kind=unreachable; note=the SSH connection failed (exit 255); scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=-
::notice::host 1: kind=ok; note=-; scan-hits=none; diff-bytes=0; running-total=0; limit=none; playbook=ansible/playbooks/web1.yml
```

- `host N` is the label; the host name and address are never printed.
- `diff-bytes` is the byte size of this host's own output (the diff), and `running-total` is the
  running total of the diffs shown so far, this host included when its diff is shown. They are compared
  with the 300000-byte per-host cap and the 900000-byte total cap. `limit` names the
  cap this host's size trips: `none`, `per-host`, `total` or `per-host,total`. A
  host over a cap is withheld as too large, and the numbers are the only thing printed
  about it.
- `kind` is one of `ok` (the host is clean), `unreachable`, `no-answer`, `failed`,
  `refused: <reason>`, `withheld` or `drift`. A call stopped at its limit (exit 124) is `no-answer`,
  and its note says so.
- `note` is the fixed text of the summary row.
- `scan-hits` holds the **names** of the secret patterns the diff matched, or
  `none`. The text that matched, and the diff, are never printed.
- `playbook` is the playbook named by the host's answer line, or `-` when the
  host gave no line this workflow accepts. A clean host names its playbook too,
  because the apply reaches it and a reader of the log (the delivery's approver
  reads the hosts from these lines) must be able to tell it from a host that
  was never named.
- A clean host is a `::notice::` in a plan and in a drift check. A host that
  would change is a `::notice::` in a plan, where it is a result, and an
  `::error::` in a drift check. GitHub shows at most ten annotations a step;
  the log carries every line.

The summary table (label, result, note) is printed to the log as well. The diffs
are in the job summary only.

| First line says | The host answered | Meaning | To clear |
| --- | --- | --- | --- |
| `drift: N changed` | exit 11, `would-change` | Check mode shows a change for the default branch head. Two causes: the host was edited by hand, or a change was merged and its apply has not run (waiting for approval, or failed). The diff is in the summary. | Merged but not applied: approve or re-run the gated apply of that commit. A hand edit: decide whether the apply should overwrite it or the repository should take it, then apply. Then run this workflow by hand and confirm it is green. |
| `refused: busy` | exit 21 | The host was already running a request when the check came. | Usually nothing: the next night asks again. Run the workflow by hand once the other request is done. |
| `refused: not-on-main`, `rollback`, `unsigned`, `bad-signature`, `signer-not-allowed`, `playbook-not-allowed`, `bad-request`, or `other` | exit 20, with that reason | The host refused the commit: it is not on the host's `main` or is older than the last one applied, or it is not signed by an allowed key, or the request was malformed. `other` is a reason this workflow does not know. | Read the host's own log and the `pull_trigger` role's README in `branchLeft/shared-infra`. A retry does not change a refusal. |
| `unreachable` | the SSH call failed (exit 255) | The host is down or unreachable, the key is rejected, or the host key changed. | Check the host and the key's `authorized_keys` line; run the workflow by hand. |
| `no usable answer` | not one summary line for this commit, or no call at all | The host answered with something else, or for another commit or exit status, or the call was stopped at its limit, or the time given to the check was spent before the host was reached (its row says `not asked`). | Read the host's log. If hosts were not asked, an earlier host was slow or hung: clear that one first, and run the workflow by hand. |
| `failed` | exit 30, 31 or 40, or an answer that contradicts itself | The playbook failed, timed out, or the trigger errored. | Read the host's log and fix forward. |
| `diff withheld` | a diff that matched a secret pattern, or was too large to show | The host would change but the diff cannot be shown. The check still counts it as not clean. | Fix the task with `no_log: true` and `diff: false` (ANS-16), or split the change. |
| `Not clean` with several kinds | more than one of the above | Each kind is counted in the first line. | Clear each. |

An outcome that reads `unknown` means the run stopped before it could judge:
the pin failed, the caller did not grant `actions: read`, or the key or the known
hosts were empty. Read the run.

#### Where the signal is

The check opens no issue. A red scheduled run of the caller's workflow is the
signal, and what reads it is a watcher, not a thread in the calling repository.
Nothing is pushed to anyone when a scheduled run fails except GitHub's own email
to the person who last edited the cron line, so a caller's operator needs a
reader of its runs: a check of the latest scheduled run on the default branch.

#### Blind spots and noise

- **Red every night** from the merge of a change until its apply is approved and
  has run. That is the intended signal.
- **No signal when the nightly does not run.** GitHub disables a scheduled
  workflow after 60 days without repository activity. A caller that does not grant
  `actions: read` gets a failed call at startup, with no job.
- **A job that reaches its timeout ends `cancelled`, not `failure`.** Measured on a
  throwaway run of this repository
  ([run 39514617371](https://github.com/branchLeft/github-workflows/actions/runs/39514617371)).
  The hosts are judged inside the job's time (see `check-timeout-minutes`), so a
  timeout is reached only if something outside the host calls hangs. A reader of the
  runs must count `cancelled` as not clean as well as `failure`.
- **A run from another branch stops at the environment.** The drift job's
  environment admits the default branch only, so a manual run from any other branch
  is stopped before the first step. A reader of the runs looks at the default
  branch's scheduled runs only.
- **A busy host is a refusal and is not retried.** The next night asks again.
- **The check sees what check mode sees (ANS-10).** A task that skips silently in
  check mode hides its drift here as it does in the plan.
- **The commit checked is the default branch head the run was started at.** There
  is no refusal for an older head here; the host refuses a commit it should not take.

The tests of every step are the same module as the gated apply's. `tools/sabotage.py`
breaks each control in a copy of the repository, one exact edit at a time, and requires
the test that guards it to go red, after a run of the unedited tree that must be green.
The `Sabotage proof` job of the self-test workflow runs it on every pull request that touches what it tests, so
the log of that job is the recorded red and green of every control. Each case is
one exact edit and the tests (as `Class.method`) that must go red; the
snapshot is regenerated in the copy first, so it cannot stand in for them. An edit
whose text is no longer found fails its case, because the code moved. The cases are
in `tools/sabotage_proof/cases/`, one module per family of controls (the pin, the
apply gate, the jump, the push route, the scan and so on), and `tools/sabotage.py`
is the command line. To add one, put a `Case` in the module of its family, run
`python3 tools/sabotage.py --discover NAME` to see which tests the edit turns red,
and name them. An edit is written without the indentation of the file it breaks:
`indented(text, by)` dedents a triple-quoted block and puts it `by` columns in.
`python3 tools/sabotage.py NAME` runs the cases whose name contains `NAME`, and
`--list` lists them.

### `image-scan.yml`

Scans a container image, named by digest, with Grype over a Syft SBOM, and fails on any
critical or high finding that no valid exemption covers (`SEC-4`, `SEC-7`, `CON-11`).
The threshold is fixed: there is no input for it, for a report-only mode or for the tool
versions. Syft and Grype are installed from pinned releases and checked against a pinned
SHA-256, and run with config files from this repository, so a `.grype.yaml` in the
caller is never read. It uses `actions/checkout` and `actions/upload-artifact` only.
The rules, the exemption file and the limits: [`image-scan.md`](.github/actions/image-scan/image-scan.md).

```yaml
jobs:
  scan:
    needs: publish # pushed the image; its digest output is "sha256:<64 hex>"
    permissions: { contents: read, packages: read }
    uses: branchLeft/github-workflows/.github/workflows/image-scan.yml@v1.0.6
    with: { image: "ghcr.io/branchleft/example@${{ needs.publish.outputs.digest }}" }
```

Put the scan between the push and the attest. The scan reads the pushed digest from the
registry, so it runs after the push. The attest is a job that `needs` the scan, so an image
that fails the scan is never attested. The scan uploads the SBOM as the artifact named by the
`sbom-artifact` output, for the attest job to download.

| Input | Default | Meaning |
| --- | --- | --- |
| `image` | required | `registry/name@sha256:<digest>`. A tag is refused. |
| `exemptions-path` | `.image-scan-exemptions.json` | Exemptions file in the caller's repository. Put `CODEOWNERS` on it. Each entry must name its `image`. |
| `platform` | empty | Platform of a multi-platform image to scan (`linux/arm64`). Empty scans the runner's own. |
| `allow-empty-sbom` | `false` | Let an image with no packages pass with a warning. Off, an empty SBOM fails. |

| Output | Meaning |
| --- | --- |
| `verdict` | `PASS` or `BLOCK`. Unset if the job did not finish: read that as `BLOCK`. |
| `blocking`, `critical`, `high` | Counts. `blocking` is net of exemptions. |
| `sbom-artifact` | Name of the uploaded artifact: SBOMs (Syft JSON and SPDX JSON), Grype report, findings. It is `image-scan-<12 hex of the digest>-<platform>`, so a call per platform of one digest does not collide. |

The caller's job must grant `packages: read` for a ghcr.io image, and the caller must keep
exactly one occurrence of `image-scan.yml@` under `.github/workflows/`, for the same reason as
[the pinning rule](#pinning-and-the-one-thing-that-will-bite-an-adopter).
`image-scan-report.yml` is a manual, report-only run over `report-images.txt` that prints the
counts without failing; it cannot be called from another repository.

### `nightly-image-rescan.yml`

The nightly re-scan of a live image (`SEC-6`). It resolves a tag to the digest it points
at when the job runs, then scans that digest with the same action as `image-scan.yml`,
so the same fixed threshold applies: any critical or high finding no valid exemption
covers fails the run. Exemptions are read from the caller's `.image-scan-exemptions.json`.
**The schedule is the caller's.** This file has `workflow_call` and no other trigger; the
caller owns the cron line and `workflow_dispatch`.

```yaml
on:
  schedule:
    - cron: "17 3 * * *"
  workflow_dispatch:
permissions:
  contents: read
jobs:
  rescan:
    permissions: { contents: read, packages: read }
    uses: branchLeft/github-workflows/.github/workflows/nightly-image-rescan.yml@TAG_OF_THE_RELEASE_THAT_CARRIES_THIS_FILE
    with: { image: "ghcr.io/branchleft/example" }
```

Pin to the first release tag that contains this file; an earlier tag has no such workflow.

| Input | Default | Meaning |
| --- | --- | --- |
| `image` | required | `registry/name`, lower case, no tag or digest. |
| `tag` | `latest` | The tag that points at the live image. Resolved to a digest on each run. |
| `exemptions-path` | `.image-scan-exemptions.json` | As for `image-scan.yml`. Each entry must name its `image`. |
| `platform` | empty | As for `image-scan.yml`. |

Outputs: `verdict`, `blocking` and `image` (the `name@sha256:<digest>` that was scanned).

It does not call `image-scan.yml`, because that workflow reads its pin from the
`image-scan.yml@` line in the caller's workflow files, and a caller of this file has a
`nightly-image-rescan.yml@` line instead. This file resolves its own pin the same way and
runs the same action from that revision. The caller must keep exactly one occurrence of
`nightly-image-rescan.yml@` under `.github/workflows/`.

- **A failed run is the only alert.** It does not file an issue; `SEC-6` also asks for
  one, which is a separate change.
- **No alert when the nightly does not run.** GitHub disables a scheduled workflow after
  60 days without repository activity, as for `ansible-drift-check.yml`.
- A scheduled run starts from the default branch of the caller, so the exemption file it
  reads is the one on that branch.

## Actions

A reusable workflow is a whole job; a composite action is a step inside the
caller's own job, which is what a decision needs when it reads files that only
that job has produced.

### `.github/actions/plan-has-changes`

Decides whether a saved Pulumi plan would change anything, so that an apply job
can skip, and the approval it would have asked for never be requested, when the
answer is no. Fails closed: only a plan that parsed and is wholly unchanged
gives `false`. Rules, limits and rationale:
[`plan-has-changes.md`](.github/actions/plan-has-changes/plan-has-changes.md).
The decision lives here once; a caller holds a `uses:` step and none of its
logic.

**Pin the commit, not the bare tag.** The standards workflow gate (CI-1)
requires every `uses:` that is not a reusable workflow to name a 40-character
commit SHA with a version comment, so the caller pins the commit the tag points
to and says which tag it is. Tags are immutable (see Versioning), so the two
name the same bytes. Read the commit with
`git ls-remote https://github.com/branchLeft/github-workflows 'refs/tags/vX.Y.Z^{}'`
(the `^{}` peels the signed tag to its commit). Dependabot's `github-actions`
ecosystem moves both the SHA and the comment. Nothing greps the caller for the
pin: the action runs its script from `github.action_path`, which is the revision
the caller resolved, so there is no second-pin trap of the kind
`image-scan.yml` has.

**Caller usage** — a step in the plan job, after the two Pulumi previews:

```yaml
jobs:
  plan:
    outputs:
      has_changes: ${{ steps.noop.outputs.has_changes }}
    steps:
      - name: Decide whether the plan changes anything
        id: noop
        if: always()
        uses: branchLeft/github-workflows/.github/actions/plan-has-changes@FULL_COMMIT_SHA # vX.Y.Z
        with:
          preview-json: preview.json
          plan-file: preview-plan.json
          working-directory: infra/hosts

  apply:
    needs: [plan]
    if: needs.plan.outputs.has_changes != 'false'
```

| Input | Default | Meaning |
|---|---|---|
| `preview-json` | required | The `pulumi preview --json` output. |
| `plan-file` | required | The plan saved by `pulumi preview --save-plan`. A missing file reads as `true`. |
| `working-directory` | `.` | Directory both paths are relative to, itself relative to the workspace root. The action does not read your job's `defaults.run.working-directory`: omit this input and the paths are read from the workspace root, so name the directory here. |
| `write-summary` | `true` | Append the headline to the job summary. `false` leaves the summary to the caller. Any other value fails the step. |

| Output | Meaning |
|---|---|
| `has_changes` | `false` only for a plan that parsed and changes nothing, outputs included; `true` otherwise. Unset only if the verdict could not be written, which the apply job's `!= 'false'` reads as "ask". |
| `summary_file` | A file holding the headline and, where the plan was not understood, the line naming what was not. For a caller that combines this verdict with another and writes the one headline itself (`write-summary: 'false'`). |

The apply job must skip only on an explicit `'false'`, as above. `!= 'false'`
is the whole contract: an unset output and every verdict the action could not
establish must still ask. Check that in your own CI with `check-apply-gate`,
below, rather than with a test of your own.

**What it needs, and what it gets.** It needs `python3` on the runner, which
`ubuntu-latest` has. The script reads two JSON files, makes no network call and
needs no secret. But a composite step inherits the calling job's `env:`, and a
plan job's `env:` usually holds the production plan credentials (the state
passphrase, the cloud token, the storage keys). So code from this repo runs with
whatever the plan job has in its environment. Callers can keep credentials off
this step by scoping them with `env:` to the steps that need them (the Pulumi
login and previews), not to the job.

**Reviewing a Dependabot bump of the pin.** The pull request shows a SHA and a
comment changing, not the code that will run with those credentials. Review it
by the diff of this action's directory across the tag range, not by the CI
result:

```bash
git diff vOLD vNEW -- .github/actions/plan-has-changes .github/actions/check-apply-gate
```

(or the same range at
`https://github.com/branchLeft/github-workflows/compare/vOLD...vNEW`). Read
`action.yml` and the script in full; a green check only shows the tests passed.

### `.github/actions/check-apply-gate`

Checks, in the calling repo's own CI, that a workflow keeps the contract above:
each listed apply job needs its plan job and skips only on an explicit
`has_changes != 'false'` (no `||`, no `always()`), and the plan job publishes the
action's verdict, from a step that runs `if: always()` and before the step that
writes the rest of the job summary. It is a separate action, not a mode of
`plan-has-changes`, because it runs in a different job: a credential-free CI job
that has checked the repo out, never the plan job with production credentials in
its environment. It also holds the rule for the saved plan, which can carry
resource inputs and ciphertext: only the step that saves it and the action may
name it, and nothing uploads, prints or globs it. One home for the checks means a
repo calls it and writes no test of these contracts of its own. An optional input,
`required-operands` (one operand per line; fails with `GATE-REQUIRED-OPERAND` when
a listed plan or apply job's `if:` lacks one as a top-level `&&` operand; absent or
empty means no such check), names operands such as the push and main-branch
conditions. It reads only the workflow file it is given; a repo that does not call
it is not checked. Codes, rules and what stays each repo's own:
[`check-apply-gate.md`](.github/actions/check-apply-gate/check-apply-gate.md).

**Run it on `pull_request` and make it a required status check.** The plan jobs
run only on a push to main, so a check wired only to push finds a broken gate
after it has merged.

**Caller usage** — a step in a credential-free job that runs on `pull_request` and
on push to main, after the checkout, pinned as above:

```yaml
  apply-gate:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Checkout
        uses: actions/checkout@FULL_COMMIT_SHA # vX.Y.Z
        with:
          persist-credentials: false

      - name: Check the apply gate
        uses: branchLeft/github-workflows/.github/actions/check-apply-gate@FULL_COMMIT_SHA # vX.Y.Z
        with:
          workflow: .github/workflows/infra-ci.yml
          pairs: |
            plan:apply
          verdict-step: noop
          summary-step: Write the plan to the job summary
          plan-file: preview-plan.json
```

| Input | Default | Meaning |
|---|---|---|
| `workflow` | required | The workflow file, relative to the workspace root. |
| `pairs` | required | Whitespace-separated `PLAN_JOB:APPLY_JOB`, job ids as they are keys under `jobs:`. One workflow with several plan and apply jobs lists them all. |
| `verdict-step` | `noop` | Id of the plan-job step whose `has_changes` the job publishes: the plan-has-changes step, or a step that combines its output with another check. |
| `summary-step` | empty | Name of the step that writes the rest of the job summary. When given, the verdict step must come before it. |
| `plan-file` | required | The path `--save-plan` writes, as the workflow spells it. Only the save step and the plan-has-changes step may name it, and the latter must be given this same path. |
| `save-step` | `Save the update plan for the no-change check` | Name of the plan job's step that saves the plan: `continue-on-error: true`, `--save-plan <plan-file>`, stdout to `/dev/null`. |

It fails the step, with one annotation per finding, and has no outputs.

This repo's `plan-has-changes-self.yml` and `check-apply-gate-self.yml` run both
actions' unit tests and the actions themselves on every pull request that touches them. The
plan-has-changes run checks the job summary through the runner's own per-step
summary files, a directory layout that is the runner's and not a documented
interface: the check fails, rather than passing, if that layout goes.

### `.github/actions/spend-gate`

Decides whether a Pulumi preview could cost money. Reads the same
`pulumi preview --json` file as `plan-has-changes` and says `FREE` only when
every resource that changes is of a type on an explicit free list (Hetzner
networks, subnets, routes, firewalls and their attachments, SSH keys and
placement groups, plus the stack and its providers). Everything else is `PAID`:
servers, volumes, load balancers, IPs and buckets, any unknown type, a preview
that errored, and a preview it cannot read. Rules, the list and its limits:
[`spend-gate.md`](.github/actions/spend-gate/spend-gate.md). No workflow calls it
yet. It loads the preview parser from `plan-has-changes` at the same revision, so
a caller pins this repository once.

| Input | Default | Meaning |
| --- | --- | --- |
| `preview-json` | required | Path to the `pulumi preview --json` output. |
| `working-directory` | `.` | Directory the path is relative to, relative to the workspace root. |

| Output | Meaning |
| --- | --- |
| `verdict` | `FREE` or `PAID`. Unset if the step failed: a caller must read an unset verdict as `PAID`. |
| `reason` | One line saying why, from fixed text and sanitised type names. |

The same line is appended to the job summary. The action gives a verdict only: a
caller must also treat a failed `pulumi preview` step as `PAID`. This repo's
`spend-gate-self.yml` runs the unit tests, which include breaking the free-list
check in a copy and requiring the `PAID` tests to go red, and runs the action over
a `FREE` and a `PAID` fixture on every pull request that touches it.

### `.github/actions/assert-no-hetzner-deletes`

Fails the step if a `pulumi preview --json` plan would destroy or replace a
protected Hetzner resource (servers, networks, subnets, firewalls, primary IPs),
and if the Pulumi program no longer declares the constructors the caller's own
coverage map says it must. It is the one home of the delete guard, so a repository
that applies a Hetzner stack holds a `uses:` step and a small JSON map, and no copy
of the script. Rules, the protected list, the map format and the limits:
[`assert-no-hetzner-deletes.md`](.github/actions/assert-no-hetzner-deletes/assert-no-hetzner-deletes.md).
Pin it by commit, as for `plan-has-changes` above.

Call it in the apply job, after that job's own preview, so the check reads the
state `pulumi up` is about to act on:

```yaml
      - name: Refuse a plan that destroys the estate
        uses: branchLeft/github-workflows/.github/actions/assert-no-hetzner-deletes@FULL_COMMIT_SHA # vX.Y.Z
        with:
          preview-json: preview.json
          program-dir: .
          coverage-map: ../hetzner-delete-coverage.json
          working-directory: infra/hosts
```

| Input | Default | Meaning |
| --- | --- | --- |
| `program-dir` | required | The Pulumi program directory. Its basename must be a key of the coverage map. Always checked. |
| `coverage-map` | required | The caller's own JSON file: an object from a program directory's basename to the non-empty list of constructors that directory must declare. |
| `preview-json` | empty | The `pulumi preview --json` output. Omit it for a run that only checks the coverage and the guard's self-test. |
| `working-directory` | `.` | Directory the three paths are relative to, relative to the workspace root. The action does not read your job's `defaults.run.working-directory`. |

It has no outputs: it fails the step. A plan it refuses is printed in full after
the error. This repo's `assert-no-hetzner-deletes-self.yml` runs the unit tests,
which include breaking each control in a copy and requiring its tests to go red,
and runs the action over a plan with a delete and a plan without one on every pull
request.

### `.github/actions/assert-environment-gated`

Fails the step unless a GitHub environment really gates its deploy job: a
required-reviewers rule, or an enabled `branchleft-reviewer` deployment protection
rule. It reads both endpoints (a custom rule is listed only by the second), and
any read that fails, a body that is not JSON and an error body all fail the step.
It is the one home of the check, so a deploy job holds a `uses:` step and no copy
of the script. What counts as gated and what the action refuses before it makes a
call:
[`assert-environment-gated.md`](.github/actions/assert-environment-gated/assert-environment-gated.md).

Make it the first step of the deploy job, after checkout and before any step that
reads a secret, pinned by commit:

```yaml
      - name: Refuse to apply through an ungated environment
        uses: branchLeft/github-workflows/.github/actions/assert-environment-gated@FULL_COMMIT_SHA # vX.Y.Z
        with:
          environment: production
```

| Input | Default | Meaning |
| --- | --- | --- |
| `environment` | required | The environment the deploy job declares. Letters, digits, dot, underscore and hyphen; it goes into an API path, so anything else fails the step. |
| `github-token` | the run's own token | The token the two reads use. The run's own is enough: pass nothing wider. |
| `repository` | the current repository | `owner/name` whose environment is read. |

It has no outputs: it fails the step. This repo's `assert-environment-gated-self.yml`
runs the unit tests, which include breaking each control in a copy and requiring its
tests to go red, and runs the action against a stub `gh` for a required reviewer, a
reviewer App rule, an ungated environment, unreadable rules and a path as the
environment name.

### `.github/actions/attest-npm-tarball`

Signs one packed `@branchleft` npm tarball with a GitHub artifact attestation (SLSA
build provenance, keyless), then proves it before anything is published: it must
verify for exactly the repository, signer workflow and ref the caller wrote down,
the attested commit must be on `main`, and a wrong signer workflow and a wrong ref
must each be refused for their identity. GitHub Packages is not asked to support
provenance: the attestation is stored by GitHub and keyed by the tarball's
`sha256`, so the registry is unchanged. What each step does and why:
[`attest-npm-tarball.md`](.github/actions/attest-npm-tarball/attest-npm-tarball.md).

Pack once, call the action on that file, then publish that file, pinned by commit:

```yaml
    permissions:
      contents: read
      packages: write
      id-token: write
      attestations: write
    steps:
      # ... checkout, install, build, then `pnpm pack`, with the path and version as step outputs ...
      - name: Attest and verify the tarball
        uses: branchLeft/github-workflows/.github/actions/attest-npm-tarball@FULL_COMMIT_SHA # vX.Y.Z
        with:
          tarball: ${{ steps.pack.outputs.tarball }}
          repo: branchLeft/ghost-platform
          signer-workflow: branchLeft/ghost-platform/.github/workflows/publish-render-core.yml
          ref: refs/tags/render-core-v${{ steps.pack.outputs.version }}
      - name: Publish the attested tarball
        run: pnpm publish "$TARBALL" --no-git-checks
        env:
          TARBALL: ${{ steps.pack.outputs.tarball }}
```

| Input | Default | Meaning |
| --- | --- | --- |
| `tarball` | required | The packed `.tgz`, the same file the publish step publishes. |
| `repo` | required | `owner/name` that owns the signer workflow. A literal: no default. |
| `signer-workflow` | required | `owner/name/.github/workflows/file.yml` expected to sign. A literal: no default. |
| `ref` | required | The exact `refs/tags/...` or `refs/heads/...` the attested run must have. Build it from the packed version, never from `github.ref`: an identity read from the run being checked agrees with itself. |
| `github-token` | the run's own token | The token the lookups use. Pass nothing wider. |
| `attempts`, `pause-seconds` | `5`, `12` | Retries while the attestation reaches the API: waits of 12, 24, 36 and 48 seconds. |

Only the attesting job holds `id-token: write` and `attestations: write`; the action
asks for nothing else and publishes nothing. It reads the program from the sibling
directory `verify-package-attestations`, at the commit the caller pinned, so the
caller needs no checkout of this repository.

**The owner's step.** Merging this change is not enough: a caller pins the SHA of a
tag, and tags here are signed and immutable. After merge, sign and push the next
tag on the merge commit, then each repository's pull request pins that tag's SHA:

```bash
git tag -s v1.2.0 -m "v1.2.0: attest-npm-tarball and verify-package-attestations" <merge commit>
git push origin v1.2.0
```

### `.github/actions/verify-package-attestations`

Fails the step unless every `@branchleft` package locked in the repository's
`pnpm-lock.yaml` and `package-lock.json` files is either listed as published before
attestation began, or has a signed build attestation from the repository, workflow
and ref that a reviewed identity table names for it. For each package it downloads
the tarball, requires its `sha512` to equal the lockfile `integrity`, requires the
`package.json` inside to name the same package and version, runs `gh attestation
verify`, reads the certificate fields of the result again itself, and requires the
attested commit to be on `main`. The table is a literal in the program: the caller
cannot pass one, and nothing is derived from the artifact. Every refusal is
printed; any one fails the step. An unreadable lockfile, a `@branchleft` package
missing from the table, a failed download or lookup, and a directory with no
lockfile all fail it. The rules and the table:
[`verify-package-attestations.md`](.github/actions/verify-package-attestations/verify-package-attestations.md).

```yaml
    permissions:
      contents: read
      packages: read
    steps:
      - name: Checkout
        uses: actions/checkout@FULL_COMMIT_SHA # vX.Y.Z
        with:
          persist-credentials: false
      - name: Verify the signed build proof of our packages
        uses: branchLeft/github-workflows/.github/actions/verify-package-attestations@FULL_COMMIT_SHA # vX.Y.Z
```

| Input | Default | Meaning |
| --- | --- | --- |
| `root` | `.` | The directory scanned, recursively, for lockfiles. `node_modules` and `.git` are skipped. |
| `github-token` | the run's own token | The token the downloads and lookups use. Pass nothing wider. |

**Which versions need a proof.** Each table row has `first_attested` and a list of
`grandfathered` versions. A listed version passes with no download. Any other version
needs a verified attestation, and the failure message says whether the row is `UNSET`,
the version is below the floor and unlisted, or it is at or above the floor. Every
row's floor is `UNSET` until the first release published through an attesting
workflow exists. The list of an `UNSET` row is the exact versions the repositories'
lockfiles pinned before attestation began, and only those pass; every other
version, and every version of a package with an empty list, fails closed. Extending
a list, or setting a floor and listing the earlier versions, is a reviewed change to
the table.

**What is unproven until the first real publish.** These are UNVERIFIED; do not read
them as facts:

- That `pnpm publish ./x.tgz` to GitHub Packages stores the packed bytes unchanged
  and serves them unchanged, so the downloaded `sha512` equals the lockfile
  `integrity`. If the registry repacks, the consumer check refuses every attested
  package, which is the safe direction.
- That an attestation created for a tarball before it is published reaches the
  attestation API, and that a consumer's `GITHUB_TOKEN` can read another
  repository's attestations, compare an attested commit with `main`, and download a
  package from GitHub Packages (with `packages: read` and the package's repository
  access). The publisher side is shown only for a release asset, not an npm tarball.
- That the runner image's `gh` accepts every flag used (`--signer-workflow`,
  `--source-ref`, `--cert-oidc-issuer`, `--predicate-type`,
  `--deny-self-hosted-runners`, `--format json`). They are shown to work with
  `gh` 2.97.0.
- That `curl` does not send the token to the other host a download redirects to.
- That a pinned remote caller can read the sibling directory `../verify-package-attestations`
  from the action's own path.

What is shown: the `--format json` field names the program reads
(`verificationResult.signature.certificate.*` and `verificationResult.statement.*`),
the words `gh` uses for a wrong signer workflow, a wrong ref and an unknown digest,
all from a read-only `gh attestation verify` of an existing attestation of a release
bundle of this organisation, kept without its bundle as
`verify-package-attestations/fixtures/real-gh-verify-output.json`.

This repo's `package-attestations-self.yml` runs both actions' tests, which include
breaking each control in a copy and requiring its tests to go red, and runs the
consumer action over a lockfile with no first-party package, one with a package that
is not in the table, and a directory with no lockfile.

### `.github/actions/check-verify-job-hardened`

Checks, in the calling repo's own CI, that the job which runs
`verify-package-attestations` cannot pass silently. Every job that calls the action
fails the check if it, or any of its steps, sets a `continue-on-error` that is not a
literal `false`; if the job or the verify step has an `if:`; if a job in its `needs`
chain has an `if:` (a skipped needed job skips it); if its `permissions:` are anything
but exactly `contents: read` and `packages: read`; or if the step does not use this
repo's action. A workflow with no such job fails, so removing the job is red. It reads
the workflow with a strict reader and fails on anything it cannot read with certainty
(anchors, merge keys, tabs, a duplicate key, a job or step written as a flow mapping).
It reads only the file it is given; a repo that does not call it is not checked, and
the check binds only once its job is a required status check, which is an owner
action. Codes, rules and what it does not check:
[`check-verify-job-hardened.md`](.github/actions/check-verify-job-hardened/check-verify-job-hardened.md).

**Caller usage** — a step in a job of the repo's own test or lint workflow that runs
on `pull_request` and on push to the default branch, after the checkout, never in the
verify job itself, pinned to the signed tag that first carries it:

```yaml
      - name: Check the verify job cannot pass silently
        uses: branchLeft/github-workflows/.github/actions/check-verify-job-hardened@FULL_COMMIT_SHA # vX.Y.Z
        with:
          workflow: .github/workflows/package-attestations-ci.yml
          job: verify
```

| Input | Default | Meaning |
| --- | --- | --- |
| `workflow` | required | The workflow file, relative to the workspace root. |
| `job` | empty | Whitespace-separated job ids that must exist and call the verify action. Empty requires only that at least one job calls it. |

It fails the step, with one annotation per finding, and has no outputs. This repo's
`check-verify-job-hardened-self.yml` runs its unit tests, which break each control in
a copy and require its tests to go red, and the action itself over passing and
failing callers, on every pull request that touches it.

### `.github/actions/ssh-check-hosts`

Asks each host, through the restricted SSH route, what an apply of one commit
would change, judges the answers, scans each diff for secrets and writes the
result to the job summary. It is the one home of the host check: the plan job of
`ansible-gated-apply.yml` and the job of `ansible-drift-check.yml` both call it,
so the host list is validated, the check key is used and the answers are judged in
one place. It holds the check key and never applies.

It is not for a caller's own workflow. It is loaded by the two workflows above, from
a checkout of this repository at the commit the caller pinned (see "How the plan
job loads the host check"), and it takes the secrets as inputs.

| Input | Default | Meaning |
| --- | --- | --- |
| `hosts` | required | One `user@host` per line, from a secret. Each line is checked against a pattern; a duplicate or more than 50 hosts is refused. |
| `known-hosts` | empty | The known_hosts lines, from a secret. Empty only in a dry run. |
| `check-key` | empty | The private key of the check route, from a secret. Empty only in a dry run, or when `host-check-keys` holds an entry for every host. |
| `host-check-keys` | empty | One JSON object `{"user@host": "<private key text>"}`, from a secret, whose keys are exact lines of `hosts`. A host with an entry is called with that key and no other; every other host keeps `check-key`. See "Per-host keys" under `ansible-gated-apply.yml`. |
| `jump-host` | empty | A `user@host`, in the form `hosts` takes, from a secret. Set, every host is reached through this one host (see "Reaching a private host through a jump host"). Needs `jump-key`: one without the other fails the validate step, naming the one that is missing. Its host-key line goes in `known-hosts`. |
| `jump-key` | empty | The private key for the jump host and nothing else, from a secret. Never the check key or the apply key. |
| `jump2-host` | empty | A `user@host`, from a secret: the second hop, reached through `jump-host`. Needs `jump2-key`, `jump2-hosts`, `jump-host` and `jump-key` (see "Reaching a host through two hops"). Its host-key line goes in `known-hosts`. |
| `jump2-key` | empty | The private key for the second hop and nothing else, from a secret. Never any other key the action holds. |
| `jump2-hosts` | empty | The subset of `hosts`, from a secret, that is reached through both hops. Every other host keeps the one hop. |
| `push-hosts` | empty | A subset of `hosts`, from a secret, that is sent a git bundle of the checked-out commit on standard input with the command `<mode> <commit> <push-playbook>` instead of being asked to fetch it (see "Pushed hosts" under `ansible-gated-apply.yml`). Needs `push-playbook`, `jump-host` and `jump-key`, a checkout of the caller's repository at `sha` with its whole history, and a public repository. Empty puts no host on the push route and ignores the other `push-` inputs. |
| `push-playbook` | empty | With `push-hosts`, a relative path of letters, digits, dot, underscore, dash and slash, with no `..`. |
| `push-dry-run-stub` | empty | With `dry-run` and `push-hosts`, the executable, relative to `working-directory`, that stands in for the receiver. |
| `push-repo-private` | empty | With `push-hosts`, the value of `github.event.repository.private`, passed as it is. Only the exact value `false` passes: an empty or any other value refuses. |
| `sha` | required | The commit to ask about, 40 lowercase hex digits. |
| `dry-run` | `false` | `true` replaces the SSH call with `dry-run-stub`. |
| `dry-run-stub` | empty | With `dry-run`, the executable, relative to `working-directory`, that stands in for a host. |
| `working-directory` | `.` | What `dry-run-stub` is relative to. |
| `host-timeout` | `65` | One host call is stopped after this many minutes. A whole number from 1. |
| `total-timeout` | empty | Empty puts no bound on the hosts together. A whole number of minutes is the time all the calls share: each is stopped at the smaller of `host-timeout` and what is left, and a host reached after the time is spent is not asked and is judged `no-answer`. The caller's job bound must sit above it. The drift workflow passes its job bound less five minutes; the plan job passes nothing. |
| `environment` | empty | The deployment environment named in the plan wording. Not read when `fail-on-changes` is `true`. |
| `fail-on-changes` | `false` | `false` is the plan: a host that would change is a result, and the step fails only for a host that is not clean for another reason (it did not answer, refused, failed or had its diff withheld). `true` is the drift check: any answer that is not clean also fails the step, and the summary names the kind. |
| `skip-failed-hosts` | `false` | `false` keeps the plan all-or-nothing. `true` lets the plan go on without the hosts that failed: every host is judged the same way, the step fails only when no host passed, and `apply-hosts` names the hosts that did. Ignored when `fail-on-changes` is `true`. See "When one host fails its plan" under `ansible-gated-apply.yml`. |
| `only-hosts` | empty | One line of host names, separated by spaces, that picks the hosts `apply-hosts` holds: only the named hosts that are clean or would change (the playbook name, `alpha` for `ansible/playbooks/alpha.yml`). A host that would change and is not named is held back and listed in `unnamed-changing-hosts`. Empty keeps every clean or changing host. Refused with `fail-on-changes`. See "Which hosts the apply covers, and what a run settled" under `ansible-gated-apply.yml`. |
| `previous-task-record` | empty | The path of the task record of the caller's previous run. A host that fails on the task it names for that host is flagged as a repeat. Empty, missing or unreadable flags nothing and is never a failure. |
| `task-record-name` | empty | The name of the run artifact that keeps this run's task record, for the next run to read. Empty keeps none. |
| `roles-dir` | `ansible/roles` | The directory of the caller's repository that holds one directory per role. A host that would change gets log lines naming its changed tasks (see "Which task changed"). Empty turns the naming off and leaves the count. |

| Output | Meaning |
| --- | --- |
| `has-changes` | `false` only when every host answered clean for this commit (with `skip-failed-hosts`, every host that passed); `true` otherwise. |
| `apply-hosts` | The places in the host list, from 1 and separated by a space, of the hosts whose answer was clean or would change. Numbers and not names, because a host name is a secret and a job output that holds one is dropped. |
| `clean-hosts` | The names, separated by a space and sorted, of the hosts whose answer was clean, each the playbook name the host's own answer gave. Empty when none is. No address. |
| `apply-names` | The names, separated by a space and sorted, of the hosts in `apply-hosts`, each the playbook name the host's own answer gave. A name two hosts answered with is left out. No address. |
| `unnamed-changing-hosts` | The names, separated by a space and sorted, of the hosts that would change and that `only-hosts` held back. Empty without `only-hosts`. No address. |
| `failed-hosts` | The number of hosts whose answer was a failure of any kind. Above 0 on a successful step only with `skip-failed-hosts`. |
| `failed-tasks` | One JSON object on one line: a failed host's number in the host list and the note that names the task it failed on, with the repeat flag when it applies. `{}` when no task is known. See "The failed task and the repeat flag". |
| `hosts-digest` | The SHA-256 of the validated host list. The apply job recomputes it from the same secret and refuses a list that differs. |
| `push-hosts-digest` | The SHA-256 of the validated push list, which the apply job recomputes and compares. Empty when `push-hosts` is empty. |
| `outcome` | `ok`, `drift`, `refused`, `unreachable`, `no-answer`, `failed`, `withheld`, or `mixed`. Empty if the step stopped before it could judge. |
| `detail` | The kinds with counts and no host name, as in the first line of the summary. Empty if the step stopped before it could judge. |

How the host's answer is classified (the host exits are those of the `pull_trigger`
role; this workflow believes its summary line only when it names this commit and the
exit status):

| Host exit and verdict | Kind | Plan (`fail-on-changes` false) | Drift check (`true`) |
| --- | --- | --- | --- |
| 0, `unchanged`, `changed=0` | `ok` | clean | green |
| 11, `would-change` | `drift` | a result, `has-changes` is `true`, the apply waits for approval | red |
| 20, `refused`, reason as listed | `refused: <reason>`, or `refused: other` | red | red |
| 21, `busy` | `refused: busy` | red | red |
| 30, 31, 40, or an answer that contradicts itself | `failed` | red | red |
| 255, the SSH call failed | `unreachable` | red | red |
| not one summary line for this commit | `no-answer` | red | red |
| a check reply that carries the `health=` field | `no-answer` | red | red |
| any of the above with a diff that matched a secret pattern or is too large | `withheld` | red | red |

With `skip-failed-hosts` true, every row marked red in the Plan column is a failed host that is left out of
`apply-hosts` instead of failing the step, unless no host passed.

#### Reaching a private host through a jump host

Some hosts have private addresses only, so the runner cannot reach them directly.
With `jump-host` and `jump-key` set, the action opens each connection through the
jump host (OpenSSH `ProxyJump`). With both empty, the default, nothing changes: the
`ssh` call, the files written and every output are what they are without a jump.

- **Both or neither.** `jump-host` without `jump-key` fails the validate step with
  a message that names `jump-key`; `jump-key` without `jump-host` names
  `jump-host`. Neither message holds a value. `jump-host` must be one line of the
  same `user@host` form as a `hosts` line, which is also what keeps anything else
  out of the ssh config file it is written into. With `dry-run`, the same checks
  run, and no key or config file is written and `ssh` is not called.
- **How the jump works.** OpenSSH gives a jump hop none of the options on the
  command line. So the action writes one stanza to a config file under
  `RUNNER_TEMP` and passes it with `-F`: the jump key as its only `IdentityFile`
  with `IdentitiesOnly yes`, `BatchMode yes`, `StrictHostKeyChecking yes`, the same
  `known_hosts` file with `GlobalKnownHostsFile /dev/null`, `ConnectTimeout 30`,
  `ServerAliveInterval 30`, `ForwardAgent no` and `ClearAllForwardings yes`. The
  call to the target keeps every option it has without a jump, `ClearAllForwardings
  yes` included, and adds `-F` and `-o ProxyJump=jump_hop`. The check key is never
  offered to the jump host and the jump key is never offered to a target. The
  jump host's host-key line goes in `known-hosts`, which already holds one line per
  host, and both hops check it strictly. The key file and the config file are
  created private (`umask 077`) and removed on every way out of the step. The jump
  host name stays out of the job log, and a failed jump is the same `unreachable`
  outcome as any dropped connection, with no name in the summary.
- **What the host operator provides on the jump host.** This action does not
  provision it. The operator creates a dedicated account, with no shell, whose
  `authorized_keys` holds the jump key and nothing else, and a key that is used for
  nothing else. The line is restricted to opening a connection to port 22 of the
  named hosts only, one `permitopen` for each:

  ```text
  restrict,port-forwarding,permitopen="HOST_ONE:22",permitopen="HOST_TWO:22",command="/usr/sbin/nologin" ssh-ed25519 AAAA... jump-key
  ```

  `restrict` switches every feature of the key off; `port-forwarding` with the
  `permitopen` options switches back on only a connection to those destinations;
  `command="/usr/sbin/nologin"` makes the key run nothing, whatever it asks for.
  The account's login shell is `/usr/sbin/nologin` as well, and the SSH server
  must allow TCP forwarding for the account (`AllowTcpForwarding`, which is `yes`
  unless the operator changed it). `restrict` alone does not stop a command: a key
  with it, on an account with a login shell, ran `id`. The proof (below) shows
  that the forced command and the login shell each stop a command alone, so a
  mistake in one still leaves the other. A `permitopen` name is matched as
  written, so it names each host exactly as the `hosts` lines spell it: another
  spelling of the same address is refused.

The jump host is one input. It is today a public edge host of the platform, and a
dedicated gateway host can replace it by changing the one input, `jump-host`, and
the one key, `jump-key` (and its host-key line in `known-hosts`), with no change to
the action.

#### Reaching a host through two hops

A host whose only route is a second gateway behind the first is reached by naming
that gateway in `jump2-host` and the hosts behind it in `jump2-hosts`. A listed host
is called through both hops (`-o ProxyJump=jump_hop,jump_hop2`); every other host
is called exactly as it is with one hop, so the second hop widens no existing route.
All of `jump2-host`, `jump2-key` and `jump2-hosts` or none: the validate step
refuses, before any host is contacted and without echoing a value, a partial set, a
second hop without the first, a `jump2-key` equal to `jump-key`, a listed host that
is not a line of `hosts`, a host listed twice, a list that holds the second hop's
own address, and a list with no host in it. A step that reached a listed host with
no second hop configured would fall back to one hop, so the check also refuses that
case before the first connection.

The second stanza is added to the same private config file with its own key file
and the same strict options as the first, so the options of the outer call reach
neither hop and the check key is offered to neither gateway. Each key is offered to
its own hop only, and the second hop's name is replaced in any host text that
reaches the summary, as the first is. The apply step holds the same text, and the
apply guard recomputes the digest of the second-hop list, so a list that was not the
planned one refuses the apply.

- **What the host operator provides on the first hop.** The first hop's
  `authorized_keys` line permits the second gateway's address as one more
  `permitopen`, and nothing else beyond what it already permits:

  ```text
  restrict,port-forwarding,permitopen="GATEWAY_ONE_TARGET:22",permitopen="SECOND_GATEWAY:22",command="/usr/sbin/nologin" ssh-ed25519 AAAA... jump-key
  ```

- **What the host operator provides on the second hop.** The same as for the first:
  a dedicated account with no shell, whose `authorized_keys` holds the second key
  and nothing else, restricted to a connection to port 22 of the listed hosts only.

The real-sshd proof (`tools/ssh_jump_proof.py`) adds a second gateway and an inner
host on two more loopback addresses: the listed host answers through both hops,
the second key opens only its listed destinations, each key is refused by the
other's server, and with the second hop dropped the listed host is not reached.

The self-test is `.github/workflows/ssh-check-hosts-self.yml`: it runs the action on a
real runner against the stand-in host in the fixture, with `fail-on-changes` both
ways, on every pull request that touches it.

The jump is proved on real SSH servers by `.github/workflows/ssh-jump-self.yml`, on
every pull request and push to main that touches it. It runs `tools/ssh_jump_proof.py`, which starts a
gateway and a target `sshd` on two loopback addresses, each on port 22 with
throwaway keys and accounts that it removes at its end, and runs the `validate`,
`check` and `report` steps of this action as they are written, with the real `ssh`.
It prints each observation and asserts that:

- with the jump set, the outer `ssh` runs with `ClearAllForwardings=yes`, the
  gateway carries one connection, to the target on port 22, and the report step
  reads the answer as a normal result;
- the gateway is offered the jump key and accepts only it, the target is offered
  the check key and accepts only it, and each key is refused by the other server;
- the jump key, restricted as above, opens its one destination (the target's banner
  arrives) and is refused with `administratively prohibited` for the same host on
  another port, another host, the gateway itself and two other spellings of the
  target's address;
- the jump key runs no command and gets no shell on the gateway (a marker file is
  not made), against a control account that has a login shell and no forced
  command, where the same command does run;
- a different host key for the gateway, no line for the gateway, and a different
  host key for the target each end in `unreachable`, and the target accepts no key.

It cannot show which route a connection took by its source address, because on
loopback both routes give the same one; the gateway's log of the forward, the run
with no jump (which leaves the gateway untouched) and the failed hops (which leave
the target with no connection) carry that proof instead. The unit tests of the proof's
authorized_keys line and log readers run with the rest of
`tools/test_ansible_gated_apply.py`, and `tools/sabotage.py` (cases in `tools/sabotage_proof/cases/`) breaks each of them.
