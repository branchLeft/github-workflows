---
bump: minor
---
ansible-gated-apply.yml takes a run-shards-on-delivery input (default true, today's behaviour); false never runs the Molecule shards on a delivery, always runs lint there, and the gate Ansible checks passed expects the shards skipped.
