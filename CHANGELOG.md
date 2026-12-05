# Changelog

## v1.5.0

### Minor

- ansible-drift-check.yml no longer opens or comments on an issue: the alert job and its issues: write grant are gone, and a red scheduled run is the signal. A caller keeps working unchanged and can drop issues: write; host-label is kept and now names nothing.

