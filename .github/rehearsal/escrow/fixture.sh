#!/bin/bash
# Stand-in world for the #5038 escrow card's commands on a hosted runner. No secret is used; nothing is uploaded.
# Stand-ins: whoami (prints administrator, since the runner is not that account) and aws (checks the
# endpoint and that the key variables are set, then prints the upload line). The export is random text.
set -euo pipefail
F="$RUNNER_TEMP/fx"
mkdir -p "$F/stubs" "$F/export"
command -v zsh >/dev/null || { sudo apt-get update -qq >/dev/null; sudo apt-get install -y -qq zsh >/dev/null; }

cat > "$F/stubs/whoami" <<'S'
#!/bin/bash
echo administrator
S
cat > "$F/stubs/aws" <<'S'
#!/bin/bash
# Must be: aws s3 cp SRC DST --endpoint-url https://s3.gra.io.cloud.ovh.net
[ "$1 $2" = "s3 cp" ] && [ "$5" = "--endpoint-url" ] || { echo "stand-in aws: unhandled $*" >&2; exit 2; }
[ "$6" = "https://s3.gra.io.cloud.ovh.net" ] || { echo "stand-in aws: wrong endpoint" >&2; exit 2; }
[ -n "${AWS_ACCESS_KEY_ID:-}" ] && [ -n "${AWS_SECRET_ACCESS_KEY:-}" ] || { echo "stand-in aws: key variables not set" >&2; exit 2; }
test -s "$3" || { echo "stand-in aws: export file missing" >&2; exit 2; }
echo "credentials: set (values not printed)"
echo "upload: $3 to $4"
S
chmod +x "$F"/stubs/*
echo "$F/stubs" >> "$GITHUB_PATH"

head -c 256 /dev/urandom | base64 > "$F/export/proton-export-rehearsal.bin"
printf '%s\n' "$F/export/proton-export-rehearsal.bin" "branchleft-escrow-rehearsal" \
  "REHEARSAL-KEY-ID" "REHEARSAL-SECRET-NOT-REAL" > "$F/values.txt"
