---
bump: minor
---
ansible-gated-apply.yml, ansible-gated-step.yml and the ssh-check-hosts action (so the plan and ansible-drift-check.yml) now accept a host's reply line with an optional last field ` health=green|red|known-red count=N`: without it every verdict, exit status, output and summary is unchanged; green and known-red are applied, red is a new verdict "applied and unhealthy" that ends the host's job and the step with exit status 12, stops the waves after it and is never named settled, and any other form of the field, or the field on a check reply, is refused as a malformed reply is. Only the word and the count are ever printed.
