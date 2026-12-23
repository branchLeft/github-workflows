---
bump: minor
---
The image scan takes an optional `held-by` part in an exemption: a dated waiver for one flaw in one library at one exact version, when an upstream release still ships it although a fix exists. It never covers a critical flaw, and it ends within 30 days. Entries without it behave as before.
