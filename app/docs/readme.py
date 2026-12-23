"""Custom docs for the /readme PESUAuth endpoint."""

from app.docs.base import ApiDocs
from app.models import ErrorResponseModel

readme_docs = ApiDocs(
    request_examples={},
    response_examples={
        308: {
            "description": "Redirect to the PESUAuth GitHub repository. The response has no body.",
            "headers": {
                "Location": {
                    "description": "The repository's URL.",
                    "schema": {"type": "string", "example": "https://github.com/pesu-dev/auth"},
                }
            },
        },
        500: {
            "description": "Internal Server Error.",
            "model": ErrorResponseModel,
            "content": {
                "application/json": {
                    "example": {
                        "status": False,
                        "code": "INTERNAL_ERROR",
                        "message": "Internal Server Error. Please try again later.",
                        "timestamp": "2024-07-28T22:30:10.103368+05:30",
                    }
                }
            },
        },
    },
)
