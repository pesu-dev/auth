"""A circuit breaker and a bulkhead between the logins this service handles and PESU Academy.

PESU Academy is the only dependency, and when it is down or slow every login waits out its timeouts
and every request still goes to it. The breaker stops calling it after repeated failures and answers
at once instead; the bulkhead caps how many logins talk to it at the same time.

Both keep their state in this process's memory. Neither holds any user data.
Neither needs a lock: every read and write of their state happens with no await in between, so
two tasks on the event loop cannot interleave inside one.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager, contextmanager
from enum import IntEnum
from typing import TYPE_CHECKING

from app.exceptions.limits import ServerBusyError, UpstreamUnavailableError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator

# Consecutive upstream failures that open the circuit. A handful is enough to tell an outage from a
# blip, and few enough that callers stop waiting out timeouts soon after one starts.
FAILURE_THRESHOLD = 5
# How long the circuit stays open before one trial request is let through
COOL_DOWN_SECONDS = 30.0
# Logins that may talk to PESU Academy at the same time. One small instance cannot usefully
# hold more than this, and a sudden flood would otherwise be passed straight on to PESU.
MAX_CONCURRENT_LOGINS = 20
# How long a login may wait for one of those slots. Longer than a typical login (about 2.5 seconds, and
# 0.9 more for the profile, in the 5.0.0 benchmarks), so a burst of a few more than 20 waits for the
# first logins to finish; a backlog that outlasts this is turned away rather than left to grow.
PERMIT_WAIT_SECONDS = 5.0
# Retry-After for a request turned away because others are busy, rather than for a set time: the
# bulkhead is full, or the breaker's trial request is still running
BUSY_RETRY_AFTER_SECONDS = 5


class CircuitState(IntEnum):
    """The state of a circuit breaker. The values are what the upstream_circuit_state gauge reports."""

    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CircuitBreaker:
    """Stops calling PESU Academy after repeated failures, and tries it again after a cool-down.

    Closed, every request is let through and failures are counted; a success resets the count. At
    `failure_threshold` consecutive failures the circuit opens: every request is answered with a 503
    at once, and nothing is sent to PESU. After `cool_down_seconds` it is half-open: the next
    request is let through as a trial, and every other gets a 503 while the trial runs. The trial's
    success closes the circuit, its failure opens it again for another cool-down.

    The trial is the only probe. Nothing calls PESU in the background to see whether it is back, so a
    service nobody is using sends PESU nothing at all.

    What counts as a failure is decided by the code that makes the call (`app.pesu._upstream_call`),
    which reports each outcome with `record`.

    A breaker guards one kind of call: PESUAcademy keeps one for the login and one for the profile, so
    that failures of one are never counted against the other.
    """

    def __init__(
        self,
        failure_threshold: int = FAILURE_THRESHOLD,
        cool_down_seconds: float = COOL_DOWN_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_change: Callable[[CircuitState], None] | None = None,
        name: str = "PESU Academy",
        error: type[UpstreamUnavailableError] = UpstreamUnavailableError,
    ) -> None:
        """Initialize the circuit breaker, closed.

        Args:
            failure_threshold (int): Consecutive failures that open the circuit.
            cool_down_seconds (float): How long the circuit stays open before a trial request.
            clock (Callable[[], float]): Monotonic clock in seconds, injected by tests.
            on_change (Callable[[CircuitState], None] | None): Called with the new state on every change.
            name (str): What the breaker guards, for the log.
            error (type[UpstreamUnavailableError]): The 503 to turn a request away with.
        """
        self._failure_threshold = failure_threshold
        self._cool_down_seconds = cool_down_seconds
        self._clock = clock
        self._on_change = on_change
        self._name = name
        self._error = error
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._trial_in_flight = False

    @property
    def state(self) -> CircuitState:
        """The breaker's state as of its last change; an open circuit turns half-open at the next request."""
        return self._state

    def _change(self, state: CircuitState) -> None:
        """Move to a new state and report it.

        Args:
            state (CircuitState): The state to move to.
        """
        self._state = state
        if self._on_change is not None:
            self._on_change(state)

    def _let_through(self, username: str, *, is_trial: bool) -> bool:
        """Decide whether a request may call PESU Academy now.

        Args:
            username (str): The username of the user, for the log.
            is_trial (bool): Whether this request is already the trial.

        Returns:
            bool: Whether this request is the trial.

        Raises:
            UpstreamUnavailableError: The breaker's error, if the circuit is open, or half-open with another
                request as its trial.
        """
        if self._state is CircuitState.OPEN:
            remaining = self._opened_at + self._cool_down_seconds - self._clock()
            if remaining > 0:
                raise self._error(
                    retry_after=remaining,
                    detail=f"The circuit to {self._name} is open; turned away user={username}.",
                )
            self._change(CircuitState.HALF_OPEN)
        if self._state is CircuitState.HALF_OPEN and not is_trial:
            if self._trial_in_flight:
                raise self._error(
                    retry_after=BUSY_RETRY_AFTER_SECONDS,
                    detail=f"The circuit to {self._name} is half-open, its trial running; turned away user={username}.",
                )
            self._trial_in_flight = True
            return True
        return is_trial

    @contextmanager
    def admit(self, username: str) -> Generator[Callable[[], None]]:
        """Let a request through to PESU Academy, or turn it away while the circuit is open.

        The circuit can open after a request is let through but before it calls PESU, while it waits
        for a slot in the bulkhead. So the block is given a check to call once it is about to call PESU:
        it raises just as being turned away here would.

        Args:
            username (str): The username of the user, for the log.

        Yields:
            Callable[[], None]: The check to call just before calling PESU Academy.

        Raises:
            UpstreamUnavailableError: The breaker's error, if the circuit is open, or half-open with its trial
                still running.
        """
        is_trial = self._let_through(username, is_trial=False)

        def check() -> None:
            nonlocal is_trial
            is_trial = self._let_through(username, is_trial=is_trial)

        try:
            yield check
        finally:
            # However the trial ended. If it recorded no outcome -- it was cancelled, turned away by the
            # bulkhead, or failed in our own code before PESU answered -- the circuit is still half-open,
            # and the next request becomes the trial. Left set, it would turn every request away for good.
            if is_trial:
                self._trial_in_flight = False

    def record(self, *, failed: bool) -> None:
        """Record the outcome of a call to PESU Academy.

        Args:
            failed (bool): Whether the call failed: no response, or a 5xx.
        """
        if not failed:
            self._failures = 0
            if self._state is not CircuitState.CLOSED:
                self._change(CircuitState.CLOSED)
        elif self._state is CircuitState.HALF_OPEN:
            self._open()
        elif self._state is CircuitState.CLOSED:
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._open()
        # A failure while open is a call that started before the circuit opened. Counting it would
        # restart the cool-down, keeping the circuit open for longer than PESU was down.

    def _open(self) -> None:
        """Open the circuit, starting its cool-down."""
        self._failures = 0
        self._opened_at = self._clock()
        self._change(CircuitState.OPEN)


class Bulkhead:
    """Caps how many logins talk to PESU Academy at the same time.

    A login that finds every slot taken waits up to `wait_seconds` for one, and is then turned away
    with a 503 rather than joining a queue that only grows while PESU is slow.
    """

    def __init__(self, permits: int = MAX_CONCURRENT_LOGINS, wait_seconds: float = PERMIT_WAIT_SECONDS) -> None:
        """Initialize the bulkhead.

        Args:
            permits (int): Logins that may talk to PESU Academy at the same time.
            wait_seconds (float): How long a login waits for a slot before it is turned away.
        """
        self._semaphore = asyncio.Semaphore(permits)
        self._wait_seconds = wait_seconds

    @asynccontextmanager
    async def permit(self, username: str) -> AsyncGenerator[None]:
        """Hold one of the slots for as long as the block runs.

        A login cancelled while it waits takes no slot, and one cancelled while it holds a slot gives it back.

        Args:
            username (str): The username of the user, for the log.

        Yields:
            None: Once a slot is held.

        Raises:
            ServerBusyError: If no slot freed up in time.
        """
        try:
            async with asyncio.timeout(self._wait_seconds):
                await self._semaphore.acquire()
        except TimeoutError:
            raise ServerBusyError(
                retry_after=BUSY_RETRY_AFTER_SECONDS,
                detail=f"Every slot for a login to PESU Academy is taken; turned away user={username}.",
            ) from None
        try:
            yield
        finally:
            self._semaphore.release()
