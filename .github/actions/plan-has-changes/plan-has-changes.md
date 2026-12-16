# plan-has-changes

`plan-has-changes.py` decides whether a plan job's Pulumi plan would change
anything. Each plan job publishes the answer as the step output `has_changes`.
Its apply job skips on an explicit `false`, so a no-op plan never reaches the
apply's environment and the owner is not asked to approve it. The first line of
the plan job's summary says which way it went.

## Calling it

Callers use the composite action beside this file, never a copy of the script:
the inputs, outputs and a worked step are in the repo `README.md`. The action
passes the script two paths of its own, so a caller never writes a
`--github-output` or `--github-summary` argument. The action exits with the
script's status, so a verdict that could not be written fails the step and
leaves `has_changes` unset, which a caller's apply job reads as "ask".

## The rule

Only a recognised, clean plan is `false`. Everything else is `true`: a missing
or unparseable file, an unknown shape, an unexpected error. A wrong `true`
costs one approval click. A wrong `false` would silently skip a real change, so
the script is built so that it can only err towards `true`.

The script reads two files from the same plan job:

- `preview.json`, from `pulumi preview --json`. The root stack step is always
  listed here; other unchanged resources are hidden, so a real no-op lists one
  step while its change summary counts several `same`. The summary's `same`
  count must therefore be at least the number of `same` steps listed, not equal
  to it.
- The saved update plan, from `pulumi preview --save-plan`. The preview JSON
  has no outputs section, so an output-only change is invisible in it. The
  saved plan carries the root stack's output diff (`adds`, `updates`,
  `deletes`). UNVERIFIED, from the CLI source and not observed live: the diff
  is computed on decrypted in-memory values, so an unchanged secret is no diff
  and a changed one is an entry. The plan holds secrets as ciphertext and
  unknown values as a sentinel string; neither is ever read or printed here.

The plan relies on `--save-plan`, which the CLI help labels as a preview
feature. It is run in its own step, so the `preview.json` that the delete guard
and the apply jobs read is produced exactly as before.

## What a clean plan carries

The allowlists in the script (`PREVIEW_KEYS`, `PLAN_KEYS`, `STEP_KEYS`,
`ENTRY_KEYS`, `GOAL_KEYS`) hold the keys seen in a real plan and preview from a
local run of Pulumi CLI v3.255.0 against a throwaway stack (create cases only),
plus five keys read from the CLI source and never seen in a run (`diagnostics`,
`maybeCorrupt`, `oldState`, `diffReasons` and `replaceReasons`, named below). Any other key
at those levels is a shape change and gives `true`. The tests pin each list to
exactly the observed keys plus the code-only ones named below.

- Observed in the preview: `steps`, `duration`, `changeSummary` and `config`.
  Read from the code, not observed: `diagnostics` and `maybeCorrupt` (a clean
  run is expected to omit them or leave them empty).
- Observed on a preview step: `op`, `urn`, `provider`, `newState` and
  `detailedDiff`. Read from the code, not observed: `oldState`, `diffReasons`
  and `replaceReasons`.
- Observed in the plan: `manifest`, `config` and `resourcePlans`. An entry
  carries `goal`, `steps`, `state` and `seed`. A goal carries `type`, `name`,
  `custom`, `inputDiff`, `outputDiff`, `protect`, `customTimeouts`, and for a
  child `parent`, `provider` and `propertyDependencies`. Every entry seen had
  both diffs.
- Three more goal keys are allowlisted on the owner's ruling of 26 Oct 2026:
  `dependencies`, `ignoreChanges` and `structuredAliases`,
  observed in a saved plan of Pulumi v3.255.0 and named by the plan job of a
  real run on v3.276.0 (`dependencies`). Each is
  checked for its shape, as the next sections say. Other keys the CLI can write,
  such as `aliases`, `replaceOnChanges` or `deleteBeforeReplace`, are still not
  allowlisted: a stack whose resources use them gets `true`, and the summary
  names the key.
- Two more goal keys are allowlisted on the owner's decision, widening the
  allowlist by `id` and `additionalSecretOutputs` (the review of shared-infra
  PR 1557, which read Pulumi's source: `apitype/plan.go`, `deploy/plan.go`
  `checkGoal`, `step_generator.go`). Neither was seen in a run; both come from the
  source. `id` is the goal's import ID: a real import is an `import` or
  `import-replacement` step, which the steps check counts, and otherwise the step
  is `same`, so the ID alone is no change. It must be a non-empty string.
  `additionalSecretOutputs` marks which outputs are stored as secret and creates
  no step and no cloud change. It must be a list of non-empty strings. A wrong
  shape of either is `plan-shape` (`check: goal-fields`), as the other goal keys
  are. Without this widening a stack whose plan carries either key, such as the
  nightly drift of shared-infra's dns and tenants stacks, answers `true` and its
  drift check stays red.
- No `same` step was observed. By the CLI source a `same` step has both states:
  the old one holds the `id` and `outputs`, and the new one is read before it
  copies them. Every other state key is compared, as the next section says.

A real clean plan, from the local run, shows these goal values: `protect` a
boolean, `customTimeouts` `{}`, `custom` a boolean, `name` and `type` those of
the resource, and for a child a `parent` that is the root stack and a `provider`
string. A goal that holds anything else for those fields is a change.

`fixtures/plan-real-shape-protected.json` and
`fixtures/preview-real-shape-no-op.json` are those goals as Pulumi v3.255.0
wrote them for a throwaway local stack (protect true on two resources,
`dependencies`, `ignoreChanges` and `structuredAliases` on one), with every step
set to `same` and the diffs emptied; the preview lists only the root, as a real
no-op does. They are derived from a real create plan, not a real `same` plan:
the local backend could not be given state without a state-writing command.

Three plan fields are read for their type only, and their content is ignored on
purpose: `manifest`, `config` and `seed`. They carry no statement of what
changes. Likewise the preview's `config` and `duration` are checked for type
only. The plan entry's `state` is the resource's outputs property map
(`plan.go` lines 226 to 232), and it is compared for the root stack only: each
plain key that both it and the preview's old root outputs hold must be equal
(type-tagged, as below), and a difference is `output-changed`. A secret is
skipped when the plan holds one and the preview holds `[secret]` or a secret
too (the plan holds ciphertext with a fresh nonce each time); a secret against
a plain value, or `[secret]` against one, is a difference. A key on one side
only is the output diff's to report. A child's plan `state` is not compared (its `id` sits among the plain
outputs, and a preview that hides the child has nothing to compare it with).
A `state` of `null` is read as an absent one, on any entry (workspace issue 3873: run
46457604126 refused an all-`same` hosts plan as `plan-shape: check: state`, which the
`null` is the likely cause of, since Go writes a nil outputs map as `null`; the plan
file itself was not retrievable, so this is inferred, and `fixtures/plan-real-shape-null-state.json`
is the protected fixture with every state set to `null`). A list or a string is still refused.

## What makes a plan `false`

All of these hold:

- Both files parse as JSON, with no duplicate keys, no `NaN`, `Infinity` or
  overflowing number, and no nesting beyond a fixed depth. They are two
  different files.
- Both carry only the allowlisted keys at every level above.
- Exactly one step in the preview, and exactly one entry in the plan, has the
  stack type `pulumi:pulumi:Stack` as its own type, and it is the exact type,
  named `<project>-<stack>`. A second stack-typed resource, even one nested
  under a parent type, or a stack type matched only as a suffix, is not a root.
  A resource name containing `::` is refused, so a name cannot imitate another
  URN.
- The preview and the plan name the same root stack URN, so a plan for another
  stack or project is refused.
- Every preview step is `same`. A `same` step has both states as objects, and
  its `detailedDiff`, `diffReasons` and `replaceReasons` are absent, null or
  empty; any other type is refused. Its states agree on every key they hold,
  a key on one side only counting as a difference (`protect`, `dependencies`,
  `aliases`, `customTimeouts`, `propertyDependencies`, `parent`, `provider`,
  `inputs` and the rest alike). The engine persists the new state of a `same`
  step as it is, and `protect` drives its deletion guard, so none is skipped.
  There are two exceptions, each named in the script and pinned by a test.
  `id` and `outputs` are compared only when both sides hold them: the step
  copies them from the old state when it applies (`step.go` `SameStep.Apply`,
  lines 177 to 179), so the new state in the preview does not hold them yet.
  `sourcePosition` and `stackTrace` are not compared: the engine sets them from
  the program run being previewed (`step_generator.go` lines 812 and 813), so an
  edit that only moves a line changes them on every resource, and nothing reads
  them to decide a delete or an update. A custom resource other than a provider
  must carry a provider in its new state (`NewSameStep`, `step.go` lines 107 to
  128); one that does not is a change. The exemption for a provider tests the
  state's whole `type` token, exactly `pulumi:providers:<package>`
  (`reference.go` lines 40 to 46), and a state `type` that is not the type in
  the resource's own URN is a change. Values compare type-tagged: a bool is
  never a number, so `false` against `0` differs, in nested objects and lists
  too; two numbers compare by value. `custom` must be a bool on both sides. A
  truthy `taint`, `pendingReplacement`, `delete` or `initErrors` on either side
  is a change, whatever the other side holds. The same URN listed twice is
  `preview-shape` (after the operation check, so a duplicated create still says
  the steps changed). Whether Pulumi ever emits a `same` step
  that fails these rules is not verified; they can only push towards `true`.
  Two costs follow: a resource carrying `importID` or `snippetID` in its old
  state is expected to read `true` always, because the new state is built from
  the program and does not carry them.
- A `read` step of a `pulumi:pulumi:StackReference` is not a change (workspace
  issue 3873). A program that holds a StackReference reads it on every run to
  resolve another stack's outputs, and the preview lists that as a `read` step, so
  every such stack waited at the apply gate with a no-op plan. The step is clean
  only in the shape a real preview wrote for a throwaway local stack
  (`fixtures/preview-real-shape-stack-reference-read.json`): its URN's type is
  exactly `pulumi:pulumi:StackReference`, `detailedDiff`, `diffReasons` and
  `replaceReasons` hold nothing, the new state has `custom` and `external` true,
  that type, no flag (`taint`, `pendingReplacement`, `delete`, `initErrors`) and
  no key beyond `urn`, `custom`, `id`, `type`, `inputs`, `outputs`, `parent`,
  `provider`, `external`, `sourcePosition` and `stackTrace`; an old state, if
  present (not observed: a run that already holds the reference may carry one), is
  an object of the same type. Any other `read`, and any StackReference step that
  is not this shape, is `steps-changed` as before. A saved plan's entry for the
  reference has no goal to compare; its steps may be `same` or `read` and no other.
- A `same` step of a `pulumi:pulumi:StackReference` is also not a change, when the
  preview lists it that way for a run that already holds the reference (workspace
  issue 3873, the plan job of run 46336938677 on the hosts stack: `{'same': 10}`
  was refused as `plan-shape`, count 0). Not observed in a real preview; the shape
  is the read's: old and new states equal (a `same` that differs is `steps-changed`
  as before), the new state holds only the keys of a read, `type` is the reference's
  and `custom` is true, and no flag is set. Such an entry may have no goal; where it
  has one, its `inputDiff` and `outputDiff` must be empty, and its keys must be known.
  Its steps may be `same` or `read` and no other. Any other `same` reference, and any
  unknown key, stays a change or `plan-shape`.
- A `plan-shape` or `plan-unreadable` verdict names the check that failed in its
  detail (`check: <label>`, a label of the script, never a value from the input). An
  `internal-error` names the exception's type only.
- The change summary counts nothing but `same`: a zero count for another
  operation is allowed, and so is a `read` count no larger than the clean reads
  listed. The summary's `same` is at least the `same` steps listed.
- `diagnostics` is absent, null, an empty list, or a list of objects each with a
  `message` string and a `severity` of `info`, `info#err` or `warning`, and
  `maybeCorrupt` is absent, null or `false`; any other value is refused, and an
  `error` one is `preview-diagnostics` naming the severities (never a message).
  This is read only once no changing step is listed. The shape of a real warning
  was not available (the preview JSON is in the job summary only, with no API),
  so the severities are those of the engine's diagnostic event. The preview's `config` is
  absent or an object and its `duration` absent or a non-negative integer, as
  in the local run; the plan's `manifest` and `config` are absent or objects.
- Source line numbers in this file are those of Pulumi v3.255.0, the version of
  the local run.
- Every plan entry, the root's included, has a non-empty list of string steps,
  all `same`, and a goal with both an `inputDiff` and an `outputDiff`. Both
  diffs must be present on every entry: an absent one is not an empty one. They
  are empty objects of the expected collection types: `adds` and `updates` are
  objects and `deletes` is a list. A null collection is not an empty one.
- Every goal field holds a clean value or is absent. `type` and `name` are the
  resource's own. `protect` is a boolean, and `true` is clean (the owner's
  ruling): the engine lists a `same` step in the preview whenever its protect
  flag changed (`shouldShow` in `pkg/backend/display/display.go`, the same in
  v3.255.0 and v3.276.0), so a resource the preview hides is protected, or not,
  before and after, and a listed one has its old and new state compared like any
  other. `customTimeouts` is empty.
  `custom` is a boolean. `parent`, when present, is another entry of the same
  plan, in the same stack and project, whose type builds this resource's type
  (a child of the root has a plain type, a child of a component has the
  component's type, then `$`, then its own); an entry with a `$` in its type and
  no parent is refused. `provider` is a
  non-empty string and `propertyDependencies` maps names to lists of strings,
  their contents unchecked. A change to those two on a resource the preview
  hides cannot be seen. `dependencies` is a list of URNs of the same stack and
  project; `ignoreChanges` is a list of non-empty strings; `structuredAliases`
  is a list of objects carrying only `URN`, `Name`, `Type`, `Project`, `Stack`
  and `Parent` (strings) and `NoParent` (a boolean). Their contents are not
  otherwise read. Where the preview lists the resource, its goal and its new
  state agree on `custom`, `parent`, `provider`, `protect` and `dependencies`
  (compared as sorted lists of strings, so order is ignored; absent is empty), and the old
  and new state already agree on both, so a changed value on a listed resource
  reads `true`. The preview always lists the root, whose new state has no
  parent, so a root goal with a parent is refused by this agreement.
- A non-root entry with a non-empty output diff is a change too, because
  registering outputs on a component sets its entry's output diff.

## Reason codes

The script prints `has_changes=<bool> reason=<code> count=<n>` and nothing from
either file. The codes are `no-changes`, `steps-changed`, `summary-changed`,
`output-changed`, `no-root-stack`, `stack-mismatch`, `same-file`,
`preview-unreadable`, `preview-shape`, `preview-diagnostics`, `plan-unreadable`,
`plan-shape` and `internal-error`.

When a plan is refused because of keys it does not know, the summary's second
line, and one stdout line, add the names after the code, for example
`plan-shape: unrecognised goal key(s): aliases, replaceOnChanges`. A
`steps-changed` verdict does the same: `step operation(s): update` for a listed
operation, or `unchanged-looking step(s) differ on: protect; resource type(s):
hcloud:index/server:Server` for a listed `same` step whose states disagree. Only
key names, operation names and resource type tokens are printed, never a value,
a resource name or a secret: a name that is not plain
(letters, digits and `_.:/$-`, up to 80 long, no `::`) prints as `<odd name>`,
and more than twenty are cut with a count. That line is how the allowlists get
widened from a real plan: the first run on a stack names exactly what to add.

An `output-changed` verdict does the same, so a no-op that is counted as a change
says which outputs it counted (workspace issue 3873: run 46501451850 on the hosts
stack counted two, and neither the plan file nor the preview's output keys are
published, so which two was not observable). Each is one entry of
`output(s): <resource type> <collection> <key> [old=<kind>] new=<kind>`, where
`<collection>` is the plan's `adds`, `updates` or `deletes` for that resource, `state` is
a root stack output whose plan value differs from the preview's old one, and `old=` is
printed only where the preview holds the old value (the root stack's). A kind is
`null`, `bool`, `number`, `string`, `list`, `object`, or one of the engine's special
values: `secret`, `asset`, `archive`, `resource-reference`, `output-value`,
`special-<tag>`, `special-odd`; `unknown` is a plan's sentinel string for a value not
yet known, `secret-placeholder` the preview's `[secret]`, `absent` a key the old outputs
lack. Only a kind is printed, never a value, and the verdict and its count are
unchanged. The engine writes a resource reference, an asset and a secret under the
same signature key, which `_is_secret` accepts for all of them: the kinds tell them
apart. What a plan's output diff holds is the new value only (`NewPlanDiff` keeps
`Updates[k].New`), and a resource's output diff is set only when the program registers
outputs for it (`step_executor.go`), the root stack's and a component's, so a custom
resource's is always empty.

## Unknown keys added to an exported object

A program that exports a resource object whole (the hosts stack exports each `Host`
component's `firewall`, `networkAttachment`, `primaryIpv4` and `primaryIpv6`) gets a
non-empty plan on every run with nothing changed. Observed in the apply preview of run
46501451850: the output of the first host shows as updated, and the only differences are
keys added with the value `[unknown]` that state never held (`networkAttachment.subnetId`,
`primaryIpv4.datacenter` and `.ipNetwork`, `primaryIpv6.datacenter`), after which
`Resources: 10 unchanged`. The preview cannot know a provider-computed field, so it
adds the key as unknown each time. The plan then counted the one output twice: its
entry in the root's output diff and its entry in the root's plan state, which was the
`output-changed count=2` of the plan job. The structure is
`fixtures/preview-real-shape-unknown-added-output.json` and
`fixtures/plan-real-shape-unknown-added-output.json` (keys and kinds from that
preview, every value a stand-in).

For the root stack only, an update of an output, and a plan state entry, that differs
from the preview's old output only by such keys is no change. A key counts as such when
the new object holds it, the old one lacks it, and its new value is the plan's unknown
sentinel, at any depth in objects and lists. Everything else still differs: a known value
added or changed, a key the new output lost, an update of an output the preview does not
hold, an added or deleted output, a secret in an update, and any non-root resource's
output diff. A shape not understood is still `true`. The cleaner fix is in the program:
export the scalar fields consumers read, not whole resource objects, so no unknown is
ever exported.

## What the preview cannot know of an exported resource

The demo host exports four resources whole (`firewall`, `primaryIpv4`, `primaryIpv6`,
`server`) and read `output-changed count=8` on every plan with `changeSummary` of five
`same` and no step (ghost-platform runs 46800047156 and 46810289589, the second after the
first was applied). The apply job of the first prints Pulumi's own outputs of the preview
and of the update: they differ only by keys the preview does not show, each a value that
state holds as null, an empty string or an empty list (`firewall.applyTos`,
`server.backupWindow`, `.networks`, `.iso`, `.rescue`, `.datacenter`,
`.allowDeprecatedImages`). The plan holds such a key as the unknown sentinel or omits it,
and holds a provider-computed field (`assigneeId`) as unknown where state holds its value.
The structure is `fixtures/preview-real-shape-demo-host-outputs.json` and
`fixtures/plan-real-shape-demo-host-outputs.json` (keys and kinds, every value a
stand-in; the earlier script reads them as `output-changed count=8`, the same eight
entries). The real preview and plan are not published, so the fixtures are built from the
apply job's printed outputs: if a run still reads `true`, the `at <path> old=<kind>
new=<kind>` of its output report names where.

The preview is clean before the plan is read (every step is `same` or a clean read), so no
resource is created, updated, replaced or deleted, and an unknown inside a resource's
exported object says nothing about a change: a resource that really changes has its own
step, and that is counted whatever its output holds. So, for the root stack's outputs
only, an output compares equal to the old one when the two are deeply equal by type and
value (a boolean is never a number, a null never an absent key, key order and number
spelling never a difference) except that:

- a nested value that is the plan's unknown sentinel equals whatever the old output holds
  there, a known value or none (the unknown output as a whole does not: an unknown where
  the old output was a known value is still a change);
- a key the new output lacks equals an old value that is empty: null, `""`, `[]` or `{}`
  (never `0` or `false`).

Still a change: a known value that differs at any depth (a label, a number, a boolean, a
list's length or element, a type), an empty old value that is now set, a key only the new
output holds with a known value, a key the new output lost whose old value was not empty,
a secret in an update, an update of an output the preview does not hold, an added or
deleted output, any non-root resource's output diff, and any shape not understood.

This has one cost, which is accepted: a program edit that changes only a transform of a
provider-computed field inside an exported object (an `apply` on it) has no resource step
and reads `false`, so its apply is skipped and the stack output stays stale for a
StackReference consumer. No infrastructure changes. An output that is unknown as a whole,
the usual shape of such an export, is still a change.

An output is counted once. The plan reports a root output in its output diff and again in
its plan state, so each name in both is one change, not two: a state difference counts
only for a name the output diff has not counted. The report names, for an output changed
inside, up to three paths with the kind on each side (`labels.role old=string new=string`),
never a value; a path segment that is not a plain name is not echoed.

## Output paths

Both `--github-output` and `--github-summary` are required. A blank path, an
existing target that is not a regular file (a device such as `/dev/null`, a
symlink to one, a directory), a symlink to a missing target (opening it to
append would create the target, a file nothing reads), and one file named for
both flags, whether by one path, a symlink or a hard link, are refused with
exit 1 and nothing written. Two paths are the same file when they have the same
device and inode. An unwritable path also exits 1. A skipped write would turn an
unpublished verdict into no approval.

## Limits

- The output-only skip rests on the saved plan's root output diff as observed
  on a local create case against a throwaway local stack. A real `same` plan and
  a real output-only change have not been observed. If a real plan fails one of
  the strict checks, the answer is `true`, which is the behaviour before this
  script existed.
- The plan describes what the CLI would do given the state it reads. A change
  made outside Pulumi (drift) shows up only if a refresh is part of the preview.
- The Pulumi CLI is not pinned (the shapes here were observed on v3.255.0; the
  plan jobs run v3.276.0). A version that changes the shape makes the
  script fall back to `true`.
- Named gaps, left open. A hidden child's plan `state` is not compared with
  anything. A nested `null` against an absent key reads `true` (the safe side).
  A resource whose goal uses a key not on the allowlist reads `true` until the
  allowlist is widened from a real plan; the summary names it.
- The owner's ruling reads `dependencies`, `ignoreChanges` and
  `structuredAliases` clean "when unchanged". The preview shows only a listed
  resource's stored state, so only there is "unchanged" checked (`dependencies`
  against the state; `protect` as above). For a resource the preview hides, a
  changed `dependencies`, `ignoreChanges` or `structuredAliases` cannot be seen:
  the plan's steps are all `same` and its diffs empty, so no cloud call follows,
  and the apply would only rewrite those fields in the stack's state (an alias
  that matches an old state entry by URN also renames that entry in the state).
  `ignoreChanges` and `structuredAliases` are compared with nothing, listed or
  hidden. The same
  limit holds for `provider` and `propertyDependencies`, above.
- Unprotecting a resource the preview hides: read from the engine source
  (`shouldShow`, above), not observed live. Pulumi lists a `same` step whose
  `protect` flag changed, and this check compares each `same` step's old and new
  state, so such a step reads `true`.
- Widening the goal allowlist further (`aliases` and the rest) is a loosening,
  and is an owner decision. The four of the 26 Oct ruling are done, and the two
  of the import-ID decision (`id`, `additionalSecretOutputs`); a stack that
  carries any other key always asks for approval.

## Tests

`test_plan_has_changes.py` holds a fixture and a test for each rule above. The
script keeps `from __future__ import annotations`, so it imports on Python 3.9;
a test pins that import. This repo's `plan-has-changes-self.yml` runs it on
every pull request, and runs the action itself over the files in `fixtures/`.

The caller's wiring is checked by the `check-apply-gate` action beside this one,
which a calling repo runs in its own CI on its own workflow file: that the apply
job's `if:` skips only on an explicit `has_changes != 'false'`, and that the plan
job publishes the action's `has_changes` output. A calling repo keeps no test of
that contract of its own.
