---
bump: patch
---
The step workflow now loads its SSH keys into a job-scoped agent instead of writing them to the runner's disk; the call and its inputs are unchanged.
