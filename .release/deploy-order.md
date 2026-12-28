---
bump: minor
---
New composite action `.github/actions/deploy-order`: a deploy job, as its first step, fails when a newer commit's run of the same deploy has already begun, so an older commit that waited for a runner cannot deploy over it.
