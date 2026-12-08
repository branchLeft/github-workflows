---
bump: minor
---
pr-hygiene.yml adds the required checks `reviewer-approval` and `no-inline-markers`, optional inputs for the label list, bot user ids and owner accounts, and a quick pass on `merge_group`; a caller adds `pull_request_review` (submitted, dismissed) to its triggers so a late approval re-runs the checks, and the existing `names-issue` and `owner-decision-label` jobs behave as before.
