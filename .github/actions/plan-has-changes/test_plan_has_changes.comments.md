# Comment narrative for `test_plan_has_changes.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 361-369)

```text
    """The demo host exports four resources whole (`firewall`, `primaryIpv4`, `primaryIpv6`, `server`).
    Every plan of it changed no resource and still read `output-changed count=8`, each output counted
    in the root's output diff and again in its plan state (ghost-platform runs 46800047156 and
    46810289589; the apply of the first is the evidence). Pulumi's own preview and update of that apply
    print the same outputs, and differ by the keys the preview does not show: a null, an empty string
    and an empty list that state holds (`firewall.applyTos`, `server.backupWindow`, `.networks`,
    `.iso`), which the plan holds as unknown or lacks, and computed fields (`assigneeId`) it holds as
    unknown. The fixtures are that structure, keys and kinds, every value a stand-in: the unfixed
    script reads them as `output-changed count=8` with the same eight entries."""
```

## Block 2 (source lines 237-241)

```text
    """A stack that exports a resource object whole (the hosts stack's `<app>`) is a no-op, not a
    change, when the preview only adds provider-computed keys as unknown: it adds them on every run,
    as state never holds them. Fixtures are the structure seen in the hosts apply preview (keys and
    kinds, every value a stand-in); the old script counts them as `output-changed` with count 2, the
    root's output diff entry and the root's plan state entry for the same output."""
```
