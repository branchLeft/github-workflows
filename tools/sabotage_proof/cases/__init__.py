"""Every sabotage case, from one module per family of controls."""

from __future__ import annotations

from ..model import Case
from . import (
    action_report,
    agent_keys,
    apply_copy,
    apply_gate,
    apply_task,
    changed_tasks,
    concurrency,
    continue_apply,
    delivery,
    drift_check,
    hop_waves,
    host_keys,
    hosts_at_once,
    jump,
    jump_proof,
    log_line,
    pin,
    push,
    read_health,
    release_trigger,
    rerun_and_gate,
    scan,
    second_hop,
    shards_on_delivery,
    skip_failed_hosts,
    step_split,
    wrapper_tail,
)

CASES: list[Case] = [
    case
    for module in (
        apply_copy,
        delivery,
        drift_check,
        action_report,
        pin,
        apply_gate,
        rerun_and_gate,
        shards_on_delivery,
        jump,
        jump_proof,
        push,
        log_line,
        apply_task,
        second_hop,
        scan,
        concurrency,
        skip_failed_hosts,
        step_split,
        wrapper_tail,
        continue_apply,
        host_keys,
        agent_keys,
        hosts_at_once,
        hop_waves,
        release_trigger,
        changed_tasks,
        read_health,
    )
    for case in module.CASES
]
