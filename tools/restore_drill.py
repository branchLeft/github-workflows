#!/usr/bin/env python3
"""Restore drill for ops1's control-plane backup: Desk card steps 7 to 30 in one run, without Docker.

The owner runs it on their Mac from a checkout at a merged commit (branchLeft/workspace#1867):

    python3 -I tools/restore_drill.py --bucket BUCKET --endpoint https://ENDPOINT --region REGION

It fetches the newest copy-1 object, checks its digest, decrypts it with the estate age identity,
starts a throwaway PostgreSQL 17 cluster that listens on a unix socket only (no TCP), restores both
dumps, compares row counts with the manifest and runs three controls that must fail. It exits 0
only on PASS, and always stops the cluster and removes the temp folder.

Secrets are typed at getpass prompts. They reach aws through its environment and age through a
file in the 0700 temp folder, never through argv, output or a log. The output has no secret in it.
Stdlib only. Needs python3 3.12, PostgreSQL 17 (its bin folder, --pg-bin), age and aws on PATH.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import gzip
import hashlib
import hmac
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import IO, Final

DEFAULT_PG_BIN: Final = "/opt/homebrew/opt/postgresql@17/bin"
SOCKET_ROOT: Final = "/tmp"  # noqa: S108 # short on purpose: a unix socket path must stay under 104 bytes
SOCKET_NAME: Final = ".s.PGSQL.5432"
SOCKET_PATH_LIMIT: Final = 104
PREFIX: Final = "state/ops1-control-plane/generations/"
OBJECT_SUFFIX: Final = "/control-plane.tar.age"
OBJECT_NAME: Final = "control-plane.tar.age"
DATABASES: Final = ("portal", "zitadel")
AGE_IDENTITY_PREFIX: Final = "AGE-SECRET-KEY-1"
DIGEST_RE: Final = re.compile(r"[0-9a-f]{64}")
COUNT_SQL: Final = """SELECT n.nspname || '.' || c.relname || '|' ||
 (xpath('/row/c/text()', query_to_xml(format(
 'SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
AND n.nspname NOT IN ('pg_catalog', 'information_schema')
AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%' ORDER BY 1;
"""


# ---------- pure parts (unit tested) ----------


def normalise_digest(raw: str) -> str | None:
    """The digest as lower-case hex, or None when it is not 64 hex characters."""
    value = raw.strip().lower()
    return value if DIGEST_RE.fullmatch(value) else None


def digests_equal(got: str, expected: str) -> bool:
    return hmac.compare_digest(got.encode(), expected.encode())


def newest_object_key(keys: Iterable[str]) -> str | None:
    """The last control-plane object key under the prefix, in key order. Stamps sort as UTC times."""
    found = sorted(k for k in keys if k.startswith(PREFIX) and k.endswith(OBJECT_SUFFIX))
    return found[-1] if found else None


def stamp_of(key: str) -> str:
    return pathlib.PurePosixPath(key).parent.name


def pg_version_ok(version_line: str, major: str = "17") -> bool:
    """True for a line such as 'postgres (PostgreSQL) 17.6 (Homebrew)' when major is 17."""
    pattern = r"postgres \(PostgreSQL\) " + re.escape(major) + r"\.\d+"
    return re.match(pattern, version_line.strip()) is not None


def postgresql_conf_lines(sock_dir: str) -> str:
    """Settings appended to the throwaway cluster's config: unix socket only, no TCP listener.

    Raises:
        ValueError: the socket folder path holds a quote, which the config cannot carry.
    """
    if "'" in sock_dir:
        raise ValueError
    return f"\nlisten_addresses = ''\nunix_socket_directories = '{sock_dir}'\nfsync = off\n"


def parse_counts(text: str) -> dict[str, int] | None:
    """Lines of 'schema.table|rows'. None when a line is malformed."""
    counts: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        table, sep, rows = line.rpartition("|")
        if not sep or not rows.isdigit():
            return None
        counts[table] = int(rows)
    return counts


@dataclass(frozen=True)
class DumpEntry:
    file: str
    sha256: str
    tables: dict[str, int]


def _as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError
    return {str(k): v for k, v in value.items()}


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError
    return value


def parse_manifest(text: str) -> dict[str, DumpEntry]:
    """The manifest's databases.

    Raises:
        TypeError: a field has the wrong type.
        KeyError: a field is missing.
        json.JSONDecodeError: the text is not JSON.
    """
    root = _as_dict(json.loads(text))
    entries: dict[str, DumpEntry] = {}
    for name, raw in _as_dict(root["databases"]).items():
        entry = _as_dict(raw)
        file_name = entry["file"]
        digest = entry["sha256"]
        if not isinstance(file_name, str) or not isinstance(digest, str):
            raise TypeError
        tables = {str(t): _as_int(n) for t, n in _as_dict(entry["tables"]).items()}
        entries[name] = DumpEntry(file_name, digest.lower(), tables)
    return entries


@dataclass(frozen=True)
class Verdict:
    passed: bool
    line: str


def compare_db(
    db: str,
    dump_ok: bool,
    recorded: Mapping[str, int],
    restored: Mapping[str, int] | None,
) -> Verdict:
    """Compare one restored database with its manifest entry. Every failure names its reason."""
    if not dump_ok:
        return Verdict(False, f"{db}: FAIL the dump file does not match its digest in the manifest")
    if restored is None:
        return Verdict(False, f"{db}: FAIL the restored counts could not be read")
    if not restored:
        return Verdict(False, f"{db}: FAIL the restored database has no tables")
    if set(restored) != set(recorded):
        missing = len(set(recorded) - set(restored))
        extra = len(set(restored) - set(recorded))
        return Verdict(False, f"{db}: FAIL table set differs ({missing} missing, {extra} extra)")
    differing = [t for t in recorded if recorded[t] != restored[t]]
    if differing:
        return Verdict(False, f"{db}: FAIL row count differs in {len(differing)} table(s)")
    total_rows = sum(recorded.values())
    return Verdict(True, f"{db}: PASS {len(recorded)} tables, {total_rows} rows, equal to manifest")


def control_line(letter: str, name: str, verdict: Verdict) -> tuple[str, bool]:
    """The control's report line, and whether it failed as it must (exit 1)."""
    code = 0 if verdict.passed else 1
    return f"control {letter} {name}: exit {code} (must be 1)", code == 1


@dataclass
class Outcome:
    lines: list[str] = field(default_factory=list)
    server_started: bool = False
    digest_ok: bool = False
    loads_ok: bool = False
    compares_ok: bool = False
    controls_ok: bool = False
    clean_ok: bool = False

    def passed(self) -> bool:
        return self.digest_ok and self.loads_ok and self.compares_ok and self.controls_ok and self.clean_ok


def _without_prefix(prefix: str) -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(prefix)}


def aws_env(key_id: str, secret: str, region: str) -> dict[str, str]:
    """The environment for aws: the os environment without any AWS_ setting, plus the read key."""
    env = _without_prefix("AWS_")
    env.update(
        {
            "AWS_ACCESS_KEY_ID": key_id,
            "AWS_SECRET_ACCESS_KEY": secret,
            "AWS_DEFAULT_REGION": region,
            "AWS_REQUEST_CHECKSUM_CALCULATION": "when_required",
            "AWS_RESPONSE_CHECKSUM_VALIDATION": "when_required",
        }
    )
    return env


def pg_env() -> dict[str, str]:
    """The environment for PostgreSQL tools: no PG* setting from the user can redirect them."""
    return _without_prefix("PG")


# ---------- effects ----------


@dataclass(frozen=True)
class Pg:
    """One throwaway cluster: its binaries, data folder and the socket folder."""

    bin_dir: pathlib.Path
    data: pathlib.Path
    sock: pathlib.Path

    def tool(self, name: str) -> str:
        return str(self.bin_dir / name)


def run(
    argv: list[str],
    env: Mapping[str, str] | None = None,
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        argv,
        input=stdin,
        capture_output=True,
        env=None if env is None else dict(env),
        check=False,
    )


def pg_run(pg: Pg, name: str, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return run([pg.tool(name), *args], env=pg_env(), stdin=stdin)


def psql_args(pg: Pg, db: str, *extra: str) -> list[str]:
    return ["-X", "-q", "-h", str(pg.sock), "-U", "postgres", "-d", db, *extra]


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_source(source: pathlib.Path, gzipped: bool, dst: IO[bytes]) -> None:
    if gzipped:
        with gzip.open(source, "rb") as gz:
            shutil.copyfileobj(gz, dst)
    else:
        with source.open("rb") as plain:
            shutil.copyfileobj(plain, dst)


def check_pg(bin_dir: pathlib.Path, major: str = "17") -> str | None:
    """None when the folder holds PostgreSQL of the given major; otherwise a plain reason."""
    if not (bin_dir / "postgres").is_file():
        return f"no PostgreSQL {major} binaries in {bin_dir}"
    proc = run([str(bin_dir / "postgres"), "--version"], env=pg_env())
    line = proc.stdout.decode(errors="replace").strip()
    if proc.returncode != 0 or not pg_version_ok(line, major):
        return f"{bin_dir}/postgres is not PostgreSQL {major}"
    return None


def socket_path_fits(sock_dir: pathlib.Path) -> bool:
    return len(str(sock_dir / SOCKET_NAME).encode()) < SOCKET_PATH_LIMIT


def start_server(pg: Pg, tmp: pathlib.Path, out: Outcome) -> str | None:
    """Start the throwaway cluster on its socket only. Returns the server version, or None."""
    if not socket_path_fits(pg.sock):
        return None
    init = pg_run(pg, "initdb", "-D", str(pg.data), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-sync")
    if init.returncode != 0:
        return None
    with (pg.data / "postgresql.conf").open("a") as conf:
        conf.write(postgresql_conf_lines(str(pg.sock)))
    out.server_started = True
    started = pg_run(pg, "pg_ctl", "-D", str(pg.data), "-l", str(tmp / "postgres.log"), "-w", "-t", "60", "start")
    if started.returncode != 0:
        return None
    shown = pg_run(pg, "psql", *psql_args(pg, "postgres", "-tAc", "show server_version"))
    if shown.returncode != 0:
        return None
    return shown.stdout.decode(errors="replace").strip()


def stop_server(pg: Pg) -> bool:
    """True when the cluster is stopped (or was never started)."""
    if not pg.data.exists():
        return True
    if pg_run(pg, "pg_ctl", "-D", str(pg.data), "-m", "immediate", "-w", "stop").returncode == 0:
        return True
    return pg_run(pg, "pg_ctl", "-D", str(pg.data), "status").returncode == 3


def create_db(pg: Pg, db: str) -> bool:
    return pg_run(pg, "createdb", "-h", str(pg.sock), "-U", "postgres", db).returncode == 0


def load_db(pg: Pg, db: str, source: pathlib.Path, gzipped: bool) -> bool:
    """Stream a dump into psql, stopping at the first error. False on any error."""
    if not create_db(pg, db):
        return False
    proc = subprocess.Popen(  # noqa: S603
        [pg.tool("psql"), *psql_args(pg, db, "-v", "ON_ERROR_STOP=1")],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=pg_env(),
    )
    stdin = proc.stdin
    if stdin is None:
        proc.wait()
        return False
    copy_ok = True
    try:
        _copy_source(source, gzipped, stdin)
    except BrokenPipeError:
        copy_ok = False  # psql stopped reading at its first error
    except (OSError, EOFError):
        copy_ok = False  # the dump itself could not be read
    with contextlib.suppress(BrokenPipeError):
        stdin.close()
    return proc.wait() == 0 and copy_ok


def restored_counts(pg: Pg, db: str) -> dict[str, int] | None:
    proc = pg_run(pg, "psql", *psql_args(pg, db, "-tA"), stdin=COUNT_SQL.encode())
    if proc.returncode != 0:
        return None
    return parse_counts(proc.stdout.decode(errors="replace"))


def write_identity(tmp: pathlib.Path, identity: str) -> pathlib.Path:
    path = tmp / "estate-identity.txt"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(identity + "\n")
    return path


def clean_up(pg: Pg, tmp: pathlib.Path, out: Outcome) -> bool:
    server_ok = (not out.server_started) or stop_server(pg)
    try:
        if tmp.exists():
            shutil.rmtree(tmp)
    except OSError:
        return False
    return server_ok and not tmp.exists()


def clean_socket_root(sock_root: pathlib.Path) -> bool:
    try:
        shutil.rmtree(sock_root)
    except OSError:
        return False
    return not sock_root.exists()


def emit(out: Outcome, line: str) -> None:
    out.lines.append(line)
    print(line, flush=True)


PHASES: Final = (
    "prompts",
    "fetch",
    "digest",
    "decrypt",
    "server",
    "load",
    "compare",
    "controls",
)


def phase(out: Outcome, number: int) -> None:
    emit(out, f"phase {number}/{len(PHASES)}: {PHASES[number - 1]}")


def drill(args: argparse.Namespace, tmp: pathlib.Path, pg: Pg, out: Outcome) -> None:
    phase(out, 1)
    key_id = getpass.getpass("Paste the copy 1 READ key id, then Return: ").strip()
    secret = getpass.getpass("Paste the copy 1 READ key secret, then Return: ").strip()
    expected = normalise_digest(getpass.getpass("Paste the expected sha256 of the newest object, then Return: "))
    identity = getpass.getpass("Paste the estate age identity line (starts AGE-SECRET-KEY-1), then Return: ").strip()
    if expected is None:
        emit(out, "digest: FAIL the expected sha256 is not 64 hex characters")
        return
    if not identity.startswith(AGE_IDENTITY_PREFIX):
        emit(out, "identity: FAIL the line is not an age identity")
        return
    identity_path = write_identity(tmp, identity)
    env = aws_env(key_id, secret, args.region)
    del key_id, secret, identity

    phase(out, 2)
    listing = run(
        [
            "aws", "s3api", "list-objects-v2", "--bucket", args.bucket, "--endpoint-url", args.endpoint,
            "--prefix", PREFIX, "--query", "Contents[].Key", "--output", "json",
        ],
        env=env,
    )
    if listing.returncode != 0:
        emit(out, "newest object: FAIL the bucket could not be listed")
        return
    listed: object = json.loads(listing.stdout.decode() or "null")
    keys = [k for k in listed if isinstance(k, str)] if isinstance(listed, list) else []
    key = newest_object_key(keys)
    if key is None:
        emit(out, "newest object: none found")
        return
    stamp = stamp_of(key)
    emit(out, f"newest object: {stamp}")

    obj_dir = tmp / "object"
    obj_dir.mkdir(mode=0o700)
    obj = obj_dir / OBJECT_NAME
    fetched = run(
        ["aws", "s3api", "get-object", "--bucket", args.bucket, "--endpoint-url", args.endpoint, "--key", key, str(obj)],
        env=env,
    )
    if fetched.returncode != 0:
        emit(out, "fetch: FAIL the object could not be downloaded")
        return
    phase(out, 3)
    if not digests_equal(sha256_file(obj), expected):
        emit(out, "digest: FAIL the object does not match the expected sha256")
        return
    out.digest_ok = True
    emit(out, "digest: PASS")

    phase(out, 4)
    tar_path = tmp / "control-plane.tar"
    decrypted = run(["age", "-d", "-i", str(identity_path), "-o", str(tar_path), str(obj)])
    if decrypted.returncode != 0:
        emit(out, "decrypt: FAIL age could not open the object with the identity")
        return
    unpacked = tmp / "unpacked"
    unpacked.mkdir(mode=0o700)
    untarred = run(["tar", "-xf", str(tar_path), "-C", str(unpacked)])
    stamp_dir = unpacked / stamp
    needed = ("manifest.json", "portal.sql.gz", "zitadel.sql.gz")
    if untarred.returncode != 0 or not all((stamp_dir / n).is_file() for n in needed):
        emit(out, "unpack: FAIL the object does not hold the manifest and both dumps")
        return
    entries = parse_manifest((stamp_dir / "manifest.json").read_text())
    if any(db not in entries for db in DATABASES):
        emit(out, "manifest: FAIL a database is missing from the manifest")
        return

    phase(out, 5)
    version = start_server(pg, tmp, out)
    emit(out, f"server: {version}" if version else "server: FAIL not-ready")
    if version is None or not version.startswith(f"{args.pg_major}."):
        return

    phase(out, 6)
    loads = [load_db(pg, db, stamp_dir / entries[db].file, gzipped=True) for db in DATABASES]
    for db, ok in zip(DATABASES, loads):
        emit(out, f"load {db}: {'PASS' if ok else 'FAIL'}")
    out.loads_ok = all(loads)
    if not out.loads_ok:
        return

    phase(out, 7)
    dump_ok = {db: sha256_file(stamp_dir / entries[db].file) == entries[db].sha256 for db in DATABASES}
    verdicts = {
        db: compare_db(db, dump_ok[db], entries[db].tables, restored_counts(pg, db)) for db in DATABASES
    }
    for db in DATABASES:
        emit(out, verdicts[db].line)
    out.compares_ok = all(v.passed for v in verdicts.values())
    emit(out, f"compare: exit {0 if out.compares_ok else 1}")
    if not out.compares_ok:
        return

    phase(out, 8)
    # Control A: the zitadel dump, compared with the portal manifest entry. Must fail.
    load_db(pg, "control_wrong", stamp_dir / entries["zitadel"].file, gzipped=True)
    line_a, ok_a = control_line(
        "A", "wrong file",
        compare_db("portal", dump_ok["portal"], entries["portal"].tables, restored_counts(pg, "control_wrong")),
    )
    # Control B: the portal dump cut in half, compared with the portal manifest entry. Must fail.
    plain = tmp / "control-truncated-portal.sql"
    with plain.open("wb") as dst:
        _copy_source(stamp_dir / entries["portal"].file, True, dst)
    os.truncate(plain, plain.stat().st_size // 2)
    load_db(pg, "control_trunc", plain, gzipped=False)
    line_b, ok_b = control_line(
        "B", "truncated file",
        compare_db("portal", dump_ok["portal"], entries["portal"].tables, restored_counts(pg, "control_trunc")),
    )
    # Control C: an empty database, compared with the portal manifest entry. Must fail.
    create_db(pg, "control_empty")
    line_c, ok_c = control_line(
        "C", "empty database",
        compare_db("portal", dump_ok["portal"], entries["portal"].tables, restored_counts(pg, "control_empty")),
    )
    for line in (line_a, line_b, line_c):
        emit(out, line)
    out.controls_ok = ok_a and ok_b and ok_c


def preflight(args: argparse.Namespace) -> bool:
    """Check every assumption of the run at once. One line per item; True only when all are ok."""
    checks: list[tuple[str, str | None]] = []
    checks.append(("python", None))
    user = getpass.getuser()
    checks.append(("account", None if user == args.expect_account else f"run as {args.expect_account}, not {user}"))
    key = pathlib.Path(args.login_key) if args.login_key else None
    checks.append(("login key", "no --login-key given" if key is None else (None if key.is_file() else f"no login key at {key}")))
    pg_problem = check_pg(pathlib.Path(args.pg_bin), args.pg_major)
    checks.append((f"PostgreSQL {args.pg_major}", pg_problem and f"{pg_problem}; run: brew install postgresql@{args.pg_major}"))
    age_path = shutil.which("age")
    checks.append(("age", None if age_path else "run: brew install age"))
    aws_path = shutil.which("aws")
    checks.append(("aws", None if aws_path else "install the AWS CLI version 2"))
    free = shutil.disk_usage(tempfile.gettempdir()).free
    checks.append(("free disk for the temp folder", None if free > 1_000_000_000 else f"{free} bytes free; need 1 GB"))
    all_ok = True
    for name, problem in checks:
        if name == "python":
            print(f"ok: python {sys.version.split()[0]}", flush=True)
        elif problem is None:
            print(f"ok: {name}", flush=True)
        else:
            all_ok = False
            print(f"MISSING: {name}: {problem}", flush=True)
    return all_ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bucket", help="copy 1 bucket name, from the card")
    parser.add_argument("--endpoint", help="copy 1 endpoint URL, from the card")
    parser.add_argument("--region", help="copy 1 region, from the card")
    parser.add_argument("--pg-bin", default=DEFAULT_PG_BIN, help="folder with PostgreSQL binaries")
    parser.add_argument("--pg-major", default="17", help="rehearsal only: the card never passes this")
    parser.add_argument("--login-key", help="path of the administrator's login key, from the card")
    parser.add_argument("--expect-account", default="administrator", help="the account the run must use")
    parser.add_argument("--preflight", action="store_true", help="check the run's assumptions and stop")
    args = parser.parse_args(argv)
    bin_dir = pathlib.Path(args.pg_bin)
    if args.preflight:
        return 0 if preflight(args) else 1
    if not (args.bucket and args.region and args.endpoint and args.endpoint.startswith("https://")):
        parser.error("--bucket, --region and an https:// --endpoint are required")
    refusal = check_pg(bin_dir, args.pg_major)
    if refusal is not None:
        print(f"refused: {refusal}", flush=True)
        return 2

    out = Outcome()
    emit(out, f"account: {getpass.getuser()}")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pwb-restore-drill."))
    sock_root = pathlib.Path(tempfile.mkdtemp(prefix="pwbs-", dir=SOCKET_ROOT))
    pg = Pg(bin_dir=bin_dir, data=tmp / "pgdata", sock=sock_root)
    emit(out, "temp dir ready")
    try:
        drill(args, tmp, pg, out)
    except (TypeError, ValueError, KeyError, OSError) as exc:
        emit(out, f"stopped: FAIL {type(exc).__name__} while running the drill")
    finally:
        out.clean_ok = clean_up(pg, tmp, out) and clean_socket_root(sock_root)
        emit(out, f"clean up: {'done' if out.clean_ok else 'FAIL'}")
    result = "PASS" if out.passed() else "FAIL"
    emit(out, f"drill result: {result}")
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
