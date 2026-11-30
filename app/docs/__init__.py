"""Custom documentation module for PESUAuth API."""

from .authenticate import authenticate_docs
from .base import REQUEST_ID_PARAMETER, REQUEST_ID_RESPONSE_HEADER
from .health import health_docs
from .metrics import metrics_docs
from .readme import readme_docs

__all__ = [
    "REQUEST_ID_PARAMETER",
    "REQUEST_ID_RESPONSE_HEADER",
    "authenticate_docs",
    "health_docs",
    "metrics_docs",
    "readme_docs",
]
