import dataclasses
import json
import logging
import re
from typing import assert_type, get_args

import pytest

from pesu_auth_client import (
    Health,
    InvalidCredentialsError,
    InvalidRequestError,
    Login,
    LoginWithProfile,
    PesuAuth,
    PesuAuthConnectionError,
    PesuAuthError,
    Profile,
    ProfileField,
    RateLimitedError,
    UnavailableError,
    UpstreamError,
)


def test_sign_in_sends_the_credentials_and_returns_the_login(sign_in, service, login_body, username, password):
    service.answer(200, login_body)

    assert sign_in() == Login(**login_body)
    ((method, path, sent),) = service.requests
    assert (method, path) == ("POST", "/authenticate")
    assert json.loads(sent) == {"username": username, "password": password, "profile": False}


def test_every_profile_field_is_filled_in(sign_in, service, full_profile):
    service.answer(200, full_profile)

    login = sign_in(profile=True)

    expected = {re.sub(r"([A-Z])", r"_\1", name).lower(): value for name, value in full_profile["profile"].items()}
    assert isinstance(login, LoginWithProfile)
    assert dataclasses.asdict(login.profile) == expected


def test_every_profile_field_can_be_asked_for(sign_in, service, openapi, full_profile):
    service.answer(200, full_profile)

    sign_in(profile=True, fields=get_args(ProfileField))

    sent = json.loads(service.requests[0][2])
    assert sent["profile"] is True
    assert sent["fields"] == list(openapi["components"]["schemas"]["ProfileModel"]["properties"])


def test_a_field_that_was_not_asked_for_is_none(sign_in, service, full_profile):
    service.answer(200, full_profile | {"profile": {"name": "Asha"}})

    assert sign_in(profile=True, fields=["name"]).profile == Profile(name="Asha")


def test_the_profile_is_typed_as_present_only_when_requested(service, full_profile, username, password):
    service.answer(200, full_profile)
    with PesuAuth(service.url) as client:
        with_profile = client.authenticate(username, password, profile=True)
        without = client.authenticate(username, password)

    # Checked by mypy, not by this run
    assert_type(with_profile.profile, Profile)
    assert_type(without, Login)


def test_health(call, service, health_body):
    service.answer(200, health_body)

    assert call(service.url, "health") == Health(**health_body)
    assert service.requests == [("GET", "/health", b"")]


def test_each_documented_error_has_its_class(sign_in, service, documented_error):
    """A status the API starts to document fails here until the client gives it a class."""
    status, body = documented_error
    classes = {
        400: InvalidRequestError,
        401: InvalidCredentialsError,
        422: UpstreamError,
        429: RateLimitedError,
        500: PesuAuthError,
        502: UpstreamError,
        503: UnavailableError,
    }
    service.answer(status, body)

    with pytest.raises(PesuAuthError) as caught:
        sign_in()

    assert type(caught.value) is classes[status]
    assert (caught.value.status, caught.value.code) == (status, body["code"])
    assert str(caught.value) == caught.value.message == body["message"]


@pytest.mark.parametrize(
    ("headers", "retry_after", "request_id"),
    [
        ({"Retry-After": "12", "X-Request-ID": "abc"}, 12, "abc"),
        ({}, None, None),
        ({"Retry-After": "Thu, 24 Dec 2026 10:00:00 GMT"}, None, None),
    ],
)
def test_an_error_says_when_to_retry_and_which_request_it_was(sign_in, service, headers, retry_after, request_id):
    service.answer(429, {"status": False, "code": "RATE_LIMITED", "message": "Slow down"}, headers)

    with pytest.raises(RateLimitedError) as caught:
        sign_in()

    assert (caught.value.retry_after, caught.value.request_id) == (retry_after, request_id)


def test_health_raises_the_same_errors(call, service):
    service.answer(500, {"status": False, "code": "INTERNAL_ERROR", "message": "Oops"})

    with pytest.raises(PesuAuthError) as caught:
        call(service.url, "health")

    assert caught.value.code == "INTERNAL_ERROR"


def test_values_newer_than_the_client_are_accepted(sign_in, service, full_profile):
    service.answer(200, full_profile | {"added": 1, "profile": {"campusCode": 3, "added": "later"}})

    assert dataclasses.asdict(sign_in(profile=True).profile) == dataclasses.asdict(Profile()) | {"campus_code": 3}


@pytest.mark.parametrize(("status", "error"), [(503, UnavailableError), (504, UpstreamError), (418, PesuAuthError)])
def test_a_code_the_client_does_not_know_goes_by_its_status(sign_in, service, status, error):
    service.answer(status, {"status": False, "code": "ADDED_LATER", "message": "New"})

    with pytest.raises(PesuAuthError) as caught:
        sign_in()

    assert type(caught.value) is error
    assert caught.value.code == "ADDED_LATER"


@pytest.mark.parametrize("body", [b"<html>Bad Gateway</html>", b"\xff", b"[]", b"{}", b'{"code": 1, "message": "x"}'])
def test_an_error_that_is_not_from_pesu_auth_has_no_code(sign_in, service, body):
    service.answer(502, body)

    with pytest.raises(PesuAuthError) as caught:
        sign_in()

    assert type(caught.value) is PesuAuthError
    assert (caught.value.status, caught.value.code) == (502, None)


@pytest.mark.parametrize("body", [b"<html>Welcome</html>", b"{}"])
@pytest.mark.parametrize(("method", "args"), [("authenticate", ("user", "secret")), ("health", ())])
def test_a_success_that_cannot_be_read_is_an_error(call, service, method, args, body):
    service.answer(200, body)

    with pytest.raises(PesuAuthError, match="Unexpected answer with status 200"):
        call(service.url, method, *args)


@pytest.mark.parametrize("profile", [None, "text"])
def test_a_login_without_the_profile_asked_for_is_an_error(sign_in, service, full_profile, profile):
    service.answer(200, full_profile | {"profile": profile})

    with pytest.raises(PesuAuthError, match="Unexpected answer with status 200"):
        sign_in(profile=True)


def test_no_answer_in_time(sign_in, service):
    service.delay = 0.5

    with pytest.raises(PesuAuthConnectionError, match="did not answer in time"):
        sign_in(timeout=0.05)


def test_no_connection(call, service, username, password):
    service.server.server_close()

    with pytest.raises(PesuAuthConnectionError, match="The request failed: ConnectError") as caught:
        call(service.url, "authenticate", username, password)

    # httpx2's own error holds the request, and so the password
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert (caught.value.status, caught.value.code) == (None, None)


def test_a_redirect_is_not_followed(sign_in, service):
    """Following one would send the password to wherever it points."""
    service.answer(307, b"", {"Location": f"{service.url}/elsewhere"})

    with pytest.raises(PesuAuthError, match="Unexpected answer with status 307"):
        sign_in()

    assert len(service.requests) == 1


def test_the_password_is_not_in_the_logs_or_the_error(sign_in, service, password, caplog):
    caplog.set_level(logging.DEBUG)
    service.answer(401, {"status": False, "code": "INVALID_CREDENTIALS", "message": "Wrong"})

    with pytest.raises(InvalidCredentialsError) as caught:
        sign_in()

    assert caplog.records
    assert password not in caplog.text
    assert password not in f"{caught.value!r} {vars(caught.value)}"


def test_text_that_utf_8_cannot_hold_is_left_for_the_api_to_reject(call, service):
    service.answer(400, {"status": False, "code": "VALIDATION_ERROR", "message": "Invalid"})

    with pytest.raises(InvalidRequestError):
        call(service.url, "authenticate", "user", "secret\ud800")

    assert rb'"secret\ud800"' in service.requests[0][2]
