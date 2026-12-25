"""The errors the client raises.

An error's class comes from its HTTP status, because the API may add codes and asks callers to treat one they do not
know by its status.
"""


class PesuAuthError(Exception):
    """Any failure of a call to pesu-auth. Every other error here is a subclass.

    Attributes:
        message: What went wrong, for people to read. The API may reword it, so do not compare it.
        status: The HTTP status, or None when pesu-auth did not answer.
        code: The API's stable code for the error, such as `PROFILE_UNAVAILABLE`, or None when the answer had none.
        retry_after: How many seconds to wait before trying again, or None when the answer did not say.
        request_id: The ID to quote when reporting a problem, or None when the answer had none.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        retry_after: int | None = None,
        request_id: str | None = None,
    ) -> None:
        """Create the error.

        Args:
            message: What went wrong.
            status: The HTTP status of the answer.
            code: The API's code for the error.
            retry_after: How many seconds to wait before trying again.
            request_id: The ID of the request in pesu-auth's log.
        """
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.retry_after = retry_after
        self.request_id = request_id


class InvalidRequestError(PesuAuthError):
    """The request was not valid, such as an empty username. The message names what was wrong."""


class InvalidCredentialsError(PesuAuthError):
    """PESU Academy rejected the username or password."""


class RateLimitedError(PesuAuthError):
    """Too many requests, or too many failed logins for this username. Wait `retry_after` seconds."""


class UpstreamError(PesuAuthError):
    """PESU Academy could not be reached, or answered in a way pesu-auth could not use."""


class UnavailableError(PesuAuthError):
    """PESU Academy has been failing, or pesu-auth is busy. Wait `retry_after` seconds."""


class PesuAuthConnectionError(PesuAuthError):
    """No answer from pesu-auth: it could not be reached, or did not answer in time."""


ERRORS_BY_STATUS: dict[int, type[PesuAuthError]] = {
    400: InvalidRequestError,
    401: InvalidCredentialsError,
    422: UpstreamError,
    429: RateLimitedError,
    502: UpstreamError,
    503: UnavailableError,
    504: UpstreamError,
}
