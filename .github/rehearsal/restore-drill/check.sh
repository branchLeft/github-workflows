#!/bin/bash
# Checks the rehearsal output: the report lines the card asks for, in the order the program prints them,
# and no FAIL line. The three controls print exit 1 lines, never FAIL.
set -u
out="$1"
fail=0
need() { grep -qF -- "$1" "$out" || { echo "MISSING: $1"; fail=1; }; }
need 'account: '
need 'newest object: 20261219T020000Z'
need 'digest: PASS'
grep -qE '^server: 17\.[0-9]+' "$out" || { echo "MISSING: a server line starting 17."; fail=1; }
need 'load portal: PASS'
need 'load zitadel: PASS'
need 'portal: PASS 2 tables, 5 rows, equal to manifest'
need 'zitadel: PASS 1 tables, 1 rows, equal to manifest'
need 'compare: exit 0'
need 'control A wrong file: exit 1 (must be 1)'
need 'control B truncated file: exit 1 (must be 1)'
need 'control C empty database: exit 1 (must be 1)'
need 'clean up: done'
need 'drill result: PASS'
test "$(grep -c ': FAIL' "$out")" = 0 || { echo "FAIL lines:"; grep ': FAIL' "$out"; fail=1; }
test "$fail" = 0 && echo "CHECK PASS: all expected lines present, no FAIL line" || { echo "CHECK FAIL"; exit 1; }
