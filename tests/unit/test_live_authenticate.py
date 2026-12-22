"""Offline tests of live_authenticate in tests/conftest.py, the live tests' way to log in, against a fake PESU Academy.

pytest prints the arguments of the frame a failure is raised in, every frame's with --tb=long, and every frame's
locals with --showlocals. A live test that failed inside the service would print the password, or the access token
PESU just issued. These tests fail the login every way it can fail, with marker credentials and a marker token, and
check that no frame of the failure, nor its message or the captured output, holds one.
"""

import re
from pathlib import Path

import httpx2
import pytest

from app.pesu import DISPATCHER_URL, LOGIN_URL

USERNAME = "username"
EMAIL = "student@example.com"
PASSWORD = "PASSWORD-MARKER"
TOKEN = "TOKEN-MARKER"


@pytest.fixture
def pesu(wire, make_response, login_payload, profile_payload, monkeypatch):
    """A fake PESU Academy that accepts the marker credentials and issues the marker token; set a route to fail it."""
    monkeypatch.setenv("TEST_PRN", USERNAME)
    monkeypatch.setenv("TEST_PASSWORD", PASSWORD)
    login_payload["accessToken"] = TOKEN
    wire.routes[LOGIN_URL] = lambda request: make_response(json=login_payload)
    wire.routes[DISPATCHER_URL] = lambda request: make_response(json=profile_payload)
    return wire


def _assert_nothing_leaks(error, capsys, caplog):
    """Check that a failure holds no marker in its message, its frames or the captured output, and chains nothing."""
    message = str(error.value)
    printed = capsys.readouterr()
    output = "\n".join([message, printed.out, printed.err, caplog.text])
    assert PASSWORD not in output
    assert TOKEN not in output
    # An error raised while another is handled would carry it, and pytest would print that one's traceback too
    assert error.value.__cause__ is None
    assert error.value.__context__ is None
    # The failure is raised by the fixture, not inside the service
    frames = list(error.traceback)
    assert Path(frames[-1].path).name == "conftest.py"
    for entry in frames:
        held = repr(entry.locals)
        assert PASSWORD not in held
        assert TOKEN not in held


@pytest.mark.asyncio
async def test_a_login_sends_the_named_username_and_the_test_password(
    pesu, live_authenticate, multipart_fields, monkeypatch
):
    # The variable named, not always TEST_PRN: the live tests log in by email, PRN, SRN and phone number
    monkeypatch.setenv("TEST_EMAIL", EMAIL)

    result = await live_authenticate("TEST_EMAIL")

    assert result["status"] is True
    assert "profile" not in result
    sent = multipart_fields(pesu.requests[0])
    assert (sent["userName"], sent["password"]) == (EMAIL, PASSWORD)


@pytest.mark.asyncio
async def test_a_login_with_fields_returns_only_those_fields(pesu, live_authenticate):
    result = await live_authenticate("TEST_PRN", profile=True, fields=["name", "prn"])

    assert list(result["profile"]) == ["name", "prn"]


@pytest.mark.asyncio
async def test_each_failure_is_named_by_its_class_only(pesu, live_authenticate, authentication_failure, capsys, caplog):
    url, reply, _ = authentication_failure
    pesu.routes[url] = reply

    with pytest.raises(AssertionError) as error:
        await live_authenticate("TEST_PRN", profile=True)

    assert re.fullmatch(r"PESUAcademy raised [A-Za-z]+", str(error.value))
    _assert_nothing_leaks(error, capsys, caplog)


@pytest.mark.asyncio
async def test_a_failed_login_names_the_error(pesu, live_authenticate, capsys, caplog):
    # Without the fixture, the failing frame would be the service's _login, whose arguments include the password
    pesu.routes[LOGIN_URL] = lambda request: httpx2.Response(502)

    with pytest.raises(AssertionError) as error:
        await live_authenticate("TEST_PRN", profile=True)

    assert str(error.value) == "PESUAcademy raised UpstreamError"
    _assert_nothing_leaks(error, capsys, caplog)


@pytest.mark.asyncio
async def test_a_failed_profile_names_the_error(pesu, live_authenticate, capsys, caplog):
    # Without the fixture, the failing frame would be the service's _fetch_profile, whose arguments include the token
    pesu.routes[DISPATCHER_URL] = lambda request: httpx2.Response(500)

    with pytest.raises(AssertionError) as error:
        await live_authenticate("TEST_PRN", profile=True)

    assert str(error.value) == "PESUAcademy raised ProfileFetchError"
    _assert_nothing_leaks(error, capsys, caplog)


@pytest.mark.asyncio
async def test_an_error_message_is_left_out(pesu, live_authenticate, capsys, caplog):
    pesu.routes[LOGIN_URL] = lambda request: RuntimeError(f"a message naming {PASSWORD} and {TOKEN}")

    with pytest.raises(AssertionError) as error:
        await live_authenticate("TEST_PRN", profile=True)

    assert str(error.value) == "PESUAcademy raised RuntimeError"
    _assert_nothing_leaks(error, capsys, caplog)


@pytest.mark.asyncio
@pytest.mark.parametrize("variable", ["TEST_PRN", "TEST_PASSWORD"])
async def test_a_missing_credential_is_named(pesu, live_authenticate, monkeypatch, variable):
    monkeypatch.delenv(variable)

    with pytest.raises(AssertionError) as error:
        await live_authenticate("TEST_PRN")

    assert str(error.value) == f"{variable} not set"
    assert not pesu.requests


def test_no_functional_test_reads_a_credential_itself(repository_root):
    # A live test that read a TEST_* variable could hand the value to the service, whose frames a failure prints. Any
    # mention of getenv or environ counts, so `from os import environ` does too.
    tests = sorted((repository_root / "tests" / "functional").glob("*.py"))

    assert tests
    assert not [path.name for path in tests if re.search(r"\b(getenv|environ)\b", path.read_text())]
