# Comment narrative for `host_fanout.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 1-5)

```text
"""Report what each host's job did, after every host has finished: one block, one row, one verdict.

Also puts the hosts of an apply in waves, so a host that is a hop for others goes last.
See host_fanout.comments.md, blocks 1 and 2.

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

## Block 2 (the waves: `assign_waves` and the `waves` action)

```text
host_fanout.py waves --out FILE

reads HOSTS (one destination a line), APPLY_HOSTS (the places of the selected hosts in it, as
the guard publishes them), JUMP_HOST and JUMP2_HOST from the environment, never from the
arguments, and writes `number wave` lines to FILE, with one line on standard output for each
wave that holds a host, by count only ("wave 2: 1 host"): a host name is a secret.

wave 1  every selected host that is not a hop
wave 2  a selected host whose address is the second hop
wave 3  a selected host whose address is the first hop

An address is the part after any `user@`, compared in lower case. A host that is both hops is in
wave 3, the last, because every host is reached through the first.

The program fails closed. Nothing is a hop only when the secret of that hop is empty. A set value
that is not of the form user@host, a second hop with no first, a selected place that is not in the
list, an empty selection, or (while a hop is set) a selected host that cannot be read, is a refusal:
exit 2, one error line with no host name, no file. The apply step runs this before it writes a key
or contacts a host, and stops on any nonzero exit.

host_fanout.py report ... --waves FILE

adds a last column, Wave, to the table and a `wave` to each host of fanout.json. A waves file that
cannot be read is a usage error and nothing is reported.

The step starts the hosts of wave 1, waits for every one of them to end, whatever its result,
starts the hosts of wave 2 and waits, then wave 3. A failure in a wave never stops the next:
continue-past-failed-apply is true when the waves are used, and its contract is that every
selected host is attempted. The plan step has no waves: a plan is a check-mode run, which changes
nothing on a host, so a host that is a hop cannot lose a session to it.
```
