"""Report what each host's job did, after every host has finished: one block, one row, one verdict.

Also puts the hosts of an apply in waves, so a host that is a hop for others goes last.
See host_fanout.comments.md, blocks 1 and 2.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

USAGE_ERROR = 2
FAILED_EXIT = 1
TIMED_OUT = 124
# The exit status of a host's job whose reply said `health=red`: applied, and unhealthy. It is the job's own
# status, never a host's: the apply step and the step sender end with it too. See host_fanout.comments.md, block 3.
UNHEALTHY_EXIT = 12
LOG_LIMIT = 40000
DETAIL_LIMIT = 200
OK = "ok"
FAILED = "failed"
TIMEOUT = "timeout"
UNHEALTHY = "unhealthy"
NOT_RUN = "not-run"
KEPT_COMMANDS = ("::error::", "::warning::", "::notice::")
PREFIX = re.compile(r"^Host [0-9]+, ")
EXIT_STATUS = re.compile(r"^[0-9]+$")
# A destination, `user@host` or `host`: the group is the host part. No space, one `@` at most.
HOST_PART = re.compile(r"(?:[^@\s]+@)?([A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)")
WAVE_COUNT = 3


@dataclass(frozen=True)
class HostResult:
    number: int
    status: str
    code: int
    started: int
    ended: int
    detail: str

    @property
    def seconds(self) -> int:
        return max(0, self.ended - self.started)


def clean(text: str, limit: int = DETAIL_LIMIT) -> str:
    """Letters, digits, space and `_ . / : ; , ( ) = -` only; anything else becomes a question mark."""
    return re.sub(r"[^A-Za-z0-9 _./:;,()=-]", "?", text)[:limit]


def stem(number: int) -> str:
    """Five digits, so a listing sorts in the hosts list's own order past 99 hosts."""
    return f"{number:05d}"


def read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""


def safe_lines(text: str) -> list[str]:
    """A host's lines with every workflow command but error, warning and notice made inert."""
    lines = [
        "?" + line if line.startswith("::") and not line.startswith(KEPT_COMMANDS) else line
        for line in text.replace("\r", "").split("\n")
    ]
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def first_error(text: str) -> str:
    for line in text.split("\n"):
        if line.startswith("::error::"):
            return PREFIX.sub("", line.removeprefix("::error::"), count=1)
    return ""


def note_of(directory: Path, number: int) -> str:
    """The first line of the note a host's job left beside its log, if it left one."""
    return clean(read_text(directory / f"{stem(number)}.note").split("\n", 1)[0])


def read_result(directory: Path, number: int, text: str) -> HostResult | None:
    """The result of a host's job, or None if it left none.

    The job's exit status is in its .fanout.exit file, whose modification time is when the job ended;
    the .fanout.start file, made empty when the job began, gives when it began.
    """
    exit_file = directory / f"{stem(number)}.fanout.exit"
    if EXIT_STATUS.match(read_text(exit_file).strip()) is None:
        return None
    code = int(read_text(exit_file).strip())
    ended = round(exit_file.stat().st_mtime)
    try:
        started = round((directory / f"{stem(number)}.fanout.start").stat().st_mtime)
    except OSError:
        started = ended
    if code == 0:
        return HostResult(number, OK, 0, started, ended, note_of(directory, number))
    reason = clean(first_error(text)) or f"exit {code}"
    if code == UNHEALTHY_EXIT:
        return HostResult(number, UNHEALTHY, code, started, ended, clean(first_error(text)) or "applied and unhealthy")
    stopped = code == TIMED_OUT or "(exit 124)" in reason
    return HostResult(number, TIMEOUT if stopped else FAILED, code, started, ended, reason)


def collect(
    directory: Path, numbers: Sequence[int], *, serial: bool, order: Sequence[int] | None = None
) -> tuple[list[HostResult], dict[int, str]]:
    """One result for each requested host, in the order asked, and the lines each host printed.

    A host with no readable result is failed, except in a serial run after the first failure, where
    the hosts that were never started are not-run. A serial run applies its hosts in `order` (the
    apply order, the waves), so "after the first failure" is taken in that order, not in numeric order.
    """
    visit = list(numbers) if order is None else list(order)
    by_number: dict[int, HostResult] = {}
    logs: dict[int, str] = {}
    stopped = False
    for number in visit:
        text = read_text(directory / f"{stem(number)}.fanout.log")
        logs[number] = text
        result = read_result(directory, number, text)
        if result is None:
            if serial and stopped:
                result = HostResult(number, NOT_RUN, 0, 0, 0, "not run: an earlier host failed")
            else:
                result = HostResult(number, FAILED, 1, 0, 0, "the host's job left no result")
        by_number[number] = result
        stopped = stopped or result.status not in (OK, NOT_RUN)
    return [by_number[number] for number in numbers], logs


def verdict(requested: Sequence[int], results: Sequence[HostResult]) -> list[int]:
    """The hosts that did not succeed. A requested host with no result counts as failed."""
    reported = {result.number: result for result in results}
    return [number for number in requested if number not in reported or reported[number].status != OK]


def moment(value: int) -> str:
    return datetime.fromtimestamp(value, UTC).strftime("%H:%M:%S")


def label(result: HostResult, ok_label: str) -> str:
    return ok_label if result.status == OK else result.status


def block(result: HostResult, text: str, ok_label: str = OK) -> str:
    """One host's lines as one group: a header, the lines, the end of the group."""
    lines = safe_lines(text[:LOG_LIMIT])
    if len(text) > LOG_LIMIT:
        lines.append("(the rest of this host's lines is not shown)")
    header = f"::group::Host {result.number}: {label(result, ok_label)} in {result.seconds} s"
    return "\n".join([header, *lines, "::endgroup::"]) + "\n"


def table(results: Sequence[HostResult], ok_label: str = OK, waves: Mapping[int, int] | None = None) -> list[str]:
    """One row for each host. Given the waves, a last column says which wave each host was in."""
    head = "| Host | Started (UTC) | Ended (UTC) | Seconds | Result | Detail |"
    rule = "| --- | --- | --- | ---: | --- | --- |"
    if waves is not None:
        head, rule = head + " Wave |", rule + " ---: |"
    rows = [head, rule]
    for result in results:
        shown = result.status != NOT_RUN and result.started > 0
        started = moment(result.started) if shown else "-"
        ended = moment(result.ended) if shown else "-"
        detail = result.detail.replace("|", "?")
        row = f"| {result.number} | {started} | {ended} | {result.seconds} | {label(result, ok_label)} | {detail} |"
        if waves is not None:
            row += f" {waves.get(result.number, '-')} |"
        rows.append(row)
    return rows


def summary_text(
    title: str, results: Sequence[HostResult], bad: Sequence[int], ok_label: str = OK, waves: Mapping[int, int] | None = None
) -> str:
    line = "Every host succeeded." if not bad else "Not every host succeeded: " + ", ".join(str(n) for n in bad) + "."
    return "\n".join([f"### {title}", "", *table(results, ok_label, waves), "", line, ""])


def record_of(requested: Sequence[int], results: Sequence[HostResult], bad: Sequence[int], waves: Mapping[int, int] | None = None) -> str:
    hosts: list[dict[str, object]] = []
    for result in results:
        entry: dict[str, object] = {
            "number": result.number,
            "status": result.status,
            "code": result.code,
            "started": datetime.fromtimestamp(result.started, UTC).isoformat(),
            "ended": datetime.fromtimestamp(result.ended, UTC).isoformat(),
            "seconds": result.seconds,
            "detail": result.detail,
        }
        if waves is not None:
            entry["wave"] = waves.get(result.number)
        hosts.append(entry)
    return json.dumps({"requested": list(requested), "failed": list(bad), "hosts": hosts}, indent=2)


def report(
    directory: Path,
    numbers: Sequence[int],
    *,
    title: str,
    summary: TextIO | None,
    out: TextIO,
    serial: bool = False,
    ok_label: str = OK,
    waves: Mapping[int, int] | None = None,
    order: Sequence[int] | None = None,
) -> int:
    """Print every host's block, then the table; the exit status is 0 only if every host succeeded."""
    results, logs = collect(directory, numbers, serial=serial, order=order)
    bad = verdict(numbers, results)
    out.writelines(block(result, logs[result.number], ok_label) for result in results)
    text = summary_text(title, results, bad, ok_label, waves)
    out.write(f"::group::{title}\n{text}::endgroup::\n")
    out.flush()
    if summary is not None:
        summary.write(text)
        summary.flush()
    (directory / "fanout.json").write_text(record_of(numbers, results, bad, waves) + "\n", encoding="utf-8")
    return FAILED_EXIT if bad else 0


WAVE_MESSAGES: Mapping[str, str] = {
    "destination": "A destination is not of the form user@host.",
    "hop": "{} is set but is not of the form user@host, so the hosts cannot be ordered around it.",
    "second-alone": "ssh_jump2_host is set but ssh_jump_host is empty: a second hop is reached through the first.",
    "no-selection": "No host is selected.",
    "place": "A selected host number is not a place in the hosts list.",
    "host": "Host {} is not of the form user@host, so it cannot be compared with the hops.",
    "file": "The waves file is not made of `number wave` lines.",
    "empty-file": "The waves file is empty or unreadable.",
}


class WaveError(ValueError):
    """The hosts cannot be put in waves: a hop or a host cannot be compared, so nothing is to be run.

    The reason is a short word; the message holds no host name, only a number or a secret's name.
    """

    def __init__(self, reason: str, detail: object = "") -> None:
        super().__init__(WAVE_MESSAGES[reason].format(detail))


def host_part(destination: str) -> str:
    """The host part of `user@host` or `host`, in lower case.

    Raises:
        WaveError: there is no host part to read.
    """
    found = HOST_PART.fullmatch(destination)
    if found is None:
        raise WaveError("destination")
    return found.group(1).lower()


def hop_address(value: str, name: str) -> str | None:
    """The address of a hop, or None when its secret is unset (empty). A set value must be readable.

    Raises:
        WaveError: the value is set and cannot be read.
    """
    if value == "":
        return None
    try:
        return host_part(value)
    except WaveError:
        raise WaveError("hop", name) from None


def assign_waves(hosts: Sequence[str], selected: Sequence[int], jump: str, jump2: str) -> dict[int, int]:
    """The wave of each selected host: 1 unless it is a hop, 2 if it is the second hop, 3 if it is the first.

    `hosts` is the hosts list without its empty lines and `selected` holds places in it, counted from 1.
    A hop is told by its host part after any `user@`, in lower case. Nothing is a hop only when the
    secret of the hop is empty. A host that is both hops is in wave 3.

    Raises:
        WaveError: a set hop cannot be read, a second hop has no first, nothing or a place not in the
            list is selected, or a selected host cannot be read while a hop is set. Never a host is
            left in wave 1 for that.
    """
    first = hop_address(jump, "ssh_jump_host")
    second = hop_address(jump2, "ssh_jump2_host")
    if second is not None and first is None:
        raise WaveError("second-alone")
    if not selected:
        raise WaveError("no-selection")
    waves: dict[int, int] = {}
    for number in selected:
        if not 1 <= number <= len(hosts):
            raise WaveError("place")
        wave = 1
        if first is not None:
            try:
                address = host_part(hosts[number - 1])
            except WaveError:
                raise WaveError("host", number) from None
            if second is not None and address == second:
                wave = 2
            if address == first:
                wave = 3
        waves[number] = wave
    return waves


def wave_counts(waves: Mapping[int, int]) -> list[str]:
    """One line for each wave that holds a host, by count only: a host name is a secret."""
    lines: list[str] = []
    for wave in range(1, WAVE_COUNT + 1):
        count = sum(1 for number in waves if waves[number] == wave)
        if count:
            lines.append(f"wave {wave}: {count} host" + ("" if count == 1 else "s"))
    return lines


def waves_text(waves: Mapping[int, int]) -> str:
    """The waves as lines of `number wave`, in host order."""
    return "".join(f"{number} {waves[number]}\n" for number in sorted(waves))


def read_waves(path: Path) -> dict[int, int]:
    """The waves a `waves` run wrote.

    Raises:
        WaveError: the file is unreadable, empty, or holds anything but `number wave` lines.
    """
    waves: dict[int, int] = {}
    for line in read_text(path).split("\n"):
        if line == "":
            continue
        words = line.split(" ")
        if len(words) != 2 or not all(EXIT_STATUS.match(word) for word in words) or not 1 <= int(words[1]) <= WAVE_COUNT:
            raise WaveError("file")
        waves[int(words[0])] = int(words[1])
    if not waves:
        raise WaveError("empty-file")
    return waves


class HostNumbersError(ValueError):
    """The host numbers are not one or more positive integers, ascending, with no repeat."""


def parse_numbers(text: str) -> list[int]:
    numbers = [int(word) for word in text.split()]
    if not numbers or any(number < 1 for number in numbers) or numbers != sorted(set(numbers)):
        raise HostNumbersError
    return numbers


def waves_command(out_file: Path, environ: Mapping[str, str], out: TextIO) -> int:
    """Put the selected hosts in waves, from HOSTS, APPLY_HOSTS, JUMP_HOST and JUMP2_HOST of the environment.

    Writes the waves to out_file and one line a wave, by count, to out. A refusal prints one error line
    that holds no host name and writes nothing.
    """
    hosts = [line for line in environ.get("HOSTS", "").split("\n") if line]
    try:
        waves = assign_waves(hosts, parse_numbers(environ.get("APPLY_HOSTS", "")), environ.get("JUMP_HOST", ""), environ.get("JUMP2_HOST", ""))
    except HostNumbersError:
        print("::error::The hosts to apply must be one or more positive integers, ascending, with no repeat.", file=sys.stderr)
        return USAGE_ERROR
    except WaveError as error:
        print(f"::error::{error}", file=sys.stderr)
        return USAGE_ERROR
    out_file.write_text(waves_text(waves), encoding="utf-8")
    out.write("".join(line + "\n" for line in wave_counts(waves)))
    out.flush()
    return 0


def read_order(path: Path) -> list[int]:
    """The host numbers an `order` run wrote, one a line, in apply order. Raises ValueError if a line is not a number."""
    return [int(line) for line in read_text(path).split("\n") if line != ""]


def apply_order(waves: Mapping[int, int]) -> list[int]:
    """The selected hosts in the order they are applied one at a time: wave by wave, and in host order within a wave."""
    return sorted(waves, key=lambda number: (waves[number], number))


def order_command(waves_file: Path, out_file: Path) -> int:
    """Write the host numbers of a waves file, one a line, in apply order; a refusal prints one error line and writes nothing."""
    try:
        waves = read_waves(waves_file)
    except WaveError as error:
        print(f"::error::{error}", file=sys.stderr)
        return USAGE_ERROR
    out_file.write_text("".join(f"{number}\n" for number in apply_order(waves)), encoding="utf-8")
    return 0


def any_unhealthy(directory: Path) -> bool:
    """Whether any host's job in the directory ended with the unhealthy status, or left the mark of a reply that said red.

    The mark is an empty `.fanout.red` file the apply job writes when a reply was well formed and said `health=red`,
    whatever its exit status and verdict, so a reply the job refused still stops the waves after it.
    """
    if any(directory.glob("*.fanout.red")):
        return True
    return any(read_text(path).strip() == str(UNHEALTHY_EXIT) for path in directory.glob("*.fanout.exit"))


def unhealthy_command(directory: Path) -> int:
    """Say `unhealthy=yes` or `unhealthy=no` and exit 0; a usage error, and nothing said, when the directory is not one.

    The caller acts on the words and on the exit status together: a crash of the script says neither word.
    """
    if not directory.is_dir():
        print("::error::The directory of the host jobs does not exist.", file=sys.stderr)
        return USAGE_ERROR
    print("unhealthy=yes" if any_unhealthy(directory) else "unhealthy=no")
    return 0


HELD_MESSAGE = "not started: a host of an earlier wave answered health red, so no later wave starts."


def hold_command(directory: Path, waves_file: Path, wave: int) -> int:
    """Leave a failed result for every host of `wave`, so that a wave that is not started is reported, never missing.

    The log is one fixed error line and the status is 1. Nothing of any host is read or printed.
    """
    if not directory.is_dir() or not 1 <= wave <= WAVE_COUNT:
        print("::error::The directory of the host jobs or the wave is not one.", file=sys.stderr)
        return USAGE_ERROR
    try:
        waves = read_waves(waves_file)
    except WaveError as error:
        print(f"::error::{error}", file=sys.stderr)
        return USAGE_ERROR
    for number in sorted(number for number, held in waves.items() if held == wave):
        (directory / f"{stem(number)}.fanout.log").write_text(f"::error::Host {number}, {HELD_MESSAGE}\n", encoding="utf-8")
        (directory / f"{stem(number)}.fanout.exit").write_text(f"{FAILED_EXIT}\n", encoding="utf-8")
    return 0


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report the jobs of the hosts, after all have finished, put them in waves, or hold a wave.")
    parser.add_argument("action", choices=["report", "waves", "order", "unhealthy", "hold"])
    parser.add_argument("--wave", type=int)
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--numbers")
    parser.add_argument("--title", default="Hosts")
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--serial", action="store_true")
    parser.add_argument("--ok-label", default=OK)
    parser.add_argument("--waves", type=Path)
    parser.add_argument("--order", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.action == "waves":
        if args.out is None:
            parser.error("waves needs --out")
        return waves_command(args.out, os.environ if environ is None else environ, sys.stdout)
    if args.action == "order":
        if args.waves is None or args.out is None:
            parser.error("order needs --waves and --out")
        return order_command(args.waves, args.out)
    if args.action == "unhealthy":
        if args.dir is None:
            parser.error("unhealthy needs --dir")
        return unhealthy_command(args.dir)
    if args.action == "hold":
        if args.dir is None or args.waves is None or args.wave is None:
            parser.error("hold needs --dir, --waves and --wave")
        return hold_command(args.dir, args.waves, args.wave)
    if args.dir is None or args.numbers is None:
        parser.error("report needs --dir and --numbers")
    try:
        numbers = parse_numbers(args.numbers)
    except ValueError:
        print("::error::The host numbers must be one or more positive integers, ascending, with no repeat.", file=sys.stderr)
        return USAGE_ERROR
    waves: dict[int, int] | None = None
    if args.waves is not None:
        try:
            waves = read_waves(args.waves)
        except WaveError as error:
            print(f"::error::{error}", file=sys.stderr)
            return USAGE_ERROR
    order: list[int] | None = None
    if args.order is not None:
        try:
            order = read_order(args.order)
        except (OSError, ValueError):
            print("::error::The apply order is not made of the host numbers.", file=sys.stderr)
            return USAGE_ERROR
        if sorted(order) != sorted(numbers):
            print("::error::The apply order does not hold the hosts to report.", file=sys.stderr)
            return USAGE_ERROR
    with (args.summary or Path(os.devnull)).open("a", encoding="utf-8") as summary:
        return report(
            args.dir, numbers, title=args.title, summary=summary, out=sys.stdout, serial=args.serial,
            ok_label=clean(args.ok_label, 20), waves=waves, order=order,
        )


if __name__ == "__main__":
    sys.exit(main())
