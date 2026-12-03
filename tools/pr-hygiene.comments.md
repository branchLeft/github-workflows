# Comment narrative for `pr-hygiene.py`

The source keeps the first lines of each long comment block and points here.

## Block 1 (source lines 2-18)

```text
"""Check one pull request for two hygiene gates.

    names-issue           the body names an issue as Refs, Closes, Fixes or
                          Resolves followed by org/repo#N. A bare #N does not
                          count, and neither does a reference that sits inside
                          a fenced code block or an HTML comment.
    owner-decision-label  no label in OWNER_LABELS is on the pull request.

Inputs come from the environment, never from the command line:

    PR_BODY       the pull request body (github.event.pull_request.body)
    PR_LABELS     a JSON array of label names
    OWNER_LABELS  comma-separated label names that block the pull request

Exit status: 0 pass, 1 the check failed, 2 an input was missing or malformed.
Every malformed input is a refusal, never a pass.
"""
```
