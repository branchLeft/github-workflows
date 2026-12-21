"""Unit tests for the pure parts of tools/restore_drill.py: digest, newest key, counts, comparison, controls, result."""

from __future__ import annotations

import json
import unittest

import restore_drill as rd

DIGEST = "a" * 64
RECORDED = {"public.tenants": 2, "public.users_t": 3}


def manifest_text(tables: dict[str, int] | None = None, digest: str = DIGEST) -> str:
    return json.dumps(
        {
            "databases": {
                "portal": {"file": "portal.sql.gz", "sha256": digest, "tables": tables or RECORDED},
                "zitadel": {"file": "zitadel.sql.gz", "sha256": digest, "tables": {"public.instances": 1}},
            }
        }
    )


class DigestTests(unittest.TestCase):
    def test_normalise_accepts_64_hex_and_lowercases(self) -> None:
        self.assertEqual(rd.normalise_digest(f"  {DIGEST.upper()}\n"), DIGEST)

    def test_normalise_rejects_other_lengths_and_characters(self) -> None:
        self.assertIsNone(rd.normalise_digest("a" * 63))
        self.assertIsNone(rd.normalise_digest("g" * 64))
        self.assertIsNone(rd.normalise_digest(""))

    def test_digests_equal_is_exact(self) -> None:
        self.assertTrue(rd.digests_equal(DIGEST, DIGEST))
        self.assertFalse(rd.digests_equal(DIGEST, "b" * 64))
        self.assertFalse(rd.digests_equal(DIGEST, DIGEST[:-1]))


class NewestKeyTests(unittest.TestCase):
    def test_picks_the_latest_stamp_and_ignores_other_objects(self) -> None:
        keys = [
            "state/ops1-control-plane/generations/20261218T020000Z/control-plane.tar.age",
            "state/ops1-control-plane/generations/20261219T020000Z/control-plane.tar.age",
            "state/ops1-control-plane/generations/20261220T020000Z/manifest.json",
            "state/other/generations/20261221T020000Z/control-plane.tar.age",
        ]
        newest = rd.newest_object_key(keys)
        self.assertEqual(newest, keys[1])
        self.assertEqual(rd.stamp_of(keys[1]), "20261219T020000Z")

    def test_none_when_nothing_matches(self) -> None:
        self.assertIsNone(rd.newest_object_key([]))
        self.assertIsNone(rd.newest_object_key(["state/ops1-control-plane/generations/x/other.tar.age"]))


class ServerTests(unittest.TestCase):
    def test_pg_version_must_be_17(self) -> None:
        self.assertTrue(rd.pg_version_ok("postgres (PostgreSQL) 17.6"))
        self.assertTrue(rd.pg_version_ok("postgres (PostgreSQL) 17.6 (Homebrew)"))
        self.assertFalse(rd.pg_version_ok("postgres (PostgreSQL) 14.17 (Homebrew)"))
        self.assertTrue(rd.pg_version_ok("postgres (PostgreSQL) 14.17 (Homebrew)", major="14"))
        self.assertFalse(rd.pg_version_ok("postgres (PostgreSQL) 14.19"))
        self.assertFalse(rd.pg_version_ok("postgres (PostgreSQL) 170"))
        self.assertFalse(rd.pg_version_ok(""))

    def test_conf_is_socket_only(self) -> None:
        conf = rd.postgresql_conf_lines("/private/var/work/x/sock")
        self.assertIn("listen_addresses = ''", conf)
        self.assertIn("unix_socket_directories = '/private/var/work/x/sock'", conf)

    def test_conf_refuses_a_quote_in_the_path(self) -> None:
        with self.assertRaises(ValueError):
            rd.postgresql_conf_lines("/private/var/work/a'b")


class CountsTests(unittest.TestCase):
    def test_parses_schema_table_rows(self) -> None:
        self.assertEqual(rd.parse_counts("public.tenants|2\npublic.users_t|3\n"), RECORDED)

    def test_empty_output_is_no_tables(self) -> None:
        self.assertEqual(rd.parse_counts(""), {})

    def test_malformed_line_is_unreadable(self) -> None:
        self.assertIsNone(rd.parse_counts("public.tenants|two\n"))
        self.assertIsNone(rd.parse_counts("no separator here\n"))


class ManifestTests(unittest.TestCase):
    def test_parses_both_databases(self) -> None:
        entries = rd.parse_manifest(manifest_text())
        self.assertEqual(entries["portal"].file, "portal.sql.gz")
        self.assertEqual(entries["portal"].tables, RECORDED)
        self.assertEqual(entries["zitadel"].tables, {"public.instances": 1})

    def test_rejects_a_wrong_shape(self) -> None:
        with self.assertRaises(TypeError):
            rd.parse_manifest(json.dumps({"databases": {"portal": {"file": "p", "sha256": DIGEST, "tables": {"t": "2"}}}}))
        with self.assertRaises(TypeError):
            rd.parse_manifest("[]")


class CompareTests(unittest.TestCase):
    def test_equal_counts_pass(self) -> None:
        v = rd.compare_db("portal", True, RECORDED, dict(RECORDED))
        self.assertTrue(v.passed)
        self.assertEqual(v.line, "portal: PASS 2 tables, 5 rows, equal to manifest")

    def test_dump_digest_mismatch_fails(self) -> None:
        self.assertFalse(rd.compare_db("portal", False, RECORDED, dict(RECORDED)).passed)

    def test_unreadable_counts_fail(self) -> None:
        self.assertFalse(rd.compare_db("portal", True, RECORDED, None).passed)

    def test_no_tables_fails(self) -> None:
        v = rd.compare_db("portal", True, RECORDED, {})
        self.assertFalse(v.passed)
        self.assertIn("has no tables", v.line)

    def test_table_set_difference_fails(self) -> None:
        v = rd.compare_db("portal", True, RECORDED, {"public.instances": 1})
        self.assertFalse(v.passed)
        self.assertIn("table set differs (2 missing, 1 extra)", v.line)

    def test_row_count_difference_fails(self) -> None:
        v = rd.compare_db("portal", True, RECORDED, {"public.tenants": 2, "public.users_t": 4})
        self.assertFalse(v.passed)
        self.assertIn("row count differs in 1 table(s)", v.line)


class ControlTests(unittest.TestCase):
    def test_a_failing_compare_is_exit_1_and_good(self) -> None:
        bad = rd.compare_db("portal", True, RECORDED, {})
        line, good = rd.control_line("C", "empty database", bad)
        self.assertEqual(line, "control C empty database: exit 1 (must be 1)")
        self.assertTrue(good)

    def test_a_passing_compare_is_exit_0_and_not_good(self) -> None:
        line, good = rd.control_line("A", "wrong file", rd.compare_db("portal", True, RECORDED, dict(RECORDED)))
        self.assertEqual(line, "control A wrong file: exit 0 (must be 1)")
        self.assertFalse(good)


class ResultTests(unittest.TestCase):
    def all_true(self) -> rd.Outcome:
        return rd.Outcome(digest_ok=True, loads_ok=True, compares_ok=True, controls_ok=True, clean_ok=True)

    def test_pass_needs_every_gate(self) -> None:
        self.assertTrue(self.all_true().passed())
        for gate in ("digest_ok", "loads_ok", "compares_ok", "controls_ok", "clean_ok"):
            out = self.all_true()
            setattr(out, gate, False)
            self.assertFalse(out.passed(), gate)

    def test_aws_env_drops_profile_and_sets_the_read_key(self) -> None:
        env = rd.aws_env("KEYID", "SECRET", "fsn1")
        self.assertEqual(env["AWS_ACCESS_KEY_ID"], "KEYID")
        self.assertEqual(env["AWS_DEFAULT_REGION"], "fsn1")
        self.assertEqual(env["AWS_REQUEST_CHECKSUM_CALCULATION"], "when_required")
        self.assertNotIn("AWS_PROFILE", env)
        self.assertNotIn("AWS_SESSION_TOKEN", env)


if __name__ == "__main__":
    unittest.main()
