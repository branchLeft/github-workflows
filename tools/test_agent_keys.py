"""Tests for tools/agent_keys.py, run against fake ssh-agent and ssh-add programs.

The fakes are Python scripts placed first on PATH. They keep the agent's
identities in a state file, record the argument list of every call, and
refuse a key whose text contains BADKEY. No real agent or host is involved.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
HELPER = TOOLS / "agent_keys.py"

FAKE_AGENT = textwrap.dedent(
    """\
    #!{python}
    import os, sys
    state = os.environ["FAKE_STATE"]
    log = os.environ["FAKE_LOG"]
    with open(log, "a") as f:
        f.write("agent " + " ".join(sys.argv[1:]) + "\\n")
    if sys.argv[1:] == ["-s"]:
        print("SSH_AUTH_SOCK=/fake/agent.sock; export SSH_AUTH_SOCK;")
        print("SSH_AGENT_PID=" + os.environ["FAKE_PID"] + "; export SSH_AGENT_PID;")
        open(state, "w").close()
        sys.exit(0)
    sys.exit(2)
    """
)

FAKE_ADD = textwrap.dedent(
    """\
    #!{python}
    import hashlib, os, sys
    state = os.environ["FAKE_STATE"]
    log = os.environ["FAKE_LOG"]
    with open(log, "a") as f:
        f.write("add " + " ".join(sys.argv[1:]) + "\\n")
    lines = open(state).read().splitlines() if os.path.exists(state) else []
    if sys.argv[1:] == ["-L"]:
        if not lines:
            print("The agent has no identities.")
            sys.exit(1)
        print("\\n".join(lines))
        sys.exit(0)
    if sys.argv[1:] == ["-"]:
        text = sys.stdin.read()
        if "BADKEY" in text:
            print("Load failed for a private key", file=sys.stderr)
            sys.exit(1)
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        lines.append("ssh-ed25519 AAAA" + digest + " fake-comment")
        open(state, "w").write("\\n".join(lines) + "\\n")
        sys.exit(0)
    sys.exit(2)
    """
)

KEY_ONE = "-----BEGIN OPENSSH PRIVATE KEY-----\nONEKEYBODYLINE0123456789\n-----END OPENSSH PRIVATE KEY-----"
KEY_TWO = "-----BEGIN OPENSSH PRIVATE KEY-----\nTWOKEYBODYLINE0123456789\n-----END OPENSSH PRIVATE KEY-----"


class AgentKeysTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.work = self.root / "work"
        self.state = self.root / "state"
        self.log = self.root / "calls.log"
        self.github_env = self.root / "github_env"
        self.github_env.write_text("", encoding="utf-8")
        for name, body in (("ssh-agent", FAKE_AGENT), ("ssh-add", FAKE_ADD)):
            path = self.bin / name
            path.write_text(body.format(python=sys.executable), encoding="utf-8")
            path.chmod(0o755)
        self.victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])

    def tearDown(self) -> None:
        if self.victim.poll() is None:
            self.victim.kill()
        self.victim.wait()
        self._dir.cleanup()

    def run_helper(
        self, args: list[str], env_extra: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(self.state),
            "FAKE_LOG": str(self.log),
            "FAKE_PID": str(self.victim.pid),
            "GITHUB_ENV": str(self.github_env),
        }
        env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(HELPER), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def pub(self, name: str) -> str:
        return (self.work / f"{name}.pub").read_text(encoding="utf-8")

    def test_each_key_gets_a_public_file_and_nothing_else_is_written(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "id=ONE", "--key", "jump_id=TWO"],
            {"ONE": KEY_ONE, "TWO": KEY_TWO},
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["id.pub", "jump_id.pub"])
        self.assertTrue(self.pub("id").startswith("ssh-ed25519 AAAA"))
        self.assertNotEqual(self.pub("id"), self.pub("jump_id"))

    def test_no_private_key_text_reaches_disk_argv_or_plain_output(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "id=ONE"],
            {"ONE": KEY_ONE},
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(
                    "ONEKEYBODYLINE", path.read_text(encoding="utf-8", errors="replace"), path
                )
        self.assertNotIn("ONEKEYBODYLINE", self.log.read_text(encoding="utf-8"))
        for line in done.stdout.splitlines():
            self.assertTrue(line == "" or line.startswith("::add-mask::"), line)

    def test_the_agent_socket_and_pid_are_exported_for_later_steps(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "id=ONE"], {"ONE": KEY_ONE}
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        exported = self.github_env.read_text(encoding="utf-8")
        self.assertIn("SSH_AUTH_SOCK=/fake/agent.sock\n", exported)
        self.assertIn(f"SSH_AGENT_PID={self.victim.pid}\n", exported)

    def test_an_empty_key_variable_is_skipped(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "id=ONE", "--key", "jump_id=TWO"],
            {"ONE": KEY_ONE, "TWO": ""},
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([p.name for p in self.work.iterdir()], ["id.pub"])

    def test_a_key_the_agent_refuses_stops_the_helper_without_its_text(self) -> None:
        bad = "-----BEGIN OPENSSH PRIVATE KEY-----\nBADKEY0123456789abcdef\n-----END OPENSSH PRIVATE KEY-----"
        done = self.run_helper(["start", "--dir", str(self.work), "--key", "id=BAD"], {"BAD": bad})
        self.assertEqual(done.returncode, 1)
        self.assertIn("could not be loaded", done.stdout)
        plain = [line for line in done.stdout.splitlines() if not line.startswith("::add-mask::")]
        self.assertNotIn("BADKEY", "\n".join(plain) + done.stderr)

    def test_a_malformed_key_spec_is_refused(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "Bad Name=ONE"], {"ONE": KEY_ONE}
        )
        self.assertEqual(done.returncode, 1)
        self.assertIn("NAME=ENVVAR", done.stdout)

    def test_stop_ends_the_agent_and_removes_the_public_files(self) -> None:
        done = self.run_helper(
            ["start", "--dir", str(self.work), "--key", "id=ONE"], {"ONE": KEY_ONE}
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        stopped = self.run_helper(
            ["stop", "--dir", str(self.work)], {"SSH_AGENT_PID": str(self.victim.pid)}
        )
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(list(self.work.glob("*.pub")), [])
        self.victim.wait(timeout=10)
        self.assertEqual(self.victim.returncode, -signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
