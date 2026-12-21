#!/bin/bash
# Checks the rehearsal output against the lines the card's own "good" texts name, and refuses any FAIL line.
set -u
out="$1"
fail=0
need() { grep -qF -- "$1" "$out" || { echo "MISSING: $1"; fail=1; }; }
need 'Identity added'
need 'shipped state/ops1-control-plane/generations/'
need 'container started'
need 'newest key: state/ops1-control-plane/generations/20261219T020000Z/control-plane.tar.age'
need 'stamp: 20261219T020000Z'
need 'fetched'
need 'temp dir ready'
need 'lengths:'
need 'identity length:'
need 'digest: PASS'
need 'load portal: PASS'
need 'load zitadel: PASS'
need 'portal: PASS 2 tables, 5 rows, equal to manifest'
need 'zitadel: PASS 1 tables, 1 rows, equal to manifest'
need 'compare: exit 0'
need 'control A wrong file: exit 1 (must be 1)'
need 'control B truncated file: exit 1 (must be 1)'
need 'control C empty database: exit 1 (must be 1)'
need 'clean up done'
grep -qE '^17\.[0-9]+$' "$out" || { echo "MISSING: a server version line starting 17."; fail=1; }
# The three controls are deliberate wrong inputs and must print exactly three FAIL lines; any other FAIL line is a failure.
test "$(grep -c ': FAIL' "$out")" = 3 || { echo "FAIL lines other than the three controls:"; grep ': FAIL' "$out"; fail=1; }
test "$fail" = 0 && echo "CHECK PASS: all expected lines present, no FAIL line" || { echo "CHECK FAIL"; exit 1; }
