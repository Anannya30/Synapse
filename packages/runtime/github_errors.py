"""Sanitized failures shared by GitHub REST, MCP and the worker."""

import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx


class GitHubError(Exception):
    """Do not include provider responses or credentials."""


class InstallationUnavailable(GitHubError):
    pass


class Reauthorize(GitHubError):
    pass


class Forbidden(GitHubError):
    pass


class Unavailable(GitHubError):
    def __init__(self, delay: int = 0):
        self.delay = delay
        super().__init__(
            "GitHub rate limit reached" if delay else "GitHub temporarily unavailable"
        )


def response_error(response: httpx.Response) -> GitHubError | None:
    status = response.status_code
    headers = response.headers
    if status in (403, 429) and (
        status == 429
        or "retry-after" in headers
        or headers.get("x-ratelimit-remaining") == "0"
    ):
        retry = headers.get("retry-after", "")
        now = datetime.now(UTC)
        try:
            if retry.isdecimal():
                seconds = int(retry)
            elif retry:
                seconds = math.ceil(
                    (parsedate_to_datetime(retry) - now).total_seconds()
                )
            else:
                seconds = math.ceil(int(headers["x-ratelimit-reset"]) - now.timestamp())
        except (ValueError, KeyError, OverflowError, TypeError):
            seconds = 60
        return Unavailable(max(1, min(seconds, 31536000)))
    if status == 401:
        return Reauthorize()
    if status == 408 or status >= 500:
        return Unavailable()
    if status >= 300:
        return Forbidden()
    return None


def explain(error: GitHubError) -> str:
    if isinstance(error, InstallationUnavailable):
        return (
            "GitHub is disconnected or the installation is unavailable. Connect GitHub."
        )
    if isinstance(error, Reauthorize):
        return "GitHub authorization expired or was revoked. Disconnect and reconnect GitHub."
    if isinstance(error, Unavailable):
        return str(error)
    return "GitHub repository or tool access denied. Check the selected repositories and read permissions."
