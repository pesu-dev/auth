"""Base exception class for PESUAcademy."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

# Every code an error body can carry. Callers branch on them, so a code is only ever added, never renamed or reused
ErrorCode = Literal[
    "VALIDATION_ERROR",
    "REQUEST_BODY_PARSE_ERROR",
    "INVALID_CREDENTIALS",
    "METRICS_TOKEN_INVALID",
    "ROUTE_NOT_FOUND",
    "METHOD_NOT_ALLOWED",
    "PROFILE_PARSE_ERROR",
    "RATE_LIMITED",
    "INTERNAL_ERROR",
    "UPSTREAM_ERROR",
    "PROFILE_FETCH_ERROR",
    "UPSTREAM_UNAVAILABLE",
    "PROFILE_UNAVAILABLE",
    "SERVER_BUSY",
    "HTTP_ERROR",
]


class PESUAcademyError(Exception):
    """Base class for all PESU Academy-related errors. Each subclass sets a code of its own."""

    code: ErrorCode = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        status_code: int,
        headers: Mapping[str, str] | None = None,
        detail: str | None = None,
        code: ErrorCode | None = None,
    ) -> None:
        """Initialize the PESUAcademyError.

        Args:
            message (str): What the caller is told, in the response body. Keep it to the documented,
                fixed text. Callers branch on the code, not on this.
            status_code (int): The HTTP status of the response.
            headers (Mapping[str, str] | None): Extra response headers, if any.
            detail (str | None): What the log is told instead: the specifics, such as the username and
                what PESU Academy answered. Never sent to the caller.
            code (ErrorCode | None): The code in the response body, when it is not the class's own.
        """
        if code is not None:
            self.code = code
        self.message = message
        self.detail = detail
        self.status_code = status_code
        # Only some errors need these: the 401 from /metrics carries WWW-Authenticate, and a 429 or 503
        # carries Retry-After. None for every other error, and JSONResponse accepts None, so the handler
        # passes it through unconditionally.
        self.headers = headers
        super().__init__(self.message)

    def __str__(self) -> str:
        """Return a string representation of the error, with its detail when it has one."""
        return f"{self.__class__.__name__}: {self.detail or self.message}"
