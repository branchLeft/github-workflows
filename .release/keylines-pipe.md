---
bump: patch
---
The output scan of the check action and the apply workflow reads the key lines from a pipe, so no key file is written to the runner; the SSH agent stop step acts only while its socket exists.
