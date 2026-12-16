---
bump: patch
---
The check action and the apply workflow now load their SSH keys into a job-scoped agent instead of writing them to the runner's disk; the call and its inputs are unchanged.
