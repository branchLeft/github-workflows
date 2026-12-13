"""Four probes for the account move, run on a throwaway GitHub-hosted Mac.

`python3 -B probe.py N` runs probe N (1 to 4). Every check prints one line:
`RESULT pN.name: OK|FAIL|INFO detail`, then its evidence. Account names are invented; every
password is made at run time and never printed. Needs only the runner's passwordless sudo and the
helpers of tools/account_rehearsal (shell.py, standins.py).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

REHEARSAL = Path(__file__).resolve().parents[1] / "account_rehearsal"
sys.path.insert(0, str(REHEARSAL))

from shell import Responder, pty_run  # noqa: E402
from standins import make_password  # noqa: E402

PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin"
WORK = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / "account-probes"
WORK.mkdir(parents=True, exist_ok=True)
DOCKER_DMG = {"arm64": "arm64", "x86_64": "amd64"}


def say(line: str) -> None:
    print(line, flush=True)


def one_line(text: str, limit: int = 400) -> str:
    joined = " | ".join(part.strip() for part in text.splitlines() if part.strip())
    return joined[:limit] + ("..." if len(joined) > limit else "")


def result(probe: str, name: str, verdict: str, detail: str) -> None:
    say(f"RESULT {probe}.{name}: {verdict} {detail}")


def sh(argv: Sequence[str], *, timeout: float = 120.0, stdin: str | None = None) -> tuple[int, str]:
    proc = subprocess.run(list(argv), input=stdin, capture_output=True, text=True, cwd="/",
                          check=False, timeout=timeout)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def root(argv: Sequence[str], *, timeout: float = 120.0, stdin: str | None = None) -> tuple[int, str]:
    return sh(["/usr/bin/sudo", "-n", *argv], timeout=timeout, stdin=stdin)


def as_user(user: str, argv: Sequence[str], *, timeout: float = 120.0,
            stdin: str | None = None) -> tuple[int, str]:
    """Run a program as a named account: clean environment, no login shell, no password."""
    return sh(["/usr/bin/sudo", "-n", "-H", "-u", user, "/usr/bin/env", "-i", f"HOME=/Users/{user}",
               f"USER={user}", f"PATH={PATH}", *argv], timeout=timeout, stdin=stdin)


def make_account(name: str, admin: bool) -> str:
    """Make a local account with sysadminctl, answering its password prompts; return the password."""
    password = make_password()
    argv = ["/usr/bin/sudo", "-n", "/usr/sbin/sysadminctl", "-addUser", name,
            "-fullName", f"Probe {name}"]
    argv += ["-admin"] if admin else []
    argv += ["-password", "-"]
    outcome = pty_run(argv, Responder([], password, "runner"), [password], timeout=240.0)
    say(f"ACCOUNT {name} admin={admin} made rc={outcome.rc} prompts={len(outcome.prompts)}")
    if outcome.rc != 0:
        raise SystemExit(f"could not make account {name}: {one_line(outcome.out)}")
    return password


def uid_of(name: str) -> int:
    _, out = sh(["/usr/bin/id", "-u", name])
    return int(out)


def secure_token(name: str) -> str:
    _, out = root(["/usr/sbin/sysadminctl", "-secureTokenStatus", name])
    return one_line(out, 200)


def wait_for(path: Path, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists():
            return True
        time.sleep(5)
    return path.exists()


# ---------------------------------------------------------------- probe 1: the lock

def probe1() -> None:
    p = "p1"
    name = "bprobelock"
    password = make_account(name, admin=True)
    home = Path(f"/Users/{name}")
    keydir = WORK / "p1-keys"
    keydir.mkdir(exist_ok=True)
    keyfile = keydir / "probe_ed25519"
    sh(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(keyfile)])
    pubkey = keyfile.with_suffix(".pub").read_text()

    result(p, "token_before", "INFO", secure_token(name))
    result(p, "admin_before", "INFO", one_line(sh(["/usr/bin/id", "-Gn", name])[1]))

    # Plant: a cron table, an at tab and job, a LaunchAgent, an authorized_keys file.
    cron_src = WORK / "p1-cron.txt"
    cron_src.write_text(f"* * * * * /usr/bin/id -u > /Users/Shared/{name}-cron.txt 2>&1\n")
    rc, out = root(["/usr/bin/crontab", "-u", name, str(cron_src)])
    result(p, "plant_cron", "INFO", f"rc={rc} {one_line(out)}")
    rc, out = as_user(name, ["/usr/bin/at", "now + 1 minute"],
                      stdin=f"/usr/bin/id -u > /Users/Shared/{name}-at.txt\n")
    result(p, "plant_at", "INFO", f"rc={rc} {one_line(out)}")
    agent_dir = home / "Library" / "LaunchAgents"
    plist = (f"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
             f"\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\"><dict>\n"
             f"<key>Label</key><string>com.bprobe.{name}</string>\n"
             f"<key>ProgramArguments</key><array><string>/usr/bin/true</string></array>\n"
             f"<key>RunAtLoad</key><true/>\n</dict></plist>\n")
    root(["/usr/bin/install", "-d", "-m", "755", "-o", name, str(agent_dir)])
    root(["/usr/bin/tee", str(agent_dir / f"com.bprobe.{name}.plist")], stdin=plist)
    root(["/usr/sbin/chown", name, str(agent_dir / f"com.bprobe.{name}.plist")])
    rc, out = root(["/bin/launchctl", "bootstrap", f"gui/{uid_of(name)}",
                    str(agent_dir / f"com.bprobe.{name}.plist")])
    result(p, "plant_launchagent", "INFO",
           f"file in place; bootstrap into gui domain rc={rc} {one_line(out)}")
    ssh_dir = home / ".ssh"
    root(["/usr/bin/install", "-d", "-m", "700", "-o", name, str(ssh_dir)])
    root(["/usr/bin/tee", str(ssh_dir / "authorized_keys")], stdin=pubkey)
    root(["/usr/sbin/chown", name, str(ssh_dir / "authorized_keys")])
    root(["/bin/chmod", "600", str(ssh_dir / "authorized_keys")])
    rc, out = root(["/usr/sbin/systemsetup", "-setremotelogin", "on"])
    result(p, "remote_login_on", "INFO", f"rc={rc} {one_line(out)}")

    def ssh_test() -> tuple[int, str]:
        return sh(["/usr/bin/ssh", "-i", str(keyfile), "-o", "BatchMode=yes", "-o",
                   "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=no", "-o",
                   "UserKnownHostsFile=/dev/null", f"{name}@localhost", "/usr/bin/id", "-un"],
                  timeout=60)

    def auth_tests() -> None:
        rc, _ = sh(["/usr/bin/dscl", ".", "-authonly", name, password])
        result(p, "authonly", "INFO", f"rc={rc}")
        outcome = pty_run(["/usr/bin/su", "-", name, "-c", "/usr/bin/id -un"],
                          Responder([], password, "runner"), [password], timeout=60.0)
        result(p, "su", "INFO", f"rc={outcome.rc} out={one_line(outcome.out)}")
        rc, out = ssh_test()
        result(p, "ssh_localhost", "INFO", f"rc={rc} {one_line(out)}")

    auth_tests()  # baseline, before the lock
    rc, out = root(["/usr/bin/crontab", "-u", name, "-l"])
    result(p, "cron_before_lock", "INFO", one_line(out))
    cron_ran = wait_for(Path(f"/Users/Shared/{name}-cron.txt"), 150)
    at_ran = wait_for(Path(f"/Users/Shared/{name}-at.txt"), 1)
    result(p, "baseline_cron_runs", "INFO", f"ran={cron_ran}")
    result(p, "baseline_at_runs", "INFO", f"ran={at_ran} tab={(Path('/var/at/tabs') / name).exists()}")

    # The lock: out of admin, shell /usr/bin/false, disabled, cron and at tables removed.
    lock_steps = [
        ("out of admin", ["/usr/sbin/dseditgroup", "-o", "edit", "-d", name, "-t", "user", "admin"]),
        ("shell false", ["/usr/bin/dscl", ".", "-create", f"/Users/{name}", "UserShell", "/usr/bin/false"]),
        ("disabled", ["/usr/bin/pwpolicy", "-u", name, "-disableuser"]),
        ("cron table removed", ["/usr/bin/crontab", "-u", name, "-r"]),
        ("at tab removed", ["/bin/rm", "-f", f"/var/at/tabs/{name}"]),
    ]
    for label, argv in lock_steps:
        rc, out = root(argv)
        result(p, f"lock_{label.replace(' ', '_')}", "INFO", f"rc={rc} {one_line(out)}")
    result(p, "policy_after_lock", "INFO", one_line(root(["/usr/bin/pwpolicy", "-u", name, "-getpolicy"])[1]))
    result(p, "token_after_lock", "INFO", secure_token(name))
    _, cron_now = root(["/usr/bin/crontab", "-u", name, "-l"])
    result(p, "cron_table_gone", "INFO", one_line(cron_now))
    rc, _ = sh(["/usr/bin/dscl", ".", "-authonly", name, password])
    result(p, "authonly_after_lock", "INFO", f"rc={rc}")
    outcome = pty_run(["/usr/bin/su", "-", name, "-c", "/usr/bin/id -un"],
                      Responder([], password, "runner"), [password], timeout=60.0)
    result(p, "su_after_lock", "INFO", f"rc={outcome.rc} out={one_line(outcome.out)}")
    rc, out = ssh_test()
    result(p, "ssh_after_lock", "INFO", f"rc={rc} {one_line(out)}")
    rc, out = as_user(name, ["/usr/bin/id", "-un"])
    result(p, "root_starts_as_it_after_lock", "INFO", f"rc={rc} {one_line(out)}")

    # Put the cron table back by root, and see whether the job still runs as the account.
    marker = Path(f"/Users/Shared/{name}-cron.txt")
    root(["/bin/rm", "-f", str(marker)])  # written by the locked account: the runner cannot delete it
    rc, out = root(["/usr/bin/crontab", "-u", name, str(cron_src)])
    result(p, "cron_put_back", "INFO", f"rc={rc} {one_line(out)}")
    ran = wait_for(marker, 150)
    owner = marker.stat().st_uid if ran else -1
    result(p, "cron_after_lock_runs_as_it", "INFO",
           f"ran={ran} owner_uid={owner} account_uid={uid_of(name)}")
    root(["/usr/bin/crontab", "-u", name, "-r"])

    # The way back, each step printed and checked.
    way_back = [
        ("shell zsh", ["/usr/bin/dscl", ".", "-create", f"/Users/{name}", "UserShell", "/bin/zsh"]),
        ("enabled", ["/usr/bin/pwpolicy", "-u", name, "-enableuser"]),
        ("back in admin", ["/usr/sbin/dseditgroup", "-o", "edit", "-a", name, "-t", "user", "admin"]),
    ]
    for label, argv in way_back:
        rc, out = root(argv)
        result(p, f"way_back_{label.replace(' ', '_')}", "INFO", f"rc={rc} {one_line(out)}")
    result(p, "way_back_admin", "INFO", one_line(sh(["/usr/bin/id", "-Gn", name])[1]))
    auth_tests()
    result(p, "token_final", "INFO", secure_token(name))
    say(f"NOTE p1: not tested here: the login window, FileVault, Lock Screen, a real login session, "
        f"a LaunchAgent in a live gui domain, a non-root process starting as the account without its password.")


# ---------------------------------------------------------------- probe 2: the drop folder

def probe2() -> None:
    p = "p2"
    a, b, c = "bdropa", "bdropb", "bdropc"
    for name in (a, b, c):
        make_account(name, admin=False)
    folder = Path("/Users/Shared/bprobedrop")
    as_user(a, ["/bin/mkdir", "-m", "700", str(folder)])
    rc, out = as_user(a, ["/bin/chmod", "+a",
                          f"{b} allow list,search,read,readattr,delete,delete_child,"
                          "file_inherit,directory_inherit", str(folder)])
    result(p, "acl_set", "INFO", f"rc={rc} {one_line(out)}")
    result(p, "folder_mode", "INFO", one_line(sh(["/usr/bin/stat", "-f", "%Su %Sp %N", str(folder)])[1]))

    f1, sub, f2 = folder / "f1.txt", folder / "sub", folder / "sub" / "f2.txt"
    as_user(a, ["/usr/bin/tee", str(f1)], stdin="one\n")
    as_user(a, ["/bin/chmod", "600", str(f1)])  # a restrictive file
    as_user(a, ["/bin/mkdir", str(sub)])
    as_user(a, ["/usr/bin/tee", str(f2)], stdin="two\n")

    def read_all(user: str, paths: list[Path]) -> None:
        for path in paths:
            rc, _ = as_user(user, ["/bin/cat", str(path)])
            result(p, f"{user}_reads_{path.name}", "OK" if rc == 0 else "FAIL", f"rc={rc}")

    read_all(b, [f1, f2])
    # Added after the access list is set: a file and a folder with a file inside.
    f3, sub2, g = folder / "f3.txt", folder / "sub2", folder / "sub2" / "g.txt"
    as_user(a, ["/usr/bin/tee", str(f3)], stdin="three\n")
    as_user(a, ["/bin/mkdir", str(sub2)])
    as_user(a, ["/usr/bin/tee", str(g)], stdin="four\n")
    f4 = folder / "f4.txt"
    as_user(a, ["/usr/bin/tee", str(f4)], stdin="home copy\n")
    result(p, "acl_on_later_file", "INFO", one_line(root(["/bin/ls", "-le", str(f3), str(g)])[1]))
    read_all(b, [f3, g, f4])

    # B copies one file home, then the copy's owner, mode and access list are read.
    home_b = Path("/Users/bdropb/f4.txt")
    rc, out = as_user(b, ["/bin/cp", str(f4), str(home_b)])
    result(p, "copy_home", "INFO", f"rc={rc} {one_line(out)}")
    result(p, "copy_home_attrs", "INFO",
           one_line(sh(["/usr/bin/stat", "-f", "%Su:%Sg %Sp %N", str(home_b)])[1]))
    result(p, "copy_home_acl", "INFO", one_line(sh(["/bin/ls", "-le", str(home_b)])[1]))

    # B deletes every file and both folders, including the added ones and the restricted one.
    for path in [f1, f2, f3, f4, g]:
        rc, out = as_user(b, ["/bin/rm", str(path)])
        result(p, f"{b}_deletes_{path.name}", "OK" if rc == 0 else "FAIL", f"rc={rc} {one_line(out)}")
    for path in [sub, sub2]:
        rc, out = as_user(b, ["/bin/rm", "-rf", str(path)])
        result(p, f"{b}_deletes_folder_{path.name}", "OK" if rc == 0 else "FAIL", f"rc={rc} {one_line(out)}")
    # A new file for the third account to try.
    as_user(a, ["/usr/bin/tee", str(folder / "f5.txt")], stdin="five\n")
    rc, out = as_user(c, ["/bin/ls", str(folder)])
    result(p, "third_lists_folder", "INFO", f"rc={rc} {one_line(out)}")
    rc, _ = as_user(c, ["/bin/cat", str(folder / "f5.txt")])
    result(p, "third_reads_file", "INFO", f"rc={rc}")
    rc, _ = as_user(c, ["/bin/rm", str(folder / "f5.txt")])
    result(p, "third_deletes_file", "INFO", f"rc={rc}")
    result(p, "remaining_in_folder", "INFO", one_line(root(["/bin/ls", "-la", str(folder)])[1]))
    root(["/bin/rm", "-f", str(home_b)])  # owned by the copying account


# ---------------------------------------------------------------- probe 3: Docker for another account

def docker_state(label: str) -> None:
    """What the install would put in place: helpers, daemons, symlinks, group, socket, app."""
    rc, out = root(["/usr/bin/find", "/Library/PrivilegedHelperTools", "/Library/LaunchDaemons",
                    "/usr/local/bin", "/Library/Application Support", "-maxdepth", "1", "-iname", "*docker*"])
    result("p3", f"{label}_docker_named_entries", "INFO", f"rc={rc} {one_line(out, 1200)}")
    rc, out = root(["/bin/ls", "-l", "/var/run/docker.sock"])
    result("p3", f"{label}_socket", "INFO", f"rc={rc} {one_line(out, 300)}")
    rc, out = sh(["/usr/bin/dscl", ".", "-read", "/Groups/docker"])
    result("p3", f"{label}_docker_group", "INFO", f"rc={rc} {one_line(out, 300)}")
    rc, out = sh(["/usr/bin/defaults", "read", "/Applications/Docker.app/Contents/Info",
                  "CFBundleShortVersionString"])
    result("p3", f"{label}_app_version", "INFO", f"rc={rc} {one_line(out, 100)}")


def probe3() -> None:
    p = "p3"
    docker_state("before")  # first: the runner image may already carry Docker
    arch = DOCKER_DMG.get(os.uname().machine, "arm64")
    url = f"https://desktop.docker.com/mac/main/{arch}/Docker.dmg"
    dmg = WORK / "Docker.dmg"
    rc, out = sh(["/usr/bin/curl", "-fsSL", "--proto", "=https", "--tlsv1.2", "-o", str(dmg), url],
                 timeout=900)
    result(p, "download", "OK" if rc == 0 else "FAIL", f"rc={rc} url={url} bytes={dmg.stat().st_size if dmg.exists() else 0}")
    mount = WORK / "docker-mount"
    mount.mkdir(exist_ok=True)
    rc, out = sh(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen",
                  "-mountpoint", str(mount), str(dmg)], timeout=300)
    result(p, "mount", "OK" if rc == 0 else "FAIL", f"rc={rc} {one_line(out, 200)}")
    rc, out = sh(["/usr/bin/codesign", "-dv", "--verbose=2", str(mount / "Docker.app")])
    result(p, "codesign_in_image", "INFO", f"rc={rc} {one_line(out, 400)}")
    rc, out = root(["/usr/bin/ditto", str(mount / "Docker.app"), "/Applications/Docker.app"], timeout=900)
    result(p, "copy_to_applications", "OK" if rc == 0 else "FAIL", f"rc={rc} {one_line(out, 200)}")
    sh(["/usr/bin/hdiutil", "detach", str(mount)], timeout=120)

    user = "bprobedock"
    make_account(user, admin=False)
    installer = "/Applications/Docker.app/Contents/MacOS/install"
    rc, out = root([installer, "--accept-license", f"--user={user}"], timeout=1200)
    result(p, "install_with_user", "OK" if rc == 0 else "FAIL", f"rc={rc} {one_line(out, 800)}")
    docker_state("after")
    rc, out = as_user(user, ["/usr/bin/id", "-Gn"])
    result(p, "account_groups_after", "INFO", f"rc={rc} {one_line(out)}")
    rc, out = as_user(user, ["/usr/local/bin/docker", "version", "--format", "{{.Client.Version}}"])
    result(p, "client_as_account", "INFO", f"rc={rc} {one_line(out, 200)}")
    rc, out = as_user(user, ["/usr/bin/open", "-g", "-a", "/Applications/Docker.app"], timeout=120)
    result(p, "first_start_attempt", "INFO", f"rc={rc} {one_line(out, 300)}")
    time.sleep(120)
    rc, out = as_user(user, ["/usr/local/bin/docker", "info"], timeout=60)
    result(p, "daemon_after_start_attempt", "INFO", f"rc={rc} {one_line(out, 300)}")
    result(p, "unproven", "INFO",
           "first start in a real login session, the Virtualization framework and nested virtualisation "
           "(not on this runner), and any password prompt the app itself shows")


# ---------------------------------------------------------------- probe 4: writable by the agent account

ROOTS = ["/Applications", "/Library", "/opt", "/usr/local", "/private/etc"]
WRITABLE_SH = ('while IFS= read -r p; do test -w "$p" && printf "%s\\n" "$p"; done')


def probe4() -> None:
    p = "p4"
    rc, out = sh(["/usr/bin/find", "/tmp", "-maxdepth", "0", "-writable"])
    result(p, "macos_find_writable_flag", "INFO", f"rc={rc} {one_line(out, 200)}")
    agent = "bprobestd"
    make_account(agent, admin=False)
    rc, out = as_user(agent, ["/usr/bin/find", *ROOTS, "-xdev", "-writable", "!", "-type", "l"], timeout=900)
    result(p, "find_writable_as_agent", "INFO", f"rc={rc} {one_line(out, 300)}")
    rc, listing = as_user(agent, ["/usr/bin/find", *ROOTS, "-xdev", "!", "-type", "l"], timeout=900)
    result(p, "entries_seen", "INFO", f"rc={rc} count={len(listing.splitlines())}")
    rc, writable = as_user(agent, ["/bin/sh", "-c", WRITABLE_SH], timeout=900, stdin=listing + "\n")
    lines = sorted(set(writable.splitlines()))
    (WORK / "p4-writable.txt").write_text("\n".join(lines) + "\n")
    result(p, "test_w_writable_as_agent", "INFO", f"rc={rc} count={len(lines)}")
    groups: dict[str, int] = {}
    for line in lines:
        key = "/".join(line.split("/")[:4])  # four levels: enough to tell a stock folder from a runner one
        groups[key] = groups.get(key, 0) + 1
    for key, count in sorted(groups.items(), key=lambda item: -item[1])[:150]:
        say(f"P4-GROUP {count:6d} {key}")
    rc, perm = as_user(agent, ["/usr/bin/find", *ROOTS, "-xdev", "-perm", "-002", "!", "-type", "l"], timeout=900)
    result(p, "world_writable_by_perm", "INFO", f"rc={rc} count={len(perm.splitlines())}")
    result(p, "unproven", "INFO",
           "a stock Mac baseline (not run here: this probe is not allowed on the owner's Mac); "
           "which items exist only because the runner image is set up for developers")


PROBES = {1: probe1, 2: probe2, 3: probe3, 4: probe4}


def main(argv: Sequence[str]) -> int:
    if len(argv) != 2 or not argv[1].isdigit() or int(argv[1]) not in PROBES:
        say("usage: probe.py 1|2|3|4")
        return 2
    PROBES[int(argv[1])]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
