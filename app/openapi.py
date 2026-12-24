"""The OpenAPI schema the API documents: FastAPI's own, less the responses this API never sends."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from fastapi.routing import APIRoute

from app.docs import REQUEST_ID_PARAMETER, REQUEST_ID_RESPONSE_HEADER
from app.request_id import REQUEST_ID_HEADER

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI


def install_openapi(app: FastAPI) -> None:
    """Replace `app.openapi` with `_openapi_without_phantom_validation_errors`.

    Nothing is built here: the schema is built on the first call to `app.openapi`, and cached on the app, so it
    includes the routes added after this.

    Args:
        app (FastAPI): The application whose schema to replace.
    """
    # FastAPI's own app.openapi is captured before the override, so the schema is still built by FastAPI
    # itself. Calling get_openapi() directly would mean restating the fourteen arguments FastAPI passes it, and
    # silently dropping any that were added later or set on the app afterwards. Replacing the method is
    # FastAPI's documented way to customise the schema; mypy flags any method assignment.
    app.openapi = partial(_openapi_without_phantom_validation_errors, app, app.openapi)  # type: ignore[method-assign]


def _openapi_without_phantom_validation_errors(
    app: FastAPI, build_openapi_schema: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """Build the OpenAPI schema without the 422 responses this API can never return.

    FastAPI documents a 422 carrying its own `HTTPValidationError` body on every route whose
    parameters can fail validation. This API never returns that: `validation_exception_handler`
    turns every `RequestValidationError` into a **400** with the same
    `{status, code, message, timestamp}` body as every other error. Leaving the 422 in Swagger would
    document a response that cannot occur, in a shape this API never emits.

    Only the auto-generated ones are removed. `/authenticate` genuinely returns a 422 for a profile
    response it cannot parse and documents it with `ErrorResponseModel`, so it is matched on its schema and kept.

    The documented response examples are also put back as written: FastAPI drops every null from the
    schema, examples included, which would show a profile field with no value as absent, not null.

    Args:
        app (FastAPI): The application the schema describes.
        build_openapi_schema (Callable[[], dict[str, Any]]): FastAPI's own `app.openapi`, as it was before the
            override.

    Returns:
        dict[str, Any]: The OpenAPI schema, cached on the app after the first call.
    """
    if app.openapi_schema:
        return app.openapi_schema
    schema = build_openapi_schema()
    _restore_documented_examples(app, schema)
    phantom = "#/components/schemas/HTTPValidationError"
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            response = operation.get("responses", {}).get("422", {})
            content = response.get("content", {}).get("application/json", {})
            if content.get("schema", {}).get("$ref") == phantom:
                del operation["responses"]["422"]

            parameters = operation.setdefault("parameters", [])
            parameters.append(dict(REQUEST_ID_PARAMETER))

            for documented_response in operation.get("responses", {}).values():
                headers = documented_response.setdefault("headers", {})
                headers.setdefault(REQUEST_ID_HEADER, dict(REQUEST_ID_RESPONSE_HEADER))
    # Nothing references them once the phantom responses are gone
    for name in ("HTTPValidationError", "ValidationError"):
        schema.get("components", {}).get("schemas", {}).pop(name, None)
    app.openapi_schema = schema
    return schema


def _restore_documented_examples(app: FastAPI, schema: dict[str, Any]) -> None:
    """Put each route's documented response examples back into the schema exactly as written.

    Args:
        app (FastAPI): The application whose routes document the examples.
        schema (dict[str, Any]): The OpenAPI schema FastAPI built, changed in place.
    """
    for route in app.routes:
        # A route kept out of the schema, such as a HEAD beside a GET, has no operation to restore
        if not isinstance(route, APIRoute) or not route.include_in_schema:
            continue
        # An APIRoute always has methods; the attribute is typed as optional all the same
        for method in route.methods or ():
            responses = schema["paths"][route.path][method.lower()]["responses"]
            for code, documented in route.responses.items():
                for media_type, content in documented.get("content", {}).items():
                    examples = {key: content[key] for key in ("example", "examples") if key in content}
                    responses[str(code)]["content"][media_type].update(examples)
