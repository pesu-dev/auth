"""Custom docs for the /health PESUAuth endpoint."""

from importlib.metadata import version

from app.docs.base import ApiDocs
from app.models import ErrorResponseModel, HealthModel

health_docs = ApiDocs(
    request_examples={},
    response_examples={
        200: {
            "description": "Successful Health Check.",
            "model": HealthModel,
            "content": {
                "application/json": {
                    "example": {
                        "status": True,
                        "message": "ok",
                        "timestamp": "2024-07-28T22:30:10.103368+05:30",
                        "version": version("pesu-auth"),
                        "environment": "development",
                    }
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
