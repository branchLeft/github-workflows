---
bump: minor
---
New reusable workflow `ledger.yml`: reads each repository's default branch and reports every commit, merge or deployment that left the delivery route, as a job summary and a JSON artifact. The job goes red when there is an exception or an unreadable repository.
