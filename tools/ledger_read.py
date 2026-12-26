"""The reader: every read the rules need, through an `Api`. It judges nothing.

A read that fails becomes a record in `Fetched.lost` and the key it would have filled stays
absent. A rate limit that outlasts the retries ends the repository.
"""

from __future__ import annotations

import base64
import re
import urllib.parse
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial

from ledger_http import Api
from ledger_model import (
    ApiError,
    Config,
    Entry,
    Fetched,
    FileChange,
    NotFoundError,
    OwnerRead,
    PlanHasNoRulesError,
    PullData,
    RateLimitError,
    Required,
    RunData,
    Subject,
    actor,
    at,
    at_moment,
    clean,
    maybe,
    unreadable,
)
from ledger_owners import CODEOWNERS_PATHS
from ledger_rules import (
    MERGE_ACTIVITY,
    agent_merge,
    bot_merge_app,
    is_digest_app,
    lost,
    name,
    short,
    stamp,
)

RUN_PATH_RE = re.compile(r"/actions/runs/(\d+)(?:/|$)")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MAX_FILES = 3000  # the files endpoint lists at most this many, so a longer list is not read
STARTED_STATES = frozenset({"in_progress", "success", "inactive"})  # the gate let the job start
# The activity feed takes a period, not a time: the smallest one that holds the window.
PERIODS = ((24.0, "day"), (24.0 * 7, "week"), (24.0 * 30, "month"), (24.0 * 92, "quarter"))
quote = urllib.parse.quote


# --- the fields the reader itself needs ----------------------------------------------------


def read_entry(v: object) -> Entry:
    before, after = at(v, "before", str), at(v, "after", str)
    if not (SHA_RE.match(before) and SHA_RE.match(after)):
        unreadable("an activity entry has no before or after commit")
    kind, moment = at(v, "activity_type", str), at_moment(v, "timestamp")
    return Entry(at(v, "id", int), kind, before, after, moment, actor(v, "actor"))


def read_required(rules: list[object]) -> Required:
    """The union of the contexts of every required-status-checks rule that applies to the
    branch, from `GET /rules/branches/{branch}`. No such rule means no list was read."""
    contexts: set[str] = set()
    found = queue = False
    for rule in rules:
        kind = at(rule, "type", str)
        queue |= kind == "merge_queue"
        if kind == "required_status_checks":
            found = True
            contexts |= {
                at(i, "context", str) for i in at(rule, "parameters.required_status_checks", list)
            }
    if not found:
        return Required(None, queue, "the branch has no required status checks rule")
    return Required(frozenset(contexts), queue)


def period_for(hours: float) -> str:
    return next((label for limit, label in PERIODS if hours <= limit), "year")


# --- one repository at a time --------------------------------------------------------------


class Reader:
    """Reads repositories through `api`. Every read that fails becomes a record in `lost`."""

    def __init__(self, api: Api, cfg: Config, now: datetime) -> None:
        self._api, self._cfg, self._now = api, cfg, now
        self._since = now - timedelta(hours=cfg.window_hours)

    def read(self, repo: str) -> Fetched:
        f = Fetched(repo, self._now, self._since)
        try:
            self._read(f)
        except RateLimitError as error:
            f.lost.append(
                lost(repo, f"reading stopped for this repository: {error}", Subject(), stamp(f.now))
            )
            f.stopped = True
        return f

    def _try[T](
        self,
        f: Fetched,
        what: str,
        call: Callable[[], T],
        s: Subject | None = None,
        quiet: bool = False,
    ) -> T | None:
        """`call()`, or None with a record of why (none when `quiet`).

        Raises:
            RateLimitError: a rate limit is not one more record, it ends the repository.
        """
        try:
            return call()
        except RateLimitError:
            raise
        except ApiError as error:
            if not quiet:
                f.lost.append(
                    lost(
                        f.repo,
                        f"{what}: {error}" if what else str(error),
                        s or Subject(),
                        stamp(f.now),
                    )
                )
            return None

    def _get(self, f: Fetched, tail: str) -> object:
        return self._api.get(f"/repos/{f.repo}{tail}")

    def _pages(self, f: Fetched, tail: str, key: str | None = None) -> list[object]:
        return self._api.pages(f"/repos/{f.repo}{tail}", key)

    def _read(self, f: Fetched) -> None:
        info = self._try(f, "", partial(self._get, f, ""))
        f.private = maybe(info, "private", bool)
        branch = maybe(info, "default_branch", str)
        if branch is None:
            if info is not None:
                f.lost.append(
                    lost(
                        f.repo, "the repository answered no default branch", Subject(), stamp(f.now)
                    )
                )
            return
        f.branch = branch
        tail = f"/rules/branches/{quote(branch, safe='')}?per_page=100"
        rules = self._try(f, f"the required checks of {branch}", partial(self._rules, f, tail))
        f.required = rules or Required(None, False, "the required checks could not be read")
        self._feed(f)
        self._commits(f)
        for number in dict.fromkeys(n for found in f.merged.values() for n, _ in found):
            self._pull(f, number)
            self._ownership(f, number)
            self._changes(f, number)
        for env in self._cfg.gated_environments.get(f.repo, ()):
            self._try(f, f"environment {clean(env, 60)}", partial(self._environment, f, env))
        for workflow in self._cfg.deploy_workflows.get(f.repo, ()):
            runs = self._try(f, f"the runs of {workflow}", partial(self._runs, f, workflow)) or []
            f.deployments += len(runs)
            for run in runs:
                self._run(f, workflow, run)

    def _rules(self, f: Fetched, tail: str) -> Required:
        """The required checks. A private repository on a plan with no branch rules has none to
        name: every check is judged instead, and the report says so. The same answer anywhere
        else is an error, and is recorded as unreadable.

        Raises:
            PlanHasNoRulesError: the answer for a repository that is not private.
        """
        try:
            return read_required(self._pages(f, tail))
        except PlanHasNoRulesError:
            if f.private is not True:
                raise
            return Required(None, False, "GitHub enforces no merge rules here: the plan has none")

    # -- the activity feed and the commit list ------------------------------------------

    def _entries(self, f: Fetched) -> tuple[str, list[Entry]]:
        """The branch head and the feed, oldest first. Read twice if the head moved meanwhile."""
        ref, period = quote(f"refs/heads/{f.branch}", safe="/"), period_for(self._cfg.window_hours)
        for _ in range(2):
            head = at(self._get(f, f"/branches/{quote(f.branch, safe='')}"), "commit.sha", str)
            raw = self._pages(f, f"/activity?ref={ref}&time_period={period}&per_page=100")
            entries = [read_entry(item) for item in reversed(raw)]
            if not entries or entries[-1].after == head:
                break
        return head, entries

    def _feed(self, f: Fetched) -> None:
        got = self._try(f, f"the activity feed of {f.branch}", partial(self._entries, f))
        if got is not None:
            f.head, f.feed, f.feed_ok = got[0], got[1], True
            f.window = [e for e in f.feed if e.moment >= f.since]
            for e in f.window:
                self._entry(f, e)

    def _entry(self, f: Fetched, e: Entry) -> None:
        """What the rules need to judge one feed entry: a push's commits, a merge's pull requests."""
        if e.kind == "push" and set(e.before) != {"0"}:
            tail = f"/compare/{e.before}...{e.after}?per_page=100"
            # A failure is silent: the push record says its commits could not be listed.
            got = self._try(f, "", partial(self._commit_list, f, tail, "commits"), quiet=True)
            if got is not None:
                f.compared[e.id] = got
        elif e.kind in MERGE_ACTIVITY:
            self._merged(f, e.after, stamp(e.moment), name(e.actor))

    def _commit_list(self, f: Fetched, tail: str, key: str | None = None) -> list[object]:
        commits = self._pages(f, tail, key)
        for c in commits:  # a commit with no sha or date makes the whole list unreadable
            at(c, "sha", str), at(c, "commit.committer.date", str)
        return commits

    def _merged(self, f: Fetched, sha: str, when: str, who: str) -> None:
        """The merged pull requests into the branch that hold `sha`, as (number, merge commit).
        An open or unmerged pull request, or one into another branch, is not a route."""

        def load() -> list[tuple[int, str | None]]:
            found = []
            for item in self._pages(f, f"/commits/{sha}/pulls?per_page=100"):
                number = at(item, "number", int)
                if maybe(item, "merged_at", str) and maybe(item, "base.ref", str) == f.branch:
                    found.append((number, maybe(item, "merge_commit_sha", str)))
            return sorted(found, key=lambda pair: pair[0])

        found = self._try(
            f, f"the pull requests of {short(sha)}", load, Subject(sha, None, who, when)
        )
        if found is not None:
            f.merged[sha] = found

    def _commits(self, f: Fetched) -> None:
        """The commit list: a cross-check. A commit the feed does not account for is looked up as
        a merge entry is, and if one has no pull request the feed is read once more before it is
        reported, because a merge may have landed while this run was reading."""
        tail = f"/commits?sha={quote(f.branch, safe='')}&since={stamp(f.since)}&per_page=100"
        listed = self._try(f, f"the commit list of {f.branch}", partial(self._commit_list, f, tail))
        f.commits = listed or []
        unknown = [c for c in f.commits if at(c, "sha", str) not in f.covered()]
        for c in unknown:
            who = maybe(c, "committer.login", str) or "unknown"
            self._merged(f, at(c, "sha", str), at(c, "commit.committer.date", str), who)
        if any(f.merged.get(at(c, "sha", str)) == [] for c in unknown):
            again = self._try(
                f, f"the activity feed of {f.branch}, read again", partial(self._entries, f)
            )
            seen = {e.id for e in f.feed}
            new = [e for e in again[1] if e.id not in seen and e.moment >= f.since] if again else []
            for e in new:
                self._entry(f, e)
            f.window += new

    # -- one pull request ---------------------------------------------------------------

    def _pull(self, f: Fetched, number: int) -> None:
        def load() -> PullData:
            pull = self._get(f, f"/pulls/{number}")
            if at(pull, "number", int) != number:
                unreadable(f"pull request #{number} answered another pull request")
            sha = at(pull, "head.sha", str)
            if f.required.queue and f.required.contexts is not None:
                # Under a merge queue the required checks run on the merge group's commit, which
                # is the pull request's merge commit, not on its head.
                sha = at(pull, "merge_commit_sha", str)
            runs = self._pages(
                f, f"/commits/{sha}/check-runs?filter=all&per_page=100", "check_runs"
            )
            statuses = self._pages(f, f"/commits/{sha}/statuses?per_page=100")
            files: list[object] = []
            if is_digest_app(actor(pull, "user"), self._cfg):
                files = self._pages(f, f"/pulls/{number}/files?per_page=100")
                if len(files) >= MAX_FILES:
                    unreadable(f"pull request #{number} lists {MAX_FILES} files or more, which is the cap")
            return PullData(
                pull,
                self._pages(f, f"/pulls/{number}/reviews?per_page=100"),
                runs,
                statuses,
                files,
            )

        data = self._try(f, f"pull request #{number}", load, Subject(pr=number))
        if data is not None:
            f.pulls[number] = data

    def _ownership(self, f: Fetched, number: int) -> None:
        """The paths an agent's merge touched and the CODEOWNERS file at its base. Read only where
        the owner-path rule can apply: a merge by an agent App, in a private repository. GitHub
        enforces CODEOWNERS itself on a public one, so none is read there."""
        data = f.pulls.get(number)
        if data is None or not agent_merge(actor(data.pull, "merged_by"), self._cfg):
            return
        if f.private is None:
            text = "could not tell whether the repository is private, so its owners were not judged"
            f.lost.append(
                lost(f.repo, f"pull request #{number}: {text}", Subject(pr=number), stamp(f.now))
            )
            return
        if f.private is False:
            return

        def load() -> OwnerRead:
            base = at(data.pull, "base.sha", str)
            # The base commit must exist: a missing one must not read as a missing file.
            self._get(f, f"/commits/{base}")
            return OwnerRead(self._touched(f, number), self._codeowners(f, base))

        got = self._try(f, f"the owned paths of pull request #{number}", load, Subject(pr=number))
        if got is not None:
            f.owners[number] = got

    def _changes(self, f: Fetched, number: int) -> None:
        """The files a merge by the named App changed, read only where the unreviewed-merge rule
        can apply: that App, the named repository and the named head prefix. Any other merge
        reads nothing, and a failed read leaves the key absent, so the rule cannot pass it."""
        exemption = self._cfg.bot_merge
        data = f.pulls.get(number)
        if exemption is None or data is None or f.repo != exemption.repo:
            return
        if not bot_merge_app(actor(data.pull, "merged_by"), exemption):
            return
        if not (maybe(data.pull, "head.ref", str) or "").startswith(exemption.head_prefix):
            return

        def load() -> tuple[FileChange, ...]:
            listed = self._pages(f, f"/pulls/{number}/files?per_page=100")
            if len(listed) >= MAX_FILES:
                unreadable(
                    f"pull request #{number} lists {MAX_FILES} files or more, which is the cap"
                )
            return tuple(
                FileChange(
                    at(item, "filename", str),
                    at(item, "status", str),
                    maybe(item, "previous_filename", str),
                )
                for item in listed
            )

        got = self._try(f, f"the changed files of pull request #{number}", load, Subject(pr=number))
        if got is not None:
            f.changes[number] = got

    def _touched(self, f: Fetched, number: int) -> tuple[str, ...]:
        """Every path the pull request changed, and the name each one had before a rename."""
        listed = self._pages(f, f"/pulls/{number}/files?per_page=100")
        if len(listed) >= MAX_FILES:
            unreadable(f"pull request #{number} lists {MAX_FILES} files or more, which is the cap")
        paths: list[str] = []
        for item in listed:
            paths.append(at(item, "filename", str))
            if (old := maybe(item, "previous_filename", str)) is not None:
                paths.append(old)
        return tuple(dict.fromkeys(paths))

    def _codeowners(self, f: Fetched, ref: str) -> tuple[str, ...] | None:
        """The CODEOWNERS file at `ref`, where GitHub looks for it first. None when there is none
        at any of the places; an answer that is not a file this tool can read is unreadable."""
        for path in CODEOWNERS_PATHS:
            try:
                blob = self._get(f, f"/contents/{path}?ref={ref}")
            except NotFoundError:
                continue
            if at(blob, "type", str) != "file" or at(blob, "encoding", str) != "base64":
                unreadable(f"{path} at the base is not a file this tool can read")
            try:
                raw = base64.b64decode("".join(at(blob, "content", str).split()), validate=True)
                text = raw.decode("utf-8")
            except ValueError:  # binascii.Error and UnicodeDecodeError are both ValueErrors
                unreadable(f"{path} at the base is not UTF-8 text this tool can read")
            return tuple(text.splitlines())
        return None

    # -- environments and deployments ---------------------------------------------------

    def _environment(self, f: Fetched, env: str) -> None:
        if env not in f.environments:
            tail = f"/environments/{quote(env, safe='')}"
            f.environments[env] = (
                self._get(f, tail),
                self._get(f, tail + "/deployment_protection_rules"),
            )

    def _runs(self, f: Fetched, workflow: str) -> list[object]:
        """The runs created a lookback before the window, last updated inside it. A run is
        updated when it is approved, starts, finishes or is re-run, so each run is read on the
        night it changed. A run last updated before the window was read on an earlier night."""
        created = quote(
            ">=" + stamp(f.since - timedelta(hours=self._cfg.run_lookback_hours)), safe=""
        )
        found: dict[int, object] = {}
        # The runs of the default branch, and every manual dispatch: a dispatch can name any ref.
        for query in (f"branch={quote(f.branch, safe='')}", "event=workflow_dispatch"):
            tail = f"/actions/workflows/{workflow}/runs?{query}&created={created}&per_page=100"
            for run in self._pages(f, tail, "workflow_runs"):
                found[at(run, "id", int)] = run
        return [found[i] for i in sorted(found) if at_moment(found[i], "updated_at") >= f.since]

    def _deployed(self, f: Fetched, run: object) -> list[str]:
        """Environments this run's jobs started a deployment in: a deployment belongs to the run
        when a status log URL names it, and it started when a status shows the gate let it."""
        deployed: list[str] = []
        for d in self._pages(f, f"/deployments?sha={at(run, 'head_sha', str)}&per_page=100"):
            ident, env = at(d, "id", int), at(d, "environment", str)
            statuses = self._pages(f, f"/deployments/{ident}/statuses?per_page=100")
            states = {at(s, "state", str) for s in statuses}
            logs = (RUN_PATH_RE.search(maybe(s, "log_url", str) or "") for s in statuses)
            ours = any(m is not None and int(m.group(1)) == at(run, "id", int) for m in logs)
            if ours and states & STARTED_STATES and env not in deployed:
                deployed.append(env)
        return deployed

    def _run(self, f: Fetched, workflow: str, run: object) -> None:
        def load() -> RunData:
            approvals = self._get(f, f"/actions/runs/{at(run, 'id', int)}/approvals")
            if not isinstance(approvals, list):
                unreadable("the approvals answered a shape this tool cannot read")
            approved = {
                at(e, "name", str)
                for a in approvals
                if at(a, "state", str) == "approved"
                for e in at(a, "environments", list)
            }
            deployed = self._deployed(f, run)
            for env in deployed:
                if env not in approved:
                    self._environment(f, env)
            head = at(run, "head_sha", str)
            if head not in f.on_branch:
                status = at(
                    self._get(f, f"/compare/{quote(f.branch, safe='')}...{head}"), "status", str
                )
                f.on_branch[head] = status in {"identical", "behind"}
            return RunData(workflow, run, approvals, deployed)

        who = (
            maybe(run, "triggering_actor.login", str) or maybe(run, "actor.login", str) or "unknown"
        )
        s = Subject(
            maybe(run, "head_sha", str) or "", None, who, maybe(run, "created_at", str) or ""
        )
        data = self._try(f, f"run {maybe(run, 'id', int)} of {workflow}", load, s)
        if data is not None:
            f.runs.append(data)
