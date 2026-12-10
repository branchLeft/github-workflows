"""Can Lima start a virtual machine on a GitHub-hosted macOS runner? Record what happens.

Run by the probe job of the rehearsal workflow. It tries the same machine shape the test runner
uses (vz, aarch64, 4 CPUs, 6 GiB, 30 GiB, no mounts) and then qemu, each with a time limit, and
writes what it saw to the job summary. It never fails the job: the answer, either way, is the
result. It reads no secret and starts nothing outside its own temporary folder.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

IMAGE = (
    "https://cloud-images.ubuntu.com/releases/noble/release-20261017/"
    "ubuntu-24.04-server-cloudimg-arm64.img"
)
DIGEST = "sha256:50e24e1fb79e89116e939d90aa7738f7af48c442fa1bc2510131e0b39c50348e"
YAML = """minimumLimaVersion: 2.0.0
vmType: {vmtype}
arch: aarch64
cpus: 4
memory: 6GiB
disk: 30GiB
images:
  - location: "{image}"
    arch: aarch64
    digest: "{digest}"
mounts: []
plain: true
containerd: {{system: false, user: false}}
user: {{name: lima, comment: lima, home: /home/lima, shell: /bin/bash, passwordlessSudo: true}}
ssh: {{loadDotSSHPubKeys: false, forwardAgent: false, forwardX11: false}}
propagateProxyEnv: false
upgradePackages: false
"""


@dataclass
class Result:
    label: str
    command: str
    rc: int
    seconds: float
    tail: str


def run(label: str, argv: list[str], timeout: float, env: dict[str, str]) -> Result:
    started = time.monotonic()
    print(f"::group::{label}: {' '.join(argv)}", flush=True)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env,
                              stdin=subprocess.DEVNULL,
                              check=False)
        rc, out = proc.returncode, proc.stdout + proc.stderr
    except subprocess.TimeoutExpired as exc:
        rc = 124
        raw = (exc.stdout or b"") + (exc.stderr or b"")
        out = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        out += f"\n[stopped after {timeout:.0f} seconds]"
    except FileNotFoundError as exc:
        rc, out = 127, str(exc)
    seconds = time.monotonic() - started
    lines = out.strip().splitlines()
    print("\n".join(lines[-60:]), flush=True)
    print(f"exit={rc} seconds={seconds:.0f}", flush=True)
    print("::endgroup::", flush=True)
    return Result(label, " ".join(argv), rc, seconds, "\n".join(lines[-12:]))


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="lima-probe-"))
    # Lima's own socket paths must stay under 104 characters, so its home is short.
    lima_home = Path("/private/tmp/lh")
    lima_home.mkdir(exist_ok=True)
    env = {**os.environ, "LIMA_HOME": str(lima_home), "HOMEBREW_NO_AUTO_UPDATE": "1"}
    results: list[Result] = []
    for label, argv in (
        ("hypervisor support", ["/usr/sbin/sysctl", "kern.hv_support"]),
        ("cpu", ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]),
        ("os", ["/usr/bin/sw_vers"]),
        ("install lima", ["brew", "install", "lima"]),
        ("install qemu", ["brew", "install", "qemu"]),
        ("lima version", ["limactl", "--version"]),
    ):
        results.append(run(label, argv, 900.0, env))
    for vmtype in ("vz", "qemu"):
        path = work / f"{vmtype}.yaml"
        path.write_text(YAML.format(vmtype=vmtype, image=IMAGE, digest=DIGEST))
        results.append(run(f"start with {vmtype}",
                           ["limactl", "start", "--tty=false", "--timeout=8m", f"--name=probe-{vmtype}",
                            str(path)], 720.0, env))
        errlog = lima_home / f"probe-{vmtype}" / "ha.stderr.log"
        results.append(run(f"host agent error log of the {vmtype} machine",
                           ["/usr/bin/tail", "-n", "12", str(errlog)], 30.0, env))
        results.append(run(f"mounts inside the {vmtype} machine",
                           ["limactl", "shell", f"probe-{vmtype}", "grep", "-c", "-E",
                            " (virtiofs|9p|fuse\\.sshfs) ", "/proc/mounts"], 120.0, env))
        results.append(run(f"stop the {vmtype} machine",
                           ["limactl", "delete", "--force", f"probe-{vmtype}"], 300.0, env))
    lines = ["## Lima on a hosted macOS runner", "", "| step | exit | seconds | last lines |",
             "|---|---|---|---|"]
    for res in results:
        tail = res.tail.replace("|", "\\|").replace("\n", "<br>")[:600]
        lines.append(f"| {res.label} | {res.rc} | {res.seconds:.0f} | {tail} |")
    text = "\n".join(lines)
    print(text, flush=True)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        Path(target).open("a", encoding="utf-8").write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
