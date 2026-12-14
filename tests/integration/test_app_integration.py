import asyncio
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.app import app
from app.exceptions.authentication import AuthenticationError, UpstreamError
from app.request_id import REQUEST_ID_HEADER, RequestIdFilter

unhandled_router = APIRouter()


@unhandled_router.get("/raiseUnhandled", include_in_schema=False)
async def raise_unhandled():
    raise RuntimeError("Simulated internal server error")


app.include_router(unhandled_router)


@pytest.fixture(scope="module")
def client():
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.secret_required
def test_integration_authenticate_success_username_email(client):
    payload = {
        "username": os.getenv("TEST_EMAIL"),
        "password": os.getenv("TEST_PASSWORD"),
        "profile": False,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert "profile" not in data
    assert "timestamp" in data
    assert data["message"] == "Login successful."


@pytest.mark.secret_required
def test_integration_authenticate_success_username_prn(client):
    payload = {
        "username": os.getenv("TEST_PRN"),
        "password": os.getenv("TEST_PASSWORD"),
        "profile": False,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert "profile" not in data
    assert "timestamp" in data
    assert data["message"] == "Login successful."


@pytest.mark.secret_required
def test_integration_authenticate_success_username_mobile(client):
    payload = {
        "username": os.getenv("TEST_MOBILE"),
        "password": os.getenv("TEST_PASSWORD"),
        "profile": False,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert "profile" not in data
    assert "timestamp" in data
    assert data["message"] == "Login successful."


@pytest.mark.secret_required
def test_integration_authenticate_success_username_srn(client):
    payload = {"username": os.getenv("TEST_SRN"), "password": os.getenv("TEST_PASSWORD")}

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    assert response.json()["message"] == "Login successful."


@pytest.mark.secret_required
def test_integration_authenticate_with_specific_profile_fields(client, check_live_fields, specific_profile_fields):
    fields = specific_profile_fields
    payload = {
        "username": os.getenv("TEST_EMAIL"),
        "password": os.getenv("TEST_PASSWORD"),
        "profile": True,
        "fields": fields,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert "timestamp" in data
    assert data["message"] == "Login successful."
    check_live_fields(data["profile"], fields)


@pytest.mark.secret_required
def test_integration_authenticate_with_all_profile_fields(client, check_live_profile):
    payload = {
        "username": os.getenv("TEST_EMAIL"),
        "password": os.getenv("TEST_PASSWORD"),
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert "timestamp" in data
    assert data["message"] == "Login successful."
    check_live_profile(data["profile"])


@pytest.mark.secret_required
def test_integration_authenticate_invalid_password(client):
    payload = {
        "username": os.getenv("TEST_EMAIL"),
        "password": "wrongpass",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 401
    data = response.json()
    assert data["status"] is False
    assert "Invalid username or password" in data["message"]


def test_integration_authenticate_missing_username(client):
    payload = {
        "password": "password",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.username: Field required" in data["message"]


def test_integration_authenticate_missing_password(client):
    payload = {
        "username": "username",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.password: Field required" in data["message"]


def test_integration_authenticate_username_wrong_type(client):
    payload = {
        "username": 12345,  # not a string
        "password": "password",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.username: Input should be a valid string" in data["message"]


def test_integration_authenticate_password_wrong_type(client):
    payload = {
        "username": "username",
        "password": 12345,
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.password: Input should be a valid string" in data["message"]


def test_integration_authenticate_empty_password(client):
    payload = {
        "username": "username",
        "password": "",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "body.password: Value error, Password cannot be empty." in data["message"]


def test_integration_authenticate_whitespace_only_password(client):
    payload = {
        "username": "username",
        "password": "   ",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "body.password: Value error, Password cannot be empty." in data["message"]


def test_integration_authenticate_password_with_surrounding_whitespace(client):
    payload = {
        "username": "username",
        "password": "   password   ",
        "profile": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code != 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" not in data.get("message", "")


def test_integration_authenticate_profile_wrong_type(client):
    payload = {
        "username": "username",
        "password": "password",
        "profile": "true",
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.profile: Input should be a valid boolean" in data["message"]


def test_integration_authenticate_fields_wrong_type(client):
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "fields": "prn,branch",
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields: Input should be a valid list" in data["message"]


def test_integration_authenticate_fields_empty_list(client):
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "fields": [],
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields: Value error, Fields must be a non-empty list or None." in data["message"]


def test_integration_authenticate_fields_invalid_field(client):
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "fields": ["invalid_field"],
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields.0" in data["message"]


def test_integration_readme_redirect(client):
    redirect_url = "https://github.com/pesu-dev/auth"
    response = client.get("/readme", follow_redirects=False)
    assert response.status_code == 308
    assert response.reason_phrase == "Permanent Redirect"
    assert response.headers["location"] == redirect_url
    assert str(response.next_request.url) == redirect_url


def test_integration_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] is True
    assert data["message"] == "ok"


def test_integration_authenticate_sends_no_cors_headers(client, monkeypatch):
    # /authenticate takes a PESU password, so no other origin may call it from a browser (README: "Calling pesu-auth
    # from a web app"). Adding CORS is a maintainer decision, not a reason to change this test.
    async def fake_success(*args, **kwargs):
        return {"status": True, "message": "Login successful."}

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_success)
    origin = {"Origin": "https://example.com"}

    preflight = client.options("/authenticate", headers={**origin, "Access-Control-Request-Method": "POST"})
    assert preflight.status_code == 405
    assert not [name for name in preflight.headers if name.lower().startswith("access-control-")]

    response = client.post(
        "/authenticate",
        headers=origin,
        json={"username": "dummy_user", "password": "dummy_password"},
    )
    assert response.status_code == 200
    assert not [name for name in response.headers if name.lower().startswith("access-control-")]


def test_integration_not_found(client):
    response = client.get("/nonexistent")
    assert response.status_code == 404
    data = response.json()
    assert data["status"] is False
    assert data["message"] == "No route matches this path."


def test_unhandled_exception_handler(client):
    response = client.get("/raiseUnhandled")
    assert response.status_code == 500
    data = response.json()
    assert data["status"] is False
    assert data["message"] == "Internal Server Error. Please try again later."


def test_integration_authenticate_deprecated_know_your_class_and_section_key_rejected(client):
    """Test that the old snake_case know_your_class_and_section key is rejected with 400."""
    payload = {
        "username": "username",
        "password": "password",
        "know_your_class_and_section": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.know_your_class_and_section: Extra inputs are not permitted" in data["message"]


def test_integration_authenticate_deprecated_know_your_class_and_section_camel_key_rejected(client):
    """Test that the deprecated knowYourClassAndSection key is rejected with 400."""
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "knowYourClassAndSection": True,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.knowYourClassAndSection: Extra inputs are not permitted" in data["message"]


def test_integration_authenticate_unknown_extra_key_rejected(client):
    """Test that any unknown key in the request body is rejected with 400."""
    payload = {
        "username": "username",
        "password": "password",
        "someUnknownField": "value",
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.someUnknownField: Extra inputs are not permitted" in data["message"]


def test_integration_authenticate_deprecated_campus_code_in_fields_rejected(client):
    """Test that the old snake_case campus_code is rejected as a fields value."""
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "fields": ["campus_code"],
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields.0" in data["message"]


def test_integration_authenticate_deprecated_institute_name_in_fields_rejected(client):
    """Test that the old snake_case institute_name is rejected as a fields value."""
    payload = {
        "username": "username",
        "password": "password",
        "profile": True,
        "fields": ["institute_name"],
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields.0" in data["message"]


def test_integration_authenticate_removed_kycas_fields_rejected(client):
    """Test that the removed "Know Your Class and Section" field names are rejected with 400."""
    for field in ("cycle", "department", "instituteName"):
        payload = {
            "username": "username",
            "password": "password",
            "profile": True,
            "fields": [field],
        }

        response = client.post("/authenticate", json=payload)
        assert response.status_code == 400
        data = response.json()
        assert data["status"] is False
        assert "Could not validate request data" in data["message"]
        assert "body.fields.0" in data["message"]


@pytest.mark.parametrize(
    "field",
    ["first_name", "middle_name", "last_name", "branch_short_code", "date_of_birth", "campus_code"],
)
def test_integration_authenticate_snake_case_fields_rejected(client, field):
    """Fields are camelCase on the wire, like campusCode; the snake_case form is a 400."""
    payload = {"username": "username", "password": "password", "profile": True, "fields": [field]}

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Could not validate request data" in data["message"]
    assert "body.fields.0" in data["message"]


@pytest.mark.parametrize(
    "field", ["bloodGroup", "photo", "profilePicture", "programShortCode", "phone", "institute", "rollNumber"]
)
def test_integration_authenticate_fields_the_api_does_not_return_rejected(client, field):
    """PESU sends some of these and this API returned the others before 5.0.0; asking for any of them now is a 400."""
    payload = {"username": "username", "password": "password", "profile": True, "fields": [field]}

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "body.fields.0" in data["message"]


def _validation_errors(client, field):
    for line in client.get("/metrics").text.splitlines():
        if line.startswith(f'pesu_auth_validation_errors_total{{field="{field}"}}'):
            return float(line.split()[-1])
    return 0.0


def test_integration_authenticate_exceeds_max_username_length(client, over_long_username):
    """Username exceeding max length returns 400 without leaking the value."""
    payload = {
        "username": over_long_username,
        "password": "testpassword",
    }

    before = _validation_errors(client, "username")
    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "username" in data["message"].lower()
    assert over_long_username not in data["message"]

    assert _validation_errors(client, "username") == before + 1


def test_integration_authenticate_exceeds_max_password_length(client, over_long_password):
    """Password exceeding max length returns 400 without leaking the value."""
    payload = {
        "username": "testuser",
        "password": over_long_password,
    }

    before = _validation_errors(client, "password")
    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "password" in data["message"].lower()
    assert over_long_password not in data["message"]

    assert _validation_errors(client, "password") == before + 1


def test_integration_authenticate_over_long_values_not_logged(client, caplog, over_long_username, over_long_password):
    """Over limit inputs are caught by validation and not written to logs."""
    payload = {
        "username": over_long_username,
        "password": over_long_password,
    }

    response = client.post("/authenticate", json=payload)
    assert response.status_code == 400
    data = response.json()
    assert data["status"] is False
    assert "Request data could not be validated" in caplog.text
    assert over_long_password not in caplog.text
    assert over_long_username not in caplog.text


def assert_security_headers(response):
    """Verify standard security headers are present on a response."""
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_integration_health_security_headers(client):
    """/health must carry the standard security headers and Cache-Control: no-store, on GET and HEAD."""
    for response in (client.get("/health"), client.head("/health")):
        assert response.status_code == 200
        assert_security_headers(response)
        assert response.headers["Cache-Control"] == "no-store"


def test_integration_security_headers_on_general_endpoints(client):
    """General endpoints must carry standard security headers and not carry Cache-Control: no-store."""
    for path in ["/", "/metrics"]:
        response = client.get(path)
        assert response.status_code == 200
        assert_security_headers(response)
        assert response.headers.get("Cache-Control") != "no-store"


def test_integration_authenticate_headers_on_validation_error(client):
    """The /authenticate endpoint must return security headers and Cache-Control: no-store on error."""
    response = client.post("/authenticate", json={})
    assert response.status_code == 400
    assert_security_headers(response)
    assert response.headers["Cache-Control"] == "no-store"


def test_integration_authenticate_success_headers(client, monkeypatch):
    """Test 200 OK has all security headers and no-store."""

    async def fake_success(*args, **kwargs):
        return {"status": True, "message": "Login successful."}

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_success)

    response = client.post(
        "/authenticate",
        json={"username": "dummy_user", "password": "dummy_password"},
    )

    assert response.status_code == 200
    assert_security_headers(response)
    assert response.headers["Cache-Control"] == "no-store"


def test_integration_authenticate_401_headers(client, monkeypatch):
    """Test 401 Unauthorized has all security headers and no-store."""

    async def fake_unauthorized(*args, **kwargs):
        raise AuthenticationError("Invalid credentials")

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_unauthorized)

    response = client.post(
        "/authenticate",
        json={"username": "dummy_user", "password": "wrong_password"},
    )

    assert response.status_code == 401
    assert_security_headers(response)
    assert response.headers["Cache-Control"] == "no-store"


def test_unhandled_exception_headers(client):
    """Unhandled exceptions on general endpoints return 500 with general security headers."""
    response = client.get("/raiseUnhandled")
    assert response.status_code == 500
    assert_security_headers(response)
    assert response.headers.get("Cache-Control") != "no-store"


def test_unhandled_exception_authenticate_headers(client, monkeypatch):
    """Unhandled exceptions on /authenticate return 500 with all security headers and no-store."""

    async def fake_crash(*args, **kwargs):
        raise RuntimeError("Unexpected failure")

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_crash)

    response = client.post(
        "/authenticate",
        json={"username": "dummy_user", "password": "dummy_password"},
    )

    assert response.status_code == 500
    assert_security_headers(response)
    assert response.headers["Cache-Control"] == "no-store"


def test_integration_profile_key_omitted(client):
    """Profile key omitted but fields are still included."""
    payload = {"username": "username", "password": "password", "fields": ["name", "email", "srn", "prn"]}

    response = client.post("/authenticate", json=payload)
    data = response.json()
    assert response.status_code == 400
    assert "Fields can only be requested when profile is true" in data["message"]


def test_integration_profile_is_false(client):
    """Profile set to false."""
    payload = {"username": "username", "password": "password", "profile": False, "fields": ["name", "email", "srn"]}

    response = client.post("/authenticate", json=payload)
    data = response.json()
    assert response.status_code == 400
    assert "Fields can only be requested when profile is true" in data["message"]


def test_integration_error_responses_include_request_id(client, monkeypatch):
    """400, 401, and 502 error responses include X-Request-ID."""
    resp_400 = client.post("/authenticate", json={})
    assert resp_400.status_code == 400
    assert resp_400.headers.get(REQUEST_ID_HEADER)

    async def fake_401(*args, **kwargs):
        raise AuthenticationError

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_401)
    resp_401 = client.post(
        "/authenticate",
        json={"username": "dummy_user", "password": "wrong_password"},
    )
    assert resp_401.status_code == 401
    assert resp_401.headers.get(REQUEST_ID_HEADER)

    async def fake_502(*args, **kwargs):
        raise UpstreamError

    monkeypatch.setattr("app.app.pesu_academy.authenticate", fake_502)
    resp_502 = client.post(
        "/authenticate",
        json={"username": "dummy_user", "password": "dummy_password"},
    )
    assert resp_502.status_code == 502
    assert resp_502.headers.get(REQUEST_ID_HEADER)


def test_integration_unhandled_error_keeps_the_request_id(client, caplog):
    """A 500 answers with the request's ID, sent or generated, and logs the exception under the same one."""
    req_filter = RequestIdFilter()
    caplog.handler.addFilter(req_filter)

    try:
        sent = client.get("/raiseUnhandled", headers={REQUEST_ID_HEADER: "trace-500"})
        generated = client.get("/raiseUnhandled")
    finally:
        caplog.handler.removeFilter(req_filter)

    assert sent.headers[REQUEST_ID_HEADER] == "trace-500"
    logged = [r.request_id for r in caplog.records if r.getMessage() == "Unhandled exception occurred."]
    assert logged == ["trace-500", generated.headers[REQUEST_ID_HEADER]]


def test_integration_log_lines_carry_the_request_id_and_a_dash_outside_requests(client, caplog):
    """Lines logged while a request is handled carry its ID, and lines logged outside a request carry `-`."""
    req_filter = RequestIdFilter()
    caplog.handler.addFilter(req_filter)
    caplog.set_level(logging.DEBUG)

    try:
        logging.getLogger("app").info("test outside log")
        response = client.get("/health")
    finally:
        caplog.handler.removeFilter(req_filter)

    assert response.status_code == 200
    outside = [r.request_id for r in caplog.records if r.getMessage() == "test outside log"]
    inside = [r.getMessage() for r in caplog.records if r.request_id == response.headers[REQUEST_ID_HEADER]]
    assert outside == ["-"]
    assert inside == ["Health check requested."]


def test_integration_concurrent_requests_isolate_ids_and_logs(caplog):
    """Concurrent requests get distinct request IDs and don't mix log IDs."""
    req_filter = RequestIdFilter()
    caplog.handler.addFilter(req_filter)
    caplog.set_level(logging.DEBUG)

    try:

        async def run_both():
            with TestClient(app, raise_server_exceptions=False) as c:
                return await asyncio.gather(
                    asyncio.to_thread(c.get, "/health"),
                    asyncio.to_thread(c.get, "/health"),
                )

        resp_a, resp_b = asyncio.run(run_both())
        id_a = resp_a.headers[REQUEST_ID_HEADER]
        id_b = resp_b.headers[REQUEST_ID_HEADER]

        assert id_a != id_b

        logs_a = [r.getMessage() for r in caplog.records if getattr(r, "request_id", None) == id_a]
        logs_b = [r.getMessage() for r in caplog.records if getattr(r, "request_id", None) == id_b]
        assert logs_a == ["Health check requested."]
        assert logs_b == ["Health check requested."]
    finally:
        caplog.handler.removeFilter(req_filter)


def test_integration_openapi_documents_request_id_headers(client):
    """Every documented operation and response declares X-Request-ID while keeping existing headers."""
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]

    expected_operations = [
        ("/authenticate", "post"),
        ("/health", "get"),
        ("/metrics", "get"),
        ("/readme", "get"),
    ]
    total_responses = 0

    for path, method in expected_operations:
        operation = paths[path][method]
        header_params = [
            p for p in operation.get("parameters", []) if p.get("in") == "header" and p.get("name") == REQUEST_ID_HEADER
        ]
        assert len(header_params) == 1
        assert header_params[0]["required"] is False
        assert "replaced" in header_params[0]["description"] or "generates" in header_params[0]["description"]

        for documented_response in operation["responses"].values():
            total_responses += 1
            assert REQUEST_ID_HEADER in documented_response.get("headers", {})

    assert total_responses == 14
    assert "Location" in paths["/readme"]["get"]["responses"]["308"]["headers"]
    assert any(p.get("name") == "fmt" and p.get("in") == "query" for p in paths["/metrics"]["get"]["parameters"])


def test_integration_debug_reload_worker_emits_formatted_application_logs():
    """--debug passes log_config to Uvicorn so reload workers log DEBUG and WARNING with request IDs."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    proc = subprocess.Popen(
        [sys.executable, "-m", "app.app", "--host", "127.0.0.1", "--port", str(port), "--debug"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        health_id = "debug-worker-health-1"
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/health",
                    headers={REQUEST_ID_HEADER: health_id},
                )
                with urllib.request.urlopen(req, timeout=1.0) as resp:
                    assert resp.status == 200
                    assert resp.headers[REQUEST_ID_HEADER] == health_id
                    break
            except Exception:
                time.sleep(0.2)
        else:
            pytest.fail("Timed out waiting for --debug reload worker to start")

        bad_req_id = "debug-worker-400-2"
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/authenticate",
            data=b"{}",
            headers={"Content-Type": "application/json", REQUEST_ID_HEADER: bad_req_id},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=2.0)
        assert exc_info.value.code == 400
        assert exc_info.value.headers[REQUEST_ID_HEADER] == bad_req_id
    finally:
        proc.terminate()
        output, _ = proc.communicate(timeout=10)

    assert "WARNING:root:" not in output
    assert f"{health_id} - " in output
    assert "Health check requested." in output
    assert f"{bad_req_id} - " in output
    assert "Request data could not be validated" in output
