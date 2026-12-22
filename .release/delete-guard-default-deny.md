---
bump: minor
---
`assert-no-hetzner-deletes` now reports every plan step kind on a protected type except `same`, `create`, `update`, `read`, `refresh` and `import`; a `discard` step, and any kind the guard does not know, is reported where before it passed.
