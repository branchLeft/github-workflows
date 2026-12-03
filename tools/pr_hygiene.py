#!/usr/bin/env python3
"""The two pull-request hygiene checks: the issue named, and no owner decision.

    names-issue           the title or body names a branchLeft/workspace issue
                          as a trailer (`Refs` or a closing word), and that
                          issue exists and is not a pull request
    owner-decision-label  the pull request carries no owner-decision label

Both mirror the workspace's merge gates 9 and 7 in
`.claude/hooks/programme_merge.py`, and the trailer parser is a port of
`.claude/hooks/ties.py`. Where this file and those disagree, theirs is the
rule and this file is the bug.

The pull request is read live from the REST API, not from the event payload:
a label added or removed after the run started must be seen, as the merge
gate sees it. The title and body are data. They never reach a shell, and
nothing here is evaluated.

Environment:

    GH_TOKEN            a token that reads the pull request (github.token)
    ISSUES_READ_TOKEN   optional; a token that reads branchLeft/workspace
                        issues. Falls back to GH_TOKEN, which reads the
                        workspace only from inside it.
    GITHUB_REPOSITORY   owner/repo of the pull request (set by the runner)
    GITHUB_EVENT_PATH   the event payload, read for the pull request number

Exit status: 0 pass, 1 the check failed, 2 refused: an input was missing or
an answer could not be read. A refusal is never a pass.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple

CHECKS = ("names-issue", "owner-decision-label")
API = "https://api.github.com"
ORG = "branchLeft"
WORKSPACE = "workspace"
DEPENDABOT_LOGIN = "dependabot[bot]"
# The labels the merge gate refuses on: GitHub label names fold case, so the
# comparison is case-insensitive. Changing this set is a change to the gate.
OWNER_DECISION_LABELS = frozenset({"needs-rob-judgment", "owner:decision"})
NAMES_NO_ISSUE = (
    "This pull request names no issue: a pull request names a workspace "
    'issue, "Refs branchLeft/workspace#N" in its body for a part or '
    '"Closes branchLeft/workspace#N" on the last part.'
)

FetchJSON = Callable[[str, str], Optional[object]]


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
                        repo: str, issue_exists: Callable[[int], Optional[bool]]) -> Verdict:
    """Gate 9. `issue_exists` answers True for an issue, False for a pull request
    or a different answer, and None when the answer cannot be read."""
    if author_login == DEPENDABOT_LOGIN and author_type == "Bot":
        return Verdict("pass", "opened by Dependabot: it belongs to the week's dependency issue")
    home = (repo or "").partition("/")[2]
    refs, closes = parse_ties(title, body, home)
    named = sorted({int(key.partition("#")[2]) for key in refs + closes
                    if key.partition("#")[0] == WORKSPACE})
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


def owner_decision_verdict(labels: List[str]) -> Verdict:
    """Gate 7: refuse while any owner-decision label is on the pull request."""
    wanted = {name.casefold() for name in OWNER_DECISION_LABELS}
    blocked = sorted(n for n in labels if n.casefold() in wanted)
    if blocked:
        return Verdict("fail", "carries %s; the owner decides these, and the check passes "
                       "once the label is removed" % ", ".join(blocked))
    return Verdict("pass", "no owner-decision label")


# --- reads from GitHub ------------------------------------------------------

def fetch_json(url: str, token: str) -> Optional[object]:
    """GET `url` as JSON with `token`. Any failure is None. The token is never
    printed, and a failed read is never a pass."""
    request = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            parsed: object = json.loads(response.read().decode("utf-8"))
            return parsed
    except (OSError, ValueError):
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
    return PullView(title, body, user["login"], user["type"], names)


def event_number(text: str) -> Optional[int]:
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    number = payload.get("number")
    if isinstance(number, bool) or not isinstance(number, int):
        return None
    return number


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
    if check == "names-issue":
        issues_token = os.environ.get("ISSUES_READ_TOKEN") or token
        verdict = names_issue_verdict(
            view.author_login, view.author_type, view.title, view.body, repo,
            lambda n: workspace_issue_exists(n, issues_token))
    else:
        verdict = owner_decision_verdict(view.labels)
    label = {"pass": "PASS", "fail": "FAIL", "refused": "REFUSED"}[verdict.status]
    print("%s %s: %s" % (label, check, verdict.detail))
    return EXIT[verdict.status]


if __name__ == "__main__":
    sys.exit(main())
