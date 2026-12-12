---
bump: minor
---
check-apply-gate accepts `!failure() && !cancelled()` in an apply's `if:` when the same `if:` requires `needs.<plan>.result == 'success'` and the plan is in `needs`, and now also refuses an upper-case status function and a negated `success()`, which it passed before.
