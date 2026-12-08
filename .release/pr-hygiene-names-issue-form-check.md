---
bump: minor
---
pr-hygiene.yml: names-issue no longer refuses a caller that passes no `issues_read_token`; it passes when the title or body carries a trailer naming a workspace issue and says "form only: existence not checked (no token)", and a caller that passes the secret still gets the existence check. The README caller example now carries a `push` trigger with the job skipped on it, the form the standards gate for pull request workflows accepts.
