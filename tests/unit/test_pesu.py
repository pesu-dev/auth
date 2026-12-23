"""Tests for PESUAcademy's calls to a mocked PESU Academy: login, profile request, clients, wire, cancellation."""

import asyncio

import httpx2
import pytest

from app.exceptions.authentication import (
    AuthenticationError,
    ProfileFetchError,
    UpstreamError,
)
from app.metrics.collector import (
    PROFILE_PARSE_ERRORS,
    UPSTREAM_REQUESTS,
    UPSTREAM_RESPONSES,
)
from app.pesu import _CLOSE_TASKS, DISPATCHER_URL, LOGIN_URL, _upstream_call


@pytest.mark.asyncio
async def test_login_without_profile_makes_one_call(pesu, login_ok):
    result = await pesu.authenticate("user", "pass")

    assert result == {"status": True, "message": "Login successful."}
    login_ok.assert_awaited_once()


@pytest.mark.asyncio
async def test_login_sends_the_mobile_app_form(pesu, login_ok):
    await pesu.authenticate("PES2UG25CS001", "pass")

    call = login_ok.await_args
    assert call.args == (LOGIN_URL,)
    assert call.kwargs["headers"] == {"X-Client-Type": "MOBILE"}
    # Multipart fields, not url-encoded data: that is what the endpoint accepts
    assert call.kwargs["files"] == {
        "userName": (None, "PES2UG25CS001"),
        "password": (None, "pass"),
        "j_appId": (None, "YES"),
        "instId": (None, "1,6,7,14"),
    }


@pytest.mark.asyncio
async def test_rejected_credentials_are_an_authentication_error(pesu, upstream, make_response):
    # What PESU sends for both a wrong password and an unknown user
    upstream.side_effect = [
        make_response(401, json={"statusCode": 401, "statusDescription": "Invalid Login Credentials"}),
    ]

    with pytest.raises(AuthenticationError) as exc_info:
        await pesu.authenticate("user", "wrong", profile=True)

    assert exc_info.value.status_code == 401
    # No profile call after a failed login
    upstream.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["FAILURE", "success", "NA", None, "missing"])
async def test_a_200_that_is_not_a_success_is_an_upstream_error(pesu, upstream, make_response, login_payload, marker):
    """Only an HTTP 401 means rejected credentials; any other non-success is PESU answering unexpectedly."""
    if marker == "missing":
        del login_payload["mobileJsonObject"]["login"]
    else:
        login_payload["mobileJsonObject"]["login"] = marker
    upstream.side_effect = [make_response(json=login_payload)]

    with pytest.raises(UpstreamError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    assert exc_info.value.status_code == 502
    # No profile call after a login that did not succeed
    upstream.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 500, 503])
async def test_any_other_login_status_is_an_upstream_error(pesu, upstream, make_response, status):
    upstream.side_effect = [make_response(status, content=b"<html>error</html>")]

    with pytest.raises(UpstreamError) as exc_info:
        await pesu.authenticate("user", "pass")

    assert exc_info.value.status_code == 502
    # PESU's status is for the log; the caller gets the documented message
    assert exc_info.value.detail is not None
    assert str(status) in exc_info.value.detail
    assert exc_info.value.message == UpstreamError().message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        b"<html>not json</html>",
        b'{"status": 200}',
        b'{"mobileJsonObject": "not an object"}',
        b'"a json string"',
    ],
)
async def test_an_unexpected_login_response_is_an_upstream_error(pesu, upstream, make_response, body):
    upstream.side_effect = [make_response(content=body)]

    with pytest.raises(UpstreamError) as exc_info:
        await pesu.authenticate("user", "pass")

    # Not chained: a ValidationError's message would quote the response
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True


@pytest.mark.asyncio
async def test_an_unreachable_login_is_an_upstream_error(pesu, upstream):
    upstream.side_effect = httpx2.ConnectError("connection refused")

    with pytest.raises(UpstreamError) as exc_info:
        await pesu.authenticate("user", "pass")

    assert isinstance(exc_info.value.__cause__, httpx2.ConnectError)


@pytest.mark.asyncio
async def test_a_login_without_a_token_cannot_fetch_the_profile(
    pesu, upstream, make_response, login_payload, unusable_token
):
    _set_token(login_payload, unusable_token)
    upstream.side_effect = [make_response(json=login_payload)]

    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass", profile=True)

    upstream.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_login_without_a_token_is_fine_without_a_profile(
    pesu, upstream, make_response, login_payload, unusable_token
):
    """Only the profile call uses the token, so a login that makes none succeeds without one."""
    _set_token(login_payload, unusable_token)
    upstream.side_effect = [make_response(json=login_payload)]

    result = await pesu.authenticate("user", "pass")

    assert result["status"] is True


def _set_token(login_payload, token):
    if token is None:
        del login_payload["accessToken"]
    else:
        login_payload["accessToken"] = token


@pytest.mark.asyncio
async def test_profile_call_uses_the_login_token(pesu, upstream, make_response, login_payload, profile_payload):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]
    await pesu.authenticate("user", "pass", profile=True)

    call = upstream.await_args_list[1]
    assert call.args == (DISPATCHER_URL,)
    assert call.kwargs["headers"] == {"X-Client-Type": "MOBILE", "Authorization": "Bearer ACCESS-TOKEN-SECRET"}
    assert call.kwargs["files"] == {"action": (None, "27"), "mode": (None, "1"), "menuId": (None, "11172")}


@pytest.mark.asyncio
async def test_a_failed_profile_status_is_a_fetch_error(pesu, upstream, make_response, login_payload):
    upstream.side_effect = [make_response(json=login_payload), make_response(500, content=b"oops")]

    with pytest.raises(ProfileFetchError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    assert exc_info.value.status_code == 502


@pytest.mark.asyncio
async def test_an_unreachable_profile_is_a_fetch_error(pesu, upstream, make_response, login_payload):
    upstream.side_effect = [make_response(json=login_payload), httpx2.ReadTimeout("timed out")]

    with pytest.raises(ProfileFetchError):
        await pesu.authenticate("user", "pass", profile=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("student_info", ["unchanged", "missing", "empty"])
async def test_a_declined_profile_is_a_fetch_error(
    pesu, upstream, make_response, login_payload, profile_payload, collector, student_info
):
    """PESU declining to serve the profile is a 502 whether or not it still describes a student.

    A refusal need not carry STUDENT_INFO, and one without it is not a response we cannot read: it is
    neither a 422 nor counted as a parse error.
    """
    profile_payload["MESSAGE"] = "FAILURE_Record not found"
    if student_info == "missing":
        del profile_payload["STUDENT_INFO"]
    elif student_info == "empty":
        profile_payload["STUDENT_INFO"] = {}
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    with pytest.raises(ProfileFetchError):
        await pesu.authenticate("user", "pass", profile=True)

    assert list(collector.snapshot().samples(PROFILE_PARSE_ERRORS.name)) == []


@pytest.mark.asyncio
async def test_an_error_envelope_from_the_dispatcher_is_a_fetch_error(
    pesu, upstream, make_response, login_payload, collector
):
    """What the dispatcher answers, with an HTTP 200, to a request it rejects. PESU failed, so a 502."""
    envelope = {"status": 400, "message": "Invalid request", "errorCode": None, "timestamp": 1}
    upstream.side_effect = [make_response(json=login_payload), make_response(json=envelope)]

    with pytest.raises(ProfileFetchError) as exc_info:
        await pesu.authenticate("user", "pass", profile=True)

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail is not None
    assert "error status 400" in exc_info.value.detail
    # PESU's own text is neither logged nor forwarded to the caller
    assert "Invalid request" not in exc_info.value.detail
    assert exc_info.value.message == ProfileFetchError().message
    assert exc_info.value.__cause__ is None
    # Not a parse failure: the API has not changed shape, PESU said no
    assert collector.snapshot().value(PROFILE_PARSE_ERRORS.name, reason="response_structure") == 0.0


@pytest.mark.asyncio
async def test_each_login_gets_its_own_client_and_closes_it(pesu, upstream, make_response, login_payload, clients):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=login_payload)]

    await pesu.authenticate("user", "pass")
    await pesu.authenticate("user", "pass")

    assert clients() == {"created": 2.0, "closed": 2.0}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (httpx2.ConnectError("down"), UpstreamError),
        (asyncio.CancelledError(), asyncio.CancelledError),
    ],
)
async def test_the_client_is_closed_when_the_login_fails(pesu, upstream, clients, side_effect, error):
    upstream.side_effect = [side_effect]

    with pytest.raises(error):
        await pesu.authenticate("user", "pass")

    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_the_client_is_closed_when_the_profile_fails(pesu, upstream, make_response, login_payload, clients):
    upstream.side_effect = [make_response(json=login_payload), make_response(500)]

    with pytest.raises(ProfileFetchError):
        await pesu.authenticate("user", "pass", profile=True)

    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_no_password_token_or_private_data_is_logged(
    pesu, upstream, make_response, login_payload, profile_payload, secrets, caplog
):
    upstream.side_effect = [make_response(json=login_payload), make_response(json=profile_payload)]

    with caplog.at_level("DEBUG"):
        await pesu.authenticate("user", "hunter2-password", profile=True)

    for secret in (*secrets, "hunter2-password"):
        assert secret not in caplog.text


@pytest.mark.asyncio
async def test_parsed_login_does_not_expose_the_token_in_its_repr(login_payload):
    from app.models.upstream import LoginResponse

    login = LoginResponse.model_validate(login_payload)

    assert login.access_token == "ACCESS-TOKEN-SECRET"
    assert "ACCESS-TOKEN-SECRET" not in repr(login)
    # Fields never declared are never kept
    assert "LOGINPHOTOSECRET" not in repr(login)


@pytest.mark.asyncio
async def test_a_login_with_a_null_user_is_an_upstream_error(pesu, upstream, make_response):
    upstream.side_effect = [make_response(json={"mobileJsonObject": None, "accessToken": "t"})]

    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass")


@pytest.mark.asyncio
async def test_a_401_is_rejected_credentials_whatever_its_body(pesu, upstream, make_response):
    """Only the status is relied on, so a 401 with an HTML or empty body is still a 401."""
    upstream.side_effect = [make_response(401, content=b"<html>Unauthorized</html>")]

    with pytest.raises(AuthenticationError):
        await pesu.authenticate("user", "wrong")


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["", "   ", None])
async def test_a_blank_access_token_cannot_fetch_the_profile(pesu, upstream, make_response, login_payload, token):
    login_payload["accessToken"] = token
    upstream.side_effect = [make_response(json=login_payload)]

    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass", profile=True)

    upstream.assert_awaited_once()


def _route_logins(wire, make_response, login_payload, profile_payload):
    wire.routes[LOGIN_URL] = lambda request: make_response(json=login_payload)
    wire.routes[DISPATCHER_URL] = lambda request: make_response(json=profile_payload)


@pytest.mark.asyncio
async def test_the_login_request_on_the_wire(
    pesu, wire, make_response, login_payload, profile_payload, multipart_fields
):
    _route_logins(wire, make_response, login_payload, profile_payload)

    await pesu.authenticate("PES2UG25CS001", "hunter2")

    (login,) = wire.requests
    assert login.method == "POST"
    assert str(login.url) == LOGIN_URL
    assert login.headers["x-client-type"] == "MOBILE"
    assert login.headers["content-type"].startswith("multipart/form-data; boundary=")
    # Nothing to authenticate with yet, and nothing from another login
    assert "authorization" not in login.headers
    assert multipart_fields(login) == {
        "userName": "PES2UG25CS001",
        "password": "hunter2",
        "j_appId": "YES",
        "instId": "1,6,7,14",
    }


@pytest.mark.asyncio
async def test_the_profile_request_on_the_wire(
    pesu, wire, make_response, login_payload, profile_payload, multipart_fields
):
    _route_logins(wire, make_response, login_payload, profile_payload)

    await pesu.authenticate("user", "hunter2", profile=True)

    login, dispatcher = wire.requests
    assert str(dispatcher.url) == DISPATCHER_URL
    assert dispatcher.headers["authorization"] == "Bearer ACCESS-TOKEN-SECRET"
    assert dispatcher.headers["x-client-type"] == "MOBILE"
    assert multipart_fields(dispatcher) == {"action": "27", "mode": "1", "menuId": "11172"}
    # The password goes to the login and nowhere else
    assert b"hunter2" in login.content
    assert b"hunter2" not in dispatcher.content


@pytest.mark.asyncio
async def test_one_client_per_login_with_a_timeout_and_no_redirects(
    pesu, wire, make_response, login_payload, profile_payload
):
    _route_logins(wire, make_response, login_payload, profile_payload)

    await pesu.authenticate("user", "pass", profile=True)
    await pesu.authenticate("user", "pass")

    # Two logins, two clients; the profile call reused its login's client
    assert wire.client_options == [{"timeout": 10.0}, {"timeout": 10.0}]


@pytest.mark.asyncio
async def test_a_redirect_is_not_followed(pesu, wire, make_response):
    """A redirect means something in front of PESU changed; following it could post the password elsewhere."""
    wire.routes[LOGIN_URL] = lambda request: httpx2.Response(302, headers={"location": "https://elsewhere.example/"})

    with pytest.raises(UpstreamError) as exc_info:
        await pesu.authenticate("user", "pass")

    assert exc_info.value.detail is not None
    assert "302" in exc_info.value.detail
    assert len(wire.requests) == 1


@pytest.mark.asyncio
async def test_a_timeout_is_an_upstream_error(pesu, wire, collector, clients):
    wire.routes[LOGIN_URL] = lambda request: httpx2.ReadTimeout("timed out", request=request)

    with pytest.raises(UpstreamError):
        await pesu.authenticate("user", "pass")

    assert collector.snapshot().value(UPSTREAM_REQUESTS.name, operation="login", outcome="error") == 1.0
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_concurrent_logins_do_not_share_anything(pesu, upstream, make_response, login_payload, profile_payload):
    """Two students logging in at once each get their own token, profile and client."""
    # token, SRN, name, first name, campus, date of birth (midnight IST)
    students = {
        "alice": ("TOKEN-ALICE", "PES1UG25CS001", "ALICE A", "ALICE", "PES University (Ring Road)", 1078425000000),
        "bob": ("TOKEN-BOB", "PES2UG25EC002", "BOB B", "BOB", "PES University (Electronic City)", 1069266600000),
    }
    tokens = {details[0]: student for student, details in students.items()}

    async def respond(url, files, headers):
        # Yield first, so the two logins interleave rather than run back to back
        await asyncio.sleep(0)
        if url == LOGIN_URL:
            student = files["userName"][1]
            body = {**login_payload, "accessToken": students[student][0]}
            return make_response(json=body)
        student = tokens[headers["Authorization"].removeprefix("Bearer ")]
        _, srn, name, first_name, campus, date_of_birth = students[student]
        info = {
            **profile_payload["STUDENT_INFO"],
            "SRN": srn,
            "NameAsInSSLC": name,
            "FirstName": first_name,
            "DateOfBirth": date_of_birth,
        }
        photo = {**profile_payload["STUDENT_PHOTO"], "instituteName": campus}
        return make_response(json={**profile_payload, "STUDENT_INFO": info, "STUDENT_PHOTO": photo})

    upstream.side_effect = respond

    fields = ["name", "srn", "campusCode", "campus", "firstName", "dateOfBirth"]
    alice, bob = await asyncio.gather(
        pesu.authenticate("alice", "pass", profile=True, fields=fields),
        pesu.authenticate("bob", "pass", profile=True, fields=fields),
    )

    assert alice["profile"] == {
        "name": "ALICE A",
        "srn": "PES1UG25CS001",
        "campusCode": 1,
        "campus": "PES University (Ring Road)",
        "firstName": "ALICE",
        "dateOfBirth": "2004-03-05",
    }
    assert bob["profile"] == {
        "name": "BOB B",
        "srn": "PES2UG25EC002",
        "campusCode": 2,
        "campus": "PES University (Electronic City)",
        "firstName": "BOB",
        "dateOfBirth": "2003-11-20",
    }


@pytest.mark.asyncio
async def test_a_cancelled_profile_fetch_closes_the_client(
    pesu, upstream, make_response, login_payload, collector, clients
):
    upstream.side_effect = [make_response(json=login_payload), asyncio.CancelledError()]

    with pytest.raises(asyncio.CancelledError):
        await pesu.authenticate("user", "pass", profile=True)

    snapshot = collector.snapshot()
    assert snapshot.value(UPSTREAM_REQUESTS.name, operation="profile_fetch", outcome="cancelled") == 1.0
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
async def test_a_cancellation_during_the_close_still_closes(
    pesu, upstream, make_response, login_payload, clients, monkeypatch
):
    """A shutdown can cancel a request that is already closing its client; the close must finish."""
    close_started, release = asyncio.Event(), asyncio.Event()

    async def slow_close(self):
        close_started.set()
        await release.wait()

    monkeypatch.setattr("app.pesu.httpx2.AsyncClient.aclose", slow_close)
    upstream.side_effect = [make_response(json=login_payload)]

    task = asyncio.create_task(pesu.authenticate("user", "pass"))
    await close_started.wait()
    task.cancel()
    release.set()

    with pytest.raises(asyncio.CancelledError):
        await task
    # The shielded close outlives the cancelled request and completes on its own
    while _CLOSE_TASKS:
        await asyncio.sleep(0)
    assert clients() == {"created": 1.0, "closed": 1.0}


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_contents", [[], [object()]])
async def test_an_upstream_call_without_a_status_records_no_status(collector, sink_contents):
    async with _upstream_call(collector, "login") as sink:
        sink.extend(sink_contents)

    snapshot = collector.snapshot()
    assert snapshot.value(UPSTREAM_REQUESTS.name, operation="login", outcome="success") == 1.0
    assert list(snapshot.samples(UPSTREAM_RESPONSES.name)) == []


@pytest.mark.asyncio
async def test_unexpected_values_in_the_login_response_are_logged_by_name(
    pesu, upstream, make_response, login_payload, caplog
):
    """A token of an unexpected shape is no token; the log names it, never its value."""
    login_payload["accessToken"] = {"token": "TOKEN-VALUE-SECRET"}
    upstream.side_effect = [make_response(json=login_payload)]

    with caplog.at_level("WARNING"):
        result = await pesu.authenticate("user", "pass")

    assert result["status"] is True
    assert "Ignored values of an unexpected shape in the login response for user=user: ['accessToken']" in caplog.text
    assert "TOKEN-VALUE-SECRET" not in caplog.text
