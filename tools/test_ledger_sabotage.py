#!/usr/bin/env python3
"""Proves each guard of tools/ledger*.py by breaking it. Run: python3 tools/test_ledger_sabotage.py

For every guard, a copy of the tool is edited so the guard no longer holds and the unit tests
must go red; the unedited copy must then go green. A guard whose edit leaves the tests green is
a guard nothing tests, and an edit that no longer matches the source is a stale proof: both fail
this run. Nothing in the working tree is changed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
MODULES = (
    "ledger.py",
    "ledger_checks.py",
    "ledger_http.py",
    "ledger_model.py",
    "ledger_owners.py",
    "ledger_read.py",
    "ledger_rules.py",
)
# Imported unedited by ledger_owners.py: the CODEOWNERS matcher the owner-path rule judges with.
IMPORTED = ("codeowners_match.py",)
TESTS = "test_ledger.py"
TIMEOUT_SECONDS = 300
RULES, READ, CLI = "ledger_rules.py", "ledger_read.py", "ledger.py"
LEDGER_OWNERS = "ledger_owners.py"
HTTP = "ledger_http.py"
HTTP, CHECKS = "ledger_http.py", "ledger_checks.py"


class Sabotage(NamedTuple):
    module: str
    guard: str
    old: str
    new: str


S = Sabotage

SABOTAGES = (
    # --- the activity feed is the primary source -------------------------------------------
    S(RULES, "a direct push is a record", "self.record(Kind.NO_PR, text)", "pass"),
    S(
        RULES,
        "a force push, a deletion and a re-creation are records",
        'self.record(Kind.REWRITTEN, f"{what} by {who}; history may have changed.")',
        "pass",
    ),
    S(
        RULES,
        "a gap in the chain is reported",
        "if e.before != before.after and e.moment >= f.since:",
        "if False:",
    ),
    S(
        RULES,
        "a feed that does not reach the head is reported",
        "if f.feed_ok and f.feed and f.feed[-1].after != f.head:",
        "if False:",
    ),
    S(
        RULES,
        "an entry type this tool does not know is unreadable, not a merge",
        "elif e.kind not in MERGE_ACTIVITY:",
        "elif False:",
    ),
    S(
        RULES,
        "a merge commit that is not the pull request's merge result is a record",
        "elif known and e.after not in known:",
        "elif False:",
    ),
    S(
        READ,
        "only a merged pull request into the default branch is a route",
        'if maybe(item, "merged_at", str) and maybe(item, "base.ref", str) == f.branch:',
        "if True:",
    ),
    S(
        RULES,
        "the commit list cross-checks the feed",
        "if sha in covered or found is None:",
        "if True:",
    ),
    S(
        READ,
        "a merge that lands while the run reads is found by a second read of the feed",
        'if any(f.merged.get(at(c, "sha", str)) == [] for c in unknown):',
        "if False:",
    ),
    S(
        RULES,
        "an empty feed with commits in the window is not clean",
        "if f.feed_ok and report.activity_entries == 0 and report.commits > 0:",
        "if False:",
    ),
    S(
        READ,
        "a run last updated before the window is not read again",
        'if at_moment(found[i], "updated_at") >= f.since',
        "if True",
    ),
    S(
        READ,
        "the run listing reaches back the lookback before the window",
        "timedelta(hours=self._cfg.run_lookback_hours)",
        "timedelta(hours=0)",
    ),
    S(
        HTTP,
        "a 403 is the no-rules answer only with GitHub's exact message",
        "if error.code == 403 and _is_no_rules_plan(body):",
        "if False:",
    ),
    S(
        RULES,
        "an owner act is noted only with the owner's numeric id, not a login alone",
        "return bool(cfg.owner_ids) and identity_allowed(who, cfg.owners, cfg.owner_ids)",
        "return bool(cfg.owner_ids) and who is not None and who.login.casefold() in cfg.owners",
    ),
    S(
        RULES,
        "an owner act with no owner ids configured is not noted",
        "return bool(cfg.owner_ids) and identity_allowed(who, cfg.owners, cfg.owner_ids)",
        "return identity_allowed(who, cfg.owners, cfg.owner_ids)",
    ),
    S(
        READ,
        "the no-rules answer is a note, not an unreadable record",
        "        except PlanHasNoRulesError:\n",
        "        except ValueError:\n",
    ),
    S(
        READ,
        "the no-rules answer is a note only for a private repository",
        "            if f.private is not True:\n                raise\n",
        "            if False:\n                raise\n",
    ),
    S(
        HTTP,
        "a 403 with another message is not the no-rules answer",
        'return isinstance(decoded, dict) and decoded.get("message") == NO_RULES_PLAN',
        "return isinstance(decoded, dict)",
    ),
    S(
        READ,
        "a run with no updated time is unreadable, not read",
        'if at_moment(found[i], "updated_at") >= f.since',
        'if found[i].get("updated_at") is None or at_moment(found[i], "updated_at") >= f.since',
    ),
    S(
        HTTP,
        "a listing GitHub counts longer than it lists is unreadable",
        "if total is not None and total > len(items):",
        "if False:",
    ),
    S(
        CLI,
        "the lookback defaults to the window when the window is longer",
        'float(raw["run_lookback_hours"] or max(DEFAULT_LOOKBACK_HOURS, hours))',
        'float(raw["run_lookback_hours"] or DEFAULT_LOOKBACK_HOURS)',
    ),
    S(
        CLI,
        "the summary's first line counts the owner's own acts",
        'return f"No exceptions in {counts(report)}." + owner_sentence(report)',
        'return f"No exceptions in {counts(report)}."',
    ),
    S(RULES, "an owner act is counted", "self.report.owner_acts += 1", "pass"),
    S(
        RULES,
        "an owner push with an unverified commit is a record",
        "if is_owner_act(e.actor, self.cfg) and verified_all:",
        "if is_owner_act(e.actor, self.cfg):",
    ),
    S(
        RULES,
        "an owner-authored commit pushed by another account is a record",
        "if is_owner_act(e.actor, self.cfg) and verified_all:",
        'if verified_all and all(maybe(c, "author.login", str) == "owner-one" for c in commits or []):',
    ),
    S(
        RULES,
        "a lookalike login with the owner's id is not an owner act",
        "return bool(cfg.owner_ids) and identity_allowed(who, cfg.owners, cfg.owner_ids)",
        "return bool(cfg.owner_ids) and who is not None and who.id in cfg.owner_ids",
    ),
    S(
        RULES,
        "an owner login typed as a Bot is not an owner act",
        "return bool(cfg.owner_ids) and identity_allowed(who, cfg.owners, cfg.owner_ids)",
        "return bool(cfg.owner_ids) and who is not None and who.login.casefold() in cfg.owners and who.id in cfg.owner_ids",
    ),
    S(
        READ,
        "the window reaches the feed and the commit list",
        "self._since = now - timedelta(hours=cfg.window_hours)",
        "self._since = now - timedelta(hours=0)",
    ),
    # --- a read that fails is a record, never a skip -----------------------------------------
    S(
        READ,
        "a feed that cannot be read is a record, not an empty window",
        "partial(self._entries, f))\n        if got is not None:",
        "partial(self._entries, f), quiet=True)\n        if got is not None:",
    ),
    S(
        READ,
        "a commit list that cannot be read is a record",
        'listed = self._try(f, f"the commit list of {f.branch}", partial(self._commit_list, f, tail))',
        'listed = self._try(f, "", partial(self._commit_list, f, tail), quiet=True)',
    ),
    S(
        READ,
        "a repository that cannot be read is a record, not a skip",
        'info = self._try(f, "", partial(self._get, f, ""))',
        'info = self._try(f, "", partial(self._get, f, ""), quiet=True)',
    ),
    S(
        READ,
        "a workflow whose runs cannot be listed is a record",
        'runs = self._try(f, f"the runs of {workflow}", partial(self._runs, f, workflow)) or []',
        'runs = self._try(f, "", partial(self._runs, f, workflow), quiet=True) or []',
    ),
    S(
        READ,
        "a pull request that cannot be read is a record",
        'data = self._try(f, f"pull request #{number}", load, Subject(pr=number))',
        'data = self._try(f, "", load, Subject(pr=number), quiet=True)',
    ),
    S(READ, "every failed read is recorded", "if not quiet:", "if False:"),
    S(
        RULES,
        "a record that cannot be read is one unreadable record and the rest are judged",
        'self.lose(f"{what}: {error}", subject)',
        "pass",
    ),
    # --- approvals ---------------------------------------------------------------------------
    S(
        RULES,
        "an approval must be of the final head",
        "        and commit == head\n        and (",
        "        and True\n        and (",
    ),
    S(
        RULES,
        "an approval given after the merge approves nothing",
        "and sent is not None and sent <= merged:",
        "and sent is not None:",
    ),
    S(
        RULES,
        "an approval with no time is not counted",
        "and sent is not None and sent <= merged:",
        "and (sent is None or sent <= merged):",
    ),
    S(
        RULES,
        "a later change request or dismissal withdraws an approval",
        'DECISIVE_REVIEWS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})',
        'DECISIVE_REVIEWS = frozenset({"APPROVED"})',
    ),
    S(
        RULES,
        "the reviewer bot is identified by its numeric id",
        'return who.type == "Bot" and who.login == cfg.reviewer_login and who.id == cfg.reviewer_id',
        'return who.type == "Bot" and who.login == cfg.reviewer_login',
    ),
    S(
        RULES,
        "the reviewer bot is identified by type Bot",
        'return who.type == "Bot" and who.login == cfg.reviewer_login and who.id == cfg.reviewer_id',
        "return who.login == cfg.reviewer_login and who.id == cfg.reviewer_id",
    ),
    # --- who merged --------------------------------------------------------------------------
    S(
        RULES,
        "a merger must be on the allowed list",
        "if who is None or who.login.casefold() not in logins:",
        "if who is None:",
    ),
    # --- the owner paths: an agent's merge of a path CODEOWNERS gives the owner -------------
    S(
        RULES,
        "an agent's merge of an owned path with no owner approval is a record",
        "if touched and not owner_approved(pd.reviews, head, merged, self.cfg):",
        "if False:",
    ),
    S(
        RULES,
        "a path CODEOWNERS does not give to an owner is not a record",
        "if touched and not owner_approved(pd.reviews, head, merged, self.cfg):",
        "if not owner_approved(pd.reviews, head, merged, self.cfg):",
    ),
    S(
        RULES,
        "an owner approval counts only at the final head",
        'state == "APPROVED" and commit == head and identity_allowed(who, cfg.owners, cfg.owner_ids)',
        'state == "APPROVED" and identity_allowed(who, cfg.owners, cfg.owner_ids)',
    ),
    S(
        RULES,
        "the reviewer App's approval alone does not satisfy the owner-path rule",
        'state == "APPROVED" and commit == head and identity_allowed(who, cfg.owners, cfg.owner_ids)',
        'state == "APPROVED" and commit == head and (identity_allowed(who, cfg.owners, cfg.owner_ids) or is_reviewer_bot(who, cfg))',
    ),
    S(
        RULES,
        "a CODEOWNERS line that cannot be judged is unreadable, not clean",
        "if problem is not None:",
        "if False:",
    ),
    S(
        RULES,
        "a repository with no CODEOWNERS file gives no owner-path finding",
        "if owned.codeowners is None:",
        "if False:",
    ),
    S(
        RULES,
        "each owned path is counted in the finding",
        "paths = f\"{touched} owned path{'s' if touched != 1 else ''}\"",
        "paths = f\"1 owned path{'s' if touched != 1 else ''}\"",
    ),
    S(
        LEDGER_OWNERS,
        "a line the matcher cannot read is refused",
        "if not PATTERN_RE.match(tokens[0]) or not all(OWNER_RE.match(o) for o in tokens[1:]):",
        "if False:",
    ),
    S(
        READ,
        "only an agent App's merge is read for owners",
        'if data is None or not agent_merge(actor(data.pull, "merged_by"), self._cfg):',
        "if data is None:",
    ),
    S(
        READ,
        "a public repository is not read for owners",
        "        if f.private is False:\n            return",
        "        if False:\n            return",
    ),
    S(
        READ,
        "a repository whose privacy is unknown is unreadable for an agent merge",
        "        if f.private is None:",
        "        if False:",
    ),
    S(
        READ,
        "the base commit must exist before its CODEOWNERS file is read",
        'self._get(f, f"/commits/{base}")',
        "None",
    ),
    S(
        READ,
        "a pull request at the files cap is unreadable",
        "\n        if len(listed) >= MAX_FILES:",
        "\n        if False:",
    ),
    S(
        READ,
        "a rename counts the name the file had before",
        'if (old := maybe(item, "previous_filename", str)) is not None:',
        "if (old := None) is not None:",
    ),
    S(
        READ,
        "a missing CODEOWNERS file at one place ends the search there",
        "            except NotFoundError:\n                continue",
        "            except NotFoundError:\n                return None",
    ),
    S(
        READ,
        "a failed read of CODEOWNERS is unreadable, not no file",
        "            except NotFoundError:",
        "            except ValueError:",
    ),
    S(
        READ,
        "a CODEOWNERS answer that is not an inline base64 file is unreadable",
        'if at(blob, "type", str) != "file" or at(blob, "encoding", str) != "base64":',
        "if False:",
    ),
    S(
        HTTP,
        "a 404 is a not-found error, so a missing file is absence",
        "if error.code == 404:",
        "if False:",
    ),
    S(
        RULES,
        "an owner's merge is not judged for owned paths",
        "        if (owned := self.f.owners.get(n)) is not None:",
        "        if False:",
    ),
    S(
        RULES,
        "a merger's numeric id must match when ids are listed",
        "return who.type == wanted and (not ids or who.id in ids)",
        "return who.type == wanted",
    ),
    S(
        RULES,
        "a merger's account type must match its login",
        "return who.type == wanted and (not ids or who.id in ids)",
        "return not ids or who.id in ids",
    ),
    # --- checks as of the merge --------------------------------------------------------------
    S(
        CHECKS,
        "cancelled and timed-out checks are red",
        'RED_CONCLUSIONS = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})',
        'RED_CONCLUSIONS = frozenset({"failure"})',
    ),
    S(
        CHECKS,
        "a check not finished at the merge is red",
        'if status != "completed" or done is None or done > merged:',
        "if False:",
    ),
    S(
        CHECKS,
        "a re-run after the merge cannot hide a red run",
        "if rank[0] <= merged and (key not in runs or rank > runs[key][0]):",
        "if key not in runs or rank > runs[key][0]:",
    ),
    S(
        CHECKS,
        "a status that was not success at the merge is red",
        'if c in judged and s != "success"]',
        "if False]",
    ),
    S(
        RULES,
        "a merge with no check and no status is an exception",
        "elif considered == 0:",
        "elif False:",
    ),
    # --- the required checks -----------------------------------------------------------------
    S(
        READ,
        "the required checks are read from the branch's rules",
        'f.required = rules or Required(None, False, "the required checks could not be read")',
        'f.required = Required(None, False, "not read")',
    ),
    S(
        CHECKS,
        "a check that is not required never raises red-at-merge",
        "if required is not None and title not in required:",
        "if False:",
    ),
    S(
        CHECKS,
        "a status that is not required never raises red-at-merge",
        "judged = contexts if required is None else contexts & required",
        "judged = contexts",
    ),
    S(
        CHECKS,
        "a required check with no run is red",
        'red += [f"{n} (required check missing)" for n in sorted(missing)]',
        "red += []",
    ),
    S(
        READ,
        "every required-status-checks rule counts, not only the last",
        "contexts |= {",
        "contexts = {",
    ),
    S(
        CHECKS,
        "without a required list a cancelled matrix stub is ignored",
        'required is not None or result != "cancelled" or UNEXPANDED not in title',
        "True",
    ),
    S(
        CHECKS,
        "without a required list a check that ended green by the time of reading is clean",
        'if required is not None or not (status == "completed" and result == "success"):',
        "if True:",
    ),
    # --- the merge queue ---------------------------------------------------------------------
    S(
        READ,
        "a merge queue is recognised from the branch's rules",
        'queue |= kind == "merge_queue"',
        "pass",
    ),
    S(
        READ,
        "under a merge queue the required checks are read at the merge commit",
        "if f.required.queue and f.required.contexts is not None:",
        "if False:",
    ),
    S(
        READ,
        "a queued pull request with no merge commit is unreadable",
        'sha = at(pull, "merge_commit_sha", str)',
        'sha = maybe(pull, "merge_commit_sha", str) or sha',
    ),
    # --- deployments -------------------------------------------------------------------------
    S(
        RULES,
        "a deployment to an ungated environment is checked for its commit",
        "if not f.on_branch[head]:",
        "if reasons and not f.on_branch[head]:",
    ),
    S(
        RULES,
        "a deployment of a commit that is not on the default branch is reported",
        "if not f.on_branch[head]:",
        "if False:",
    ),
    S(
        READ,
        "a commit is on the branch only when the comparison says identical or behind",
        'f.on_branch[head] = status in {"identical", "behind"}',
        "f.on_branch[head] = True",
    ),
    S(
        RULES,
        "an approval by an account outside the allowed list is reported",
        'if not approver_allowed(who := actor(a, "user"), self.cfg):',
        "if False:",
    ),
    S(
        READ,
        "both environment endpoints are read, so a custom rule is seen",
        'self._get(f, tail + "/deployment_protection_rules"),',
        '{"custom_deployment_protection_rules": []},',
    ),
    S(
        CHECKS,
        "an enabled custom rule is a gate",
        'for rule in customs if at(rule, "enabled", bool)]',
        "for rule in customs if False]",
    ),
    S(
        CHECKS,
        "a protection rule of a type this tool does not know is read as a gate",
        "elif kind not in UNGATED_RULES:",
        "elif False:",
    ),
    S(
        CHECKS,
        "a branch policy alone is not a gate",
        'UNGATED_RULES = frozenset({"branch_policy", "wait_timer"})',
        'UNGATED_RULES = frozenset({"wait_timer"})',
    ),
    S(
        RULES,
        "a gated environment with no approval is reported",
        "            if reasons:",
        "            if False:",
    ),
    S(
        READ,
        "an environment that must be gated is checked",
        "for env in self._cfg.gated_environments.get(f.repo, ()):",
        "for env in ():",
    ),
    S(
        RULES,
        "an environment found ungated is reported",
        "        if not reasons:",
        "        if False:",
    ),
    S(
        READ,
        "only a deployment the gate let start counts",
        "if ours and states & STARTED_STATES and env not in deployed:",
        "if ours and env not in deployed:",
    ),
    S(
        READ,
        "a deployment belongs to the run its status log names",
        'ours = any(m is not None and int(m.group(1)) == at(run, "id", int) for m in logs)',
        "ours = True",
    ),
    S(
        READ,
        "a manual dispatch of any ref is read",
        """for query in (f"branch={quote(f.branch, safe='')}", "event=workflow_dispatch"):""",
        """for query in (f"branch={quote(f.branch, safe='')}",):""",
    ),
    S(READ, "deployments are counted", "f.deployments += len(runs)", "f.deployments += 0"),
    # --- the unreviewed bot merge exemption ---------------------------------------------------
    S(
        RULES,
        "the exemption is refused in any other repository",
        "if exemption is None or changes is None or repo != exemption.repo:",
        "if exemption is None or changes is None:",
    ),
    S(
        RULES,
        "the exemption is refused for any App but the named one",
        "if not bot_merge_app(merger, exemption):",
        "if False:",
    ),
    S(
        RULES,
        "the exemption is refused for a head branch without the named prefix",
        'if not (maybe(pull, "head.ref", str) or "").startswith(exemption.head_prefix):',
        "if False:",
    ),
    S(
        RULES,
        "the exemption is refused for a file that is not on the listed paths",
        "and listed_path(c.filename, exemption.paths)",
        "and True",
    ),
    S(
        RULES,
        "the exemption is refused for an added or removed file",
        'c.status == "modified" and c.previous is None and',
        "c.previous is None and",
    ),
    S(
        RULES,
        "the exemption is refused for a modified file that carries a previous name",
        'c.status == "modified" and c.previous is None and',
        'c.status == "modified" and',
    ),
    # --- the network -------------------------------------------------------------------------
    S(
        HTTP,
        "a 429 is waited out, not failed",
        "return code == 429 or (code == 403 and spent)",
        "return code == 403 and spent",
    ),
    S(
        READ,
        "a rate limit ends the repository",
        "        except RateLimitError:\n            raise\n",
        "        except RateLimitError:\n            return None\n",
    ),
    S(
        RULES,
        "a repository a rate limit stopped is judged on nothing",
        "        if f.stopped:\n            return report",
        "        if False:\n            return report",
    ),
    S(
        HTTP,
        "Retry-After is honoured",
        "return min(float(after), MAX_BACKOFF_SECONDS)",
        "return 0.0",
    ),
    S(HTTP, "a wait is bounded", "MAX_BACKOFF_SECONDS = 120.0", "MAX_BACKOFF_SECONDS = 1e9"),
    S(
        HTTP,
        "a redirect is refused, not followed with the token",
        "_OPENER = urllib.request.build_opener(_NoRedirect())",
        "_OPENER = urllib.request.build_opener()",
    ),
    S(
        HTTP,
        "the token goes only to the API base",
        'if not url.startswith(self._base + "/"):',
        "if False:",
    ),
    S(HTTP, "every page of a list is read", "url = match.group(1)", "return items"),
    # --- the output --------------------------------------------------------------------------
    S(CLI, "any exception makes the run exit non-zero", "return 1 if found else 0", "return 0"),
    S(
        CLI,
        "the window is bounded",
        "if not 0 < hours <= MAX_WINDOW_HOURS:",
        "if False:",
    ),
)


def run_tests(directory: Path) -> int:
    done = subprocess.run(  # noqa: S603
        [sys.executable, TESTS, "-f"],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    return done.returncode


def main() -> int:
    sources = {name: (HERE / name).read_text(encoding="utf-8") for name in MODULES}
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        shutil.copy(HERE / TESTS, directory / TESTS)
        for name in IMPORTED:
            shutil.copy(HERE / name, directory / name)
        for name, text in sources.items():
            (directory / name).write_text(text, encoding="utf-8")
        for sabotage in SABOTAGES:
            source = sources[sabotage.module]
            if source.count(sabotage.old) != 1:
                places = source.count(sabotage.old)
                failures.append(
                    f"STALE   {sabotage.guard}: the edit matches {places} places, not 1"
                )
                continue
            broken = directory / sabotage.module
            broken.write_text(source.replace(sabotage.old, sabotage.new), encoding="utf-8")
            if run_tests(directory) == 0:
                failures.append(f"GREEN   {sabotage.guard}: the tests passed with the guard broken")
            else:
                print(f"RED     {sabotage.guard}")
            broken.write_text(source, encoding="utf-8")
        if run_tests(directory) != 0:
            failures.append("RED     the unedited tool: the tests fail")
        else:
            print("GREEN   the unedited tool")
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
