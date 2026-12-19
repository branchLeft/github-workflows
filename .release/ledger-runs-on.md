---
bump: minor
---
The ledger workflow takes a `runs-on` input, a JSON array string of runner labels, defaulting to `["ubuntu-24.04"]`, so a caller can run the job on its own runner; a caller that passes nothing sees no change.
