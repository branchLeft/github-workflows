# deploy-order

`deploy-order.py` stops a deploy job that would put back an older commit. A deploy
job can wait for a CI runner, and a newer commit's deploy can finish while it waits;
when the older job then starts, it deploys over the newer one. This action runs as the
first step of the deploy job, inside the job's concurrency group, and fails the job
when a newer commit's run of the same deploy has already begun.

## Calling it

```yaml
permissions:
  actions: read
  contents: read
jobs:
  deploy:
    name: Deploy site
    concurrency: { group: deploy-site, cancel-in-progress: false }
    runs-on: ubuntu-latest
    steps:
      - uses: branchLeft/github-workflows/.github/actions/deploy-order@<pinned tag>
        with:
          job-name: Deploy site
```

`job-name` is the job's displayed `name:`. `workflows` (optional, one file name per
line) lists the other workflow files that deploy the same thing; by default only this
run's own workflow file is read.

A deliberate rollback adds two optional inputs, `commit` and `allow-older-commit`; see
[Going back on purpose](#going-back-on-purpose).

## The rule

1. For each workflow, list its runs on the default branch created from one hour before
   this run's `created_at`, all pages, at most ten. Finished runs count. This run is
   ignored. The hour before exists because a manual dispatch, or a run started a little
   earlier, can sit on a newer commit.
2. For each other run on a different commit, list its jobs (`filter=all`, so earlier
   attempts count). A job matches if its name equals `job-name` or ends with
   ` / <job-name>`. It **began** if it has a runner and is `in_progress`, or is
   `completed` with a conclusion other than `skipped`. A job cancelled before it got a
   runner never began. A job that began and failed still counts: it may have applied
   part of its commit.
3. For a run that began, compare `GITHUB_SHA...<its head sha>`. `ahead` means that
   commit is newer: the step fails and names both commits and the run. `behind` is
   fine. `diverged`, or any other answer, refuses.

Ordering is decided by commit ancestry only, never by run id or time.

## Going back on purpose

There are two ways to deploy an earlier commit on purpose. Neither skips the rule above.

1. **Revert on main.** Revert the bad commit and let the normal deploy run. The revert
   is a newer commit, so nothing here needs a flag.
2. **Dispatch the older commit.** A caller can add a `workflow_dispatch` form with two
   inputs: `commit` (the commit to deploy) and `allow-older-commit` (`true` to allow it).
   A dispatched run's `GITHUB_SHA` is the head of main, and the job checks out `commit`
   instead. Pass both to the action:

   ```yaml
   - uses: branchLeft/github-workflows/.github/actions/deploy-order@<pinned tag>
     with:
       job-name: Deploy site
       commit: ${{ inputs.commit }}
       allow-older-commit: ${{ inputs.allow-older-commit }}
   ```

   - `commit` empty means `GITHUB_SHA`, and the action behaves exactly as above.
   - When `commit` is given it must be a full 40-character lowercase sha, checked before
     it is used in any request; anything else refuses.
   - When `commit` is given the run must be on the default branch. A dispatch from any
     other branch or tag refuses, even with the flag.
   - When it differs from `GITHUB_SHA`, the action compares `<commit>...<GITHUB_SHA>`. Only
     `ahead` goes on: the commit is an earlier commit already on this branch. Any other
     answer, or an unreadable one, refuses, even with the flag. A commit that is not on
     main, diverged or newer, can never be deployed this way.
   - `allow-older-commit` must be exactly `true`. `false` or empty refuses an older commit,
     and the message names the flag. Any other value (`True`, `yes`) refuses.
   - With the flag, the log and the job summary say in one line that an older commit is
     being deployed on purpose, naming both commits.

Rule 1 still applies to both ways. The newer-run check runs first, on `GITHUB_SHA`, and
the flag never skips it. So a rollback that waited for a runner, or is re-run later, is
refused once a newer commit's deploy has begun.

A rollback does not last by itself. The rule orders runs by their own commit, so a deploy
of main's head that is still waiting, or is re-run later, puts the rolled-back change
back. Before a rollback, reject or cancel any waiting deploy; after it, do not re-run one,
and revert the change on main before the next merge deploys it again.

## Failure and retries

- A read that fails is retried, at most three attempts in all, five seconds apart. A
  read that still fails refuses, and the job fails.
- A list that does not end within ten pages refuses rather than deciding on part of it.
- A refusal changes nothing: the job stops before its deploy step.
- A re-run of an old run is refused by the same rule. That is intended.
- To go back to an older commit on purpose, see [Going back on purpose](#going-back-on-purpose).

## Output

On success one line, `deploy-order: read N other run(s) ... none is newer than <sha>`,
goes to the log and the job summary. When an older commit is deployed on purpose, one
more line names both commits before it. The token is sent only in the request header and
is never printed.

## Limits

- It reads only the default branch. A deploy from another branch is not ordered against
  main's runs.
- It cannot see a run that is queued but has not yet got a runner; such a run is not
  yet begun, and if it begins later it runs its own check, which compares against this
  one.
- It relies on the list of workflow files being complete. A deploy workflow missing from
  `workflows` is not read.
