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
        "If omitted or invalid, the server generates a new ID instead of failing request validation."
    ),
    "schema": {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_REQUEST_ID_LENGTH,
        "pattern": r"^[A-Za-z0-9._-]+$",
    },
}

REQUEST_ID_RESPONSE_HEADER: dict[str, Any] = {
    "description": (
        "Correlation ID for this request (`Rndr-Id` when supplied by Render's proxy, otherwise the caller's "
        "valid `X-Request-ID`, or a generated UUID4 hex string), included in application logs."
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

    request_examples: dict
    response_examples: dict
