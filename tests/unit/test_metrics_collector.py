import math
import random

import pytest

from app.metrics.collector import (
    AUTHENTICATION_LATENCY,
    AUTHENTICATION_REQUESTS,
    FAMILIES,
    LATENCY_BUCKETS,
    PROCESS_START_TIME,
    REQUEST_LATENCY,
    REQUESTS_IN_FLIGHT,
    REQUESTS_TOTAL,
    RESPONSES_BY_STATUS,
    ROUTE_LATENCY,
    ROUTE_REQUESTS,
    UPSTREAM_CIRCUIT_STATE,
    MetricFamily,
    MetricsCollector,
)


def test_unlabelled_families_are_seeded_at_zero(collector):
    """A fresh process must expose its unlabelled series, or rate() reads their first use as a spike."""
    snapshot = collector.snapshot()
    for family in FAMILIES:
        if family.labels or family is PROCESS_START_TIME:
            continue
        if family.metric_type == "histogram":
            assert snapshot.value(f"{family.name}_sum") == 0.0
            assert snapshot.value(f"{family.name}_count") == 0.0
            assert set(snapshot.buckets(family.name).values()) == {0}
        else:
            assert snapshot.value(family.name) == 0.0


def test_process_start_time_is_recorded(collector):
    assert collector.snapshot().value(PROCESS_START_TIME.name) == 1000.0


def test_labelled_families_start_empty(collector):
    """Most labelled series cannot be seeded -- their label values are not known until traffic arrives."""
    assert list(collector.snapshot().samples(RESPONSES_BY_STATUS.name)) == []


def test_a_labelled_family_s_seeds_are_seeded_at_zero(collector):
    """A family that lists its label sets up front, like one circuit state per call, exposes each from the start."""
    assert list(collector.snapshot().samples(UPSTREAM_CIRCUIT_STATE.name)) == [
        ({"operation": "login"}, 0.0),
        ({"operation": "profile_fetch"}, 0.0),
    ]


def test_seeds_are_seeded_for_a_histogram_too(collector):
    """Both kinds of login are there from the start, so neither first appears in the middle of a rate()."""
    snapshot = collector.snapshot()

    for suffix in ("sum", "count"):
        assert list(snapshot.samples(f"{AUTHENTICATION_LATENCY.name}_{suffix}")) == [
            ({"profile": "false"}, 0.0),
            ({"profile": "true"}, 0.0),
        ]


def test_every_seed_uses_its_family_s_labels():
    """A seed with other label names would be a series that no recording could ever reach."""
    for family in FAMILIES:
        for seed in family.seeds:
            assert [name for name, _ in seed] == sorted(family.labels), family.name


def test_increment_accumulates(collector):
    collector.increment(REQUESTS_TOTAL)
    collector.increment(REQUESTS_TOTAL)
    assert collector.snapshot().value(REQUESTS_TOTAL.name) == 2.0


def test_set_overwrites_a_gauge(collector):
    collector.set(REQUESTS_IN_FLIGHT, 3)
    collector.set(REQUESTS_IN_FLIGHT, 1)

    assert collector.snapshot().value(REQUESTS_IN_FLIGHT.name) == 1


def test_set_checks_labels_like_increment(collector):
    with pytest.raises(ValueError, match="expects labels"):
        collector.set(REQUESTS_IN_FLIGHT, 1, status="200")
    collector.set(RESPONSES_BY_STATUS, 4, status="200")

    assert collector.snapshot().value(RESPONSES_BY_STATUS.name, status="200") == 4


def test_increment_accepts_a_custom_value(collector):
    collector.increment(REQUESTS_TOTAL, 5.0)
    assert collector.snapshot().value(REQUESTS_TOTAL.name) == 5.0


def test_labelled_series_are_kept_apart(collector):
    collector.increment(RESPONSES_BY_STATUS, status="200")
    collector.increment(RESPONSES_BY_STATUS, status="401")
    collector.increment(RESPONSES_BY_STATUS, status="401")
    snapshot = collector.snapshot()
    assert snapshot.value(RESPONSES_BY_STATUS.name, status="200") == 1.0
    assert snapshot.value(RESPONSES_BY_STATUS.name, status="401") == 2.0


def test_label_order_does_not_create_a_second_series(collector):
    """Labels are normalised to a sorted tuple, so kwarg order cannot split one series into two."""
    collector.increment(ROUTE_REQUESTS, method="GET", route="/health")
    collector.increment(ROUTE_REQUESTS, route="/health", method="GET")
    assert collector.snapshot().value(ROUTE_REQUESTS.name, method="GET", route="/health") == 2.0


def test_unknown_label_raises(collector):
    with pytest.raises(ValueError, match="expects labels"):
        collector.increment(RESPONSES_BY_STATUS, bogus="x")


def test_missing_label_raises(collector):
    with pytest.raises(ValueError, match="expects labels"):
        collector.increment(ROUTE_REQUESTS, method="GET")


def test_labels_on_an_unlabelled_family_raise(collector):
    with pytest.raises(ValueError, match="expects labels"):
        collector.increment(REQUESTS_TOTAL, status="200")


def test_observe_records_sum_and_count(collector):
    collector.observe(REQUEST_LATENCY, 0.25)
    collector.observe(REQUEST_LATENCY, 0.75)
    snapshot = collector.snapshot()
    assert snapshot.value(f"{REQUEST_LATENCY.name}_sum") == 1.0
    assert snapshot.value(f"{REQUEST_LATENCY.name}_count") == 2.0


def test_observe_keeps_labelled_histograms_apart(collector):
    collector.observe(ROUTE_LATENCY, 1.5, method="GET", route="/health")
    collector.observe(ROUTE_LATENCY, 0.5, method="POST", route="/authenticate")
    snapshot = collector.snapshot()
    assert snapshot.value(f"{ROUTE_LATENCY.name}_sum", method="GET", route="/health") == 1.5
    assert snapshot.value(f"{ROUTE_LATENCY.name}_count", method="POST", route="/authenticate") == 1.0
    assert snapshot.buckets(ROUTE_LATENCY.name, method="GET", route="/health")["0.5"] == 0
    assert snapshot.buckets(ROUTE_LATENCY.name, method="POST", route="/authenticate")["0.5"] == 1


def test_the_buckets_are_increasing_and_labelled_as_prometheus_writes_them(collector):
    assert list(LATENCY_BUCKETS) == sorted(set(LATENCY_BUCKETS))
    labels = list(collector.snapshot().buckets(REQUEST_LATENCY.name))
    assert labels[-1] == "+Inf"
    assert [float(label) for label in labels[:-1]] == list(LATENCY_BUCKETS)
    # A whole number has no decimal point, and nothing is in scientific notation
    assert {"0.005", "1", "2.5", "10", "20"} <= set(labels)


@pytest.mark.parametrize(
    ("seconds", "first_bucket"),
    [
        (0.0, "0.005"),
        (0.005, "0.005"),
        (0.0051, "0.025"),
        (0.54, "0.6"),
        (1.0, "1"),
        (10.0, "10"),
        # What a call that runs into the 10-second timeout measures
        (10.2, "20"),
        (20.0, "20"),
        (20.1, "+Inf"),
    ],
)
def test_an_observation_counts_in_every_bucket_at_or_above_it(collector, seconds, first_bucket):
    """`le` means less than or equal, so a value on a bound belongs to that bucket."""
    collector.observe(REQUEST_LATENCY, seconds)

    buckets = collector.snapshot().buckets(REQUEST_LATENCY.name)

    labels = list(buckets)
    position = labels.index(first_bucket)
    assert list(buckets.values()) == [0] * position + [1] * (len(labels) - position)


def test_the_last_bucket_is_the_count(collector):
    for seconds in (0.001, 0.3, 0.3, 4.0, 60.0):
        collector.observe(REQUEST_LATENCY, seconds)
    snapshot = collector.snapshot()
    assert snapshot.buckets(REQUEST_LATENCY.name)["+Inf"] == snapshot.value(f"{REQUEST_LATENCY.name}_count") == 5


def test_a_histogram_never_observed_has_empty_buckets(collector):
    buckets = collector.snapshot().buckets(ROUTE_LATENCY.name, method="GET", route="/health")
    assert len(buckets) == len(LATENCY_BUCKETS) + 1
    assert set(buckets.values()) == {0}


def test_a_quantile_is_interpolated_within_its_bucket(collector):
    """Worked by hand: 10 observations, 4 of them up to 0.4 s and 6 more up to 0.5 s.

    The median is the 5th, which is 1/6 of the way into the second bucket; the 95th percentile is the 9.5th.
    """
    for seconds in [0.35] * 4 + [0.45] * 6:
        collector.observe(REQUEST_LATENCY, seconds)
    snapshot = collector.snapshot()

    assert snapshot.quantile(REQUEST_LATENCY.name, 0.4) == pytest.approx(0.4)
    assert snapshot.quantile(REQUEST_LATENCY.name, 0.5) == pytest.approx(0.4 + 0.1 * 1 / 6)
    assert snapshot.quantile(REQUEST_LATENCY.name, 0.95) == pytest.approx(0.4 + 0.1 * 5.5 / 6)


def test_the_first_bucket_starts_at_zero(collector):
    collector.observe(REQUEST_LATENCY, 0.001)
    assert collector.snapshot().quantile(REQUEST_LATENCY.name, 0.5) == pytest.approx(0.0025)


def test_a_quantile_beyond_the_last_bound_is_the_last_bound(collector):
    """Nothing says how far beyond it, so the bound is returned, as histogram_quantile does."""
    collector.observe(REQUEST_LATENCY, 60.0)
    assert collector.snapshot().quantile(REQUEST_LATENCY.name, 0.5) == LATENCY_BUCKETS[-1]


def test_a_quantile_of_nothing_is_none(collector):
    assert collector.snapshot().quantile(REQUEST_LATENCY.name, 0.5) is None


def test_a_quantile_is_of_its_own_label_set(collector):
    collector.observe(ROUTE_LATENCY, 0.001, method="GET", route="/health")
    collector.observe(ROUTE_LATENCY, 4.0, method="POST", route="/authenticate")
    snapshot = collector.snapshot()
    assert snapshot.quantile(ROUTE_LATENCY.name, 0.99, method="GET", route="/health") <= 0.005
    assert snapshot.quantile(ROUTE_LATENCY.name, 0.99, method="POST", route="/authenticate") > 2.5


def test_a_quantile_falls_in_the_bucket_of_the_exact_one(collector):
    """The estimate can be off by no more than the width of the bucket the exact percentile is in."""
    generator = random.Random(202)
    latencies = sorted(generator.lognormvariate(math.log(0.54), 0.5) for _ in range(3000))
    for seconds in latencies:
        collector.observe(REQUEST_LATENCY, seconds)
    snapshot = collector.snapshot()

    for q in (0.5, 0.95, 0.99):
        exact = latencies[math.ceil(q * len(latencies)) - 1]
        upper = next(bound for bound in LATENCY_BUCKETS if exact <= bound)
        lower = max((bound for bound in LATENCY_BUCKETS if bound < upper), default=0.0)
        estimate = snapshot.quantile(REQUEST_LATENCY.name, q)
        assert estimate is not None
        assert lower < estimate <= upper


def test_snapshot_is_isolated_from_later_mutation(collector):
    """A snapshot copies each series, so a renderer iterating it cannot observe a concurrent write."""
    before = collector.snapshot()
    collector.increment(REQUESTS_TOTAL)
    assert before.value(REQUESTS_TOTAL.name) == 0.0
    assert collector.snapshot().value(REQUESTS_TOTAL.name) == 1.0


def test_a_snapshot_s_buckets_are_isolated_from_later_mutation(collector):
    collector.observe(REQUEST_LATENCY, 0.5)
    before = collector.snapshot()
    collector.observe(REQUEST_LATENCY, 0.5)
    assert before.buckets(REQUEST_LATENCY.name)["+Inf"] == 1
    assert collector.snapshot().buckets(REQUEST_LATENCY.name)["+Inf"] == 2


def test_snapshot_value_defaults_to_zero_for_an_unrecorded_series(collector):
    assert collector.snapshot().value(RESPONSES_BY_STATUS.name, status="418") == 0.0
    assert collector.snapshot().value("pesu_auth_not_a_real_metric") == 0.0


def test_samples_are_label_sorted(collector):
    for status in ("500", "200", "401"):
        collector.increment(RESPONSES_BY_STATUS, status=status)
    statuses = [labels["status"] for labels, _ in collector.snapshot().samples(RESPONSES_BY_STATUS.name)]
    assert statuses == ["200", "401", "500"]


def test_samples_of_an_unrecorded_series_is_empty(collector):
    assert list(collector.snapshot().samples(AUTHENTICATION_REQUESTS.name)) == []


def test_uptime_is_measured_from_the_start_time():
    clock = iter([1000.0, 1042.5])
    collector = MetricsCollector(clock=lambda: next(clock))
    assert collector.snapshot().uptime_seconds == 42.5


def test_uptime_is_never_negative():
    """A clock that steps backwards must not produce a negative uptime."""
    clock = iter([1000.0, 900.0])
    collector = MetricsCollector(clock=lambda: next(clock))
    assert collector.snapshot().uptime_seconds == 0.0


def test_default_clock_is_wall_time():
    """The injected clock is a test seam; the default must still be real time."""
    assert MetricsCollector().snapshot().start_time > 0


def test_metric_family_is_immutable():
    family = MetricFamily("x", "y", "counter")
    with pytest.raises(AttributeError):
        setattr(family, "name", "z")


def test_a_label_cannot_shadow_the_amount(collector):
    """`value` is positional-only, so a family may declare a label of that name safely."""
    from app.metrics.collector import MetricFamily

    family = MetricFamily("pesu_auth_odd_total", "doc", "counter", ("value",))
    collector.increment(family, 3, value="x")
    assert collector.snapshot().value(family.name, value="x") == 3.0


def test_a_label_cannot_shadow_the_observation(collector):
    from app.metrics.collector import MetricFamily

    family = MetricFamily("pesu_auth_odd_seconds", "doc", "histogram", ("seconds",))
    collector.observe(family, 1.5, seconds="x")
    assert collector.snapshot().value(f"{family.name}_sum", seconds="x") == 1.5


def test_every_defined_family_is_registered():
    """`FAMILIES` drives both seeding and rendering.

    A family defined but left out of it would be collected into and then never exposed -- silently,
    since nothing else would notice. This keeps the list from drifting from the module.
    """
    from app.metrics import collector as module

    defined = {
        value.name
        for name, value in vars(module).items()
        if isinstance(value, MetricFamily) and not name.startswith("_")
    }
    assert defined == {family.name for family in FAMILIES}


def test_family_names_are_unique():
    names = [family.name for family in FAMILIES]
    assert len(names) == len(set(names))


def test_no_family_name_collides_with_a_histogram_series():
    """A counter named `x_sum` would be indistinguishable from the sum series of a histogram `x`."""
    histogram_series = {
        f"{family.name}_{suffix}"
        for family in FAMILIES
        if family.metric_type == "histogram"
        for suffix in ("bucket", "sum", "count")
    }
    assert histogram_series.isdisjoint({family.name for family in FAMILIES})


def test_no_histogram_has_a_label_named_le():
    """Prometheus keeps `le` for the buckets' bounds."""
    for family in FAMILIES:
        assert "le" not in family.labels, family.name


def test_every_family_name_is_a_valid_prometheus_identifier():
    import re

    for family in FAMILIES:
        assert re.fullmatch(r"[a-zA-Z_:][a-zA-Z0-9_:]*", family.name), family.name
        for label in family.labels:
            assert re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", label), (family.name, label)


def test_every_family_documents_itself_within_one_exposition_line():
    """HELP text is rendered into the docs example, which is linted at 120 characters."""
    for family in FAMILIES:
        assert len(f"# HELP {family.name} {family.documentation}") <= 118, family.name
        assert family.documentation.endswith("."), family.name
