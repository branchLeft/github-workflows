"""Report what each host's job did, after every host has finished: one block, one row, one verdict.

See host_fanout.comments.md, block 1.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

USAGE_ERROR = 2
FAILED_EXIT = 1
TIMED_OUT = 124
LOG_LIMIT = 40000
DETAIL_LIMIT = 200
OK = "ok"
FAILED = "failed"
TIMEOUT = "timeout"
NOT_RUN = "not-run"
KEPT_COMMANDS = ("::error::", "::warning::", "::notice::")
PREFIX = re.compile(r"^Host [0-9]+, ")
EXIT_STATUS = re.compile(r"^[0-9]+$")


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
    stopped = code == TIMED_OUT or "(exit 124)" in reason
    return HostResult(number, TIMEOUT if stopped else FAILED, code, started, ended, reason)


def collect(directory: Path, numbers: Sequence[int], *, serial: bool) -> tuple[list[HostResult], dict[int, str]]:
    """One result for each requested host, in order, and the lines each host printed.

    A host with no readable result is failed, except in a serial run after the first failure, where
    the hosts that were never started are not-run.
    """
    results: list[HostResult] = []
    logs: dict[int, str] = {}
    stopped = False
    for number in numbers:
        text = read_text(directory / f"{stem(number)}.fanout.log")
        logs[number] = text
        result = read_result(directory, number, text)
        if result is None:
            if serial and stopped:
                result = HostResult(number, NOT_RUN, 0, 0, 0, "not run: an earlier host failed")
            else:
                result = HostResult(number, FAILED, 1, 0, 0, "the host's job left no result")
        results.append(result)
        stopped = stopped or result.status not in (OK, NOT_RUN)
    return results, logs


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


def table(results: Sequence[HostResult], ok_label: str = OK) -> list[str]:
    rows = [
        "| Host | Started (UTC) | Ended (UTC) | Seconds | Result | Detail |",
        "| --- | --- | --- | ---: | --- | --- |",
    ]
    for result in results:
        shown = result.status != NOT_RUN and result.started > 0
        started = moment(result.started) if shown else "-"
        ended = moment(result.ended) if shown else "-"
        detail = result.detail.replace("|", "?")
        rows.append(f"| {result.number} | {started} | {ended} | {result.seconds} | {label(result, ok_label)} | {detail} |")
    return rows


def summary_text(title: str, results: Sequence[HostResult], bad: Sequence[int], ok_label: str = OK) -> str:
    line = "Every host succeeded." if not bad else "Not every host succeeded: " + ", ".join(str(n) for n in bad) + "."
    return "\n".join([f"### {title}", "", *table(results, ok_label), "", line, ""])


def record_of(requested: Sequence[int], results: Sequence[HostResult], bad: Sequence[int]) -> str:
    return json.dumps(
        {
            "requested": list(requested),
            "failed": list(bad),
            "hosts": [
                {
                    "number": result.number,
                    "status": result.status,
                    "code": result.code,
                    "started": datetime.fromtimestamp(result.started, UTC).isoformat(),
                    "ended": datetime.fromtimestamp(result.ended, UTC).isoformat(),
                    "seconds": result.seconds,
                    "detail": result.detail,
                }
                for result in results
            ],
        },
        indent=2,
    )


def report(
    directory: Path,
    numbers: Sequence[int],
    *,
    title: str,
    summary: TextIO | None,
    out: TextIO,
    serial: bool = False,
    ok_label: str = OK,
) -> int:
    """Print every host's block, then the table; the exit status is 0 only if every host succeeded."""
    results, logs = collect(directory, numbers, serial=serial)
    bad = verdict(numbers, results)
    out.writelines(block(result, logs[result.number], ok_label) for result in results)
    text = summary_text(title, results, bad, ok_label)
    out.write(f"::group::{title}\n{text}::endgroup::\n")
    out.flush()
    if summary is not None:
        summary.write(text)
        summary.flush()
    (directory / "fanout.json").write_text(record_of(numbers, results, bad) + "\n", encoding="utf-8")
    return FAILED_EXIT if bad else 0


class HostNumbersError(ValueError):
    """The host numbers are not one or more positive integers, ascending, with no repeat."""


def parse_numbers(text: str) -> list[int]:
    numbers = [int(word) for word in text.split()]
    if not numbers or any(number < 1 for number in numbers) or numbers != sorted(set(numbers)):
        raise HostNumbersError
    return numbers


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report the jobs of the hosts, after all have finished.")
    parser.add_argument("action", choices=["report"])
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--numbers", required=True)
    parser.add_argument("--title", default="Hosts")
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--serial", action="store_true")
    parser.add_argument("--ok-label", default=OK)
    args = parser.parse_args(argv)
    try:
        numbers = parse_numbers(args.numbers)
    except ValueError:
        print("::error::The host numbers must be one or more positive integers, ascending, with no repeat.", file=sys.stderr)
        return USAGE_ERROR
    with (args.summary or Path(os.devnull)).open("a", encoding="utf-8") as summary:
        return report(args.dir, numbers, title=args.title, summary=summary, out=sys.stdout, serial=args.serial, ok_label=clean(args.ok_label, 20))


if __name__ == "__main__":
    sys.exit(main())
