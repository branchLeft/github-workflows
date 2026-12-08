# Comment narrative for `host_fanout.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 1-4)

```text
"""Report what each host's job did, after every host has finished: one block, one row, one verdict.

The plan step of the ssh-check-hosts action and the apply job of ansible-gated-apply.yml start one
job for each host at the same time, each a subshell of the step that holds the values the step
holds. A job writes its lines to `NNNNN.fanout.log`, makes `NNNNN.fanout.start` empty when it
begins, and writes its exit status to `NNNNN.fanout.exit` when it ends; the modification times of
those two files are the start and the end. The step waits for every job and then runs

    host_fanout.py report --dir DIR --numbers "1 2 3" [--title T] [--summary FILE] [--serial]
                          [--ok-label WORD]

which prints each host's lines as one group, in the hosts list's own order, then a table of start,
end, seconds and result, appends the table to the summary file, writes `fanout.json` beside the
logs, and exits 1 unless every requested host's job ended with status 0.

A host with no readable exit file is failed, never missing: a job that was killed, or never
started, must turn the step red. With --serial (the hosts were asked in turn and the first
failure stopped the rest) the hosts that were never started are not-run, and the run still fails.

Only letters, digits, space and `_ . / : ; , ( ) = -` reach a table cell, as in the report step of
the action. A line of a host that begins `::` and is not an error, warning or notice line is made
inert, so what a host prints cannot end its own group or switch commands off.

The lines a job prints are its own messages, never the raw output of the host: that goes to files
that are scanned before anything of it is shown (README, "What the scan reads").
"""
```
