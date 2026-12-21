#!/usr/bin/env bash
# Throwaway rehearsal of the changed steps of the micros1 enrolment card v2 (branchLeft/workspace#1781),
# on a self-hosted Linux runner. Stand-ins: HOME is a scratch directory, the two keys are made here with
# no passphrase, the old account's key is a file in a scratch folder, and the shared-infra files are
# fixtures copied from origin/main. No host is reached: the micros1 login is expected to fail here.
# NOT rehearsed: the macOS paths and accounts (/Users/robertmurray, administrator, Keychain, the password
# prompt of sudo on a Mac), the real jump hosts and micros1 login, the Ansible runs and the pull program.
set -u
W=$(mktemp -d)
export HOME="$W/home"
mkdir -p "$HOME/.ssh" "$W/oldaccount" && chmod 700 "$HOME/.ssh"
HERE=$(cd "$(dirname "$0")" && pwd)
fails=0
pass() { echo "ok: $*"; }
fail() { echo "FAIL: $*"; fails=$((fails + 1)); }

# Keys: the owner's login key and the Hetzner key sit in the scratch home; the old account's key is in a
# scratch folder that the card would copy from.
ssh-keygen -q -t ed25519 -N '' -C owner-workstation-2026-12 -f "$HOME/.ssh/owner-workstation-2026-12"
ssh-keygen -q -t ed25519 -N '' -C hetzner-rehearsal -f "$W/oldaccount/id_ed25519_hetzner"

# Step 1 (preflight), the card's text with HOME in the scratch folder. The runner is not administrator,
# so the account line must print MISSING; the Hetzner key is not yet in HOME, so it must print MISSING too.
PRE=$(whoami
[ "$(whoami)" = administrator ] && echo "ok account administrator" || echo "MISSING account: run this in the administrator account, and stop"
test -f "$HOME/.ssh/owner-workstation-2026-12" && echo "ok key file owner-workstation-2026-12" || echo "MISSING key file"
if test -f "$HOME/.ssh/id_ed25519_hetzner"; then echo "hetzner-key: present"; else echo "hetzner-key: MISSING, step 2 copies it"; fi
for t in ssh ssh-add ssh-keygen git grep sed tr sha256sum install sudo python3.13; do command -v "$t" >/dev/null 2>&1 && echo "ok tool $t" || echo "MISSING tool $t: stop and send this output back"; done
echo "preflight done")
echo "$PRE"
echo "$PRE" | grep -q '^MISSING account' && pass "preflight refuses a non-administrator account" || fail "account line"
echo "$PRE" | grep -q '^hetzner-key: MISSING, step 2 copies it$' && pass "preflight reports the Hetzner key missing" || fail "hetzner line"
echo "$PRE" | grep -q '^preflight done$' && pass "preflight finishes" || fail "preflight finish"

# Step 2 (copy only if missing, then fingerprint only). Run twice: the second run must copy nothing.
SRC="$W/oldaccount/id_ed25519_hetzner"
for run in 1 2; do
  OUT=$(whoami && { test -f "$HOME/.ssh/id_ed25519_hetzner" || install -m 600 "$SRC" "$HOME/.ssh/id_ed25519_hetzner"; } && ssh-keygen -lf <(ssh-keygen -y -f "$HOME/.ssh/id_ed25519_hetzner") 2>&1)
  echo "run $run: $OUT"
  echo "$OUT" | grep -qE '^256 SHA256:[A-Za-z0-9+/]+ .*\(ED25519\)$' && pass "step 2 run $run prints one fingerprint line" || fail "step 2 run $run"
  echo "$OUT" | grep -q 'PRIVATE' && fail "private key text printed" || true
done
# sudo in the card replaces install; prove the install branch is the only copy, and it is mode 600.
test "$(stat -c %a "$HOME/.ssh/id_ed25519_hetzner")" = 600 && pass "copied key is mode 600" || fail "mode"

# Step 3: ssh-add both keys into an agent (no passphrase here).
eval "$(ssh-agent -s)" >/dev/null
ssh-add "$HOME/.ssh/owner-workstation-2026-12" 2>/dev/null && ssh-add "$HOME/.ssh/id_ed25519_hetzner" 2>/dev/null
test "$(ssh-add -l | wc -l)" = 2 && pass "step 3 agent holds both keys" || fail "step 3 agent"

# Step 6: known host lines (fixture addresses from the TEST-NET range), then the login test, which must
# fail here because nothing answers: the MISSING line must print and the card must stop.
EDGE=192.0.2.1; EDGET=192.0.2.2; ADDRESS=192.0.2.10; JUMP="root@$EDGE,root@$EDGET"
for h in 192.0.2.1 192.0.2.2 192.0.2.10; do ssh-keygen -q -t ed25519 -N '' -f "$W/hk-$h" -C "" ; echo "$h $(cut -d' ' -f1-2 "$W/hk-$h.pub")" >> "$HOME/.ssh/known_hosts"; done
for h in "$EDGE" "$EDGET" "$ADDRESS"; do ssh-keygen -F "$h" -f "$HOME/.ssh/known_hosts" >/dev/null 2>&1 && echo "ok known host key for $h" || echo "MISSING host key for $h"; done
LOGIN=$(ssh -i "$HOME/.ssh/id_ed25519_hetzner" -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=3 -J "$JUMP" "root@$ADDRESS" 'echo "login ok: $(hostname) as $(whoami)"' 2>&1 || echo "MISSING login to micros1 through the jump path: STOP. Send this output back; do not go on.")
echo "$LOGIN" | tail -1
echo "$LOGIN" | grep -q '^MISSING login' && pass "step 6 refuses when micros1 does not answer" || fail "step 6 login branch"

# Step 7: roles and bootstrap checks against the fixtures (origin/main of shared-infra when copied).
ROLES="ansible_runtime pull_trigger host_baseline host_look owner_login_keys egress_nat ci_login deploy_verifier deploy_tooling node_exporter storage_gateway"
GOT=$(grep -o -E 'role: \.\./roles/[a-z0-9_]+' "$HERE/micros1.yml" | sed -E 's#.*/##' | tr '\n' ' ')
[ "$GOT" = "$ROLES " ] && pass "roles-match against the fixture" || fail "roles-DIFFER: $GOT"
BGOT=$(grep -o -E 'role: \.\./\.\./roles/[a-z0-9_]+' "$HERE/bootstrap-micros1.yml" | sed -E 's#.*/##' | tr '\n' ' ')
[ "$BGOT" = "ansible_runtime pull_trigger " ] && pass "bootstrap-match against the fixture" || fail "bootstrap-DIFFER: $BGOT"
grep -c "micros1: '10.20.1.202'" "$HERE/addressPlan.ts" | grep -q '^1$' && pass "address-lines: 1 (fixture)" || fail "address line"

echo "fails=$fails"
test "$fails" = 0
