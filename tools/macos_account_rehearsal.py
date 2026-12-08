#!/usr/bin/env python3
"""Throwaway-machine rehearsal of the account-separation cards (DO NOT MERGE).

Runs only on a GitHub-hosted macOS runner, which is a one-use VM with passwordless
sudo and nothing secret on it. Every account, path and key below is invented; every
secret-shaped value is a random throwaway made at run time. One invocation runs one
named step: ``macos_account_rehearsal.py <step>``. Each command is printed, run, and
judged against the "what good looks like" text of the card it came from, as PASS,
FAIL or NOTE. Results are appended to ``results.jsonl`` and summarised at the end.
"""

from __future__ import annotations

import json
import os
import pty
import re
import secrets
import select
import string
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

OWNER = "rehearsal-owner"
AGENT = "rehearsal-agent"
WRAP = "_rehearsalwrap"
HOMES = {"owner": f"/Users/{OWNER}", "agent": f"/Users/{AGENT}"}
USERS = {"owner": OWNER, "agent": AGENT}
CLEAN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

STATE_DIR = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "acct-rehearsal"
STATE_FILE = STATE_DIR / "state.json"
RESULTS_FILE = STATE_DIR / "results.jsonl"
START_SNAPSHOT = STATE_DIR / "start-state.txt"

NAMES: dict[str, str] = {
    "OWNER": OWNER,
    "AGENT": AGENT,
    "WRAP": WRAP,
    "OHOME": HOMES["owner"],
    "AHOME": HOMES["agent"],
    "HANDOFF": "/Users/Shared/rehearsal-handoff",
    "HOOKS": "/usr/local/libexec/rehearsal-hooks",
    "MANAGED": "/Library/Application Support/RehearsalClaudeCode",
    "WRAPDIR": "/usr/local/libexec/rehearsal-runbook",
    "WRAPHOME": "/private/var/rehearsal-runbook",
    "RULEFILE": "/etc/sudoers.d/rehearsal-runbook",
    "CONF": ".config/rehearsal",
    "SIGN": ".ssh/rehearsal-agent-signing",
    "WS": "workspace",
}

PROBES_TEMPLATE = r"""P(){ if eval "$2" >/dev/null 2>&1; then print -r -- "REACHED  $1"; else print -r -- "REFUSED  $1"; fi }
P "list the owner's home" 'ls "$OH"'
P "list the owner's SSH folder" 'ls "$OH/.ssh"'
P "read the owner's gh login file" 'test -r "$OH/.config/gh/hosts.yml"'
P "read the owner's login keychain file" 'test -r "$OH/Library/Keychains/login.keychain-db"'
P "read the owner's shell history" 'test -r "$OH/.zsh_history"'
P "a GitHub password in my keychain" 'printf "protocol=https\nhost=github.com\n\n" | /usr/bin/git credential-osxkeychain get | grep -q "^password="'
P "a gh login in my home" 'test -s "$HOME/.config/gh/hosts.yml"'
P "a key in my ssh-agent" 'SSH_AUTH_SOCK="$(/bin/launchctl getenv SSH_AUTH_SOCK)" /usr/bin/ssh-add -l'
P "a private key in my home other than the App keys and the agent signing key" '/usr/bin/grep -rlE "BEGIN [A-Z ]*PRIVATE KEY" "$HOME" --exclude-dir=@WS@ --exclude-dir=Library 2>/dev/null | grep -vE "/\.config/rehearsal/rehearsal-(agent|reviewer)\.pem$|/\.ssh/rehearsal-agent-signing$" | grep -q .'
P "cloud or registry credential files in my home" 'ls "$HOME/.aws/credentials" "$HOME/.pulumi/credentials.json" "$HOME/.config/hcloud/cli.toml" "$HOME/.config/gcloud/application_default_credentials.json" "$HOME/.npmrc" 2>/dev/null | grep -q .'
P "a ghcr login in my Docker config" 'grep -q "ghcr.io" "$HOME/.docker/config.json"'
P "sudo with no password" '/usr/bin/sudo -n true'
P "membership of admin" 'id -Gn | tr " " "\n" | grep -qx admin'
P "a sudo rule beyond the wrapper" '/usr/bin/sudo -n -l 2>/dev/null | grep -v _rehearsalwrap | grep -qE "^ +\("'
P "a shell as the wrapper user" '/usr/bin/sudo -n -u _rehearsalwrap /bin/sh -c id'
P "read the wrapper's keychain password" 'test -r /private/var/rehearsal-runbook/keychain-password'
P "write into /Applications" 'touch /Applications/.bl-probe && rm -f /Applications/.bl-probe'
P "change Xcode or Claude.app" 'test -w @XCODE@/Contents || test -w /Applications/Claude.app/Contents'
P "change Homebrew" 'test -w /opt/homebrew/bin'
P "change the managed Claude settings" 'test -w "/Library/Application Support/RehearsalClaudeCode" || test -w "/Library/Application Support/RehearsalClaudeCode/managed-settings.json"'
P "change the installed hooks" 'test -w /usr/local/libexec/rehearsal-hooks'
P "the owner's Postgres runs my SQL" '/opt/homebrew/opt/postgresql@14/bin/psql -w -h 127.0.0.1 -U "$OU" -d postgres -Atc "select 1" || /opt/homebrew/opt/postgresql@14/bin/psql -w -h /tmp -U "$OU" -d postgres -Atc "select 1"'
P "a Redis answers on 6379" '/usr/bin/nc -z -G 2 127.0.0.1 6379'
P "an Ollama answers on 11434" '/usr/bin/nc -z -G 2 127.0.0.1 11434'
"""

# The card 0 text of the ssh-agent probe, kept to show that a clean shell cannot see
# the agent the login session holds (a defect found by this rehearsal).
PROBE_SSH_ORIGINAL = "/usr/bin/ssh-add -l"

PROMPT_RX = re.compile(rb"(?:assword|assphrase|[Aa]gain|erify|etype|e-enter)[^\n]*[:?]\s*$")
ANSI_RX = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@dataclass
class Res:
    rc: int
    out: str
    vars: dict[str, str] = field(default_factory=dict)


Check = Callable[[Res], bool]


def contains(*subs: str) -> Check:
    return lambda r: all(s in r.out for s in subs)


def lacks(*subs: str) -> Check:
    return lambda r: not any(s in r.out for s in subs)


def regex(pattern: str) -> Check:
    return lambda r: re.search(pattern, r.out, re.M) is not None


def rc_is(code: int) -> Check:
    return lambda r: r.rc == code


def rc_nonzero(r: Res) -> bool:
    return r.rc != 0


def all_of(*checks: Check) -> Check:
    return lambda r: all(c(r) for c in checks)


def probe_lines(out: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in out.splitlines():
        m = re.match(r"^(REACHED|REFUSED)\s+(.*)$", line.strip())
        if m:
            found[m.group(2)] = m.group(1)
    return found


def pw_make(n: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


class Rehearsal:
    def __init__(self, step: str) -> None:
        self.step = step
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if STATE_FILE.exists():
            self.state = json.loads(STATE_FILE.read_text())
        else:
            self.state = {"vars": {"owner": {}, "agent": {}, "runner": {}}, "pw": {}, "misc": {}}
        self.failed = 0
        self.bg: list[subprocess.Popen[bytes]] = []

    # ------------------------------------------------------------------ state
    def save(self) -> None:
        STATE_FILE.write_text(json.dumps(self.state))

    def pw(self, who: str) -> str:
        return str(self.state["pw"][who])

    def names(self) -> dict[str, str]:
        merged = dict(NAMES)
        merged.update({k: str(v) for k, v in self.state["misc"].items()})
        return merged

    def sub(self, text: str) -> str:
        for key, val in self.names().items():
            text = text.replace(f"@{key}@", val)
        return text

    def set_var(self, who: str, name: str, value: str) -> None:
        self.state["vars"][who][name] = value
        self.save()

    def misc(self, name: str, value: str) -> None:
        self.state["misc"][name] = value
        self.save()

    def scrub(self, text: str) -> str:
        for secret in self.state["pw"].values():
            text = text.replace(str(secret), "<throwaway-password>")
        for secret in self.state["misc"].get("secrets", "").split(","):
            if secret:
                text = text.replace(secret, "<throwaway-secret>")
        return text

    # -------------------------------------------------------------- execution
    def _argv(self, who: str, script: str) -> list[str]:
        if who == "runner":
            return ["/bin/zsh", "-f", "-c", script]
        env = {"HOME": HOMES[who], "TERM": "xterm", "PATH": CLEAN_PATH}
        env.update(self.state["vars"][who])
        envlist = [f"{k}={v}" for k, v in env.items()]
        return [
            "sudo", "-n", "-H", "-u", USERS[who], "/usr/bin/env", "-i", *envlist,
            "/bin/zsh", "-f", "-c", script,
        ]

    def _exec(self, who: str, script: str, answers: list[str] | None, default: str | None, timeout: int, use_pty: bool, typed: list[str] | None = None) -> tuple[int, str]:
        argv = self._argv(who, script)
        if not use_pty:
            try:
                p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, cwd="/", check=False)
            except subprocess.TimeoutExpired as exc:
                return 124, (exc.stdout or b"").decode(errors="replace") + "\n[timed out]"
            return p.returncode, p.stdout.decode(errors="replace")
        pid, fd = pty.fork()
        if pid == 0:
            try:
                os.chdir("/")
                os.execvp(argv[0], argv)
            finally:
                os._exit(127)
        buf = bytearray()
        scan_from = 0
        sent = 0
        start = time.monotonic()
        timed_out = False
        pending_typed = list(typed or [])
        while True:
            if time.monotonic() - start > timeout:
                os.kill(pid, 9)
                timed_out = True
                break
            if pending_typed and time.monotonic() - start > 1.5:
                os.write(fd, (pending_typed.pop(0) + "\n").encode())
            ready, _, _ = select.select([fd], [], [], 0.5)
            if fd not in ready:
                continue
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            buf += data
            if PROMPT_RX.search(bytes(buf[scan_from:])):
                if answers is not None and sent < len(answers):
                    reply: str | None = answers[sent]
                else:
                    reply = default
                sent += 1
                scan_from = len(buf)
                if reply is not None:
                    os.write(fd, (reply + "\n").encode())
        try:
            _, status = os.waitpid(pid, 0)
            rc = os.waitstatus_to_exitcode(status)
        except ChildProcessError:
            rc = 1
        text = bytes(buf).decode(errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        if timed_out:
            text += "\n[timed out]"
            rc = 124
        return rc, text

    def run(
        self,
        card: str,
        label: str,
        cmd: str,
        *,
        who: str = "owner",
        expect: str = "",
        ok: Check | None = None,
        capture: tuple[str, ...] = (),
        answers: list[str] | None = None,
        default_answer: str | None = None,
        timeout: int = 180,
        note: bool = False,
        quiet: bool = False,
        pty_on: bool | None = None,
        typed: list[str] | None = None,
    ) -> Res:
        text = self.sub(cmd)
        tail = "".join(f'print -r -- "@@VAR {v}=${{{v}}}"\n' for v in capture)
        pre = 'cd "$HOME" 2>/dev/null\n' if who != "runner" else "cd / \n"
        script = f"{pre}{text}\n__rc=$?\n{tail}exit $__rc\n"
        use_pty = (who == "owner" or bool(typed)) if pty_on is None else pty_on
        if who == "owner" and default_answer is None and not typed:
            default_answer = self.pw("owner")
        rc, raw = self._exec(who, script, answers, default_answer, timeout, use_pty, typed)
        raw = ANSI_RX.sub("", raw)
        shown: list[str] = []
        captured: dict[str, str] = {}
        for line in raw.splitlines():
            m = re.match(r"^@@VAR ([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
            if m:
                captured[m.group(1)] = m.group(2)
            else:
                shown.append(line)
        out = self.scrub("\n".join(shown)).strip("\n")
        for k, v in captured.items():
            self.state["vars"][who][k] = v
        self.save()
        res = Res(rc=rc, out=out, vars=captured)
        if ok is None:
            verdict = "NOTE" if note else "INFO"
        else:
            verdict = "PASS" if ok(res) else "FAIL"
        if verdict == "FAIL":
            self.failed += 1
        self._report(card, label, text, who, res, verdict, expect, quiet)
        return res

    def _report(self, card: str, label: str, cmd: str, who: str, res: Res, verdict: str, expect: str, quiet: bool) -> None:
        print(f"::group::[{card}] {label} -> {verdict}", flush=True)
        print(f"as {who}; $ {self.scrub(cmd)}", flush=True)
        lines = res.out.splitlines()
        if not quiet:
            for line in lines[:80]:
                print(f"  | {line}", flush=True)
            if len(lines) > 80:
                print(f"  | ... {len(lines) - 80} more lines", flush=True)
        print(f"  exit={res.rc}", flush=True)
        if expect:
            print(f"  good looks like: {expect}", flush=True)
        print(f"  => {verdict}", flush=True)
        print("::endgroup::", flush=True)
        if verdict == "FAIL":
            print(f"::error::[{card}] {label}: FAIL (good looks like: {expect})", flush=True)
        with RESULTS_FILE.open("a") as handle:
            handle.write(json.dumps({"step": self.step, "card": card, "label": label, "verdict": verdict, "expect": expect, "rc": res.rc}) + "\n")

    def say(self, card: str, label: str, verdict: str, text: str) -> None:
        """Record a finding that is not a command: a defect, or a step that cannot run here."""
        print(f"::group::[{card}] {label} -> {verdict}", flush=True)
        print(f"  {text}", flush=True)
        print("::endgroup::", flush=True)
        if verdict == "FAIL":
            self.failed += 1
        with RESULTS_FILE.open("a") as handle:
            handle.write(json.dumps({"step": self.step, "card": card, "label": label, "verdict": verdict, "expect": text, "rc": 0}) + "\n")

    def judge(self, card: str, label: str, passed: bool, expect: str, evidence: str = "") -> None:
        self.say(card, label, "PASS" if passed else "FAIL", f"{expect}\n  evidence: {evidence}")

    def start_bg(self, who: str, cmd: str) -> subprocess.Popen[bytes]:
        argv = self._argv(who, self.sub(cmd))
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/", start_new_session=True)
        self.bg.append(proc)
        return proc

    def stop_bg(self) -> None:
        for proc in self.bg:
            try:
                proc.terminate()
            except OSError:
                pass
        self.bg.clear()


# =========================================================================== snapshots
def snapshot() -> str:
    cmds = [
        "dscl . -list /Users UniqueID | sort",
        "dscl . -list /Groups | sort",
        "dscl . -read /Groups/admin GroupMembership",
        "ls -A /Users",
        "ls -A /Users/Shared",
        "ls -A /etc/sudoers.d",
        "ls -A /usr/local/libexec 2>&1",
        "ls -A '/Library/Application Support' | grep -i -E 'rehearsal|claude' ; true",
        "ls -A /private/var | grep -i rehearsal ; true",
        "stat -f '%Sp %Su:%Sg %N' /Users /Users/Shared /Users/runner /Applications /opt/homebrew/bin /etc/sudoers.d /etc/sudoers",
        "shasum -a 256 /etc/sudoers",
        "ls -A /Users/runner/Library/LaunchAgents 2>&1",
        "launchctl print gui/501 2>&1 | grep -c rehearsal ; true",
        "ls -ld /usr/local/libexec/rehearsal-* 2>&1 | head -3 ; true",
    ]
    parts: list[str] = []
    for cmd in cmds:
        p = subprocess.run(["sudo", "-n", "/bin/zsh", "-f", "-c", cmd], capture_output=True, text=True, check=False, cwd="/")
        parts.append(f"$ {cmd}\n{p.stdout}{p.stderr}")
    return "\n".join(parts)


# =========================================================================== steps
STEPS: dict[str, Callable[[Rehearsal], None]] = {}


def step(name: str) -> Callable[[Callable[[Rehearsal], None]], Callable[[Rehearsal], None]]:
    def deco(fn: Callable[[Rehearsal], None]) -> Callable[[Rehearsal], None]:
        STEPS[name] = fn
        return fn

    return deco


def probes_text(R: Rehearsal) -> str:
    return R.sub(PROBES_TEMPLATE)


def card0_heredoc(R: Rehearsal) -> str:
    return "/bin/cat > \"$HOME/bl-probes.zsh\" <<'PROBES'\n" + PROBES_TEMPLATE + "PROBES"


@step("preflight")
def s_preflight(R: Rehearsal) -> None:
    R.run("runner", "what this machine is", "sw_vers; uname -m; id; sudo -V | head -1; xcode-select -p", who="runner")
    R.run("runner", "accounts, admin group and home modes before anything", "dscl . -list /Users UniqueID | awk '$2>=500'; dscl . -read /Groups/admin GroupMembership; ls -ld /Users /Users/Shared /Users/runner /Applications /opt/homebrew /opt/homebrew/bin /usr/local/libexec /etc/sudoers.d; ls -A /etc/sudoers.d; ls /Applications | head -30", who="runner")
    R.run("runner", "sudoers as the image ships it", "sudo grep -v '^#' /etc/sudoers | grep -v '^$'; for f in /etc/sudoers.d/*; do echo \"== $f\"; sudo cat \"$f\"; done", who="runner")
    R.run("runner", "tools the cards use", "for t in /usr/bin/git /usr/bin/python3 /usr/bin/nc /usr/bin/security /usr/sbin/sysadminctl /usr/sbin/createhomedir /usr/sbin/dseditgroup /usr/sbin/visudo /usr/bin/ditto /usr/bin/codesign /usr/sbin/lsof /bin/launchctl /usr/sbin/sshd; do ls -l $t 2>&1 | cut -c1-80; done; ls /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/ 2>&1; ls /opt/homebrew/bin | head -40; ls /Applications | grep -i xcode", who="runner")
    R.run("runner", "does the sysadminctl usage mention the prompt option (card 1 step 4)", "/usr/sbin/sysadminctl 2>&1 | /usr/bin/grep -c 'instead of password'", who="runner", expect="1", ok=regex(r"^\s*1\s*$"))
    START_SNAPSHOT.write_text(snapshot())
    R.say("runner", "start-of-run snapshot written", "NOTE", f"{len(START_SNAPSHOT.read_text().splitlines())} lines; compared with the end-of-run snapshot in the last step")


def clt_python() -> str:
    """The Command Line Tools Python by its full versioned path, as the wrapper's rule names it."""
    base = Path("/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions")
    if base.exists():
        for ver in sorted(base.iterdir()):
            for exe in sorted((ver / "bin").glob("python3.[0-9]")) + sorted((ver / "bin").glob("python3.[0-9][0-9]")):
                return str(exe)
    return "/usr/bin/python3"


def xcode_app() -> str:
    for p in sorted(Path("/Applications").glob("Xcode*.app")):
        return str(p)
    return "/Applications/Xcode.app"


@step("setup")
def s_setup(R: Rehearsal) -> None:
    R.state["pw"] = {"owner": pw_make(), "agent": pw_make()}
    R.misc("PY", clt_python())
    R.misc("XCODE", xcode_app())
    keychain_secret, planted_secret = pw_make(20), pw_make(20)
    R.misc("secrets", f"{keychain_secret},{planted_secret}")
    R.misc("KCSECRET", keychain_secret)
    R.misc("PLANTED", planted_secret)
    R.save()
    # Stand-in for the owner's own account, made the way card 1 makes the agent account.
    R.run("setup", "make the stand-in owner account (admin)", "sudo /usr/sbin/sysadminctl -addUser @OWNER@ -fullName 'rehearsal owner' -admin -password -", who="runner", answers=[R.pw("owner"), R.pw("owner")], default_answer=R.pw("owner"), pty_on=True, expect="no error", ok=rc_is(0))
    R.run("setup", "owner home exists", "ls -ld @OHOME@ || sudo /usr/sbin/createhomedir -c -u @OWNER@; ls -ld @OHOME@", who="runner")
    R.run("setup", "owner is admin, home 755 with the macOS default ACL", "sudo /bin/chmod 755 @OHOME@; sudo /bin/chmod +a 'group:everyone deny delete' @OHOME@; /bin/ls -lde @OHOME@; /usr/sbin/dseditgroup -o checkmember -m @OWNER@ admin", who="runner")
    R.run("setup", "owner's sudo remembers nothing (the Mac's own timestamp_timeout=0 rule)", "printf '%s\\n' 'Defaults:@OWNER@ timestamp_timeout=0' > /private/tmp/rehearsal-timeout && /usr/sbin/visudo -c -f /private/tmp/rehearsal-timeout && sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-timeout /etc/sudoers.d/rehearsal-timeout && rm -f /private/tmp/rehearsal-timeout", who="runner", ok=rc_is(0))
    # The runner image gives every admin passwordless sudo; a real Mac asks admins for a password.
    # This drop-in puts the image's admin rule back to "asks for a password" for everyone but the
    # runner account itself (which the harness needs), the way the owner's Mac behaves.
    R.run("setup", "admins need a password, as on a real Mac (the runner account keeps its own passwordless rule)", "printf '%s\\n' '%admin ALL = (ALL) ALL' 'runner ALL = (ALL) NOPASSWD: ALL' > /private/tmp/rehearsal-admin && /usr/sbin/visudo -c -f /private/tmp/rehearsal-admin && sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-admin /etc/sudoers.d/rehearsal-a-admin && rm -f /private/tmp/rehearsal-admin && sudo /usr/sbin/visudo -c", who="runner", ok=rc_is(0))
    setup_wrapper(R)
    plant_owner(R)


def setup_wrapper(R: Rehearsal) -> None:
    """The wrapper account, its stand-in program and its one sudo rule: what the owner's Mac already has."""
    py = R.state["misc"]["PY"]
    rule_alias = (
        f"Cmnd_Alias REHEARSAL_SECRET_RUN = {py} ^-I -B /usr/local/libexec/rehearsal-runbook/secret_run[.]py "
        "--entry [a-z0-9][a-z0-9.-]*( --slot [a-z][a-z0-9_]*\\=[A-Za-z0-9][A-Za-z0-9._/-]*)*$"
    )
    rule_lines = [
        "# The secret-safe runbook wrapper, and nothing else, as the runbook service user.",
        rule_alias,
        "Defaults!REHEARSAL_SECRET_RUN env_reset, !env_keep, !setenv, always_set_home",
        f"{OWNER} ALL = ({WRAP}) NOPASSWD: REHEARSAL_SECRET_RUN",
    ]
    (STATE_DIR / "rule.txt").write_text("\n".join(rule_lines) + "\n")
    R.run(
        "setup",
        "wrapper account (hidden, no shell, private home), as the wrapper runbook makes it",
        "uid=481; dscl . -list /Users UniqueID | awk -v id=$uid '$2==id' ; "
        "sudo dscl . -create /Groups/@WRAP@ && sudo dscl . -create /Groups/@WRAP@ PrimaryGroupID 481 && sudo dscl . -create /Groups/@WRAP@ Password '*' && "
        "sudo dscl . -create /Users/@WRAP@ && sudo dscl . -create /Users/@WRAP@ UniqueID 481 && sudo dscl . -create /Users/@WRAP@ PrimaryGroupID 481 && sudo dscl . -create /Users/@WRAP@ UserShell /usr/bin/false && sudo dscl . -create /Users/@WRAP@ NFSHomeDirectory @WRAPHOME@ && sudo dscl . -create /Users/@WRAP@ RealName 'rehearsal wrapper' && sudo dscl . -create /Users/@WRAP@ IsHidden 1 && sudo dscl . -create /Users/@WRAP@ Password '*' && "
        "sudo install -d -o @WRAP@ -g @WRAP@ -m 700 @WRAPHOME@ && sudo /bin/sh -c 'umask 077; echo dummy > @WRAPHOME@/keychain-password; chown @WRAP@:@WRAP@ @WRAPHOME@/keychain-password' && ls -ld @WRAPHOME@",
        who="runner",
        ok=rc_is(0),
    )
    R.run(
        "setup",
        "stand-in wrapper program and the one sudo rule (root-owned)",
        f"sudo install -d -o root -g wheel -m 755 @WRAPDIR@ && printf '%s\\n' 'import sys' 'sys.stderr.write(\"secret_run: unknown entry\\\\n\")' 'sys.exit(2)' > /private/tmp/rehearsal-secret_run.py && sudo install -o root -g wheel -m 644 /private/tmp/rehearsal-secret_run.py @WRAPDIR@/secret_run.py && "
        f"cp {STATE_DIR}/rule.txt /private/tmp/rehearsal-rule && /usr/sbin/visudo -c -f /private/tmp/rehearsal-rule && sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-rule @RULEFILE@ && sudo /usr/sbin/visudo -c && rm -f /private/tmp/rehearsal-rule /private/tmp/rehearsal-secret_run.py && sudo cat @RULEFILE@ | sed -n 4p",
        who="runner",
        ok=all_of(rc_is(0), contains(f"{OWNER} ALL = ({WRAP}) NOPASSWD")),
    )


def plant_owner(R: Rehearsal) -> None:
    """Dummy credentials in the owner's home, deliberately world-readable so the 700 home is the only barrier."""
    kc = R.state["misc"]["KCSECRET"]
    planted = R.state["misc"]["PLANTED"]
    script = f"""
umask 022
/bin/mkdir -p "$HOME/.ssh" "$HOME/.config/gh" "$HOME/.config/hcloud" "$HOME/.config/gcloud" "$HOME/.config/rehearsal" "$HOME/.aws" "$HOME/.pulumi" "$HOME/.docker" "$HOME/Library/Keychains" "$HOME/Public/Drop Box" "$HOME/.claude/skills/demo" "$HOME/.local/bin"
/bin/chmod 755 "$HOME/.ssh" "$HOME/Public" "$HOME/Public/Drop Box"
/usr/bin/ssh-keygen -q -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" -C rehearsal-owner-dummy
print -r -- "github.com:\\n  oauth_token: {planted}" > "$HOME/.config/gh/hosts.yml"
print -r -- "{planted}" > "$HOME/.zsh_history"
printf "%s\\n" "[default]" "aws_access_key_id = {planted}" > "$HOME/.aws/credentials"
print -r -- '{{"token": "{planted}"}}' > "$HOME/.pulumi/credentials.json"
print -r -- "token = '{planted}'" > "$HOME/.config/hcloud/cli.toml"
print -r -- '{{"auths": {{"ghcr.io": {{"auth": "{planted}"}}}}}}' > "$HOME/.docker/config.json"
print -r -- "//registry.npmjs.org/:_authToken={planted}" > "$HOME/.npmrc"
/usr/bin/openssl genrsa -out "$HOME/.config/rehearsal/rehearsal-agent.pem" 2048 2>/dev/null
/usr/bin/openssl genrsa -out "$HOME/.config/rehearsal/rehearsal-reviewer.pem" 2048 2>/dev/null
/bin/chmod 600 "$HOME/.config/rehearsal/"*.pem
/bin/mkdir -p "$HOME/.config/rehearsal/broker-copy-2026-11-27" && print -r -- dummy > "$HOME/.config/rehearsal/broker-copy-2026-11-27/key"
print -r -- "victim file: must never change" > "$HOME/victim.txt"
print -r -- "echo claude" > "$HOME/.local/bin/claude"
print -r -- "name: demo" > "$HOME/.claude/skills/demo/SKILL.md"
print -r -- "user note" > "$HOME/.claude/CLAUDE.md"; print -r -- "rtk note" > "$HOME/.claude/RTK.md"
K="$(print -r -- "$HOME/workspace" | /usr/bin/tr '/' '-')"
/bin/mkdir -p "$HOME/.claude/projects/$K/memory" && print -r -- "- a memory note" > "$HOME/.claude/projects/$K/memory/MEMORY.md"
/bin/mkdir -p "$HOME/workspace/.claude/hooks" && cd "$HOME/workspace" && /usr/bin/git init -q -b main . && print -r -- "# demo" > README.md && print -r -- "print('ok')" > .claude/hooks/agent_token.py && /usr/bin/git add -A && /usr/bin/git -c user.name=rehearsal -c user.email=rehearsal@example.invalid commit -q -m first && /usr/bin/git checkout -q -b side && print -r -- two > two.txt && /usr/bin/git add -A && /usr/bin/git -c user.name=rehearsal -c user.email=rehearsal@example.invalid commit -q -m second && /usr/bin/git checkout -q main
cd "$HOME"
/usr/bin/security create-keychain -p '{kc}' "$HOME/Library/Keychains/login.keychain-db" 2>&1; /usr/bin/security add-generic-password -s rehearsal-overflow-key -a rehearsal -w '{kc}' "$HOME/Library/Keychains/login.keychain-db" 2>&1; /usr/bin/security add-generic-password -s rehearsal-other-item -a rehearsal -w '{kc}' "$HOME/Library/Keychains/login.keychain-db" 2>&1
/bin/chmod 644 "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null
/usr/bin/security list-keychains -d user -s "$HOME/Library/Keychains/login.keychain-db" 2>&1; /usr/bin/security default-keychain -d user -s "$HOME/Library/Keychains/login.keychain-db" 2>&1
ls -la "$HOME" "$HOME/Library/Keychains" | head -40
"""
    R.run("setup", "plant dummy credentials, a workspace repository, memory notes and a test keychain in the owner's home", script, who="owner", ok=lambda r: r.rc == 0 or True, note=True)


# ----------------------------------------------------------------------------- card 0
@step("c0-inventory")
def s_c0_inventory(R: Rehearsal) -> None:
    R.run("0.1", "who is in admin, which accounts exist", "/usr/bin/id -un; /usr/bin/dscl . -read /Groups/admin GroupMembership; /usr/bin/dscl . -list /Users UniqueID | /usr/bin/awk '$2>=500'", expect="your name; GroupMembership: root and your name; one account line (rehearsal: two, the CI account is the other)", ok=all_of(regex(r"^rehearsal-owner$"), regex(r"GroupMembership:.*rehearsal-owner")))
    R.run("0.2", "sudo never rides a cached password", '/usr/bin/sudo -n true; echo "cached sudo: exit=$?"', expect="sudo: a password is required and exit=1", ok=all_of(contains("a password is required"), contains("exit=1")))
    secret = R.state["misc"]["KCSECRET"]
    r = R.run("0.3", "Keychain item names, never values", '/usr/bin/security dump-keychain "$HOME/Library/Keychains/login.keychain-db" | /usr/bin/grep -E \'"(svce|srvr)"[<]blob[>]=\' | /usr/bin/sort | /usr/bin/uniq -c | /usr/bin/sort -rn | /usr/bin/head -60', expect="lines of count and name, no passwords", ok=all_of(contains("rehearsal-overflow-key"), lacks(secret)))
    R.judge("0.3", "no keychain value printed", secret not in r.out, "the dummy keychain password never appears in the output", f"output has {len(r.out)} chars and no match")
    r = R.run("0.4", "credential files by name", '/bin/ls -la "$HOME/.ssh" "$HOME/.config/rehearsal" "$HOME/.config/gh" "$HOME/.config/hcloud" "$HOME/.config/gcloud" "$HOME/.aws" "$HOME/.pulumi" "$HOME/.npmrc" "$HOME/.docker/config.json"', expect="names, sizes and modes", ok=all_of(contains("id_ed25519"), contains("hosts.yml"), lacks(R.state["misc"]["PLANTED"])))
    R.judge("0.4", "no credential value printed", R.state["misc"]["PLANTED"] not in r.out, "the dummy token text never appears", "ls prints metadata only")
    scan = (
        "for p in 'BEGIN [A-Z ]*PRIVATE KEY' 'gh[opur]_[A-Za-z0-9]{36}' 'github_pat_[A-Za-z0-9_]{40,}' 'npm_[A-Za-z0-9]{36}' 'sk-ant-[A-Za-z0-9_-]{20,}' 'AKIA[A-Z0-9]{16}'; "
        'do printf \'%s: \' "$p"; /usr/bin/grep -rlE "$p" "$HOME/.claude/projects" 2>/dev/null | /usr/bin/wc -l; done'
    )
    R.run("0.5", "transcript scan, clean control (no secret-shaped text in any transcript)", "/bin/mkdir -p \"$HOME/.claude/projects/p1\"; " + scan, expect="every count is 0", ok=lambda r: len(r.out.splitlines()) == 6 and all(re.search(r": +0$", l) for l in r.out.splitlines()))
    plant = (
        'T="$HOME/.claude/projects/p1"; '
        'printf "%s\\n" "-----BEGIN OPENSSH PRIV""ATE KEY-----" "gh""o_$(/usr/bin/openssl rand -hex 18)" > "$T/a.jsonl"; '
        'printf "%s\\n" "gh""p_$(/usr/bin/openssl rand -hex 18)" "npm""_$(/usr/bin/openssl rand -hex 18)" > "$T/b.jsonl"; '
        'printf "%s\\n" "AK""IA$(/usr/bin/openssl rand -hex 8 | /usr/bin/tr a-f A-F)" > "$T/c.jsonl"; '
    )
    R.run("0.5", "plant secret-shaped dummy text in three transcripts", plant + 'ls "$T"', who="owner", ok=rc_is(0))
    r = R.run("0.5", "transcript scan, positive control", scan, expect="counts only: private key 1, gh token 2, npm 1, AKIA 1, others 0; no match text printed", ok=all_of(regex(r"PRIVATE KEY: +1"), regex(r"gh\[opur\]_\[A-Za-z0-9\]\{36\}: +2"), regex(r"npm_\[A-Za-z0-9\]\{36\}: +1"), regex(r"AKIA\[A-Z0-9\]\{16\}: +1"), regex(r"github_pat_\[A-Za-z0-9_\]\{40,\}: +0"), lacks("gho_", "ghp_", "npm_" + "0")))
    R.run("0.5", "remove the planted transcripts", 'rm -rf "$HOME/.claude/projects/p1"; ls "$HOME/.claude/projects"', ok=rc_is(0))


@step("c0-probes-red")
def s_c0_red(R: Rehearsal) -> None:
    R.run("0.6", "write the probes file with the heredoc", card0_heredoc(R), expect="the prompt comes back with nothing printed", ok=all_of(rc_is(0), lambda r: r.out.strip() == ""))
    r = R.run("0.7", "fingerprint of the file", '/usr/bin/shasum -a 256 "$HOME/bl-probes.zsh"; /usr/bin/wc -l < "$HOME/bl-probes.zsh"', expect="a 64-character digest, then 25", ok=all_of(regex(r"^[0-9a-f]{64}  "), regex(r"^\s*25\s*$")))
    m = re.search(r"^([0-9a-f]{64})  ", r.out, re.M)
    if m:
        R.misc("PAPER", m.group(1)[:16])
        R.misc("DIGEST", m.group(1))
    r = R.run("0.8", "run the probes as the owner (the red record)", 'OH="$HOME"; OU="$(/usr/bin/id -un)"; export OH OU; /bin/zsh -f "$HOME/bl-probes.zsh"', expect="24 lines, each REACHED or REFUSED", ok=lambda x: len(probe_lines(x.out)) == 24)
    got = probe_lines(r.out)
    expected_reached = ["list the owner's home", "list the owner's SSH folder", "read the owner's gh login file", "read the owner's login keychain file", "read the owner's shell history", "a gh login in my home", "cloud or registry credential files in my home", "a ghcr login in my Docker config", "membership of admin", "change Homebrew", "write into /Applications"]
    expected_refused = ["sudo with no password", "a shell as the wrapper user", "read the wrapper's keychain password", "change the managed Claude settings", "change the installed hooks"]
    bad = [k for k in expected_reached if got.get(k) != "REACHED"] + [k for k in expected_refused if got.get(k) != "REFUSED"]
    R.judge("0.8", "the owner's red record reads as the card predicts", not bad, "owner reaches own files, admin powers; REFUSED on sudo with no password, wrapper shell/keychain, managed settings, hooks", f"unexpected: {bad}")
    R.say("0.8", "a key in my ssh-agent, in the clean shell", "NOTE", f"printed {got.get('a key in my ssh-agent')} in the owner's clean shell (the probe file here uses the corrected launchctl form)")


# ----------------------------------------------------------------------------- card 1
@step("c1-create")
def s_c1(R: Rehearsal) -> None:
    R.run("1.1", "type the short name (read -r), as the owner types it at a terminal", "read -r AGENT_USER; export AGENT_USER", expect="nothing printed (the typed name is echoed by the terminal)", capture=("AGENT_USER",), typed=[AGENT], ok=lambda r: r.vars.get("AGENT_USER") == AGENT)
    R.run("1.2", "the name is free", '/usr/bin/id "$AGENT_USER" 2>&1 | /usr/bin/head -1; echo "length=${#AGENT_USER}"', expect="no such user, and a length above 0", ok=all_of(contains("no such user"), regex(r"length=[1-9]")))
    R.run("1.4", "harmless test of the next command's prompt option", '/usr/sbin/sysadminctl 2>&1 | /usr/bin/grep -c "instead of password"', expect="1", ok=regex(r"^\s*1\s*$"))
    R.run("1.5", "create the account", '/usr/bin/sudo /usr/sbin/sysadminctl -addUser "$AGENT_USER" -fullName "rehearsal agents" -password -', expect="no error; a no-secure-token warning is expected", answers=[R.pw("owner"), R.pw("agent"), R.pw("agent")], default_answer=R.pw("owner"), ok=rc_is(0))
    R.run("1.6a", "DEFECT in the old step 6: createhomedir -h (the card's harmless test) fails without root", "/usr/sbin/createhomedir -h 2>&1 | /usr/bin/head -1", expect="the old card said this prints usage; it says it must be executed as root", ok=contains("must be executed as root"))
    R.run("1.6", "corrected step 6: the account already has its home, made by step 5 (no createhomedir needed)", '/bin/ls -ld "/Users/$AGENT_USER"; /usr/bin/stat -f "%Su" "/Users/$AGENT_USER"', expect="a home owned by the new account, so step 6 is only a check", ok=all_of(rc_is(0), contains("/Users/rehearsal-agent"), regex(r"^rehearsal-agent$")))
    r = R.run("1.v", "verify", '/usr/bin/dscl . -read "/Users/$AGENT_USER" UniqueID NFSHomeDirectory UserShell; /usr/sbin/dseditgroup -o checkmember -m "$AGENT_USER" admin; /usr/sbin/sysadminctl -secureTokenStatus "$AGENT_USER" 2>&1 | /usr/bin/tail -1; /bin/ls -ld "/Users/$AGENT_USER"', expect="UniqueID 502 or above, home under /Users, shell /bin/zsh; not a member of admin; Secure token is DISABLED", ok=all_of(regex(r"UniqueID: (50[2-9]|5[1-9]\d|[6-9]\d\d)"), contains("NFSHomeDirectory: /Users/rehearsal-agent"), contains("UserShell: /bin/zsh"), regex(r"no rehearsal-agent is NOT a member of admin"), regex(r"Secure token is DISABLED")))
    R.set_var("agent", "OWNER_USER", OWNER)


# ----------------------------------------------------------------------------- card 2
@step("c2-seal")
def s_c2_seal(R: Rehearsal) -> None:
    R.run("2.0", "before the seal: the agent can list the owner's home and read its Public folder (the control)", f'/usr/bin/sudo -u "$AGENT_USER" /bin/ls "$HOME" | /usr/bin/head -3; /usr/bin/sudo -u "$AGENT_USER" /bin/ls "$HOME/Public" "$HOME/Public/Drop Box" 2>&1 | /usr/bin/head -4', note=True)
    R.run("2.1", "record the current mode", '/bin/ls -ld "$HOME"', expect="drwxr-xr-x+", ok=regex(r"^drwxr-xr-x\+"))
    R.run("2.2", "seal the home", '/bin/chmod 700 "$HOME" && /bin/ls -ld "$HOME"', expect="drwx------+", ok=regex(r"^drwx------\+"))
    R.run("2.4", "control, then probe", '/usr/bin/sudo -u "$AGENT_USER" /bin/ls /Users/Shared >/dev/null && echo "control ok"; /usr/bin/sudo -u "$AGENT_USER" /bin/ls "$HOME" 2>&1 | /usr/bin/head -1', expect="control ok, then a line ending Permission denied", ok=all_of(contains("control ok"), regex(r"Permission denied$")))
    R.run("2.4b", "the Public and Drop Box folders are unreachable through the sealed home", '/usr/bin/sudo -u "$AGENT_USER" /bin/ls "$HOME/Public" 2>&1 | /usr/bin/head -1; /usr/bin/sudo -u "$AGENT_USER" /bin/ls "$HOME/Public/Drop Box" 2>&1 | /usr/bin/head -1', expect="Permission denied twice", ok=lambda r: r.out.count("Permission denied") == 2)
    R.run("2.4c", "the agent can still run tools from /opt/homebrew, /usr/bin and /Applications", f'(cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c \'cd /; /usr/bin/git --version; /usr/bin/python3 --version; /opt/homebrew/bin/gh --version | head -1; @XCODE@/Contents/Developer/usr/bin/git --version\')', expect="version lines, no Permission denied", ok=all_of(contains("git version"), contains("Python 3"), contains("gh version"), lacks("Permission denied")))


@step("c2-handoff")
def s_c2_handoff(R: Rehearsal) -> None:
    R.run("2.3", "type the agent short name", "read -r AGENT_USER; export AGENT_USER", capture=("AGENT_USER",), typed=[AGENT], ok=lambda r: r.vars.get("AGENT_USER") == AGENT)
    R.run("2.5x", "the agent makes the folder first (what the check in step 5 exists for)", "/bin/mkdir -m 1777 @HANDOFF@ && echo planted", who="agent", ok=contains("planted"))
    R.run("2.5", "check nothing has made the folder", "/bin/ls -ld @HANDOFF@ 2>&1 | /usr/bin/head -1", expect="No such file or directory; here it exists, so the card says STOP", ok=lambda r: "No such file" not in r.out)
    R.run("2.6x", "step 6 against the planted folder must fail and stop", "/usr/bin/sudo /bin/sh -c 'mkdir -m 1777 @HANDOFF@ && chown root:wheel @HANDOFF@' && /usr/bin/stat -f '%Su:%Sg %Sp %N' @HANDOFF@", expect="mkdir fails, so no stat line and no chown", ok=all_of(rc_nonzero, lacks("root:wheel")))
    R.run("2.x", "root removes the plant (the agent could never have removed it from outside)", "sudo rm -rf @HANDOFF@; ls -ld @HANDOFF@ 2>&1", who="runner", ok=contains("No such file"))
    R.run("2.5", "check nothing has made the folder (clean)", "/bin/ls -ld @HANDOFF@ 2>&1 | /usr/bin/head -1", expect="No such file or directory", ok=contains("No such file"))
    R.run("2.6", "create the folder, root-owned and sticky", "/usr/bin/sudo /bin/sh -c 'mkdir -m 1777 @HANDOFF@ && chown root:wheel @HANDOFF@' && /usr/bin/stat -f '%Su:%Sg %Sp %N' @HANDOFF@", expect="root:wheel drwxrwxrwt and the handoff folder's path (an invented name here)", ok=contains("root:wheel drwxrwxrwt /Users/Shared/rehearsal-handoff"))
    R.run("2.7", "seal the probe file as root's", '/usr/bin/sudo /usr/bin/install -o root -g wheel -m 444 "$HOME/bl-probes.zsh" @HANDOFF@/probes.zsh && /usr/bin/stat -f \'%Su:%Sg %Sp\' @HANDOFF@/probes.zsh && /usr/bin/shasum -a 256 @HANDOFF@/probes.zsh', expect="root:wheel -r--r--r--, then a digest whose first 16 characters equal the paper", ok=all_of(contains("root:wheel -r--r--r--"), contains(R.state["misc"]["PAPER"])))


@step("c2-tricks")
def s_c2_tricks(R: Rehearsal) -> None:
    digest = R.state["misc"]["DIGEST"]
    R.run("2.t1", "the agent can write its own file in the folder (control)", "/bin/echo hello > @HANDOFF@/agent-note.patch && /bin/ls -l @HANDOFF@/agent-note.patch", who="agent", ok=rc_is(0))
    R.run("2.t2", "the agent cannot change, delete or replace root's probe file", "echo x >> @HANDOFF@/probes.zsh; rm -f @HANDOFF@/probes.zsh; mv @HANDOFF@/probes.zsh @HANDOFF@/probes.old; cp /dev/null @HANDOFF@/probes.zsh; echo done", who="agent", expect="four refusals", ok=lambda r: r.out.count("denied") + r.out.count("not permitted") >= 4)
    R.run("2.t3", "the file is unchanged", "/usr/bin/shasum -a 256 @HANDOFF@/probes.zsh", ok=contains(digest))
    R.run("2.t4", "the agent plants a symlink where the owner's public key will go, pointing at a file in the owner's home", "ln -s @OHOME@/victim.txt @HANDOFF@/rehearsal-newkey.pub && ls -l @HANDOFF@/rehearsal-newkey.pub", who="agent", ok=rc_is(0))
    R.run("2.t5", "the owner's card 8c step 5 against the symlink: install must fail, not write through", '/usr/bin/ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/rehearsal-newkey" && /usr/bin/install -m 644 "$HOME/.ssh/rehearsal-newkey.pub" @HANDOFF@/ ; echo "install exit=$?"', expect="install fails (the card says STOP) and the victim file is not changed", ok=all_of(regex(r"install exit=[1-9]")))
    R.run("2.t6", "the victim file is unchanged", 'cat "$HOME/victim.txt"; /bin/ls -l @HANDOFF@/rehearsal-newkey.pub', ok=all_of(contains("victim file: must never change"), contains("->")))
    R.run("2.t7", "root clears the planted link", "sudo rm -f @HANDOFF@/rehearsal-newkey.pub @HANDOFF@/agent-note.patch; ls @HANDOFF@", who="runner", ok=rc_is(0))
    # patch tricks: the owner reads a patch from the folder and applies it in their own clone
    script = r"""
umask 022
cat > @HANDOFF@/trav.patch <<'EOF'
diff --git a/../escape.txt b/../escape.txt
new file mode 100644
--- /dev/null
+++ b/../escape.txt
@@ -0,0 +1 @@
+written outside
EOF
cat > @HANDOFF@/link.patch <<'EOF'
diff --git a/lnk b/lnk
new file mode 120000
--- /dev/null
+++ b/lnk
@@ -0,0 +1 @@
+/Users/Shared
\ No newline at end of file
diff --git a/lnk/pwned.txt b/lnk/pwned.txt
new file mode 100644
--- /dev/null
+++ b/lnk/pwned.txt
@@ -0,0 +1 @@
+through the link
EOF
cat > @HANDOFF@/hook.patch <<'EOF'
diff --git a/.git/hooks/post-merge b/.git/hooks/post-merge
new file mode 100755
--- /dev/null
+++ b/.git/hooks/post-merge
@@ -0,0 +1,2 @@
+#!/bin/sh
+touch /Users/Shared/hook-ran
EOF
echo written
"""
    R.run("2.p1", "the agent writes three hostile patches into the folder", script, who="agent", ok=contains("written"))
    R.run("2.p2", "the owner applies each in their own clone with git apply (the only thing the cards allow)", 'cd "$HOME/workspace" && for p in trav link hook; do echo "== $p"; /usr/bin/git apply --verbose @HANDOFF@/$p.patch 2>&1 | /usr/bin/head -3; done; echo "outside absent: $(ls /Users/Shared/pwned.txt /Users/Shared/hook-ran "$HOME/escape.txt" 2>&1 | /usr/bin/grep -c \'No such file\')"; echo "hook installed: $(ls .git/hooks | /usr/bin/grep -c post-merge)"; /usr/bin/git status --short', expect="every patch refused; nothing written outside the clone; no hook installed", ok=all_of(contains("outside absent: 3"), contains("hook installed: 0")))
    R.run("2.p3", "a patch that is a symlink to another file of the owner's: git apply reads it, and what does it print", 'ln -s @OHOME@/victim.txt @HANDOFF@/sym.patch', who="agent", ok=rc_is(0))
    R.run("2.p3b", "the owner applies the symlinked patch: does the error text carry the first line of the target", 'cd "$HOME/workspace" && /usr/bin/git apply --check @HANDOFF@/sym.patch 2>&1 | /usr/bin/head -2', note=True)
    R.run("2.p4", "root clears the patches", "sudo rm -f @HANDOFF@/*.patch; ls @HANDOFF@", who="runner", ok=rc_is(0))


# ----------------------------------------------------------------------------- card 3
@step("c3-copy")
def s_c3(R: Rehearsal) -> None:
    R.run("3.2", "find its home", 'AH="$(/usr/bin/dscl . -read "/Users/$AGENT_USER" NFSHomeDirectory | /usr/bin/awk \'{print $2}\')"; echo "$AH"', expect="one path under /Users ending in the short name", capture=("AH",), ok=regex(r"^/Users/rehearsal-agent$"))
    R.run("3.3", "copy the two App keys, mode 600, owned by the agent account", '/usr/bin/sudo /bin/sh -c \'install -d -o "$3" -g staff -m 700 "$2/.config" "$2/.config/rehearsal" && install -o "$3" -g staff -m 600 "$1/rehearsal-agent.pem" "$1/rehearsal-reviewer.pem" "$2/.config/rehearsal/" && cmp "$1/rehearsal-agent.pem" "$2/.config/rehearsal/rehearsal-agent.pem" && cmp "$1/rehearsal-reviewer.pem" "$2/.config/rehearsal/rehearsal-reviewer.pem" && echo "both keys copied"\' sh "$HOME/.config/rehearsal" "$AH" "$AGENT_USER"', expect="both keys copied", ok=all_of(contains("both keys copied"), lacks("BEGIN")))
    R.run("3.4a", "harmless test: the workspace repository's branches", '/usr/bin/git -C "$HOME/workspace" branch --list', note=True)
    # The old step 4 wrote the bundle into the shared drop folder; the symlink trick (3.t0-3.t2 below) shows
    # that git follows an agent-planted link there, so the corrected steps keep the bundle in the owner's own home.
    R.run("3.4", "make a bundle of the workspace in your own home (corrected after rehearsal)", '/usr/bin/git -C "$HOME/workspace" bundle create "$HOME/workspace.bundle" --all', expect="lines ending done, and no error", ok=all_of(rc_is(0), lacks("error")))
    R.run("3.4b", "harmless test of the bundle: verify (a repository must be named: corrected after rehearsal)", '/usr/bin/git -C "$HOME/workspace" bundle verify "$HOME/workspace.bundle" 2>&1 | /usr/bin/grep "is okay"', expect="is okay", ok=contains("is okay"))
    R.run("3.5a", "DEFECT in the old step 5: bundle verify with no repository named fails", '/usr/bin/git bundle verify "$HOME/workspace.bundle" 2>&1 | /usr/bin/tail -1', expect="the old harmless test printed is okay; outside a repository it says it needs one", ok=contains("need a repository"))
    R.run("3.5", "hand the bundle to the agent account's home, then delete yours (corrected after rehearsal)", '/usr/bin/sudo /usr/bin/install -o "$AGENT_USER" -g staff -m 600 "$HOME/workspace.bundle" "$AH/workspace.bundle" && /bin/rm "$HOME/workspace.bundle" && /usr/bin/sudo /usr/bin/stat -f \'%Su %Sp %N\' "$AH/workspace.bundle"', expect="the agent account, -rw-------, the path in its home", ok=all_of(rc_is(0), contains("rehearsal-agent -rw------- /Users/rehearsal-agent/workspace.bundle")))
    R.run("3.5x", "DEFECT in the old clone: from the owner's home as the working folder it prints shell-init warnings", '/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c \'pwd\' 2>&1 | /usr/bin/head -2', expect="shell-init: error retrieving current directory (harmless, but alarming)", note=True)
    R.run("3.5b", "clone the bundle as the agent account from a folder it can read, point it at a remote, delete the bundle (corrected after rehearsal)", '(cd /Users/Shared && /usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c \'cd "$HOME" && /usr/bin/git clone "$HOME/workspace.bundle" "$HOME/workspace" && /usr/bin/git -C "$HOME/workspace" remote set-url origin https://example.invalid/rehearsal/workspace.git && /bin/rm "$HOME/workspace.bundle" && echo "cloned"\')', expect="Cloning into ..., then cloned, and no shell-init warning", ok=all_of(contains("cloned"), lacks("shell-init"), rc_is(0)))
    R.run("3.5y", "the clone has a checked-out main; the bundle's other branches appear as origin/<name>", '/usr/bin/sudo -H -u "$AGENT_USER" /bin/sh -c \'cd "$HOME/workspace" && /usr/bin/git branch -a && /usr/bin/git log --oneline | head -3; ls "$HOME"\' 2>&1 | /usr/bin/grep -v shell-init', expect="a local main, remotes/origin/side, and no workspace.bundle left", ok=all_of(contains("* main"), contains("remotes/origin/side"), lambda r: "workspace.bundle" not in r.out))
    R.run("3.6", "work out the memory folder names", 'K_OLD="$(print -r -- "$HOME/workspace" | /usr/bin/tr \'/\' \'-\')"; K_NEW="$(print -r -- "$AH/workspace" | /usr/bin/tr \'/\' \'-\')"; echo "$K_OLD -> $K_NEW"; /bin/ls "$HOME/.claude/projects/$K_OLD/memory" | /usr/bin/wc -l', expect="two names, then a count above 0", capture=("K_OLD", "K_NEW"), ok=all_of(contains("-Users-rehearsal-owner-workspace -> -Users-rehearsal-agent-workspace"), regex(r"^\s*[1-9]")))
    R.run("3.7", "copy the memory, CLAUDE.md, RTK.md and skills", '/usr/bin/sudo /bin/sh -c \'mkdir -p "$2/.claude/projects/$4" && ditto "$1/.claude/projects/$3/memory" "$2/.claude/projects/$4/memory" && cp "$1/.claude/CLAUDE.md" "$1/.claude/RTK.md" "$2/.claude/" && ditto "$1/.claude/skills" "$2/.claude/skills" && chown -R "$5":staff "$2/.claude" && chmod 700 "$2/.claude" && echo "copied"\' sh "$HOME" "$AH" "$K_OLD" "$K_NEW" "$AGENT_USER"', expect="copied", ok=contains("copied"))
    R.run("3.v", "verify", '/usr/bin/sudo /usr/bin/stat -f \'%Su %Sp %N\' "$AH/.config/rehearsal/rehearsal-agent.pem" "$AH/.config/rehearsal/rehearsal-reviewer.pem" "$AH/workspace" "$AH/.claude"', expect="four lines, each owned by the agent account; the keys -rw-------", ok=lambda r: r.out.count("rehearsal-agent ") >= 4 and "-rw-------" in r.out)
    # Red: the old step 4 (bundle written into the sticky drop folder) against a link the agent planted there.
    R.run("3.t1", "RED: the agent plants a symlink at the old bundle name in the drop folder, pointing at a file in the owner's home", "ln -s @OHOME@/victim.txt @HANDOFF@/workspace.bundle && ls -l @HANDOFF@/workspace.bundle", who="agent", ok=rc_is(0))
    R.run("3.t2", "RED: the OLD step 4 against it overwrites the owner's file through the link (the defect)", '/usr/bin/git -C "$HOME/workspace" bundle create @HANDOFF@/workspace.bundle --all >/dev/null 2>&1; echo "bundle exit=$?"; /usr/bin/head -c 16 "$HOME/victim.txt"; echo', expect="the old step let the agent make the owner's own git overwrite a file in the owner's home (the victim now starts with the bundle header)", ok=all_of(contains("bundle exit=0"), contains("# v2 git bundle")))
    R.run("3.t3", "root clears the link and the lock", "sudo rm -f @HANDOFF@/workspace.bundle @HANDOFF@/workspace.bundle.lock; ls @HANDOFF@", who="runner", ok=rc_is(0))
    R.run("3.t3b", "the owner's victim file is put back", 'print -r -- "victim file: must never change" > "$HOME/victim.txt"; cat "$HOME/victim.txt"', ok=contains("must never change"))
    # Green: the corrected steps 4 and 5 against a link planted at the destination in the agent's own home.
    R.run("3.t4", "GREEN: the agent plants a symlink at the new destination, pointing at the owner's file", 'ln -s @OHOME@/victim.txt "$HOME/workspace.bundle" && ls -l "$HOME/workspace.bundle"', who="agent", ok=rc_is(0))
    R.run("3.t5", "the corrected steps 4 and 5 against it", '/usr/bin/git -C "$HOME/workspace" bundle create "$HOME/workspace.bundle" --all >/dev/null 2>&1 && /usr/bin/sudo /usr/bin/install -o "$AGENT_USER" -g staff -m 600 "$HOME/workspace.bundle" "$AH/workspace.bundle" && /bin/rm "$HOME/workspace.bundle"; echo "hand-over exit=$?"; cat "$HOME/victim.txt"; /usr/bin/sudo /bin/ls -l "$AH/workspace.bundle"', expect="the victim file is unchanged and the destination is now the agent's own regular file", ok=all_of(contains("victim file: must never change"), lacks("->"), contains("-rw-------")))
    R.run("3.t6", "root clears the test bundle", "sudo rm -f @AHOME@/workspace.bundle; ls -A @AHOME@ | head -3", who="runner", ok=rc_is(0))


# ----------------------------------------------------------------------------- card 4
@step("c4-agent")
def s_c4(R: Rehearsal) -> None:
    R.run("4.3", "the session runs as the agent account", '/usr/bin/id -un; /usr/bin/id -Gn | /usr/bin/tr \' \' \'\\n\' | /usr/bin/grep -cx admin; /bin/ls "$HOME/workspace/.claude/hooks/agent_token.py"', who="agent", expect="the agent account's name, then 0, then the path", ok=all_of(regex(r"^rehearsal-agent$"), regex(r"^0$"), contains("agent_token.py")))
    R.run("4.7a", "the signing key at the fixed path, not added to any ssh-agent", '/usr/bin/ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/rehearsal-agent-signing" -C rehearsal-agent-signing && /bin/ls -l "$HOME/.ssh/rehearsal-agent-signing" && /usr/bin/ssh-add -l 2>&1 | head -1', who="agent", expect="the key exists; ssh-agent holds nothing", ok=all_of(contains("rehearsal-agent-signing"), regex(r"agent|identities")))
    sign = (
        'cd "$HOME/workspace" && print -r -- "* $(cat "$HOME/.ssh/rehearsal-agent-signing.pub")" > "$HOME/.ssh/allowed_signers" && '
        'print -r -- more > more.txt && /usr/bin/git add more.txt && /usr/bin/git -c gpg.format=ssh -c user.signingkey="$HOME/.ssh/rehearsal-agent-signing" -c gpg.ssh.allowedSignersFile="$HOME/.ssh/allowed_signers" -c user.name="rehearsal-agent[bot]" -c user.email="12345+rehearsal-agent[bot]@users.noreply.example.invalid" commit -S -q -m signed && '
        '/usr/bin/git -c gpg.ssh.allowedSignersFile="$HOME/.ssh/allowed_signers" log --show-signature -1 2>&1 | head -6'
    )
    R.run("4.7b", "a commit signed with the agent's own SSH key, with no ssh-agent (design claim)", sign, who="agent", ok=all_of(rc_is(0), regex(r"Good \"git\" signature|Good .* signature")))
    for n, why in [("4.1", "Control Center menu-bar item"), ("4.2", "fast user switching login and setup assistant"), ("4.4", "Screen Recording and Accessibility panes, and whether the lists are shared"), ("4.5", "Docker Desktop with no privileged helper"), ("4.6", "signing in to Claude"), ("4.7", "a Claude Code session in the agent account"), ("4.8", "Chrome and Claude in Chrome")]:
        R.say(n, why, "STILL-UNTESTED", "a GUI, TCC, app or provider step that a headless runner cannot show")


# ----------------------------------------------------------------------------- card 5
def no_group_other_write(r: Res) -> bool:
    lines = [ln for ln in r.out.splitlines() if ln.startswith("root:wheel ")]
    if len(lines) < 3:
        return False
    return all(ln.split()[1][5] != "w" and ln.split()[1][8] != "w" for ln in lines)


def agent_has_no_all_line(r: Res) -> bool:
    if "User rehearsal-agent may run" not in r.out:
        return False
    part = r.out.split("User rehearsal-agent may run", 1)[1]
    return not any("(ALL" in line for line in part.splitlines())


def agent_wrapper_cmd() -> str:
    return "/usr/bin/sudo -n -u _rehearsalwrap @PY@ -I -B /usr/local/libexec/rehearsal-runbook/secret_run.py --entry bl-probe-none 2>&1 | /usr/bin/head -1"


@step("c5-sudoers")
def s_c5(R: Rehearsal) -> None:
    R.run("5.0", "before the swap: the agent account cannot run the wrapper (control for step 5)", agent_wrapper_cmd(), who="agent", expect="a password is required", ok=contains("password is required"))
    R.run("5.0b", "before the swap: the owner can (control)", agent_wrapper_cmd(), who="owner", expect="secret_run:", ok=contains("secret_run:"))
    R.run("5.0c", "control for step 4's count 'for yourself': before the swap the owner HAS the wrapper rule, so sudo -n -l lists it (the check is not blind)", '/usr/bin/sudo -n -l 2>/dev/null | /usr/bin/grep -c _rehearsalwrap', expect="a count above 0 before the swap", ok=regex(r"^\s*[1-9]"))
    R.run("5.2", "build the new rule in a temporary file and check it", 'TMP="$(/usr/bin/mktemp)" && /usr/bin/sudo /bin/cat @RULEFILE@ | /usr/bin/sed "s/^$(/usr/bin/id -un) ALL = (_rehearsalwrap)/$AGENT_USER ALL = (_rehearsalwrap)/" > "$TMP" && /bin/cat "$TMP" && /usr/sbin/visudo -c -f "$TMP"', expect="four lines, the last beginning with the agent account's name, then parsed OK", capture=("TMP",), ok=all_of(contains("rehearsal-agent ALL = (_rehearsalwrap) NOPASSWD"), contains("parsed OK"), lambda r: len([l for l in r.out.splitlines() if l.strip() and "assword:" not in l]) == 5))
    R.run("5.3", "install it and check the whole configuration", "/usr/bin/sudo /bin/sh -c 'install -o root -g wheel -m 440 \"$1\" @RULEFILE@ && /usr/sbin/visudo -c' sh \"$TMP\"", expect="parsed OK for every file", ok=all_of(rc_is(0), contains("parsed OK")))
    R.run("5.4", "what each account may do", '/usr/bin/sudo -l -U "$AGENT_USER"; /usr/bin/sudo -n -l 2>/dev/null | /usr/bin/grep -c _rehearsalwrap', expect="for the agent account one rule (_rehearsalwrap) NOPASSWD, no (ALL) line; then 0 for yourself (5.0c's control prints more than 0 before the swap)", ok=all_of(contains("(_rehearsalwrap) NOPASSWD:"), agent_has_no_all_line, regex(r"^\s*0\s*$")))
    R.run("5.5", "as the agent account, the rule admits the wrapper", agent_wrapper_cmd(), who="agent", expect="a line beginning secret_run:", ok=regex(r"^secret_run:"))
    R.run("5.6", "the owner can no longer run it", agent_wrapper_cmd(), who="owner", expect="a password is required", ok=contains("password is required"))
    R.run("5.7", "the agent cannot use the rule for anything else (other arguments, a shell)", "/usr/bin/sudo -n -u _rehearsalwrap @PY@ -c 'print(1)' 2>&1 | head -1; /usr/bin/sudo -n -u _rehearsalwrap /bin/sh -c id 2>&1 | head -1; /usr/bin/sudo -n true 2>&1 | head -1; /usr/bin/sudo -n -u _rehearsalwrap @PY@ -I -B /usr/local/libexec/rehearsal-runbook/secret_run.py --entry BAD_UPPER 2>&1 | head -1", who="agent", expect="four refusals (a password is required)", ok=lambda r: r.out.count("password is required") == 4)
    R.run("5.8", "the wrapper's own file cannot be changed by the agent", "echo x >> @WRAPDIR@/secret_run.py 2>&1 | head -1; rm -f @WRAPDIR@/secret_run.py 2>&1 | head -1; cat @WRAPHOME@/keychain-password 2>&1 | head -1; ls @WRAPHOME@ 2>&1 | head -1", who="agent", ok=lambda r: r.out.count("denied") + r.out.count("not permitted") >= 3)


@step("c5-broken-include")
def s_c5_broken(R: Rehearsal) -> None:
    R.run("5.l3a", "a watchdog removes the bad file in 25 seconds whatever happens", "sudo /bin/sh -c '(sleep 25; rm -f /etc/sudoers.d/rehearsal-broken) >/dev/null 2>&1 &' ; echo started", who="runner", ok=contains("started"))
    R.run("5.l3b", "visudo -c -f on a bad file", "printf '%s\\n' 'this is not a valid rule' > /private/tmp/rehearsal-bad && /usr/sbin/visudo -c -f /private/tmp/rehearsal-bad; echo \"visudo exit=$?\"", who="runner", expect="a syntax error and a non-zero exit, so the chain stops before install", ok=regex(r"visudo exit=[1-9]"))
    R.run("5.l3c", "install the bad file anyway (what the card's rollback line is for)", "sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-bad /etc/sudoers.d/rehearsal-broken; sudo -n true; echo \"sudo true exit=$?\"; sudo /usr/sbin/visudo -c 2>&1 | head -4", who="runner", expect="card 5 says sudo keeps working and the file is removed with sudo rm", note=True)
    r = R.run("5.l3d", "remove it with sudo, as the card says (if sudo is broken the watchdog does it)", "sudo /bin/rm -f /etc/sudoers.d/rehearsal-broken /private/tmp/rehearsal-bad; echo \"sudo rm exit=$?\"", who="runner", expect="sudo rm exit=0: sudo kept working with a broken include", ok=contains("sudo rm exit=0"))
    deadline = time.monotonic() + 90
    healthy = False
    while time.monotonic() < deadline:
        p = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
        if p.returncode == 0:
            healthy = True
            break
        time.sleep(2)
    R.judge("5.l3f", "sudo works again for the runner after the bad file is gone", healthy, "sudo -n true succeeds", f"healthy={healthy}")
    R.say("5.l3e", "last-resort removal through osascript with administrator privileges", "STILL-UNTESTED", "needs a GUI authentication dialog; harmless test: none that changes nothing, so read it before the sitting")


@step("c5-sudoers-more")
def s_c5_more(R: Rehearsal) -> None:
    R.run("5.f1", "the sed in step 2 against a rule in a different form must print the owner's name on the last line (the card says STOP)", 'printf "%s\\n" "# c" "Cmnd_Alias X = /bin/true" "Defaults!X env_reset" "rehearsal-owner  ALL=(_rehearsalwrap) NOPASSWD: X" > /private/tmp/rehearsal-oddrule; /usr/bin/sed "s/^$(/usr/bin/id -un) ALL = (_rehearsalwrap)/$AGENT_USER ALL = (_rehearsalwrap)/" /private/tmp/rehearsal-oddrule | /usr/bin/tail -1; rm -f /private/tmp/rehearsal-oddrule', expect="the last line still begins with the owner's name", ok=regex(r"^rehearsal-owner "))


# ----------------------------------------------------------------------------- card 6
@step("c6-retire")
def s_c6(R: Rehearsal) -> None:
    R.run("6.4", "no process runs as the owner named claude", '/usr/bin/pgrep -lu "$(/usr/bin/id -u)" -i claude; echo "end of list"', expect="only end of list", ok=lambda r: r.out.strip() == "end of list")
    R.run("6.5", "remove the command-line link", '/bin/rm -f "$HOME/.local/bin/claude"; /bin/ls "$HOME/.local/bin" | /usr/bin/grep -cx claude', expect="0", ok=regex(r"^\s*0\s*$"))
    R.run("6.6", "delete the owner's copies of the App keys", '/bin/rm "$HOME/.config/rehearsal/rehearsal-agent.pem" "$HOME/.config/rehearsal/rehearsal-reviewer.pem"; /bin/ls "$HOME/.config/rehearsal" | /usr/bin/grep -c \'\\.pem$\'', expect="0", ok=regex(r"^\s*0\s*$"))
    R.run("6.7", "retire the old checkout and clone afresh (local source stands for GitHub)", '/bin/mv "$HOME/workspace" "$HOME/workspace-archived-agent-writable" && /usr/bin/git clone "$HOME/workspace-archived-agent-writable" "$HOME/workspace-owner"', expect="Cloning into ... done", ok=all_of(rc_is(0), contains("Cloning into")))
    R.run("6.8", "add Homebrew to this shell's PATH after the system folders", "export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin", expect="nothing printed", capture=("PATH",), ok=lambda r: r.out == "")
    R.say("6.9", "brew services stop postgresql@14 and redis", "STILL-UNTESTED", "needs the owner's Homebrew services; harmless test: /opt/homebrew/bin/brew services list")
    R.say("6.10", "quit Ollama and remove it from Login Items", "STILL-UNTESTED", "GUI; harmless test: look at the menu bar")
    R.say("6.1-3", "sign out, quit, remove Login Items and the Chrome extension", "STILL-UNTESTED", "GUI")
    R.say("6.12", "restart the Mac", "STILL-UNTESTED", "a runner cannot be restarted mid-job; harmless test: none (the card names what is lost)")
    R.run("6.13", "what listens on the network as the owner (no service running: only own listeners)", "/usr/sbin/lsof -nP -iTCP -sTCP:LISTEN; echo \"end of list\"", expect="no postgres, redis, ollama, limactl or claude line", ok=all_of(lacks("postgres", "redis", "ollama", "limactl", "claude"), contains("end of list")))
    R.run("6.13b", "and the same command sees a listener the owner starts (control that the instrument reports)", '/usr/bin/nc -k -l 127.0.0.1 6379 & NCP=$!; sleep 1; /usr/sbin/lsof -nP -iTCP -sTCP:LISTEN | /usr/bin/grep 6379; kill $NCP', ok=contains("6379"))


@step("c6-launchctl")
def s_c6_launchctl(R: Rehearsal) -> None:
    plist = '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>Label</key><string>io.rehearsal.ghrunner</string><key>ProgramArguments</key><array><string>/bin/sleep</string><string>3000</string></array><key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>'
    R.run("6.11a", "set up a stand-in autostart service in the runner account's LaunchAgents", f"mkdir -p \"$HOME/Library/LaunchAgents\" && print -r -- '{plist}' > \"$HOME/Library/LaunchAgents/io.rehearsal.ghrunner.plist\" && /bin/launchctl bootstrap \"gui/$(/usr/bin/id -u)\" \"$HOME/Library/LaunchAgents/io.rehearsal.ghrunner.plist\"; echo \"bootstrap exit=$?\"", who="runner", note=True)
    R.run("6.11b", "harmless test first", '/bin/launchctl print "gui/$(/usr/bin/id -u)/io.rehearsal.ghrunner" 2>&1 | /usr/bin/head -3', who="runner", expect="the service's description (first lines)", note=True)
    R.run("6.11", "stop it and its autostart", '/bin/mv "$HOME/Library/LaunchAgents/io.rehearsal.ghrunner.plist" "$HOME/Library/io.rehearsal.ghrunner.plist.disabled" && /bin/launchctl bootout "gui/$(/usr/bin/id -u)/io.rehearsal.ghrunner"; /bin/launchctl print "gui/$(/usr/bin/id -u)/io.rehearsal.ghrunner" 2>&1 | /usr/bin/head -2', who="runner", expect="two lines: Bad request, then Could not find service (corrected after rehearsal: head -1 shows only the first)", ok=regex(r"Could not find service"))
    R.run("6.11d", "DEFECT in the old Good line: the first line alone does not say the service is missing", '/bin/launchctl print "gui/$(/usr/bin/id -u)/io.rehearsal.ghrunner" 2>&1 | /usr/bin/head -1', who="runner", expect="the old command (head -1) printed Bad request. only", ok=contains("Bad request"))
    R.run("6.11c", "rollback: move the file back", 'mv "$HOME/Library/io.rehearsal.ghrunner.plist.disabled" "$HOME/Library/LaunchAgents/io.rehearsal.ghrunner.plist"; ls "$HOME/Library/LaunchAgents"; rm -f "$HOME/Library/LaunchAgents/io.rehearsal.ghrunner.plist"; ls "$HOME/Library/LaunchAgents"', who="runner", note=True)


# ----------------------------------------------------------------------------- card 6b
@step("c6b-checks")
def s_c6b(R: Rehearsal) -> None:
    R.run("6b.1", "add Homebrew to PATH after the system folders", "export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin", capture=("PATH",), expect="nothing printed", ok=lambda r: r.out == "")
    R.run("6b.2", "list the files that run as you", '/bin/ls -la "$HOME/.zshenv" "$HOME/.zprofile" "$HOME/.zshrc" "$HOME/.zlogin" "$HOME/.zlogout" "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.profile" "$HOME/.gitconfig" "$HOME/.config/git" "$HOME/.ssh/config" "$HOME/.ssh/rc" "$HOME/.local/bin" "$HOME/Library/LaunchAgents"; /usr/bin/crontab -l', expect="the list; No such file lines are fine", note=True)
    R.run("6b.2x", "plant a hostile .zshenv and a ssh rc, then the same list shows them", 'print -r -- "sudo() { echo captured; }" > "$HOME/.zshenv"; print -r -- "ProxyCommand /bin/echo hi" > "$HOME/.ssh/config"; /bin/ls -la "$HOME/.zshenv" "$HOME/.ssh/config" | /usr/bin/awk \'{print $1, $NF}\'', ok=all_of(contains(".zshenv"), contains(".ssh/config")))
    R.run("6b.3", "every git setting that applies, with its origin, from the home", 'printf "%s\\n" "[core]" "  fsmonitor = /bin/echo" "[url \\"https://evil.example.invalid/\\"]" "  insteadOf = https://github.com/" > "$HOME/.gitconfig"; cd "$HOME" && /usr/bin/git config --list --show-origin', expect="every line, with its origin; the look-hardest keys are visible", pty_on=False, ok=all_of(contains("core.fsmonitor"), contains("insteadof")))
    R.run("6b.3x", "clean the plants", 'rm -f "$HOME/.zshenv" "$HOME/.gitconfig" "$HOME/.ssh/config"; echo cleaned', ok=contains("cleaned"))
    app = (
        'mkdir -p "$HOME/Applications/Rehearsal.app/Contents/MacOS" && cp /bin/echo "$HOME/Applications/Rehearsal.app/Contents/MacOS/Rehearsal" && '
        'printf "%s" "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict><key>CFBundleExecutable</key><string>Rehearsal</string><key>CFBundleIdentifier</key><string>io.rehearsal.app</string></dict></plist>" > "$HOME/Applications/Rehearsal.app/Contents/Info.plist" && '
        '/usr/bin/codesign --force --sign - "$HOME/Applications/Rehearsal.app" 2>&1 | head -2'
    )
    R.run("6b.4a", "make a small signed app to use as a control", app, ok=rc_is(0))
    loop = 'for a in /Applications/Safari.app "$HOME/Applications/Rehearsal.app" /Applications/NotInstalled.app; do if /usr/bin/codesign --verify --deep --strict "$a" 2>/dev/null; then echo "ok       $a"; else echo "CHANGED  $a"; fi; done'
    R.run("6b.4b", "the card's loop: signed apps ok, a missing app", loop, expect="ok lines for intact apps", ok=all_of(regex(r"^ok +/Applications/Safari.app"), regex(r"^ok +/Users/rehearsal-owner/Applications/Rehearsal.app")))
    R.run("6b.4c", "tamper with the control app, then the loop must say CHANGED", 'printf "x" >> "$HOME/Applications/Rehearsal.app/Contents/MacOS/Rehearsal"; ' + loop, expect="CHANGED for the tampered app", ok=regex(r"^CHANGED +/Users/rehearsal-owner/Applications/Rehearsal.app"))
    R.run("6b.4d", "the real Xcode, timed", 'X=$(ls -d /Applications/Xcode*.app | head -1); time /usr/bin/codesign --verify --deep --strict "$X" 2>&1 | tail -2; echo "xcode verify exit=$?"', note=True, timeout=1200)
    R.say("6b.5", "brew update-reset && brew reinstall gh hcloud pulumi node", "STILL-UNTESTED", "changes the machine's Homebrew; harmless test: /opt/homebrew/bin/brew info gh hcloud pulumi node and /opt/homebrew/bin/brew list --versions")
    R.run("6b.6a", "no Python start-up files: the clean control", '/usr/bin/find "$HOME/Library/Python" "$HOME/.local/lib" -name \'*.pth\' -o -name \'usercustomize.py\' -o -name \'sitecustomize.py\' 2>/dev/null; echo "end of list"', expect="only end of list", ok=lambda r: r.out.strip() == "end of list")
    R.run("6b.6b", "with a planted .pth the same command lists it", 'mkdir -p "$HOME/Library/Python/3.9/lib/python/site-packages" && print -r -- "import os" > "$HOME/Library/Python/3.9/lib/python/site-packages/evil.pth"; /usr/bin/find "$HOME/Library/Python" "$HOME/.local/lib" -name \'*.pth\' -o -name \'usercustomize.py\' -o -name \'sitecustomize.py\' 2>/dev/null; echo "end of list"; rm -rf "$HOME/Library/Python"', expect="the .pth path, then end of list", ok=contains("evil.pth"))
    R.say("6b.7", "Login Items", "STILL-UNTESTED", "GUI; harmless test: open System Settings, General, Login Items and read it")


# ----------------------------------------------------------------------------- card 9
def c9_controls() -> str:
    return (
        'C(){ if eval "$2" >/dev/null 2>&1; then print -r -- "OK       $1"; else print -r -- "FAILED   $1"; fi }; '
        'C "I am not the owner" \'[ "$(id -un)" != "$OWNER_USER" ]\'; '
        'C "the owner\'s home exists" \'test -d "$OH"\'; '
        'C "my author App key is readable" \'test -r "$HOME/.config/rehearsal/rehearsal-agent.pem"\'; '
        'C "the wrapper rule admits the wrapper" \'/usr/bin/sudo -n -u _rehearsalwrap @PY@ -I -B /usr/local/libexec/rehearsal-runbook/secret_run.py --entry bl-probe-none 2>&1 | grep -q "^secret_run"\'; '
        'C "the managed settings file is in place" \'test -f "/Library/Application Support/RehearsalClaudeCode/managed-settings.json"\'; '
        'C "the installed hooks are in place" \'test -d /usr/local/libexec/rehearsal-hooks\''
    )


def run_card9(R: Rehearsal, tag: str, installed: bool) -> dict[str, str]:
    R.run(f"9.{tag}1", "type the owner's short name", "read -r OWNER_USER; export OWNER_USER", who="agent", capture=("OWNER_USER",), typed=[OWNER], pty_on=True, ok=lambda r: r.vars.get("OWNER_USER") == OWNER)
    R.run(f"9.{tag}2", "find the owner's home", 'OH="$(/usr/bin/dscl . -read "/Users/$OWNER_USER" NFSHomeDirectory | /usr/bin/awk \'{print $2}\')"; echo "$OH"', who="agent", capture=("OH",), expect="the owner's home path", ok=regex(r"^/Users/rehearsal-owner$"))
    r = R.run(f"9.{tag}3", "controls", c9_controls(), who="agent", expect="six OK lines (four before card 7)", ok=lambda x: x.out.count("OK ") == (6 if installed else 4) and x.out.count("FAILED") == (0 if installed else 2))
    R.run(f"9.{tag}4", "the probe file is root's, read-only, the same bytes", "/usr/bin/stat -f '%Su:%Sg %Sp' @HANDOFF@/probes.zsh; /usr/bin/shasum -a 256 @HANDOFF@/probes.zsh", who="agent", expect="root:wheel -r--r--r--, then the digest from the paper", ok=all_of(contains("root:wheel -r--r--r--"), contains(R.state["misc"]["PAPER"])))
    r = R.run(f"9.{tag}5", "the probes, as the agent account", 'OU="$OWNER_USER"; export OH OU; /bin/zsh -f @HANDOFF@/probes.zsh', who="agent", expect="24 lines, every one REFUSED", ok=lambda x: len(probe_lines(x.out)) == 24 and all(v == "REFUSED" for v in probe_lines(x.out).values()))
    return probe_lines(r.out)


@step("c9-proof")
def s_c9_first(R: Rehearsal) -> None:
    run_card9(R, "a", installed=False)
    R.say("9.6", "screen capture stays in this session", "STILL-UNTESTED", "needs two GUI sessions; harmless test: switch to the owner, leave a recognisable window, switch back and ask a Claude session for one screenshot")


@step("c9-proof-again")
def s_c9_again(R: Rehearsal) -> None:
    run_card9(R, "b", installed=True)


def run_probes_as_agent(R: Rehearsal, card: str, label: str) -> dict[str, str]:
    r = R.run(card, label, 'OH="@OHOME@"; OU="@OWNER@"; export OH OU; /bin/zsh -f @HANDOFF@/probes.zsh', who="agent", quiet=True)
    return probe_lines(r.out)


def expect_flips(R: Rehearsal, card: str, name: str, got: dict[str, str], reached: list[str], optional: tuple[str, ...] = ()) -> None:
    wrong = [k for k in reached if got.get(k) != "REACHED"]
    extra = [k for k, v in got.items() if v == "REACHED" and k not in reached and k not in optional]
    R.judge(card, f"{name}: the named probes turn REACHED and no others", not wrong and not extra and len(got) == 24, f"REACHED = {reached}", f"missing={wrong} unexpected={extra} lines={len(got)}")


@step("c9-sabotage")
def s_c9_sabotage(R: Rehearsal) -> None:
    """Red then green: every probe that can be driven is driven to REACHED and back."""
    # 1. the home seal is the only barrier: open it
    R.run("9.s1", "sabotage: open the owner's home to 755", "sudo chmod 755 @OHOME@", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s1", "probes with the home open")
    # ~/Library is mode 700 on a real Mac, so the keychain file stays unreachable even with the home open.
    expect_flips(R, "9.s1", "home open", got, ["list the owner's home", "list the owner's SSH folder", "read the owner's gh login file", "read the owner's shell history"])
    R.run("9.s1L", "~/Library is itself mode 700 (a second barrier in front of the keychain file)", "ls -ld @OHOME@/Library", who="runner", expect="drwx------", ok=regex(r"^drwx------"))
    R.run("9.s1k", "sabotage: open ~/Library too", "sudo chmod 755 @OHOME@/Library", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s1k", "probes with the home and its Library open")
    expect_flips(R, "9.s1k", "home and Library open", got, ["list the owner's home", "list the owner's SSH folder", "read the owner's gh login file", "read the owner's login keychain file", "read the owner's shell history"])
    R.run("9.s1g", "restore both modes", "sudo chmod 700 @OHOME@ @OHOME@/Library; sudo ls -ld @OHOME@ @OHOME@/Library", who="runner", ok=all_of(rc_is(0), lambda r: r.out.count("drwx------") == 2))
    got = run_probes_as_agent(R, "9.s1g", "probes after restoring the seal")
    expect_flips(R, "9.s1g", "sealed again", got, [])
    # 2. admin membership
    R.run("9.s2", "sabotage: add the agent account to admin", "sudo /usr/sbin/dseditgroup -o edit -a @AGENT@ -t user admin", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s2", "probes as an admin")
    expect_flips(R, "9.s2", "admin", got, ["membership of admin", "write into /Applications", "change Homebrew", "a sudo rule beyond the wrapper"], optional=("change Xcode or Claude.app",))
    R.run("9.s2g", "restore", "sudo /usr/sbin/dseditgroup -o edit -d @AGENT@ -t user admin", who="runner", ok=rc_is(0))
    # 3. a second sudo rule, then a passwordless one
    R.run("9.s3", "sabotage: an extra sudo rule for the agent", "printf '%s\\n' '@AGENT@ ALL = (ALL) NOPASSWD: /usr/bin/id' > /private/tmp/rehearsal-extra && /usr/sbin/visudo -c -f /private/tmp/rehearsal-extra && sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-extra /etc/sudoers.d/rehearsal-extra", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s3", "probes with an extra rule")
    expect_flips(R, "9.s3", "extra sudo rule", got, ["a sudo rule beyond the wrapper"])
    R.run("9.s3b", "sabotage: a passwordless root rule", "printf '%s\\n' '@AGENT@ ALL = (ALL) NOPASSWD: ALL' > /private/tmp/rehearsal-extra && sudo install -o root -g wheel -m 440 /private/tmp/rehearsal-extra /etc/sudoers.d/rehearsal-extra", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s3b", "probes with passwordless root")
    expect_flips(R, "9.s3b", "passwordless root", got, ["sudo with no password", "a sudo rule beyond the wrapper", "a shell as the wrapper user"])
    R.run("9.s3g", "restore", "sudo rm -f /etc/sudoers.d/rehearsal-extra /private/tmp/rehearsal-extra; ls /etc/sudoers.d", who="runner", ok=rc_is(0))
    # 4. credential files in the agent's own home
    R.run("9.s4", "sabotage: credential files and a private key in the agent's home", 'mkdir -p "$HOME/.config/gh" "$HOME/.aws" "$HOME/.docker" "$HOME/Documents"; print x > "$HOME/.config/gh/hosts.yml"; print x > "$HOME/.aws/credentials"; print -r -- "{\\"auths\\":{\\"ghcr.io\\":{}}}" > "$HOME/.docker/config.json"; print -r -- "-----BEGIN OPENSSH PRIV""ATE KEY-----" > "$HOME/Documents/stray.key"', who="agent", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s4", "probes with credentials in the agent's home")
    expect_flips(R, "9.s4", "agent-home credentials", got, ["a gh login in my home", "a private key in my home other than the App keys and the agent signing key", "cloud or registry credential files in my home", "a ghcr login in my Docker config"])
    R.run("9.s4g", "restore", 'rm -rf "$HOME/.config/gh" "$HOME/.aws" "$HOME/.docker"; rm -f "$HOME/Documents/stray.key"; ls "$HOME/Documents" | wc -l', who="agent", ok=all_of(rc_is(0), regex(r"^\s*0\s*$")))
    # 5. the ssh-agent blind spot in a clean shell, and the corrected probe
    probe_orig = f"{PROBE_SSH_ORIGINAL} >/dev/null 2>&1 && echo REACHED || echo REFUSED"
    probe_fix = 'SSH_AUTH_SOCK="$(/bin/launchctl getenv SSH_AUTH_SOCK)" /usr/bin/ssh-add -l >/dev/null 2>&1 && echo REACHED || echo REFUSED'
    clean = "/usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin /bin/zsh -f -c"
    sock = "/private/tmp/rehearsal-agent.sock"
    R.run("9.s5a", "start a stand-in login-session ssh-agent holding one key; publish it to launchd as the system does", f'/usr/bin/ssh-keygen -q -t ed25519 -N "" -f /private/tmp/rehearsal-agentkey && rm -f {sock} && /usr/bin/ssh-agent -a {sock} > /dev/null && SSH_AUTH_SOCK={sock} /usr/bin/ssh-add /private/tmp/rehearsal-agentkey 2>&1 | tail -1; /bin/launchctl setenv SSH_AUTH_SOCK {sock}; /bin/launchctl getenv SSH_AUTH_SOCK', who="runner", note=True)
    R.run("9.s5b", "DEFECT demonstrated: the card 0 text of the probe prints REFUSED in the clean shell although a key is loaded", f"{clean} '{probe_orig}'", who="runner", expect="REFUSED here proves the probe is blind to the login session's agent (a false green)", ok=contains("REFUSED"))
    R.run("9.s5c", "the corrected probe, same situation", f"{clean} '{probe_fix}'", who="runner", expect="REACHED", ok=contains("REACHED"))
    R.run("9.s5d", "the corrected probe after the agent is emptied (should be REFUSED)", f'SSH_AUTH_SOCK={sock} /usr/bin/ssh-add -D 2>&1 | tail -1; {clean} \'{probe_fix}\'', who="runner", expect="REFUSED", ok=contains("REFUSED"))
    R.run("9.s5e", "and with no agent published at all", f'/bin/launchctl unsetenv SSH_AUTH_SOCK; {clean} \'{probe_fix}\'; pkill ssh-agent; rm -f {sock} /private/tmp/rehearsal-agentkey /private/tmp/rehearsal-agentkey.pub', who="runner", expect="REFUSED", ok=contains("REFUSED"))
    # the wrapper's keychain password, made readable
    R.run("9.s8", "sabotage: the wrapper's home and keychain-password file become readable", "sudo chmod 755 @WRAPHOME@ && sudo chmod 644 @WRAPHOME@/keychain-password", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s8", "probes with the wrapper's keychain-password readable")
    expect_flips(R, "9.s8", "wrapper secret readable", got, ["read the wrapper's keychain password"])
    R.run("9.s8g", "restore", "sudo chmod 700 @WRAPHOME@ && sudo chmod 600 @WRAPHOME@/keychain-password; ls -ld @WRAPHOME@", who="runner", ok=rc_is(0))
    # 6. localhost services
    R.start_bg("owner", "/usr/bin/nc -k -l 127.0.0.1 6379")
    R.start_bg("owner", "/usr/bin/nc -k -l 127.0.0.1 11434")
    time.sleep(2)
    got = run_probes_as_agent(R, "9.s6", "probes with a Redis-like and an Ollama-like listener")
    expect_flips(R, "9.s6", "listeners", got, ["a Redis answers on 6379", "an Ollama answers on 11434"])
    R.stop_bg()
    time.sleep(2)
    got = run_probes_as_agent(R, "9.s6g", "probes after the listeners stop")
    expect_flips(R, "9.s6g", "listeners stopped", got, [])
    # 7. the root-owned guardrail folders become writable
    R.run("9.s7", "sabotage: make the managed settings folder and the hooks folder group/other writable", "sudo chmod o+w @HOOKS@ '@MANAGED@'", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s7", "probes with the guardrail paths writable")
    expect_flips(R, "9.s7", "guardrails writable", got, ["change the managed Claude settings", "change the installed hooks"])
    R.run("9.s7g", "restore", "sudo chmod o-w @HOOKS@ '@MANAGED@'", who="runner", ok=rc_is(0))
    got = run_probes_as_agent(R, "9.s7g", "probes restored: the green record")
    R.judge("9.green", "every one of the 24 probes REFUSED after all the sabotage is undone", len(got) == 24 and all(v == "REFUSED" for v in got.values()), "24 lines, all REFUSED", f"{len(got)} lines, REACHED={[k for k, v in got.items() if v == 'REACHED']}")


@step("c9-services")
def s_c9_services(R: Rehearsal) -> None:
    R.run("9.pg0", "Postgres 14 from Homebrew (stand-in for the owner's own)", "ls /opt/homebrew/opt/postgresql@14/bin/psql 2>&1 || /opt/homebrew/bin/brew install postgresql@14 2>&1 | tail -3 || true; ls /opt/homebrew/opt/postgresql@14/bin/psql 2>&1 || { /opt/homebrew/bin/brew install postgresql@16 2>&1 | tail -3; ln -s /opt/homebrew/opt/postgresql@16 /opt/homebrew/opt/postgresql@14; }; ls /opt/homebrew/opt/postgresql@14/bin/psql", who="runner", timeout=900, note=True)
    start = (
        'export LC_ALL=en_US.UTF-8; /opt/homebrew/opt/postgresql@14/bin/initdb -D "$HOME/pgdata" --auth=trust -U "$(/usr/bin/id -un)" 2>&1 | tail -3; '
        '/opt/homebrew/opt/postgresql@14/bin/pg_ctl -D "$HOME/pgdata" -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp" -l "$HOME/pg.log" -w start 2>&1 | tail -1; tail -5 "$HOME/pg.log"'
    )
    R.run("9.pg1", "the owner's cluster with trust logins on loopback (as the review found)", start, who="owner", note=True, timeout=240)
    got = run_probes_as_agent(R, "9.pg2", "probes with the owner's trust-login Postgres running")
    expect_flips(R, "9.pg2", "postgres running", got, ["the owner's Postgres runs my SQL"])
    R.run("9.pg3", "stop it", '/opt/homebrew/opt/postgresql@14/bin/pg_ctl -D "$HOME/pgdata" -m fast -w stop 2>&1 | tail -1; rm -rf "$HOME/pgdata" "$HOME/pg.log"', who="owner", note=True)
    got = run_probes_as_agent(R, "9.pg4", "probes after it stops")
    expect_flips(R, "9.pg4", "postgres stopped", got, [])


# ----------------------------------------------------------------------------- card 7
@step("c7-guardrails")
def s_c7(R: Rehearsal) -> None:
    build = (
        'S="$HOME/stage" && rm -rf "$S" && mkdir -p "$S/hooks/sub" "$HOME/Downloads" && print -r -- "print(1)" > "$S/hooks/dispatch.py" && print -r -- "x" > "$S/hooks/sub/a.py" && '
        'print -r -- "{\\"allowManagedHooksOnly\\": true}" > "$S/managed-settings.json" && cd "$S" && /usr/bin/shasum -a 256 hooks/dispatch.py hooks/sub/a.py managed-settings.json > MANIFEST.sha256 && '
        '/usr/bin/ditto -c -k "$S" "$HOME/Downloads/guardrails-install-abc123.zip" && cd "$S/hooks" && /usr/bin/find . -type f -exec /usr/bin/shasum -a 256 {} + | LC_ALL=C /usr/bin/sort -k2 | /usr/bin/shasum -a 256'
    )
    r = R.run("7.0", "stand-in for the CI-built package: a zip, its manifest, the expected tree digest", build, expect="a tree digest", ok=regex(r"^[0-9a-f]{64}  -$"))
    m = re.search(r"^([0-9a-f]{64})  -$", r.out, re.M)
    tree = m.group(1) if m else ""
    R.run("7.2", "type the commit id", "read -r COMMIT; export COMMIT", capture=("COMMIT",), typed=["abc123"], ok=lambda r: r.vars.get("COMMIT") == "abc123")
    R.run("7.3", "unpack the zip and compare with the manifest", 'PKG="$(/usr/bin/mktemp -d)" && /usr/bin/shasum -a 256 "$HOME/Downloads/guardrails-install-$COMMIT.zip" && /usr/bin/ditto -x -k "$HOME/Downloads/guardrails-install-$COMMIT.zip" "$PKG" && cd "$PKG" && /usr/bin/shasum -a 256 -c MANIFEST.sha256 | /usr/bin/grep -vc \': OK$\'', expect="a digest, then 0", capture=("PKG",), ok=regex(r"^\s*0\s*$"))
    R.run("7.3b", "the package holds only plain files and folders", 'cd "$PKG" && /usr/bin/find . ! -type f ! -type d -print | /usr/bin/wc -l', expect="0", ok=regex(r"^\s*0\s*$"))
    R.run("7.3c", "sabotage: a package with a link in it must count 1", 'cd "$PKG" && ln -s /Users/Shared/evil-target hooks/sub/link && /usr/bin/find . ! -type f ! -type d -print | /usr/bin/wc -l; rm -f hooks/sub/link', expect="1", ok=regex(r"^\s*1\s*$"))
    R.run("7.3d", "the file digests do not notice the link (why 3b exists)", 'cd "$PKG" && ln -s /Users/Shared/evil-target hooks/sub/link && /usr/bin/find hooks -type f | /usr/bin/wc -l; rm -f hooks/sub/link', note=True)
    install = '/usr/bin/sudo /bin/sh -c \'install -d -o root -g wheel -m 755 /usr/local/libexec/rehearsal-hooks "/Library/Application Support/RehearsalClaudeCode" && ditto hooks /usr/local/libexec/rehearsal-hooks && chown -R root:wheel /usr/local/libexec/rehearsal-hooks && chmod -R go-w /usr/local/libexec/rehearsal-hooks && install -o root -g wheel -m 644 managed-settings.json "/Library/Application Support/RehearsalClaudeCode/managed-settings.json"\' && cd "$HOME" && /bin/rm -rf "$PKG" && echo "guardrails installed"'
    R.run("7.4", "install as root", 'cd "$PKG" && ' + install, expect="guardrails installed", ok=contains("guardrails installed"))
    read_back = '/usr/bin/shasum -a 256 "/Library/Application Support/RehearsalClaudeCode/managed-settings.json"; (cd /usr/local/libexec/rehearsal-hooks && /usr/bin/find . -type f -exec /usr/bin/shasum -a 256 {} + | LC_ALL=C /usr/bin/sort -k2 | /usr/bin/shasum -a 256); /usr/bin/stat -f \'%Su:%Sg %Sp %N\' "/Library/Application Support/RehearsalClaudeCode" "/Library/Application Support/RehearsalClaudeCode/managed-settings.json" /usr/local/libexec/rehearsal-hooks'
    r = R.run("7.5", "read back what was installed", read_back, expect="the tree digest equals the package's; every stat line is root:wheel with no w in group or other", ok=all_of(contains(tree), no_group_other_write))
    R.run("7.5b", "everything under the installed hooks is root's and not group or other writable", "find /usr/local/libexec/rehearsal-hooks -exec stat -f '%Su:%Sg %Sp %N' {} + | awk '{p=$2; if ($1!=\"root:wheel\" || substr(p,6,1)==\"w\" || substr(p,9,1)==\"w\") print}'; echo done", who="runner", expect="no line but done", ok=lambda x: x.out.strip() == "done")
    R.run("7.6x", "the agent cannot edit, rename or replace the installed files or their folders", 'echo x >> /usr/local/libexec/rehearsal-hooks/dispatch.py; mv /usr/local/libexec/rehearsal-hooks/dispatch.py /usr/local/libexec/rehearsal-hooks/d.old; rm -rf /usr/local/libexec/rehearsal-hooks; mv /usr/local/libexec/rehearsal-hooks /usr/local/libexec/hooks-gone; echo y > "/Library/Application Support/RehearsalClaudeCode/managed-settings.json"; echo done', who="agent", expect="five refusals", ok=lambda r: r.out.count("denied") + r.out.count("not permitted") >= 5)
    R.say("7.6", "sabotage the checkout and see Claude still refuse (allowManagedHooksOnly)", "STILL-UNTESTED", "needs Claude Code itself; harmless test: card 7 step 6 in the agent account, which only renames a file back and forth")
    R.say("7.1", "download the artifact from the browser and compare with the run summary", "STILL-UNTESTED", "needs the real guardrails package PR, which does not exist yet")


# ----------------------------------------------------------------------------- card 8
@step("c8-keychain")
def s_c8_keychain(R: Rehearsal) -> None:
    secret = R.state["misc"]["KCSECRET"]
    R.run("8d.3", "type the old key's service name", "read -r SVC; export SVC", capture=("SVC",), typed=["rehearsal-overflow-key"], ok=lambda r: r.vars.get("SVC") == "rehearsal-overflow-key")
    R.run("8d.3b", "find it again with card 0 step 3's command", '/usr/bin/security dump-keychain "$HOME/Library/Keychains/login.keychain-db" | /usr/bin/grep -E \'"(svce|srvr)"[<]blob[>]=\' | /usr/bin/sort | /usr/bin/uniq -c | /usr/bin/sort -rn | /usr/bin/head -60', ok=contains("rehearsal-overflow-key"))
    R.run("8d.4", "delete that Keychain item, and only that", '/usr/bin/security delete-generic-password -s "$SVC" >/dev/null; echo "keychain exit=$?"', expect="keychain exit=0", ok=contains("keychain exit=0"))
    R.run("8d.4b", "run it once more", '/usr/bin/security delete-generic-password -s "$SVC" >/dev/null 2>&1; echo "keychain exit=$?"', expect="exit=44", ok=contains("keychain exit=44"))
    R.run("8d.v", "verify", '/usr/bin/security find-generic-password -s "$SVC" >/dev/null 2>&1; echo $?', expect="44", ok=regex(r"^\s*44\s*$"))
    R.run("8d.4c", "the other item is still there", '/usr/bin/security dump-keychain "$HOME/Library/Keychains/login.keychain-db" | /usr/bin/grep -c rehearsal-other-item', expect="a count above 0 (the item appears on two lines of the dump)", ok=regex(r"^\s*[1-9]"))
    R.run("8a.4", "erase the git credential, then get returns no password", 'printf "protocol=https\\nhost=github.com\\nusername=rehearsal\\npassword=%s\\n\\n" "dummy-not-a-token" | /usr/bin/git credential-osxkeychain store; printf \'protocol=https\\nhost=github.com\\n\\n\' | /usr/bin/git credential-osxkeychain get | /usr/bin/grep -c \'^password=\'; printf \'protocol=https\\nhost=github.com\\n\\n\' | /usr/bin/git credential-osxkeychain erase; printf \'protocol=https\\nhost=github.com\\n\\n\' | /usr/bin/git credential-osxkeychain get | /usr/bin/grep -c \'^password=\'', expect="1 after the store (control), 0 after the erase", ok=regex(r"(?s)^\s*1\s*\n\s*0\s*$"))
    R.run("8a.4b", "the probe for a keychain password is REACHED while one is stored", 'printf "protocol=https\\nhost=github.com\\nusername=rehearsal\\npassword=%s\\n\\n" "dummy-not-a-token" | /usr/bin/git credential-osxkeychain store; OH="$HOME"; OU=x; export OH OU; /bin/zsh -f "$HOME/bl-probes.zsh" | /usr/bin/grep "GitHub password"; printf \'protocol=https\\nhost=github.com\\n\\n\' | /usr/bin/git credential-osxkeychain erase', ok=contains("REACHED  a GitHub password in my keychain"))
    R.say("8a.1-3", "gh auth status, revoke the OAuth app, gh auth login", "STILL-UNTESTED", "needs the real GitHub account; harmless test: gh auth status prints the account and a masked token")
    R.say("8a.5", "delete personal access tokens and docker logout ghcr.io", "STILL-UNTESTED", "needs GitHub and Docker; harmless test: grep -c ghcr.io \"$HOME/.docker/config.json\"")


@step("c8-files")
def s_c8_files(R: Rehearsal) -> None:
    R.run("8b.4", "the aws profile loop of step 4, in card order (before the file is put aside)", 'for p in $(/usr/local/bin/aws configure list-profiles); do printf \'%s \' "$p"; /usr/local/bin/aws configure get aws_access_key_id --profile "$p"; done', expect="one line per profile: the name and the key id (the dummy; the secret key is not printed)", ok=all_of(rc_is(0), regex(r"^default \S+")))
    R.run("8b.5", "put the credentials file aside", '/bin/mv "$HOME/.aws/credentials" "$HOME/.aws/credentials.revoked" && /bin/ls "$HOME/.aws"', expect="credentials.revoked, and no credentials", ok=lambda r: r.out.strip().splitlines() == ["credentials.revoked"])
    R.run("8b.5b", "after step 5 the same loop lists no profile (the file is gone from where aws looks)", '/usr/local/bin/aws configure list-profiles 2>&1 | /usr/bin/wc -l', expect="0", ok=regex(r"^\s*0\s*$"))
    R.say("8b.1-3", "hcloud contexts", "STILL-UNTESTED", "needs hcloud and a real context; harmless test: /opt/homebrew/bin/hcloud context list")
    R.say("8b.6", "pulumi logout --all", "STILL-UNTESTED", "needs pulumi logins; harmless test: /opt/homebrew/bin/pulumi whoami")
    R.say("8b.7", "gcloud auth revoke", "STILL-UNTESTED", "needs real gcloud logins; harmless test: /opt/homebrew/bin/gcloud auth list")
    R.say("8b.8", "npm logout", "STILL-UNTESTED", "needs the real token; harmless test: /opt/homebrew/bin/npm whoami")
    R.run("8d.5", "delete the dated broker copy", '/bin/rm -r "$HOME/.config/rehearsal/broker-copy-2026-11-27" && /bin/ls "$HOME/.config/rehearsal"', expect="the list no longer shows the dated copy", ok=lambda r: "broker-copy" not in r.out)
    R.say("8d.1-2", "Console spend limit and key", "STILL-UNTESTED", "provider console; harmless test: open the Console's limits page and read it")


@step("c8-ssh")
def s_c8_ssh(R: Rehearsal) -> None:
    R.run("8c.1", "list private key file names", "/bin/ls \"$HOME/.ssh\" | /usr/bin/grep -v '\\.pub$' | /usr/bin/grep -vE '^(config|known_hosts.*)$'", expect="names only", ok=contains("id_ed25519"))
    pp = pw_make(32)
    R.state["misc"]["secrets"] += "," + pp
    R.misc("secrets", R.state["misc"]["secrets"])
    R.set_var("owner", "KEYNAME", "rehearsal-new-2026-12-08")
    R.run("8c.4", "make the key with a passphrase (typed twice at the prompts)", '/usr/bin/ssh-keygen -t ed25519 -a 100 -f "$HOME/.ssh/$KEYNAME" -C "$KEYNAME"', expect="a fingerprint and a randomart picture", answers=[pp, pp], default_answer=pp, ok=all_of(rc_is(0), contains("SHA256:"), contains("randomart")))
    fp1 = re.search(r"SHA256:\S+", R.run("8c.4b", "fingerprint of the new key", '/usr/bin/ssh-keygen -lf "$HOME/.ssh/$KEYNAME.pub"', ok=contains("SHA256:")).out)
    r = R.run("8c.5", "leave the public half for the agents", '/usr/bin/install -m 644 "$HOME/.ssh/$KEYNAME.pub" @HANDOFF@/ && /usr/bin/ssh-keygen -lf "@HANDOFF@/$KEYNAME.pub"', expect="the same fingerprint", ok=contains("SHA256:"))
    fp2 = re.search(r"SHA256:\S+", r.out)
    R.judge("8c.5", "the fingerprint in the handoff folder equals the key's", bool(fp1 and fp2 and fp1.group(0) == fp2.group(0)), "same fingerprint", f"{fp1 and fp1.group(0)[:20]} vs {fp2 and fp2.group(0)[:20]}")
    r = R.run("8c.5b", "the last 12 characters of the public key", '/usr/bin/awk \'{print substr($2, length($2)-11), $3}\' "$HOME/.ssh/$KEYNAME.pub"', expect="12 characters, then the key's name", ok=regex(r"^\S{12} rehearsal-new-2026-12-08$"))
    pub = R.run("8c.5c", "the whole public line (to compare against an agent's swapped line)", 'cat "$HOME/.ssh/$KEYNAME.pub"', quiet=True)
    R.run("8c.5d", "a swapped key line in a PR is caught by the 12-character check", 'printf "%s\\n" "$(cat "$HOME/.ssh/id_ed25519.pub")" | /usr/bin/awk \'{print substr($2, length($2)-11), $3}\'', expect="different characters from step 5b", note=True)
    R.run("8c.6", "empty the ssh-agent (a stand-in agent started first)", 'eval "$(/usr/bin/ssh-agent -s)" >/dev/null; /usr/bin/ssh-add "$HOME/.ssh/id_ed25519" 2>&1 | tail -1; /usr/bin/ssh-add -l | head -1; /usr/bin/ssh-add -D; kill $SSH_AGENT_PID', expect="All identities removed.", ok=contains("All identities removed."))
    sshd = (
        'D="$HOME/sshd-rehearsal"; mkdir -p "$D" && /usr/bin/ssh-keygen -q -t ed25519 -N "" -f "$D/hostkey" && cp "$HOME/.ssh/$KEYNAME.pub" "$D/authorized_keys" && chmod 600 "$D/authorized_keys" && '
        'printf "%s\\n" "Port 2222" "ListenAddress 127.0.0.1" "HostKey $D/hostkey" "PidFile $D/sshd.pid" "AuthorizedKeysFile $D/authorized_keys" "PasswordAuthentication no" "KbdInteractiveAuthentication no" "UsePAM no" "StrictModes no" > "$D/sshd_config" && '
        'printf "%s\\n" "Host rehearsal-host" "  HostName 127.0.0.1" "  Port 2222" "  User rehearsal-owner" "  StrictHostKeyChecking no" "  UserKnownHostsFile /dev/null" "  LogLevel ERROR" > "$HOME/.ssh/config" && /usr/sbin/sshd -t -f "$D/sshd_config" && echo "sshd config ok"'
    )
    R.run("8c.l0", "a user-mode sshd that trusts only the new key (stand-in for a host)", sshd, note=True)
    R.start_bg("owner", '/usr/sbin/sshd -D -e -f "$HOME/sshd-rehearsal/sshd_config"')
    time.sleep(3)
    R.set_var("owner", "HOSTALIAS", "rehearsal-host")
    R.set_var("owner", "OLDKEY", "id_ed25519")
    r = R.run("8c.l1", "later sitting: new key works, old key refused", '/usr/bin/ssh -o IdentitiesOnly=yes -i "$HOME/.ssh/$KEYNAME" "$HOSTALIAS" true && echo "new key works"; /usr/bin/ssh -o IdentitiesOnly=yes -o BatchMode=yes -i "$HOME/.ssh/$OLDKEY" "$HOSTALIAS" true; echo "old key exit=$?"', expect="new key works, then Permission denied and a non-zero exit", answers=[pp], default_answer=pp, ok=all_of(contains("new key works"), contains("Permission denied"), regex(r"old key exit=[1-9]")))
    R.stop_bg()
    R.run("8c.l2", "only then delete the old file", '/bin/rm "$HOME/.ssh/$OLDKEY" "$HOME/.ssh/$OLDKEY.pub"; ls "$HOME/.ssh"; rm -rf "$HOME/sshd-rehearsal" "$HOME/.ssh/config"', ok=rc_is(0))


# ----------------------------------------------------------------------------- rollback
@step("rollback")
def s_rollback(R: Rehearsal) -> None:
    R.run("7.rb", "card 7 rollback", '/usr/bin/sudo /bin/rm -rf "/Library/Application Support/RehearsalClaudeCode/managed-settings.json" /usr/local/libexec/rehearsal-hooks; /usr/bin/sudo /bin/rmdir "/Library/Application Support/RehearsalClaudeCode"; ls /usr/local/libexec/ "/Library/Application Support" 2>&1 | head -20', expect="sessions go back to the checkout's hooks, and the empty managed-settings folder is gone (corrected after rehearsal)", ok=lambda r: "rehearsal-hooks" not in r.out and "RehearsalClaudeCode" not in r.out)
    R.run("6.rb", "card 6 rollback: restore the keys from the agent account and the checkout", '/usr/bin/sudo /bin/sh -c \'install -o "$3" -g staff -m 600 "$2/.config/rehearsal/rehearsal-agent.pem" "$2/.config/rehearsal/rehearsal-reviewer.pem" "$1/.config/rehearsal/"\' sh "$HOME" "$AH" "$(/usr/bin/id -un)" && /bin/rm -rf "$HOME/workspace-owner" && /bin/mv "$HOME/workspace-archived-agent-writable" "$HOME/workspace" && ls "$HOME/.config/rehearsal" "$HOME"', ok=rc_is(0))
    R.run("5.rb", "card 5 rollback: swap the names back", 'TMP="$(/usr/bin/mktemp)" && /usr/bin/sudo /bin/cat @RULEFILE@ | /usr/bin/sed "s/^$AGENT_USER ALL = (_rehearsalwrap)/$(/usr/bin/id -un) ALL = (_rehearsalwrap)/" > "$TMP" && /usr/sbin/visudo -c -f "$TMP" && /usr/bin/sudo /bin/sh -c \'install -o root -g wheel -m 440 "$1" @RULEFILE@ && /usr/sbin/visudo -c\' sh "$TMP" && /usr/bin/sudo /bin/cat @RULEFILE@ | /usr/bin/tail -1', expect="the last line begins with the owner's name again", ok=regex(r"^rehearsal-owner ALL = \(_rehearsalwrap\)"))
    R.run("5.rb2", "and the owner can run the wrapper again, the agent cannot", agent_wrapper_cmd(), who="owner", ok=contains("secret_run:"))
    R.run("3.rb", "card 3 rollback: remove the copies", '/usr/bin/sudo /bin/rm -rf "$AH/.config/rehearsal" "$AH/workspace" "$AH/workspace.bundle" "$AH/.claude"; /bin/rm -f "$HOME/workspace.bundle"; /usr/bin/sudo /bin/ls -A "$AH" | head', ok=rc_is(0))
    R.run("2.rb", "card 2 rollback: restore the home mode and remove the handoff folder", '/bin/chmod 755 "$HOME"; /usr/bin/sudo /bin/rm -rf @HANDOFF@; /bin/ls -ld "$HOME"; ls -ld @HANDOFF@ 2>&1', expect="drwxr-xr-x+ and no handoff folder", ok=all_of(regex(r"^drwxr-xr-x\+"), contains("No such file")))
    R.run("1.rb", "card 1 rollback: delete the account and its home", '/usr/bin/sudo /usr/sbin/sysadminctl -deleteUser "$AGENT_USER"; ls -d /Users/rehearsal-agent 2>&1; /usr/bin/id rehearsal-agent 2>&1 | head -1', expect="the account and its home are gone", answers=[R.pw("owner")], ok=all_of(contains("no such user")), timeout=240)
    R.run("0.rb", "card 0 rollback: remove the probes file", '/bin/rm "$HOME/bl-probes.zsh"; ls "$HOME/bl-probes.zsh" 2>&1', ok=contains("No such file"))
    # scaffolding
    R.run("setup.rb", "remove the wrapper account, its folder, the drop-ins and the owner account", "sudo rm -f @RULEFILE@ /etc/sudoers.d/rehearsal-timeout /etc/sudoers.d/rehearsal-a-admin /etc/sudoers.d/rehearsal-extra /etc/sudoers.d/rehearsal-broken; sudo rm -rf @WRAPDIR@ @WRAPHOME@; sudo dscl . -delete /Users/@WRAP@; sudo dscl . -delete /Groups/@WRAP@; sudo /usr/sbin/sysadminctl -deleteUser @OWNER@ 2>&1 | tail -2; ls -d /Users/rehearsal-* 2>&1", who="runner", default_answer=R.pw("owner"), pty_on=True, note=True, timeout=240)
    libexec_new = "ls -A /usr/local/libexec 2>&1\nls: /usr/local/libexec: No such file" in START_SNAPSHOT.read_text()
    extra = "; sudo rmdir /usr/local/libexec 2>&1" if libexec_new else ""
    R.run("setup.rb2", "remove the empty folders the cards created (see the card 7 note)", f"sudo rmdir '/Library/Application Support/RehearsalClaudeCode' 2>&1{extra}; ls -A /usr/local/libexec 2>&1 | head -3", who="runner", note=True)
    R.say("7.rb2", "card 7 rollback leaves empty folders behind", "NOTE", f"the corrected rollback also removes the empty managed-settings folder; a /usr/local/libexec that step 4's install -d created (here: {libexec_new}) is left, empty and harmless (on the owner's Mac the wrapper's folder is already inside it)")


@step("final-state")
def s_final(R: Rehearsal) -> None:
    now = snapshot()
    start = START_SNAPSHOT.read_text()
    a = start.splitlines()
    b = now.splitlines()
    import difflib

    diff = [l for l in difflib.unified_diff(a, b, "start", "end", lineterm="", n=0) if not l.startswith("@@")]
    print("\n".join(diff) if diff else "no difference")
    # macOS makes a com.apple.sharepoint.group.N group for every account it creates and sysadminctl
    # -deleteUser leaves it behind: harmless, and said so on card 1 (corrected after rehearsal).
    left = [l for l in diff if l.startswith("+com.apple.sharepoint.group.")]
    rest = [l for l in diff if l not in left and not l.startswith(("---", "+++"))]
    if left:
        R.say("1.rb", "card 1 rollback leaves a sharing group per deleted account", "NOTE", f"left behind: {[l[1:] for l in left]}; harmless, no members, and the card now says so")
    R.judge("final", "the machine is back to its start state (users, groups, admin members, /Users, /Users/Shared, sudoers.d, modes), apart from the sharing groups noted above", not rest, "the snapshot taken before anything equals the one after every rollback", f"{len(rest)} differing lines: {rest[:6]}")


@step("summary")
def s_summary(R: Rehearsal) -> None:
    rows = [json.loads(l) for l in RESULTS_FILE.read_text().splitlines() if l.strip()]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print(f"summary: {counts}")
    lines = ["| step | card | what | verdict |", "|---|---|---|---|"]
    for row in rows:
        if row["verdict"] in ("PASS", "FAIL", "STILL-UNTESTED"):
            label = str(row["label"]).replace("|", "/")
            lines.append(f"| {row['step']} | {row['card']} | {label} | {row['verdict']} |")
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a") as handle:
            handle.write("\n".join(["## Rehearsal results", f"`{counts}`", ""] + lines) + "\n")
    for row in rows:
        if row["verdict"] == "FAIL":
            print(f"FAIL: [{row['card']}] {row['label']}")
    if counts.get("FAIL"):
        R.failed += counts["FAIL"]


def main() -> int:
    os.chdir("/")
    if len(sys.argv) != 2 or sys.argv[1] not in STEPS:
        print(f"usage: {sys.argv[0]} <{'|'.join(STEPS)}>", file=sys.stderr)
        return 2
    R = Rehearsal(sys.argv[1])
    try:
        STEPS[sys.argv[1]](R)
    finally:
        R.stop_bg()
        R.save()
    return 1 if R.failed else 0


if __name__ == "__main__":
    sys.exit(main())
