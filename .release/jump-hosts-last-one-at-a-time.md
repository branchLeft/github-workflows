---
bump: minor
---
With `continue-past-failed-apply: false` the jump hosts are applied last, the address of `ssh_jump2_host` before the address of `ssh_jump_host`, and every other host keeps its place in the hosts list, as the true path already orders its waves.
