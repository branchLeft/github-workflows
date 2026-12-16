---
bump: minor
---
The plan-has-changes action now reads a plan whose goal carries an `id` (a non-empty string) or an `additionalSecretOutputs` (a list of non-empty strings) as clean, instead of answering "Plan not understood"; any other shape of either still answers not understood, and the call and its inputs are unchanged.
