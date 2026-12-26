"""Custom docs for the /metrics PESUAuth endpoint."""

from typing import Any

from app.docs.base import ApiDocs
from app.metrics.collector import (
    AUTHENTICATION_LATENCY,
    REQUEST_LATENCY,
    ROUTE_LATENCY,
    UPSTREAM_LATENCY,
    LabelKey,
    MetricFamily,
    MetricsSnapshot,
)
from app.metrics.prometheus import render_histogram
from app.models import ErrorResponseModel, MetricsModel
from app.models.metrics import LatencyModel

_INTERNAL_SERVER_ERROR = {
    "description": "Internal Server Error.",
    "model": ErrorResponseModel,
    "content": {
        "application/json": {
            "example": {
                "status": False,
                "code": "INTERNAL_ERROR",
                "message": "Internal Server Error. Please try again later.",
                "timestamp": "2024-07-28T22:30:10.103368+05:30",
            }
        }
    },
}

# Every latency in both examples: its sum, and how many requests fell in each bucket. The averages, percentiles and
# cumulative buckets are worked out from these by the code that serves them, so they cannot disagree.
_LATENCIES: dict[str, dict[LabelKey, tuple[float, tuple[int, ...]]]] = {
    REQUEST_LATENCY.name: {
        (): (481.461, (508, 5, 0, 0, 10, 108, 219, 191, 140, 65, 27, 7, 0, 0, 3, 0)),
    },
    ROUTE_LATENCY.name: {
        (("method", "GET"), ("route", "/")): (0.08, (3, 5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        (("method", "GET"), ("route", "/health")): (0.413, (302, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        (("method", "GET"), ("route", "/metrics")): (0.36, (180, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        (("method", "GET"), ("route", "/readme")): (0.008, (8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
        (("method", "POST"), ("route", "/authenticate")): (
            480.6,
            (15, 0, 0, 0, 10, 108, 219, 191, 140, 65, 27, 7, 0, 0, 3, 0),
        ),
    },
    AUTHENTICATION_LATENCY.name: {
        (("profile", "false"),): (257.0, (0, 0, 0, 0, 7, 71, 159, 131, 75, 21, 8, 2, 0, 0, 0, 0)),
        (("profile", "true"),): (108.2, (0, 0, 0, 0, 0, 0, 6, 19, 46, 38, 17, 4, 0, 0, 0, 0)),
    },
    UPSTREAM_LATENCY.name: {
        (("operation", "login"),): (431.5, (0, 0, 0, 0, 12, 117, 261, 213, 118, 31, 12, 4, 0, 0, 2, 0)),
        (("operation", "profile_fetch"),): (47.3, (0, 0, 0, 21, 68, 29, 9, 3, 2, 0, 0, 0, 0, 0, 1, 0)),
    },
}


def _snapshot(name: str, labels: dict[str, str]) -> MetricsSnapshot:
    """Build a snapshot holding one latency of the examples.

    Args:
        name (str): The histogram family's name.
        labels (dict[str, str]): The label set.

    Returns:
        MetricsSnapshot: A snapshot with nothing else in it.
    """
    key = tuple(sorted(labels.items()))
    total, counts = _LATENCIES[name][key]
    return MetricsSnapshot(
        start_time=0.0,
        uptime_seconds=0.0,
        values={f"{name}_sum": {key: total}, f"{name}_count": {key: float(sum(counts))}},
        bucket_counts={name: {key: counts}},
    )


def _latency(family: MetricFamily, **labels: str) -> dict[str, Any]:
    """Build one latency object of the JSON example.

    Args:
        family (MetricFamily): The histogram family.
        **labels (str): The label set.

    Returns:
        dict[str, Any]: The object, as the endpoint returns it.
    """
    return LatencyModel.from_snapshot(_snapshot(family.name, labels), family.name, **labels).model_dump(by_alias=True)


def _histogram(family: MetricFamily, **labels: str) -> str:
    """Build the sample lines of one histogram of the Prometheus example.

    Args:
        family (MetricFamily): The histogram family.
        **labels (str): The label set.

    Returns:
        str: The lines, as the endpoint returns them, newline terminated.
    """
    return "".join(f"{line}\n" for line in render_histogram(_snapshot(family.name, labels), family.name))


# One label set per family, so every metric is represented without pasting the whole payload into a
# Swagger dropdown. A real response repeats each labelled family once per label set.
_PROMETHEUS_EXAMPLE = (
    """\
# HELP pesu_auth_requests_total HTTP requests received.
# TYPE pesu_auth_requests_total counter
pesu_auth_requests_total 1284
# HELP pesu_auth_requests_success_total HTTP requests answered with a status below 400.
# TYPE pesu_auth_requests_success_total counter
pesu_auth_requests_success_total 1102
# HELP pesu_auth_requests_failed_total HTTP requests answered with a status of 400 or above.
# TYPE pesu_auth_requests_failed_total counter
pesu_auth_requests_failed_total 181
# HELP pesu_auth_responses_total HTTP responses, by status code.
# TYPE pesu_auth_responses_total counter
pesu_auth_responses_total{status="200"} 1094
# HELP pesu_auth_route_requests_total HTTP requests, by matched route and method.
# TYPE pesu_auth_route_requests_total counter
pesu_auth_route_requests_total{method="GET",route="/"} 8
# HELP pesu_auth_errors_total Errors rendered by an exception handler, by exception class.
# TYPE pesu_auth_errors_total counter
pesu_auth_errors_total{type="AuthenticationError"} 157
# HELP pesu_auth_authentication_requests_total Authentication requests, by whether profile data was requested.
# TYPE pesu_auth_authentication_requests_total counter
pesu_auth_authentication_requests_total{profile="false"} 640
# HELP pesu_auth_authentication_results_total Authentication attempts, by outcome. errors_total says why one failed.
# TYPE pesu_auth_authentication_results_total counter
pesu_auth_authentication_results_total{result="failure"} 169
# HELP pesu_auth_authentication_latency_seconds Seconds a successful login took, by whether it asked for the profile.
# TYPE pesu_auth_authentication_latency_seconds histogram
"""
    + _histogram(AUTHENTICATION_LATENCY, profile="false")
    + """\
# HELP pesu_auth_profile_field_filtering_total Profile fetches, by whether the caller narrowed the fields returned.
# TYPE pesu_auth_profile_field_filtering_total counter
pesu_auth_profile_field_filtering_total{enabled="false"} 90
# HELP pesu_auth_profile_parse_errors_total Profile problems, keyed by what was missing, unreadable or unmapped.
# TYPE pesu_auth_profile_parse_errors_total counter
pesu_auth_profile_parse_errors_total{reason="unknown_campus_code"} 3
# HELP pesu_auth_rate_limited_total Requests a rate limit turned away, by which limit.
# TYPE pesu_auth_rate_limited_total counter
pesu_auth_rate_limited_total{limit="ip"} 2
# HELP pesu_auth_validation_errors_total Request validation failures, by the field that failed.
# TYPE pesu_auth_validation_errors_total counter
pesu_auth_validation_errors_total{field="password"} 4
# HELP pesu_auth_failures_total Failed requests, by whose fault it was: the caller's (4xx) or ours (5xx).
# TYPE pesu_auth_failures_total counter
pesu_auth_failures_total{fault="client"} 172
# HELP pesu_auth_request_latency_seconds Seconds from receiving a request to starting its response.
# TYPE pesu_auth_request_latency_seconds histogram
"""
    + _histogram(REQUEST_LATENCY)
    + """\
# HELP pesu_auth_route_latency_seconds Seconds from receiving a request to starting its response, by route.
# TYPE pesu_auth_route_latency_seconds histogram
"""
    + _histogram(ROUTE_LATENCY, method="POST", route="/authenticate")
    + """\
# HELP pesu_auth_upstream_requests_total Requests made to PESU Academy, by operation and outcome.
# TYPE pesu_auth_upstream_requests_total counter
pesu_auth_upstream_requests_total{operation="login",outcome="error"} 2
# HELP pesu_auth_upstream_responses_total Responses from PESU Academy, by operation and status code.
# TYPE pesu_auth_upstream_responses_total counter
pesu_auth_upstream_responses_total{operation="login",status="200"} 611
# HELP pesu_auth_upstream_errors_total Requests to PESU Academy that ended in an error, by operation and why.
# TYPE pesu_auth_upstream_errors_total counter
pesu_auth_upstream_errors_total{operation="login",reason="response_timeout"} 2
# HELP pesu_auth_upstream_latency_seconds Seconds spent waiting on PESU Academy, by operation.
# TYPE pesu_auth_upstream_latency_seconds histogram
"""
    + _histogram(UPSTREAM_LATENCY, operation="login")
    + """\
# HELP pesu_auth_upstream_circuit_state Circuit breaker per call to PESU Academy: 0 closed, 1 half-open, 2 open.
# TYPE pesu_auth_upstream_circuit_state gauge
pesu_auth_upstream_circuit_state{operation="login"} 0
pesu_auth_upstream_circuit_state{operation="profile_fetch"} 0
# HELP pesu_auth_upstream_circuit_opened_total Times each circuit breaker opened, failed trials included.
# TYPE pesu_auth_upstream_circuit_opened_total counter
pesu_auth_upstream_circuit_opened_total{operation="login"} 0
pesu_auth_upstream_circuit_opened_total{operation="profile_fetch"} 0
# HELP pesu_auth_http_clients_total Upstream HTTP client lifecycle. created minus closed is how many are still open.
# TYPE pesu_auth_http_clients_total counter
pesu_auth_http_clients_total{event="closed"} 770
# HELP pesu_auth_lifespan_events_total Application lifespan events, by kind.
# TYPE pesu_auth_lifespan_events_total counter
pesu_auth_lifespan_events_total{event="startup"} 1
# HELP pesu_auth_requests_in_flight Requests received but not yet answered.
# TYPE pesu_auth_requests_in_flight gauge
pesu_auth_requests_in_flight 1
# HELP pesu_auth_build_info The running version and environment, as labels. Always 1.
# TYPE pesu_auth_build_info gauge
pesu_auth_build_info{environment="production",version="5.0.0"} 1
# HELP pesu_auth_process_start_time_seconds Start time of the process since the Unix epoch, in seconds.
# TYPE pesu_auth_process_start_time_seconds gauge
pesu_auth_process_start_time_seconds 1757660400.12
"""
)

_JSON_EXAMPLE = {
    # A past version, never the running one: scripts/export_openapi.py replaces that one, and only where it stands alone
    "build": {"environment": "production", "version": "5.0.0"},
    "startTimeSeconds": 1757660400.12,
    "uptimeSeconds": 86400.0,
    "requests": {"total": 1284, "success": 1102, "failed": 181},
    "latency": _latency(REQUEST_LATENCY),
    "authentication": {"total": 774, "withProfile": 134, "withoutProfile": 640},
    "responsesByStatus": {"200": 1094, "308": 8, "400": 12, "401": 157, "429": 3, "500": 4, "502": 5},
    "requestsByRoute": {
        "GET /": {"requests": 8, "latency": _latency(ROUTE_LATENCY, method="GET", route="/")},
        "GET /health": {"requests": 302, "latency": _latency(ROUTE_LATENCY, method="GET", route="/health")},
        "GET /metrics": {"requests": 180, "latency": _latency(ROUTE_LATENCY, method="GET", route="/metrics")},
        "GET /readme": {"requests": 8, "latency": _latency(ROUTE_LATENCY, method="GET", route="/readme")},
        "POST /authenticate": {
            "requests": 786,
            "latency": _latency(ROUTE_LATENCY, method="POST", route="/authenticate"),
        },
    },
    "errorsByType": {
        "AuthenticationError": 157,
        "ProfileFetchError": 3,
        "RateLimitError": 3,
        "RequestValidationError": 12,
        "RuntimeError": 4,
        "UpstreamError": 2,
    },
    "requestsInFlight": 1,
    "failuresByFault": {"client": 172, "server": 9},
    "rateLimited": {"failed_logins": 1, "ip": 2},
    "validationErrorsByField": {"password": 4, "username": 8},
    "authenticationResults": {"failure": 169, "success": 604},
    "authenticationLatency": {
        "false": _latency(AUTHENTICATION_LATENCY, profile="false"),
        "true": _latency(AUTHENTICATION_LATENCY, profile="true"),
    },
    "profileFieldFiltering": {"false": 90, "true": 40},
    "profileParseErrors": {"missing_field": 2, "unexpected_value": 1, "unknown_campus_code": 3},
    "upstream": {
        "login": {
            "success": 768,
            "error": 2,
            "cancelled": 0,
            "errorsByReason": {"response_timeout": 2},
            "latency": _latency(UPSTREAM_LATENCY, operation="login"),
            "responsesByStatus": {"200": 611, "401": 157},
        },
        "profile_fetch": {
            "success": 132,
            "error": 1,
            "cancelled": 0,
            "errorsByReason": {"response_timeout": 1},
            "latency": _latency(UPSTREAM_LATENCY, operation="profile_fetch"),
            "responsesByStatus": {"200": 130, "502": 2},
        },
    },
    "upstreamCircuitState": {"login": 0, "profile_fetch": 0},
    "upstreamCircuitOpened": {"login": 0, "profile_fetch": 0},
    "httpClients": {"closed": 770, "created": 771},
    "lifespanEvents": {"startup": 1},
}

metrics_docs = ApiDocs(
    request_examples={},
    response_examples={
        200: {
            "description": "The collected metrics, in the format named by `fmt`.",
            "model": MetricsModel,
            "content": {
                "text/plain": {"schema": {"type": "string"}, "example": _PROMETHEUS_EXAMPLE},
                "application/json": {"example": _JSON_EXAMPLE},
            },
        },
        400: {
            "description": "Unrecognised value for `fmt`.",
            "model": ErrorResponseModel,
            "content": {
                "application/json": {
                    "example": {
                        "status": False,
                        "code": "VALIDATION_ERROR",
                        "message": (
                            "Could not validate request data - query.fmt: Input should be 'prometheus' or 'json'"
                        ),
                        "timestamp": "2024-07-28T22:30:10.103368+05:30",
                    }
                }
            },
        },
        401: {
            "description": (
                "The server has `METRICS_TOKEN` set and the request did not present it. The "
                "response carries `WWW-Authenticate: Bearer`. While `METRICS_TOKEN` is unset this "
                "cannot occur and the endpoint needs no credentials."
            ),
            "model": ErrorResponseModel,
            "content": {
                "application/json": {
                    "example": {
                        "status": False,
                        "code": "METRICS_TOKEN_INVALID",
                        "message": "Invalid or missing metrics token.",
                        "timestamp": "2024-07-28T22:30:10.103368+05:30",
                    }
                }
            },
        },
        500: _INTERNAL_SERVER_ERROR,
    },
)
