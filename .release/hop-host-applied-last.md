---
bump: minor
---
ansible-gated-apply.yml with continue-past-failed-apply: true applies the selected hosts in waves: first every host that is not a hop, then the host that is the second hop (ssh_jump2_host), then the host that is the first hop (ssh_jump_host), each wave after the one before has ended and whatever its results; the log gives each wave by count and the per-host table has a Wave column. Without the input nothing changes.
