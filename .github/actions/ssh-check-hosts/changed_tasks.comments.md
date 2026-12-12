# Comment narrative for `changed_tasks.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 1-4)

```text
"""Name the Ansible tasks a host's check-mode output reports as changed, from the public source.

The plan step of the ssh-check-hosts action calls it for each host that would change, so a drift
can be read from the job log and not only from the job summary:

    changed_tasks.py FILE --label "host N" --repo ORG/REPO --sha COMMIT --roles-dir DIR

FILE is the host's cleaned output. Each line printed is built from the host label, a number, a fixed
phrase, a role directory name that the repository lists at COMMIT, and a task name, file and line
that the repository's own files hold at COMMIT. A name the host rendered, a loop item, a diff line,
a path built from a variable and the output of a module are never printed: they are read only to
count, and to look a name up. A rendered name is matched to the tasks of the role's source (a name
that equals it, or a name whose fixed pieces fit it) and the source's text is printed in its place,
each template written as `...`. When more than one source name fits, none is chosen: the row says
`one of N source names` and gives each file and line. A task that no source name matches, or that
fits more than three, or whose rendered name is longer than a name is ever shown, is printed as
`unnamed task in role X`. A task that is in no role is `unnamed task outside any role`.

Anything that goes wrong (no TASK header, a source that cannot be read, an exception, or a run that
passes its 30 seconds) prints one line with the count of changed results and nothing else. The
script exits 0 whatever it reads, and the caller ignores its failure, so what it does never moves the
check's verdict.

The scan, the secret patterns, the task header reader and the character set are the ones of
host_output_scan.py; the call to GitHub is the one of ssh_task_record.py.
"""
```

## Block 2 (source lines 191-195)

```text
    """The log lines for one host: its changed tasks named from the source, or only a count.

    The first line is the number of tasks and of changed results. A row follows for each task, in the
    order the output shows them, at most max_rows of them, and a last line says how many were not
    listed. Results under no TASK header (a handler, or the play's own) are counted in one fixed row.
    A source name that reads as a secret to the scan of host_output_scan.py is not shown, only its place.
    """
```
