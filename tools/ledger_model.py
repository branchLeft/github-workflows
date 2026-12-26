"""The ledger's records, errors and JSON accessors. No rules, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import NamedTuple, NoReturn


class Kind(StrEnum):
    NO_PR = "no-pull-request"
    REWRITTEN = "history-rewritten"
    UNAPPROVED = "unapproved-merge"
    MERGER = "unexpected-merger"
    RED = "red-at-merge"
    NO_CHECKS = "no-checks"
    DEPLOY = "deployment-by-unexpected-actor"
    NO_APPROVAL = "deployment-without-approval"
    OFF_BRANCH = "deployment-off-branch"
    UNGATED = "environment-ungated"
    OWNER_PATH = "unapproved-owner-path"
    UNREADABLE = "unreadable"


class ApiError(Exception):
    """A read that failed or answered something this tool cannot read. Never a pass."""


class NotFoundError(ApiError):
    """GitHub answered HTTP 404 for a path. Read where absence is a fact (a CODEOWNERS file
    that is not there), and an ordinary unreadable record everywhere else."""


class PlanHasNoRulesError(ApiError):
    """GitHub's answer for a private repository on a plan without branch rules: a 403 whose
    message says the plan must be upgraded. It means no rules exist, not that they are unknown."""


class RateLimitError(ApiError):
    """GitHub kept answering that a limit was hit after the bounded retries."""


class ConfigError(Exception):
    """The call was wrong: a missing token, a malformed input."""


def unreadable(message: str) -> NoReturn:
    raise ApiError(message)


def refuse(message: str) -> NoReturn:
    raise ConfigError(message)


# --- JSON, read only for the fields a rule needs, and never trusted ----------------------


def maybe[T](blob: object, path: str, kind: type[T]) -> T | None:
    """The `kind` at the dotted `path` of `blob` (a bool is not an int), else None."""
    for key in path.split("."):
        blob = blob.get(key) if isinstance(blob, dict) else None
    if isinstance(blob, kind) and (kind is bool or not isinstance(blob, bool)):
        return blob
    return None


def at[T](blob: object, path: str, kind: type[T]) -> T:
    """As `maybe`, but a record without it is unreadable."""
    value = maybe(blob, path, kind)
    if value is None:
        unreadable(f"a record has no {path}")
    return value


def moment(blob: object, path: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(at(blob, path, str))
    except (ValueError, ApiError):
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def at_moment(blob: object, path: str) -> datetime:
    when = moment(blob, path)
    if when is None:
        unreadable(f"a record has no time at {path}")
    return when


@dataclass(frozen=True)
class Actor:
    login: str
    id: int
    type: str


def actor(blob: object, path: str) -> Actor | None:
    login, ident = maybe(blob, path + ".login", str), maybe(blob, path + ".id", int)
    kind = maybe(blob, path + ".type", str)
    return Actor(login, ident, kind) if login and ident is not None and kind else None


def clean(text: str, limit: int = 160) -> str:
    """One line, printable, bounded. Free text from GitHub never reaches a record raw."""
    flat = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


# --- records -----------------------------------------------------------------------------


class Subject(NamedTuple):
    """What a record is about: the commit, the pull request, who did it and when."""

    sha: str = ""
    pr: int | None = None
    who: str = "unknown"
    when: str = ""
    link: str = ""


@dataclass(frozen=True)
class Entry:
    """One line of the branch's activity feed."""

    id: int
    kind: str
    before: str
    after: str
    moment: datetime
    actor: Actor | None


@dataclass(frozen=True)
class Required:
    """The checks the branch's rules require. `contexts` is None when no list could be read."""

    contexts: frozenset[str] | None
    queue: bool
    why: str = ""


@dataclass(frozen=True)
class PullData:
    pull: object
    reviews: list[object]
    checks: list[object]
    statuses: list[object]
    files: list[object] = field(default_factory=list)  # read only for the digest App's own pulls


@dataclass(frozen=True)
class OwnerRead:
    """For a pull request an agent merged in a private repository: the paths it touched (a rename
    counts both names) and the CODEOWNERS file at its base commit, None when there is none."""

    files: tuple[str, ...]
    codeowners: tuple[str, ...] | None


@dataclass(frozen=True)
class FileChange:
    """One file a pull request changed, as the files endpoint gives it."""

    filename: str
    status: str
    previous: str | None


@dataclass(frozen=True)
class BotMerge:
    """The one App whose merges a route report may pass unreviewed: one repository, pull requests
    from one head-branch prefix, and only modifications of the listed paths. A path ending in
    `/` names a directory; any other names one file."""

    app_login: str
    app_id: int
    repo: str
    head_prefix: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class RunData:
    workflow: str
    run: object
    approvals: list[object]
    deployed: list[str]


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
    run_lookback_hours: float = 240.0
    bot_merge: BotMerge | None = None
    # The digest App that bumps the Ghost base image (ghost-platform's release watcher).
    digest_login: str = "branchleft-digest[bot]"
    digest_id: int = 355134357


@dataclass(frozen=True)
class Exc:
    """One exception record. It says what was found and never whether it was legitimate."""

    repo: str
    kind: Kind
    description: str
    sha: str = ""
    pr: int | None = None
    who: str = "unknown"
    when: str = ""
    url: str = ""


@dataclass
class Fetched:
    """Everything read for one repository. A read that failed is a record in `lost` and the key
    it would have filled is absent, so the rules never mistake a failed read for an empty one."""

    repo: str
    now: datetime
    since: datetime
    branch: str = ""
    private: bool | None = None
    head: str = ""
    feed: list[Entry] = field(default_factory=list)
    feed_ok: bool = False
    window: list[Entry] = field(default_factory=list)  # the feed's entries in the window
    commits: list[object] = field(default_factory=list)
    compared: dict[int, list[object]] = field(default_factory=dict)
    merged: dict[str, list[tuple[int, str | None]]] = field(default_factory=dict)
    pulls: dict[int, PullData] = field(default_factory=dict)
    owners: dict[int, OwnerRead] = field(default_factory=dict)
    changes: dict[int, tuple[FileChange, ...]] = field(default_factory=dict)
    required: Required = Required(None, False)
    environments: dict[str, tuple[object, object]] = field(default_factory=dict)
    on_branch: dict[str, bool] = field(default_factory=dict)
    runs: list[RunData] = field(default_factory=list)
    deployments: int = 0
    stopped: bool = False
    lost: list[Exc] = field(default_factory=list)

    def covered(self) -> set[str]:
        """The commits the feed accounts for: each entry's, and each push's own commits."""
        pushed = {at(c, "sha", str) for commits in self.compared.values() for c in commits}
        return {e.after for e in self.window} | pushed


@dataclass
class RepoReport:
    repo: str
    default_branch: str = ""
    activity_entries: int = 0
    commits: int = 0
    pull_requests: int = 0
    checks_not_required: int = 0
    deployments: int = 0
    owner_acts: int = 0
    notes: list[str] = field(default_factory=list)
    exceptions: list[Exc] = field(default_factory=list)
