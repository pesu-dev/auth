"""This module defines the class and shared header specs for API documentation across endpoints."""

from dataclasses import dataclass
from typing import Any

from app.request_id import MAX_REQUEST_ID_LENGTH, REQUEST_ID_HEADER

REQUEST_ID_PARAMETER: dict[str, Any] = {
    "name": REQUEST_ID_HEADER,
    "in": "header",
    "required": False,
    "description": (
        f"Optional correlation ID (1–{MAX_REQUEST_ID_LENGTH} ASCII letters, digits, `.`, `_`, or `-`). "
        "The server prefers a valid `Rndr-Id` supplied by Render, then a valid caller ID. "
        "If neither is valid, it generates a UUIDv4 hex ID. The server ignores invalid IDs and processes the request."
    ),
    "schema": {"type": "string"},
}

REQUEST_ID_RESPONSE_HEADER: dict[str, Any] = {
    "description": (
        "Correlation ID for this request, included in application logs. The server prefers a valid `Rndr-Id` "
        "supplied by Render, then a valid caller `X-Request-ID`. If neither is valid, it generates a UUIDv4 hex ID."
    ),
    "schema": {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_REQUEST_ID_LENGTH,
        "pattern": r"^[A-Za-z0-9._-]+$",
    },
}


@dataclass(frozen=True)
class ApiDocs:
    """Represents the base API documentation class holding example requests and responses."""

    # The types FastAPI's openapi_extra= and responses= take, so each passes through unchanged
    request_examples: dict[str, Any]
    response_examples: dict[int | str, dict[str, Any]]
