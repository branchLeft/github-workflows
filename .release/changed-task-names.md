---
bump: minor
---
A host that would change now gets log lines naming its changed tasks, each by role and the name and file:line in the caller's own source (ssh-check-hosts, new roles-dir input, default ansible/roles); a rendered name, loop item or diff line is never printed, and any trouble prints the count only. Verdicts, exit codes and the summary are unchanged; ansible-gated-apply.yml and ansible-drift-check.yml gain it through the pin.
