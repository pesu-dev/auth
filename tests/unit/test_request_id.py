import asyncio
import logging
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import Headers
from starlette.responses import StreamingResponse
from starlette.routing import Route

from app.app import app
from app.metrics.collector import ERRORS_BY_TYPE, MetricsCollector
from app.request_id import (
    RENDER_REQUEST_ID_HEADER,
    REQUEST_ID_HEADER,
    RequestIdFilter,
    request_id_middleware,
    request_id_var,
    resolve_request_id,
)

if TYPE_CHECKING:
    from starlette.requests import Request


def fake_request(headers) -> Request:
    """Only the headers and state are read by the middleware, so nothing else needs to exist."""
    return cast("Request", SimpleNamespace(headers=headers, state=SimpleNamespace()))


async def handle(sent_id):
    """Run a request through the middleware, with `sent_id` as its header unless it is None.

    Returns the IDs the app saw while handling it, and the ID in the response.
    """
    seen = []
    response = SimpleNamespace(headers={})

    async def call_next(_request):
        seen.append(request_id_var.get())
        return response

    headers = {} if sent_id is None else {REQUEST_ID_HEADER: sent_id}
    await request_id_middleware(fake_request(headers), call_next)
    return seen, response.headers[REQUEST_ID_HEADER]


def test_valid_id_string(valid_request_id):
    assert resolve_request_id(valid_request_id) == valid_request_id


def test_invalid_id_falls_back_to_uuid(invalid_request_id):
    result = resolve_request_id(invalid_request_id)
    assert result != invalid_request_id
    assert uuid.UUID(result, version=4).hex == result


def test_request_id_filter_outside_request():
    record = logging.makeLogRecord({})
    assert RequestIdFilter().filter(record) is True
    # The filter adds the attribute, which LogRecord does not declare
    assert getattr(record, "request_id") == "-"


def test_request_id_filter_with_active_id(valid_request_id):
    record = logging.makeLogRecord({})
    token = request_id_var.set(valid_request_id)
    try:
        assert RequestIdFilter().filter(record) is True
    finally:
        request_id_var.reset(token)
    # The filter adds the attribute, which LogRecord does not declare
    assert getattr(record, "request_id") == valid_request_id


@pytest.mark.asyncio
async def test_request_id_middleware_echoes_valid_header(valid_request_id):
    seen, returned = await handle(valid_request_id)
    assert seen == [valid_request_id]
    assert returned == valid_request_id
    assert request_id_var.get() is None


@pytest.mark.asyncio
async def test_request_id_middleware_generates_uuid_on_invalid_header(invalid_request_id):
    seen, returned = await handle(invalid_request_id)
    assert seen == [returned]
    assert returned != invalid_request_id
    assert uuid.UUID(returned, version=4).hex == returned
    assert request_id_var.get() is None


@pytest.mark.asyncio
async def test_request_id_middleware_isolates_concurrent_requests():
    seen = {}

    async def run_one(request_id):
        async def call_next(_request):
            seen[request_id] = [request_id_var.get()]
            # Lets the other request run in between, so a shared ID would show up here
            await asyncio.sleep(0)
            seen[request_id].append(request_id_var.get())
            return SimpleNamespace(headers={})

        request = fake_request({REQUEST_ID_HEADER: request_id})
        response = await request_id_middleware(request, call_next)
        return response.headers[REQUEST_ID_HEADER]

    assert await asyncio.gather(run_one("req-id-1"), run_one("req-id-2")) == ["req-id-1", "req-id-2"]
    assert seen == {"req-id-1": ["req-id-1", "req-id-1"], "req-id-2": ["req-id-2", "req-id-2"]}
    assert request_id_var.get() is None


def test_resolve_request_id_prefers_valid_render_id_over_client_id():
    """Valid Rndr-Id takes precedence over a valid X-Request-ID."""
    assert resolve_request_id("client-id-123", render_id="render-id-456") == "render-id-456"


def test_resolve_request_id_falls_back_to_client_id_when_render_id_invalid_or_absent():
    """Missing or invalid Rndr-Id falls back to a valid X-Request-ID."""
    assert resolve_request_id("client-id-123", render_id=None) == "client-id-123"
    assert resolve_request_id("client-id-123", render_id="bad render id\n") == "client-id-123"
    assert resolve_request_id("client-id-123", render_id="x" * 129) == "client-id-123"


def test_resolve_request_id_generates_uuid_when_both_headers_missing_or_invalid():
    """Missing or invalid Rndr-Id and X-Request-ID fall back to a UUIDv4 hex string."""
    generated = resolve_request_id("bad\nid", render_id="also bad")
    assert len(generated) == 32
    int(generated, 16)


def test_request_id_middleware_prefers_render_id_header():
    """Middleware echoes valid Rndr-Id in X-Request-ID even when X-Request-ID is present."""
    mini_app = FastAPI()
    mini_app.middleware("http")(request_id_middleware)

    @mini_app.get("/ping")
    async def ping():
        return {"ok": True}

    with TestClient(mini_app) as test_client:
        response = test_client.get(
            "/ping",
            headers={RENDER_REQUEST_ID_HEADER: "rndr-proxy-99", REQUEST_ID_HEADER: "caller-11"},
        )
    assert response.status_code == 200
    assert response.headers[REQUEST_ID_HEADER] == "rndr-proxy-99"


@pytest.fixture
def unhandled_error_observations(monkeypatch, caplog):
    collector = MetricsCollector()
    monkeypatch.setattr("app.app.metrics", collector)
    request_id_filter = RequestIdFilter()
    caplog.handler.addFilter(request_id_filter)
    try:
        yield collector, caplog
    finally:
        caplog.handler.removeFilter(request_id_filter)


@pytest.mark.asyncio
async def test_unhandled_500_keeps_its_id_and_restores_the_callers_context(
    monkeypatch, unhandled_error_observations, valid_request_id, enclosing_request_id
):
    failure = RuntimeError("Route failed before sending headers")

    async def fail_before_headers(_request):
        raise failure

    route = Route("/test-failure", fail_before_headers)
    monkeypatch.setattr(app.router, "routes", [*app.router.routes, route])
    collector, caplog = unhandled_error_observations
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    token = request_id_var.set(enclosing_request_id)
    try:
        async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get(route.path, headers={REQUEST_ID_HEADER: valid_request_id})
        restored_request_id = request_id_var.get()
    finally:
        request_id_var.reset(token)

    assert response.status_code == 500
    assert response.headers[REQUEST_ID_HEADER] == valid_request_id
    body = response.json()
    assert sorted(body) == ["code", "message", "status", "timestamp"]
    assert body["status"] is False
    assert body["message"] == "Internal Server Error. Please try again later."
    assert restored_request_id == enclosing_request_id
    errors = [record for record in caplog.records if record.getMessage() == "Unhandled exception occurred."]
    assert [record.request_id for record in errors] == [valid_request_id]
    assert errors[0].exc_info[1] is failure
    assert collector.snapshot().value(ERRORS_BY_TYPE.name, type="RuntimeError") == 1.0


@pytest.mark.asyncio
async def test_stream_failure_keeps_the_original_error_and_request_id(
    monkeypatch, unhandled_error_observations, valid_request_id
):
    failure = RuntimeError("Response stream failed after sending headers")

    async def body():
        yield b"first chunk"
        raise failure

    async def fail_after_headers(_request):
        return StreamingResponse(body())

    route = Route("/test-stream-failure", fail_after_headers)
    monkeypatch.setattr(app.router, "routes", [*app.router.routes, route])
    collector, caplog = unhandled_error_observations
    starts = []

    async def observe_response(scope, receive, send):
        async def record_start(message):
            if message["type"] == "http.response.start":
                starts.append(message)
            await send(message)

        await app(scope, receive, record_start)

    transport = httpx2.ASGITransport(app=observe_response)
    async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as client:
        with pytest.raises(RuntimeError) as exc_info:
            await client.get(route.path, headers={REQUEST_ID_HEADER: valid_request_id})

    assert exc_info.value is failure
    assert request_id_var.get() is None
    assert len(starts) == 1
    assert starts[0]["status"] == 200
    assert Headers(raw=starts[0]["headers"])[REQUEST_ID_HEADER] == valid_request_id
    errors = [record for record in caplog.records if record.getMessage() == "Unhandled exception occurred."]
    assert [record.request_id for record in errors] == [valid_request_id]
    assert errors[0].exc_info[1] is failure
    assert collector.snapshot().value(ERRORS_BY_TYPE.name, type="RuntimeError") == 1.0
