#!/bin/bash
# Builds the stand-in world for the drill rehearsal on a hosted runner: a copy-1 object sealed to a
# throwaway identity generated now, a PostgreSQL 17 source for the two dumps, and stand-ins for the
# ssh hop, aws, systemctl and journalctl on the runner's PATH. No secret is used; nothing leaves the runner.
set -euo pipefail
F="$RUNNER_TEMP/fx"
mkdir -p "$F/stubs" "$F/stamp/20261219T020000Z"
sudo apt-get update -qq >/dev/null
sudo apt-get install -y -qq age libdigest-sha-perl zsh >/dev/null
sudo mkdir -p /etc/branchleft && echo 'STATE_COPY_FIXTURE=1' | sudo tee /etc/branchleft/state-copy.env >/dev/null

# The ssh hop: runs the remote text on this runner, so the remote part of each command is exercised.
cat > "$F/stubs/ssh" <<'S'
#!/bin/bash
last="${@: -1}"
exec zsh -c "$last"
S
# The copy 1 bucket: one older decoy key and the real newest object.
cat > "$F/stubs/aws" <<'S'
#!/bin/bash
FX="$RUNNER_TEMP/fx"
case "$2" in
  list-objects-v2) printf 'state/ops1-control-plane/generations/20261218T020000Z/control-plane.tar.age\tstate/ops1-control-plane/generations/20261219T020000Z/control-plane.tar.age\n' ;;
  get-object) cp "$FX/object.age" "${@: -1}"; echo '{}' ;;
  *) echo "stand-in aws: unhandled $2" >&2; exit 2 ;;
esac
S
cat > "$F/stubs/systemctl" <<'S'
#!/bin/bash
case "$1" in
  is-enabled) echo disabled; exit 1 ;;
  is-active) echo inactive; exit 3 ;;
  *) exit 0 ;;
esac
S
# The ship line as the program prints it (ship() in branchleft_control_plane_backup.py).
cat > "$F/stubs/journalctl" <<'S'
#!/bin/bash
echo "Dec 19 02:45:10 ops1 branchleft-control-plane-backup[1]: shipped state/ops1-control-plane/generations/20261219T020000Z/control-plane.tar.age: sha256=$(cat "$RUNNER_TEMP/fx/sha") bytes=1 (put only: read back with offsite-check)"
S
# The ssh-add stand-in: the card's step 1 adds the login key to the agent.
cat > "$F/stubs/ssh-add" <<'S'
#!/bin/bash
echo "Identity added: rehearsal-key (stand-in)"
S
chmod +x "$F"/stubs/*
echo "$F/stubs" >> "$GITHUB_PATH"

# The throwaway estate identity and its recipient.
age-keygen -o "$F/identity.txt" 2>/dev/null
RECIP=$(age-keygen -y "$F/identity.txt")

# PostgreSQL 17, the digest the live stack pins.
docker run -d --name fx-pg -e POSTGRES_HOST_AUTH_METHOD=trust docker.io/library/postgres:17-alpine@sha256:b0f9560a2de083e2cc7382e75f808c7381a32852a7ec49117deedb300e552b24 >/dev/null
for i in $(seq 1 60); do [ "$(docker logs fx-pg 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break; sleep 2; done
docker exec fx-pg createdb -U postgres portal
docker exec fx-pg createdb -U postgres zitadel
docker exec -i fx-pg psql -X -q -U postgres -d portal -c "create table tenants(id int primary key, name text); insert into tenants values (1,'a'),(2,'b'); create table users_t(id int, email text); insert into users_t values (1,'x'),(2,'y'),(3,'z');"
docker exec -i fx-pg psql -X -q -U postgres -d zitadel -c "create table instances(id int); insert into instances values (1);"
docker exec fx-pg pg_dump -U postgres --no-owner portal | gzip > "$F/stamp/20261219T020000Z/portal.sql.gz"
docker exec fx-pg pg_dump -U postgres --no-owner zitadel | gzip > "$F/stamp/20261219T020000Z/zitadel.sql.gz"
docker rm -f fx-pg >/dev/null

python3 - "$F" <<'PY'
import hashlib, json, pathlib, sys
stamp = pathlib.Path(sys.argv[1]) / "stamp" / "20261219T020000Z"
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
manifest = {"databases": {
  "portal": {"file": "portal.sql.gz", "sha256": sha(stamp / "portal.sql.gz"),
             "tables": {"public.tenants": 2, "public.users_t": 3}},
  "zitadel": {"file": "zitadel.sql.gz", "sha256": sha(stamp / "zitadel.sql.gz"),
              "tables": {"public.instances": 1}}}}
(stamp / "manifest.json").write_text(json.dumps(manifest))
PY
tar -C "$F/stamp" -cf - 20261219T020000Z | age -r "$RECIP" -o "$F/object.age"
SHA=$(sha256sum "$F/object.age" | awk '{print $1}')
echo "$SHA" > "$F/sha"
# The values the owner would paste, in the order the card reads them: key id, key secret, digest, identity.
{ echo "FIXTUREKEYID"; echo "fixture-secret-not-real"; echo "$SHA"; grep 'AGE-SECRET-KEY' "$F/identity.txt"; } > "$F/values.txt"
echo "fixture ready: digest $SHA"
