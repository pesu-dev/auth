"""The rate limiters, the settings they are read from, and finding the client's address, on their own."""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from app.exceptions.authentication import AuthenticationError, UpstreamError
from app.exceptions.limits import RateLimitError
from app.ratelimit import (
    IN_FLIGHT_RETRY_AFTER_SECONDS,
    UNKNOWN_CLIENT,
    FailedLoginLimiter,
    SlidingWindowLimiter,
    _whole_number,
    client_ip,
    require_trusted_proxies,
)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def _request(forwarded_for=(), peer="10.0.0.1"):
    """A stand-in for a Starlette request: its peer address and its X-Forwarded-For headers, in order."""
    headers = Headers(raw=[(b"x-forwarded-for", value.encode()) for value in forwarded_for])
    client = None if peer is None else SimpleNamespace(host=peer)
    return SimpleNamespace(client=client, headers=headers)


def _retry_after(error):
    return int(error.headers["Retry-After"])


# The sliding window


def test_hits_are_allowed_up_to_the_limit_then_turned_away_until_the_oldest_expires(clock):
    limiter = SlidingWindowLimiter(3, 60, clock=clock)
    for _ in range(3):
        assert limiter.hit("a") is None
        clock.now += 10

    assert limiter.hit("a") == pytest.approx(30)


def test_the_window_frees_one_hit_at_a_time(clock):
    limiter = SlidingWindowLimiter(2, 60, clock=clock)
    limiter.hit("a")
    clock.now += 30
    limiter.hit("a")

    clock.now += 30
    assert limiter.hit("a") is None
    assert limiter.hit("a") == pytest.approx(30)


def test_a_turned_away_hit_is_not_counted(clock):
    limiter = SlidingWindowLimiter(1, 60, clock=clock)
    limiter.hit("a")
    for _ in range(5):
        clock.now += 10
        assert limiter.hit("a") is not None

    clock.now += 10
    assert limiter.hit("a") is None


def test_keys_are_limited_separately(clock):
    limiter = SlidingWindowLimiter(1, 60, clock=clock)

    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.hit("a") is not None


def test_a_limit_of_zero_turns_the_limiter_off(clock):
    limiter = SlidingWindowLimiter(0, 60, clock=clock)

    assert all(limiter.hit("a") is None for _ in range(100))
    assert len(limiter) == 0


def test_keys_whose_hits_have_expired_are_forgotten(clock):
    limiter = SlidingWindowLimiter(5, 60, clock=clock)
    for key in ("a", "b", "c"):
        limiter.hit(key)
    clock.now += 60

    limiter.hit("d")

    assert len(limiter) == 1


def test_a_key_emptied_by_counting_is_forgotten_at_the_next_hit(clock):
    limiter = SlidingWindowLimiter(5, 60, clock=clock)
    limiter.hit("a")
    clock.now += 60
    assert limiter.count("a") == 0

    limiter.hit("b")

    assert len(limiter) == 1


def test_past_the_cap_the_key_quiet_longest_is_forgotten(clock):
    limiter = SlidingWindowLimiter(1, 60, max_keys=2, clock=clock)
    limiter.hit("a")
    clock.now += 1
    limiter.hit("b")
    clock.now += 1

    limiter.hit("c")

    assert len(limiter) == 2
    # "a" was forgotten, so it gets a fresh limit; "b" is still at its limit
    assert limiter.hit("a") is None
    assert limiter.hit("c") is not None


def test_clearing_a_key_forgets_its_hits(clock):
    limiter = SlidingWindowLimiter(1, 60, clock=clock)
    limiter.hit("a")

    limiter.clear("a")
    limiter.clear("never-seen")

    assert limiter.hit("a") is None


# Failed logins per username


@pytest.fixture
def failures(clock):
    return FailedLoginLimiter(2, 900, clock=clock)


def _wrong_password(limiter, username="user"):
    with pytest.raises(AuthenticationError), limiter.attempt(username):
        raise AuthenticationError


def test_failed_logins_up_to_the_limit_then_every_login_is_turned_away(failures, clock):
    _wrong_password(failures)
    clock.now += 100
    _wrong_password(failures)

    with pytest.raises(RateLimitError) as exc_info, failures.attempt("user"):
        pytest.fail("a username over its limit was let through")

    error = exc_info.value
    assert error.status_code == 429
    assert error.message == "Too many requests. Please try again later."
    # Until the first failure is 900 seconds old
    assert _retry_after(error) == 800
    assert error.detail == "Too many failed logins for user=user."


def test_usernames_are_compared_without_case(failures):
    _wrong_password(failures, "PES1UG20CS001")
    _wrong_password(failures, "pes1ug20cs001")

    with pytest.raises(RateLimitError), failures.attempt("Pes1Ug20Cs001"):
        pass


def test_a_success_clears_the_failures(failures):
    _wrong_password(failures)
    with failures.attempt("user"):
        pass
    _wrong_password(failures)

    with failures.attempt("user"):
        pass


@pytest.mark.parametrize("error", [UpstreamError(), RuntimeError("boom"), asyncio.CancelledError()])
def test_only_a_rejected_password_counts_as_a_failure(failures, error):
    for _ in range(3):
        with pytest.raises(type(error)), failures.attempt("user"):
            raise error

    # Nothing counted and nothing left in progress
    with failures.attempt("user"):
        pass


def test_logins_still_in_progress_count_against_the_limit(failures):
    _wrong_password(failures)
    with failures.attempt("user"):
        with pytest.raises(RateLimitError) as exc_info, failures.attempt("USER"):
            pass

    # Only an in-progress login is in the way, and it finishes within seconds
    assert _retry_after(exc_info.value) == IN_FLIGHT_RETRY_AFTER_SECONDS
    # The log does not call it failed logins, which would read as someone guessing the password
    assert exc_info.value.detail == "Too many logins in progress for user=USER."


def test_a_burst_of_concurrent_logins_cannot_exceed_the_limit(failures):
    with failures.attempt("user"), failures.attempt("user"):
        with pytest.raises(RateLimitError) as exc_info, failures.attempt("user"):
            pass

    assert exc_info.value.detail == "Too many logins in progress for user=user."


def test_a_limit_of_zero_turns_the_failure_limit_off():
    limiter = FailedLoginLimiter(0, 900)
    for _ in range(10):
        _wrong_password(limiter)


# The client's address


def test_without_trusted_proxies_the_peer_is_the_client(monkeypatch):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", None)

    assert client_ip(_request(["203.0.113.7"], peer="198.51.100.1")) == "198.51.100.1"


def test_zero_trusted_proxies_ignores_x_forwarded_for(monkeypatch):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 0)

    assert client_ip(_request(["203.0.113.7"], peer="198.51.100.1")) == "198.51.100.1"


@pytest.mark.parametrize(
    ("proxies", "forwarded_for", "client"),
    [
        (1, ["198.51.100.20"], "198.51.100.20"),
        (1, ["203.0.113.7, 198.51.100.20"], "198.51.100.20"),
        # Hosted: the client, a Cloudflare edge, then the hosting platform's private address
        (3, ["198.51.100.20, 104.16.0.1, 10.0.0.9"], "198.51.100.20"),
        # Whatever the client sent stays on the left, where it is not read
        (3, ["203.0.113.7, 203.0.113.8, 198.51.100.20, 104.16.0.1, 10.0.0.9"], "198.51.100.20"),
        # Several headers are read as one list, in order
        (3, ["203.0.113.7", "198.51.100.20, 104.16.0.1", "10.0.0.9"], "198.51.100.20"),
        (2, ["  198.51.100.20 ,104.16.0.1"], "198.51.100.20"),
    ],
)
def test_the_client_is_the_nth_entry_from_the_right(monkeypatch, proxies, forwarded_for, client):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", proxies)

    assert client_ip(_request(forwarded_for)) == client


@pytest.mark.parametrize(
    "forwarded_for",
    [[], ["104.16.0.1, 10.0.0.9"], ["unknown, 104.16.0.1, 10.0.0.9"], ["198.51.100.20:4711, 104.16.0.1, 10.0.0.9"]],
    ids=["missing", "too_few", "not_an_address", "with_a_port"],
)
def test_without_a_usable_entry_the_peer_is_the_client(monkeypatch, forwarded_for):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 3)

    assert client_ip(_request(forwarded_for, peer="10.0.0.9")) == "10.0.0.9"


@pytest.mark.parametrize(
    ("address", "bucket"),
    [
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff::1", "2001:db8:1:2::/64"),
        ("::ffff:198.51.100.20", "198.51.100.20"),
    ],
)
def test_ipv6_is_limited_by_its_64_and_mapped_ipv4_as_ipv4(monkeypatch, address, bucket):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 1)

    assert client_ip(_request([address])) == bucket
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 0)
    assert client_ip(_request(peer=address)) == bucket


def test_a_peer_that_is_not_an_address_is_used_as_it_is(monkeypatch):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 0)

    assert client_ip(_request(peer="testclient")) == "testclient"


def test_a_request_without_a_peer_shares_one_key(monkeypatch):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 0)

    assert client_ip(_request(peer=None)) == UNKNOWN_CLIENT


# Settings


def test_an_unset_setting_takes_its_default():
    assert _whole_number("NAME", None, default=20, minimum=0) == 20
    assert _whole_number("NAME", None, default=None, minimum=0) is None


@pytest.mark.parametrize(("raw", "value"), [("0", 0), ("1", 1), ("900", 900), ("007", 7)])
def test_a_whole_number_is_read(raw, value):
    assert _whole_number("NAME", raw, default=None, minimum=0) == value


@pytest.mark.parametrize("raw", ["", " ", "-1", "+5", " 5", "5.0", "1e3", "1_000", "twenty", "٥", "9" * 5000], ids=repr)
def test_anything_else_is_refused_naming_the_variable(raw):
    with pytest.raises(ValueError, match="PESU_AUTH_IP_RATE_LIMIT must be a whole number of at least 0"):
        _whole_number("PESU_AUTH_IP_RATE_LIMIT", raw, default=20, minimum=0)


def test_a_value_below_the_minimum_is_refused():
    with pytest.raises(ValueError, match="at least 1, not '0'"):
        _whole_number("PESU_AUTH_IP_RATE_WINDOW_SECONDS", "0", default=60, minimum=1)


def _import_settings(**variables):
    """Import app.ratelimit in a fresh interpreter, with none of its variables set but these."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("PESU_AUTH_")}
    script = (
        "import app.ratelimit as r; "
        "print(r.IP_RATE_LIMIT, r.IP_RATE_WINDOW_SECONDS, r.USERNAME_FAILURE_LIMIT, "
        "r.USERNAME_FAILURE_WINDOW_SECONDS, r.TRUSTED_PROXIES)"
    )
    return subprocess.run(
        [sys.executable, "-c", script], env=environment | variables, capture_output=True, text=True, check=False
    )


def test_the_defaults_are_the_documented_ones():
    result = _import_settings()

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["20", "60", "5", "900", "None"]


def test_each_variable_is_read():
    result = _import_settings(
        PESU_AUTH_IP_RATE_LIMIT="7",
        PESU_AUTH_IP_RATE_WINDOW_SECONDS="8",
        PESU_AUTH_USERNAME_FAILURE_LIMIT="9",
        PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS="10",
        PESU_AUTH_TRUSTED_PROXIES="3",
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["7", "8", "9", "10", "3"]


def test_a_bad_value_stops_the_app_from_importing():
    result = _import_settings(PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS="15m")

    assert result.returncode != 0
    assert "PESU_AUTH_USERNAME_FAILURE_WINDOW_SECONDS must be a whole number of at least 1, not '15m'" in result.stderr


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_hosted_environments_refuse_to_start_without_trusted_proxies(monkeypatch, environment):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", None)

    with pytest.raises(ValueError, match=f"PESU_AUTH_TRUSTED_PROXIES must be set in {environment}"):
        require_trusted_proxies(environment)


@pytest.mark.parametrize(("environment", "proxies"), [("development", None), ("production", 0), ("staging", 3)])
def test_other_combinations_start(monkeypatch, environment, proxies):
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", proxies)

    require_trusted_proxies(environment)
