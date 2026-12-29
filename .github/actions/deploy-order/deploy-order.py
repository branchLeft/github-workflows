#!/usr/bin/env python3
"""Fail a deploy job when a newer commit's run of the same deploy has already begun.

The rules and their reasons are in deploy-order.md beside this file.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

ATTEMPTS = 3
RETRY_SECONDS = 5.0
MAX_PAGES = 10
PER_PAGE = 100
# A run created a little earlier than this one can sit on a newer commit (a manual
# dispatch, or a push that landed first), so the window opens an hour before it.
WINDOW = timedelta(hours=1)
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
RUN_ID_PATTERN = re.compile(r"^[0-9]+$")
WORKFLOW_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+\.ya?ml$")
WORKFLOW_REF_PATTERN = re.compile(r"^[^/]+/[^/]+/\.github/workflows/([^@]+)@")

Api = Callable[[str], object]
Sleep = Callable[[float], None]


class RefusalError(Exception):
    """The deploy cannot be shown to be in order, so the job must fail."""


@dataclass(frozen=True)
class Config:
    repo: str
    run_id: str
    sha: str
    job_name: str
    workflows: tuple[str, ...]
    commit: str | None = None
    allow_older: bool = False
    ref: str = ""


@dataclass(frozen=True)
class Run:
    id: int
    head_sha: str
    url: str


@dataclass(frozen=True)
class Outcome:
    read: int
    newer: tuple[Run, ...]
    branch: str


def config_from_env(env: Mapping[str, str]) -> Config:
    """Read and validate the run's identity and the inputs.

    Raises:
        RefusalError: a value is not a valid repository, run id, sha, job name or workflow.
    """
    repo = env.get("GITHUB_REPOSITORY", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    sha = env.get("GITHUB_SHA", "")
    job_name = env.get("DEPLOY_ORDER_JOB_NAME", "").strip()
    if not REPO_PATTERN.match(repo):
        msg = "GITHUB_REPOSITORY is not owner/name"
        raise RefusalError(msg)
    if not RUN_ID_PATTERN.match(run_id):
        msg = "GITHUB_RUN_ID is not a number"
        raise RefusalError(msg)
    if not SHA_PATTERN.match(sha):
        msg = "GITHUB_SHA is not a 40-character commit id"
        raise RefusalError(msg)
    if not job_name:
        msg = "the job-name input is empty"
        raise RefusalError(msg)
    workflows = _workflow_names(env)
    commit = _commit_input(env)
    allow_older = _allow_older_input(env)
    return Config(
        repo=repo,
        run_id=run_id,
        sha=sha,
        job_name=job_name,
        workflows=workflows,
        commit=commit,
        allow_older=allow_older,
        ref=env.get("GITHUB_REF", ""),
    )


def _commit_input(env: Mapping[str, str]) -> str | None:
    """The `commit` input: empty means this run's own commit.

    Raises:
        RefusalError: the commit is not a full 40-character lowercase commit id.
    """
    commit = env.get("DEPLOY_ORDER_COMMIT", "")
    if not commit:
        return None
    if SHA_PATTERN.fullmatch(commit) is None:
        msg = "the commit input is not a full 40-character lowercase commit id"
        raise RefusalError(msg)
    return commit


def _allow_older_input(env: Mapping[str, str]) -> bool:
    """The `allow-older-commit` input: only the exact text `true` allows it.

    Raises:
        RefusalError: the value is neither `true`, `false` nor empty.
    """
    value = env.get("DEPLOY_ORDER_ALLOW_OLDER_COMMIT", "false")
    if value == "true":
        return True
    if value in ("false", ""):
        return False
    msg = f"allow-older-commit must be 'true' or 'false', not {value!r}"
    raise RefusalError(msg)


def _workflow_names(env: Mapping[str, str]) -> tuple[str, ...]:
    """The `workflows` input, one name per line; by default this run's own workflow file.

    Raises:
        RefusalError: no workflow file can be named, or a name is not a workflow file name.
    """
    listed = env.get("DEPLOY_ORDER_WORKFLOWS", "")
    names = [line.strip() for line in listed.splitlines() if line.strip()]
    if not names:
        match = WORKFLOW_REF_PATTERN.match(env.get("GITHUB_WORKFLOW_REF", ""))
        if match is None:
            msg = "cannot tell this run's workflow file: set the workflows input"
            raise RefusalError(msg)
        names = [match.group(1)]
    for name in names:
        if not WORKFLOW_PATTERN.match(name):
            msg = f"not a workflow file name: {name!r}"
            raise RefusalError(msg)
    return tuple(dict.fromkeys(names))


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        msg = "expected a JSON object"
        raise TypeError(msg)
    return cast(dict[str, object], value)


def _field[T](obj: Mapping[str, object], key: str, kind: type[T]) -> T:
    value = obj.get(key)
    if not isinstance(value, kind):
        msg = f"field {key} is missing or not {kind.__name__}"
        raise TypeError(msg)
    return value


def _read[T](api: Api, path: str, sleep: Sleep, parse: Callable[[object], T]) -> T:
    """One read, retried; a read that never succeeds refuses. The path has no secret in it.

    Raises:
        RefusalError: the read did not succeed within the attempts allowed.
    """
    last = "no attempt"
    for attempt in range(ATTEMPTS):
        if attempt:
            sleep(RETRY_SECONDS)
        try:
            return parse(api(path))
        except (OSError, ValueError, TypeError) as error:
            last = type(error).__name__
    msg = f"could not read {path.partition('?')[0]} after {ATTEMPTS} attempts ({last})"
    raise RefusalError(msg)


def _page(value: object, key: str) -> tuple[int, list[dict[str, object]]]:
    body = _object(value)
    total = _field(body, "total_count", int)
    raw = _field(body, key, list)
    return total, [_object(item) for item in raw]


def _all_pages(
    api: Api, path: str, key: str, query: Mapping[str, str], sleep: Sleep
) -> list[dict[str, object]]:
    """Every item of a paged list; refuses unless the whole list was read within MAX_PAGES.

    Raises:
        RefusalError: the list ended early, or needs more than MAX_PAGES pages.
    """
    items: list[dict[str, object]] = []
    for page in range(1, MAX_PAGES + 1):
        params = urllib.parse.urlencode({**query, "per_page": PER_PAGE, "page": page})
        total, got = _read(api, f"{path}?{params}", sleep, lambda v: _page(v, key))
        items.extend(got)
        if len(items) >= total:
            return items
        if not got:
            msg = f"{path} ended before its {total} items were read"
            raise RefusalError(msg)
    msg = f"{path} has more than {MAX_PAGES} pages; refusing to decide on part of it"
    raise RefusalError(msg)


def _run(item: Mapping[str, object]) -> Run:
    """One listed run.

    Raises:
        RefusalError: the listed run has no commit id.
    """
    head_sha = _field(item, "head_sha", str)
    if not SHA_PATTERN.match(head_sha):
        msg = "a listed run has no commit id"
        raise RefusalError(msg)
    return Run(id=_field(item, "id", int), head_sha=head_sha, url=_field(item, "html_url", str))


def _began(job: Mapping[str, object], name: str) -> bool:
    """A job began if it got a runner. A job cancelled before a runner never began."""
    job_name = _field(job, "name", str)
    if job_name != name and not job_name.endswith(f" / {name}"):
        return False
    runner = job.get("runner_name")
    if not isinstance(runner, str) or not runner:
        return False
    status = job.get("status")
    conclusion = job.get("conclusion")
    if status == "in_progress":
        return True
    return status == "completed" and isinstance(conclusion, str) and conclusion != "skipped"


def check(config: Config, api: Api, sleep: Sleep = time.sleep) -> Outcome:
    """Read every run of the same deploy in the window; a newer begun commit is a failure.

    Raises:
        RefusalError: a read failed for good, the history is diverged or unknown, or a run is
            malformed.
    """
    repo = config.repo
    info = _read(api, f"repos/{repo}", sleep, _object)
    branch = _field(info, "default_branch", str)
    this_run = _read(api, f"repos/{repo}/actions/runs/{config.run_id}", sleep, _object)
    created = datetime.strptime(_field(this_run, "created_at", str), TIME_FORMAT).replace(
        tzinfo=UTC
    )
    since = (created - WINDOW).strftime(TIME_FORMAT)

    runs: dict[int, Run] = {}
    for workflow in config.workflows:
        path = f"repos/{repo}/actions/workflows/{workflow}/runs"
        query = {"branch": branch, "created": f">={since}"}
        for item in _all_pages(api, path, "workflow_runs", query, sleep):
            run = _run(item)
            if run.id != int(config.run_id):
                runs[run.id] = run

    newer: list[Run] = []
    for run in sorted(runs.values(), key=lambda r: r.id):
        if run.head_sha == config.sha:
            continue
        jobs = _all_pages(
            api, f"repos/{repo}/actions/runs/{run.id}/jobs", "jobs", {"filter": "all"}, sleep
        )
        if not any(_began(job, config.job_name) for job in jobs):
            continue
        compare = _read(api, f"repos/{repo}/compare/{config.sha}...{run.head_sha}", sleep, _object)
        status = _field(compare, "status", str)
        if status not in ("ahead", "behind"):
            msg = f"{run.url} is on {status} history; refusing"
            raise RefusalError(msg)
        ahead = status == "ahead"
        if ahead:
            newer.append(run)
    return Outcome(read=len(runs), newer=tuple(newer), branch=branch)


def check_older(config: Config, branch: str, api: Api, sleep: Sleep = time.sleep) -> str | None:
    """Rule 3: a named commit other than this run's own must be an earlier commit on this branch.

    A named commit is accepted only from a run on the default branch, so "on this branch"
    always means the branch that is deployed. An older one is deployed only when
    allow-older-commit is true. Runs after the newer-run check
    (rule 1), which it never replaces.

    Returns:
        The line that says an older commit is deployed on purpose, or None when the commit
        input is empty or names this run's own commit.

    Raises:
        RefusalError: the run is on another branch, the comparison cannot be read or is not
            `ahead`, or the flag is not set.
    """
    if config.commit is None:
        return None
    if config.ref != f"refs/heads/{branch}":
        msg = (
            f"the commit input is accepted only from a run on {branch}, and this run is on "
            f"{config.ref or 'an unknown ref'}; allow-older-commit does not change that"
        )
        raise RefusalError(msg)
    if config.commit == config.sha:
        return None
    compare = _read(
        api, f"repos/{config.repo}/compare/{config.commit}...{config.sha}", sleep, _object
    )
    status = _field(compare, "status", str)
    if status != "ahead":
        msg = (
            f"{config.commit} is not an earlier commit on this branch (the comparison with "
            f"{config.sha} says {status}); refusing, and allow-older-commit does not change that"
        )
        raise RefusalError(msg)
    if not config.allow_older:
        msg = (
            f"{config.commit} is older than {config.sha}; set allow-older-commit to true to "
            "deploy it on purpose"
        )
        raise RefusalError(msg)
    return (
        f"deploy-order: deploying older commit {config.commit} on purpose over {config.sha}, "
        "with allow-older-commit true"
    )


class GitHubApi:
    """GET against the REST API. The token is sent in a header and never printed."""

    def __init__(self, base: str, token: str) -> None:
        self._base = base
        self._token = token

    def __call__(self, path: str) -> object:
        request = urllib.request.Request(  # noqa: S310 - base is checked https by _api
            f"{self._base}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        response = urllib.request.urlopen(request, timeout=30)  # noqa: S310 - https, see _api
        with response:
            return cast(object, json.loads(response.read().decode("utf-8")))


def _api(env: Mapping[str, str]) -> GitHubApi:
    """The REST client; the base must be https and a token must be present.

    Raises:
        RefusalError: no token was given, or the API base is not https.
    """
    token = env.get("DEPLOY_ORDER_TOKEN", "")
    if not token:
        msg = "no github-token was given"
        raise RefusalError(msg)
    base = env.get("GITHUB_API_URL", "https://api.github.com")
    if not base.startswith("https://"):
        msg = "GITHUB_API_URL is not https"
        raise RefusalError(msg)
    return GitHubApi(base, token)


def _summary_line(config: Config, outcome: Outcome) -> str:
    names = ", ".join(config.workflows)
    return (
        f"deploy-order: read {outcome.read} other run(s) of {names} in the window; "
        f"none is newer than {config.sha[:7]}"
    )


def main(env: Mapping[str, str], api: Api | None = None, sleep: Sleep = time.sleep) -> int:
    """Decide, print the result and write the job summary; the return value is the exit code."""
    try:
        config = config_from_env(env)
        client = api if api is not None else _api(env)
        outcome = check(config, client, sleep)
        note = None if outcome.newer else check_older(config, outcome.branch, client, sleep)
    except RefusalError as refusal:
        print(f"::error::deploy-order refuses: {refusal}. Nothing was deployed by this job.")
        return 1
    except Exception as error:  # noqa: BLE001 - any unexpected failure must fail closed.
        print(
            f"::error::deploy-order could not decide ({type(error).__name__}); "
            "nothing was deployed by this job."
        )
        return 1

    if outcome.newer:
        for run in outcome.newer:
            print(
                f"::error::{run.url} ran this deploy on commit {run.head_sha[:7]}, which is "
                f"newer than this commit {config.sha[:7]}, and it has already begun. This job "
                "stopped before deploying and changed nothing. To go back on purpose, see "
                "'Going back on purpose' in deploy-order.md."
            )
        return 1

    lines = [*([note] if note else []), _summary_line(config, outcome)]
    for line in lines:
        print(line)
    summary_path = env.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.writelines(line + "\n" for line in lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(os.environ))
