# Changelog

## v1.6.0

### Minor

- pr-hygiene.yml adds the required checks `reviewer-approval` (the reviewer App's approval bound to the head by `commit_id` and a `Reviewed-head:` body line) and `no-inline-markers`, optional inputs for the label list, bot user ids and the owner's numeric account ids, and a quick pass on `merge_group`; a caller adds `pull_request_review` (submitted, dismissed) to its triggers so a late approval re-runs the checks, and the existing `names-issue` and `owner-decision-label` jobs behave as before.

## v1.5.0

### Minor

- ansible-drift-check.yml no longer opens or comments on an issue: the alert job and its issues: write grant are gone, and a red scheduled run is the signal. A caller keeps working unchanged and can drop issues: write; host-label is kept and now names nothing.

### Patch

- Lint and standards cleanup only: the pre-commit set, shared ruff and mypy config and test fixture text changed, and no input, output or behaviour a caller sees changes.
