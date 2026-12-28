---
bump: minor
---
On a delivery that reaches the apply job, the apply job now concludes the run itself, so the `Ansible checks passed` job is skipped and no longer waits for a runner after it. The outputs keep their values. A queued plan is no longer replaced by a drift check or another plan.
