import asyncio
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import pesu_auth_client

OPENAPI = json.loads((Path(__file__).resolve().parents[3] / "openapi.json").read_text(encoding="utf-8"))
USERNAME = "PES1202000001"
PASSWORD = "mySecurePassword123"


class FakeService:
    """A server on this machine that gives every request the same answer, and keeps the requests it got."""

    def __init__(self):
        self.requests: list[tuple[str, str, bytes]] = []
        self.delay = 0
        self.answer(200, {})
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                service.requests.append((self.command, self.path, body))
                time.sleep(service.delay)
                self.send_response(service.status)
                for name, value in service.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(service.body)))
                self.end_headers()
                self.wfile.write(service.body)

            def do_GET(self):
                self.do_POST()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def answer(self, status, body, headers=None):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = headers or {}


@pytest.fixture
def service():
    fake = FakeService()
    thread = threading.Thread(target=fake.server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield fake
    fake.server.shutdown()
    thread.join()
    fake.server.server_close()


@pytest.fixture
def unused_url():
    """An address that refuses connections. Its port was free a moment ago, and is closed again."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@pytest.fixture(params=["PesuAuth", "AsyncPesuAuth"])
def call(request):
    """Call a method of each client in turn, so that every test covers both."""

    def make_call(url, method, *args, timeout=5, **kwargs):
        if request.param == "PesuAuth":
            with pesu_auth_client.PesuAuth(url, timeout=timeout) as client:
                return getattr(client, method)(*args, **kwargs)

        async def call_async():
            async with pesu_auth_client.AsyncPesuAuth(url, timeout=timeout) as client:
                return await getattr(client, method)(*args, **kwargs)

        return asyncio.run(call_async())

    return make_call


@pytest.fixture
def sign_in(call, service):
    """Sign in to the fake service with made-up credentials."""

    def make_call(**kwargs):
        return call(service.url, "authenticate", USERNAME, PASSWORD, **kwargs)

    return make_call


@pytest.fixture
def password():
    return PASSWORD


@pytest.fixture
def username():
    return USERNAME


@pytest.fixture
def openapi():
    return OPENAPI


@pytest.fixture
def login_body():
    return {"status": True, "message": "Login successful.", "timestamp": "2026-12-24T10:00:00+05:30"}


@pytest.fixture
def health_body(login_body):
    return login_body | {"message": "ok", "version": "5.35.0", "environment": "production"}


@pytest.fixture
def full_profile(openapi):
    """The documented example of a login with every profile field."""
    examples = openapi["paths"]["/authenticate"]["post"]["responses"]["200"]["content"]["application/json"]["examples"]
    names = set(openapi["components"]["schemas"]["ProfileModel"]["properties"])
    return next(e["value"] for e in examples.values() if set(e["value"].get("profile", {})) == names)


def _documented_errors():
    """Every error the schema documents for a call the client makes, once per example."""
    for path, method in (("/authenticate", "post"), ("/health", "get")):
        for status, response in OPENAPI["paths"][path][method]["responses"].items():
            if status != "200":
                content = response["content"]["application/json"]
                examples = [e["value"] for e in content.get("examples", {}).values()] or [content["example"]]
                yield from (pytest.param((int(status), e), id=f"{path}-{status}-{e['code']}") for e in examples)


@pytest.fixture(params=_documented_errors())
def documented_error(request):
    return request.param
