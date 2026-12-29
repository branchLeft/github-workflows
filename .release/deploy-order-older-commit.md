---
bump: minor
---

deploy-order takes two optional inputs, `commit` and `allow-older-commit` (default `false`), so a deliberate rollback to an earlier commit on the branch can be deployed; a newer begun deploy still refuses it.
