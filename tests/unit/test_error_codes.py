"""Tests for the machine-readable code in every error body, which callers branch on and which must never change."""

import json
from typing import get_args
from unittest.mock import patch

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException

from app.app import app, http_error_handler
from app.exceptions.base import ErrorCode, PESUAcademyError
from app.metrics.collector import MetricsCollector
from app.models import ErrorResponseModel


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("app.app.metrics", MetricsCollector())
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _login(client, **request):
    return client.post("/authenticate", **(request or {"json": {"username": "u", "password": "p"}}))


def test_every_exception_class_has_its_own_code(exception_classes, error_codes):
    """The codes are pinned: one that is renamed, reused or inherited by a new class fails here."""
    codes = {error: error.code for error in exception_classes}

    assert codes == error_codes
    assert len(set(codes.values())) == len(codes)


def test_the_error_code_type_lists_exactly_the_codes_in_use(error_codes, classless_error_codes):
    assert sorted(get_args(ErrorCode)) == sorted([*error_codes.values(), *classless_error_codes])


def test_the_base_class_is_an_internal_error_unless_told_otherwise():
    assert PESUAcademyError("m", status_code=500).code == "INTERNAL_ERROR"
    assert PESUAcademyError("m", status_code=418, code="HTTP_ERROR").code == "HTTP_ERROR"
    # The override is the instance's own
    assert PESUAcademyError.code == "INTERNAL_ERROR"


@patch("app.app.pesu_academy.authenticate")
def test_each_exception_is_rendered_with_its_code(mock_authenticate, client, make_error, error_codes):
    for error, code in error_codes.items():
        mock_authenticate.side_effect = make_error(error)

        response = _login(client)

        body = response.json()
        assert response.status_code == make_error(error).status_code
        assert list(body) == ["status", "code", "message", "timestamp"]
        assert (body["status"], body["code"], body["message"]) == (False, code, make_error(error).message)
        ErrorResponseModel.model_validate(body)


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("GET", "/no-such-route", 404, "ROUTE_NOT_FOUND"),
        ("GET", "/authenticate", 405, "METHOD_NOT_ALLOWED"),
        ("GET", "/metrics?fmt=xml", 400, "VALIDATION_ERROR"),
    ],
)
def test_an_error_before_any_route_runs_has_a_code(client, method, path, status, code):
    response = client.request(method, path)

    assert response.status_code == status
    assert response.json()["code"] == code


def test_a_rejected_metrics_token_has_its_own_code(client, monkeypatch, metrics_token):
    """A 401 that is not about a student's password."""
    monkeypatch.setattr("app.metrics.auth.METRICS_TOKEN", metrics_token)

    assert client.get("/metrics").json()["code"] == "METRICS_TOKEN_INVALID"


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b'{"username": "u"}', "VALIDATION_ERROR"),
        # Malformed JSON does reach the validation handler; only a body that cannot be decoded does not
        (b'{"username": ', "VALIDATION_ERROR"),
        (b"\xff", "REQUEST_BODY_PARSE_ERROR"),
    ],
    ids=["missing_field", "malformed_json", "not_utf8"],
)
def test_a_bad_body_is_told_apart_from_an_unreadable_one(client, content, code):
    response = _login(client, content=content, headers={"Content-Type": "application/json"})

    assert response.status_code == 400
    assert response.json()["code"] == code


@pytest.mark.parametrize(
    "outcome",
    [
        {"side_effect": RuntimeError("unexpected")},
        {"return_value": {"status": True, "message": "Login successful.", "profile": "not a profile"}},
    ],
    ids=["unhandled", "invalid_result"],
)
def test_our_own_failure_is_an_internal_error(client, outcome):
    with patch("app.app.pesu_academy.authenticate", **outcome):
        response = _login(client)

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


@pytest.mark.asyncio
async def test_any_other_framework_error_is_an_http_error(monkeypatch):
    """A 4xx the framework raises is not our internal error, so it must not be labelled as one."""
    monkeypatch.setattr("app.app.metrics", MetricsCollector())
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})

    response = await http_error_handler(request, HTTPException(status_code=418, detail="Teapot."))

    assert json.loads(bytes(response.body))["code"] == "HTTP_ERROR"


@patch("app.app.pesu_academy.authenticate")
def test_the_detail_is_not_returned(mock_authenticate, client, make_error, error_codes):
    for error in error_codes:
        raised = make_error(error)
        raised.detail = "log-only specifics"
        mock_authenticate.side_effect = raised

        assert "log-only specifics" not in _login(client).text


def test_a_success_has_no_code(client):
    with patch("app.app.pesu_academy.authenticate", return_value={"status": True, "message": "Login successful."}):
        assert "code" not in _login(client).json()
    assert "code" not in client.get("/health").json()
