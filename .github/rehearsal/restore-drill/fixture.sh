#!/bin/bash
# Builds the stand-in world for the restore drill rehearsal on a hosted runner: a copy-1 object sealed to a
# throwaway age identity, two dumps from a throwaway PostgreSQL 17 cluster, and an aws stand-in on the PATH.
# No secret is used and nothing leaves the runner.
set -euo pipefail
F="$RUNNER_TEMP/fx"
PGBIN=/usr/lib/postgresql/17/bin
mkdir -p "$F/stubs" "$F/stamp/20261219T020000Z" "$F/src-sock"
sudo apt-get update -qq >/dev/null
sudo apt-get install -y -qq age >/dev/null
sudo sh -c 'apt-get install -y -qq postgresql-common >/dev/null && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y >/dev/null && apt-get install -y -qq postgresql-17 >/dev/null'

# The aws stand-in: list-objects-v2 prints a JSON list (one decoy older key and the real newest key); get-object copies the object.
cat > "$F/stubs/aws" <<'S'
#!/bin/bash
FX="$RUNNER_TEMP/fx"
case "$2" in
  list-objects-v2) echo '["state/ops1-control-plane/generations/20261218T020000Z/control-plane.tar.age", "state/ops1-control-plane/generations/20261219T020000Z/control-plane.tar.age"]' ;;
  get-object) cp "$FX/object.age" "${@: -1}"; echo '{}' ;;
  *) echo "stand-in aws: unhandled $2" >&2; exit 2 ;;
esac
S
chmod +x "$F"/stubs/*
echo "$F/stubs" >> "$GITHUB_PATH"

# The throwaway estate identity and its recipient.
age-keygen -o "$F/identity.txt" 2>/dev/null
RECIP=$(age-keygen -y "$F/identity.txt")

# A throwaway source cluster on a unix socket only, to make the two dumps.
"$PGBIN/initdb" -D "$F/src" -U postgres -A trust -E UTF8 --no-sync >/dev/null
printf "\nlisten_addresses = ''\nunix_socket_directories = '%s'\nfsync = off\n" "$F/src-sock" >> "$F/src/postgresql.conf"
"$PGBIN/pg_ctl" -D "$F/src" -l "$F/src.log" -w start >/dev/null
P=(-h "$F/src-sock" -U postgres -X -q)
"$PGBIN/createdb" -h "$F/src-sock" -U postgres portal
"$PGBIN/createdb" -h "$F/src-sock" -U postgres zitadel
"$PGBIN/psql" "${P[@]}" -d portal -c "create table tenants(id int primary key, name text); insert into tenants values (1,'a'),(2,'b'); create table users_t(id int, email text); insert into users_t values (1,'x'),(2,'y'),(3,'z');"
"$PGBIN/psql" "${P[@]}" -d zitadel -c "create table instances(id int); insert into instances values (1);"
"$PGBIN/pg_dump" -h "$F/src-sock" -U postgres --no-owner portal | gzip > "$F/stamp/20261219T020000Z/portal.sql.gz"
"$PGBIN/pg_dump" -h "$F/src-sock" -U postgres --no-owner zitadel | gzip > "$F/stamp/20261219T020000Z/zitadel.sql.gz"
"$PGBIN/pg_ctl" -D "$F/src" -m immediate -w stop >/dev/null

python3 -I - "$F" <<'PY'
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
# The values the owner would type, in the order the program prompts: key id, key secret, digest, identity.
{ echo "FIXTUREKEYID"; echo "fixture-secret-not-real"; echo "$SHA"; grep 'AGE-SECRET-KEY' "$F/identity.txt"; } > "$F/values.txt"
touch "$F/login-key"  # the preflight checks that a login key file exists; no key is needed here
echo "fixture ready"
