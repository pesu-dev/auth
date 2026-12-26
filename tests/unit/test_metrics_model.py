import pytest
from pydantic import TypeAdapter

from app.metrics.collector import (
    AUTHENTICATION_LATENCY,
    AUTHENTICATION_REQUESTS,
    ERRORS_BY_TYPE,
    REQUEST_LATENCY,
    REQUESTS_FAILED,
    REQUESTS_SUCCESS,
    REQUESTS_TOTAL,
    RESPONSES_BY_STATUS,
    ROUTE_LATENCY,
    ROUTE_REQUESTS,
    MetricsCollector,
)
from app.models import MetricsModel
from app.models.metrics import LatencyModel, UpstreamOperationModel


@pytest.fixture
def collector():
    return MetricsCollector(clock=lambda: 1757660400.0)


def test_from_snapshot_on_a_fresh_collector(collector):
    """The collector stores floats and the model is strict, so an un-cast value would raise here."""
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert model.requests.total == 0
    assert model.latency.count == 0
    assert model.latency.average_seconds is None
    assert model.responses_by_status == {}
    assert model.requests_by_route == {}
    assert model.errors_by_type == {}
    assert model.start_time_seconds == 1757660400.0


def test_counts_are_integers_not_floats(collector):
    """A float where an int is declared is exactly what strict=True rejects."""
    collector.increment(REQUESTS_TOTAL, 3)
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert isinstance(model.requests.total, int)
    assert model.requests.total == 3


def test_request_counts_are_carried_through(collector):
    collector.increment(REQUESTS_TOTAL, 10)
    collector.increment(REQUESTS_SUCCESS, 7)
    collector.increment(REQUESTS_FAILED, 3)
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert (model.requests.total, model.requests.success, model.requests.failed) == (10, 7, 3)


def test_average_latency_is_the_mean(collector):
    collector.observe(REQUEST_LATENCY, 1.0)
    collector.observe(REQUEST_LATENCY, 2.0)
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert model.latency.sum_seconds == 3.0
    assert model.latency.count == 2
    assert model.latency.average_seconds == 1.5


def test_latency_has_percentiles_and_buckets(collector):
    for seconds in [0.35] * 90 + [4.0] * 10:
        collector.observe(REQUEST_LATENCY, seconds)
    latency = MetricsModel.from_snapshot(collector.snapshot()).latency
    # The average alone would say 0.7 s, which no request took
    assert latency.average_seconds == pytest.approx(0.715)
    assert latency.p50_seconds == pytest.approx(0.3 + 0.1 * 50 / 90)
    assert latency.p95_seconds == pytest.approx(2.5 + 2.5 * 5 / 10)
    assert latency.p99_seconds == pytest.approx(2.5 + 2.5 * 9 / 10)
    assert latency.buckets["0.3"] == 0
    assert latency.buckets["0.4"] == 90
    assert latency.buckets["+Inf"] == 100


def test_login_latency_is_split_by_profile(collector):
    collector.observe(AUTHENTICATION_LATENCY, 0.5, profile="false")
    collector.observe(AUTHENTICATION_LATENCY, 0.9, profile="true")
    collector.observe(AUTHENTICATION_LATENCY, 0.7, profile="true")
    latency = MetricsModel.from_snapshot(collector.snapshot()).authentication_latency
    assert set(latency) == {"false", "true"}
    assert latency["false"].count == 1
    assert latency["true"].count == 2
    assert latency["true"].average_seconds == pytest.approx(0.8)


@pytest.mark.parametrize("model", [MetricsModel, LatencyModel, UpstreamOperationModel])
def test_every_field_s_example_is_complete(model):
    """An example that holds a whole latency or operation needs every field of it, or it documents an old shape."""
    for name, field in model.model_fields.items():
        if field.json_schema_extra:
            example = field.json_schema_extra["example"]
            adapter = TypeAdapter(field.annotation)
            assert adapter.dump_python(adapter.validate_python(example), by_alias=True) == example, name


def test_authentication_total_is_the_sum_of_both_splits(collector):
    collector.increment(AUTHENTICATION_REQUESTS, 2, profile="true")
    collector.increment(AUTHENTICATION_REQUESTS, 5, profile="false")
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert model.authentication.with_profile == 2
    assert model.authentication.without_profile == 5
    assert model.authentication.total == 7


def test_responses_are_keyed_by_status(collector):
    collector.increment(RESPONSES_BY_STATUS, status="200")
    collector.increment(RESPONSES_BY_STATUS, status="401")
    collector.increment(RESPONSES_BY_STATUS, status="401")
    assert MetricsModel.from_snapshot(collector.snapshot()).responses_by_status == {"200": 1, "401": 2}


def test_errors_are_keyed_by_exception_class(collector):
    collector.increment(ERRORS_BY_TYPE, type="AuthenticationError")
    assert MetricsModel.from_snapshot(collector.snapshot()).errors_by_type == {"AuthenticationError": 1}


def test_routes_are_keyed_by_method_and_template(collector):
    collector.increment(ROUTE_REQUESTS, method="POST", route="/authenticate")
    collector.observe(ROUTE_LATENCY, 0.5, method="POST", route="/authenticate")
    model = MetricsModel.from_snapshot(collector.snapshot())
    assert set(model.requests_by_route) == {"POST /authenticate"}
    route = model.requests_by_route["POST /authenticate"]
    assert route.requests == 1
    assert route.latency.count == 1
    assert route.latency.average_seconds == 0.5


def test_a_route_with_no_latency_recorded_reports_none(collector):
    """Route counts and route latency are separate series, so one can exist without the other."""
    collector.increment(ROUTE_REQUESTS, method="GET", route="/health")
    route = MetricsModel.from_snapshot(collector.snapshot()).requests_by_route["GET /health"]
    assert route.requests == 1
    assert route.latency.count == 0
    assert route.latency.average_seconds is None


def test_model_dump_uses_camel_case_aliases(collector):
    dumped = MetricsModel.from_snapshot(collector.snapshot()).model_dump(by_alias=True)
    assert "responsesByStatus" in dumped
    assert "requestsByRoute" in dumped
    assert "startTimeSeconds" in dumped
    assert dumped["authentication"].keys() == {"total", "withProfile", "withoutProfile"}
    assert dumped["latency"].keys() == {
        "sumSeconds",
        "count",
        "averageSeconds",
        "p50Seconds",
        "p95Seconds",
        "p99Seconds",
        "buckets",
    }


def test_the_average_and_percentiles_are_present_and_null_rather_than_omitted(collector):
    """Consumers get a stable shape: the key exists on a fresh process rather than appearing later."""
    dumped = MetricsModel.from_snapshot(collector.snapshot()).model_dump(by_alias=True)
    for key in ("averageSeconds", "p50Seconds", "p95Seconds", "p99Seconds"):
        assert dumped["latency"][key] is None


def test_upstream_operations_are_grouped(collector):
    """Calls, failures, latency and upstream status codes gather under one key per operation."""
    from app.metrics.collector import UPSTREAM_LATENCY, UPSTREAM_REQUESTS, UPSTREAM_RESPONSES

    collector.increment(UPSTREAM_REQUESTS, operation="login", outcome="success")
    collector.increment(UPSTREAM_REQUESTS, operation="login", outcome="error")
    collector.increment(UPSTREAM_RESPONSES, operation="login", status="200")
    collector.observe(UPSTREAM_LATENCY, 0.4, operation="login")
    collector.increment(UPSTREAM_REQUESTS, operation="profile_fetch", outcome="success")

    upstream = MetricsModel.from_snapshot(collector.snapshot()).upstream
    assert set(upstream) == {"login", "profile_fetch"}
    assert upstream["login"].success == 1
    assert upstream["login"].error == 1
    assert upstream["login"].responses_by_status == {"200": 1}
    assert upstream["login"].latency.average_seconds == 0.4
    # An operation that raised before any response has no status codes, and must not be dropped
    assert upstream["profile_fetch"].responses_by_status == {}
    assert upstream["profile_fetch"].error == 0


def test_single_label_families_collapse_to_mappings(collector):
    from app.metrics.collector import (
        AUTHENTICATION_RESULTS,
        FAILURES_BY_FAULT,
        HTTP_CLIENTS,
        PROFILE_PARSE_ERRORS,
        VALIDATION_ERRORS,
    )

    collector.increment(FAILURES_BY_FAULT, fault="client")
    collector.increment(VALIDATION_ERRORS, field="username")
    collector.increment(AUTHENTICATION_RESULTS, result="failure")
    collector.increment(PROFILE_PARSE_ERRORS, reason="unknown_campus_code")
    collector.increment(HTTP_CLIENTS, event="created")

    model = MetricsModel.from_snapshot(collector.snapshot())
    assert model.failures_by_fault == {"client": 1}
    assert model.validation_errors_by_field == {"username": 1}
    assert model.authentication_results == {"failure": 1}
    assert model.profile_parse_errors == {"unknown_campus_code": 1}
    assert model.http_clients == {"created": 1}


def test_upstream_errors_are_grouped_by_reason(collector):
    from app.metrics.collector import UPSTREAM_ERRORS, UPSTREAM_REQUESTS

    collector.increment(UPSTREAM_REQUESTS, 3, operation="login", outcome="error")
    collector.increment(UPSTREAM_ERRORS, 2, operation="login", reason="response_timeout")
    collector.increment(UPSTREAM_ERRORS, operation="login", reason="connection_failed")
    collector.increment(UPSTREAM_REQUESTS, operation="profile_fetch", outcome="success")

    upstream = MetricsModel.from_snapshot(collector.snapshot()).upstream
    assert upstream["login"].errors_by_reason == {"connection_failed": 1, "response_timeout": 2}
    assert upstream["profile_fetch"].errors_by_reason == {}


def test_the_build_is_empty_until_the_app_has_started(collector):
    from app.metrics.collector import BUILD_INFO

    assert MetricsModel.from_snapshot(collector.snapshot()).build == {}
    collector.set(BUILD_INFO, 1, version="1.2.3", environment="staging")
    assert MetricsModel.from_snapshot(collector.snapshot()).build == {"version": "1.2.3", "environment": "staging"}


def test_in_flight_is_reported(collector):
    from app.metrics.collector import REQUESTS_IN_FLIGHT

    collector.increment(REQUESTS_IN_FLIGHT)
    assert MetricsModel.from_snapshot(collector.snapshot()).requests_in_flight == 1


def test_the_documented_example_matches_the_model():
    """The Swagger example is what a reader trusts, so it must not drift from the schema."""
    from app.docs import metrics_docs

    example = metrics_docs.response_examples[200]["content"]["application/json"]["example"]
    model = MetricsModel.model_validate(example)
    # Round-trips, so the example uses the camelCase aliases a real response uses
    assert model.model_dump(by_alias=True) == example


def test_the_documented_example_covers_every_field():
    from app.docs import metrics_docs

    example = metrics_docs.response_examples[200]["content"]["application/json"]["example"]
    aliases = {field.alias or name for name, field in MetricsModel.model_fields.items()}
    assert set(example) == aliases
