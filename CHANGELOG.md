# Changelog

## v2.9.1

### Patch

- The image scan no longer blocks on an Alpine package finding that has no fix version and is not known to be exploited; it reports it, as it already does for a stated no-fix finding.

## v2.9.0

### Minor

- check-apply-gate: an apply with a status function may name `contains(fromJSON('["push","workflow_dispatch"]'), github.event_name)` in place of the push operand, when `required-operands` lists that exact text.
- deploy-order takes two optional inputs, `commit` and `allow-older-commit` (default `false`), so a deliberate rollback to an earlier commit on the branch can be deployed; a newer begun deploy still refuses it.

### Patch

- ssh-check-hosts: the cumulative diff cap is raised from 900000 to 1000000 bytes, so a release plan of up to that total is shown for approval. The job summary limit of 1000000 bytes still applies to the whole summary.
- The plan's 900000-byte total cap counts only hosts that would change or failed. A clean host's output no longer uses up the total, so a changing host is not withheld for other hosts' unchanged output. Of a clean host's output only its look lines are written to the job summary.

## v2.8.0

### Minor

- On a delivery that reaches the apply job, the apply job now concludes the run itself, so the `Ansible checks passed` job is skipped and no longer waits for a runner after it. The outputs keep their values. A queued plan is no longer replaced by a drift check or another plan.

## v2.7.0

### Minor

- New composite action `.github/actions/deploy-order`: a deploy job, as its first step, fails when a newer commit's run of the same deploy has already begun, so an older commit that waited for a runner cannot deploy over it.
- The spend gate treats a Hetzner reverse DNS record (`hcloud:index/rdns:Rdns`) as a free type, so a preview that changes only reverse DNS reads FREE. A reverse DNS record beside any paid type, or nested under a component, still reads PAID. Hetzner's price list has no entry for reverse DNS.

## v2.6.0

### Minor

- A finding Grype states has no fix, and that no source lists as actively exploited, is reported and no longer blocks an image; every other finding keeps its exemption rule.

## v2.5.0

### Minor

- A host plan can be shown whole up to 350000 bytes (was 300000). A plan whose job summary would pass one step's 1 MiB limit now fails the plan step closed, with no approval asked.
- `assert-no-hetzner-deletes` now reports every plan step kind on a protected type except `same`, `create`, `update`, `read`, `refresh` and `import`; a `discard` step, and any kind the guard does not know, is reported where before it passed.
- The image scan takes an optional `held-by` part in an exemption: a dated waiver for one flaw in one library at one exact version, when an upstream release still ships it although a fix exists. It never covers a critical flaw, and it ends within 30 days. Entries without it behave as before.

## v2.4.0

### Minor

- When a host's second run changes something, the apply's log and job summary name each changed task by role, task and source line, as the plan does. A caller sees the extra lines; the verdicts, exit codes and outputs are unchanged. The caller needs no new input: `roles-dir` defaults to `ansible/roles`.

## v2.3.1

### Patch

- A pin by tag accepts the unsigned tag the release App cuts, when it is that version's release merge on main; a signed tag is accepted as before.

## v2.3.0

### Minor

- The ledger workflow takes a `runs-on` input, a JSON array string of runner labels, defaulting to `["ubuntu-24.04"]`, so a caller can run the job on its own runner; a caller that passes nothing sees no change.

### Patch

- The changed-task log names a role that a playbook gives by path (../roles/x) by its directory, not as not found in the source.

## v2.2.1

### Patch

- A failed host's log now prints the lines of the 'Show the last lines the deploy wrapper printed' task (at most 20, in a group), so a failed apply shows why it failed.
- The output scan of the check action and the apply workflow now also masks and scans the body lines of the jump keys, as it already did for the target key, so a failed playbook or a diff that quotes a jump key line is flagged.

## v2.2.0

### Minor

- The plan-has-changes action now reads a plan whose goal carries an `id` (a non-empty string) or an `additionalSecretOutputs` (a list of non-empty strings) as clean, instead of answering "Plan not understood"; any other shape of either still answers not understood, and the call and its inputs are unchanged.

### Patch

- The check action and the apply workflow now load their SSH keys into a job-scoped agent instead of writing them to the runner's disk; the call and its inputs are unchanged.
- The lint tools CI and pre-commit install are bumped: pre-commit 4.7.0, ruff 0.17.7 and the node eslint 10.17.0. No call changes.
- The output scan of the check action and the apply workflow reads the key lines from a pipe, so no key file is written to the runner; the SSH agent stop step acts only while its socket exists.

## v2.1.1

### Patch

- The step workflow now loads its SSH keys into a job-scoped agent instead of writing them to the runner's disk; the call and its inputs are unchanged.

## v2.1.0

### Minor

- With `continue-past-failed-apply: false` the jump hosts are applied last, the address of `ssh_jump2_host` before the address of `ssh_jump_host`, and every other host keeps its place in the hosts list, as the true path already orders its waves.

## v2.0.0

### Major

- The reusable pr-hygiene.yml is deleted, with its names-issue, owner-decision-label and no-inline-markers checks; a caller on a newer tag must delete its own pr-hygiene call, while a caller pinned to an older tag keeps working.

### Minor

- The nightly ledger reports an agent's merge in a private repository that touched a CODEOWNERS path when no owner approved the merged head before the merge (`unapproved-owner-path`).

## v1.9.0

### Minor

- A host that would change now gets log lines naming its changed tasks, each by role and the name and file:line in the caller's own source (ssh-check-hosts, new roles-dir input, default ansible/roles); a rendered name, loop item or diff line is never printed, and any trouble prints the count only. Verdicts, exit codes and the summary are unchanged; ansible-gated-apply.yml and ansible-drift-check.yml gain it through the pin.
- The ledger reads a deploy workflow's runs when they change, so an approval given days after the run was created is read. When the owner id is named, an owner's own merge, or a push whose commits are all verified, is a note rather than an exception, and the summary's first line counts those notes. A private repository on a free plan without branch rules is a note, and the same answer anywhere else is unreadable. The run lookback defaults to the window when that is longer, and a runs listing that GitHub counts longer than it returns is unreadable.
- ansible-gated-apply.yml, ansible-gated-step.yml and the ssh-check-hosts action (so the plan and ansible-drift-check.yml) now accept a host's reply line with an optional last field ` health=green|red|known-red count=N`: without it every verdict, exit status, output and summary is unchanged; green and known-red are applied, red is a new verdict "applied and unhealthy" that ends the host's job and the step with exit status 12, stops the waves after it and is never named settled, and any other form of the field, or the field on a check reply, is refused as a malformed reply is. Only the word and the count are ever printed. A well-formed reply that says red stops every later wave whatever its exit status and verdict; one the call refuses keeps the status of its refusal and the host is never named settled.

## v1.8.0

### Minor

- check-apply-gate accepts `!failure() && !cancelled()` in an apply's `if:` beside `needs.<plan>.result == 'success'` with the plan in `needs`; an `if:` that names any status function is then read strictly (every `&&` operand one of a short list of exact shapes), which also refuses an upper-case status function and a negated `success()` that passed before.
- pr-hygiene.yml drops the `reviewer-approval` required check (its `pr-hygiene / reviewer-approval` context is no longer produced; CODEOWNERS already covers the review), and its inputs `agent-bot-id`, `reviewer-bot-id` and `dependabot-requires-reviewer` go with it. A caller that still passes one of those three inputs must delete that line. `names-issue`, `owner-decision-label` and `no-inline-markers` are unchanged.
- ansible-gated-apply.yml takes an optional ssh_push_delivery secret and push-delivery-name input: the apply job sends the value to each pushed host on standard input, in front of the bundle.

### Patch

- `attest-npm-tarball` accepts ghost-platform's `ring-controller-bundle.yml`, which it refused for want of an identity row.

## v1.7.0

### Minor

- ansible-gated-apply.yml with continue-past-failed-apply: true applies the selected hosts in waves: first every host that is not a hop, then the host that is the second hop (ssh_jump2_host), then the host that is the first hop (ssh_jump_host), each wave after the one before has ended and whatever its results; the log gives each wave by count and the per-host table has a Wave column. Without the input nothing changes.
- ansible-gated-apply.yml, ansible-drift-check.yml and the ssh-check-hosts action ask every selected host at once instead of in turn, print each host's lines as one group, and write a table of start, end, seconds and result for each host to the job summary; the step is red if any host failed, after all have ended. Without continue-past-failed-apply the apply still asks the hosts in turn.
- New reusable workflow `ledger.yml`: reads each repository's default branch and reports every commit, merge or deployment that left the delivery route, as a job summary and a JSON artifact. The job goes red when there is an exception or an unreadable repository.
- ansible-gated-apply.yml delivers on a schedule or a manual run of the default branch as it does on a push, takes an optional only-hosts input that limits the apply to the named hosts (a host that would change and is not named is held back and listed in the unnamed_changing_hosts output), and returns settled_hosts, the names of the hosts that individually passed and need nothing more at the run's commit (never a host whose apply failed); ansible-drift-check.yml takes an optional ref input, a commit that must be on the default branch, for the hosts to be asked about; and the record of the previous run is read from any run of the default branch that had a plan. A schedule or manual run is a delivery, so run-shards-on-delivery: false keeps its cost down as on a push. Without those inputs and triggers a caller sees no change.
- pr-hygiene.yml: names-issue no longer refuses a caller that passes no `issues_read_token`; it passes when the title or body carries a trailer naming a workspace issue and says "form only: existence not checked (no token)", and a caller that passes the secret still gets the existence check. The README caller example now carries a `push` trigger with the job skipped on it, the form the standards gate for pull request workflows accepts.
- ansible-gated-apply.yml takes a run-shards-on-delivery input (default true, today's behaviour); false never runs the Molecule shards on a delivery, always runs lint there, and the gate Ansible checks passed expects the shards skipped.

## v1.6.0

### Minor

- pr-hygiene.yml adds the required checks `reviewer-approval` (the reviewer App's approval bound to the head by `commit_id` and a `Reviewed-head:` body line) and `no-inline-markers`, optional inputs for the label list, bot user ids and the owner's numeric account ids, and a quick pass on `merge_group`; a caller adds `pull_request_review` (submitted, dismissed) to its triggers so a late approval re-runs the checks, and the existing `names-issue` and `owner-decision-label` jobs behave as before.

## v1.5.0

### Minor

- ansible-drift-check.yml no longer opens or comments on an issue: the alert job and its issues: write grant are gone, and a red scheduled run is the signal. A caller keeps working unchanged and can drop issues: write; host-label is kept and now names nothing.

### Patch

- Lint and standards cleanup only: the pre-commit set, shared ruff and mypy config and test fixture text changed, and no input, output or behaviour a caller sees changes.
