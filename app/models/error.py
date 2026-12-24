"""Model representing the body of every error response."""

from datetime import datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.exceptions.base import ErrorCode


class ErrorResponseModel(BaseModel):
    """The body of every error this API renders, on every route.

    The code says which error it is, and is what a client should branch on: codes are only ever added,
    never renamed or reused, while a message may be reworded.
    """

    model_config = ConfigDict(strict=True, alias_generator=to_camel, populate_by_name=True)

    status: Literal[False] = Field(
        ...,
        title="Error Status",
        description="Always false for an error.",
        json_schema_extra={"example": False},
    )

    # A plain string rather than ErrorCode, which would publish an enum: a client generated from the
    # schema would then reject a code added after it was generated
    code: str = Field(
        ...,
        title="Error Code",
        description=(
            "A stable, machine-readable code for the error. More may be added, so treat one you do not know "
            f"by its HTTP status. One of: {', '.join(f'`{code}`' for code in get_args(ErrorCode))}."
        ),
        json_schema_extra={"example": "INVALID_CREDENTIALS"},
    )

    message: str = Field(
        ...,
        title="Error Message",
        description="A human-readable message saying what went wrong. It may be reworded, so do not match on it.",
        json_schema_extra={"example": "Invalid username or password, or user does not exist."},
    )

    timestamp: datetime = Field(
        ...,
        # Not strict, as in ResponseModel: the body carries an ISO string, which a strict datetime refuses
        # outside JSON mode
        strict=False,
        title="Error Timestamp",
        description="Time of the error, in IST (UTC+05:30).",
        json_schema_extra={"example": "2024-07-28T22:30:10.103368+05:30"},
    )
