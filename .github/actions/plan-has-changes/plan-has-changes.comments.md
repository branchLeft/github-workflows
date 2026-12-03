# Comment narrative for `plan-has-changes.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 318-323)

```text
    """Whether a step is the read of a StackReference, which changes nothing.

    A StackReference is read on every run to resolve another stack's outputs: it creates,
    updates and deletes nothing, in this stack or the other. Only that type, and only the
    shape a real preview gives it, counts: any other `read`, or a StackReference step that
    carries a diff, a flag, an odd key or a type that is not its URN's, is a change."""
```

## Block 2 (source lines 527-532)

```text
    """Where the preview lists the resource, the goal says what its new state says.

    The preview's old and new state already agree (a `same` step that differs is a
    change), so a goal that matches the new state matches the old one: `protect` and
    `dependencies` are held to the stored values here, which is the owner's
    "unchanged" test for the keys the preview can show."""
```

## Block 3 (source lines 268-280)

```text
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
```

## Block 4 (source lines 700-704)

```text
    """Plain keys of the root's plan state that differ from the preview's old outputs, sorted.

    A secret is skipped (ciphertext in the plan, a placeholder in the preview); a key
    on one side only is the output diff's to report; a nested key of unknown value that
    the old output lacks is not a difference (`_same_value`, `grown`)."""
```
