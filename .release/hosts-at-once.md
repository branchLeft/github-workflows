---
bump: minor
---
ansible-gated-apply.yml, ansible-drift-check.yml and the ssh-check-hosts action ask every selected host at once instead of in turn, print each host's lines as one group, and write a table of start, end, seconds and result for each host to the job summary; the step is red if any host failed, after all have ended. Without continue-past-failed-apply the apply still asks the hosts in turn.
