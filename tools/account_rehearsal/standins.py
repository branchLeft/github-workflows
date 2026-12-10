"""The stand-in machine: the accounts, files and services the cards assume the owner's Mac has."""
# ruff: noqa: S603, S108, TRY003

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shlex
import string
import subprocess
import sys
import zipfile
from pathlib import Path

from shell import Responder, pty_run
from specs import Ctx
from vmstandin import (CONFIG_STANDIN_SRC, LIMA_STANDIN_SRC, REGISTER_SRC, STANDIN_VM,
                       SUDO_SHIM_SRC, SVC_STANDIN_SRC, write_standin_sources)

SAFE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
WORK_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin"
CLT = "/Library/Developer/CommandLineTools"
CLT_PY = f"{CLT}/Library/Frameworks/Python3.framework/Versions/3.9/bin/python3.9"
WRAP = "_rehearsalwrap"
PG_BIN = "/opt/homebrew/opt/postgresql@14/bin"
STANDIN_BIN = "/Users/Shared/standins"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def self_text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


def make_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def home(name: str) -> str:
    return f"/Users/{name}"


class Machine:
    """Runs setup commands as the runner or as a stand-in account, and logs each one."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx
        self.background: list[subprocess.Popen[bytes]] = []

    def mask(self) -> None:
        for secret in self.ctx.secrets:
            print(f"::add-mask::{secret}", flush=True)

    def sh(self, label: str, script: str, user: str | None = None, check: bool = True,
           show: bool = True, timeout: float = 900.0) -> tuple[int, str]:
        argv = ["/bin/zsh", "-f", "-c", script]
        if user is not None:
            argv = ["sudo", "-n", "-H", "-u", user, "/usr/bin/env", "-i", f"HOME={home(user)}",
                    f"USER={user}", f"PATH={WORK_PATH}", "TERM=dumb", "LANG=en_US.UTF-8",
                    "LC_ALL=en_US.UTF-8", *argv]
        print(f"[stand-in] {label} (time limit {timeout:.0f} s)", flush=True)
        try:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  cwd="/", check=False, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            print(f"::error::stand-in step timed out after {timeout:.0f} s: {label}\n"
                  f"{self.scrub(self_text(exc.stdout))}\n{self.scrub(self_text(exc.stderr))}",
                  flush=True)
            raise SystemExit(f"timed out: {label}") from exc
        out = (proc.stdout + proc.stderr).rstrip()
        for secret in self.ctx.secrets:
            out = out.replace(secret, "<throwaway>")
        if show:
            print(f"::group::[stand-in] {label}", flush=True)
            print(f"$ {self.scrub(script)}\n{out}\nexit={proc.returncode}", flush=True)
            print("::endgroup::", flush=True)
        if check and proc.returncode != 0:
            print(f"::error::stand-in step failed: {label}", flush=True)
            raise SystemExit(f"setup failed: {label}")
        return proc.returncode, out

    def scrub(self, text: str) -> str:
        for secret in self.ctx.secrets:
            text = text.replace(secret, "<throwaway>")
        return text

    def add_account(self, name: str, full: str, pw_key: str, admin: bool) -> None:
        argv = ["sudo", "-n", "/usr/sbin/sysadminctl", "-addUser", name, "-fullName", full]
        argv += (["-admin"] if admin else []) + ["-password", "-"]
        outcome = pty_run(argv, Responder([], self.ctx.pw[pw_key], "runner"), self.ctx.secrets,
                          timeout=240.0)
        print(f"::group::[stand-in] make account {name} (rc={outcome.rc})", flush=True)
        print(f"prompts: {outcome.prompts}\n{outcome.out}", flush=True)
        print("::endgroup::", flush=True)
        if outcome.rc != 0:
            raise SystemExit(f"could not make stand-in account {name}")
        self.sh(f"{name} home as macOS 14 makes it: 755 with the default deny-delete ACL",
                f"sudo /bin/chmod 755 {home(name)}; "
                f"ls -lde {home(name)} | grep -q 'everyone' || "
                f"sudo /bin/chmod +a 'group:everyone deny delete' {home(name)}; "
                f"ls -lde {home(name)}")

    def facts(self) -> None:
        self.sh("what this machine is", "sw_vers; uname -m; id; sudo -V | head -1; xcode-select -p; "
                "sysadminctl -secureTokenStatus runner 2>&1 | tail -1; "
                "fdesetup status; ls /Applications | head -40")
        self.sh("sudoers as the image ships it",
                "sudo grep -v '^#' /etc/sudoers | grep -v '^$'; ls -la /etc/sudoers.d; "
                "for f in /etc/sudoers.d/*; do echo \"== $f\"; sudo cat \"$f\"; done",
                check=False)

    def xcode(self) -> None:
        """Today `xcode-select -p` prints Xcode's folder on the owner's Mac; make it so here."""
        self.sh("Xcode: a link at /Applications/Xcode.app if the image names it otherwise, and "
                "the developer folder pointed at it, as on the owner's Mac",
                "test -e /Applications/Xcode.app || sudo ln -s \"$(ls -d /Applications/Xcode*.app "
                "| sort | tail -1)\" /Applications/Xcode.app; "
                "sudo /usr/bin/xcode-select -s /Applications/Xcode.app/Contents/Developer && "
                "/usr/bin/xcode-select -p")

    def developer_modes(self) -> None:
        self.sh("modes before",
                f"ls -ldO /Library/Developer {CLT} /usr/local /usr/local/libexec 2>&1", check=False)
        self.sh("make /Library/Developer and the Command Line Tools root:wheel 775, as on the "
                "owner's Mac, before anything runs",
                f"sudo /usr/sbin/chown root:wheel /Library/Developer {CLT} && "
                f"sudo /bin/chmod 775 /Library/Developer {CLT} && "
                f"ls -ld /Library/Developer {CLT}")
        self.sh("the destination parents, root-owned, as on the owner's Mac",
                "sudo mkdir -p /usr/local/libexec && sudo chown root:wheel /usr/local "
                "/usr/local/libexec && sudo chmod 755 /usr/local /usr/local/libexec && "
                "ls -ld /usr/local /usr/local/libexec")

    def sudo_rules(self) -> None:
        rules = ["Defaults timestamp_timeout=0", "%admin ALL = (ALL) ALL",
                 "runner ALL = (ALL) NOPASSWD: ALL"]
        self.install_sudoers("zz-rehearsal-admin", rules)

    def install_sudoers(self, name: str, lines: list[str]) -> None:
        tmp = "/private/tmp/rehearsal-sudoers-" + name
        Path(tmp).write_text("\n".join(lines) + "\n")
        self.sh(f"sudoers drop-in {name}",
                f"/usr/sbin/visudo -c -f {tmp} && sudo install -o root -g wheel -m 440 {tmp} "
                f"/etc/sudoers.d/{name} && sudo /usr/sbin/visudo -c; rm -f {tmp}")

    def wrapper(self) -> None:
        """The wrapper account, its program and its one sudo rule: what the owner's Mac has."""
        dscl = "sudo dscl . -create"
        self.sh("wrapper account (hidden, no shell, private home)",
                f"{dscl} /Groups/{WRAP} && {dscl} /Groups/{WRAP} PrimaryGroupID 481 && "
                f"{dscl} /Groups/{WRAP} Password '*' && {dscl} /Users/{WRAP} && "
                f"{dscl} /Users/{WRAP} UniqueID 481 && {dscl} /Users/{WRAP} PrimaryGroupID 481 && "
                f"{dscl} /Users/{WRAP} UserShell /usr/bin/false && "
                f"{dscl} /Users/{WRAP} NFSHomeDirectory /private/var/rehearsal-runbook && "
                f"{dscl} /Users/{WRAP} IsHidden 1 && {dscl} /Users/{WRAP} Password '*' && "
                f"sudo install -d -o {WRAP} -g {WRAP} -m 700 /private/var/rehearsal-runbook && "
                f"sudo /bin/sh -c 'umask 077; echo dummy > /private/var/rehearsal-runbook/"
                f"keychain-password; chown {WRAP}:{WRAP} /private/var/rehearsal-runbook/"
                f"keychain-password' && id {WRAP}")
        program = ("'import sys' 'sys.stderr.write(\"secret_run: unknown entry\\\\n\")' "
                   "'sys.exit(2)'")
        self.sh("the stand-in wrapper program, root-owned",
                f"sudo install -d -o root -g wheel -m 755 /usr/local/libexec/rehearsal-runbook && "
                f"printf '%s\\n' {program} > /private/tmp/rehearsal-secret_run.py && "
                f"sudo install -o root -g wheel -m 644 /private/tmp/rehearsal-secret_run.py "
                f"/usr/local/libexec/rehearsal-runbook/secret_run.py && "
                f"rm -f /private/tmp/rehearsal-secret_run.py && "
                f"cat /usr/local/libexec/rehearsal-runbook/secret_run.py")
        alias = (f"Cmnd_Alias REHEARSAL_SECRET_RUN = {CLT_PY} ^-I -B "
                 "/usr/local/libexec/rehearsal-runbook/secret_run[.]py --entry "
                 "[a-z0-9][a-z0-9.-]*( --slot [a-z][a-z0-9_]*\\=[A-Za-z0-9][A-Za-z0-9._/-]*)*$")
        self.install_sudoers("rehearsal-runbook", [
            "# The secret-safe runbook wrapper, and nothing else, as the runbook service user.",
            alias,
            "Defaults!REHEARSAL_SECRET_RUN env_reset, !env_keep, !setenv, always_set_home",
            f"{self.ctx.present} ALL = ({WRAP}) NOPASSWD: REHEARSAL_SECRET_RUN",
        ])

    def present_home(self) -> None:
        name = self.ctx.present
        script = """
umask 022
/bin/mkdir -p "$HOME/.ssh" "$HOME/.config/gh" "$HOME/.config/rehearsal" "$HOME/Library/Keychains" \
 "$HOME/Library/LaunchAgents" "$HOME/Public/Drop Box" "$HOME/Documents" "$HOME/.claude/skills/demo"
/bin/chmod 700 "$HOME/.ssh"
/usr/bin/ssh-keygen -q -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" -C rehearsal-present-dummy
print -r -- "github.com: oauth_token: dummy" > "$HOME/.config/gh/hosts.yml"
print -r -- "dummy history" > "$HOME/.zsh_history"
/usr/bin/openssl genrsa -out "$HOME/.config/rehearsal/rehearsal-agent.pem" 2048 2>/dev/null
/usr/bin/openssl genrsa -out "$HOME/.config/rehearsal/rehearsal-reviewer.pem" 2048 2>/dev/null
/bin/chmod 600 "$HOME/.config/rehearsal/"*.pem
print -r -- "personal note" > "$HOME/Documents/notes.txt"
print -r -- "user note" > "$HOME/.claude/CLAUDE.md"
print -r -- "rtk note" > "$HOME/.claude/RTK.md"
print -r -- "name: demo" > "$HOME/.claude/skills/demo/SKILL.md"
K="$(print -r -- "$HOME/workspace" | /usr/bin/tr '/' '-')"
/bin/mkdir -p "$HOME/.claude/projects/$K/memory"
print -r -- "- a memory note" > "$HOME/.claude/projects/$K/memory/MEMORY.md"
/bin/mkdir -p "$HOME/workspace/.claude/hooks"
cd "$HOME/workspace"
G="/usr/bin/git -c user.name=rehearsal -c user.email=rehearsal@example.invalid"
/usr/bin/git init -q -b main .
print -r -- "# demo" > README.md
print -r -- "print('ok')" > .claude/hooks/agent_token.py
/usr/bin/git add -A
${=G} commit -q -m first
/usr/bin/git checkout -q -b side
print -r -- two > two.txt
/usr/bin/git add -A
${=G} commit -q -m second
/usr/bin/git checkout -q main
cd "$HOME"
/usr/bin/git -C "$HOME/workspace" bundle create "$HOME/workspace-move.bundle" --all
/usr/bin/git -C "$HOME/workspace" bundle verify "$HOME/workspace-move.bundle"
for f in homebrew.mxcl.postgresql@14 homebrew.mxcl.redis io.lima-vm.autostart.ghrunner; do
  print -r -- '<?xml version="1.0"?><plist version="1.0"><dict><key>Label</key><string>'$f'</string></dict></plist>' > "$HOME/Library/LaunchAgents/$f.plist"
done
/usr/bin/security create-keychain -p dummykc "$HOME/Library/Keychains/login.keychain-db" 2>&1
/bin/chmod 644 "$HOME/Library/Keychains/login.keychain-db"
ls -la "$HOME" "$HOME/Library/LaunchAgents" "$HOME/Library/Keychains" "$HOME/.config/rehearsal"
"""
        self.sh(f"plant the stand-in present account's home ({name})", script, user=name)

    def admin_home(self) -> None:
        name = self.ctx.admin
        script = """
/bin/mkdir -p "$HOME/Library/Keychains" "$HOME/Documents" "$HOME/Downloads"
/usr/bin/security create-keychain -p dummykc "$HOME/Library/Keychains/login.keychain-db" 2>&1
ls -la "$HOME" "$HOME/Library/Keychains"
"""
        self.sh(f"the stand-in new admin account's first-login folders ({name})", script, user=name)

    def standin_binaries(self) -> None:
        self.sh("services named as on the owner's Mac (copies of nc)",
                f"sudo mkdir -p {STANDIN_BIN} && sudo cp /usr/bin/nc {STANDIN_BIN}/redis-server && "
                f"sudo cp /usr/bin/nc {STANDIN_BIN}/ollama && sudo chmod 755 {STANDIN_BIN} "
                f"{STANDIN_BIN}/redis-server {STANDIN_BIN}/ollama && {STANDIN_BIN}/ollama -h 2>&1 "
                "| head -2")

    def listen(self, user: str, binary: str, port: int) -> None:
        # The listener's input is a pipe from `tail -f /dev/null`, which never ends, so it keeps
        # listening after the process that started it (one step of the workflow) has gone.
        argv = ["sudo", "-n", "-H", "-u", user, "/usr/bin/env", "-i", f"HOME={home(user)}",
                f"PATH={SAFE_PATH}", "/bin/sh", "-c",
                f"/usr/bin/tail -f /dev/null | {STANDIN_BIN}/{binary} -k -l 127.0.0.1 {port}"]
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        self.background.append(proc)

    def ensure_postgres(self) -> None:
        """The card names Postgres 14, which Homebrew no longer offers: link the path to a newer one."""
        if Path(f"{PG_BIN}/initdb").exists():
            return
        _, found = self.sh("any Postgres on the image",
                           "for d in /opt/homebrew/opt/postgresql@*/bin(N); do echo $d; done; "
                           "ls /opt/homebrew/Cellar 2>&1 | grep -i postgres; "
                           "brew search postgresql 2>&1 | head -20", check=False)
        bins = sorted(ln for ln in found.splitlines() if ln.startswith("/opt/homebrew/opt/")
                      and ln.endswith("/bin"))
        if not bins:
            self.sh("install a supported Postgres", "brew install postgresql@17")
            bins = ["/opt/homebrew/opt/postgresql@17/bin"]
        target = bins[-1].removesuffix("/bin")
        self.sh("stand-in path the probes name, linked to the Postgres this image has",
                f"ln -s {target} /opt/homebrew/opt/postgresql@14 && {PG_BIN}/postgres --version")

    def postgres(self, user: str, port: int) -> None:
        self.ensure_postgres()
        data = f"{home(user)}/pgdata"
        self.sh(f"Postgres for {user} on {port}",
                f"{PG_BIN}/initdb -D {data} -U {user} -A trust >/dev/null && "
                f"{PG_BIN}/pg_ctl -D {data} -l {data}/log -o '-p {port} -c "
                f"listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp' -w start && "
                f"{PG_BIN}/psql -w -h 127.0.0.1 -p {port} -U {user} -d postgres -Atc 'select 1' "
                f"|| {{ cat {data}/log; false; }}",
                user=user)

    def services_present(self) -> None:
        self.standin_binaries()
        self.postgres(self.ctx.present, 5432)
        self.listen(self.ctx.present, "redis-server", 6379)
        self.listen(self.ctx.present, "ollama", 11434)
        self.sh("what listens now", "sudo lsof -nP -iTCP -sTCP:LISTEN")

    def services_agent(self) -> None:
        self.postgres(self.ctx.agent, 5433)
        self.listen(self.ctx.agent, "redis-server", 6380)
        self.listen(self.ctx.agent, "ollama", 11435)
        self.sh("what listens now", "sudo lsof -nP -iTCP -sTCP:LISTEN")

    def signed_apps(self) -> None:
        """Make /Applications/Docker.app and Claude.app stand-ins: links to apps another maker signed."""
        _, listing = self.sh("apps on the image with a maker's team identifier",
                             "for a in /Applications/*.app; do case \"$a\" in */Xcode*) continue;; "
                             "esac; t=$(/usr/bin/codesign -dv \"$a\" "
                             "2>&1 | sed -n 's/^TeamIdentifier=//p'); /usr/bin/codesign --verify "
                             "--deep --strict \"$a\" >/dev/null 2>&1 && /usr/bin/codesign "
                             "--verify --deep --strict -R=\"anchor apple generic and certificate "
                             "leaf[subject.OU] = \\\"$t\\\"\" \"$a\" >/dev/null 2>&1 && "
                             "echo \"$a|$t\"; done",
                             check=False)
        found: list[tuple[str, str]] = []
        for line in listing.splitlines():
            path, _, team = line.partition("|")
            if path.startswith("/Applications/") and re.fullmatch(r"[A-Z0-9]{10}", team):
                found.append((path, team))
        self.ctx.expect["apps_found"] = str(len(found))
        if not found:
            return
        pair = [found[0], found[1] if len(found) > 1 else found[0]]
        for (src, team), name, ou in zip(pair, ("Docker", "Claude"),
                                         ("9BNSXJN65R", "Q6L2SF6YDW"), strict=True):
            self.sh(f"stand-in {name}.app: a link to {src}",
                    f"sudo ln -s '{src}' /Applications/{name}.app")
            self.ctx.expect[f"team_{name}"] = team
            self.ctx.expect[f"ou_{name}"] = ou

    def agent_work(self) -> None:
        name = self.ctx.agent
        self.sh("what the first Claude session does in the agent account (not rehearsable): "
                "the signing key at the fixed path, not in any ssh-agent",
                "/bin/mkdir -p -m 700 $HOME/.ssh && /usr/bin/ssh-keygen -q -t ed25519 -N '' "
                "-f $HOME/.ssh/rehearsal-agent-signing -C rehearsal-agent-signing && "
                "ls -l $HOME/.ssh", user=name)

    def package(self) -> None:
        """The CI-built zip the owner downloads, made here from generic files.

        It holds a real RTK program, built from the public source of the version the card names
        (the owner's own binary is not on a runner), under hooks/bin/rtk.
        """
        pkg = Path("/private/tmp/rehearsal-package")
        (pkg / "hooks" / "bin").mkdir(parents=True, exist_ok=True)
        (pkg / "hooks" / "tripwire.py").write_text("print('hook')\n")
        (pkg / "hooks" / "rules.json").write_text("{}\n")
        rtk_src = Path(os.environ.get("RTK_BIN", ""))
        if not rtk_src.is_file():
            raise SystemExit("RTK_BIN names no file: the workflow must build RTK first")
        rtk = pkg / "hooks" / "bin" / "rtk"
        rtk.write_bytes(rtk_src.read_bytes())
        rtk.chmod(0o755)
        self.ctx.expect["rtk_size"] = str(rtk.stat().st_size)
        self.ctx.expect["rtk_sha256"] = hashlib.sha256(rtk.read_bytes()).hexdigest()
        managed = {"allowManagedHooksOnly": True, "hooks": {"PreToolUse": [{
            "matcher": "Bash", "hooks": [{"type": "command",
                                          "command": "/usr/local/libexec/rehearsal-hooks/bin/rtk "
                                                     "hook claude"}]}]}}
        (pkg / "managed-settings.json").write_text(json.dumps(managed, indent=1) + "\n")
        lines = []
        members = ("hooks/tripwire.py", "hooks/rules.json", "hooks/bin/rtk", "managed-settings.json")
        for rel in members:
            digest = hashlib.sha256((pkg / rel).read_bytes()).hexdigest()
            lines.append(f"{digest}  {rel}")
        (pkg / "MANIFEST.sha256").write_text("\n".join(lines) + "\n")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for rel in ("MANIFEST.sha256", "managed-settings.json", "hooks/tripwire.py",
                        "hooks/rules.json", "hooks/bin/rtk"):
                zf.write(pkg / rel, rel)
        data = buf.getvalue()
        dest = f"{home(self.ctx.admin)}/Downloads/claude-guardrails-install-{COMMIT}.zip"
        Path("/private/tmp/rehearsal-package.zip").write_bytes(data)
        self.sh("the downloaded zip, as the browser leaves it in Downloads",
                f"sudo install -o {self.ctx.admin} -g staff -m 644 /private/tmp/rehearsal-package.zip "
                f"'{dest}' && sudo ls -l '{dest}'")
        self.ctx.expect["zip_sha256"] = hashlib.sha256(data).hexdigest()
        self.ctx.expect["managed_sha256"] = hashlib.sha256(
            (pkg / "managed-settings.json").read_bytes()).hexdigest()
        tree = []
        for rel in ("hooks/tripwire.py", "hooks/rules.json", "hooks/bin/rtk"):
            tree.append((f"./{rel}", hashlib.sha256((pkg / rel).read_bytes()).hexdigest()))
        tree.sort(key=lambda t: t[0].encode())
        # The card's pipeline hashes `./path` relative to the hooks folder, not the package.
        text = "".join(f"{digest}  ./{path[len('./hooks/'):]}\n" for path, digest in tree)
        self.ctx.expect["tree_sha256"] = hashlib.sha256(text.encode()).hexdigest()

    def lima_standins(self) -> None:
        """A stand-in `limactl` and the files inside a stand-in VM, for the runner cards.

        A real Lima VM cannot start on a hosted macOS machine (the Lima probe job records what
        happens), so `limactl shell` here runs a few named commands on the host with the VM's
        /home/lima mapped to a folder, and records every argument it was given and the process
        list at that moment, so the checks can see how the card's quoting and the registration
        code travelled.
        """
        write_standin_sources()
        for who in (self.ctx.agent, self.ctx.present):
            bindir = f"{home(who)}/lima-vm/lima-2.2.1/bin"
            self.sh(f"stand-in limactl for {who}",
                    f"sudo install -d -o {who} -g staff -m 755 {bindir} && "
                    f"sudo install -o {who} -g staff -m 755 {LIMA_STANDIN_SRC} {bindir}/limactl")
        vm = f"{STANDIN_VM}/actions-runner"
        self.sh("stand-in VM folder: runner program, shim for sudo, register script",
                f"sudo install -d -o {self.ctx.agent} -g staff -m 755 {STANDIN_VM} {vm} "
                f"{STANDIN_VM}/shim && "
                f"sudo install -o {self.ctx.agent} -g staff -m 755 {CONFIG_STANDIN_SRC} {vm}/config.sh && "
                f"sudo install -o {self.ctx.agent} -g staff -m 755 {SVC_STANDIN_SRC} {vm}/svc.sh && "
                f"sudo install -o {self.ctx.agent} -g staff -m 755 {SUDO_SHIM_SRC} {STANDIN_VM}/shim/sudo && "
                f"sudo install -o {self.ctx.agent} -g staff -m 644 {REGISTER_SRC} {vm}/register.sh && "
                f"sudo chmod 755 {vm}/register.sh && ls -l {vm}")

    def plant_owned_by_present(self) -> None:
        """Make the six things of card 14 belong to the present account, as on the owner's Mac.

        Homebrew is the runner's real one. The apps are small folders, except the two that other
        steps use as signed stand-ins (links), which are owned by it as links. Traps: a link inside
        Xcode to a file and to a folder that the new admin account owns, to show that the card's
        chown never follows a link. A folder of temporary files three levels down in
        /private/var/folders, as the system makes for an account.
        """
        p, a = self.ctx.present, self.ctx.admin
        trap_file = f"{home(a)}/Documents/trap-target.txt"
        trap_dir = "/Users/Shared/trap-dir"
        self.sh("traps owned by the new admin account, outside the six",
                f"sudo install -d -o {a} -g staff -m 755 {trap_dir} && "
                f"sudo -u {a} /bin/sh -c 'echo trap > {trap_file}' && "
                f"sudo /bin/sh -c 'echo trap > {trap_dir}/inside.txt; chown {a}:staff {trap_dir}/inside.txt' && "
                f"sudo ls -l {trap_file} {trap_dir}")
        script = f"""
set -e
sudo chown -R {p}:admin /opt/homebrew
if [ -L /Applications/Xcode.app ] || [ -e /Applications/Xcode.app ]; then
  sudo mv /Applications/Xcode.app /Applications/Xcode-runner-image.app
fi
for app in Claude Docker; do
  if [ ! -e /Applications/$app.app ] && [ ! -L /Applications/$app.app ]; then
    sudo mkdir -p /Applications/$app.app/Contents/MacOS
  fi
done
sudo mkdir -p /Applications/Xcode.app/Contents/Developer/usr/bin /Applications/Ollama.app/Contents/MacOS
echo tool | sudo tee /Applications/Xcode.app/Contents/Developer/usr/bin/tool >/dev/null
echo ollama | sudo tee /Applications/Ollama.app/Contents/MacOS/ollama >/dev/null
sudo ln -s {trap_file} /Applications/Xcode.app/Contents/trap-file
sudo ln -s {trap_dir} /Applications/Xcode.app/Contents/trap-dir
if [ ! -e "/Applications/Google Chrome.app" ]; then
  sudo mkdir -p "/Applications/Google Chrome.app/Contents/MacOS"
  echo chrome | sudo tee "/Applications/Google Chrome.app/Contents/MacOS/chrome" >/dev/null
fi
sudo chown -R -h {p}:staff /Applications/Xcode.app /Applications/Ollama.app
sudo chown -R {p}:admin "/Applications/Google Chrome.app"
sudo chmod -R g+w "/Applications/Google Chrome.app"
sudo chown -h {p}:staff /Applications/Claude.app /Applications/Docker.app
sudo mkdir -p /private/var/folders/zz/rehearsalhash/T
sudo chown {p} /private/var/folders/zz/rehearsalhash/T
for app in Slack Zoom; do
  sudo mkdir -p /Applications/$app.app/Contents/MacOS
  echo $app | sudo tee /Applications/$app.app/Contents/MacOS/$app >/dev/null
  sudo chown -R -h {p}:staff /Applications/$app.app
done
sudo chmod -R g+w /Applications/Xcode.app
sudo chmod o+w /Applications/Ollama.app/Contents/MacOS/ollama
sudo mkdir -p /Library/Frameworks/Rehearsal.framework/Versions/A
echo framework | sudo tee /Library/Frameworks/Rehearsal.framework/Versions/A/Rehearsal >/dev/null
sudo ln -s A /Library/Frameworks/Rehearsal.framework/Versions/Current
sudo chown -R -h {p}:admin /Library/Frameworks/Rehearsal.framework
sudo install -d -o {p} -g staff -m 777 /Users/Shared/shared-by-present
echo note | sudo tee /Users/Shared/shared-by-present/note.txt >/dev/null
sudo chown {p}:staff /Users/Shared/shared-by-present/note.txt
echo loose | sudo tee /Users/Shared/loose-file.txt >/dev/null
sudo chown {p}:staff /Users/Shared/loose-file.txt
sudo chmod 666 /Users/Shared/loose-file.txt
"""
        self.sh("plant what the present account owns outside its home, as on the owner's Mac",
                script, timeout=1800.0)

    def plant_repos(self) -> None:
        """Git checkouts in the present account's home, as the card 17 table must find them.

        With the existing `workspace` checkout (no remote) that makes five: `clean` (everything
        pushed), `dirty` (an uncommitted change), `unpushed` (a commit not pushed), `stash` (a
        stash). Only `clean` is fine; the table must show the other four, and `heal_repos` makes
        them fine to show the table can also say all five are OK.
        """
        script = """
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
G="/usr/bin/git -c user.name=rehearsal -c user.email=rehearsal@example.invalid"
cd "$HOME" && /bin/mkdir -p code remotes
for n in clean dirty unpushed stash; do
  ${=G} init -q --bare -b main remotes/$n.git
  ${=G} clone -q remotes/$n.git code/$n 2>/dev/null
  ( cd code/$n && print -r -- one > f && ${=G} add f && ${=G} commit -q -m one && ${=G} push -q -u origin main )
done
( cd code/dirty && print -r -- two >> f )
( cd code/unpushed && print -r -- two >> f && ${=G} commit -q -a -m two )
( cd code/stash && print -r -- two >> f && ${=G} stash -q )
/bin/ls -d code/* remotes/*
"""
        self.sh("plant git checkouts in the present account's home (one fine, three with work only "
                "here)", script, user=self.ctx.present)

    def heal_repos(self) -> None:
        script = """
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
G="/usr/bin/git -c user.name=rehearsal -c user.email=rehearsal@example.invalid"
cd "$HOME"
( cd code/dirty && ${=G} commit -q -a -m two && ${=G} push -q )
( cd code/unpushed && ${=G} push -q )
( cd code/stash && ${=G} stash drop -q )
${=G} init -q --bare -b main remotes/workspace.git
( cd workspace && ${=G} remote add origin "$HOME/remotes/workspace.git" && ${=G} push -q origin main side \
  && ${=G} branch -q -u origin/main main && ${=G} branch -q -u origin/side side )
"""
        self.sh("push the work, drop the stash, give the workspace checkout a remote", script,
                user=self.ctx.present)

    def fingerprint(self) -> str:
        """A digest of what an account guard must not change: accounts, owners, marks, homes."""
        a, p = self.ctx.admin, self.ctx.present
        script = (
            "dscl . -list /Users UniqueID | sort; "
            "stat -f '%Su:%Sg %Sp %N' /Users/* /Users/Shared/* /Applications/*.app /opt/homebrew "
            "/Library/Frameworks/* 2>&1; "
            "ls -lA /var/db/rehearsal-cards 2>&1 | awk '{print $1, $3, $4, $9}'; "
            "find /Applications/Ollama.app /Applications/Xcode.app/Contents -maxdepth 3 "
            "-exec stat -f '%Su:%Sg %Sp %N' {} + 2>&1; "
            f"ls -lA /Users/{p} /Users/{a}/Documents 2>&1 | awk '{{print $1, $3, $4, $9}}'")
        _, out = self.sh("the fingerprint of the state the guards must not change",
                         f"sudo /bin/zsh -f -c {shlex.quote(script)} | shasum -a 256", check=False,
                         show=False)
        return out.split()[0] if out.split() else ""

    def stop_background(self) -> None:
        for proc in self.background:
            try:
                proc.terminate()
            except OSError:
                pass
        self.background.clear()


def emit(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def workdir() -> Path:
    return Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "account-rehearsal"
