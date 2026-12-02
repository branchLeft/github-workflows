#!/usr/bin/env python3
"""Decide whether a Pulumi plan changes anything: only a clean plan is `false`.
The rules and their reasons are in plan-has-changes.md beside this file."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
from typing import Iterator, NamedTuple

ROOT_STACK_TYPE = "pulumi:pulumi:Stack"
STACK_REFERENCE_TYPE = "pulumi:pulumi:StackReference"
SAME = "same"
READ = "read"
MAX_DEPTH = 500

# The keys each level of the two files may carry: those seen in a real plan and
# preview, plus the preview step's own fields. Any other key is a shape change.
PREVIEW_KEYS = frozenset({"config", "steps", "duration", "changeSummary", "diagnostics", "maybeCorrupt"})
PLAN_KEYS = frozenset({"manifest", "config", "resourcePlans"})
STEP_KEYS = frozenset({"op", "urn", "provider", "oldState", "newState", "detailedDiff", "diffReasons", "replaceReasons"})
ENTRY_KEYS = frozenset({"goal", "steps", "state", "seed"})
GOAL_KEYS = frozenset(
    {
        "type",
        "name",
        "custom",
        "inputDiff",
        "outputDiff",
        "parent",
        "protect",
        "provider",
        "propertyDependencies",
        "customTimeouts",
        # Written by Pulumi v3.255.0 and later when a resource has them (the owner's
        # ruling of 26 Oct 2026): each is read for its shape and, where the preview
        # lists the resource, for agreement with it. See plan-has-changes.md.
        "dependencies",
        "ignoreChanges",
        "structuredAliases",
    }
)
# What one entry of a goal's `structuredAliases` may carry: the engine's alias fields, strings and one boolean.
ALIAS_STRING_KEYS = frozenset({"URN", "Name", "Type", "Project", "Stack", "Parent"})
ALIAS_KEYS = ALIAS_STRING_KEYS | {"NoParent"}

# What the new state of a StackReference `read` step may carry: the keys of a real preview of a
# program that holds one (plan-has-changes.md), plus the `outputs` the engine copies in once the
# referenced stack has been read. Anything else is not a read this script understands.
READ_STATE_KEYS = frozenset(
    {"urn", "custom", "id", "type", "inputs", "outputs", "parent", "provider", "external", "sourcePosition", "stackTrace"}
)
# The severities of a diagnostic that is not an error. A preview that failed carries an `error`
# one, and its step list is then incomplete; the others report and change nothing.
QUIET_SEVERITIES = frozenset({"info", "info#err", "warning"})

# A `same` step that carries any of these, non-empty, is not a no-op.
STEP_DIFF_KEYS = ("detailedDiff", "diffReasons", "replaceReasons")
# Every state key is compared exactly, a missing one reading as null, except:
# id and outputs, compared only when both sides hold them (a real new state is
# read before it copies the old ones); sourcePosition and stackTrace, never.
OLD_SIDE_STATE_KEYS = frozenset({"id", "outputs"})
DIAGNOSTIC_STATE_KEYS = frozenset({"sourcePosition", "stackTrace"})
# The engine never emits `same` for these, so any truthy one on either side is a change.
FLAG_STATE_KEYS = ("taint", "pendingReplacement", "delete", "initErrors")
# How a secret shows up: in a plan, an object holding the signature key; in the preview, the placeholder.
SECRET_SIG_KEY = "4dabf18193072939515e22adb298388d"
SECRET_PLACEHOLDER = "[secret]"
# The type tags the engine writes under that same key, and the string a plan holds for an unknown value.
# `_is_secret` accepts every one of them. They are used only to name a value's kind in a detail line.
SPECIAL_VALUE_KINDS = {
    "1b47061264138c4ac30d75fd1eb44270": "secret",
    "c44067f5952c0a294b673a41bacd8c17": "asset",
    "0def7320c3a5731c473e5ecbc4e6cf95": "archive",
    "5cf8f73096256a8f31e1e2dc2d7fe4d5": "resource-reference",
    "d0e6a833031e9bbcd3f4e8bde6ca49a4": "output-value",
}
UNKNOWN_VALUE = "04da6b54-80e4-46f7-96ec-b56ff0331ba9"
TAG_PATTERN = re.compile(r"[0-9a-f]{32}\Z")
# A key or type name is reported in the summary only if it is plain; at most this many are named.
NAME_PATTERN = re.compile(r"[A-Za-z0-9_.:/$-]{1,80}\Z")
MAX_NAMES = 20
# What the output diff and the input diff may carry, with each JSON type.
DIFF_KEYS = {"adds": dict, "updates": dict, "deletes": list}

HEADLINE_NO_CHANGES = "No changes: the apply job is skipped and no approval is requested"
HEADLINE_NOT_UNDERSTOOD = "Plan not understood, treated as changes: approval required"
COUNTED_REASONS = {"steps-changed", "summary-changed", "output-changed"}


class Verdict(NamedTuple):
    has_changes: bool
    count: int
    reason: str
    detail: str = ""


class Urn(NamedTuple):
    stack: str
    project: str
    type: str
    name: str


class Preview(NamedTuple):
    """What a clean preview gives the plan check: its root stack and each listed new state."""

    root: Urn
    new_states: dict[str, dict[str, object]]
    root_outputs: dict[str, object]
    reads: frozenset[str] = frozenset()
    # StackReferences the preview lists as `same` in the clean shape (_is_clean_same_reference).
    same_refs: frozenset[str] = frozenset()


NO_CHANGES = Verdict(False, 0, "no-changes")


class Unclear(Exception):
    """An input is not a shape this script understands. `reason` is its code and
    `detail` names what was not understood (key and type names, never values)."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _require(condition: bool, reason: str, check: str = "") -> None:
    """Raise Unclear unless `condition`. `check` names the check that failed (a label in
    this file, never a value from the input), so the fail-closed log says where it stopped."""
    if not condition:
        raise Unclear(reason, f"check: {check}" if check else "")


def _names(values: set[str]) -> str:
    """Plain, sorted, de-duplicated names for the summary; anything odd is not echoed."""
    unique = sorted({v if NAME_PATTERN.match(v) and "::" not in v else "<odd name>" for v in values})
    shown = unique[:MAX_NAMES]
    more = len(unique) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more else "")


def _as_dict(value: object, reason: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise Unclear(reason)
    return value


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> object:
    raise ValueError(name)


def _finite(text: str) -> float:
    """A JSON number that overflows to infinity is refused, like `NaN` and `Infinity`."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def _too_deep(doc: object) -> bool:
    """Whether the document nests deeper than MAX_DEPTH, measured without recursion."""
    stack = [(doc, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, (dict, list)):
            if depth > MAX_DEPTH:
                return True
            children = node.values() if isinstance(node, dict) else node
            stack.extend((child, depth + 1) for child in children)
    return False


def _load(path: str, reason: str) -> object:
    """Parse a JSON file, or raise Unclear for every way it can fail."""
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(
                handle, object_pairs_hook=_no_duplicates, parse_constant=_no_constant, parse_float=_finite
            )
    except (OSError, ValueError, RecursionError) as error:
        raise Unclear(reason) from error
    _require(not _too_deep(doc), reason)
    return doc


def _parse_urn(urn: object, reason: str) -> Urn:
    """Split `urn:pulumi:<stack>::<project>::<type>::<name>`; a `::` in the name is refused."""
    _require(isinstance(urn, str), reason)
    parts = str(urn).split("::", 3)
    _require(len(parts) == 4 and parts[0].startswith("urn:pulumi:"), reason)
    _require("::" not in parts[3], reason)
    return Urn(parts[0][len("urn:pulumi:") :], parts[1], parts[2], parts[3])


def _urn_text(urn: Urn) -> str:
    return f"urn:pulumi:{urn.stack}::{urn.project}::{urn.type}::{urn.name}"


def _is_root(urn: Urn) -> bool:
    """The stack's own root: the exact root type, named `<project>-<stack>`."""
    return urn.type == ROOT_STACK_TYPE and urn.name == f"{urn.project}-{urn.stack}"


def _leaf_type(urn: Urn) -> str:
    return urn.type.rsplit("$", 1)[-1]


def _stacks(urns: list[Urn]) -> list[Urn]:
    """Every resource whose own type is the stack type, nested under a parent type or not."""
    return [urn for urn in urns if _leaf_type(urn) == ROOT_STACK_TYPE]


def _has_one_root(urns: list[Urn]) -> bool:
    """Exactly one stack-typed resource, and it is the root: a second one is anomalous."""
    stacks = _stacks(urns)
    return len(stacks) == 1 and _is_root(stacks[0])


def _check_keys(doc: dict[str, object], known: frozenset[str], reason: str, level: str) -> None:
    unknown = set(doc) - known
    if unknown:
        raise Unclear(reason, f"unrecognised {level} key(s): {_names(unknown)}")


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _evidence(value: object) -> bool:
    """Absent, null and empty hold no evidence; non-empty does; any other type is Unclear."""
    if value is None:
        return False
    if isinstance(value, (list, dict)):
        return bool(value)
    raise Unclear("preview-shape")


def _is_secret(value: object) -> bool:
    return isinstance(value, dict) and SECRET_SIG_KEY in value


def _is_unknown(value: object) -> bool:
    return isinstance(value, str) and value == UNKNOWN_VALUE


ABSENT = object()


def _is_empty(value: object) -> bool:
    """A value that says nothing was set: null, an empty string, an empty list or an empty object."""
    return value is None or (isinstance(value, (str, list, dict)) and not value)


def _mismatches(first: object, second: object, secrets: bool = False, grown: bool = False) -> Iterator[tuple[tuple[str, ...], object, object]]:
    """Every place `first` and `second` differ, as (path, first's value, second's value); a side that
    lacks the key or element is `ABSENT`. The one comparison behind `_same_value` and the paths that
    `_output_report` names. JSON equality by type and value: a boolean is never a number, a null never
    an absent key, a key order or a number's spelling never a difference. With `secrets`, a plan secret
    facing a secret or the preview's placeholder is skipped; a secret against a plain value, or a
    placeholder against one, differs. `grown` reads `first` as the preview's new output of an object
    exported whole, `second` as the old one, and skips what the preview cannot know of a resource it
    plans no step for (nothing is applied to it; any real change is its own step, which is counted
    elsewhere): a nested value that is the plan's unknown sentinel, whatever the old side holds, and a
    key the old side holds as an empty value that the new side lacks (the preview omits a null, an
    empty string or an empty list that state stores). A known value that differs, a key only the new
    side holds with a known value, a key the new side lost that was not empty, and an unknown as the
    whole value (path empty) all still differ."""
    pending: list[tuple[tuple[str, ...], object, object]] = [((), first, second)]
    while pending:
        path, a, b = pending.pop()
        if secrets and _is_secret(a) and (b == SECRET_PLACEHOLDER or _is_secret(b)):
            continue
        if grown and path and _is_unknown(a):
            continue
        if isinstance(a, bool) or isinstance(b, bool):
            if not (isinstance(a, bool) and isinstance(b, bool) and a == b):
                yield path, a, b
        elif isinstance(a, dict) and isinstance(b, dict):
            for key in a.keys() | b.keys():
                if key not in b:
                    if not (grown and _is_unknown(a[key])):
                        yield (*path, str(key)), a[key], ABSENT
                elif key not in a:
                    if not (grown and _is_empty(b[key])):
                        yield (*path, str(key)), ABSENT, b[key]
                else:
                    pending.append(((*path, str(key)), a[key], b[key]))
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                yield path, a, b
            else:
                pending.extend(((*path, f"[{i}]"), x, y) for i, (x, y) in enumerate(zip(a, b)))
        elif isinstance(a, (dict, list)) or isinstance(b, (dict, list)) or a != b:
            yield path, a, b


def _same_value(first: object, second: object, secrets: bool = False, grown: bool = False) -> bool:
    """Whether `_mismatches` finds nothing: deep value equality, with `secrets` and `grown` as it says."""
    return next(_mismatches(first, second, secrets, grown), None) is None


def _kind(value: object) -> str:
    """What sort of value this is, never the value: a JSON type, or the engine's special kind."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "unknown" if value == UNKNOWN_VALUE else "secret-placeholder" if value == SECRET_PLACEHOLDER else "string"
    if isinstance(value, dict):
        if SECRET_SIG_KEY not in value:
            return "object"
        tag = value[SECRET_SIG_KEY]
        if isinstance(tag, str) and tag in SPECIAL_VALUE_KINDS:
            return SPECIAL_VALUE_KINDS[tag]
        return f"special-{tag}" if isinstance(tag, str) and TAG_PATTERN.match(tag) else "special-odd"
    return "other"


def _plain(name: str) -> str:
    """A key or type name for a detail line: plain as `_names` requires, or not echoed."""
    return name if NAME_PATTERN.match(name) and "::" not in name else "<odd name>"


def _differing_state_keys(old: dict[str, object], new: dict[str, object]) -> set[str]:
    """The keys on which a `same` step's old and new state disagree."""
    differing = set()
    for key in (old.keys() | new.keys()) - DIAGNOSTIC_STATE_KEYS:
        if key in OLD_SIDE_STATE_KEYS and not (key in old and key in new):
            continue
        if not _same_value(old.get(key), new.get(key)):
            differing.add(key)
    return differing


def _is_provider_type(token: object) -> bool:
    """The engine's IsProviderType: exactly `pulumi:providers:<package>` (reference.go 40-46)."""
    parts = token.split(":") if isinstance(token, str) else []
    return len(parts) == 3 and parts[:2] == ["pulumi", "providers"] and bool(parts[2])


def _lacks_provider(new: dict[str, object]) -> bool:
    """A custom resource that is not itself a provider must carry one (NewSameStep)."""
    return new.get("custom") is True and not _is_provider_type(new.get("type")) and not new.get("provider")


def _state_is_unfit(urn: Urn, state: dict[str, object]) -> bool:
    """A state the engine would not write for a `same` step: `custom` not a boolean, a
    state flag set, or a `type` that is not the URN's own."""
    return (
        not isinstance(state.get("custom"), bool)
        or any(state.get(key) for key in FLAG_STATE_KEYS)
        or ("type" in state and state["type"] != _leaf_type(urn))
    )


def _same_step_differences(urn: Urn, step: dict[str, object]) -> set[str]:
    """What a `same` step carries as its own evidence of a difference: names only, empty if none."""
    _check_keys(step, STEP_KEYS, "preview-shape", "preview step")
    found = {key for key in STEP_DIFF_KEYS if _evidence(step.get(key))}
    old, new = step.get("oldState"), step.get("newState")
    if not (isinstance(old, dict) and isinstance(new, dict)):
        raise Unclear("preview-shape")
    if _state_is_unfit(urn, old) or _state_is_unfit(urn, new):
        found.add("state-unfit")
    if _lacks_provider(new):
        found.add("no-provider")
    found |= _differing_state_keys(old, new)
    return found


def _same_step_differs(urn: Urn, step: dict[str, object]) -> bool:
    """Whether a `same` step carries its own evidence of a difference (the spend gate calls this)."""
    return bool(_same_step_differences(urn, step))


def _is_clean_read(op: str, urn: Urn, step: dict[str, object]) -> bool:
    """Whether a step is the read of a StackReference, which changes nothing.

    A StackReference is read on every run to resolve another stack's outputs: it creates,
    updates and deletes nothing, in this stack or the other. Only that type, and only the
    shape a real preview gives it, counts: any other `read`, or a StackReference step that
    carries a diff, a flag, an odd key or a type that is not its URN's, is a change."""
    if op != READ or urn.type != STACK_REFERENCE_TYPE:
        return False
    _check_keys(step, STEP_KEYS, "preview-shape", "preview step")
    if any(_evidence(step.get(key)) for key in STEP_DIFF_KEYS):
        return False
    new, old = step.get("newState"), step.get("oldState")
    if not isinstance(new, dict) or not (old is None or isinstance(old, dict)):
        return False
    if set(new) - READ_STATE_KEYS or any(new.get(key) for key in FLAG_STATE_KEYS):
        return False
    if new.get("type") != STACK_REFERENCE_TYPE or new.get("custom") is not True or new.get("external") is not True:
        return False
    return old is None or old.get("type") == STACK_REFERENCE_TYPE


def _is_clean_same_reference(urn: Urn, step: dict[str, object]) -> bool:
    """Whether a `same` step is a StackReference that a run already holds, in the shape its read
    gives: the caller has checked that the old and new states agree. The new state holds only the
    read's keys, is a custom StackReference and carries no flag. Not observed in a real run (see
    plan-has-changes.md); anything else is not clean and stays a change."""
    if urn.type != STACK_REFERENCE_TYPE:
        return False
    new = step.get("newState")
    if not isinstance(new, dict) or set(new) - READ_STATE_KEYS or any(new.get(key) for key in FLAG_STATE_KEYS):
        return False
    return new.get("type") == STACK_REFERENCE_TYPE and new.get("custom") is True


def _diagnostics_are_quiet(diagnostics: object) -> bool:
    """Whether the preview's diagnostics are absent or only warnings and notices.

    Called only for a preview that lists no changing step: a failed preview has an `error`
    diagnostic, and that never passes."""
    if diagnostics is None:
        return True
    if not isinstance(diagnostics, list):
        return False
    return all(isinstance(d, dict) and d.get("severity") in QUIET_SEVERITIES and isinstance(d.get("message"), str) for d in diagnostics)


def _check_diagnostics(doc: dict[str, object]) -> None:
    """A preview with no changing step passes only with quiet diagnostics; the detail names severities, never messages."""
    diagnostics = doc.get("diagnostics")
    if _diagnostics_are_quiet(diagnostics):
        return
    found = {str(d["severity"]) for d in diagnostics if isinstance(d, dict) and isinstance(d.get("severity"), str)} if isinstance(diagnostics, list) else set()
    raise Unclear("preview-diagnostics", f"severity: {_names(found)}" if found else "")


def _preview_steps(doc: dict[str, object]) -> list[tuple[str, Urn, dict[str, object]]]:
    steps = doc.get("steps")
    if not isinstance(steps, list) or not steps:
        raise Unclear("preview-shape")
    found = []
    for step in steps:
        entry = _as_dict(step, "preview-shape")
        op = entry.get("op")
        _require(isinstance(op, str), "preview-shape")
        found.append((str(op), _parse_urn(entry.get("urn"), "preview-shape"), entry))
    return found


def _summary_verdict(doc: dict[str, object], same_steps: int, reads: int = 0) -> Verdict | None:
    """The change summary must count nothing but `same` (and no more `read` than the clean reads listed), and at least the `same` steps listed."""
    summary = _as_dict(doc.get("changeSummary"), "preview-shape")
    for value in summary.values():
        _require(_is_count(value), "preview-shape")
    counted = ((k, int(v)) for k, v in summary.items() if k != SAME and isinstance(v, int))
    changed = max((v for k, v in counted if not (k == READ and v <= reads)), default=0)
    if changed:
        return Verdict(True, changed, "summary-changed")
    same_count = summary.get(SAME, 0)
    _require(isinstance(same_count, int) and same_count >= same_steps, "preview-shape")
    return None


def _preview_verdict(path: str) -> tuple[Verdict | None, Preview | None]:
    """(a `true` verdict, None) if the preview JSON shows anything but a clean no-op,
    else (None, what the plan is checked against)."""
    doc = _as_dict(_load(path, "preview-unreadable"), "preview-shape")
    _check_keys(doc, PREVIEW_KEYS, "preview-shape", "preview")
    listed = _preview_steps(doc)
    reads = [(op, urn, entry) for op, urn, entry in listed if _is_clean_read(op, urn, entry)]
    steps = [step for step in listed if step not in reads]
    ops = [op for op, _, _ in steps if op != SAME]
    if ops:
        return Verdict(True, len(ops), "steps-changed", f"step operation(s): {_names(set(ops))}"), None
    # After the op check: a replace lists one URN in several steps, and that is a change.
    _require(len({urn for _, urn, _ in steps}) == len(steps), "preview-shape")
    differences = [(urn, _same_step_differences(urn, step)) for _, urn, step in steps]
    differing = [(urn, found) for urn, found in differences if found]
    if differing:
        keys = set().union(*(found for _, found in differing))
        types = {_leaf_type(urn) for urn, _ in differing}
        detail = f"unchanged-looking step(s) differ on: {_names(keys)}; resource type(s): {_names(types)}"
        return Verdict(True, len(differing), "steps-changed", detail), None
    urns = [urn for _, urn, _ in listed]
    if not _has_one_root(urns):
        return Verdict(True, 0, "no-root-stack"), None
    _require("config" not in doc or isinstance(doc["config"], dict), "preview-shape")
    _require("duration" not in doc or _is_count(doc["duration"]), "preview-shape")
    _check_diagnostics(doc)
    corrupt = doc.get("maybeCorrupt")
    _require(corrupt is None or corrupt is False, "preview-shape")
    states = {str(entry["urn"]): entry["newState"] for _, _, entry in steps}
    root = _stacks(urns)[0]
    root_old = next(entry["oldState"] for _, urn, entry in steps if urn == root)
    outputs = root_old.get("outputs", {})  # type: ignore[union-attr]
    _require(isinstance(outputs, dict), "preview-shape")
    same_refs = frozenset(_urn_text(urn) for op, urn, step in steps if op == SAME and _is_clean_same_reference(urn, step))
    return _summary_verdict(doc, len(steps), len(reads)), Preview(
        root, states, outputs, frozenset(str(entry["urn"]) for _, _, entry in reads), same_refs
    )


def _diff_size(diff: object) -> int:
    """How many keys an adds/updates/deletes diff holds; null or odd types are Unclear."""
    entries = _as_dict(diff, "plan-shape")
    _check_keys(entries, frozenset(DIFF_KEYS), "plan-shape", "diff")
    total = 0
    for key, kind in DIFF_KEYS.items():
        if key in entries:
            value = entries[key]
            _require(isinstance(value, kind), "plan-shape")
            total += len(value)  # type: ignore[arg-type]
    return total


def _planned_steps(entry: dict[str, object], quiet: frozenset[str] = frozenset({SAME})) -> int:
    """How many of an entry's planned steps are not `same` (or another quiet op); absent or empty is Unclear."""
    steps = entry.get("steps")
    _require(isinstance(steps, list) and bool(steps), "plan-shape", "steps")
    _require(all(isinstance(op, str) for op in steps), "plan-shape", "steps")  # type: ignore[union-attr]
    return sum(1 for op in steps if op not in quiet)  # type: ignore[union-attr]


def _parent_is_clean(urn: Urn, goal: dict[str, object], plan_urns: dict[str, object]) -> bool:
    """A goal's parent is another entry of the plan whose type chain builds this URN's type.

    No parent is clean only for a type with no parent in its chain (no `$`)."""
    if "parent" not in goal:
        return "$" not in urn.type
    parent = goal["parent"]
    if not isinstance(parent, str) or parent not in plan_urns:
        return False
    owner = _parse_urn(parent, "plan-shape")
    leaf = _leaf_type(urn)
    expected = leaf if _is_root(owner) else f"{owner.type}${leaf}"
    return (owner.stack, owner.project, expected) == (urn.stack, urn.project, urn.type)


def _goal_fields_are_clean(urn: Urn, goal: dict[str, object], plan_urns: dict[str, object]) -> bool:
    """Every goal field other than the diffs holds the value a clean plan carries, or is absent."""
    return (
        goal.get("type", _leaf_type(urn)) == _leaf_type(urn)
        and goal.get("name", urn.name) == urn.name
        and isinstance(goal.get("custom", False), bool)
        and isinstance(goal.get("protect", False), bool)
        and goal.get("customTimeouts", {}) == {}
        and _provider_is_clean(goal)
        and _property_dependencies_are_clean(goal)
        and _dependencies_are_clean(urn, goal)
        and _ignore_changes_are_clean(goal)
        and _structured_aliases_are_clean(goal)
        and _parent_is_clean(urn, goal, plan_urns)
    )


def _provider_is_clean(goal: dict[str, object]) -> bool:
    return "provider" not in goal or (isinstance(goal["provider"], str) and bool(goal["provider"]))


def _property_dependencies_are_clean(goal: dict[str, object]) -> bool:
    """A map from property name to a list of URN strings, as the real plan writes it."""
    deps = goal.get("propertyDependencies", {})
    if not isinstance(deps, dict):
        return False
    return all(isinstance(v, list) and all(isinstance(u, str) for u in v) for v in deps.values())


def _dependencies_are_clean(urn: Urn, goal: dict[str, object]) -> bool:
    """`dependencies`: a list of URNs of the same stack and project, as the real plan writes it."""
    deps = goal.get("dependencies", [])
    if not isinstance(deps, list):
        return False
    for dep in deps:
        try:
            parsed = _parse_urn(dep, "plan-shape")
        except Unclear:
            return False
        if (parsed.stack, parsed.project) != (urn.stack, urn.project):
            return False
    return True


def _ignore_changes_are_clean(goal: dict[str, object]) -> bool:
    """`ignoreChanges`: a list of property paths, each a non-empty string."""
    paths = goal.get("ignoreChanges", [])
    return isinstance(paths, list) and all(isinstance(path, str) and bool(path) for path in paths)


def _structured_aliases_are_clean(goal: dict[str, object]) -> bool:
    """`structuredAliases`: a list of objects carrying only the engine's alias fields."""
    aliases = goal.get("structuredAliases", [])
    if not isinstance(aliases, list):
        return False
    for alias in aliases:
        if not isinstance(alias, dict) or not set(alias) <= ALIAS_KEYS:
            return False
        if not all(isinstance(alias[key], str) for key in alias.keys() & ALIAS_STRING_KEYS):
            return False
        if not isinstance(alias.get("NoParent", False), bool):
            return False
    return True


def _goal_agrees_with_preview(goal: dict[str, object], state: dict[str, object]) -> bool:
    """Where the preview lists the resource, the goal says what its new state says.

    The preview's old and new state already agree (a `same` step that differs is a
    change), so a goal that matches the new state matches the old one: `protect` and
    `dependencies` are held to the stored values here, which is the owner's
    "unchanged" test for the keys the preview can show."""
    return (
        bool(goal.get("custom", False)) == bool(state.get("custom", False))
        and goal.get("parent") == state.get("parent")
        and goal.get("provider") == state.get("provider")
        and goal.get("protect", False) == bool(state.get("protect", False))
        and _dependency_list(goal.get("dependencies", [])) == _dependency_list(state.get("dependencies"))
    )


def _dependency_list(value: object) -> list[str] | None:
    """A dependency list as a sorted list of strings; absent or null is empty, anything else None."""
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return sorted(value)
    return None


def _note(findings: dict[str, set[str]], label: str, names: set[str]) -> None:
    """Record names for the plan-shape detail; every entry is read before it is raised."""
    if names:
        findings.setdefault(label, set()).update(names)


def _reference_changes(entry: dict[str, object], findings: dict[str, set[str]]) -> tuple[int, int]:
    """(output changes, other changes) for a StackReference the preview lists as a clean read or
    a clean `same`. Its steps may be `same` or `read` and no other. A goal is optional (a read's
    entry has none); where it is present, its diffs must be empty and its keys known."""
    other = _planned_steps(entry, frozenset({SAME, READ}))
    if "goal" not in entry:
        return 0, other
    goal = _as_dict(entry["goal"], "plan-shape")
    _note(findings, "unrecognised goal key(s)", set(goal) - GOAL_KEYS)
    outputs = _diff_size(goal["outputDiff"]) if "outputDiff" in goal else 0
    inputs = _diff_size(goal["inputDiff"]) if "inputDiff" in goal else 0
    return outputs, other + inputs


def _entry_changes(
    urn: Urn, entry: dict[str, object], plan_urns: dict[str, object], preview: Preview, findings: dict[str, set[str]]
) -> tuple[int, int]:
    """(output changes, other changes) for one planned resource."""
    _note(findings, "unrecognised plan entry key(s)", set(entry) - ENTRY_KEYS)
    if _urn_text(urn) in preview.reads or _urn_text(urn) in preview.same_refs:
        # A StackReference the preview lists as clean (a read, or a `same` a run that holds it
        # gives): it has no goal to compare, and a step of it beyond `same` or `read` is a change.
        return _reference_changes(entry, findings)
    other = _planned_steps(entry)
    _require("seed" not in entry or isinstance(entry["seed"], str), "plan-shape", "seed")
    # A null state is an absent one: Go writes a nil outputs map as null (run 46457604126).
    _require(entry.get("state") is None or isinstance(entry["state"], dict), "plan-shape", "state")
    goal = _as_dict(entry.get("goal"), "plan-shape")
    _note(findings, "unrecognised goal key(s)", set(goal) - GOAL_KEYS)
    _require("outputDiff" in goal and "inputDiff" in goal, "plan-shape", "goal-diffs")
    _require(_goal_fields_are_clean(urn, goal, plan_urns), "plan-shape", "goal-fields")
    listed = preview.new_states.get(_urn_text(urn))
    _require(listed is None or _goal_agrees_with_preview(goal, listed), "plan-shape", "goal-agrees-with-preview")
    other += _diff_size(goal["inputDiff"])
    if urn == preview.root:
        return _root_diff_size(goal["outputDiff"], preview.root_outputs), other
    return _diff_size(goal["outputDiff"]), other


def _is_grown_update(key: str, new: object, old_outputs: dict[str, object]) -> bool:
    """An update of a root output that only adds keys of unknown value to the old one: the preview
    cannot know a provider-computed field of an object exported whole (a server's network
    attachment, a primary IP's datacenter), so it adds the key as unknown on every run. Secrets
    are not skipped here: a secret in an update is a change, as it always was."""
    return key in old_outputs and _same_value(new, old_outputs[key], grown=True)


def _root_diff_size(diff: object, old_outputs: dict[str, object]) -> int:
    """`_diff_size` for the root stack: an update that is only unknown added keys is no change.
    Adds and deletes count whole, and so does an update the preview does not hold the old value of."""
    total = _diff_size(diff)
    updates = diff.get("updates", {}) if isinstance(diff, dict) else {}
    ignored = sum(1 for key, value in updates.items() if _is_grown_update(key, value, old_outputs))
    return total - ignored


def _root_diff_keys(diff: object, old_outputs: dict[str, object]) -> set[str]:
    """The names `_root_diff_size` counts: each added, deleted and really updated output of the root."""
    entries = diff if isinstance(diff, dict) else {}
    added, updated, deleted = entries.get("adds", {}), entries.get("updates", {}), entries.get("deletes", [])
    names = {str(key) for key in added} | {str(key) for key in deleted}
    return names | {str(key) for key, value in updated.items() if not _is_grown_update(key, value, old_outputs)}


def _root_output_differences(state: object, old_outputs: dict[str, object]) -> list[str]:
    """Plain keys of the root's plan state that differ from the preview's old outputs, sorted.

    A secret is skipped (ciphertext in the plan, a placeholder in the preview); a key
    on one side only is the output diff's to report; a nested key of unknown value that
    the old output lacks is not a difference (`_same_value`, `grown`)."""
    new_outputs = state if isinstance(state, dict) else {}
    shared = new_outputs.keys() & old_outputs.keys()
    return sorted(
        key for key in shared if not _same_value(new_outputs[key], old_outputs[key], secrets=True, grown=True)
    )


MAX_PATHS = 3


def _path_text(path: tuple[str, ...]) -> str:
    """A path inside an output for a detail line: plain key names and list indexes, dot-joined."""
    text = ""
    for part in path:
        if re.fullmatch(r"\[\d{1,6}\]", part):
            text += part
        else:
            text += ("." if text else "") + _plain(part)
    return text


def _where_differs(new: object, old: object, secrets: bool) -> str:
    """The first places inside a root output where its new value differs from its old one, by path and
    kind, never value. A whole-value difference is already said by the output's own two kinds."""
    found = sorted(
        (_path_text(path), _kind(old_side) if old_side is not ABSENT else "absent", _kind(new_side) if new_side is not ABSENT else "absent")
        for path, new_side, old_side in _mismatches(new, old, secrets=secrets, grown=True)
        if path
    )
    shown = [f"{path} old={before} new={after}" for path, before, after in found[:MAX_PATHS]]
    more = len(found) - len(shown)
    return " at " + ", ".join(shown) + (f", and {more} more" if more else "") if shown else ""


def _output_report(entries: list[tuple[Urn, dict[str, object]]], preview: Preview, state_keys: list[str], state: object) -> str:
    """Where a counted output change sits: for each output the plan reports as changed, the
    resource's type, the diff collection, the key and the kind of its new value (and of the
    preview's old one where the preview holds it). Names and kinds only, never a value. It
    describes the verdict and never decides it; a shape it cannot read reads as no report."""
    lines = []
    try:
        for urn, entry in entries:
            goal = entry.get("goal")
            diff = goal.get("outputDiff") if isinstance(goal, dict) else None
            if not isinstance(diff, dict):
                continue
            old = preview.root_outputs if urn == preview.root else None
            where = _plain(_leaf_type(urn))
            for section in ("adds", "updates"):
                values = diff.get(section)
                for key, value in sorted(values.items()) if isinstance(values, dict) else []:
                    if old is not None and section == "updates" and _is_grown_update(key, value, old):
                        continue
                    seen = "" if old is None else f" old={_kind(old[key]) if key in old else 'absent'}"
                    at = _where_differs(value, old[key], False) if old is not None and key in old else ""
                    lines.append(f"{where} {section} {_plain(str(key))}{seen} new={_kind(value)}{at}")
            deletes = diff.get("deletes")
            lines.extend(f"{where} deletes {_plain(str(key))}" for key in (sorted(deletes) if isinstance(deletes, list) else []))
        new_outputs = state if isinstance(state, dict) else {}
        lines.extend(
            f"{_plain(_leaf_type(preview.root))} state {_plain(key)} old={_kind(preview.root_outputs[key])} new={_kind(new_outputs[key])}"
            f"{_where_differs(new_outputs[key], preview.root_outputs[key], True)}"
            for key in state_keys
        )
    except (TypeError, AttributeError, KeyError):
        return "output report unavailable"
    shown = lines[:MAX_NAMES]
    more = len(lines) - len(shown)
    return "output(s): " + "; ".join(shown) + (f"; and {more} more" if more else "")


def _plan_verdict(path: str, preview: Preview) -> Verdict:
    """The verdict from the update plan, every entry checked, the root stack's included.

    `preview` is the clean preview: the plan must be for the same stack."""
    doc = _as_dict(_load(path, "plan-unreadable"), "plan-shape")
    _check_keys(doc, PLAN_KEYS, "plan-shape", "plan")
    for key in ("manifest", "config"):
        _require(key not in doc or isinstance(doc[key], dict), "plan-shape")
    plans = _as_dict(doc.get("resourcePlans"), "plan-shape")
    _require(bool(plans), "plan-shape")
    entries = [(_parse_urn(key, "plan-shape"), _as_dict(value, "plan-shape")) for key, value in plans.items()]
    urns = [urn for urn, _ in entries]
    _require(_has_one_root(urns), "plan-shape")
    _require(_stacks(urns)[0] == preview.root, "stack-mismatch")
    findings: dict[str, set[str]] = {}
    results = [_entry_changes(urn, entry, plans, preview, findings) for urn, entry in entries]
    if findings:
        raise Unclear("plan-shape", "; ".join(f"{label}: {_names(names)}" for label, names in findings.items()))
    root_entry = plans[_urn_text(preview.root)]
    state_keys = _root_output_differences(root_entry.get("state"), preview.root_outputs)  # type: ignore[attr-defined]
    # The output diff and the plan state both report the root's output: it is one output, counted once.
    counted = _root_diff_keys(root_entry["goal"]["outputDiff"], preview.root_outputs)  # type: ignore[index]
    state_keys = [key for key in state_keys if key not in counted]
    outputs = sum(out for out, _ in results) + len(state_keys)
    other = sum(rest for _, rest in results)
    if outputs:
        report = _output_report(entries, preview, state_keys, root_entry.get("state"))  # type: ignore[attr-defined]
        return Verdict(True, outputs, "output-changed", report)
    if other:
        return Verdict(True, other, "steps-changed")
    return NO_CHANGES


def _same_file(first: str, second: str) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def evaluate(preview_path: str, plan_path: str) -> Verdict:
    """The verdict for a preview JSON file and its saved plan file.

    Fails closed: a shape not understood, or any error, is a `true` with a reason code."""
    try:
        if _same_file(preview_path, plan_path):
            return Verdict(True, 0, "same-file")
        verdict, clean_preview = _preview_verdict(preview_path)
        if verdict is not None:
            return verdict
        _require(clean_preview is not None, "internal-error")
        return _plan_verdict(plan_path, clean_preview)  # type: ignore[arg-type]
    except Unclear as unclear:
        return Verdict(True, 0, unclear.reason, unclear.detail)
    except Exception as error:  # noqa: BLE001 -- every failure must reach the gate
        # The exception's type name only: a message can carry a value from the input.
        return Verdict(True, 0, "internal-error", type(error).__name__)


def headline(verdict: Verdict) -> str:
    """The first line of the plan job's summary."""
    if not verdict.has_changes:
        return HEADLINE_NO_CHANGES
    if verdict.reason in COUNTED_REASONS and verdict.count > 0:
        noun = "change" if verdict.count == 1 else "changes"
        return f"{verdict.count} {noun}: approval required"
    return HEADLINE_NOT_UNDERSTOOD


def reason_line(verdict: Verdict) -> str:
    """The summary's second line: the reason code and what was not understood, or empty."""
    return f"{verdict.reason}: {verdict.detail}\n" if verdict.detail else ""


def _path_problem(flag: str, path: str) -> str | None:
    """Why an output path cannot carry the verdict: blank, or an existing non-regular file."""
    if not path.strip():
        return f"{flag} names no file, so the plan verdict cannot be published"
    if os.path.islink(path) and not os.path.exists(path):
        return f"{flag} is a symlink to a missing target, so the plan verdict cannot be published"
    if os.path.exists(path) and not stat.S_ISREG(os.stat(path).st_mode):
        return f"{flag} is not a regular file, so the plan verdict cannot be published"
    return None


def _output_problem(output: str, summary: str) -> str | None:
    """Why the two output paths cannot be written, or None."""
    problem = _path_problem("--github-output", output) or _path_problem("--github-summary", summary)
    same_name = os.path.realpath(output) == os.path.realpath(summary)
    if problem is None and (same_name or _same_file(output, summary)):
        return "--github-output and --github-summary name the same file, so the verdict would be mangled"
    return problem


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="plan-has-changes.py", description=__doc__.split("\n")[0])
    parser.add_argument("preview_json")
    parser.add_argument("plan_file")
    parser.add_argument("--github-output", required=True, help="append has_changes=<bool> to this file")
    parser.add_argument("--github-summary", required=True, help="append the headline to this file")
    args = parser.parse_args(argv[1:])

    problem = _output_problem(args.github_output, args.github_summary)
    if problem:
        print(f"::error::{problem}")
        return 1

    verdict = evaluate(args.preview_json, args.plan_file)
    text = "true" if verdict.has_changes else "false"
    try:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"has_changes={text}\n")
        with open(args.github_summary, "a", encoding="utf-8") as handle:
            handle.write(f"{headline(verdict)}\n{reason_line(verdict)}\n")
    except OSError as error:
        print(f"::error::cannot write the plan verdict: {type(error).__name__}")
        return 1

    print(f"has_changes={text} reason={verdict.reason} count={verdict.count}")
    if verdict.detail:
        print(reason_line(verdict).strip())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
