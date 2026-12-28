---
bump: patch
---
The plan's 900000-byte total cap counts only hosts that would change or failed. A clean host's output no longer uses up the total, so a changing host is not withheld for other hosts' unchanged output. A clean host's output is no longer written to the job summary.
