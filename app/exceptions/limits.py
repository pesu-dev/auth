"""Custom exception classes for requests turned away before they reach PESU Academy.

Each carries a Retry-After header saying how long to wait. All errors inherit from PESUAcademyError.
"""

import math
from typing import Literal

from app.exceptions.base import ErrorCode, PESUAcademyError

# The limits a request can reach: the values of rate_limited_total's limit label
RateLimit = Literal["ip", "failed_logins", "logins_in_progress"]


def _retry_after_header(seconds: float) -> dict[str, str]:
    """Build the Retry-After header for a wait of some seconds.

    Args:
        seconds (float): How long the caller should wait.

    Returns:
        dict[str, str]: The header. Its value is whole seconds, rounded up so a caller who waits that long
            is not turned away again, and at least 1 so a caller never retries at once.
    """
    return {"Retry-After": str(max(1, math.ceil(seconds)))}


class RateLimitError(PESUAcademyError):
    """Raised when a client, or the failed logins for a username, have reached their rate limit."""

    code: ErrorCode = "RATE_LIMITED"

    def __init__(
        self,
        message: str = "Too many requests. Please try again later.",
        *,
        limit: RateLimit,
        retry_after: float,
        detail: str | None = None,
    ) -> None:
        """Initialize the RateLimitError.

        Args:
            message (str): What the caller is told.
            limit (RateLimit): Which limit was reached, for the metrics. The caller is not told.
            retry_after (float): Seconds until the limit lets the request through, for the Retry-After header.
            detail (str | None): What the log is told: the username and which limit was reached. Never an IP
                address, which is personal data.
        """
        super().__init__(message, status_code=429, headers=_retry_after_header(retry_after), detail=detail)
        self.limit = limit


class UpstreamUnavailableError(PESUAcademyError):
    """Raised when the circuit breaker in front of the login to PESU Academy is open, or its trial is running.

    No call is made. Its subclass ProfileUnavailableError is the same for the profile call's breaker.
    """

    code: ErrorCode = "UPSTREAM_UNAVAILABLE"

    def __init__(
        self,
        message: str = "PESU Academy is currently unavailable. Please try again later.",
        *,
        retry_after: float,
        detail: str | None = None,
    ) -> None:
        """Initialize the UpstreamUnavailableError.

        Args:
            message (str): What the caller is told.
            retry_after (float): Seconds until the breaker lets a request through again.
            detail (str | None): What the log is told.
        """
        super().__init__(message, status_code=503, headers=_retry_after_header(retry_after), detail=detail)


class ProfileUnavailableError(UpstreamUnavailableError):
    """Raised when the circuit breaker in front of PESU Academy's profile call is open, or its trial is running.

    Only a login that asks for the profile is turned away: the login call has a breaker of its own, so a
    login without the profile is still let through, and the message says so.
    """

    code: ErrorCode = "PROFILE_UNAVAILABLE"

    def __init__(
        self,
        message: str = (
            "PESU Academy cannot return profiles right now. Please try again later, or log in without the profile."
        ),
        *,
        retry_after: float,
        detail: str | None = None,
    ) -> None:
        """Initialize the ProfileUnavailableError.

        Args:
            message (str): What the caller is told.
            retry_after (float): Seconds until the profile call's breaker lets a request through again.
            detail (str | None): What the log is told.
        """
        super().__init__(message, retry_after=retry_after, detail=detail)


class ServerBusyError(PESUAcademyError):
    """Raised when too many logins are already talking to PESU Academy for another to start in time."""

    code: ErrorCode = "SERVER_BUSY"

    def __init__(
        self,
        message: str = "The server is busy. Please try again later.",
        *,
        retry_after: float,
        detail: str | None = None,
    ) -> None:
        """Initialize the ServerBusyError.

        Args:
            message (str): What the caller is told.
            retry_after (float): Seconds to wait before trying again.
            detail (str | None): What the log is told.
        """
        super().__init__(message, status_code=503, headers=_retry_after_header(retry_after), detail=detail)
