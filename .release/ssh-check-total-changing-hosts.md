---
bump: patch
---
The plan's 900000-byte total cap counts only hosts that would change or failed. A clean host's output no longer uses up the total, so a changing host is not withheld for other hosts' unchanged output. Of a clean host's output only its look lines are written to the job summary.
