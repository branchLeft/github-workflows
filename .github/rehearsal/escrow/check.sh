#!/bin/bash
# Checks the rehearsal output: each card command ran, the expected lines came out, and no value was printed.
set -u
out="$1"
fail=0
for line in '##CMD 1' '##CMD 2' '##CMD 3' '##CMD 4' 'distinct' 'credentials: set' 'upload: ' '-proton-export.bin' ' to s3://branchleft-escrow-rehearsal/escrow/'; do
  grep -qF -- "$line" "$out" || { echo "MISSING: $line"; fail=1; }
done
grep -qx '0' "$out" || { echo "MISSING: grep count line 0"; fail=1; }
grep -q 'REHEARSAL-SECRET-NOT-REAL' "$out" && { echo "SECRET PRINTED"; fail=1; }
grep -q 'REHEARSAL-KEY-ID' "$out" && { echo "KEY ID PRINTED"; fail=1; }
test "$fail" = 0 && echo "CHECK PASS: all expected lines present, no value printed" || { echo "CHECK FAIL"; exit 1; }
