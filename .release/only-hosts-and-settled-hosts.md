---
bump: minor
---
ansible-gated-apply.yml delivers on a schedule or a manual run of the default branch as it does on a push, takes an optional only-hosts input that narrows the apply to the hosts named (every host that would change is still applied), and returns settled_hosts, the names of the hosts the run left with nothing more to do; ansible-drift-check.yml takes an optional ref input, a commit that must be on the default branch, for the hosts to be asked about; and the record of the previous run is read from any run of the default branch that had a plan. Without those inputs and triggers a caller sees no change.
