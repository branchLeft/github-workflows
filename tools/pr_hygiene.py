#!/usr/bin/env python3
"""Four pull-request hygiene checks: names-issue, owner-decision-label,
reviewer-approval and no-inline-markers. Rules, inputs and exit codes
(0 pass, 1 fail, 2 refused; a refusal is never a pass): pr-hygiene.md.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import Message
from typing import IO, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

import pr_hygiene_markers as markers
import pr_hygiene_review as reviews_mod
from pr_hygiene_review import ParsedReviews

CHECKS = ("names-issue", "owner-decision-label", "reviewer-approval", "no-inline-markers")
API = "https://api.github.com"
ORG = "branchLeft"
WORKSPACE = "workspace"
DEPENDABOT_LOGIN = "dependabot[bot]"
# The numeric user id of Dependabot's bot account; a login alone is never trusted.
DEPENDABOT_BOT_ID = 49699333
# The bot user ids of the author and reviewer Apps. These are user ids, not App
# ids, and are the defaults of the workflow's inputs.
DEFAULT_AGENT_BOT_ID = 326212494
DEFAULT_REVIEWER_BOT_ID = 334340710
# The owner's accounts are matched by numeric user id and type User; the logins are
# for messages only, because a renamed or deleted account frees its login.
DEFAULT_OWNER_ACCOUNTS = ("Rob-branchLeft", "RobMurray98")
DEFAULT_OWNER_ACCOUNT_IDS = (311375434, 20224212)
PER_PAGE = 100
# The pull-request files API lists at most 3000 files.
FILES_API_CAP = 3000
# The labels the merge gate refuses on: GitHub label names fold case, so the
# comparison is case-insensitive. Changing this set is a change to the gate.
OWNER_DECISION_LABELS = frozenset({"needs-rob-judgment", "owner:decision"})
NAMES_NO_ISSUE = (
    "This pull request names no issue: a pull request names a workspace "
    'issue, "Refs branchLeft/workspace#N" in its body for a part or '
    '"Closes branchLeft/workspace#N" on the last part.'
)

# What names-issue says when it passed on the trailer's form alone.
FORM_ONLY = "form only: existence not checked (no token)"

FetchJSON = Callable[[str, str], Optional[object]]
FetchText = Callable[[str, str], Optional[str]]


@dataclass(frozen=True)
class Verdict:
    status: str  # "pass", "fail" or "refused"
    detail: str


@dataclass(frozen=True)
class PullView:
    title: str
    body: str
    author_login: str
    author_type: str
    labels: List[str]
    # Read only by reviewer-approval and no-inline-markers, which refuse on None.
    author_id: Optional[int] = None
    head_sha: Optional[str] = None
    base_sha: Optional[str] = None
    changed_files: Optional[int] = None


# --- the trailer parser: a port of .claude/hooks/ties.py --------------------

_VERB = r"(?P<verb>refs?|close[sd]?|fix(?:e[sd])?|resolve[sd]?)"
_CLOSING = re.compile(r"^(?:close|fix|resolve)", re.I)
_REF = re.compile(
    r"(?:(?P<lb>\[(?:ISSUE[ \t]+)?)|ISSUE[ \t]+)?(?:"
    r"(?:(?:(?P<o>[\w.-]+)/)?(?P<r>[\w.-]+))?#(?P<n>\d+)\b"
    r"|https://github\.com/(?P<uo>[\w.-]+)/(?P<ur>[\w.-]+)/issues/(?P<un>\d+))"
    r"(?(lb)\](?:\([^)\s]*\))?)")
_SEP = re.compile(r"[ \t]*(?:[,;&·][ \t]*|[ \t]and[ \t]+|\.[ \t]+(?=[*_]*"
                  r"(?i:refs?|close|fix|resolve))|[ \t]+)")
_VERB_AT = re.compile(r"[*_]*" + _VERB + r"[*_]*[ \t]*:?[*_]*[ \t]+", re.I)
_BODY_LINE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?(?=[*_]*" + _VERB + r")", re.I)
_TITLE_VERB = re.compile(r"\b(?=" + _VERB + r"\b:?[ \t]+)", re.I)
_MID_VERB = re.compile(r"(?<![\w`\"'“‘])(?<![Nn]ot )(?<![Nn]ever )"
                       r"(?<![Pp]reviously )"
                       r"(?=(?:Refs|(?:Clos|Fix|Resolv)e[sd])\b:?"
                       r"[ \t]+(?:\[?(?:ISSUE[ \t]+)?)?(?:[\w.-]+/)?[\w.-]+#\d"
                       r"|(?:Refs|(?:Clos|Fix|Resolv)e[sd])\b:?[ \t]+https://)")
_CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)*?\1")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_INDENTED = re.compile(r"^(?: {4}|\t)(?![ \t]*[-*+][ \t])")
_FENCE = re.compile(r"^\s*(?:```|~~~)")


def _refs_at(text: str, pos: int, home: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    verb = ""
    while True:
        v = _VERB_AT.match(text, pos)
        if v:
            verb, pos = v.group("verb"), v.end()
        m = _REF.match(text, pos)
        if not m or not verb:
            return out
        org = m.group("o") or m.group("uo") or ORG
        repo = m.group("r") or m.group("ur") or home
        if org.lower() == ORG.lower():
            out.append((verb, "%s#%s" % (repo.lower(), m.group("n") or m.group("un"))))
        sep = _SEP.match(text, m.end())
        pos = sep.end() if sep else m.end()


def parse_ties(title: str, body: str, home: str) -> Tuple[List[str], List[str]]:
    """`(refs, closes)`: the issues a pull request's trailers name, as `repo#N`.
    A bare `#N` is the pull request's own repo. Fenced, quoted and indented
    text is not read, and a mention outside a trailer is not a tie."""
    found: List[Tuple[str, str]] = []
    fenced = False
    for line in _COMMENT.sub("", body or "").splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">") or _INDENTED.match(line):
            continue
        line = _CODE_SPAN.sub(lambda c: "\0" * len(c.group()), line)
        m = _BODY_LINE.match(line)
        if m:
            found += _refs_at(line, m.end(), home)
        for m in _MID_VERB.finditer(line):
            found += _refs_at(line, m.end(), home)
    if not (title or "").startswith('Revert "'):
        for m in _TITLE_VERB.finditer(title or ""):
            found += _refs_at(title, m.end(), home)
    refs: Set[str] = set()
    closes: Set[str] = set()
    for verb, key in found:
        (closes if _CLOSING.match(verb) else refs).add(key)
    return sorted(refs - closes), sorted(closes)


# --- the two rules ----------------------------------------------------------

def names_issue_verdict(author_login: str, author_type: str, title: str, body: str,
                        repo: str,
                        issue_exists: Optional[Callable[[int], Optional[bool]]]) -> Verdict:
    """Gate 9. `issue_exists` answers True for an issue, False for a pull request
    or a different answer, and None when the answer cannot be read. With no
    `issue_exists` (the caller supplied no token) only the form is checked: a
    trailer naming a workspace issue passes, and the output says existence was not
    checked."""
    if author_login == DEPENDABOT_LOGIN and author_type == "Bot":
        return Verdict("pass", "opened by Dependabot: it belongs to the week's dependency issue")
    home = (repo or "").partition("/")[2]
    refs, closes = parse_ties(title, body, home)
    named = sorted({int(key.partition("#")[2]) for key in refs + closes
                    if key.partition("#")[0] == WORKSPACE})
    if issue_exists is None:
        if named:
            return Verdict("pass", "names %s/%s#%d; %s" % (ORG, WORKSPACE, named[0], FORM_ONLY))
        return Verdict("fail", NAMES_NO_ISSUE)
    unread: List[int] = []
    for number in named:
        found = issue_exists(number)
        if found:
            return Verdict("pass", "names %s/%s#%d, an issue" % (ORG, WORKSPACE, number))
        if found is None:
            unread.append(number)
    if unread:
        return Verdict("refused", "could not read %s/%s#%s to confirm it is an issue"
                       % (ORG, WORKSPACE, ", #".join(str(n) for n in unread)))
    return Verdict("fail", NAMES_NO_ISSUE)


def owner_decision_verdict(labels: List[str],
                           blocking: FrozenSet[str] = OWNER_DECISION_LABELS) -> Verdict:
    """Gate 7: refuse while any owner-decision label is on the pull request."""
    wanted = {name.casefold() for name in blocking}
    blocked = sorted(n for n in labels if n.casefold() in wanted)
    if blocked:
        return Verdict("fail", "carries %s; the owner decides these, and the check passes "
                       "once the label is removed" % ", ".join(blocked))
    return Verdict("pass", "no owner-decision label")


@dataclass(frozen=True)
class ReviewPolicy:
    """Who counts as the author App, the reviewer App and the owner. The owner is
    matched by numeric user id; `owner_logins` is for messages only."""

    agent_bot_id: int
    reviewer_bot_id: int
    owner_ids: FrozenSet[int]
    owner_logins: Tuple[str, ...] = DEFAULT_OWNER_ACCOUNTS
    dependabot_needs_reviewer: bool = True


ReadReviews = Callable[[], Optional[ParsedReviews]]


def _short(sha: str) -> str:
    return sha[:8]


def _reviewer_approves(parsed: ParsedReviews, policy: ReviewPolicy, head: str) -> Verdict:
    """The reviewer App's latest standing review is an approval, at the head by its
    `commit_id` and by exactly one `Reviewed-head:` line in its body."""
    if any(reviews_mod.is_bot(a.user_id, a.user_type, policy.reviewer_bot_id)
           for a in parsed.unreadable):
        return Verdict("refused", "a review by the reviewer App has no readable state, "
                       "commit or time")
    latest = reviews_mod.latest_standing(
        parsed.reviews, lambda r: reviews_mod.is_bot(r.user_id, r.user_type,
                                                     policy.reviewer_bot_id))
    if latest is None:
        return Verdict("fail", "the reviewer App has not reviewed this pull request; ask for "
                       "a review of head %s" % _short(head))
    if latest.state != "APPROVED":
        return Verdict("fail", "the reviewer App's latest review is %s, not APPROVED; fix "
                       "what it asked for and ask for a new review" % latest.state)
    if latest.commit_id != head:
        return Verdict("fail", "the reviewer App approved %s, not the current head %s; ask "
                       "for a review of the new head" % (_short(latest.commit_id), _short(head)))
    heads = reviews_mod.reviewed_heads(latest.body)
    if len(heads) != 1:
        return Verdict("fail", "the approval's body carries %d `Reviewed-head:` lines, not "
                       "exactly one; ask for a new review of head %s" % (len(heads), _short(head)))
    if heads[0] != head:
        return Verdict("fail", "the approval's body names %s, not the current head %s; ask "
                       "for a review of the new head" % (_short(heads[0]), _short(head)))
    return Verdict("pass", "the reviewer App approved the current head %s" % _short(head))


def reviewer_approval_verdict(view: PullView, read_reviews: ReadReviews,
                              policy: ReviewPolicy) -> Verdict:
    """The reviewer App has approved the current head of the agent App's (or
    Dependabot's) pull request. An owner's own pull request passes: the caller's
    ruleset approval rule governs it. Any other author fails."""
    if view.head_sha is None:
        return Verdict("refused", "the pull request names no head commit")
    if view.author_id is None:
        return Verdict("refused", "the pull request's author has no numeric id")
    if reviews_mod.is_person(view.author_id, view.author_type, policy.owner_ids):
        return Verdict("pass", "opened by the owner (%s); the ruleset's own approval rule "
                       "governs" % view.author_login)
    agent = reviews_mod.is_bot(view.author_id, view.author_type, policy.agent_bot_id)
    dependabot = (view.author_login == DEPENDABOT_LOGIN
                  and reviews_mod.is_bot(view.author_id, view.author_type, DEPENDABOT_BOT_ID))
    if not agent and not dependabot:
        return Verdict("fail", "opened by %s, which is neither the author App, Dependabot nor "
                       "an owner account; open it as the author App" % view.author_login)
    if dependabot and not policy.dependabot_needs_reviewer:
        return Verdict("pass", "opened by Dependabot, which this caller exempts")
    found = read_reviews()
    if found is None:
        return Verdict("refused", "could not read the pull request's reviews")
    return _reviewer_approves(found, policy, view.head_sha)


@dataclass(frozen=True)
class FileRow:
    filename: str
    status: str
    previous_filename: Optional[str]
    patch: Optional[str]
    additions: Optional[int]
    deletions: Optional[int] = None


def parse_files(blob: object) -> Optional[List[FileRow]]:
    """The changed-file rows of a REST listing, or None on an unexpected shape."""
    if not isinstance(blob, list):
        return None
    rows: List[FileRow] = []
    for entry in blob:
        if not isinstance(entry, dict):
            return None
        name, status = entry.get("filename"), entry.get("status")
        previous, patch = entry.get("previous_filename"), entry.get("patch")
        if not isinstance(name, str) or not name or not isinstance(status, str):
            return None
        if previous is not None and not isinstance(previous, str):
            return None
        if patch is not None and not isinstance(patch, str):
            return None
        rows.append(FileRow(name, status, previous, patch,
                            reviews_mod.as_int(entry.get("additions")),
                            reviews_mod.as_int(entry.get("deletions"))))
    return rows


class _Unreadable(Exception):
    """A file the diff changes could not be read at the head or the base."""


Hit = Tuple[str, int, str]


def _row_hits(row: FileRow, view: PullView, read_text: Callable[[str, str], Optional[str]]
              ) -> Tuple[List[Hit], bool]:
    """The markers one file adds, and whether the file could not be read in full. A patch
    whose added and removed line counts differ from the file's `additions` and
    `deletions` is cut short, so it is unverified. With no patch (GitHub omits one for a
    very large diff) the file is compared whole against its base."""
    if row.status == "removed":
        return [], False
    if row.patch is not None:
        if markers.patch_line_counts(row.patch) != (row.additions, row.deletions):
            return [], True
        return markers.added_marker_hits(row.filename, row.patch), False
    if row.additions == 0:
        return [], False
    if view.head_sha is None or view.base_sha is None:
        raise _Unreadable("the pull request names no head or base commit to read %s at"
                          % row.filename)
    head_text = read_text(row.filename, view.head_sha)
    if head_text is None:
        raise _Unreadable("could not read %s at the head" % row.filename)
    if not markers.text_marker_lines(head_text):
        return [], False
    base_text: Optional[str] = None
    if row.status != "added":
        before = row.previous_filename or row.filename
        base_text = read_text(before, view.base_sha)
        if base_text is None:
            raise _Unreadable("could not read %s at the base" % before)
    return markers.whole_file_hits(row.filename, head_text, base_text), False


def owner_approval(parsed: ParsedReviews, policy: ReviewPolicy, head: str) -> Optional[str]:
    """The login of an owner account whose latest standing review is an approval at
    `head`, or None. An account is its numeric id and type User; no login is read."""
    for owner_id in sorted(policy.owner_ids):
        latest = reviews_mod.latest_standing(
            parsed.reviews, lambda r: reviews_mod.is_person(r.user_id, r.user_type,
                                                            frozenset({owner_id})))
        if latest is not None and latest.state == "APPROVED" and latest.commit_id == head:
            return latest.login
    return None


def no_inline_markers_verdict(view: PullView, files: List[FileRow],
                              read_text: Callable[[str, str], Optional[str]],
                              read_reviews: ReadReviews, policy: ReviewPolicy) -> Verdict:
    """The diff adds no inline allow or ignore marker, and every file could be read in
    full, unless an owner account has approved the current head. Only added lines are
    read, so a marker already in a file does not fail a change that leaves it."""
    if view.head_sha is None:
        return Verdict("refused", "the pull request names no head commit")
    if view.changed_files is None or view.changed_files != len(files):
        return Verdict("refused", "the file list read %d entries against %s changed files; "
                       "it is incomplete" % (len(files), view.changed_files))
    hits: List[Hit] = []
    unverified: List[str] = []
    try:
        for row in files:
            found, cut_short = _row_hits(row, view, read_text)
            hits += found
            if cut_short:
                unverified.append(row.filename)
    except _Unreadable as exc:
        return Verdict("refused", str(exc))
    if not hits and not unverified:
        return Verdict("pass", "%d files read, none adds an inline allow or ignore marker"
                       % len(files))
    problems = []
    if hits:
        problems.append("the diff adds an inline allow or ignore marker (%s)"
                        % markers.hits_text(hits))
    if unverified:
        problems.append("%d file(s) are too large to read in full (%s), so none can be shown "
                        "free of markers" % (len(unverified), ", ".join(unverified[:5])))
    found_reviews = read_reviews()
    if found_reviews is None:
        return Verdict("refused", "%s, and the reviews could not be read to see whether an "
                       "owner approved it" % "; ".join(problems))
    if any(reviews_mod.is_person(a.user_id, a.user_type, policy.owner_ids)
           for a in found_reviews.unreadable):
        return Verdict("refused", "an owner review has no readable state, commit or time")
    approver = owner_approval(found_reviews, policy, view.head_sha)
    if approver is not None:
        return Verdict("pass", "%s, and %s approved head %s"
                       % ("; ".join(problems), approver, _short(view.head_sha)))
    return Verdict("fail", "%s. Remove the marker or split the change, or have an owner "
                   "account (%s) approve head %s"
                   % ("; ".join(problems), ", ".join(policy.owner_logins),
                      _short(view.head_sha)))


# --- reads from GitHub ------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused, never followed: urllib would resend the Authorization
    header to whatever host the redirect names. The refusal surfaces as an HTTPError,
    which fetch_json reads as None."""

    def redirect_request(self, req: urllib.request.Request, fp: IO[bytes], code: int,
                         msg: str, headers: Message, newurl: str) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def _get(url: str, token: str, accept: str) -> Optional[bytes]:
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with _OPENER.open(request, timeout=20) as response:
            data: bytes = response.read()
            return data
    except urllib.error.HTTPError as exc:
        exc.close()
        return None
    except OSError:
        return None


def fetch_json(url: str, token: str) -> Optional[object]:
    """GET `url` as JSON with `token`. Any failure is None, a redirect included. The
    token is never printed, and a failed read is never a pass."""
    data = _get(url, token, "application/vnd.github+json")
    if data is None:
        return None
    try:
        parsed: object = json.loads(data.decode("utf-8"))
        return parsed
    except ValueError:
        return None


def fetch_text(url: str, token: str) -> Optional[str]:
    """GET `url` as the raw file text (an undecodable byte is replaced, not an
    error). Any failure is None."""
    data = _get(url, token, "application/vnd.github.raw+json")
    return None if data is None else data.decode("utf-8", errors="replace")


def fetch_pages(url: str, token: str, fetch: FetchJSON = fetch_json,
                max_pages: int = FILES_API_CAP // PER_PAGE) -> Optional[List[object]]:
    """Every entry of a paginated listing, page after page until a short page. None
    when a page is unreadable or the listing is longer than `max_pages` full pages:
    a list that may be cut short is never read as complete."""
    joiner = "&" if "?" in url else "?"
    out: List[object] = []
    for page in range(1, max_pages + 1):
        blob = fetch("%s%sper_page=%d&page=%d" % (url, joiner, PER_PAGE, page), token)
        if not isinstance(blob, list):
            return None
        out += blob
        if len(blob) < PER_PAGE:
            return out
    return None


def workspace_issue_exists(number: int, token: str, fetch: FetchJSON = fetch_json) -> Optional[bool]:
    blob = fetch("%s/repos/%s/%s/issues/%d" % (API, ORG, WORKSPACE, number), token)
    if not isinstance(blob, dict):
        return None
    return blob.get("number") == number and blob.get("pull_request") is None


def read_view(blob: object) -> Optional[PullView]:
    """The fields the rules read, from a pull request REST object. A null body is
    an empty body, as the REST API returns it; any other wrong type is None."""
    if not isinstance(blob, dict):
        return None
    title = blob.get("title")
    body = blob.get("body", "")
    if body is None:
        body = ""
    user = blob.get("user")
    labels = blob.get("labels")
    if not isinstance(title, str) or not isinstance(body, str):
        return None
    if not isinstance(user, dict) or not isinstance(user.get("login"), str):
        return None
    if not isinstance(user.get("type"), str):
        return None
    if not isinstance(labels, list):
        return None
    names: List[str] = []
    for entry in labels:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return None
        names.append(entry["name"])
    head, base = blob.get("head"), blob.get("base")
    head_sha = head.get("sha") if isinstance(head, dict) else None
    base_sha = base.get("sha") if isinstance(base, dict) else None
    return PullView(
        title, body, user["login"], user["type"], names,
        author_id=reviews_mod.as_int(user.get("id")),
        head_sha=head_sha if isinstance(head_sha, str) and head_sha else None,
        base_sha=base_sha if isinstance(base_sha, str) and base_sha else None,
        changed_files=reviews_mod.as_int(blob.get("changed_files")))


def event_number(text: str) -> Optional[int]:
    """The pull request's number: top level for a `pull_request` event, inside
    `pull_request` for a `pull_request_review` event."""
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    number = reviews_mod.as_int(payload.get("number"))
    if number is None:
        nested = payload.get("pull_request")
        if isinstance(nested, dict):
            number = reviews_mod.as_int(nested.get("number"))
    return number


def csv(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def positive_int(value: str, default: int) -> Optional[int]:
    """`default` when `value` is blank; the integer when it is a positive one; else None."""
    if not value.strip():
        return default
    return int(value) if value.strip().isdigit() and int(value) > 0 else None


def policy_from_env(env: Dict[str, str]) -> Optional[ReviewPolicy]:
    """The review policy the workflow's inputs name, or None when one is malformed. A
    blank input is its default, never an empty list that would switch a rule off."""
    agent = positive_int(env.get("PR_HYGIENE_AGENT_BOT_ID", ""), DEFAULT_AGENT_BOT_ID)
    reviewer = positive_int(env.get("PR_HYGIENE_REVIEWER_BOT_ID", ""), DEFAULT_REVIEWER_BOT_ID)
    flag = env.get("PR_HYGIENE_DEPENDABOT_NEEDS_REVIEWER", "true").strip().lower() or "true"
    parts = csv(env.get("PR_HYGIENE_OWNER_ACCOUNT_IDS", ""))
    owner_ids = [i for i in (positive_int(part, 0) for part in parts) if i]
    if agent is None or reviewer is None or flag not in ("true", "false"):
        return None
    if len(owner_ids) != len(parts):
        return None
    ids = frozenset(owner_ids) or frozenset(DEFAULT_OWNER_ACCOUNT_IDS)
    logins = tuple(csv(env.get("PR_HYGIENE_OWNER_ACCOUNTS", ""))) or DEFAULT_OWNER_ACCOUNTS
    return ReviewPolicy(agent, reviewer, ids, logins, flag == "true")


def blocking_labels_from_env(env: Dict[str, str]) -> FrozenSet[str]:
    return frozenset(csv(env.get("PR_HYGIENE_OWNER_DECISION_LABELS", ""))) or OWNER_DECISION_LABELS


EXIT = {"pass": 0, "fail": 1, "refused": 2}


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in CHECKS:
        print("usage: pr_hygiene.py <" + " | ".join(CHECKS) + ">", file=sys.stderr)
        return 2
    check = args[0]
    token = os.environ.get("GH_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if not token or "/" not in repo or not event_path:
        print("REFUSED %s: the token, repository or event is missing" % check)
        return 2
    try:
        with open(event_path, encoding="utf-8") as handle:
            number = event_number(handle.read())
    except OSError:
        number = None
    if number is None:
        print("REFUSED %s: the event names no pull request number" % check)
        return 2
    view = read_view(fetch_json("%s/repos/%s/pulls/%d" % (API, repo, number), token))
    if view is None:
        print("REFUSED %s: could not read pull request #%d" % (check, number))
        return 2
    verdict = run_check(check, view, repo, number, token, dict(os.environ))
    label = {"pass": "PASS", "fail": "FAIL", "refused": "REFUSED"}[verdict.status]
    print("%s %s: %s" % (label, check, verdict.detail))
    return EXIT[verdict.status]


def run_check(check: str, view: PullView, repo: str, number: int, token: str,
              env: Dict[str, str]) -> Verdict:
    """The verdict of `check` for pull request `number`, reading what it needs."""
    if check == "names-issue":
        # No stored token is the default: the workspace is private, so the job's own
        # token cannot read its issues from another repository. Only a caller that
        # passes `issues_read_token` gets the existence check.
        issues_token = env.get("ISSUES_READ_TOKEN", "").strip()
        if not issues_token:
            return names_issue_verdict(view.author_login, view.author_type, view.title,
                                       view.body, repo, None)
        return names_issue_verdict(
            view.author_login, view.author_type, view.title, view.body, repo,
            lambda n: workspace_issue_exists(n, issues_token))
    if check == "owner-decision-label":
        return owner_decision_verdict(view.labels, blocking_labels_from_env(env))
    policy = policy_from_env(env)
    if policy is None:
        return Verdict("refused", "a bot id, an owner account id or the dependabot flag in "
                       "the workflow inputs is malformed")
    pull = "%s/repos/%s/pulls/%d" % (API, repo, number)

    def read_reviews() -> Optional[ParsedReviews]:
        pages = fetch_pages(pull + "/reviews", token)
        return None if pages is None else reviews_mod.parse_reviews(pages)

    if check == "reviewer-approval":
        return reviewer_approval_verdict(view, read_reviews, policy)

    def read_text(path: str, ref: str) -> Optional[str]:
        return fetch_text("%s/repos/%s/contents/%s?ref=%s" % (
            API, repo, urllib.parse.quote(path, safe="/"), urllib.parse.quote(ref, safe="")),
            token)

    if view.changed_files is not None and view.changed_files > FILES_API_CAP:
        return Verdict("refused", "%d files changed; the files API lists at most %d"
                       % (view.changed_files, FILES_API_CAP))
    pages = fetch_pages(pull + "/files", token)
    files = None if pages is None else parse_files(pages)
    if files is None:
        return Verdict("refused", "could not read the pull request's file list")
    return no_inline_markers_verdict(view, files, read_text, read_reviews, policy)


if __name__ == "__main__":
    sys.exit(main())
