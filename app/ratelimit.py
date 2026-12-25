"""Rate limits for /authenticate: per client IP address, and per username for failed logins.

Without them anyone can guess passwords against any student's account through this service, as fast
as PESU Academy answers, and if PESU notices it may block the one address every pesu-auth login
comes from. Both limits are checked before anything is sent to PESU.

The counts live in this process's memory, which is right for a service that runs as one process. A
key whose last hit is a window old no longer counts, and is dropped the next time its limiter counts
a hit; there are at most `MAX_KEYS` of each, so memory stays bounded however many clients there are.
An IP address is personal data: it is used only as a key here, and never logged, returned or put in
a metric label.

Settings are read from the environment once, when this module is imported, so that a bad value
stops the app from starting rather than surfacing on some later request.
"""

from __future__ import annotations

import ipaddress
import os
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from typing import TYPE_CHECKING, overload

from app.exceptions.authentication import AuthenticationError
from app.exceptions.limits import RateLimitError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from fastapi import Request

# Keys each limiter remembers at most. Past it, the key that has been quiet longest is forgotten.
MAX_KEYS = 10_000
# The key for requests whose client address is unknown, which then share one limit between them
UNKNOWN_CLIENT = "unknown"
# Retry-After for a username turned away only because enough of its logins are already in progress:
# they finish within seconds, and a success clears the username's failures
IN_FLIGHT_RETRY_AFTER_SECONDS = 1
# The hosted environments, which run behind proxies, so the client address has to come from X-Forwarded-For
PROXIED_ENVIRONMENTS = ("staging", "production")


# With a whole-number default the setting always has a value, so the limiters can take it as an int
@overload
def _whole_number(name: str, raw: str | None, *, default: int, minimum: int) -> int: ...
@overload
def _whole_number(name: str, raw: str | None, *, default: None, minimum: int) -> int | None: ...
def _whole_number(name: str, raw: str | None, *, default: int | None, minimum: int) -> int | None:
    """Read a setting that is a whole number.

    Args:
        name (str): The environment variable, for the error message.
        raw (str | None): Its value, or None when it is unset.
        default (int | None): The value when it is unset.
        minimum (int): The smallest value allowed.

    Returns:
        int | None: The value, or the default when it is unset.

    Raises:
        ValueError: If it is set to anything but a whole number of at least `minimum`, blank included.
    """
    if raw is None:
        return default
    value = None
    # Digits only: int() would also take a sign, spaces, underscores and other scripts' digits
    if raw.isascii() and raw.isdigit():
        try:
            value = int(raw)
        except ValueError:
            # More digits than Python converts at once
            value = None
    if value is None or value < minimum:
        raise ValueError(f"{name} must be a whole number of at least {minimum}, not {raw!r}")
    return value


# Each read with a literal os.environ.get, which is how tests/unit/test_docs.py finds the variables
# the configuration table in docs/development.md must list
IP_RATE_LIMIT = _whole_number(
    "PESU_AUTH_IP_RATE_LIMIT", os.environ.get("PESU_AUTH_IP_RATE_LIMIT"), default=20, minimum=0
)
IP_RATE_WINDOW_SECONDS = _whole_number(
    "PESU_AUTH_IP_RATE_WINDOW_SECONDS", os.environ.get("PESU_AUTH_IP_RATE_WINDOW_SECONDS"), default=60, minimum=1
)
USERNAME_FAILURE_LIMIT = _whole_number(
    "PESU_AUTH_USERNAME_FAILURE_LIMIT", os.environ.get("PESU_AUTH_USERNAME_FAILURE_LIMIT"), default=5, minimum=0
)
USERNAME_FAILURE_WINDOW_SECONDS = _whole_number(
    "PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS",
    os.environ.get("PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS"),
    default=900,
    minimum=1,
)
# None when unset, which require_trusted_proxies refuses in staging and production, where it must be set
TRUSTED_PROXIES = _whole_number(
    "PESU_AUTH_TRUSTED_PROXIES", os.environ.get("PESU_AUTH_TRUSTED_PROXIES"), default=None, minimum=0
)


class SlidingWindowLimiter:
    """Allows each key at most `limit` hits in any `window_seconds`.

    A hit counts until a full window has passed since it, so a key that reaches the limit gets one
    more hit each time its oldest one expires, rather than all of them back at the end of a fixed
    minute. A limit of 0 turns the limiter off.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        max_keys: int = MAX_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the limiter.

        Args:
            limit (int): Hits allowed per key in any window; 0 for no limit.
            window_seconds (float): The length of the window.
            max_keys (int): Keys remembered at most.
            clock (Callable[[], float]): Monotonic clock in seconds, injected by tests.
        """
        self.limit = limit
        self.window_seconds = window_seconds
        self._max_keys = max_keys
        self._clock = clock
        # Ordered by each key's latest hit, oldest first, so the keys to expire or evict are at the
        # front. Each deque holds a key's hits in the window, oldest first, never more than `limit`.
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        """The number of keys remembered."""
        return len(self._hits)

    def count(self, key: str) -> int:
        """Count a key's hits in the window.

        Args:
            key (str): The key.

        Returns:
            int: The hits since a window ago.
        """
        hits = self._hits.get(key)
        if hits is None:
            return 0
        cutoff = self._clock() - self.window_seconds
        while hits and hits[0] <= cutoff:
            hits.popleft()
        return len(hits)

    def retry_after(self, key: str) -> float:
        """Get how long until a key's oldest hit leaves the window.

        Args:
            key (str): A key with hits in the window, as `count` says.

        Returns:
            float: The seconds until it has one hit fewer.
        """
        return self._hits[key][0] + self.window_seconds - self._clock()

    def record(self, key: str) -> None:
        """Count a hit for a key, now.

        Args:
            key (str): The key.
        """
        now = self._clock()
        cutoff = now - self.window_seconds
        # Forget keys whose latest hit has left the window, or that count() has emptied. They are all at the front.
        while self._hits:
            oldest = next(iter(self._hits.values()))
            if oldest and oldest[-1] > cutoff:
                break
            self._hits.popitem(last=False)
        self._hits.setdefault(key, deque()).append(now)
        self._hits.move_to_end(key)
        if len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)

    def clear(self, key: str) -> None:
        """Forget a key's hits.

        Args:
            key (str): The key.
        """
        self._hits.pop(key, None)

    def hit(self, key: str) -> float | None:
        """Count a hit for a key if the limit allows it.

        A hit the limit turns away is not counted, so a client that keeps trying is let through again
        as soon as its earlier hits expire.

        Args:
            key (str): The key.

        Returns:
            float | None: None if the hit was allowed and counted, otherwise the seconds until it would be.
        """
        if not self.limit:
            return None
        if self.count(key) >= self.limit:
            return self.retry_after(key)
        self.record(key)
        return None


class FailedLoginLimiter:
    """Allows each username at most `limit` failed logins in any `window_seconds`.

    Only a 401 from PESU Academy is a failed login: a username turned away by PESU being down has not
    had a password guessed. A successful login clears the username's failures. Once the limit is
    reached every login for the username is turned away, the right password included, until the oldest
    failure is a window old: otherwise the limit would only slow guessing down, not stop it.

    Logins still waiting on PESU count against the limit too, so a burst of concurrent guesses cannot
    all get through before the first of them fails; it also means no more than `limit` logins for one
    username run at once. Usernames are compared without case, so changing the case of a username
    cannot buy fresh guesses. If PESU Academy does tell cases apart, the limit is only stricter.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        max_keys: int = MAX_KEYS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the limiter.

        Args:
            limit (int): Failed logins allowed per username in any window; 0 for no limit.
            window_seconds (float): The length of the window.
            max_keys (int): Usernames remembered at most.
            clock (Callable[[], float]): Monotonic clock in seconds, injected by tests.
        """
        self.limit = limit
        self._failures = SlidingWindowLimiter(limit, window_seconds, max_keys=max_keys, clock=clock)
        # Logins in progress per username. Entries exist only while a login runs, so this needs no cap.
        self._in_flight: dict[str, int] = {}

    @contextmanager
    def attempt(self, username: str) -> Generator[None]:
        """Run a login for a username, if its failed logins allow it, and count it if it fails.

        Args:
            username (str): The username the login is for.

        Yields:
            None: Once the login may go ahead.

        Raises:
            RateLimitError: If the username has reached its limit.
        """
        if not self.limit:
            yield
            return
        key = username.casefold()
        failures = self._failures.count(key)
        in_flight = self._in_flight.get(key, 0)
        if failures >= self.limit:
            raise RateLimitError(
                limit="failed_logins",
                retry_after=self._failures.retry_after(key),
                detail=f"Too many failed logins for user={username}.",
            )
        # The caller gets the same 429, but the log and the metrics tell an app sending several logins at once apart
        # from someone guessing a password
        if failures + in_flight >= self.limit:
            raise RateLimitError(
                limit="logins_in_progress",
                retry_after=IN_FLIGHT_RETRY_AFTER_SECONDS,
                detail=f"Too many logins in progress for user={username}.",
            )
        self._in_flight[key] = in_flight + 1
        try:
            yield
        except AuthenticationError:
            self._failures.record(key)
            raise
        else:
            self._failures.clear(key)
        finally:
            # Whatever else happened, cancellation included: an error that is not PESU rejecting the
            # password, such as a 502, neither counts nor clears
            remaining = self._in_flight.pop(key) - 1
            if remaining:
                self._in_flight[key] = remaining


def _bucket(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """Get the key an address is limited under.

    Args:
        address (ipaddress.IPv4Address | ipaddress.IPv6Address): The client's address.

    Returns:
        str: The address itself for IPv4, and its /64 network for IPv6: one host is usually given a
            whole /64, and could otherwise use a fresh address for every request.
    """
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


def _parse(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse an IP address.

    Args:
        value (str): The text to parse.

    Returns:
        ipaddress.IPv4Address | ipaddress.IPv6Address | None: The address, or None if it is not one.
    """
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """Get the key a request's client is rate-limited under.

    With `PESU_AUTH_TRUSTED_PROXIES` at N above 0, the client is the Nth entry of X-Forwarded-For from
    the right: each of the N proxies in front of the app appends the address it was connected from,
    so that entry was written by the outermost of them. Entries further left came from the client and
    can say anything. If there are fewer than N entries, or that one is not an IP address, the
    request is keyed by its peer address, as if no proxy were trusted: requests that cannot be told
    apart share a limit rather than each getting their own.

    With N unset or 0, the client is the peer address, which is what uvicorn reports and takes its own
    `FORWARDED_ALLOW_IPS` into account.

    Args:
        request (Request): The request.

    Returns:
        str: The client's IP address (its /64 for IPv6), or the peer's name if that is not an address.
    """
    peer = request.client.host if request.client is not None else UNKNOWN_CLIENT
    # Looked up on the module at call time, so a test can change it with monkeypatch.setattr
    proxies = TRUSTED_PROXIES or 0
    if proxies:
        # Every X-Forwarded-For header, in order: a proxy may add its own header rather than append to one
        headers = request.headers.getlist("x-forwarded-for")
        entries = [entry.strip() for header in headers for entry in header.split(",")]
        if len(entries) >= proxies and (address := _parse(entries[-proxies])) is not None:
            return _bucket(address)
    address = _parse(peer)
    return peer if address is None else _bucket(address)


def require_trusted_proxies(environment: str) -> None:
    """Refuse to start in a hosted environment without knowing how to find the client's address.

    There every request reaches the app from a proxy, so without `PESU_AUTH_TRUSTED_PROXIES` all
    clients would share one limit, and one busy client would lock out every other.

    Args:
        environment (str): The value of PESU_AUTH_ENVIRONMENT.

    Raises:
        ValueError: If the environment is staging or production and PESU_AUTH_TRUSTED_PROXIES is unset.
    """
    if environment in PROXIED_ENVIRONMENTS and TRUSTED_PROXIES is None:
        raise ValueError(
            f"PESU_AUTH_TRUSTED_PROXIES must be set in {environment}: the number of proxies in front of the "
            "app that append to X-Forwarded-For (see docs/development.md)"
        )
