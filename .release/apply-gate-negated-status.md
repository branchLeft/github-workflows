---
bump: minor
---
check-apply-gate accepts `!failure() && !cancelled()` in an apply's `if:` beside `needs.<plan>.result == 'success'` with the plan in `needs`; an `if:` that names any status function is then read strictly (every `&&` operand one of a short list of exact shapes), which also refuses an upper-case status function and a negated `success()` that passed before.
