#!/usr/bin/env python3
"""The ledger: what reached each default branch, against what the delivery route produces.

A detective control. It reads GitHub, which the actors it checks cannot rewrite, and reports
every exception: a push with no pull request, a rewrite of the branch's history, a merge
without a qualifying approval given before the merge, a merge by an account outside the allowed
list, a merge with a red check or no check, a deployment with no approval or approved by an
account outside the allowed list, and anything it could not read. It judges nothing about
intent: a human decides what each record means.

The branch's activity feed is the primary source: it is written by GitHub, so it does not
depend on commit dates. The commit list is a cross-check. The rules are pure functions over
fetched JSON; `HttpApi` is the only code that touches the network. `tools/ledger.md` states
what it sees and what it cannot. Exit 0 means no exception and nothing unreadable, 1 means at
least one record, 2 means the call itself was wrong.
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
from itertools import pairwise
from typing import IO, NoReturn, Protocol, cast

API = "https://api.github.com"
# A workflow opens issues only in the workspace repo (standard CI-15), through a
# credential scoped to it. The target is deliberately not an input.
ISSUE_REPO = "branchLeft/workspace"
ISSUE_TITLE_PREFIX = "Ledger: "
# The label every ledger issue carries, so the list read to find the caller's issue is only the
# ledger's own, not every open issue of the workspace.
ISSUE_LABEL = "ledger"
# GitHub refuses an issue body or a comment of more than 65,536 characters; the table is cut well
# before that and the rest of the text is short.
TABLE_BUDGET = 60000

KIND_NO_PR = "no-pull-request"
KIND_REWRITTEN = "history-rewritten"
KIND_UNAPPROVED = "unapproved-merge"
KIND_MERGER = "unexpected-merger"
KIND_RED = "red-at-merge"
KIND_NO_CHECKS = "no-checks"
KIND_DEPLOY = "deployment-by-unexpected-actor"
KIND_NO_APPROVAL = "deployment-without-approval"
KIND_OFF_BRANCH = "deployment-off-branch"
KIND_UNGATED = "environment-ungated"
KIND_UNREADABLE = "unreadable"
KINDS = (
    KIND_NO_PR,
    KIND_REWRITTEN,
    KIND_UNAPPROVED,
    KIND_MERGER,
    KIND_RED,
    KIND_NO_CHECKS,
    KIND_DEPLOY,
    KIND_NO_APPROVAL,
    KIND_OFF_BRANCH,
    KIND_UNGATED,
    KIND_UNREADABLE,
)

# A check run that ended in one of these is red. Neutral, skipped, stale and success are not.
RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})
RED_STATES = frozenset({"failure", "error"})
# A matrix job cancelled before it expanded keeps its name template.
UNEXPANDED = "${{"
# A review that changes where a reviewer stands. A comment does not.
DECISIVE_REVIEW_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
# Deployment status states that only appear once the gate has let the job start.
STARTED_STATES = frozenset({"in_progress", "success", "inactive"})
# Protection rules that are not an approval gate. Any other rule type is read as one.
UNGATED_RULES = frozenset({"branch_policy", "wait_timer"})
# The activity types of the feed, by what the ledger does with them.
MERGE_ACTIVITY = frozenset({"pr_merge", "merge_queue_merge"})
REWRITE_ACTIVITY = frozenset({"force_push", "branch_deletion", "branch_creation"})
PUSH_ACTIVITY = "push"

REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
WORKFLOW_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.ya?ml$")
ENVIRONMENT_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RUN_PATH_RE = re.compile(r"/actions/runs/(\d+)(?:/|$)")
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_PAGES = 60
SHORT = 7
MAX_WINDOW_HOURS = 24 * 31
SHOWN = 5
RATE_RETRIES = 3
MAX_BACKOFF_SECONDS = 120.0
DEFAULT_BACKOFF_SECONDS = 30.0
# The activity feed takes a period, not a time: the smallest one that holds the window.
PERIODS = ((24.0, "day"), (24.0 * 7, "week"), (24.0 * 30, "month"), (24.0 * 92, "quarter"))


class ApiError(Exception):
    """A read that failed or answered something this tool cannot read. Never a pass."""


class RateLimitError(ApiError):
    """GitHub kept answering that a limit was hit after the bounded retries."""


class ConfigError(Exception):
    """The call was wrong: a missing token, a malformed input."""


def unreadable(message: str) -> NoReturn:
    raise ApiError(message)


def rate_limited(message: str) -> NoReturn:
    raise RateLimitError(message)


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


def backoff_seconds(headers: Message) -> float:
    """How long GitHub asked us to wait: Retry-After, else the reset time, bounded."""
    after = headers.get("Retry-After")
    if after is not None and after.strip().isdigit():
        return min(float(after.strip()), MAX_BACKOFF_SECONDS)
    reset = headers.get("X-RateLimit-Reset")
    if reset is not None and reset.strip().isdigit():
        return max(0.0, min(float(reset.strip()) - time.time(), MAX_BACKOFF_SECONDS))
    return DEFAULT_BACKOFF_SECONDS


def is_rate_limit(code: int, headers: Message) -> bool:
    """429, or a 403 that carries Retry-After or says the budget is spent. A 403 for a
    missing permission is not a rate limit and is never retried."""
    if code == 429:
        return True
    return code == 403 and (
        headers.get("Retry-After") is not None or headers.get("X-RateLimit-Remaining") == "0"
    )


class HttpApi:
    """GitHub REST over urllib. Any failure is an ApiError, a redirect included, and the
    token is neither printed nor sent to any URL outside the base. A rate limit is waited
    out as GitHub asks, a bounded number of times, and then is RateLimitError."""

    def __init__(
        self,
        token: str,
        base: str = API,
        timeout: float = 30.0,
        retries: int = 2,
        rate_retries: int = RATE_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = token
        self._base = base.rstrip("/")
        self._timeout = timeout
        self._retries = retries
        self._rate_retries = rate_retries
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
        server_tries = 0
        limit_tries = 0
        while True:
            request = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
            try:
                with _OPENER.open(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8")
                    link = str(response.headers.get("Link", ""))
                    parsed: object = json.loads(raw) if raw.strip() else None
                    return parsed, link
            except urllib.error.HTTPError as error:
                error.close()
                if is_rate_limit(error.code, error.headers):
                    if limit_tries >= self._rate_retries:
                        rate_limited(f"{label} is still rate limited after {limit_tries} waits")
                    limit_tries += 1
                    self._sleep(backoff_seconds(error.headers))
                    continue
                if error.code >= 500 and server_tries < self._retries:
                    server_tries += 1
                    self._sleep(2.0 * server_tries)
                    continue
                unreadable(f"{label} answered HTTP {error.code}")
            except ValueError:
                unreadable(f"{label} answered something that is not JSON")
            except OSError as error:
                if server_tries < self._retries:
                    server_tries += 1
                    self._sleep(2.0 * server_tries)
                    continue
                unreadable(f"{label} could not be read ({type(error).__name__})")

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


def parse_time(text: str | None) -> datetime | None:
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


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
class Activity:
    id: int
    kind: str
    before: str
    after: str
    when: str
    moment: datetime
    actor: Actor | None


def read_activity(value: object) -> Activity:
    blob = as_obj(value)
    ident, kind = int_of(blob, "id"), text_of(blob, "activity_type")
    before, after = text_of(blob, "before"), text_of(blob, "after")
    when = text_of(blob, "timestamp")
    moment = parse_time(when)
    if (
        blob is None
        or ident is None
        or kind is None
        or before is None
        or after is None
        or when is None
        or moment is None
        or not SHA_RE.match(before)
        or not SHA_RE.match(after)
    ):
        unreadable("an activity entry has no id, type, before, after or time")
    return Activity(ident, kind, before, after, when, moment, read_actor(blob.get("actor")))


@dataclass(frozen=True)
class Pull:
    number: int
    url: str
    head_sha: str
    merged_at: str
    merged: datetime
    merged_by: Actor | None


@dataclass(frozen=True)
class Review:
    user: Actor | None
    state: str
    commit_id: str | None
    submitted: datetime | None


def read_review(value: object) -> Review:
    blob = as_obj(value)
    state = text_of(blob, "state")
    if blob is None or state is None:
        unreadable("a review has no state")
    return Review(
        read_actor(blob.get("user")),
        state,
        text_of(blob, "commit_id"),
        parse_time(text_of(blob, "submitted_at")),
    )


@dataclass(frozen=True)
class CheckRun:
    id: int
    name: str
    app: int | None
    status: str
    conclusion: str | None
    started: datetime | None
    completed: datetime | None


def read_check_run(value: object) -> CheckRun:
    blob = as_obj(value)
    name, status, ident = text_of(blob, "name"), text_of(blob, "status"), int_of(blob, "id")
    if blob is None or name is None or status is None or ident is None:
        unreadable("a check run has no id, name or status")
    return CheckRun(
        ident,
        name,
        int_of(as_obj(blob.get("app")), "id"),
        status,
        text_of(blob, "conclusion"),
        parse_time(text_of(blob, "started_at")),
        parse_time(text_of(blob, "completed_at")),
    )


@dataclass(frozen=True)
class StatusEntry:
    id: int
    context: str
    state: str
    created: datetime


def read_status(value: object) -> StatusEntry:
    blob = as_obj(value)
    ident, context, state = int_of(blob, "id"), text_of(blob, "context"), text_of(blob, "state")
    created = parse_time(text_of(blob, "created_at"))
    if ident is None or context is None or state is None or created is None:
        unreadable("a commit status has no id, context, state or time")
    return StatusEntry(ident, context, state, created)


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
    merged = parse_time(merged_at)
    if merged_at is None or merged is None:
        unreadable(f"pull request #{number} has no merge time")
    return Pull(number, url, sha, merged_at, merged, read_actor(pull.get("merged_by")))


@dataclass(frozen=True)
class Associated:
    number: int
    merge_commit: str | None


def read_associated(blob: object, branch: str) -> Associated | None:
    """A merged pull request into `branch`, from an associated-pull list entry. An open or
    closed-unmerged pull request, or one into another branch, is not a route."""
    entry = as_obj(blob)
    number = int_of(entry, "number")
    if entry is None or number is None:
        unreadable("an associated pull request has no number")
    base = as_obj(entry.get("base"))
    if text_of(entry, "merged_at") is None or text_of(base, "ref") != branch:
        return None
    return Associated(number, text_of(entry, "merge_commit_sha"))


@dataclass(frozen=True)
class Gating:
    gated: bool
    reason: str
    admin_bypass: bool | None


def read_gating(environment: object, custom: object) -> Gating:
    """Whether an environment waits for an approval, from BOTH reads: its protection rules,
    and its custom deployment protection rules, which appear only at their own endpoint."""
    blob = as_obj(environment)
    rules = as_list(blob.get("protection_rules")) if blob is not None else None
    holder = as_obj(custom)
    customs = (
        as_list(holder.get("custom_deployment_protection_rules")) if holder is not None else None
    )
    if blob is None or rules is None or customs is None:
        unreadable("an environment answered a shape this tool cannot read")
    bypass_raw = blob.get("can_admins_bypass")
    bypass = bypass_raw if isinstance(bypass_raw, bool) else None
    reasons: list[str] = []
    for rule in rules:
        kind = text_of(as_obj(rule), "type")
        if kind is None:
            unreadable("a protection rule has no type")
        if kind == "required_reviewers":
            reasons.append("required reviewers")
        elif kind not in UNGATED_RULES:
            reasons.append(f"a rule of type {clean(kind, 40)}")
    for entry in customs:
        custom_rule = as_obj(entry)
        enabled = custom_rule.get("enabled") if custom_rule is not None else None
        if not isinstance(enabled, bool):
            unreadable("a custom protection rule has no enabled flag")
        if enabled:
            reasons.append("a custom protection rule")
    return Gating(bool(reasons), ", ".join(reasons), bypass)


# --- configuration -----------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    repos: tuple[str, ...]
    window_hours: float
    allowed_mergers: frozenset[str]
    merger_ids: frozenset[int]
    reviewer_login: str
    reviewer_id: int
    owners: frozenset[str]
    owner_ids: frozenset[int]
    deploy_workflows: dict[str, tuple[str, ...]] = field(default_factory=dict)
    gated_environments: dict[str, tuple[str, ...]] = field(default_factory=dict)


def split_list(text: str) -> list[str]:
    return [part for part in re.split(r"[,\s]+", text) if part]


def parse_ids(text: str, what: str) -> frozenset[int]:
    parts = split_list(text)
    if not all(part.isdigit() for part in parts):
        refuse(f"{what} must be numeric user ids")
    return frozenset(int(part) for part in parts)


def parse_repo_map(
    text: str, repos: Sequence[str], what: str, item_re: re.Pattern[str]
) -> dict[str, tuple[str, ...]]:
    try:
        decoded: object = json.loads(text or "{}")
    except ValueError:
        refuse(f"{what} is not JSON")
    mapping = as_obj(decoded)
    if mapping is None:
        refuse(f"{what} must be a JSON object of repository to a list of names")
    found: dict[str, tuple[str, ...]] = {}
    for repo, names in mapping.items():
        listed = as_list(names)
        if repo not in repos or listed is None:
            refuse(f"{what} has an entry that is not a listed repository with a list of names")
        for entry in listed:
            if not isinstance(entry, str) or not item_re.match(entry):
                refuse(f"{what} has a name that is not valid")
        found[repo] = tuple(cast("list[str]", listed))
    return found


def parse_config(
    *,
    repos: str,
    reviewer_login: str,
    reviewer_id: str,
    window_hours: str = "26",
    allowed_mergers: str = "",
    allowed_merger_ids: str = "",
    owners: str = "",
    owner_ids: str = "",
    deploy_workflows: str = "{}",
    gated_environments: str = "{}",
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
    if not reviewer_login or not reviewer_id.isdigit() or int(reviewer_id) <= 0:
        refuse("the reviewer bot needs a login and a numeric user id")
    return Config(
        repos=tuple(repo_list),
        window_hours=hours,
        allowed_mergers=frozenset(n.casefold() for n in split_list(allowed_mergers)),
        merger_ids=parse_ids(allowed_merger_ids, "the allowed merger ids"),
        reviewer_login=reviewer_login,
        reviewer_id=int(reviewer_id),
        owners=frozenset(n.casefold() for n in split_list(owners)),
        owner_ids=parse_ids(owner_ids, "the owner ids"),
        deploy_workflows=parse_repo_map(
            deploy_workflows, repo_list, "the deploy workflows", WORKFLOW_FILE_RE
        ),
        gated_environments=parse_repo_map(
            gated_environments, repo_list, "the gated environments", ENVIRONMENT_RE
        ),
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
    activity: int = 0
    commits: int = 0
    pulls: int = 0
    deployments: int = 0
    not_required: int = 0
    notes: list[str] = field(default_factory=list)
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


def period_for(hours: float) -> str:
    for limit, name in PERIODS:
        if hours <= limit:
            return name
    return "year"


# --- the rules: pure functions over parsed JSON ------------------------------------


def identity_allowed(actor: Actor | None, logins: frozenset[str], ids: frozenset[int]) -> bool:
    """A login on the list, with the type GitHub gives it (a login ending in [bot] is a Bot,
    any other is a User), and, when ids are listed, one of those numeric ids."""
    if actor is None or actor.login.casefold() not in logins:
        return False
    wanted = "Bot" if actor.login.endswith("[bot]") else "User"
    return actor.type == wanted and (not ids or actor.id in ids)


def merger_allowed(actor: Actor | None, cfg: Config) -> bool:
    return identity_allowed(actor, cfg.allowed_mergers, cfg.merger_ids) or identity_allowed(
        actor, cfg.owners, cfg.owner_ids
    )


def is_reviewer_bot(actor: Actor, cfg: Config) -> bool:
    return actor.type == "Bot" and actor.login == cfg.reviewer_login and actor.id == cfg.reviewer_id


def approver_allowed(actor: Actor | None, cfg: Config) -> bool:
    """Who may approve a deployment: the reviewer bot, the allowed mergers and the owners."""
    if actor is not None and is_reviewer_bot(actor, cfg):
        return True
    return merger_allowed(actor, cfg)


def is_qualifying_reviewer(actor: Actor, cfg: Config) -> bool:
    """The reviewer bot, by login, id and type, or an owner account."""
    if actor.login.endswith("[bot]"):
        return is_reviewer_bot(actor, cfg)
    return identity_allowed(actor, cfg.owners, cfg.owner_ids)


def has_qualifying_approval(
    reviews: Sequence[Review], head_sha: str, merged: datetime, cfg: Config
) -> bool:
    """True when a qualifying reviewer's latest decisive review, given no later than the merge,
    is an approval of exactly the final head. A later change request or a dismissal withdraws an
    approval, an approval of an earlier head is not one of this head, and an approval after the
    merge approves nothing that was merged."""
    latest: dict[int, Review] = {}
    for review in reviews:
        if (
            review.user is None
            or review.state not in DECISIVE_REVIEW_STATES
            or review.submitted is None
            or review.submitted > merged
        ):
            continue
        latest[review.user.id] = review
    return any(
        review.user is not None
        and review.state == "APPROVED"
        and review.commit_id == head_sha
        and is_qualifying_reviewer(review.user, cfg)
        for review in latest.values()
    )


@dataclass(frozen=True)
class CheckState:
    red: list[str]
    considered: int
    ignored: int = 0


@dataclass(frozen=True)
class Required:
    """The checks the branch's rules require. `contexts` is None when no list could be read."""

    contexts: frozenset[str] | None
    merge_queue: bool
    why: str = ""


NO_REQUIRED = Required(None, False)


def read_required(rules: Sequence[object]) -> Required:
    """The union of the contexts of every required-status-checks rule that applies to the
    branch, from `GET /rules/branches/{branch}`. No such rule means no list was read."""
    contexts: set[str] = set()
    found = False
    queue = False
    for rule in rules:
        blob = as_obj(rule)
        kind = text_of(blob, "type")
        if blob is None or kind is None:
            unreadable("a branch rule has no type")
        if kind == "merge_queue":
            queue = True
        if kind != "required_status_checks":
            continue
        found = True
        parameters = as_obj(blob.get("parameters"))
        listed = as_list(parameters.get("required_status_checks")) if parameters else None
        if listed is None:
            unreadable("a required status checks rule lists no checks")
        for item in listed:
            context = text_of(as_obj(item), "context")
            if context is None:
                unreadable("a required status check has no context")
            contexts.add(context)
    if not found:
        return Required(None, queue, "the branch has no required status checks rule")
    return Required(frozenset(contexts), queue)


def judge_check_runs(
    runs: Sequence[CheckRun], merged: datetime, required: frozenset[str] | None = None
) -> CheckState:
    """The state of each check as of the merge. Per check (name and app) the latest attempt that
    started no later than the merge counts; a later re-run cannot hide it. A check that had not
    completed by the merge is red, and so is one that ended in a failing conclusion.

    With a list of required checks only those are judged, and the others are counted and never
    red. Without one, every check is judged, except that a run cancelled before its matrix
    expanded (its name still holds the unexpanded template) is ignored, and a check unfinished at
    the merge is red only if it had not ended `success` by the time of reading."""
    latest: dict[tuple[str, int | None], CheckRun] = {}
    epoch = datetime.min.replace(tzinfo=UTC)
    for run in runs:
        if run.started is not None and run.started > merged:
            continue
        key = (run.name, run.app)
        held = latest.get(key)
        if held is None or (run.started or epoch, run.id) > (held.started or epoch, held.id):
            latest[key] = run
    red: list[str] = []
    ignored = 0
    for run in latest.values():
        if required is not None and run.name not in required:
            ignored += 1
            continue
        unfinished = run.status != "completed" or run.completed is None or run.completed > merged
        if unfinished:
            ended_green = run.status == "completed" and run.conclusion == "success"
            if required is None and ended_green:
                continue
            red.append(f"{run.name} (pending at merge)")
        elif run.conclusion in RED_CONCLUSIONS:
            stub = run.conclusion == "cancelled" and UNEXPANDED in run.name
            if required is None and stub:
                continue
            red.append(f"{run.name} ({run.conclusion})")
    return CheckState(red, len(latest), ignored)


def missing_required(
    required: frozenset[str],
    runs: Sequence[CheckRun],
    statuses: Sequence[StatusEntry],
    merged: datetime,
) -> list[str]:
    """Required contexts with no check run and no status that existed at the merge."""
    seen = {r.name for r in runs if r.started is None or r.started <= merged}
    seen |= {s.context for s in statuses if s.created <= merged}
    return sorted(required - seen)


def judge_statuses(
    entries: Sequence[StatusEntry], merged: datetime, required: frozenset[str] | None = None
) -> CheckState:
    """The same for commit statuses: the latest per context no later than the merge. A pending
    status at the merge is red. A context whose only statuses came after the merge counts only if
    one of them failed. With a list of required checks, a context outside it is counted only."""
    before: dict[str, StatusEntry] = {}
    after_red: set[str] = set()
    for entry in entries:
        if entry.created <= merged:
            held = before.get(entry.context)
            if held is None or (entry.created, entry.id) > (held.created, held.id):
                before[entry.context] = entry
        elif entry.state in RED_STATES:
            after_red.add(entry.context)
    contexts = set(before) | after_red
    judged = contexts if required is None else contexts & required
    red = [f"{c} ({e.state})" for c, e in before.items() if c in judged and e.state != "success"]
    red += [
        f"{c} (failed after merge)" for c in sorted(after_red) if c in judged and c not in before
    ]
    return CheckState(red, len(before), len(contexts - judged))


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
            f"Commit {short(commit.sha)} on {branch} has no merged pull request and no push in the "
            f"activity feed; author {author}, committer {committer}, verified {verified}."
        ),
    )


def actor_name(actor: Actor | None) -> str:
    return actor.login if actor is not None else "unknown"


def push_exception(
    repo: str, branch: str, entry: Activity, commits: Sequence[Commit] | None
) -> Exc:
    """A direct push is a record naming the actor and the commits the push brought."""
    text = f"Direct push to {branch} by {actor_name(entry.actor)}: {short(entry.before)}..{short(entry.after)}, no pull request."
    if commits is None:
        text += " The commits could not be listed."
    elif not commits:
        text += " No new commits (the branch moved to an existing commit)."
    else:
        shas = ", ".join(short(c.sha) for c in commits[:SHOWN])
        more = f" and {len(commits) - SHOWN} more" if len(commits) > SHOWN else ""
        authors = ", ".join(sorted({c.author or "no GitHub account" for c in commits}))
        committers = ", ".join(sorted({c.committer or "no GitHub account" for c in commits}))
        verified = sum(1 for c in commits if c.verified)
        text += (
            f" {len(commits)} commit(s): {shas}{more}; authors {authors}; "
            f"committers {committers}; {verified} of {len(commits)} verified."
        )
    return Exc(
        repo,
        KIND_NO_PR,
        entry.after,
        None,
        actor_name(entry.actor),
        entry.when,
        f"https://github.com/{repo}/commit/{entry.after}",
        text,
    )


def rewrite_exception(repo: str, branch: str, entry: Activity) -> Exc:
    what = {
        "force_push": f"Force push to {branch}: the head moved from {short(entry.before)} to {short(entry.after)}",
        "branch_deletion": f"The branch {branch} was deleted (it was at {short(entry.before)})",
        "branch_creation": f"The branch {branch} was created (at {short(entry.after)})",
    }[entry.kind]
    return Exc(
        repo,
        KIND_REWRITTEN,
        entry.after,
        None,
        actor_name(entry.actor),
        entry.when,
        f"https://github.com/{repo}/commit/{entry.after}",
        f"{what} by {actor_name(entry.actor)}; history may have changed.",
    )


def pull_exceptions(
    repo: str,
    pull: Pull,
    reviews: Sequence[Review],
    checks: CheckState,
    statuses: CheckState,
    cfg: Config,
) -> list[Exc]:
    who = actor_name(pull.merged_by)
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
    if not has_qualifying_approval(reviews, pull.head_sha, pull.merged, cfg):
        record(
            KIND_UNAPPROVED,
            f"PR #{pull.number} was merged at head {short(pull.head_sha)} with no approval by the "
            "reviewer or an owner at that head, given before the merge.",
        )
    red = checks.red + statuses.red
    if red:
        shown = ", ".join(clean(n, 60) for n in red[:SHOWN])
        more = len(red) - SHOWN
        tail = f" and {more} more" if more > 0 else ""
        record(
            KIND_RED,
            f"PR #{pull.number} head {short(pull.head_sha)} had failing or unfinished checks at "
            f"the merge: {shown}{tail}.",
        )
    if checks.considered + statuses.considered == 0 and not red:
        record(
            KIND_NO_CHECKS,
            f"PR #{pull.number} head {short(pull.head_sha)} had no check run and no status at the merge.",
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
        login = actor_name(actor)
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


def bypass_note(gating: Gating) -> str:
    return {True: " Administrators can bypass the environment.", False: "", None: ""}[
        gating.admin_bypass
    ]


# --- one repository at a time -------------------------------------------------------


class Auditor:
    """Reads repositories through `api`. Every read that fails becomes an `unreadable`
    record; nothing is skipped. A rate limit that outlasts the retries ends the repository."""

    def __init__(self, api: Api, cfg: Config, now: datetime) -> None:
        self._api = api
        self._cfg = cfg
        self._now = now
        self._since_dt = now - timedelta(hours=cfg.window_hours)
        self._since = stamp(self._since_dt)
        self._gating: dict[tuple[str, str], Gating] = {}
        self._on_default: dict[tuple[str, str], bool] = {}
        self._required: dict[str, Required] = {}
        self._seen: dict[str, set[int]] = {}

    @property
    def since(self) -> str:
        return self._since

    @staticmethod
    def _soft(error: ApiError) -> None:
        """A rate limit is not one more unreadable record: it ends the repository."""
        if isinstance(error, RateLimitError):
            raise error

    def _unreadable(
        self, repo: str, sha: str, pr: int | None, url: str, when: str, who: str, what: str
    ) -> Exc:
        return Exc(repo, KIND_UNREADABLE, sha, pr, who, when, url, clean("Could not read: " + what))

    def _note(
        self,
        report: RepoReport,
        what: str,
        sha: str = "",
        pr: int | None = None,
        url: str = "",
        when: str = "",
        who: str = "unknown",
    ) -> None:
        link = url or f"https://github.com/{report.repo}"
        report.exceptions.append(
            self._unreadable(report.repo, sha, pr, link, when or stamp(self._now), who, what)
        )

    def audit(self, repo: str) -> RepoReport:
        report = RepoReport(repo)
        try:
            info = as_obj(self._api.get("/repos/" + repo))
            branch = text_of(info, "default_branch")
            if branch is None:
                unreadable("the repository answered no default branch")
        except ApiError as error:
            self._note(report, str(error))
            return report
        report.default_branch = branch
        try:
            self._read(repo, branch, report)
        except RateLimitError as error:
            self._note(report, f"reading stopped for this repository: {error}")
        return report

    def _read(self, repo: str, branch: str, report: RepoReport) -> None:
        judged: set[int] = set()
        covered: set[str] = set()
        self._read_required(repo, branch, report)
        feed_read = self._activity(repo, branch, report, judged, covered)
        self._cross_check(repo, branch, report, judged, covered)
        if feed_read and report.activity == 0 and report.commits > 0:
            self._note(
                report,
                f"the activity feed of {branch} is empty for the window, yet the commit list holds "
                f"{report.commits} commit(s) in it: the feed is lagging or incomplete",
            )
        report.pulls = len(judged)
        self._gated_environments(repo, report)
        self._deployments(repo, branch, report)

    def _read_required(self, repo: str, branch: str, report: RepoReport) -> None:
        """The checks the branch's rules require. If they cannot be read, every check is judged
        under the fallback rule and the report says so."""
        quoted = urllib.parse.quote(branch, safe="")
        try:
            rules = self._api.pages(f"/repos/{repo}/rules/branches/{quoted}?per_page=100")
            required = read_required(rules)
        except ApiError as error:
            self._soft(error)
            self._note(report, f"the required checks of {branch}: {error}")
            required = Required(None, False, "the required checks could not be read")
        if required.contexts is None:
            report.notes.append(f"{required.why}, so every check was judged.")
        self._required[repo] = required

    # -- the activity feed: the primary source ------------------------------------

    def _head(self, repo: str, branch: str) -> str:
        quoted = urllib.parse.quote(branch, safe="")
        blob = as_obj(self._api.get(f"/repos/{repo}/branches/{quoted}"))
        sha = text_of(as_obj(blob.get("commit")) if blob is not None else None, "sha")
        if sha is None:
            unreadable("the branch answered no head commit")
        return sha

    def _entries(self, repo: str, branch: str) -> tuple[str, list[Activity]]:
        ref = urllib.parse.quote(f"refs/heads/{branch}", safe="/")
        period = period_for(self._cfg.window_hours)
        head = ""
        entries: list[Activity] = []
        for _ in range(2):
            head = self._head(repo, branch)
            raw = self._api.pages(
                f"/repos/{repo}/activity?ref={ref}&time_period={period}&per_page=100"
            )
            entries = list(reversed([read_activity(item) for item in raw]))
            if not entries or entries[-1].after == head:
                break
        return head, entries

    def _activity(
        self, repo: str, branch: str, report: RepoReport, judged: set[int], covered: set[str]
    ) -> bool:
        """Read the feed. False when it could not be read."""
        try:
            head, entries = self._entries(repo, branch)
        except ApiError as error:
            self._soft(error)
            self._note(report, f"the activity feed of {branch}: {error}")
            return False
        if entries and entries[-1].after != head:
            self._note(
                report,
                f"the newest activity entry ends at {short(entries[-1].after)} but {branch} is at "
                f"{short(head)}: the feed does not reach the head",
                sha=head,
            )
        for before, entry in pairwise(entries):
            if entry.before != before.after and entry.moment >= self._since_dt:
                self._note(
                    report,
                    f"a gap in the activity of {branch}: entry {entry.id} starts at {short(entry.before)} "
                    f"but the entry before it ended at {short(before.after)}",
                    sha=entry.before,
                    when=entry.when,
                    who=actor_name(entry.actor),
                )
        windowed = [e for e in entries if e.moment >= self._since_dt]
        report.activity = len(windowed)
        seen = self._seen.setdefault(repo, set())
        for entry in windowed:
            seen.add(entry.id)
            self._dispatch(repo, branch, entry, report, judged, covered)
        return True

    def _dispatch(
        self,
        repo: str,
        branch: str,
        entry: Activity,
        report: RepoReport,
        judged: set[int],
        covered: set[str],
    ) -> None:
        covered.add(entry.after)
        if entry.kind == PUSH_ACTIVITY:
            self._push(repo, branch, entry, report, covered)
        elif entry.kind in REWRITE_ACTIVITY:
            report.exceptions.append(rewrite_exception(repo, branch, entry))
        elif entry.kind in MERGE_ACTIVITY:
            self._merge_entry(repo, branch, entry, report, judged)
        else:
            self._note(
                report,
                f"an activity entry of type {clean(entry.kind, 40)}, which this tool does not know",
                sha=entry.after,
                when=entry.when,
                who=actor_name(entry.actor),
            )

    def _catch_up(
        self, repo: str, branch: str, report: RepoReport, judged: set[int], covered: set[str]
    ) -> None:
        """Read the feed again, for a commit the first read did not account for may have landed
        while this run was reading. Entries not seen before are judged like any other."""
        try:
            _, entries = self._entries(repo, branch)
        except ApiError as error:
            self._soft(error)
            self._note(report, f"the activity feed of {branch}, read again: {error}")
            return
        seen = self._seen.setdefault(repo, set())
        for entry in entries:
            if entry.id in seen or entry.moment < self._since_dt:
                continue
            seen.add(entry.id)
            report.activity += 1
            self._dispatch(repo, branch, entry, report, judged, covered)

    def _push(
        self, repo: str, branch: str, entry: Activity, report: RepoReport, covered: set[str]
    ) -> None:
        commits: list[Commit] | None = None
        if set(entry.before) != {"0"}:
            try:
                raw = self._api.pages(
                    f"/repos/{repo}/compare/{entry.before}...{entry.after}?per_page=100", "commits"
                )
                commits = [read_commit(item) for item in raw]
            except ApiError as error:
                self._soft(error)
        for commit in commits or []:
            covered.add(commit.sha)
        report.exceptions.append(push_exception(repo, branch, entry, commits))

    def _merge_entry(
        self, repo: str, branch: str, entry: Activity, report: RepoReport, judged: set[int]
    ) -> None:
        who = actor_name(entry.actor)
        url = f"https://github.com/{repo}/commit/{entry.after}"
        try:
            found = self._merged_pulls(repo, branch, entry.after)
        except ApiError as error:
            self._soft(error)
            self._note(
                report,
                f"the pull request of merge {short(entry.after)}: {error}",
                sha=entry.after,
                url=url,
                when=entry.when,
                who=who,
            )
            return
        if not found:
            report.exceptions.append(
                Exc(
                    repo,
                    KIND_NO_PR,
                    entry.after,
                    None,
                    who,
                    entry.when,
                    url,
                    f"The activity feed records a merge to {branch} at {short(entry.after)} by {who}, "
                    "but no merged pull request is associated with that commit.",
                )
            )
            return
        known = [a.merge_commit for a in found if a.merge_commit is not None]
        if known and entry.after not in known:
            report.exceptions.append(
                Exc(
                    repo,
                    KIND_NO_PR,
                    entry.after,
                    found[0].number,
                    who,
                    entry.when,
                    url,
                    f"Commit {short(entry.after)} on {branch} is not the merge result of PR #{found[0].number} "
                    f"(that merge commit is {short(known[0])}).",
                )
            )
        for assoc in found:
            self._pull(repo, assoc.number, entry.after, url, entry.when, report, judged)

    def _merged_pulls(self, repo: str, branch: str, sha: str) -> list[Associated]:
        raw = self._api.pages(f"/repos/{repo}/commits/{sha}/pulls?per_page=100")
        found = [read_associated(item, branch) for item in raw]
        return sorted((a for a in found if a is not None), key=lambda a: a.number)

    # -- the commit list: a cross-check -------------------------------------------

    def _cross_check(
        self, repo: str, branch: str, report: RepoReport, judged: set[int], covered: set[str]
    ) -> None:
        quoted = urllib.parse.quote(branch, safe="")
        try:
            raw = self._api.pages(
                f"/repos/{repo}/commits?sha={quoted}&since={self._since}&per_page=100"
            )
            commits = [read_commit(item) for item in raw]
        except ApiError as error:
            self._soft(error)
            self._note(report, f"the commit list of {branch}: {error}")
            report.commits = len(covered)
            return
        report.commits = len(covered | {c.sha for c in commits})
        unmatched: list[Commit] = []
        for commit in commits:
            if commit.sha in covered:
                continue
            try:
                found = self._merged_pulls(repo, branch, commit.sha)
            except ApiError as error:
                self._soft(error)
                self._note(
                    report,
                    f"the pull requests of commit {short(commit.sha)}: {error}",
                    sha=commit.sha,
                    url=commit.url,
                    when=commit.date,
                    who=commit.committer or "unknown",
                )
                continue
            if not found:
                unmatched.append(commit)
            for assoc in found:
                self._pull(repo, assoc.number, commit.sha, commit.url, commit.date, report, judged)
        if unmatched:
            self._catch_up(repo, branch, report, judged, covered)
        for commit in unmatched:
            if commit.sha not in covered:
                report.exceptions.append(commit_exception(repo, branch, commit))

    # -- one pull request ---------------------------------------------------------

    def _pull(
        self,
        repo: str,
        number: int,
        sha: str,
        url: str,
        when: str,
        report: RepoReport,
        judged: set[int],
    ) -> None:
        if number in judged:
            return
        judged.add(number)
        try:
            pull = read_pull(self._api.get(f"/repos/{repo}/pulls/{number}"), number)
            reviews = [
                read_review(r)
                for r in self._api.pages(f"/repos/{repo}/pulls/{number}/reviews?per_page=100")
            ]
            runs = [
                read_check_run(r)
                for r in self._api.pages(
                    f"/repos/{repo}/commits/{pull.head_sha}/check-runs?filter=all&per_page=100",
                    "check_runs",
                )
            ]
            statuses = [
                read_status(s)
                for s in self._api.pages(
                    f"/repos/{repo}/commits/{pull.head_sha}/statuses?per_page=100"
                )
            ]
        except ApiError as error:
            self._soft(error)
            self._note(
                report,
                f"pull request #{number}: {error}",
                sha=sha,
                pr=number,
                url=f"https://github.com/{repo}/pull/{number}",
                when=when,
            )
            return
        required = self._required.get(repo, NO_REQUIRED)
        checks = judge_check_runs(runs, pull.merged, required.contexts)
        judged_statuses = judge_statuses(statuses, pull.merged, required.contexts)
        if required.contexts is not None and not required.merge_queue:
            # In a merge queue the checks run on the merge group's commit, so a required check
            # with no run on the pull request's head is not a missing one.
            for name in missing_required(required.contexts, runs, statuses, pull.merged):
                checks.red.append(f"{name} (required check missing)")
        report.not_required += checks.ignored + judged_statuses.ignored
        report.exceptions.extend(
            pull_exceptions(repo, pull, reviews, checks, judged_statuses, self._cfg)
        )

    # -- environments and deployments ---------------------------------------------

    def _gating_of(self, repo: str, env: str) -> Gating:
        key = (repo, env)
        if key not in self._gating:
            quoted = urllib.parse.quote(env, safe="")
            environment = self._api.get(f"/repos/{repo}/environments/{quoted}")
            custom = self._api.get(
                f"/repos/{repo}/environments/{quoted}/deployment_protection_rules"
            )
            self._gating[key] = read_gating(environment, custom)
        return self._gating[key]

    def _gated_environments(self, repo: str, report: RepoReport) -> None:
        """An environment the caller says must be gated, found ungated."""
        for env in self._cfg.gated_environments.get(repo, ()):
            try:
                gating = self._gating_of(repo, env)
            except ApiError as error:
                self._soft(error)
                self._note(report, f"environment {clean(env, 60)}: {error}")
                continue
            if not gating.gated:
                report.exceptions.append(
                    Exc(
                        repo,
                        KIND_UNGATED,
                        "",
                        None,
                        "unknown",
                        stamp(self._now),
                        f"https://github.com/{repo}/settings/environments",
                        f"Environment {clean(env, 60)} must be gated, but it has no required reviewers and "
                        f"no enabled custom protection rule.{bypass_note(gating)}",
                    )
                )

    def _runs(self, repo: str, branch: str, workflow: str) -> list[Run]:
        quoted = urllib.parse.quote(branch, safe="")
        created = urllib.parse.quote(">=" + self._since, safe="")
        base = f"/repos/{repo}/actions/workflows/{workflow}/runs"
        found: dict[int, Run] = {}
        # The runs of the default branch, and every manual dispatch: a dispatch can name any ref.
        for query in (f"branch={quoted}", "event=workflow_dispatch"):
            for item in self._api.pages(
                f"{base}?{query}&created={created}&per_page=100", "workflow_runs"
            ):
                run = read_run(item, workflow)
                found[run.id] = run
        return [found[i] for i in sorted(found)]

    def _deployments(self, repo: str, branch: str, report: RepoReport) -> None:
        for workflow in self._cfg.deploy_workflows.get(repo, ()):
            try:
                runs = self._runs(repo, branch, workflow)
            except ApiError as error:
                self._soft(error)
                self._note(report, f"the runs of {workflow}: {error}")
                continue
            report.deployments += len(runs)
            for run in runs:
                self._run(repo, branch, run, report)

    def _run(self, repo: str, branch: str, run: Run, report: RepoReport) -> None:
        try:
            listed = as_list(self._api.get(f"/repos/{repo}/actions/runs/{run.id}/approvals"))
            if listed is None:
                unreadable("the approvals answered a shape this tool cannot read")
            report.exceptions.extend(approval_exceptions(repo, run, listed, self._cfg))
            covered = covered_environments(listed)
            for env in self._deployed_environments(repo, run):
                self._judge_deployment(repo, branch, run, env, env in covered, report)
        except ApiError as error:
            self._soft(error)
            self._note(
                report,
                f"run {run.id} of {run.workflow}: {error}",
                sha=run.head_sha,
                url=run.url,
                when=run.created_at,
                who=run.actor,
            )

    def _judge_deployment(
        self, repo: str, branch: str, run: Run, env: str, approved: bool, report: RepoReport
    ) -> None:
        gating = Gating(True, "an approval", None) if approved else self._gating_of(repo, env)
        if gating.gated and not approved:
            report.exceptions.append(
                Exc(
                    repo,
                    KIND_NO_APPROVAL,
                    run.head_sha,
                    None,
                    run.actor,
                    run.created_at,
                    run.url,
                    f"Run {run.id} of {run.workflow} deployed to {clean(env, 60)}, which is gated by "
                    f"{gating.reason}, with no approved approval listed.{bypass_note(gating)}",
                )
            )
        if not self._sha_on_branch(repo, branch, run.head_sha):
            report.exceptions.append(
                Exc(
                    repo,
                    KIND_OFF_BRANCH,
                    run.head_sha,
                    None,
                    run.actor,
                    run.created_at,
                    run.url,
                    f"Run {run.id} of {run.workflow} deployed {short(run.head_sha)} to {clean(env, 60)}, "
                    f"and that commit is not on {branch}.",
                )
            )

    def _sha_on_branch(self, repo: str, branch: str, sha: str) -> bool:
        key = (repo, sha)
        if key not in self._on_default:
            quoted = urllib.parse.quote(branch, safe="")
            blob = as_obj(self._api.get(f"/repos/{repo}/compare/{quoted}...{sha}"))
            status = text_of(blob, "status")
            if status is None:
                unreadable("the comparison answered no status")
            self._on_default[key] = status in {"identical", "behind"}
        return self._on_default[key]

    def _deployed_environments(self, repo: str, run: Run) -> list[str]:
        """Environments this run's jobs started a deployment in."""
        deployed: list[str] = []
        for entry in self._api.pages(f"/repos/{repo}/deployments?sha={run.head_sha}&per_page=100"):
            blob = as_obj(entry)
            ident, env = int_of(blob, "id"), text_of(blob, "environment")
            if ident is None or env is None:
                unreadable("a deployment has no id or environment")
            if env in deployed:
                continue
            statuses = self._api.pages(f"/repos/{repo}/deployments/{ident}/statuses?per_page=100")
            if started_by_run(statuses, run.id):
                deployed.append(env)
        return deployed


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
    return clean(text, 260).replace("|", "\\|").replace("`", "'")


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
        (
            "| Repo | Default branch | Activity entries | Commits | Pull requests "
            "| Checks not required | Deployments | Exceptions |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.repos:
        lines.append(
            f"| {cell(r.repo)} | {cell(r.default_branch or 'unknown')} | {r.activity} | {r.commits} "
            f"| {r.pulls} | {r.not_required} | {r.deployments} | {len(r.exceptions)} |"
        )
    notes = [f"- {cell(r.repo)}: {cell(note)}" for r in report.repos for note in r.notes]
    if notes:
        lines += ["", "Notes:", "", *notes]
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
            "checks_not_required": sum(r.not_required for r in report.repos),
            "exceptions": len(report.exceptions()),
        },
        "repos": [
            {
                "repo": r.repo,
                "default_branch": r.default_branch,
                "activity_entries": r.activity,
                "commits": r.commits,
                "pull_requests": r.pulls,
                "checks_not_required": r.not_required,
                "deployments": r.deployments,
                "notes": r.notes,
                "exceptions": len(r.exceptions),
            }
            for r in report.repos
        ],
        "exceptions": [e.as_json() for e in report.exceptions()],
    }


# --- the issue: only in the workspace repo, through a credential scoped to it --------


def issue_title(count: int, day: str) -> str:
    return f"{ISSUE_TITLE_PREFIX}{count} exception(s) on {day}"


def issue_marker(caller_repo: str) -> str:
    return f"<!-- ledger-caller: {caller_repo} -->"


def night_marker(day: str) -> str:
    return f"<!-- ledger-night: {day} -->"


def capped_table(exceptions: Sequence[Exc], run_url: str, budget: int = TABLE_BUDGET) -> list[str]:
    """The table of records, cut short when it would pass the size GitHub accepts for an issue
    body or a comment. What is cut is counted and the run, whose report holds every record, is
    linked."""
    table = render_table(exceptions)
    lines = table[:2]
    used = sum(len(line) + 1 for line in lines)
    shown = 0
    for row in table[2:]:
        if used + len(row) + 1 > budget:
            break
        lines.append(row)
        used += len(row) + 1
        shown += 1
    hidden = len(exceptions) - shown
    if hidden:
        lines += [
            "",
            (
                f"{hidden} more exception(s) are not shown here. Every record is in the report "
                f"of the run: {run_url}"
            ),
        ]
    return lines


def issue_body(
    caller_repo: str, day: str, run_url: str, exceptions: Sequence[Exc], counts_line: str
) -> str:
    lines = [
        issue_marker(caller_repo),
        (
            f"The ledger of `{caller_repo}` found {len(exceptions)} exception(s) on {day}. "
            "Each is a record for a person to judge, not a verdict. The issue stays open and is "
            "updated; each night with exceptions adds a comment."
        ),
        "",
        *capped_table(exceptions, run_url),
        "",
        f"Looked at: {counts_line.removeprefix('No exceptions in ')}.",
        "",
        "Run: " + run_url,
    ]
    return "\n".join(lines) + "\n"


def night_comment(day: str, run_url: str, exceptions: Sequence[Exc], counts_line: str) -> str:
    lines = [
        night_marker(day),
        f"{len(exceptions)} exception(s) on {day}.",
        "",
        *capped_table(exceptions, run_url),
        "",
        f"Looked at: {counts_line.removeprefix('No exceptions in ')}.",
        "",
        "Run: " + run_url,
    ]
    return "\n".join(lines) + "\n"


def find_open_issue(api: Api, caller_repo: str) -> int | None:
    """The one open ledger issue of this caller: an exact title prefix and the marker line,
    read through the issues list (not the search index, which lags)."""
    marker = issue_marker(caller_repo)
    for item in api.pages(
        f"/repos/{ISSUE_REPO}/issues?state=open&labels={ISSUE_LABEL}&per_page=100"
    ):
        blob = as_obj(item)
        number = int_of(blob, "number")
        if number is None or (blob is not None and "pull_request" in blob):
            continue
        body = text_of(blob, "body") or ""
        if (text_of(blob, "title") or "").startswith(
            ISSUE_TITLE_PREFIX
        ) and marker in body.splitlines():
            return number
    return None


def upsert_issue(
    api: Api, caller_repo: str, day: str, run_url: str, exceptions: Sequence[Exc], counts_line: str
) -> str:
    """Keep one open issue per caller, updated each run, with one comment per night that has
    exceptions. A second run on the same night edits that night's comment."""
    title = issue_title(len(exceptions), day)
    body = issue_body(caller_repo, day, run_url, exceptions, counts_line)
    number = find_open_issue(api, caller_repo)
    if number is None:
        opened = as_obj(
            api.send(
                "POST",
                f"/repos/{ISSUE_REPO}/issues",
                {"title": title, "body": body, "labels": [ISSUE_LABEL]},
            )
        )
        created = int_of(opened, "number")
        if created is None:
            unreadable("the new issue answered no number")
        labels = as_list(opened.get("labels")) if opened is not None else None
        if not any(text_of(as_obj(item), "name") == ISSUE_LABEL for item in labels or []):
            # Without the label tomorrow's run would not find this issue and would open another.
            unreadable(f"the new issue {ISSUE_REPO}#{created} did not take the {ISSUE_LABEL} label")
        return f"opened {ISSUE_REPO}#{created}"
    api.send("PATCH", f"/repos/{ISSUE_REPO}/issues/{number}", {"title": title, "body": body})
    comment = night_comment(day, run_url, exceptions, counts_line)
    for item in api.pages(f"/repos/{ISSUE_REPO}/issues/{number}/comments?per_page=100"):
        blob = as_obj(item)
        ident = int_of(blob, "id")
        if ident is not None and night_marker(day) in (text_of(blob, "body") or "").splitlines():
            api.send("PATCH", f"/repos/{ISSUE_REPO}/issues/comments/{ident}", {"body": comment})
            return f"updated {ISSUE_REPO}#{number} and its comment for {day}"
    api.send("POST", f"/repos/{ISSUE_REPO}/issues/{number}/comments", {"body": comment})
    return f"updated {ISSUE_REPO}#{number} and commented for {day}"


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
        fields = [
            text_of(item, k) for k in ("repo", "kind", "sha", "who", "when", "url", "description")
        ]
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
    audit.add_argument("--allowed-merger-ids", default="")
    audit.add_argument("--reviewer-login", required=True)
    audit.add_argument("--reviewer-id", required=True)
    audit.add_argument("--owners", default="")
    audit.add_argument("--owner-ids", default="")
    audit.add_argument("--deploy-workflows", default="{}")
    audit.add_argument("--gated-environments", default="{}")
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
        repos=args.repos,
        window_hours=args.window_hours,
        allowed_mergers=args.allowed_mergers,
        allowed_merger_ids=args.allowed_merger_ids,
        reviewer_login=args.reviewer_login,
        reviewer_id=args.reviewer_id,
        owners=args.owners,
        owner_ids=args.owner_ids,
        deploy_workflows=args.deploy_workflows,
        gated_environments=args.gated_environments,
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
        print("No exceptions, so no issue and no comment.")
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
