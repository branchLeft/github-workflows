---
bump: minor
---
When a host's second run changes something, the apply's log and job summary name each changed task by role, task and source line, as the plan does. A caller sees the extra lines; the verdicts, exit codes and outputs are unchanged. The caller needs no new input: `roles-dir` defaults to `ansible/roles`.
