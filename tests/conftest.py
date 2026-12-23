import copy
import json
import os
import re
import typing
from typing import TYPE_CHECKING, Any

import pytest
from dotenv import load_dotenv

from app.models.request import RequestModel

if TYPE_CHECKING:
    from pydantic import BaseModel

    from app.models.profile import ProfileField

load_dotenv()

PROFILE_VARIABLES = {
    "name": "TEST_NAME",
    "prn": "TEST_PRN",
    "srn": "TEST_SRN",
    "program": "TEST_PROGRAM",
    "branch": "TEST_BRANCH",
    "semester": "TEST_SEMESTER",
    "section": "TEST_SECTION",
    "email": "TEST_EMAIL",
    "mobile": "TEST_MOBILE",
    "campusCode": "TEST_CAMPUS_CODE",
    "campus": "TEST_CAMPUS",
    "firstName": "TEST_FIRST_NAME",
    "middleName": "TEST_MIDDLE_NAME",
    "lastName": "TEST_LAST_NAME",
    "branchShortCode": "TEST_BRANCH_SHORT_CODE",
    "gender": "TEST_GENDER",
    "dateOfBirth": "TEST_DATE_OF_BIRTH",
}
# Variables hold strings; these fields are integers in the API
INTEGER_FIELDS = ("campusCode",)


@pytest.fixture
def expected_profile():
    """The test account's profile from the TEST_* variables, with None for a field that must be null.

    An empty variable stands for a field the account has no value for, which the API returns as null.
    A variable can hold only text, and GitHub Actions reads a secret that does not exist as empty, so
    such a field needs no secret at all. A variable missing from the environment is still an error.
    """
    profile: dict[str, str | int | None] = {}
    for field, variable in PROFILE_VARIABLES.items():
        value = os.getenv(variable)
        assert value is not None, f"{variable} environment variable not set"
        profile[field] = value or None
    for field in INTEGER_FIELDS:
        number = profile[field]
        if number is not None:
            profile[field] = int(number)
    return profile


@pytest.fixture(autouse=True)
def _metrics_token_unset(monkeypatch):
    """Keep /metrics open unless a test asks for a token.

    METRICS_TOKEN is read from the environment when app.metrics.auth is imported, and the
    load_dotenv() above runs before any test module imports the app. So a token left in a local
    .env -- or merely exported in the shell -- would make roughly thirty /metrics tests across the
    suite fail with a confusing 401 that has nothing to do with what they are testing. Pinning it
    here makes the suite independent of the ambient environment; the tests that exercise the token
    set it themselves.
    """
    monkeypatch.setattr("app.metrics.auth.METRICS_TOKEN", None)


@pytest.fixture(autouse=True)
def _fresh_limits(monkeypatch):
    """Give every test its own rate limiters, turned off, and its own circuit breakers and bulkhead.

    All of them live on module singletons that outlive a test. Without this, tests that make PESU Academy
    fail would open the shared circuits for the tests after them, repeated 401s for the same test
    username would lock it out, and the generated requests would soon be rate-limited. The bulkhead's
    semaphore must be new as well, since it binds to the event loop of the first TestClient it makes
    wait. PESU_AUTH_TRUSTED_PROXIES is pinned to 0 so that the staging and production tests can start
    the app, and so that a value in a local .env does not change which client a request comes from.
    The tests of the limits and the breaker set up their own.
    """
    import app.app
    from app.metrics.collector import UPSTREAM_CIRCUIT_STATE, UPSTREAM_OPERATIONS
    from app.ratelimit import FailedLoginLimiter, SlidingWindowLimiter
    from app.resilience import Bulkhead

    pesu = app.app.pesu_academy
    monkeypatch.setattr("app.ratelimit.TRUSTED_PROXIES", 0)
    monkeypatch.setattr("app.app.ip_rate_limiter", SlidingWindowLimiter(0, 60))
    monkeypatch.setattr("app.app.username_failure_limiter", FailedLoginLimiter(0, 900))
    monkeypatch.setattr(pesu, "_login_breaker", pesu._new_breaker("login"))
    monkeypatch.setattr(pesu, "_profile_breaker", pesu._new_breaker("profile_fetch"))
    monkeypatch.setattr(pesu, "_bulkhead", Bulkhead())
    # The fresh breakers are closed, whatever an earlier test left the shared gauges at
    for operation in UPSTREAM_OPERATIONS:
        pesu._metrics.set(UPSTREAM_CIRCUIT_STATE, 0.0, operation=operation)


def pytest_collection_modifyitems(config, items):
    # Force directory-based test ordering: unit > functional > integration
    priority = {
        "unit": 0,
        "functional": 1,
        "integration": 2,
    }

    def sort_key(item):
        for key, value in priority.items():
            if key in str(item.fspath):
                return value
        return 99

    items.sort(key=sort_key)


@pytest.fixture
def profile_variables():
    """The TEST_* variable for each profile field, in the order the API returns them."""
    return dict(PROFILE_VARIABLES)


@pytest.fixture
def specific_profile_fields():
    """Every profile field but name, in reverse order.

    A live test that asks for these checks the field filtering (name is left out) and the order of the
    response (it is the documented order, not the requested one), along with every value.
    """
    return [field for field in reversed(PROFILE_VARIABLES) if field != "name"]


@pytest.fixture
def check_live_fields(expected_profile):
    """Check that a live profile holds exactly the requested fields, each equal to its TEST_* value.

    A mismatch names the fields, never their values, so the account's data never reaches the test
    output.
    """

    def check(profile, fields):
        assert sorted(profile) == sorted(set(fields)), "the profile does not hold exactly the requested fields"
        assert list(profile) == [field for field in PROFILE_VARIABLES if field in fields], "the fields are out of order"
        mismatched = [field for field in fields if profile[field] != expected_profile[field]]
        assert not mismatched, f"these fields do not match their TEST_* values: {mismatched}"

    return check


@pytest.fixture
def check_live_profile(expected_profile, check_live_fields):
    """Check a full default profile from the live API against the test account.

    Every field must equal its TEST_* value (see check_live_fields), in the documented order. The
    IDs are also checked for shape, which does not depend on the variables at all.
    """
    from app.pesu import PESUAcademy

    # The service returns the IDs as PESU labels them, without checking their format; the live tests
    # do check it, so that a change to PESU's ID formats is noticed
    prn_pattern = re.compile(r"PES\d{10}")
    srn_pattern = re.compile(r"PES\d[A-Z]{2}\d{2}[A-Z]{2}\d{3}")

    def check(profile):
        assert list(profile) == PESUAcademy.DEFAULT_FIELDS
        assert list(expected_profile) == PESUAcademy.DEFAULT_FIELDS, "a profile field has no TEST_* variable"
        check_live_fields(profile, PESUAcademy.DEFAULT_FIELDS)
        # An older account's SRN is its PRN; a newer one's SRN is the new format. Either way both IDs
        # carry the same campus digit.
        ok = profile["prn"] is None or prn_pattern.fullmatch(profile["prn"]) is not None
        assert ok, "prn does not have the shape of a PRN"
        # Either ID can be null, as any field can; check_live_fields has already compared each with its
        # TEST_* value, so a null here is one the variables expect
        srn = profile["srn"]
        ok = srn is None or prn_pattern.fullmatch(srn) is not None or srn_pattern.fullmatch(srn) is not None
        assert ok, "srn has neither the old nor the new shape"
        ok = profile["prn"] is None or srn is None or profile["prn"][3] == srn[3]
        assert ok, "prn and srn name different campuses"

    return check


async def _authenticate_live(
    username_variable: str, profile: bool, fields: list[ProfileField] | None
) -> tuple[dict[str, Any] | None, str | None]:
    """Log in through PESUAcademy as the TEST_* account, with the username in `username_variable`.

    This is the only place the live tests hand a real credential to the service. pytest prints the arguments of the
    frame a failure is raised in (and of every frame with --tb=long), and the locals of every frame with --showlocals.
    A failure inside the service would then print the password, from PESUAcademy's login, or the access token PESU
    just issued, from its profile request; CI masks the password only when it is printed exactly as stored, and never
    the token. So this function takes the variable's name rather than its value, reads the credentials straight from
    the environment, and returns any error as its class name: the exception, and with it the service's frames, is gone
    once the except block ends, before anything fails.

    Returns:
        The service's result, or None if it raised, and the class of the error it raised, if any.

    Raises:
        AssertionError: If the username variable or TEST_PASSWORD is not set.
    """
    from app.pesu import PESUAcademy

    if missing := [name for name in (username_variable, "TEST_PASSWORD") if not os.getenv(name)]:
        raise AssertionError(f"{' and '.join(missing)} not set")
    try:
        result = await PESUAcademy().authenticate(
            os.environ[username_variable], os.environ["TEST_PASSWORD"], profile=profile, fields=fields
        )
    except Exception as e:
        # Any error, not only a PESUAcademyError: its traceback runs through the service's frames either way. Its
        # message is left out too, since a PESUAcademyError's names the user.
        return None, type(e).__name__
    return result, None


@pytest.fixture
def live_authenticate():
    """Log in to PESU Academy as the TEST_* account, without a credential in any frame a failure could print.

    Call `await live_authenticate("TEST_EMAIL", profile=True, fields=[...])` with the name of the variable that holds
    the username; TEST_PASSWORD is the password. It returns the result of PESUAcademy.authenticate. If the service
    raises, the test fails naming only the error's class (see _authenticate_live for why), with no frame of the service
    in its traceback.
    """

    async def login(username_variable, *, profile=False, fields=None):
        result, error = await _authenticate_live(username_variable, profile, fields)
        # Raised here, after _authenticate_live has returned, rather than in its except block: an error raised while
        # another is handled carries the first as its context, and pytest prints that one's traceback too
        if error is not None:
            raise AssertionError(f"PESUAcademy raised {error}")
        return result

    return login


@pytest.fixture
def over_long_username():
    """A username one character longer than RequestModel allows."""
    return "x" * (RequestModel.MAX_USERNAME_LENGTH + 1)


@pytest.fixture
def over_long_password():
    """A password one character longer than RequestModel allows."""
    return "x" * (RequestModel.MAX_PASSWORD_LENGTH + 1)


# The fixture payloads, which the unit tests serve in place of PESU Academy and the live shape check compares PESU's
# real responses with. Shaped like the real responses (key names and types taken from the live API, values invented, and
# they must stay invented: never put a real response, or a value from one, here). The personal fields this service must
# never keep or log -- photo, parents, address -- are included so tests can prove they are dropped. The IDs are where
# PESU has been seen to put them for a student whose PRN and SRN differ: the PRN under the login's loginId,
# STUDENT_INFO's LoginId and USER_ROLE's LoginId, the SRN under STUDENT_INFO's SRN and STUDENT_PHOTO's loginId. The
# profile is built from STUDENT_INFO; the login response's copies of the same details are only there to prove they are
# not used.
LOGIN_PAYLOAD: dict[str, Any] = {
    "mobileJsonObject": {
        "userId": "00000000-0000-0000-0000-000000000000",
        "userRoleId": "3",
        "login": "SUCCESS",
        "errorMessage": None,
        "name": "JOHN",
        "photo": "data:image/png;base64,LOGINPHOTOSECRET",
        "phone": "9876543210",
        "email": "john.doe@example.com",
        "program": "B.Tech.",
        "branch": "Branch:CSE",
        "className": "Sem-4",
        "sectionName": "Section C",
        "loginId": "PES2202500001",
        "departmentId": "0",
        "usertype": "2",
        "dateofBirth": "2005-01-01",
    },
    "accessToken": "ACCESS-TOKEN-SECRET",
    "refreshToken": "REFRESH-TOKEN-SECRET",
    "status": 200,
    "accessTokenExpiryMinutes": 30,
}

PROFILE_PAYLOAD: dict[str, Any] = {
    "MESSAGE": "SUCCESS_Record found Successfully",
    "image": "",
    "PLACEMENT_DETAILS": {},
    "USER_ROLE": {
        "LoginId": "PES2202500001",
        "UserId": "00000000-0000-0000-0000-000000000000",
        "UserTypeId": "2",
        "UserRoleId": "3",
    },
    "STUDENT_PHOTO": {
        "loginId": "PES2UG25CS001",
        "nameAsInSSLC": "JOHN DOE",
        "firstName": "JOHN",
        "gender": "Male",
        # Midnight IST on 2005-01-01, which is 2004-12-31 in UTC
        "dateOfBirth": 1104517800000,
        "profilePicture": "data:image/png;base64,PROFILEPHOTOSECRET",
        "instituteName": "PES University (Electronic City)",
    },
    "STUDENT_INFO": {
        "UserId": "00000000-0000-0000-0000-000000000000",
        "LoginId": "PES2202500001",
        "SRN": "PES2UG25CS001",
        "FirstName": "JOHN",
        "MiddleName": "",
        "LastName": "DOE",
        "NameAsInSSLC": "JOHN DOE",
        "DateOfBirth": 1104517800000,
        "BloodGroup": "BLOODGROUPSECRET",
        "SSLCMarksObtained": "MARKSSECRET",
        "Email": "john.doe@example.com",
        "Mobile": "9876543210",
        "FatherName": "FATHERNAMESECRET",
        "MotherMobileNo": "1112223334",
        "PermanentAddress": "ADDRESSSECRET",
        "ProgramId": 1,
        "ProgramAbbreviation": "B.Tech.",
        "BranchId": 3,
        "BranchAbbreviation": "CSE",
        "Branch": "Computer Science and Engineering",
        # The semester alone; the login response's className adds the section
        "ClassName": "Sem-4",
        "SectionName": "Section C",
    },
    # Not read: there for realism, and to prove a profile does not depend on it
    "STUDENT_SEMESTERS": [
        {
            "studentId": "00000000-0000-0000-0000-000000000000",
            "studentRollNo": 12,
            "className": "Sem-3",
            "batchClassOrder": 2026071499,
        },
        {
            "studentId": "00000000-0000-0000-0000-000000000000",
            "studentRollNo": 27,
            "className": "Sem-4",
            "batchClassOrder": 2027010199,
        },
        {
            "studentId": "00000000-0000-0000-0000-000000000000",
            "studentRollNo": 9,
            "className": "Sem-2",
            "batchClassOrder": 2026010199,
        },
    ],
    "STUDENT_CGPA_DETAILS": [{"USN": "PES2UG25CS001", "CGPA": "CGPASECRET"}],
}

# The profile PESUAcademy builds from PROFILE_PAYLOAD; LOGIN_PAYLOAD only supplies the token for the profile call
FULL_PROFILE: dict[str, Any] = {
    "name": "JOHN DOE",
    "prn": "PES2202500001",
    "srn": "PES2UG25CS001",
    "program": "B.Tech.",
    "branch": "Computer Science and Engineering",
    "semester": "Sem-4",
    "section": "Section C",
    "email": "john.doe@example.com",
    "mobile": "9876543210",
    "campusCode": 2,
    "campus": "PES University (Electronic City)",
    "firstName": "JOHN",
    "middleName": None,
    "lastName": "DOE",
    "branchShortCode": "CSE",
    "gender": "Male",
    # Midnight IST on 2005-01-01; read in UTC it would be 2004-12-31
    "dateOfBirth": "2005-01-01",
}

# Values that must never appear in a log line or an exception message
SECRETS = (
    "LOGINPHOTOSECRET",
    "PROFILEPHOTOSECRET",
    "ACCESS-TOKEN-SECRET",
    "REFRESH-TOKEN-SECRET",
    "FATHERNAMESECRET",
    "ADDRESSSECRET",
    "1112223334",
    "MARKSSECRET",
    "BLOODGROUPSECRET",
    "CGPASECRET",
)


@pytest.fixture
def login_payload():
    """A successful login response body, safe to modify per test."""
    return copy.deepcopy(LOGIN_PAYLOAD)


@pytest.fixture
def profile_payload():
    """A successful profile response body, safe to modify per test."""
    return copy.deepcopy(PROFILE_PAYLOAD)


@pytest.fixture
def secrets():
    """Values from the fixture payloads that must never be logged."""
    return SECRETS


@pytest.fixture
def full_profile():
    """The profile built from the fixture payloads, safe to modify per test."""
    return copy.deepcopy(FULL_PROFILE)


# The live shape check (check_upstream_shape below). The unit tests serve the payloads above in place of PESU Academy,
# and nothing else would notice if PESU renamed a key or changed a type: they would keep passing against the old
# shape. The check logs in through PESUAcademy, records PESU's two responses in memory, reduces them to their shape
# (each key path, with the JSON types found there) and compares that with the payloads' shape.
#
# Only key paths, type names, statuses and error classes leave these helpers, never a value from a response: those
# hold the student's photo, address, marks and parents' details, and the live test's output ends up in public CI logs.

# Each key path in a JSON value, such as "STUDENT_INFO.SRN", with the JSON types found there. The items of a list
# share the path "KEY[]", so their types are merged.
type Shape = dict[str, set[str]]

# The types that mean PESU has no value for a field. The models read null and a blank string alike as no value, so a
# field the test account has no value for (a graduated student's ClassName, for one) says nothing about the type PESU
# sends when there is one, and matches any type.
NO_VALUE = frozenset({"null", "blank string"})

# The keys printed as they are: plain names, of letters, digits and underscores, with no run of four digits. Any other
# key could be data -- an email address, or a student's name or ID -- had PESU keyed an object by it, and is printed as
# "<key>". PESU's keys are all plain names today.
PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ID_LIKE = re.compile(r"\d{4}")


def _json_type(value: object) -> str:
    """Name the JSON type of a value json.loads returned.

    One of object, array, string, blank string, integer, number, boolean and null.
    """
    if value is None:
        return "null"
    # Before int: a bool is an int in Python, but true is not a number in JSON
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string" if value.strip() else "blank string"
    return "array" if isinstance(value, list) else "object"


def _shape(value: object) -> Shape:
    """Reduce a JSON value to every key path inside it, with the JSON types found there, and no values.

    A key that is not a plain name is listed as "<key>" (see PLAIN_KEY).
    """
    found: Shape = {}

    def walk(item: object, path: str) -> None:
        if path:
            found.setdefault(path, set()).add(_json_type(item))
        if isinstance(item, dict):
            for key, child in item.items():
                name = key if PLAIN_KEY.fullmatch(key) and not ID_LIKE.search(key) else "<key>"
                walk(child, f"{path}.{name}" if path else name)
        elif isinstance(item, list):
            for child in item:
                walk(child, f"{path}[]")

    walk(value, "")
    return found


def _read_paths(model: type[BaseModel], prefix: str = "") -> list[str]:
    """List the key paths a response model reads, as PESU names them, walking the blocks inside it.

    Worked out from the models rather than written down, so that a field added to a model is checked against PESU
    without anyone listing it here.
    """
    from app.models.upstream import UpstreamModel

    paths: list[str] = []
    for name, info in model.model_fields.items():
        path = f"{prefix}.{info.alias or name}" if prefix else info.alias or name
        # A block is declared as its model, or as its model | None
        candidates = typing.get_args(info.annotation) or (info.annotation,)
        blocks = [c for c in candidates if isinstance(c, type) and issubclass(c, UpstreamModel)]
        paths += _read_paths(blocks[0], path) if blocks else [path]
    return paths


def _with_value(types: set[str]) -> set[str]:
    """A path's types that carry a value: without null, and with a blank string read as a string."""
    return {"string" if t == "blank string" else t for t in types if t != "null"}


def _differs(live: set[str], payload: set[str]) -> bool:
    """Whether PESU sent a value at a path with another type than the payload has there."""
    sent = live - NO_VALUE
    return bool(sent) and _with_value(sent) != _with_value(payload)


def _describe(types: set[str]) -> str:
    """Name a path's types for a message, such as "integer or string"."""
    return " or ".join(sorted(types))


def _type_change(live: Shape, payload: Shape, path: str, name: str) -> str:
    """Say that a path has another type in PESU's response than in the payload, by type names only."""
    return f"{name}: {path} is {_describe(live[path])} in PESU's response but {_describe(payload[path])} in the payload"


def _problems(live: Shape, payload: Shape, read: list[str], name: str) -> list[str]:
    """List the fields the models read that PESU did not send as the payload has them, which fail the check."""
    problems = []
    for path in read:
        if path not in payload:
            problems.append(f"{name}: {path} is read by the models but missing from the payload")
        elif path not in live:
            problems.append(f"{name}: {path} is read by the models but missing from PESU's response")
        elif _differs(live[path], payload[path]):
            problems.append(_type_change(live, payload, path, name))
    return problems


def _notes(live: Shape, payload: Shape, read: list[str], name: str) -> list[str]:
    """List every other difference between PESU's response and the payload, which the check reports but allows.

    PESU sends many fields the service does not read; the list helps whoever updates the payloads next.
    """
    notes = []
    for path in sorted((live.keys() | payload.keys()) - set(read)):
        if path not in payload:
            notes.append(f"{name}: {path} ({_describe(live[path])}) is only in PESU's response")
        elif path not in live:
            notes.append(f"{name}: {path} ({_describe(payload[path])}) is only in the payload")
        elif _differs(live[path], payload[path]):
            notes.append(_type_change(live, payload, path, name))
    return notes


def _report(problems: list[str], failures: list[str], notes: list[str], error: str | None) -> None:
    """Print the notes, then fail on any problem or failure, or on an error PESUAcademy raised.

    Raises:
        AssertionError: Naming each problem and failure by key path, type names and status, and the class of the
            error PESUAcademy raised. Never a value from a response, nor an error's message, which names the user.
    """
    if notes:
        print("\nDifferences from the payloads in fields the service does not read (key paths only):")
        print("\n".join(f"  {note}" for note in notes))
    lines = []
    if problems:
        lines.append(
            "PESU Academy's responses no longer match the fixture payloads in tests/conftest.py, in fields the service"
            " reads. Update the payloads to PESU's shape (never its values), and app/models/upstream.py if the service"
            " must read a field differently:"
        )
        lines += [f"  {problem}" for problem in problems]
    if failures:
        # Not a reason to touch the payloads: the credentials were refused, or PESU did not answer as usual
        lines.append("Not every response could be compared:")
        lines += [f"  {failure}" for failure in failures]
    if error is not None:
        lines.append(f"PESUAcademy raised {error}" + ("." if lines else ", although every field it reads is in place."))
    if lines:
        raise AssertionError("\n".join(lines))


def _response_shape(bodies: dict[str, tuple[int, bytes]], url: str, name: str, failures: list[str]) -> Shape | None:
    """Reduce one recorded response to its shape, or say in failures why it has none (by its status at most)."""
    if url not in bodies:
        # Whether the request was never sent or went unanswered, the error PESUAcademy raised says
        failures.append(f"PESU Academy sent no {name} response")
        return None
    status, body = bodies[url]
    if status != 200:
        failures.append(f"PESU Academy answered the {name} request with status {status}")
        return None
    try:
        return _shape(json.loads(body))
    except ValueError:
        # Not the error's message, which can quote the body
        failures.append(f"PESU Academy's {name} response is not JSON")
        return None


async def _live_shapes(monkeypatch, transport) -> tuple[Shape | None, Shape | None, list[str], str | None]:
    """Log in as TEST_PRN with TEST_PASSWORD through PESUAcademy, with a profile, and reduce PESU's responses to shapes.

    The login goes through _authenticate_live, so no credential is in a frame that pytest could print. The responses
    never leave this function, which returns before anything is printed or asserted, for the same reason.

    Returns:
        The shapes of the login and profile responses (None for one that could not be read), why either could not be
        read, and the class of the error PESUAcademy raised, if any.

    Raises:
        AssertionError: If TEST_PRN or TEST_PASSWORD is not set.
    """
    import httpx2

    from app.pesu import DISPATCHER_URL, LOGIN_URL

    # Every client PESUAcademy creates records each response's status and body, in memory. Otherwise it is the
    # service's own client, so the requests are exactly the service's, and the service's code closes it.
    bodies: dict[str, tuple[int, bytes]] = {}
    real_client = httpx2.AsyncClient

    async def record(response):
        # An event hook sees the response before its body is read
        await response.aread()
        bodies[str(response.request.url)] = (response.status_code, response.content)

    def client_factory(**options):
        if transport is not None:
            options["transport"] = transport
        return real_client(event_hooks={"response": [record]}, **options)

    monkeypatch.setattr("app.pesu.httpx2.AsyncClient", client_factory)
    failures: list[str] = []
    try:
        # Only the error's class comes back: the shapes are compared, and the error reported, either way
        _, error = await _authenticate_live("TEST_PRN", True, None)
        login = _response_shape(bodies, LOGIN_URL, "login", failures)
        profile = _response_shape(bodies, DISPATCHER_URL, "profile", failures)
    finally:
        bodies.clear()
    return login, profile, failures, error


@pytest.fixture
def check_upstream_shape(monkeypatch):
    """Log in through PESUAcademy as TEST_PRN, and check that PESU's responses have the shape of the payloads.

    Call `await check_upstream_shape()`; the offline tests pass a `transport` to stand in for PESU. The differences in
    fields the service does not read are printed (`-s` shows them). The check fails if a field the models in
    app/models/upstream.py read is missing from PESU's response or has another type than in the payloads, if a
    response could not be read, or if PESUAcademy raised. It names fields by key path and type names, responses by
    status and errors by class: never a value, nor an error's message, which names the user.
    """
    from app.models.upstream import LoginResponse, ProfileResponse

    async def check(transport=None):
        login, profile, failures, error = await _live_shapes(monkeypatch, transport)
        problems: list[str] = []
        notes: list[str] = []
        for live, payload, model, name in (
            (login, LOGIN_PAYLOAD, LoginResponse, "login"),
            (profile, PROFILE_PAYLOAD, ProfileResponse, "profile"),
        ):
            if live is not None:
                expected, read = _shape(payload), _read_paths(model)
                problems += _problems(live, expected, read, name)
                notes += _notes(live, expected, read, name)
        _report(problems, failures, notes, error)

    return check
