---
bump: minor
---
pr-hygiene.yml drops the `reviewer-approval` required check (its `pr-hygiene / reviewer-approval` context is no longer produced; CODEOWNERS already covers the review), and its inputs `agent-bot-id`, `reviewer-bot-id` and `dependabot-requires-reviewer` go with it. A caller that still passes one of those three inputs must delete that line. `names-issue`, `owner-decision-label` and `no-inline-markers` are unchanged.
