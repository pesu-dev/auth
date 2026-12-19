"""Custom exception classes for requests turned away before they reach PESU Academy.

Each carries a Retry-After header saying how long to wait. All errors inherit from PESUAcademyError.
"""

import math

from app.exceptions.base import PESUAcademyError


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

    def __init__(
        self,
        message: str = "Too many requests. Please try again later.",
        *,
        retry_after: float,
        detail: str | None = None,
    ) -> None:
        """Initialize the RateLimitError.

        Args:
            message (str): What the caller is told.
            retry_after (float): Seconds until the limit lets the request through, for the Retry-After header.
            detail (str | None): What the log is told: the username and which limit was reached. Never an IP
                address, which is personal data.
        """
        super().__init__(message, status_code=429, headers=_retry_after_header(retry_after), detail=detail)


class UpstreamUnavailableError(PESUAcademyError):
    """Raised when the circuit breaker in front of PESU Academy is open, or its trial is running, so no call is made."""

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


class ServerBusyError(PESUAcademyError):
    """Raised when too many logins are already talking to PESU Academy for another to start in time."""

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
