---
bump: patch
---
The output scan of the check action and the apply workflow now also masks and scans the body lines of the jump keys, as it already did for the target key, so a failed playbook or a diff that quotes a jump key line is flagged.
