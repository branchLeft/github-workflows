"""The files a case breaks, and the test module that must go red, as paths from the repository root."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS = "tools/test_ansible_gated_apply.py"
SELF_APPLY = ".github/workflows/ansible-gated-apply-self.yml"

ACTION = ".github/actions/ssh-check-hosts/action.yml"
SCAN = ".github/actions/ssh-check-hosts/host_output_scan.py"
GATED_APPLY = ".github/workflows/ansible-gated-apply.yml"
DRIFT_CHECK = ".github/workflows/ansible-drift-check.yml"
HOST_SELECT = ".github/actions/ssh-check-hosts/host_select.py"
TASK_RECORD = ".github/actions/ssh-check-hosts/ssh_task_record.py"
TASK_RECORD_TESTS = "tools/test_ssh_task_record.py"
HOST_FANOUT_TESTS = "tools/test_host_fanout.py"
CHANGED_TASKS = ".github/actions/ssh-check-hosts/changed_tasks.py"
CHANGED_TASKS_TESTS = "tools/test_changed_tasks.py"
HOST_SELECT_TESTS = "tools/test_host_select.py"
JUMP_PROOF = "tools/ssh_jump_proof.py"
JUMP_SELF_TEST = ".github/workflows/ssh-jump-self.yml"
TAIL = ".github/actions/ssh-check-hosts/host_task_tail.py"
TAIL_TESTS = "tools/test_host_task_tail.py"
