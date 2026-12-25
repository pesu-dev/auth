"""The clients: PesuAuth, and AsyncPesuAuth for asyncio."""

import dataclasses
import json
import re
from collections.abc import Iterable, Mapping
from types import TracebackType
from typing import Any, Literal, Self, TypeVar, overload

import httpx2

from pesu_auth_client._errors import ERRORS_BY_STATUS, PesuAuthConnectionError, PesuAuthError
from pesu_auth_client._models import Health, Login, Profile, ProfileField

DEFAULT_BASE_URL = "https://pesuauth.onrender.com"
# A sign-in takes seconds when PESU Academy is slow, and httpx2 gives up after 5 by default
DEFAULT_TIMEOUT = 30.0
JSON_HEADERS = {"Content-Type": "application/json"}

Model = TypeVar("Model", Health, Login, Profile)


@dataclasses.dataclass(frozen=True, kw_only=True)
class LoginWithProfile(Login):
    """A successful login for which the profile was requested."""

    profile: Profile


def _snake_case(name: str) -> str:
    return re.sub(r"(?=[A-Z])", "_", name).lower()


def _camel_case(name: str) -> str:
    return re.sub(r"_([a-z])", lambda match: match[1].upper(), name)


def _build(model: type[Model], body: Mapping[str, Any]) -> Model:
    """Fill a model from the API's JSON, leaving out what this version of the client does not know."""
    known = {field.name for field in dataclasses.fields(model)}
    return model(**{_snake_case(name): value for name, value in body.items() if _snake_case(name) in known})


def _login_body(username: str, password: str, profile: bool, fields: Iterable[ProfileField] | None) -> bytes:
    body: dict[str, Any] = {"username": username, "password": password, "profile": profile}
    if fields is not None:
        body["fields"] = [_camel_case(name) for name in fields]
    # Escaped to ASCII, so that text UTF-8 cannot hold is for the API to reject. Encoding it here would raise an error
    # that carries the whole body, password included.
    return json.dumps(body).encode("ascii")


def _read_json(response: httpx2.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _error(response: httpx2.Response) -> PesuAuthError:
    """Turn an answer that is not a success into the error to raise."""
    body = _read_json(response)
    code, message = body.get("code"), body.get("message")
    retry_after = response.headers.get("Retry-After", "")
    details: dict[str, Any] = {
        "status": response.status_code,
        "retry_after": int(retry_after) if re.fullmatch(r"[0-9]+", retry_after) else None,
        "request_id": response.headers.get("X-Request-ID"),
    }
    if not isinstance(code, str) or not isinstance(message, str):
        # Not from pesu-auth itself, such as its host's own page while it is down
        return PesuAuthError(f"Unexpected answer with status {response.status_code}", **details)
    return ERRORS_BY_STATUS.get(response.status_code, PesuAuthError)(message, code=code, **details)


def _read_login(response: httpx2.Response, with_profile: bool) -> Login:
    if response.status_code != httpx2.codes.OK:
        raise _error(response)
    body = _read_json(response)
    profile = body.pop("profile", None)
    try:
        login = _build(Login, body)
    except TypeError:
        raise _error(response) from None
    if not with_profile:
        return login
    if not isinstance(profile, dict):
        raise _error(response)
    return LoginWithProfile(
        message=login.message, status=login.status, timestamp=login.timestamp, profile=_build(Profile, profile)
    )


def _read_health(response: httpx2.Response) -> Health:
    if response.status_code != httpx2.codes.OK:
        raise _error(response)
    try:
        return _build(Health, _read_json(response))
    except TypeError:
        raise _error(response) from None


def _connection_error(error: httpx2.RequestError) -> PesuAuthConnectionError:
    problem = "pesu-auth did not answer in time" if isinstance(error, httpx2.TimeoutException) else "The request failed"
    return PesuAuthConnectionError(f"{problem}: {type(error).__name__}")


class PesuAuth:
    """A client for pesu-auth. Use it in a `with` block, or call `close()` when done.

    One client can be shared by the threads of an application, and reuses its connections.
    """

    def __init__(self, base_url: str = DEFAULT_BASE_URL, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        """Create a client.

        Args:
            base_url: Where pesu-auth runs. Defaults to the public service.
            timeout: How many seconds to wait for pesu-auth before giving up.
        """
        self._http = httpx2.Client(base_url=base_url, timeout=timeout)

    def __enter__(self) -> Self:
        """Start a `with` block."""
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close the client at the end of a `with` block."""
        self.close()

    def close(self) -> None:
        """Close the client's connections."""
        self._http.close()

    @overload
    def authenticate(
        self, username: str, password: str, *, profile: Literal[True], fields: Iterable[ProfileField] | None = None
    ) -> LoginWithProfile: ...

    @overload
    def authenticate(
        self, username: str, password: str, *, profile: bool = False, fields: Iterable[ProfileField] | None = None
    ) -> Login: ...

    def authenticate(
        self, username: str, password: str, *, profile: bool = False, fields: Iterable[ProfileField] | None = None
    ) -> Login:
        """Sign a student in to PESU Academy.

        It is never retried: pesu-auth limits logins, and locks a username out for a while after a few failed ones.

        Args:
            username: The student's SRN, PRN, email address or phone number.
            password: The student's password.
            profile: Whether to also fetch the student's profile, which takes longer.
            fields: Which profile fields to fetch, by their names in `Profile`. Defaults to all of them. Only for a
                call with `profile=True`.

        Returns:
            The login, with the profile if it was requested.

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            PesuAuthError: If the call fails in any other way. Its subclasses say how.
        """
        body = _login_body(username, password, profile, fields)
        return _read_login(self._send("POST", "/authenticate", body), profile)

    def health(self) -> Health:
        """Ask whether pesu-auth is running, and which version.

        Returns:
            The state of the service.

        Raises:
            PesuAuthError: If the call fails.
        """
        return _read_health(self._send("GET", "/health"))

    def _send(self, method: str, path: str, body: bytes | None = None) -> httpx2.Response:
        try:
            return self._http.request(method, path, content=body, headers=JSON_HEADERS)
        except httpx2.RequestError as error:
            failure = _connection_error(error)
        # Outside the except block, so that it does not carry httpx2's error, which holds the request and its password
        raise failure


class AsyncPesuAuth:
    """`PesuAuth` for asyncio. Use it in an `async with` block, or call `aclose()` when done."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        """Create a client.

        Args:
            base_url: Where pesu-auth runs. Defaults to the public service.
            timeout: How many seconds to wait for pesu-auth before giving up.
        """
        self._http = httpx2.AsyncClient(base_url=base_url, timeout=timeout)

    async def __aenter__(self) -> Self:
        """Start an `async with` block."""
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Close the client at the end of an `async with` block."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the client's connections."""
        await self._http.aclose()

    @overload
    async def authenticate(
        self, username: str, password: str, *, profile: Literal[True], fields: Iterable[ProfileField] | None = None
    ) -> LoginWithProfile: ...

    @overload
    async def authenticate(
        self, username: str, password: str, *, profile: bool = False, fields: Iterable[ProfileField] | None = None
    ) -> Login: ...

    async def authenticate(
        self, username: str, password: str, *, profile: bool = False, fields: Iterable[ProfileField] | None = None
    ) -> Login:
        """Sign a student in to PESU Academy, as `PesuAuth.authenticate` does.

        Args:
            username: The student's SRN, PRN, email address or phone number.
            password: The student's password.
            profile: Whether to also fetch the student's profile, which takes longer.
            fields: Which profile fields to fetch, by their names in `Profile`. Defaults to all of them. Only for a
                call with `profile=True`.

        Returns:
            The login, with the profile if it was requested.

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            PesuAuthError: If the call fails in any other way. Its subclasses say how.
        """
        body = _login_body(username, password, profile, fields)
        return _read_login(await self._send("POST", "/authenticate", body), profile)

    async def health(self) -> Health:
        """Ask whether pesu-auth is running, and which version.

        Returns:
            The state of the service.

        Raises:
            PesuAuthError: If the call fails.
        """
        return _read_health(await self._send("GET", "/health"))

    async def _send(self, method: str, path: str, body: bytes | None = None) -> httpx2.Response:
        try:
            return await self._http.request(method, path, content=body, headers=JSON_HEADERS)
        except httpx2.RequestError as error:
            failure = _connection_error(error)
        # Outside the except block, for the same reason as in PesuAuth
        raise failure
