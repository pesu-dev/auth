"""Tests for the circuit breakers and the bulkhead as PESUAcademy uses them (on their own: test_resilience.py)."""

import asyncio
from functools import partial

import httpx2
import pytest

from app.exceptions.authentication import AuthenticationError, ProfileFetchError, UpstreamError
from app.exceptions.limits import ProfileUnavailableError, ServerBusyError, UpstreamUnavailableError
from app.metrics.collector import (
    UPSTREAM_CIRCUIT_OPENED,
    UPSTREAM_CIRCUIT_STATE,
    UPSTREAM_OPERATIONS,
    UPSTREAM_RESPONSES,
)
from app.pesu import DISPATCHER_URL, PESUAcademy, _upstream_call
from app.resilience import Bulkhead, CircuitBreaker, CircuitState


class RecordingBreaker(CircuitBreaker):
    """A real breaker that also remembers every outcome reported to it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = []

    def record(self, *, failed):
        self.outcomes.append(failed)
        super().record(failed=failed)


@pytest.fixture
def breaker():
    return RecordingBreaker()


@pytest.fixture
def login_breaker():
    return RecordingBreaker()


@pytest.fixture
def profile_breaker():
    return RecordingBreaker(error=ProfileUnavailableError)


@pytest.fixture
def guarded(collector, login_breaker, profile_breaker):
    return PESUAcademy(collector, login_breaker=login_breaker, profile_breaker=profile_breaker)


def _cooled_down(clock):
    """A profile breaker whose circuit opened 30 seconds ago, so the next request that asks it becomes the trial."""
    opened = CircuitBreaker(1, 30.0, clock=clock, error=ProfileUnavailableError)
    opened.record(failed=True)
    clock.now += 30.0
    return opened


def _open(error=UpstreamUnavailableError):
    """A breaker whose circuit is open, for the next 30 seconds."""
    opened = CircuitBreaker(1, 30.0, error=error)
    opened.record(failed=True)
    return opened


def _circuit_states(collector):
    return {labels["operation"]: value for labels, value in collector.snapshot().samples(UPSTREAM_CIRCUIT_STATE.name)}


def _circuit_openings(collector):
    return {labels["operation"]: value for labels, value in collector.snapshot().samples(UPSTREAM_CIRCUIT_OPENED.name)}


async def _calls_reached(upstream, calls):
    """Let the tasks run until PESU has been called `calls` times, and fail rather than spin forever if it never is."""
    for _ in range(1000):
        if upstream.call_count >= calls:
            return
        await asyncio.sleep(0)
    pytest.fail(f"PESU was called {upstream.call_count} times, not {calls}")


def _profile_down(make_response, login_payload, reply):
    """PESU answering the login, and the profile call with `reply`: a response, or a coroutine to await."""

    async def answer(url, *args, **kwargs):
        if url != DISPATCHER_URL:
            return make_response(json=login_payload)
        if isinstance(reply, httpx2.Response):
            return reply
        return await reply()

    return answer


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("replies", "login_outcomes", "profile_outcomes"),
    [
        # A response is PESU answering, whatever it says
        ([httpx2.Response(401, json={"statusCode": 401})], [False], []),
        ([httpx2.Response(403)], [False], []),
        ([httpx2.Response(302, headers={"location": "https://elsewhere.example/"})], [False], []),
        ([httpx2.Response(200, content=b"<html></html>")], [False], []),
        # No response, or a 5xx, is PESU failing
        ([httpx2.Response(500)], [True], []),
        ([httpx2.Response(503)], [True], []),
        ([httpx2.ConnectError("refused")], [True], []),
        ([httpx2.ReadTimeout("slow")], [True], []),
        # The profile call is reported to its own breaker, and the login before it to the login's
        ([None, httpx2.Response(200, json={"status": 500, "message": "error"})], [False], [False]),
        ([None, httpx2.Response(502)], [False], [True]),
        ([None, httpx2.ConnectTimeout("slow")], [False], [True]),
    ],
    ids=[
        "401",
        "403",
        "redirect",
        "not_json",
        "500",
        "503",
        "unreachable",
        "timeout",
        "profile_error_in_a_200",
        "profile_5xx",
        "profile_timeout",
    ],
)
async def test_the_breakers_count_only_missing_responses_and_5xx_as_failures(
    guarded,
    login_breaker,
    profile_breaker,
    upstream,
    make_response,
    login_payload,
    replies,
    login_outcomes,
    profile_outcomes,
):
    upstream.side_effect = [make_response(json=login_payload) if reply is None else reply for reply in replies]

    # Each failure is checked elsewhere; only what the breakers are told matters here
    with pytest.raises(Exception):
        await guarded.authenticate("user", "pass", profile=True)

    assert login_breaker.outcomes == login_outcomes
    assert profile_breaker.outcomes == profile_outcomes


@pytest.mark.asyncio
async def test_a_successful_login_is_a_success_for_the_login_breaker(guarded, login_breaker, profile_breaker, login_ok):
    await guarded.authenticate("user", "pass")

    assert login_breaker.outcomes == [False]
    assert profile_breaker.outcomes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [asyncio.CancelledError(), RuntimeError("our own bug")], ids=["cancelled", "bug"])
@pytest.mark.parametrize("call", ["login", "profile_fetch"])
async def test_an_ending_that_says_nothing_about_pesu_is_not_reported(
    guarded, login_breaker, profile_breaker, upstream, make_response, login_payload, call, error
):
    upstream.side_effect = [error] if call == "login" else [make_response(json=login_payload), error]

    with pytest.raises(type(error)):
        await guarded.authenticate("user", "pass", profile=True)

    # Only the login that PESU answered is reported
    assert login_breaker.outcomes == ([] if call == "login" else [False])
    assert profile_breaker.outcomes == []


@pytest.mark.asyncio
async def test_an_upstream_call_reports_to_a_breaker_only_when_given_one(collector, breaker, make_response):
    async with _upstream_call(collector, "login") as sink:
        sink.append(make_response(500))
    async with _upstream_call(collector, "login", breaker) as sink:
        sink.append(make_response(500))

    assert breaker.outcomes == [True]


@pytest.mark.asyncio
async def test_an_open_circuit_sends_nothing_and_opens_no_client(collector, upstream, clients):
    pesu = PESUAcademy(collector, login_breaker=CircuitBreaker(1, 30.0))
    upstream.side_effect = [httpx2.ConnectError("refused")]
    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass")

    with pytest.raises(UpstreamUnavailableError):
        await pesu.authenticate("user", "pass")

    assert upstream.call_count == 1
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("open_circuits", "error"),
    [
        (["login"], UpstreamUnavailableError),
        (["profile"], ProfileUnavailableError),
        # The login's breaker is asked first: the login cannot be made either, so PESU itself is unavailable
        (["login", "profile"], UpstreamUnavailableError),
    ],
    ids=["login", "profile", "both"],
)
async def test_an_open_circuit_answers_without_waiting_for_a_slot(collector, upstream, open_circuits, error, clients):
    errors = {"login": UpstreamUnavailableError, "profile": ProfileUnavailableError}
    breakers = {f"{call}_breaker": _open(errors[call]) for call in open_circuits}
    # Every slot taken, so a login that reached the bulkhead would get a ServerBusyError instead
    pesu = PESUAcademy(collector, **breakers, bulkhead=Bulkhead(permits=0, wait_seconds=0.01))

    with pytest.raises(UpstreamUnavailableError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    # Exactly the class, for one is a subclass of the other
    assert type(exc_info.value) is error
    upstream.assert_not_called()
    assert clients() == {"created": 0.0, "closed": 0.0}


@pytest.mark.asyncio
async def test_a_login_without_the_profile_leaves_the_profile_circuit_alone(
    collector, upstream, make_response, login_payload, profile_payload, clock
):
    profile_breaker = _cooled_down(clock)
    pesu = PESUAcademy(collector, profile_breaker=profile_breaker)
    upstream.side_effect = [make_response(json=login_payload)]

    assert (await pesu.authenticate("user", "pass"))["status"] is True
    # It never asked the profile breaker, so it did not take the trial: the circuit has not even turned half-open
    assert profile_breaker.state is CircuitState.OPEN

    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]
    assert "profile" in await pesu.authenticate("user", "pass", profile=True)
    assert profile_breaker.state is CircuitState.CLOSED


@pytest.mark.asyncio
async def test_a_profile_trial_whose_login_is_rejected_leaves_the_next_profile_login_as_the_trial(
    collector, upstream, make_response, login_payload, profile_payload, clock
):
    profile_breaker = _cooled_down(clock)
    pesu = PESUAcademy(collector, profile_breaker=profile_breaker)
    upstream.side_effect = [make_response(401, json={"statusCode": 401})]

    with pytest.raises(AuthenticationError):
        await pesu.authenticate("user", "wrong", profile=True)

    # The trial ended before the profile call, so it said nothing about it, and gave the trial up
    assert profile_breaker.state is CircuitState.HALF_OPEN
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]
    assert "profile" in await pesu.authenticate("user", "pass", profile=True)
    assert profile_breaker.state is CircuitState.CLOSED


@pytest.mark.asyncio
async def test_logins_waiting_for_a_slot_are_turned_away_once_the_circuit_opens(collector, upstream, clients):
    """When PESU goes down, the logins holding every slot fail together; those waiting must not call it."""
    pesu = PESUAcademy(collector, login_breaker=CircuitBreaker(1, 30.0), bulkhead=Bulkhead(permits=1, wait_seconds=5.0))
    release = asyncio.Event()

    async def timing_out(*args, **kwargs):
        await release.wait()
        raise httpx2.ReadTimeout("slow")

    upstream.side_effect = timing_out
    holding = asyncio.create_task(pesu.authenticate("first", "pass"))
    await _calls_reached(upstream, 1)
    waiting = asyncio.create_task(pesu.authenticate("second", "pass"))
    # Let it start waiting for the slot
    for _ in range(5):
        await asyncio.sleep(0)
    release.set()

    with pytest.raises(UpstreamError):
        await holding
    with pytest.raises(UpstreamUnavailableError):
        await waiting
    assert upstream.call_count == 1
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_profile_logins_waiting_for_a_slot_are_turned_away_once_the_profile_circuit_opens(
    collector, upstream, make_response, login_payload, clients
):
    pesu = PESUAcademy(
        collector,
        profile_breaker=CircuitBreaker(1, 30.0, error=ProfileUnavailableError),
        bulkhead=Bulkhead(permits=1, wait_seconds=5.0),
    )
    release = asyncio.Event()

    async def timing_out():
        await release.wait()
        raise httpx2.ReadTimeout("slow")

    upstream.side_effect = _profile_down(make_response, login_payload, timing_out)
    holding = asyncio.create_task(pesu.authenticate("first", "pass", profile=True))
    # Logged in, and waiting on the profile call
    await _calls_reached(upstream, 2)
    waiting = asyncio.create_task(pesu.authenticate("second", "pass", profile=True))
    for _ in range(5):
        await asyncio.sleep(0)
    release.set()

    with pytest.raises(ProfileFetchError):
        await holding
    with pytest.raises(ProfileUnavailableError):
        await waiting
    assert upstream.call_count == 2
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_profile_calls_failing_together_open_only_the_profile_circuit(
    collector, upstream, make_response, login_payload, clients
):
    """Profile failures with no login between them opened the shared circuit for every login, before #273."""
    pesu = PESUAcademy(collector)
    release = asyncio.Event()

    async def timing_out():
        await release.wait()
        raise httpx2.ReadTimeout("slow")

    upstream.side_effect = _profile_down(make_response, login_payload, timing_out)
    logins = [asyncio.create_task(pesu.authenticate(f"user{n}", "pass", profile=True)) for n in range(5)]
    # Every login has succeeded and every profile call is waiting
    await _calls_reached(upstream, 10)
    release.set()

    assert all(
        isinstance(result, ProfileFetchError) for result in await asyncio.gather(*logins, return_exceptions=True)
    )
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 2}
    # A login without the profile still reaches PESU
    assert (await pesu.authenticate("no-profile", "pass"))["status"] is True
    assert upstream.call_count == 11
    # One with the profile is turned away before its login is made, and opens no client
    with pytest.raises(ProfileUnavailableError):
        await pesu.authenticate("profile", "pass", profile=True)
    assert upstream.call_count == 11
    assert clients() == {"created": 6.0, "closed": 6.0}


@pytest.mark.asyncio
async def test_profile_failures_open_its_circuit_while_the_logins_between_them_succeed(
    collector, upstream, make_response, login_payload
):
    """The case #273 was raised for: every login succeeds, and with one shared count the circuit never opened."""
    pesu = PESUAcademy(collector)
    upstream.side_effect = _profile_down(make_response, login_payload, httpx2.Response(502))
    for n in range(5):
        with pytest.raises(ProfileFetchError):
            await pesu.authenticate(f"user{n}", "pass", profile=True)

    with pytest.raises(ProfileUnavailableError) as exc_info:
        await pesu.authenticate("profile", "pass", profile=True)

    error = exc_info.value
    assert error.headers is not None
    assert 29 <= int(error.headers["Retry-After"]) <= 30
    assert error.detail == "The circuit to PESU Academy (profile_fetch) is open; turned away user=profile."
    assert upstream.call_count == 10
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 2}


@pytest.mark.asyncio
async def test_each_gauge_follows_its_own_breaker(collector, upstream, make_response, login_payload, profile_payload):
    clock = [0.0]
    pesu = PESUAcademy(collector)
    for attribute, operation in zip(("_login_breaker", "_profile_breaker"), UPSTREAM_OPERATIONS, strict=True):
        on_change = partial(pesu._record_circuit_state, operation)
        setattr(pesu, attribute, CircuitBreaker(1, 30.0, clock=lambda: clock[0], on_change=on_change))

    # Both seeded closed, before either breaker has changed
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 0}
    upstream.side_effect = [make_response(json=login_payload), make_response(502)]
    with pytest.raises(ProfileFetchError):
        await pesu.authenticate("user", "pass", profile=True)
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 2}

    upstream.side_effect = [httpx2.ConnectError("refused")]
    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass")
    assert _circuit_states(collector) == {"login": 2, "profile_fetch": 2}

    clock[0] = 30.0
    upstream.side_effect = [make_response(json=login_payload)]
    await pesu.authenticate("user", "pass")
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 2}

    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]
    await pesu.authenticate("user", "pass", profile=True)
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 0}


@pytest.mark.asyncio
async def test_every_opening_of_a_circuit_is_counted(collector, upstream, make_response, login_payload):
    """The gauge forgets an outage once it is over, so the count is what a later look at /metrics finds."""
    clock = [0.0]
    pesu = PESUAcademy(collector)
    on_change = partial(pesu._record_circuit_state, "login")
    pesu._login_breaker = CircuitBreaker(1, 30.0, clock=lambda: clock[0], on_change=on_change)
    assert _circuit_openings(collector) == {"login": 0, "profile_fetch": 0}

    # Opens, then a failed trial opens it again
    for now in (0.0, 30.0):
        clock[0] = now
        upstream.side_effect = [httpx2.ConnectError("refused")]
        with pytest.raises(UpstreamError):
            await pesu.authenticate("user", "pass")
    assert _circuit_openings(collector) == {"login": 2, "profile_fetch": 0}

    # Turning a request away while open, the next trial and closing are not openings
    with pytest.raises(UpstreamUnavailableError):
        await pesu.authenticate("user", "pass")
    clock[0] = 60.0
    upstream.side_effect = [make_response(json=login_payload)]
    await pesu.authenticate("user", "pass")
    assert _circuit_states(collector) == {"login": 0, "profile_fetch": 0}
    assert _circuit_openings(collector) == {"login": 2, "profile_fetch": 0}


@pytest.mark.asyncio
async def test_the_default_breakers_report_to_the_collector(collector, upstream):
    pesu = PESUAcademy(collector)
    upstream.side_effect = [httpx2.ConnectError("refused")] * 5
    for _ in range(5):
        with pytest.raises(UpstreamError):
            await pesu.authenticate("user", "pass")

    assert _circuit_states(collector) == {"login": 2, "profile_fetch": 0}
    with pytest.raises(UpstreamUnavailableError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)
    assert type(exc_info.value) is UpstreamUnavailableError
    assert exc_info.value.detail == "The circuit to PESU Academy (login) is open; turned away user=user."


@pytest.mark.asyncio
async def test_the_bulkhead_caps_concurrent_logins(collector, upstream, make_response, login_payload, clients):
    pesu = PESUAcademy(collector, bulkhead=Bulkhead(permits=2, wait_seconds=0.01))
    release = asyncio.Event()

    async def slow_login(*args, **kwargs):
        await release.wait()
        return make_response(json=login_payload)

    upstream.side_effect = slow_login
    logins = [asyncio.create_task(pesu.authenticate("user", "pass")) for _ in range(2)]
    await _calls_reached(upstream, 2)

    with pytest.raises(ServerBusyError):
        await pesu.authenticate("third", "pass")

    release.set()
    assert all(result["status"] for result in await asyncio.gather(*logins))
    assert upstream.call_count == 2
    assert clients() == {"created": 2.0, "closed": 2.0}


@pytest.mark.asyncio
async def test_a_call_cancelled_after_its_response_arrived_is_not_reported(collector, breaker, make_response):
    with pytest.raises(asyncio.CancelledError):
        async with _upstream_call(collector, "login", breaker) as sink:
            sink.append(make_response(500))
            raise asyncio.CancelledError

    assert breaker.outcomes == []
    assert collector.snapshot().value(UPSTREAM_RESPONSES.name, operation="login", status="500") == 1
