---
bump: minor
---
The spend gate treats a Hetzner reverse DNS record (`hcloud:index/rdns:Rdns`) as a free type, so a preview that changes only reverse DNS reads FREE. A reverse DNS record beside any paid type, or nested under a component, still reads PAID. Hetzner's price list has no entry for reverse DNS.
