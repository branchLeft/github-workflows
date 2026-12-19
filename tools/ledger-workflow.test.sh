#!/usr/bin/env bash
# Checks the runner seam of the reusable ledger workflow: the job's runner comes from the
# caller's runs-on input (a JSON array string), defaulting to ["ubuntu-24.04"], so a caller that passes nothing runs as before.
# Text checks on exact lines: this repo's CI has no YAML parser. Usage: tools/ledger-workflow.test.sh

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WF="$HERE/../.github/workflows/ledger.yml"

PASS=0
FAIL=0

# assert_line NAME LINE: exactly one line of the workflow equals LINE.
assert_line() {
  local name="$1" want="$2" n
  n=$(grep -cxF -e "$want" "$WF")
  if [ "$n" -eq 1 ]; then
    PASS=$((PASS + 1))
    echo "ok   $name"
  else
    FAIL=$((FAIL + 1))
    echo "FAIL $name: expected exactly one line '$want', found $n"
  fi
}

# The runs-on input block runs from its key to the next input key or the secrets
# key, so its description may span lines. The default and type must sit inside it.
input_block=$(awk '/^      runs-on:$/{on=1; print; next} on && /^      [a-z-]+:$|^    secrets:$/{exit} on{print}' "$WF")
if printf '%s\n' "$input_block" | grep -qxF -e "        default: '[\"ubuntu-24.04\"]'"; then
  PASS=$((PASS + 1))
  echo "ok   runs-on input defaults to [\"ubuntu-24.04\"]"
else
  FAIL=$((FAIL + 1))
  echo "FAIL runs-on input defaults to [\"ubuntu-24.04\"]: default line missing from its input block"
fi

if printf '%s\n' "$input_block" | grep -qxF -e '        type: string'; then
  PASS=$((PASS + 1))
  echo "ok   runs-on input is a string"
else
  FAIL=$((FAIL + 1))
  echo "FAIL runs-on input is a string: type line missing from its input block"
fi

assert_line "job takes its runner from the input" '    runs-on: ${{ fromJSON(inputs.runs-on) }}'

# Exactly one job-level runs-on, so a second hardcoded one cannot sit beside it.
job_runs_on=$(grep -c -e '^    runs-on:' "$WF")
if [ "$job_runs_on" -eq 1 ]; then
  PASS=$((PASS + 1))
  echo "ok   exactly one job-level runs-on"
else
  FAIL=$((FAIL + 1))
  echo "FAIL exactly one job-level runs-on: found $job_runs_on"
fi

echo "ledger workflow seam: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
