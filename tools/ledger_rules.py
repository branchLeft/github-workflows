"""The rules: what the reader found, judged. Pure: no I/O, no clock, no network."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from itertools import pairwise

from ledger_checks import gating, judge_checks
from ledger_model import (
    Actor,
    ApiError,
    BotMerge,
    Config,
    Entry,
    Exc,
    Fetched,
    FileChange,
    Kind,
    OwnerRead,
    PullData,
    RepoReport,
    RunData,
    Subject,
    actor,
    at,
    at_moment,
    clean,
    maybe,
    moment,
    unreadable,
)
from ledger_owners import codeowners_problem, owned_count

DECISIVE_REVIEWS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
MERGE_ACTIVITY = frozenset({"pr_merge", "merge_queue_merge"})
REWRITE_ACTIVITY = frozenset({"force_push", "branch_deletion", "branch_creation"})
NO_ACCOUNT = "no GitHub account"
BYPASS = " Administrators can bypass the environment."
SHOWN = 5


def short(sha: str) -> str:
    return sha[:7]


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def name(who: Actor | None) -> str:
    return who.login if who is not None else "unknown"


def make(repo: str, kind: Kind, text: str, s: Subject, now: str) -> Exc:
    """A record about `s`; its link is the pull request, else the commit, else the repository."""
    base = f"https://github.com/{repo}"
    link = s.link or (
        f"{base}/pull/{s.pr}" if s.pr else f"{base}/commit/{s.sha}" if s.sha else base
    )
    return Exc(repo, kind, text, s.sha, s.pr, s.who, s.when or now, link)


def lost(repo: str, what: str, s: Subject, now: str) -> Exc:
    """Something the ledger tried to read and could not: a record, never a skip."""
    return make(repo, Kind.UNREADABLE, clean("Could not read: " + what), s, now)


# --- who may do what ---------------------------------------------------------------------


def identity_allowed(who: Actor | None, logins: frozenset[str], ids: frozenset[int]) -> bool:
    """A login on the list, with the type GitHub gives it (a login ending in [bot] is a Bot,
    any other is a User), and, when ids are listed, one of those numeric ids."""
    if who is None or who.login.casefold() not in logins:
        return False
    wanted = "Bot" if who.login.endswith("[bot]") else "User"
    return who.type == wanted and (not ids or who.id in ids)


def merger_allowed(who: Actor | None, cfg: Config) -> bool:
    mergers = identity_allowed(who, cfg.allowed_mergers, cfg.merger_ids)
    return mergers or identity_allowed(who, cfg.owners, cfg.owner_ids)


def is_owner_act(who: Actor | None, cfg: Config) -> bool:
    """An act of an owner, by login and numeric id. Without owner ids a login alone is not proof,
    so nothing is the owner's own act then."""
    return bool(cfg.owner_ids) and identity_allowed(who, cfg.owners, cfg.owner_ids)


def is_reviewer_bot(who: Actor, cfg: Config) -> bool:
    return who.type == "Bot" and who.login == cfg.reviewer_login and who.id == cfg.reviewer_id


def approver_allowed(who: Actor | None, cfg: Config) -> bool:
    """Who may approve a deployment: the reviewer bot, the allowed mergers and the owners."""
    return (who is not None and is_reviewer_bot(who, cfg)) or merger_allowed(who, cfg)


def is_digest_app(who: Actor | None, cfg: Config) -> bool:
    """The digest App, by login, type and numeric id."""
    return identity_allowed(who, frozenset({cfg.digest_login.casefold()}), frozenset({cfg.digest_id}))


# The one line the digest App may change: ghost-platform's Dockerfile pins the Ghost base in one
# build argument, which both stages name, so a bump is one hunk. The tag is captured for its major.
DIGEST_FROM = re.compile(
    r"ARG GHOST_BASE=ghost:([0-9]+[0-9.]*-[A-Za-z0-9.]+)@sha256:[0-9a-f]{64}"
)


def digest_bump(item: object) -> bool:
    """The Dockerfile of a digest bump: one hunk, one line replaced by one line, both a digest
    pin on the same major."""
    patch = maybe(item, "patch", str)
    if patch is None or at(item, "additions", int) != 1 or at(item, "deletions", int) != 1:
        return False
    lines = patch.split("\n")
    if sum(line.startswith("@@") for line in lines) != 1:
        return False
    minus = [line[1:] for line in lines if line.startswith("-")]
    plus = [line[1:] for line in lines if line.startswith("+")]
    if len(minus) != 1 or len(plus) != 1:
        return False
    old, new = DIGEST_FROM.fullmatch(minus[0].strip()), DIGEST_FROM.fullmatch(plus[0].strip())
    if old is None or new is None:
        return False
    return old.group(1).split(".")[0] == new.group(1).split(".")[0]


def digest_merge_expected(
    pull: object, files: list[object], merger: Actor | None, cfg: Config, branch: str, green: bool
) -> bool:
    """A merge the digest App made of its own bump, as ghost-platform's digest-merge section
    allows: its author and merger are the App, the pull request is not a draft and targets the
    branch, and its diff is exactly the Dockerfile's GHOST_BASE line, widgets/pins.json and modified
    files under widgets/dist/. `green`: its required checks ran and none is red at the merge."""
    if not green:
        return False
    if not is_digest_app(actor(pull, "user"), cfg) or not is_digest_app(merger, cfg):
        return False
    if maybe(pull, "draft", bool) is not False or maybe(pull, "base.ref", str) != branch:
        return False
    names: dict[str, object] = {}
    for item in files:
        name_ = at(item, "filename", str)
        if at(item, "status", str) != "modified" or name_ in names:
            return False
        names[name_] = item
    pins = "widgets/pins.json"
    if "Dockerfile" not in names or pins not in names:
        return False
    if any(n not in ("Dockerfile", pins) and not n.startswith("widgets/dist/") for n in names):
        return False
    return digest_bump(names["Dockerfile"])


def agent_merge(who: Actor | None, cfg: Config) -> bool:
    """A merge by an agent App: an account on the allowed-mergers list, by login, type and id.
    The owners are not on that list, so an owner's merge is never one of these."""
    return identity_allowed(who, cfg.allowed_mergers, cfg.merger_ids)


def bot_merge_app(who: Actor | None, exemption: BotMerge) -> bool:
    """The named App: its login, the type that login implies, and its numeric id."""
    return identity_allowed(
        who, frozenset({exemption.app_login.casefold()}), frozenset({exemption.app_id})
    )


def listed_path(filename: str, paths: tuple[str, ...]) -> bool:
    """A path on the list, or under a listed directory (a listed path ending in `/`)."""
    return any(filename.startswith(p) if p.endswith("/") else filename == p for p in paths)


def bot_merge_passes(
    repo: str,
    pull: object,
    merger: Actor | None,
    changes: tuple[FileChange, ...] | None,
    exemption: BotMerge | None,
) -> bool:
    """A merge may pass unreviewed only when every condition holds: it is in the named repository,
    merged by the named App, its head branch has the named prefix, and it changed at least one
    file, every one of them a modification of a listed path. A failed read of the files (None)
    never passes."""
    if exemption is None or changes is None or repo != exemption.repo:
        return False
    if not bot_merge_app(merger, exemption):
        return False
    if not (maybe(pull, "head.ref", str) or "").startswith(exemption.head_prefix):
        return False
    return bool(changes) and all(
        c.status == "modified" and c.previous is None and listed_path(c.filename, exemption.paths)
        for c in changes
    )


def latest_decisive(reviews: list[object], merged: datetime) -> list[tuple[str, str | None, Actor]]:
    """Each reviewer's latest decisive review given no later than the merge: its state, the head
    it was given on, and the reviewer. A later change request or dismissal replaces an approval,
    and a review after the merge is not counted at all."""
    latest: dict[int, tuple[str, str | None, Actor]] = {}
    for r in reviews:
        who, state, sent = actor(r, "user"), at(r, "state", str), moment(r, "submitted_at")
        if who is not None and state in DECISIVE_REVIEWS and sent is not None and sent <= merged:
            latest[who.id] = (state, maybe(r, "commit_id", str), who)
    return list(latest.values())


def has_approval(reviews: list[object], head: str, merged: datetime, cfg: Config) -> bool:
    """A qualifying reviewer (the reviewer bot, or an owner) has, as their latest decisive review
    given no later than the merge, an approval of exactly the final head. A later change request
    or dismissal withdraws an approval, an approval of an earlier head is not one of this head,
    and an approval after the merge approves nothing that was merged."""
    return any(
        state == "APPROVED"
        and commit == head
        and (
            is_reviewer_bot(who, cfg)
            if who.login.endswith("[bot]")
            else identity_allowed(who, cfg.owners, cfg.owner_ids)
        )
        for state, commit, who in latest_decisive(reviews, merged)
    )


def owner_approved(reviews: list[object], head: str, merged: datetime, cfg: Config) -> bool:
    """An owner has, as their latest decisive review given before the merge, approved exactly the
    final head. The same rule as `has_approval`, for the owner alone."""
    return any(
        state == "APPROVED" and commit == head and identity_allowed(who, cfg.owners, cfg.owner_ids)
        for state, commit, who in latest_decisive(reviews, merged)
    )


def last_approval(reviews: list[object], merged: datetime) -> str:
    """The latest approval of any head given no later than the merge, in words for a note. Its
    head is shown, so an approval of an earlier head is visible as one."""
    given = [
        (sent, maybe(r, "commit_id", str))
        for r in reviews
        if at(r, "state", str) == "APPROVED"
        and (sent := moment(r, "submitted_at")) is not None
        and sent <= merged
    ]
    if not given:
        return "No approval was given before the merge."
    sent, commit = max(given, key=lambda g: g[0])
    return f"The last approval given before the merge was at {short(commit or 'unknown')} at {stamp(sent)}."


# --- one repository ----------------------------------------------------------------------


class Judge:
    """Judges what was read of one repository. A record that cannot be read is one `unreadable`
    record and the rest are still judged. A repository whose reading a rate limit stopped is
    judged on nothing: its records are the reads that failed."""

    def __init__(self, f: Fetched, cfg: Config) -> None:
        self.f, self.cfg, self.repo, self.now = f, cfg, f.repo, stamp(f.now)
        self.report = RepoReport(f.repo, f.branch, exceptions=list(f.lost))
        self.numbers: list[int] = []
        self.subject = Subject()

    def record(self, kind: Kind, text: str, who: str = "", pr: int | None = None) -> None:
        s = self.subject
        s = s._replace(who=who or s.who, pr=pr or s.pr)
        self.report.exceptions.append(make(self.repo, kind, text, s, self.now))

    def lose(self, what: str, subject: Subject) -> None:
        self.report.exceptions.append(lost(self.repo, what, subject, self.now))

    def unit(self, what: str, subject: Subject, call: Callable[[], None]) -> None:
        """Judge one record, about `subject`. What it cannot read is one `unreadable` record."""
        self.subject = subject
        try:
            call()
        except ApiError as error:
            self.lose(f"{what}: {error}", subject)

    def owner_note(self, text: str) -> None:
        """An act of the owner's own account: a note, counted on the summary's first line."""
        self.report.notes.append(text)
        self.report.owner_acts += 1

    def merge_note(
        self,
        p: object,
        reviews: list[object],
        merger: Actor | None,
        n: int,
        head: str,
        merged: datetime,
    ) -> str:
        """The owner's merge without another approval, with what GitHub holds of it: the title,
        the author, the merged head and the last approval given before the merge."""
        title = clean(maybe(p, "title", str) or "untitled", 120)
        author = maybe(p, "user.login", str) or "unknown"
        link = f"https://github.com/{self.repo}/pull/{n}"
        return (
            f"{link} {name(merger)}: merged by the owner without another approval. "
            f'PR #{n} "{title}" by {author}, merged head {short(head)}. '
            f"{last_approval(reviews, merged)}"
        )

    def push(self, e: Entry) -> None:
        commits, f = self.f.compared.get(e.id), self.f
        span = f"{short(e.before)}..{short(e.after)}"
        evidence = ""
        if commits is None:
            evidence = " The commits could not be listed."
        elif not commits:
            evidence = " No new commits (the branch moved to an existing commit)."
        else:
            shas = [short(at(c, "sha", str)) for c in commits]

            def who_of(key: str) -> str:
                return ", ".join(
                    sorted({maybe(c, f"{key}.login", str) or NO_ACCOUNT for c in commits})
                )

            more = f" and {len(shas) - SHOWN} more" if len(shas) > SHOWN else ""
            verified = sum(1 for c in commits if maybe(c, "commit.verification.verified", bool))
            evidence = (
                f" {len(shas)} commit(s): {', '.join(shas[:SHOWN])}{more}; "
                f"authors {who_of('author')}; committers {who_of('committer')}; "
                f"{verified} of {len(shas)} verified."
            )
        text = f"Direct push to {f.branch} by {name(e.actor)}: {span}, no pull request.{evidence}"
        verified_all = commits is not None and all(
            maybe(c, "commit.verification.verified", bool) for c in commits
        )
        if is_owner_act(e.actor, self.cfg) and verified_all:
            link = f"https://github.com/{f.repo}/commit/{e.after}"
            self.owner_note(
                f"{link} {name(e.actor)}: pushed by the owner with no pull request "
                f"({span} on {f.branch}).{evidence}"
            )
        else:
            self.record(Kind.NO_PR, text)

    def entry(self, e: Entry) -> None:
        """One feed entry. A merge's pull requests are noted for judging."""
        f, who = self.f, name(e.actor)
        if e.kind == "push":
            self.push(e)
        elif e.kind in REWRITE_ACTIVITY:
            what = {
                "force_push": f"Force push to {f.branch}: the head moved from {short(e.before)} to {short(e.after)}",
                "branch_deletion": f"The branch {f.branch} was deleted (it was at {short(e.before)})",
                "branch_creation": f"The branch {f.branch} was created (at {short(e.after)})",
            }[e.kind]
            self.record(Kind.REWRITTEN, f"{what} by {who}; history may have changed.")
        elif e.kind not in MERGE_ACTIVITY:
            unreadable(
                f"an activity entry of type {clean(e.kind, 40)}, which this tool does not know"
            )
        elif (found := f.merged.get(e.after)) is not None:
            self.numbers += [n for n, _ in found]
            known = [m for _, m in found if m is not None]
            if not found:
                text = f"The activity feed records a merge to {f.branch} at {short(e.after)} by {who}, "
                self.record(
                    Kind.NO_PR, text + "but no merged pull request is associated with that commit."
                )
            elif known and e.after not in known:
                text = f"Commit {short(e.after)} on {f.branch} is not the merge result of PR #{found[0][0]} "
                self.record(
                    Kind.NO_PR, text + f"(that merge commit is {short(known[0])}).", pr=found[0][0]
                )

    def commit(self, c: object, covered: set[str]) -> None:
        """A listed commit the feed does not account for: a merged pull request is a route, and
        without one it is a record."""
        sha, author, committer = (
            at(c, "sha", str),
            maybe(c, "author.login", str),
            maybe(c, "committer.login", str),
        )
        found = self.f.merged.get(sha)
        if sha in covered or found is None:
            return
        self.numbers += [n for n, _ in found]
        if not found:
            verified = {True: "yes", False: "no", None: "unknown"}[
                maybe(c, "commit.verification.verified", bool)
            ]
            self.subject = Subject(
                sha, None, committer or author or "unknown", at(c, "commit.committer.date", str)
            )
            text = f"Commit {short(sha)} on {self.f.branch} has no merged pull request and no push in the activity "
            self.record(
                Kind.NO_PR,
                text
                + f"feed; author {author or NO_ACCOUNT}, committer {committer or NO_ACCOUNT}, verified {verified}.",
            )

    def pull(self, pd: PullData) -> None:
        """One merged pull request: its merger, its approval and its checks as of the merge."""
        p = pd.pull
        n, head, merged_at = at(p, "number", int), at(p, "head.sha", str), at(p, "merged_at", str)
        merger, merged = actor(p, "merged_by"), at_moment(p, "merged_at")
        self.subject = Subject(head, n, name(merger), merged_at)
        red, considered, ignored = judge_checks(pd, self.f.required.contexts)
        self.report.checks_not_required += ignored
        at_head = f"PR #{n} head {short(head)}"
        # The one exemption a caller may name: a merge by its App that passes unreviewed. It
        # waives the merger and approval findings for that merge only; every other finding stays.
        unreviewed = bot_merge_passes(
            self.f.repo, p, merger, self.f.changes.get(n), self.cfg.bot_merge
        )
        expected = digest_merge_expected(
            p, pd.files, merger, self.cfg, self.f.branch, not red and considered > 0
        )
        if not unreviewed and not expected and not merger_allowed(merger, self.cfg):
            kind = merger.type if merger else "no merger recorded"
            self.record(
                Kind.MERGER,
                f"PR #{n} was merged by {name(merger)} ({kind}), who is not on the allowed list.",
            )
        if not unreviewed and not expected and not has_approval(pd.reviews, head, merged, self.cfg):
            text = f"PR #{n} was merged at head {short(head)} with no approval by the reviewer or an owner at that head, given before the merge."
            if is_owner_act(merger, self.cfg):
                self.owner_note(self.merge_note(p, pd.reviews, merger, n, head, merged))
            else:
                self.record(Kind.UNAPPROVED, text)
        if (owned := self.f.owners.get(n)) is not None:
            self.owned_paths(n, head, merged, pd, owned)
        if red:
            more = f" and {len(red) - SHOWN} more" if len(red) > SHOWN else ""
            shown = ", ".join(clean(r, 60) for r in red[:SHOWN])
            self.record(
                Kind.RED, f"{at_head} had failing or unfinished checks at the merge: {shown}{more}."
            )
        elif considered == 0:
            self.record(Kind.NO_CHECKS, f"{at_head} had no check run and no status at the merge.")

    def owned_paths(
        self, n: int, head: str, merged: datetime, pd: PullData, owned: OwnerRead
    ) -> None:
        """An agent's merge that touched a path CODEOWNERS gives to the owner needs an approval by
        an owner at the merged head, given before the merge. No CODEOWNERS file gives no finding;
        a file this tool cannot read is unreadable, never clean."""
        if owned.codeowners is None:
            return
        problem = codeowners_problem(owned.codeowners)
        if problem is not None:
            text = f"the CODEOWNERS file at the base of PR #{n} could not be judged: {problem}"
            self.lose(text, self.subject)
            return
        touched = owned_count(owned.codeowners, owned.files)
        if touched and not owner_approved(pd.reviews, head, merged, self.cfg):
            paths = f"{touched} owned path{'s' if touched != 1 else ''}"
            merger = self.subject.who
            text = (
                f"PR #{n} was merged by {merger} touching {paths} of CODEOWNERS, with no "
                f"approval by an owner at head {short(head)} given before the merge."
            )
            self.record(Kind.OWNER_PATH, text, pr=n)

    def run(self, rd: RunData) -> None:
        """Approvals and deployments of one run of a configured deploy workflow."""
        run, f = rd.run, self.f
        ident, head, created = (
            at(run, "id", int),
            at(run, "head_sha", str),
            at(run, "created_at", str),
        )
        runner = (
            maybe(run, "triggering_actor.login", str) or maybe(run, "actor.login", str) or "unknown"
        )
        label = f"Run {ident} of {rd.workflow}"
        self.subject = Subject(
            head, None, runner, created, f"https://github.com/{self.repo}/actions/runs/{ident}"
        )
        approved: set[str] = set()
        for a in rd.approvals:
            if at(a, "state", str) == "approved":
                approved |= {at(e, "name", str) for e in at(a, "environments", list)}
                if not approver_allowed(who := actor(a, "user"), self.cfg):
                    kind = who.type if who else "no approver recorded"
                    text = f"{label} was approved by {name(who)} ({kind}), who is not on the allowed list."
                    self.record(Kind.DEPLOY, text, who=name(who))
        for env in rd.deployed:
            reasons, bypass = ([], None) if env in approved else gating(*f.environments[env])
            if reasons:
                text = f"{label} deployed to {clean(env, 60)}, which is gated by {', '.join(reasons)}, with no approved approval listed."
                self.record(Kind.NO_APPROVAL, text + (BYPASS if bypass else ""))
            if not f.on_branch[head]:
                self.record(
                    Kind.OFF_BRANCH,
                    f"{label} deployed {short(head)} to {clean(env, 60)}, and that commit is not on {f.branch}.",
                )

    def ungated(self, env: str) -> None:
        """An environment the caller says must be gated, found ungated."""
        reasons, bypass = gating(*self.f.environments[env])
        if not reasons:
            self.subject = Subject(link=f"https://github.com/{self.repo}/settings/environments")
            text = f"Environment {clean(env, 60)} must be gated, but it has no required reviewers and no enabled custom protection rule."
            self.record(Kind.UNGATED, text + (BYPASS if bypass else ""))

    def judge(self) -> RepoReport:
        f, report, branch = self.f, self.report, self.f.branch
        if f.stopped:
            return report
        if f.required.contexts is None:
            report.notes.append(f"{f.required.why}, so every check was judged.")
        if f.feed_ok and f.feed and f.feed[-1].after != f.head:
            end = f"the newest activity entry ends at {short(f.feed[-1].after)} but {branch} is at {short(f.head)}"
            self.lose(f"{end}: the feed does not reach the head", Subject(f.head))
        for before, e in pairwise(f.feed):
            if e.before != before.after and e.moment >= f.since:
                gap = (
                    f"a gap in the activity of {branch}: entry {e.id} starts at {short(e.before)} "
                )
                self.lose(
                    gap + f"but the entry before it ended at {short(before.after)}",
                    Subject(e.before, None, name(e.actor), stamp(e.moment)),
                )
        report.activity_entries = len(f.window)
        covered = f.covered()
        for e in f.window:
            self.unit(
                f"activity entry {e.id}",
                Subject(e.after, None, name(e.actor), stamp(e.moment)),
                partial(self.entry, e),
            )
        report.commits = len(covered | {at(c, "sha", str) for c in f.commits})
        for c in f.commits:
            self.unit(
                "a listed commit", Subject(at(c, "sha", str)), partial(self.commit, c, covered)
            )
        if f.feed_ok and report.activity_entries == 0 and report.commits > 0:
            empty = f"the activity feed of {branch} is empty for the window, yet the commit list holds {report.commits} "
            self.lose(empty + "commit(s) in it: the feed is lagging or incomplete", Subject())
        report.pull_requests = len(dict.fromkeys(self.numbers))
        for number in dict.fromkeys(self.numbers):
            if (data := f.pulls.get(number)) is not None:
                self.unit(f"pull request #{number}", Subject(pr=number), partial(self.pull, data))
        for env in self.cfg.gated_environments.get(self.repo, ()):
            if env in f.environments:
                self.unit(f"environment {clean(env, 60)}", Subject(), partial(self.ungated, env))
        report.deployments = f.deployments
        for rd in f.runs:
            self.unit(f"run of {rd.workflow}", Subject(), partial(self.run, rd))
        return report


def judge_repo(f: Fetched, cfg: Config) -> RepoReport:
    return Judge(f, cfg).judge()
