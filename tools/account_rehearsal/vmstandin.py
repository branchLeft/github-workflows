"""Stand-ins for the test runner's virtual machine, which cannot start on a hosted macOS machine.

`limactl shell NAME PROGRAM ARGS` is run on the host for three named programs, with the VM's
/home/lima mapped to a folder; everything else is only recorded. Every call writes its arguments
and the process list at that moment to a log in the caller's home, so the checks can see how the
card's quoting reached limactl and that the registration code never reached a command line.
"""

from __future__ import annotations

from pathlib import Path

STANDIN_VM = "/Users/Shared/standin-vm"
SRC_DIR = Path("/private/tmp/rehearsal-standin-sources")
LIMA_STANDIN_SRC = SRC_DIR / "limactl"
CONFIG_STANDIN_SRC = SRC_DIR / "config.sh"
SVC_STANDIN_SRC = SRC_DIR / "svc.sh"
SUDO_SHIM_SRC = SRC_DIR / "sudo"
REGISTER_SRC = SRC_DIR / "register.sh"

# Exactly the five lines the card describes (its step 5 gives their sha256).
REGISTER_TEXT = (
    "#!/bin/bash\n"
    "set -eu\n"
    "read -r TOKEN\n"
    "cd /home/lima/actions-runner\n"
    './config.sh --unattended --url https://github.com/branchLeft/workspace --token "$TOKEN" '
    '--name "$1" --no-default-labels --labels self-hosted,Linux,branchleft-workspace '
    "--work _work\n"
)

LIMACTL = r"""#!/bin/bash
VM=/Users/Shared/standin-vm
LOG="$HOME/standin-limactl.log"
{ echo "ARGV"; printf '<%s>\n' "$@"; echo "PS"; /bin/ps -axww -o args; echo "END"; } >> "$LOG"
cmd="${1:-}"; shift || true
map() { local s="${1//\/home\/lima/$VM}"; printf '%s' "$s"; }
case "$cmd" in
  list)
    # the agent account's machine runs (card 15 onward); the present account's is stopped (card 9)
    case "$(/usr/bin/id -un)" in *agent*) st=Running ;; *) st=Stopped ;; esac
    printf 'NAME      STATUS     SSH\n%s  %s    -\n' "${1:-}" "$st" ;;
  shell)
    shift
    prog="${1:-}"; shift || true
    case "$prog" in
      /usr/bin/sha256sum)
        args=(); for f in "$@"; do args+=("$(map "$f")"); done
        /usr/bin/shasum -a 256 "${args[@]}" | /usr/bin/sed "s#$VM#/home/lima#g" ;;
      /home/lima/actions-runner/register.sh)
        /bin/bash <(/usr/bin/sed "s#/home/lima#$VM#g" "$VM/actions-runner/register.sh") "$@" \
          | /usr/bin/sed "s#$VM#/home/lima#g" ;;
      /bin/bash)
        if [ "${1:-}" = "-c" ] && [[ "${2:-}" == *svc.sh* ]]; then
          PATH="$VM/shim:$PATH" /bin/bash -c "$(map "$2")" | /usr/bin/sed "s#$VM#/home/lima#g"
        else
          echo "standin: not run on the host (it needs a real virtual machine)" >&2
        fi ;;
      *) echo "standin: not run on the host" >&2 ;;
    esac ;;
  *) echo "standin: unknown command $cmd" >&2; exit 1 ;;
esac
"""

CONFIG_SH = r"""#!/bin/bash
out="$(dirname "$0")/config-args.txt"
: > "$out"
prev=""
for a in "$@"; do
  if [ "$prev" = "--token" ]; then
    printf 'token-sha256 %s\n' "$(printf '%s' "$a" | /usr/bin/shasum -a 256 | /usr/bin/cut -d' ' -f1)" >> "$out"
  else
    printf 'arg %s\n' "$a" >> "$out"
  fi
  prev="$a"
done
echo "Runner successfully added"
"""

SVC_SH = r"""#!/bin/bash
case "${1:-}" in
  install) echo "Creating launch runner in /etc/systemd/system/actions.runner.stand-in.service"; echo "Run as user: ${2:-}" ;;
  start) echo "Started" ;;
  status) printf '%s\n' "actions.runner.stand-in.service - GitHub Actions Runner" "     Active: active (running) since stand-in" "line three" "line four" "line five" "line six" ;;
esac
"""

SUDO_SHIM = "#!/bin/sh\nexec \"$@\"\n"


def write_standin_sources() -> None:
    SRC_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in ((LIMA_STANDIN_SRC, LIMACTL), (CONFIG_STANDIN_SRC, CONFIG_SH),
                       (SVC_STANDIN_SRC, SVC_SH), (SUDO_SHIM_SRC, SUDO_SHIM),
                       (REGISTER_SRC, REGISTER_TEXT)):
        path.write_text(text)
        path.chmod(0o755)
