#!/usr/bin/env python3
"""The ledger: what reached each default branch, against what the delivery route produces.

A detective control. It reads GitHub, which the actors it checks cannot rewrite, and reports
every exception; it judges nothing about intent. `ledger_read.py` reads, `ledger_rules.py`
judges what was read (pure), and this module wires them to the command line and writes the
report. `tools/ledger.md` states what it sees and what it cannot. Exit 0 means no exception and
nothing unreadable, 1 means at least one record (the red run is the signal), 2 means the call
itself was wrong.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from ledger_http import Api, HttpApi
from ledger_model import (
    ApiError,
    BotMerge,
    Config,
    ConfigError,
    Exc,
    Kind,
    RepoReport,
    clean,
    refuse,
)
from ledger_read import Reader
from ledger_rules import judge_repo, short, stamp

REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
WORKFLOW_RE = re.compile(r"^[A-Za-z0-9._-]+\.ya?ml$")
ENVIRONMENT_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}$")
MAX_WINDOW_HOURS = 24 * 31
DEFAULT_LOOKBACK_HOURS = 240.0
MAX_RUN_LOOKBACK_HOURS = 24 * 90
COUNTED = ("commits", "pull_requests", "deployments", "checks_not_required", "owner_acts")


@dataclass(frozen=True)
class Report:
    generated_at: str
    since: str
    window_hours: float
    repos: tuple[RepoReport, ...]

    def exceptions(self) -> list[Exc]:
        return [e for r in self.repos for e in r.exceptions]

    def total(self, counted: str) -> int:
        return sum(getattr(r, counted) for r in self.repos)


# --- configuration -----------------------------------------------------------------------


def words(text: str) -> list[str]:
    return [part for part in re.split(r"[,\s]+", text) if part]


def ids(text: str, what: str) -> frozenset[int]:
    if not all(part.isdigit() for part in words(text)):
        refuse(f"{what} must be numeric user ids")
    return frozenset(int(part) for part in words(text))


def repo_map(
    text: str, repos: list[str], what: str, valid: re.Pattern[str]
) -> dict[str, tuple[str, ...]]:
    """A JSON object of listed repository to a list of names that are valid for `valid`."""
    try:
        decoded: object = json.loads(text or "{}")
    except ValueError:
        refuse(f"{what} is not JSON")
    if not isinstance(decoded, dict):
        refuse(f"{what} must be a JSON object of repository to a list of names")
    for repo, names in decoded.items():
        if repo not in repos or not isinstance(names, list):
            refuse(f"{what} has an entry that is not a listed repository with a list of names")
        if not all(isinstance(n, str) and valid.match(n) for n in names):
            refuse(f"{what} has a name that is not valid")
    return {repo: tuple(names) for repo, names in decoded.items()}


def parse_config(raw: Mapping[str, str]) -> Config:
    """The command line's strings, checked. Anything malformed is a refusal, never a default."""
    repos = words(raw["repos"])
    if not repos or not all(REPO_RE.match(n) for n in repos):
        refuse("a repository is missing or not in owner/name form")
    try:
        hours = float(raw["window_hours"])
    except ValueError:
        refuse("the window is not a number of hours")
    if not 0 < hours <= MAX_WINDOW_HOURS:
        refuse(f"the window must be more than 0 and at most {MAX_WINDOW_HOURS} hours")
    try:
        lookback = float(raw["run_lookback_hours"] or max(DEFAULT_LOOKBACK_HOURS, hours))
    except ValueError:
        refuse("the run lookback is not a number of hours")
    if not hours <= lookback <= MAX_RUN_LOOKBACK_HOURS:
        refuse(
            "the run lookback must be at least the window and at most "
            f"{MAX_RUN_LOOKBACK_HOURS} hours"
        )
    if (
        not raw["reviewer_login"]
        or not raw["reviewer_id"].isdigit()
        or int(raw["reviewer_id"]) <= 0
    ):
        refuse("the reviewer bot needs a login and a numeric user id")
    return Config(
        tuple(repos),
        hours,
        frozenset(n.casefold() for n in words(raw["allowed_mergers"])),
        ids(raw["allowed_merger_ids"], "the allowed merger ids"),
        raw["reviewer_login"],
        int(raw["reviewer_id"]),
        frozenset(n.casefold() for n in words(raw["owners"])),
        ids(raw["owner_ids"], "the owner ids"),
        repo_map(raw["deploy_workflows"], repos, "the deploy workflows", WORKFLOW_RE),
        repo_map(raw["gated_environments"], repos, "the gated environments", ENVIRONMENT_RE),
        lookback,
        bot_merge=bot_merge_from(raw.get("unreviewed_bot_merges", ""), tuple(repos)),
    )


BOT_KEYS = ("app", "app-id", "repo", "head-prefix", "paths")
BOT_LOGIN_RE = re.compile(r"^[A-Za-z0-9-]+\[bot\]$")
BOT_PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*/?$")


def bot_merge_from(text: str, repos: tuple[str, ...]) -> BotMerge | None:
    """The unreviewed-merge exemption, or None for empty input (today's rules). Otherwise a JSON
    object with exactly the keys in BOT_KEYS; anything else is a refusal, never a default."""
    if not text.strip():
        return None
    try:
        decoded: object = json.loads(text)
    except ValueError:
        refuse("the unreviewed bot merges input is not JSON")
    if not isinstance(decoded, dict) or sorted(decoded) != sorted(BOT_KEYS):
        refuse(
            f"the unreviewed bot merges input must be a JSON object with exactly the keys {', '.join(BOT_KEYS)}"
        )
    app, app_id, repo, prefix, paths = (decoded[key] for key in BOT_KEYS)
    if not isinstance(app, str) or not BOT_LOGIN_RE.match(app):
        refuse("the unreviewed bot merges app must be an App login ending in [bot]")
    if not isinstance(app_id, int) or isinstance(app_id, bool) or app_id <= 0:
        refuse("the unreviewed bot merges app-id must be a positive numeric user id")
    if repo not in repos:
        refuse("the unreviewed bot merges repo must be one of the repositories read")
    if not isinstance(prefix, str) or not BOT_PATH_RE.match(prefix.rstrip("/")) or ".." in prefix:
        refuse("the unreviewed bot merges head-prefix is not a valid branch name prefix")
    if not isinstance(paths, list) or not paths:
        refuse("the unreviewed bot merges paths must be a non-empty list")
    for path in paths:
        if not isinstance(path, str) or not BOT_PATH_RE.match(path) or ".." in path:
            refuse("a path in the unreviewed bot merges paths is not a valid relative path")
    return BotMerge(app, app_id, repo, prefix, tuple(paths))


# --- the audit and its report ------------------------------------------------------------


def audit_all(api: Api, cfg: Config, now: datetime) -> Report:
    reader = Reader(api, cfg, now)
    repos = tuple(judge_repo(reader.read(repo), cfg) for repo in cfg.repos)
    return Report(
        stamp(now), stamp(now - timedelta(hours=cfg.window_hours)), cfg.window_hours, repos
    )


def counts(report: Report) -> str:
    return (
        f"{report.total('commits')} commits, {report.total('pull_requests')} pull requests, "
        f"{report.total('deployments')} deployments across {len(report.repos)} repos"
    )


def owner_sentence(report: Report) -> str:
    """The owner's own acts, counted on the first line so that each is seen at a glance. Empty
    when there are none."""
    count = report.total("owner_acts")
    if not count:
        return ""
    if count == 1:
        return " 1 change by your own account: check it was yours."
    return f" {count} changes by your own account: check they were yours."


def clean_line(report: Report) -> str:
    return f"No exceptions in {counts(report)}." + owner_sentence(report)


def cell(text: str) -> str:
    return clean(text, 260).replace("|", "\\|").replace("`", "'")


def render_markdown(report: Report) -> str:
    """The job summary: the exceptions (or the plain clean line), then what each repository
    contributed, so a repository that quietly returned nothing is visible."""
    found = report.exceptions()
    lines = ["## Ledger", "", clean_line(report)]
    if found:
        unread = sum(1 for e in found if e.kind == Kind.UNREADABLE)
        lines[2] = (
            f"{len(found)} exception(s), {unread} of them unreadable, in {counts(report)}."
            + owner_sentence(report)
        )
        lines += [
            "",
            "| Repo | Kind | Subject | Who | When | Description |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for e in found:
            label = f"#{e.pr}" if e.pr is not None else f"`{short(e.sha)}`" if e.sha else "repo"
            lines.append(
                f"| {cell(e.repo)} | {e.kind} | [{label}]({e.url}) | `{cell(e.who)}` "
                f"| {cell(e.when)} | {cell(e.description)} |"
            )
    lines += [
        "",
        f"Window: since {report.since} ({report.window_hours:g} hours), read at {report.generated_at}.",
        "",
    ]
    lines += [
        "| Repo | Default branch | Activity entries | Commits | Pull requests | Checks not required | Deployments | Owner acts | Exceptions |"
    ]
    lines += ["| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in report.repos:
        lines.append(
            f"| {cell(r.repo)} | {cell(r.default_branch or 'unknown')} | {r.activity_entries} | {r.commits} "
            f"| {r.pull_requests} | {r.checks_not_required} | {r.deployments} | {r.owner_acts} "
            f"| {len(r.exceptions)} |"
        )
    notes = [f"- {cell(r.repo)}: {cell(note)}" for r in report.repos for note in r.notes]
    return "\n".join(lines + (["", "Notes:", "", *notes] if notes else [])) + "\n"


def report_json(report: Report) -> dict[str, object]:
    totals = {"repos": len(report.repos), **{k: report.total(k) for k in COUNTED}}
    return {
        "generated_at": report.generated_at,
        "since": report.since,
        "window_hours": report.window_hours,
        "totals": {**totals, "exceptions": len(report.exceptions())},
        "repos": [{**asdict(r), "exceptions": len(r.exceptions)} for r in report.repos],
        "exceptions": [asdict(e) for e in report.exceptions()],
    }


# --- the command line --------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="read each repository and write the report")
    for flag in ("--repos", "--reviewer-login", "--reviewer-id", "--json-out"):
        audit.add_argument(flag, required=True)
    for flag, default in (
        ("--window-hours", "26"),
        ("--run-lookback-hours", ""),
        ("--deploy-workflows", "{}"),
        ("--gated-environments", "{}"),
        ("--unreviewed-bot-merges", ""),
    ):
        audit.add_argument(flag, default=default)
    for flag in (
        "--allowed-mergers",
        "--allowed-merger-ids",
        "--owners",
        "--owner-ids",
        "--summary-out",
    ):
        audit.add_argument(flag, default="")
    return parser


def run_audit(args: argparse.Namespace, api: Api | None = None, now: datetime | None = None) -> int:
    cfg = parse_config(vars(args))
    if api is None:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            refuse("no GH_TOKEN or GITHUB_TOKEN in the environment")
        api = HttpApi(token)
    report = audit_all(api, cfg, now or datetime.now(UTC))
    with open(args.json_out, "w", encoding="utf-8") as handle:
        json.dump(report_json(report), handle, indent=2)
    if args.summary_out:
        with open(args.summary_out, "a", encoding="utf-8") as handle:
            handle.write(render_markdown(report))
    found = report.exceptions()
    print(f"{len(found)} exception(s):" if found else clean_line(report))
    if found and owner_sentence(report):
        print(owner_sentence(report).strip())
    for e in found:
        print(f"  {e.repo} {e.kind} {short(e.sha) if e.sha else '-'} {e.who}: {e.description}")
    return 1 if found else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run_audit(args)
    except (ConfigError, ApiError, OSError, ValueError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
