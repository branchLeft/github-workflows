"""The checks of a merge as of the merge, and whether an environment waits for an approval."""

from __future__ import annotations

from datetime import UTC, datetime

from ledger_model import PullData, at, at_moment, clean, maybe, moment

RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})
RED_STATES = frozenset({"failure", "error"})
UNEXPANDED = "${{"  # a matrix job cancelled before it expanded keeps its name template
UNGATED_RULES = frozenset({"branch_policy", "wait_timer"})  # not an approval gate
EPOCH = datetime.min.replace(tzinfo=UTC)


def judge_checks(pd: PullData, required: frozenset[str] | None) -> tuple[list[str], int, int]:
    """(red, considered, not required) as of the merge. Per check (name and app) the latest
    attempt that started no later than the merge counts, so a later re-run cannot hide it. A
    check unfinished at the merge is red, and so is one that ended failing. With a list of
    required checks only those are judged, and a required check with no run and no status at
    the merge is red. Without a list every check is judged, except a cancelled matrix stub and
    a check unfinished at the merge that had ended `success` by the time of reading."""
    merged = at_moment(pd.pull, "merged_at")
    runs: dict[tuple[str, int | None], tuple[tuple[datetime, int], object]] = {}
    for c in pd.checks:
        key = (at(c, "name", str), maybe(c, "app.id", int))
        rank = (moment(c, "started_at") or EPOCH, at(c, "id", int))
        if rank[0] <= merged and (key not in runs or rank > runs[key][0]):
            runs[key] = (rank, c)
    red: list[str] = []
    for (title, _), (_, c) in runs.items():
        status, result = at(c, "status", str), maybe(c, "conclusion", str)
        done = moment(c, "completed_at")
        if required is not None and title not in required:
            continue
        if status != "completed" or done is None or done > merged:
            if required is not None or not (status == "completed" and result == "success"):
                red.append(f"{title} (pending at merge)")
        elif result in RED_CONCLUSIONS and (
            required is not None or result != "cancelled" or UNEXPANDED not in title
        ):
            red.append(f"{title} ({result})")
    last: dict[str, tuple[tuple[datetime, int], str]] = {}
    failed_later: set[str] = set()
    for s in pd.statuses:
        context, state = at(s, "context", str), at(s, "state", str)
        made, rank2 = at_moment(s, "created_at"), (at_moment(s, "created_at"), at(s, "id", int))
        if made > merged:
            if state in RED_STATES:
                failed_later.add(context)
        elif context not in last or rank2 > last[context][0]:
            last[context] = (rank2, state)
    contexts = set(last) | failed_later
    judged = contexts if required is None else contexts & required
    if required is not None:
        missing = required - {title for title, _ in runs} - set(last)
        red += [f"{n} (required check missing)" for n in sorted(missing)]
    red += [f"{c} ({s})" for c, (_, s) in last.items() if c in judged and s != "success"]
    red += [f"{c} (failed after merge)" for c in sorted(failed_later & judged - set(last))]
    not_required = sum(1 for title, _ in runs if required is not None and title not in required)
    return red, len(runs) + len(last), not_required + len(contexts - judged)


def gating(environment: object, custom: object) -> tuple[list[str], bool | None]:
    """Why an environment waits for an approval (no reason: it does not), from BOTH reads: its
    protection rules, and its custom deployment protection rules, which appear only at their
    own endpoint. A rule of a type this tool does not know is read as a gate."""
    reasons: list[str] = []
    for rule in at(environment, "protection_rules", list):
        kind = at(rule, "type", str)
        if kind == "required_reviewers":
            reasons.append("required reviewers")
        elif kind not in UNGATED_RULES:
            reasons.append(f"a rule of type {clean(kind, 40)}")
    customs = at(custom, "custom_deployment_protection_rules", list)
    reasons += ["a custom protection rule" for rule in customs if at(rule, "enabled", bool)]
    return reasons, maybe(environment, "can_admins_bypass", bool)
