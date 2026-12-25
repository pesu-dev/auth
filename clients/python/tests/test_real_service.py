"""The client against the service it is generated from. No call here reaches PESU Academy."""

import socket
import subprocess
import time
from pathlib import Path

import pytest

import generate
from pesu_auth_client import InvalidRequestError, PesuAuth, PesuAuthConnectionError


@pytest.fixture(scope="module")
def real_service():
    """Run the service from this repository, in a temporary environment of its own."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    command = ["uv", "run", "--isolated", "--frozen", "--no-default-groups", "--python", "3.14", "--"]
    command += ["python", "-m", "app.app", "--host", "127.0.0.1", "--port", str(port)]
    process = subprocess.Popen(command, cwd=Path(generate.OPENAPI_PATH).parent)
    url = f"http://127.0.0.1:{port}"
    try:
        wait_until_ready(process, url)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=30)


def wait_until_ready(process, url):
    # The first run may download Python and the service's packages
    deadline = time.monotonic() + 120
    with PesuAuth(url, timeout=1) as client:
        while time.monotonic() < deadline and process.poll() is None:
            try:
                client.health()
            except PesuAuthConnectionError:
                time.sleep(0.1)
            else:
                return
    pytest.fail("The service did not start")


def test_health(call, real_service):
    health = call(real_service, "health")

    assert health.status is True
    assert health.environment == "development"
    assert health.version


def test_a_request_the_service_rejects(call, real_service):
    """An empty username is rejected before anything is sent to PESU Academy."""
    with pytest.raises(InvalidRequestError) as caught:
        call(real_service, "authenticate", "", "not a password", profile=True, fields=["campus_code"])

    assert caught.value.code == "VALIDATION_ERROR"
    assert "username" in caught.value.message
    assert "campusCode" not in caught.value.message
    assert caught.value.request_id
