"""Terminal sessions on a pseudo-terminal, typed into the way the owner types into Terminal."""

from __future__ import annotations

import os
import pty
import re
import select
import subprocess
import time
from collections.abc import Sequence

from model import Outcome

READY = re.compile(rb"@@RDY:(\d+)@@\r?\n")
ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")
PASSWORD_PROMPT = re.compile(
    rb"(?:[Pp]assword|passphrase|again|erify|etype|e-enter)[^\n]*[:?]\s*$"
)
ADMIN_NAME_PROMPT = re.compile(rb"(?i)(?:administrator|admin)[^\n]*(?:name|user)[^\n]*:\s*$")
INIT = "unsetopt zle prompt_sp; stty -echo -icanon min 1 time 0; PROMPT=$'\\n@@RDY:%?@@\\n'; PS2=; PS3=; RPROMPT=; cd ~"


class Responder:
    """Answers the prompts a command prints; remembers the words of each prompt it answered."""

    def __init__(self, answers: Sequence[str], default: str, admin_name: str) -> None:
        self.answers = list(answers)
        self.default = default
        self.admin_name = admin_name
        self.prompts: list[str] = []
        self.sent = 0

    def reply_to(self, tail: bytes) -> str | None:
        if ADMIN_NAME_PROMPT.search(tail):
            self.prompts.append(tail.decode(errors="replace").strip().splitlines()[-1])
            return self.admin_name
        if PASSWORD_PROMPT.search(tail):
            self.prompts.append(tail.decode(errors="replace").strip().splitlines()[-1])
            reply = self.answers[self.sent] if self.sent < len(self.answers) else self.default
            self.sent += 1
            return reply
        return None


def clean(raw: bytes, prompts: Sequence[str], secrets: Sequence[str]) -> str:
    text = ANSI.sub(b"", raw).decode(errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    for prompt in prompts:
        text = text.replace(prompt, "")
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<throwaway>")
    return "\n".join(ln.rstrip() for ln in text.splitlines()).strip("\n")


def reap(pid: int, wait: float) -> int:
    """Collect a child that was sent a hangup by closing its terminal; give up after a while."""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            done, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return 1
        if done:
            return os.waitstatus_to_exitcode(status)
        time.sleep(0.1)
    return 124


def pty_run(argv: Sequence[str], responder: Responder, secrets: Sequence[str],
            timeout: float = 120.0) -> Outcome:
    """Run one command to its end on a terminal, answering its prompts."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir("/")
        try:
            os.execvp(argv[0], list(argv))
        finally:
            os._exit(127)
    buf = bytearray()
    scan = 0
    deadline = time.monotonic() + timeout
    timed_out = False
    while True:
        if time.monotonic() > deadline:
            timed_out = True
            break
        ready, _, _ = select.select([fd], [], [], 0.3)
        if fd not in ready:
            continue
        try:
            data = os.read(fd, 65536)
        except OSError:
            break
        if not data:
            break
        buf += data
        reply = responder.reply_to(bytes(buf[scan:]))
        if reply is not None:
            scan = len(buf)
            os.write(fd, (reply + "\n").encode())
    os.close(fd)
    rc = reap(pid, 10.0)
    return Outcome(124 if timed_out else rc, clean(bytes(buf), responder.prompts, secrets),
                   responder.prompts, timed_out=timed_out)


class Terminal:
    """One interactive zsh as one account, kept open between blocks like a Terminal window."""

    def __init__(self, user: str, home: str, password: str, admin_name: str,
                 secrets: Sequence[str], path: str) -> None:
        self.user = user
        self.home = home
        self.password = password
        self.admin_name = admin_name
        self.secrets = list(secrets)
        self.path = path
        self.pid = 0
        self.fd = -1
        self.spawn()

    def spawn(self) -> None:
        argv = ["sudo", "-n", "-H", "-u", self.user, "/usr/bin/env", "-i", f"HOME={self.home}",
                f"USER={self.user}", f"LOGNAME={self.user}", "TERM=dumb", "LANG=en_US.UTF-8",
                f"PATH={self.path}", "SHELL=/bin/zsh", "/bin/zsh", "-f", "-i"]
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir("/")
            try:
                os.execvp(argv[0], argv)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd
        time.sleep(1.0)
        self._drain()
        self._send(INIT)
        self._wait_ready(Responder([], self.password, self.admin_name), 30.0)

    def _drain(self) -> bytes:
        got = bytearray()
        while True:
            ready, _, _ = select.select([self.fd], [], [], 0.2)
            if self.fd not in ready:
                return bytes(got)
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return bytes(got)
            if not data:
                return bytes(got)
            got += data

    def _send(self, text: str) -> None:
        data = (text + "\n").encode()
        while data:
            sent = os.write(self.fd, data)
            data = data[sent:]

    def _send_lines(self, text: str) -> None:
        """Type a block a line at a time: zsh drops lines typed ahead of a heredoc's body."""
        lines = text.split("\n")
        for number, line in enumerate(lines):
            if number:
                time.sleep(0.25)
            self._send(line)

    def _wait_ready(self, responder: Responder, timeout: float) -> Outcome:
        buf = bytearray()
        scan = 0
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() > deadline:
                return Outcome(124, clean(bytes(buf), responder.prompts, self.secrets),
                               responder.prompts, timed_out=True)
            ready, _, _ = select.select([self.fd], [], [], 0.3)
            if self.fd not in ready:
                continue
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                return Outcome(1, clean(bytes(buf), responder.prompts, self.secrets),
                               responder.prompts, dead=True)
            buf += data
            match = READY.search(buf)
            if match:
                return Outcome(int(match.group(1)),
                               clean(bytes(buf[:match.start()]), responder.prompts, self.secrets),
                               responder.prompts)
            reply = responder.reply_to(bytes(buf[scan:]))
            if reply is not None:
                scan = len(buf)
                os.write(self.fd, (reply + "\n").encode())

    def run(self, text: str, answers: Sequence[str] = (), typed: str | None = None,
            timeout: float = 120.0) -> Outcome:
        """Type a block, then what it asks for, and wait for the next prompt."""
        self._drain()
        self._send_lines(text)
        if typed is not None:
            time.sleep(0.7)
            self._send(typed)
        outcome = self._wait_ready(Responder(answers, self.password, self.admin_name), timeout)
        if outcome.timed_out:
            os.write(self.fd, b"\x03")
            self._wait_ready(Responder([], self.password, self.admin_name), 10.0)
        return outcome

    def run_nested(self, text: str, quiet: float = 1.5) -> str:
        """Start a shell inside this one, as the card does; return what it printed first."""
        self._drain()
        self._send(text)
        time.sleep(quiet)
        shown = ANSI.sub(b"", self._drain()).decode(errors="replace")
        self._send(INIT)
        self._wait_ready(Responder([], self.password, self.admin_name), 30.0)
        return shown

    def alive(self) -> bool:
        try:
            done, _ = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return False
        return done == 0

    def kill_tree(self) -> list[int]:
        """End this terminal and every process it started, sudo's children included; return their numbers.

        A block that times out is interrupted once with Ctrl-C, which does not reach a program that
        ignores it; its commands could then keep changing the machine while the next section runs.
        """
        table = subprocess.run(["/bin/ps", "-axo", "pid=,ppid="], capture_output=True, text=True,
                               check=False).stdout
        kids: dict[int, list[int]] = {}
        for line in table.splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[0].isdigit() and fields[1].isdigit():
                kids.setdefault(int(fields[1]), []).append(int(fields[0]))
        found = [self.pid]
        todo = [self.pid]
        while todo:
            for child in kids.get(todo.pop(), []):
                if child not in found:
                    found.append(child)
                    todo.append(child)
        subprocess.run(["sudo", "-n", "/bin/kill", "-KILL", *map(str, found)], check=False,
                       stdin=subprocess.DEVNULL, capture_output=True)
        return found

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass
        reap(self.pid, 10.0)
