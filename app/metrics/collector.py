"""The metric family registry and the in-memory collector behind the /metrics endpoints."""

from __future__ import annotations

import time
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from itertools import accumulate
from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

# A label set, normalised to a sorted tuple of pairs so that it can key a dict
LabelKey = tuple[tuple[str, str], ...]
MetricType = Literal["counter", "gauge", "histogram"]

METRIC_PREFIX = "pesu_auth_"

# Upper bounds, in seconds, of the buckets every histogram counts into. Closest together from 0.2 to 1 s, where
# logins fall in production (about 0.5 s, and 0.3 s more for the profile). A call that runs into the 10 s
# upstream timeout measures a little over 10, so timeouts show up in the bucket from 10 to 20, which few other calls
# reach. Changing a bound makes the buckets incomparable with those saved or scraped before.
LATENCY_BUCKETS = (0.005, 0.025, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.5, 2.5, 5.0, 10.0, 20.0)
# The buckets' names, as Prometheus writes them in the `le` label. The last holds everything above the bounds.
BUCKET_LABELS = (*(f"{bound:g}" for bound in LATENCY_BUCKETS), "+Inf")

# The calls made to PESU Academy: the values of every upstream family's operation label
UpstreamOperation = Literal["login", "profile_fetch"]
UPSTREAM_OPERATIONS: tuple[UpstreamOperation, ...] = get_args(UpstreamOperation)


@dataclass(frozen=True, slots=True)
class MetricFamily:
    """A metric family: its exposed name, documentation, type and permitted label names.

    `seeds` lists label sets to expose at zero from the start, for a labelled family whose every value
    is known up front; an unlabelled family is always seeded.
    """

    name: str
    documentation: str
    metric_type: MetricType
    labels: tuple[str, ...] = ()
    seeds: tuple[LabelKey, ...] = ()


REQUESTS_TOTAL = MetricFamily(
    f"{METRIC_PREFIX}requests_total",
    "HTTP requests received.",
    "counter",
)
REQUESTS_SUCCESS = MetricFamily(
    f"{METRIC_PREFIX}requests_success_total",
    "HTTP requests answered with a status below 400.",
    "counter",
)
REQUESTS_FAILED = MetricFamily(
    f"{METRIC_PREFIX}requests_failed_total",
    "HTTP requests answered with a status of 400 or above.",
    "counter",
)
RESPONSES_BY_STATUS = MetricFamily(
    f"{METRIC_PREFIX}responses_total",
    "HTTP responses, by status code.",
    "counter",
    ("status",),
)
ROUTE_REQUESTS = MetricFamily(
    f"{METRIC_PREFIX}route_requests_total",
    "HTTP requests, by matched route and method.",
    "counter",
    ("method", "route"),
)
ERRORS_BY_TYPE = MetricFamily(
    f"{METRIC_PREFIX}errors_total",
    "Errors rendered by an exception handler, by exception class.",
    "counter",
    ("type",),
)
AUTHENTICATION_REQUESTS = MetricFamily(
    f"{METRIC_PREFIX}authentication_requests_total",
    "Authentication requests, by whether profile data was requested.",
    "counter",
    ("profile",),
)
REQUEST_LATENCY = MetricFamily(
    f"{METRIC_PREFIX}request_latency_seconds",
    "Seconds from receiving a request to starting its response.",
    "histogram",
)
ROUTE_LATENCY = MetricFamily(
    f"{METRIC_PREFIX}route_latency_seconds",
    "Seconds from receiving a request to starting its response, by route.",
    "histogram",
    ("method", "route"),
)
PROCESS_START_TIME = MetricFamily(
    f"{METRIC_PREFIX}process_start_time_seconds",
    "Start time of the process since the Unix epoch, in seconds.",
    "gauge",
)
REQUESTS_IN_FLIGHT = MetricFamily(
    f"{METRIC_PREFIX}requests_in_flight",
    "Requests received but not yet answered.",
    "gauge",
)
FAILURES_BY_FAULT = MetricFamily(
    f"{METRIC_PREFIX}failures_total",
    "Failed requests, by whose fault it was: the caller's (4xx) or ours (5xx).",
    "counter",
    ("fault",),
)
RATE_LIMITED = MetricFamily(
    f"{METRIC_PREFIX}rate_limited_total",
    "Requests a rate limit turned away, by which limit.",
    "counter",
    ("limit",),
)
VALIDATION_ERRORS = MetricFamily(
    f"{METRIC_PREFIX}validation_errors_total",
    "Request validation failures, by the field that failed.",
    "counter",
    ("field",),
)
PROFILE_FIELD_FILTERING = MetricFamily(
    f"{METRIC_PREFIX}profile_field_filtering_total",
    "Profile fetches, by whether the caller narrowed the fields returned.",
    "counter",
    ("enabled",),
)
AUTHENTICATION_RESULTS = MetricFamily(
    f"{METRIC_PREFIX}authentication_results_total",
    "Authentication attempts, by outcome. errors_total says why one failed.",
    "counter",
    ("result",),
)
AUTHENTICATION_LATENCY = MetricFamily(
    f"{METRIC_PREFIX}authentication_latency_seconds",
    "Seconds a successful login took, by whether it asked for the profile.",
    "histogram",
    ("profile",),
    seeds=((("profile", "false"),), (("profile", "true"),)),
)
PROFILE_PARSE_ERRORS = MetricFamily(
    f"{METRIC_PREFIX}profile_parse_errors_total",
    "Profile problems, keyed by what was missing, unreadable or unmapped.",
    "counter",
    ("reason",),
)
UPSTREAM_REQUESTS = MetricFamily(
    f"{METRIC_PREFIX}upstream_requests_total",
    "Requests made to PESU Academy, by operation and outcome.",
    "counter",
    ("operation", "outcome"),
)
UPSTREAM_RESPONSES = MetricFamily(
    f"{METRIC_PREFIX}upstream_responses_total",
    "Responses from PESU Academy, by operation and status code.",
    "counter",
    ("operation", "status"),
)
UPSTREAM_ERRORS = MetricFamily(
    f"{METRIC_PREFIX}upstream_errors_total",
    "Requests to PESU Academy that ended in an error, by operation and why.",
    "counter",
    ("operation", "reason"),
)
UPSTREAM_LATENCY = MetricFamily(
    f"{METRIC_PREFIX}upstream_latency_seconds",
    "Seconds spent waiting on PESU Academy, by operation.",
    "histogram",
    ("operation",),
)
UPSTREAM_CIRCUIT_STATE = MetricFamily(
    f"{METRIC_PREFIX}upstream_circuit_state",
    "Circuit breaker per call to PESU Academy: 0 closed, 1 half-open, 2 open.",
    "gauge",
    ("operation",),
    # Both breakers start closed, and a gauge that is missing until its first change reads as no data
    seeds=tuple((("operation", operation),) for operation in UPSTREAM_OPERATIONS),
)
# The state above is only what it is when someone looks, so a circuit that opened and closed again between two looks
# shows up only here
UPSTREAM_CIRCUIT_OPENED = MetricFamily(
    f"{METRIC_PREFIX}upstream_circuit_opened_total",
    "Times each circuit breaker opened, failed trials included.",
    "counter",
    ("operation",),
    seeds=tuple((("operation", operation),) for operation in UPSTREAM_OPERATIONS),
)
HTTP_CLIENTS = MetricFamily(
    f"{METRIC_PREFIX}http_clients_total",
    "Upstream HTTP client lifecycle. created minus closed is how many are still open.",
    "counter",
    ("event",),
)
BUILD_INFO = MetricFamily(
    f"{METRIC_PREFIX}build_info",
    "The running version and environment, as labels. Always 1.",
    "gauge",
    ("version", "environment"),
)
LIFESPAN_EVENTS = MetricFamily(
    f"{METRIC_PREFIX}lifespan_events_total",
    "Application lifespan events, by kind.",
    "counter",
    ("event",),
)

# Render order, and the single source of HELP and TYPE shared by both views
FAMILIES: tuple[MetricFamily, ...] = (
    REQUESTS_TOTAL,
    REQUESTS_SUCCESS,
    REQUESTS_FAILED,
    RESPONSES_BY_STATUS,
    ROUTE_REQUESTS,
    ERRORS_BY_TYPE,
    AUTHENTICATION_REQUESTS,
    AUTHENTICATION_RESULTS,
    AUTHENTICATION_LATENCY,
    PROFILE_FIELD_FILTERING,
    PROFILE_PARSE_ERRORS,
    RATE_LIMITED,
    VALIDATION_ERRORS,
    FAILURES_BY_FAULT,
    REQUEST_LATENCY,
    ROUTE_LATENCY,
    UPSTREAM_REQUESTS,
    UPSTREAM_RESPONSES,
    UPSTREAM_ERRORS,
    UPSTREAM_LATENCY,
    UPSTREAM_CIRCUIT_STATE,
    UPSTREAM_CIRCUIT_OPENED,
    HTTP_CLIENTS,
    LIFESPAN_EVENTS,
    REQUESTS_IN_FLIGHT,
    BUILD_INFO,
    PROCESS_START_TIME,
)


@dataclass(frozen=True, slots=True)
class MetricsSnapshot:
    """A point-in-time copy of every series held by a collector."""

    start_time: float
    uptime_seconds: float
    values: Mapping[str, Mapping[LabelKey, float]]
    # How many observations fell in each bucket alone, in the order of BUCKET_LABELS; `buckets` adds them up
    bucket_counts: Mapping[str, Mapping[LabelKey, tuple[int, ...]]]

    def value(self, name: str, /, **labels: str) -> float:
        """Return a single series value, or 0.0 if it was never recorded.

        Args:
            name (str): The stored series name, including any _sum or _count suffix.
            **labels (str): The label set identifying the series.

        Returns:
            float: The recorded value, defaulting to 0.0.
        """
        return self.values.get(name, {}).get(tuple(sorted(labels.items())), 0.0)

    def samples(self, name: str) -> Iterator[tuple[dict[str, str], float]]:
        """Yield every (labels, value) pair recorded against a stored series, in label order.

        Args:
            name (str): The stored series name, including any _sum or _count suffix.

        Yields:
            tuple[dict[str, str], float]: The label set and its value.
        """
        series = self.values.get(name, {})
        for key in sorted(series):
            yield dict(key), series[key]

    def buckets(self, name: str, /, **labels: str) -> dict[str, int]:
        """Return a histogram's cumulative buckets for one label set, all 0 if it was never observed.

        Args:
            name (str): The histogram family's name, without a suffix.
            **labels (str): The label set identifying the series.

        Returns:
            dict[str, int]: How many observations were at most each bound, keyed by the bound, in increasing
                order. The last, "+Inf", is all of them.
        """
        counts = self.bucket_counts.get(name, {}).get(tuple(sorted(labels.items())), (0,) * len(BUCKET_LABELS))
        return dict(zip(BUCKET_LABELS, accumulate(counts), strict=True))

    def quantile(self, name: str, q: float, /, **labels: str) -> float | None:
        """Estimate a quantile of a histogram for one label set, such as the 95th percentile for a `q` of 0.95.

        Works as Prometheus's histogram_quantile does, so that both give the same answer: the observations in a
        bucket are taken to be spread evenly across it, and a quantile above the last bound is that bound.

        Args:
            name (str): The histogram family's name, without a suffix.
            q (float): The quantile, above 0 and at most 1.
            **labels (str): The label set identifying the series.

        Returns:
            float | None: The estimate in seconds, or None if nothing has been observed.
        """
        cumulative = tuple(self.buckets(name, **labels).values())
        if not cumulative[-1]:
            return None
        rank = q * cumulative[-1]
        index = bisect_left(cumulative, rank)
        if index == len(LATENCY_BUCKETS):
            return LATENCY_BUCKETS[-1]
        lower, below = (LATENCY_BUCKETS[index - 1], cumulative[index - 1]) if index else (0.0, 0)
        return lower + (LATENCY_BUCKETS[index] - lower) * (rank - below) / (cumulative[index] - below)


class MetricsCollector:
    """Process-local counters for the traffic this process has served.

    Deliberately unsynchronised. Every mutation is a dict read followed by a dict write with no
    await in between, so the event loop cannot interleave two increments -- a task runs to its next
    suspension point before any other task resumes. The circuit breaker and rate limiters rely on the
    same reasoning, and an asyncio.Lock would give no protection against threads anyway. This
    reasoning stops holding under `uvicorn --workers > 1` (which needs a shared store, not a lock) or
    on a free-threaded build.

    Counters live in memory and reset when the process restarts, which on Render is often. That is
    why process_start_time_seconds is exposed: a scraper needs it to tell a restart apart from a
    drop in traffic.
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        """Initialize the collector and seed every unlabelled series, and each family's seeds, at zero.

        Args:
            clock (Callable[[], float] | None): Wall-clock source, injected by tests.
        """
        self._clock = clock or time.time
        self._start_time = self._clock()
        self._values: defaultdict[str, dict[LabelKey, float]] = defaultdict(dict)
        self._bucket_counts: defaultdict[str, dict[LabelKey, list[int]]] = defaultdict(dict)
        # Seed the unlabelled series, and the label sets a family lists, so a freshly started process
        # still exposes them. Without this there is no series at all until the first request, and a
        # rate over a series that springs into existence mid-window reads as a spike.
        for family in FAMILIES:
            for key in family.seeds if family.labels else ((),):
                if family.metric_type == "histogram":
                    self._values[f"{family.name}_sum"][key] = 0.0
                    self._values[f"{family.name}_count"][key] = 0.0
                else:
                    self._values[family.name][key] = 0.0
        self._values[PROCESS_START_TIME.name][()] = self._start_time

    @staticmethod
    def _key(family: MetricFamily, labels: Mapping[str, str]) -> LabelKey:
        """Normalise and validate a label set against its family.

        Args:
            family (MetricFamily): The family being recorded against.
            labels (Mapping[str, str]): The supplied labels.

        Returns:
            LabelKey: The labels as a sorted tuple of pairs.

        Raises:
            ValueError: If the label names do not match the family's declared labels.
        """
        if set(labels) != set(family.labels):
            raise ValueError(f"{family.name} expects labels {family.labels}, got {tuple(sorted(labels))}.")
        return tuple(sorted(labels.items()))

    def increment(self, family: MetricFamily, value: float = 1.0, /, **labels: str) -> None:
        """Add to a counter series.

        Args:
            family (MetricFamily): The counter family to record against.
            value (float): The amount to add. Defaults to 1.0. Positional-only, so a family may
                declare a label named "value" without it being captured here instead.
            **labels (str): The label set, which must match the family's declared labels.
        """
        key = self._key(family, labels)
        series = self._values[family.name]
        series[key] = series.get(key, 0.0) + value

    def set(self, family: MetricFamily, value: float, /, **labels: str) -> None:
        """Set a gauge series to a value.

        Args:
            family (MetricFamily): The gauge family to record against.
            value (float): The gauge's new value. Positional-only, like increment's.
            **labels (str): The label set, which must match the family's declared labels.
        """
        self._values[family.name][self._key(family, labels)] = value

    def observe(self, family: MetricFamily, seconds: float, /, **labels: str) -> None:
        """Record one observation against a histogram family's sum, count and buckets.

        Args:
            family (MetricFamily): The histogram family to record against.
            seconds (float): The observed value.
            **labels (str): The label set, which must match the family's declared labels.
        """
        key = self._key(family, labels)
        for name, amount in ((f"{family.name}_sum", seconds), (f"{family.name}_count", 1.0)):
            series = self._values[name]
            series[key] = series.get(key, 0.0) + amount
        buckets = self._bucket_counts[family.name]
        if key not in buckets:
            buckets[key] = [0] * len(BUCKET_LABELS)
        # The one bucket it falls in, not every one above it too: the totals are only needed when they are read.
        # bisect_left, so that a value equal to a bound is in that bound's bucket
        buckets[key][bisect_left(LATENCY_BUCKETS, seconds)] += 1

    def snapshot(self) -> MetricsSnapshot:
        """Copy every series so a renderer can iterate without observing further mutation.

        Returns:
            MetricsSnapshot: An immutable view of the current values.
        """
        return MetricsSnapshot(
            start_time=self._start_time,
            uptime_seconds=max(self._clock() - self._start_time, 0.0),
            values={name: dict(series) for name, series in self._values.items()},
            bucket_counts={
                name: {key: tuple(counts) for key, counts in series.items()}
                for name, series in self._bucket_counts.items()
            },
        )
