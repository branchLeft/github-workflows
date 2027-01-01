---
bump: minor
---
The image scan's exemption file takes a `digest` key: an exemption now covers only the one exact image digest it names, and an entry without a digest is refused.
