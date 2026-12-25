"""Tests that the OpenAPI schema documents what the API actually does.

Swagger is what a caller reads before writing any code against this service, so an example that
does not match reality is worse than no example. These tests check the documentation against the
models it claims to follow, and against real responses.
"""

import json
import re
from typing import get_args
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.app import app
from app.exceptions.authentication import (
    AuthenticationError,
    ProfileFetchError,
    ProfileParseError,
    UpstreamError,
)
from app.exceptions.base import ErrorCode
from app.exceptions.limits import ProfileUnavailableError, RateLimitError, ServerBusyError, UpstreamUnavailableError
from app.models import HealthModel, ProfileModel, RequestModel
from app.pesu import PESUAcademy

# The errors that tell the caller how long to wait
RETRY_AFTER_ERRORS = (RateLimitError, UpstreamUnavailableError, ProfileUnavailableError, ServerBusyError)


@pytest.fixture(scope="module")
def schema():
    app.openapi_schema = None
    generated = app.openapi()
    app.openapi_schema = None
    return generated


@pytest.fixture
def client():
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _operations(schema):
    for path, operations in schema["paths"].items():
        for verb, operation in operations.items():
            yield path, verb, operation


def test_every_route_is_documented(schema):
    assert set(schema["paths"]) == {"/authenticate", "/health", "/metrics", "/readme"}


def test_every_route_documents_a_success_and_a_server_error(schema):
    """Any route can 500 through the catch-all handler, so every one documents it."""
    for path, verb, operation in _operations(schema):
        codes = set(operation["responses"])
        assert codes & {"200", "308"}, f"{verb} {path} documents no success"
        assert "500" in codes, f"{verb} {path} does not document a 500"


def test_every_documented_response_has_an_example(schema):
    for path, verb, operation in _operations(schema):
        for code, response in operation["responses"].items():
            for media_type, content in response.get("content", {}).items():
                has_example = "example" in content or "examples" in content
                assert has_example, f"{verb} {path} {code} {media_type} has no example"


def test_every_documented_response_has_a_schema(schema):
    for path, verb, operation in _operations(schema):
        for code, response in operation["responses"].items():
            for media_type, content in response.get("content", {}).items():
                assert "schema" in content, f"{verb} {path} {code} {media_type} has no schema"


def test_request_id_schema_only_constrains_the_response_header(schema):
    """The API accepts any request header string and always returns a validated ID."""
    health = schema["paths"]["/health"]["get"]
    request_id_parameter = next(
        parameter
        for parameter in health["parameters"]
        if parameter["in"] == "header" and parameter["name"] == "X-Request-ID"
    )
    assert request_id_parameter["schema"] == {"type": "string"}

    response_id = health["responses"]["200"]["headers"]["X-Request-ID"]
    assert response_id["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 128,
        "pattern": r"^[A-Za-z0-9._-]+$",
    }


def test_json_examples_validate_against_the_model_they_claim(schema, documented_models):
    """An example its own declared model rejects would mislead every reader.

    Validated **both** ways. JSON mode is what a caller parsing a response body is in; Python mode
    is what a caller passing a decoded dict is in. A published model that only works in one of them
    is a trap, so both are asserted rather than picking whichever passes.
    """
    checked = 0
    for path, verb, operation in _operations(schema):
        for code, response in operation["responses"].items():
            content = response.get("content", {}).get("application/json", {})
            ref = content.get("schema", {}).get("$ref", "")
            model = documented_models.get(ref.rsplit("/", 1)[-1])
            if model is None:
                continue
            # A response documents either one example or several named ones; both are checked
            examples = [content["example"]] if "example" in content else []
            examples += [example["value"] for example in content.get("examples", {}).values()]
            for example in examples:
                model.model_validate_json(json.dumps(example))
                model.model_validate(example)
                checked += 1
    assert checked >= 16, f"only {checked} examples were checked; the sweep is not doing its job"


def test_request_examples_validate_against_the_request_model(schema):
    body = schema["paths"]["/authenticate"]["post"]["requestBody"]["content"]["application/json"]
    examples = body["examples"]
    assert len(examples) >= 3
    for name, example in examples.items():
        RequestModel.model_validate_json(json.dumps(example["value"])), name
        RequestModel.model_validate(example["value"]), name


def test_request_examples_cover_the_documented_username_forms(schema):
    """The endpoint accepts SRN/PRN, email and phone, so the examples should show all three."""
    body = schema["paths"]["/authenticate"]["post"]["requestBody"]["content"]["application/json"]
    usernames = [e["value"]["username"] for e in body["examples"].values()]
    assert any("@" in u for u in usernames), "no email example"
    assert any(u.isdigit() for u in usernames), "no phone example"
    assert any(u.startswith("PES") for u in usernames), "no SRN/PRN example"


def test_request_examples_cover_profile_and_field_filtering(schema):
    body = schema["paths"]["/authenticate"]["post"]["requestBody"]["content"]["application/json"]
    values = [e["value"] for e in body["examples"].values()]
    assert any(v.get("profile") is False for v in values), "no example without profile"
    assert any(v.get("profile") is True for v in values), "no example with profile"
    assert any("fields" in v for v in values), "no example using field filtering"


def test_no_phantom_validation_error_is_documented(schema):
    """This API converts every RequestValidationError into a 400.

    FastAPI would otherwise document a 422 carrying its own HTTPValidationError body on any route
    with validatable parameters -- a response that cannot occur, in a shape never emitted.
    """
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "422" not in schema["paths"]["/metrics"]["get"]["responses"]
    rendered = str(schema)
    assert "HTTPValidationError" not in rendered


def test_metrics_json_documents_the_metrics_model(schema):
    """The JSON body is a MetricsModel, so its schema says so; the Prometheus text stays a string."""
    content = schema["paths"]["/metrics"]["get"]["responses"]["200"]["content"]
    assert content["application/json"]["schema"] == {"$ref": "#/components/schemas/MetricsModel"}
    assert content["text/plain"]["schema"] == {"type": "string"}


def test_an_unreadable_body_is_documented(schema):
    content = schema["paths"]["/authenticate"]["post"]["responses"]["400"]["content"]["application/json"]
    messages = [example["value"]["message"] for example in content["examples"].values()]
    assert "Could not parse request body." in messages


def test_the_profile_parse_422_is_kept(schema):
    """/authenticate really can return a 422, and it uses this API's own response shape."""
    response = schema["paths"]["/authenticate"]["post"]["responses"]["422"]
    ref = response["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/ErrorResponseModel")


def test_every_documented_error_uses_the_error_model(schema):
    """Every error has a code, so none may be documented with the model of a success, which has none."""
    for path, verb, operation in _operations(schema):
        for code, response in operation["responses"].items():
            for content in response.get("content", {}).values():
                is_error_model = content["schema"].get("$ref") == "#/components/schemas/ErrorResponseModel"
                assert is_error_model == (int(code) >= 400), f"{verb} {path} {code}"


def test_every_documented_error_example_has_the_code_callers_get(schema, error_codes, make_error):
    """Callers copy codes from the examples, so an example must not show another error's code."""
    codes = {(make_error(error).status_code, make_error(error).message): code for error, code in error_codes.items()}
    codes[500, "Internal Server Error. Please try again later."] = "INTERNAL_ERROR"
    for path, verb, operation in _operations(schema):
        for status, response in operation["responses"].items():
            if int(status) < 400:
                continue
            content = response["content"]["application/json"]
            named = [example["value"] for example in content.get("examples", {}).values()]
            for example in named or [content["example"]]:
                # Only a validation error's message is not fixed: it names what was wrong
                expected = codes.get((int(status), example["message"]), "VALIDATION_ERROR")
                assert example["code"] == expected, f"{verb} {path} {status}: {example['message']}"


def test_the_code_is_an_open_string_whose_description_lists_every_code(schema):
    """An enum would make a client generated from the schema reject a code added later."""
    code = schema["components"]["schemas"]["ErrorResponseModel"]["properties"]["code"]
    assert code["type"] == "string"
    assert not {"enum", "const"} & set(code)
    assert re.findall(r"`([A-Z_]+)`", code["description"]) == list(get_args(ErrorCode))


def test_the_metrics_format_enum_is_documented(schema):
    values = schema["components"]["schemas"]["MetricsFormat"]["enum"]
    assert sorted(values) == ["json", "prometheus"]


def test_the_metrics_token_scheme_is_documented(schema):
    """Swagger's Authorize button is how a reader discovers the endpoint can be protected."""
    scheme = schema["components"]["securitySchemes"]["MetricsToken"]
    assert scheme["type"] == "http"
    assert scheme["scheme"] == "bearer"
    assert "METRICS_TOKEN" in scheme["description"]


def test_only_metrics_requires_the_token(schema):
    """/health must stay open: Render's own health check and the uptime monitors send no token."""
    secured = {path for path, _, operation in _operations(schema) if operation.get("security")}
    assert secured == {"/metrics"}
    assert schema["paths"]["/metrics"]["get"]["security"] == [{"MetricsToken": []}]


def test_the_documented_metrics_401_matches_a_real_response(client, schema, monkeypatch):
    """The 401 body a scraper gets must be the one Swagger shows."""
    documented = schema["paths"]["/metrics"]["get"]["responses"]["401"]["content"]["application/json"]["example"]
    monkeypatch.setattr("app.metrics.auth.METRICS_TOKEN", "some-token")
    response = client.get("/metrics")
    assert response.status_code == 401
    assert response.json()["message"] == documented["message"]
    assert response.json()["code"] == documented["code"]
    assert set(response.json()) == set(documented)


def test_the_documented_400_matches_a_real_response(client, schema):
    """The example a reader copies must be the body they will actually receive."""
    documented = schema["paths"]["/metrics"]["get"]["responses"]["400"]["content"]["application/json"]["example"]
    actual = client.get("/metrics?fmt=xml").json()
    assert actual["status"] == documented["status"]
    assert actual["message"] == documented["message"]
    assert actual["code"] == documented["code"]
    assert set(actual) == set(documented)


@patch("app.app.pesu_academy.authenticate")
def test_the_documented_401_matches_a_real_response(mock_authenticate, client, schema):
    mock_authenticate.side_effect = AuthenticationError()
    documented = schema["paths"]["/authenticate"]["post"]["responses"]["401"]["content"]["application/json"]["example"]
    actual = client.post("/authenticate", json={"username": "u", "password": "p"}).json()
    assert set(actual) == set(documented)
    assert actual["status"] == documented["status"] is False
    assert actual["code"] == documented["code"]


def test_the_documented_health_200_matches_a_real_response(client, schema):
    documented = schema["paths"]["/health"]["get"]["responses"]["200"]["content"]["application/json"]["example"]
    actual = client.get("/health").json()
    assert set(actual) == set(documented)
    assert actual["message"] == documented["message"]


def test_the_documented_prometheus_example_looks_like_the_real_payload(client, schema):
    documented = schema["paths"]["/metrics"]["get"]["responses"]["200"]["content"]["text/plain"]["example"]
    actual = client.get("/metrics").text
    for line in documented.splitlines():
        if line.startswith("# TYPE"):
            assert line in actual, f"documented family missing from a real response: {line}"


def test_every_route_is_tagged(schema):
    for path, verb, operation in _operations(schema):
        assert operation.get("tags"), f"{verb} {path} has no tag"


def test_every_route_has_a_summary_and_description(schema):
    """The summary is the line Swagger shows collapsed; without it a reader sees only the path."""
    for path, verb, operation in _operations(schema):
        assert operation.get("summary"), f"{verb} {path} has no summary"
        assert operation.get("description"), f"{verb} {path} has no description"


def test_the_schema_is_built_once_and_cached():
    """FastAPI caches the schema on the app; the override must keep doing so, not rebuild per request."""
    app.openapi_schema = None
    first = app.openapi()
    second = app.openapi()
    assert first is second
    app.openapi_schema = None


def test_a_real_response_can_be_parsed_with_the_published_model(client):
    """The published schema has to be usable by a client, which is the point of publishing it.

    A real response carries `timestamp` as an ISO string. If the model could only be validated in
    JSON mode, anyone holding a decoded dict -- which is what every HTTP library hands back -- would
    be unable to use it.
    """
    body = client.get("/health").json()
    assert HealthModel.model_validate(body).status is True
    assert HealthModel.model_validate_json(json.dumps(body)).status is True


def test_the_model_still_rejects_a_wrong_type_elsewhere(client):
    """Relaxing `timestamp` must not have relaxed the model as a whole."""
    body = client.get("/health").json()
    with pytest.raises(Exception, match="status"):
        HealthModel.model_validate({**body, "status": "not-a-bool"})


def _authenticate_examples(schema, code):
    content = schema["paths"]["/authenticate"]["post"]["responses"][str(code)]["content"]["application/json"]
    if "examples" in content:
        return {name: example["value"] for name, example in content["examples"].items()}
    return {"example": content["example"]}


@pytest.mark.parametrize("name", ["authentication_with_profile", "authentication_with_profile_graduated"])
def test_the_documented_full_profiles_have_every_default_field(schema, name):
    """The full-profile examples are what callers copy, so they must show exactly what they get by default."""
    example = _authenticate_examples(schema, 200)[name]
    assert list(example["profile"]) == PESUAcademy.DEFAULT_FIELDS


def test_a_documented_full_profile_shows_null_values(schema):
    """A field with no value is null rather than absent, which a caller should see in an example."""
    example = _authenticate_examples(schema, 200)["authentication_with_profile_graduated"]
    assert {field for field, value in example["profile"].items() if value is None} == {
        "semester",
        "section",
        "middleName",
    }


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("missing_field", {"username": "u"}),
        ("empty_username", {"username": "  ", "password": "p"}),
        ("unknown_key", {"username": "u", "password": "p", "extra": 1}),
        ("unknown_profile_field", {"username": "u", "password": "p", "profile": True, "fields": ["phone"]}),
    ],
)
def test_each_documented_authenticate_400_matches_a_real_response(client, schema, name, body):
    """Each 400 example is the body a caller gets for the mistake it names."""
    documented = _authenticate_examples(schema, 400)[name]
    response = client.post("/authenticate", json=body)
    assert response.status_code == 400
    assert response.json()["message"] == documented["message"]
    assert response.json()["code"] == documented["code"]
    assert set(response.json()) == set(documented)


def test_the_documented_readme_redirect_matches_a_real_response(client, schema):
    """The redirect has no body; where it goes is in the Location header, as documented."""
    documented = schema["paths"]["/readme"]["get"]["responses"]["308"]
    response = client.get("/readme", follow_redirects=False)
    assert response.status_code == 308
    assert response.content == b""
    assert "content" not in documented
    assert response.headers["location"] == documented["headers"]["Location"]["schema"]["example"]


def test_the_profile_model_documents_every_field(schema):
    """Every field a caller can request is in the published model, in order."""
    from app.models.profile import ProfileField

    documented_fields = [field.alias for field in ProfileModel.model_fields.values()]
    assert documented_fields == list(get_args(ProfileField))
    assert list(schema["components"]["schemas"]["ProfileModel"]["properties"]) == documented_fields


def test_the_readme_documents_every_profile_field(schema, repository_root):
    """The README's ProfileObject table is the other place callers read; it lists every field, in order, typed."""
    readme = (repository_root / "README.md").read_text()
    section = readme.split("##### `ProfileObject`", 1)[1].split("\n### ", 1)[0]
    rows = re.findall(r"^\| `(\w+)` +\| `(\w+)` +\|", section, flags=re.MULTILINE)
    assert [field for field, _ in rows] == PESUAcademy.DEFAULT_FIELDS

    json_types = {"str": "string", "int": "integer"}
    properties = schema["components"]["schemas"]["ProfileModel"]["properties"]
    for field, readme_type in rows:
        schema_types = {option.get("type") for option in properties[field]["anyOf"]} - {"null"}
        assert schema_types == {json_types[readme_type]}, f"{field} is typed differently in the README"


def test_each_documented_field_request_has_a_matching_response(schema):
    """Every request example that names fields is answered by a response example with exactly those."""
    body = schema["paths"]["/authenticate"]["post"]["requestBody"]["content"]["application/json"]
    requested = [set(e["value"]["fields"]) for e in body["examples"].values() if "fields" in e["value"]]
    answered = [set(e["profile"]) for e in _authenticate_examples(schema, 200).values() if "profile" in e]
    assert requested, "no request example uses fields"
    for fields in requested:
        assert fields in answered, f"no response example returns exactly {sorted(fields)}"


def _raise(error, retry_after=30):
    """An instance of an error class, with a wait for the ones that carry Retry-After."""
    if error is RateLimitError:
        return error(limit="ip", retry_after=retry_after)
    return error(retry_after=retry_after) if error in RETRY_AFTER_ERRORS else error()


@pytest.mark.parametrize(
    ("code", "errors"),
    [
        (401, (AuthenticationError,)),
        (422, (ProfileParseError,)),
        (429, (RateLimitError,)),
        (502, (UpstreamError, ProfileFetchError)),
        (503, (UpstreamUnavailableError, ProfileUnavailableError, ServerBusyError)),
    ],
)
def test_the_documented_upstream_errors_match_the_exceptions(schema, code, errors):
    """Each documented failure is one this API can raise, with that exception's own message."""
    documented = {(example["code"], example["message"]) for example in _authenticate_examples(schema, code).values()}
    assert documented == {(error.code, _raise(error).message) for error in errors}
    assert {_raise(error).status_code for error in errors} == {code}


@pytest.mark.parametrize("error", [UpstreamError, ProfileFetchError, ProfileParseError, *RETRY_AFTER_ERRORS])
@patch("app.app.pesu_academy.authenticate")
def test_the_documented_upstream_errors_match_a_real_response(mock_authenticate, client, schema, error):
    mock_authenticate.side_effect = _raise(error)
    response = client.post("/authenticate", json={"username": "u", "password": "p"})
    examples = _authenticate_examples(schema, response.status_code).values()
    # Matched by message rather than position: 502 and 503 document more than one error each
    documented = next((example for example in examples if example["message"] == _raise(error).message), None)
    assert documented is not None, f"no {response.status_code} example documents {error.__name__}'s message"
    assert set(response.json()) == set(documented)
    assert response.json()["message"] == documented["message"]
    assert response.json()["code"] == documented["code"]


@pytest.mark.parametrize("error", RETRY_AFTER_ERRORS)
@patch("app.app.pesu_academy.authenticate")
def test_a_documented_retry_after_matches_a_real_response(mock_authenticate, client, schema, error):
    mock_authenticate.side_effect = _raise(error, retry_after=12.3)
    response = client.post("/authenticate", json={"username": "u", "password": "p"})

    documented = schema["paths"]["/authenticate"]["post"]["responses"][str(response.status_code)]["headers"]
    assert documented["Retry-After"]["schema"] == {"type": "integer", "minimum": 1, "example": 30}
    assert response.headers["retry-after"] == "13"


def test_only_the_turned_away_responses_document_retry_after(schema):
    for code, response in schema["paths"]["/authenticate"]["post"]["responses"].items():
        assert ("Retry-After" in response["headers"]) == (code in ("429", "503")), code
