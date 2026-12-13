"""What each card block must print, taken from the card's "Good" text, as checks on the output."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from model import Outcome

PATH_MODE = r"[-dl][-rwxsStT]{9}[+@]?"


@dataclass
class Ctx:
    """Names, passwords and values the checks compare against, and notes left by differences."""

    present: str
    admin: str
    agent: str
    xcode: str
    pw: dict[str, str]
    values: dict[str, str]
    digest16: str = ""
    phase: str = "before20"
    expect: dict[str, str] = field(default_factory=dict)
    probe_labels: list[str] = field(default_factory=list)
    console_user: str = ""
    uid_delta: int = 1
    good: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def secrets(self) -> list[str]:
        return list(self.pw.values())

    def to_json(self) -> str:
        """What the next card's step needs, for the state file between steps (throwaway values)."""
        data = asdict(self)
        data.pop("notes")
        data.pop("good")
        return json.dumps(data)

    @classmethod
    def from_json(cls, text: str) -> Ctx:
        return cls(**json.loads(text))


Check = Callable[[Outcome, Ctx], str | None]


@dataclass(frozen=True)
class Spec:
    checks: tuple[Check, ...]
    answers: tuple[str, ...] = ()
    typed: str | None = None
    timeout: float = 120.0


def rc0() -> Check:
    return lambda o, c: None if o.rc == 0 else f"exit status {o.rc}, the card expects no failure"


def empty() -> Check:
    return lambda o, c: None if o.out.strip() == "" else f"printed {o.lines[:3]!r}, card: nothing"


def has(pattern: str) -> Check:
    def check(o: Outcome, c: Ctx) -> str | None:
        return None if re.search(pattern, o.out, re.MULTILINE) else f"no line matches /{pattern}/"

    return check


def lacks(pattern: str) -> Check:
    def check(o: Outcome, c: Ctx) -> str | None:
        found = re.search(pattern, o.out, re.MULTILINE)
        return None if not found else f"a line matches /{pattern}/: {found.group(0)!r}"

    return check


def nlines(n: int) -> Check:
    return lambda o, c: None if len(o.lines) == n else f"{len(o.lines)} lines, card: {n}"


def exact(*patterns: str) -> Check:
    """The output is exactly these lines, in order, each matching its pattern."""

    def check(o: Outcome, c: Ctx) -> str | None:
        lines = o.lines
        if len(lines) != len(patterns):
            return f"{len(lines)} lines {lines[:6]!r}, card: {len(patterns)}"
        for number, (line, pattern) in enumerate(zip(lines, patterns, strict=True), 1):
            if not re.search(pattern, line):
                return f"line {number} {line!r} does not match /{pattern}/"
        return None

    return check


def no_problem_text() -> Check:
    return lacks(r"(?i)\b(error|failed|denied|no such file|not permitted|invalid)\b")


def alt(card: Check, runner: Check, why: str) -> Check:
    """The card's words if they hold; else the runner's, with the difference written down."""

    def check(o: Outcome, c: Ctx) -> str | None:
        problem = card(o, c)
        if problem is None:
            return None
        if runner(o, c) is None:
            c.notes.append(f"{why} (card: {problem})")
            return None
        return problem

    return check


def call(fn: Callable[[Outcome, Ctx], str | None]) -> Check:
    return fn


def probe_rows(o: Outcome) -> dict[str, str]:
    rows: dict[str, str] = {}
    for line in o.lines:
        m = re.match(r"^(REACHED|REFUSED)  (.*)$", line)
        if m:
            rows[m.group(2)] = m.group(1)
    return rows


def probes_all(word: str) -> Check:
    def check(o: Outcome, c: Ctx) -> str | None:
        rows = probe_rows(o)
        if len(rows) != 29 or len(o.lines) != 29:
            return f"{len(o.lines)} lines and {len(rows)} probe rows, card: 29"
        if sorted(rows) != sorted(c.probe_labels):
            return "the labels differ from the probe file's"
        wrong = [k for k, v in rows.items() if v != word]
        return None if not wrong else f"{len(wrong)} probes print the other word: {wrong}"

    return check


def probes_red() -> Check:
    must = ["list the new admin's home", "list the present account's home",
            "the present account's Postgres runs my SQL", "a Redis answers on 6379",
            "an Ollama answers on 11434"]
    cannot = ["a key in my ssh-agent", "a GitHub password in my keychain",
              "change the managed Claude settings", "change the installed hooks"]

    def check(o: Outcome, c: Ctx) -> str | None:
        rows = probe_rows(o)
        if len(rows) != 29 or len(o.lines) != 29:
            return f"{len(o.lines)} lines and {len(rows)} probe rows, card: 29"
        bad = [k for k in must if rows.get(k) != "REACHED"]
        bad += [f"{k} (card: cannot turn)" for k in cannot if rows.get(k) != "REFUSED"]
        reached = sum(1 for v in rows.values() if v == "REACHED")
        c.notes.append(f"red record: {reached} REACHED of 29")
        return None if not bad else f"not as the card says: {bad}"

    return check


def stat_line(user_group: str, mode: str, tail: str = "") -> str:
    return rf"^{re.escape(user_group)} {re.escape(mode)}{re.escape(tail)}"


def git_sign_in_spec(c: Ctx) -> Spec:
    """Card 7 step 11 when the clone's helper is current: the sign-in is written and read back.

    The output is the success line, then the empty `credential.helper` line, then the helper
    line with `$HOME` written as those letters (the map turns the card's `branchLeft` into
    `workspace`)."""

    def written(o: Outcome, cc: Ctx) -> str | None:
        lines = o.lines
        for i, ln in enumerate(lines):
            if ln == "git sign-in written":
                rest = lines[i + 1:i + 3]
                if len(rest) == 2 and rest[0] == "" and rest[1].startswith(
                        '!/usr/bin/python3 "$HOME/workspace/.claude/hooks/agent_token.py" git-credential'):
                    return None
                return f"after the sign-in line: {rest!r}, card: a blank line then the helper line"
        return "no line `git sign-in written`"

    return Spec((rc0(), written, lacks(r"^STOP"), lacks(r"(?i)\berror\b")), ("admin",))


def shifted(card_uid: int) -> Check:
    def check(o: Outcome, c: Ctx) -> str | None:
        return has(rf"^UniqueID: {card_uid + c.uid_delta}$")(o, c)

    return check


def make_specs(c: Ctx) -> dict[str, Spec]:
    p, a, n = re.escape(c.present), re.escape(c.agent), re.escape(c.admin)
    clt = "/Library/Developer/CommandLineTools"
    s: dict[str, Spec] = {}

    def add(key: str, *checks: Check, answers: tuple[str, ...] = (), typed: str | None = None,
            timeout: float = 120.0) -> None:
        s[key] = Spec(tuple(checks), answers, typed, timeout)

    def token(user: str, state: str, full: str) -> Check:
        return has(rf"Secure token is {state} for user .*{re.escape(full)}")

    for card in (7, 8, 9, 12, 13, 14, 15, 16, 17, 18):
        add(f"{card}.0", rc0(), empty(), answers=("admin",))
    add("1.6", rc0(), empty(), typed="NEW_USER")
    add("1.7", rc0(), nlines(7), call(own_name_and_number),
        alt(has(r"^UniqueID: 502$"), shifted(502),
            "UID is higher than the card's: the runner's own accounts take the numbers the "
            "owner's Mac gives the present account"),
        has(rf"^NFSHomeDirectory: /Users/{n}$"), has(r"^UserShell: /bin/zsh$"),
        has(rf"^yes {n} is a member of admin$"),
        alt(token(c.admin, "ENABLED", "rehearsal admin"),
            has(r"Secure token is DISABLED for user"),
            "the stand-in admin account was made by script, not by the System Settings pane, "
            "so it holds no secure token; the card's ENABLED line cannot be rehearsed"),
        answers=("present",))
    add("1.gb", rc0(), no_problem_text(), typed="NEW_USER+NEW_UID", answers=("present", "present"))
    add("2.1", exact(rf"^{n}$", r"^1$"))
    add("2.2", rc0(), exact(rf"^{re.escape(clt)}$"), answers=("admin",))
    add("2.3", rc0(), nlines(1), has(r"^git version .* \(Apple Git-\d+\)$"))
    add("2.4",
        alt(exact(rf"^{p},[0-9A-F-]{{36}}$", rf"^{n},[0-9A-F-]{{36}}$"),
            call(fde_format),
            "`fdesetup list` prints `name,identifier` lines as the card says, but lists only "
            "accounts holding a secure token; the stand-in accounts were made by script and "
            "hold none, so the two-account list is not rehearsable here"),
        answers=("admin",))
    add("2.5", alt(exact(r"^1$"), exact(r"^0$"),
                   "the runner logs its own account in by itself, so the count is 0; the card "
                   "says what a name printed means, and this is that case, on the runner's own "
                   "account"))
    add("2.gb.i1", rc0(), empty(), answers=("admin",))
    add("5.gb.i1", rc0(), empty(), answers=("admin",))
    add("5.gb.i2", rc0(), empty())
    add("19.gb.i1", rc0(), empty())
    add("4.3", rc0(), empty(), typed="AGENT_USER")
    add("4.4", nlines(2), has(r"no such user$"), has(r"^length=[1-9]\d*$"))
    add("4.5", rc0(), lacks(r"(?i)\berror\b"), lacks(r"^STOP"), has(r"/Users/"),
        answers=("admin", "agent", "agent"), timeout=240.0)
    add("4.6", rc0(), nlines(5),
        alt(has(r"^UniqueID: 503$"), shifted(503),
            "UID is higher than the card's: the runner's own accounts take the numbers the "
            "owner's Mac gives the present account"),
        has(rf"^NFSHomeDirectory: /Users/{a}$"), has(r"^UserShell: /bin/zsh$"),
        has(rf"^no {a} is NOT a member of admin$"),
        has(r"Secure token is DISABLED for user .*rehearsal agents"))
    add("4.gb", rc0(), no_problem_text(), answers=("admin",))
    add("5.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("5.2", rc0(), empty(), typed="AGENT_USER")
    add("5.3", exact(rf"^/Users/{n} /Users/{p}$"))
    add("5.4", rc0(), nlines(2), has(r"^drwx------[+@]? .*/\.ssh$"),
        has(r"^-rw-------[+@]? .*/\.zsh_history$"))
    add("5.5", rc0(), empty(), answers=("admin",))
    add("5.6", rc0(), nlines(3), has(r"^root:wheel -r--r--r--$"), has(r"^\s*30$"),
        has(r"^[0-9a-f]{64}  /usr/local/libexec/rehearsal-probes\.zsh$"), answers=("admin",))
    add("5.7", rc0(), nlines(8), lacks(r"No such file"), answers=("admin",))
    add("5.8", rc0(), exact(r"^control ok$"), answers=("admin",))
    add("5.9", probes_red(), answers=("admin",))
    add("6.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("6.2", rc0(), empty(), typed="AGENT_USER")
    add("6.3", rc0(), nlines(2), has(rf"^drwxr-xr-x\+ .* /Users/{n}$"),
        has(rf"^drwxr-xr-x\+ .* /Users/{p}$"))
    add("6.4", rc0(), nlines(2), has(rf"^drwx------\+ .* /Users/{n}$"),
        has(rf"^drwx------\+ .* /Users/{p}$"), answers=("admin",))
    add("6.5", exact(r"Permission denied$", r"Permission denied$"), answers=("admin", "admin"))
    add("6.gb.i1", rc0(), empty(), answers=("admin",))
    add("7.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("7.2", rc0(), empty(), typed="AGENT_USER")
    add("7.3", exact(rf"^/Users/{p} /Users/{a}$"))
    add("7.4", nlines(3), lacks(r"Symbolic Link"),
        has(rf"^Regular File {p} /Users/{p}/\.config/rehearsal/rehearsal-agent\.pem$"),
        has(rf"^Regular File {p} /Users/{p}/\.config/rehearsal/rehearsal-reviewer\.pem$"),
        has(rf"^Regular File {p} /Users/{p}/workspace-move\.bundle$"), answers=("admin",))
    for key in ("7.5", "7.6", "7.7", "7.8", "7.13", "7.14"):
        add(key, rc0(), empty(), answers=("admin",))
    add("7.9", rc0(), exact(r"^all three identical$"), answers=("admin",))
    add("7.10", rc0(), has(r"Cloning into"), has(r"^cloned$"), answers=("admin",))
    # The clone's helper is the stand-in's old one (it answers "ok" to helper-version), so the
    # first run must refuse and write nothing; run_section then makes the helper current and
    # runs git_sign_in_spec() on the same block.
    add("7.11", rc0(), has(r"^STOP: the helper in the clone answered"),
        lacks(r"git sign-in written"), answers=("admin",))
    add("7.12", has(rf"^-Users-{p}-workspace -> -Users-{a}-workspace$"), has(r"^\s*[1-9]\d*$"),
        answers=("admin",))
    add("7.v", rc0(), nlines(6),
        call(lambda o, c: None if all(ln.startswith(c.agent + " ") for ln in o.lines)
             else "a line does not start with the agent account's name"),
        has(r"^\S+ -rw------- .*rehearsal-agent\.pem$"),
        has(r"^\S+ -rw------- .*rehearsal-reviewer\.pem$"),
        has(r"\.gitconfig$"), answers=("admin",))
    add("7.gb", rc0(), empty(), answers=("admin",))
    add("6a.6", rc0(), has(r"^end of list$"), answers=("admin",))
    add("6a.7", rc0(), has(r"\d+ bytes$"), answers=("admin",))
    add("8.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("8.2", rc0(), empty(), typed="AGENT_USER")
    add("8.3", rc0(), nlines(5), has(rf"^{a} ALL = \(_rehearsalwrap\)"),
        has(r"parsed OK$"), answers=("admin",))
    add("8.4", rc0(), has(r"parsed OK$"), lacks(r"(?i)error|warning"), answers=("admin",))
    add("8.5", call(lambda o, c: None if re.search(
            r"\(_rehearsalwrap\) NOPASSWD:\s+/Library/Developer/CommandLineTools/\S*python3\.9",
            " ".join(o.lines)) else "no rule naming the Command Line Tools Python"),
        lacks(r"\(ALL"),
        call(lambda o, c: None if len([ln for ln in o.lines if re.match(r"^\s+\(", ln)]) == 1
             else "not exactly one rule line for the agent account"),
        has(r"^0$"), answers=("admin", "admin"))
    add("8.6", rc0(), nlines(1), has(r"^secret_run:"), answers=("admin",))
    add("8.gb", rc0(), has(r"parsed OK$"), answers=("admin",))
    add("9.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("9.4.2", rc0(), has(r"^\d{4}-\d\d-\d\d \d\d:\d\d  \d+ bytes$"), answers=("admin",))
    add("9.2", rc0(), call(lsof_names), call(lsof_has_names), answers=("admin",))
    add("9.3", rc0(), lacks(r"No such file"),
        has(r"^homebrew\.mxcl\.postgresql@14\.plist\.disabled$"),
        has(r"^homebrew\.mxcl\.redis\.plist\.disabled$"),
        has(r"^io\.lima-vm\.autostart\.ghrunner\.plist\.disabled$"), answers=("admin",))
    add("9.4", nlines(1),
        alt(has(rf"^{n}$"), call(lambda o, c: None if o.lines == [c.console_user] else "x"),
            "the runner's console belongs to its own login account, not to the stand-in new "
            "admin account, so the card's check cannot show the stand-in's name"))
    add("9.5", rc0(), exact(r"^nothing besides system helpers$"), answers=("admin",))
    add("9.7", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("9.8", has(r"^nothing besides system helpers$"), call(lsof_names),
        lacks(r"^(postgres|redis-ser|ollama|limactl|com\.docke|claude)"),
        lacks(r":(5432|6379|11434) "), answers=("admin",))
    add("10.2", exact(r"^[0-9a-f]{64}  /Users/Shared/card-10-commands\.txt$", rf"^{re.escape(c.admin)}$"))
    add("10.2.2", rc0(), has(rf"^{a}$"), has(r"^admin: 0  agent programs: 0$"), has(r"^end of list$"))
    add("12.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("12.2", rc0(), empty(), typed="NEW_USER")
    add("12.3", exact(rf"^/Users/{p} /Users/{n}$"))
    add("12.4", call(controls_check), nlines(7))
    add("12.5", nlines(2), has(r"^root:wheel -r--r--r--$"),
        call(lambda o, c: None if c.digest16 and any(
            ln.startswith(c.digest16) for ln in o.lines) else
            f"digest does not start with the card-5 digest {c.digest16!r}"))
    add("12.6", rc0(), nlines(3), lacks(r"No such file"))
    add("12.7", probes_all("REFUSED"), typed="OLD_USER+OLD_UID+AGENT_USER", answers=("admin",))
    add("12.10", rc0(), call(lsof_names), lacks(r"^(postgres|redis-ser|ollama)\s"), lacks(rf"^\S+\s+\d+\s+{p}\s"),
        lacks(r":(5432|6379|11434) "), answers=("admin",))
    add("13.2", rc0(), call(listening_check), answers=("admin",))
    add("13.3", probes_all("REFUSED"), typed="OLD_USER+OLD_UID+AGENT_USER", answers=("admin",))
    add("19.3", rc0(), empty(), typed="KEYNAME")
    add("19.4", rc0(), has(r"SHA256:"), has(r"\+-+\[SHA256\]-+\+"), answers=("pp", "pp"),
        timeout=180.0)
    add("19.5", rc0(), nlines(1), has(r"^ssh-ed25519 \S+ rehearsal-key$"))
    add("19.6", rc0(), exact(r"^\S{12} rehearsal-key$"))
    add("12.9", exact(r"^0$", r"^0$"))
    # The control needs the App's key, which the rehearsal does not have: its answer there is the
    # refusal, and the 40-character id is written down as not rehearsable.
    add("12.9.2", alt(has(r"^[0-9a-f]{40}\s+HEAD$"), has(r"could not read Username"),
                      "the rehearsal has no App key, so git is refused, as the card's second "
                      "answer says; the 40-character id needs the owner's App key"),
        timeout=120.0)
    add("12.12", rc0(), exact(r"^card 12 recorded as done$"), answers=("admin",))
    add("12.gb.i1", rc0(), empty(), answers=("admin",))
    add("13.4", rc0(), exact(r"^card 13 recorded as done$"), answers=("admin",))
    add_cards_14_to_17(add, c)
    return s


def add_cards_14_to_17(add: Callable[..., None], c: Ctx) -> None:
    """Specs for the hand-over, the runner cards and the removal of the present account."""
    admin = ("admin",)
    n = re.escape(c.admin)
    add("14.2", rc0(), empty(), typed="OLD_USER+OLD_UID+AGENT_USER")
    add("14.3", rc0(), exact(r"^cards 12 and 13 are recorded as done$"))
    add("14.4", rc0(), exact(r"^-rw\S+\s+\d+\s+\S+\s+\S+\s+[1-9]\d*\s+.*ownership-before-card-14\.gz$",
                             r"^find errors: \d+ expected \(a file removed while it ran\), 0 other$", r"^saved$"),
        answers=admin, timeout=2400.0)
    add("14.5", call(lambda o, cc: summary_has(o, cc, *HANDOVER_FOLDERS)), answers=())
    add("14.6", rc0(), exact(r"^handed over; error lines: 0$"), answers=admin, timeout=2400.0)
    add("14.7", rc0(), exact(r"^find errors: \d+ expected \(a file removed while it ran\), 0 other$", r"^\s*0 TOTAL$"), answers=admin, timeout=2400.0)
    add("14.8", rc0(), nlines(6), lacks(r"^WRITABLE"), has(r"^refused   /Applications/Xcode\.app/Contents$"),
        answers=admin)
    add("14.9", rc0(), exact(rf"^{n}:admin$", rf"^{n}:admin$", r"^Homebrew is yours to write$"))
    add("14.10", alt(has(r"^postgres \(PostgreSQL\) 14"), has(r"^postgres \(PostgreSQL\) \d+"),
                     "the image's Homebrew has no PostgreSQL 14 (a link from the 14 name to a "
                     "newer one stands in), so the version number differs"),
        answers=admin)
    add("14.11", rc0(), exact(r"^both apps are as their makers signed them$"))
    add("14.12", rc0(), exact(r"^card 14 recorded as done$"), answers=admin)
    add("14.gb", rc0(), has(r"^given back$"), answers=admin, timeout=2400.0)
    add("15.1", rc0(), exact(r"^card 14 is recorded as done$"))
    add("15.2", rc0(), empty(), typed="AGENT_USER")
    add("15.3", rc0(), has(r"standin: not run on the host"), call(outer_only), answers=admin)
    add("15.4", rc0(), has(r"standin: not run on the host"), call(outer_only), answers=admin)
    add("15.5", rc0(), exact(r"^93bc0094201611c3ce8b68ae5cbdcbd62d853c18a4c5d3b0b6984f5dd1db561b"
                             r"  /home/lima/actions-runner/register\.sh$"), answers=admin)
    add("15.7", rc0(), empty(), typed="RUNNER_TOKEN")
    add("15.8", rc0(), has(r"^Runner successfully added$"), answers=admin)
    add("15.9", rc0(), exact(r"^0$", r"^clipboard cleared$"))
    add("15.10", rc0(), has(r"^Run as user: lima$"), has(r"active \(running\)"), answers=admin)
    add("15.12", rc0(),
        alt(has(r"^agent account is logged in$"), has(r"^STOP: the agent account is not logged in$"),
            "the stand-in agent account has no login session on the runner, so the check prints "
            "its STOP line, which is the card's answer for a logged-out agent account"),
        has(r"^ghrunner +Running"), call(outer_only), answers=admin)
    add("15.13", rc0(), exact(r"^card 15 recorded as done$"), answers=admin)
    add("15.gb.i1", rc0(), empty(), answers=admin)
    add("16.1", rc0(), exact(r"^card 15 is recorded as done$"))
    add("16.3", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("16.4", rc0(), has(r"^ghrunner +Stopped"), call(outer_only), answers=admin)
    add("16.7", rc0(), exact(r"^card 16 recorded as done$"), answers=admin)
    add("17.1", rc0(), empty(), typed="OLD_USER+OLD_UID")
    add("17.2", rc0(), exact(r"^cards 9, 14 and 16 are recorded, and the Mac restarted after card 9$"))
    add("17.3", alt(exact(r"^1$", r"^1$", r"^1$"), exact(r"^1$", r"^0$", r"^0$"),
                    "the stand-in new admin account was made by script and holds no secure token "
                    "and no disk-unlock entry, so it prints the card's failing answer `1 0 0`"),
        answers=admin)
    add("17.4", rc0(), has(r"^checked 5 repositories$"), has(r"^left in \.worktrees: 0$"), lacks(r"^LOOK"),
        call(lambda o, cc: None if len([ln for ln in o.lines if ln.startswith("OK  ")]) == 5
             else f"{len([ln for ln in o.lines if ln.startswith('OK  ')])} OK lines, card: one per "
                  "repository, 5"))
    add("17.3.2", alt(exact(r"^Yes$"),
                      call(lambda o, cc: None if o.out.strip() in ("", "No") else f"printed {o.lines[:2]!r}"),
                      "the stand-in new admin account is not a Volume Owner of the runner's disk, so "
                      "the card's check prints `No` or nothing: the card's failing answer"),
        answers=admin)
    add("17.5", rc0(), lacks(r"^STOP"), answers=admin)
    add("17.6", rc0(), has(r"^entries: \d+$"), has(r"^loose-note\.txt$"), answers=admin)
    add("17.7", rc0(), has(r"^[0-9.]+[BKMG]\s+\./Documents$"), answers=admin)
    add("17.8", rc0(), has(r"^loose-note\.txt$"),
        lacks(r"^(Documents|Desktop|Library|branchLeft|code|src|projects)$"), answers=admin)
    add("17.9", rc0(), empty(), typed="ITEM", answers=admin)
    add("17.10", rc0(), exact(r"^copied: loose-note\.txt$"), answers=admin)
    add("17.11", rc0(), exact(r"^original: [0-9a-f]{64}$", r"^copy: +[0-9a-f]{64}$",
                              r"^identical: loose-note\.txt$"), answers=admin)
    add("17.12", rc0(), empty(), typed="FOLDER")
    add("17.13", rc0(), exact(r"^copied: Documents$"), answers=admin)
    add("17.14", rc0(), call(counts_equal), answers=admin)
    add("17.15", rc0(), has(r"/from-present-account/Documents  files: [1-9]\d*  size: \S+$"),
        has(r"^folders copied: 1$"), timeout=300.0)
    add("17.17", exact(r"^256 SHA256:\S+ rehearsal-present-dummy \(ED25519\)$"), answers=admin)
    add("17.18", rc0(), exact(r"^nothing besides system helpers$"), answers=admin)
    add("17.19", rc0(), exact(r"^find errors: \d+ expected \(a file removed while it ran\), 0 other$", r"^\s*0 TOTAL$"), answers=admin, timeout=2400.0)
    add("17.20", rc0(), empty(), typed="CONFIRM")
    add("17.21", exact(r"^same name$"))
    add("17.22", rc0(), has(r"^account deleted$"), answers=("admin", "admin"), timeout=300.0)
    add("17.23", call(accounts_after_removal), answers=admin)
    add("18.1", rc0(), exact(r"^card 17 is done: the present account is gone$"), answers=admin)
    add("17.25", rc0(), empty(), typed="AGENT_USER")
    add("17.26", rc0(),
        alt(has(r"^agent account is logged in$"), has(r"^STOP: the agent account is not logged in$"),
            "the stand-in agent account has no login session on the runner, so the check prints "
            "its STOP line, which is the card's answer for a logged-out agent account"),
        has(r"^ghrunner +Running"), call(outer_only), answers=admin)
    add("17.27", rc0(), has(r"^/private/var/folders/zz/rehearsal17hash$"),
        has(r"^[1-9]\d* entries owned by the old number$"), has(r"^0 of them are LOOK"), answers=admin)
    add("17.28", rc0(), has(r"^removing [1-9]\d* entries$"), has(r"^removed$"), answers=admin)
    add("17.31", rc0(), exact(r"^old sudo rule file removed$"), answers=("admin",))
    add("17.29", rc0(), exact(r"^find errors: \d+ expected \(a file removed while it ran\), 0 other$", r"^0 TOTAL$"), answers=admin)


def present_uid_check(o: Outcome, c: Ctx) -> str | None:
    want = c.expect.get("present_uid", "")
    got = o.lines[0].strip() if o.lines else ""
    return None if got == want else f"printed {got!r}, the present account's number is {want!r}"


def var_folders_only(o: Outcome, c: Ctx) -> str | None:
    allowed = ("/System/Volumes/Data/private/var/", "/System/Volumes/Data/private/tmp/",
               "/System/Volumes/Data/Library/Caches/")
    other = [ln for ln in o.lines if not ln.startswith(allowed)]
    return None if not other else f"the sweep found files the card does not allow for: {other[:8]!r}"


def outer_only(o: Outcome, c: Ctx) -> str | None:
    c.notes.append("only the layers up to limactl were rehearsed: the commands inside the virtual "
                   "machine need a real one, and a hosted macOS runner cannot start one")
    return None


def counts_equal(o: Outcome, c: Ctx) -> str | None:
    m = re.search(r"in the old account: (\d+), copied: (\d+)", o.out)
    if not m:
        return f"no counts line in {o.lines!r}"
    return None if m.group(1) == m.group(2) and int(m.group(1)) > 0 else (
        f"counts {m.group(1)} and {m.group(2)}, card: equal and above 0")


def accounts_after_removal(o: Outcome, c: Ctx) -> str | None:
    names = sorted(ln.split()[0] for ln in o.lines if re.fullmatch(r"\S+\s+\d+", ln.strip()))
    wanted = sorted([c.admin, c.agent])
    if names != wanted:
        if names == sorted([*wanted, "runner"]):
            c.notes.append("the runner's own account is listed too (it stands where the "
                           "present account's UID is on the owner's Mac)")
        else:
            return f"accounts at or above 500: {names}, card: {wanted}"
    if not any("No such file or directory" in ln for ln in o.lines):
        return "no `No such file or directory` line for the deleted account's home"
    fde = [ln for ln in o.lines if re.fullmatch(r"[^,\s]+,[0-9A-F-]{36}", ln.strip())]
    if not any(ln.startswith(c.admin + ",") for ln in fde):
        c.notes.append("`fdesetup list` does not show the new admin account: the stand-in "
                       "account was made by script and holds no secure token, as in card 2")
    return None


HANDOVER_FOLDERS = ("/opt/homebrew", "/Applications/Xcode.app", "/Applications/Ollama.app",
                    "/Applications/Slack.app", "/Applications/Google Chrome.app",
                    "/Library/Frameworks", "/Users/Shared", "/private/var")


def own_name_and_number(o: Outcome, c: Ctx) -> str | None:
    lines = [ln.strip() for ln in o.lines]
    want = [c.present, c.expect.get("present_uid", "")]
    return None if lines[-2:] == want else (
        f"the last two lines are {lines[-2:]!r}, card: the present account's name and number "
        f"{want!r}")


def stopped(word: str = "STOP") -> Check:
    """The block printed a STOP line and ended with a failure."""

    def check(o: Outcome, c: Ctx) -> str | None:
        if o.rc == 0:
            return "exit status 0: the block did not stop"
        if word not in o.out:
            return f"no {word} line in {o.lines[:3]!r}"
        return None

    return check


def total_of(o: Outcome) -> int | None:
    found = re.search(r"^\s*(\d+) TOTAL$", o.out, re.MULTILINE)
    return int(found.group(1)) if found else None


def nonzero_total(o: Outcome, c: Ctx) -> str | None:
    total = total_of(o)
    return None if total else f"TOTAL line {total!r}, expected a number above 0 here"


def summary_has(o: Outcome, c: Ctx, *folders: str) -> str | None:
    """The per-folder summary has a line for each of these folders and a TOTAL above 0."""
    total = total_of(o)
    if not total:
        return f"TOTAL line {total!r}, card: a number above 0"
    missing = [f for f in folders
               if not re.search(rf"^\s*\d+ {re.escape(f)}$", o.out, re.MULTILINE)]
    return None if not missing else f"no summary line for {missing!r} in {o.lines[:12]!r}"



def small_count(lines: list[str]) -> str | None:
    text = lines[0].strip()
    return None if text.isdigit() and 0 < int(text) <= 30 else f"{text!r} is not a small number"


def fde_format(o: Outcome, c: Ctx) -> str | None:
    ok = bool(o.lines) and all(re.fullmatch(r"[^,\s]+,[0-9A-F-]{36}", ln) for ln in o.lines)
    return None if ok else f"lines {o.lines[:3]!r} are not `name,identifier`"


def card_names(c: Ctx) -> list[str]:
    return re.findall(r"`([^`]+)`", c.good)


def lsof_names(o: Outcome, c: Ctx) -> str | None:
    """lsof cuts a command name at nine characters: a card naming a longer one cannot match."""
    long = [t for t in card_names(c) if re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{9,}", t)]
    return None if not long else (
        f"the card names {long}, but lsof prints at most nine characters of a command name")


def lsof_has_names(o: Outcome, c: Ctx) -> str | None:
    for word in ("postgres", "redis", "ollama"):
        token = next((t for t in card_names(c) if t.startswith(word)), word)
        if not any(ln.startswith(token + " ") for ln in o.lines):
            return f"no line starts with {token!r}"
    return None


def controls_check(o: Outcome, c: Ctx) -> str | None:
    """Card 12 step 4: seven control lines. The installed-hooks line is FAILED on the owner's Mac,
    expected (its path is not the guardrails package's). The managed-settings line is OK there,
    because the guardrails package is installed; the rehearsal's stand-in has no such package, so
    there it may say FAILED, and that is written down rather than failed."""
    rows = [ln for ln in o.lines if re.match(r"^(OK|FAILED) ", ln)]
    ok = [r.startswith("OK") for r in rows]
    if c.phase == "after20":
        return None if ok == [True] * 7 else f"controls {rows}, card (after 20): all OK"
    if len(ok) != 7 or ok[:5] != [True] * 5 or ok[6] is not False:
        return f"controls {rows}, card: six OK and the installed-hooks line FAILED"
    if ok[5] is False:
        c.notes.append("the managed-settings line is FAILED: the stand-in has no guardrails package")
    return None


def listening_check(o: Outcome, c: Ctx) -> str | None:
    lines = o.lines
    if not lines or lines[0].split() != ["COMMAND", "USER", "NAME"]:
        return f"heading {lines[:1]!r}, card: the heading first"
    ports = set()
    for line in lines[1:]:
        cols = line.split()
        if len(cols) != 3 or cols[1] != c.agent or not re.search(r":(5433|6380|11435)$", cols[2]):
            return f"line {line!r} is not the agent account's on 5433, 6380 or 11435"
        ports.add(cols[2].rsplit(":", 1)[1])
    return None if ports == {"5433", "6380", "11435"} else f"ports seen {sorted(ports)}"


def accounts_check(o: Outcome, c: Ctx) -> str | None:
    names = sorted(ln.split()[0] for ln in o.lines)
    card = sorted([c.admin, c.agent])
    if names == card:
        return None
    runner = sorted([c.admin, c.agent, "runner"])
    if names == runner:
        c.notes.append("the runner's own account (UID 501) is listed too: it stands where "
                       "the present account's UID is on the owner's Mac")
        return None
    return f"accounts at or above 500: {names}, card: {card}"
