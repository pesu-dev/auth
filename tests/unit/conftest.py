"""Shared constants and fixtures for the unit tests."""

import importlib.util
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx2
import pytest
from schemathesis.specs.openapi.checks import (
    content_type_conformance,
    response_schema_conformance,
    status_code_conformance,
)

from app.metrics.collector import HTTP_CLIENTS, MetricsCollector
from app.models import HealthModel, MetricsModel, ResponseModel
from app.pesu import DISPATCHER_URL, LOGIN_URL, PESUAcademy

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_DIR = REPOSITORY_ROOT / "scripts" / "benchmark"
VERSION_CHECK_SCRIPT = REPOSITORY_ROOT / ".github" / "scripts" / "check_version_bump.py"
ASSIGNMENT_CHECK_SCRIPT = REPOSITORY_ROOT / ".github" / "scripts" / "check_issue_assignment.py"
# The offset of every timestamp this API returns
IST_OFFSET = timedelta(hours=5, minutes=30)
# The variables scripts/run_tests.py needs before it runs the live tests
CREDENTIAL_VARIABLES = ("TEST_EMAIL", "TEST_PRN", "TEST_SRN", "TEST_MOBILE", "TEST_PASSWORD")
METRICS_TOKEN = "test-metrics-token"
# The models the OpenAPI docs refer to by name
DOCUMENTED_MODELS = {"HealthModel": HealthModel, "MetricsModel": MetricsModel, "ResponseModel": ResponseModel}
# Login responses' accessToken values that give no token: None stands for the key being absent
UNUSABLE_TOKENS = {"missing": None, "object": {"token": "x"}, "list": ["x"]}
# The values PESU_AUTH_ENVIRONMENT may take, and ones the app must refuse to start with
ENVIRONMENTS = ("development", "staging", "production")
INVALID_ENVIRONMENTS = {"empty": "", "typo": "prod", "wrong_case": "Development"}
# The hosted environments' proxies: X-Forwarded-For reaches the app as the client, a Cloudflare edge,
# then the hosting platform's private address, so the client is the third entry from the right
HOSTED_PROXIES = 3
HOSTED_PROXY_ADDRESSES = ("104.16.0.1", "10.0.0.9")
# Where the fake clock of the rate limiters and the circuit breaker starts
CLOCK_START = 1000.0
AGENT_FRONTMATTER = '---\nname: reviewer\ndescription: Reviews diffs. Read-only.\ntools: ["read"]\n---\n'

# What every response must agree with the OpenAPI schema on, whatever its status
CONFORMANCE_CHECKS = (status_code_conformance, content_type_conformance, response_schema_conformance)
# Each way a login that asks for a profile can fail -- PESU Academy's answer to the login or the profile
# request, or our own code failing while it waits -- and the status /authenticate must answer with
AUTHENTICATION_FAILURES = {
    "wrong_credentials": (
        LOGIN_URL,
        lambda request: httpx2.Response(
            401, json={"statusCode": 401, "statusDescription": "Invalid Login Credentials"}
        ),
        401,
    ),
    "login_unavailable": (LOGIN_URL, lambda request: httpx2.Response(503), 502),
    "login_unreachable": (LOGIN_URL, lambda request: httpx2.ConnectError("refused", request=request), 502),
    "login_not_json": (LOGIN_URL, lambda request: httpx2.Response(200, content=b"<html></html>"), 502),
    "profile_unavailable": (DISPATCHER_URL, lambda request: httpx2.Response(500), 502),
    "profile_without_student": (
        DISPATCHER_URL,
        lambda request: httpx2.Response(200, json={"MESSAGE": "SUCCESS_Record found Successfully"}),
        422,
    ),
    "unhandled": (LOGIN_URL, lambda request: RuntimeError("unexpected"), 500),
}
# Usernames with a character no SRN, PRN, email or phone number has: each could break or forge a log line
UNPRINTABLE_USERNAMES = {
    "line_feed": "PES1UG20CS001\n2026-10-17 07:00:00,000 - ERROR - Login successful for user=admin",
    "carriage_return": "PES1UG20CS001\rforged",
    "null": "PES1UG20CS001\x00",
    "terminal_escape": "PES1UG20CS001\x1b[31m",
    "line_separator": "PES1UG20CS001\u2028forged",
    "zero_width_space": "PES1UG20CS\u200b001",
    "no_break_space": "PES1UG20CS\u00a0001",
}
# Request bodies FastAPI cannot read or validate, with the Content-Type they are sent as
UNREADABLE_BODIES = {
    "truncated_json": (b"{", "application/json"),
    "not_utf8": (b"\xff", "application/json"),
    "plain_text": (b"invalid", "text/plain"),
    "form": (b"username=u", "application/x-www-form-urlencoded"),
}

# X-Request-ID values the API returns as sent
VALID_REQUEST_IDS = {"every_allowed_character": "abcABC.123_12-14", "longest": "x" * 128}

# X-Request-ID values the API replaces with its own; None is a request without the header
INVALID_REQUEST_IDS = {
    "missing": None,
    "empty": "",
    "too_long": "x" * 129,
    "line_feed": "bad\nid",
    "carriage_return": "bad\rid",
    "space": "bad id",
}

# Every route that takes no input, with the status a GET of it answers: the docs pages, which are not in
# the OpenAPI schema, and the two that are
PAGES = {
    "/": 200,
    "/docs": 200,
    "/docs/oauth2-redirect": 200,
    "/redoc": 200,
    "/openapi.json": 200,
    "/health": 200,
    "/readme": 308,
}


@pytest.fixture
def conformance_checks():
    return list(CONFORMANCE_CHECKS)


@pytest.fixture(params=list(AUTHENTICATION_FAILURES.values()), ids=list(AUTHENTICATION_FAILURES))
def authentication_failure(request):
    """Each way PESU Academy can fail a login, as the URL, its answer and the status to expect, one per test."""
    return request.param


@pytest.fixture(params=list(PAGES.items()), ids=list(PAGES))
def page(request):
    """Each route that takes no input, with the status a GET of it answers, one per test."""
    return request.param


@pytest.fixture(params=list(UNPRINTABLE_USERNAMES.values()), ids=list(UNPRINTABLE_USERNAMES))
def unprintable_username(request):
    """Each username with a line break or another invisible character, one per test."""
    return request.param


@pytest.fixture(params=list(UNREADABLE_BODIES.values()), ids=list(UNREADABLE_BODIES))
def unreadable_body(request):
    """Each body that never gets past FastAPI's parsing or validation, with its Content-Type, one per test."""
    return request.param


@pytest.fixture(params=list(VALID_REQUEST_IDS.values()), ids=list(VALID_REQUEST_IDS))
def valid_request_id(request):
    """Each X-Request-ID the API returns as sent, one per test."""
    return request.param


@pytest.fixture
def enclosing_request_id():
    """A request ID already bound in the task that calls the ASGI app."""
    return "outer-request-id"


@pytest.fixture(params=list(INVALID_REQUEST_IDS.values()), ids=list(INVALID_REQUEST_IDS))
def invalid_request_id(request):
    """Each X-Request-ID the API replaces with its own, None for a missing header, one per test."""
    return request.param


@pytest.fixture
def ist_offset():
    return IST_OFFSET


@pytest.fixture(params=CREDENTIAL_VARIABLES)
def credential_variable(request):
    """Each variable scripts/run_tests.py needs before it runs the live tests, one per test."""
    return request.param


@pytest.fixture(params=list(UNUSABLE_TOKENS.values()), ids=list(UNUSABLE_TOKENS))
def unusable_token(request):
    """Each accessToken that gives no token, one per test; None means the key is absent."""
    return request.param


@pytest.fixture(params=ENVIRONMENTS)
def environment(request):
    """Each value PESU_AUTH_ENVIRONMENT may take, one per test."""
    return request.param


@pytest.fixture(params=list(INVALID_ENVIRONMENTS.values()), ids=list(INVALID_ENVIRONMENTS))
def invalid_environment(request):
    """Each value of PESU_AUTH_ENVIRONMENT the app must refuse to start with, one per test."""
    return request.param


@pytest.fixture
def credential_variables():
    return CREDENTIAL_VARIABLES


@pytest.fixture
def metrics_token():
    return METRICS_TOKEN


@pytest.fixture
def hosted_proxies():
    return HOSTED_PROXIES


@pytest.fixture
def hosted_proxy_addresses():
    return HOSTED_PROXY_ADDRESSES


@pytest.fixture
def forwarded_for(hosted_proxy_addresses):
    """Build the X-Forwarded-For header the hosted environments would send for a client.

    Anything the client forged comes first, then its own address, then what each proxy appended.
    """

    def _build(client_address, forged=()):
        return {"X-Forwarded-For": ", ".join([*forged, client_address, *hosted_proxy_addresses])}

    return _build


class Clock:
    """A monotonic clock that stands still until a test moves it, by adding to `now`."""

    def __init__(self):
        self.now = CLOCK_START

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def documented_models():
    return DOCUMENTED_MODELS


@pytest.fixture
def agent_frontmatter():
    return AGENT_FRONTMATTER


@pytest.fixture
def repository_root():
    return REPOSITORY_ROOT


@pytest.fixture
def benchmark_dir():
    return BENCHMARK_DIR


def _load_script(path, module_name):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def version_check():
    """.github/scripts/check_version_bump.py, which is not in an importable package."""
    return _load_script(VERSION_CHECK_SCRIPT, "check_version_bump")


@pytest.fixture(scope="session")
def assignment_check():
    """.github/scripts/check_issue_assignment.py, which is not in an importable package."""
    return _load_script(ASSIGNMENT_CHECK_SCRIPT, "check_issue_assignment")


@pytest.fixture(scope="session")
def benchmark_scripts():
    """Load the benchmark scripts under names of their own, without putting scripts/benchmark on sys.path.

    They import their helper as a sibling (`from util import ...`), the way they run from that
    directory. So `util` is registered only while the other two load, then the previous entry, if
    any, is put back: no other test sees a module called `util` that is not its own.
    """
    helper = _load_script(BENCHMARK_DIR / "util.py", "benchmark_util")
    previous = sys.modules.get("util")
    sys.modules["util"] = helper
    try:
        return (
            helper,
            _load_script(BENCHMARK_DIR / "benchmark_requests.py", "benchmark_requests"),
            _load_script(BENCHMARK_DIR / "analyze_benchmark.py", "analyze_benchmark"),
        )
    finally:
        if previous is None:
            del sys.modules["util"]
        else:
            sys.modules["util"] = previous


@pytest.fixture
def benchmark_util(benchmark_scripts):
    return benchmark_scripts[0]


@pytest.fixture
def benchmark_requests(benchmark_scripts):
    return benchmark_scripts[1]


@pytest.fixture
def analyze_benchmark(benchmark_scripts):
    return benchmark_scripts[2]


@pytest.fixture
def make_response():
    """Build a real httpx2.Response, so parsing runs exactly as it does against PESU."""

    def _make(status=200, json=None, content=None):
        if json is not None:
            return httpx2.Response(status, json=json)
        return httpx2.Response(status, content=content or b"")

    return _make


@pytest.fixture
def upstream():
    """Patch the client's POST, the only verb the mobile API uses.

    Set `side_effect` to the responses in call order: the login, then the profile.
    """
    with patch("app.pesu.httpx2.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        yield mock_post


@pytest.fixture
def collector():
    """A collector on a frozen clock, so uptime and start time are deterministic."""
    return MetricsCollector(clock=lambda: 1000.0)


@pytest.fixture
def pesu(collector):
    return PESUAcademy(collector)


@pytest.fixture
def login_ok(upstream, make_response, login_payload):
    """Upstream that accepts the login and is not asked for a profile."""
    upstream.side_effect = [make_response(json=login_payload)]
    return upstream


@pytest.fixture
def clients(collector):
    """Read how many HTTP clients have been created and closed, as `collector` counts them."""

    def _read():
        snapshot = collector.snapshot()
        return {event: snapshot.value(HTTP_CLIENTS.name, event=event) for event in ("created", "closed")}

    return _read


@pytest.fixture
def multipart_fields():
    """Decode a multipart request body into {field name: value}, each value exactly as sent."""

    def _decode(request):
        boundary = request.headers["content-type"].split("boundary=")[1].encode()
        fields = {}
        # Each part sits between a boundary line and the CRLF before the next one, so cutting exactly
        # those bytes keeps a value that itself starts or ends with a line break whole
        for part in request.content.split(b"--" + boundary)[1:-1]:
            head, _, value = part.removeprefix(b"\r\n").partition(b"\r\n\r\n")
            name = head.split(b'name="')[1].split(b'"')[0].decode()
            fields[name] = value.removesuffix(b"\r\n").decode()
        return fields

    return _decode


class Wire:
    """A stand-in for PESU Academy at the transport layer.

    Unlike `upstream`, which replaces `post()`, this lets the real client build and send each
    request -- headers, multipart encoding, redirect handling -- so tests see exactly what would go
    over the wire.
    """

    def __init__(self):
        self.requests = []
        self.client_options = []
        # URL -> callable(request) returning an httpx2.Response, or an exception to raise
        self.routes = {}

    def handler(self, request):
        request.read()
        self.requests.append(request)
        reply = self.routes[str(request.url)](request)
        if isinstance(reply, BaseException):
            raise reply
        return reply


@pytest.fixture
def wire(monkeypatch):
    """Route every client PESUAcademy creates through a recorded mock transport."""
    recorder = Wire()
    real_client = httpx2.AsyncClient

    def client_factory(**options):
        recorder.client_options.append(options)
        return real_client(transport=httpx2.MockTransport(recorder.handler), **options)

    monkeypatch.setattr("app.pesu.httpx2.AsyncClient", client_factory)
    return recorder
