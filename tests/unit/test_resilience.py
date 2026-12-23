"""The circuit breaker and the bulkhead in front of PESU Academy, on their own, with a fake clock."""

import asyncio
from contextlib import nullcontext

import pytest

from app.exceptions.limits import ProfileUnavailableError, ServerBusyError, UpstreamUnavailableError
from app.resilience import BUSY_RETRY_AFTER_SECONDS, Bulkhead, CircuitBreaker, CircuitState


@pytest.fixture
def changes():
    return []


@pytest.fixture
def breaker(clock, changes):
    return CircuitBreaker(3, 30.0, clock=clock, on_change=changes.append)


def _fail(breaker, times=1):
    for _ in range(times):
        with breaker.admit("user"):
            breaker.record(failed=True)


def _retry_after(error):
    return int(error.headers["Retry-After"])


def test_the_breaker_starts_closed_and_lets_requests_through(breaker, changes):
    with breaker.admit("user"):
        breaker.record(failed=False)

    assert breaker.state is CircuitState.CLOSED
    assert changes == []


def test_the_circuit_opens_at_exactly_the_threshold(breaker, changes):
    _fail(breaker, 2)
    assert breaker.state is CircuitState.CLOSED

    _fail(breaker)

    assert breaker.state is CircuitState.OPEN
    assert changes == [CircuitState.OPEN]


def test_a_success_resets_the_count_of_consecutive_failures(breaker):
    _fail(breaker, 2)
    with breaker.admit("user"):
        breaker.record(failed=False)
    _fail(breaker, 2)

    assert breaker.state is CircuitState.CLOSED


def test_an_open_circuit_turns_requests_away_with_the_time_left(breaker, clock):
    _fail(breaker, 3)
    clock.now += 10.2

    with pytest.raises(UpstreamUnavailableError) as exc_info:
        with breaker.admit("someone"):
            pytest.fail("an open circuit let a request through")

    error = exc_info.value
    assert error.status_code == 503
    assert error.message == "PESU Academy is currently unavailable. Please try again later."
    # 19.8 seconds left, rounded up
    assert _retry_after(error) == 20
    assert error.detail == "The circuit to PESU Academy is open; turned away user=someone."


@pytest.mark.parametrize("cooled_down", [False, True], ids=["open", "half_open"])
def test_a_breaker_turns_requests_away_with_its_own_error_and_name(clock, cooled_down):
    breaker = CircuitBreaker(1, 30.0, clock=clock, name="PESU Academy (profile_fetch)", error=ProfileUnavailableError)
    _fail(breaker)
    if cooled_down:
        clock.now += 30.0

    # After the cool-down another request is the trial, still running
    with breaker.admit("trial") if cooled_down else nullcontext(), pytest.raises(ProfileUnavailableError) as exc_info:
        with breaker.admit("someone"):
            pytest.fail("the breaker let a request through")

    error = exc_info.value
    assert error.status_code == 503
    assert error.message == (
        "PESU Academy cannot return profiles right now. Please try again later, or log in without the profile."
    )
    state = "half-open, its trial running" if cooled_down else "open"
    assert error.detail == f"The circuit to PESU Academy (profile_fetch) is {state}; turned away user=someone."


def test_retry_after_never_drops_below_one_second(breaker, clock):
    _fail(breaker, 3)
    clock.now += 29.999

    with pytest.raises(UpstreamUnavailableError) as exc_info, breaker.admit("user"):
        pass

    assert _retry_after(exc_info.value) == 1


def test_after_the_cool_down_one_trial_is_let_through_and_the_rest_wait(breaker, clock, changes):
    _fail(breaker, 3)
    clock.now += 30.0

    with breaker.admit("trial"):
        assert breaker.state is CircuitState.HALF_OPEN
        with pytest.raises(UpstreamUnavailableError) as exc_info, breaker.admit("other"):
            pass
        breaker.record(failed=False)

    assert _retry_after(exc_info.value) == BUSY_RETRY_AFTER_SECONDS
    assert breaker.state is CircuitState.CLOSED
    assert changes == [CircuitState.OPEN, CircuitState.HALF_OPEN, CircuitState.CLOSED]


def test_a_failed_trial_opens_the_circuit_for_a_fresh_cool_down(breaker, clock, changes):
    _fail(breaker, 3)
    clock.now += 30.0

    _fail(breaker)

    assert breaker.state is CircuitState.OPEN
    assert changes == [CircuitState.OPEN, CircuitState.HALF_OPEN, CircuitState.OPEN]
    clock.now += 29.0
    with pytest.raises(UpstreamUnavailableError) as exc_info, breaker.admit("user"):
        pass
    assert _retry_after(exc_info.value) == 1


@pytest.mark.parametrize("ending", [RuntimeError("our own bug"), asyncio.CancelledError()])
def test_a_trial_that_records_nothing_leaves_the_next_request_as_the_trial(breaker, clock, changes, ending):
    """Otherwise a trial whose caller disconnected would keep every later request out for good."""
    _fail(breaker, 3)
    clock.now += 30.0

    with pytest.raises(type(ending)), breaker.admit("trial"):
        raise ending

    assert breaker.state is CircuitState.HALF_OPEN
    with breaker.admit("next"):
        breaker.record(failed=False)
    assert breaker.state is CircuitState.CLOSED


def test_a_failure_while_open_does_not_extend_the_cool_down(breaker, clock, changes):
    _fail(breaker, 3)
    clock.now += 20.0

    # A call that started before the circuit opened, ending now
    breaker.record(failed=True)

    clock.now += 10.0
    with breaker.admit("trial"):
        assert breaker.state is CircuitState.HALF_OPEN
    assert changes == [CircuitState.OPEN, CircuitState.HALF_OPEN]


def test_a_late_success_while_open_closes_the_circuit(breaker, changes):
    _fail(breaker, 3)

    breaker.record(failed=False)

    assert breaker.state is CircuitState.CLOSED
    assert changes == [CircuitState.OPEN, CircuitState.CLOSED]


# Checking again, for a request let through that has not called PESU yet


def test_while_the_circuit_stays_closed_the_check_passes(breaker):
    with breaker.admit("user") as check:
        check()
        breaker.record(failed=False)

    assert breaker.state is CircuitState.CLOSED


def test_the_check_turns_a_request_away_once_the_circuit_has_opened(breaker, clock):
    """A request let through while closed, then kept waiting (for a bulkhead slot) while others failed."""
    with breaker.admit("waiting") as check:
        _fail(breaker, 3)
        clock.now += 10.0
        with pytest.raises(UpstreamUnavailableError) as exc_info:
            check()

    assert _retry_after(exc_info.value) == 20
    assert exc_info.value.detail is not None
    assert "user=waiting" in exc_info.value.detail


def test_the_check_turns_a_request_away_while_another_is_the_trial(breaker, clock):
    with breaker.admit("waiting") as check:
        _fail(breaker, 3)
        clock.now += 30.0
        with breaker.admit("trial"), pytest.raises(UpstreamUnavailableError) as exc_info:
            check()

    assert _retry_after(exc_info.value) == BUSY_RETRY_AFTER_SECONDS


def test_after_the_cool_down_the_check_makes_the_request_the_trial(breaker, clock, changes):
    with breaker.admit("waiting") as check:
        _fail(breaker, 3)
        clock.now += 30.0
        check()
        assert breaker.state is CircuitState.HALF_OPEN
        with pytest.raises(UpstreamUnavailableError), breaker.admit("other"):
            pass

    # It ended without an outcome, so it is no longer the trial: the next request is
    with breaker.admit("next"):
        breaker.record(failed=False)
    assert changes == [CircuitState.OPEN, CircuitState.HALF_OPEN, CircuitState.CLOSED]


def test_the_trial_passes_its_own_checks(breaker, clock):
    _fail(breaker, 3)
    clock.now += 30.0

    with breaker.admit("trial") as check:
        check()
        check()
        breaker.record(failed=False)

    assert breaker.state is CircuitState.CLOSED


def test_a_trial_turned_away_by_its_check_is_no_longer_the_trial(breaker, clock):
    _fail(breaker, 3)
    clock.now += 30.0

    with pytest.raises(UpstreamUnavailableError), breaker.admit("trial") as check:
        # A call that started before the circuit opened fails while the trial waits
        breaker.record(failed=True)
        check()

    clock.now += 30.0
    with breaker.admit("next"):
        assert breaker.state is CircuitState.HALF_OPEN


def test_the_breaker_works_without_a_change_callback(clock):
    breaker = CircuitBreaker(1, 30.0, clock=clock)

    _fail(breaker)

    assert breaker.state is CircuitState.OPEN


def test_the_gauge_values_are_the_documented_ones():
    assert [int(state) for state in (CircuitState.CLOSED, CircuitState.HALF_OPEN, CircuitState.OPEN)] == [0, 1, 2]


@pytest.mark.asyncio
async def test_the_bulkhead_lets_permits_through_and_turns_the_next_away():
    bulkhead = Bulkhead(permits=2, wait_seconds=0.01)
    release = asyncio.Event()
    entered = []

    async def login():
        async with bulkhead.permit("user"):
            entered.append(1)
            await release.wait()

    tasks = [asyncio.create_task(login()) for _ in range(2)]
    await asyncio.sleep(0)
    assert len(entered) == 2

    with pytest.raises(ServerBusyError) as exc_info:
        async with bulkhead.permit("third"):
            pytest.fail("a full bulkhead let a login through")

    error = exc_info.value
    assert error.status_code == 503
    assert error.message == "The server is busy. Please try again later."
    assert _retry_after(error) == BUSY_RETRY_AFTER_SECONDS
    assert error.detail is not None
    assert "user=third" in error.detail
    assert error.__cause__ is None
    release.set()
    await asyncio.gather(*tasks)


@pytest.mark.asyncio
async def test_a_permit_freed_during_the_wait_is_taken():
    bulkhead = Bulkhead(permits=1, wait_seconds=5.0)
    holding = asyncio.Event()
    release = asyncio.Event()

    async def holder():
        async with bulkhead.permit("first"):
            holding.set()
            await release.wait()

    task = asyncio.create_task(holder())
    await holding.wait()
    asyncio.get_running_loop().call_later(0.01, release.set)

    async with bulkhead.permit("second"):
        pass
    await task


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["success", "error", "cancelled"])
async def test_a_permit_is_given_back_however_the_login_ends(ending):
    bulkhead = Bulkhead(permits=1, wait_seconds=0.01)
    started = asyncio.Event()

    async def login():
        async with bulkhead.permit("user"):
            started.set()
            if ending == "error":
                raise RuntimeError("boom")
            if ending == "cancelled":
                await asyncio.Event().wait()

    task = asyncio.create_task(login())
    await started.wait()
    if ending == "cancelled":
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    # The one permit is free again
    async with bulkhead.permit("next"):
        pass


@pytest.mark.asyncio
async def test_a_login_cancelled_while_waiting_takes_no_permit():
    bulkhead = Bulkhead(permits=1, wait_seconds=5.0)
    holding = asyncio.Event()
    release = asyncio.Event()

    async def holder():
        async with bulkhead.permit("first"):
            holding.set()
            await release.wait()

    async def waiter():
        async with bulkhead.permit("waiting"):
            pytest.fail("a cancelled waiter got a permit")

    held = asyncio.create_task(holder())
    await holding.wait()
    waiting = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    release.set()
    await held

    # Neither the holder's permit nor the waiter's is missing
    async with bulkhead.permit("next"):
        pass
