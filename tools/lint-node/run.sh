#!/usr/bin/env bash
# Runs one node lint tool (prettier or eslint) from the versions in this
# folder's package-lock.json. Usage: run.sh TOOL ARGS... (the files follow).
# `npm ci` fails if the lockfile and package.json disagree, and installs
# exactly what the lockfile's integrity hashes name; scripts never run.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
tool=${1:?usage: run.sh TOOL ARGS...}
shift

npm ci --prefix "$here" --ignore-scripts --no-audit --no-fund --silent
exec "$here/node_modules/.bin/$tool" "$@"
