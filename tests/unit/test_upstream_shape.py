"""Offline tests of the live shape check, check_upstream_shape in tests/conftest.py, against a fake PESU Academy.

A bug in the check would make the live test pass whatever PESU sends, so it is tested like the service's own code,
including a deliberately failing run whose every value is a marker, none of which may reach the output.
"""

import json
import re
from pathlib import Path

import httpx2
import pytest

from app.pesu import DISPATCHER_URL, LOGIN_URL

LOGIN_READ = ["mobileJsonObject.login", "accessToken"]
PROFILE_READ = [
    "MESSAGE",
    "STUDENT_INFO.LoginId",
    "STUDENT_INFO.SRN",
    "STUDENT_INFO.NameAsInSSLC",
    "STUDENT_INFO.FirstName",
    "STUDENT_INFO.MiddleName",
    "STUDENT_INFO.LastName",
    "STUDENT_INFO.Email",
    "STUDENT_INFO.Mobile",
    "STUDENT_INFO.ProgramAbbreviation",
    "STUDENT_INFO.Branch",
    "STUDENT_INFO.BranchAbbreviation",
    "STUDENT_INFO.ClassName",
    "STUDENT_INFO.SectionName",
    "STUDENT_INFO.DateOfBirth",
    "STUDENT_PHOTO.instituteName",
    "STUDENT_PHOTO.gender",
]
READ = [("login", path) for path in LOGIN_READ] + [("profile", path) for path in PROFILE_READ]
# The check logs in with TEST_PRN and TEST_PASSWORD; the username is logged by design, the password never
USERNAME = "username"
PASSWORD = "PASSWORD-MARKER"


def _fake_pesu(login, profile, login_status=200, profile_status=200):
    """A transport that answers like PESU Academy: the login, then the profile, each a raw body or JSON."""

    def handler(request):
        if str(request.url) == LOGIN_URL:
            status, body = login_status, login
        else:
            assert str(request.url) == DISPATCHER_URL
            status, body = profile_status, profile
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx2.Response(status, content=content, headers={"Content-Type": "application/json"})

    return httpx2.MockTransport(handler)


def _parent(payload, path):
    """The object holding a dotted path's last key, and that key."""
    *blocks, key = path.split(".")
    for block in blocks:
        payload = payload[block]
    return payload, key


def _retype_unread(value, read, path=""):
    """Give every value the models do not read another JSON type, leaving the fields they read as they are."""
    if isinstance(value, dict):
        return {key: _retype_unread(item, read, f"{path}.{key}" if path else key) for key, item in value.items()}
    if isinstance(value, list):
        return [_retype_unread(item, read, f"{path}[]") for item in value]
    if path in read:
        return value
    return "text" if isinstance(value, bool) else True


@pytest.fixture
def responses(login_payload, profile_payload):
    """The bodies the fake PESU answers with, as {"login": ..., "profile": ...}, safe to modify per test."""
    return {"login": login_payload, "profile": profile_payload}


@pytest.fixture
def check(check_upstream_shape, responses, monkeypatch):
    """Run the shape check against a fake PESU serving `responses`."""
    monkeypatch.setenv("TEST_PRN", USERNAME)
    monkeypatch.setenv("TEST_PASSWORD", PASSWORD)

    async def run(**statuses):
        await check_upstream_shape(_fake_pesu(responses["login"], responses["profile"], **statuses))

    return run


@pytest.mark.asyncio
async def test_the_payloads_pass_and_print_nothing(check, capsys):
    await check()

    assert capsys.readouterr().out == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "path"), READ)
async def test_each_field_the_models_read_fails_when_pesu_stops_sending_it(check, responses, name, path):
    block, key = _parent(responses[name], path)
    del block[key]

    with pytest.raises(AssertionError) as error:
        await check()

    assert f"\n  {name}: {path} is read by the models but missing from PESU's response" in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "path"), READ)
async def test_each_field_the_models_read_fails_when_its_type_changes(check, responses, name, path):
    block, key = _parent(responses[name], path)
    block[key] = True

    with pytest.raises(AssertionError) as error:
        await check()

    assert f"\n  {name}: {path} is boolean in PESU's response but " in str(error.value)


@pytest.mark.asyncio
async def test_no_other_field_is_read(check, responses, capsys):
    # The fields above are the only ones checked: every other value can change type and the check only notes it
    responses["login"] = _retype_unread(responses["login"], LOGIN_READ)
    responses["profile"] = _retype_unread(responses["profile"], PROFILE_READ)

    await check()

    out = capsys.readouterr().out
    assert "  profile: STUDENT_INFO.BloodGroup is boolean in PESU's response but string in the payload\n" in out
    assert "  login: status is boolean in PESU's response but integer in the payload\n" in out


@pytest.mark.parametrize(("name", "path"), READ)
def test_the_payloads_give_each_field_the_models_read_a_value(responses, name, path):
    # A null in the payload would tell the check nothing about the type PESU should send
    block, key = _parent(responses[name], path)
    assert block[key] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("no_value", [None, "", " "])
async def test_a_field_without_a_value_matches_any_type(check, responses, capsys, no_value):
    # The test account may have no value for a field (a graduated student's ClassName), and null or "" then says
    # nothing about the type PESU sends when there is one
    responses["profile"]["STUDENT_INFO"]["ClassName"] = no_value
    responses["profile"]["STUDENT_INFO"]["DateOfBirth"] = no_value

    await check()

    assert capsys.readouterr().out == ""


@pytest.mark.asyncio
async def test_a_blank_string_in_the_payload_counts_as_a_string(check, responses):
    # MiddleName is "" in the payload; a student with a middle name gets text
    responses["profile"]["STUDENT_INFO"]["MiddleName"] = "KUMAR"

    await check()


@pytest.mark.asyncio
async def test_every_other_difference_is_printed_without_failing(check, responses, capsys):
    info = responses["profile"]["STUDENT_INFO"]
    info["NewField"] = "x"
    del info["BloodGroup"]
    info["ProgramId"] = "1"
    # No value says nothing about the type, so neither is noted
    info["FatherName"] = None
    info["MotherMobileNo"] = ""
    responses["login"]["mobileJsonObject"]["errorMessage"] = "text"

    await check()

    assert capsys.readouterr().out == (
        "\nDifferences from the payloads in fields the service does not read (key paths only):\n"
        "  login: mobileJsonObject.errorMessage is string in PESU's response but null in the payload\n"
        "  profile: STUDENT_INFO.BloodGroup (string) is only in the payload\n"
        "  profile: STUDENT_INFO.NewField (string) is only in PESU's response\n"
        "  profile: STUDENT_INFO.ProgramId is string in PESU's response but integer in the payload\n"
    )


@pytest.mark.asyncio
async def test_each_json_type_is_named_and_list_items_are_merged(check, responses, capsys):
    profile = responses["profile"]
    profile["STUDENT_SEMESTERS"].append({"studentRollNo": "12", "credits": 4.5, "promoted": False})
    profile["NEW_LIST"] = []
    profile["NEW_NULL"] = None

    await check()

    assert capsys.readouterr().out == (
        "\nDifferences from the payloads in fields the service does not read (key paths only):\n"
        "  profile: NEW_LIST (array) is only in PESU's response\n"
        "  profile: NEW_NULL (null) is only in PESU's response\n"
        "  profile: STUDENT_SEMESTERS[].credits (number) is only in PESU's response\n"
        "  profile: STUDENT_SEMESTERS[].promoted (boolean) is only in PESU's response\n"
        "  profile: STUDENT_SEMESTERS[].studentRollNo is integer or string in PESU's response but integer in the"
        " payload\n"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key", ["PES1201800001", "john@example.com", "2026", "JOHN DOE", "a.b", "first-name", "Ünicode", ""]
)
async def test_a_key_that_is_not_a_plain_name_is_masked(check, responses, capsys, key):
    # A student's ID, email address or name, had PESU keyed an object by one
    responses["profile"][key] = {"name": "x"}

    await check()

    out = capsys.readouterr().out
    assert "  profile: <key> (object) is only in PESU's response\n" in out
    assert "  profile: <key>.name (string) is only in PESU's response\n" in out
    if key:
        assert key not in out


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["Sem4", "studentRollNo", "_private", "PES123", "STUDENT_INFO2"])
async def test_a_plain_name_is_printed_as_it_is(check, responses, capsys, key):
    responses["profile"][key] = 1

    await check()

    assert capsys.readouterr().out.endswith(f"  profile: {key} (integer) is only in PESU's response\n")


@pytest.mark.asyncio
async def test_a_rejected_login_fails_with_its_status(check, responses):
    responses["login"] = {"statusCode": 401, "statusDescription": "Invalid Login Credentials"}

    with pytest.raises(AssertionError) as error:
        await check(login_status=401)

    # Not a reason to touch the payloads, so the message does not say so
    assert str(error.value) == (
        "Not every response could be compared:\n"
        "  PESU Academy answered the login request with status 401\n"
        "  PESU Academy sent no profile response\n"
        "PESUAcademy raised AuthenticationError."
    )


@pytest.mark.asyncio
async def test_a_changed_login_is_compared_even_though_the_profile_was_never_fetched(check, responses):
    del responses["login"]["mobileJsonObject"]["login"]

    with pytest.raises(AssertionError) as error:
        await check()

    assert str(error.value).endswith(
        " must read a field differently:\n"
        "  login: mobileJsonObject.login is read by the models but missing from PESU's response\n"
        "Not every response could be compared:\n"
        "  PESU Academy sent no profile response\n"
        "PESUAcademy raised UpstreamError."
    )


@pytest.mark.asyncio
async def test_a_failed_profile_request_fails_with_its_status(check):
    with pytest.raises(AssertionError) as error:
        await check(profile_status=500)

    assert str(error.value) == (
        "Not every response could be compared:\n"
        "  PESU Academy answered the profile request with status 500\n"
        "PESUAcademy raised ProfileFetchError."
    )


@pytest.mark.asyncio
async def test_a_response_that_is_not_json_fails_without_quoting_it(check, responses):
    responses["profile"] = b"<html>BODY</html>"

    with pytest.raises(AssertionError) as error:
        await check()

    assert str(error.value).endswith(
        "\n  PESU Academy's profile response is not JSON\nPESUAcademy raised ProfileParseError."
    )
    assert "BODY" not in str(error.value)


@pytest.mark.asyncio
async def test_an_error_with_every_field_in_place_still_fails(check, responses):
    responses["profile"]["MESSAGE"] = "FAILURE_No record found"

    with pytest.raises(AssertionError) as error:
        await check()

    assert str(error.value) == "PESUAcademy raised ProfileFetchError, although every field it reads is in place."


@pytest.mark.asyncio
async def test_an_unreachable_pesu_fails_naming_only_the_error(check_upstream_shape, monkeypatch):
    def refuse(request):
        raise httpx2.ConnectError("refused", request=request)

    monkeypatch.setenv("TEST_PRN", USERNAME)
    monkeypatch.setenv("TEST_PASSWORD", PASSWORD)
    with pytest.raises(AssertionError) as error:
        await check_upstream_shape(httpx2.MockTransport(refuse))

    assert str(error.value) == (
        "Not every response could be compared:\n"
        "  PESU Academy sent no login response\n"
        "  PESU Academy sent no profile response\n"
        "PESUAcademy raised UpstreamError."
    )


@pytest.mark.asyncio
async def test_any_error_is_named_by_its_class_only(check, monkeypatch):
    # Not only a PESUAcademyError: the traceback of any other would run through the service's frames, whose arguments
    # include the password
    async def broken(*args, **kwargs):
        raise RuntimeError(f"a message naming {PASSWORD}")

    monkeypatch.setattr("app.pesu.PESUAcademy.authenticate", broken)
    with pytest.raises(AssertionError) as error:
        await check()

    assert PASSWORD not in str(error.value)
    assert str(error.value).endswith("PESUAcademy raised RuntimeError.")


@pytest.mark.asyncio
@pytest.mark.parametrize("variable", ["TEST_PRN", "TEST_PASSWORD"])
async def test_a_missing_credential_is_named(check_upstream_shape, responses, monkeypatch, variable):
    monkeypatch.setenv("TEST_PRN", USERNAME)
    monkeypatch.setenv("TEST_PASSWORD", PASSWORD)
    monkeypatch.delenv(variable)

    with pytest.raises(AssertionError) as error:
        await check_upstream_shape(_fake_pesu(responses["login"], responses["profile"]))

    assert str(error.value) == f"{variable} not set"


def _marked(value, markers):
    """Replace every string and number in a JSON value with a unique marker, recording each one."""
    if isinstance(value, dict):
        return {key: _marked(item, markers) for key, item in value.items()}
    if isinstance(value, list):
        return [_marked(item, markers) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    marker = f"MARKER{len(markers):03d}X" if isinstance(value, str) else 917_000_000 + len(markers)
    markers.append(str(marker))
    return marker


@pytest.mark.asyncio
async def test_a_failing_run_shows_no_value_from_the_responses(check, responses, capsys, caplog):
    # The deliberately failing run the issue asks for, kept as a test: every value PESU sends is a marker, one field
    # the service reads is gone, another has changed type, and there are extra keys, one of them data-like
    markers: list[str] = []
    login = responses["login"] = _marked(responses["login"], markers)
    profile = responses["profile"] = _marked(responses["profile"], markers)
    # The protocol's fixed values stay, so the login and profile go through and the whole path runs
    login["mobileJsonObject"]["login"] = "SUCCESS"
    profile["MESSAGE"] = "SUCCESS_Record found Successfully"
    # A known campus, so the service has no reason to log it
    profile["STUDENT_PHOTO"]["instituteName"] = "PES University (Ring Road)"
    del profile["STUDENT_INFO"]["SRN"]
    profile["STUDENT_INFO"]["DateOfBirth"] = _marked("date", markers)
    profile["STUDENT_INFO"]["EXTRA"] = _marked("extra", markers)
    profile["PES1201800001"] = {"name": _marked("name", markers)}

    with pytest.raises(AssertionError) as error:
        await check()

    message = str(error.value)
    printed = capsys.readouterr()
    assert "\n  profile: STUDENT_INFO.SRN is read by the models but missing from PESU's response" in message
    assert "\n  profile: STUDENT_INFO.DateOfBirth is string in PESU's response but integer in the payload" in message
    assert "  profile: STUDENT_INFO.EXTRA (string) is only in PESU's response\n" in printed.out
    assert "  profile: <key> (object) is only in PESU's response\n" in printed.out
    output = "\n".join([message, printed.out, printed.err, caplog.text])
    assert not [marker for marker in markers if marker in output]
    assert not re.search(r"MARKER\d+X|9170\d{5}|PES1201800001", output)
    assert PASSWORD not in output
    # pytest prints the arguments of the frame a failure is raised in, every frame's with --tb=long, and every frame's
    # locals with --showlocals. No frame still running when the check fails may hold the password, and none of the
    # check's own may hold a value from a response. (This test's frame holds the markers it served.)
    frames = list(error.traceback)
    assert [Path(entry.path).name for entry in frames][-2:] == ["conftest.py", "conftest.py"]
    for entry in frames:
        held = repr(entry.locals)
        assert PASSWORD not in held
        if Path(entry.path).name == "conftest.py":
            assert not [marker for marker in markers if marker in held]
