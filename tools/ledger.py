#!/usr/bin/env python3
"""The ledger: what reached each default branch, against what the delivery route produces.

A detective control. It reads GitHub, which the actors it checks cannot rewrite,
and reports every exception: a commit with no pull request, a merge without a
qualifying approval at its final head, a merge by an account outside the allowed
list, a merge with a red check, a deployment approved by an account outside the
allowed list, and anything it could not read. It judges nothing about intent: a
human decides what each record means.

The rules are pure functions over fetched JSON; `HttpApi` is the only code that
touches the network. `tools/ledger.md` states what it sees and what it cannot.
Exit 0 means no exception and nothing unreadable, 1 means at least one record,
2 means the call itself was wrong.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import IO, NoReturn, Protocol, cast

API = "https://api.github.com"
# A workflow opens issues only in the workspace repo (standard CI-15), through a
# credential scoped to it. The target is deliberately not an input.
ISSUE_REPO = "branchLeft/workspace"

KIND_NO_PR = "no-pull-request"
KIND_UNAPPROVED = "unapproved-merge"
KIND_MERGER = "unexpected-merger"
KIND_RED = "red-at-merge"
KIND_DEPLOY = "deployment-by-unexpected-actor"
KIND_UNREADABLE = "unreadable"
KINDS = (KIND_NO_PR, KIND_UNAPPROVED, KIND_MERGER, KIND_RED, KIND_DEPLOY, KIND_UNREADABLE)

# A check run or status that ended in one of these is red. Neutral, skipped, stale and
# success are not. A run that has not completed has no conclusion and is not red.
RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})
RED_STATES = frozenset({"failure", "error"})
# A review that changes where a reviewer stands. A comment does not.
DECISIVE_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
# Deployment status states that only appear once the gate has let the job start.
STARTED_STATES = frozenset({"in_progress", "success", "inactive"})
# Environment protection rules whose approver the approvals endpoint lists. Any other
# rule type is read as one whose approver is hidden.
LISTED_RULES = frozenset({"required_reviewers", "branch_policy", "wait_timer"})

REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
WORKFLOW_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.ya?ml$")
RUN_PATH_RE = re.compile(r"/actions/runs/(\d+)(?:/|$)")
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_PAGES = 60
SHORT = 7
MAX_WINDOW_HOURS = 24 * 31
SHOWN_RED = 5


class ApiError(Exception):
    """A read that failed or answered something this tool cannot read. Never a pass."""


class ConfigError(Exception):
    """The call was wrong: a missing token, a malformed input."""


def unreadable(message: str) -> NoReturn:
    raise ApiError(message)


def refuse(message: str) -> NoReturn:
    raise ConfigError(message)


# --- the network ------------------------------------------------------------------


class Api(Protocol):
    def get(self, path: str) -> object: ...

    def pages(self, path: str, key: str | None = None) -> list[object]: ...

    def send(self, method: str, path: str, body: dict[str, object]) -> object: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused, never followed: urllib would resend the Authorization
    header to whatever host the redirect names. It surfaces as an HTTPError."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


class HttpApi:
    """GitHub REST over urllib. Any failure is an ApiError, a redirect included, and the
    token is neither printed nor sent to any URL outside the base."""

    def __init__(
        self,
        token: str,
        base: str = API,
        timeout: float = 30.0,
        retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._base = base.rstrip("/")
        self._timeout = timeout
        self._retries = retries
        self._sleep = sleep

    def _request(self, method: str, url: str, body: dict[str, object] | None) -> tuple[object, str]:
        if not url.startswith(self._base + "/"):
            unreadable("refused a URL outside the API base")
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + self._token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        label = method + " " + url[len(self._base) :].split("?", 1)[0]
        for attempt in range(self._retries + 1):
            request = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
            try:
                with _OPENER.open(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8")
                    link = str(response.headers.get("Link", ""))
                    parsed: object = json.loads(raw) if raw.strip() else None
                    return parsed, link
            except urllib.error.HTTPError as error:
                error.close()
                if error.code >= 500 and attempt < self._retries:
                    self._sleep(2.0 * (attempt + 1))
                    continue
                unreadable(f"{label} answered HTTP {error.code}")
            except ValueError:
                unreadable(f"{label} answered something that is not JSON")
            except OSError as error:
                if attempt < self._retries:
                    self._sleep(2.0 * (attempt + 1))
                    continue
                unreadable(f"{label} could not be read ({type(error).__name__})")
        unreadable(f"{label} could not be read")

    def get(self, path: str) -> object:
        parsed, _ = self._request("GET", self._base + path, None)
        return parsed

    def pages(self, path: str, key: str | None = None) -> list[object]:
        """Every item of a paginated list. `key` names the list inside an object answer
        (for example `check_runs`); without it the answer itself is the list."""
        url = self._base + path
        items: list[object] = []
        where = path.split("?", 1)[0]
        for _ in range(MAX_PAGES):
            parsed, link = self._request("GET", url, None)
            if key is None:
                page = as_list(parsed)
            else:
                holder = as_obj(parsed)
                page = as_list(holder.get(key)) if holder is not None else None
            if page is None:
                unreadable(f"{where} answered a shape this tool cannot read")
            items.extend(page)
            match = LINK_NEXT_RE.search(link)
            if match is None:
                return items
            url = match.group(1)
        unreadable(f"{where} has more pages than this tool will read")

    def send(self, method: str, path: str, body: dict[str, object]) -> object:
        parsed, _ = self._request(method, self._base + path, body)
        return parsed


# --- reading JSON without trusting it ----------------------------------------------


def as_obj(value: object) -> dict[str, object] | None:
    return cast("dict[str, object]", value) if isinstance(value, dict) else None


def as_list(value: object) -> list[object] | None:
    return value if isinstance(value, list) else None


def text_of(blob: dict[str, object] | None, key: str) -> str | None:
    if blob is None:
        return None
    value = blob.get(key)
    return value if isinstance(value, str) else None


def int_of(blob: dict[str, object] | None, key: str) -> int | None:
    if blob is None:
        return None
    value = blob.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def short(sha: str) -> str:
    return sha[:SHORT]


def clean(text: str, limit: int = 160) -> str:
    """One line, printable, bounded. Free text from GitHub never reaches a record raw."""
    flat = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


@dataclass(frozen=True)
class Actor:
    login: str
    id: int
    type: str


def read_actor(value: object) -> Actor | None:
    blob = as_obj(value)
    login, ident, kind = text_of(blob, "login"), int_of(blob, "id"), text_of(blob, "type")
    if login is None or ident is None or kind is None:
        return None
    return Actor(login, ident, kind)


@dataclass(frozen=True)
class Commit:
    sha: str
    url: str
    date: str
    author: str | None
    committer: str | None
    verified: bool | None


def read_commit(value: object) -> Commit:
    blob = as_obj(value)
    sha, url = text_of(blob, "sha"), text_of(blob, "html_url")
    inner = as_obj(blob.get("commit")) if blob is not None else None
    date = text_of(as_obj(inner.get("committer")) if inner is not None else None, "date")
    if blob is None or sha is None or url is None or date is None:
        unreadable("a commit in the list has no sha, url or date")
    verification = as_obj(inner.get("verification")) if inner is not None else None
    verified_raw = verification.get("verified") if verification is not None else None
    verified = verified_raw if isinstance(verified_raw, bool) else None
    author = text_of(as_obj(blob.get("author")), "login")
    committer = text_of(as_obj(blob.get("committer")), "login")
    return Commit(sha, url, date, author, committer, verified)


@dataclass(frozen=True)
class Pull:
    number: int
    url: str
    head_sha: str
    merged_at: str
    merged_by: Actor | None


@dataclass(frozen=True)
class Review:
    user: Actor | None
    state: str
    commit_id: str | None


def read_review(value: object) -> Review:
    blob = as_obj(value)
    state = text_of(blob, "state")
    if blob is None or state is None:
        unreadable("a review has no state")
    return Review(read_actor(blob.get("user")), state, text_of(blob, "commit_id"))


@dataclass(frozen=True)
class Run:
    id: int
    url: str
    head_sha: str
    created_at: str
    workflow: str
    actor: str


def read_run(value: object, workflow: str) -> Run:
    blob = as_obj(value)
    ident, url = int_of(blob, "id"), text_of(blob, "html_url")
    sha, created = text_of(blob, "head_sha"), text_of(blob, "created_at")
    if blob is None or ident is None or url is None or sha is None or created is None:
        unreadable("a workflow run has no id, url, commit or time")
    who = as_obj(blob.get("triggering_actor")) or as_obj(blob.get("actor"))
    return Run(ident, url, sha, created, workflow, text_of(who, "login") or "unknown")


def read_pull(blob: object, number: int) -> Pull:
    pull = as_obj(blob)
    head = as_obj(pull.get("head")) if pull is not None else None
    sha, url = text_of(head, "sha"), text_of(pull, "html_url")
    if pull is None or sha is None or url is None or int_of(pull, "number") != number:
        unreadable(f"pull request #{number} answered a shape this tool cannot read")
    merged_at = text_of(pull, "merged_at")
    if merged_at is None:
        unreadable(f"pull request #{number} has no merge time")
    return Pull(number, url, sha, merged_at, read_actor(pull.get("merged_by")))


def merged_into(blob: object, branch: str) -> int | None:
    """The number of a merged pull request into `branch`, from an associated-pull list entry.
    An open or closed-unmerged pull request, or one into another branch, is not a route."""
    entry = as_obj(blob)
    number = int_of(entry, "number")
    if entry is None or number is None:
        unreadable("an associated pull request has no number")
    base = as_obj(entry.get("base"))
    if text_of(entry, "merged_at") is None or text_of(base, "ref") != branch:
        return None
    return number


# --- configuration -----------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    repos: tuple[str, ...]
    window_hours: float
    allowed_mergers: frozenset[str]
    merger_bot_ids: frozenset[int]
    reviewer_login: str
    reviewer_id: int
    owners: frozenset[str]
    deploy_workflows: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def approver_logins(self) -> frozenset[str]:
        return self.allowed_mergers | self.owners | {self.reviewer_login.casefold()}


def split_list(text: str) -> list[str]:
    return [part for part in re.split(r"[,\s]+", text) if part]


def parse_deploy_workflows(text: str, repos: Sequence[str]) -> dict[str, tuple[str, ...]]:
    try:
        decoded: object = json.loads(text or "{}")
    except ValueError:
        refuse("the deploy workflows are not JSON")
    mapping = as_obj(decoded)
    if mapping is None:
        refuse("the deploy workflows must be a JSON object of repository to file names")
    deploy: dict[str, tuple[str, ...]] = {}
    for repo, files in mapping.items():
        names = as_list(files)
        if repo not in repos or names is None:
            refuse("a deploy workflow entry is not a listed repository with a list of files")
        for entry in names:
            if not isinstance(entry, str) or not WORKFLOW_FILE_RE.match(entry):
                refuse("a deploy workflow is not a workflow file name")
        deploy[repo] = tuple(cast("list[str]", names))
    return deploy


def parse_config(
    repos: str,
    window_hours: str,
    allowed_mergers: str,
    merger_bot_ids: str,
    reviewer_login: str,
    reviewer_id: str,
    owners: str,
    deploy_workflows: str,
) -> Config:
    repo_list = split_list(repos)
    if not repo_list:
        refuse("no repository was given")
    if not all(REPO_RE.match(name) for name in repo_list):
        refuse("a repository is not in owner/name form")
    try:
        hours = float(window_hours)
    except ValueError:
        refuse("the window is not a number of hours")
    if not 0 < hours <= MAX_WINDOW_HOURS:
        refuse(f"the window must be more than 0 and at most {MAX_WINDOW_HOURS} hours")
    bot_ids = split_list(merger_bot_ids)
    if not all(part.isdigit() for part in bot_ids):
        refuse("a merger bot id is not a number")
    if not reviewer_login or not reviewer_id.isdigit() or int(reviewer_id) <= 0:
        refuse("the reviewer bot needs a login and a numeric user id")
    return Config(
        repos=tuple(repo_list),
        window_hours=hours,
        allowed_mergers=frozenset(n.casefold() for n in split_list(allowed_mergers)),
        merger_bot_ids=frozenset(int(i) for i in bot_ids),
        reviewer_login=reviewer_login,
        reviewer_id=int(reviewer_id),
        owners=frozenset(n.casefold() for n in split_list(owners)),
        deploy_workflows=parse_deploy_workflows(deploy_workflows, repo_list),
    )


# --- the records -------------------------------------------------------------------


@dataclass(frozen=True)
class Exc:
    repo: str
    kind: str
    sha: str
    pr: int | None
    who: str
    when: str
    url: str
    description: str

    def as_json(self) -> dict[str, object]:
        return {
            "repo": self.repo,
            "kind": self.kind,
            "sha": self.sha,
            "pr": self.pr,
            "who": self.who,
            "when": self.when,
            "url": self.url,
            "description": self.description,
        }


@dataclass
class RepoReport:
    repo: str
    default_branch: str = ""
    commits: int = 0
    pulls: int = 0
    deployments: int = 0
    exceptions: list[Exc] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    generated_at: str
    since: str
    window_hours: float
    repos: tuple[RepoReport, ...]

    def exceptions(self) -> list[Exc]:
        return [e for r in self.repos for e in r.exceptions]

    def counts(self) -> tuple[int, int, int, int]:
        """Repositories, commits, pull requests and deployments that were looked at."""
        return (
            len(self.repos),
            sum(r.commits for r in self.repos),
            sum(r.pulls for r in self.repos),
            sum(r.deployments for r in self.repos),
        )


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- the rules: pure functions over parsed JSON ------------------------------------


def bot_matches(actor: Actor, cfg: Config) -> bool:
    return actor.type == "Bot" and (not cfg.merger_bot_ids or actor.id in cfg.merger_bot_ids)


def merger_allowed(actor: Actor | None, cfg: Config) -> bool:
    """A bot login is accepted only as a Bot, and by id when ids are configured: a user
    cannot take a login with brackets, but the type and id are what GitHub assigns."""
    if actor is None or actor.login.casefold() not in cfg.allowed_mergers:
        return False
    if actor.login.endswith("[bot]"):
        return bot_matches(actor, cfg)
    return actor.type == "User"


def approver_allowed(actor: Actor | None, cfg: Config) -> bool:
    """Who may approve a deployment: the allowed mergers, the owners and the reviewer bot."""
    if actor is None:
        return False
    if actor.login == cfg.reviewer_login:
        return actor.type == "Bot" and actor.id == cfg.reviewer_id
    if actor.login.casefold() not in cfg.approver_logins():
        return False
    if actor.login.endswith("[bot]"):
        return bot_matches(actor, cfg)
    return actor.type == "User"


def is_qualifying_reviewer(actor: Actor, cfg: Config) -> bool:
    """The reviewer bot, by login, id and type, or an owner account."""
    if actor.login.endswith("[bot]"):
        return (
            actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id
        )
    return actor.type == "User" and actor.login.casefold() in cfg.owners


def has_qualifying_approval(reviews: Sequence[Review], head_sha: str, cfg: Config) -> bool:
    """True when a qualifying reviewer's latest decisive review is an approval of exactly
    the final head. A later change request or a dismissal withdraws an approval, and an
    approval of an earlier head is not one of this head."""
    latest: dict[int, Review] = {}
    for review in reviews:
        if review.user is None or review.state not in DECISIVE_REVIEW_STATES:
            continue
        latest[review.user.id] = review
    return any(
        review.user is not None
        and review.state == "APPROVED"
        and review.commit_id == head_sha
        and is_qualifying_reviewer(review.user, cfg)
        for review in latest.values()
    )


def failing_check_runs(runs: Sequence[object]) -> list[str]:
    names: list[str] = []
    for entry in runs:
        blob = as_obj(entry)
        name = text_of(blob, "name")
        if blob is None or name is None:
            unreadable("a check run has no name")
        conclusion = blob.get("conclusion")
        if isinstance(conclusion, str) and conclusion in RED_CONCLUSIONS:
            names.append(name)
    return names


def failing_statuses(combined: object) -> list[str]:
    blob = as_obj(combined)
    state = text_of(blob, "state")
    if blob is None or state is None:
        unreadable("the combined status has no state")
    if state not in RED_STATES:
        return []
    names: list[str] = []
    for entry in as_list(blob.get("statuses")) or []:
        item = as_obj(entry)
        context = text_of(item, "context")
        if context is not None and text_of(item, "state") in RED_STATES:
            names.append(context)
    return names or ["(a commit status)"]


def commit_exception(repo: str, branch: str, commit: Commit) -> Exc:
    author = commit.author or "no GitHub account"
    committer = commit.committer or "no GitHub account"
    verified = {True: "yes", False: "no", None: "unknown"}[commit.verified]
    return Exc(
        repo=repo,
        kind=KIND_NO_PR,
        sha=commit.sha,
        pr=None,
        who=commit.committer or commit.author or "unknown",
        when=commit.date,
        url=commit.url,
        description=(
            f"Commit {short(commit.sha)} on {branch} has no merged pull request; "
            f"author {author}, committer {committer}, verified {verified}."
        ),
    )


def pull_exceptions(
    repo: str, pull: Pull, reviews: Sequence[Review], red_names: Sequence[str], cfg: Config
) -> list[Exc]:
    who = pull.merged_by.login if pull.merged_by is not None else "unknown"
    found: list[Exc] = []

    def record(kind: str, description: str) -> None:
        found.append(
            Exc(repo, kind, pull.head_sha, pull.number, who, pull.merged_at, pull.url, description)
        )

    if not merger_allowed(pull.merged_by, cfg):
        kind_of = pull.merged_by.type if pull.merged_by is not None else "no merger recorded"
        record(
            KIND_MERGER,
            f"PR #{pull.number} was merged by {who} ({kind_of}), who is not on the allowed list.",
        )
    if not has_qualifying_approval(reviews, pull.head_sha, cfg):
        record(
            KIND_UNAPPROVED,
            f"PR #{pull.number} was merged at head {short(pull.head_sha)} with no approval "
            "by the reviewer or an owner at that head.",
        )
    if red_names:
        shown = ", ".join(clean(n, 60) for n in red_names[:SHOWN_RED])
        more = len(red_names) - SHOWN_RED
        tail = f" and {more} more" if more > 0 else ""
        record(
            KIND_RED,
            f"PR #{pull.number} head {short(pull.head_sha)} has failing checks: {shown}{tail}.",
        )
    return found


def approval_exceptions(repo: str, run: Run, approvals: Sequence[object], cfg: Config) -> list[Exc]:
    found: list[Exc] = []
    for entry in approvals:
        blob = as_obj(entry)
        state = text_of(blob, "state")
        if blob is None or state is None:
            unreadable("an approval has no state")
        if state != "approved":
            continue
        actor = read_actor(blob.get("user"))
        if approver_allowed(actor, cfg):
            continue
        login = actor.login if actor is not None else "unknown"
        kind_of = actor.type if actor is not None else "no approver recorded"
        found.append(
            Exc(
                repo,
                KIND_DEPLOY,
                run.head_sha,
                None,
                login,
                run.created_at,
                run.url,
                f"Run {run.id} of {run.workflow} was approved by {login} ({kind_of}), "
                "who is not on the allowed list.",
            )
        )
    return found


def covered_environments(approvals: Sequence[object]) -> set[str]:
    """The environments a listed, approved approval names."""
    covered: set[str] = set()
    for entry in approvals:
        blob = as_obj(entry)
        if blob is None or text_of(blob, "state") != "approved":
            continue
        for env in as_list(blob.get("environments")) or []:
            name = text_of(as_obj(env), "name")
            if name is not None:
                covered.add(name)
    return covered


def hidden_approval_reason(rules: Sequence[object]) -> str | None:
    """Why an approval of this environment cannot be read, or None when none is needed."""
    types: set[str] = set()
    for rule in rules:
        kind = text_of(as_obj(rule), "type")
        if kind is None:
            return "a protection rule of unknown type"
        types.add(kind)
    if types - LISTED_RULES:
        return "a custom deployment protection rule, whose approval the API does not list"
    if "required_reviewers" in types:
        return (
            "required reviewers, yet the approvals list is empty "
            "(an administrator bypass is not listed either)"
        )
    return None


def started_by_run(statuses: Sequence[object], run_id: int) -> bool:
    """A deployment belongs to the run when a status log URL names the run, and it
    deployed when a status shows the gate let the job start."""
    belongs = False
    started = False
    for entry in statuses:
        blob = as_obj(entry)
        state = text_of(blob, "state")
        if blob is None or state is None:
            unreadable("a deployment status has no state")
        match = RUN_PATH_RE.search(text_of(blob, "log_url") or "")
        if match is not None and int(match.group(1)) == run_id:
            belongs = True
        if state in STARTED_STATES:
            started = True
    return belongs and started


# --- one repository at a time -------------------------------------------------------


class Auditor:
    """Reads repositories through `api`. Every read that fails becomes an `unreadable`
    record; nothing is skipped."""

    def __init__(self, api: Api, cfg: Config, now: datetime) -> None:
        self._api = api
        self._cfg = cfg
        self._now = now
        self._since = stamp(now - timedelta(hours=cfg.window_hours))

    @property
    def since(self) -> str:
        return self._since

    def _unreadable(
        self, repo: str, sha: str, pr: int | None, url: str, when: str, who: str, what: str
    ) -> Exc:
        return Exc(repo, KIND_UNREADABLE, sha, pr, who, when, url, clean("Could not read: " + what))

    def audit(self, repo: str) -> RepoReport:
        report = RepoReport(repo)
        base_url = "https://github.com/" + repo
        try:
            info = as_obj(self._api.get("/repos/" + repo))
            branch = text_of(info, "default_branch")
            if branch is None:
                unreadable("the repository answered no default branch")
        except ApiError as error:
            report.exceptions.append(
                self._unreadable(repo, "", None, base_url, stamp(self._now), "unknown", str(error))
            )
            return report
        report.default_branch = branch
        self._commits(repo, branch, base_url, report)
        self._deployments(repo, branch, base_url, report)
        return report

    def _commits(self, repo: str, branch: str, base_url: str, report: RepoReport) -> None:
        quoted = urllib.parse.quote(branch, safe="")
        try:
            raw = self._api.pages(f"/repos/{repo}/commits?sha={quoted}&since={self._since}&per_page=100")
            commits = [read_commit(item) for item in raw]
        except ApiError as error:
            what = f"the commit list of {branch}: {error}"
            report.exceptions.append(
                self._unreadable(repo, "", None, base_url, stamp(self._now), "unknown", what)
            )
            return
        report.commits = len(commits)
        judged: set[int] = set()
        for commit in commits:
            try:
                associated = self._api.pages(f"/repos/{repo}/commits/{commit.sha}/pulls?per_page=100")
                numbers = sorted({n for n in (merged_into(p, branch) for p in associated) if n is not None})
            except ApiError as error:
                what = f"the pull requests of commit {short(commit.sha)}: {error}"
                who = commit.committer or "unknown"
                report.exceptions.append(
                    self._unreadable(repo, commit.sha, None, commit.url, commit.date, who, what)
                )
                continue
            if not numbers:
                report.exceptions.append(commit_exception(repo, branch, commit))
            for number in numbers:
                if number not in judged:
                    judged.add(number)
                    self._pull(repo, number, commit, report)
        report.pulls = len(judged)

    def _pull(self, repo: str, number: int, commit: Commit, report: RepoReport) -> None:
        try:
            pull = read_pull(self._api.get(f"/repos/{repo}/pulls/{number}"), number)
            reviews = [
                read_review(r)
                for r in self._api.pages(f"/repos/{repo}/pulls/{number}/reviews?per_page=100")
            ]
            runs = self._api.pages(
                f"/repos/{repo}/commits/{pull.head_sha}/check-runs?per_page=100", "check_runs"
            )
            red = failing_check_runs(runs)
            red += failing_statuses(self._api.get(f"/repos/{repo}/commits/{pull.head_sha}/status"))
        except ApiError as error:
            url = f"https://github.com/{repo}/pull/{number}"
            report.exceptions.append(
                self._unreadable(
                    repo, commit.sha, number, url, commit.date, "unknown", f"pull request #{number}: {error}"
                )
            )
            return
        report.exceptions.extend(pull_exceptions(repo, pull, reviews, red, self._cfg))

    def _deployments(self, repo: str, branch: str, base_url: str, report: RepoReport) -> None:
        quoted = urllib.parse.quote(branch, safe="")
        created = urllib.parse.quote(">=" + self._since, safe="")
        for workflow in self._cfg.deploy_workflows.get(repo, ()):
            path = (
                f"/repos/{repo}/actions/workflows/{workflow}/runs"
                f"?branch={quoted}&created={created}&per_page=100"
            )
            try:
                runs = [read_run(item, workflow) for item in self._api.pages(path, "workflow_runs")]
            except ApiError as error:
                what = f"the runs of {workflow}: {error}"
                report.exceptions.append(
                    self._unreadable(repo, "", None, base_url, stamp(self._now), "unknown", what)
                )
                continue
            report.deployments += len(runs)
            for run in runs:
                self._run(repo, run, report)

    def _run(self, repo: str, run: Run, report: RepoReport) -> None:
        try:
            listed = as_list(self._api.get(f"/repos/{repo}/actions/runs/{run.id}/approvals"))
            if listed is None:
                unreadable("the approvals answered a shape this tool cannot read")
            report.exceptions.extend(approval_exceptions(repo, run, listed, self._cfg))
            hidden = self._hidden_environments(repo, run, covered_environments(listed))
        except ApiError as error:
            what = f"run {run.id} of {run.workflow}: {error}"
            report.exceptions.append(
                self._unreadable(repo, run.head_sha, None, run.url, run.created_at, run.actor, what)
            )
            return
        for env, reason in hidden:
            what = f"who approved run {run.id} for environment {clean(env, 60)}: it is gated by {reason}"
            report.exceptions.append(
                self._unreadable(repo, run.head_sha, None, run.url, run.created_at, run.actor, what)
            )

    def _hidden_environments(self, repo: str, run: Run, covered: set[str]) -> list[tuple[str, str]]:
        """Environments this run deployed to whose approver the API did not list."""
        hidden: list[tuple[str, str]] = []
        seen: set[str] = set()
        for entry in self._api.pages(f"/repos/{repo}/deployments?sha={run.head_sha}&per_page=100"):
            blob = as_obj(entry)
            ident, env = int_of(blob, "id"), text_of(blob, "environment")
            if ident is None or env is None:
                unreadable("a deployment has no id or environment")
            if env in covered or env in seen:
                continue
            statuses = self._api.pages(f"/repos/{repo}/deployments/{ident}/statuses?per_page=100")
            if not started_by_run(statuses, run.id):
                continue
            seen.add(env)
            quoted = urllib.parse.quote(env, safe="")
            environment = as_obj(self._api.get(f"/repos/{repo}/environments/{quoted}"))
            rules = as_list(environment.get("protection_rules")) if environment is not None else None
            if rules is None:
                unreadable(f"environment {clean(env, 60)} answered no protection rules")
            reason = hidden_approval_reason(rules)
            if reason is not None:
                hidden.append((env, reason))
        return hidden


def audit_all(api: Api, cfg: Config, now: datetime) -> Report:
    auditor = Auditor(api, cfg, now)
    repos = tuple(auditor.audit(repo) for repo in cfg.repos)
    return Report(stamp(now), auditor.since, cfg.window_hours, repos)


# --- output ------------------------------------------------------------------------


def clean_line(report: Report) -> str:
    repos, commits, pulls, deployments = report.counts()
    return (
        f"No exceptions in {commits} commits, {pulls} pull requests, "
        f"{deployments} deployments across {repos} repos"
    )


def cell(text: str) -> str:
    return clean(text, 220).replace("|", "\\|").replace("`", "'")


def subject_cell(e: Exc) -> str:
    if e.pr is not None:
        return f"[#{e.pr}]({e.url})"
    if e.sha:
        return f"[`{short(e.sha)}`]({e.url})"
    return f"[repo]({e.url})"


def render_table(exceptions: Sequence[Exc]) -> list[str]:
    lines = [
        "| Repo | Kind | Subject | Who | When | Description |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for e in exceptions:
        lines.append(
            f"| {cell(e.repo)} | {e.kind} | {subject_cell(e)} | `{cell(e.who)}` "
            f"| {cell(e.when)} | {cell(e.description)} |"
        )
    return lines


def render_markdown(report: Report) -> str:
    exceptions = report.exceptions()
    repos, commits, pulls, deployments = report.counts()
    lines = ["## Ledger", ""]
    if not exceptions:
        lines += [clean_line(report) + ".", ""]
    else:
        unread = sum(1 for e in exceptions if e.kind == KIND_UNREADABLE)
        lines += [
            (
                f"{len(exceptions)} exception(s), {unread} of them unreadable, in {commits} commits, "
                f"{pulls} pull requests, {deployments} deployments across {repos} repos."
            ),
            "",
            *render_table(exceptions),
            "",
        ]
    lines += [
        f"Window: since {report.since} ({report.window_hours:g} hours), read at {report.generated_at}.",
        "",
        "| Repo | Default branch | Commits | Pull requests | Deployments | Exceptions |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.repos:
        lines.append(
            f"| {cell(r.repo)} | {cell(r.default_branch or 'unknown')} | {r.commits} | {r.pulls} "
            f"| {r.deployments} | {len(r.exceptions)} |"
        )
    return "\n".join(lines) + "\n"


def report_json(report: Report) -> dict[str, object]:
    repos, commits, pulls, deployments = report.counts()
    return {
        "generated_at": report.generated_at,
        "since": report.since,
        "window_hours": report.window_hours,
        "totals": {
            "repos": repos,
            "commits": commits,
            "pull_requests": pulls,
            "deployments": deployments,
            "exceptions": len(report.exceptions()),
        },
        "repos": [
            {
                "repo": r.repo,
                "default_branch": r.default_branch,
                "commits": r.commits,
                "pull_requests": r.pulls,
                "deployments": r.deployments,
                "exceptions": len(r.exceptions),
            }
            for r in report.repos
        ],
        "exceptions": [e.as_json() for e in report.exceptions()],
    }


# --- the issue: only in the workspace repo, through a credential scoped to it --------


def issue_title(count: int, day: str) -> str:
    return f"Ledger: {count} exception(s) on {day}"


def issue_marker(caller_repo: str, day: str) -> str:
    return f"<!-- ledger-run: {caller_repo} {day} -->"


def issue_body(
    caller_repo: str, day: str, run_url: str, exceptions: Sequence[Exc], counts_line: str
) -> str:
    lines = [
        issue_marker(caller_repo, day),
        (
            f"The ledger of `{caller_repo}` found {len(exceptions)} exception(s). "
            "Each is a record for a person to judge, not a verdict."
        ),
        "",
        *render_table(exceptions),
        "",
        f"Looked at: {counts_line.removeprefix('No exceptions in ')}.",
        "",
        "Run: " + run_url,
    ]
    return "\n".join(lines) + "\n"


def upsert_issue(
    api: Api, caller_repo: str, day: str, run_url: str, exceptions: Sequence[Exc], counts_line: str
) -> str:
    """Open the issue for this caller and day, or update it when one is open. One issue per
    caller and day: a second run on the same day edits it."""
    title = issue_title(len(exceptions), day)
    body = issue_body(caller_repo, day, run_url, exceptions, counts_line)
    marker = issue_marker(caller_repo, day)
    query = f'repo:{ISSUE_REPO} is:issue is:open in:title "Ledger:"'
    found = as_obj(api.get("/search/issues?per_page=100&q=" + urllib.parse.quote(query)))
    items = as_list(found.get("items")) if found is not None else None
    if items is None:
        unreadable("the issue search answered a shape this tool cannot read")
    for item in items:
        blob = as_obj(item)
        number = int_of(blob, "number")
        mine = marker in (text_of(blob, "body") or "")
        if number is not None and mine and (text_of(blob, "title") or "").startswith("Ledger: "):
            api.send("PATCH", f"/repos/{ISSUE_REPO}/issues/{number}", {"title": title, "body": body})
            return f"updated {ISSUE_REPO}#{number}"
    created = int_of(
        as_obj(api.send("POST", f"/repos/{ISSUE_REPO}/issues", {"title": title, "body": body})),
        "number",
    )
    if created is None:
        unreadable("the new issue answered no number")
    return f"opened {ISSUE_REPO}#{created}"


def read_report(text: str) -> tuple[list[Exc], str]:
    """The exceptions of a report file, and its 'looked at' counts line."""
    blob = as_obj(json.loads(text))
    entries = as_list(blob.get("exceptions")) if blob is not None else None
    totals = as_obj(blob.get("totals")) if blob is not None else None
    if blob is None or entries is None or totals is None:
        refuse("the report file is not a ledger report")
    found: list[Exc] = []
    for entry in entries:
        item = as_obj(entry)
        fields = [text_of(item, k) for k in ("repo", "kind", "sha", "who", "when", "url", "description")]
        if item is None or any(f is None for f in fields):
            refuse("the report holds a malformed exception")
        repo, kind, sha, who, when, url, description = (f or "" for f in fields)
        found.append(Exc(repo, kind, sha, int_of(item, "pr"), who, when, url, description))
    counts = [int_of(totals, k) for k in ("repos", "commits", "pull_requests", "deployments")]
    if any(c is None for c in counts):
        refuse("the report holds no totals")
    repos, commits, pulls, deployments = (c or 0 for c in counts)
    line = (
        f"No exceptions in {commits} commits, {pulls} pull requests, "
        f"{deployments} deployments across {repos} repos"
    )
    return found, line


# --- the command line --------------------------------------------------------------


def token_from_env() -> str:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        refuse("no GH_TOKEN or GITHUB_TOKEN in the environment")
    return token


def issues_token_from_env() -> str:
    token = os.environ.get("ISSUES_TOKEN") or ""
    if not token:
        refuse("no ISSUES_TOKEN in the environment")
    return token


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="read each repository and write the report")
    audit.add_argument("--repos", required=True)
    audit.add_argument("--window-hours", default="26")
    audit.add_argument("--allowed-mergers", default="")
    audit.add_argument("--merger-bot-ids", default="")
    audit.add_argument("--reviewer-login", required=True)
    audit.add_argument("--reviewer-id", required=True)
    audit.add_argument("--owners", default="")
    audit.add_argument("--deploy-workflows", default="{}")
    audit.add_argument("--json-out", required=True)
    audit.add_argument("--summary-out", default="")
    issue = sub.add_parser("issue", help="open or update the issue for a report with exceptions")
    issue.add_argument("--report", required=True)
    issue.add_argument("--caller-repo", required=True)
    issue.add_argument("--run-url", required=True)
    issue.add_argument("--day", required=True)
    return parser


def run_audit(args: argparse.Namespace, api: Api | None = None, now: datetime | None = None) -> int:
    cfg = parse_config(
        args.repos,
        args.window_hours,
        args.allowed_mergers,
        args.merger_bot_ids,
        args.reviewer_login,
        args.reviewer_id,
        args.owners,
        args.deploy_workflows,
    )
    reader: Api = api if api is not None else HttpApi(token_from_env())
    report = audit_all(reader, cfg, now if now is not None else datetime.now(UTC))
    with open(args.json_out, "w", encoding="utf-8") as handle:
        json.dump(report_json(report), handle, indent=2)
        handle.write("\n")
    if args.summary_out:
        with open(args.summary_out, "a", encoding="utf-8") as handle:
            handle.write(render_markdown(report))
    exceptions = report.exceptions()
    if not exceptions:
        print(clean_line(report))
        return 0
    print(f"{len(exceptions)} exception(s):")
    for e in exceptions:
        print(f"  {e.repo} {e.kind} {short(e.sha) if e.sha else '-'} {e.who}: {e.description}")
    return 1


def run_issue(args: argparse.Namespace, api: Api | None = None) -> int:
    with open(args.report, encoding="utf-8") as handle:
        exceptions, counts_line = read_report(handle.read())
    if not exceptions:
        print("No exceptions, so no issue.")
        return 0
    if not DAY_RE.match(args.day) or not REPO_RE.match(args.caller_repo):
        refuse("the day or the caller repository is malformed")
    writer: Api = api if api is not None else HttpApi(issues_token_from_env())
    print(upsert_issue(writer, args.caller_repo, args.day, args.run_url, exceptions, counts_line))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "audit":
            return run_audit(args)
        return run_issue(args)
    except (ConfigError, ApiError, OSError, ValueError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
