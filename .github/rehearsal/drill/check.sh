#!/bin/bash
set -u
out="$1"
fail=0
grep -qF -- 'digest: PASS' "$out" || { echo "MISSING: digest: PASS"; fail=1; }
grep -qF -- 'load portal: PASS' "$out" || { echo "MISSING: load portal: PASS"; fail=1; }
grep -qF -- 'load zitadel: PASS' "$out" || { echo "MISSING: load zitadel: PASS"; fail=1; }
grep -qF -- 'portal: PASS' "$out" || { echo "MISSING: portal: PASS"; fail=1; }
grep -qF -- 'zitadel: PASS' "$out" || { echo "MISSING: zitadel: PASS"; fail=1; }
grep -qF -- 'compare: exit 0' "$out" || { echo "MISSING: compare: exit 0"; fail=1; }
grep -qF -- 'control A wrong file: exit 1' "$out" || { echo "MISSING: control A wrong file: exit 1"; fail=1; }
grep -qF -- 'control B truncated file: exit 1' "$out" || { echo "MISSING: control B truncated file: exit 1"; fail=1; }
grep -qF -- 'control C empty database: exit 1' "$out" || { echo "MISSING: control C empty database: exit 1"; fail=1; }
grep -qF -- 'clean up done' "$out" || { echo "MISSING: clean up done"; fail=1; }
grep -qF -- 'state-copy-env-present' "$out" || { echo "MISSING: state-copy-env-present"; fail=1; }
grep -qF -- 'shipped' "$out" || { echo "MISSING: shipped"; fail=1; }
grep -qF -- 'container started' "$out" || { echo "MISSING: container started"; fail=1; }
grep -qF -- 'stamp: 20261219T020000Z' "$out" || { echo "MISSING: stamp: 20261219T020000Z"; fail=1; }
grep -qF -- 'newest key:' "$out" || { echo "MISSING: newest key:"; fail=1; }
grep -qF -- 'fetched' "$out" || { echo "MISSING: fetched"; fail=1; }
grep -qF -- 'load portal' "$out" || { echo "MISSING: load portal"; fail=1; }
grep -qF -- 'PASS' "$out" || { echo "MISSING: PASS"; fail=1; }
grep -q "shipped" "$out" && echo "ok: shipped line"
test "$fail" = 0 && echo "CHECK PASS: all expected lines present" || { echo "CHECK FAIL"; exit 1; }
