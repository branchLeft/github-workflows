"""GitHub REST over urllib, read only: paging, bounded rate-limit backoff, no redirects.

Any failure is an ApiError, and the token is sent only to the API base.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from email.message import Message
from typing import Protocol

from ledger_model import NotFoundError, PlanHasNoRulesError, RateLimitError, maybe, unreadable

API = "https://api.github.com"
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
MAX_PAGES = 60
RATE_RETRIES = 3
MAX_BACKOFF_SECONDS = 120.0
DEFAULT_BACKOFF_SECONDS = 30.0


class Api(Protocol):
    def get(self, path: str) -> object: ...

    def pages(self, path: str, key: str | None = None) -> list[object]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is refused, never followed: urllib would resend the Authorization header
    to whatever host the redirect names. It surfaces as an HTTPError."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def backoff_seconds(headers: Message) -> float:
    """How long GitHub asked us to wait: Retry-After, else the reset time, bounded."""
    after, reset = (headers.get(h, "").strip() for h in ("Retry-After", "X-RateLimit-Reset"))
    if after.isdigit():
        return min(float(after), MAX_BACKOFF_SECONDS)
    if reset.isdigit():
        return max(0.0, min(float(reset) - time.time(), MAX_BACKOFF_SECONDS))
    return DEFAULT_BACKOFF_SECONDS


def is_rate_limit(code: int, headers: Message) -> bool:
    """429, or a 403 that carries Retry-After or says the budget is spent. A 403 for a
    missing permission is not a rate limit and is never retried."""
    spent = headers.get("Retry-After") is not None or headers.get("X-RateLimit-Remaining") == "0"
    return code == 429 or (code == 403 and spent)


NO_RULES_PLAN = "Upgrade to GitHub Pro or make this repository public to enable this feature."


def _body(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _is_no_rules_plan(body: str) -> bool:
    """The exact message GitHub gives a plan with no branch rules, and no other answer."""
    try:
        decoded: object = json.loads(body)
    except ValueError:
        return False
    return isinstance(decoded, dict) and decoded.get("message") == NO_RULES_PLAN


class HttpApi:
    """GitHub REST, read only. Any failure is an ApiError, a redirect included, and the token
    is neither printed nor sent to any URL outside the base. A rate limit is waited out as
    GitHub asks, a bounded number of times, and then is a RateLimitError."""

    def __init__(
        self,
        token: str,
        base: str = API,
        timeout: float = 30.0,
        retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base, self._timeout, self._retries, self._sleep = (
            base.rstrip("/"),
            timeout,
            retries,
            sleep,
        )
        self._auth = {"Authorization": "Bearer " + token, "X-GitHub-Api-Version": "2022-11-28"}
        self._auth["Accept"] = "application/vnd.github+json"

    def _request(self, url: str) -> tuple[object, str]:
        if not url.startswith(self._base + "/"):
            unreadable("refused a URL outside the API base")
        label = "GET " + url[len(self._base) :].split("?", 1)[0]
        waits = tries = 0
        while True:
            request = urllib.request.Request(url, headers=self._auth)  # noqa: S310
            try:
                with _OPENER.open(request, timeout=self._timeout) as response:
                    raw = response.read().decode("utf-8")
                    return (json.loads(raw) if raw.strip() else None), str(
                        response.headers.get("Link", "")
                    )
            except urllib.error.HTTPError as error:
                body = _body(error)
                error.close()
                if is_rate_limit(error.code, error.headers):
                    if waits >= RATE_RETRIES:
                        msg = f"{label} is still rate limited after {waits} waits"
                        raise RateLimitError(msg) from error
                    waits += 1
                    self._sleep(backoff_seconds(error.headers))
                    continue
                if error.code == 403 and _is_no_rules_plan(body):
                    msg = f"{label} answered HTTP 403: {NO_RULES_PLAN}"
                    raise PlanHasNoRulesError(msg)
                if error.code == 404:
                    msg = f"{label} answered HTTP 404"
                    raise NotFoundError(msg)
                retry, failure = error.code >= 500, f"{label} answered HTTP {error.code}"
            except ValueError:
                retry, failure = False, f"{label} answered something that is not JSON"
            except OSError as error:
                retry, failure = True, f"{label} could not be read ({type(error).__name__})"
            if not retry or tries >= self._retries:
                unreadable(failure)
            tries += 1
            self._sleep(2.0 * tries)

    def get(self, path: str) -> object:
        return self._request(self._base + path)[0]

    def pages(self, path: str, key: str | None = None) -> list[object]:
        """Every item of a paginated list. `key` names the list inside an object answer
        (for example `check_runs`); without it the answer itself is the list."""
        url, items, where = self._base + path, [], path.split("?", 1)[0]
        total: int | None = None
        for _ in range(MAX_PAGES):
            parsed, link = self._request(url)
            if key is not None and total is None:
                total = maybe(parsed, "total_count", int)
            page = parsed if key is None else maybe(parsed, key, list)
            if not isinstance(page, list):
                unreadable(f"{where} answered a shape this tool cannot read")
            items += page
            if (match := LINK_NEXT_RE.search(link)) is None:
                if total is not None and total > len(items):
                    unreadable(
                        f"{where} counts {total} items but lists only {len(items)}: GitHub "
                        "caps a filtered search at 1,000 results, so a longer one is not read"
                    )
                return items
            url = match.group(1)
        unreadable(f"{where} has more pages than this tool will read")
