# Generated from the card steps: each command is run exactly as the card gives it,
# in one zsh session like the owner's Terminal window. Stand-ins: ssh (runs the remote text locally),
# aws (a local fixture bucket), systemctl and journalctl. Docker, age and PostgreSQL 17 are real.

echo "##STEP 1"
whoami && ssh -i ~/.ssh/id_ed25519_hetzner -o ProxyCommand="ssh -i ~/.ssh/id_ed25519_hetzner -W %h:%p root@46.225.95.167" root@10.20.1.50 'hostname && whoami'

echo "##STEP 2"
whoami && ssh -i ~/.ssh/id_ed25519_hetzner -o ProxyCommand="ssh -i ~/.ssh/id_ed25519_hetzner -W %h:%p root@46.225.95.167" root@10.20.1.50 'test -s /etc/branchleft/state-copy.env && echo state-copy-env-present; systemctl is-enabled branchleft-control-plane-backup.timer; systemctl is-active branchleft-control-plane-backup.service'

echo "##STEP 3"
whoami && ssh -i ~/.ssh/id_ed25519_hetzner -o ProxyCommand="ssh -i ~/.ssh/id_ed25519_hetzner -W %h:%p root@46.225.95.167" root@10.20.1.50 'systemctl start branchleft-control-plane-backup.service && journalctl -u branchleft-control-plane-backup.service --no-pager | grep -E "shipped|failed" | tail -n 3'

echo "##STEP 4"
whoami && docker info --format '{{.ServerVersion}}'

echo "##STEP 5"
whoami && command -v aws; command -v age; command -v python3; command -v docker; command -v shasum

echo "##STEP 8"
whoami && TMP=$(mktemp -d "${TMPDIR:-/tmp}/pwb-restore-drill.XXXXXX") && chmod 700 "$TMP" && echo "temp dir ready"

echo "##STEP 9"
whoami && echo "Paste the copy 1 READ key id, then Return:"; read -rs AWS_ACCESS_KEY_ID
echo "Paste the copy 1 READ key secret, then Return:"; read -rs AWS_SECRET_ACCESS_KEY
echo "Paste the expected sha256 of the newest object, then Return:"; read -rs EXPECTED_SHA256
COPY1_BUCKET=branchleft-tenant-backups; COPY1_ENDPOINT=https://fsn1.your-objectstorage.com; COPY1_REGION=fsn1
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION="$COPY1_REGION"
export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required

echo "##STEP 10"
whoami && echo "Paste the estate age identity line (starts AGE-SECRET-KEY-1), then Return:"; read -rs ESTATE_AGE_IDENTITY
( umask 077; printf '%s\n' "$ESTATE_AGE_IDENTITY" > "$TMP/estate-identity.txt" ); unset ESTATE_AGE_IDENTITY

echo "##STEP 11"
whoami && NEWEST_KEY=$(aws s3api list-objects-v2 --bucket "$COPY1_BUCKET" --endpoint-url "$COPY1_ENDPOINT" --prefix state/ops1-control-plane/generations/ --query 'Contents[].Key' --output text | tr '\t' '\n' | grep '/control-plane\.tar\.age$' | sort | tail -n 1)
echo "newest key: ${NEWEST_KEY:-none found}"

echo "##STEP 12"
whoami && STAMP=$(basename "$(dirname "$NEWEST_KEY")") && echo "stamp: $STAMP"

echo "##STEP 13"
whoami && mkdir "$TMP/object" && aws s3api get-object --bucket "$COPY1_BUCKET" --endpoint-url "$COPY1_ENDPOINT" --key "$NEWEST_KEY" "$TMP/object/control-plane.tar.age" > "$TMP/get-result.json" && echo "fetched"

echo "##STEP 14"
whoami && GOT_SHA256=$(shasum -a 256 "$TMP/object/control-plane.tar.age" | awk '{print $1}')
[ "$GOT_SHA256" = "$EXPECTED_SHA256" ] && echo "digest: PASS" || echo "digest: FAIL, stop and go to section 10"

echo "##STEP 15"
whoami && age -d -i "$TMP/estate-identity.txt" "$TMP/object/control-plane.tar.age" | tar -xf - -C "$TMP" && ls "$TMP/$STAMP"

echo "##STEP 16"
whoami && docker run -d --name pwb-restore-drill --network none -e POSTGRES_HOST_AUTH_METHOD=trust docker.io/library/postgres:17-alpine@sha256:b0f9560a2de083e2cc7382e75f808c7381a32852a7ec49117deedb300e552b24 > /dev/null && echo "container started"

echo "##STEP 17"
whoami && for i in $(seq 1 60); do [ "$(docker logs pwb-restore-drill 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break; sleep 2; done
docker exec pwb-restore-drill psql -U postgres -d postgres -tAc 'show server_version'

echo "##STEP 18"
whoami && cat > "$TMP/count.sql" <<'SQL'
SELECT n.nspname || '.' || c.relname || '|' ||
 (xpath('/row/c/text()', query_to_xml(format(
 'SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
AND n.nspname NOT IN ('pg_catalog', 'information_schema')
AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%' ORDER BY 1;
SQL

echo "##STEP 19"
whoami && set -o pipefail
for DB in portal zitadel; do
  docker exec pwb-restore-drill createdb -U postgres "$DB" &&
  gunzip -c "$TMP/$STAMP/$DB.sql.gz" | docker exec -i pwb-restore-drill psql -X -q -v ON_ERROR_STOP=1 -U postgres -d "$DB" > /dev/null 2>&1 &&
  echo "load $DB: PASS" || echo "load $DB: FAIL"
done

echo "##STEP 20"
whoami && for DB in portal zitadel; do
  docker exec -i pwb-restore-drill psql -X -q -tA -v ON_ERROR_STOP=1 -U postgres -d "$DB" < "$TMP/count.sql" > "$TMP/restored-$DB.txt" 2>/dev/null
done

echo "##STEP 21"
whoami && cat > "$TMP/compare.py" <<'PY'
import hashlib
import json
import pathlib
import sys

manifest_path = pathlib.Path(sys.argv[1])
stamp_dir = manifest_path.parent
manifest = json.loads(manifest_path.read_text())
failed = 0
for arg in sys.argv[2:]:
    db, counts_path = arg.split("=", 1)
    entry = manifest["databases"][db]
    dump = stamp_dir / entry["file"]
    if hashlib.sha256(dump.read_bytes()).hexdigest() != entry["sha256"]:
        print(f"{db}: FAIL the dump file does not match its digest in the manifest")
        failed += 1
        continue
    recorded = entry["tables"]
    restored = {}
    for line in pathlib.Path(counts_path).read_text().splitlines():
        table, rows = line.rsplit("|", 1)
        restored[table] = int(rows)
    if not restored:
        print(f"{db}: FAIL the restored database has no tables")
        failed += 1
    elif set(restored) != set(recorded):
        missing = len(set(recorded) - set(restored))
        extra = len(set(restored) - set(recorded))
        print(f"{db}: FAIL table set differs ({missing} missing, {extra} extra)")
        failed += 1
    else:
        differing = [t for t in sorted(recorded) if recorded[t] != restored[t]]
        if differing:
            print(f"{db}: FAIL row count differs in {len(differing)} table(s)")
            failed += 1
        else:
            print(f"{db}: PASS {len(recorded)} tables, {sum(recorded.values())} rows, equal to manifest")
sys.exit(1 if failed else 0)
PY

echo "##STEP 22"
whoami && python3 -I "$TMP/compare.py" "$TMP/$STAMP/manifest.json" "portal=$TMP/restored-portal.txt" "zitadel=$TMP/restored-zitadel.txt"; echo "compare: exit $?"

echo "##STEP 23"
whoami && docker exec pwb-restore-drill createdb -U postgres control_wrong
gunzip -c "$TMP/$STAMP/zitadel.sql.gz" | docker exec -i pwb-restore-drill psql -X -q -v ON_ERROR_STOP=1 -U postgres -d control_wrong > /dev/null 2>&1
docker exec -i pwb-restore-drill psql -X -q -tA -U postgres -d control_wrong < "$TMP/count.sql" > "$TMP/control-wrong.txt" 2>/dev/null
python3 -I "$TMP/compare.py" "$TMP/$STAMP/manifest.json" "portal=$TMP/control-wrong.txt"; echo "control A wrong file: exit $? (must be 1)"

echo "##STEP 24"
whoami && mkdir "$TMP/control-truncated" && gunzip -c "$TMP/$STAMP/portal.sql.gz" > "$TMP/control-truncated/portal.sql" && SIZE=$(wc -c < "$TMP/control-truncated/portal.sql" | tr -d ' ') && head -c $((SIZE / 2)) "$TMP/control-truncated/portal.sql" > "$TMP/control-truncated/portal-cut.sql"
docker exec pwb-restore-drill createdb -U postgres control_trunc
docker exec -i pwb-restore-drill psql -X -q -v ON_ERROR_STOP=1 -U postgres -d control_trunc < "$TMP/control-truncated/portal-cut.sql" > /dev/null 2>&1
docker exec -i pwb-restore-drill psql -X -q -tA -U postgres -d control_trunc < "$TMP/count.sql" > "$TMP/control-trunc.txt" 2>/dev/null
python3 -I "$TMP/compare.py" "$TMP/$STAMP/manifest.json" "portal=$TMP/control-trunc.txt"; echo "control B truncated file: exit $? (must be 1)"

echo "##STEP 25"
whoami && docker exec pwb-restore-drill createdb -U postgres control_empty
docker exec -i pwb-restore-drill psql -X -q -tA -U postgres -d control_empty < "$TMP/count.sql" > "$TMP/control-empty.txt" 2>/dev/null
python3 -I "$TMP/compare.py" "$TMP/$STAMP/manifest.json" "portal=$TMP/control-empty.txt"; echo "control C empty database: exit $? (must be 1)"

echo "##STEP 26"
whoami && docker rm -f -v pwb-restore-drill > /dev/null 2>&1; [ -n "$TMP" ] && rm -rf "$TMP"
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION AWS_REQUEST_CHECKSUM_CALCULATION AWS_RESPONSE_CHECKSUM_VALIDATION COPY1_BUCKET COPY1_ENDPOINT COPY1_REGION EXPECTED_SHA256 NEWEST_KEY GOT_SHA256
echo "clean up done"

echo "##STEP 27"
whoami && docker ps -a --filter name=pwb-restore-drill --format '{{.Names}}'; ls -d "$TMP" 2>&1 | tail -n 1

